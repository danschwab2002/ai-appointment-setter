"""Formulario propio: el contacto en una subcuenta de GHL por su API (own-forms-ghl-contact-v1).

La respuesta de GHL NO esta capturada: tests/fixtures/ghl_contacts_upsert_response_doc_20261201.json
tiene la forma de la documentacion publica de la API v2 (no capturado, forma de la doc de GHL,
2026-12-01). Es deuda: se reemplaza por la respuesta real de la subcuenta de ATT1 con la primera
llamada. El envio usa el comprador sintetico del fixture real de ATT1 (tests/fixtures/own_forms/).
"""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

import bridge.app as app_module
from bridge.instance_manifest import ManifestError, OwnFormGhlContact
from bridge.own_forms import (
    GHL_API_VERSION,
    GHL_CONTACTS_UPSERT_URL,
    ghl_contact_upsert_body,
    ghl_contact_upsert_result,
    read_ghl_contact_token,
    translate_own_form_submission,
)
from test_own_forms import BUYER, CONFIG, LANDING, NOW, ORG_B, att1_with_forms, submission
from test_own_forms_routes import ORIGIN, _request, _run, _settings, _submit

FIXTURE = json.loads(
    (
        Path(__file__).parent / "fixtures" / "ghl_contacts_upsert_response_doc_20261201.json"
    ).read_text(encoding="utf-8")
)
LOCATION_ID = "ve9EPM428h8vShlRW1KT"
TOKEN = "pit-0000aaaa-1111-2222-3333-444455556666"
FORM_WITH_GHL = {
    "clave": "att1-org-b",
    "landing_id": "alimenta-tu-tiroides",
    "origenes": [ORIGIN],
    "ghl_contacto": {"location_id": LOCATION_ID},
}
MANIFEST = att1_with_forms([FORM_WITH_GHL])


def _event() -> dict:
    return translate_own_form_submission(
        submission(), config=CONFIG, landing=LANDING, now=NOW
    ).event


# ---------------------------------------------------------------- manifest


def test_ghl_contact_is_optional_and_parsed_per_form() -> None:
    assert att1_with_forms([ORG_B]).own_forms[0].ghl_contact is None
    contact = MANIFEST.own_forms[0].ghl_contact
    assert contact == OwnFormGhlContact(
        location_id=LOCATION_ID, tags=(), source="formulario propio"
    )
    declared = att1_with_forms(
        [
            {
                **FORM_WITH_GHL,
                "ghl_contacto": {
                    "location_id": LOCATION_ID,
                    "etiquetas": ["formulario-propio"],
                    "fuente": "landing B",
                },
            }
        ]
    ).own_forms[0].ghl_contact
    assert declared is not None
    assert declared.tags == ("formulario-propio",) and declared.source == "landing B"


@pytest.mark.parametrize(
    ("ghl_contacto", "message"),
    [
        ("ve9EPM428h8vShlRW1KT", "debe ser una tabla"),
        ({}, "faltan location_id"),
        ({"location_id": "no es un id"}, "location_id"),
        ({"location_id": LOCATION_ID, "token": "x"}, "claves no soportadas"),
        ({"location_id": LOCATION_ID, "etiquetas": "a"}, "etiquetas"),
        ({"location_id": LOCATION_ID, "etiquetas": ["a", "a"]}, "repetidos"),
        ({"location_id": LOCATION_ID, "fuente": ""}, "fuente"),
    ],
)
def test_ghl_contact_rejects_bad_declarations(ghl_contacto: object, message: str) -> None:
    with pytest.raises(ManifestError, match=message):
        att1_with_forms([{**FORM_WITH_GHL, "ghl_contacto": ghl_contacto}])


# ---------------------------------------------------------------- la llamada


def test_body_is_location_contact_and_source_without_tags_by_default() -> None:
    body = ghl_contact_upsert_body(_event(), contact=MANIFEST.own_forms[0].ghl_contact)
    assert body == {
        "locationId": LOCATION_ID,
        "name": BUYER["name"],
        "phone": BUYER["phone"],
        "email": BUYER["email"],
        "source": "formulario propio",
    }
    # Sin etiquetas no va el campo: en la API, ``tags`` reemplaza las del contacto que ya existe.
    assert "tags" not in body


def test_body_carries_tags_only_when_declared() -> None:
    contact = OwnFormGhlContact(location_id=LOCATION_ID, tags=("formulario-propio",))
    assert ghl_contact_upsert_body(_event(), contact=contact)["tags"] == ["formulario-propio"]


