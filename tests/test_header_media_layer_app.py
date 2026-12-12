"""La capa de medios dentro de la app: ``/ready`` y el lazo de 60 s (template-header-media-v1 §9, G1-17 E4).

Pendientes que dejo #578: «La linea de ``/ready`` no tiene prueba propia: el arnes de la pagina da 503 por otra
causa antes de llegar ahi». La causa era el binding del aliado comercial: ``_NoSupabase`` falla cualquier llamada,
y ``/ready`` en una instancia portable lee el binding antes de llegar a la capa. Aca el cliente compartido contesta
el binding tal cual (como ``test_offer_overlay_app.py``) y ``/ready`` llega a la linea de la capa.

Lo que se fija:

* con el flag, ``/ready`` dice ``publicados:<n>`` con lo que dejo la ultima lectura, y ``sin_lectura`` si fallo,
  siempre con 200 (un medio no tumba al bridge);
* ``/ready`` no relee la base: lo que dice es lo del arranque o del lazo, aunque la base cambie despues;
* un video cuenta en ``publicados`` solo con ``TEMPLATE_VIDEO_HEADER_ENABLED``;
* sin el flag, ``/ready`` no cambia y nadie llama a ``resolve_template_header_media_v1``;
* el lazo relee solo, sobrevive a una vuelta caida y se corta con ``stop()``.

Las filas tienen la forma de ``resolve_template_header_media_v1`` de ``20261211200000_template_header_media_v1.sql``
(probada contra Postgres real en E3); el video es el real del 10/12 (fixture de E2).
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
import test_template_media as media_tests
from fastapi.testclient import TestClient
from test_flow_approval_page import ORIGIN
from test_header_media_layer import URL, VIDEO_LINK, VOUCH, WELCOME, _row

from bridge.app import create_app
from bridge.approved_templates import TemplateHeaderMedia
from bridge.flow_change_api import FlowChangeStore
from bridge.header_media_probe import MediaCheck
from bridge.header_media_layer import HeaderMediaLayer, HeaderMediaLayerRefresher

RESOLVE = "/rest/v1/rpc/resolve_template_header_media_v1"
CHECK = "/rest/v1/rpc/record_template_header_media_check_v1"


async def _same_file(url: str, media_type: str) -> MediaCheck:
    """La revision diaria baja el archivo: aca contesta lo mismo que guardo la fila, sin salir a la red."""
    return MediaCheck(ok=True, size=82_000, content_type="image/png" if media_type == "image" else "video/mp4",
                      media_type=media_type, sha256="a" * 64)


class _Binding:
    """El cliente compartido de service_role: solo el binding de ``/ready``, tal cual lo declara la instancia."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def resolve_commercial_ally_runtime_binding(self, config: Any) -> Any:
        self.calls.append("binding")
        return config

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"unexpected supabase call: {name}")


class _LayerDb:
    """``resolve_template_header_media_v1``: ``rows`` publicadas, o la base caida con ``down``.

    Contesta tambien ``record_template_header_media_check_v1``, la de la revision diaria (E3), que arranca con el
    mismo flag y lee por el mismo store: su primera vuelta corre en su lazo al arrancar.
    """

    def __init__(self, rows: list[dict[str, Any]] | None = None, *, down: bool = False) -> None:
        self.rows = rows or []
        self.down = down
        self.resolves = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            if request.url.path == RESOLVE:
                self.resolves += 1
            return httpx.Response(503, json={"message": "caida"})
        if request.url.path == CHECK:
            return httpx.Response(200, json={"ok": True, "check_state": "ok", "changed": False})
        assert request.url.path == RESOLVE, request.url.path
        self.resolves += 1
        return httpx.Response(200, json={"media": list(self.rows), "database_at": "2026-12-11T23:00:00Z"})


def _app(db: _LayerDb, *, enabled: bool = True, video: bool = False) -> Any:
    settings = media_tests._settings(**media_tests.CHANGE, template_media_layer_enabled=enabled,
                                     template_video_header_enabled=video)
    return create_app(settings, supabase_client=_Binding(),  # type: ignore[arg-type]
                      chatwoot_client=media_tests.Inbox(),  # type: ignore[arg-type]
                      template_media_probe=_same_file,
                      template_media_recheck_store=FlowChangeStore(
                          base_url="https://att1-rest.internal", db_key=media_tests.SERVICE_KEY,
                          transport=httpx.MockTransport(db.handler)))


def _published() -> list[dict[str, Any]]:
    return [_row(WELCOME, URL, media_id="6c1d2e3f-4444-4a5b-8c6d-000000000011"),
            _row(VOUCH["name"], VIDEO_LINK, tipo="video", media_id="6c1d2e3f-4444-4a5b-8c6d-000000000012")]


