"""DAN-278: las horas las convierte el sistema (automation-expert-local-times-v1).

El caso real es la charla del 23/12/2026 en Vanessa: «Hoy a las 16 horas de argentina». El modelo dijo 21:00, 19:00 y
18:00 de Colombia, y mandó ``2026-12-23T19:00:00-03:00`` (leído en el historial del Automation Expert, solo lectura).
"""

from __future__ import annotations

from datetime import UTC, datetime
import json
import sys

import pytest
from test_automation_expert_change_plugin import PREFIX, _Bridge, _envelope, _load_plugin, bridge  # noqa: F401

NOW = datetime(2026, 12, 23, 16, 44, tzinfo=UTC)
SEND = "6e1f9a0b-2c3d-4e5f-8a9b-0c1d2e3f4a5b"
SESSION = "s-dan278"
GOOD = "miércoles 23/12/2026, 16:00 de Argentina = 14:00 de Colombia = 13:00 de Ciudad de México"


@pytest.fixture
def plugin(monkeypatch: pytest.MonkeyPatch):
    package = _load_plugin()
    modules = {key: sys.modules[f"{package.__name__}.{key}"] for key in ("local_times", "tools", "template_confirmation")}
    monkeypatch.setattr(modules["local_times"], "_now", lambda: NOW)
    modules["package"] = package
    return modules


def _hear(plugin, shown: str, reply: str, before: str = "") -> None:
    history = [{"role": "user", "content": before}] if before else []
    history.append({"role": "assistant", "content": shown})
    for hook in (plugin["template_confirmation"].remember_turn, plugin["local_times"].remember_turn):
        hook(session_id=SESSION, user_message=reply, sender_id="U1", conversation_history=history)


@pytest.mark.parametrize(("local", "place", "utc"), [
    ("2026-12-23T16:00", "Argentina", "2026-12-23T19:00"),
    ("2026-12-23T16:00", "hora de argentina", "2026-12-23T19:00"),
    ("2026-12-23T16:00", "Colombia", "2026-12-23T21:00"),
    ("2026-12-23T16:00", "Medellín, Colombia", "2026-12-23T21:00"),
    ("2026-12-23T16:00", "México", "2026-12-23T22:00"),
    ("2026-07-23T16:00", "CDMX", "2026-07-23T22:00"),  # México no cambia la hora desde 2022
    ("2026-07-23T16:00", "Tijuana", "2026-07-23T23:00"),  # la frontera sí
    ("2026-12-23T16:00", "España", "2026-12-23T15:00"),
    ("2026-07-23T16:00", "España", "2026-07-23T14:00"),
    ("2026-12-23T16:00", "Chile", "2026-12-23T19:00"),
    ("2026-07-23T16:00", "Chile", "2026-07-23T20:00"),
    ("2026-12-23T16:00", "Miami", "2026-12-23T21:00"),
    ("2026-07-23T16:00", "Nueva York", "2026-07-23T20:00"),
    ("2026-12-23T16:00", "Los Ángeles", "2026-12-24T00:00"),
    ("2026-12-23T00:00", "Argentina", "2026-12-23T03:00"),
    ("2026-12-23T12:00", "Colombia", "2026-12-23T17:00"),
    ("2026-12-31T23:30", "America/Bogota", "2027-01-01T04:30"),
])
def test_the_code_makes_the_instant_from_the_hour_the_person_said(plugin, local: str, place: str, utc: str) -> None:
    assert f"{plugin['local_times'].resolve(local, place)[0]:%Y-%m-%dT%H:%M}" == utc


def test_today_and_tomorrow_are_those_of_the_place(plugin) -> None:
    times = plugin["local_times"]
    late = datetime(2026, 12, 24, 1, 30, tzinfo=UTC)  # 22:30 del 23 en Argentina, 02:30 del 24 en España
    assert f"{times.resolve('hoy 23:00', 'Argentina', now=late)[0]:%d %H:%M}" == "24 02:00"
    assert f"{times.resolve('mañana 09:00', 'Argentina', now=late)[0]:%d %H:%M}" == "24 12:00"
    assert f"{times.resolve('mañana 09:00', 'España', now=late)[0]:%d %H:%M}" == "25 08:00"


