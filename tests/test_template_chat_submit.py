"""Mandar una plantilla a Meta desde el chat y mirarla en Meta (template-request-v1 1.4.0, DAN-269).

Los dobles de tests/test_template_approval.py: la app con el cliente real de la base y el de Meta, contra
PostgREST y la Graph API emulados. La plantilla es real (ATT1) y el catalogo, el capturado de su bandeja.
"""

from __future__ import annotations

import copy
import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient
from test_flow_approval_page import DAN, DB_KEY, ORIGIN, OUTSIDER, FakeChatwoot, _NoSupabase, _settings
from test_template_approval import (
    ENABLED,
    FINGERPRINT,
    PAGE,
    REQUEST,
    TOKEN,
    WABA,
    GraphServer,
    TemplateDb,
    _signed,
    _send,
    _validated_row,
)

from bridge import flow_approval, template_chat_submit
from bridge.app import create_app
from bridge.meta_templates import MetaTemplatesClient

AE = "/internal/automation-expert/v1"
SUBMIT = f"{AE}/template-requests/{REQUEST}/submit"
AUTH = {"Authorization": f"Bearer {ENABLED['automation_expert_change_token']}"}
NAME = "att1_pago_efectivo_confirmado_02"
ON = {"meta_templates_chat_submit_enabled": True}


class Graph(GraphServer):
    """La lista y el crear del arnes, mas la lectura por id."""

    def handler(self, request: httpx.Request) -> httpx.Response:
        for template in self.templates:
            if request.url.path == f"/v23.0/{template['id']}":
                assert request.method == "GET"
                self.requests.append(request)
                return httpx.Response(200, json={key: template[key] for key in
                                                 ("id", "status", "category", "rejected_reason") if key in template})
        return super().handler(request)


class Chatwoot(FakeChatwoot):
    """El catalogo capturado; ``arriving`` aparece recien despues de pedir la sincronizacion."""

    def __init__(self, arriving: dict | None = None) -> None:
        super().__init__()
        self.arriving, self.synced = arriving, 0

    async def get_inbox(self, *, inbox_id: int) -> dict:
        inbox = await super().get_inbox(inbox_id=inbox_id)
        if self.synced and self.arriving is not None:
            inbox["message_templates"].append(self.arriving)
        return inbox

    async def sync_inbox_templates(self, *, inbox_id: int) -> None:
        self.synced += 1


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    async def instantly(_: float) -> None:
        return None

    monkeypatch.setattr("bridge.template_status.asyncio.sleep", instantly)


def _client(db: TemplateDb | None = None, graph: Graph | None = None, chatwoot: Chatwoot | None = None,
            **overrides: object) -> tuple[TestClient, TemplateDb, Graph]:
    db, graph = db or TemplateDb(), graph or Graph()
    app = create_app(
        _settings(**{**ENABLED, **ON, **overrides}), supabase_client=_NoSupabase(),  # type: ignore[arg-type]
        chatwoot_client=chatwoot or Chatwoot(),  # type: ignore[arg-type]
        flow_approval_store=flow_approval.ApprovalStore(base_url="https://att1-rest.internal", db_key=DB_KEY,
                                                        transport=httpx.MockTransport(db.handler)),
        meta_templates_client=MetaTemplatesClient(access_token=TOKEN, waba_id=WABA,
                                                  transport=httpx.MockTransport(graph.handler)))
    return TestClient(app, base_url=ORIGIN), db, graph


def _submit(client: TestClient, *, user: str = DAN, revision: int = 1, confirmed: object = True,
            **headers: str) -> httpx.Response:
    return client.post(SUBMIT, headers=headers or AUTH,
                       json={"revision": revision, "requested_by": {"slack_user": user}, "confirmed": confirmed})


# ------------------------------------------------------------------- mandar


def test_an_approver_sends_the_frozen_request_and_it_is_approved_in_their_name() -> None:
    client, db, graph = _client()
    response = _submit(client)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert (data["result"], data["status"], data["template_name"]) == ("enviada", "en_revision", NAME)
    assert data["send_error_text"] is None
    assert [json.loads(request.content) for request in graph.creates] == [db.row["validation"]["meta_request"]]
    assert db.actors == [DAN] and db.row["approved_by_ref"] == DAN
    assert db.writes_of("approver_approve_meta_template_request_v1")[0]["p_fingerprint"] == FINGERPRINT


