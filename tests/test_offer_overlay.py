"""La capa de ofertas sumadas en el bridge (instance-offer-additions-v1, G1-06 E3).

La prueba central es de equivalencia con el caso real de la semana del 03/12: el
manifiesto de ATT1 CON la oferta de prueba ``si2c5i2i`` declarada (rama
``feat/claude-att1-oferta-de-prueba`` de setter-instancia-att1, commit 523da17) y
sin capa, contra el manifiesto SIN ella (main 85a2d1f, el padre) y la capa con
``si2c5i2i``. Tienen que dar el mismo ``accepted_offer_codes``, la misma fila
esperada contra la base y las mismas decisiones para cada evento real capturado
(parser, ``for_hotmart``, huerfanas y destinatario del despacho).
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

from bridge import agent_campaigns, hotmart, hotmart_unknown_offers, offer_overlay
from bridge.campaign_entry import agent_campaign_entries
from bridge.commercial_ally import CommercialAllyConfig, OfferLanding, OfferOverlay
from bridge.instance_manifest import InstanceManifest
from bridge.product_routes import ProductRoutes
from bridge.segment_labels import SegmentLabel
from bridge.supabase import FollowupExecutionContext, SupabaseClient, SupabaseError
from bridge.worker import _is_authorized_followup_recipient, _recipient_offer_not_declared

FIXTURES = Path(__file__).parent / "fixtures"
CON = FIXTURES / "instances" / "att1-523da17-20261210" / "instancia.toml"
SIN = FIXTURES / "instances" / "att1-85a2d1f-20261203" / "instancia.toml"
CAPTURE = FIXTURES / "flow_engine" / "att1_recovery_capture_v3_20261021.json"
BLACK = FIXTURES / "hotmart_checkout_offer_black_att1_20261110.json"
CART = FIXTURES / "hotmart_cart_abandonment_without_phone_att1_20261110.json"
PURCHASE = FIXTURES / "hotmart_purchase_approved_att1_bienvenida_20261026.json"
PRUEBA = "si2c5i2i"


def _manifests() -> tuple[InstanceManifest, InstanceManifest]:
    return InstanceManifest.from_toml_file(CON), InstanceManifest.from_toml_file(SIN)


def _row(config: CommercialAllyConfig) -> dict[str, Any]:
    """La fila de ``commercial_ally_runtime_bindings`` como la devuelve ``to_jsonb``."""

    return {
        "tenant_ref": config.tenant_ref, "funnel_ref": config.funnel_ref,
        "binding_version": config.binding_version, "ally_ref": config.ally_ref,
        "lead_ally_name": config.lead_ally_name, "lead_site": config.lead_site,
        "lead_landing_id": config.lead_landing_id, "lead_page_host": config.lead_page_host,
        "lead_page_path": config.lead_page_path, "product_hotlink": config.product_hotlink,
        "product_name": config.product_name, "product_price": "47.00", "currency": config.currency,
        "offer_code": config.offer_code, "consent_copy_version": config.consent_copy_version,
        "hotmart_product_id": config.hotmart_product_id, "chatwoot_account_id": config.chatwoot_account_id,
        "chatwoot_inbox_id": config.chatwoot_inbox_id, "inbound_scope_key": config.inbound_scope_key,
        "inbound_scope_version": config.inbound_scope_version,
        "additional_offer_codes": list(config.additional_offer_codes),
        "additional_offer_landings": [
            {"offer_code": item.offer_code, "site": item.site, "landing_id": item.landing_id,
             "page_host": item.page_host, "page_path": item.page_path}
            for item in config.additional_offer_landings
        ],
        "status": "active", "created_at": "2026-09-30T00:00:00+00:00", "updated_at": "2026-12-03T00:00:00+00:00",
    }


def _sumada(landing: OfferLanding) -> dict[str, Any]:
    return {"addition_id": "7d1f9f4e-8d7e-4a43-9a51-2f3c4c1b0a11", "codigo": landing.offer_code,
            "site": landing.site, "landing_id": landing.landing_id, "page_host": landing.page_host,
            "page_path": landing.page_path, "approved_at": "2026-12-11T15:00:00+00:00"}


def _client(payload: object, seen: list[tuple[str, dict]] | None = None, status: int = 200) -> SupabaseClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append((request.url.path, json.loads(request.content)))
        return httpx.Response(status, json=payload)

    return SupabaseClient(base_url="https://att1-rest.internal", service_role_key="test-secret",
                          transport=httpx.MockTransport(handler))


def _prueba(config: CommercialAllyConfig) -> OfferLanding:
    return next(item for item in config.additional_offer_landings if item.offer_code == PRUEBA)


def _pair() -> tuple[CommercialAllyConfig, CommercialAllyConfig, OfferOverlay]:
    """A = el manifiesto con si2c5i2i, sin capa. B = sin si2c5i2i, con la capa leida por la v2."""

    con, sin = _manifests()
    declared = con.to_commercial_ally_config()
    overlay = OfferOverlay()
    layered = replace(sin.to_commercial_ally_config(), overlay=overlay)
    seen: list[tuple[str, dict]] = []
    client = _client({"binding": _row(declared), "sumadas": [_sumada(_prueba(declared))]}, seen)
    resolved, added = asyncio.run(client.resolve_commercial_ally_runtime_binding_v2(layered))
    assert seen == [("/rest/v1/rpc/resolve_commercial_ally_runtime_binding_v2",
                     {"p_tenant_ref": "lancemos", "p_funnel_ref": "att1", "p_binding_version": 1})]
    assert resolved == declared
    overlay.replace(layered.funnel_ref, added)
    return declared, layered, overlay


# --------------------------------------------------------------- equivalencia


def test_the_fixtures_differ_only_in_the_test_offer() -> None:
    con, sin = _manifests()
    a, b = con.to_commercial_ally_config(), sin.to_commercial_ally_config()
    assert a.accepted_offer_codes == (*b.accepted_offer_codes, PRUEBA)
    assert replace(a, additional_offer_codes=b.additional_offer_codes,
                   additional_offer_landings=b.additional_offer_landings) == b


def test_same_accepted_offers_and_same_expected_row() -> None:
    declared, layered, overlay = _pair()
    assert layered.accepted_offer_codes == declared.accepted_offer_codes
    assert overlay.codes("att1") == (PRUEBA,)
    expected, added = offer_overlay.expected_with_additions(layered, [_prueba(declared)])
    assert expected == declared == CommercialAllyConfig.from_binding_row(_row(declared))
    assert added == (_prueba(declared),)
    # La v1 de siempre acepta esa misma fila contra el manifiesto con la oferta declarada.
    assert asyncio.run(_client([_row(declared)]).resolve_commercial_ally_runtime_binding(declared)) == declared


def test_the_layer_does_not_touch_the_form_landings() -> None:
    declared, layered, _ = _pair()
    assert layered.offer_landings == replace(layered, overlay=None).offer_landings
    assert layered.offer_landing("metodoraizana", "prueba-lanzamiento") is None
    assert declared.offer_landing("metodoraizana", "prueba-lanzamiento") is not None


def _codes() -> list[str]:
    capture = json.loads(CAPTURE.read_text(encoding="utf-8"))
    black = json.loads(BLACK.read_text(encoding="utf-8"))
    codes = [event.get("offer_code") for event in capture["eventos"]]
    codes += [black["oferta_de_la_campana"], black["oferta_por_defecto"], PRUEBA, "zzzz9999", None]
    return codes


def _with_offer(path: Path, code: str | None, *keys: str) -> dict[str, Any]:
    payload = copy.deepcopy(json.loads(path.read_text(encoding="utf-8"))["payload"])
    node = payload["data"]
    for key in keys[:-1]:
        node = node[key]
    if code is None:
        node.pop(keys[-1], None)
    else:
        node[keys[-1]] = code
    return payload


def _route(routes: ProductRoutes, payload: object) -> object:
    found = routes.for_hotmart(payload)
    return ("route", found.key, found.principal) if hasattr(found, "principal") else found


def _decisions(config: CommercialAllyConfig, manifest: InstanceManifest, code: str | None) -> tuple:
    cart = _with_offer(CART, code, "offer", "code")
    purchase = _with_offer(PURCHASE, code, "purchase", "offer", "code")
    routes = ProductRoutes.build(config, manifest)
    context = FollowupExecutionContext(
        action_id="a", action_type="send_template", step_key="s", recovery_case_id="c", contact_id="k",
        source_event_id="e", buyer_name=None, buyer_email=None, buyer_phone="+5215500000001",
        product_name=config.product_name, offer_code=code, current_goal=None, lead_stage="new")
    recipient = {"execution_context": context, "commercial_ally_config": config,
                 "portable_recipient_enabled": True, "product_routes": routes}
    return (
        hotmart.parse_hotmart_payload(cart, config=config),
        hotmart.parse_hotmart_purchase_payload(purchase, config=config),
        _route(routes, cart),
        _route(routes, purchase),
        hotmart_unknown_offers.from_parser_rejection(
            cart, config=config, event_id="evt-1", event_type=hotmart.EVENT_CART_ABANDONMENT),
        hotmart_unknown_offers.from_parser_rejection(
            purchase, config=config, event_id="evt-2", event_type=hotmart.EVENT_PURCHASE_APPROVED),
        _is_authorized_followup_recipient(allowed_jid=None, **recipient),
        _recipient_offer_not_declared(**recipient),
    )


def test_same_decisions_for_every_captured_event() -> None:
    declared, layered, _ = _pair()
    con, sin = _manifests()
    bare = sin.to_commercial_ally_config()
    codes = _codes()
    assert len(codes) > 300
    for code in codes:
        assert _decisions(layered, sin, code) == _decisions(declared, con, code), code
    # Que la prueba muerde: sin la capa, la oferta de prueba se descarta y no recibe la bienvenida.
    with_layer, without = _decisions(layered, sin, PRUEBA), _decisions(bare, sin, PRUEBA)
    assert with_layer[0] is not None and without[0] is None
    assert with_layer[6] is True and without[6] is False
    assert without[7] is True and with_layer[7] is False


# --------------------------------------------------- absorbida y sin el flag


def test_an_absorbed_addition_changes_nothing() -> None:
    con, _ = _manifests()
    declared = con.to_commercial_ally_config()
    overlay = OfferOverlay()
    layered = replace(declared, overlay=overlay)
    client = _client({"binding": _row(declared), "sumadas": [_sumada(_prueba(declared))]})
    resolved, added = asyncio.run(client.resolve_commercial_ally_runtime_binding_v2(layered))
    assert resolved == declared and added == ()
    overlay.replace("att1", added)
    assert layered.accepted_offer_codes == declared.accepted_offer_codes


def test_an_absorbed_addition_in_another_place_is_a_drift() -> None:
    con, _ = _manifests()
    declared = con.to_commercial_ally_config()
    codes, landings = list(declared.additional_offer_codes), list(declared.additional_offer_landings)
    moved = replace(declared, additional_offer_codes=(codes[-1], *codes[:-1]),
                    additional_offer_landings=(landings[-1], *landings[:-1]), overlay=OfferOverlay())
    client = _client({"binding": _row(declared), "sumadas": [_sumada(_prueba(declared))]})
    with pytest.raises(SupabaseError, match="config_drift"):
        asyncio.run(client.resolve_commercial_ally_runtime_binding_v2(moved))


def test_without_the_flag_a_published_addition_is_a_drift_as_today() -> None:
    con, sin = _manifests()
    seen: list[tuple[str, dict]] = []
    client = _client([_row(con.to_commercial_ally_config())], seen)
    with pytest.raises(SupabaseError, match="commercial_ally_runtime_binding_resolve_config_drift"):
        asyncio.run(client.resolve_commercial_ally_runtime_binding(sin.to_commercial_ally_config()))
    assert [path for path, _ in seen] == ["/rest/v1/rpc/resolve_commercial_ally_runtime_binding"]


@pytest.mark.parametrize("payload, status, error", [
    ({"binding": None, "sumadas": []}, 200, "not_active"),
    ({"message": "boom"}, 404, "not_active"),
    ([], 200, "invalid_shape"),
    ({"binding": {"status": "inactive"}, "sumadas": []}, 200, "invalid_row"),
    ({"binding": "x", "sumadas": []}, 200, "invalid_row"),
])
def test_v2_fails_closed_like_v1(payload: object, status: int, error: str) -> None:
    _, sin = _manifests()
    client = _client(payload, status=status)
    with pytest.raises(SupabaseError, match=error):
        asyncio.run(client.resolve_commercial_ally_runtime_binding_v2(sin.to_commercial_ally_config()))


def test_v2_rejects_bad_additions() -> None:
    con, sin = _manifests()
    declared = con.to_commercial_ally_config()
    bad = dict(_sumada(_prueba(declared)), page_path="no-slash")
    for sumadas in ([bad], [_sumada(_prueba(declared))] * 2, "x", [{"codigo": PRUEBA}]):
        client = _client({"binding": _row(declared), "sumadas": sumadas})
        with pytest.raises(SupabaseError, match="invalid_row"):
            asyncio.run(client.resolve_commercial_ally_runtime_binding_v2(sin.to_commercial_ally_config()))


# ------------------------------------------------------------- la config


def test_the_overlay_is_not_part_of_the_binding() -> None:
    _, sin = _manifests()
    plain = sin.to_commercial_ally_config()
    overlay = OfferOverlay()
    overlay.replace("att1", (OfferLanding(PRUEBA, "metodoraizana", "prueba-lanzamiento", "www.metodoraizana.com",
                                          "/att1/prueba/lanzamiento"),))
    layered = replace(plain, overlay=overlay)
    assert layered == plain and hash(layered) == hash(plain) and repr(layered) == repr(plain)
    assert plain.accepted_offer_codes == layered.accepted_offer_codes[:-1]
    # Otra funnel no suma nada.
    assert replace(plain, funnel_ref="otro", overlay=overlay).accepted_offer_codes == replace(
        plain, funnel_ref="otro").accepted_offer_codes
    with pytest.raises(ValueError, match="overlay"):
        replace(plain, overlay=object())  # type: ignore[arg-type]


def test_the_overlay_validates_and_empties() -> None:
    overlay = OfferOverlay()
    landing = OfferLanding(PRUEBA, "metodoraizana", "prueba-lanzamiento", "www.metodoraizana.com", "/p")
    with pytest.raises(ValueError):
        overlay.replace("att1", (landing, landing))
    with pytest.raises(ValueError):
        overlay.replace("ATT 1", (landing,))
    overlay.replace("att1", (landing,))
    assert overlay.codes("att1") == (PRUEBA,) and overlay.landings("att1") == (landing,)
    overlay.replace("att1", ())
    assert overlay.codes("att1") == () and overlay.codes("nadie") == ()


# ------------------------------------------------------------- campanas


def test_campaigns_see_the_added_offer_only_with_the_layer() -> None:
    declared, layered, overlay = _pair()
    con, sin = _manifests()
    assert agent_campaigns.effective_offers(sin, None) == agent_campaigns.declared_offers(sin)
    assert agent_campaigns.effective_offer_codes_of_product(sin, None, None) == sin.offer_codes_of_product(None)
    assert agent_campaigns.effective_offer_codes_of_product(sin, overlay, None) == con.offer_codes_of_product(None)
    shape = [(offer.code, offer.landing_id) for offer in agent_campaigns.effective_offers(sin, overlay)]
    assert shape == [(offer.code, offer.landing_id) for offer in agent_campaigns.declared_offers(con)]
    assert agent_campaigns.default_offer_codes(sin) == agent_campaigns.default_offer_codes(con)
    label = SegmentLabel(key="prueba", label="campana-prueba", macro_id=7)
    served = [(label, PRUEBA)]
    assert agent_campaign_entries(served, agent_campaigns.effective_offers(sin, overlay)) == agent_campaign_entries(
        served, agent_campaigns.declared_offers(con))
    assert agent_campaign_entries(served, agent_campaigns.effective_offers(sin, None)) == ()


# ------------------------------------------------------------- el refresco


def test_the_refresher_keeps_the_layer_when_the_read_fails() -> None:
    declared, layered, overlay = _pair()
    calls: list[str] = []
    answers: list[object] = [(declared, (_prueba(declared),)), RuntimeError("down"), (declared, ())]

    async def resolve(config: CommercialAllyConfig) -> tuple[CommercialAllyConfig, tuple[OfferLanding, ...]]:
        calls.append(config.funnel_ref)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer  # type: ignore[return-value]

    refresher = offer_overlay.OfferOverlayRefresher(overlay=overlay, configs=lambda: (layered,), resolve=resolve)

    async def run() -> None:
        assert await refresher.refresh() is True and refresher.count() == 1
        assert await refresher.refresh() is False and refresher.failures == 1
        assert overlay.codes("att1") == (PRUEBA,)
        assert await refresher.refresh() is True and refresher.count() == 0
        with pytest.raises(IndexError):
            await refresher.check()

    asyncio.run(run())
    assert calls == ["att1"] * 4
