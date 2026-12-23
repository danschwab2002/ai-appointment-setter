"""DAN-268: la guia que va primero y el ID de Hotmart en ``list_flows`` (automation-expert-read-v1 1.6.0).

El 22/12 una persona del equipo pidio una bienvenida: el agente le pregunto cinco veces por el producto, que ya le
habia dado con su ID, y le hizo elegir entre un flujo y una campana.
"""

from __future__ import annotations

from pathlib import Path

from bridge.automation_expert_read import instance_products
from bridge.instance_manifest import InstanceManifest
from test_automation_expert_native_reads import _reader
from test_automation_expert_read_app import AUTH, _client, _manifest

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "profiles" / "automation-expert"
SOUL = (PROFILE / "SOUL.md").read_text(encoding="utf-8")


def _skill(name: str) -> str:
    return (PROFILE / "skills" / "flujos" / name / "SKILL.md").read_text(encoding="utf-8")


def test_list_flows_brings_the_hotmart_id_of_the_product() -> None:
    manifest = _manifest()
    expected = [{"product_ref": manifest.funnel_ref, "name": manifest.product_name,
                 "hotmart_product_id": str(manifest.hotmart_product_id), "principal": True}]
    client = _client(_reader())
    for path in ("/internal/automation-expert/v1/flows", "/internal/automation-expert/v1/flows/carrito"):
        response = client.get(path, headers=AUTH)
        assert response.status_code == 200, response.text
        assert response.json()["data"]["products"] == expected


def test_every_product_of_the_manifest_comes_with_its_own_ref() -> None:
    manifest = InstanceManifest.from_toml_file(
        ROOT / "tests/fixtures/instances/maribel-980e91c-20261203/instancia.toml")
    products = instance_products(manifest)
    others = [product.commerce for product in manifest.products if product.commerce is not None]
    assert others and len(products) == 1 + len(others)
    assert [p["principal"] for p in products] == [True] + [False] * len(others)
    assert [(p["product_ref"], p["hotmart_product_id"]) for p in products[1:]] == [
        (c.funnel_ref, str(c.hotmart_product_id)) for c in others]


def test_the_soul_sends_every_request_to_the_first_guide() -> None:
    first = SOUL.split("## Lo primero: qué se quiere lograr", 1)[1].split("\n## ", 1)[0]
    assert "`entender-el-pedido` antes de tu primera respuesta" in first
    assert "qué piezas van lo decidís vos" in first and "un solo armado" in first
    assert "no se pregunta de nuevo" in first and "`products` de `list_flows`" in first
    for name in ("crear-un-flujo", "armar-una-campana"):
        assert "**Primero va `entender-el-pedido`:**" in _skill(name), name


def test_the_first_guide_asks_the_goal_and_decides_the_pieces() -> None:
    text = _skill("entender-el-pedido")
    first_round = text.split("## 2. La primera ronda", 1)[1].split("\n## ", 1)[0]
    for asked in ("Qué tiene que pasar", "ID del producto en Hotmart", "Qué tiene que saber el agente", "Hasta cuándo"):
        assert asked in first_round, asked
    assert "lo decidís vos y no se lo preguntás" in text
    assert "una campaña con su mensaje adentro" in text and "un solo resumen y un solo sí" in text
    assert "`entrada_por_etiqueta: true`" in text


def test_the_conditions_go_in_the_summary_and_the_cap_does_not_open_the_chat() -> None:
    summary = _skill("crear-un-flujo").split("### El resumen antes de proponer", 1)[1].split("\n### ", 1)[0]
    assert "Toda condición que hace que un mensaje no salga va en el resumen" in summary
    assert "nunca como apertura" in _skill("crear-un-flujo") and "nunca como apertura" in _skill("armar-una-campana")
    assert "No abras la charla con eso" in SOUL


def test_nothing_is_saved_before_one_summary_and_a_pasted_link_is_checked_by_opening_it() -> None:
    text = _skill("entender-el-pedido")
    assert "**Sin ese resumen no se guarda nada**" in text and "si no sale en 24 horas, ya no se envía" in text
    assert "letra por letra" in text and "Abre el link desde aquí" in text


def test_the_client_label_is_only_for_the_main_product() -> None:
    text = _skill("crear-un-flujo")
    assert "Con la compra del producto principal (`principal` en `products`)" in text
    assert "Si la compra es de otro producto, no la propongas" in text
