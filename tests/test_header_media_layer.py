"""Los flujos y los envios leen la capa de medios (template-header-media-v1 1.1.0, G1-17 E4).

Mapa: ``mapa-g1-17-multimedia-en-plantillas.md`` del OS, §2.3, §2.5 y E4 de §4.

**La prueba central es de equivalencia:** una imagen declarada en ``[plantillas.imagenes]`` y la misma imagen
publicada en la capa (con el manifiesto sin ella) arman el mismo envio, byte a byte, en el paso nativo con y
sin boton de checkout y en ``params`` (el modo directo), y el validador toma las mismas decisiones. Y con la
capa apagada (``media_layer=None``, el default) o vacia, lo que sale es lo de antes: las mismas constantes
``SIN_IMAGEN_*`` que fijo E-370 contra ``origin/main`` en ``d2ba90b``.

Datos:

* El envio y el catalogo del paso nativo son los de ``test_native_template_image_header.py`` (capturas reales
  de ATT1 y Maribel, con el encabezado de imagen agregado con la forma documentada por Meta).
* El video es real: ``tests/fixtures/bulk_send_worker/att1_vouch_video_inbox_11_20261210.json`` (G1-17 E2), la
  plantilla ``att1_entrevista_vouch_03`` del catalogo de la bandeja 11 y el ``template_params`` que salio a mano
  el 10/12, con el link del video.
* Lo que devuelve ``resolve_template_header_media_v1`` tiene la forma de la funcion de
  ``20261211200000_template_header_media_v1.sql`` (probada contra Postgres real en E3).
"""

from __future__ import annotations

import asyncio
import copy
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
import test_flow_engine_native_dispatch as dispatch
import test_flow_engine_native_payment_failure_branches as branches
import test_template_media as media_tests
from test_bulk_send_video_header import _app as bulk_app
from test_bulk_send_video_header import _propose as bulk_propose
from test_bulk_send_video_header import _static_vouch
from test_durable_dispatcher_approved_template import TEMPLATE
from test_flow_engine_native_dispatch import WELCOME, _dispatcher, _NativeAuthority, _run, _templates
from test_flow_validator import CONFIRMED, INSTANCE, run_new, welcome
from test_native_template_image_header import (
    SIN_IMAGEN_ATT1,
    SIN_IMAGEN_MARIBEL,
    _body,
    _catalog,
    _chatwoot,
    _header_findings,
    _image_header,
    _with_header,
)

from bridge import flow_change_api
from bridge.approved_templates import TemplateHeaderMedia
from bridge.flow_change_operator import instance_from_input
from bridge.flow_definition import InstanceView
from bridge.header_media_layer import (
    HeaderMediaLayer,
    HeaderMediaLayerRefresher,
    LayerEntry,
    entries_from_resolve,
    names_by_format,
)

CAPTURE = json.loads((Path(__file__).resolve().parent / "fixtures" / "bulk_send_worker"
                      / "att1_vouch_video_inbox_11_20261210.json").read_text(encoding="utf-8"))
VOUCH = CAPTURE["catalog_template"]
VIDEO_LINK = CAPTURE["template_params"]["processed_params"]["header"]["media_url"]
URL = "https://recursos.ejemplo.com/imagenes/bono.png"
OTHER = "https://recursos.ejemplo.com/imagenes/otra.png"
MEDIA = TemplateHeaderMedia("image", URL)
CONFIRMED_NAME = CONFIRMED["name"]


def _row(name: str, url: str, *, tipo: str = "image", idioma: str = "es_MX", recheo: str | None = "ok",
         media_id: str = "6c1d2e3f-4444-4a5b-8c6d-000000000001") -> dict[str, Any]:
    """Una fila de ``resolve_template_header_media_v1`` (las claves de la funcion de 20261211200000)."""
    return {"media_id": media_id, "plantilla": name, "idioma": idioma,
            "formato": "IMAGE" if tipo == "image" else "VIDEO", "tipo": tipo, "url": url, "sha256": "a" * 64,
            "bytes": 82_000, "recheo": recheo, "ultimo_recheo": None, "medido_en": "2026-12-10T23:00:00Z",
            "approved_at": "2026-12-10T23:05:00Z"}


