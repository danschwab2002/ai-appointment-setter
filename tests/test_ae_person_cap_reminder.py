"""G1-16, el recordatorio del tope por persona en el Automation Expert (pedido de Dan del 2026-12-10).

«Que siempre se le recuerde este límite al equipo cuando arranquen a configurar las automatizaciones que se le
deben mandar, para evitar sorpresas.» Tres piezas:

* La lectura de flujos (``shared.native_person_cap``) trae los numeros tambien con el tope apagado, y el tope del
  legado deja de llamarse ``per_person_cap`` (``shared.legacy_person_cap``), para que el AE no lo cuente como el
  tope por persona.
* ``get_bulk_send`` suma ``person_cap``: cuantas de las que van ya estan en el tope, la misma foto que la pagina
  (``person_cap_view``). Se prueba con el cliente real sobre la respuesta real de
  ``read_bulk_send_person_cap_v1`` que deja el validador PGlite
  (``tests/fixtures/bulk_send_vetoes/person_cap_read_20261211.json``).
* El SOUL y las guias que arman algo que manda mensajes le piden decirlo al arrancar, prendido o apagado. En un
  masivo, solo prendido (DAN-279).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_bulk_send_ae_routes import INSTANCE as AE_INSTANCE
from test_bulk_send_ae_routes import NOW, ORIGIN, SERVICE_KEY, TOKEN, Chatwoot, Db, _ae, _draft
from test_person_cap_bulk_and_registration import CAP, READ, _answer, _flows, _store

from bridge import flow_change_api
from bridge.bulk_send_wiring import person_cap_view

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "profiles" / "automation-expert"
SKILLS = PROFILE / "skills" / "flujos"
# Las guias que arman algo que le manda mensajes a las personas.
SENDING_SKILLS = ("crear-un-flujo", "cambiar-un-flujo", "pasar-flujo-al-sistema-nuevo", "programar-un-envio",
                  "envio-masivo", "armar-una-campana")


# --- la lectura -----------------------------------------------------------------------------------------


def test_the_read_gives_the_numbers_also_with_the_cap_off() -> None:
    off = _flows()["native_person_cap"]
    assert (off["status"], off["max_sends"], off["window_hours"], off["window_days"]) == ("off", 4, 120, 5)
    on = _flows(native_person_cap_enabled=True, native_person_cap_max_sends=3,
                native_person_cap_window_hours=36)["native_person_cap"]
    # Una ventana que no es de dias enteros no se redondea: el AE la dice en horas.
    assert (on["status"], on["max_sends"], on["window_hours"], on["window_days"]) == ("on", 3, 36, None)
    assert "el masivo (enviado o dudoso)" in on["cuenta"]
    assert "la reactivacion de una conversacion" in on["no_cuenta"]
    assert "lo que sale por fuera del producto (GHL, un mensaje a mano)" in on["no_cuenta"]


def test_the_legacy_cap_has_a_name_that_does_not_pass_for_the_native_one() -> None:
    shared = _flows()
    assert "per_person_cap" not in shared
    legacy = shared["legacy_person_cap"]
    assert legacy["esquema"] == "puerta.tope_por_persona_legado"
    assert legacy["provenance"] == {"from": "database", "ref": "pilot_proactive_contact_caps"}
    assert "native_person_cap" in legacy["que_es"]


# --- get_bulk_send --------------------------------------------------------------------------------------


def _app(person_cap: Any) -> tuple[TestClient, Db]:
    db = Db()
    store = flow_change_api.BulkSendStore(base_url="https://att1-rest.internal", db_key=SERVICE_KEY,
                                          transport=httpx.MockTransport(db.handler))
    app = FastAPI()
    flow_change_api.register_bulk_send_routes(
        app, token=TOKEN, store=store, chatwoot=Chatwoot(), tenant_ref=AE_INSTANCE["tenant_ref"],
        ally_ref=AE_INSTANCE["ally_ref"], inbox_id=11, product_refs=frozenset({"att1"}), approval_origin=ORIGIN,
        git_sha="57e9792", clock=lambda: NOW, person_cap=person_cap)
    return TestClient(app, base_url=ORIGIN), db


def _send(client: TestClient) -> str:
    created = _ae(client, "POST", body=_draft())
    assert created.status_code == 201, created.text
    return created.json()["data"]["send_id"]


def test_get_bulk_send_says_how_many_are_at_the_cap() -> None:
    handler, calls = _answer(READ["todas"])
    client, _ = _app(person_cap_view(_store(handler), CAP))
    send_id = _send(client)
    data = _ae(client, "GET", f"/{send_id}").json()["data"]
    # La respuesta real de la base: de 3 que van, 1 ya esta en el tope (2 mensajes en 120 h).
    assert data["person_cap"] == {"max_sends": 2, "window_hours": 120, "checked": 3, "at_cap": 1}
    assert calls[-1][1]["p_send_id"] == send_id and calls[-1][1]["p_positions"] is None
    # El borrador y la lista de los masivos no la piden: solo get_bulk_send.
    assert "person_cap" not in _ae(client, "GET").json()["data"]["bulk_sends"][0]
    assert len(calls) == 1


def test_get_bulk_send_without_the_flag_does_not_bring_the_key() -> None:
    client, _ = _app(None)
    send_id = _send(client)
    assert "person_cap" not in _ae(client, "GET", f"/{send_id}").json()["data"]


def test_get_bulk_send_only_before_it_goes_out_and_with_the_list_reviewed() -> None:
    seen: list[str] = []

    async def cap(view: Any) -> dict[str, Any]:
        seen.append(view["send_id"])
        return {"max_sends": 4, "window_hours": 120, "checked": 10, "at_cap": 2}

    client, db = _app(cap)
    send_id = _send(client)
    db.sends[send_id]["state"] = "enviando"
    assert "person_cap" not in _ae(client, "GET", f"/{send_id}").json()["data"]
    db.sends[send_id]["state"] = "confirmado"
    db.sends[send_id]["list"]["state"] = "subida"
    assert "person_cap" not in _ae(client, "GET", f"/{send_id}").json()["data"]
    db.sends[send_id]["list"]["state"] = "revisada"
    assert _ae(client, "GET", f"/{send_id}").json()["data"]["person_cap"]["at_cap"] == 2
    assert seen == [send_id]


def test_get_bulk_send_says_when_the_cap_could_not_be_read() -> None:
    handler, _ = _answer({"code": "XX000", "message": "boom"}, status=500)
    client, _ = _app(person_cap_view(_store(handler), CAP))
    send_id = _send(client)
    response = _ae(client, "GET", f"/{send_id}")
    assert response.status_code == 200
    assert response.json()["data"]["person_cap"] == {"error": "person_cap_unavailable"}


def test_the_wiring_keeps_the_view_and_the_app_hands_it_to_the_ae(tmp_path: Path) -> None:
    from test_bulk_send_wiring import _build

    on = _build(tmp_path, person_cap=CAP)
    off = _build(tmp_path)
    assert on is not None and off is not None
    assert on.person_cap_view is not None and off.person_cap_view is None
    source = (ROOT / "src/bridge/app.py").read_text("utf-8")
    call = source.split("flow_change_api.register_bulk_send_routes(", 1)[1].split("\n        if ", 1)[0]
    assert "bulk_send.person_cap_view if bulk_send is not None else None" in call


# --- el profile -----------------------------------------------------------------------------------------


def _skill(name: str) -> str:
    return (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")


def test_the_soul_asks_to_say_the_cap_whenever_something_that_sends_starts() -> None:
    soul = (PROFILE / "SOUL.md").read_text(encoding="utf-8")
    section = soul.split("## El tope por persona, siempre al arrancar", 1)[1].split("\n## ", 1)[0]
    assert "antes de proponer nada" in section and "`shared.native_person_cap`" in section
    assert "prendido o apagado" in section and "Una vez por charla" in section
    for thing in ("un flujo", "un envío a un grupo", "un masivo", "una campaña"):
        assert thing in section, thing
    assert "decilo con el número" in section
    assert "`shared.legacy_person_cap` es otro" in section
    assert len(soul) <= 20_000, len(soul)


def test_crear_un_flujo_has_the_words_for_on_and_off() -> None:
    text = _skill("crear-un-flujo")
    section = text.split("### El tope por persona (decilo siempre, al arrancar)", 1)[1].split("\n### ", 1)[0]
    on = re.search(r"\*\*Prendido\*\* \(`status: on`\): «([^»]+)»", section)
    off = re.search(r"\*\*Apagado\*\* \(`status: off`\): «([^»]+)»", section)
    assert on is not None and off is not None
    # Lo que pasa al llegar: el mensaje no sale y el masivo saltea a la persona.
    for said in (on.group(1), off.group(1)):
        assert "no le sale" in said or "no sale" in said
        assert "el masivo la saltea" in said
    assert "está apagado" in off.group(1)
    # Corto: una o dos frases cada uno.
    assert len(on.group(1)) < 320 and len(off.group(1)) < 320
    assert "nunca los del ejemplo" in section
    assert "el quinto no le va a salir" in section
    for name in SENDING_SKILLS[1:]:
        assert f"`{name}`" in section, name


def test_every_skill_that_sends_says_the_cap_at_the_start() -> None:
    for name in SENDING_SKILLS:
        text = _skill(name)
        assert "El tope por persona" in text, name
        if name == "envio-masivo":
            # DAN-279 (23/12): en un masivo se dice solo prendido. Apagado no le cambia nada a ese envío.
            section = text.split("## El tope por persona (solo si está prendido)", 1)[1].split("\n## ", 1)[0]
            assert "Con `status: off` en `shared.native_person_cap`, **no lo menciones**" in section
            assert "Con `status: on`, una frase en el resumen con los números de la herramienta" in section
            continue
        assert "prendido o apagado" in text, name
        if name != "crear-un-flujo":
            assert "como dice `crear-un-flujo` («El tope por persona»)" in text, name


def test_the_bulk_send_skill_no_longer_hides_the_cap_when_it_is_off() -> None:
    text = _skill("envio-masivo")
    assert "Con el tope apagado (`off`), no lo menciones." not in text
    assert "`get_bulk_send` trae `person_cap`" in text and "`at_cap` de `checked`" in text
