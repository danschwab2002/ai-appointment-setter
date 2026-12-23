"""El masivo con encabezado de video (G1-17, E2), detras de ``TEMPLATE_VIDEO_HEADER_ENABLED``.

Dato real (``tests/fixtures/bulk_send_worker/att1_vouch_video_inbox_11_20261210.json``): el
``template_params`` que mando ``vouch_envio.py`` a las compradoras de ATT1 el 2026-12-10 por Chatwoot 4.13
(leido de ``messages.additional_attributes`` de la bandeja 11, sin la persona) y la plantilla de catalogo
``att1_entrevista_vouch_03`` (encabezado VIDEO, boton de link con ``{{1}}`` y «No más mensajes»).

* Prendido: el motor arma el mismo ``template_params`` (salvo el boton, que el masivo no manda), y la
  propuesta acepta un VIDEO con su link en la forma que Chatwoot no reescribe.
* Apagado: todo como hasta hoy. Un VIDEO da ``bulk_send_template_header_unsupported`` y el motor no le
  pone encabezado.
"""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from test_bulk_send_ae_routes import (
    ATT1_CATALOG,
    NOW,
    ORIGIN,
    SERVICE_KEY,
    TOKEN,
    Chatwoot,
    Db,
    _ae,
    _draft,
)
from test_bulk_send_worker import CENTER, Clock, FakeSender, FakeStore, FakeTemplates, make, run

from bridge import app as app_module
from bridge import flow_change_api
from bridge.app import Settings
from bridge.approved_templates import TEMPLATE_VIDEO_HEADER_ENV
from bridge.bulk_send_worker import BulkSendWorkerConfig, BulkTemplate, template_params
from bridge.flow_change_api import EntryRefused

CAPTURE = json.loads((Path(__file__).resolve().parent / "fixtures" / "bulk_send_worker"
                      / "att1_vouch_video_inbox_11_20261210.json").read_text(encoding="utf-8"))
SENT = CAPTURE["template_params"]
VOUCH = CAPTURE["catalog_template"]
LINK = SENT["processed_params"]["header"]["media_url"]
VIDEO = BulkTemplate(name=VOUCH["name"], language=VOUCH["language"], category=VOUCH["category"],
                     body=next(c["text"] for c in VOUCH["components"] if c["type"] == "BODY"), header_format="VIDEO")


def _static_vouch() -> dict[str, Any]:
    """La plantilla real con el link del boton fijo (un caso derivado: la real cambia el link por persona, y
    el masivo la rechaza por eso, no por el video). Mismo encabezado VIDEO y la misma baja."""
    derived = copy.deepcopy(VOUCH)
    derived["name"] = "att1_entrevista_vouch_fija_01"
    buttons = next(c for c in derived["components"] if c["type"] == "BUTTONS")["buttons"]
    buttons[0] = {"type": "URL", "text": "Hacer mi entrevista", "url": "https://app.vouchear.com/att1"}
    return derived


def _app(*, video_header: bool, templates: list[dict[str, Any]]) -> tuple[TestClient, Db]:
    db = Db()
    store = flow_change_api.BulkSendStore(base_url="https://att1-rest.internal", db_key=SERVICE_KEY,
                                          transport=httpx.MockTransport(db.handler))
    app = FastAPI()

    @app.exception_handler(EntryRefused)
    async def entry_refused(_: Any, error: EntryRefused) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": error.code, "reason": error.reason})

    flow_change_api.register_bulk_send_routes(
        app, token=TOKEN, store=store, chatwoot=Chatwoot(templates), tenant_ref="lancemos", ally_ref="att1",
        inbox_id=11, product_refs=frozenset({"att1"}), approval_origin=ORIGIN, git_sha="57e9792",
        clock=lambda: NOW, video_header=video_header)
    return TestClient(app, base_url=ORIGIN), db


def _propose(client: TestClient, name: str, **changes: Any) -> httpx.Response:
    return _ae(client, "POST", "", _draft(template_name=name, template_variables=[{"de": "nombre"}], **changes))


# --- el motor ------------------------------------------------------------------------------------

def test_with_the_flag_the_worker_sends_what_vouch_envio_sent_on_the_10th() -> None:
    params = template_params(VIDEO, {"1": "<nombre>"}, LINK, video_header=True)
    expected = copy.deepcopy(SENT)
    del expected["processed_params"]["buttons"]  # el masivo no manda partes por persona
    assert params == expected


