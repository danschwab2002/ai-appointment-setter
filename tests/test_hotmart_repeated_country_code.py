"""DAN-287: Hotmart repite el codigo de pais en el telefono del comprador."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

import bridge.supabase as supabase_mod
from bridge.app import create_app
from bridge.hotmart import fix_repeated_country_code
from test_hotmart_webhook import _MockSupabaseTransport, _hotmart_settings, _post_hotmart

FIXTURE = Path(__file__).parent / "fixtures" / "hotmart_cart_repeated_country_code_20261224.json"


@pytest.mark.parametrize(
    ("raw", "fixed"),
    [
        ("112025550143", "12025550143"),
        ("+1 1 202 555 0143", "12025550143"),
        ("52525512345678", "525512345678"),
        ("525215512345678", "5215512345678"),
        ("57573001234567", "573001234567"),
        ("593593991234567", "593991234567"),
    ],
)
def test_removes_the_repeated_country_code(raw: str, fixed: str) -> None:
    payload = {"data": {"buyer": {"checkout_phone": raw}}}

    buyer = fix_repeated_country_code(payload)["data"]["buyer"]

    assert buyer == {"checkout_phone": fixed, "checkout_phone_original": raw}
    assert payload == {"data": {"buyer": {"checkout_phone": raw}}}


@pytest.mark.parametrize(
    "raw",
    [
        "12025550143",  # Estados Unidos
        "11912345678",  # 11 digitos que empiezan con 11: no sobra ninguno
        "525212345678",  # Mexico, ciudad 521: 12 digitos, valido
        "5215512345678",  # Mexico con el 1 de WhatsApp
        "5491112345678",  # Argentina movil
        "543543123456",  # Argentina, area 3543: 12 digitos, valido
        "5531999999999",  # Brasil
        "573001234567",  # Colombia
        "33071234567",  # el 0 de mas no es un codigo repetido
        "no es un telefono",
        "",
    ],
)
def test_leaves_a_valid_or_unknown_number_alone(raw: str) -> None:
    payload = {"data": {"buyer": {"phone": raw, "checkout_phone": raw}}}

    assert fix_repeated_country_code(payload) is payload


@pytest.mark.parametrize("payload", [None, [], {}, {"data": None}, {"data": {"buyer": "x"}}])
def test_ignores_payloads_without_a_buyer(payload: object) -> None:
    assert fix_repeated_country_code(payload) is payload


def test_webhook_stores_and_admits_the_corrected_phone(tmp_path, monkeypatch) -> None:
    transport = _MockSupabaseTransport(
        status_code=200,
        response_body=[{
            "outcome": "inserted",
            "webhook_event_id": "11111111-1111-4111-8111-111111111111",
        }],
    )
    original_init = supabase_mod.SupabaseClient.__init__

    def patched_init(self, **kwargs):
        original_init(self, **{**kwargs, "transport": transport})

    monkeypatch.setattr(supabase_mod.SupabaseClient, "__init__", patched_init)
    payload = json.loads(FIXTURE.read_text())["payload"]
    payload["creation_date"] = int(time.time() * 1000)
    app = create_app(
        _hotmart_settings(
            capture_dir=tmp_path,
            supabase_base_url="https://fake-supabase.supabase.co",
            supabase_service_role_key="fake-service-role-key",
        )
    )

    response = _post_hotmart(app, json.dumps(payload).encode())

    assert response.status_code == 202, response.text
    body = json.loads(transport.requests[0].content)
    assert body["p_normalized_phone"] == "12025550143"
    assert body["p_payload"]["data"]["buyer"]["phone"] == "12025550143"
    assert body["p_payload"]["data"]["buyer"]["phone_original"] == "112025550143"