def test_result_from_the_documented_response() -> None:
    result = ghl_contact_upsert_result(FIXTURE["status"], FIXTURE["body"])
    assert result.outcome == "sent" and result.status == 200
    assert result.contact_id == "seD4PfOuKoVMLkEZqohJ" and result.new is True
    # La v3 de la doc contesta 201 con el mismo cuerpo.
    assert ghl_contact_upsert_result(201, FIXTURE["body"]).outcome == "sent"


@pytest.mark.parametrize("status", [400, 401, 422, 429, 500, 502])
def test_non_2xx_is_rejected_without_reading_the_body(status: int) -> None:
    result = ghl_contact_upsert_result(status, FIXTURE["body"])
    assert result.outcome == "rejected" and result.status == status
    assert result.contact_id is None and result.new is None


def test_odd_contact_id_is_not_logged() -> None:
    body = {"new": "si", "contact": {"id": "a b\nc=d"}}
    result = ghl_contact_upsert_result(200, body)
    assert result.contact_id is None and result.new is None


def test_token_is_read_from_the_file(tmp_path: Path) -> None:
    path = tmp_path / "ghl.token"
    assert read_ghl_contact_token(None) is None
    assert read_ghl_contact_token(path) is None
    path.write_text("\n", encoding="utf-8")
    assert read_ghl_contact_token(path) is None
    path.write_text(f"{TOKEN}\n", encoding="utf-8")
    assert read_ghl_contact_token(path) == TOKEN


# ---------------------------------------------------------------- en el envio


def _token_file(tmp_path: Path) -> Path:
    path = tmp_path / "ghl-contactos.token"
    path.write_text(TOKEN + "\n", encoding="utf-8")
    return path


def _ghl_settings(tmp_path: Path, **overrides: object):
    values: dict[str, object] = {
        "instance_manifest": MANIFEST,
        "commercial_ally_config": MANIFEST.to_commercial_ally_config(),
        "own_forms_ghl_contact_upsert_enabled": True,
        "own_forms_ghl_contact_token_file": _token_file(tmp_path),
    }
    values.update(overrides)
    return _settings(**values)


def _capture_posts(monkeypatch: pytest.MonkeyPatch, reply: object) -> list[dict]:
    sent: list[dict] = []

    async def fake_post(self, url, json=None, headers=None, **kwargs):  # noqa: A002
        sent.append({"url": url, "json": json, "headers": headers, "timeout": self.timeout})
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    return sent


def _ghl_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith("own_form_ghl_contact ")
    ]


def _assert_no_personal_data(lines: list[str]) -> None:
    text = "\n".join(lines)
    for value in (TOKEN, BUYER["email"], BUYER["phone"], BUYER["phone_national"], BUYER["name"]):
        assert value not in text


def test_admitted_submission_upserts_the_contact_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    sent = _capture_posts(monkeypatch, httpx.Response(200, json=FIXTURE["body"]))
    with caplog.at_level(logging.WARNING):
        response, fake = _submit(settings=_ghl_settings(tmp_path))
    assert response.status_code == 200, response.text
    assert response.json()["checkout_url"].startswith("https://pay.hotmart.com/")
    assert len(fake.calls) == 1
    assert len(sent) == 1
    call = sent[0]
    assert call["url"] == GHL_CONTACTS_UPSERT_URL == "https://services.leadconnectorhq.com/contacts/upsert"
    assert call["headers"] == {
        "Authorization": f"Bearer {TOKEN}",
        "Version": GHL_API_VERSION,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    assert GHL_API_VERSION == "2021-07-28"
    assert call["json"]["locationId"] == LOCATION_ID
    assert call["json"]["email"] == BUYER["email"] and call["json"]["phone"] == BUYER["phone"]
    assert call["timeout"].read == 5.0
    lines = _ghl_lines(caplog)
    assert len(lines) == 1
    assert lines[0].startswith("own_form_ghl_contact outcome=sent form=att1-org-b status=200 latency_ms=")
    assert lines[0].endswith("contact_id=seD4PfOuKoVMLkEZqohJ new=true")
    _assert_no_personal_data(lines)


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (httpx.Response(401, json={"message": "Invalid JWT"}), "outcome=rejected form=att1-org-b status=401"),
        (httpx.Response(500, text="oops"), "outcome=rejected form=att1-org-b status=500"),
        (httpx.ReadTimeout("slow"), "outcome=failed form=att1-org-b error=ReadTimeout"),
        (httpx.ConnectError("down"), "outcome=failed form=att1-org-b error=ConnectError"),
    ],
)
def test_ghl_failure_does_not_touch_the_submission(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    reply: object,
    expected: str,
) -> None:
    sent = _capture_posts(monkeypatch, reply)
    with caplog.at_level(logging.WARNING):
        response, fake = _submit(settings=_ghl_settings(tmp_path))
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "received"
    assert response.json()["checkout_url"].startswith("https://pay.hotmart.com/")
    assert len(fake.calls) == 1 and len(sent) == 1
    lines = _ghl_lines(caplog)
    assert len(lines) == 1 and expected in lines[0]
    _assert_no_personal_data(lines)