def test_without_the_flag_a_video_gets_no_header_like_today() -> None:
    params = template_params(VIDEO, {"1": "Ana"}, LINK)
    assert "header" not in params["processed_params"]
    assert template_params(VIDEO, {"1": "Ana"}, None) == template_params(VIDEO, {"1": "Ana"}, LINK)


def test_an_image_is_the_same_with_and_without_the_flag() -> None:
    image = BulkTemplate("t", "es_MX", "MARKETING", "Hola {{1}}", header_format="IMAGE")
    url = "https://img.example.test/vivo.jpg"
    assert template_params(image, {"1": "Ana"}, url) == template_params(image, {"1": "Ana"}, url, video_header=True)
    assert template_params(image, {"1": "Ana"}, url)["processed_params"]["header"] == {
        "media_url": url, "media_type": "image"}
    with pytest.raises(ValueError, match="video"):
        template_params(VIDEO, {"1": "Ana"}, None, video_header=True)


class _VideoStore(FakeStore):
    def __init__(self, *args: Any, url: str | None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.url = url

    def view(self) -> dict:
        return {**super().view(), "header_image_url": self.url}


def test_the_worker_sends_the_video_to_every_person(tmp_path: Path) -> None:
    clock = Clock(CENTER)
    store = _VideoStore(clock, 4, url=LINK, template_name=VIDEO.name)
    sender = FakeSender(clock)
    worker = make(tmp_path, clock, store, sender=sender, video_header=True)
    # El FakeSender de las pruebas del motor exige el saludo «Hola» en el cuerpo: lo que se prueba aca es el
    # encabezado, asi que va la plantilla real con el cuerpo de esas pruebas.
    worker._templates = FakeTemplates(replace(VIDEO, body="Hola {{1}}, {{2}}"))  # noqa: SLF001
    assert run(worker.tick()).outcome == "terminado"
    headers = [params["processed_params"]["header"] for _, _, _, params in sender.calls]
    assert headers == [{"media_url": LINK, "media_type": "video"}] * 4


def test_with_the_flag_a_video_without_link_brakes_before_sending(tmp_path: Path) -> None:
    clock = Clock(CENTER)
    store = _VideoStore(clock, 4, url=None, template_name=VIDEO.name)
    sender = FakeSender(clock)
    worker = make(tmp_path, clock, store, sender=sender, video_header=True)
    worker._templates = FakeTemplates(VIDEO)  # noqa: SLF001
    report = run(worker.tick())
    assert report.outcome == "frenado:plantilla_sin_imagen" and sender.calls == []


def test_the_worker_reads_the_flag_from_the_environment(tmp_path: Path) -> None:
    base = {"BULK_SEND_INSTANCE_KEY": "att1", "BULK_SEND_PORTFOLIO_LOCK_DIR": str(tmp_path)}
    assert BulkSendWorkerConfig.from_env(base).video_header is False
    assert BulkSendWorkerConfig.from_env({**base, TEMPLATE_VIDEO_HEADER_ENV: "true"}).video_header is True
    assert BulkSendWorkerConfig.from_env({**base, TEMPLATE_VIDEO_HEADER_ENV: "false"}).video_header is False


# --- la propuesta del AE --------------------------------------------------------------------------

def test_the_real_video_template_is_refused_for_its_per_person_link_not_for_the_video() -> None:
    client, db = _app(video_header=True, templates=[VOUCH])
    response = _propose(client, VOUCH["name"], header_image_url=LINK)
    assert response.json()["detail"] == "bulk_send_template_per_person_parts" and db.calls == []


@pytest.mark.parametrize("name", [VOUCH["name"], "att1_entrevista_vouch_fija_01"])
def test_without_the_flag_a_video_is_unsupported_like_today(name: str) -> None:
    client, db = _app(video_header=False, templates=[VOUCH, _static_vouch()])
    response = _propose(client, name, header_image_url=LINK)
    assert response.json()["detail"] == "bulk_send_template_header_unsupported" and db.calls == []


def test_with_the_flag_a_video_with_its_link_is_saved() -> None:
    client, db = _app(video_header=True, templates=[_static_vouch()])
    response = _propose(client, "att1_entrevista_vouch_fija_01", header_image_url=LINK)
    assert response.status_code == 201, response.text
    assert db.created[0]["header_image_url"] == LINK
    assert response.json()["data"]["header_image_url"] == LINK


def test_with_the_flag_a_video_needs_its_link() -> None:
    client, db = _app(video_header=True, templates=[_static_vouch()])
    response = _propose(client, "att1_entrevista_vouch_fija_01")
    assert response.json()["detail"] == "bulk_send_image_required"
    assert response.json()["reason"] == {"field": "header_image_url", "problem": "video"} and db.calls == []


@pytest.mark.parametrize("url", [
    "https://files.example.test/file/abc/mi%20video.mp4",
    "https://Files.example.test/file/abc/video.mp4",
    "https://files.example.test/file/abc/video.mp4#t=1",
])
def test_with_the_flag_a_video_link_chatwoot_would_rewrite_is_refused(url: str) -> None:
    client, db = _app(video_header=True, templates=[_static_vouch()])
    response = _propose(client, "att1_entrevista_vouch_fija_01", header_image_url=url)
    assert response.json()["detail"] == "bulk_send_image_invalid"
    assert response.json()["reason"]["problem"] == "video_link_shape" and db.calls == []


def test_with_the_flag_text_and_image_templates_do_not_change() -> None:
    cart = next(t for t in ATT1_CATALOG if t["name"] == "att1_carrito_abandonado_01")
    for flag in (False, True):
        client, db = _app(video_header=flag, templates=[cart])
        refused = _ae(client, "POST", "", _draft(header_image_url="https://img.example.test/vivo.jpg"))
        assert refused.json()["detail"] == "bulk_send_image_not_allowed"
        assert _ae(client, "POST", "", _draft()).status_code == 201


# --- el flag ---------------------------------------------------------------------------------------

def test_off_by_default_portable_and_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings.__dataclass_fields__["template_video_header_enabled"].default is False
    assert "template_video_header_enabled" in app_module.PORTABLE_RUNTIME_BOOLEAN_CAPABILITIES
    for name, value in {
        "CHATWOOT_WEBHOOK_SECRET": "test-secret",
        "ALLOWED_WHATSAPP_JID": "12025550123@s.whatsapp.net",
        "CHATWOOT_AGENT_BOT_ID": "1",
        "CHATWOOT_BASE_URL": "https://chatwoot.example.test",
        "CHATWOOT_ACCOUNT_ID": "1",
        "CHATWOOT_CONTROL_API_ACCESS_TOKEN": "test-control-token",
        "CHATWOOT_PAUSE_MACRO_ID": "1",
        "CHATWOOT_INBOX_ID": "9",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv(TEMPLATE_VIDEO_HEADER_ENV, raising=False)
    assert Settings.from_env().template_video_header_enabled is False
    monkeypatch.setenv(TEMPLATE_VIDEO_HEADER_ENV, "true")
    assert Settings.from_env().template_video_header_enabled is True


def test_create_app_passes_the_flag_to_the_bulk_routes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from test_bulk_send_ae_routes import _create_app, bulk_environment

    seen: list[bool] = []
    original = flow_change_api.register_bulk_send_routes

    def spy(app: Any, **kwargs: Any) -> None:
        seen.append(kwargs["video_header"])
        original(app, **kwargs)

    monkeypatch.setattr(flow_change_api, "register_bulk_send_routes", spy)
    bulk_environment(monkeypatch, tmp_path)
    _create_app(enabled=True, monkeypatch=monkeypatch, tmp_path=tmp_path)
    assert seen == [False]


# --- el plugin del AE -------------------------------------------------------------------------------

def test_the_ae_plugin_takes_header_media_url_as_an_alias(monkeypatch: pytest.MonkeyPatch) -> None:
    from test_automation_expert_change_plugin import _tools

    tools = _tools()
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(tools, "_requested_by", lambda: {"slack_user": "U0PIDEALAE1"})
    monkeypatch.setattr(tools, "_request", lambda method, path, body: sent.append(body) or {"data": {}})
    base = {"template_name": "att1_entrevista_vouch_fija_01", "fecha_hora": "2026-12-12T19:00", "lugar": "México"}
    tools.propose_bulk_send({**base, "header_media_url": LINK})
    assert sent[-1]["header_image_url"] == LINK and "header_media_url" not in sent[-1]
    tools.propose_bulk_send({**base, "header_media_url": LINK, "header_image_url": LINK})
    assert sent[-1]["header_image_url"] == LINK
    out = json.loads(tools.propose_bulk_send({**base, "header_media_url": LINK,
                                              "header_image_url": "https://otro.example.test/v.mp4"}))
    assert out["error"] == "bulk_send_image_invalid" and len(sent) == 2
    tools.propose_bulk_send({**base, "header_image_url": LINK})  # sin el alias, como hasta hoy
    assert sent[-1]["header_image_url"] == LINK