def _settled(app: Any) -> None:
    """Espera la primera vuelta de la revision diaria (corre en su lazo): despues no vuelve a leer en 24 h."""
    rechecker = app.state.template_media_rechecker
    for _ in range(400):
        if rechecker.last_run or rechecker.failures:
            return
        time.sleep(0.005)
    raise AssertionError("la revision diaria no corrio su primera vuelta")


def _ready(client: TestClient) -> dict[str, Any]:
    response = client.get("/ready")
    assert response.status_code == 200, response.text
    return response.json()


# -- /ready ----------------------------------------------------------------------------------------------


def test_ready_says_how_many_the_start_left_published() -> None:
    db = _LayerDb(_published())
    app = _app(db, video=True)
    with TestClient(app, base_url=ORIGIN) as client:
        assert _ready(client)["template_header_media"] == "publicados:2"
        layer = app.state.header_media_refresher.layer
        assert layer.get(WELCOME) == TemplateHeaderMedia("image", URL)
        assert layer.get(VOUCH["name"]) == TemplateHeaderMedia("video", VIDEO_LINK)


def test_without_the_video_flag_ready_counts_only_the_images() -> None:
    with TestClient(_app(_LayerDb(_published())), base_url=ORIGIN) as client:
        assert _ready(client)["template_header_media"] == "publicados:1"


def test_ready_does_not_reread_the_base() -> None:
    db = _LayerDb(_published())
    app = _app(db, video=True)
    with TestClient(app, base_url=ORIGIN) as client:
        _settled(app)
        assert _ready(client)["template_header_media"] == "publicados:2"
        # La base cambia (se retiraron los dos) y se cae: /ready sigue diciendo la ultima lectura del lazo.
        db.rows, db.down = [], True
        resolves = db.resolves
        assert _ready(client)["template_header_media"] == "publicados:2"
        assert _ready(client)["template_header_media"] == "publicados:2"
        assert app.state.header_media_refresher.failures == 0
        # Ninguna lectura de la capa salio de /ready (la revision diaria corre en su lazo, no en /ready).
        assert db.resolves == resolves


def test_a_failed_read_says_sin_lectura_without_a_503_and_keeps_the_last_good_layer() -> None:
    db = _LayerDb(_published())
    app = _app(db, video=True)
    with TestClient(app, base_url=ORIGIN) as client:
        refresher = app.state.header_media_refresher
        db.down = True
        assert client.portal.call(refresher.refresh) is False  # una vuelta del lazo con la base caida
        body = _ready(client)
        assert body["template_header_media"] == "sin_lectura" and body["status"] == "ready"
        assert refresher.layer.get(VOUCH["name"]) == TemplateHeaderMedia("video", VIDEO_LINK)  # la ultima buena
        db.down = False
        assert client.portal.call(refresher.refresh) is True
        assert _ready(client)["template_header_media"] == "publicados:2"


def test_a_base_down_at_the_start_does_not_stop_the_bridge() -> None:
    app = _app(_LayerDb(down=True))
    with TestClient(app, base_url=ORIGIN) as client:
        assert _ready(client)["template_header_media"] == "sin_lectura"
        assert len(app.state.header_media_refresher.layer) == 0  # solo el manifiesto


def test_without_the_flag_ready_does_not_change_and_nothing_reads_the_layer() -> None:
    db = _LayerDb(_published())
    app = _app(db, enabled=False)
    assert app.state.header_media_refresher is None
    with TestClient(app, base_url=ORIGIN) as client:
        body = _ready(client)
    assert "template_header_media" not in body and db.resolves == 0


# -- el lazo -----------------------------------------------------------------------------------------------


def test_the_loop_rereads_on_its_own_survives_a_failed_round_and_stops() -> None:
    answers: list[object] = [{"media": []}, RuntimeError("base caida"), {"media": [_row(WELCOME, URL)]}]
    reads: list[int] = []

    async def resolve() -> object:
        reads.append(len(reads))
        answer = answers.pop(0) if answers else {"media": [_row(WELCOME, URL)]}
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def scenario() -> None:
        refresher = HeaderMediaLayerRefresher(layer=HeaderMediaLayer(), resolve=resolve, allow_video=False,
                                              refresh_seconds=0.01)
        await refresher.start()
        assert len(reads) == 1 and refresher.layer.get(WELCOME) is None  # la primera lectura, en el arranque
        for _ in range(200):
            if refresher.layer.get(WELCOME) is not None:
                break
            await asyncio.sleep(0.01)
        # Paso la vuelta caida (failures volvio a 0 con la buena) y el lazo siguio.
        assert refresher.layer.get(WELCOME) == TemplateHeaderMedia("image", URL) and refresher.failures == 0
        assert len(reads) >= 3
        await refresher.stop()
        stopped = len(reads)
        await asyncio.sleep(0.05)
        assert len(reads) == stopped  # cortado: no relee mas
        await refresher.stop()  # dos veces no rompe

    asyncio.run(scenario())
