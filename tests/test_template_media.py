"""El medio del encabezado de una plantilla (template-header-media-v1, G1-17 E3): reglas, rutas del AE, pagina y
revision diaria.

Los datos son los del envio real del 2026-12-10: la plantilla ``att1_entrevista_vouch_03`` del catalogo de la
bandeja 11 (``tests/fixtures/bulk_send_worker/att1_vouch_video_inbox_11_20261210.json``, de E2) y el video de su
encabezado (``tests/fixtures/header_media/``, de E1): la cabecera real del MP4 (ftyp + moov, H.264 High + AAC LC)
seguida de ceros hasta el peso real (15.062.393 bytes), servida por un transporte falso y bajada con la
``probe_media`` de verdad. Las plantillas sin encabezado son las del carrito de la misma bandeja.

La base es un emulador con lo que le importa a cada pieza; lo que la base hace de verdad (estados, huella, el
reemplazo de D-f, permisos, recheo) lo prueba ``tests/sql/followup_engine/real_postgres_template_header_media.py``
contra un Postgres real.
"""

from __future__ import annotations

import asyncio
import copy
from datetime import UTC, datetime
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from test_agent_product_routes import AE_KEY, ASKER, CHANGE
from test_flow_approval_page import (
    CLIENT_ID,
    CLIENT_SECRET,
    DAN,
    DB_KEY,
    ORIGIN,
    OUTSIDER,
    FakeProducer,
    PostgrestEmulator,
    SlackEmulator,
    _Clock,
    _NoSupabase,
    _settings,
    _sign_in,
    _SlackRuntime,
)

from bridge import flow_approval, template_header_media as rules, template_media_api
from bridge.app import create_app
from bridge.flow_change_api import EntryRefused, FlowChangeStore
from bridge.header_media_probe import MediaCheck, probe_media
from bridge.template_media_recheck import TemplateMediaRechecker

FIXTURES = Path(__file__).parent / "fixtures"
VOUCH = json.loads((FIXTURES / "bulk_send_worker" / "att1_vouch_video_inbox_11_20261210.json").read_text("utf-8"))
CARRITO = json.loads((FIXTURES / "chatwoot_message_templates_inbox_11_carrito_20261018.json").read_text("utf-8"))
ORIGEN = json.loads((FIXTURES / "header_media" / "ORIGEN.json").read_text("utf-8"))
HEAD = (FIXTURES / "header_media" / "att1_vouch_nina_mp4_head_20261210.bin").read_bytes()
REAL = ORIGEN["att1_vouch_nina_mp4_head_20261210.bin"]
LINK = REAL["link"]
SIZE = REAL["bytes_del_archivo"]
TEMPLATE = "att1_entrevista_vouch_03"
CATALOG = [copy.deepcopy(VOUCH["catalog_template"]), *copy.deepcopy(CARRITO["message_templates"])]
NOW = datetime(2026, 12, 10, 23, 0, tzinfo=UTC)
MEDIA = "6c1d2e3f-4444-4a5b-8c6d-000000000001"
OLD = "6c1d2e3f-4444-4a5b-8c6d-000000000002"
INSTANCE = {"tenant_ref": "lancemos", "ally_ref": "att1"}
SERVICE_KEY = "s" * 48


def _video() -> bytes:
    """La cabecera real del video y ceros hasta el peso real: el mdat queda del tamano que declara."""
    return HEAD + b"\0" * (SIZE - len(HEAD))


VIDEO = _video()


def _serve(body: bytes | None = None, *, status: int = 200, content_type: str = "video/mp4"):
    """El CDN de GHL falso: sirve ``body`` (el video) en el link."""
    served = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        served["count"] += 1
        return httpx.Response(status, content=VIDEO if body is None else body,
                              headers={"content-type": content_type})

    async def probe(url: str, media_type: str) -> MediaCheck:
        return await probe_media(url, media_type, transport=httpx.MockTransport(handler))

    return probe, served


SHA = asyncio.run(_serve()[0](LINK, "video")).sha256


# ------------------------------------------------------------------ las reglas


