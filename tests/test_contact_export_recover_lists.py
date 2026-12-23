"""Las listas para ir a buscar de la exportacion (contact-export-v1.1; P2 / R5 del 2026-12-02).

Las entradas:

* Los estados reales de los eventos (``tests/fixtures/contact_export/recover_event_states_20261203.json``): cada
  combinacion de tipo, ``processing_status``, ``processing_error`` y estado del caso que tuvieron los carritos y los
  cancelados de Hotmart de ATT1 y de Maribel en 30 dias, medidos en solo lectura el 2026-12-03 (sin datos
  personales). Cada uno se clasifica con la regla del reporte al equipo del OS.
* Las filas de ``_contact_export_recover_events`` se arman con los datos de los eventos capturados de Hotmart
  (``hotmart_cart_abandonment_without_phone_att1_20261110.json`` y ``hotmart_purchase_canceled_att1_20261019.json``,
  ya anonimizados): el nombre, el mail, el telefono, el producto, la oferta y el motivo del rechazo. Lo que la base
  hace de verdad con esos payloads lo prueba PGlite (``validate_contact_export_recover_lists.mjs``).
* Los casos del autotest del reporte (``reporte_equipo.py --selftest``, agrupar por persona) estan copiados aca con
  los mismos numeros esperados: es la prueba de que las dos cuentas son la misma.
* Las rutas y la pagina usan los dobles de ``test_contact_export`` (y, a traves de ellos, los de
  ``test_flow_approval_page``).

Lo que se prueba sobre todo: que el numero del reporte y las filas del CSV salgan de la misma regla, que ningun dato
personal vuelva al AE, y que un pedido sin ``lista`` no cambie en nada.
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import test_contact_export as tce
from test_automation_expert_change_plugin import PREFIX, _Bridge, _envelope, _tools, bridge  # noqa: F401
from test_contact_export import AE_PATH, ASKER, INSTANCE, ORIGIN, PAGE, ServiceDb, _ae, _create_app

from bridge import contact_export as ce
from bridge import contact_export_recover as rc
from bridge.flow_change_api import EntryRefused

FIXTURES = Path(__file__).resolve().parent / "fixtures"
STATES = json.loads((FIXTURES / "contact_export" / "recover_event_states_20261203.json").read_text(encoding="utf-8"))
CART_NO_PHONE = json.loads(
    (FIXTURES / "hotmart_cart_abandonment_without_phone_att1_20261110.json").read_text(encoding="utf-8"))["payload"]
CANCELED = json.loads((FIXTURES / "hotmart_purchase_canceled_att1_20261019.json").read_text(encoding="utf-8"))["eventos"]
CDMX = ZoneInfo("America/Mexico_City")
T0 = datetime(2026, 12, 2, 16, 0, tzinfo=UTC)
KEYS = {"event_id", "received_at", "person", "name", "email", "phone", "has_phone", "product", "offer",
        "processing_status", "processing_error", "case_status", "touched_at", "pending", "conversation",
        "purchased_at", "refusal_reason", "refusal_kind", "opted_out"}


def _md5(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()  # noqa: S324 - la clave de persona del reporte, no seguridad


def row(person: str = "a", *, at: datetime = T0, name: str | None = "Persona Prueba", email: str | None = None,
        phone: str | None = "525500000001", has_phone: bool | None = None, product: str | None = "Producto",
        offer: str | None = "oferta01", status: str = "processed", error: str = "",
        case: str | None = "sequence_exhausted", touched: datetime | None = None, pending: bool = False,
        conversation: str | None = None, purchased: datetime | None = None, reason: str | None = None,
        kind: str | None = None, opted_out: bool = False) -> dict[str, Any]:
    """Una fila con la forma de ``_contact_export_recover_events``."""
    out = {"event_id": str(uuid.uuid4()), "received_at": at.isoformat(), "person": _md5(person), "name": name,
           "email": email, "phone": phone, "has_phone": has_phone if has_phone is not None else phone is not None,
           "product": product, "offer": offer, "processing_status": status, "processing_error": error,
           "case_status": case, "touched_at": touched.isoformat() if touched else None, "pending": pending,
           "conversation": conversation, "purchased_at": purchased.isoformat() if purchased else None,
           "refusal_reason": reason, "refusal_kind": kind, "opted_out": opted_out}
    assert set(out) == KEYS
    return out


def classify(rows: list[dict[str, Any]], kind: str) -> tuple[list[rc.RecoverRow], rc.RecoverSummary]:
    events, truncated = rc.parse_events({"events": rows, "truncated": False})
    assert truncated is False
    return rc.classify(events, kind=kind)


# ----------------------------------------------------------------- la regla del reporte


# El motivo de cada estado real para una persona sin toque ni compra y con telefono. Lo decide la regla del reporte
# (reporte_equipo._no_contactado): espera, sin_telefono, sin_whatsapp, apagado u otro. None: no es un rechazo.
EXPECTED = {
    ("processed", "", "active"): "espera",
    ("processed", "", "unreachable"): "sin_whatsapp",
    ("processed", "", "cancelled"): "otro",
    ("processed", "", "sequence_exhausted"): "otro",
    ("processed", "", "won"): "otro",
    ("processed", "", "paused"): "otro",
    ("processed", "", "escalated"): "otro",
    ("failed", "pilot_scope_rejected:pilot_runtime_not_armed", None): "apagado",
    ("failed", "pilot_scope_rejected:pilot_audience_intent_unresolved", None): "apagado",
    ("failed", "pilot_scope_rejected:pilot_audience_consented_intent_not_authorized", None): "apagado",
    ("failed", "pilot_scope_rejected:buyer_without_phone", None): "sin_telefono",
    ("ignored", "product_without_recovery_flows", None): "apagado",
    ("ignored", "product_native_not_claimed:fuera_de_cohorte", None): "otro",
    ("ignored", "product_native_not_claimed:no_es_un_rechazo", None): "otro",
    ("failed", "flow_engine_no_start:no_entra:permiso", None): "otro",
    ("failed", "flow_engine_no_start:error_interno:23514", None): "otro",
    ("failed", "create_recovery_case_failed", None): "otro",
    ("failed", "payment_failure_correlation_unresolved", None): "otro",
    ("failed", "payment_failure_not_a_refusal", None): None,
}


def _real_states() -> list[dict[str, Any]]:
    seen, out = set(), []
    for states in STATES["instancias"].values():
        for state in states:
            key = (state["event_type"], state["processing_status"], state["processing_error"], state["case_status"])
            if key not in seen:
                seen.add(key)
                out.append(state)
    return out


@pytest.mark.parametrize("state", _real_states(), ids=lambda s: f"{s['event_type'][9:]}-{s['processing_status']}-"
                         f"{s['processing_error'] or '-'}-{s['case_status'] or '-'}")
def test_every_real_state_has_its_reason(state: dict[str, Any]) -> None:
    key = (state["processing_status"], state["processing_error"], state["case_status"])
    assert key in EXPECTED, f"estado real sin motivo esperado: {key}"
    refused = state["event_type"] == "PURCHASE_CANCELED"
    kind = "carrito_sin_contacto" if not refused else "pago_rechazado"
    not_a_refusal = state["processing_error"] == "payment_failure_not_a_refusal"
    rows, summary = classify([row(status=state["processing_status"], error=state["processing_error"],
                                  case=state["case_status"],
                                  reason=None if not_a_refusal else ("Transaction refused" if refused else None),
                                  kind=("not_a_refusal" if not_a_refusal else "declined") if refused else None)],
                             kind)
    expected = EXPECTED[key]
    if expected is None:
        assert rows == [] and summary.pendientes_cancelados == 1 and summary.personas == 0
    elif expected == "espera":
        assert rows == [] and summary.en_espera == 1
    else:
        assert [r.reason for r in rows] == [expected] and summary.por_motivo == {expected: 1}


def test_the_same_numbers_as_the_report_selftest() -> None:
    """Los casos de ``reporte_equipo.py --selftest`` (agrupar por persona), con sus numeros."""
    t = T0

    def ev(person: str, **kw: Any) -> dict[str, Any]:
        return row(person, **kw)

    carts = [ev("a", touched=t + timedelta(minutes=15), conversation="10"), ev("a", at=t + timedelta(seconds=50)),
             ev("b", touched=t + timedelta(minutes=15), conversation="11", purchased=t + timedelta(hours=1)),
             ev("c", purchased=t + timedelta(seconds=100), case="cancelled"),
             ev("d", phone=None, has_phone=False, status="failed", error="pilot_scope_rejected:buyer_without_phone",
                case=None),
             ev("e", case="unreachable"),
             ev("f", case=None, status="failed", error="pilot_scope_rejected:pilot_runtime_not_armed"),
             ev("g", case="grace_period", pending=True),
             ev("h", case="cancelled")]
    rows, c = classify(carts, "carrito_sin_contacto")
    assert (c.personas, c.eventos, c.contactadas, c.compraron_sin_mensaje, c.en_espera) == (8, 9, 2, 1, 1)
    assert c.para_ir_a_buscar == 4 and c.por_motivo == {"sin_telefono": 1, "sin_whatsapp": 1, "apagado": 1, "otro": 1}
    assert len(rows) == 4
    refusals = [ev("r1", reason="Saldo insuficiente.", kind="insufficient_funds", touched=t + timedelta(minutes=15),
                   conversation="20"),
                ev("r2", reason="Transaction refused", kind="declined", case="unreachable"),
                ev("r3", reason="Existe algum tipo de restrição no cartão.", kind="declined",
                   touched=t + timedelta(minutes=15), conversation="21"),
                ev("r4", reason=None, kind="not_a_refusal", case=None, status="failed",
                   error="payment_failure_not_a_refusal")]
    rows, r = classify(refusals, "pago_rechazado")
    assert (r.personas, r.pendientes_cancelados, r.contactadas, r.para_ir_a_buscar) == (3, 1, 2, 1)
    assert [(x.refusal, x.reason) for x in rows] == [("banco", "sin_whatsapp")]


def test_refusal_groups_like_the_report() -> None:
    assert rc.refusal_group("Verifique se você digitou seus dados", "declined") == "datos"
    assert rc.refusal_group("Saldo insuficiente para o cartão", "declined") == "sin_saldo"
    assert rc.refusal_group("UNKNOWN", "declined") == "banco"
    assert rc.refusal_group("Transaction refused", "insufficient_funds") == "sin_saldo"
    assert rc.refusal_group(None, "not_a_refusal") == "pendiente_cancelado"


def test_one_row_per_person_with_the_newest_data() -> None:
    """Los cancelados capturados de ATT1: una fila por persona (la persona 2 tiene dos rechazos), con los datos de
    su evento mas nuevo, y sin los pagos pendientes que se cancelaron."""
    rows = []
    for item in CANCELED:
        buyer = item["payload"]["data"]["buyer"]
        payment = item["payload"]["data"]["purchase"]["payment"]
        reason = payment.get("refusal_reason")
        kind = rc.refusal_group(reason, None)
        rows.append(row(buyer["email"], at=datetime.fromisoformat(item["recibido"].replace("Z", ":00+00:00")),
                        name=buyer["name"], email=buyer["email"], phone=buyer["checkout_phone"],
                        product=item["payload"]["data"]["product"]["name"],
                        offer=item["payload"]["data"]["purchase"]["offer"]["code"], status="failed",
                        error="payment_failure_correlation_unresolved", case=None, reason=reason,
                        kind=("insufficient_funds" if kind == "sin_saldo" else "declined") if reason
                        else ("declined" if payment["type"] in ("CREDIT_CARD", "PAYPAL") else "not_a_refusal")))
    out, summary = classify(rows, "pago_rechazado")
    people_with_refusal = {item["payload"]["data"]["buyer"]["email"] for item in CANCELED
                           if item["payload"]["data"]["purchase"]["payment"].get("refusal_reason")}
    assert summary.eventos == len(CANCELED) and summary.personas == len(people_with_refusal)
    assert summary.para_ir_a_buscar == len(out) == len(people_with_refusal)
    assert len({r.email for r in out}) == len(out)
    assert all(r.reason == "otro" and r.refusal in rc.REFUSAL_TEXT for r in out)
    assert out == sorted(out, key=lambda r: r.at)


# ----------------------------------------------------------------- la ventana y los filtros


def test_the_window_in_the_zone_of_the_instance() -> None:
    since, until = rc.window("2026-12-01", "2026-12-02", zone=CDMX, now=T0)
    assert (since, until) == (datetime(2026, 12, 1, 6, tzinfo=UTC), datetime(2026, 12, 3, 6, tzinfo=UTC))
    later = T0 + timedelta(hours=1)
    assert rc.window("2026-12-02T10:00:00-06:00", None, zone=CDMX, now=later) == (T0, later)
    assert rc.window("2026-12-02T16:00:00Z", "2026-12-02T17:00:00+00:00", zone=CDMX, now=T0) == (T0, later)
    assert rc.window("2026-12-02T10:00:00", None, zone=CDMX, now=T0) is None  # sin zona no cierra
    assert rc.window("2026-12-03", "2026-12-01", zone=CDMX, now=T0) is None
    assert rc.window("2026-02-30", None, zone=CDMX, now=T0) is None


@pytest.mark.parametrize(("filters", "field", "problem"), [
    ({"lista": "carrito_sin_contacto"}, "desde", "required_with_lista"),
    ({"lista": "todos", "desde": "2026-12-01"}, "lista", "carrito_sin_contacto_or_pago_rechazado"),
    ({"desde": "2026-12-01"}, "lista", "needed_with_desde_hasta"),
    ({"lista": "pago_rechazado", "desde": "ayer"}, "desde", "yyyy_mm_dd_or_iso8601_with_offset"),
    ({"lista": "pago_rechazado", "desde": "2026-12-01", "hasta": "2026-12-01T10:00"}, "hasta",
     "yyyy_mm_dd_or_iso8601_with_offset"),
])
def test_a_list_filter_that_does_not_close_says_which_field(filters: dict[str, Any], field: str,
                                                            problem: str) -> None:
    with pytest.raises(EntryRefused) as refused:
        ce.ExportFilters.parse(filters, products=frozenset({"att1"}))
    assert refused.value.code == "contact_export_filter_invalid"
    assert refused.value.reason["field"] == field and refused.value.reason["problem"] == problem


@pytest.mark.parametrize("extra", [{"compro": False}, {"etiquetas": ["vip"]}, {"paises": ["MX"]},
                                   {"incluir_bajas": True}, {"formulario_desde": "2026-12-01"}])
def test_a_list_goes_alone(extra: dict[str, Any]) -> None:
    with pytest.raises(EntryRefused) as refused:
        ce.ExportFilters.parse({"lista": "carrito_sin_contacto", "desde": "2026-12-01", **extra},
                               products=frozenset({"att1"}))
    assert refused.value.reason["problem"] == "not_with_lista"


def test_the_columns_of_a_list_and_the_classic_ones_do_not_mix() -> None:
    assert ce.parse_columns(None, recover_list=True) == rc.LIST_DEFAULT_COLUMNS
    assert ce.parse_columns(["telefono", "motivo"], recover_list=True) == ("telefono", "motivo")
    for columns, recover_list in ((["telefono", "etiquetas"], True), (["telefono", "motivo"], False)):
        with pytest.raises(EntryRefused) as refused:
            ce.parse_columns(columns, recover_list=recover_list)
        assert refused.value.code == "contact_export_columns_invalid"
    # Sin lista, lo de siempre: las mismas columnas por defecto y los mismos filtros guardados.
    assert ce.parse_columns(None) == ce.DEFAULT_COLUMNS
    classic = {"compro": False, "etiquetas": ["vip"], "formulario_desde": "2026-11-01"}
    assert ce.ExportFilters.parse(classic, products=frozenset({"att1"})).to_json() == {
        "compro": False, "etiquetas": ["vip"], "formulario_desde": "2026-11-01"}


def test_the_list_round_trips_through_what_is_stored() -> None:
    parsed = ce.ExportFilters.parse({"lista": "pago_rechazado", "desde": "2026-12-01", "hasta": "2026-12-02"},
                                    products=frozenset())
    stored = parsed.to_json()
    assert stored == {"lista": "pago_rechazado", "desde": "2026-12-01", "hasta": "2026-12-02"}
    again = ce.ExportFilters.parse(stored, products=frozenset())
    assert again == parsed and not again.needs_labels(rc.LIST_DEFAULT_COLUMNS)
    assert again.recover_window(zone=CDMX, now=T0) == (datetime(2026, 12, 1, 6, tzinfo=UTC),
                                                       datetime(2026, 12, 3, 6, tzinfo=UTC))


# ----------------------------------------------------------------- el CSV


def _no_phone_cart_row() -> dict[str, Any]:
    buyer = CART_NO_PHONE["data"]["buyer"]
    return row("bea", name=buyer["name"], email=buyer["email"], phone=None, has_phone=False,
               product=CART_NO_PHONE["data"]["product"]["name"], offer=CART_NO_PHONE["data"]["offer"]["code"],
               status="failed", error="pilot_scope_rejected:buyer_without_phone", case=None)


CARTS = [
    _no_phone_cart_row(),
    row("ana", name="=Ana", email="ana@example.test", phone="525511111111", status="failed",
        error="pilot_scope_rejected:pilot_runtime_not_armed", case=None, opted_out=True, conversation="88",
        at=T0 + timedelta(hours=1)),
    row("caro", email="caro@example.test", touched=T0, conversation="501"),  # contactada: no sale
]
PERSONAL = ("Persona Prueba 441", "persona.prueba441@example.com", "5511111111", "ana@example.test",
            "caro@example.test", "=Ana")


def test_the_csv_of_a_list() -> None:
    rows, _ = classify(CARTS, "carrito_sin_contacto")
    text = ce.export_recover_csv(rows, rc.LIST_DEFAULT_COLUMNS, zone=CDMX)
    table = list(csv.reader(io.StringIO(text)))
    assert table[0] == list(rc.LIST_DEFAULT_COLUMNS)
    assert table[1] == ["Persona Prueba 441", "", "persona.prueba441@example.com", "Alimenta tu Tiroides", "bmaztyhg",
                        "2026-12-02T10:00:00-06:00", "sin teléfono en Hotmart", "no", ""]
    assert table[2] == ["'=Ana", "'+525511111111", "ana@example.test", "Producto", "oferta01",
                        "2026-12-02T11:00:00-06:00", "el mensaje automático no está prendido para este caso", "si",
                        "88"]
    assert len(table) == 3
    refused, _ = classify([row("r", reason="Saldo insuficiente.", kind="insufficient_funds", case="unreachable")],
                          "pago_rechazado")
    assert rc.reason_text(refused[0]) == ("sin saldo o con el límite de la tarjeta; no se le escribió: no se "
                                          "encontró su WhatsApp")


@pytest.mark.parametrize("broken", [{"person": "a"}, {"phone": "12"}, {"conversation": "#88"}, {"pending": None},
                                    {"received_at": None}, {"touched_at": "ayer"}])
def test_a_row_out_of_shape_stops_everything(broken: dict[str, Any]) -> None:
    with pytest.raises(rc.RecoverEventsUnavailable):
        rc.parse_events({"events": [{**row(), **broken}], "truncated": False})
    with pytest.raises(rc.RecoverEventsUnavailable):
        rc.parse_events({"events": [], "truncated": None})


# ----------------------------------------------------------------- las rutas del AE


class RecoverServiceDb(ServiceDb):
    """ServiceDb de test_contact_export mas ``read_contact_export_recover_v1`` (20261203100000)."""

    def __init__(self, events: list[dict[str, Any]] | None = None, *, truncated: bool = False) -> None:
        super().__init__()
        self.events = CARTS if events is None else events
        self.truncated = truncated
        self.recover_asked: list[dict[str, Any]] = []

    def handler(self, request: Any) -> Any:
        import httpx
        name = request.url.path.rsplit("/", 1)[1]
        if name != "read_contact_export_recover_v1":
            return super().handler(request)
        self.calls.append(name)
        body = json.loads(request.content)
        assert body["p_instance"] == INSTANCE and body["p_limit"] == rc.MAX_EVENTS
        self.recover_asked.append(body)
        return httpx.Response(200, json={"events": self.events, "truncated": self.truncated})


def test_the_ae_gets_the_count_the_summary_and_the_link_and_nothing_personal() -> None:
    client, db = _create_app(enabled=True, db=RecoverServiceDb())
    # Sin hasta, la ventana termina ahora: desde es ayer en la zona de la instancia (ATT1, CDMX).
    since_day = (datetime.now(CDMX) - timedelta(days=1)).date()
    start = datetime(since_day.year, since_day.month, since_day.day, tzinfo=CDMX).astimezone(UTC)
    response = _ae(client, "POST", "", {"filtros": {"lista": "carrito_sin_contacto", "desde": since_day.isoformat()},
                                        "requested_by": ASKER})
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["matched_count"] == 2 and data["columns"] == list(rc.LIST_DEFAULT_COLUMNS)
    assert data["list_summary"] == {"eventos": 3, "personas": 3, "contactadas": 1, "compraron_sin_mensaje": 0,
                                    "en_espera": 0, "pendientes_cancelados": 0, "para_ir_a_buscar": 2,
                                    "por_motivo": {"apagado": 1, "sin_telefono": 1}}
    assert data["window"]["from"] == start.isoformat().replace("+00:00", "Z") and data["page_url"].startswith(f"{ORIGIN}{PAGE}/")
    for text in PERSONAL:
        assert text not in response.text
    # Sin hasta, se guarda el instante en que se pidio: la pagina lee la misma ventana.
    stored = db.created[-1]
    assert stored["filters"]["lista"] == "carrito_sin_contacto" and stored["filters"]["desde"] == since_day.isoformat()
    assert stored["filters"]["hasta"] == data["window"]["to"] and stored["matched_count"] == 2
    assert db.recover_asked[-1]["p_list"] == "carrito_sin_contacto"
    assert db.recover_asked[-1]["p_from"] == start.isoformat()
    # Ninguna lectura de personas ni de etiquetas: la lista no es la exportacion de siempre.
    assert "read_contact_export_people_v1" not in db.calls


def test_a_classic_request_never_reads_the_events() -> None:
    client, db = _create_app(enabled=True, db=RecoverServiceDb())
    response = _ae(client, "POST", "", {"filtros": {"compro": False}, "requested_by": ASKER})
    assert response.status_code == 201
    assert "read_contact_export_recover_v1" not in db.calls
    assert db.created == [{"filters": {"compro": False}, "columns": list(ce.DEFAULT_COLUMNS), "matched_count": 1,
                           "requested_by": "U0PIDEALAE1"}]


def test_too_many_events_is_refused_whole() -> None:
    client, db = _create_app(enabled=True, db=RecoverServiceDb(truncated=True))
    response = _ae(client, "POST", "", {"filtros": {"lista": "pago_rechazado", "desde": "2026-11-01",
                                                    "hasta": "2026-11-30"}, "requested_by": ASKER})
    assert response.status_code == 422 and response.json()["detail"] == "contact_export_too_large"
    assert db.created == []


@pytest.mark.parametrize(("body", "code"), [
    ({"filtros": {"lista": "carrito_sin_contacto", "desde": "2026-12-02", "compro": False}},
     "contact_export_filter_invalid"),
    ({"filtros": {"lista": "carrito_sin_contacto", "desde": "2026-12-03", "hasta": "2026-12-01"}},
     "contact_export_filter_invalid"),
    ({"filtros": {"lista": "carrito_sin_contacto", "desde": "2026-12-02"}, "columnas": ["etiquetas"]},
     "contact_export_columns_invalid"),
])
def test_a_wrong_list_request_never_reaches_the_base(body: dict[str, Any], code: str) -> None:
    client, db = _create_app(enabled=True, db=RecoverServiceDb())
    response = _ae(client, "POST", "", {**body, "requested_by": ASKER})
    assert response.status_code == 422 and response.json()["detail"] == code
    assert db.calls == []


def test_with_the_flag_off_a_list_finds_no_route() -> None:
    client, db = _create_app(enabled=False, db=RecoverServiceDb())
    response = client.post(AE_PATH, headers={"Authorization": f"Bearer {tce.TOKEN}"},
                           content=json.dumps({"filtros": {"lista": "pago_rechazado", "desde": "2026-12-01"},
                                               "requested_by": ASKER}))
    assert response.status_code in (404, 405) and db.calls == []


# ----------------------------------------------------------------- la pagina


class RecoverExportDb(tce.ExportDb):
    """ExportDb de test_contact_export con un pedido de lista y ``approver_read_contact_export_recover_v1``."""

    def __init__(self) -> None:
        super().__init__()
        self.export.update(filters={"lista": "carrito_sin_contacto", "desde": "2026-12-02",
                                    "hasta": "2026-12-02T18:00:00Z"},
                           columns=list(rc.LIST_DEFAULT_COLUMNS), matched_count=2)

    def handler(self, request: Any) -> Any:
        import httpx
        name = request.url.path.rsplit("/", 1)[1]
        if name != "approver_read_contact_export_recover_v1":
            return super().handler(request)
        body = json.loads(request.content)
        self.export_calls.append((name, body))
        if self._session(body) is None:
            return self._raise("28000", "flow_approval_session_invalid", 403)
        if self.export["state"] != "pendiente":
            code = "contact_export_already_downloaded" if self.export["state"] == "bajado" else "contact_export_expired"
            return httpx.Response(200, json={"ok": False, "reason_code": code})
        return httpx.Response(200, json={"ok": True, "events": CARTS, "truncated": False})


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch) -> tce.Harness:
    monkeypatch.setattr(tce, "ExportDb", RecoverExportDb)
    return tce.Harness().sign_in()


def test_the_page_says_which_list_without_anything_personal(harness: tce.Harness) -> None:
    page = harness.client.get(f"{PAGE}/{harness.db.export_id}")
    assert page.status_code == 200
    assert "Carritos abandonados para ir a buscar, desde 2026-12-02 hasta 2026-12-02T18:00:00Z." in page.text
    assert "la columna «baja» lo dice" in page.text and "conversación" in page.text
    for text in PERSONAL:
        assert text not in page.text


def test_the_list_csv_comes_out_once_with_the_stored_window(harness: tce.Harness) -> None:
    response = harness.download()
    assert response.status_code == 200, response.text
    table = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert table[0] == list(rc.LIST_DEFAULT_COLUMNS) and len(table) == 3
    assert [r[2] for r in table[1:]] == ["persona.prueba441@example.com", "ana@example.test"]
    names = [name for name, _ in harness.db.export_calls]
    assert names[-2:] == ["approver_read_contact_export_recover_v1", "approver_mark_contact_export_downloaded_v1"]
    assert "approver_read_contact_export_people_v1" not in names
    asked = dict(harness.db.export_calls[-2][1])
    assert asked["p_from"] == "2026-12-02T06:00:00+00:00" and asked["p_to"] == "2026-12-02T18:00:00+00:00"
    assert harness.db.export_calls[-1][1]["p_count"] == 2
    again = harness.client.get(f"{PAGE}/{harness.db.export_id}")
    assert "Ya se bajó" in again.text


# ----------------------------------------------------------------- la herramienta del AE


def test_the_plugin_lets_dates_through_and_still_stops_a_phone(bridge: type[_Bridge]) -> None:  # noqa: F811
    exports = f"{PREFIX}/contact-exports"
    bridge.routes[f"POST {exports}"] = (201, _envelope({"export_id": str(uuid.uuid4()), "matched_count": 2}))
    tools = _tools()
    for filters in ({"lista": "carrito_sin_contacto", "desde": "2026-12-02", "hasta": "2026-12-02T18:00",
                     "lugar": "México"},
                    {"compro": False, "formulario_desde": "2026-11-20", "formulario_hasta": "2026-11-27"}):
        assert json.loads(tools.export_contacts({"filtros": filters}))["data"]["matched_count"] == 2
    sent = [json.loads(str(seen["body"]))["filtros"] for seen in bridge.seen]
    assert sent[0] == {"lista": "carrito_sin_contacto", "desde": "2026-12-02", "hasta": "2026-12-02T18:00:00-06:00"}
    assert sent[0]["lista"] == "carrito_sin_contacto" and sent[1]["formulario_desde"] == "2026-11-20"
    before = len(bridge.seen)
    for filters in ({"lista": "pago_rechazado", "desde": "5215512345678"},
                    {"lista": "pago_rechazado", "desde": "2026-12-02 5512345678"},
                    {"lista": "pago_rechazado", "desde": "ana@example.test"}):
        assert json.loads(tools.export_contacts({"filtros": filters})) == {"error": "identifier_not_allowed"}
    assert len(bridge.seen) == before


def test_the_tool_schema_offers_the_lists() -> None:
    from test_automation_expert_change_plugin import _load_plugin
    schemas = __import__(_load_plugin().__name__ + ".schemas", fromlist=["EXPORT_CONTACTS"])
    filters = schemas.EXPORT_CONTACTS["parameters"]["properties"]["filtros"]["properties"]
    assert filters["lista"]["enum"] == list(rc.LISTS) and {"desde", "hasta"} <= set(filters)
    columns = schemas.EXPORT_CONTACTS["parameters"]["properties"]["columnas"]["items"]["enum"]
    assert set(rc.LIST_COLUMNS) <= set(columns) and set(ce.ALL_COLUMNS) <= set(columns)


def test_collect_recover_refuses_a_cut_list() -> None:
    async def read() -> dict[str, Any]:
        return {"events": [row()], "truncated": True}

    with pytest.raises(ce.ExportTooLarge):
        asyncio.run(ce.collect_recover(read, kind="carrito_sin_contacto"))


def test_a_window_over_31_days_is_refused() -> None:
    ok = ce.ExportFilters.parse({"lista": "carrito_sin_contacto", "desde": "2026-11-01", "hasta": "2026-12-01"},
                                products=frozenset())
    assert ok.recover_window(zone=CDMX, now=T0)[1] - ok.recover_window(zone=CDMX, now=T0)[0] == timedelta(days=31)
    for filters, now in (({"desde": "2026-11-01", "hasta": "2026-12-02"}, T0), ({"desde": "2026-10-31"}, T0)):
        parsed = ce.ExportFilters.parse({"lista": "carrito_sin_contacto", **filters}, products=frozenset())
        with pytest.raises(EntryRefused) as refused:
            parsed.recover_window(zone=CDMX, now=now)
        assert refused.value.code == "contact_export_filter_invalid"
        assert refused.value.reason == {"field": "hasta", "problem": "window_over_31_days"}


def test_a_window_over_31_days_never_reaches_the_base() -> None:
    client, db = _create_app(enabled=True, db=RecoverServiceDb())
    response = _ae(client, "POST", "", {"filtros": {"lista": "pago_rechazado", "desde": "2026-10-01",
                                                    "hasta": "2026-11-30"}, "requested_by": ASKER})
    assert response.status_code == 422 and response.json()["detail"] == "contact_export_filter_invalid"
    assert db.calls == []


class TooManyEventsDb(RecoverExportDb):
    def handler(self, request: Any) -> Any:
        import httpx
        if request.url.path.endswith("/approver_read_contact_export_recover_v1"):
            self.export_calls.append(("approver_read_contact_export_recover_v1", json.loads(request.content)))
            return httpx.Response(200, json={"ok": True, "events": CARTS, "truncated": True})
        return super().handler(request)


def test_too_many_events_on_download_speaks_of_events(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tce, "ExportDb", TooManyEventsDb)
    harness = tce.Harness().sign_in()
    response = harness.download()
    assert response.status_code == 422
    assert "eventos de Hotmart" in response.text and "personas" not in response.text
    assert "approver_mark_contact_export_downloaded_v1" not in [n for n, _ in harness.db.export_calls]


def test_a_live_deferred_action_waits_and_is_not_to_be_searched() -> None:
    # La base marca pending con cualquier accion viva (pending, deferred, retryable_failed, delivery_unknown).
    rows, summary = classify([row("hugo", case="paused", pending=True)], "carrito_sin_contacto")
    assert rows == [] and summary.en_espera == 1 and summary.para_ir_a_buscar == 0
