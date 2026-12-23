"""El AE pide a Meta una plantilla con imagen o video (G1-17 E5, template-header-media-v1 §10).

Cuatro piezas, cada una con su rojo:

1. ``MetaTemplatesClient.upload_media``: los dos ``POST`` de la Resumable Upload API contra un servidor falso con
   la forma de la referencia de Meta (abrir la sesion con largo y tipo, mandar el archivo con ``file_offset: 0``
   y ``Authorization: OAuth``). **Sin captura real:** las respuestas siguen la documentacion; se confirma en E7.
2. El borrador (``template_request``): ``encabezado_medio`` es un uuid, nunca junto con ``encabezado``; el pedido
   de Meta lleva el HEADER con el formato del medio y el marcador ``<pendiente>``; la burbuja dice «[video]».
3. La propuesta del medio (``template_header_media.target``): ``para_crear`` elige una plantilla que todavia no
   esta en el catalogo, solo con el flag y con idioma.
4. «Mandar a Meta» en la pagina (``template_approval``), con la app entera: lee el medio con la sesion, lo
   vuelve a bajar, compara el sha256, lo publica si estaba validado, lo sube y crea la plantilla con el ``h``.
   Un archivo cambiado, un medio vencido o el flag apagado no llegan a Meta.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from test_flow_approval_page import CLIENT_ID, CLIENT_SECRET, DB_KEY, ORIGIN, FakeChatwoot, SlackEmulator, _Clock
from test_flow_approval_page import _NoSupabase, _settings, _sign_in
from test_template_approval import ENABLED, FINGERPRINT, REQUEST, TOKEN, WABA, GraphServer, TemplateDb
from test_template_approval import REAL, _ATT1, _done, _page, _send, _validated_row

from bridge import flow_approval, template_approval, template_header_media, template_request
from bridge.app import create_app
from bridge.header_media_probe import MediaCheck
from bridge.instance_manifest import InstanceManifest
from bridge.approved_templates import TemplateHeaderMedia
from bridge.flow_change_api import FlowChangeStore
from bridge.meta_templates import MetaTemplatesClient, MetaTemplatesError

APP_ID = "1234567890123456"
MEDIA = "3f2a9c1e-5b7d-4e8f-9a0b-1c2d3e4f5a6b"
VIDEO = b"\x00\x00\x00\x18ftypmp42" + b"v" * 4096
VIDEO_SHA = hashlib.sha256(VIDEO).hexdigest()
LINK = "https://assets.cdn.filesafe.space/att1/media/bienvenida.mp4"
HANDLE = "4::aW1hZ2UvbXA0:ARb-ejemplo-de-handle"
UPLOAD_ID = "upload:MTphdHRhY2htZW50OjEyMzQ=?sig=ARaBcDeF"


# --------------------------------------------------------------- 1. la subida

class UploadServer:
    """La Resumable Upload API falsa, con la forma de la referencia (sin captura real)."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.open_answer: dict | None = None
        self.send_answer: dict | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.method == "POST" and TOKEN not in str(request.url)
        if request.url.path == f"/v23.0/{APP_ID}/uploads":
            assert request.headers["authorization"] == f"Bearer {TOKEN}"
            return httpx.Response(200, json={"id": UPLOAD_ID} if self.open_answer is None else self.open_answer)
        assert request.url.path == "/v23.0/upload:MTphdHRhY2htZW50OjEyMzQ="
        assert request.headers["authorization"] == f"OAuth {TOKEN}" and request.headers["file_offset"] == "0"
        return httpx.Response(200, json={"h": HANDLE} if self.send_answer is None else self.send_answer)


def _client(server: UploadServer, *, app_id: str | None = APP_ID) -> MetaTemplatesClient:
    return MetaTemplatesClient(access_token=TOKEN, waba_id=WABA, app_id=app_id,
                               transport=httpx.MockTransport(server.handler))