@pytest.mark.parametrize(("local", "place", "code"), [
    ("2026-12-23T19:00:00-03:00", "Argentina", "hora_con_zona"),  # lo que mandó el modelo en la charla real
    ("2026-12-23T19:00:00Z", "Argentina", "hora_con_zona"),
    ("2026-12-23T19:00+0000", "Argentina", "hora_con_zona"),
    ("2026-12-23T16:00", None, "falta_el_lugar"),
    ("2026-12-23T16:00", "la oficina", "lugar_desconocido"),
    ("2026-12-23T16:00", "Estados Unidos", "lugar_con_varias_zonas"),
    ("2026-12-23T16:00", "Brasil", "lugar_con_varias_zonas"),
    ("a la tarde", "Argentina", "hora_invalida"),
    ("2026-12-23T25:00", "Argentina", "hora_invalida"),
    ("2027-03-14T02:30", "Miami", "hora_invalida"),  # esa noche el reloj salta de las 02:00 a las 03:00
])
def test_a_time_the_model_worked_out_or_left_open_is_refused(plugin, local, place, code: str) -> None:
    with pytest.raises(plugin["local_times"].TimeRefused) as refused:
        plugin["local_times"].resolve(local, place)
    assert refused.value.code == code and refused.value.out()["note"]


def test_the_text_says_each_country_and_the_day_when_it_changes(plugin) -> None:
    times = plugin["local_times"]
    out = json.loads(plugin["tools"].convertir_hora({"fecha_hora": "hoy 16:00", "lugar": "argentina"}))
    assert out["texto"] == GOOD and out["fecha_hora"] == "2026-12-23T16:00" and out["cuanto_falta"] == "falta 2 h 16 min"
    assert out["ahora"].startswith("miércoles 23/12/2026, 13:44 de Argentina = 11:44 de Colombia")
    moment, zone = times.resolve("2026-12-23T22:00", "Argentina")
    assert times.describe(moment, zone, ("Europe/Madrid",)) == (
        "miércoles 23/12/2026, 22:00 de Argentina = 02:00 de España del jueves 24/12 = 20:00 de Colombia "
        "= 19:00 de Ciudad de México")


@pytest.mark.parametrize(("said", "read"), [
    # Las tres respuestas reales.
    ("hoy a las 16:00 de Argentina (21:00 de Colombia, hora de la instancia).",
     "hoy a las 16:00 de Argentina (14:00 de Colombia, hora de la instancia)."),
    ("las 16:00 de Argentina son las 19:00 de Colombia", "las 16:00 de Argentina son las 14:00 de Colombia"),
    ("Entonces las 16:00 de Argentina son las 18:00 de Colombia…", "Entonces las 16:00 de Argentina son las 14:00 de Colombia…"),
    # La hora que dijo la persona manda, aunque venga segunda.
    ("Sale a las 19:00 de Colombia (16:00 de Argentina)", "Sale a las 14:00 de Colombia (16:00 de Argentina)"),
    ("*16:00* de Argentina = *21:00* de Colombia = 13:00 de México", "*16:00* de Argentina = *14:00* de Colombia = 13:00 de México"),
    ("a las 16 hs de Argentina, 7 pm de Colombia", "a las 16 hs de Argentina, 14:00 de Colombia"),
])
def test_a_wrong_equivalence_is_fixed_before_the_person_reads_it(plugin, said: str, read: str) -> None:
    assert plugin["local_times"].correct(said, asked="Hoy a las 16 horas de argentina", now=NOW) == read


@pytest.mark.parametrize("text", [
    GOOD,
    "las 16:00 de Argentina son las 14:00 de Colombia, no las 21:00 de Colombia",
    "Me decís que las 16:00 de Argentina son las 19:00 de Colombia, y son las 14:00",
    "El vivo es a las 16:00 de Argentina y a las 19:00 de Colombia hay otro",
    "El primero sale a las 10:00 de Colombia. El segundo, a las 18:00 de Argentina.",
    "La ventana es de 24 horas en México y el masivo va a 100 personas de Colombia",
    "Cuesta 37 de Argentina a Colombia, 2.500 de México",
    "22:00 de Argentina = 02:00 de España del jueves 24/12",
])
def test_what_is_right_or_is_not_an_equivalence_stays_as_it_is(plugin, text: str) -> None:
    assert plugin["local_times"].correct(text, now=NOW) == text


def test_the_model_learns_its_answer_was_fixed(plugin) -> None:
    hook = plugin["local_times"].remember_turn
    asked = {"role": "user", "content": "Hoy a las 16 horas de argentina"}
    wrong = {"role": "assistant", "content": "A las 16:00 de Argentina (21:00 de Colombia). ¿Confirmas?"}
    out = hook(session_id=SESSION, user_message="Dale", conversation_history=[asked, wrong])
    assert "14:00 de Colombia" in out["context"] and "21:00" not in out["context"]
    assert hook(session_id=SESSION, user_message="Dale", conversation_history=[asked]) is None


def _bulk(plugin, bridge, stored: str = "2026-12-23T19:00:00+00:00", **extra):  # noqa: F811
    bridge.routes[f"POST {PREFIX}/bulk-sends"] = (201, _envelope({"send_id": SEND, "scheduled_at": stored}))
    params = {"template_name": "vanessa_acceso_sin_ingreso_01", "fecha_hora": "2026-12-23T16:00", "lugar": "Argentina"}
    return json.loads(plugin["tools"].propose_bulk_send({**params, **extra}, session_id=SESSION))