def test_the_chat_and_the_page_send_exactly_the_same() -> None:
    chat, _, by_chat = _client()
    assert _submit(chat).status_code == 200
    page, _, by_page = _signed()
    _send(page)
    assert [r.content for r in by_chat.creates] == [r.content for r in by_page.creates]


def test_the_session_of_a_send_is_short_and_revoked_even_when_meta_fails() -> None:
    graph = Graph()
    graph.create_answer = httpx.Response(400, json={"error": {"code": 190}})
    client, db, _ = _client(graph=graph)
    data = _submit(client).json()["data"]
    assert data["result"] == "no_llego_a_meta" and "clave de Meta" in data["send_error_text"]
    assert "190" not in json.dumps(data)
    names = [name for name, _ in db.calls]
    assert names[:3] == ["begin_flow_approval_oidc_v1", "consume_flow_approval_oidc_v1",
                         "create_flow_approval_session_v1"]
    assert names[-1] == "revoke_flow_approval_session_v1"
    used = {body["p_session_hash"] for name, body in db.calls if "p_session_hash" in body}
    assert len(used) == 1


def test_someone_outside_the_list_sends_nothing_and_opens_no_session() -> None:
    client, db, graph = _client()
    response = _submit(client, user=OUTSIDER)
    assert (response.status_code, response.json()["detail"]) == (403, "not_an_approver")
    assert db.calls == [] and graph.requests == []


def test_without_the_yes_of_the_person_nothing_is_sent() -> None:
    client, db, graph = _client()
    response = _submit(client, confirmed=False)
    assert (response.status_code, response.json()["detail"]) == (409, "confirmation_required")
    assert _submit(client, confirmed="si").status_code == 422
    assert _submit(client, user=OUTSIDER, confirmed=False).json()["detail"] == "not_an_approver"
    assert graph.requests == [] and db.actors == []


def test_without_the_token_of_the_plugin_nothing_happens() -> None:
    client, db, graph = _client()
    assert _submit(client, Authorization="Bearer " + "x" * 48).status_code == 401
    assert client.get(f"{AE}/meta-templates/{NAME}").status_code == 401
    assert db.calls == [] and graph.requests == []


def test_a_repeated_send_does_not_create_another_template() -> None:
    client, _, graph = _client()
    assert _submit(client).json()["data"]["result"] == "enviada"
    assert _submit(client).json()["data"]["result"] == "ya_enviada"
    assert len(graph.creates) == 1


@pytest.mark.parametrize(("row", "revision", "code"), [
    ({}, 2, "meta_template_revision_mismatch"),
    ({"status": "borrador", "effective_status": "borrador", "fingerprint": None}, 1, "meta_template_not_validated"),
    ({"effective_status": "vencida"}, 1, "meta_template_request_expired"),
])
def test_what_is_not_the_validated_revision_does_not_reach_meta(row: dict, revision: int, code: str) -> None:
    db = TemplateDb()
    db.row = _validated_row(**row)
    client, _, graph = _client(db)
    response = _submit(client, revision=revision)
    assert (response.status_code, response.json()["detail"]) == (409, code)
    assert graph.requests == [] and db.calls[-1][0] == "revoke_flow_approval_session_v1"


def test_a_template_with_image_or_video_is_only_sent_from_the_page() -> None:
    # Mandarla aprueba tambien el medio, y en el chat la persona no lo ve.
    client, db, graph = _client()
    db.row["draft"]["encabezado_medio"] = "7c9e6679-7425-40de-944b-e07fc1f90ae7"
    response = _submit(client)
    assert (response.status_code, response.json()["detail"]) == (409, "template_submit_page_only")
    assert graph.creates == [] and db.writes_of("approver_approve_meta_template_request_v1") == []


def test_the_daily_cap_also_holds_from_the_chat() -> None:
    db = TemplateDb()
    db.sent_in_last_day = 5
    client, _, graph = _client(db)
    response = _submit(client)
    assert (response.status_code, response.json()["detail"]) == (409, "meta_template_daily_cap")
    assert graph.requests == []


def test_an_answer_that_was_not_recorded_says_so() -> None:
    db = TemplateDb()
    db.record_down = True
    data = _submit(_client(db)[0]).json()["data"]
    assert (data["result"], data["send_error_text"]) == ("meta_sin_registrar", None)