def _layer(*rows: dict[str, Any], allow_video: bool = True) -> HeaderMediaLayer:
    return HeaderMediaLayer(entries_from_resolve({"media": list(rows), "database_at": "x"}, allow_video=allow_video))


# -- La lectura de la capa -------------------------------------------------------------------------------


def test_the_resolve_rows_become_the_layer_by_name() -> None:
    layer = _layer(_row(WELCOME, URL), _row(VOUCH["name"], VIDEO_LINK, tipo="video"))
    assert layer.get(WELCOME) == MEDIA
    assert layer.get(VOUCH["name"]) == TemplateHeaderMedia("video", VIDEO_LINK)
    assert layer.names("IMAGE") == {WELCOME} and layer.names("VIDEO") == {VOUCH["name"]}
    assert layer.get("otra_plantilla_01") is None and layer.get(None) is None


def test_a_video_counts_only_with_the_video_flag() -> None:
    layer = _layer(_row(WELCOME, URL), _row(VOUCH["name"], VIDEO_LINK, tipo="video"), allow_video=False)
    assert layer.get(VOUCH["name"]) is None and len(layer) == 1


@pytest.mark.parametrize("url", ["https://files.example.test/file/abc/mi%20foto.png",
                                 "https://Files.example.test/file/abc/foto.png"])
def test_a_link_chatwoot_would_rewrite_is_skipped_without_dropping_the_rest(url: str) -> None:
    layer = _layer(_row("mala_01", url, media_id="m1"), _row(WELCOME, URL, media_id="m2"))
    assert layer.get("mala_01") is None and layer.get(WELCOME) == MEDIA


def test_a_name_with_two_languages_is_ambiguous_and_not_used() -> None:
    layer = _layer(_row(WELCOME, URL, idioma="es_MX", media_id="m1"), _row(WELCOME, OTHER, idioma="es", media_id="m2"))
    assert layer.get(WELCOME) is None


@pytest.mark.parametrize("found", [None, {}, {"media": "x"}, {"media": [1]}, {"media": [{"plantilla": "a"}]}])
def test_a_shape_that_is_not_the_function_raises(found: object) -> None:
    with pytest.raises(ValueError):
        entries_from_resolve(found, allow_video=True)


def test_a_failed_refresh_keeps_the_last_good_layer() -> None:
    answers: list[object] = [{"media": [_row(WELCOME, URL)]}, RuntimeError("base caida"), {"media": []}]

    async def resolve() -> object:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    refresher = HeaderMediaLayerRefresher(layer=HeaderMediaLayer(), resolve=resolve, allow_video=False)
    assert asyncio.run(refresher.refresh()) is True and refresher.layer.get(WELCOME) == MEDIA
    assert asyncio.run(refresher.refresh()) is False and refresher.failures == 1
    assert refresher.layer.get(WELCOME) == MEDIA  # la ultima lectura buena
    assert asyncio.run(refresher.refresh()) is True and refresher.layer.get(WELCOME) is None  # retirada


# -- El envio: equivalencia con el manifiesto --------------------------------------------------------------


def test_the_layer_does_not_take_part_in_equality_and_off_is_the_default() -> None:
    assert TEMPLATE.media_layer is None
    assert replace(TEMPLATE, media_layer=_layer(_row(WELCOME, URL))) == TEMPLATE


def test_the_manifest_wins_over_the_layer() -> None:
    config = replace(TEMPLATE, header_media=((WELCOME, MEDIA),), media_layer=_layer(_row(WELCOME, OTHER)))
    assert config.header_media_for(WELCOME) == MEDIA


def test_the_direct_params_are_the_same_from_the_manifest_or_the_layer() -> None:
    name = TEMPLATE.first_touch_name
    declared = replace(TEMPLATE, header_media=((name, MEDIA),))
    layered = replace(TEMPLATE, media_layer=_layer(_row(name, URL)))
    for trigger in (None, "payment_failure"):
        kwargs = dict(content="hola", followup=False, buyer_name="Ana", product_name="Alimenta tu Tiroides",
                      trigger_kind=trigger)
        assert layered.params(**kwargs) == declared.params(**kwargs)  # type: ignore[arg-type]
    assert declared.params(content="hola", followup=False, buyer_name="Ana",
                           product_name="X")["processed_params"]["header"] == {"media_url": URL, "media_type": "image"}


