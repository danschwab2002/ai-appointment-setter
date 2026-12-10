"""Las reglas de una oferta que propone el AE (instance-offer-additions-v1, E-684, G1-06 E2).

FIXTURES, todos reales (los mismos de ``test_hotmart_offers_read.py``):

- ``tests/fixtures/hotmart_api_products_list_att1_20261210.json`` y
  ``tests/fixtures/hotmart_api_product_offers_att1_20261210.json``: la API de Hotmart de ATT1
  (producto 5071808, 11 ofertas), capturada el 10/12.
- ``tests/fixtures/instances/att1-85a2d1f-20261203/instancia.toml``: el manifiesto vivo de ATT1, con
  ``ofertas_no_sumables`` agregado en una copia.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from bridge import instance_offer_additions as rules
from bridge.instance_manifest import InstanceManifest
from bridge.hotmart_offers_read import OffersRejected

from test_hotmart_offers_read import ATT1_DIR, DECLARED, NOW, FakeHotmart, _att1

PAGE = "https://www.metodoraizana.com/att1/navidad/ads-a"


def _reading():
    reading = asyncio.run(FakeHotmart().reader().read_product(5071808))
    assert reading is not None
    return reading


READING = _reading()


def _evaluate(manifest: InstanceManifest, code: str, url: str = PAGE, taken=(), producto=None):
    proposal = rules.parse_proposal({"codigo_oferta": code, "url": url, "origen": "pauta"}
                                    | ({"producto": producto} if producto else {}))
    target = rules.product_target(manifest, producto)
    return rules.evaluate(proposal, manifest=manifest, target=target, reading=READING, read_at=NOW, taken=taken)


def _codes(findings) -> set[str]:
    return {item["code"] for item in findings}


def test_si2c5i2i_passes_with_what_hotmart_says(tmp_path: Path) -> None:
    result = _evaluate(_att1(tmp_path), "si2c5i2i")
    assert result.ok and result.blocks == () and result.warnings == ()
    offer = result.offer
    assert offer is not None
    assert offer["site"] == "metodoraizana" and offer["landing_id"] == "att1-navidad-ads-a"
    assert offer["page_host"] == "www.metodoraizana.com" and offer["page_path"] == "/att1/navidad/ads-a"
    hotmart = offer["hotmart"]
    assert hotmart["precio"] == "47" and hotmart["moneda"] == "USD" and hotmart["modo_de_pago"] == "PAY_IN_FULL"
    assert hotmart["producto_id"] == 5071808 and hotmart["leido_en"] == "2026-12-10T04:00:00Z"
    assert len(hotmart["huella"]) == 64


def test_q9ll2c9p_blocks_on_currency(tmp_path: Path) -> None:
    result = _evaluate(_att1(tmp_path), "q9ll2c9p")
    assert _codes(result.blocks) == {"moneda_distinta_del_producto"} and result.offer is None
    # El precio en otra moneda no se compara: no hay aviso de precio.
    assert "precio_distinto_del_producto" not in _codes(result.warnings)


def test_42urk6fc_warns_on_price_and_still_passes(tmp_path: Path) -> None:
    result = _evaluate(_att1(tmp_path), "42urk6fc")
    assert result.ok and _codes(result.warnings) == {"precio_distinto_del_producto"}
    assert result.offer is not None and result.offer["hotmart"]["precio"] == "67"


@pytest.mark.parametrize("code", sorted(DECLARED))
def test_a_declared_offer_blocks(tmp_path: Path, code: str) -> None:
    assert "oferta_ya_declarada" in _codes(_evaluate(_att1(tmp_path), code).blocks)


def test_83utgyow_left_out_blocks(tmp_path: Path) -> None:
    assert _codes(_evaluate(_att1(tmp_path), "83utgyow").blocks) == {"oferta_no_sumable"}


def test_an_offer_not_in_hotmart_blocks(tmp_path: Path) -> None:
    assert "oferta_no_esta_en_hotmart" in _codes(_evaluate(_att1(tmp_path), "zzzz9999").blocks)


def test_without_the_left_out_list_it_warns() -> None:
    live = InstanceManifest.from_toml_file(ATT1_DIR / "instancia.toml")
    result = _evaluate(live, "si2c5i2i")
    assert result.ok and _codes(result.warnings) == {"ofertas_no_sumables_sin_declarar"}


@pytest.mark.parametrize("url,code", [
    ("https://otro-dominio.com/att1/x", "pagina_en_otro_dominio"),
    ("https://www.metodoraizana.com/att1/evg/vsl/ads-a", "pagina_ya_usada"),
    ("https://www.metodoraizana.com/", "landing_no_derivable"),
])
def test_where_the_link_goes(tmp_path: Path, url: str, code: str) -> None:
    assert code in _codes(_evaluate(_att1(tmp_path), "si2c5i2i", url=url).blocks)


def test_a_live_addition_takes_its_code_page_and_landing(tmp_path: Path) -> None:
    manifest = _att1(tmp_path)
    row = {"addition_id": "a", "codigo": "si2c5i2i", "funnel_ref": manifest.funnel_ref, "site": "metodoraizana",
           "landing_id": "att1-navidad-ads-a", "page_host": "www.metodoraizana.com", "page_path": "/att1/navidad/ads-a"}
    assert {"oferta_ya_sumada", "pagina_ya_usada"} <= _codes(_evaluate(manifest, "si2c5i2i", taken=[row]).blocks)
    other_page = dict(row, codigo="70wzadh0", page_path="/att1/navidad/ads-a/")
    assert _codes(_evaluate(manifest, "si2c5i2i", taken=[other_page]).blocks) == {"landing_ya_usada"}
    # La propia fila no se cuenta contra si misma al rehacerla.
    proposal = rules.parse_proposal({"codigo_oferta": "si2c5i2i", "url": PAGE, "origen": "pauta"})
    again = rules.evaluate(proposal, manifest=manifest, target=rules.product_target(manifest, None),
                           reading=READING, read_at=NOW, taken=[row], addition_id="a")
    assert again.ok


def test_the_cap_counts_live_additions(tmp_path: Path) -> None:
    manifest = _att1(tmp_path)
    free = rules.MAX_ADDITIONAL_OFFERS - (len(manifest.offers) - 1)
    rows = [{"addition_id": str(i), "codigo": f"x{i:07d}", "funnel_ref": manifest.funnel_ref, "site": "s",
             "landing_id": f"l{i}", "page_host": "h", "page_path": f"/{i}"} for i in range(free)]
    assert "tope_de_ofertas" in _codes(_evaluate(manifest, "si2c5i2i", taken=rows).blocks)
    assert _evaluate(manifest, "si2c5i2i", taken=rows[:-1]).ok


@pytest.mark.parametrize("raw", [
    {"codigo_oferta": "si2c5i2i", "url": PAGE, "origen": "pauta", "precio": "1"},
    {"codigo_oferta": "si2c5i2i", "url": PAGE, "origen": "pauta", "moneda": "USD"},
    {"codigo_oferta": "si2c5i2i", "url": "http://www.metodoraizana.com/a", "origen": "pauta"},
    {"codigo_oferta": "si2c5i2i", "url": PAGE + "?utm_source=x", "origen": "pauta"},
    {"codigo_oferta": "si2c5i2i", "url": "https://www.metodoraizana.com:8443/a", "origen": "pauta"},
    {"codigo_oferta": "si2c5i2i", "url": PAGE, "origen": "whatsapp"},
    {"codigo_oferta": "si-2c5", "url": PAGE, "origen": "pauta"},
])
def test_the_model_never_brings_price_or_currency_and_the_url_is_clean(raw: dict[str, str]) -> None:
    with pytest.raises(rules.OfferProposalInvalid) as error:
        rules.parse_proposal(raw)
    assert error.value.code == "offer_invalid"


def test_a_bad_product_key_is_rejected(tmp_path: Path) -> None:
    # ATT1 no tiene [[productos]]: una clave bien formada es el principal (como E1); una mal formada no.
    with pytest.raises(OffersRejected, match="producto_invalid"):
        rules.product_target(_att1(tmp_path), "No Existe")


@pytest.mark.parametrize("path,landing", [
    ("/att1/blacknov/ads-a", "att1-blacknov-ads-a"),
    ("/Navidad_2026/", "navidad-2026"),
    ("/", None),
])
def test_derive_landing_id(path: str, landing: str | None) -> None:
    assert rules.derive_landing_id(path) == landing


def test_the_fingerprint_changes_with_the_price() -> None:
    offer = next(item for item in READING.offers if item.code == "si2c5i2i")
    from dataclasses import replace
    assert rules.reading_fingerprint(READING, offer) != rules.reading_fingerprint(READING, replace(offer, price="48"))
