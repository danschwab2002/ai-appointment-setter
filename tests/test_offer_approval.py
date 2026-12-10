"""La pagina de una oferta sumada por el AE: aprobar y sumar, descartar o retirar (G1-06 E4 y E5, instance-offer-additions-v1 1.3.0).

La base es un emulador con las reglas de 20261210200000 que le importan a la pagina
(sesion, huella, vencida, ya publicada); lo que la base hace de verdad (el SQL de
add_instance_offers.py sobre el binding, el catalogo y el piloto) lo prueba
tests/sql/followup_engine/real_postgres_add_instance_offers.py contra un Postgres real.
Hotmart contesta con la captura real del 2026-12-10 (producto 5071808, tests/fixtures/
hotmart_api_product_offers_att1_20261210.json), y el manifiesto es el de ATT1 del
2026-12-03 (sin si2c5i2i).
"""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from test_agent_campaign_routes import FORM, Base, Db
from test_agent_product_routes import CHANGE
from test_agent_offer_routes import Db as OfferStoreDb
from test_agent_offer_routes import _store
from test_flow_approval_page import (
    CLIENT_ID,
    CLIENT_SECRET,
    DAN,
    DB_KEY,
    ORIGIN,
    OUTSIDER,
    FakeChatwoot,
    SlackEmulator,
    _Clock,
    _settings,
    _sign_in,
)
from test_hotmart_offers_read import OFFERS, FakeHotmart

from bridge import flow_approval, offer_approval
from bridge.app import create_app
from bridge.commercial_ally import CommercialAllyConfig, OfferLanding
from bridge.hotmart_catalog import CATALOG_READ_ENV
from bridge.instance_manifest import InstanceManifest
from bridge.instance_offer_additions import reading_fingerprint
from bridge.offer_overlay import expected_with_additions

FIXTURES = Path(__file__).parent / "fixtures"
SIN = FIXTURES / "instances" / "att1-85a2d1f-20261203" / "instancia.toml"
CON = FIXTURES / "instances" / "att1-523da17-20261210" / "instancia.toml"
ADDITION = "5b0c3d4e-3333-4b9f-8d2e-000000000001"
PAGE = f"/flow-approval/o/{ADDITION}"
FINGERPRINT = "e" * 64
CODE = "si2c5i2i"


def _huella() -> str:
    reading = asyncio.run(FakeHotmart().reader().read_product(5071808))
    assert reading is not None
    return reading_fingerprint(reading, next(item for item in reading.offers if item.code == CODE))


HUELLA = _huella()


def _view(**changes: Any) -> dict[str, Any]:
    row = {"addition_id": ADDITION, "status": "validada", "effective_status": "validada", "revision": 1,
           "producto": None, "funnel_ref": "att1", "binding_version": 1, "codigo": CODE, "site": "metodoraizana",
           "landing_id": "prueba-lanzamiento", "url": "https://www.metodoraizana.com/att1/prueba/lanzamiento",
           "origen": "otro",
           "hotmart": {"producto_id": 5071808, "nombre": "Oferta de prueba", "precio": "47", "moneda": "USD",
                       "modo_de_pago": "PAY_IN_FULL", "leido_en": "2026-12-10T02:55:00Z", "huella": HUELLA},
           "advertencias": [], "purpose": "Sumar la oferta de prueba del lanzamiento", "fingerprint": FINGERPRINT,
           "expires_at": "2026-12-11T02:55:00Z", "events": []}
    row.update(changes)
    return row