@pytest.mark.parametrize(("overrides", "ready"), [
    ({}, False),
    ({"supabase_service_role_key": "v" * 48}, False),
    ({"supabase_service_role_key": "v" * 48, "meta_templates_slack_bot_token": "xoxb-prueba"}, True),
])
def test_the_notice_is_promised_only_when_it_can_go_out(overrides: dict, ready: bool) -> None:
    assert _submit(_client(**overrides)[0]).json()["data"]["notice_in_thread"] is ready


def test_the_log_does_not_say_who_sent_it_nor_the_text(caplog: pytest.LogCaptureFixture) -> None:
    client, db, _ = _client()
    with caplog.at_level(logging.INFO):
        _submit(client)
    logged = "\n".join(record.getMessage() for record in caplog.records if record.name.startswith("bridge"))
    assert "route=submit" in logged and DAN not in logged and db.row["draft"]["cuerpo"][:20] not in logged


# ------------------------------------------------------------------- el flag


def test_with_the_flag_off_only_the_page_sends() -> None:
    client, db, graph = _client(meta_templates_chat_submit_enabled=False)
    for response in (_submit(client), client.get(f"{AE}/meta-templates/{NAME}", headers=AUTH)):
        assert (response.status_code, response.json()["detail"]) == (404, "Not Found")
    assert client.get(PAGE).status_code != 404
    assert db.template_calls == [] and graph.requests == []


def test_the_flag_needs_the_templates() -> None:
    with pytest.raises(ValueError, match="META_TEMPLATES_CHAT_SUBMIT_ENABLED requires"):
        template_chat_submit.check_settings(_settings(**{**ENABLED, **ON, "meta_templates_enabled": False}))


# ------------------------------------------------------------------- mirarla en Meta


def _outside(status: str = "APPROVED", **extra: object) -> dict:
    """Una pedida a mano en la cuenta de WhatsApp: el Automation Expert no tiene ninguna solicitud."""
    return {"id": "998877", "name": "att1_bienvenida_a_mano_01", "language": "es_MX", "status": status,
            "category": "UTILITY", "components": [{"type": "BODY", "text": "Hola"}], **extra}


def _check(template: dict | None, chatwoot: Chatwoot | None = None) -> dict:
    graph = Graph()
    graph.templates = [] if template is None else [template]
    client, db, _ = _client(graph=graph, chatwoot=chatwoot)
    response = client.get(f"{AE}/meta-templates/att1_bienvenida_a_mano_01", headers=AUTH)
    assert response.status_code == 200, response.text
    assert db.calls == [] and graph.creates == []
    return response.json()["data"]


def test_a_template_requested_outside_is_seen_and_becomes_usable_at_once() -> None:
    chatwoot = Chatwoot(arriving=copy.deepcopy(_outside()))
    data = _check(_outside(), chatwoot)
    assert data["found"] is True and chatwoot.synced == 1
    assert data["templates"] == [{"language": "es_MX", "status": "APPROVED", "category": "UTILITY",
                                  "rejected_reason": None, "ready_to_use": True}]


def test_approved_but_still_out_of_the_catalog_is_not_ready() -> None:
    assert _check(_outside(), Chatwoot())["templates"][0]["ready_to_use"] is False


def test_pending_and_rejected_do_not_ask_for_a_sync() -> None:
    chatwoot = Chatwoot()
    assert _check(_outside("PENDING"), chatwoot)["templates"][0]["status"] == "PENDING"
    rejected = _check(_outside("REJECTED", rejected_reason="PROMOTIONAL"), chatwoot)["templates"][0]
    assert (rejected["rejected_reason"], rejected["ready_to_use"]) == ("PROMOTIONAL", False)
    assert chatwoot.synced == 0


def test_a_name_that_meta_does_not_have_and_a_bad_name() -> None:
    assert _check(None) == {"name": "att1_bienvenida_a_mano_01", "found": False, "templates": []}
    client, _, graph = _client()
    assert client.get(f"{AE}/meta-templates/No-Es-Un-Nombre", headers=AUTH).status_code == 422
    assert graph.requests == []


def test_meta_down_does_not_say_the_template_does_not_exist() -> None:
    class Down(Graph):
        def handler(self, request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("sin meta", request=request)

    client, _, _ = _client(graph=Down())
    response = client.get(f"{AE}/meta-templates/{NAME}", headers=AUTH)
    assert (response.status_code, response.json()["detail"]) == (503, "meta_templates_unavailable")