def test_the_real_chat_saves_the_hour_the_person_asked_for(plugin, bridge: type[_Bridge]) -> None:  # noqa: F811
    _hear(plugin, "Queda entonces: hoy a las 16:00 de Argentina (14:00 de Colombia, hora de la instancia).", "Dale")
    out = _bulk(plugin, bridge)
    assert json.loads(str(bridge.seen[0]["body"]))["scheduled_at"] == "2026-12-23T16:00:00-03:00"
    assert out["cuando"]["texto"] == GOOD


@pytest.mark.parametrize("extra", [
    {"fecha_hora": "2026-12-23T19:00"},  # la hora UTC con el lugar de la persona: la falla real
    {"lugar": "México"},
    {"fecha_hora": "2026-12-24T16:00"},
])
def test_an_hour_the_person_did_not_read_is_never_saved(plugin, bridge: type[_Bridge], extra: dict) -> None:  # noqa: F811
    _hear(plugin, "Queda entonces: hoy a las 16:00 de Argentina (14:00 de Colombia, hora de la instancia).", "Dale")
    out = _bulk(plugin, bridge, **extra)
    assert out["error"] == "hora_no_mostrada" and out["texto"] and bridge.seen == []
    # Mostrada tal cual y con su sí, pasa: nadie queda trabado.
    _hear(plugin, f"Va a salir el {out['texto']}. ¿Confirmas?", "sí")
    assert "cuando" in _bulk(plugin, bridge, **extra)


def test_a_zoned_time_is_refused_also_with_the_old_name(plugin, bridge: type[_Bridge]) -> None:  # noqa: F811
    out = json.loads(plugin["tools"].propose_bulk_send(
        {"template_name": "x", "scheduled_at": "2026-12-23T19:00:00-03:00", "lugar": "Argentina"}, session_id=SESSION))
    assert out["error"] == "hora_con_zona" and bridge.seen == []


def test_a_base_with_another_hour_is_told(plugin, bridge: type[_Bridge]) -> None:  # noqa: F811
    _hear(plugin, f"Sale el {GOOD}. ¿Confirmas?", "sí")
    out = _bulk(plugin, bridge, stored="2026-12-23T22:00:00+00:00")
    assert out["cuando"]["texto"].startswith("miércoles 23/12/2026, 19:00 de Argentina")
    assert "otra hora" in out["cuando"]["note"]


def test_a_campaign_and_its_phases_go_in_the_place_the_person_said(plugin, bridge: type[_Bridge]) -> None:  # noqa: F811
    bridge.routes[f"POST {PREFIX}/campaigns"] = (201, _envelope({"campaign_id": SEND}))
    campaign = {"clave": "taller", "desde": "2027-02-02T09:00", "hasta": "2027-02-05T00:00", "lugar": "Colombia",
                "fases": [{"clave": "vivo", "desde": "2027-02-02T09:00", "hasta": "2027-02-03T00:00"}]}
    params = {"campaign": campaign, "purpose": "taller"}
    _hear(plugin, "Va del 02/02 a las 9:00 de Colombia al 05/02. ¿Está bien?", "sí")
    assert json.loads(plugin["tools"].propose_campaign(params, session_id=SESSION))["error"] == "hora_no_mostrada"
    _hear(plugin, "Va del 02/02 a las 9:00 de Colombia al 05/02 a las 00:00 de Colombia. ¿Está bien?", "sí")
    assert "cuando" in json.loads(plugin["tools"].propose_campaign(params, session_id=SESSION))
    sent = json.loads(str(bridge.seen[0]["body"]))["campaign"]
    assert "lugar" not in sent and sent["desde"] == "2027-02-02T09:00:00-05:00"
    assert sent["fases"][0]["hasta"] == "2027-02-03T00:00:00-05:00"
    campaign["fases"][0]["hasta"] = "2027-02-03T00:00:00Z"
    refused = json.loads(plugin["tools"].propose_campaign(params, session_id=SESSION))
    assert refused["error"] == "hora_con_zona" and refused["reason"] == {"field": "fases.0.hasta"}