class OfferDb(Db):
    """Las funciones de la pagina de 20261210200000, con lo que la pagina mira de ellas."""

    def __init__(self) -> None:
        super().__init__()
        self.offer: dict[str, Any] = _view()
        self.offer_calls: list[tuple[str, dict]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        name = request.url.path.rsplit("/", 1)[1]
        if "instance_offer" not in name:
            return super().handler(request)
        body = json.loads(request.content)
        self.offer_calls.append((name, body))
        session = self._session(body)
        if session is None:
            return self._raise("28000", "flow_approval_session_invalid", 403)
        if body["p_addition_id"] != ADDITION:
            return self._raise("P0002", "instance_offer_not_found", 500)
        row = self.offer
        if name == "approver_get_instance_offer_v1":
            return httpx.Response(200, json=copy.deepcopy(row))
        if name == "approver_publish_instance_offer_v1":
            if row["status"] == "publicada":
                return httpx.Response(200, json={"ok": True, "replayed": True, "status": "publicada",
                                                 "reason_code": "ya_publicada"})
            if row["effective_status"] == "vencida":
                row.update(status="vencida")
                return httpx.Response(200, json={"ok": False, "reason_code": "instance_offer_expired"})
            if body["p_fingerprint"] != row["fingerprint"]:
                return self._raise("22023", "instance_offer_fingerprint_mismatch")
            row.update(status="publicada", effective_status="publicada", approved_by=session["user"])
            return httpx.Response(200, json={"ok": True, "replayed": False, "status": "publicada", "written": {}})
        if name == "approver_discard_instance_offer_v1":
            row.update(status="descartada", effective_status="descartada")
            return httpx.Response(200, json={"ok": True, "replayed": False, "status": "descartada"})
        if name == "approver_retire_instance_offer_v1":
            if row["status"] == "retirada":
                return httpx.Response(200, json={"ok": True, "replayed": True, "status": "retirada"})
            if row["status"] != "publicada":
                return httpx.Response(200, json={"ok": False, "reason_code": "instance_offer_not_published",
                                                 "status": row["status"]})
            (item,) = body["p_plan"]
            if row["codigo"] not in item["old_codes"] or row["codigo"] in item["new_codes"]:
                return httpx.Response(200, json={"ok": False, "reason_code": "instance_offer_plan_invalid"})
            row.update(status="retirada", effective_status="retirada", retired_by=session["user"])
            return httpx.Response(200, json={"ok": True, "replayed": False, "status": "retirada"})
        raise AssertionError(name)

    def bodies(self, name: str) -> list[dict]:
        return [body for called, body in self.offer_calls if called == name]


class OfferBase(Base):
    """La base del bridge: la v2 contesta el binding del manifiesto mas ``db.sumadas`` (o falla)."""

    async def resolve_commercial_ally_runtime_binding_v2(self, config: CommercialAllyConfig) -> tuple[Any, ...]:
        self.db.v2_calls += 1
        if self.db.v2_down:
            raise RuntimeError("commercial_ally_binding_unavailable")
        return expected_with_additions(config, getattr(self.db, "sumadas", ()))


def _app(db: OfferDb | None = None, *, enabled: bool = True, hotmart: FakeHotmart | None = None,
         monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
         manifest: Path | None = None) -> tuple[TestClient, OfferDb, SlackEmulator, _Clock]:
    credentials = tmp_path / "hotmart"
    credentials.write_text("HOTMART_CLIENT_ID=a\nHOTMART_CLIENT_SECRET=b\nHOTMART_BASIC=c\n", encoding="utf-8")
    monkeypatch.setenv("HOTMART_API_CREDENTIALS_FILE", str(credentials))
    monkeypatch.setenv(CATALOG_READ_ENV, "true")
    monkeypatch.setenv("INSTANCE_MANIFEST_PATH", str(manifest or SIN))
    db = db or OfferDb()
    db.v2_calls = 0  # type: ignore[attr-defined]
    db.v2_down = False  # type: ignore[attr-defined]
    slack, clock = SlackEmulator(), _Clock()
    approval = flow_approval.ApprovalStore(base_url="https://att1-rest.internal", db_key=DB_KEY,
                                           transport=httpx.MockTransport(db.handler))
    oidc = flow_approval.SlackIdTokenClient(client_id=CLIENT_ID, client_secret=CLIENT_SECRET,
                                            transport=httpx.MockTransport(slack.handler), clock=lambda: clock.now)
    overrides: dict[str, Any] = {}
    if manifest is not None:
        loaded = InstanceManifest.from_toml_file(manifest)
        overrides = {"instance_manifest": loaded, "commercial_ally_config": loaded.to_commercial_ally_config(),
                     "hermes_model_name": loaded.agent_model_name}
    settings = _settings(**CHANGE, **overrides, agent_offer_additions_enabled=enabled)
    app = create_app(settings, supabase_client=OfferBase(db),  # type: ignore[arg-type]
                     chatwoot_client=FakeChatwoot(), flow_approval_store=approval,  # type: ignore[arg-type]
                     flow_approval_oidc=oidc, agent_offer_store=_store(OfferStoreDb()),
                     agent_offer_reader=(hotmart or FakeHotmart()).reader())
    client = TestClient(app, base_url=ORIGIN)
    client.__enter__()
    return client, db, slack, clock


@pytest.fixture
def signed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    def make(db: OfferDb | None = None, *, hotmart: FakeHotmart | None = None,
             user: str = DAN, manifest: Path | None = None) -> tuple[TestClient, OfferDb]:
        client, db, slack, clock = _app(db, hotmart=hotmart, monkeypatch=monkeypatch, tmp_path=tmp_path,
                                        manifest=manifest)
        _sign_in(client, slack, clock, user=user)
        return client, db

    return make


def _field(page: str, name: str) -> str:
    match = re.search(rf'name="{name}" value="([^"]+)"', page)
    assert match is not None, name
    return match.group(1)


def _visible(page: str) -> str:
    return re.sub(r"<[^>]+>", " ", re.sub(r"<style.*?</style>", " ", page, flags=re.S))


def _post(client: TestClient, action: str, **fields: str) -> httpx.Response:
    return client.post(f"{PAGE}/{action}", content=urlencode(fields), headers=FORM, follow_redirects=False)


def _done(response: httpx.Response) -> str:
    assert response.status_code == 303, response.text
    return parse_qs(urlsplit(response.headers["location"]).query)["hecho"][0]


def _approve(client: TestClient, **fields: str) -> httpx.Response:
    page = client.get(PAGE).text
    return _post(client, "publish", **{"csrf_token": _field(page, "csrf_token"),
                                       "fingerprint": _field(page, "fingerprint"), **fields})


# ------------------------------------------------------------------ el flag y la sesion


def test_with_the_flag_off_the_page_does_not_exist(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    client, db, slack, clock = _app(enabled=False, monkeypatch=monkeypatch, tmp_path=tmp_path)
    _sign_in(client, slack, clock, user=DAN)
    assert client.get(PAGE).status_code == 404
    assert client.post(f"{PAGE}/publish", content="x=1", headers=FORM).status_code == 404
    assert db.offer_calls == []


def test_without_a_session_it_asks_to_sign_in(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    client, db, _, _ = _app(monkeypatch=monkeypatch, tmp_path=tmp_path)
    page = client.get(PAGE)
    assert "Entrar con Slack" in page.text and CODE not in page.text
    response = _post(client, "publish", csrf_token="x" * 64, fingerprint=FINGERPRINT)
    assert response.status_code != 303 and db.offer_calls == []


def test_someone_outside_the_approvers_list_does_not_see_it(signed) -> None:
    client, db = signed(user=OUTSIDER)
    assert "Entrar con Slack" in client.get(PAGE).text
    assert db.offer_calls == []


def test_without_the_csrf_it_writes_nothing(signed) -> None:
    client, db = signed()
    page = client.get(PAGE).text
    response = _post(client, "publish", csrf_token="0" * 64, fingerprint=_field(page, "fingerprint"))
    assert response.status_code == 403
    assert db.bodies("approver_publish_instance_offer_v1") == []


# ------------------------------------------------------------------ lo que muestra


def test_the_page_speaks_business(signed) -> None:
    client, _ = signed()
    text = _visible(client.get(PAGE).text)
    for piece in (CODE, "Oferta de prueba", "47 USD", "https://www.metodoraizana.com/att1/prueba/lanzamiento",
                  "Qué cambia para un lead si la aprobás", "entra a la recuperación", "recibe la bienvenida",
                  "Aprobar y sumar", "Descartar", "Leído de Hotmart el 09/12/2026 20:55"):
        assert piece in text, piece
    assert DAN not in text and FINGERPRINT not in text and ADDITION not in _visible(client.get(PAGE).text)


# ------------------------------------------------------------------ aprobar


def test_approving_rereads_hotmart_and_the_binding_and_sends_the_plan_of_the_script(signed) -> None:
    client, db = signed()
    reads_before = db.v2_calls  # type: ignore[attr-defined]
    response = _approve(client)
    assert _done(response) == "publicada"
    (call,) = db.bodies("approver_publish_instance_offer_v1")
    assert call["p_fingerprint"] == FINGERPRINT
    (config,) = client.app.state.offer_overlay_refresher._configs()  # type: ignore[attr-defined]
    expected = dataclasses.replace(config, overlay=None)
    assert call["p_plan"] == offer_approval.publish_plan(expected, _view())
    (item,) = call["p_plan"]
    assert item["old_codes"] == list(expected.additional_offer_codes) and CODE not in item["old_codes"]
    assert item["new_codes"] == [*expected.additional_offer_codes, CODE]
    assert item["new_landings"][-1] == {"offer_code": CODE, "site": "metodoraizana", "landing_id": "prueba-lanzamiento",
                                        "page_host": "www.metodoraizana.com", "page_path": "/att1/prueba/lanzamiento"}
    assert item["offers"] == [{"offer_code": CODE, "landing_id": "prueba-lanzamiento"}]
    # La lectura del binding para el plan, y la del refresco de la capa en el acto.
    assert db.v2_calls - reads_before == 2  # type: ignore[attr-defined]
    assert "Listo: la oferta quedó sumada." in client.get(response.headers["location"]).text
    assert _done(_approve_again(client)) == "ya_publicada"


def _approve_again(client: TestClient) -> httpx.Response:
    page = client.get(PAGE).text
    return _post(client, "publish", csrf_token=_field(page, "csrf_token"), fingerprint=FINGERPRINT)


def test_an_old_fingerprint_does_not_publish(signed) -> None:
    client, db = signed()
    assert _done(_approve(client, fingerprint="d" * 64)) == "instance_offer_fingerprint_mismatch"
    assert db.bodies("approver_publish_instance_offer_v1") == []


def test_an_expired_offer_does_not_publish(signed) -> None:
    db = OfferDb()
    db.offer = _view(effective_status="vencida")
    client, db = signed(db)
    page = client.get(PAGE).text
    assert "Aprobar y sumar" not in page
    response = _post(client, "publish", csrf_token=_field(page, "csrf_token"), fingerprint=FINGERPRINT)
    assert _done(response) == "instance_offer_expired"
    assert db.bodies("approver_publish_instance_offer_v1")[0]["p_plan"] == []


def test_if_hotmart_changed_it_asks_to_validate_again(signed) -> None:
    offers = copy.deepcopy(OFFERS)
    for item in offers["items"]:
        if item["code"] == CODE:
            item["price"]["value"] = 57
    client, db = signed(hotmart=FakeHotmart(offers=httpx.Response(200, json=offers)))
    response = _approve(client)
    assert _done(response) == "oferta_cambio_en_hotmart"
    assert db.bodies("approver_publish_instance_offer_v1") == []
    assert "vuelva a validar" in client.get(response.headers["location"]).text


def test_if_hotmart_does_not_answer_it_does_not_approve(signed) -> None:
    client, db = signed(hotmart=FakeHotmart(offers=httpx.Response(500, json={"error": "x"})))
    assert _done(_approve(client)) == "hotmart_no_contesta"
    assert db.bodies("approver_publish_instance_offer_v1") == []


def test_if_the_binding_does_not_close_it_does_not_approve(signed) -> None:
    client, db = signed()
    db.v2_down = True  # type: ignore[attr-defined]
    assert _done(_approve(client)) == "binding_no_cierra"
    assert db.bodies("approver_publish_instance_offer_v1") == []


# ------------------------------------------------------------------ descartar


def test_discarding(signed) -> None:
    client, db = signed()
    page = client.get(PAGE).text
    assert _done(_post(client, "discard", csrf_token=_field(page, "csrf_token"), motivo="no va")) == "descartada"
    (call,) = db.bodies("approver_discard_instance_offer_v1")
    assert call["p_reason"] == "no va"
    assert "Aprobar y sumar" not in client.get(PAGE).text


# ------------------------------------------------------------------ retirar (E5)

SUMADA = OfferLanding(offer_code=CODE, site="metodoraizana", landing_id="prueba-lanzamiento",
                      page_host="www.metodoraizana.com", page_path="/att1/prueba/lanzamiento")


def _published(db: OfferDb | None = None) -> OfferDb:
    db = db or OfferDb()
    db.offer = _view(status="publicada", effective_status="publicada")
    db.sumadas = (SUMADA,)  # type: ignore[attr-defined]
    return db


def _retire(client: TestClient, **fields: str) -> httpx.Response:
    page = client.get(PAGE).text
    return _post(client, "retire", **{"csrf_token": _field(page, "csrf_token"), **fields})


def test_a_published_offer_shows_retire_and_what_it_changes(signed) -> None:
    client, _ = signed(_published())
    text = _visible(client.get(PAGE).text)
    assert "Retirar" in text and "deja de aceptar esta oferta" in text and "Se puede volver a sumar" in text
    assert "Aprobar y sumar" not in text and "Descartar" not in text


def test_retiring_rereads_the_binding_and_sends_the_plan_without_the_offer(signed) -> None:
    client, db = signed(_published())
    reads_before = db.v2_calls  # type: ignore[attr-defined]
    response = _retire(client, motivo="fin de la prueba")
    assert _done(response) == "retirada"
    (call,) = db.bodies("approver_retire_instance_offer_v1")
    assert call["p_reason"] == "fin de la prueba"
    (config,) = client.app.state.offer_overlay_refresher._configs()  # type: ignore[attr-defined]
    expected, _ = expected_with_additions(config, (SUMADA,))
    assert call["p_plan"] == offer_approval.retire_plan(expected, _view())
    (item,) = call["p_plan"]
    assert item["old_codes"] == [*config.additional_offer_codes, CODE]
    assert item["new_codes"] == list(config.additional_offer_codes) and CODE not in item["new_codes"]
    # Sin Hotmart: la lectura del binding para el plan y la del refresco de la capa en el acto.
    assert db.v2_calls - reads_before == 2  # type: ignore[attr-defined]
    assert "Listo: la oferta quedó retirada." in client.get(response.headers["location"]).text
    assert _done(_retire(client)) == "ya_retirada"
    assert len(db.bodies("approver_retire_instance_offer_v1")) == 1


def test_retiring_without_a_reason_uses_the_default(signed) -> None:
    client, db = signed(_published())
    assert _done(_retire(client)) == "retirada"
    assert db.bodies("approver_retire_instance_offer_v1")[0]["p_reason"] == offer_approval.RETIRE_DEFAULT_REASON


def test_retiring_does_not_need_hotmart(signed) -> None:
    client, db = signed(_published(), hotmart=FakeHotmart(offers=httpx.Response(500, json={"error": "x"})))
    assert _done(_retire(client)) == "retirada"


def test_an_offer_the_manifest_declares_is_not_retired_from_the_page(signed) -> None:
    # Absorbida: el repo ya la declara. Sacarla de la fila dejaria el /ready en 503.
    client, db = signed(_published(), manifest=CON)
    response = _retire(client)
    assert _done(response) == "oferta_declarada_en_el_manifiesto"
    assert db.bodies("approver_retire_instance_offer_v1") == []
    assert "se saca con un cambio en el repo" in client.get(response.headers["location"]).text


def test_only_a_published_offer_is_retired(signed) -> None:
    client, db = signed()
    page = client.get(PAGE).text
    assert ">Retirar<" not in page
    response = _post(client, "retire", csrf_token=_field(page, "csrf_token"))
    assert _done(response) == "instance_offer_not_published"
    assert db.bodies("approver_retire_instance_offer_v1") == []


def test_if_the_base_does_not_have_the_offer_it_does_not_retire(signed) -> None:
    db = _published()
    db.sumadas = ()  # type: ignore[attr-defined]
    client, db = signed(db)
    assert _done(_retire(client)) == "oferta_no_esta_en_el_binding"
    assert db.bodies("approver_retire_instance_offer_v1") == []


def test_if_the_binding_does_not_close_it_does_not_retire(signed) -> None:
    client, db = signed(_published())
    db.v2_down = True  # type: ignore[attr-defined]
    assert _done(_retire(client)) == "binding_no_cierra"
    assert db.bodies("approver_retire_instance_offer_v1") == []


def test_without_the_csrf_retire_writes_nothing(signed) -> None:
    client, db = signed(_published())
    assert _post(client, "retire", csrf_token="0" * 64).status_code == 403
    assert db.bodies("approver_retire_instance_offer_v1") == []


def test_with_the_flag_off_retire_does_not_exist(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    client, db, slack, clock = _app(_published(), enabled=False, monkeypatch=monkeypatch, tmp_path=tmp_path)
    _sign_in(client, slack, clock, user=DAN)
    assert client.post(f"{PAGE}/retire", content="x=1", headers=FORM).status_code == 404
    assert db.offer_calls == []


# ------------------------------------------------------------------ lo puro


def test_the_retire_plan_takes_only_this_offer_out() -> None:
    con = InstanceManifest.from_toml_file(FIXTURES / "instances" / "att1-523da17-20261210" / "instancia.toml")
    (item,) = offer_approval.retire_plan(con.to_commercial_ally_config(), _view())
    assert item["old_codes"][-1] == CODE and item["new_codes"] == ["bmaztyhg", "2uafw5bg", "wmkq4ba9"]
    assert [landing["offer_code"] for landing in item["new_landings"]] == item["new_codes"]