def test_flag_off_or_form_without_ghl_contact_calls_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = _capture_posts(monkeypatch, httpx.Response(200, json=FIXTURE["body"]))
    off, _ = _submit(
        settings=_ghl_settings(tmp_path, own_forms_ghl_contact_upsert_enabled=False)
    )
    plain = att1_with_forms([{**ORG_B, "origenes": [ORIGIN]}])
    no_form, _ = _submit(
        settings=_ghl_settings(
            tmp_path,
            instance_manifest=plain,
        )
    )
    assert off.status_code == 200 and no_form.status_code == 200
    assert sent == []


def test_without_token_file_it_skips_and_the_submission_goes_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    sent = _capture_posts(monkeypatch, httpx.Response(200, json=FIXTURE["body"]))
    settings = _ghl_settings(tmp_path)
    settings = replace(settings, own_forms_ghl_contact_token_file=tmp_path / "no-existe")
    with caplog.at_level(logging.WARNING):
        response, fake = _submit(settings=settings)
    assert response.status_code == 200 and len(fake.calls) == 1
    assert sent == []
    assert _ghl_lines(caplog) == [
        "own_form_ghl_contact outcome=skipped form=att1-org-b reason=token_unavailable"
    ]


def test_rejected_submission_does_not_reach_ghl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent = _capture_posts(monkeypatch, httpx.Response(200, json=FIXTURE["body"]))
    from test_own_forms_routes import _body

    response, fake = _submit(_body(telefono="123"), settings=_ghl_settings(tmp_path))
    assert response.status_code == 422 and fake.calls == []
    assert sent == []


# ---------------------------------------------------------------- /ready y arranque


def test_ready_says_if_it_is_on_and_configured_without_the_token(tmp_path: Path) -> None:
    on, _ = _run(_request("GET", "/ready", settings=_ghl_settings(tmp_path)))
    assert on.json().get("own_forms_ghl_contact") == "enabled:1", on.text
    assert TOKEN not in on.text
    no_token, _ = _run(
        _request(
            "GET",
            "/ready",
            settings=_ghl_settings(
                tmp_path, own_forms_ghl_contact_token_file=tmp_path / "no-existe"
            ),
        )
    )
    assert no_token.json().get("own_forms_ghl_contact") == "inerte:OWN_FORMS_GHL_CONTACT_TOKEN_FILE"
    plain = att1_with_forms([{**ORG_B, "origenes": [ORIGIN]}])
    no_form, _ = _run(
        _request("GET", "/ready", settings=_ghl_settings(tmp_path, instance_manifest=plain))
    )
    assert no_form.json().get("own_forms_ghl_contact") == "inerte:ghl_contacto"
    off, _ = _run(
        _request(
            "GET",
            "/ready",
            settings=_ghl_settings(tmp_path, own_forms_ghl_contact_upsert_enabled=False),
        )
    )
    assert "own_forms_ghl_contact" not in off.json()


def test_flag_is_off_by_default_and_portable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert "own_forms_ghl_contact_upsert_enabled" in app_module.PORTABLE_RUNTIME_BOOLEAN_CAPABILITIES
    defaults = app_module.Settings.__dataclass_fields__
    assert defaults["own_forms_ghl_contact_upsert_enabled"].default is False
    assert defaults["own_forms_ghl_contact_token_file"].default is None


def test_from_env_reads_the_flag_and_the_token_path(monkeypatch: pytest.MonkeyPatch) -> None:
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
    settings = app_module.Settings.from_env()
    assert settings.own_forms_ghl_contact_upsert_enabled is False
    assert settings.own_forms_ghl_contact_token_file is None
    monkeypatch.setenv("OWN_FORMS_GHL_CONTACT_UPSERT_ENABLED", "true")
    monkeypatch.setenv("OWN_FORMS_GHL_CONTACT_TOKEN_FILE", "/run/secrets/ghl-contactos")
    settings = app_module.Settings.from_env()
    assert settings.own_forms_ghl_contact_upsert_enabled is True
    assert settings.own_forms_ghl_contact_token_file == Path("/run/secrets/ghl-contactos")
