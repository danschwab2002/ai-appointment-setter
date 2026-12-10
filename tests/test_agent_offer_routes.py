"""Las rutas del AE para sumar una oferta y su flag (instance-offer-additions-v1, E-684, G1-06 E2).

El cliente real de la base (``OfferAdditionStore`` sobre PostgREST emulado) y el lector real de Hotmart sobre la
captura de ATT1 del 10/12. Lo que la base hace de verdad lo prueba PGlite
(``validate_instance_offer_additions.mjs``).
"""

from __future__ import annotations

import copy
import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from test_agent_product_routes import AE_KEY, ASKER, CHANGE
from test_flow_approval_page import ORIGIN, FakeChatwoot, _NoSupabase, _settings
from test_hotmart_offers_read import NOW, OFFERS, FakeHotmart, _att1

from bridge import agent_offer_api
from bridge import app as app_module
from bridge.app import Settings, create_app
from bridge.flow_change_api import EntryRefused
from bridge.hotmart_catalog import CATALOG_READ_ENV

PREFIX = "/internal/automation-expert/v1/offer-additions"
TOKEN = CHANGE["automation_expert_change_token"]
PAGE = "https://www.metodoraizana.com/att1/navidad/ads-a"


class Db:
    """Las cuatro funciones del agente de 20261210100000, con lo que les importa a las rutas."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.rows: dict[str, dict[str, Any]] = {}

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {AE_KEY}"
        name = request.url.path.rsplit("/", 1)[1]
        self.calls.append(name)
        body = json.loads(request.content)
        assert body["p_instance"] == {"tenant_ref": "lancemos", "ally_ref": "att1"}
        return getattr(self, "_" + name)(body)

    def _save_instance_offer_addition_draft_v1(self, body: dict) -> httpx.Response:
        offer = body["p_offer"]
        assert set(offer["hotmart"]) == {"producto_id", "nombre", "precio", "moneda", "modo_de_pago", "leido_en",
                                         "huella"}
        addition_id = body["p_addition_id"] or str(uuid.uuid4())
        row = self.rows.setdefault(addition_id, {"addition_id": addition_id, "revision": 0})
        if body["p_addition_id"] is not None and row["revision"] != body["p_expected_revision"]:
            return httpx.Response(200, json={"ok": False, "reason_code": "instance_offer_revision_mismatch"})
        row.update(offer, status="borrador", revision=row["revision"] + 1,
                   url=f"https://{offer['page_host']}{offer['page_path']}", warnings=body["p_warnings"])
        return httpx.Response(200, json={"ok": True, "addition_id": addition_id, "revision": row["revision"],
                                         "status": "borrador"})

    def _record_instance_offer_addition_validation_v1(self, body: dict) -> httpx.Response:
        row = self.rows[body["p_addition_id"]]
        assert body["p_validator"]["contract"] == "instance-offer-additions-v1"
        if body["p_reading_sha"] != row["hotmart"]["huella"]:
            return httpx.Response(200, json={"ok": False, "reason_code": "instance_offer_reading_changed"})
        row["validation"] = body["p_result"]
        if body["p_result"]["blocks"]:
            return httpx.Response(200, json={"ok": True, "status": "borrador"})
        row["status"] = "validada"
        return httpx.Response(200, json={"ok": True, "status": "validada", "fingerprint": "f" * 64,
                                         "expires_at": "2026-12-11T04:00:00Z"})

    def _get_instance_offer_addition_v1(self, body: dict) -> httpx.Response:
        row = self.rows.get(body["p_addition_id"])
        if row is None:
            return httpx.Response(400, json={"code": "P0002", "message": "instance_offer_not_found"})
        return httpx.Response(200, json=copy.deepcopy(row))

    def _list_instance_offer_additions_v1(self, body: dict) -> httpx.Response:
        live = [row for row in self.rows.values() if row["status"] in ("borrador", "validada", "publicada")]
        taken = [{key: row[key] for key in ("addition_id", "status", "producto", "funnel_ref", "codigo", "site",
                                            "landing_id", "page_host", "page_path")} for row in live]
        return httpx.Response(200, json={"additions": [copy.deepcopy(row) for row in live][: body["p_limit"]],
                                         "taken": taken, "open": len(live), "open_limit": 5,
                                         "database_at": "2026-12-10T04:00:00Z"})


@pytest.fixture(autouse=True)
def _image_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SETTER_VERSION", "v1.49.0")
    monkeypatch.setenv("GIT_SHA", "c679a97")


def _store(db: Db) -> agent_offer_api.OfferAdditionStore:
    return agent_offer_api.OfferAdditionStore(base_url="https://att1-rest.internal", db_key=AE_KEY,
                                              transport=httpx.MockTransport(db.handler))


def _app(tmp_path: Path, hotmart: FakeHotmart | None = None) -> tuple[TestClient, Db, FakeHotmart]:
    db, hotmart = Db(), hotmart or FakeHotmart()
    app = FastAPI()

    @app.exception_handler(EntryRefused)
    async def entry_refused(_: Any, error: EntryRefused) -> JSONResponse:  # el de flow_change_api, en create_app
        return JSONResponse(status_code=422, content={"detail": error.code, "reason": error.reason})

    agent_offer_api.register_agent_offer_routes(app, token=TOKEN, store=_store(db), manifest=_att1(tmp_path),
                                                reader=hotmart.reader(), approval_origin=ORIGIN,
                                                git_sha="c679a97", now=lambda: NOW)
    return TestClient(app, base_url=ORIGIN), db, hotmart


def _ae(client: TestClient, method: str, path: str = "", body: dict | None = None, *,
        token: str = TOKEN) -> httpx.Response:
    return client.request(method, f"{PREFIX}{path}", json=body, headers={"Authorization": f"Bearer {token}"})


def _propose(client: TestClient, code: str = "si2c5i2i", **extra: Any) -> httpx.Response:
    offer = {"codigo_oferta": code, "url": PAGE, "origen": "pauta", **extra}
    return _ae(client, "POST", "", {"offer": offer, "purpose": "La oferta de Navidad", "requested_by": ASKER})


# ------------------------------------------------------------------ el arranque


@pytest.mark.parametrize(("overrides", "env", "message"), [
    ({}, {}, f"requires {CATALOG_READ_ENV}"),
    ({"automation_expert_change_enabled": False}, {CATALOG_READ_ENV: "true"},
     "requires AUTOMATION_EXPERT_CHANGE_ENABLED"),
    ({"flow_approval_enabled": False}, {CATALOG_READ_ENV: "true"}, "requires FLOW_APPROVAL_ENABLED"),
    ({"instance_manifest": None}, {CATALOG_READ_ENV: "true"}, "requires an instance manifest"),
])
def test_the_flag_needs_hotmart_the_change_routes_the_page_and_a_manifest(overrides: dict, env: dict,
                                                                          message: str) -> None:
    settings = SimpleNamespace(**{"agent_offer_additions_enabled": True, "automation_expert_change_enabled": True,
                                  "flow_approval_enabled": True, "instance_manifest": object(), **overrides})
    with pytest.raises(ValueError, match=message):
        agent_offer_api.check_settings(settings, env)


def test_off_by_default_and_portable() -> None:
    assert Settings.__dataclass_fields__["agent_offer_additions_enabled"].default is False
    assert "agent_offer_additions_enabled" in app_module.PORTABLE_RUNTIME_BOOLEAN_CAPABILITIES
    agent_offer_api.check_settings(SimpleNamespace(agent_offer_additions_enabled=False), {})
    agent_offer_api.check_settings(SimpleNamespace(), {})


def test_the_flag_is_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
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
    monkeypatch.delenv(agent_offer_api.AGENT_OFFER_ADDITIONS_ENV, raising=False)
    assert Settings.from_env().agent_offer_additions_enabled is False
    monkeypatch.setenv(agent_offer_api.AGENT_OFFER_ADDITIONS_ENV, "true")
    assert Settings.from_env().agent_offer_additions_enabled is True


def test_with_the_flag_off_the_routes_do_not_exist_and_nobody_is_called() -> None:
    db, hotmart = Db(), FakeHotmart()
    settings = _settings(flow_approval_enabled=False, **CHANGE)
    app = create_app(settings, supabase_client=_NoSupabase(),  # type: ignore[arg-type]
                     chatwoot_client=FakeChatwoot(), agent_offer_store=_store(db),  # type: ignore[arg-type]
                     agent_offer_reader=hotmart.reader())
    client = TestClient(app, base_url=ORIGIN)
    for method, path, body in (("POST", "", {"offer": {}}), ("GET", "", None), ("GET", f"/{uuid.uuid4()}", None),
                               ("POST", f"/{uuid.uuid4()}/validate", {"revision": 1, "requested_by": ASKER})):
        assert _ae(client, method, path, body).status_code in (404, 405)
    assert db.calls == [] and hotmart.calls == []
    assert not [route for route in client.app.routes if "/offer-additions" in getattr(route, "path", "")]


# ------------------------------------------------------------------ prendido


def test_the_routes_need_the_key(tmp_path: Path) -> None:
    client, db, hotmart = _app(tmp_path)
    assert _ae(client, "GET", "", token="z" * 48).status_code == 401
    assert _propose(client).status_code == 201
    db.calls.clear()
    hotmart.calls.clear()
    assert client.post(PREFIX, json={"offer": {}}, headers={"Authorization": "Bearer " + "z" * 48}).status_code == 401
    assert db.calls == [] and hotmart.calls == []


def test_propose_validate_and_the_link_to_the_page(tmp_path: Path) -> None:
    client, db, _ = _app(tmp_path)
    saved = _propose(client)
    assert saved.status_code == 201, saved.text
    data = saved.json()["data"]
    assert saved.json()["contract"] == "instance-offer-additions-v1"
    assert data["status"] == "borrador" and data["revision"] == 1
    assert data["preview"]["hotmart"]["precio"] == "47" and data["preview"]["hotmart"]["moneda"] == "USD"
    row = db.rows[data["addition_id"]]
    assert row["site"] == "metodoraizana" and row["landing_id"] == "att1-navidad-ads-a"

    validated = _ae(client, "POST", f"/{data['addition_id']}/validate", {"revision": 1, "requested_by": ASKER})
    assert validated.status_code == 200, validated.text
    out = validated.json()["data"]
    assert out["status"] == "validada" and out["blocks"] == []
    assert out["approval_url"] == f"{ORIGIN}/flow-approval/o/{data['addition_id']}"

    listed = _ae(client, "GET", "?estado=todas").json()["data"]
    assert [item["addition_id"] for item in listed["additions"]] == [data["addition_id"]]
    assert _ae(client, "GET", f"/{data['addition_id']}").json()["data"]["status"] == "validada"


@pytest.mark.parametrize(("code", "block"), [
    ("q9ll2c9p", "moneda_distinta_del_producto"),
    ("83utgyow", "oferta_no_sumable"),
    ("bmaztyhg", "oferta_ya_declarada"),
])
def test_a_blocked_offer_is_not_saved(tmp_path: Path, code: str, block: str) -> None:
    client, db, _ = _app(tmp_path)
    response = _propose(client, code)
    assert response.status_code == 422 and response.json()["detail"] == "offer_addition_blocked"
    assert block in {item["code"] for item in response.json()["data"]["blocks"]}
    assert "save_instance_offer_addition_draft_v1" not in db.calls


def test_the_model_cannot_bring_the_price(tmp_path: Path) -> None:
    client, db, hotmart = _app(tmp_path)
    response = _propose(client, precio="1")
    assert response.status_code == 422 and response.json()["detail"] == "offer_invalid"
    assert db.calls == [] and hotmart.calls == []


def test_a_second_live_addition_on_the_same_page_is_blocked(tmp_path: Path) -> None:
    client, _, _ = _app(tmp_path)
    assert _propose(client).status_code == 201
    again = _propose(client, "70wzadh0")
    assert again.status_code == 422
    assert "pagina_ya_usada" in {item["code"] for item in again.json()["data"]["blocks"]}


def test_validate_blocks_when_hotmart_changed_the_offer(tmp_path: Path) -> None:
    changed = copy.deepcopy(OFFERS)
    next(item for item in changed["items"] if item["code"] == "si2c5i2i")["price"]["value"] = 49
    hotmart = FakeHotmart()
    client, db, _ = _app(tmp_path, hotmart)
    addition_id = _propose(client).json()["data"]["addition_id"]
    hotmart.offers = httpx.Response(200, json=changed)
    out = _ae(client, "POST", f"/{addition_id}/validate", {"revision": 1, "requested_by": ASKER}).json()["data"]
    assert out["status"] == "borrador" and "approval_url" not in out
    assert {item["code"] for item in out["blocks"]} == {"lectura_de_hotmart_cambio"}
    assert db.rows[addition_id]["status"] == "borrador"


def test_validate_refuses_a_stale_revision_and_a_bad_id(tmp_path: Path) -> None:
    client, _, _ = _app(tmp_path)
    addition_id = _propose(client).json()["data"]["addition_id"]
    stale = _ae(client, "POST", f"/{addition_id}/validate", {"revision": 2, "requested_by": ASKER})
    assert stale.status_code == 409 and stale.json()["detail"] == "instance_offer_revision_mismatch"
    bad = _ae(client, "POST", "/no-es-un-id/validate", {"revision": 1, "requested_by": ASKER})
    assert bad.status_code == 422 and bad.json()["detail"] == "invalid_offer_addition_id"


def test_validate_without_the_image_identity_does_not_record(tmp_path: Path,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    client, db, _ = _app(tmp_path)
    addition_id = _propose(client).json()["data"]["addition_id"]
    monkeypatch.delenv("GIT_SHA")
    response = _ae(client, "POST", f"/{addition_id}/validate", {"revision": 1, "requested_by": ASKER})
    assert response.status_code == 503
    assert "record_instance_offer_addition_validation_v1" not in db.calls


def test_hotmart_down_is_not_a_block(tmp_path: Path) -> None:
    client, db, _ = _app(tmp_path, FakeHotmart(offers=httpx.Response(503, json={})))
    response = _propose(client)
    assert response.status_code in (502, 503) and response.json()["detail"].startswith("hotmart_read_")
    assert "save_instance_offer_addition_draft_v1" not in db.calls
