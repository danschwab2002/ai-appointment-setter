"""Las ofertas del producto en Hotmart para el Automation Expert (G1-06, E1).

FIXTURES, todos reales:

- ``tests/fixtures/hotmart_api_products_list_att1_20261210.json`` y
  ``tests/fixtures/hotmart_api_product_offers_att1_20261210.json``: la API de Hotmart de
  la cuenta de ATT1 leida desde adentro de su bridge el 2026-12-10 (E-680, F6, PR #558):
  el producto 5071808 y sus 11 ofertas.
- ``tests/fixtures/instances/att1-85a2d1f-20261203/instancia.toml``: el manifiesto vivo de
  ATT1 del 2026-12-03, con sus 4 ofertas declaradas (gopi6lh7, bmaztyhg, 2uafw5bg,
  wmkq4ba9). Para ``ofertas_no_sumables`` se le suma una linea en una copia: la oferta de la
  recuperacion de GHL (83utgyow, que el manifiesto deja afuera en un comentario) y la del
  order bump (aqfwecjt). Las dos estan entre las 11 de la captura.
- ``tests/fixtures/instances/maribel-980e91c-20261203/instancia.toml``: el de Maribel con
  ``[[productos]]`` (forever-young, producto de Hotmart 8982432).

Los errores de Hotmart (403, 500, timeout) se DERIVAN de la captura cambiando solo la
respuesta, y se nombran asi.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
import json
from pathlib import Path
import shutil
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import httpx
import pytest

from bridge import hotmart_offers_read
from bridge.app import Settings, create_app
from bridge.hotmart_api import HotmartApiClient, HotmartApiCredentials
from bridge.hotmart_catalog import CATALOG_READ_ENV, HotmartCatalogReader
from bridge.hotmart_offers_read import (
    ROUTE,
    OffersRejected,
    build_offers_body,
    product_view,
    register_offers,
)
from bridge.instance_manifest import (
    InstanceManifest,
    ManifestError,
    _validate_non_addable_offers,
)

FIXTURES = Path(__file__).parent / "fixtures"
ATT1_DIR = FIXTURES / "instances" / "att1-85a2d1f-20261203"
MARIBEL_DIR = FIXTURES / "instances" / "maribel-980e91c-20261203"
TOKEN = "e" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
NOW = datetime(2026, 12, 10, 4, 0, tzinfo=UTC)
NO_SUMABLES = '["83utgyow", "aqfwecjt"]'
DECLARED = {"gopi6lh7", "bmaztyhg", "2uafw5bg", "wmkq4ba9"}
HOTMART_SECRET = "cuerpo-de-hotmart-que-no-sale"


def _capture(name: str) -> dict[str, Any]:
    data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    assert data["_origen"]["clase"] == "captura real"
    return data["respuestas"]["200"]


PRODUCTS = _capture("hotmart_api_products_list_att1_20261210.json")
OFFERS = _capture("hotmart_api_product_offers_att1_20261210.json")
UCODE = PRODUCTS["items"][0]["ucode"]
OFFERS_PATH = f"/products/api/v1/products/{UCODE}/offers"
ALL_CODES = [item["code"] for item in OFFERS["items"]]


def _manifest_copy(tmp_path: Path, extra: str | None = None, source: Path = ATT1_DIR) -> Path:
    """Una copia del manifiesto real; ``extra`` va debajo de ``precio`` de ``[hotmart]``."""
    target = tmp_path / source.name
    shutil.copytree(source, target)
    if extra is not None:
        path = target / "instancia.toml"
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines(keepends=True)
        start = lines.index("[hotmart]\n")
        at = next(i for i in range(start, len(lines)) if lines[i].startswith("precio = "))
        lines.insert(at + 1, extra + "\n")
        path.write_text("".join(lines), encoding="utf-8")
    return target / "instancia.toml"


def _att1(tmp_path: Path, no_sumables: bool = True) -> InstanceManifest:
    extra = f"ofertas_no_sumables = {NO_SUMABLES}" if no_sumables else None
    return InstanceManifest.from_toml_file(_manifest_copy(tmp_path, extra))


class FakeHotmart:
    """Hotmart contesta con la captura real; ``offers`` cambia solo la de las ofertas."""

    def __init__(self, offers: httpx.Response | None = None, products: httpx.Response | None = None,
                 delay: float = 0.0) -> None:
        self.offers = offers or httpx.Response(200, json=OFFERS)
        self.products = products or httpx.Response(200, json=PRODUCTS)
        self.delay = delay
        self.calls: list[httpx.Request] = []

    async def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if "oauth/token" in request.url.path:
            return httpx.Response(200, json={"access_token": "t", "expires_in": 172799})
        assert request.method == "GET", "la lectura nunca escribe"
        if self.delay:
            await asyncio.sleep(self.delay)
        if request.url.path == "/products/api/v1/products":
            assert request.url.params["id"] == "5071808"
            return self.products
        assert request.url.path == OFFERS_PATH
        return self.offers

    def reader(self) -> HotmartCatalogReader:
        client = HotmartApiClient(
            credentials=HotmartApiCredentials(client_id="i", client_secret="s", basic="b"),
            transport=httpx.MockTransport(self.handler),
        )
        return HotmartCatalogReader(client)


def _read(manifest: InstanceManifest, producto: str | None = None) -> dict[str, object]:
    view = product_view(manifest, producto)
    reading = asyncio.run(FakeHotmart().reader().read_product(view.hotmart_product_id))
    assert reading is not None
    return build_offers_body(reading, view, read_at=NOW)


def _states(body: dict[str, object]) -> dict[str, str]:
    return {offer["codigo"]: offer["estado"] for offer in body["ofertas"]}  # type: ignore[index,union-attr]


# --------------------------------------------------------------- el manifiesto


def test_the_two_offers_left_out_are_in_the_capture() -> None:
    assert len(ALL_CODES) == 11
    assert {"83utgyow", "aqfwecjt"} <= set(ALL_CODES)
    assert DECLARED <= set(ALL_CODES)


def test_without_the_field_the_manifest_is_the_same(tmp_path: Path) -> None:
    live = InstanceManifest.from_toml_file(ATT1_DIR / "instancia.toml")
    assert live.non_addable_offer_codes == ()
    assert {offer.code for offer in live.offers} == DECLARED
    with_field = _att1(tmp_path)
    assert with_field.non_addable_offer_codes == ("83utgyow", "aqfwecjt")
    # El campo no cambia nada de lo que factura: mismo binding.
    assert with_field.to_commercial_ally_configs() == live.to_commercial_ally_configs()
    assert replace(with_field, non_addable_offer_codes=()) == live


@pytest.mark.parametrize("line,error", [
    ('ofertas_no_sumables = ["83utgyow", "bmaztyhg"]', "bmaztyhg esta declarada en las ofertas"),
    ('ofertas_no_sumables = ["83utgyow", "83utgyow"]', "repetido"),
    ('ofertas_no_sumables = ["83-utgyow"]', "no es un codigo de oferta"),
    ('ofertas_no_sumables = "83utgyow"', "debe ser una lista"),
    ("ofertas_no_sumables = [83]", "debe ser una lista"),
    ("ofertas_no_sumable = []", "claves no soportadas ofertas_no_sumable"),
])
def test_a_bad_list_does_not_load(tmp_path: Path, line: str, error: str) -> None:
    with pytest.raises(ManifestError, match=error):
        InstanceManifest.from_toml_file(_manifest_copy(tmp_path, line))


def test_a_second_product_takes_the_field_too(tmp_path: Path) -> None:
    path = _manifest_copy(tmp_path, source=MARIBEL_DIR)
    text = path.read_text(encoding="utf-8")
    anchor = 'precio = "199"'
    assert text.count(anchor) == 1
    path.write_text(text.replace(anchor, anchor + '\nofertas_no_sumables = ["zzzz1111"]'), encoding="utf-8")
    manifest = InstanceManifest.from_toml_file(path)
    commerce = manifest.products[1].commerce
    assert commerce is not None and commerce.non_addable_offer_codes == ("zzzz1111",)
    assert manifest.non_addable_offer_codes == ()
    # En el principal, la oferta de forever-young no choca: es de otro producto de Hotmart.
    view = product_view(manifest, "forever-young")
    assert view.hotmart_product_id == 8982432 and view.non_addable == {"zzzz1111"}
    assert "psy41i56" in view.declared


def test_left_out_in_one_product_and_declared_in_another_with_the_same_hotmart_product() -> None:
    manifest = InstanceManifest.from_toml_file(MARIBEL_DIR / "instancia.toml")
    second = manifest.products[1]
    assert second.commerce is not None
    shared = replace(second, commerce=replace(
        second.commerce, hotmart_product_id=manifest.hotmart_product_id,
        non_addable_offer_codes=(manifest.offers[0].code,)))
    with pytest.raises(ManifestError, match="declarada en otro producto"):
        _validate_non_addable_offers(replace(manifest, products=(manifest.products[0], shared)))


# --------------------------------------------------------------- el cruce con Hotmart


def test_att1_declared_left_out_and_addable(tmp_path: Path) -> None:
    body = _read(_att1(tmp_path))
    states = _states(body)
    assert list(states) == ALL_CODES  # el orden de Hotmart
    assert {code for code, state in states.items() if state == "declarada"} == DECLARED
    assert {code for code, state in states.items() if state == "no_sumable"} == {"83utgyow", "aqfwecjt"}
    assert {code for code, state in states.items() if state == "sumable"} == {
        "si2c5i2i", "42urk6fc", "70wzadh0", "7szu9m58", "q9ll2c9p"}
    assert body["conteo"] == {"declarada": 4, "no_sumable": 2, "sumable": 5}
    assert body["avisos"] == []
    assert body["declaradas_que_hotmart_no_lista"] == []
    assert body["no_sumables_que_hotmart_no_lista"] == []
    assert body["contract"] == "hotmart-catalog-read-v1" and body["contract_version"].startswith("1.")  # type: ignore[union-attr]
    assert body["producto"] == {"clave": None, "hotmart_producto_id": 5071808, "nombre": "Alimenta tu Tiroides",
                                "estado_en_hotmart": "ACTIVE", "moneda": "USD", "precio": "47"}
    assert body["leido_en"] == "2026-12-10T04:00:00Z"
    by_code = {offer["codigo"]: offer for offer in body["ofertas"]}  # type: ignore[index,union-attr]
    # La principal de Hotmart no es la por defecto del manifiesto (gopi6lh7): se informa tal cual.
    assert by_code["bmaztyhg"] == {"codigo": "bmaztyhg", "nombre": "VSL | ORG | A | 47USD 🟢", "precio": "47",
                                   "moneda": "USD", "modo_de_pago": "PAY_IN_FULL", "principal": True,
                                   "estado": "declarada", "avisos": []}
    assert [code for code, offer in by_code.items() if offer["principal"]] == ["bmaztyhg"]
    assert by_code["si2c5i2i"]["avisos"] == []
    assert by_code["q9ll2c9p"]["avisos"] == ["moneda_distinta_del_producto"]
    assert by_code["q9ll2c9p"]["precio"] == "842.24"
    assert by_code["42urk6fc"]["avisos"] == ["precio_distinto_del_producto"]


def test_without_the_field_nothing_is_left_out_and_it_says_so() -> None:
    body = _read(InstanceManifest.from_toml_file(ATT1_DIR / "instancia.toml"))
    assert body["conteo"] == {"declarada": 4, "no_sumable": 0, "sumable": 7}
    assert body["avisos"] == ["ofertas_no_sumables_sin_declarar"]


def test_a_product_key_picks_the_product() -> None:
    # Sin [[productos]] cualquier clave es el principal, como offer_codes_of_product (E-410).
    att1 = InstanceManifest.from_toml_file(ATT1_DIR / "instancia.toml")
    assert product_view(att1, "att1").hotmart_product_id == 5071808
    manifest = InstanceManifest.from_toml_file(MARIBEL_DIR / "instancia.toml")
    assert product_view(manifest, None).hotmart_product_id == 8443991
    assert product_view(manifest, "maribel").hotmart_product_id == 8443991
    with pytest.raises(OffersRejected, match="producto_desconocido"):
        product_view(manifest, "no-existe")
    with pytest.raises(OffersRejected, match="producto_invalid"):
        product_view(manifest, "Maribel")


# --------------------------------------------------------------- la ruta


def _app(tmp_path: Path, fake: FakeHotmart, *, timeout: float = 5.0) -> TestClient:
    def require_token(authorization: str | None) -> None:
        if authorization != f"Bearer {TOKEN}":
            raise HTTPException(status_code=401, detail="automation_expert_authentication_required")

    app = FastAPI()
    assert register_offers(app, require_token=require_token, busy=lambda: None, slots=asyncio.Semaphore(2),
                           env={CATALOG_READ_ENV: "true"}, manifest=_att1(tmp_path), reader=fake.reader(),
                           now=lambda: NOW, timeout_seconds=timeout)
    return TestClient(app)


def test_the_route_answers_with_the_token(tmp_path: Path) -> None:
    fake = FakeHotmart()
    client = _app(tmp_path, fake)
    assert client.get(ROUTE).status_code == 401
    assert fake.calls == []
    response = client.get(ROUTE, headers=AUTH)
    assert response.status_code == 200
    assert _states(response.json())["83utgyow"] == "no_sumable"
    assert all(call.method in ("GET", "POST") for call in fake.calls)
    assert [call.method for call in fake.calls if "oauth" not in call.url.path] == ["GET", "GET"]


@pytest.mark.parametrize("query,detail", [
    ("?producto=ATT1", "producto_invalid"),
    ("?producto=" + "a" * 129, "producto_invalid"),
    ("?producto=a&producto=b", "producto_invalid"),
    ("?dias=7", "producto_invalid"),
])
def test_a_bad_product_never_reaches_hotmart(tmp_path: Path, query: str, detail: str) -> None:
    fake = FakeHotmart()
    response = _app(tmp_path, fake).get(ROUTE + query, headers=AUTH)
    assert (response.status_code, response.json()) == (422, {"detail": detail})
    assert fake.calls == []


@pytest.mark.parametrize("fake,code,detail", [
    # DERIVADO: la misma lectura con un 403 de Hotmart en las ofertas (permiso).
    (lambda: FakeHotmart(offers=httpx.Response(403, json={"error": HOTMART_SECRET})), 502, "hotmart_read_rejected"),
    # DERIVADO: un 500 de Hotmart.
    (lambda: FakeHotmart(offers=httpx.Response(500, text=HOTMART_SECRET)), 503, "hotmart_read_unavailable"),
    # DERIVADO: un cuerpo que no es JSON.
    (lambda: FakeHotmart(offers=httpx.Response(200, text=HOTMART_SECRET)), 503, "hotmart_read_unavailable"),
    # DERIVADO: la cuenta no tiene el producto (lista vacia).
    (lambda: FakeHotmart(products=httpx.Response(200, json={"items": [], "page_info": {}})), 422,
     "hotmart_product_not_found"),
])
def test_hotmart_errors_are_closed_codes_without_the_body(tmp_path: Path, fake: Any, code: int,
                                                          detail: str) -> None:
    response = _app(tmp_path, fake()).get(ROUTE, headers=AUTH)
    assert (response.status_code, response.json()) == (code, {"detail": detail})
    assert HOTMART_SECRET not in response.text


def test_a_slow_hotmart_is_unavailable(tmp_path: Path) -> None:
    response = _app(tmp_path, FakeHotmart(delay=0.5), timeout=0.05).get(ROUTE, headers=AUTH)
    assert (response.status_code, response.json()) == (503, {"detail": "hotmart_read_unavailable"})


# --------------------------------------------------------------- el flag


def test_flag_off_registers_nothing_and_opens_nothing(tmp_path: Path) -> None:
    app = FastAPI()
    env = {"INSTANCE_MANIFEST_PATH": str(tmp_path / "no-existe.toml"),
           "HOTMART_API_CREDENTIALS_FILE": str(tmp_path / "no-existe")}
    for value in (None, "false", "0"):
        flags = {} if value is None else {CATALOG_READ_ENV: value}
        assert register_offers(app, require_token=lambda a: None, busy=lambda: None,
                               slots=asyncio.Semaphore(2), env={**env, **flags}) is False
    assert TestClient(app).get(ROUTE, headers=AUTH).status_code == 404


def _settings() -> Settings:
    manifest = InstanceManifest.from_toml_file(ATT1_DIR / "instancia.toml")
    return Settings(
        webhook_secret="test-secret",
        allowed_jid=None,
        capture_dir=Path("/tmp/automation-expert-captures"),
        max_age_seconds=300,
        commercial_ally_config=manifest.to_commercial_ally_config(),
        commercial_ally_manifest_path=Path("/instancia/instancia.toml"),
        instance_manifest=manifest,
        hermes_model_name=manifest.agent_model_name,
        agent_bot_id=2,
        chatwoot_base_url="https://chatwoot.example.org",
        agent_provenance_scope_ref="att1-agent-bot",
        pilot_boundary_enabled=False,
        automation_expert_read_enabled=True,
        automation_expert_read_token=TOKEN,
    )


class _Supabase:
    async def resolve_commercial_ally_runtime_binding(self, config: object) -> object:
        return config


def test_the_bridge_without_the_flag_has_no_route(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(CATALOG_READ_ENV, raising=False)
    app = create_app(_settings(), supabase_client=_Supabase())  # type: ignore[arg-type]
    assert ROUTE not in {getattr(route, "path", None) for route in app.router.routes}
    assert TestClient(app).get(ROUTE, headers=AUTH).status_code == 404


def test_the_bridge_with_the_flag_serves_it_behind_the_ae_token(monkeypatch: pytest.MonkeyPatch,
                                                                 tmp_path: Path) -> None:
    fake = FakeHotmart()
    credentials = tmp_path / "hotmart"
    credentials.write_text("HOTMART_CLIENT_ID=a\nHOTMART_CLIENT_SECRET=b\nHOTMART_BASIC=c\n", encoding="utf-8")
    monkeypatch.setenv(CATALOG_READ_ENV, "true")
    monkeypatch.setenv("INSTANCE_MANIFEST_PATH", str(_manifest_copy(tmp_path, f"ofertas_no_sumables = {NO_SUMABLES}")))
    monkeypatch.setenv("HOTMART_API_CREDENTIALS_FILE", str(credentials))
    built: list[object] = []

    def build(env: object, *, credentials_path: object) -> HotmartCatalogReader:
        built.append(credentials_path)
        return fake.reader()

    monkeypatch.setattr(hotmart_offers_read, "build_catalog_reader", build)
    client = TestClient(create_app(_settings(), supabase_client=_Supabase()))  # type: ignore[arg-type]
    assert built == [str(credentials)]
    assert client.get(ROUTE).status_code == 401
    assert client.get(ROUTE, headers={"Authorization": "Bearer " + "x" * 40}).status_code == 401
    response = client.get(ROUTE, headers=AUTH)
    assert response.status_code == 200
    assert response.json()["conteo"] == {"declarada": 4, "no_sumable": 2, "sumable": 5}


def test_the_bridge_with_the_flag_and_without_credentials_does_not_start(monkeypatch: pytest.MonkeyPatch,
                                                                         tmp_path: Path) -> None:
    monkeypatch.setenv(CATALOG_READ_ENV, "true")
    monkeypatch.setenv("INSTANCE_MANIFEST_PATH", str(ATT1_DIR / "instancia.toml"))
    monkeypatch.delenv("HOTMART_API_CREDENTIALS_FILE", raising=False)
    with pytest.raises(ValueError, match="credentials_path_missing"):
        create_app(_settings(), supabase_client=_Supabase())  # type: ignore[arg-type]
    monkeypatch.delenv("INSTANCE_MANIFEST_PATH")
    with pytest.raises(ValueError, match="INSTANCE_MANIFEST_PATH"):
        create_app(_settings(), supabase_client=_Supabase())  # type: ignore[arg-type]