def test_the_upload_opens_the_session_sends_the_whole_file_and_returns_the_handle() -> None:
    server = UploadServer()
    assert asyncio.run(_client(server).upload_media(VIDEO, "video/mp4")) == HANDLE
    opened, sent = server.requests
    assert dict(opened.url.params) == {"file_length": str(len(VIDEO)), "file_type": "video/mp4"}
    assert sent.content == VIDEO and sent.url.params["sig"] == "ARaBcDeF"


@pytest.mark.parametrize(("data", "content_type"), [(b"", "video/mp4"), (VIDEO, "video/quicktime"),
                                                    (VIDEO, "image/webp")], ids=["vacio", "mov", "webp"])
def test_an_empty_file_or_a_type_meta_does_not_take_never_leaves(data: bytes, content_type: str) -> None:
    server = UploadServer()
    with pytest.raises(MetaTemplatesError) as error:
        asyncio.run(_client(server).upload_media(data, content_type))
    assert error.value.code == "meta_upload_invalid" and server.requests == []


def test_without_the_app_id_there_is_no_upload() -> None:
    server = UploadServer()
    with pytest.raises(MetaTemplatesError) as error:
        asyncio.run(_client(server, app_id=None).upload_media(VIDEO, "video/mp4"))
    assert error.value.code == "meta_app_id_missing" and server.requests == []


@pytest.mark.parametrize(("open_answer", "send_answer"), [
    ({"id": "otra-cosa"}, None), ({"id": "upload:x y"}, None), ({}, None),
    (None, {"h": ""}), (None, {"h": "con espacio"}), (None, {}),
])
def test_an_answer_with_another_shape_is_not_taken_as_a_handle(open_answer: dict | None,
                                                                     send_answer: dict | None) -> None:
    server = UploadServer()
    server.open_answer, server.send_answer = open_answer, send_answer
    with pytest.raises(MetaTemplatesError) as error:
        asyncio.run(_client(server).upload_media(VIDEO, "video/mp4"))
    assert error.value.code == "meta_unexpected_answer"


def test_meta_down_is_unreachable() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sin red", request=request)

    client = MetaTemplatesClient(access_token=TOKEN, waba_id=WABA, app_id=APP_ID, transport=httpx.MockTransport(down))
    with pytest.raises(MetaTemplatesError) as error:
        asyncio.run(client.upload_media(VIDEO, "video/mp4"))
    assert error.value.code == "meta_unreachable"


# ------------------------------------------------------------- 2. el borrador

def _media_row(**overrides: object) -> dict:
    """Una solicitud validada con encabezado de video: el borrador real de ATT1 con encabezado_medio."""
    row = _validated_row()
    draft = template_request.parse_template(_raw(encabezado_medio=MEDIA))
    context = template_request.context_from_manifest(_manifest())
    row["draft"] = draft.to_json()
    row["validation"] = {"meta_request": template_request.meta_request(draft, context, header_media_format="VIDEO"),
                         "preview": {"burbuja": template_request.bubble(draft, context, header_media_format="VIDEO")},
                         "result": {"blocks": [], "warnings": []}}
    row.update(overrides)
    return row


def _manifest() -> InstanceManifest:
    return InstanceManifest.from_toml_file(_ATT1 / "instancia.toml")


def _raw(**extra: object) -> dict:
    """La entrada del AE de la plantilla real de ATT1 (la de _validated_row), sin encabezado de texto."""
    raw = copy.deepcopy(REAL["att1_pago_efectivo_confirmado_01"])
    raw["nombre"] = "att1_pago_efectivo_confirmado_02"
    raw.pop("encabezado", None)
    return {**raw, **extra}


def test_the_draft_takes_the_media_id_and_freezes_the_header_with_the_pending_handle() -> None:
    row = _media_row()
    assert row["draft"]["encabezado_medio"] == MEDIA and "encabezado" not in row["draft"]
    [header] = [c for c in row["validation"]["meta_request"]["components"] if c["type"] == "HEADER"]
    assert header == {"type": "HEADER", "format": "VIDEO",
                      "example": {"header_handle": [template_request.HEADER_HANDLE_PENDING]}}
    assert row["validation"]["preview"]["burbuja"]["encabezado"] == "[video]"