def _native_send(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, template: Any, header: dict | None) -> str:
    monkeypatch.setattr(dispatch, "TEMPLATE", template)
    chatwoot = _chatwoot(header)
    _run(_dispatcher(_NativeAuthority(), chatwoot, tmp_path))
    [message] = _templates(chatwoot)
    return _body(message)


def test_a_native_step_sends_the_same_from_the_manifest_or_the_layer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    declared = _native_send(tmp_path / "m", monkeypatch, replace(TEMPLATE, header_media=((WELCOME, MEDIA),)),
                            _image_header())
    layered = _native_send(tmp_path / "c", monkeypatch, replace(TEMPLATE, media_layer=_layer(_row(WELCOME, URL))),
                           _image_header())
    assert layered == declared
    assert json.loads(layered)["template_params"]["processed_params"]["header"] == {"media_url": URL,
                                                                                   "media_type": "image"}


def test_the_checkout_button_sends_the_same_from_the_manifest_or_the_layer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name = "maribel_pago_rechazado_banco_01"
    bodies = []
    for index, template in enumerate((replace(TEMPLATE, header_media=((name, MEDIA),)),
                                      replace(TEMPLATE, media_layer=_layer(_row(name, URL))))):
        monkeypatch.setattr(dispatch, "TEMPLATE", template)
        authority = branches._BranchAuthority(step=replace(branches._parsed_step(), template_branches=None))
        chatwoot = branches._chatwoot()
        for catalog_template in chatwoot.catalog:
            if catalog_template["name"] == name:
                _with_header(catalog_template, _image_header())
        _run(_dispatcher(authority, chatwoot, tmp_path / str(index)))
        [message] = _templates(chatwoot)
        bodies.append(_body(message))
    assert bodies[0] == bodies[1]


@pytest.mark.parametrize("layer", [None, HeaderMediaLayer(), "otra"], ids=["apagada", "vacia", "otra plantilla"])
def test_without_the_media_in_the_layer_the_native_send_is_what_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layer: object
) -> None:
    if layer == "otra":
        layer = _layer(_row("otra_plantilla_01", URL))
    assert _native_send(tmp_path, monkeypatch, replace(TEMPLATE, media_layer=layer), None) == SIN_IMAGEN_ATT1


@pytest.mark.parametrize("layer", [None, HeaderMediaLayer()], ids=["apagada", "vacia"])
def test_without_the_layer_the_checkout_button_send_is_what_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layer: HeaderMediaLayer | None
) -> None:
    monkeypatch.setattr(dispatch, "TEMPLATE", replace(TEMPLATE, media_layer=layer))
    authority = branches._BranchAuthority(step=replace(branches._parsed_step(), template_branches=None))
    chatwoot = branches._chatwoot()
    _run(_dispatcher(authority, chatwoot, tmp_path))
    [message] = _templates(chatwoot)
    assert _body(message) == SIN_IMAGEN_MARIBEL


def test_the_real_video_goes_out_like_the_tenth() -> None:
    """El header que arma la capa para la plantilla de video es el del envio del 10/12."""
    config = replace(TEMPLATE, media_layer=_layer(_row(VOUCH["name"], VIDEO_LINK, tipo="video")))
    media = config.header_media_for(VOUCH["name"])
    assert media is not None
    assert media.processed_header() == CAPTURE["template_params"]["processed_params"]["header"]


# -- El validador ---------------------------------------------------------------------------------------


def _view(*, images: frozenset[str] = frozenset(), videos: frozenset[str] = frozenset(),
          formats: frozenset[str] = frozenset()) -> InstanceView:
    return InstanceView("lancemos", "att1", frozenset({"att1"}), "America/Mexico_City",
                        template_images=images, template_videos=videos, template_media_formats=formats)


def _video_header() -> dict[str, Any]:
    return copy.deepcopy(next(c for c in VOUCH["components"] if c["type"] == "HEADER"))