def _proposal(**changes: Any) -> rules.MediaProposal:
    return rules.parse_proposal({"plantilla": TEMPLATE, "url": LINK, **changes})


def test_the_real_video_passes_the_probe_with_its_codecs() -> None:
    check = asyncio.run(_serve()[0](LINK, "video"))
    assert check.ok and check.size == SIZE and check.content_type == "video/mp4"
    assert (check.video_codec, check.audio_codec) == ("avc1", "mp4a")
    assert check.heavy  # 15 MB: pasa el aviso de 8 MB


def test_the_target_is_the_video_header_of_the_real_template() -> None:
    chosen = rules.target(_proposal(), CATALOG, manifest_images=frozenset())
    assert chosen.ok and (chosen.language, chosen.header_format, chosen.media_type) == ("es_MX", "VIDEO", "video")


@pytest.mark.parametrize(("proposal", "manifest", "code"), [
    ({"plantilla": "att1_carrito_abandonado_01"}, frozenset(), "plantilla_sin_encabezado_de_medio"),
    ({"plantilla": "att1_no_existe"}, frozenset(), "plantilla_no_existe"),
    ({"idioma": "es_AR"}, frozenset(), "idioma_no_existe"),
    ({}, frozenset({TEMPLATE}), "plantilla_declarada_en_el_manifiesto"),  # D-c: el manifiesto manda
])
def test_what_blocks_the_target(proposal: dict, manifest: frozenset, code: str) -> None:
    chosen = rules.target(_proposal(**proposal), CATALOG, manifest_images=manifest)
    assert [block["code"] for block in chosen.blocks] == [code]


def test_a_template_meta_has_not_approved_is_blocked() -> None:
    catalog = copy.deepcopy(CATALOG)
    catalog[0]["status"] = "PENDING"
    chosen = rules.target(_proposal(), catalog, manifest_images=frozenset())
    assert [block["code"] for block in chosen.blocks] == ["plantilla_no_aprobada"]


def test_evaluate_freezes_what_the_bridge_measured_and_warns() -> None:
    chosen = rules.target(_proposal(), CATALOG, manifest_images=frozenset())
    check = asyncio.run(_serve()[0](LINK, "video"))
    published = [{"plantilla": TEMPLATE, "idioma": "es_MX", "inbox_id": 11}]
    evaluation = rules.evaluate(chosen, LINK, check, inbox_id=11, checked_at=NOW, published=published)
    assert evaluation.ok
    assert [item["code"] for item in evaluation.warnings] == ["medio_pesado", "reemplaza_medio_publicado"]
    assert evaluation.media == {
        "inbox_id": 11, "template_name": TEMPLATE, "language": "es_MX", "header_format": "VIDEO",
        "media_type": "video", "url": LINK, "sha256": SHA, "bytes": SIZE, "content_type": "video/mp4",
        "video_codec": "avc1", "audio_codec": "mp4a", "checked_at": "2026-12-10T23:00:00Z"}


@pytest.mark.parametrize(("url", "body", "code"), [
    ("https://files.leadconnectorhq.com/file/x/att1 vouch.mp4", None, "link_invalido"),
    (LINK, b"<html>no es un video</html>", "medio_no_sirve"),
])
def test_evaluate_blocks_a_link_that_does_not_serve(url: str, body: bytes | None, code: str) -> None:
    chosen = rules.target(_proposal(), CATALOG, manifest_images=frozenset())
    probe, _ = _serve(body, content_type="video/mp4" if body is None else "text/html")
    evaluation = rules.evaluate(chosen, url, asyncio.run(probe(url, "video")), inbox_id=11, checked_at=NOW)
    assert not evaluation.ok and code in [block["code"] for block in evaluation.blocks]


def test_a_proposal_only_takes_template_language_and_link() -> None:
    for raw in ({"plantilla": TEMPLATE, "url": LINK, "sha256": "a" * 64},
                {"plantilla": TEMPLATE, "url": "http://files.leadconnectorhq.com/x.mp4"},
                {"plantilla": "Att1 Vouch", "url": LINK}):
        with pytest.raises(rules.MediaProposalInvalid):
            rules.parse_proposal(raw)