@pytest.mark.parametrize("extra", [{"encabezado": "Hola"}, {"encabezado_medio": MEDIA.upper()},
                                   {"encabezado_medio": 7}], ids=["con_texto", "mayusculas", "numero"])
def test_a_media_id_that_is_not_a_uuid_or_comes_with_a_text_header_is_refused(extra: dict) -> None:
    with pytest.raises(template_request.TemplateRequestInvalid):
        template_request.parse_template(_raw(**{"encabezado_medio": MEDIA, **extra}))


def test_the_request_and_the_format_have_to_agree() -> None:
    context = template_request.context_from_manifest(_manifest())
    plain = template_request.parse_template(_raw())
    with pytest.raises(ValueError):
        template_request.meta_request(plain, context, header_media_format="IMAGE")
    with_media = template_request.parse_template(_raw(encabezado_medio=MEDIA))
    with pytest.raises(ValueError):
        template_request.meta_request(with_media, context)


# ------------------------------------------------------------- 3. la propuesta

CATALOG = [{"name": "att1_bienvenida_01", "language": "es_MX", "status": "APPROVED",
            "components": [{"type": "HEADER", "format": "IMAGE"}]}]


def _proposal(**overrides: object) -> template_header_media.MediaProposal:
    raw = {"plantilla": "att1_bienvenida_video_01", "idioma": "es_MX", "url": LINK, "para_crear": "VIDEO", **overrides}
    return template_header_media.parse_proposal({k: v for k, v in raw.items() if v is not None})


def test_para_crear_targets_a_template_that_is_not_in_the_catalog_yet() -> None:
    chosen = template_header_media.target(_proposal(), CATALOG, manifest_images=frozenset(), allow_new=True)
    assert chosen.ok and (chosen.language, chosen.header_format) == ("es_MX", "VIDEO")


def test_para_crear_needs_the_flag_and_the_language() -> None:
    off = template_header_media.target(_proposal(), CATALOG, manifest_images=frozenset())
    assert [b["code"] for b in off.blocks] == ["plantilla_nueva_con_medio_apagado"]
    no_language = template_header_media.target(_proposal(idioma=None), CATALOG, manifest_images=frozenset(),
                                               allow_new=True)
    assert [b["code"] for b in no_language.blocks] == ["idioma_requerido"]


def test_para_crear_on_a_template_already_in_the_catalog_is_chosen_as_always() -> None:
    chosen = template_header_media.target(_proposal(plantilla="att1_bienvenida_01", para_crear="IMAGE"), CATALOG,
                                          manifest_images=frozenset(), allow_new=True)
    assert chosen.ok and chosen.header_format == "IMAGE"


# ------------------------------------------------------ 4. mandar a Meta con el medio