def test_the_validator_decides_the_same_from_the_manifest_or_the_layer() -> None:
    images, videos = names_by_format(_layer(_row(CONFIRMED_NAME, URL)), frozenset())
    for header in (_image_header(), None):
        from_manifest = run_new(welcome(), catalog=_catalog(header), instance=_view(images=frozenset({CONFIRMED_NAME})))
        from_layer = run_new(welcome(), catalog=_catalog(header), instance=_view(images=images, videos=videos))
        assert [(f.code, f.reason, f.alternative) for f in from_layer] == [
            (f.code, f.reason, f.alternative) for f in from_manifest]


def test_without_the_layer_the_video_and_the_image_block_with_the_old_texts() -> None:
    [video] = _header_findings(run_new(welcome(), catalog=_catalog(_video_header()), instance=INSTANCE))
    assert video.reason.startswith("El encabezado o el pie")
    [image] = _header_findings(run_new(welcome(), catalog=_catalog(_image_header()), instance=INSTANCE))
    assert "equipo técnico" in image.alternative


def test_a_video_published_in_the_layer_passes() -> None:
    view = _view(videos=frozenset({CONFIRMED_NAME}), formats=frozenset({"IMAGE", "VIDEO"}))
    assert _header_findings(run_new(welcome(), catalog=_catalog(_video_header()), instance=view)) == []


def test_without_its_media_a_video_blocks_saying_it_loads_with_the_agent() -> None:
    view = _view(formats=frozenset({"IMAGE", "VIDEO"}))
    [finding] = _header_findings(run_new(welcome(), catalog=_catalog(_video_header()), instance=view))
    assert "un video" in finding.reason and "con el AE" in finding.alternative


def test_with_the_layer_an_undeclared_image_says_it_loads_with_the_agent() -> None:
    [finding] = _header_findings(run_new(welcome(), catalog=_catalog(_image_header()),
                                         instance=_view(formats=frozenset({"IMAGE"}))))
    assert "una imagen" in finding.reason and "con el AE" in finding.alternative


def test_a_layer_without_the_video_flag_keeps_the_video_blocked_as_before() -> None:
    [finding] = _header_findings(run_new(welcome(), catalog=_catalog(_video_header()),
                                         instance=_view(formats=frozenset({"IMAGE"}))))
    assert finding.reason.startswith("El encabezado o el pie")


def test_a_video_in_the_layer_for_a_template_without_one_is_blocked() -> None:
    view = _view(videos=frozenset({CONFIRMED_NAME}), formats=frozenset({"IMAGE", "VIDEO"}))
    [finding] = _header_findings(run_new(welcome(), catalog=_catalog(None), instance=view))
    assert "no tiene encabezado de video" in finding.reason


def test_the_manifest_names_win_in_what_the_validator_sees() -> None:
    layer = _layer(_row("a_01", URL, media_id="m1"), _row("b_01", VIDEO_LINK, tipo="video", media_id="m2"),
                   _row("c_01", URL, media_id="m3"))
    assert names_by_format(layer, frozenset({"b_01"})) == (frozenset({"a_01", "b_01", "c_01"}), frozenset())
    assert names_by_format(None, frozenset({"b_01"})) == (frozenset({"b_01"}), frozenset())


def test_the_operator_input_carries_videos_and_formats_and_they_are_optional() -> None:
    base = {"tenant_ref": "lancemos", "ally_ref": "att1", "products": ["att1"], "time_zone": "America/Mexico_City"}
    assert instance_from_input(base).template_videos == frozenset()
    view = instance_from_input({**base, "template_videos": ["v_01"], "template_media_formats": ["IMAGE", "VIDEO"]})
    assert view.template_videos == {"v_01"} and view.template_media_formats == {"IMAGE", "VIDEO"}


def test_the_change_api_reads_the_layer_on_each_validation() -> None:
    layer = HeaderMediaLayer()
    context = flow_change_api._Context(
        instance={"tenant_ref": "lancemos", "ally_ref": "att1"}, time_zone=None, inbox_id=11, git_sha="x",
        template_images=frozenset({"m_01"}), template_media=lambda: names_by_format(layer, frozenset({"m_01"})),
        template_media_formats=frozenset({"IMAGE", "VIDEO"}))
    assert flow_change_api._instance_view(context, {"products": ["att1"]}).template_videos == frozenset()
    layer.replace(entries_from_resolve({"media": [_row("v_01", VIDEO_LINK, tipo="video")]}, allow_video=True))
    view = flow_change_api._instance_view(context, {"products": ["att1"]})
    assert view.template_videos == {"v_01"} and view.template_images == {"m_01"}


