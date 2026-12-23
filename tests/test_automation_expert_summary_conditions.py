"""DAN-274: el resumen trae las condiciones del envío, sin voseo, y menos rechazos de formato."""

from __future__ import annotations

import json

import pytest

from test_automation_expert_change_plugin import _load_plugin
from test_automation_expert_profile_package import _load_plugin as _load_read_plugin

SESSION = "s-dan274"
WELCOME = {"producto": "taller", "flujo": "bienvenida_taller", "tipo": "nuevo", "prender": "cohorte",
           "definicion": {"dispara": {"evento": "compra"}, "entra": {"permiso": "compra"},
                          "pasos": [{"plantilla": "marca_bienvenida_01"}]}}


def _modules():
    name = _load_plugin().__name__
    import sys
    return {key: sys.modules[f"{name}.{key}"]
            for key in ("tools", "payload_shapes", "send_conditions", "template_confirmation")}


def _treatment():
    import sys
    return sys.modules[_load_read_plugin().__name__ + ".treatment"]


def _heard(confirmation, shown: str) -> None:
    confirmation.remember_turn(session_id=SESSION, user_message="sí", sender_id="U1",
                               conversation_history=[{"role": "assistant", "content": shown}])


def _propose(tools, **extra):
    params = {"items": [WELCOME], "base": {}, "purpose": "bienvenida", **extra}
    return json.loads(tools.propose_flow_change(params, session_id=SESSION))


def test_the_summary_conditions_come_ready_from_the_definition_and_nothing_is_saved() -> None:
    result = _propose(_modules()["tools"], solo_resumen=True)
    assert result["conditions_text"] == ("• El mensaje sale una sola vez por persona: no se repite.\n"
                                         "• Si no sale en 24 horas, ya no se envía.")


def test_a_new_flow_is_not_saved_until_the_person_read_the_conditions(monkeypatch: pytest.MonkeyPatch) -> None:
    modules = _modules()
    tools, calls = modules["tools"], []
    monkeypatch.setattr(tools, "_request", lambda method, path, body=None, **kw: calls.append(path) or {"data": {}})
    monkeypatch.setattr(tools, "_requested_by", lambda: {"slack_user": "U01TESTUSER"})
    _heard(modules["template_confirmation"], "Te cuento: le llega la bienvenida al comprar. ¿Está bien así?")
    refused = _propose(tools)
    assert refused["error"] == "summary_conditions_not_shown" and calls == []
    _heard(modules["template_confirmation"],
           "Resumen:\n" + refused["conditions_text"].replace("Si no sale", "Si por algún problema *no sale*"))
    assert _propose(tools) == {"data": {}} and len(calls) == 1


@pytest.mark.parametrize("definition, expected", [
    ({"dispara": {"evento": "carrito"}, "pasos": [{"plantilla": "a"}]},
     ["El mensaje sale cada vez que a la persona le vuelve a pasar: se repite.",
      "Si no sale en 24 horas, ya no se envía."]),
    ({"dispara": {"evento": "carrito"}, "termina": {"vence": "7d"},
      "topes": {"repeticion": {"una_por": "persona", "otra_despues_de": "30d"}},
      "pasos": [{"plantilla": "a"}, {"esperar": "24h"}, {"plantilla": "b"}]},
     ["La secuencia arranca como mucho una vez por persona cada 30 días.",
      "Lo que no haya salido 7 días después del primer disparo ya no se envía."]),
    ({"dispara": {"evento": "compra"}, "pasos": [{"etiquetar": "cliente"}]}, []),
])
def test_the_conditions_say_what_this_flow_does(definition, expected) -> None:
    conditions = _modules()["send_conditions"]
    found = conditions.for_items([{"tipo": "nuevo", "definicion": definition}])
    assert [line for line, _ in found] == expected
    assert not found or not conditions.missing(conditions.text(found), found)


def test_campaign_values_written_almost_right_are_fixed_without_loss() -> None:
    fixed = _modules()["payload_shapes"].campaign({
        "macro_etiqueta": "41", "entrada_por_etiqueta": True, "palabras_clave": "taller",
        "no_confirmado": [],
        "oferta": {"precio": 10, "cupon": None, "medios": "tarjeta o PayPal"},
    })
    assert fixed == {"macro_etiqueta": 41, "entra_por_etiqueta": True, "palabras_clave": ["taller"],
                     "oferta": {"precio": "10", "medios": ["tarjeta o PayPal"]}}


def test_misplaced_flow_keys_go_to_their_level() -> None:
    ok = {"quien": "el equipo", "medio": "checkout", "fecha": "2026-12-17"}
    [item] = _modules()["payload_shapes"].flow_items([{
        "producto": "taller", "flow": "bienvenida", "tipo": "nuevo",
        "definicion": {"ok_del_cliente": ok, "repeticion": {"una_por": "persona"},
                       "pasos": [{"plantilla": {"a_crear": "marca_x_01", "idioma": "es_MX"}},
                                 {"plantilla": {"a_crear": "marca_y_01"}}]},
    }], lambda: "es_MX")
    assert item["flujo"] == "bienvenida" and item["ok_del_cliente"] == ok
    assert item["definicion"] == {
        "producto": "taller", "topes": {"repeticion": {"una_por": "persona"}},
        "pasos": [{"plantilla": {"a_crear": "marca_x_01"}, "idioma": "es_MX"},
                  {"plantilla": {"a_crear": "marca_y_01"}, "idioma": "es_MX"}]}


def _answer(treatment, written: str, reply: str) -> str | None:
    treatment.remember_treatment(session_id=SESSION, user_message=written, conversation_history=[])
    return treatment.without_voseo(session_id=SESSION, response_text=reply)


def test_who_does_not_use_voseo_does_not_get_it() -> None:
    reply = ("Todavía no lo sabés. ¿Querés que sume a alguien? Pasame su número; con vos lo veo.\n"
             "> Si querés, escribinos.\n¿Confirmás? El botón dice «Mirá aquí» y estarás al tanto.")
    assert _answer(_treatment(), "Hola, necesito que les llegue la bienvenida", reply) == (
        "Todavía no lo sabes. ¿Quieres que sume a alguien? Pásame su número; contigo lo veo.\n"
        "> Si querés, escribinos.\n¿Confirmas? El botón dice «Mirá aquí» y estarás al tanto.")


def test_who_uses_voseo_keeps_it() -> None:
    assert _answer(_treatment(), "che, ¿lo podés armar?", "¿Querés que arme esto?") is None