# ------------------------------------------------------------------ las rutas del AE


class AgentDb:
    """Las cuatro funciones del agente de 20261211200000, con lo que les importa a las rutas."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.row: dict[str, Any] | None = None
        self.published: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {AE_KEY}"
        name = request.url.path.rsplit("/", 1)[1]
        body = json.loads(request.content)
        assert body["p_instance"] == INSTANCE
        self.calls.append((name, body))
        if name == "save_template_header_media_draft_v1":
            media = body["p_media"]
            self.row = {"media_id": MEDIA, "status": "borrador", "revision": 1, "plantilla": media["template_name"],
                        "idioma": media["language"], "formato": media["header_format"],
                        "medio": {"tipo": media["media_type"], "url": media["url"], "sha256": media["sha256"]}}
            return httpx.Response(200, json={"ok": True, "media_id": MEDIA, "revision": 1, "status": "borrador"})
        if name == "record_template_header_media_validation_v1":
            assert self.row is not None
            if body["p_result"]["blocks"]:
                return httpx.Response(200, json={"ok": True, "status": "borrador"})
            self.row["status"] = "validada"
            return httpx.Response(200, json={"ok": True, "status": "validada", "fingerprint": "f" * 64,
                                             "expires_at": "2026-12-11T23:00:00Z"})
        if name == "get_template_header_media_v1":
            if self.row is None:
                return httpx.Response(404, json={"code": "P0002", "message": "template_media_not_found"})
            return httpx.Response(200, json=copy.deepcopy(self.row))
        if name == "list_template_header_media_v1":
            return httpx.Response(200, json={"media": [self.row] if self.row else [], "published": self.published,
                                             "open": 1 if self.row else 0, "open_limit": 5,
                                             "database_at": "2026-12-10T23:00:00Z"})
        raise AssertionError(name)

    def bodies(self, name: str) -> list[dict]:
        return [body for called, body in self.calls if called == name]


class Inbox:
    def __init__(self, catalog: list[dict] | None = None) -> None:
        self.catalog = catalog if catalog is not None else CATALOG

    async def get_inbox(self, *, inbox_id: int) -> dict:
        assert inbox_id == 11
        return {"id": 11, "message_templates": copy.deepcopy(self.catalog)}


def _routes(db: AgentDb | None = None, *, body: bytes | None = None,
            inbox: Inbox | None = None) -> tuple[TestClient, AgentDb, dict]:
    db = db or AgentDb()
    app = FastAPI()

    @app.exception_handler(EntryRefused)
    async def entry_refused(_: Any, error: EntryRefused) -> JSONResponse:  # el de flow_change_api, en create_app
        return JSONResponse(status_code=422, content={"detail": error.code, "reason": error.reason})

    probe, served = _serve(body)
    template_media_api.register_template_media_routes(
        app, token=CHANGE["automation_expert_change_token"],
        store=template_media_api.TemplateMediaStore(base_url="https://att1-rest.internal", db_key=AE_KEY,
                                                    transport=httpx.MockTransport(db.handler)),
        chatwoot=inbox or Inbox(), tenant_ref="lancemos", ally_ref="att1", inbox_id=11,
        manifest_images=frozenset(), approval_origin=ORIGIN, probe=probe, git_sha="abc1234", now=lambda: NOW)
    return TestClient(app), db, served


AUTH = {"Authorization": f"Bearer {CHANGE['automation_expert_change_token']}"}


def _propose(client: TestClient, **media: Any) -> httpx.Response:
    return client.post(template_media_api.ROUTES, headers=AUTH, json={
        "media": {"plantilla": TEMPLATE, "url": LINK, **media}, "purpose": "El video de Nina para la entrevista",
        "requested_by": ASKER})


def test_without_the_key_nothing_answers() -> None:
    client, db, served = _routes()
    assert client.post(template_media_api.ROUTES, json={}).status_code == 401
    assert client.get(template_media_api.ROUTES).status_code == 401
    assert db.calls == [] and served["count"] == 0


def test_proposing_downloads_the_file_and_saves_what_the_bridge_measured() -> None:
    client, db, served = _routes()
    response = _propose(client)
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["media_id"] == MEDIA and data["status"] == "borrador"
    assert [item["code"] for item in data["warnings"]] == ["medio_pesado"]
    assert data["preview"]["archivo"] == {"sirve": True, "tipo": "video", "content_type": "video/mp4", "bytes": SIZE,
                                          "codecs": "H.264 + AAC", "pesado": True, "problema": None}
    assert "sha256" not in json.dumps(data)  # la huella no se le muestra al modelo
    (saved,) = db.bodies("save_template_header_media_draft_v1")
    assert saved["p_media"]["sha256"] == SHA and saved["p_media"]["bytes"] == SIZE
    assert saved["p_media"]["video_codec"] == "avc1" and saved["p_media"]["checked_at"] == "2026-12-10T23:00:00Z"
    assert served["count"] == 1


def test_a_template_without_a_media_header_is_blocked_and_nothing_is_saved() -> None:
    client, db, served = _routes()
    response = _propose(client, plantilla="att1_carrito_abandonado_01")
    assert response.status_code == 422
    assert response.json()["detail"] == "template_media_blocked"
    assert [block["code"] for block in response.json()["data"]["blocks"]] == ["plantilla_sin_encabezado_de_medio"]
    assert db.bodies("save_template_header_media_draft_v1") == [] and served["count"] == 0


def test_the_model_cannot_bring_size_or_hash() -> None:
    client, db, _ = _routes()
    assert _propose(client, sha256="a" * 64).status_code == 422
    assert db.calls == []


def test_a_file_that_is_not_a_video_is_blocked() -> None:
    client, db, _ = _routes(body=b"<html></html>")
    response = _propose(client)
    assert response.status_code == 422
    assert [block["code"] for block in response.json()["data"]["blocks"]] == ["medio_no_sirve"]
    assert db.bodies("save_template_header_media_draft_v1") == []


def test_validating_rereads_the_file_and_leaves_the_approval_link(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SETTER_VERSION", "v1.50.0")
    monkeypatch.setenv("GIT_SHA", "abc1234")
    client, db, served = _routes()
    assert _propose(client).status_code == 201
    response = client.post(f"{template_media_api.ROUTES}/{MEDIA}/validate", headers=AUTH,
                           json={"revision": 1, "requested_by": ASKER})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["status"] == "validada" and data["blocks"] == []
    assert data["approval_url"] == f"{ORIGIN}/flow-approval/m/{MEDIA}"
    (recorded,) = db.bodies("record_template_header_media_validation_v1")
    assert recorded["p_sha256"] == SHA and recorded["p_validator"]["contract"] == rules.CONTRACT
    assert served["count"] == 2


def test_if_the_file_changed_since_proposing_it_does_not_validate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SETTER_VERSION", "v1.50.0")
    monkeypatch.setenv("GIT_SHA", "abc1234")
    client, db, _ = _routes()
    assert _propose(client).status_code == 201
    assert db.row is not None
    db.row["medio"]["sha256"] = "0" * 64  # lo que se guardo al proponer no es lo que baja hoy
    response = client.post(f"{template_media_api.ROUTES}/{MEDIA}/validate", headers=AUTH,
                           json={"revision": 1, "requested_by": ASKER})
    data = response.json()["data"]
    assert data["status"] == "borrador" and "approval_url" not in data
    assert [block["code"] for block in data["blocks"]] == ["medio_cambio"]


def test_the_list_says_what_is_published_and_what_the_manifest_declares() -> None:
    client, db, _ = _routes()
    db.published = [{"media_id": OLD, "plantilla": TEMPLATE, "idioma": "es_MX"}]
    response = client.get(template_media_api.ROUTES, headers=AUTH)
    assert response.status_code == 200
    assert response.json()["data"]["published"] == db.published and response.json()["data"]["manifest"] == []
    assert client.get(template_media_api.ROUTES, headers=AUTH, params={"estado": "otras"}).status_code == 422


def test_proposing_again_for_a_published_template_warns_it_replaces() -> None:
    client, db, _ = _routes()
    db.published = [{"media_id": OLD, "plantilla": TEMPLATE, "idioma": "es_MX", "inbox_id": 11}]
    data = _propose(client).json()["data"]
    assert [item["code"] for item in data["warnings"]] == ["medio_pesado", "reemplaza_medio_publicado"]


# ------------------------------------------------------------------ el flag y el arranque


def test_with_the_flag_off_nothing_exists() -> None:
    app = create_app(_settings(**CHANGE), supabase_client=_NoSupabase(),  # type: ignore[arg-type]
                     chatwoot_client=Inbox())  # type: ignore[arg-type]
    client = TestClient(app, base_url=ORIGIN)
    assert client.post(template_media_api.ROUTES, headers=AUTH, json={}).status_code == 404
    assert client.get(f"/flow-approval/m/{MEDIA}", follow_redirects=False).status_code == 404
    assert app.state.template_media_rechecker is None


@pytest.mark.parametrize(("overrides", "message"), [
    ({"automation_expert_change_enabled": False}, "requires AUTOMATION_EXPERT_CHANGE_ENABLED"),
    ({"flow_approval_enabled": False}, "requires FLOW_APPROVAL_ENABLED"),
])
def test_the_flag_needs_the_agent_routes_and_the_page(overrides: dict, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        create_app(_settings(**{**CHANGE, **overrides}, template_media_layer_enabled=True),
                   supabase_client=_NoSupabase())  # type: ignore[arg-type]


# ------------------------------------------------------------------ la pagina


def _view(**changes: Any) -> dict[str, Any]:
    row = {"media_id": MEDIA, "status": "validada", "effective_status": "validada", "revision": 1,
           "plantilla": TEMPLATE, "idioma": "es_MX", "formato": "VIDEO",
           "medio": {"tipo": "video", "url": LINK, "sha256": SHA, "bytes": SIZE, "content_type": "video/mp4",
                     "video_codec": "avc1", "audio_codec": "mp4a", "medido_en": "2026-12-10T23:00:00Z"},
           "recheo": {"estado": None, "ultimo": None, "problema": None},
           "advertencias": [{"code": "medio_pesado", "field": "url"}], "purpose": "El video de Nina",
           "fingerprint": "f" * 64, "expires_at": "2026-12-11T23:00:00Z", "publicada_actual": None, "events": []}
    row.update(changes)
    return row


class PageDb(PostgrestEmulator):
    """Las funciones de la pagina de 20261211200000, con lo que la pagina mira de ellas."""

    def __init__(self) -> None:
        super().__init__()
        self.media: dict[str, Any] = _view()
        self.media_calls: list[tuple[str, dict]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        name = request.url.path.rsplit("/", 1)[1]
        if "template_header_media" not in name:
            return super().handler(request)
        body = json.loads(request.content)
        self.media_calls.append((name, body))
        session = self._session(body)
        if session is None:
            return self._raise("28000", "flow_approval_session_invalid", 403)
        if body["p_media_id"] != MEDIA:
            return self._raise("P0002", "template_media_not_found", 404)
        row = self.media
        if name == "approver_get_template_header_media_v1":
            return httpx.Response(200, json=copy.deepcopy(row))
        if name == "approver_publish_template_header_media_v1":
            if row["status"] == "publicada":
                return httpx.Response(200, json={"ok": True, "replayed": True, "status": "publicada"})
            if row["effective_status"] == "vencida":
                return httpx.Response(200, json={"ok": False, "reason_code": "template_media_expired"})
            if body["p_fingerprint"] != row["fingerprint"]:
                return self._raise("22023", "template_media_fingerprint_mismatch")
            if body["p_sha256"] != row["medio"]["sha256"]:
                return httpx.Response(200, json={"ok": False, "reason_code": "template_media_file_changed"})
            row.update(status="publicada", effective_status="publicada")
            return httpx.Response(200, json={"ok": True, "replayed": False, "status": "publicada",
                                             "replaced": OLD if row.get("publicada_actual") else None})
        if name == "approver_discard_template_header_media_v1":
            row.update(status="descartada", effective_status="descartada")
            return httpx.Response(200, json={"ok": True, "replayed": False, "status": "descartada"})
        if name == "approver_retire_template_header_media_v1":
            if row["status"] != "publicada":
                return httpx.Response(200, json={"ok": False, "reason_code": "template_media_not_published"})
            row.update(status="retirada", effective_status="retirada")
            return httpx.Response(200, json={"ok": True, "replayed": False, "status": "retirada"})
        raise AssertionError(name)

    def bodies(self, name: str) -> list[dict]:
        return [body for called, body in self.media_calls if called == name]


class RecheckDb:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url.path)
        return httpx.Response(200, json={"media": [], "database_at": "2026-12-10T23:00:00Z"})


def _page_app(db: PageDb | None = None, *, body: bytes | None = None, user: str = DAN,
              producer: FakeProducer | None = None) -> tuple[TestClient, PageDb, dict, FakeProducer]:
    db = db or PageDb()
    producer = producer or FakeProducer()
    slack, clock = SlackEmulator(), _Clock()
    approval = flow_approval.ApprovalStore(base_url="https://att1-rest.internal", db_key=DB_KEY,
                                           transport=httpx.MockTransport(db.handler))
    oidc = flow_approval.SlackIdTokenClient(client_id=CLIENT_ID, client_secret=CLIENT_SECRET,
                                            transport=httpx.MockTransport(slack.handler), clock=lambda: clock.now)
    probe, served = _serve(body)
    recheck = RecheckDb()
    app = create_app(_settings(**CHANGE, template_media_layer_enabled=True),
                     supabase_client=_NoSupabase(),  # type: ignore[arg-type]
                     chatwoot_client=Inbox(),  # type: ignore[arg-type]
                     slack_runtime=_SlackRuntime(producer),  # type: ignore[arg-type]
                     flow_approval_store=approval, flow_approval_oidc=oidc, template_media_probe=probe,
                     template_media_recheck_store=FlowChangeStore(base_url="https://att1-rest.internal",
                                                                  db_key=SERVICE_KEY,
                                                                  transport=httpx.MockTransport(recheck.handler)))
    client = TestClient(app, base_url=ORIGIN)
    client.__enter__()
    _sign_in(client, slack, clock, user=user)
    return client, db, served, producer


PAGE = f"/flow-approval/m/{MEDIA}"
FORM = {"Content-Type": "application/x-www-form-urlencoded", "Origin": ORIGIN}


def _field(page: str, name: str) -> str:
    match = re.search(rf'name="{name}" value="([^"]+)"', page)
    assert match is not None, name
    return match.group(1)


def _visible(page: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"<style.*?</style>", " ", page, flags=re.S)))


def _post(client: TestClient, action: str, **fields: str) -> httpx.Response:
    return client.post(f"{PAGE}/{action}", content=urlencode(fields), headers=FORM, follow_redirects=False)


def _done(response: httpx.Response) -> str:
    assert response.status_code == 303, response.text
    return parse_qs(urlsplit(response.headers["location"]).query)["hecho"][0]


def _approve(client: TestClient, **fields: str) -> httpx.Response:
    page = client.get(PAGE).text
    return _post(client, "publish", **{"csrf_token": _field(page, "csrf_token"),
                                       "fingerprint": _field(page, "fingerprint"), **fields})


def test_the_page_shows_the_file_without_embedding_it() -> None:
    client, _, served, _ = _page_app()
    page = client.get(PAGE)
    assert page.status_code == 200
    text = _visible(page.text)
    assert "El video de la plantilla att1_entrevista_vouch_03" in text
    assert "video/mp4 , 14.4 MB, H.264 + AAC" in text
    assert "Por ahora no cambia ningún envío" in text and "El archivo es pesado" in text
    assert "<video" not in page.text and "<img" not in page.text  # D-h: un link, nada incrustado
    assert SHA not in page.text
    assert served["count"] == 0  # mirar no baja nada


def test_someone_outside_the_approvers_list_does_not_see_it() -> None:
    client, db, _, _ = _page_app(user=OUTSIDER)
    assert client.get(PAGE, follow_redirects=False).status_code != 200
    assert db.bodies("approver_get_template_header_media_v1") == []


def test_approving_downloads_the_file_again_and_announces_it() -> None:
    client, db, served, producer = _page_app()
    assert _done(_approve(client)) == "publicada"
    (published,) = db.bodies("approver_publish_template_header_media_v1")
    assert published["p_sha256"] == SHA and published["p_fingerprint"] == "f" * 64
    assert served["count"] == 1
    (notice,) = producer.commands
    assert (notice.event_code, notice.reason_code) == ("OPS-005", "medio_aprobado")
    assert notice.component == "flow_approval:medio-att1-entrevista-vouch-03"


def test_if_the_file_changed_it_does_not_approve() -> None:
    db = PageDb()
    db.media["medio"]["sha256"] = "0" * 64
    client, db, _, producer = _page_app(db)
    assert _done(_approve(client)) == "medio_cambio"
    assert db.bodies("approver_publish_template_header_media_v1") == [] and producer.commands == []


def test_if_the_link_does_not_download_it_does_not_approve() -> None:
    client, db, _, _ = _page_app(body=b"no")
    assert _done(_approve(client)) == "link_no_baja"
    assert db.bodies("approver_publish_template_header_media_v1") == []


def test_an_old_fingerprint_does_not_publish() -> None:
    client, db, _, _ = _page_app()
    page = client.get(PAGE).text
    response = _post(client, "publish", csrf_token=_field(page, "csrf_token"), fingerprint="e" * 64)
    assert _done(response) == "template_media_fingerprint_mismatch"
    assert db.bodies("approver_publish_template_header_media_v1") == []


def test_an_expired_media_does_not_publish_and_does_not_download() -> None:
    db = PageDb()
    db.media.update(effective_status="vencida")
    client, db, served, _ = _page_app(db)
    page = client.get(PAGE).text
    assert 'action="/flow-approval/m/' + MEDIA + '/publish"' not in page
    response = _post(client, "publish", csrf_token=_field(page, "csrf_token"), fingerprint="f" * 64)
    assert _done(response) == "template_media_expired" and served["count"] == 0


def test_the_page_warns_it_replaces_the_published_one() -> None:
    db = PageDb()
    db.media["publicada_actual"] = {"media_id": OLD, "url": "https://files.leadconnectorhq.com/file/x/viejo.mp4"}
    client, _, _, _ = _page_app(db)
    assert "Si aprobás este, reemplaza al otro" in _visible(client.get(PAGE).text)


def test_discarding() -> None:
    client, db, _, _ = _page_app()
    page = client.get(PAGE).text
    assert _done(_post(client, "discard", csrf_token=_field(page, "csrf_token"))) == "descartada"
    (discarded,) = db.bodies("approver_discard_template_header_media_v1")
    assert discarded["p_reason"] == "descartado desde la pagina de aprobacion"


def test_retiring_a_published_one_announces_it_without_downloading() -> None:
    db = PageDb()
    db.media.update(status="publicada", effective_status="publicada")
    client, db, served, producer = _page_app(db)
    page = client.get(PAGE).text
    assert _done(_post(client, "retire", csrf_token=_field(page, "csrf_token"), motivo="otro video")) == "retirada"
    (retired,) = db.bodies("approver_retire_template_header_media_v1")
    assert retired["p_reason"] == "otro video" and served["count"] == 0
    (notice,) = producer.commands
    assert (notice.event_code, notice.reason_code) == ("OPS-003", "medio_retirado")


def test_without_the_csrf_it_writes_nothing() -> None:
    client, db, _, _ = _page_app()
    client.get(PAGE)
    response = _post(client, "publish", csrf_token="x" * 43, fingerprint="f" * 64)
    assert response.status_code in (303, 403)
    assert db.bodies("approver_publish_template_header_media_v1") == []


def test_a_media_with_a_problem_says_so() -> None:
    db = PageDb()
    db.media.update(status="publicada", effective_status="publicada",
                    recheo={"estado": "con_problema", "ultimo": "2026-12-11T23:00:00Z",
                            "problema": "no se pudo bajar (HTTP 404)"})
    client, _, _, _ = _page_app(db)
    assert "La revisión diaria encontró un problema con el link: no se pudo bajar (HTTP 404)" in _visible(
        client.get(PAGE).text)


# ------------------------------------------------------------------ la revision diaria


class ServiceDb:
    """``resolve`` y ``record_check`` de service_role, con el ``changed`` de la base."""

    def __init__(self, sha: str | None = SHA) -> None:
        self.state = "ok"
        self.sha = sha
        self.recorded: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {SERVICE_KEY}"
        name = request.url.path.rsplit("/", 1)[1]
        body = json.loads(request.content)
        if name == "resolve_template_header_media_v1":
            assert body == {"p_instance": INSTANCE, "p_inbox_id": 11}
            return httpx.Response(200, json={"media": [{"media_id": MEDIA, "plantilla": TEMPLATE, "idioma": "es_MX",
                                                        "tipo": "video", "url": LINK, "sha256": self.sha}],
                                             "database_at": "2026-12-11T23:00:00Z"})
        assert name == "record_template_header_media_check_v1"
        self.recorded.append(body)
        new = "ok" if body["p_problem"] is None else "con_problema"
        changed, self.state = new != self.state, new
        return httpx.Response(200, json={"ok": True, "check_state": new, "changed": changed})


def _rechecker(db: ServiceDb, body: bytes | None = None, status: int = 200) -> tuple[TemplateMediaRechecker, list]:
    notices: list[tuple[str, str, str, str]] = []

    async def notify(event_code: str, what: str, key_ref: str, key: str) -> None:
        notices.append((event_code, what, key_ref, key))

    probe, _ = _serve(body, status=status)
    rechecker = TemplateMediaRechecker(
        store=FlowChangeStore(base_url="https://att1-rest.internal", db_key=SERVICE_KEY,
                              transport=httpx.MockTransport(db.handler)),
        instance=INSTANCE, inbox_id=11, probe=probe, notify=notify, now=lambda: NOW)
    return rechecker, notices


def test_the_daily_check_of_a_good_link_records_ok_and_does_not_notify() -> None:
    db = ServiceDb()
    rechecker, notices = _rechecker(db)
    assert asyncio.run(rechecker.run_once()) == {"revisados": 1, "ok": 1, "con_problema": 0, "avisos": 0}
    assert db.recorded == [{"p_instance": INSTANCE, "p_media_id": MEDIA, "p_sha256": SHA, "p_problem": None}]
    assert notices == []


def test_a_link_that_stops_downloading_is_noticed_once_and_its_recovery_too() -> None:
    db = ServiceDb()
    broken, notices = _rechecker(db, status=404)
    asyncio.run(broken.run_once())
    asyncio.run(broken.run_once())
    assert db.recorded[0]["p_problem"] == "no se pudo bajar (HTTP 404)"
    assert notices == [("OPS-006", "medio_con_problema", "medio-att1-entrevista-vouch-03",
                        f"{MEDIA}:2026-12-10:problema")]
    fixed, notices = _rechecker(db)
    asyncio.run(fixed.run_once())
    assert notices == [("OPS-005", "medio_volvio_a_bajar", "medio-att1-entrevista-vouch-03",
                        f"{MEDIA}:2026-12-10:ok")]


def test_a_link_whose_file_changed_is_a_problem() -> None:
    db = ServiceDb(sha="0" * 64)
    rechecker, notices = _rechecker(db)
    asyncio.run(rechecker.run_once())
    assert db.recorded[0]["p_problem"] == "el archivo del link cambio desde que se aprobo"
    assert db.recorded[0]["p_sha256"] == SHA
    assert [notice[1] for notice in notices] == ["medio_con_problema"]


def test_if_the_base_does_not_answer_the_loop_survives() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"code": "XX000", "message": "algo"})

    rechecker = TemplateMediaRechecker(
        store=FlowChangeStore(base_url="https://att1-rest.internal", db_key=SERVICE_KEY,
                              transport=httpx.MockTransport(down)),
        instance=INSTANCE, inbox_id=11, probe=_serve()[0])
    assert asyncio.run(rechecker.refresh()) is False and rechecker.failures == 1