# -- El masivo ------------------------------------------------------------------------------------------


def _bulk_with_layer(layer: HeaderMediaLayer) -> tuple[Any, Any]:
    original = flow_change_api.register_bulk_send_routes

    def with_layer(app: Any, **kwargs: Any) -> None:
        original(app, **kwargs, layer_media=layer.entry)

    flow_change_api.register_bulk_send_routes = with_layer  # type: ignore[assignment]
    try:
        return bulk_app(video_header=True, templates=[_static_vouch()])
    finally:
        flow_change_api.register_bulk_send_routes = original  # type: ignore[assignment]


NAME = "att1_entrevista_vouch_fija_01"


def test_the_bulk_send_takes_the_published_video_when_the_agent_brings_no_link() -> None:
    client, db = _bulk_with_layer(_layer(_row(NAME, VIDEO_LINK, tipo="video")))
    response = bulk_propose(client, NAME)
    assert response.status_code == 201, response.text
    assert db.created[0]["header_image_url"] == VIDEO_LINK


def test_a_media_with_a_problem_in_the_recheck_does_not_make_a_bulk_send() -> None:
    client, db = _bulk_with_layer(_layer(_row(NAME, VIDEO_LINK, tipo="video", recheo="con_problema")))
    response = bulk_propose(client, NAME)
    assert response.json()["detail"] == "bulk_send_media_con_problema" and db.calls == []


def test_the_agent_link_still_wins_when_it_is_another_one() -> None:
    other = "https://files.example.test/file/abc/otro.mp4"
    client, db = _bulk_with_layer(_layer(_row(NAME, VIDEO_LINK, tipo="video", recheo="con_problema")))
    assert bulk_propose(client, NAME, header_image_url=other).status_code == 201
    assert db.created[0]["header_image_url"] == other


def test_without_the_layer_the_bulk_send_still_needs_its_link() -> None:
    client, db = bulk_app(video_header=True, templates=[_static_vouch()])
    assert bulk_propose(client, NAME).json()["detail"] == "bulk_send_image_required"


def test_the_layer_entry_says_when_it_has_a_problem() -> None:
    assert LayerEntry(MEDIA, "m", "con_problema").has_problem and not LayerEntry(MEDIA, "m", "ok").has_problem


# -- El arranque y la pagina --------------------------------------------------------------------------------


def test_with_the_flag_off_there_is_no_layer() -> None:
    from bridge.app import create_app

    app = create_app(media_tests._settings(**media_tests.CHANGE),
                     supabase_client=media_tests._NoSupabase(),  # type: ignore[arg-type]
                     chatwoot_client=media_tests.Inbox())  # type: ignore[arg-type]
    assert app.state.header_media_refresher is None


class _PublishedDb(media_tests.RecheckDb):
    """``resolve_template_header_media_v1``: vacia hasta que la pagina publica, despues con el video."""

    published = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url.path)
        rows = [_row(media_tests.TEMPLATE, media_tests.LINK, tipo="video")] if _PublishedDb.published else []
        return httpx.Response(200, json={"media": rows, "database_at": "2026-12-10T23:00:00Z"})


def test_publishing_on_the_page_reaches_the_send_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    _PublishedDb.published = False
    monkeypatch.setattr(media_tests, "RecheckDb", _PublishedDb)
    original_settings = media_tests._settings
    monkeypatch.setattr(media_tests, "_settings",
                        lambda **kw: original_settings(**kw, template_video_header_enabled=True))
    client, db, _, _ = media_tests._page_app()
    refresher = client.app.state.header_media_refresher  # type: ignore[attr-defined]
    assert refresher is not None and refresher.layer.get(media_tests.TEMPLATE) is None
    _PublishedDb.published = True
    assert media_tests._done(media_tests._approve(client)) == "publicada"
    assert refresher.layer.get(media_tests.TEMPLATE) == TemplateHeaderMedia("video", media_tests.LINK)
