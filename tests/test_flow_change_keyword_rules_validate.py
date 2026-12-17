"""1.54.2: la validacion de una propuesta mira la regla de palabra clave como la pagina (keyword_rule_unknown).

El defecto (mismo tipo que el F4 de la 1.54.1): ``POST /flow-changes`` (el borrador) y la pagina de aprobacion
validan con las claves de las reglas de palabra clave que sirve el bridge (Z2 3.9), pero
``POST /flow-changes/{id}/validate`` armaba la instancia del validador sin ``keyword_rules``: el validador la
tomaba como «no se sabe» y no miraba ``keyword_rule_unknown``. Un flujo cuya regla se bajo entre el borrador y
la validacion quedaba ``validada`` y recien la pagina lo frenaba al publicar.

Va contra el doble de siempre (la app real, el cliente real del almacen y PostgREST emulado de
test_flow_change_api_app.py, con los errores capturados el 2026-10-21) y el catalogo capturado de la bandeja 11
de ATT1 (2026-10-21), de donde sale ``att1_pago_efectivo_confirmado_01``. El flujo es el minimo de la regla
``soporte`` que escribe el agente (el de test_flow_validator.py, ``_keyword``). Las reglas servidas se fijan
reemplazando ``bridge.app._served_keyword_rule_keys``: levantar KeywordRules exige el macro de Chatwoot y la
lectura de la base, que no cambian lo que se prueba aca (que claves llegan al validador).
"""

from __future__ import annotations

import pytest
from test_flow_change_api_app import AUTH, PREFIX, SLACK, _client

import bridge.app as bridge_app
from bridge.flow_validator import NativeRuntime

CONFIRMED = "att1_pago_efectivo_confirmado_01"
CLIENT_OK = {"quien": "juan", "medio": "whatsapp", "fecha": "2026-10-15"}
# Lo que ejecuta la instancia: el motor nativo con la palabra clave (los tres flags de Z2 3.9).
KEYWORD_RUNTIME = NativeRuntime(engine_enabled=True, native_intent_enabled=True, native_silence_sweeper=True,
                                cart_touches=True, main_product="att1", native_multitouch=True,
                                native_keyword=True)


def _keyword_item() -> dict:
    return {"producto": "att1", "flujo": "bienvenida_soporte", "tipo": "nuevo", "prender": "cohorte",
            "ok_del_cliente": CLIENT_OK,
            "definicion": {"nombre": "Bienvenida de soporte", "dispara": {"palabra_clave": "soporte"},
                           "pasos": [{"plantilla": CONFIRMED}], "horario": "siempre"}}


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """Las claves que sirve el bridge, leidas en cada validacion (como ``_served_keyword_rule_keys``)."""
    keys = {"soporte"}
    monkeypatch.setattr(bridge_app, "_served_keyword_rule_keys", lambda live: lambda: frozenset(keys))
    monkeypatch.setenv("SETTER_VERSION", "1.54.1")
    monkeypatch.setenv("GIT_SHA", "12783445934e6c6af1f876c1f844481d52361eab")
    return keys


def _propose_and_validate(served: set[str], *, served_at_validate: set[str]) -> dict:
    client, emulator = _client(runtime=KEYWORD_RUNTIME)
    saved = client.post(f"{PREFIX}/flow-changes", headers=AUTH, json={
        "items": [_keyword_item()], "base": {}, "purpose": "la bienvenida de la regla soporte",
        "requested_by": SLACK})
    assert saved.status_code == 201, saved.text
    proposal_id = saved.json()["data"]["proposal_id"]
    served.clear()
    served.update(served_at_validate)
    validated = client.post(f"{PREFIX}/flow-changes/{proposal_id}/validate", headers=AUTH,
                            json={"revision": 1, "requested_by": SLACK})
    assert validated.status_code == 200, validated.text
    return {**validated.json()["data"], "stored_status": emulator.proposals[proposal_id]["status"]}


def test_a_keyword_flow_whose_rule_went_down_is_blocked_at_validate(served: set[str]) -> None:
    # La regla soporte se sirve al proponer y se baja antes de validar: la validacion la mira, como la pagina.
    out = _propose_and_validate(served, served_at_validate=set())
    assert ("keyword_rule_unknown", "/0/definicion/dispara/palabra_clave") in [
        (block["code"], block["path"]) for block in out["blocks"]]
    assert out["stored_status"] == "borrador"


def test_a_keyword_flow_whose_rule_is_served_validates(served: set[str]) -> None:
    out = _propose_and_validate(served, served_at_validate={"soporte"})
    assert "keyword_rule_unknown" not in [block["code"] for block in out["blocks"]]