def test_a_flow_with_a_date_needs_the_hour_read(plugin, bridge: type[_Bridge]) -> None:  # noqa: F811
    bridge.routes[f"POST {PREFIX}/flow-changes"] = (201, _envelope({"proposal_id": SEND}))
    item = {"producto": "taller", "flujo": "aviso", "tipo": "version", "definicion": {
        "dispara": {"fecha": {"el": "2027-02-02T19:00", "zona": "America/Bogota"}}}}
    params = {"items": [item], "base": {}, "purpose": "aviso del vivo"}
    _hear(plugin, "Sale el 02/02 a las 21:00 de Colombia. ¿Está bien?", "sí")
    assert json.loads(plugin["tools"].propose_flow_change(params, session_id=SESSION))["error"] == "hora_no_mostrada"
    _hear(plugin, "Sale el 02/02 a las 19:00 de Colombia. ¿Está bien?", "sí")
    assert "19:00 de Colombia" in json.loads(plugin["tools"].propose_flow_change(params, session_id=SESSION))["cuando"]["texto"]


def test_every_hour_a_tool_returns_comes_written_in_each_country(plugin) -> None:
    annotate = plugin["local_times"].annotate
    raw = json.dumps({"generated_at": "2026-12-23T10:00:00Z", "data": {"scheduled_at": "2026-12-23T22:00:00+00:00",
                                                                       "texto": "a las 2026-12-23T22:00:00Z"}})
    out = json.loads(annotate(tool_name="get_bulk_send", result=raw))
    assert out["horas"] == {"2026-12-23T22:00:00+00:00": "miércoles 23/12/2026, 19:00 de Argentina = 17:00 de Colombia "
                                                         "= 16:00 de Ciudad de México"}
    assert annotate(result=json.dumps(out)) is None and annotate(result="no es json 2026-12-23T22:00:00Z") is None


def test_the_schemas_never_ask_the_model_for_a_zoned_time(plugin) -> None:
    import re

    schemas = sys.modules[plugin["package"].__name__ + ".schemas"]
    text = json.dumps([v for v in vars(schemas).values() if isinstance(v, dict) and "parameters" in v], ensure_ascii=False)
    assert "ISO 8601" not in text and "con zona" not in text and not re.search(r"T[0-9:]{5,8}(Z|[+-][0-9]{2}:)", text)


@pytest.mark.parametrize(("earlier", "shown", "reply", "passes"), [
    # Charla real de prueba: el resumen dijo el día y las repreguntas ya no.
    (GOOD, "¿Confirmas las 16:00 de Argentina?", "sí", True),
    (GOOD, "¿Confirmas?", "sí", False),
    (GOOD, "¿Confirmas las 17:00 de Argentina?", "sí", False),
    (GOOD, "¿Confirmas mañana a las 16:00 de Argentina?", "sí", False),
    (GOOD, "¿Confirmas el 24 de diciembre a las 16:00 de Argentina?", "sí", False),
    ("Hola", "¿Confirmas el 23 de diciembre a las 16:00 de Argentina?", "sí", True),
    (GOOD, "¿Confirmas las 16:00 de Argentina?", "sí, pero el 24 de diciembre", False),
    ("Hola", "¿Confirmas las 16:00 de Argentina?", "sí", False),
])
def test_the_day_can_come_from_an_earlier_answer(plugin, earlier: str, shown: str, reply: str, passes: bool) -> None:
    times = plugin["local_times"]
    times.remember_turn(session_id=SESSION, user_message=reply, conversation_history=[
        {"role": "assistant", "content": earlier}, {"role": "user", "content": "¿seguro?"}, {"role": "assistant", "content": shown}])
    moment = datetime(2026, 12, 23, 19, tzinfo=UTC)
    refused = times.unseen(shown, reply, [(moment, "America/Argentina/Buenos_Aires")], earlier=times.earlier_in(SESSION))
    assert (refused is None) is passes


@pytest.mark.parametrize(("text", "expected"), [
    # Chile cambia la hora el 3 de abril: lo que vale hoy no vale ese día, y al revés.
    ("El 10 de abril de 2027 a las 10:00 de Chile = 09:00 de Colombia", None),
    ("Sale 10:00 de Chile = 09:00 de Colombia, el 10 de abril de 2027", None),
    ("El 10/04/2027 a las 10:00 de Chile = 08:00 de Colombia",
     "El 10/04/2027 a las 10:00 de Chile = 09:00 de Colombia"),
    ("Hoy 23/12, 10:00 de Chile = 09:00 de Colombia", "Hoy 23/12, 10:00 de Chile = 08:00 de Colombia"),
])
def test_the_correction_uses_the_day_of_the_text(plugin, text: str, expected: str | None) -> None:
    assert plugin["local_times"].correct_reply(response_text=text, session_id="otra") == expected


def test_a_template_yes_is_checked_against_the_corrected_text(plugin) -> None:
    wrong = "El texto: «Clase hoy 16:00 de Argentina (21:00 de Colombia)». ¿La mando?"
    _hear(plugin, wrong, "sí")
    assert plugin["template_confirmation"]._turn(SESSION).shown == wrong.replace("21:00", "14:00")
