"""El plugin de cambios del Automation Expert (flow-change-cycle-v1, «Las rutas y las herramientas»).

El cliente se prueba contra un bridge falso de verdad: un servidor HTTP local que contesta con la
forma de las rutas de src/bridge/flow_change_api.py y anota lo que recibe. Fuera de Hermes, el
contexto de la sesion sale del entorno (HERMES_SESSION_PLATFORM y HERMES_SESSION_USER_ID).
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import sys
import threading
from types import ModuleType, SimpleNamespace
from typing import Any, Iterator

import pytest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "profiles" / "automation-expert" / "plugins" / "automation-expert-change"
TOKEN = "c" * 40
PROPOSAL = "5d0c2b9e-1f3a-4b6c-8d7e-9f0a1b2c3d4e"
FLOW = "00000001-0000-4000-8000-0000000a7701"
PREFIX = "/internal/automation-expert/v1"
TOOLS = ["get_flow_definitions", "propose_flow_change", "validate_flow_change", "get_flow_change",
         # Ciclo 1.10.0 (E-208): las dos lecturas del catalogo y de las propuestas.
         "list_flow_changes", "list_templates",
         # template-request-v1 (E-356, F-146 parte 5): guardan y validan, ninguna manda a Meta.
         "propose_template", "validate_template", "list_template_requests", "get_template_request",
         # DAN-269: la manda un aprobador desde el chat; no le escribe a nadie.
         "submit_template_to_meta", "check_template_in_meta",
         # automation-expert-chatwoot-v1 (E-256, F-143): la herramienta acotada de Chatwoot.
         "list_chatwoot_labels", "create_chatwoot_label", "add_chatwoot_label_to_conversation",
         "list_chatwoot_macros",
         # agent-campaigns-v1 (E-355): armar una campana. Publicarla es de la pagina.
         "create_chatwoot_label_macro", "preview_campaign", "propose_campaign", "validate_campaign",
         "get_campaign", "list_campaigns",
         # E-465: el link de la pagina de aprobacion, sin propuesta.
         "get_approval_page",
         # E-486 (8d): sumar a alguien al grupo de prueba; solo agrega.
         "add_to_test_group",
         # Encargo 6 del masivo: el borrador y su lectura; confirmar, arrancar y frenar son de la pagina.
         "propose_bulk_send", "get_bulk_send", "list_bulk_sends",
         # 5.4 (agent-global-pause-v1): pausar al agente comercial; frenar no manda nada.
         "pausar_agente", "reanudar_agente", "estado_pausa",
         # 5.3 de Z1: la instruccion temporal; aprobarla y retirarla son de la pagina.
         "preview_temporary_instruction", "propose_temporary_instruction", "get_temporary_instruction",
         "list_temporary_instructions",
         # 1.3 (contact-export-v1): pedir una exportacion y leerla; el CSV lo baja un aprobador en la pagina.
         "export_contacts", "get_contact_export",
         # keyword-rules-v1 (Z1 3.9): la regla de palabra clave; publicarla es de la pagina.
         "preview_keyword_rule", "propose_keyword_rule", "get_keyword_rule", "list_keyword_rules",
         # 4.9 (agent-campaign-judge-v1): pedir el control de calidad de una campana y leerlo.
         "judge_campaign", "get_campaign_judge", "try_campaign_conversation", "get_campaign_conversation",
         # live-knowledge-v1 (5.5): el conocimiento; publicarlo y volver al archivo son de la pagina.
         "get_knowledge", "preview_knowledge_change", "propose_knowledge_change",
         "get_knowledge_change", "list_knowledge_changes",
         "propose_offer", "validate_offer", "get_offer", "list_offers",
         "propose_template_media", "validate_template_media", "get_template_media", "list_template_media",
         # automation-expert-local-times-v1 (DAN-278): convierte una hora; no llama al bridge.
         "convertir_hora"]


def _load_plugin() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "automation_expert_change_plugin", PLUGIN / "__init__.py",
        submodule_search_locations=[str(PLUGIN)],
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _tools() -> ModuleType:
    return sys.modules[_load_plugin().__name__ + ".tools"]


def test_the_plugin_registers_its_tools_in_its_toolset_and_guards_the_profile() -> None:
    plugin = _load_plugin()
    tools: list[tuple[str, str]] = []
    hooks: dict[str, Any] = {}
    plugin.register(SimpleNamespace(
        profile_name="automation-expert",
        register_tool=lambda **kwargs: tools.append((kwargs["name"], kwargs["toolset"])),
        register_hook=lambda name, callback: hooks.__setitem__(name, callback),
    ))
    assert tools == [(name, "automation_expert_change") for name in TOOLS]
    assert hooks["pre_tool_call"](tool_name="propose_flow_change") is None
    other: dict[str, Any] = {}
    plugin.register(SimpleNamespace(profile_name="agente-comercial", register_tool=lambda **kwargs: None,
                                    register_hook=lambda name, callback: other.__setitem__(name, callback)))
    for name in TOOLS:
        assert other["pre_tool_call"](tool_name=name)["action"] == "block"
    assert other["pre_tool_call"](tool_name="list_flows") is None


def test_no_tool_approves_publishes_or_pauses() -> None:
    schemas = sys.modules[_load_plugin().__name__ + ".schemas"]
    names = {value["name"] for value in vars(schemas).values() if isinstance(value, dict) and "name" in value}
    assert names == set(TOOLS)
    assert not any(word in name for name in names for word in ("approve", "publish", "pause", "discard"))
    # La unica pausa es la del agente comercial (5.4, D4 del mapa Z1): no toca flujos, campanas ni masivos.
    assert {name for name in names if "paus" in name or "reanud" in name} == {
        "pausar_agente", "reanudar_agente", "estado_pausa"}
    # Ninguna borra, saca, ejecuta ni manda (F-143: lectura y creacion si, borrado no). «bulk_send» es el
    # sustantivo (el masivo, encargo 6): ninguna de sus tres lo manda, lo confirma, lo arranca ni lo frena.
    nouns = {name.replace("bulk_sends", "masivos").replace("bulk_send", "masivo") for name in names}
    assert not any(word in name for name in nouns for word in ("delete", "remove", "execute", "send"))
    assert not any(word in name for name in names for word in ("confirm", "start", "brake", "stop", "launch"))


class _Bridge(BaseHTTPRequestHandler):
    routes: dict[str, tuple[int, object]] = {}
    seen: list[dict[str, object]] = []

    def log_message(self, *args: object) -> None:  # noqa: D401 - silencio
        return

    def _answer(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode("utf-8") if length else ""
        type(self).seen.append({"method": self.command, "path": self.path, "body": body,
                                "authorization": self.headers.get("Authorization")})
        status, payload = type(self).routes.get(f"{self.command} {self.path}",
                                                (404, {"detail": "flow_change_not_found"}))
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = _answer
    do_POST = _answer


@pytest.fixture()
def bridge(monkeypatch: pytest.MonkeyPatch) -> Iterator[type[_Bridge]]:
    _Bridge.routes = {}
    _Bridge.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Bridge)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host = f"127.0.0.1:{server.server_address[1]}"
    monkeypatch.setenv("AUTOMATION_EXPERT_API_URL", f"http://{host}")
    monkeypatch.setenv("AUTOMATION_EXPERT_INTERNAL_HOST", host)
    monkeypatch.setenv("AUTOMATION_EXPERT_CHANGE_API_TOKEN", TOKEN)
    monkeypatch.setenv("HERMES_SESSION_PLATFORM", "slack")
    monkeypatch.setenv("HERMES_SESSION_USER_ID", "U0123456789")
    try:
        yield _Bridge
    finally:
        server.shutdown()


def _envelope(data: object, version: str = "1.3.0") -> dict[str, object]:
    return {"contract": "flow-change-cycle-v1", "contract_version": version, "data": data}


def _item() -> dict[str, object]:
    return {"producto": "att1", "flujo": "carrito", "flow_id": FLOW, "tipo": "version",
            "definicion": {"flujo": "carrito"}, "en_curso": "seguir"}


def test_the_definitions_go_through_with_the_change_token(bridge: type[_Bridge]) -> None:
    bridge.routes[f"GET {PREFIX}/flow-store"] = (200, _envelope({"flows": [{"flow_id": FLOW}]}))
    result = json.loads(_tools().get_flow_definitions({}))
    assert result["data"]["flows"] == [{"flow_id": FLOW}]
    assert bridge.seen[0]["authorization"] == f"Bearer {TOKEN}"


def test_who_asks_comes_from_the_slack_session_never_from_the_model(bridge: type[_Bridge]) -> None:
    bridge.routes[f"POST {PREFIX}/flow-changes"] = (201, _envelope({"proposal_id": PROPOSAL, "revision": 1}))
    params = {"items": [_item()], "base": {FLOW: {"active_version": 1}}, "purpose": " A2 a las 2 h ",
              "requested_by": {"slack_user": "UOTRAPERSONA"}}
    result = json.loads(_tools().propose_flow_change(params))
    assert result["data"]["proposal_id"] == PROPOSAL
    sent = json.loads(str(bridge.seen[0]["body"]))
    assert sent["requested_by"] == {"slack_user": "U0123456789"}
    assert sent["purpose"] == "A2 a las 2 h"
    assert set(sent) == {"items", "base", "purpose", "requested_by"}


@pytest.mark.parametrize("platform,user", [("cli", "U0123456789"), ("slack", ""), ("slack", "dan")])
def test_outside_a_slack_session_nothing_is_proposed(bridge: type[_Bridge], monkeypatch: pytest.MonkeyPatch,
                                                     platform: str, user: str) -> None:
    monkeypatch.setenv("HERMES_SESSION_PLATFORM", platform)
    monkeypatch.setenv("HERMES_SESSION_USER_ID", user)
    tools = _tools()
    params = {"items": [_item()], "base": {}, "purpose": "x"}
    assert json.loads(tools.propose_flow_change(params)) == {"error": "requested_by_unavailable"}
    assert json.loads(tools.validate_flow_change({"proposal_id": PROPOSAL, "revision": 1})) == {
        "error": "requested_by_unavailable"}
    assert bridge.seen == []


@pytest.mark.parametrize("params,error", [
    ({"items": [], "base": {}, "purpose": "que le escriba al 55 1234 5678"}, "identifier_not_allowed"),
    ({"items": [], "base": {}, "purpose": "avisarle a ana@example.test"}, "identifier_not_allowed"),
    ({"items": [], "base": {}, "purpose": "  "}, "invalid_body"),
    ({"items": [], "base": {}, "purpose": "x", "proposal_id": PROPOSAL}, "invalid_body"),
    ({"items": [], "base": {}, "purpose": "x", "proposal_id": "no-es-uuid", "revision": 1}, "invalid_body"),
])
def test_bad_proposals_never_reach_the_network(bridge: type[_Bridge], params: dict[str, object], error: str) -> None:
    assert json.loads(_tools().propose_flow_change(params)) == {"error": error}
    assert bridge.seen == []


def test_a_blocked_draft_comes_back_with_its_blocks(bridge: type[_Bridge]) -> None:
    blocks = [{"code": "flow_change_stale_base", "flow_id": FLOW}]
    bridge.routes[f"POST {PREFIX}/flow-changes"] = (
        422, {"detail": "flow_change_draft_blocked", "data": {"blocks": blocks, "warnings": []}})
    result = json.loads(_tools().propose_flow_change({"items": [_item()], "base": {}, "purpose": "x"}))
    assert result == {"error": "flow_change_draft_blocked", "blocks": blocks, "warnings": []}


def test_a_request_that_does_not_close_comes_back_with_its_reason(bridge: type[_Bridge]) -> None:
    # La forma que contesta el bridge desde el 22/10 (flow-change-cycle-v1 1.6.0).
    reason = {"field": "items", "code": "keys_invalid", "item": 0, "missing": ["flujo"], "extra": ["flow_key"]}
    bridge.routes[f"POST {PREFIX}/flow-changes"] = (422, {"detail": "flow_change_items_invalid", "reason": reason})
    result = json.loads(_tools().propose_flow_change({"items": [_item()], "base": {}, "purpose": "x"}))
    assert result == {"error": "flow_change_items_invalid", "reason": reason}
    # Lo que no tiene la forma cerrada no pasa: un texto largo, un numero, una clave con espacios.
    bridge.routes[f"POST {PREFIX}/flow-changes"] = (422, {"detail": "invalid_body", "reason": {
        "field": "requested_by por Ana 5512345678", "item": "0", "extra": ["Ana 5512345678", "version"]}})
    result = json.loads(_tools().propose_flow_change({"items": [_item()], "base": {}, "purpose": "x"}))
    assert result == {"error": "invalid_body", "reason": {"extra": ["version"]}}
    bridge.routes[f"POST {PREFIX}/flow-changes"] = (422, {"detail": "invalid_body", "reason": "texto libre"})
    assert json.loads(_tools().propose_flow_change({"items": [_item()], "base": {}, "purpose": "x"})) == {
        "error": "invalid_body"}


def test_validate_and_read_send_only_what_they_need(bridge: type[_Bridge]) -> None:
    bridge.routes[f"POST {PREFIX}/flow-changes/{PROPOSAL}/validate"] = (200, _envelope({"preview": {}}))
    bridge.routes[f"GET {PREFIX}/flow-changes/{PROPOSAL}"] = (200, _envelope({"status": "validada"}))
    tools = _tools()
    assert json.loads(tools.validate_flow_change({"proposal_id": PROPOSAL, "revision": 2}))["data"] == {"preview": {}}
    assert json.loads(str(bridge.seen[0]["body"])) == {"revision": 2, "requested_by": {"slack_user": "U0123456789"}}
    assert json.loads(tools.get_flow_change({"proposal_id": PROPOSAL}))["data"] == {"status": "validada"}
    assert json.loads(tools.get_flow_change({"proposal_id": "x"})) == {"error": "invalid_proposal_id"}
    assert json.loads(tools.validate_flow_change({"proposal_id": PROPOSAL, "revision": "2"})) == {"error": "invalid_body"}


def test_errors_map_to_closed_codes(bridge: type[_Bridge], monkeypatch: pytest.MonkeyPatch) -> None:
    tools = _tools()
    route = f"GET {PREFIX}/flow-changes/{PROPOSAL}"
    bridge.routes[route] = (409, {"detail": "flow_change_revision_mismatch"})
    assert json.loads(tools.get_flow_change({"proposal_id": PROPOSAL})) == {"error": "flow_change_revision_mismatch"}
    # Un detalle que no es un codigo cerrado no pasa tal cual.
    bridge.routes[route] = (500, {"detail": "Traceback 5512345678"})
    assert json.loads(tools.get_flow_change({"proposal_id": PROPOSAL})) == {"error": "automation_expert_change_unavailable"}
    bridge.routes[route] = (401, {"detail": "otra cosa"})
    assert json.loads(tools.get_flow_change({"proposal_id": PROPOSAL})) == {
        "error": "automation_expert_change_authentication_required"}
    bridge.routes[route] = (200, _envelope({}, version="2.0.0"))
    assert json.loads(tools.get_flow_change({"proposal_id": PROPOSAL})) == {
        "error": "automation_expert_change_contract_unsupported"}
    # Sin su propia clave, o con la de lectura sola, no sale nada.
    monkeypatch.setenv("AUTOMATION_EXPERT_CHANGE_API_TOKEN", "corta")
    seen = len(bridge.seen)
    assert json.loads(tools.get_flow_definitions({})) == {"error": "automation_expert_change_api_token_invalid"}
    assert len(bridge.seen) == seen


# ------------------------------------------------------------------- ciclo 1.10.0 (E-208, M16 P6 y P7)


def test_list_flow_changes_asks_open_ones_by_default_and_validates_before_the_network(
        bridge: type[_Bridge]) -> None:
    bridge.routes[f"GET {PREFIX}/flow-changes?estado=abiertas&limit=20"] = (
        200, _envelope({"estado": "abiertas", "proposals": [{"proposal_id": PROPOSAL}], "open": 1}))
    bridge.routes[f"GET {PREFIX}/flow-changes?estado=todas&limit=50"] = (
        200, _envelope({"estado": "todas", "proposals": []}))
    tools = _tools()
    assert json.loads(tools.list_flow_changes({}))["data"]["proposals"] == [{"proposal_id": PROPOSAL}]
    assert json.loads(tools.list_flow_changes({"estado": "todas", "limit": 50}))["data"]["estado"] == "todas"
    assert bridge.seen[0]["authorization"] == f"Bearer {TOKEN}" and bridge.seen[0]["method"] == "GET"
    seen = len(bridge.seen)
    for params in ({"estado": "cerradas"}, {"limit": 0}, {"limit": 51}, {"limit": "5"}, {"limit": True}):
        assert json.loads(tools.list_flow_changes(params)) == {"error": "invalid_query"}
    assert len(bridge.seen) == seen
    bridge.routes[f"GET {PREFIX}/flow-changes?estado=abiertas&limit=20"] = (422, {"detail": "invalid_query"})
    assert json.loads(tools.list_flow_changes({})) == {"error": "invalid_query"}


def test_list_templates_reads_the_catalog_route(bridge: type[_Bridge]) -> None:
    bridge.routes[f"GET {PREFIX}/templates"] = (200, _envelope({"templates": [{"nombre": "x"}], "total": 1}))
    result = json.loads(_tools().list_templates({}))
    assert result["data"]["templates"] == [{"nombre": "x"}]
    assert bridge.seen[0]["path"] == f"{PREFIX}/templates"
    bridge.routes[f"GET {PREFIX}/templates"] = (503, {"detail": "template_catalog_unavailable"})
    assert json.loads(_tools().list_templates({})) == {"error": "template_catalog_unavailable"}


# ----------------------------------------------------------------- Chatwoot (automation-expert-chatwoot-v1)


CHATWOOT = f"{PREFIX}/chatwoot"


def _cw(data: object) -> dict[str, object]:
    return {"contract": "automation-expert-chatwoot-v1", "contract_version": "1.0.0", "data": data}


def test_the_chatwoot_reads_go_to_their_routes_with_the_change_token(bridge: type[_Bridge]) -> None:
    bridge.routes[f"GET {CHATWOOT}/labels"] = (200, _cw({"labels": [{"title": "cliente"}]}))
    bridge.routes[f"GET {CHATWOOT}/macros"] = (200, _cw({"macros": [{"id": 12}]}))
    tools = _tools()
    assert json.loads(tools.list_chatwoot_labels({}))["data"]["labels"] == [{"title": "cliente"}]
    assert json.loads(tools.list_chatwoot_macros({}))["data"]["macros"] == [{"id": 12}]
    assert [seen["path"] for seen in bridge.seen] == [f"{CHATWOOT}/labels", f"{CHATWOOT}/macros"]
    assert all(seen["authorization"] == f"Bearer {TOKEN}" for seen in bridge.seen)


def test_creating_a_label_sends_who_asks_from_the_session(bridge: type[_Bridge]) -> None:
    bridge.routes[f"POST {CHATWOOT}/labels"] = (201, _cw({"created": True, "label": {"title": "cliente"}}))
    result = json.loads(_tools().create_chatwoot_label({"title": " Cliente ", "description": "Compro",
                                                         "color": "#1f93ff"}))
    assert result["data"]["created"] is True
    assert json.loads(str(bridge.seen[0]["body"])) == {"title": "cliente", "description": "Compro",
                                                       "color": "#1f93ff", "requested_by": {"slack_user": "U0123456789"}}


def test_adding_a_label_goes_to_the_conversation_route(bridge: type[_Bridge]) -> None:
    bridge.routes[f"POST {CHATWOOT}/conversations/50/labels"] = (200, _cw({"changed": True}))
    result = json.loads(_tools().add_chatwoot_label_to_conversation({"conversation_id": 50, "label": "cliente"}))
    assert result["data"]["changed"] is True
    assert json.loads(str(bridge.seen[0]["body"])) == {"label": "cliente",
                                                       "requested_by": {"slack_user": "U0123456789"}}


@pytest.mark.parametrize(("tool", "params", "code"), [
    ("create_chatwoot_label", {"title": "automation_paused"}, "chatwoot_label_reserved"),
    ("create_chatwoot_label", {"title": "con espacio"}, "invalid_body"),
    ("create_chatwoot_label", {"title": 5}, "invalid_body"),
    ("create_chatwoot_label", {"title": "cliente", "description": "a ana@example.org"}, "identifier_not_allowed"),
    ("add_chatwoot_label_to_conversation", {"conversation_id": "50", "label": "cliente"}, "invalid_body"),
    ("add_chatwoot_label_to_conversation", {"conversation_id": 0, "label": "cliente"}, "invalid_body"),
    ("add_chatwoot_label_to_conversation", {"conversation_id": True, "label": "cliente"}, "invalid_body"),
    ("add_chatwoot_label_to_conversation", {"conversation_id": 50, "label": "automation_opted_out"},
     "chatwoot_label_reserved"),
])
def test_the_chatwoot_writes_check_before_the_network(bridge: type[_Bridge], tool: str, params: dict,
                                                      code: str) -> None:
    assert json.loads(getattr(_tools(), tool)(params)) == {"error": code}
    assert bridge.seen == []


def test_outside_slack_the_chatwoot_writes_do_not_go(bridge: type[_Bridge], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HERMES_SESSION_PLATFORM", "cli")
    tools = _tools()
    assert json.loads(tools.create_chatwoot_label({"title": "cliente"})) == {"error": "requested_by_unavailable"}
    assert json.loads(tools.add_chatwoot_label_to_conversation({"conversation_id": 50, "label": "cliente"})) == {
        "error": "requested_by_unavailable"}
    assert bridge.seen == []


def test_a_bridge_without_the_flag_says_the_tool_is_not_on(bridge: type[_Bridge]) -> None:
    # Sin AUTOMATION_EXPERT_CHATWOOT_ENABLED la ruta no existe: FastAPI contesta su 404 generico.
    bridge.routes[f"GET {CHATWOOT}/labels"] = (404, {"detail": "Not Found"})
    assert json.loads(_tools().list_chatwoot_labels({})) == {"error": "chatwoot_tool_not_enabled"}
    # El mismo 404 en una ruta de cambio sigue siendo «no disponible», como antes.
    bridge.routes[f"GET {PREFIX}/flow-store"] = (404, {"detail": "Not Found"})
    assert json.loads(_tools().get_flow_definitions({})) == {"error": "automation_expert_change_unavailable"}


@pytest.mark.parametrize("code", ["chatwoot_delete_not_allowed", "chatwoot_call_not_allowed",
                                  "chatwoot_conversation_not_found", "chatwoot_label_not_found",
                                  "chatwoot_tool_unavailable"])
def test_the_closed_codes_of_the_chatwoot_routes_come_back_as_they_are(bridge: type[_Bridge], code: str) -> None:
    bridge.routes[f"POST {CHATWOOT}/conversations/50/labels"] = (404, {"detail": code})
    result = json.loads(_tools().add_chatwoot_label_to_conversation({"conversation_id": 50, "label": "cliente"}))
    assert result == {"error": code}


# ----------------------------------------------------------------- plantillas (template-request-v1, F-146 parte 5)


REQUEST = "7a1c2b9e-1f3a-4b6c-8d7e-9f0a1b2c3d4f"


def _tpl(data: object) -> dict[str, object]:
    return {"contract": "template-request-v1", "contract_version": "1.1.0", "data": data}


def _template() -> dict[str, object]:
    return {"nombre": "att1_comunidad_01", "idioma": "es_MX", "categoria": "UTILITY",
            "cuerpo": "Hola {{nombre}}, te esperamos en la comunidad de {{producto}}. Entrá con el botón."}


def test_proposing_a_template_sends_who_asks_from_the_session_and_its_flow(bridge: type[_Bridge]) -> None:
    bridge.routes[f"POST {PREFIX}/template-requests"] = (201, _tpl({"request_id": REQUEST, "revision": 1}))
    for_flow = {"proposal_id": PROPOSAL, "step": "/items/0/definicion/pasos/0"}
    out = json.loads(_tools().propose_template({"template": _template(), "purpose": " la comunidad ", "for_flow": for_flow}))
    assert out["data"]["request_id"] == REQUEST
    sent = json.loads(bridge.seen[0]["body"])
    assert sent == {"template": _template(), "purpose": "la comunidad", "for_flow": for_flow,
                    "requested_by": {"slack_user": "U0123456789"}}
    assert bridge.seen[0]["authorization"] == f"Bearer {TOKEN}"


def test_proposing_a_template_keeps_the_slack_thread_of_this_conversation(
    bridge: type[_Bridge], monkeypatch: pytest.MonkeyPatch,
) -> None:
    bridge.routes[f"POST {PREFIX}/template-requests"] = (201, _tpl({"request_id": REQUEST, "revision": 1}))
    monkeypatch.setenv("HERMES_SESSION_CHAT_ID", "D0123456789")
    monkeypatch.setenv("HERMES_SESSION_THREAD_ID", "1762700000.123456")
    # Lo que diga el modelo no cuenta: sale de la sesion.
    _tools().propose_template({"template": _template(), "purpose": "x", "slack_thread": {"channel": "C0OTROCANAL"}})
    assert json.loads(bridge.seen[0]["body"])["slack_thread"] == {"channel": "D0123456789",
                                                                  "thread_ts": "1762700000.123456"}


@pytest.mark.parametrize(("chat", "thread", "expected"), [
    ("D0123456789", "", {"channel": "D0123456789", "thread_ts": None}),
    ("D0123456789", "no-es-un-ts", {"channel": "D0123456789", "thread_ts": None}),
    ("", "1762700000.123456", None),
    ("no-es-canal", "", None),
])
def test_a_session_without_a_valid_channel_sends_no_thread(
    bridge: type[_Bridge], monkeypatch: pytest.MonkeyPatch, chat: str, thread: str, expected: object,
) -> None:
    bridge.routes[f"POST {PREFIX}/template-requests"] = (201, _tpl({"request_id": REQUEST, "revision": 1}))
    monkeypatch.setenv("HERMES_SESSION_CHAT_ID", chat)
    monkeypatch.setenv("HERMES_SESSION_THREAD_ID", thread)
    _tools().propose_template({"template": _template(), "purpose": "x"})
    assert json.loads(bridge.seen[0]["body"]).get("slack_thread") == expected


def test_redoing_a_template_draft_needs_its_id_and_revision(bridge: type[_Bridge]) -> None:
    bridge.routes[f"POST {PREFIX}/template-requests"] = (201, _tpl({"request_id": REQUEST, "revision": 2}))
    _tools().propose_template({"template": _template(), "purpose": "x", "request_id": REQUEST, "revision": 1})
    sent = json.loads(bridge.seen[0]["body"])
    assert (sent["request_id"], sent["revision"]) == (REQUEST, 1)
    bridge.seen.clear()
    assert json.loads(_tools().propose_template({"template": _template(), "purpose": "x", "revision": 1})) == {
        "error": "invalid_body"}
    assert bridge.seen == []


@pytest.mark.parametrize(("params", "error"), [
    ({"template": {}}, "invalid_body"),
    ({"template": {}, "purpose": "  "}, "invalid_body"),
    ({"template": {}, "purpose": "pedido de ana@mail.com"}, "identifier_not_allowed"),
])
def test_a_bad_template_purpose_never_reaches_the_network(bridge: type[_Bridge], params: dict[str, object],
                                                          error: str) -> None:
    assert json.loads(_tools().propose_template(params)) == {"error": error}
    assert bridge.seen == []


def test_a_blocked_template_comes_back_with_its_blocks(bridge: type[_Bridge]) -> None:
    blocks = [{"code": "template_marketing_without_opt_out", "path": "/botones", "reason": "..."}]
    bridge.routes[f"POST {PREFIX}/template-requests"] = (422, {
        "detail": "template_request_draft_blocked", **_tpl({"blocks": blocks, "warnings": []})})
    out = json.loads(_tools().propose_template({"template": _template(), "purpose": "x"}))
    assert out == {"error": "template_request_draft_blocked", "blocks": blocks, "warnings": []}


def test_a_template_that_does_not_close_says_which_field(bridge: type[_Bridge]) -> None:
    bridge.routes[f"POST {PREFIX}/template-requests"] = (422, {
        "detail": "template_request_invalid", "reason": {"field": "template.botones.0", "problem": "keys"}})
    out = json.loads(_tools().propose_template({"template": _template(), "purpose": "x"}))
    assert out == {"error": "template_request_invalid", "reason": {"field": "template.botones.0", "problem": "keys"}}


def test_without_the_flag_the_template_tools_say_it_is_not_on(bridge: type[_Bridge]) -> None:
    # Sin META_TEMPLATES_ENABLED las rutas no existen: el 404 generico de FastAPI.
    bridge.routes[f"GET {PREFIX}/template-requests?estado=todas&limit=20"] = (404, {"detail": "Not Found"})
    assert json.loads(_tools().list_template_requests({"estado": "todas"})) == {
        "error": "template_requests_not_enabled"}
    bridge.routes[f"POST {PREFIX}/template-requests"] = (404, {"detail": "Not Found"})
    assert json.loads(_tools().propose_template({"template": _template(), "purpose": "x"})) == {
        "error": "template_requests_not_enabled"}


def test_the_template_reads_check_before_the_network(bridge: type[_Bridge]) -> None:
    assert json.loads(_tools().get_template_request({"request_id": "x"})) == {"error": "invalid_request_id"}
    assert json.loads(_tools().list_template_requests({"estado": "otra"})) == {"error": "invalid_query"}
    assert json.loads(_tools().list_template_requests({"limit": 0})) == {"error": "invalid_query"}
    assert json.loads(_tools().validate_template({"request_id": REQUEST})) == {"error": "invalid_body"}
    assert bridge.seen == []


def test_reading_a_request_and_its_not_found_are_closed(bridge: type[_Bridge]) -> None:
    bridge.routes[f"GET {PREFIX}/template-requests/{REQUEST}"] = (200, _tpl({"request_id": REQUEST}))
    assert json.loads(_tools().get_template_request({"request_id": REQUEST}))["data"]["request_id"] == REQUEST
    bridge.routes[f"GET {PREFIX}/template-requests/{REQUEST}"] = (404, {"detail": "meta_template_request_not_found"})
    assert json.loads(_tools().get_template_request({"request_id": REQUEST})) == {
        "error": "meta_template_request_not_found"}


@pytest.mark.parametrize("code", ["meta_template_open_limit", "meta_template_name_taken",
                                  "meta_template_revision_mismatch", "meta_template_not_draft"])
def test_the_closed_codes_of_the_template_routes_come_back_as_they_are(bridge: type[_Bridge], code: str) -> None:
    bridge.routes[f"POST {PREFIX}/template-requests"] = (409, {"detail": code})
    assert json.loads(_tools().propose_template({"template": _template(), "purpose": "x"})) == {"error": code}


def test_the_template_tools_have_no_route_to_meta_nor_to_the_page() -> None:
    source = (PLUGIN / "tools.py").read_text(encoding="utf-8")
    assert "graph.facebook.com" not in source
    assert "/send" not in source and "/discard" not in source


# ------------------------------------------------------------- las campanas (E-355)


def test_a_bridge_without_the_campaigns_says_so_before_anything_is_created(bridge: type[_Bridge]) -> None:
    # Sin AGENT_CAMPAIGNS_ENABLED las rutas no existen: FastAPI contesta su 404 generico.
    bridge.routes[f"GET {PREFIX}/campaigns?estado=abiertas"] = (404, {"detail": "Not Found"})
    assert json.loads(_tools().list_campaigns({})) == {"error": "campaigns_not_enabled"}
    bridge.routes[f"POST {CHATWOOT}/macros"] = (405, {"detail": "Method Not Allowed"})
    assert json.loads(_tools().create_chatwoot_label_macro({"label": "promo"})) == {"error": "chatwoot_tool_not_enabled"}
    # La campana que no existe, con la ruta prendida, sigue siendo su codigo.
    bridge.routes[f"GET {PREFIX}/campaigns/{PROPOSAL}"] = (404, {"detail": "agent_campaign_not_found"})
    assert json.loads(_tools().get_campaign({"campaign_id": PROPOSAL})) == {"error": "agent_campaign_not_found"}


def test_the_campaign_tools_go_to_their_routes_with_who_asks_from_the_session(bridge: type[_Bridge]) -> None:
    tools = _tools()
    def respond(status: int, data: dict[str, object]) -> tuple[int, object]:
        return status, {"contract": "agent-campaigns-v1", "contract_version": "1.0.0", "data": data}

    bridge.routes[f"POST {PREFIX}/campaigns/preview"] = respond(200, {"ok": True})
    bridge.routes[f"POST {PREFIX}/campaigns"] = respond(201, {"campaign_id": PROPOSAL})
    bridge.routes[f"POST {PREFIX}/campaigns/{PROPOSAL}/validate"] = respond(200, {"status": "validada"})
    assert json.loads(tools.preview_campaign({"campaign": {"clave": "x"}}))["data"]["ok"] is True
    assert json.loads(tools.propose_campaign({"campaign": {"clave": "x"}, "purpose": "Black November"}))["data"]["campaign_id"] == PROPOSAL
    assert json.loads(str(bridge.seen[-1]["body"]))["requested_by"] == {"slack_user": "U0123456789"}
    assert json.loads(tools.validate_campaign({"campaign_id": PROPOSAL, "revision": 1}))["data"]["status"] == "validada"


def test_a_campaign_without_its_label_entry_says_what_happens_in_each_case(bridge: type[_Bridge]) -> None:
    tools = _tools()
    refused = (422, {"detail": "campaign_invalid", "reason": {"field": "entra_por_etiqueta", "problem": "say_true_or_false"}})
    other = (422, {"detail": "campaign_invalid", "reason": {"field": "hasta", "problem": "required"}})
    for route, call in (("campaigns/preview", tools.preview_campaign), ("campaigns", tools.propose_campaign)):
        bridge.routes[f"POST {PREFIX}/{route}"] = refused
        out = json.loads(call({"campaign": {"clave": "x"}, "purpose": "El taller"}))
        assert out["reason"]["problem"] == "say_true_or_false"
        assert "les sigue contestando" in out["note"] and "deja de contestarles" in out["note"]
        bridge.routes[f"POST {PREFIX}/{route}"] = other
        assert "note" not in json.loads(call({"campaign": {"clave": "x"}, "purpose": "El taller"}))


def test_the_keyword_rule_tools_go_to_their_routes_and_say_when_they_are_off(bridge: type[_Bridge]) -> None:
    # keyword-rules-v1 (Z1 3.9): sin KEYWORD_RULES_ENABLED las rutas no existen (el 404 generico de FastAPI).
    tools = _tools()
    bridge.routes[f"GET {PREFIX}/keyword-rules?estado=abiertas"] = (404, {"detail": "Not Found"})
    assert json.loads(tools.list_keyword_rules({})) == {"error": "keyword_rules_not_enabled"}

    def respond(status: int, data: dict[str, object]) -> tuple[int, object]:
        return status, {"contract": "keyword-rules-v1", "contract_version": "1.0.0", "data": data}

    bridge.routes[f"POST {PREFIX}/keyword-rules/preview"] = respond(200, {"ok": True})
    bridge.routes[f"POST {PREFIX}/keyword-rules"] = respond(201, {"rule_id": PROPOSAL})
    bridge.routes[f"GET {PREFIX}/keyword-rules/{PROPOSAL}"] = respond(200, {"status": "borrador"})
    assert json.loads(tools.preview_keyword_rule({"rule": {"clave": "x"}}))["data"]["ok"] is True
    assert json.loads(tools.propose_keyword_rule({"rule": {"clave": "x"}, "purpose": "El link de soporte"}))[
        "data"]["rule_id"] == PROPOSAL
    assert json.loads(str(bridge.seen[-1]["body"]))["requested_by"] == {"slack_user": "U0123456789"}
    assert json.loads(tools.get_keyword_rule({"rule_id": PROPOSAL}))["data"]["status"] == "borrador"
    assert json.loads(tools.get_keyword_rule({"rule_id": "no"})) == {"error": "invalid_keyword_rule_id"}
    assert json.loads(tools.propose_keyword_rule({"rule": {}, "purpose": "Llamar al 5512345678"})) == {
        "error": "identifier_not_allowed"}
    bridge.routes[f"POST {PREFIX}/keyword-rules"] = (422, {"detail": "keyword_rule_draft_blocked",
                                                          "data": {"blocks": [{"code": "keyword_rule_clashes_with_campaign"}],
                                                                   "warnings": []}})
    assert json.loads(tools.propose_keyword_rule({"rule": {}, "purpose": "x"}))["blocks"] == [
        {"code": "keyword_rule_clashes_with_campaign"}]


def test_the_judge_tools_go_to_their_routes_and_say_when_the_judge_is_not_on(bridge: type[_Bridge]) -> None:
    # 4.9: con AUTOMATION_EXPERT_JUDGE_ENABLED apagado la ruta no existe (aunque esten las campanas).
    tools = _tools()
    bridge.routes[f"POST {PREFIX}/campaigns/{PROPOSAL}/judge"] = (404, {"detail": "Not Found"})
    assert json.loads(tools.judge_campaign({"campaign_id": PROPOSAL})) == {"error": "judge_not_enabled"}
    bridge.routes[f"GET {PREFIX}/campaigns/{PROPOSAL}/judge"] = (404, {"detail": "Not Found"})
    assert json.loads(tools.get_campaign_judge({"campaign_id": PROPOSAL})) == {"error": "judge_not_enabled"}
    envelope = {"contract": "agent-campaign-judge-v1", "contract_version": "1.0.0"}
    bridge.routes[f"POST {PREFIX}/campaigns/{PROPOSAL}/judge"] = (202, {**envelope, "data": {"resultado": "CORRIENDO"}})
    assert json.loads(tools.judge_campaign({"campaign_id": PROPOSAL}))["data"]["resultado"] == "CORRIENDO"
    assert json.loads(str(bridge.seen[-1]["body"])) == {"requested_by": {"slack_user": "U0123456789"}}
    bridge.routes[f"GET {PREFIX}/campaigns/{PROPOSAL}/judge"] = (200, {**envelope, "data": {"last_run": None}})
    assert json.loads(tools.get_campaign_judge({"campaign_id": PROPOSAL}))["data"] == {"last_run": None}
    for code in ("agent_campaign_judge_outside_hours", "agent_campaign_judge_daily_limit",
                 "agent_campaign_judge_running", "agent_campaign_judge_expires_soon", "agent_campaign_not_validated"):
        bridge.routes[f"POST {PREFIX}/campaigns/{PROPOSAL}/judge"] = (409, {"detail": code})
        assert json.loads(tools.judge_campaign({"campaign_id": PROPOSAL})) == {"error": code}
    assert json.loads(tools.judge_campaign({"campaign_id": "no-es"})) == {"error": "invalid_campaign_id"}


def test_the_conversation_tools_go_to_their_routes_and_never_send_a_phone(bridge: type[_Bridge]) -> None:
    # 4.9 parte 2 (D-49.9): sin AUTOMATION_EXPERT_CAMPAIGN_CONVERSATION_ENABLED la ruta no existe.
    tools = _tools()
    bridge.routes[f"POST {PREFIX}/campaigns/{PROPOSAL}/conversation"] = (404, {"detail": "Not Found"})
    assert json.loads(tools.try_campaign_conversation({"campaign_id": PROPOSAL, "mensajes": ["hola"]})) == {
        "error": "conversation_not_enabled"}
    envelope = {"contract": "agent-campaign-judge-v1", "contract_version": "1.0.0"}
    bridge.routes[f"POST {PREFIX}/campaigns/{PROPOSAL}/conversation"] = (
        202, {**envelope, "data": {"resultado": "CORRIENDO", "tipo": "conversacion"}})
    sent = tools.try_campaign_conversation({"campaign_id": PROPOSAL, "mensajes": [" hola ", "¿cuánto sale?"]})
    assert json.loads(sent)["data"]["tipo"] == "conversacion"
    assert json.loads(str(bridge.seen[-1]["body"])) == {"requested_by": {"slack_user": "U0123456789"},
                                                         "mensajes": ["hola", "¿cuánto sale?"]}
    seen = len(bridge.seen)
    assert json.loads(tools.try_campaign_conversation({"campaign_id": PROPOSAL, "mensajes": ["Soy el 5512345678"]})) \
        == {"error": "identifier_not_allowed"}
    assert json.loads(tools.try_campaign_conversation({"campaign_id": PROPOSAL, "mensajes": []}))["error"] \
        == "invalid_body"
    assert len(bridge.seen) == seen
    bridge.routes[f"GET {PREFIX}/campaigns/{PROPOSAL}/conversation"] = (
        200, {**envelope, "data": {"last_conversation": None, "ultima_corrida": "juez"}})
    assert json.loads(tools.get_campaign_conversation({"campaign_id": PROPOSAL}))["data"]["ultima_corrida"] == "juez"
    bridge.routes[f"POST {PREFIX}/campaigns/{PROPOSAL}/conversation"] = (
        409, {"detail": "agent_campaign_judge_daily_limit"})
    assert json.loads(tools.try_campaign_conversation({"campaign_id": PROPOSAL, "mensajes": ["hola"]})) == {
        "error": "agent_campaign_judge_daily_limit"}


def test_the_campaign_tools_never_send_a_phone_in_the_purpose(bridge: type[_Bridge]) -> None:
    tools = _tools()
    assert json.loads(tools.propose_campaign({"campaign": {}, "purpose": "Llamar al 5512345678"})) == {
        "error": "identifier_not_allowed"}


def test_the_campaign_names_its_own_offer_and_the_bridge_accepts_it() -> None:
    # E-410: oferta.codigo_oferta, la oferta de Hotmart de la campana (el off= del link de su pagina).
    from bridge.agent_campaigns import parse_campaign

    schemas = sys.modules[_load_plugin().__name__ + ".schemas"]
    description = schemas._CAMPAIGN["description"]
    assert "codigo_oferta" in description
    assert "declarada en la instancia" in description
    draft = {
        "clave": "black-november-2026", "nombre": "Black November", "etiqueta": "black-november",
        "macro_etiqueta": 77, "desde": "2026-11-20T00:00:00-06:00", "hasta": "2026-12-01T00:00:00-06:00",
        "palabras_clave": ["Black November"], "oferta": {"codigo_oferta": "wmkq4ba9"},
        "asesoramiento": ["Si pregunta por el bono, el de la página de Black."],
    }
    assert parse_campaign(draft)["oferta"] == {"codigo_oferta": "wmkq4ba9"}


# ------------------------------------------------------------- la instruccion temporal (5.3 de Z1)


def test_a_bridge_without_the_temporary_instruction_says_so(bridge: type[_Bridge]) -> None:
    # Sin AGENT_TEMPORARY_INSTRUCTION_ENABLED las rutas no existen: FastAPI contesta su 404 generico.
    bridge.routes[f"GET {PREFIX}/temporary-instructions?limit=10"] = (404, {"detail": "Not Found"})
    assert json.loads(_tools().list_temporary_instructions({})) == {"error": "temporary_instruction_not_enabled"}
    bridge.routes[f"GET {PREFIX}/temporary-instructions/{PROPOSAL}"] = (
        404, {"detail": "agent_temporary_instruction_not_found"})
    assert json.loads(_tools().get_temporary_instruction({"instruction_id": PROPOSAL})) == {
        "error": "agent_temporary_instruction_not_found"}


def test_the_temporary_instruction_tools_go_to_their_routes_with_who_asks_from_the_session(
    bridge: type[_Bridge],
) -> None:
    tools = _tools()

    def respond(status: int, data: dict[str, object]) -> tuple[int, object]:
        return status, {"contract": "agent-temporary-instruction-v1", "contract_version": "1.0.0", "data": data}

    bridge.routes[f"POST {PREFIX}/temporary-instructions/preview"] = respond(200, {"ok": True})
    bridge.routes[f"POST {PREFIX}/temporary-instructions"] = respond(201, {"instruction_id": PROPOSAL})
    params = {"texto": "Hoy no ofrezcas cupón.", "hasta": "2026-11-28T23:59", "lugar": "México"}
    instruction = {"texto": params["texto"], "hasta": "2026-11-28T23:59:00-06:00"}
    assert json.loads(tools.preview_temporary_instruction(params))["data"]["ok"] is True
    assert json.loads(str(bridge.seen[-1]["body"])) == {"instruction": instruction}
    proposed = json.loads(tools.propose_temporary_instruction({**params, "purpose": "Black sin cupón"}))
    assert proposed["data"]["instruction_id"] == PROPOSAL
    sent = json.loads(str(bridge.seen[-1]["body"]))
    assert sent == {"instruction": instruction, "purpose": "Black sin cupón", "requested_by": {"slack_user": "U0123456789"}}


def test_a_blocked_instruction_comes_back_with_its_blocks(bridge: type[_Bridge]) -> None:
    bridge.routes[f"POST {PREFIX}/temporary-instructions"] = (422, {
        "detail": "temporary_instruction_blocked",
        "data": {"blocks": [{"code": "temporary_instruction_amount", "field": "texto"}], "warnings": []}})
    out = json.loads(_tools().propose_temporary_instruction({"texto": "USD 37", "hasta": "2026-11-28T23:59", "lugar": "México",
                                                             "purpose": "x"}))
    assert out == {"error": "temporary_instruction_blocked",
                   "blocks": [{"code": "temporary_instruction_amount", "field": "texto"}], "warnings": []}


def test_the_temporary_instruction_tools_never_publish_nor_retire_and_never_send_a_phone(
    bridge: type[_Bridge],
) -> None:
    tools = _tools()
    assert json.loads(tools.propose_temporary_instruction({"texto": "x", "hasta": "2026-11-28T23:59", "lugar": "México",
                                                           "purpose": "Llamar al 5512345678"})) == {
        "error": "identifier_not_allowed"}
    assert json.loads(tools.get_temporary_instruction({"instruction_id": "no"})) == {"error": "invalid_instruction_id"}
    assert json.loads(tools.list_temporary_instructions({"limit": 99}))["error"] == "invalid_query"
    source = (PLUGIN / "tools.py").read_text(encoding="utf-8")
    assert "/retire" not in source and "temporary-instructions/{instruction_id}/publish" not in source


# ------------------------------------------------------------- el conocimiento vivo (live-knowledge-v1)


def test_a_bridge_without_the_live_knowledge_says_so(bridge: type[_Bridge]) -> None:
    # Sin AGENT_LIVE_KNOWLEDGE_ENABLED las rutas no existen: FastAPI contesta su 404 generico.
    bridge.routes[f"GET {PREFIX}/knowledge"] = (404, {"detail": "Not Found"})
    assert json.loads(_tools().get_knowledge({})) == {"error": "knowledge_not_enabled"}
    bridge.routes[f"GET {PREFIX}/knowledge/versions/{PROPOSAL}"] = (404, {"detail": "agent_knowledge_not_found"})
    assert json.loads(_tools().get_knowledge_change({"knowledge_id": PROPOSAL})) == {
        "error": "agent_knowledge_not_found"}


def test_the_knowledge_tools_go_to_their_routes_with_who_asks_from_the_session(bridge: type[_Bridge]) -> None:
    tools = _tools()

    def respond(status: int, data: dict[str, object]) -> tuple[int, object]:
        return status, {"contract": "live-knowledge-v1", "contract_version": "1.0.0", "data": data}

    bridge.routes[f"POST {PREFIX}/knowledge/preview"] = respond(200, {"ok": True})
    bridge.routes[f"POST {PREFIX}/knowledge"] = respond(201, {"knowledge_id": PROPOSAL})
    bridge.routes[f"GET {PREFIX}/knowledge/versions?estado=todas"] = respond(200, {"versions": []})
    cambios = {"faq": [{"pregunta": "a", "respuesta": "b", "fuente": "c", "vigencia": "d"}]}
    assert json.loads(tools.preview_knowledge_change({"cambios": cambios}))["data"]["ok"] is True
    assert json.loads(str(bridge.seen[-1]["body"])) == {"cambios": cambios}
    saved = json.loads(tools.propose_knowledge_change({"cambios": cambios, "purpose": "Suma una FAQ"}))
    assert saved["data"]["knowledge_id"] == PROPOSAL
    assert json.loads(str(bridge.seen[-1]["body"]))["requested_by"] == {"slack_user": "U0123456789"}
    assert json.loads(tools.list_knowledge_changes({"estado": "todas"}))["data"] == {"versions": []}
    assert json.loads(tools.propose_knowledge_change({"cambios": cambios, "purpose": "Llamar al 5512345678"})) == {
        "error": "identifier_not_allowed"}
    bridge.routes[f"POST {PREFIX}/knowledge"] = (422, {"detail": "knowledge_change_blocked",
                                                       "data": {"blocks": [{"code": "knowledge_change_empty"}],
                                                                "warnings": []}})
    assert json.loads(tools.propose_knowledge_change({"cambios": cambios, "purpose": "x"})) == {
        "error": "knowledge_change_blocked", "blocks": [{"code": "knowledge_change_empty"}], "warnings": []}


def test_the_offer_tools_never_send_a_price_and_say_when_they_are_off(bridge: type[_Bridge]) -> None:
    # instance-offer-additions-v1 (E-684): el precio y la moneda los lee el bridge de Hotmart.
    tools = _tools()
    offer = {"codigo_oferta": "si2c5i2i", "url": "https://www.metodoraizana.com/att1/navidad/ads-a",
             "origen": "pauta"}
    bridge.routes[f"POST {PREFIX}/offer-additions"] = (201, {"contract": "instance-offer-additions-v1", "contract_version": "1.0.0",
                                                            "data": {"addition_id": PROPOSAL, "revision": 1}})
    saved = json.loads(tools.propose_offer({"offer": offer, "purpose": "La oferta de Navidad"}))
    assert saved["data"]["addition_id"] == PROPOSAL
    sent = json.loads(str(bridge.seen[-1]["body"]))
    assert sent == {"offer": offer, "purpose": "La oferta de Navidad", "requested_by": {"slack_user": "U0123456789"}}
    bridge.routes[f"POST {PREFIX}/offer-additions"] = (422, {"detail": "offer_addition_blocked", "data": {
        "blocks": [{"code": "moneda_distinta_del_producto", "field": "codigo_oferta"}], "warnings": []}})
    assert json.loads(tools.propose_offer({"offer": offer, "purpose": "x"})) == {
        "error": "offer_addition_blocked",
        "blocks": [{"code": "moneda_distinta_del_producto", "field": "codigo_oferta"}], "warnings": []}
    assert json.loads(tools.validate_offer({"addition_id": "no", "revision": 1})) == {
        "error": "invalid_offer_addition_id"}
    # Sin AGENT_OFFER_ADDITIONS_ENABLED las rutas no existen: FastAPI contesta su 404 generico.
    bridge.routes[f"GET {PREFIX}/offer-additions?estado=abiertas"] = (404, {"detail": "Not Found"})
    assert json.loads(tools.list_offers({})) == {"error": "offers_not_enabled"}


def test_the_template_media_tools_send_only_template_and_link(bridge: type[_Bridge]) -> None:
    # template-header-media-v1 (G1-17 E3): tipo, peso, codecs y huella los mide el bridge al bajar el archivo.
    tools = _tools()
    media = {"plantilla": "att1_entrevista_vouch_03",
             "url": "https://files.leadconnectorhq.com/file/6b1b2f123f7f1446f6275c59/att1-vouch-nina-15mb.mp4"}
    bridge.routes[f"POST {PREFIX}/template-media"] = (201, {"contract": "template-header-media-v1",
                                                           "contract_version": "1.0.0",
                                                           "data": {"media_id": PROPOSAL, "revision": 1}})
    saved = json.loads(tools.propose_template_media({"media": media, "purpose": "El video de Nina"}))
    assert saved["data"]["media_id"] == PROPOSAL
    assert json.loads(str(bridge.seen[-1]["body"])) == {
        "media": media, "purpose": "El video de Nina", "requested_by": {"slack_user": "U0123456789"}}
    assert json.loads(tools.propose_template_media({"media": media, "purpose": "Mandale al 5512345678"})) == {
        "error": "identifier_not_allowed"}
    bridge.routes[f"POST {PREFIX}/template-media"] = (422, {"detail": "template_media_blocked", "data": {
        "blocks": [{"code": "plantilla_sin_encabezado_de_medio", "field": "plantilla"}], "warnings": []}})
    assert json.loads(tools.propose_template_media({"media": media, "purpose": "x"})) == {
        "error": "template_media_blocked",
        "blocks": [{"code": "plantilla_sin_encabezado_de_medio", "field": "plantilla"}], "warnings": []}
    assert json.loads(tools.validate_template_media({"media_id": "no", "revision": 1})) == {
        "error": "invalid_template_media_id"}
    # Sin TEMPLATE_MEDIA_LAYER_ENABLED las rutas no existen: FastAPI contesta su 404 generico.
    bridge.routes[f"GET {PREFIX}/template-media?estado=abiertas"] = (404, {"detail": "Not Found"})
    assert json.loads(tools.list_template_media({})) == {"error": "template_media_not_enabled"}


# --- mandar la plantilla desde el chat y mirarla en Meta (template-request-v1 1.4.0, DAN-269)


SUBMIT = f"{PREFIX}/template-requests/{REQUEST}/submit"


# Lo congelado al validar: la salida real de la base (tests/fixtures/meta_template_requests/rpc_outputs.json).
VALIDATED = json.loads((Path(__file__).parent / "fixtures/meta_template_requests/rpc_outputs.json").read_text(
    encoding="utf-8"))["got"]
REVISION = VALIDATED["revision"]


def _confirming(bridge: type[_Bridge], *, reply: str = "Sí, mándala", shown: str | None = None,
                sender: str = "U0123456789") -> tuple[ModuleType, str]:
    """La persona leyó la plantilla validada y contestó ``reply``."""
    tools = _tools()
    preview = VALIDATED["validation"]["preview"]
    bridge.routes[f"GET {PREFIX}/template-requests/{REQUEST}"] = (
        200, _tpl({"request_id": REQUEST, "revision": REVISION, "preview": preview}))
    text = tools.template_confirmation.render(preview["burbuja"])
    tools.template_confirmation.remember_turn(
        session_id="s1", user_message=reply, sender_id=sender, conversation_history=[
            {"role": "assistant", "content": text if shown is None else shown},
            {"role": "user", "content": reply}])
    return tools, text


def _submit_body(bridge: type[_Bridge]) -> dict[str, Any]:
    return json.loads(str(next(call for call in bridge.seen if call["path"] == SUBMIT)["body"]))


def test_who_sends_a_template_comes_from_the_slack_session_never_from_the_model(bridge: type[_Bridge]) -> None:
    bridge.routes[f"POST {SUBMIT}"] = (200, _envelope({"result": "enviada", "notice_in_thread": True}))
    tools, _ = _confirming(bridge)
    out = json.loads(tools.submit_template_to_meta(
        {"request_id": REQUEST, "revision": REVISION, "requested_by": {"slack_user": "UOTRAPERSONA"},
         "confirmed": False}, session_id="s1"))
    assert out["data"]["result"] == "enviada"
    assert _submit_body(bridge) == {"revision": REVISION, "requested_by": {"slack_user": "U0123456789"},
                                    "confirmed": True}


@pytest.mark.parametrize("reply", [
    "Sí", "dale, mandala", "ok", "perfecto, envíala a Meta", "Sí, así está bien", ":+1:", "listo, no hay problema",
    "Ah, ok, no sabía eso de los botones. Igual mándala así tal cual", "Sí, mándala así. Lo de la computadora no me preocupa.",
    "Sí, mándala. ¿Cuánto tarda?", "dale, mándala y después vemos el flujo",
])
def test_a_clear_yes_confirms(bridge: type[_Bridge], reply: str) -> None:
    tools, _ = _confirming(bridge, reply=reply)
    assert tools.template_confirmation.check("s1", "U0123456789", VALIDATED["validation"]["preview"]["burbuja"]) is None


@pytest.mark.parametrize("reply", [
    "no", "todavía no la mandes", "¿la mando yo?", "Sí. No, espera", "dale, ¿y si le cambiamos el botón?", "sí, pero cambia el botón", "¿ya la mandaste?", "mejor quítale la última frase",
    "hoy hace calor", "sí " + "x" * 400,
])
def test_without_a_clear_yes_it_is_not_sent_and_the_text_comes_back(bridge: type[_Bridge], reply: str) -> None:
    bridge.routes[f"POST {SUBMIT}"] = (409, {"detail": "confirmation_required"})
    tools, text = _confirming(bridge, reply=reply)
    out = json.loads(tools.submit_template_to_meta({"request_id": REQUEST, "revision": REVISION}, session_id="s1"))
    assert (out["error"], out["confirmation_text"]) == ("confirmation_unclear", text)
    assert _submit_body(bridge)["confirmed"] is False


def test_a_yes_to_another_text_category_button_or_link_does_not_count(bridge: type[_Bridge]) -> None:
    bridge.routes[f"POST {SUBMIT}"] = (409, {"detail": "confirmation_required"})
    _, text = _confirming(bridge)
    for old, new in (("ha sido confirmada", "quedó confirmada"), ("utilidad", "marketing"),
                     ("Completar mi perfil", "Llenar encuesta"), ("mzopWTpQae8TDBph9", "otroLink"),
                     ("Notificación", "Bienvenida")):
        assert old in text
        tools, _ = _confirming(bridge, shown=text.replace(old, new))
        out = json.loads(tools.submit_template_to_meta({"request_id": REQUEST, "revision": REVISION},
                                                       session_id="s1"))
        assert out["error"] == "confirmation_text_not_shown", old
    assert all(json.loads(str(call["body"]))["confirmed"] is False for call in bridge.seen if call["path"] == SUBMIT)


def test_the_example_of_a_changing_value_is_free_and_the_text_around_it_is_not(bridge: type[_Bridge]) -> None:
    # El ejemplo del pedido es siempre el producto principal: la persona aprueba con el suyo.
    bubble = VALIDATED["validation"]["preview"]["burbuja"]
    _, text = _confirming(bridge)
    assert "Alimenta tu Tiroides" not in text and "Tu inscripción en [el producto que compró] ha sido" in text
    for product in ("El Taller de la Longevidad |LNC|", "[el producto que compró]"):
        tools, _ = _confirming(bridge, shown=text.replace("[el producto que compró]", product))
        assert tools.template_confirmation.check("s1", "U0123456789", bubble) is None
    tools, _ = _confirming(bridge, shown=text.replace("[el producto que compró]", ""))
    assert tools.template_confirmation.check("s1", "U0123456789", bubble) == "confirmation_text_not_shown"


def test_the_name_keeps_the_example_and_the_text_keeps_its_brackets() -> None:
    render = _tools().template_confirmation.render
    text = render({"cuerpo": "Hola [nombre], ya eres parte de [producto].\n\nPago: [medio_de_pago].",
                   "cuerpo_con_ejemplo": "Hola María, ya eres parte de El Protocolo.\n\nPago: OXXO.",
                   "categoria": "MARKETING", "encabezado": None, "pie": "Equipo", "botones": [
                       {"tipo": "respuesta", "texto": "Gracias"}, {"tipo": "respuesta", "texto": "No más mensajes"}]})
    assert text == ("> Hola María, ya eres parte de [el producto que compró].\n>\n> Pago: OXXO.\n>\n> Equipo\n\n"
                    "Donde dice [el producto que compró] va el nombre de su producto, sin corchetes. "
                    "Con los botones «Gracias», «No más mensajes». Va como mensaje de marketing.\n\n¿La mando a Meta así?")


def test_a_link_copied_wrong_by_the_model_is_neither_saved_nor_sent(bridge: type[_Bridge]) -> None:
    # Pasó en 3 de 16 charlas con el modelo real: una letra de menos en un link de formulario.
    good = VALIDATED["draft"]["botones"][0]["url"]
    tools, text = _confirming(bridge)
    tools.template_confirmation.remember_turn(
        session_id="s1", user_message="sí", sender_id="U0123456789", conversation_history=[
            {"role": "user", "content": f"El link es <{good}x>."}, {"role": "assistant", "content": text},
            {"role": "user", "content": "sí"}])
    bridge.routes[f"POST {SUBMIT}"] = (409, {"detail": "confirmation_required"})
    out = json.loads(tools.submit_template_to_meta({"request_id": REQUEST, "revision": REVISION}, session_id="s1"))
    assert out["error"] == "confirmation_link_differs"
    seen = len(bridge.seen)
    out = json.loads(tools.propose_template({"template": VALIDATED["draft"], "purpose": "la bienvenida"}, session_id="s1"))
    assert (out["error"], out["link"]) == ("confirmation_link_differs", {"guardado": good, "de_la_persona": good + "x"})
    assert len(bridge.seen) == seen
    # Sin un link suyo del mismo sitio no hay con qué comparar, y el suyo pasa.
    assert tools.template_confirmation.mistyped_link("s2", VALIDATED["draft"]["botones"]) is None
    tools.template_confirmation.remember_turn(session_id="s1", user_message=f"es {good}.", conversation_history=[])
    assert tools.template_confirmation.mistyped_link("s1", VALIDATED["draft"]["botones"]) is None


def test_the_yes_of_another_session_or_person_does_not_count(bridge: type[_Bridge]) -> None:
    bubble = VALIDATED["validation"]["preview"]["burbuja"]
    tools, _ = _confirming(bridge)
    assert tools.template_confirmation.check("s2", "U0123456789", bubble) == "confirmation_text_not_shown"
    assert tools.template_confirmation.check(None, "U0123456789", bubble) == "confirmation_text_not_shown"
    assert tools.template_confirmation.check("s1", "UOTRAPERSONA", bubble) == "confirmation_text_not_shown"


def test_slack_formatting_around_the_text_does_not_matter(bridge: type[_Bridge]) -> None:
    tools, text = _confirming(bridge)
    tools, _ = _confirming(bridge, shown="*Quedó así:*\n\n" + text.replace("> ", "  _").replace("«", '"'))
    assert tools.template_confirmation.check(
        "s1", "U0123456789", VALIDATED["validation"]["preview"]["burbuja"]) is None


def test_the_last_thing_read_is_the_last_answer_with_text_not_a_tool_call(bridge: type[_Bridge]) -> None:
    tools, text = _confirming(bridge)
    tools.template_confirmation.remember_turn(
        session_id="s1", user_message="sí", sender_id="U0123456789", conversation_history=[
            {"role": "assistant", "content": text}, {"role": "user", "content": "¿y el flujo?"},
            {"role": "assistant", "content": "El flujo sigue guardado."}, {"role": "assistant", "content": ""},
            {"role": "user", "content": "sí"}])
    assert tools.template_confirmation.check(
        "s1", "U0123456789", VALIDATED["validation"]["preview"]["burbuja"]) == "confirmation_text_not_shown"


SAID = "Listo, ya la mandé a Meta. Suele tardar minutos y puede llegar a 24 horas."


def _validating(bridge: type[_Bridge], *, warnings: list[object] | None = None, **turn: Any) -> tuple[ModuleType, dict[str, Any], str]:
    tools, text = _confirming(bridge, **turn)
    bridge.routes[f"POST {PREFIX}/template-requests/{REQUEST}/validate"] = (200, _tpl({
        "request_id": REQUEST, "status": "validada", "blocks": [], "warnings": warnings or [],
        "preview": VALIDATED["validation"]["preview"], "can_submit": True}))
    out = json.loads(tools.validate_template({"request_id": REQUEST, "revision": REVISION}, session_id="s1"))
    return tools, out["data"], text


def test_validating_says_it_was_not_sent_and_whether_the_yes_is_there(bridge: type[_Bridge]) -> None:
    _, data, text = _validating(bridge)
    assert "TODAVÍA NO SE MANDÓ" in data["note"] and "llamá ahora submit_template_to_meta" in data["note"]
    for case in ({"shown": "¿La armo?"}, {"reply": "sí, pero cambia el botón"}, {"warnings": [{"code": "x"}]}):
        _, data, text = _validating(bridge, **case)
        assert "TODAVÍA NO SE MANDÓ" in data["note"] and "llamá ahora" not in data["note"], case
        assert data["confirmation_text"] == text


def test_saying_it_was_sent_without_sending_it_is_corrected(bridge: type[_Bridge]) -> None:
    # Pasó con el modelo real: despues de un rechazo valido la nueva, no la mando y dijo que la habia mandado.
    tools, _, text = _validating(bridge)
    confirmation = tools.template_confirmation
    corrected = confirmation.correct_false_send(session_id="s1", response_text=SAID)
    assert "todavía no la mandé" in corrected and corrected.endswith(text)
    # El historial guarda lo que escribió el modelo: el turno siguiente vale lo que leyó la persona.
    context = confirmation.remember_turn(session_id="s1", user_message="sí", sender_id="U0123456789", conversation_history=[
        {"role": "assistant", "content": SAID}, {"role": "user", "content": "sí"}])
    assert "NO se mandó" in context["context"] and text in context["context"]
    assert confirmation.check("s1", "U0123456789", VALIDATED["validation"]["preview"]["burbuja"]) is None
    assert confirmation.correct_false_send(session_id="s1", response_text=SAID) is not None
    bridge.routes[f"POST {SUBMIT}"] = (200, _envelope({"result": "enviada", "notice_in_thread": True}))
    json.loads(tools.submit_template_to_meta({"request_id": REQUEST, "revision": REVISION}, session_id="s1"))
    assert confirmation.correct_false_send(session_id="s1", response_text=SAID) is None


def test_a_true_answer_is_never_touched(bridge: type[_Bridge]) -> None:
    tools, _, text = _validating(bridge)
    correct = tools.template_confirmation.correct_false_send
    for said in (text, "Todavía no la mandé a Meta.", "Si quieres la mando.", "Queda el botón para que la mande alguien de tu equipo."):
        assert correct(session_id="s1", response_text=said) is None, said
    assert correct(session_id="s2", response_text=SAID) is None
    # Otra charla sobre una anterior que sí se mandó.
    tools.template_confirmation.remember_turn(session_id="s1", user_message="¿y la primera?", sender_id="U0123456789",
                                              conversation_history=[{"role": "assistant", "content": text}])
    assert correct(session_id="s1", response_text="Esa ya la mandé ayer.") is None


@pytest.mark.parametrize("result,corrected", [("no_llego_a_meta", True), ("ya_enviada", False), ("meta_rechazada", False)])
def test_only_a_send_that_reached_meta_counts(bridge: type[_Bridge], result: str, corrected: bool) -> None:
    tools, _, _ = _validating(bridge)
    bridge.routes[f"POST {SUBMIT}"] = (200, _envelope({"result": result}))
    tools.submit_template_to_meta({"request_id": REQUEST, "revision": REVISION}, session_id="s1")
    assert (tools.template_confirmation.correct_false_send(session_id="s1", response_text=SAID) is not None) is corrected


def test_the_turn_is_remembered_only_in_this_profile() -> None:
    plugin = _load_plugin()
    for profile, expected in (("automation-expert", True), ("otro", False)):
        hooks: dict[str, Any] = {}
        plugin.register(SimpleNamespace(profile_name=profile, register_tool=lambda **_: None,
                                        register_hook=lambda name, callback: hooks.__setitem__(name, callback)))
        assert ("pre_llm_call" in hooks) is expected


def test_a_send_outside_slack_or_without_its_revision_does_not_leave(
    bridge: type[_Bridge], monkeypatch: pytest.MonkeyPatch,
) -> None:
    tools = _tools()
    assert json.loads(tools.submit_template_to_meta({"request_id": REQUEST})) == {"error": "invalid_body"}
    monkeypatch.setenv("HERMES_SESSION_PLATFORM", "cli")
    assert json.loads(tools.submit_template_to_meta({"request_id": REQUEST, "revision": 1})) == {
        "error": "requested_by_unavailable"}
    assert bridge.seen == []


@pytest.mark.parametrize("status,detail,error", [
    (403, "not_an_approver", "not_an_approver"),
    (409, "meta_template_daily_cap", "meta_template_daily_cap"),
    (409, "meta_template_not_validated", "meta_template_not_validated"),
    (409, "template_submit_page_only", "template_submit_page_only"),
    (404, "Not Found", "template_submit_not_enabled"),
    (404, "meta_template_request_not_found", "meta_template_request_not_found"),
])
def test_a_refused_send_says_why(bridge: type[_Bridge], status: int, detail: str, error: str) -> None:
    bridge.routes[f"POST {SUBMIT}"] = (status, {"detail": detail})
    tools, _ = _confirming(bridge)
    assert json.loads(tools.submit_template_to_meta({"request_id": REQUEST, "revision": REVISION},
                                                    session_id="s1")) == {"error": error}
    # Sin el sí, el motivo es el mismo: a quien no puede mandarla no se le pide que confirme.
    assert json.loads(tools.submit_template_to_meta({"request_id": REQUEST, "revision": REVISION})) == {"error": error}


def test_an_old_revision_is_not_even_asked(bridge: type[_Bridge]) -> None:
    tools, _ = _confirming(bridge)
    assert json.loads(tools.submit_template_to_meta({"request_id": REQUEST, "revision": REVISION + 1},
                                                    session_id="s1")) == {"error": "meta_template_revision_mismatch"}
    assert [call["method"] for call in bridge.seen] == ["GET"]


def test_a_template_is_looked_up_in_meta_by_its_exact_name(bridge: type[_Bridge]) -> None:
    path = f"GET {PREFIX}/meta-templates/marca_bienvenida_01"
    bridge.routes[path] = (200, _envelope({"found": True}))
    tools = _tools()
    assert json.loads(tools.check_template_in_meta({"name": "marca_bienvenida_01"}))["data"]["found"] is True
    bridge.routes[path] = (404, {"detail": "Not Found"})
    assert json.loads(tools.check_template_in_meta({"name": "marca_bienvenida_01"})) == {
        "error": "template_submit_not_enabled"}
    seen = len(bridge.seen)
    for name in ("../flow-store", "Con Espacios", None):
        assert json.loads(tools.check_template_in_meta({"name": name})) == {"error": "invalid_query"}
    assert len(bridge.seen) == seen
