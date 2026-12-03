"""Las listas para ir a buscar de la exportacion (contact-export-v1.1, P2 / R5 del 2026-12-02).

Contrato: ``docs/contracts/contact-export-v1.md``, «Las listas para ir a buscar»; la base:
``20261203100000_contact_export_recover_lists_v1.sql`` (``_contact_export_recover_events``).

Un pedido de exportacion con ``filtros.lista`` (``carrito_sin_contacto`` o ``pago_rechazado``) y una ventana no
lee las personas de la base: lee los eventos de Hotmart de la ventana y se queda con las personas que **hay que ir
a buscar a mano**, con la misma regla que el reporte al equipo del OS (``reporte_equipo.py``, decisiones D-c, D-d
y D-f de su LEEME), para que el numero del reporte y las filas del CSV coincidan:

* una persona es el mail del comprador, o los ultimos 10 digitos de su telefono, o el evento (los eventos
  repetidos de Hotmart cuentan una vez);
* sale si el sistema no le escribio (ningun toque aceptado por Chatwoot), no compro despues (un
  ``PURCHASE_APPROVED`` del mismo mail o los mismos ultimos 10 digitos, de cualquier oferta) y no esta esperando
  el primer mensaje (una accion viva o el caso en gracia o activo);
* en los rechazos, la persona cuyos cancelados son todos pagos pendientes que se cancelaron (transferencia,
  efectivo: ``payment_failure_refusal_kind`` = ``not_a_refusal``) no es un rechazo y no sale;
* el motivo de por que no se la contacto, en este orden: sin telefono en Hotmart, no se encontro su WhatsApp
  (caso ``unreachable``), el mensaje automatico no esta prendido para ese caso, otro.

Ninguna funcion de aca escribe en un log un telefono, un mail ni un nombre.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

__all__ = [
    "LISTS",
    "LIST_COLUMNS",
    "LIST_DEFAULT_COLUMNS",
    "MAX_EVENTS",
    "RecoverEventsUnavailable",
    "RecoverRow",
    "RecoverSummary",
    "classify",
    "not_contacted_reason",
    "parse_events",
    "parse_moment",
    "refusal_group",
    "row_value",
    "window",
]

LISTS = ("carrito_sin_contacto", "pago_rechazado")
LIST_DEFAULT_COLUMNS = ("nombre", "telefono", "email", "producto", "oferta", "cuando", "motivo", "baja",
                        "conversacion")
LIST_COLUMNS = LIST_DEFAULT_COLUMNS
# Un pedido no lee mas eventos que esto: con mas, se acota la ventana (no sale un CSV a medias).
MAX_EVENTS = 20_000
# La ventana de una lista no pasa de 31 dias (la base lo vuelve a mirar en _contact_export_check_recover).
MAX_WINDOW = timedelta(days=31)

_PHONE = re.compile(r"^[1-9][0-9]{7,14}$")
_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_CONVERSATION = re.compile(r"^[0-9]{1,12}$")
_PERSON = re.compile(r"^[0-9a-f]{32}$")

# Los estados del caso que todavia esperan el primer mensaje (reporte_equipo.py). Las acciones vivas las mira la base
# (pending, deferred, retryable_failed, delivery_unknown) y llegan como `pending`.
CASE_WAITING = ("grace_period", "active")
# processing_error de un evento que no abrio caso porque el mensaje automatico no esta prendido para ese caso
# (reporte_equipo.py, MOTIVO_APAGADO).
SWITCHED_OFF = ("pilot_runtime_not_armed", "product_without_recovery_flows", "pilot_scope_rejected",
                "payment_slip_method_not_enabled", "flow_disabled", "not_enabled")

NOT_CONTACTED_TEXT = {
    "sin_telefono": "sin teléfono en Hotmart",
    "sin_whatsapp": "no se encontró su WhatsApp",
    "apagado": "el mensaje automático no está prendido para este caso",
    "otro": "otro motivo (cerrado sin mensaje)",
}
REFUSAL_TEXT = {
    "sin_saldo": "sin saldo o con el límite de la tarjeta",
    "restriccion": "tarjeta con alguna restricción",
    "datos": "datos de la tarjeta mal cargados",
    "banco": "el banco no lo aprobó (sin más detalle)",
}


class RecoverEventsUnavailable(Exception):
    """La base contesto algo fuera de la forma: no se cuenta ni se baja."""


# ---------------------------------------------------------------------------
# La ventana.
# ---------------------------------------------------------------------------

def parse_moment(value: str, *, zone: ZoneInfo, end: bool) -> datetime | None:
    """``AAAA-MM-DD`` (el dia entero en la zona de la instancia: el comienzo, o el comienzo del dia siguiente si es
    el fin de la ventana) o un instante ISO 8601 **con zona**. ``None`` si no cierra."""
    text = value.strip()
    if _DATE.fullmatch(text):
        try:
            day = date.fromisoformat(text)
        except ValueError:
            return None
        if end:
            day = day + timedelta(days=1)
        return datetime.combine(day, time(0), tzinfo=zone).astimezone(UTC)
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    return moment.astimezone(UTC)


def window(since: str, until: str | None, *, zone: ZoneInfo, now: datetime) -> tuple[datetime, datetime] | None:
    """La ventana ``[desde, hasta)`` en UTC. Sin ``hasta``, ahora. ``None`` si no cierra."""
    start = parse_moment(since, zone=zone, end=False)
    stop = parse_moment(until, zone=zone, end=True) if until is not None else now.astimezone(UTC)
    if start is None or stop is None or start >= stop:
        return None
    return start, stop


# ---------------------------------------------------------------------------
# Los eventos.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Event:
    """Un evento de Hotmart de la ventana, como lo devuelve ``_contact_export_recover_events``."""

    received_at: datetime
    person: str
    name: str | None
    email: str | None
    phone: str | None
    has_phone: bool
    product: str | None
    offer: str | None
    processing_status: str
    processing_error: str
    case_status: str | None
    touched_at: datetime | None
    pending: bool
    conversation: str | None
    purchased_at: datetime | None
    refusal_reason: str | None
    refusal_kind: str | None
    opted_out: bool


def _moment(value: Any, *, optional: bool) -> datetime | None:
    if value is None and optional:
        return None
    if not isinstance(value, str):
        raise RecoverEventsUnavailable("row_moment")
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise RecoverEventsUnavailable("row_moment") from error
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _text(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise RecoverEventsUnavailable("row_text")
    text = value.strip()
    return text[:limit] if text else None


def parse_events(body: Any) -> tuple[list[Event], bool]:
    """La respuesta de ``read_contact_export_recover_v1`` (o la de la pagina): los eventos y si se corto en el
    tope. Una fila fuera de la forma frena todo (falla cerrado)."""
    if not isinstance(body, Mapping) or not isinstance(body.get("events"), list) \
            or not isinstance(body.get("truncated"), bool):
        raise RecoverEventsUnavailable("page_shape")
    events: list[Event] = []
    for row in body["events"]:
        if not isinstance(row, Mapping):
            raise RecoverEventsUnavailable("row_shape")
        person, phone, conversation = row.get("person"), row.get("phone"), row.get("conversation")
        if (not isinstance(person, str) or not _PERSON.fullmatch(person)
                or (phone is not None and (not isinstance(phone, str) or not _PHONE.fullmatch(phone)))
                or (conversation is not None
                    and (not isinstance(conversation, str) or not _CONVERSATION.fullmatch(conversation)))
                or not isinstance(row.get("has_phone"), bool) or not isinstance(row.get("pending"), bool)
                or not isinstance(row.get("opted_out"), bool)
                or not isinstance(row.get("processing_status"), str)):
            raise RecoverEventsUnavailable("row_shape")
        events.append(Event(
            received_at=_moment(row.get("received_at"), optional=False),  # type: ignore[arg-type]
            person=person, name=_text(row.get("name"), 200), email=_text(row.get("email"), 320), phone=phone,
            has_phone=row["has_phone"], product=_text(row.get("product"), 200), offer=_text(row.get("offer"), 100),
            processing_status=row["processing_status"],
            processing_error=_text(row.get("processing_error"), 300) or "",
            case_status=_text(row.get("case_status"), 64),
            touched_at=_moment(row.get("touched_at"), optional=True), pending=row["pending"],
            conversation=conversation, purchased_at=_moment(row.get("purchased_at"), optional=True),
            refusal_reason=_text(row.get("refusal_reason"), 300), refusal_kind=_text(row.get("refusal_kind"), 64),
            opted_out=row["opted_out"]))
    return events, body["truncated"]


# ---------------------------------------------------------------------------
# La clasificacion (la regla del reporte al equipo).
# ---------------------------------------------------------------------------

def refusal_group(reason: str | None, kind: str | None) -> str:
    """El motivo de un pago rechazado en castellano simple (``reporte_equipo._motivo_rechazo``)."""
    if kind == "not_a_refusal":
        return "pendiente_cancelado"
    text = (reason or "").lower().translate(str.maketrans("áàâãéêíóôõúç", "aaaaeeiooouc"))
    if kind == "insufficient_funds" or re.search(r"saldo|insufficient|fondos|limite", text):
        return "sin_saldo"
    if re.search(r"restri", text):
        return "restriccion"
    if re.search(r"digit|invalid card|dados|datos", text):
        return "datos"
    return "banco"


def not_contacted_reason(events: Sequence[Event]) -> str:
    """Por que el sistema no le escribio a esta persona (``reporte_equipo._no_contactado``): ``espera`` si todavia
    espera el primer mensaje, o el motivo para ir a buscarla."""
    if any(e.pending or e.case_status in CASE_WAITING for e in events):
        return "espera"
    if not any(e.has_phone for e in events) or any("buyer_without_phone" in e.processing_error for e in events):
        return "sin_telefono"
    if any(e.case_status == "unreachable" for e in events):
        return "sin_whatsapp"
    if any(not e.case_status and e.processing_status in ("ignored", "failed")
           and any(m in e.processing_error for m in SWITCHED_OFF) for e in events):
        return "apagado"
    return "otro"


@dataclass(frozen=True)
class RecoverRow:
    """Una persona para ir a buscar: lo que dice el CSV de ella."""

    name: str | None
    phone: str | None
    email: str | None
    product: str | None
    offer: str | None
    at: datetime
    reason: str
    refusal: str | None
    opted_out: bool
    conversation: str | None


@dataclass
class RecoverSummary:
    """Los conteos de la ventana (sin datos personales), con los nombres del reporte al equipo."""

    eventos: int = 0
    personas: int = 0
    contactadas: int = 0
    compraron_sin_mensaje: int = 0
    en_espera: int = 0
    pendientes_cancelados: int = 0
    para_ir_a_buscar: int = 0
    por_motivo: dict[str, int] = field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return {"eventos": self.eventos, "personas": self.personas, "contactadas": self.contactadas,
                "compraron_sin_mensaje": self.compraron_sin_mensaje, "en_espera": self.en_espera,
                "pendientes_cancelados": self.pendientes_cancelados, "para_ir_a_buscar": self.para_ir_a_buscar,
                "por_motivo": dict(sorted(self.por_motivo.items()))}


def _latest(values: Iterable[str | None]) -> str | None:
    return next((value for value in values if value), None)


def classify(events: Sequence[Event], *, kind: str) -> tuple[list[RecoverRow], RecoverSummary]:
    """Las personas para ir a buscar de una lista (``carrito_sin_contacto`` o ``pago_rechazado``) y los conteos."""
    if kind not in LISTS:
        raise ValueError(kind)
    summary = RecoverSummary(eventos=len(events))
    by_person: dict[str, list[Event]] = {}
    for event in sorted(events, key=lambda e: e.received_at):
        by_person.setdefault(event.person, []).append(event)
    rows: list[RecoverRow] = []
    for group in by_person.values():
        refusal: str | None = None
        if kind == "pago_rechazado":
            groups = [refusal_group(e.refusal_reason, e.refusal_kind) for e in group]
            real = [g for g in groups if g != "pendiente_cancelado"]
            if not real:
                summary.pendientes_cancelados += 1
                continue
            refusal = real[-1]
        summary.personas += 1
        if any(e.touched_at for e in group):
            summary.contactadas += 1
            continue
        if any(e.purchased_at for e in group):
            summary.compraron_sin_mensaje += 1
            continue
        reason = not_contacted_reason(group)
        if reason == "espera":
            summary.en_espera += 1
            continue
        summary.para_ir_a_buscar += 1
        summary.por_motivo[reason] = summary.por_motivo.get(reason, 0) + 1
        newest = list(reversed(group))
        rows.append(RecoverRow(
            name=_latest(e.name for e in newest), phone=_latest(e.phone for e in newest),
            email=_latest(e.email for e in newest), product=newest[0].product or _latest(e.product for e in newest),
            offer=newest[0].offer or _latest(e.offer for e in newest), at=newest[0].received_at, reason=reason,
            refusal=refusal, opted_out=any(e.opted_out for e in group),
            conversation=_latest(e.conversation for e in newest)))
    rows.sort(key=lambda r: r.at)
    return rows, summary


def reason_text(row: RecoverRow) -> str:
    not_contacted = NOT_CONTACTED_TEXT.get(row.reason, row.reason)
    if row.refusal is None:
        return not_contacted
    return f"{REFUSAL_TEXT.get(row.refusal, row.refusal)}; no se le escribió: {not_contacted}"


def row_value(row: RecoverRow, column: str, *, zone: ZoneInfo, e164: Any) -> str:
    """El valor de una celda. ``e164`` es el formateo del telefono de la exportacion (``export_e164``)."""
    if column == "nombre":
        return row.name or ""
    if column == "telefono":
        return e164(row.phone) if row.phone else ""
    if column == "email":
        return row.email or ""
    if column == "producto":
        return row.product or ""
    if column == "oferta":
        return row.offer or ""
    if column == "cuando":
        return row.at.astimezone(zone).isoformat(timespec="seconds")
    if column == "motivo":
        return reason_text(row)
    if column == "baja":
        return "si" if row.opted_out else "no"
    if column == "conversacion":
        return row.conversation or ""
    raise ValueError(column)