class MediaDb(TemplateDb):
    """Las RPC de la solicitud mas las dos del medio que usa el envio (20261211200000)."""

    def __init__(self, media_status: str = "validada") -> None:
        super().__init__()
        self.row = _media_row()
        self.media = {"media_id": MEDIA, "status": media_status, "effective_status": media_status,
                      "plantilla": self.row["template_name"], "idioma": self.row["language"], "formato": "VIDEO",
                      "fingerprint": "f" * 64,
                      "medio": {"tipo": "video", "url": LINK, "sha256": VIDEO_SHA, "bytes": len(VIDEO),
                                "content_type": "video/mp4"}}
        self.media_calls: list[tuple[str, dict]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        name = request.url.path.rsplit("/", 1)[1]
        if "template_header_media" not in name:
            return super().handler(request)
        body = json.loads(request.content)
        self.media_calls.append((name, body))
        if self._session(body) is None:
            return self._raise("28000", "flow_approval_session_invalid", 403)
        if body["p_media_id"] != MEDIA:
            return self._raise("P0002", "template_media_not_found", 500)
        if name == "approver_get_template_header_media_v1":
            return httpx.Response(200, json=copy.deepcopy(self.media))
        assert name == "approver_publish_template_header_media_v1"
        if body["p_sha256"] != self.media["medio"]["sha256"] or body["p_fingerprint"] != self.media["fingerprint"]:
            return httpx.Response(200, json={"ok": False, "reason_code": "template_media_file_changed"})
        self.media.update(status="publicada", effective_status="publicada")
        return httpx.Response(200, json={"ok": True, "status": "publicada"})


class LayerDb:
    """``resolve_template_header_media_v1`` (service_role): lo que la capa de E4 relee despues de publicar.

    Contesta con la forma de la funcion de ``20261211200000`` las filas ``publicada`` de ``db`` (el medio de la
    solicitud, que todavia no esta en el catalogo: ``para_crear``). ``down`` simula la base caida.
    """

    def __init__(self, db: MediaDb | None = None, *, down: bool = False) -> None:
        self.db, self.down = db, down
        self.calls = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rest/v1/rpc/resolve_template_header_media_v1", request.url.path
        self.calls += 1
        if self.down or self.db is None:
            return httpx.Response(503, json={"message": "caida"})
        media = self.db.media
        rows = [] if media["status"] != "publicada" else [{
            "media_id": media["media_id"], "plantilla": media["plantilla"], "idioma": media["idioma"],
            "formato": media["formato"], "tipo": media["medio"]["tipo"], "url": media["medio"]["url"],
            "sha256": media["medio"]["sha256"], "bytes": media["medio"]["bytes"], "recheo": None,
            "ultimo_recheo": None, "medido_en": "2026-12-11T23:00:00Z", "approved_at": "2026-12-11T23:05:00Z"}]
        return httpx.Response(200, json={"media": rows, "database_at": "2026-12-11T23:05:00Z"})


class MediaGraph(GraphServer):
    """La Graph API falsa con la subida, ademas de la lista y el crear."""

    def __init__(self) -> None:
        super().__init__()
        self.uploads = UploadServer()

    def handler(self, request: httpx.Request) -> httpx.Response:
        if "upload" in request.url.path:
            return self.uploads.handler(request)
        return super().handler(request)


def _media_app(db: MediaDb, graph: MediaGraph, *, fetched: bytes = VIDEO, media_on: bool = True,
               layer: "LayerDb | None" = None) -> tuple[TestClient, list[str]]:
    slack, clock = SlackEmulator(), _Clock()
    store = flow_approval.ApprovalStore(base_url="https://att1-rest.internal", db_key=DB_KEY,
                                        transport=httpx.MockTransport(db.handler))
    oidc = flow_approval.SlackIdTokenClient(client_id=CLIENT_ID, client_secret=CLIENT_SECRET,
                                            transport=httpx.MockTransport(slack.handler), clock=lambda: clock.now)
    flags = {"template_media_layer_enabled": True, "meta_templates_media_enabled": True, "meta_app_id": APP_ID}
    settings = _settings(**{**ENABLED, **(flags if media_on else {})})
    meta = MetaTemplatesClient(access_token=TOKEN, waba_id=WABA, app_id=APP_ID if media_on else None,
                               transport=httpx.MockTransport(graph.handler))
    fetches: list[str] = []

    async def fetch(url: str, media_type: str) -> tuple[MediaCheck, bytes | None]:
        fetches.append(url)
        return MediaCheck(ok=True, size=len(fetched), content_type="video/mp4", media_type=media_type,
                          sha256=hashlib.sha256(fetched).hexdigest()), fetched

    app = create_app(settings, supabase_client=_NoSupabase(),  # type: ignore[arg-type]
                     chatwoot_client=FakeChatwoot(),  # type: ignore[arg-type]
                     flow_approval_store=store, flow_approval_oidc=oidc, meta_templates_client=meta,
                     template_media_fetch=fetch,
                     # La capa de E4 lee por aca (service_role). Sin ``layer``, un servidor que no contesta: la
                     # prueba no sale nunca a la red, y el envio no depende de que la capa se refresque.
                     template_media_recheck_store=FlowChangeStore(
                         base_url="https://att1-rest.internal", db_key="s" * 48,
                         transport=httpx.MockTransport((layer or LayerDb(down=True)).handler)))
    client = TestClient(app, base_url=ORIGIN)
    _sign_in(client, slack, clock)
    return client, fetches


def test_sending_publishes_the_validated_media_uploads_it_and_creates_the_template_with_the_handle() -> None:
    db, graph = MediaDb(), MediaGraph()
    client, fetches = _media_app(db, graph)
    frozen = copy.deepcopy(db.row["validation"]["meta_request"])
    assert _done(_send(client)) == "enviada"
    assert fetches == [LINK]
    assert [name for name, _ in db.media_calls] == ["approver_get_template_header_media_v1",
                                                    "approver_publish_template_header_media_v1"]
    [published] = [body for name, body in db.media_calls if name.startswith("approver_publish")]
    assert (published["p_sha256"], published["p_fingerprint"]) == (VIDEO_SHA, "f" * 64)
    assert [r.url.path for r in graph.uploads.requests] == [f"/v23.0/{APP_ID}/uploads",
                                                            "/v23.0/upload:MTphdHRhY2htZW50OjEyMzQ="]
    [created] = graph.creates
    sent = json.loads(created.content)
    [header] = [c for c in sent["components"] if c["type"] == "HEADER"]
    assert header == {"type": "HEADER", "format": "VIDEO", "example": {"header_handle": [HANDLE]}}
    # Lo demas es el pedido congelado, tal cual; y el congelado no cambia.
    assert {**sent, "components": [c for c in sent["components"] if c["type"] != "HEADER"]} == {
        **frozen, "components": [c for c in frozen["components"] if c["type"] != "HEADER"]}
    assert db.row["validation"]["meta_request"] == frozen and db.row["status"] == "en_revision"
    assert FINGERPRINT == db.row["fingerprint"] and REQUEST == db.row["request_id"]


def test_an_already_published_media_is_uploaded_without_publishing_again() -> None:
    db, graph = MediaDb(media_status="publicada"), MediaGraph()
    client, _ = _media_app(db, graph)
    assert _done(_send(client)) == "enviada"
    assert [name for name, _ in db.media_calls] == ["approver_get_template_header_media_v1"]
    assert len(graph.uploads.requests) == 2 and len(graph.creates) == 1


def test_a_file_that_changed_since_it_was_validated_does_not_reach_meta() -> None:
    db, graph = MediaDb(), MediaGraph()
    client, _ = _media_app(db, graph, fetched=VIDEO + b"otro")
    response = _send(client)
    assert _done(response) == "meta_media_changed"
    assert graph.uploads.requests == [] and graph.creates == []
    assert db.media["status"] == "validada" and db.row["last_send_error"] == "meta_media_changed"
    assert "El archivo del link cambió" in _page(client, response.headers["location"])


@pytest.mark.parametrize("status", ["vencida", "descartada", "borrador"])
def test_a_media_that_is_not_validated_does_not_reach_meta(status: str) -> None:
    db, graph = MediaDb(media_status=status), MediaGraph()
    client, fetches = _media_app(db, graph)
    assert _done(_send(client)) == "meta_media_not_ready"
    assert fetches == [] and graph.uploads.requests == [] and graph.creates == []


def test_a_retry_after_meta_created_it_finds_it_and_does_not_upload_again() -> None:
    db, graph = MediaDb(), MediaGraph()
    client, _ = _media_app(db, graph)
    graph.templates.append({"id": "4596630157247420", "status": "PENDING", "category": db.row["category_requested"],
                            "name": db.row["template_name"], "language": db.row["language"],
                            "components": [{**c, "example": {"header_handle": [HANDLE]}} if c["type"] == "HEADER"
                                           else c for c in db.row["validation"]["meta_request"]["components"]]})
    assert _done(_send(client)) == "enviada"
    assert graph.uploads.requests == [] and graph.creates == [] and db.media_calls == []


def test_publishing_the_media_on_send_reaches_the_layer_at_once() -> None:
    """Pendiente de #579: «el refresco de la capa despues de publicar desde el envio no tiene prueba propia»."""
    db, graph = MediaDb(), MediaGraph()
    layer_db = LayerDb(db)
    client, _ = _media_app(db, graph, layer=layer_db)
    refresher = client.app.state.header_media_refresher  # type: ignore[attr-defined]
    name = db.row["template_name"]
    assert refresher is not None and refresher.layer.get(name) is None and layer_db.calls == 0
    assert _done(_send(client)) == "enviada"
    # Una sola relectura, la del envio (el lazo de 60 s no arranco: la prueba no entra al lifespan).
    assert layer_db.calls == 1
    # Sin TEMPLATE_VIDEO_HEADER_ENABLED la capa sirve solo imagenes: el video queda guardado, sin usarse.
    assert len(refresher.layer) == 0 and refresher.failures == 0


def test_with_the_video_flag_the_published_video_is_in_the_layer_after_sending(
        monkeypatch: pytest.MonkeyPatch) -> None:
    import test_template_request_media as here
    original = here._settings
    monkeypatch.setattr(here, "_settings", lambda **kw: original(**kw, template_video_header_enabled=True))
    db, graph = MediaDb(), MediaGraph()
    layer_db = LayerDb(db)
    client, _ = _media_app(db, graph, layer=layer_db)
    refresher = client.app.state.header_media_refresher  # type: ignore[attr-defined]
    name = db.row["template_name"]
    assert refresher.layer.get(name) is None
    assert _done(_send(client)) == "enviada"
    assert refresher.layer.get(name) == TemplateHeaderMedia("video", LINK)
    # La relectura va despues de publicar y antes de subir: la capa ya lo tiene cuando Meta recibe el pedido.
    assert layer_db.calls == 1 and len(graph.uploads.requests) == 2 and len(graph.creates) == 1


def test_an_already_published_media_does_not_reread_the_layer() -> None:
    db, graph = MediaDb(media_status="publicada"), MediaGraph()
    layer_db = LayerDb(db)
    client, _ = _media_app(db, graph, layer=layer_db)
    assert _done(_send(client)) == "enviada"
    assert layer_db.calls == 0


def test_a_layer_that_does_not_reread_does_not_stop_the_send() -> None:
    db, graph = MediaDb(), MediaGraph()
    layer_db = LayerDb(down=True)
    client, _ = _media_app(db, graph, layer=layer_db)
    refresher = client.app.state.header_media_refresher  # type: ignore[attr-defined]
    assert _done(_send(client)) == "enviada"
    assert layer_db.calls == 1 and refresher.failures == 1
    assert db.media["status"] == "publicada" and len(graph.creates) == 1


class _PublishDownDb(MediaDb):
    """La base contesta la lectura del medio y se cae justo al publicarlo."""

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/approver_publish_template_header_media_v1"):
            self.media_calls.append(("approver_publish_template_header_media_v1", json.loads(request.content)))
            return httpx.Response(503, json={"message": "caida"})
        return super().handler(request)


def test_if_the_base_falls_while_publishing_nothing_reaches_meta() -> None:
    db, graph = _PublishDownDb(), MediaGraph()
    client, _ = _media_app(db, graph)
    response = _send(client)
    assert response.status_code == 503 and "El almacén no contestó" in response.text
    assert graph.uploads.requests == [] and graph.creates == []
    assert db.media["status"] == "validada"


class _PublishRaceDb(MediaDb):
    """El medio cambio de huella entre la lectura y la publicacion: la RPC levanta 22023 (20261211200000)."""

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/approver_publish_template_header_media_v1"):
            self.media_calls.append(("approver_publish_template_header_media_v1", json.loads(request.content)))
            return self._raise("22023", "template_media_fingerprint_mismatch")
        return super().handler(request)


def test_a_publish_the_base_refuses_does_not_reach_meta_and_is_recorded() -> None:
    db, graph = _PublishRaceDb(), MediaGraph()
    client, _ = _media_app(db, graph)
    response = _send(client)
    assert _done(response) == "meta_media_not_ready"
    assert graph.uploads.requests == [] and graph.creates == []
    assert db.media["status"] == "validada" and db.row["last_send_error"] == "meta_media_not_ready"


def test_with_the_media_flag_off_a_request_with_media_does_not_leave() -> None:
    db, graph = MediaDb(), MediaGraph()
    client, fetches = _media_app(db, graph, media_on=False)
    assert _done(_send(client)) == "meta_media_not_enabled"
    assert fetches == [] and db.media_calls == [] and graph.uploads.requests == [] and graph.creates == []


def test_a_request_without_media_sends_exactly_as_before() -> None:
    db, graph = MediaDb(), MediaGraph()
    db.row = _validated_row()
    client, fetches = _media_app(db, graph)
    frozen = copy.deepcopy(db.row["validation"]["meta_request"])
    assert _done(_send(client)) == "enviada"
    assert fetches == [] and db.media_calls == [] and graph.uploads.requests == []
    assert json.loads(graph.creates[0].content) == frozen


@pytest.mark.parametrize(("override", "message"), [
    ({"meta_templates_enabled": False}, "META_TEMPLATES_ENABLED"),
    ({"template_media_layer_enabled": False}, "TEMPLATE_MEDIA_LAYER_ENABLED"),
    ({"meta_app_id": None}, "META_APP_ID"),
    ({"meta_app_id": "app-de-meta"}, "META_APP_ID"),
])
def test_the_media_flag_does_not_start_without_its_configuration(override: dict, message: str) -> None:
    flags = {"template_media_layer_enabled": True, "meta_templates_media_enabled": True, "meta_app_id": APP_ID}
    with pytest.raises(ValueError, match=message):
        create_app(_settings(**{**ENABLED, **flags, **override}), supabase_client=_NoSupabase(),  # type: ignore[arg-type]
                   chatwoot_client=FakeChatwoot())  # type: ignore[arg-type]


def test_every_new_send_error_is_said_in_words() -> None:
    for code in ("meta_media_not_enabled", "meta_media_not_ready", "meta_media_link_failed", "meta_media_changed",
                 "meta_app_id_missing", "meta_upload_invalid"):
        assert template_approval.describe_send_error(code) != template_approval._SEND_ERROR_FALLBACK


# ------------------------------------------- 5. el AE propone y valida con el medio

from test_template_request_api import APPROVAL, TemplateEmulator  # noqa: E402
from test_template_request_api import _body as _request_body  # noqa: E402
from test_template_request_api import _calls as _rpc_calls  # noqa: E402
from test_flow_change_api_app import AUTH, PREFIX, SLACK, SharedSupabaseSpy  # noqa: E402
from test_flow_change_api_app import DB_KEY as AE_DB_KEY  # noqa: E402
from test_flow_change_api_app import _settings as _change_settings  # noqa: E402

from bridge import flow_change_api, template_media_api, template_request_api  # noqa: E402

MEDIA_FLAGS = {"template_media_layer_enabled": True, "meta_templates_media_enabled": True, "meta_app_id": APP_ID}


class MediaEmulator(TemplateEmulator):
    """Las RPC de la solicitud del arnes, mas la lectura del medio del AE (get_template_header_media_v1)."""

    def __init__(self, **media: object) -> None:
        super().__init__()
        self.media = {"media_id": MEDIA, "status": "validada", "effective_status": "validada",
                      "plantilla": "att1_pago_efectivo_confirmado_02", "idioma": "es_MX", "formato": "VIDEO", **media}

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/get_template_header_media_v1"):
            body = json.loads(request.content)
            self.requests.append(("get_template_header_media_v1", body, dict(request.headers)))
            if body["p_media_id"] != MEDIA:
                return httpx.Response(500, json={"code": "P0002", "message": "template_media_not_found"})
            return httpx.Response(200, json=copy.deepcopy(self.media))
        return super().handler(request)


@pytest.fixture
def _image(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SETTER_VERSION", "v1.25.0")
    monkeypatch.setenv("GIT_SHA", "069e602e")


def _ae_client(emulator: MediaEmulator, **overrides: object) -> TestClient:
    transport = httpx.MockTransport(emulator.handler)
    settings = _change_settings(**{"meta_templates_enabled": True, **APPROVAL, **overrides})
    app = create_app(
        settings, supabase_client=SharedSupabaseSpy(),  # type: ignore[arg-type]
        chatwoot_client=FakeChatwoot(),  # type: ignore[arg-type]
        flow_change_store=flow_change_api.FlowChangeStore(base_url="https://att1-rest.internal", db_key=AE_DB_KEY,
                                                          transport=transport),
        template_request_store=template_request_api.TemplateRequestStore(
            base_url="https://att1-rest.internal", db_key=AE_DB_KEY, transport=transport),
        template_media_store=template_media_api.TemplateMediaStore(
            base_url="https://att1-rest.internal", db_key=AE_DB_KEY, transport=transport),
    )
    return TestClient(app)


def _media_body(media_id: str = MEDIA) -> dict:
    body = _request_body()
    body["template"] = {k: v for k, v in body["template"].items() if k != "encabezado"}
    body["template"]["encabezado_medio"] = media_id
    return body


@pytest.mark.usefixtures("_image")
def test_proposing_and_validating_with_the_media_freezes_the_video_header() -> None:
    emulator = MediaEmulator()
    client = _ae_client(emulator, **MEDIA_FLAGS)
    proposed = client.post(f"{PREFIX}/template-requests", headers=AUTH, json=_media_body())
    assert proposed.status_code == 201, proposed.text
    assert proposed.json()["data"]["burbuja"]["encabezado"] == "[video]"
    request_id = proposed.json()["data"]["request_id"]
    validated = client.post(f"{PREFIX}/template-requests/{request_id}/validate", headers=AUTH,
                            json={"revision": 1, "requested_by": SLACK})
    assert validated.status_code == 200, validated.text
    [recorded] = _rpc_calls(emulator, "record_meta_template_request_validation_v1")
    [header] = [c for c in recorded["p_meta_request"]["components"] if c["type"] == "HEADER"]
    assert header == {"type": "HEADER", "format": "VIDEO",
                      "example": {"header_handle": [template_request.HEADER_HANDLE_PENDING]}}
    # El medio se lee con la clave del AE, nunca con la de service_role.
    headers = next(h for name, _, h in emulator.requests if name == "get_template_header_media_v1")
    assert headers["apikey"] == AE_DB_KEY


@pytest.mark.usefixtures("_image")
def test_with_media_nobody_sends_it_from_the_chat() -> None:
    client = _ae_client(MediaEmulator(), **MEDIA_FLAGS, meta_templates_chat_submit_enabled=True)
    proposed = client.post(f"{PREFIX}/template-requests", headers=AUTH, json=_media_body())
    validated = client.post(f"{PREFIX}/template-requests/{proposed.json()['data']['request_id']}/validate",
                            headers=AUTH, json={"revision": 1, "requested_by": {"slack_user": "U0DANSCHWAB1"}})
    assert validated.status_code == 200 and validated.json()["data"]["can_submit"] is False


@pytest.mark.usefixtures("_image")
@pytest.mark.parametrize(("media", "media_id", "flags", "code"), [
    ({}, MEDIA, {}, "template_header_media_not_enabled"),
    ({}, "0f2a9c1e-5b7d-4e8f-9a0b-1c2d3e4f5a6b", MEDIA_FLAGS, "template_header_media_not_found"),
    ({"plantilla": "att1_otra_01"}, MEDIA, MEDIA_FLAGS, "template_header_media_other_template"),
    ({"idioma": "es_AR"}, MEDIA, MEDIA_FLAGS, "template_header_media_other_template"),
    ({"effective_status": "vencida"}, MEDIA, MEDIA_FLAGS, "template_header_media_not_ready"),
], ids=["flag_apagado", "no_existe", "otra_plantilla", "otro_idioma", "vencido"])
def test_a_media_that_does_not_fit_blocks_the_draft_and_it_is_not_saved(media: dict, media_id: str, flags: dict,
                                                                        code: str) -> None:
    emulator = MediaEmulator(**media)
    client = _ae_client(emulator, **flags)
    response = client.post(f"{PREFIX}/template-requests", headers=AUTH, json=_media_body(media_id))
    assert response.status_code == 422, response.text
    assert [b["code"] for b in response.json()["data"]["blocks"]] == [code]
    assert _rpc_calls(emulator, "save_meta_template_request_draft_v1") == []
