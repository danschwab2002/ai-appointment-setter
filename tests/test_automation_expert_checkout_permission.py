"""DAN-332: el Automation Expert ve de donde sale el permiso de WhatsApp de cada producto.

El 28/12 una persona del equipo le dijo que la landing del taller no tiene formulario y que el carrito tenia que
funcionar con el aviso de Hotmart. El permiso ya salia del aviso del checkout, pero ninguna lectura lo mostraba y la
guia decia que el carrito le llega a quien dejo el formulario: contesto que era imposible y pidio un formulario.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from bridge.automation_expert_read import instance_products
from bridge.instance_manifest import InstanceManifest
from bridge.permission_connectors import PERMISSION_NOTICE_CONNECTOR_ENV, choose_notice
from test_automation_expert_native_reads import _reader
from test_automation_expert_read_app import AUTH, _client

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "profiles" / "automation-expert" / "skills"
MANIFEST = InstanceManifest.from_toml_file(
    ROOT / "tests/fixtures/instances/maribel-980e91c-20261203/instancia.toml")
FIELD = "whatsapp_permission_without_form"


def _products(monkeypatch: pytest.MonkeyPatch, manifest: InstanceManifest = MANIFEST) -> dict[str, dict[str, Any]]:
    monkeypatch.setenv(PERMISSION_NOTICE_CONNECTOR_ENV, "true")
    return {str(product["product_ref"]): product for product in instance_products(manifest)}


def _with_notice() -> Any:
    return next(n for n in MANIFEST.permission_notices if n.valid_at(datetime.now(UTC)) and not n.offer_refs)


def test_a_product_with_a_checkout_notice_needs_no_form_and_one_without_it_does(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    notice, products = _with_notice(), _products(monkeypatch)
    permission = products[notice.product_ref][FIELD]
    assert permission["events"] == ["carrito", "pago_fallido"] and permission["every_offer"] is True
    assert permission["offers_with_permission"] and permission["offers_without_permission"] == []
    assert notice.text in [entry["text"] for entry in permission["notices"]]
    without = [p for ref, p in products.items() if ref not in {n.product_ref for n in MANIFEST.permission_notices}]
    assert without and all(product[FIELD] is None for product in without)


def test_an_offer_out_of_the_notice_is_said(monkeypatch: pytest.MonkeyPatch) -> None:
    notice = _with_notice()
    offers = next(p.commerce.offers for p in MANIFEST.products
                  if p.commerce is not None and p.commerce.funnel_ref == notice.product_ref)
    only = replace(MANIFEST, permission_notices=(replace(notice, offer_refs=(offers[0].code,)),))
    permission = _products(monkeypatch, only)[notice.product_ref][FIELD]
    assert permission["every_offer"] is False
    assert permission["offers_with_permission"] == [offers[0].code]
    assert permission["offers_without_permission"] == [offer.code for offer in offers[1:]]


@pytest.mark.parametrize("change", ["cerrado", "futuro"])
def test_a_notice_that_is_not_in_force_gives_no_permission(monkeypatch: pytest.MonkeyPatch, change: str) -> None:
    notice, now = _with_notice(), datetime.now(UTC)
    moved = (replace(notice, valid_until=now - timedelta(minutes=1)) if change == "cerrado"
             else replace(notice, valid_from=now + timedelta(days=1)))
    products = _products(monkeypatch, replace(MANIFEST, permission_notices=(moved,)))
    assert products[notice.product_ref][FIELD] is None


def test_what_the_agent_reads_is_what_the_connector_does(monkeypatch: pytest.MonkeyPatch) -> None:
    products, now = _products(monkeypatch), datetime.now(UTC)
    for product in MANIFEST.products:
        if product.commerce is None:
            continue
        ref = product.commerce.funnel_ref
        covered = (products[ref][FIELD] or {}).get("offers_with_permission", [])
        for offer in product.commerce.offers:
            choice = choose_notice(MANIFEST.permission_notices, event_type="PURCHASE_OUT_OF_SHOPPING_CART",
                                   product_ref=ref, offer_code=offer.code, at=now, payload={})
            assert (choice.notice is not None) == (offer.code in covered), offer.code


def test_without_the_flag_the_answer_is_the_one_before(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PERMISSION_NOTICE_CONNECTOR_ENV, raising=False)
    assert all(FIELD not in product for product in instance_products(MANIFEST))


def test_list_flows_brings_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(PERMISSION_NOTICE_CONNECTOR_ENV, "true")
    response = _client(_reader()).get("/internal/automation-expert/v1/flows", headers=AUTH)
    assert response.status_code == 200, response.text
    assert all(product[FIELD] is None for product in response.json()["data"]["products"])


def test_the_guides_do_not_tie_the_cart_to_the_form() -> None:
    create = (SKILLS / "flujos/crear-un-flujo/SKILL.md").read_text(encoding="utf-8")
    assert "a quien dejó el formulario" not in create
    assert "con el carrito o el pago rechazado, a quien dio permiso de WhatsApp (guía `hotmart`)" in create
    hotmart = (SKILLS / "plataformas/hotmart/SKILL.md").read_text(encoding="utf-8")
    section = hotmart.split("**De dónde sale el permiso de WhatsApp", 1)[1].split("**Cómo llega.**", 1)[0]
    for said in (f"`{FIELD}`", "**no hace falta formulario**", "`offers_without_permission`", "**Viene en `null`:**",
                 "**El campo no viene:**", "Tener permiso no es estar prendido"):
        assert said in section, said
    forms = (SKILLS / "plataformas/ghl-formularios/SKILL.md").read_text(encoding="utf-8")
    assert "también vale el aviso de la página de pago" in forms
