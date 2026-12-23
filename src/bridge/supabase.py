"""Minimal Supabase REST client for webhook event persistence and identity resolution.

Uses the PostgREST API exposed by every Supabase project — no SDK dependency,
just httpx, matching the project's existing conventions.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Sequence
from urllib.parse import parse_qs, urlsplit

import httpx

from bridge.agent_provenance import AgentTurn
from bridge.commercial_ally import CommercialAllyConfig, OfferLanding
from bridge import offer_overlay
from bridge.flow_definition import TemplateLiteral, is_literal_variable
from bridge.lead_first_name import FirstNameInference
from bridge.correlation_preresolution import (
    CorrelationCandidate,
    CorrelationEvidence,
    CorrelationEvidenceFact,
    CorrelationPreresolutionClaim,
    PreresolutionRecommendation,
)
from bridge.handoff_wait_alerts import UnattendedHandoff
from bridge.slack_handoff_projection import SlackHandoffNotificationClaim
from bridge.slack_projection import SlackCorrelationNotificationClaim
from slack_correlation.catalog import (
    CorrelationRecommendation,
    CorrelationRecommendationEvidence,
)


class SupabaseError(RuntimeError):
    """Raised when a Supabase REST call fails."""


class SupabaseRpcMissing(SupabaseError):
    """PostgREST answered 404 for an RPC: the function is not in the base (its migration is missing).

    Only ``admit_and_route_portable_lead_precheckout`` raises it (E-252): the bridge falls back to the
    admission of today instead of answering 503 to every form until the migration is applied.
    """


class SupabasePermanentError(SupabaseError):
    """Raised when retrying an unchanged request cannot succeed."""

    def __init__(self, message: str, *, reason: str | None = None) -> None:
        super().__init__(message)
        self.reason = reason


_ALLOWED_CHECKOUT_QUERY_KEYS = (
    {"off", "checkoutMode", "src", "sck"},
    {"off", "checkoutMode", "src", "sck", "fbclid"},
)

# Lo unico que viaja crudo en la query string del checkout. Un valor con
# espacios, acentos o & partiria la URL en silencio, asi que la RPC lo descarta
# antes de componerla y esta validacion lo vuelve a exigir del lado del bridge.
_CHECKOUT_SAFE_VALUE = re.compile(r"[A-Za-z0-9._-]{1,512}")

# El sck del anuncio admite ademas los separadores de todos los linajes que
# llegan: "~", el del estandar de Lancemos desde el core v1.10.0 (2026-09-25,
# E10/E13: utm_source~utm_term~utm_content~utm_medium~utm_campaign), y "|", el
# que siguen mandando los linajes viejos (drceo). Este lado es un lector y
# acepta los dos; lo que se escribe usa solo "~". La RPC encodea la "|" a %7C
# al componer la URL y deja la "~" literal (es unreserved), asi que ninguno la
# parte. El tope sube de 200 a 255 el 2026-09-27 (E02 del estandar: utm_id,
# el campaign.id de Meta de 18 digitos, como sexto campo al final; el sck mas
# largo medido en Hotmart tiene 177 y con el id pasa a 196). Misma forma que
# el guard de la migracion 20260927000200.
_CHECKOUT_SAFE_SCK = re.compile(r"[A-Za-z0-9._|~-]{1,255}")


# El sck que Hotmart devuelve en la compra: el marcador cierra el valor, con el
# del anuncio delante o sin nada. Reemplaza al viejo startswith("hermes|"), que
# dejaba de reconocer la venta apenas el sck del anuncio viajaba adelante.
# Desde el 2026-10-05 el marcador se escribe con ~ (hermes~v1~<ulid>, E46 del
# estandar, migracion 20261005000100) y los links anteriores siguen llegando con
# | (hermes|v1|<ulid>): se aceptan las dos formas, nunca mezcladas, y el
# separador entre el sck del anuncio y el marcador es el del marcador.
# Es la MISMA forma que la regex del correlador y de la admision de la compra en
# la base, prefijo y alfabeto incluidos. Si el bridge reconociera un sck que la
# base rechaza, la compra iria a la admision, la base daria 22023 y Hotmart
# recibiria 503 en cada reintento.
_HERMES_SCK_TAIL = re.compile(
    r"(?:(?:[A-Za-z0-9._|~-]+\|)?hermes\|v1\|"
    r"|(?:[A-Za-z0-9._|~-]+~)?hermes~v1~)"
    r"[0-7][0-9A-HJKMNP-TV-Z]{25}"
)
_HERMES_MARKER_SEPARATORS = ("~", "|")


def sck_carries_hermes_issuance(sck_value: str | None) -> bool:
    """True si el sck termina en un marcador de emision del recuperador."""
    if not sck_value:
        return False
    return _HERMES_SCK_TAIL.fullmatch(sck_value) is not None


def _sck_carries_hermes_marker(sck_value: str, issuance_ulid: str) -> bool:
    """El sck es el marcador solo, o el del anuncio seguido del marcador.

    El del anuncio se preserva entero y primero (migracion 20260922000200). El
    marcador se escribe con ~ desde la migracion 20261005000100; una reserva
    anterior que se reusa por replay o por el seguimiento devuelve el de |, y
    las dos formas valen.
    """
    for separator in _HERMES_MARKER_SEPARATORS:
        marker = f"hermes{separator}v1{separator}{issuance_ulid}"
        if sck_value == marker:
            return True
        suffix = f"{separator}{marker}"
        if sck_value.endswith(suffix):
            original = sck_value[: -len(suffix)]
            return (
                bool(original)
                and _CHECKOUT_SAFE_SCK.fullmatch(original) is not None
            )
    return False


class SupabaseCommittedResponseError(SupabaseError):
    """Raised when a successful mutating RPC returns an invalid committed row."""


class OperatorCorrelationResolutionError(SupabaseError):
    """Known fail-closed domain rejection from a resolution RPC."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


_OPERATOR_CORRELATION_RESOLUTION_ERRORS = frozenset(
    {
        ("22023", "invalid_operator_correlation_resolution"),
        ("P0002", "operator_correlation_case_not_found"),
        ("55000", "operator_correlation_stale_evidence"),
        ("55000", "operator_correlation_command_expired"),
        ("23505", "operator_correlation_already_resolved"),
        ("23505", "operator_correlation_idempotency_conflict"),
    }
)


class PilotPlanRejectedError(SupabaseError):
    """Fail-closed domain rejection from a pilot-scoped planning RPC.

    ``reason`` keeps what the SQL raised with SQLSTATE 55000: the message
    alone (``payment_failure_correlation_unresolved``) or the message and its
    detail (``pilot_scope_rejected:pilot_contact_not_in_cohort``). Without it
    every rejection of the pilot boundary was recorded as the same generic
    planning failure and the reason was lost.
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class PilotRequestStartRejectedError(SupabaseError):
    """Fail-closed rejection of a pilot request start.

    The three pilot request-start RPCs raise SQLSTATE 55000
    ``pilot_request_start_rejected`` with the reason in ``detail``: a cap of
    the scope, a disarmed runtime, a contact outside the cohort, or a stop of
    the flow that came in after the last reevaluation (a purchase, an opt-out,
    a handoff). Nothing was started and no request start was consumed.
    ``reason`` keeps that detail; without it the rejection surfaced as a
    generic failure and the reason was lost.
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"pilot_request_start_rejected:{reason}")


@dataclass(frozen=True)
class NativePersonCap:
    """The per-person cap of the native engine (E-483, C6; 20261112230000).

    ``max_sends`` proactive native sends per person in the last
    ``window_hours`` hours (1-20 and 1-720, the ranges of the base). With it,
    an engine step starts through ``mark_flow_engine_request_started_v2``; a
    native step over the cap ends ``terminado`` with ``tope_por_persona``.
    """

    max_sends: int
    window_hours: int

    def as_json(self) -> dict[str, int]:
        return {"max_sends": self.max_sends, "window_hours": self.window_hours}


class FlowEngineRunTerminated(SupabaseError):
    """The engine closed the attempt itself: its flow was turned off, or the
    native step was over the per-person cap (``tope_por_persona``, E-483 C6).

    ``mark_flow_engine_request_started_v1`` answered ``terminado``: the base
    already completed the attempt (``failed_before_request``), cancelled the
    action, completed the sequence and cancelled the case, and committed
    (contract flow-engine-v1, section 7.2). The dispatcher must not finalize it
    again.
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"flow_engine_run_terminated:{reason}")


class FlowEngineAdmissionUnavailable(SupabaseError):
    """The engine admission did not answer: a timeout, a connection or a 5xx.

    Nothing about the event is known, so it is not marked: it stays in
    ``received`` and the batch tries again (design, principle 1.4). The
    admission is idempotent per event, so a retry after a commit that did not
    reach the bridge answers the same case.
    """


FLOW_ENGINE_ADMISSION_OUTCOMES = frozenset({
    "motor_arranco", "motor_no_arranca", "legado", "legado_por_divergencia",
    "legado_rechazo",
})
FLOW_ENGINE_REQUEST_START_OUTCOMES = frozenset({
    "request_started", "rechazado", "terminado",
})
# The reasons of the engine functions (contract flow-engine-v1, section 7):
# always a code, with ':' (no_entra:permiso, pilot_scope_rejected:<detail>).
_FLOW_ENGINE_REASON = re.compile(r"[a-z0-9_:]{1,80}")
# legado_rechazo carries <message>:<detail> of the rejection of today, each a
# code of up to 80 (_flow_engine_plan_legacy_cart in 20261022000100).
_FLOW_ENGINE_ADMISSION_REASON = re.compile(r"[a-z0-9_:]{1,161}")
_FLOW_ENGINE_EXECUTORS = frozenset({"legado", "motor"})
_FLOW_ENGINE_FLOW_STATES = frozenset({"apagado", "prendido", "pausado"})
_FLOW_ENGINE_DIVERGENCE_KINDS = frozenset({
    "admision_al_legado", "politica_compilada", "producto", "ruta", "transitorio",
})


_PILOT_PLAN_REJECTION_SQLSTATE = "55000"
# Only snake_case tokens are copied into webhook_events.processing_error: the
# reasons raised by the pilot planners are fixed literals, and anything else
# (free text, a phone, a quote from the payload) must not reach that column.
_PILOT_PLAN_REJECTION_TOKEN = re.compile(r"[a-z][a-z_]{0,79}")
# The anchor of the first contact planned from the landing form
# (admit_and_plan_portable_lead_precheckout). Its actions use their own
# reevaluation and request-start RPCs.
PRECHECKOUT_INTENT_ANCHOR = "precheckout_intent"
# The anchor of the first contact planned from a payment slip
# (plan_portable_payment_slip_recovery). Its request starts through its own RPC.
PAYMENT_SLIP_ANCHOR = "payment_slip"
# What admit_portable_hotmart_payment_slip_v2 answers. ignored_legacy_slip is
# a replay of a slip the v1 stored before 20261019000100: it has no detail row
# and is not processed again.
PAYMENT_SLIP_V2_ADMISSION_OUTCOMES = frozenset({
    "inserted", "duplicate", "semantic_conflict", "ignored_legacy_slip",
})
_PRECHECKOUT_PLAN_OUTCOMES = frozenset({"planned", "not_planned", "plan_failed"})
# The reason of a plan as the base stores it: always a code, never free text.
_PRECHECKOUT_PLAN_REASON = re.compile(r"[a-z0-9_]{1,64}")
# Un codigo de un flujo nativo del formulario (outcome y reason de §25): minusculas, digitos, ``_``, ``:``
# y ``-`` (``error_interno:40p01``, ``no_arranca_mientras:pago_rechazado``), nunca un valor de la persona.
_NATIVE_FLOW_CODE = re.compile(r"[a-z0-9_:-]{1,128}")
_UUID_TEXT = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


# Una fila de ``flujos`` que no tiene la forma de §25: queda asi, sin sus valores. ``flujos`` solo informa
# (el log y la comparacion del corte leen la tabla de la base): una fila rara nunca vuelve 503, porque el
# envio ya quedo admitido y el reintento de GHL leeria la misma fila para siempre.
NATIVE_FLOW_ROW_INVALID = "fila_invalida"


def _native_flow_outcomes(value: object) -> tuple[PrecheckoutNativeFlowOutcome, ...]:
    """Las filas de ``flujos`` de ``admit_and_route_portable_lead_precheckout_v1``.

    Cada una con la forma de §25 sale tal cual; una que no la tiene (o un ``flujos`` que no es una lista)
    sale como ``NATIVE_FLOW_ROW_INVALID``, sin ningun valor de la fila.
    """
    invalid = PrecheckoutNativeFlowOutcome(
        flow_id="-", version=None, outcome=NATIVE_FLOW_ROW_INVALID, reason=None, recovery_case_id=None
    )
    if not isinstance(value, list):
        return (invalid,)
    found: list[PrecheckoutNativeFlowOutcome] = []
    for item in value[:50]:
        if not isinstance(item, dict):
            found.append(invalid)
            continue
        flow_id = item.get("flow_id")
        version = item.get("version")
        outcome = item.get("outcome")
        reason = item.get("reason")
        case_id = item.get("recovery_case_id")
        if (
            not isinstance(flow_id, str)
            or _UUID_TEXT.fullmatch(flow_id) is None
            or not (version is None or (type(version) is int and version >= 1))
            or not isinstance(outcome, str)
            or _NATIVE_FLOW_CODE.fullmatch(outcome) is None
            or not (reason is None or (isinstance(reason, str) and _NATIVE_FLOW_CODE.fullmatch(reason)))
            or not (case_id is None or (isinstance(case_id, str) and _UUID_TEXT.fullmatch(case_id)))
        ):
            found.append(invalid)
            continue
        found.append(
            PrecheckoutNativeFlowOutcome(
                flow_id=flow_id,
                version=version,
                outcome=outcome,
                reason=reason,
                recovery_case_id=case_id,
            )
        )
    return tuple(found)
# A phone as the base stores it: digits only, international length. It is the
# only shape allowed inside a PostgREST ``in.(...)`` filter built from phones.
_PHONE_DIGITS_RE = re.compile(r"[1-9][0-9]{6,14}")


def _native_branches(value: object, *, operation: str) -> tuple[FlowEngineNativeBranch, ...] | None:
    """Las ramas de ``template_branches`` (20261103000900), o None; una forma rara es ``invalid_row``."""
    if value is None:
        return None
    if not isinstance(value, list) or not 2 <= len(value) <= 4:
        raise SupabaseError(f"{operation}_invalid_row")
    branches: list[FlowEngineNativeBranch] = []
    for index, item in enumerate(value):
        last = index == len(value) - 1
        if not isinstance(item, dict) or set(item) != {"cuando", "paso"}:
            raise SupabaseError(f"{operation}_invalid_row")
        condition, step = item["cuando"], item["paso"]
        if last != (condition is None) or not isinstance(step, dict):
            raise SupabaseError(f"{operation}_invalid_row")
        datum: str | None = None
        values: tuple[str, ...] | None = None
        if condition is not None:
            if not isinstance(condition, dict) or set(condition) != {"dato", "es"}:
                raise SupabaseError(f"{operation}_invalid_row")
            datum, listed = condition["dato"], condition["es"]
            allowed = NATIVE_PAYMENT_FAILURE_DATA_VALUES.get(datum) if isinstance(datum, str) else None
            if allowed is None or not isinstance(listed, list) or not listed or any(
                not isinstance(entry, str) or entry not in allowed for entry in listed
            ):
                raise SupabaseError(f"{operation}_invalid_row")
            values = tuple(listed)
        name, language, variables, button = (step.get("plantilla"), step.get("idioma"), step.get("variables"),
                                              step.get("boton"))
        if (not isinstance(name, str) or not name or not isinstance(language, str) or not language
                or not isinstance(variables, list)
                # F4: el texto fijo de un marcador ({"texto": …}) viene como objeto en la rama.
                or any(not (isinstance(entry, str) and entry) and not is_literal_variable(entry)
                       for entry in variables)
                or (button is not None and (not isinstance(button, dict) or any(
                    not isinstance(key, str) or not isinstance(entry, str) for key, entry in button.items())))):
            raise SupabaseError(f"{operation}_invalid_row")
        branches.append(FlowEngineNativeBranch(
            datum=datum, values=values, template_name=name, template_language=language,
            template_variables=tuple(TemplateLiteral(entry["texto"]) if is_literal_variable(entry) else entry
                                     for entry in variables),
            template_button=dict(button) if button is not None else None,
        ))
    return tuple(branches)


def _step_variable(item: str) -> str | TemplateLiteral:
    """Un elemento de ``template_variables`` de ``flow_engine_execution_context_v1`` (F4, D-F4.4).

    La base lo da con ``jsonb_array_elements_text``: un nombre es el nombre, y un texto fijo es el texto JSON
    del objeto (``{"texto": "…"}``). Lo que empieza con ``{`` y es ese objeto vuelve como ``TemplateLiteral``;
    cualquier otra cosa queda como estaba (el envio la cierra como antes, flow_engine_step_unsupported).
    """
    if item.startswith("{"):
        try:
            decoded = json.loads(item)
        except ValueError:
            return item
        if is_literal_variable(decoded):
            return TemplateLiteral(decoded["texto"])
    return item


def _pilot_plan_rejection(response: httpx.Response) -> str | None:
    """Return the rejection reason of a pilot planner, or None if unknown."""
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    if body.get("code") != _PILOT_PLAN_REJECTION_SQLSTATE:
        return None
    message = body.get("message")
    if not isinstance(message, str) or not _PILOT_PLAN_REJECTION_TOKEN.fullmatch(
        message
    ):
        return None
    details = body.get("details")
    if details is None:
        return message
    if not isinstance(details, str) or not _PILOT_PLAN_REJECTION_TOKEN.fullmatch(
        details
    ):
        return None
    return f"{message}:{details}"


_PILOT_REQUEST_START_REJECTION_REASON = re.compile(r"[a-z][a-z0-9_]{0,79}")


def _pilot_request_start_rejection(response: httpx.Response) -> str | None:
    """Return the reason of a rejected pilot request start, or None if unknown.

    Only the exact rejection the request-start RPCs raise counts, and only a
    reason with the shape of a code: anything else stays a generic failure.
    """
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    if (
        body.get("code") != _PILOT_PLAN_REJECTION_SQLSTATE
        or body.get("message") != "pilot_request_start_rejected"
    ):
        return None
    details = body.get("details")
    if not isinstance(
        details, str
    ) or not _PILOT_REQUEST_START_REJECTION_REASON.fullmatch(details):
        return None
    return details


def _raise_operator_correlation_resolution_error(
    response: httpx.Response, *, operation: str
) -> None:
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        code = payload.get("code")
        message = payload.get("message")
        if (
            isinstance(code, str)
            and isinstance(message, str)
            and (code, message) in _OPERATOR_CORRELATION_RESOLUTION_ERRORS
        ):
            raise OperatorCorrelationResolutionError(message)
    raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")


# ── Data classes for resolution results ──────────────────────────────


@dataclass(frozen=True)
class InsertResult:
    """Outcome of an insert_webhook_event call."""

    inserted: bool


@dataclass(frozen=True)
class PurchaseAdmissionResult:
    """Durable semantic-admission outcome for a purchase webhook."""

    outcome: str
    webhook_event_id: str


@dataclass(frozen=True)
class CartAbandonmentAdmissionResult:
    """Durable semantic-admission outcome for a cart-abandonment webhook."""

    outcome: str
    webhook_event_id: str


@dataclass(frozen=True)
class PaymentFailureAdmissionResult:
    """Durable Johanna payment-failure review admission."""

    outcome: str
    payment_failure_case_id: str
    correlation_outcome: str
    case_status: str


@dataclass(frozen=True)
class PortablePaymentFailureAdmissionResult:
    """Portable payment-failure event admission outcome."""

    outcome: str
    webhook_event_id: str


@dataclass(frozen=True)
class ListenOnlyCaptureResult:
    """A Hotmart cart or payment failure stored in listen-only mode.

    ``inserted`` means the event entered and was left ``ignored`` /
    ``listen_only_capture`` in the same transaction; ``duplicate`` keeps the
    status it already had.
    """

    outcome: str
    webhook_event_id: str


@dataclass(frozen=True)
class RecentPaymentFailure:
    """El ultimo PURCHASE_CANCELED de un movil en la ultima semana (1.6.0).

    Solo lo que usa el agente: nada de email, nombre, documento ni transaccion.
    """

    failed_at: datetime
    offer_code: str | None
    payment_type: str | None
    installments_number: int | None
    refusal_reason: str | None
    checkout_country_iso: str | None


PERSON_ACTIVITY_KINDS = frozenset({
    "form",
    "cart",
    "payment_rejected",
    "payment_slip_printed",
    "payment_slip_expired",
    "purchase",
})


# Si la persona ya es cliente (E-297, get_customer_status_v1, migracion
# 20261103000700): el estado de cada producto y la fuente que la ata a la
# persona, en el orden de D2 (la etiqueta puesta a mano la suma el bridge).
CUSTOMER_STATUS_VALUES = frozenset({"cliente", "reembolsada", "contracargo"})
CUSTOMER_STATUS_SOURCES = frozenset({"link", "telefono", "mail"})


@dataclass(frozen=True)
class CustomerStatus:
    """Un producto que la persona compro (E-297).

    El funnel es el producto; las horas son las de la primera y la ultima
    compra vigente. Nada de email, telefono, nombre, transaccion ni payload.
    """

    funnel_ref: str
    status: str
    first_purchase_at: datetime
    last_purchase_at: datetime
    source: str


@dataclass(frozen=True)
class PersonActivity:
    """Una cosa que hizo un movil en un funnel en los ultimos 30 dias (2b).

    Solo la actividad y la hora: el funnel es el producto, y nada de email,
    nombre, transaccion ni payload.
    """

    activity: str
    occurred_at: datetime


@dataclass(frozen=True)
class PaymentSlipAdmissionResult:
    """Admision de un evento de la ficha (PURCHASE_BILLET_PRINTED o PURCHASE_EXPIRED)."""

    outcome: str
    webhook_event_id: str | None


PAYMENT_FAILURE_REFUSAL_KINDS = frozenset({"declined", "insufficient_funds", "not_a_refusal"})


@dataclass(frozen=True)
class PaymentFailureSendContext:
    """Lo que el primer toque del pago rechazado necesita para elegir su variante.

    ``refusal_kind`` es la regla de la base (``payment_failure_refusal_kind``),
    no se repite aca. ``other_coupon_*`` es el cupon vigente de la persona en
    otro caso del producto (B1-cupon), o None.
    """

    refusal_kind: str
    payment_failure_count: int
    latest_failed_at: datetime
    payment_type: str | None
    other_coupon_code: str | None
    other_coupon_expires_at: datetime | None


PAYMENT_FAILURE_FOLLOWUP_KINDS = frozenset({"second_touch", "last_touch"})
PAYMENT_FAILURE_FIRST_TOUCH_VARIANTS = frozenset({
    "coupon", "two_refusals", "insufficient_funds", "declined",
})


@dataclass(frozen=True)
class PaymentFailureFollowupContext:
    """Si el seguimiento del pago rechazado es B2 o Z, segun lo que llevo B1.

    ``followup_kind`` es la regla de la base
    (``get_payment_failure_followup_context_v1``): ``last_touch`` (Z) si el B1
    aceptado salio con cupon, ``second_touch`` (B2) si no, o si no quedo
    registro. ``first_touch_variant`` es la variante registrada, o None.
    """

    followup_kind: str
    first_touch_variant: str | None
    payment_failure_count: int


@dataclass(frozen=True)
class PaymentSlipSendContext:
    """Los hechos crudos de la ficha mas reciente del caso, para componer C1.

    Tal como los guardo la admision v2 (commercial_ally_payment_slip_details).
    La tienda, el vencimiento y el sufijo del boton los calcula
    ``bridge.payment_slip`` al componer.
    """

    webhook_event_id: str
    payment_type: str | None
    checkout_country_iso: str | None
    billet_url: str | None
    billet_barcode: str | None
    generated_at: datetime | None


@dataclass(frozen=True)
class CommercialAllyPostInboundDiscountPlan:
    """Durable outcome for one canonical post-inbound discount plan."""

    outcome: str
    recovery_case_id: str | None
    scheduled_action_id: str | None
    inbound_message_id: str | None


@dataclass(frozen=True)
class PrecheckoutAdmissionResult:
    """Atomic admission outcome for one provisional form submission.

    ``plan_outcome`` and ``plan_reason`` are set only by the admission that
    also plans the portable first contact
    (``admit_and_plan_portable_lead_precheckout``): ``planned``,
    ``not_planned`` or ``plan_failed`` with its reason code. Both stay ``None``
    for every other admission, and for a duplicate whose plan was never
    decided.
    """

    outcome: str
    submission_id: str
    purchase_intent_id: str
    plan_outcome: str | None = None
    plan_reason: str | None = None
    # Solo de ``admit_and_route_portable_lead_precheckout`` (flow-engine-v2 §25, E-252): quien se quedo
    # con el envio (``nativo`` o ``legado``) y lo que dijo cada flujo nativo de ``intencion``. ``None`` y
    # vacio en toda otra admision.
    route: str | None = None
    native_flows: tuple[PrecheckoutNativeFlowOutcome, ...] = ()


@dataclass(frozen=True)
class PrecheckoutNativeFlowOutcome:
    """Lo que un flujo nativo del formulario dijo de un envio: solo ids y codigos (§25)."""

    flow_id: str
    version: int | None
    outcome: str
    reason: str | None
    recovery_case_id: str | None


@dataclass(frozen=True)
class JohannaFunnelEventAdmissionResult:
    """Idempotent outcome for one sanitary browser funnel event."""

    outcome: str
    event_id: str


@dataclass(frozen=True)
class CommercialAllyDiscountPolicy:
    """Exact published discount policy resolved for one trigger."""

    policy_key: str
    policy_version: int
    trigger_kind: str
    discount_kind: str
    discount_value: Decimal
    currency: str | None
    coupon_reference: str
    offer_valid_for_seconds: int | None
    offer_expiration_mode: str
    presentation_stage: str
    template_key: str
    copy_version: str
    requires_inbound_reply_after_initial_template: bool
    coupon_delivery_mode: str
    urgency_copy_allowed: bool
    channel_provider: str
    delivery_mode: str
    template_language: str
    template_category: str | None
    coupon_template_component: str | None
    coupon_template_parameter_index: int | None
    valid_from: str
    valid_until: str | None
    release_requires_exact_trigger_set: bool

    def __post_init__(self) -> None:
        if not isinstance(self.policy_key, str) or not self.policy_key.strip():
            raise ValueError("invalid policy_key")
        if (
            isinstance(self.policy_version, bool)
            or not isinstance(self.policy_version, int)
            or self.policy_version <= 0
        ):
            raise ValueError("invalid policy_version")
        if self.trigger_kind not in {
            "payment_failure",
            "confirmed_cart_abandonment",
            "precheckout_without_purchase_signal",
        }:
            raise ValueError("invalid trigger_kind")
        if self.discount_kind not in {"percentage", "fixed_amount"}:
            raise ValueError("invalid discount_kind")
        if not isinstance(self.discount_value, Decimal):
            raise ValueError("invalid discount_value")
        if not self.discount_value.is_finite() or self.discount_value <= 0:
            raise ValueError("invalid discount_value")
        if self.discount_kind == "percentage":
            if self.discount_value > 100 or self.currency is not None:
                raise ValueError("invalid percentage discount")
        elif (
            not isinstance(self.currency, str)
            or len(self.currency) != 3
            or not self.currency.isalpha()
            or not self.currency.isupper()
        ):
            raise ValueError("invalid fixed discount currency")
        for field_name, value in (
            ("coupon_reference", self.coupon_reference),
            ("template_key", self.template_key),
            ("copy_version", self.copy_version),
            ("template_language", self.template_language),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"invalid {field_name}")
        for field_name, value in (
            ("template_category", self.template_category),
            ("coupon_template_component", self.coupon_template_component),
        ):
            if value is not None and (
                not isinstance(value, str) or not value.strip()
            ):
                raise ValueError(f"invalid {field_name}")
        if self.offer_expiration_mode == "indefinite":
            if self.offer_valid_for_seconds is not None:
                raise ValueError("invalid indefinite offer duration")
        elif self.offer_expiration_mode == "finite":
            if (
                isinstance(self.offer_valid_for_seconds, bool)
                or not isinstance(self.offer_valid_for_seconds, int)
                or self.offer_valid_for_seconds <= 0
            ):
                raise ValueError("invalid finite offer duration")
        else:
            raise ValueError("invalid offer_expiration_mode")
        if self.presentation_stage not in {"first_touch", "later_step"}:
            raise ValueError("invalid presentation_stage")
        if self.coupon_delivery_mode not in {"literal", "meta_template_variable"}:
            raise ValueError("invalid coupon_delivery_mode")
        if self.channel_provider not in {"evolution", "waba"}:
            raise ValueError("invalid channel_provider")
        if self.delivery_mode not in {"freeform", "approved_template"}:
            raise ValueError("invalid delivery_mode")
        for value in (
            self.requires_inbound_reply_after_initial_template,
            self.urgency_copy_allowed,
            self.release_requires_exact_trigger_set,
        ):
            if not isinstance(value, bool):
                raise ValueError("invalid boolean policy field")
        valid_from = self._parse_timestamp(self.valid_from, "valid_from")
        valid_until = (
            None
            if self.valid_until is None
            else self._parse_timestamp(self.valid_until, "valid_until")
        )
        if valid_until is not None and valid_until <= valid_from:
            raise ValueError("invalid policy availability window")
        if self.requires_inbound_reply_after_initial_template and (
            self.presentation_stage != "later_step"
        ):
            raise ValueError("invalid reply-gated presentation stage")
        if self.coupon_delivery_mode == "literal":
            if (
                self.coupon_template_component is not None
                or self.coupon_template_parameter_index is not None
            ):
                raise ValueError("invalid literal coupon transport")
        elif (
            self.channel_provider != "waba"
            or self.delivery_mode != "approved_template"
            or self.coupon_template_component not in {"body", "button"}
            or isinstance(self.coupon_template_parameter_index, bool)
            or not isinstance(self.coupon_template_parameter_index, int)
            or self.coupon_template_parameter_index <= 0
        ):
            raise ValueError("invalid Meta coupon transport")
        if self.release_requires_exact_trigger_set and (
            self.offer_expiration_mode != "indefinite"
            or not self.requires_inbound_reply_after_initial_template
            or self.coupon_delivery_mode != "meta_template_variable"
            or self.urgency_copy_allowed
            or self.channel_provider != "waba"
            or self.delivery_mode != "approved_template"
            or self.presentation_stage != "later_step"
            or self.template_category != "marketing"
        ):
            raise ValueError("invalid strict discount release semantics")

    @staticmethod
    def _parse_timestamp(value: object, field_name: str) -> datetime:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"invalid {field_name}")
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"invalid {field_name}") from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError(f"invalid {field_name}")
        return parsed


@dataclass(frozen=True)
class PrecheckoutFirstTouchStart:
    outcome: str
    command_id: str
    command_status: str
    target_phone: str
    buyer_name: str
    chatwoot_conversation_id: int
    template_name: str
    template_language: str
    template_category: str
    copy_version: str


@dataclass(frozen=True)
class PrecheckoutFirstTouchFinish:
    command_id: str
    command_status: str


@dataclass(frozen=True)
class JohannaAbandonmentOneShotStart:
    outcome: str
    command_id: str
    command_status: str
    target_phone: str
    buyer_name: str
    buyer_email: str
    product_name: str
    template_name: str
    template_language: str
    template_category: str
    copy_version: str


@dataclass(frozen=True)
class JohannaAbandonmentOneShotFinish:
    command_id: str
    command_status: str


@dataclass(frozen=True)
class InboundCommercialCaseAdmissionResult:
    """Canonical draft-only admission outcome for one Chatwoot conversation."""

    outcome: str
    commercial_case_id: str
    contact_id: str
    channel_identity_id: str
    conversation_id: str
    automation_status: str


@dataclass(frozen=True)
class HandoffNoteCheckoutLink:
    """El ultimo link aceptado de la persona, para la nota de la derivacion (F-034, D8)."""

    checkout_url_final: str
    source_kind: str
    accepted_at: datetime
    coupon_code: str | None


@dataclass(frozen=True)
class PurchaseAgentPauseLookup:
    """Las conversaciones del comprador con el agente, para pausarlas (E-100).

    ``outcome``: ``found`` (con hasta 5 conversaciones, la mas reciente
    primero), ``not_found`` o ``ambiguous`` (de mas de un numero de WhatsApp:
    no se pausa ninguna).
    """

    outcome: str
    conversation_ids: tuple[int, ...]


HANDOFF_NOTE_LINK_SOURCE_KINDS = frozenset(
    {"inbound_request", "precheckout_request", "recovery_first_touch"}
)


@dataclass(frozen=True)
class ConversationResumeResult:
    """Outcome of lifting a durable human pause on one conversation."""

    outcome: str
    conversation_id: str | None
    commercial_case_id: str | None
    resume_event_id: str | None

    @property
    def resumed(self) -> bool:
        return self.outcome in {"resumed", "replayed", "already_active"}


# Las salidas de resume_paused_conversation_by_operator_v1 (20261128200000,
# E-577): las de la vigente, a la que delega, mas not_paused.
CONVERSATION_RESUME_BY_OPERATOR_OUTCOMES = frozenset(
    {
        "resumed",
        "replayed",
        "already_active",
        "not_paused",
        "blocked_contact",
        "blocked_resume_limit",
        "blocked_pending_handoff",
        "not_found",
    }
)


# Las salidas de close_resolved_conversation_v1 (20261128300000, parte 3 de
# E-539).
CONVERSATION_CLOSE_OUTCOMES = frozenset(
    {
        "closed",
        "replayed",
        "already_closed",
        "not_paused",
        "not_found",
        "blocked_pending_projection",
    }
)


@dataclass(frozen=True)
class ConversationCloseResult:
    """Cierre de la conversacion del setter que Chatwoot resolvio (parte 3 de E-539)."""

    outcome: str
    conversation_id: str | None
    close_event_id: str | None

    @property
    def closed(self) -> bool:
        return self.outcome in {"closed", "replayed"}


@dataclass(frozen=True)
class HumanHandoffAttendance:
    """Resultado de marcar que una persona del equipo atendio la derivacion."""

    outcome: str
    attended_count: int
    commercial_case_id: str | None

    @property
    def settled(self) -> bool:
        """True cuando el caso existe, se haya marcado algo o no.

        'noop' no es un fallo: significa que no quedaba ninguna derivacion
        esperando, que es lo normal a partir del segundo mensaje del equipo.
        """
        return self.outcome in {"attended", "noop"}


@dataclass(frozen=True)
class AgentTurnProvenance:
    """Resultado de dejar anotado con que prompt contesto el agente."""

    outcome: str
    turn_id: str | None
    release_digest: str | None
    release_ordinal: int | None

    @property
    def settled(self) -> bool:
        """True cuando el turno quedo anotado, con release o sin el.

        'recorded_without_release' no es un fallo: significa que el registrador
        del perfil todavia no habia corrido cuando el agente contesto. Un turno
        sin procedencia es un dato --- queda contable en el indice parcial
        `agent_turn_provenance_without_release_idx` --- y no una perdida
        silenciosa.
        """
        return self.outcome in {"recorded", "recorded_without_release", "replayed"}

    @property
    def attributed(self) -> bool:
        return self.release_digest is not None


@dataclass(frozen=True)
class ConversationReactivationClaim:
    """Reserva de un envio de plantilla de reactivacion."""

    outcome: str
    reactivation_event_id: str | None
    conversation_id: str | None
    commercial_case_id: str | None

    @property
    def claimed(self) -> bool:
        return self.outcome == "claimed"


@dataclass(frozen=True)
class ConversationReactivationSettlement:
    """Cierre de una reserva con lo que el proveedor respondio."""

    outcome: str
    reactivation_event_id: str | None


# Los veredictos que pueden devolver claim_conversation_followup_v1 y su
# derivada portable, claim_portable_conversation_followup_v1 (el runtime con
# manifiesto). Los 'issuance_*' repiten el de la reserva del link
# (reserve_chatwoot_checkout_issuance_v2, o reserve_portable_checkout_issuance_v2
# en la portable) cuando la emision no quedo en 'reserved'.
# 'blocked_not_template_reply' lo devuelve solo la portable: la conversacion no
# es la respuesta a una plantilla nuestra (no fue adoptada) y el cupon no sale.
# 'blocked_native_flow' (20261101000200, P22-2 de M16) lo devuelve solo la
# portable: un silencio nativo del agente de la instancia, prendido o en cohorte
# con ese contacto, se quedo con la conversacion. Sin un silencio nativo no sale
# nunca. Los tres 'blocked_flow_*' y 'blocked_out_of_cohort' los devuelve solo
# la reserva nativa, claim_flow_engine_silence_v1 (la llama el barrido nativo,
# P22-3): el flujo no corre o no es de esta instancia, la version o su paso no
# son los que ejecuta el barrido, el contacto no esta en la cohorte, o la bolsa
# llego a su tope.
# 'blocked_after_last_touch' y 'blocked_pending_payment' (20261101000300, F-149 y
# F-150) los devuelven la portable y la nativa, despues de la compra: a esa
# persona le salio Z del carrito (cart_last_touch) en los ultimos 30 dias, o
# tiene una ficha de pago en efectivo vigente. Sin Z ni ficha no salen nunca.
FOLLOWUP_CLAIM_OUTCOMES = frozenset(
    {
        "claimed",
        "replayed",
        "not_found",
        "blocked_followup_limit",
        "blocked_pending_handoff",
        "blocked_conversation",
        "blocked_contact",
        "blocked_not_template_reply",
        "blocked_native_flow",
        "blocked_after_last_touch",
        "blocked_pending_payment",
        "blocked_flow_not_running",
        "blocked_flow_version",
        "blocked_out_of_cohort",
        "blocked_flow_cap",
        "purchase_already_approved",
        "issuance_invalid_request",
        "issuance_replay_conflict",
        "issuance_already_accepted",
        "issuance_delivery_unknown",
        "issuance_purchase_already_approved",
        "issuance_request_started_replay",
        "issuance_blocked_case",
        "issuance_blocked_scope",
        "issuance_missing_default_offer",
        "issuance_blocked_contact",
        "issuance_blocked_opt_out",
        "issuance_blocked_conversation",
        "issuance_blocked_identity",
        "issuance_missing",
    }
)


@dataclass(frozen=True)
class ConversationFollowupClaim:
    """Reserva de un seguimiento con cupon y el link que se emitio para el."""

    outcome: str
    followup_event_id: str | None
    checkout_issuance_id: str | None
    checkout_url_final: str | None
    sck_value: str | None

    @property
    def claimed(self) -> bool:
        return self.outcome == "claimed"


@dataclass(frozen=True)
class ConversationFollowupSettlement:
    """Cierre de una reserva de seguimiento con lo que Chatwoot respondio."""

    outcome: str
    followup_event_id: str | None


@dataclass(frozen=True)
class PaymentLinkCandidate:
    """Authoritative precheckout sequence eligible for a payment-link action."""

    outcome: str
    source_reevaluation_id: str | None
    purchase_intent_id: str | None
    source_submission_id: str | None
    sequence_origin_event_ulid: str | None
    canonical_checkout_url: str | None
    submitted_at: str | None


@dataclass(frozen=True)
class PaymentLinkSendReservation:
    """Durable request-start fence for one payment-link Chatwoot effect."""

    outcome: str
    send_command_id: str | None
    binding_id: str | None
    checkout_url_final: str | None
    tracking_field: str | None
    tracking_value: str | None


@dataclass(frozen=True)
class PaymentLinkSendFinalization:
    """Terminal state of one payment-link send command."""

    outcome: str
    send_command_id: str
    status: str


@dataclass(frozen=True)
class CheckoutIssuanceReservation:
    """Durable V2 checkout issuance prepared before a Chatwoot effect."""

    outcome: str
    issuance_id: str | None
    issuance_ulid: str | None
    purchase_intent_id: str | None
    source_kind: str | None
    checkout_url_final: str | None
    source_value: str | None
    sck_value: str | None


@dataclass(frozen=True)
class CheckoutIssuanceAuthorization:
    outcome: str
    issuance_id: str | None
    status: str | None


@dataclass(frozen=True)
class CheckoutIssuanceFinalization:
    outcome: str
    issuance_id: str
    status: str


@dataclass(frozen=True)
class CheckoutIssuancePurchaseAdmission:
    admission_outcome: str
    webhook_event_id: str
    correlation_outcome: str
    issuance_id: str | None
    purchase_intent_id: str | None
    commercial_case_id: str | None


@dataclass(frozen=True)
class CartRecoveryPlan:
    """Durable case, sequence, and next action created by PostgreSQL."""

    recovery_case_id: str
    followup_sequence_id: str
    scheduled_action_id: str
    created: bool


@dataclass(frozen=True)
class FlowEngineAdmission:
    """What ``admit_flow_engine_hotmart_v1`` answered for one cart.

    The case columns come with ``motor_arranco``, ``legado`` and
    ``legado_por_divergencia``; ``reason`` with ``motor_no_arranca`` and
    ``legado_rechazo``; the divergence with ``legado_por_divergencia`` (and
    with ``legado_rechazo`` when there was one).
    """

    outcome: str
    recovery_case_id: str | None
    created: bool | None
    reason: str | None
    divergence_id: str | None
    divergence_first: bool | None
    followup_sequence_id: str | None
    scheduled_action_id: str | None


@dataclass(frozen=True)
class FlowEngineStepContext:
    """The send of one engine step in the pinned version of its run."""

    flow_id: str
    version: int
    product_ref: str
    flow_key: str
    step_key: str
    send_ordinal: int
    template_name: str
    template_language: str
    # F4 (20261127300000): un texto fijo del paso es un TemplateLiteral, en su posicion.
    template_variables: tuple[str | TemplateLiteral, ...]
    template_button: dict[str, str] | None
    legacy_dispatch_ok: bool
    # El entra.permiso de la version fijada (20261028000200, E-161). None con una
    # base sin la migracion: el envio nativo sigue exigiendo utilidad.
    entry_permission: str | None = None
    # Las ramas de la cadena de un pago rechazado nativo, en el orden en que se
    # eligen (20261103000900, E-306, flow-engine-v2 §27). None sin la cadena, o
    # con una base sin la migracion.
    template_branches: tuple[FlowEngineNativeBranch, ...] | None = None


@dataclass(frozen=True)
class FlowEngineNativeBranch:
    """Una rama de la cadena del pago rechazado nativo: su condicion y su plantilla.

    ``datum`` y ``values`` son ``None`` en la ultima rama, el ``si_no`` final.
    """

    datum: str | None
    values: tuple[str, ...] | None
    template_name: str
    template_language: str
    template_variables: tuple[str | TemplateLiteral, ...]
    template_button: dict[str, str] | None


@dataclass(frozen=True)
class NativePaymentFailureData:
    """Los tres datos del recorrido de un pago rechazado nativo (flow-engine-v2 §27)."""

    tipo_de_rechazo: str
    rechazos: str
    descuento_previo: str
    refusal_count: int
    latest_failed_at: datetime

    def value_of(self, datum: str) -> str | None:
        return {"tipo_de_rechazo": self.tipo_de_rechazo, "rechazos": self.rechazos,
                "descuento_previo": self.descuento_previo}.get(datum)


# Los valores de cada dato (flow_definition.CONDITION_VALUES de los tres del pago rechazado).
NATIVE_PAYMENT_FAILURE_DATA_VALUES: dict[str, frozenset[str]] = {
    "tipo_de_rechazo": frozenset({"sin_saldo", "banco"}),
    "rechazos": frozenset({"uno", "varios"}),
    "descuento_previo": frozenset({"si", "no"}),
}
NATIVE_BRANCH_RECORD_OUTCOMES = frozenset({"recorded", "already_recorded"})


@dataclass(frozen=True)
class FlowEngineRoute:
    """Who runs one flow of the instance (contract flow-engine-v1, 7.4)."""

    product_ref: str
    flow_key: str
    executor: str
    legacy_kind: str
    legacy_scope_key: str | None
    generation: int
    flow_state: str


@dataclass(frozen=True)
class FlowEngineDivergence:
    """One row of flow_engine_divergences, without event ids."""

    divergence_id: str
    kind: str
    reason: str
    flow_key: str
    product_ref: str
    version: int | None
    count: int
    first_at: str
    last_at: str


@dataclass(frozen=True)
class FlowEngineDivergences:
    """A page of divergences and how many of the instance were not notified."""

    unnotified: int
    divergences: tuple[FlowEngineDivergence, ...]


# flow-engine-v2 (el bridge del motor nativo, E-065): los estados de un flujo
# nativo que la lectura devuelve, y los que el bridge cuenta como prendidos.
_FLOW_ENGINE_NATIVE_STATES = frozenset({"prendido", "pausado", "cohorte"})
FLOW_ENGINE_NATIVE_ON_STATES = frozenset({"prendido", "cohorte"})
FLOW_ENGINE_NATIVE_OUTCOMES = frozenset({"motor_arranco", "motor_no_arranca", "sin_flujo"})
_FLOW_ENGINE_REJECTION_PHASES = frozenset({"admision", "despacho"})


@dataclass(frozen=True)
class FlowEngineNativeFlow:
    """One native flow of the instance that is not off (flow-engine-v2)."""

    flow_id: str
    product_ref: str
    flow_key: str
    state: str
    active_version: int | None
    trigger: str | None


@dataclass(frozen=True)
class FlowEngineNativeSilence:
    """One native agent silence of the instance that runs (P22-3 de M16, E-269).

    The row of ``read_flow_engine_native_silences_v1`` (20261102000300): the
    flow, its active version with its sha256 and definition (what the native
    sweep executes and what its reservation checks), and, in ``cohorte``, the
    Chatwoot conversations of the cohort contacts (``None`` when ``prendido``:
    the whole inbox).
    """

    flow_id: str
    product_ref: str
    flow_key: str
    state: str
    active_version: int
    definition_sha256: str
    definition: dict[str, Any]
    cohort_conversation_ids: frozenset[int] | None


@dataclass(frozen=True)
class NativeSilenceRun:
    """The three arguments the native reservation adds to the portable one."""

    flow_id: str
    version: int
    definition_sha256: str


@dataclass(frozen=True)
class FlowEngineNativeQueuedEvent:
    """A purchase the native admission has not answered yet."""

    webhook_event_id: str
    attempts: int
    payload: dict[str, Any]


@dataclass(frozen=True)
class FlowEngineNativeQueue:
    pending: int
    events: tuple[FlowEngineNativeQueuedEvent, ...]


@dataclass(frozen=True)
class FlowEngineNativeAdmissionRow:
    """One row of ``admit_flow_engine_event_v1``: a flow, or sin_flujo."""

    flow_id: str | None
    outcome: str
    reason: str | None
    recovery_case_id: str | None
    scheduled_action_id: str | None
    created: bool | None


@dataclass(frozen=True)
class FlowEngineStartRejection:
    """MOT-002: the rejections of one flow, phase and reason, without event ids."""

    flow_id: str
    flow_key: str
    product_ref: str
    version: int | None
    phase: str
    reason: str
    count: int
    step: int
    notified_count: int
    first_at: str
    last_at: str


@dataclass(frozen=True)
class FlowEngineStartRejections:
    unnotified: int
    rejections: tuple[FlowEngineStartRejection, ...]


@dataclass(frozen=True)
class FlowEngineNativeStepTail:
    """What follows the send of a native step: the label and the note data."""

    flow_id: str
    version: int
    etiquetar: str | None
    producto: str | None
    momento: str | None
    # 20261222100000: todas las etiquetas del camino, en orden. Vacio en una base sin la migracion.
    etiquetas: tuple[str, ...] = ()


@dataclass(frozen=True)
class FlowEngineNativeCampaignOrigin:
    """Where a native run came from: its trigger, its offer and its landing (E-321).

    ``landing`` is the ``landing_ref`` of the real intent the run was opened with
    (the form the person filled), or None. Never a phone, mail or name.
    """

    disparador: str
    oferta: str | None
    landing: str | None


@dataclass(frozen=True)
class PilotBoundaryConfig:
    """Non-secret identity of one published pilot scope."""

    scope_key: str
    scope_version: int
    tenant_key: str
    channel_provider: str
    channel_account_ref: str


# pilot_scope_versions.audience_mode (migracion 20260930000300). Los dos modos
# con consentimiento usan la intencion del formulario como audiencia.
PILOT_SCOPE_AUDIENCE_MODES = frozenset(
    {"manual_cohort", "consented_intent_in_cohort", "consented_intent"}
)
PILOT_SCOPE_CONSENTED_AUDIENCE_MODES = frozenset(
    {"consented_intent_in_cohort", "consented_intent"}
)


@dataclass(frozen=True)
class PilotRuntimeStatus:
    configured: bool
    runtime_state: str | None
    runtime_generation: int | None
    reason_code: str


@dataclass(frozen=True)
class PurchaseCorrelationResult:
    """Authoritative outcome of applying one approved purchase."""

    outcome: str
    recovery_case_id: str | None
    matched_by: str | None


@dataclass(frozen=True)
class PurchaseIntentCorrelationResult:
    """Durable identity outcome for one Hotmart event and purchase intent."""

    outcome: str
    purchase_intent_id: str | None
    matched_by: str | None
    candidate_count: int
    manual_handoff_required: bool


@dataclass(frozen=True)
class HotmartAbandonmentReevaluationResult:
    """Terminal or replayed result of one durable abandonment timer."""

    reevaluation_id: str
    status: str
    outcome: str
    completed_at: str
    replayed: bool


@dataclass(frozen=True)
class PrecheckoutDelayedOneShotCommand:
    """Exact sender projection for one reserved delayed precheckout command."""

    command_id: str
    command_status: str
    target_phone: str
    buyer_name: str | None
    buyer_email: str | None
    product_name: str | None
    template_name: str
    template_language: str
    template_category: str
    copy_version: str
    send_authorized: bool
    authorization_reason: str | None


@dataclass(frozen=True)
class InboundOptOutResult:
    """Authoritative outcome of one canonical inbound opt-out."""

    outcome: str
    opt_out_event_id: str
    contact_id: str | None
    affected_cases: int
    affected_actions: int
    affected_attempts: int


@dataclass(frozen=True)
class OptOutProjectionClaim:
    opt_out_event_id: str
    chatwoot_account_id: int
    chatwoot_inbox_id: int
    chatwoot_conversation_id: int
    external_user_id: str
    lease_generation: int


@dataclass(frozen=True)
class HumanHandoffProjectionClaim:
    effect_id: str
    handoff_request_id: str
    effect_kind: str
    current_effect_status: str
    attempt_count: int
    lease_generation: int
    expected_team_id: int
    chatwoot_account_id: int
    chatwoot_inbox_id: int
    chatwoot_conversation_id: int
    external_user_id: str
    private_note_body: str
    idempotency_marker: str


@dataclass(frozen=True)
class HumanHandoffProjectionFinalization:
    effect_status: str
    handoff_status: str


@dataclass(frozen=True)
class HumanHandoffRequestResult:
    outcome: str
    handoff_request_id: str
    affected_actions: int
    affected_attempts: int


@dataclass(frozen=True)
class HumanHandoffProjectionStatus:
    pending_count: int
    retryable_count: int
    delivery_unknown_count: int
    conflict_count: int
    dead_letter_count: int


@dataclass(frozen=True)
class PrecheckoutDelayedFirstTouchReadiness:
    migration_tracking_complete: bool
    scope_configured: bool
    runtime_state: str | None
    runtime_generation: int | None
    timer_binding_enabled: bool
    timer_binding_generation: int | None
    first_touch_binding_enabled: bool
    due_count: int
    reserved_count: int
    request_started_count: int
    delivery_unknown_count: int
    reason_code: str


@dataclass(frozen=True)
class ScheduledAction:
    """An action atomically claimed by a dispatcher lease."""

    action_id: str
    recovery_case_id: str
    followup_sequence_id: str
    action_type: str
    status: str
    due_at: str
    expires_at: str
    expected_case_version: int
    policy_key: str
    policy_version: int
    step_key: str
    anchor_type: str
    anchor_subject_internal_id: str
    anchor_observed_at: str
    lease_owner: str
    lease_generation: int
    lease_expires_at: str
    idempotency_key: str


@dataclass(frozen=True)
class ChatwootAuthorityContext:
    """Fenced external identifiers required for a canonical Chatwoot read."""

    action_id: str
    action_type: str
    chatwoot_account_id: int | None
    external_conversation_id: int | None
    expected_inbox_id: int | None
    anchor_external_message_id: int | None


@dataclass(frozen=True)
class FollowupExecutionContext:
    """Minimal fenced commercial context used to prepare one proposal."""

    action_id: str
    action_type: str
    step_key: str
    recovery_case_id: str
    contact_id: str
    source_event_id: str
    buyer_name: str | None
    buyer_email: str | None
    buyer_phone: str | None
    product_name: str
    offer_code: str | None
    current_goal: str | None
    lead_stage: str
    # E-661 (20261117000500): el producto_ref del evento que abrio un caso
    # nativo de audiencia, que nace sin oferta. None en todo otro caso, o con
    # una base sin la migracion.
    audience_product_ref: str | None = None


# T6 (20261128400000): lo que contesta defer_registration_reminder_for_meta_health_v1.
REGISTRATION_REMINDER_HEALTH_OUTCOMES = frozenset({"diferido", "tarde", "no_es_recordatorio"})


@dataclass(frozen=True)
class ReevaluationDecision:
    """Authoritative result for one leased action."""

    action_id: str
    decision: str
    reason_code: str
    case_version: int
    sequence_revision: int


@dataclass(frozen=True)
class DeliveryAttempt:
    """A fenced outbound attempt reserved before an external request."""

    attempt_id: str
    action_id: str
    idempotency_key: str
    attempt_number: int
    channel: str
    mode: str
    phase: str
    lease_generation: int
    expected_case_version: int
    expected_sequence_revision: int


@dataclass(frozen=True)
class DeliveryFinalization:
    """Durable action projection returned after finalizing an effect attempt."""

    action_id: str
    status: str
    terminal_reason: str | None


@dataclass(frozen=True)
class ContactMatch:
    """Result of looking up a contact by email or phone."""

    contact_id: str
    full_name: str | None
    email: str | None
    phone: str | None
    contact_permission: str
    lifecycle_status: str
    matched_by: str  # "email" | "phone"


@dataclass(frozen=True)
class ConversationSummary:
    """Summary of an existing conversation for the agent."""

    conversation_id: str
    status: str
    automation_status: str
    human_takeover: bool
    last_message_direction: str | None
    last_inbound_at: str | None
    last_outbound_at: str | None
    paused_until: str | None


@dataclass(frozen=True)
class RecoveryCaseSummary:
    """Summary of an existing recovery case for the agent."""

    recovery_case_id: str
    status: str
    lead_stage: str
    current_goal: str | None
    product_name: str | None


@dataclass(frozen=True)
class ChannelIdentitySummary:
    """Summary of a channel identity for the agent."""

    channel_identity_id: str
    channel: str
    external_user_id: str | None
    identity_status: str


@dataclass(frozen=True)
class WhatsAppIdentityMatch:
    """An active WhatsApp identity found by a phone form or by its contact."""

    channel_identity_id: str
    contact_id: str
    external_user_id: str


@dataclass
class SituationReport:
    """Structured report built by the bridge for the agent.

    Contains all the information the agent needs to decide how to proceed,
    without giving the agent direct access to Supabase.
    """

    event_id: str
    event_type: str
    source: str
    buyer_name: str | None
    buyer_email: str | None
    buyer_phone: str | None
    product_name: str | None
    offer_code: str | None
    checkout_country_iso: str | None
    contact_id: str | None
    contact_match: ContactMatch | None
    identity_resolution_status: str
    identity_resolution_strategy: str | None
    conversations: list[ConversationSummary] = field(default_factory=list)
    recovery_cases: list[RecoveryCaseSummary] = field(default_factory=list)
    channel_identities: list[ChannelIdentitySummary] = field(default_factory=list)
    authoritative_context_complete: bool = False
    any_conversation_human_takeover: bool = False
    has_active_conversation: bool = False
    has_open_recovery_case: bool = False
    phone_available: bool = False
    contact_blocked: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-safe dict for the agent context."""
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "source": self.source,
            "buyer_name": self.buyer_name,
            "buyer_email": self.buyer_email,
            "buyer_phone": self.buyer_phone,
            "product_name": self.product_name,
            "offer_code": self.offer_code,
            "checkout_country_iso": self.checkout_country_iso,
            "contact_id": self.contact_id,
            "contact_match": (
                {
                    "matched_by": self.contact_match.matched_by,
                    "full_name": self.contact_match.full_name,
                    "email": self.contact_match.email,
                    "phone": self.contact_match.phone,
                    "contact_permission": self.contact_match.contact_permission,
                    "lifecycle_status": self.contact_match.lifecycle_status,
                }
                if self.contact_match is not None
                else None
            ),
            "identity_resolution_status": self.identity_resolution_status,
            "identity_resolution_strategy": self.identity_resolution_strategy,
            "conversations": [
                {
                    "conversation_id": c.conversation_id,
                    "status": c.status,
                    "automation_status": c.automation_status,
                    "human_takeover": c.human_takeover,
                    "last_message_direction": c.last_message_direction,
                    "last_inbound_at": c.last_inbound_at,
                    "last_outbound_at": c.last_outbound_at,
                    "paused_until": c.paused_until,
                }
                for c in self.conversations
            ],
            "recovery_cases": [
                {
                    "recovery_case_id": rc.recovery_case_id,
                    "status": rc.status,
                    "lead_stage": rc.lead_stage,
                    "current_goal": rc.current_goal,
                    "product_name": rc.product_name,
                }
                for rc in self.recovery_cases
            ],
            "channel_identities": [
                {
                    "channel_identity_id": ci.channel_identity_id,
                    "channel": ci.channel,
                    "external_user_id": ci.external_user_id,
                    "identity_status": ci.identity_status,
                }
                for ci in self.channel_identities
            ],
            "authoritative_context_complete": (
                self.authoritative_context_complete
            ),
            "any_conversation_human_takeover": (
                self.any_conversation_human_takeover
            ),
            "has_active_conversation": self.has_active_conversation,
            "has_open_recovery_case": self.has_open_recovery_case,
            "phone_available": self.phone_available,
            "contact_blocked": self.contact_blocked,
        }


_CONTACT_PERMISSIONS = {
    "unknown", "allowed", "opted_out", "blocked", "restricted",
}
_LIFECYCLE_STATUSES = {
    "lead", "qualified_lead", "opportunity", "customer", "nurture",
    "unqualified", "closed_lost", "do_not_contact",
}
_CONVERSATION_STATUSES = {
    "active", "awaiting_agent", "awaiting_contact", "snoozed",
    "paused_human", "completed", "closed", "blocked",
}
_AUTOMATION_STATUSES = {
    "enabled", "draft_only", "paused", "disabled", "restricted", "error",
}
_RECOVERY_CASE_STATUSES = {
    "grace_period", "active", "paused", "won", "sequence_exhausted",
    "lost", "cancelled", "unreachable", "error",
}
_LEAD_STAGES = {
    "new", "discovery", "qualifying", "qualified", "solution_presented",
    "proposal_pending", "objection_handling", "booking_pending", "booked",
    "nurture", "won", "lost", "unqualified",
}
_CHANNELS = {"instagram", "whatsapp", "email", "sms", "other"}
_IDENTITY_STATUSES = {"active", "unreachable", "blocked", "unknown"}


def _parse_correlation_recommendation(
    value: object, *, operation: str
) -> CorrelationRecommendation:
    if not isinstance(value, dict) or set(value) != {
        "recommendation_ref",
        "candidate_id",
        "candidate_label",
        "evidence",
        "evidence_fingerprint",
        "model_name",
        "prompt_version",
    }:
        raise SupabaseError(f"{operation}_invalid")
    evidence_value = value.get("evidence")
    if not isinstance(evidence_value, list):
        raise SupabaseError(f"{operation}_invalid")
    try:
        evidence = tuple(
            CorrelationRecommendationEvidence(**item)
            for item in evidence_value
            if isinstance(item, dict) and set(item) == {"kind", "value"}
        )
        if len(evidence) != len(evidence_value):
            raise ValueError("invalid_recommendation_evidence")
        return CorrelationRecommendation(
            recommendation_ref=_required_uuid(
                value, "recommendation_ref", operation=operation
            ),
            candidate_id=_required_uuid(value, "candidate_id", operation=operation),
            candidate_label=_required_string(
                value, "candidate_label", operation=operation
            ),
            evidence=evidence,
            evidence_fingerprint=_required_string(
                value, "evidence_fingerprint", operation=operation
            ),
            model_name=_required_string(value, "model_name", operation=operation),
            prompt_version=_required_string(
                value, "prompt_version", operation=operation
            ),
        )
    except (TypeError, ValueError) as exc:
        raise SupabaseError(f"{operation}_invalid") from exc


_DETERMINISTIC_SQLSTATE_CLASS = "22"


def _deterministic_rejection(response: httpx.Response) -> str | None:
    """Return the rejection reason when PostgREST reports a data exception.

    SQLSTATE class 22 (data exception) means the request is invalid for the
    contract it was sent to, so replaying it unchanged can never succeed. It is
    classified by CLASS and not by an enumerated list of messages: a rejection
    added to the schema later is covered without editing this file. A guard
    that enumerates names is blind to whatever is added after it was written.
    """
    if not 400 <= response.status_code < 500:
        return None
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    sqlstate = body.get("code")
    if not isinstance(sqlstate, str):
        return None
    if not sqlstate.startswith(_DETERMINISTIC_SQLSTATE_CLASS):
        return None
    message = body.get("message")
    if isinstance(message, str) and message.strip():
        return message.strip()
    return sqlstate


# The two conflicts the inbound admission raises on purpose outside SQLSTATE
# class 22. A bare 23505 (a unique index hit by a race) is not one of them: it
# can succeed on a retry.
_INBOUND_ADMISSION_CONFLICTS = frozenset(
    {
        ("21000", "inbound_external_conversation_ownership_ambiguous"),
        ("23505", "inbound_external_conversation_owned_by_another_identity"),
    }
)
_INBOUND_ADMISSION_REJECTION_REASON = re.compile(r"[a-z][a-z0-9_]{0,79}")


def _inbound_admission_rejection(response: httpx.Response) -> str | None:
    """Return why the inbound admission can never pass unchanged, or None.

    The admission rejects a conversation it cannot own with a data exception
    (``inbound_canonical_conversation_conflict``: the conversation exists and
    is not a draft-only inbound one, which is how a recovery template leaves
    it) or with one of two named conflicts (the conversation belongs to another
    identity). Replaying the same message never changes that. Only a reason
    with the shape of a code is returned.
    """
    reason = _deterministic_rejection(response)
    if reason is None:
        try:
            body = response.json()
        except ValueError:
            return None
        if not isinstance(body, dict):
            return None
        if (body.get("code"), body.get("message")) not in _INBOUND_ADMISSION_CONFLICTS:
            return None
        reason = str(body["message"])
    if _INBOUND_ADMISSION_REJECTION_REASON.fullmatch(reason) is None:
        return None
    return reason


def _inbound_commercial_case_admission_result(
    response: httpx.Response,
) -> InboundCommercialCaseAdmissionResult:
    """Parse the answer of either inbound admission RPC (v2 or portable)."""
    operation = "inbound_commercial_case_admission"
    if response.status_code != 200:
        # Same text as always; a rejection that cannot pass unchanged also
        # carries its reason, so the caller can tell it from an outage.
        rejection = _inbound_admission_rejection(response)
        if rejection is not None:
            raise SupabasePermanentError(
                "inbound_commercial_case_admission_failed: "
                f"HTTP {response.status_code}",
                reason=rejection,
            )
        raise SupabaseError(
            f"inbound_commercial_case_admission_failed: HTTP {response.status_code}"
        )
    rows = _response_rows(response, operation=operation)
    if len(rows) != 1:
        raise SupabaseError("inbound_commercial_case_admission_invalid_shape")
    row = rows[0]
    outcome = row.get("outcome")
    if outcome not in {
        "created",
        "already_exists",
        "evidence_conflict",
        "blocked",
    }:
        raise SupabaseError("inbound_commercial_case_admission_invalid_outcome")
    automation_status = row.get("automation_status")
    if automation_status not in {"draft_only", "disabled"}:
        raise SupabaseError("inbound_commercial_case_admission_not_draft_only")
    if outcome == "blocked" and automation_status != "disabled":
        raise SupabaseError("inbound_commercial_case_admission_blocked_state_invalid")
    if outcome != "blocked" and automation_status != "draft_only":
        raise SupabaseError("inbound_commercial_case_admission_replyable_state_invalid")
    return InboundCommercialCaseAdmissionResult(
        outcome=outcome,
        commercial_case_id=_required_string(
            row, "commercial_case_id", operation=operation
        ),
        contact_id=_required_string(row, "contact_id", operation=operation),
        channel_identity_id=_required_string(
            row, "channel_identity_id", operation=operation
        ),
        conversation_id=_required_string(
            row, "conversation_id", operation=operation
        ),
        automation_status=automation_status,
    )


class AutomationExpertResponseTooLarge(SupabaseError):
    """Una lectura del Automation Expert paso su tope (54000 en la funcion)."""


def _automation_expert_value(response: httpx.Response, *, operation: str) -> Any:
    """El valor suelto que devuelve una lectura del Automation Expert (returns jsonb).

    PostgREST devuelve el valor de una funcion escalar tal cual. Otro estado u
    otra forma falla cerrado, y el error dice solo la operacion y el codigo
    HTTP, nunca el cuerpo.
    """
    if response.status_code != 200:
        # Del cuerpo de error solo se mira el SQLSTATE, que es un codigo fijo.
        try:
            error_code = response.json().get("code")
        except (ValueError, AttributeError):
            error_code = None
        if error_code == "54000":
            raise AutomationExpertResponseTooLarge(f"{operation}_too_large")
        raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
    try:
        payload = response.json()
    except ValueError as exc:
        raise SupabaseError(f"{operation}_invalid_json") from exc
    if payload is not None and not isinstance(payload, dict):
        raise SupabaseError(f"{operation}_invalid_shape")
    return payload


# A gateway that did not reach the base, or a SQLSTATE of a call that did not
# finish (statement or lock timeout, serialization, deadlock, connection):
# nothing about the event is known. Any other error of the function (PostgREST
# answers a raise with HTTP 500 too) is an answer, and marks the event failed
# as today.
_FLOW_ENGINE_TRANSIENT_STATUS = frozenset({502, 503, 504})
_FLOW_ENGINE_TRANSIENT_SQLSTATES = frozenset({
    "57014", "55P03", "40001", "40P01", "53300", "57P01", "08000", "08003", "08006",
})


def _flow_engine_transient_response(response: httpx.Response) -> bool:
    if response.status_code in _FLOW_ENGINE_TRANSIENT_STATUS:
        return True
    if response.status_code < 500:
        return False
    try:
        body = response.json()
    except ValueError:
        return False
    return isinstance(body, dict) and body.get("code") in _FLOW_ENGINE_TRANSIENT_SQLSTATES


def _flow_engine_admission(row: dict[str, Any]) -> FlowEngineAdmission:
    """Check one admission row against the contract, or fail as committed."""
    operation = "admit_flow_engine_hotmart_v1"

    def invalid() -> SupabaseCommittedResponseError:
        return SupabaseCommittedResponseError(f"{operation}_invalid_row")

    outcome = row.get("outcome")
    if outcome not in FLOW_ENGINE_ADMISSION_OUTCOMES:
        raise invalid()

    def optional_string(key: str) -> str | None:
        value = row.get(key)
        if value is not None and (not isinstance(value, str) or not value):
            raise invalid()
        return value

    def optional_bool(key: str) -> bool | None:
        value = row.get(key)
        if value is not None and not isinstance(value, bool):
            raise invalid()
        return value

    admission = FlowEngineAdmission(
        outcome=outcome,
        recovery_case_id=optional_string("recovery_case_id"),
        created=optional_bool("created"),
        reason=optional_string("reason"),
        divergence_id=optional_string("divergence_id"),
        divergence_first=optional_bool("divergence_first"),
        followup_sequence_id=optional_string("followup_sequence_id"),
        scheduled_action_id=optional_string("scheduled_action_id"),
    )
    planned = outcome in {"motor_arranco", "legado", "legado_por_divergencia"}
    case_columns = (
        admission.recovery_case_id,
        admission.followup_sequence_id,
        admission.scheduled_action_id,
        admission.created,
    )
    if planned and any(value is None for value in case_columns):
        raise invalid()
    if not planned and any(value is not None for value in case_columns):
        raise invalid()
    if planned and admission.reason is not None:
        raise invalid()
    if not planned and (
        admission.reason is None
        or _FLOW_ENGINE_ADMISSION_REASON.fullmatch(admission.reason) is None
    ):
        raise invalid()
    # legado_por_divergencia may come without its row: when the route is no
    # longer found after the rollback of the engine path, the function plans
    # the legacy without writing a divergence. The case is planned either way.
    if (admission.divergence_id is None) != (admission.divergence_first is None):
        raise invalid()
    return admission


def _response_rows(
    response: httpx.Response,
    *,
    operation: str,
) -> list[dict[str, Any]]:
    """Parse an authoritative PostgREST list response or fail closed."""
    try:
        payload = response.json()
    except ValueError as exc:
        raise SupabaseError(f"{operation}_invalid_json") from exc
    if not isinstance(payload, list) or any(
        not isinstance(row, dict) for row in payload
    ):
        raise SupabaseError(f"{operation}_invalid_shape")
    return payload


_COMMITTED_HANDOFF_OPERATIONS = {
    "claim_human_handoff_projection_effects",
    "request_inbound_human_handoff",
    "request_human_handoff",
    "finalize_human_handoff_projection_effect",
}


def _invalid_row_error(operation: str) -> SupabaseError:
    error_type = (
        SupabaseCommittedResponseError
        if operation in _COMMITTED_HANDOFF_OPERATIONS
        else SupabaseError
    )
    return error_type(f"{operation}_invalid_row")


def _committed_response_rows(
    response: httpx.Response, *, operation: str
) -> list[dict[str, Any]]:
    try:
        return _response_rows(response, operation=operation)
    except SupabaseError as exc:
        raise SupabaseCommittedResponseError(
            f"{operation}_committed_response_invalid"
        ) from exc


def _required_string(
    row: dict[str, Any],
    key: str,
    *,
    operation: str,
) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value:
        raise _invalid_row_error(operation)
    return value


def _required_enum(
    row: dict[str, Any],
    key: str,
    allowed: set[str],
    *,
    operation: str,
) -> str:
    value = _required_string(row, key, operation=operation)
    if value not in allowed:
        raise _invalid_row_error(operation)
    return value


def _optional_string(
    row: dict[str, Any],
    key: str,
    *,
    operation: str,
) -> str | None:
    value = row.get(key)
    if value is not None and not isinstance(value, str):
        raise _invalid_row_error(operation)
    return value


def _optional_enum(
    row: dict[str, Any],
    key: str,
    allowed: set[str],
    *,
    operation: str,
) -> str | None:
    value = _optional_string(row, key, operation=operation)
    if value is not None and value not in allowed:
        raise _invalid_row_error(operation)
    return value


def _required_int(
    row: dict[str, Any],
    key: str,
    *,
    operation: str,
) -> int:
    value = row.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise _invalid_row_error(operation)
    return value


def _required_bool(
    row: dict[str, Any], key: str, *, operation: str
) -> bool:
    value = row.get(key)
    if not isinstance(value, bool):
        raise _invalid_row_error(operation)
    return value


def _required_positive_int(
    row: dict[str, Any], key: str, *, operation: str
) -> int:
    value = _required_int(row, key, operation=operation)
    if value < 1:
        raise _invalid_row_error(operation)
    return value


def _required_nonnegative_int(
    row: dict[str, Any], key: str, *, operation: str
) -> int:
    value = _required_int(row, key, operation=operation)
    if value < 0:
        raise _invalid_row_error(operation)
    return value


def _required_uuid(
    row: dict[str, Any], key: str, *, operation: str
) -> str:
    value = _required_string(row, key, operation=operation)
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError) as exc:
        raise _invalid_row_error(operation) from exc
    return str(parsed)


def _optional_positive_int(
    row: dict[str, Any], key: str, *, operation: str
) -> int | None:
    value = row.get(key)
    if value is None:
        return None
    if isinstance(value, str) and value.isdigit():
        value = int(value)
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise _invalid_row_error(operation)
    return value


def _optional_chatwoot_account_id(
    row: dict[str, Any], key: str, *, operation: str
) -> int | None:
    value = row.get(key)
    if isinstance(value, str) and value.startswith("chatwoot:"):
        value = value.removeprefix("chatwoot:")
    return _optional_positive_int({key: value}, key, operation=operation)


# ── Recovery coupons (migracion 20261018000100) ─────────────────────

RECOVERY_COUPON_CLAIMABLE_STATUSES = frozenset(
    {"reserved", "create_unknown", "created"}
)
RECOVERY_COUPON_SETTLE_STATUSES = frozenset(
    {"request_started", "created", "valid", "create_unknown", "create_failed"}
)
RECOVERY_COUPON_STATUSES = frozenset(
    {
        "reserved",
        "request_started",
        "created",
        "valid",
        "create_failed",
        "create_unknown",
        "redeemed",
        "expired",
    }
)
_RECOVERY_COUPON_CODE_RE = re.compile(r"[A-Z0-9]{8,25}")
# Los rechazos de settle_recovery_coupon_v1 que ningun reintento cambia.
_RECOVERY_COUPON_SETTLE_REJECTIONS = frozenset(
    {
        "recovery_coupon_lease_not_held",
        "recovery_coupon_invalid_transition",
        "recovery_coupon_terminal_status",
        "recovery_coupon_not_found",
        "recovery_coupon_hotmart_window_required",
        "invalid_recovery_coupon_settle_input",
    }
)


@dataclass(frozen=True)
class RecoveryCouponClaim:
    """Una fila de recovery_coupons reclamada con lease por el worker."""

    coupon_id: str
    recovery_case_id: str
    code: str
    status: str
    external_product_id: str
    expires_at: datetime
    attempt_count: int


@dataclass(frozen=True)
class RecoveryCouponSettlement:
    coupon_id: str
    status: str
    applied: bool


@dataclass(frozen=True)
class RecoveryCouponForCase:
    coupon_id: str
    code: str
    status: str
    expires_at: datetime
    verified_at: datetime | None


@dataclass(frozen=True)
class FlowEngineNativeStepCoupon:
    """El cupon propio que declara un paso nativo (E-483, C2, 20261112210500).

    ``ordinal`` sale de la politica del paso (1 o 2). ``coupon`` es ``None`` mientras el trabajador del
    cupon no lo sembro.
    """

    ordinal: int
    coupon: RecoveryCouponForCase | None


# E-267 (20261102000100): el cupon personal que el agente puede nombrar en su
# turno. ``valid``: uno que la persona ya recibio en un mensaje nuestro y no
# vencio (code, discount, expires_at y ordinal). ``renewal_in_progress``: pidio
# la renovacion (boton o respuesta) y Z todavia no salio (sin codigo).
RECOVERY_COUPON_TURN_STATES = frozenset({"valid", "renewal_in_progress"})


@dataclass(frozen=True)
class RecoveryCouponForConversation:
    state: str
    code: str | None
    discount: Decimal | None
    expires_at: datetime | None
    ordinal: int


# Lo que contesta la renovacion por respuesta escrita (20261102000100): las de
# la renovacion del boton mas reply_before_last_touch (el mensaje contestaba a
# A1, no a A2: Z nacio despues).
CART_RENEWAL_BY_REPLY_OUTCOMES = frozenset({
    "advanced", "already_requested", "no_pending_last_touch", "reply_before_last_touch",
})


RECOVERY_CHECKOUT_RESERVE_OUTCOMES = frozenset({
    "reserved", "request_started_replay", "already_accepted", "delivery_unknown",
    "blocked_attempt", "blocked_case", "blocked_contact", "blocked_identity",
    "blocked_binding", "missing_offer", "purchase_already_approved",
})
RECOVERY_CHECKOUT_AUTHORIZE_OUTCOMES = frozenset({
    "request_started", "request_started_replay", "already_accepted",
    "delivery_unknown", "blocked_attempt", "blocked_case", "blocked_contact",
    "blocked_identity", "blocked_intent", "blocked_opt_out", "invalid_request",
    "purchase_already_approved",
})


@dataclass(frozen=True)
class RecoveryCheckoutReservation:
    """The A1 link of a cart case (``reserve_recovery_checkout_issuance_v1``).

    Only ``reserved`` carries the issuance and its URL. Every other outcome
    leaves the three fields ``None``: a block says why the link was not
    issued, and a replay (``request_started_replay``, ``already_accepted``,
    ``delivery_unknown``) says this attempt already used its link, so it is
    never sent twice.
    """

    outcome: str
    issuance_id: str | None
    checkout_url_final: str | None
    sck_value: str | None


@dataclass(frozen=True)
class RecoveryCheckoutAuthorization:
    outcome: str
    issuance_id: str | None
    status: str | None


def _required_aware_timestamp(
    row: dict[str, Any], key: str, *, operation: str
) -> datetime:
    value = _required_string(row, key, operation=operation)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise _invalid_row_error(operation) from exc
    if parsed.tzinfo is None:
        raise _invalid_row_error(operation)
    return parsed


def _recovery_coupon_rejection(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    message = body.get("message")
    if message in _RECOVERY_COUPON_SETTLE_REJECTIONS:
        return str(message)
    return None


# ── Rechazos de Meta (meta-delivery-rejections-v1, E-284) ─────────────

META_DELIVERY_TOUCH_KINDS = frozenset({
    "first_touch", "first_touch_retry", "purchase_welcome",
    "followup", "reactivation", "coupon_followup",
})
META_DELIVERY_RECORD_OUTCOMES = frozenset({"recorded", "replayed"})
META_DELIVERY_RETRY_STATUSES = frozenset({"none", "claimed", "sent", "failed", "blocked"})
META_DELIVERY_UNREACHABLE_OUTCOMES = frozenset({"case_closed", "case_already_closed", "no_case"})
# Lo que puede contestar claim_meta_first_touch_retry_v1: claimed reserva; el
# resto no manda nada (los blocked_* y purchase_already_approved ya quedaron
# escritos en la base como blocked, para siempre).
META_FIRST_TOUCH_RETRY_CLAIM_OUTCOMES = frozenset({
    "claimed", "not_found", "not_eligible", "already_attempted", "too_early",
    "blocked_too_late", "blocked_conversation", "blocked_pending_handoff",
    "blocked_contact", "blocked_opt_out", "purchase_already_approved",
    "blocked_case_closed",
})


@dataclass(frozen=True)
class MetaDeliveryRejectionRecord:
    """Lo que la base hizo con un mensaje que Meta rechazo."""

    outcome: str
    rejection_id: str
    retry_status: str
    unreachable_outcome: str | None
    needs_team_notice: bool


@dataclass(frozen=True)
class DueMetaFirstTouchRetry:
    """Un primer contacto con 131049 de entre 24 h y el techo, sin reintento."""

    rejection_id: str
    external_conversation_id: int
    chatwoot_message_id: int


@dataclass(frozen=True)
class MetaFirstTouchRetryClaim:
    outcome: str
    rejection_id: str | None


# ── El rechazo de la cuenta (meta-account-hold-retry-v1, E-348) ───────

META_ACCOUNT_HOLD_OUTCOMES = frozenset({
    "held", "replayed", "not_eligible", "not_found", "too_late", "not_enabled", "before_enabled",
})
META_ACCOUNT_HOLD_REQUEUE_OUTCOMES = frozenset({"requeued", "exhausted", "expired", "not_found"})
# Lo que puede contestar claim_meta_account_hold_retry_v1: claimed reserva; el
# resto no manda nada (los blocked_* y purchase_already_approved quedan
# escritos en la base como blocked).
META_ACCOUNT_HOLD_CLAIM_OUTCOMES = frozenset({
    "claimed", "not_found", "not_released", "account_down_again",
    "blocked_too_late", "blocked_conversation", "blocked_pending_handoff",
    "blocked_contact", "blocked_opt_out", "purchase_already_approved",
    "blocked_case_closed", "blocked_same_person", "blocked_newer_contact",
    "newer_contact_pending",
})


@dataclass(frozen=True)
class MetaAccountHoldRelease:
    """Lo que hizo la senal pasiva en la bandeja: liberadas, vencidas, en espera."""

    released: int
    expired: int
    waiting: int
    held_back: int = 0


@dataclass(frozen=True)
class DueMetaAccountHoldRetry:
    """Un primer contacto rechazado por la cuenta que la senal ya libero."""

    rejection_id: str
    external_conversation_id: int
    chatwoot_message_id: int
    attempts: int


@dataclass(frozen=True)
class MetaAccountHoldClaim:
    outcome: str
    rejection_id: str | None
    attempts: int


# ── Client ───────────────────────────────────────────────────────────


class SupabaseClient:
    """REST (PostgREST) client for Supabase — read and write side."""

    def __init__(
        self,
        *,
        base_url: str,
        service_role_key: str,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._service_role_key = service_role_key
        self._transport = transport
        self._timeout_seconds = timeout_seconds

    def _headers(self, *, prefer: str | None = None) -> dict[str, str]:
        headers = {
            "apikey": self._service_role_key,
            "Authorization": f"Bearer {self._service_role_key}",
            "Content-Type": "application/json",
        }
        if prefer:
            headers["Prefer"] = prefer
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, str] | None = None,
        content: str | None = None,
        prefer: str | None = None,
    ) -> httpx.Response:
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url,
                headers=self._headers(prefer=prefer),
                transport=self._transport,
                timeout=self._timeout_seconds,
            ) as client:
                return await client.request(
                    method, path, params=params, content=content
                )
        except httpx.HTTPError as exc:
            raise SupabaseError(f"supabase_request_failed: {method} {path}") from exc

    async def resolve_commercial_ally_runtime_binding(
        self,
        expected: CommercialAllyConfig,
    ) -> CommercialAllyConfig:
        """Resolve and verify the exact active durable binding for this runtime."""

        operation = "commercial_ally_runtime_binding_resolve"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/resolve_commercial_ally_runtime_binding",
            content=json.dumps(
                {
                    "p_tenant_ref": expected.tenant_ref,
                    "p_funnel_ref": expected.funnel_ref,
                    "p_binding_version": expected.binding_version,
                }
            ),
        )
        rows = _response_rows(response, operation=operation)
        if response.status_code != 200 or len(rows) != 1:
            raise SupabaseError(f"{operation}_not_active")
        row = rows[0]
        if not isinstance(row, dict) or row.get("status") != "active":
            raise SupabaseError(f"{operation}_invalid_row")
        try:
            resolved = CommercialAllyConfig.from_binding_row(row)
        except ValueError as exc:
            raise SupabaseError(f"{operation}_invalid_row") from exc
        if resolved != expected:
            raise SupabaseError(f"{operation}_config_drift")
        return resolved

    async def resolve_commercial_ally_runtime_binding_v2(
        self,
        expected: CommercialAllyConfig,
    ) -> tuple[CommercialAllyConfig, tuple[OfferLanding, ...]]:
        """El binding y sus ofertas sumadas publicadas, en una lectura (G1-06 E3).

        Solo con ``AGENT_OFFER_ADDITIONS_ENABLED``. Lo esperado es el manifiesto
        (``expected`` sin su capa) mas las sumadas que el manifiesto no declara,
        y se compara con la fila igual que la v1. Devuelve la fila y esas
        sumadas, que el bridge deja en la capa. Los mismos errores que la v1.
        """

        operation = "commercial_ally_runtime_binding_resolve"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/resolve_commercial_ally_runtime_binding_v2",
            content=json.dumps(
                {
                    "p_tenant_ref": expected.tenant_ref,
                    "p_funnel_ref": expected.funnel_ref,
                    "p_binding_version": expected.binding_version,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_not_active")
        try:
            payload = response.json()
        except ValueError as exc:
            raise SupabaseError(f"{operation}_invalid_json") from exc
        if not isinstance(payload, dict):
            raise SupabaseError(f"{operation}_invalid_shape")
        row = payload.get("binding")
        if row is None:
            raise SupabaseError(f"{operation}_not_active")
        if not isinstance(row, dict) or row.get("status") != "active":
            raise SupabaseError(f"{operation}_invalid_row")
        try:
            resolved = CommercialAllyConfig.from_binding_row(row)
            additions = offer_overlay.parse_additions(payload.get("sumadas"))
            wanted, added = offer_overlay.expected_with_additions(expected, additions)
        except ValueError as exc:
            raise SupabaseError(f"{operation}_invalid_row") from exc
        if resolved != wanted:
            raise SupabaseError(f"{operation}_config_drift")
        return resolved, added

    async def resolve_commercial_ally_discount_policy(
        self,
        *,
        tenant_ref: str,
        funnel_ref: str,
        binding_version: int,
        trigger_kind: str,
        expected_policy_key: str,
        expected_policy_version: int,
    ) -> CommercialAllyDiscountPolicy:
        """Resolve one exact active, published discount policy."""

        operation = "discount_policy_resolve"
        if (
            type(binding_version) is not int
            or binding_version < 1
            or type(expected_policy_version) is not int
            or expected_policy_version < 1
            or any(
                not isinstance(value, str) or not value.strip()
                for value in (
                    tenant_ref,
                    funnel_ref,
                    trigger_kind,
                    expected_policy_key,
                )
            )
        ):
            raise SupabaseError(f"{operation}_invalid_request")
        response = await self._request(
            "POST",
            "/rest/v1/rpc/resolve_commercial_ally_discount_policy",
            content=json.dumps({
                "p_tenant_ref": tenant_ref,
                "p_funnel_ref": funnel_ref,
                "p_binding_version": binding_version,
                "p_trigger_kind": trigger_kind,
            }),
        )
        rows = _response_rows(response, operation=operation)
        if response.status_code != 200 or len(rows) != 1:
            raise SupabaseError(f"{operation}_not_published")
        row = rows[0]
        expected_fields = {item.name for item in fields(CommercialAllyDiscountPolicy)}
        if set(row) != expected_fields:
            raise SupabaseError(f"{operation}_invalid_row")
        values = dict(row)
        try:
            raw_discount = values["discount_value"]
            if isinstance(raw_discount, bool) or not isinstance(
                raw_discount, (str, int, float)
            ):
                raise ValueError
            values["discount_value"] = Decimal(str(raw_discount))
            policy = CommercialAllyDiscountPolicy(**values)
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise SupabaseError(f"{operation}_invalid_row") from exc
        if (
            policy.policy_key != expected_policy_key
            or policy.policy_version != expected_policy_version
            or policy.trigger_kind != trigger_kind
        ):
            raise SupabaseError(f"{operation}_config_drift")
        return policy

    # ── Webhook event persistence ──────────────────────────────────

    async def admit_johanna_funnel_event(
        self,
        *,
        version: str,
        event_id: str,
        event_type: str,
        occurred_at: str,
        anonymous_session_id: str,
        landing_ref: str,
        offer_ref: str,
        utm_source: str | None,
        utm_medium: str | None,
        utm_campaign: str | None,
        utm_content: str | None,
        utm_term: str | None,
    ) -> JohannaFunnelEventAdmissionResult:
        operation = "johanna_funnel_event_admission"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/admit_johanna_funnel_event_v1",
            content=json.dumps({
                "p_version": version,
                "p_event_id": event_id,
                "p_event_type": event_type,
                "p_occurred_at": occurred_at,
                "p_anonymous_session_id": anonymous_session_id,
                "p_landing_ref": landing_ref,
                "p_offer_ref": offer_ref,
                "p_utm_source": utm_source,
                "p_utm_medium": utm_medium,
                "p_utm_campaign": utm_campaign,
                "p_utm_content": utm_content,
                "p_utm_term": utm_term,
            }),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_row")
        row = rows[0]
        if (
            set(row) != {"outcome", "event_id"}
            or row.get("outcome")
            not in {"inserted", "duplicate", "semantic_conflict"}
            or row.get("event_id") != event_id
        ):
            raise SupabaseError(f"{operation}_invalid_row")
        return JohannaFunnelEventAdmissionResult(
            outcome=row["outcome"],
            event_id=event_id,
        )

    async def insert_webhook_event(
        self,
        *,
        source: str,
        external_event_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> InsertResult:
        """Insert a webhook event, silently skipping duplicates."""
        body = json.dumps(
            {
                "source": source,
                "external_event_id": external_event_id,
                "event_type": event_type,
                "payload": payload,
                "processing_status": "received",
            },
            ensure_ascii=False,
        )
        response = await self._request(
            "POST",
            "/rest/v1/webhook_events",
            content=body,
            prefer="return=representation,resolution=ignore-duplicates",
        )
        if response.status_code == 409:
            return InsertResult(inserted=False)
        if response.status_code != 201:
            raise SupabaseError(
                f"webhook_event_insert_failed: HTTP {response.status_code}"
            )
        try:
            rows = response.json()
        except ValueError as exc:
            raise SupabaseError("webhook_event_insert_invalid_json") from exc
        if not isinstance(rows, list) or any(
            not isinstance(row, dict) for row in rows
        ):
            raise SupabaseError("webhook_event_insert_invalid_shape")
        if len(rows) == 0:
            return InsertResult(inserted=False)
        if len(rows) != 1:
            raise SupabaseError("webhook_event_insert_invalid_cardinality")
        return InsertResult(inserted=True)

    async def admit_and_correlate_hotmart_purchase_approved(
        self,
        *,
        external_event_id: str,
        payload: dict[str, Any],
        normalized_email: str | None,
        normalized_phone: str | None,
    ) -> PurchaseAdmissionResult:
        """Atomically admit a purchase and correlate its canonical identity."""
        operation = "purchase_correlation_admission"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/admit_and_correlate_hotmart_purchase_approved",
            content=json.dumps(
                {
                    "p_external_event_id": external_event_id,
                    "p_payload": payload,
                    "p_normalized_email": normalized_email,
                    "p_normalized_phone": normalized_phone,
                },
                ensure_ascii=False,
            ),
        )
        rejection = _deterministic_rejection(response)
        if rejection is not None:
            raise SupabasePermanentError(
                f"{operation}_rejected: {rejection}", reason=rejection
            )
        rows = _response_rows(response, operation=operation)
        if response.status_code != 200 or len(rows) != 1:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        outcome = rows[0].get("outcome")
        webhook_event_id = rows[0].get("webhook_event_id")
        if outcome not in {"inserted", "duplicate", "semantic_conflict"}:
            raise SupabaseError(f"{operation}_invalid_outcome")
        if not isinstance(webhook_event_id, str) or not webhook_event_id:
            raise SupabaseError(f"{operation}_invalid_event_id")
        return PurchaseAdmissionResult(outcome, webhook_event_id)

    async def admit_portable_hotmart_purchase_approved(
        self,
        *,
        config: CommercialAllyConfig,
        external_event_id: str,
        payload: dict[str, Any],
        normalized_email: str | None,
        normalized_phone: str | None,
    ) -> PurchaseAdmissionResult:
        """Admit an approved purchase against an exact durable ally binding."""
        operation = "portable_purchase_stop_admission"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/admit_portable_hotmart_purchase_approved",
            content=json.dumps(
                {
                    "p_tenant_ref": config.tenant_ref,
                    "p_funnel_ref": config.funnel_ref,
                    "p_binding_version": config.binding_version,
                    "p_external_event_id": external_event_id,
                    "p_payload": payload,
                    "p_normalized_email": normalized_email,
                    "p_normalized_phone": normalized_phone,
                },
                ensure_ascii=False,
            ),
        )
        rejection = _deterministic_rejection(response)
        if rejection is not None:
            raise SupabasePermanentError(
                f"{operation}_rejected: {rejection}", reason=rejection
            )
        rows = _response_rows(response, operation=operation)
        if response.status_code != 200 or len(rows) != 1:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        outcome = rows[0].get("outcome")
        webhook_event_id = rows[0].get("webhook_event_id")
        if outcome not in {"inserted", "duplicate", "semantic_conflict"}:
            raise SupabaseError(f"{operation}_invalid_outcome")
        if not isinstance(webhook_event_id, str) or not webhook_event_id:
            raise SupabaseError(f"{operation}_invalid_event_id")
        return PurchaseAdmissionResult(outcome, webhook_event_id)

    async def record_hotmart_unknown_offer(
        self,
        *,
        tenant_ref: str,
        offer: Any,
    ) -> str:
        """Anota una oferta huerfana de Hotmart (hotmart-unknown-offers-v1, E-565).

        ``offer`` es un ``bridge.hotmart_unknown_offers.UnknownOffer``. Devuelve
        ``inserted``, ``counted``, ``duplicate`` o ``not_hotmart`` (desde el
        despachador, un caso que no abrio Hotmart: sin fila); otra forma falla.
        """
        operation = "hotmart_unknown_offer_record"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/record_hotmart_unknown_offer_v1",
            content=json.dumps(
                {
                    "p_tenant_ref": tenant_ref,
                    "p_hotmart_product_id": offer.hotmart_product_id,
                    "p_offer_code": offer.offer_code,
                    "p_event_type": offer.event_type,
                    "p_motivo": offer.motivo,
                    "p_entrada": offer.entrada,
                    "p_event_ref_sha256": offer.event_ref_sha256,
                    "p_source_event_id": offer.source_event_id,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        outcome = rows[0].get("outcome")
        if outcome not in {"inserted", "counted", "duplicate", "not_hotmart"}:
            raise SupabaseError(f"{operation}_invalid_outcome")
        return outcome

    async def list_hotmart_unknown_offers(
        self,
        *,
        tenant_ref: str,
        only_open: bool = True,
    ) -> list[dict[str, Any]]:
        """Las ofertas huerfanas de la instancia (las abiertas, por defecto)."""
        operation = "hotmart_unknown_offer_list"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/list_hotmart_unknown_offers_v1",
            content=json.dumps(
                {"p_tenant_ref": tenant_ref, "p_solo_abiertas": only_open},
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        return _response_rows(response, operation=operation)

    async def register_permission_notice(self, notice: dict[str, Any]) -> str:
        """Carga un aviso declarado (permission-registry-v1 §3, E-628).

        Devuelve ``inserted`` o ``unchanged``. Otro contenido con el mismo
        ``notice_ref`` (``permission_notice_conflict``) o un aviso invalido
        llegan como HTTP de error y levantan.
        """
        operation = "permission_notice_register"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/register_permission_notice_v1",
            content=json.dumps({"p_notice": notice}, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1 or rows[0].get("outcome") not in {"inserted", "unchanged"}:
            raise SupabaseError(f"{operation}_invalid_shape")
        return str(rows[0]["outcome"])

    async def close_permission_notice(
        self, *, tenant_ref: str, notice_ref: str, valid_until: str
    ) -> str:
        """Cierra un aviso: ``closed``, ``already_closed`` o ``not_found``."""
        operation = "permission_notice_close"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/close_permission_notice_v1",
            content=json.dumps(
                {
                    "p_tenant_ref": tenant_ref,
                    "p_notice_ref": notice_ref,
                    "p_valid_until": valid_until,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1 or rows[0].get("outcome") not in {
            "closed",
            "already_closed",
            "not_found",
        }:
            raise SupabaseError(f"{operation}_invalid_shape")
        return str(rows[0]["outcome"])

    async def record_permission_grant(
        self, grant: dict[str, Any]
    ) -> tuple[str | None, str, str | None]:
        """Escribe un permiso desde un conector: ``(grant_id, outcome, reason)``.

        ``inserted``, ``duplicate`` (el mismo evento otra vez) o ``rejected`` con
        el motivo de la base (lo que el aviso no cubre). Un argumento invalido
        llega como HTTP de error y levanta.
        """
        operation = "permission_grant_record"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/record_permission_grant_v1",
            content=json.dumps({"p_grant": grant}, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        outcome = row.get("outcome")
        if outcome not in {"inserted", "duplicate", "rejected"}:
            raise SupabaseError(f"{operation}_invalid_outcome")
        grant_id = row.get("grant_id")
        reason = row.get("reason")
        return (
            grant_id if isinstance(grant_id, str) else None,
            outcome,
            reason if isinstance(reason, str) else None,
        )

    async def admit_portable_hotmart_cart_abandonment(
        self,
        *,
        config: CommercialAllyConfig,
        external_event_id: str,
        payload: dict[str, Any],
        normalized_email: str | None,
        normalized_phone: str | None,
    ) -> CartAbandonmentAdmissionResult:
        """Admit a cart event against an exact durable ally binding."""
        operation = "portable_cart_abandonment_admission"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/admit_portable_hotmart_cart_abandonment",
            content=json.dumps(
                {
                    "p_tenant_ref": config.tenant_ref,
                    "p_funnel_ref": config.funnel_ref,
                    "p_binding_version": config.binding_version,
                    "p_external_event_id": external_event_id,
                    "p_payload": payload,
                    "p_normalized_email": normalized_email,
                    "p_normalized_phone": normalized_phone,
                },
                ensure_ascii=False,
            ),
        )
        rejection = _deterministic_rejection(response)
        if rejection is not None:
            raise SupabasePermanentError(
                f"{operation}_rejected: {rejection}", reason=rejection
            )
        rows = _response_rows(response, operation=operation)
        if response.status_code != 200 or len(rows) != 1:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        row = rows[0]
        if set(row) != {"outcome", "webhook_event_id"}:
            raise _invalid_row_error(operation)
        outcome = row.get("outcome")
        if outcome not in {"inserted", "duplicate", "semantic_conflict"}:
            raise SupabaseError(f"{operation}_invalid_outcome")
        webhook_event_id = _required_uuid(
            row, "webhook_event_id", operation=operation
        )
        return CartAbandonmentAdmissionResult(outcome, webhook_event_id)

    async def admit_portable_hotmart_payment_failure(
        self,
        *,
        config: CommercialAllyConfig,
        external_event_id: str,
        payload: dict[str, Any],
        normalized_email: str | None,
        normalized_phone: str | None,
    ) -> PortablePaymentFailureAdmissionResult:
        """Admit a payment failure against an exact durable ally binding."""
        operation = "portable_payment_failure_admission"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/admit_portable_hotmart_payment_failure",
            content=json.dumps(
                {
                    "p_tenant_ref": config.tenant_ref,
                    "p_funnel_ref": config.funnel_ref,
                    "p_binding_version": config.binding_version,
                    "p_external_event_id": external_event_id,
                    "p_payload": payload,
                    "p_normalized_email": normalized_email,
                    "p_normalized_phone": normalized_phone,
                },
                ensure_ascii=False,
            ),
        )
        rejection = _deterministic_rejection(response)
        if rejection is not None:
            raise SupabasePermanentError(
                f"{operation}_rejected: {rejection}", reason=rejection
            )
        rows = _response_rows(response, operation=operation)
        if response.status_code != 200 or len(rows) != 1:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        row = rows[0]
        if set(row) != {"outcome", "webhook_event_id"}:
            raise _invalid_row_error(operation)
        outcome = row.get("outcome")
        if outcome not in {"inserted", "duplicate", "semantic_conflict"}:
            raise SupabaseError(f"{operation}_invalid_outcome")
        webhook_event_id = _required_uuid(
            row, "webhook_event_id", operation=operation
        )
        return PortablePaymentFailureAdmissionResult(outcome, webhook_event_id)

    async def admit_portable_hotmart_listen_only_capture(
        self,
        *,
        config: CommercialAllyConfig,
        external_event_id: str,
        payload: dict[str, Any],
        normalized_email: str | None,
        normalized_phone: str | None,
    ) -> ListenOnlyCaptureResult:
        """Store a cart or payment failure that no worker will ever take.

        Same admission as ``admit_portable_hotmart_cart_abandonment`` or
        ``admit_portable_hotmart_payment_failure`` (migration 20261024000100),
        and the new event ends ``ignored`` / ``listen_only_capture`` in the
        same transaction.
        """
        operation = "portable_listen_only_capture_admission"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/admit_portable_hotmart_listen_only_capture_v1",
            content=json.dumps(
                {
                    "p_tenant_ref": config.tenant_ref,
                    "p_funnel_ref": config.funnel_ref,
                    "p_binding_version": config.binding_version,
                    "p_external_event_id": external_event_id,
                    "p_payload": payload,
                    "p_normalized_email": normalized_email,
                    "p_normalized_phone": normalized_phone,
                },
                ensure_ascii=False,
            ),
        )
        rejection = _deterministic_rejection(response)
        if rejection is not None:
            raise SupabasePermanentError(
                f"{operation}_rejected: {rejection}", reason=rejection
            )
        rows = _response_rows(response, operation=operation)
        if response.status_code != 200 or len(rows) != 1:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        row = rows[0]
        if set(row) != {"outcome", "webhook_event_id"}:
            raise _invalid_row_error(operation)
        outcome = row.get("outcome")
        if outcome not in {"inserted", "duplicate", "semantic_conflict"}:
            raise SupabaseError(f"{operation}_invalid_outcome")
        webhook_event_id = _required_uuid(
            row, "webhook_event_id", operation=operation
        )
        return ListenOnlyCaptureResult(outcome, webhook_event_id)

    async def get_portable_recent_payment_failure(
        self,
        *,
        config: CommercialAllyConfig,
        whatsapp_phone: str,
    ) -> RecentPaymentFailure | None:
        """El ultimo pago rechazado de este movil, por sus dos formas (52/521)."""
        operation = "portable_recent_payment_failure_get"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_portable_recent_payment_failure_v1",
            content=json.dumps(
                {
                    "p_tenant_ref": config.tenant_ref,
                    "p_funnel_ref": config.funnel_ref,
                    "p_whatsapp_phone": whatsapp_phone,
                }
            ),
        )
        rejection = _deterministic_rejection(response)
        if rejection is not None:
            raise SupabasePermanentError(
                f"{operation}_rejected: {rejection}", reason=rejection
            )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if not rows:
            return None
        row = rows[0]
        if len(rows) != 1 or set(row) != {
            "failed_at",
            "offer_code",
            "payment_type",
            "installments_number",
            "refusal_reason",
            "checkout_country_iso",
        }:
            raise _invalid_row_error(operation)
        failed_at = row.get("failed_at")
        installments = row.get("installments_number")
        texts = {
            key: row.get(key)
            for key in ("offer_code", "payment_type", "refusal_reason", "checkout_country_iso")
        }
        if (
            not isinstance(failed_at, str)
            or not (installments is None or (isinstance(installments, int) and not isinstance(installments, bool)))
            or not all(value is None or isinstance(value, str) for value in texts.values())
        ):
            raise _invalid_row_error(operation)
        try:
            parsed_at = datetime.fromisoformat(failed_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise _invalid_row_error(operation) from exc
        return RecentPaymentFailure(
            failed_at=parsed_at,
            offer_code=texts["offer_code"],
            payment_type=texts["payment_type"],
            installments_number=installments,
            refusal_reason=texts["refusal_reason"],
            checkout_country_iso=texts["checkout_country_iso"],
        )

    async def get_portable_person_activity(
        self,
        *,
        config: CommercialAllyConfig,
        whatsapp_phone: str,
    ) -> tuple[PersonActivity, ...]:
        """Lo que hizo este movil en el funnel del binding, del mas viejo al mas nuevo."""
        operation = "portable_person_activity_get"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_portable_person_activity_v1",
            content=json.dumps(
                {
                    "p_tenant_ref": config.tenant_ref,
                    "p_funnel_ref": config.funnel_ref,
                    "p_whatsapp_phone": whatsapp_phone,
                }
            ),
        )
        rejection = _deterministic_rejection(response)
        if rejection is not None:
            raise SupabasePermanentError(
                f"{operation}_rejected: {rejection}", reason=rejection
            )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        activities: list[PersonActivity] = []
        for row in _response_rows(response, operation=operation):
            activity = row.get("activity")
            occurred_at = row.get("occurred_at")
            if (
                set(row) != {"activity", "occurred_at"}
                or not isinstance(activity, str)
                or activity not in PERSON_ACTIVITY_KINDS
                or not isinstance(occurred_at, str)
            ):
                raise _invalid_row_error(operation)
            try:
                parsed_at = datetime.fromisoformat(occurred_at.replace("Z", "+00:00"))
            except ValueError as exc:
                raise _invalid_row_error(operation) from exc
            if parsed_at.tzinfo is None:
                raise _invalid_row_error(operation)
            activities.append(PersonActivity(activity=activity, occurred_at=parsed_at))
        return tuple(activities)

    async def get_customer_status(
        self,
        *,
        tenant_ref: str,
        funnel_refs: Sequence[str],
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        chatwoot_conversation_id: int,
        whatsapp_phone: str,
    ) -> tuple[CustomerStatus, ...]:
        """Los productos que compro la persona de esta conversacion (E-297).

        Una fila por funnel pedido en el que compro, con su estado y la fuente.
        Sin compras, una tupla vacia. Una fila que no es la del contrato falla
        cerrado (``SupabaseError``): el bridge sigue sin el dato.
        """
        operation = "customer_status_get"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_customer_status_v1",
            content=json.dumps(
                {
                    "p_tenant_ref": tenant_ref,
                    "p_funnel_refs": list(funnel_refs),
                    "p_chatwoot_account_id": chatwoot_account_id,
                    "p_chatwoot_inbox_id": chatwoot_inbox_id,
                    "p_chatwoot_conversation_id": chatwoot_conversation_id,
                    "p_whatsapp_phone": whatsapp_phone,
                }
            ),
        )
        rejection = _deterministic_rejection(response)
        if rejection is not None:
            raise SupabasePermanentError(
                f"{operation}_rejected: {rejection}", reason=rejection
            )
        if response.status_code == 404:
            # La migracion 20261103000700 no esta aplicada.
            raise SupabaseRpcMissing(f"{operation}_missing: HTTP 404")
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        wanted = set(funnel_refs)
        statuses: list[CustomerStatus] = []
        for row in _response_rows(response, operation=operation):
            funnel_ref = row.get("funnel_ref")
            status = row.get("status")
            source = row.get("source")
            if (
                set(row)
                != {"funnel_ref", "status", "first_purchase_at", "last_purchase_at", "source"}
                or not isinstance(funnel_ref, str)
                or funnel_ref not in wanted
                or status not in CUSTOMER_STATUS_VALUES
                or source not in CUSTOMER_STATUS_SOURCES
            ):
                raise _invalid_row_error(operation)
            moments: list[datetime] = []
            for key in ("first_purchase_at", "last_purchase_at"):
                value = row.get(key)
                if not isinstance(value, str):
                    raise _invalid_row_error(operation)
                try:
                    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                except ValueError as exc:
                    raise _invalid_row_error(operation) from exc
                if parsed.tzinfo is None:
                    raise _invalid_row_error(operation)
                moments.append(parsed)
            if moments[0] > moments[1]:
                raise _invalid_row_error(operation)
            statuses.append(
                CustomerStatus(
                    funnel_ref=funnel_ref,
                    status=status,
                    first_purchase_at=moments[0],
                    last_purchase_at=moments[1],
                    source=source,
                )
            )
        if len({item.funnel_ref for item in statuses}) != len(statuses):
            raise _invalid_row_error(operation)
        return tuple(statuses)

    async def read_handoff_note_checkout_link(
        self,
        *,
        commercial_case_id: str,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        now: str,
    ) -> HandoffNoteCheckoutLink | None:
        """El ultimo link aceptado del contacto del caso en ese inbox, o None.

        F-034, D8: lo lee la nota privada de la derivacion. Si vino del carrito,
        trae el cupon vigente de ese caso. Solo lectura.
        """
        operation = "handoff_note_checkout_link_read"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/read_handoff_note_checkout_link_v1",
            content=json.dumps(
                {
                    "p_commercial_case_id": commercial_case_id,
                    "p_chatwoot_account_id": chatwoot_account_id,
                    "p_chatwoot_inbox_id": chatwoot_inbox_id,
                    "p_now": now,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if not rows:
            return None
        if len(rows) != 1:
            raise _invalid_row_error(operation)
        [row] = rows
        if set(row) != {"checkout_url_final", "source_kind", "accepted_at", "coupon_code"}:
            raise _invalid_row_error(operation)
        url = _required_string(row, "checkout_url_final", operation=operation)
        if not url.startswith("https://pay.hotmart.com/"):
            raise _invalid_row_error(operation)
        source_kind = _required_enum(
            row, "source_kind", set(HANDOFF_NOTE_LINK_SOURCE_KINDS), operation=operation
        )
        accepted_text = _required_string(row, "accepted_at", operation=operation)
        try:
            accepted_at = datetime.fromisoformat(accepted_text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise _invalid_row_error(operation) from exc
        if accepted_at.tzinfo is None:
            raise _invalid_row_error(operation)
        coupon_code = _optional_string(row, "coupon_code", operation=operation)
        if coupon_code is not None and (
            not coupon_code.isascii() or not coupon_code.isalnum()
        ):
            raise _invalid_row_error(operation)
        return HandoffNoteCheckoutLink(
            checkout_url_final=url,
            source_kind=source_kind,
            accepted_at=accepted_at,
            coupon_code=coupon_code,
        )

    async def read_purchase_agent_pause_conversations(
        self,
        *,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        inbound_scope_key: str,
        buyer_email: str | None,
        buyer_phone: str | None,
    ) -> PurchaseAgentPauseLookup:
        """Las conversaciones de la instancia que son del comprador (E-100).

        Las busca la base, por los ultimos 10 digitos del WhatsApp o por el
        mail del contacto (``read_purchase_agent_pause_conversations_v1``,
        migracion 20261025000400). Solo lectura.
        """
        operation = "purchase_agent_pause_read"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/read_purchase_agent_pause_conversations_v1",
            content=json.dumps(
                {
                    "p_chatwoot_account_id": chatwoot_account_id,
                    "p_chatwoot_inbox_id": chatwoot_inbox_id,
                    "p_inbound_scope_key": inbound_scope_key,
                    "p_buyer_email": buyer_email,
                    "p_buyer_phone": buyer_phone,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if not rows:
            return PurchaseAgentPauseLookup(outcome="not_found", conversation_ids=())
        for row in rows:
            if set(row) != {"outcome", "chatwoot_conversation_id", "last_activity_at"}:
                raise _invalid_row_error(operation)
        outcomes = {row["outcome"] for row in rows}
        if outcomes == {"ambiguous"}:
            if len(rows) != 1 or rows[0]["chatwoot_conversation_id"] is not None:
                raise _invalid_row_error(operation)
            return PurchaseAgentPauseLookup(outcome="ambiguous", conversation_ids=())
        if outcomes != {"found"} or len(rows) > 5:
            raise _invalid_row_error(operation)
        conversation_ids: list[int] = []
        for row in rows:
            value = row["chatwoot_conversation_id"]
            if (
                not isinstance(value, int)
                or isinstance(value, bool)
                or value <= 0
                or value in conversation_ids
            ):
                raise _invalid_row_error(operation)
            conversation_ids.append(value)
        return PurchaseAgentPauseLookup(
            outcome="found", conversation_ids=tuple(conversation_ids)
        )

    async def admit_portable_hotmart_payment_slip_event(
        self,
        *,
        config: CommercialAllyConfig,
        external_event_id: str,
        payload: dict[str, Any],
    ) -> PaymentSlipAdmissionResult:
        """Guarda un evento de la ficha contra el binding de la aliada."""
        operation = "portable_payment_slip_admission"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/admit_portable_hotmart_payment_slip_event_v1",
            content=json.dumps(
                {
                    "p_tenant_ref": config.tenant_ref,
                    "p_funnel_ref": config.funnel_ref,
                    "p_binding_version": config.binding_version,
                    "p_external_event_id": external_event_id,
                    "p_payload": payload,
                },
                ensure_ascii=False,
            ),
        )
        rejection = _deterministic_rejection(response)
        if rejection is not None:
            raise SupabasePermanentError(
                f"{operation}_rejected: {rejection}", reason=rejection
            )
        rows = _response_rows(response, operation=operation)
        if response.status_code != 200 or len(rows) != 1:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        row = rows[0]
        if set(row) != {"outcome", "webhook_event_id"}:
            raise _invalid_row_error(operation)
        outcome = row.get("outcome")
        if outcome == "ignored_binding_mismatch":
            if row.get("webhook_event_id") is not None:
                raise _invalid_row_error(operation)
            return PaymentSlipAdmissionResult(outcome, None)
        if outcome not in {"inserted", "duplicate", "semantic_conflict"}:
            raise SupabaseError(f"{operation}_invalid_outcome")
        webhook_event_id = _required_uuid(
            row, "webhook_event_id", operation=operation
        )
        return PaymentSlipAdmissionResult(outcome, webhook_event_id)

    async def admit_portable_hotmart_payment_slip_v2(
        self,
        *,
        config: CommercialAllyConfig,
        external_event_id: str,
        payload: dict[str, Any],
        normalized_email: str | None,
        normalized_phone: str | None,
    ) -> PaymentSlipAdmissionResult:
        """Guarda la ficha, admite la identidad y cruza la intencion (C1).

        Como la admision del pago fallido: la identidad que manda el bridge
        tiene que ser la del payload. Toda ficha del binding se admite y se
        cruza, sea del medio que sea; el filtro por medio y pais va en el
        worker. Otro producto u otra oferta vuelve ``ignored_binding_mismatch``
        sin error, como la v1.
        """
        operation = "portable_payment_slip_v2_admission"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/admit_portable_hotmart_payment_slip_v2",
            content=json.dumps(
                {
                    "p_tenant_ref": config.tenant_ref,
                    "p_funnel_ref": config.funnel_ref,
                    "p_binding_version": config.binding_version,
                    "p_external_event_id": external_event_id,
                    "p_payload": payload,
                    "p_normalized_email": normalized_email,
                    "p_normalized_phone": normalized_phone,
                },
                ensure_ascii=False,
            ),
        )
        rejection = _deterministic_rejection(response)
        if rejection is not None:
            raise SupabasePermanentError(
                f"{operation}_rejected: {rejection}", reason=rejection
            )
        rows = _response_rows(response, operation=operation)
        if response.status_code != 200 or len(rows) != 1:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        row = rows[0]
        if set(row) != {"outcome", "webhook_event_id"}:
            raise _invalid_row_error(operation)
        outcome = row.get("outcome")
        if outcome == "ignored_binding_mismatch":
            if row.get("webhook_event_id") is not None:
                raise _invalid_row_error(operation)
            return PaymentSlipAdmissionResult(outcome, None)
        if outcome not in PAYMENT_SLIP_V2_ADMISSION_OUTCOMES:
            raise SupabaseError(f"{operation}_invalid_outcome")
        webhook_event_id = _required_uuid(
            row, "webhook_event_id", operation=operation
        )
        return PaymentSlipAdmissionResult(outcome, webhook_event_id)

    async def admit_precheckout_form_submission(
        self,
        *,
        external_submission_id: str,
        raw_payload: dict[str, object],
        canonical_payload: dict[str, object],
    ) -> PrecheckoutAdmissionResult:
        """Atomically admit an emulated submission and its purchase intent."""
        response = await self._request(
            "POST",
            "/rest/v1/rpc/admit_precheckout_form_submission",
            content=json.dumps(
                {
                    "p_external_submission_id": external_submission_id,
                    "p_raw_payload": raw_payload,
                    "p_canonical_payload": canonical_payload,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"precheckout_admission_failed: HTTP {response.status_code}"
            )
        rows = _response_rows(response, operation="precheckout_admission")
        if len(rows) != 1:
            raise SupabaseError("precheckout_admission_invalid_shape")
        outcome = rows[0].get("outcome")
        submission_id = rows[0].get("submission_id")
        purchase_intent_id = rows[0].get("purchase_intent_id")
        if outcome not in {"inserted", "duplicate", "semantic_conflict"}:
            raise SupabaseError("precheckout_admission_invalid_outcome")
        if not isinstance(submission_id, str) or not submission_id:
            raise SupabaseError("precheckout_admission_invalid_submission_id")
        if not isinstance(purchase_intent_id, str) or not purchase_intent_id:
            raise SupabaseError("precheckout_admission_invalid_purchase_intent_id")
        return PrecheckoutAdmissionResult(
            outcome=outcome,
            submission_id=submission_id,
            purchase_intent_id=purchase_intent_id,
        )

    async def admit_observed_lead_precheckout(
        self,
        *,
        external_submission_id: str,
        raw_payload: dict[str, object],
        canonical_payload: dict[str, object],
    ) -> PrecheckoutAdmissionResult:
        """Atomically admit an authenticated Lancemos lead intent."""
        response = await self._request(
            "POST",
            "/rest/v1/rpc/admit_observed_lead_precheckout",
            content=json.dumps(
                {
                    "p_external_submission_id": external_submission_id,
                    "p_raw_payload": raw_payload,
                    "p_canonical_payload": canonical_payload,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"observed_lead_precheckout_admission_failed: HTTP {response.status_code}"
            )
        rows = _response_rows(response, operation="observed_lead_precheckout_admission")
        if len(rows) != 1:
            raise SupabaseError("observed_lead_precheckout_admission_invalid_shape")
        outcome = rows[0].get("outcome")
        submission_id = rows[0].get("submission_id")
        purchase_intent_id = rows[0].get("purchase_intent_id")
        if outcome not in {"inserted", "duplicate", "semantic_conflict"}:
            raise SupabaseError("observed_lead_precheckout_admission_invalid_outcome")
        if not isinstance(submission_id, str) or not submission_id:
            raise SupabaseError("observed_lead_precheckout_admission_invalid_submission_id")
        if not isinstance(purchase_intent_id, str) or not purchase_intent_id:
            raise SupabaseError("observed_lead_precheckout_admission_invalid_purchase_intent_id")
        return PrecheckoutAdmissionResult(
            outcome=outcome,
            submission_id=submission_id,
            purchase_intent_id=purchase_intent_id,
        )

    async def admit_portable_observed_lead_precheckout(
        self,
        *,
        config: CommercialAllyConfig,
        external_submission_id: str,
        raw_payload: dict[str, object],
        canonical_payload: dict[str, object],
    ) -> PrecheckoutAdmissionResult:
        """Admit a lead against the runtime's exact durable binding identity."""
        operation = "portable_observed_lead_precheckout_admission"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/admit_portable_observed_lead_precheckout",
            content=json.dumps(
                {
                    "p_tenant_ref": config.tenant_ref,
                    "p_funnel_ref": config.funnel_ref,
                    "p_binding_version": config.binding_version,
                    "p_external_submission_id": external_submission_id,
                    "p_raw_payload": raw_payload,
                    "p_canonical_payload": canonical_payload,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        outcome = row.get("outcome")
        submission_id = row.get("submission_id")
        purchase_intent_id = row.get("purchase_intent_id")
        if outcome not in {"inserted", "duplicate", "semantic_conflict"}:
            raise SupabaseError(f"{operation}_invalid_outcome")
        if not isinstance(submission_id, str) or not submission_id:
            raise SupabaseError(f"{operation}_invalid_submission_id")
        if not isinstance(purchase_intent_id, str) or not purchase_intent_id:
            raise SupabaseError(f"{operation}_invalid_purchase_intent_id")
        return PrecheckoutAdmissionResult(
            outcome=outcome,
            submission_id=submission_id,
            purchase_intent_id=purchase_intent_id,
        )

    async def admit_and_plan_portable_lead_precheckout(
        self,
        *,
        config: CommercialAllyConfig,
        external_submission_id: str,
        raw_payload: dict[str, object],
        canonical_payload: dict[str, object],
        scope_key: str,
        scope_version: int,
    ) -> PrecheckoutAdmissionResult:
        """Admit a lead and plan its first contact in one transaction.

        The admission is the one of ``admit_portable_observed_lead_precheckout``
        and is never lost because of the plan: a plan that does not proceed
        comes back as ``not_planned`` or ``plan_failed`` with its reason code,
        and the same reason stays in the plan ledger of the base.
        """
        operation = "portable_lead_precheckout_admission_and_plan"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/admit_and_plan_portable_lead_precheckout",
            content=json.dumps(
                {
                    "p_tenant_ref": config.tenant_ref,
                    "p_funnel_ref": config.funnel_ref,
                    "p_binding_version": config.binding_version,
                    "p_external_submission_id": external_submission_id,
                    "p_raw_payload": raw_payload,
                    "p_canonical_payload": canonical_payload,
                    "p_scope_key": scope_key,
                    "p_scope_version": scope_version,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        outcome = row.get("outcome")
        submission_id = row.get("submission_id")
        purchase_intent_id = row.get("purchase_intent_id")
        plan_outcome = row.get("plan_outcome")
        plan_reason = row.get("plan_reason")
        if outcome not in {"inserted", "duplicate", "semantic_conflict"}:
            raise SupabaseError(f"{operation}_invalid_outcome")
        if not isinstance(submission_id, str) or not submission_id:
            raise SupabaseError(f"{operation}_invalid_submission_id")
        if not isinstance(purchase_intent_id, str) or not purchase_intent_id:
            raise SupabaseError(f"{operation}_invalid_purchase_intent_id")
        # A new submission always carries its plan. A duplicate or a conflict
        # carries the plan already stored for it, or nothing.
        plan_missing = plan_outcome is None and plan_reason is None
        plan_valid = (
            plan_outcome in _PRECHECKOUT_PLAN_OUTCOMES
            and isinstance(plan_reason, str)
            and _PRECHECKOUT_PLAN_REASON.fullmatch(plan_reason) is not None
        )
        if not plan_valid and not (plan_missing and outcome != "inserted"):
            raise SupabaseError(f"{operation}_invalid_plan")
        return PrecheckoutAdmissionResult(
            outcome=outcome,
            submission_id=submission_id,
            purchase_intent_id=purchase_intent_id,
            plan_outcome=plan_outcome if plan_valid else None,
            plan_reason=plan_reason if plan_valid else None,
        )

    async def admit_and_route_portable_lead_precheckout(
        self,
        *,
        config: CommercialAllyConfig,
        external_submission_id: str,
        raw_payload: dict[str, object],
        canonical_payload: dict[str, object],
        legacy_scope_key: str | None,
        legacy_scope_version: int | None,
    ) -> PrecheckoutAdmissionResult:
        """Admit a lead and route its first contact: the native engine or the legacy (flow-engine-v2 §25).

        ``admit_and_route_portable_lead_precheckout_v1`` (20261101000100) has the signature and the first
        five columns of ``admit_and_plan_portable_lead_precheckout``. The base decides, in one
        transaction: with no native ``intencion`` flow of the product it is the legacy call as it is today
        (the plan with the legacy scope, or only the admission when both scope values are ``None``); with
        one, it admits and tries the native engine, and what no flow claims goes to the legacy. A
        transient error of the base is a non-200 here (the caller answers 503 and GHL retries; the RPC is
        idempotent by the submission id). Never logs a value of the lead.
        """
        if (legacy_scope_key is None) != (legacy_scope_version is None):
            raise ValueError("legacy scope key and version go together")
        operation = "portable_lead_precheckout_admission_and_route"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/admit_and_route_portable_lead_precheckout_v1",
            content=json.dumps(
                {
                    "p_tenant_ref": config.tenant_ref,
                    "p_funnel_ref": config.funnel_ref,
                    "p_binding_version": config.binding_version,
                    "p_external_submission_id": external_submission_id,
                    "p_raw_payload": raw_payload,
                    "p_canonical_payload": canonical_payload,
                    "p_legacy_scope_key": legacy_scope_key,
                    "p_legacy_scope_version": legacy_scope_version,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code == 404:
            # PostgREST: la funcion no existe (la base sin 20261101000100). Nada se escribio.
            raise SupabaseRpcMissing(f"{operation}_failed: HTTP 404")
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        outcome = row.get("outcome")
        submission_id = row.get("submission_id")
        purchase_intent_id = row.get("purchase_intent_id")
        plan_outcome = row.get("plan_outcome")
        plan_reason = row.get("plan_reason")
        route = row.get("ruta")
        if outcome not in {"inserted", "duplicate", "semantic_conflict"}:
            raise SupabaseError(f"{operation}_invalid_outcome")
        if not isinstance(submission_id, str) or not submission_id:
            raise SupabaseError(f"{operation}_invalid_submission_id")
        if not isinstance(purchase_intent_id, str) or not purchase_intent_id:
            raise SupabaseError(f"{operation}_invalid_purchase_intent_id")
        if route not in {"nativo", "legado"}:
            raise SupabaseError(f"{operation}_invalid_route")
        native_flows = _native_flow_outcomes(row.get("flujos"))
        plan_missing = plan_outcome is None and plan_reason is None
        plan_valid = (
            plan_outcome in _PRECHECKOUT_PLAN_OUTCOMES
            and isinstance(plan_reason, str)
            and _PRECHECKOUT_PLAN_REASON.fullmatch(plan_reason) is not None
        )
        if route == "nativo" or legacy_scope_key is None:
            # El nativo se quedo con el envio, o el legado sin su scope solo admitio: no hay plan del
            # legado que leer (la base devuelve nulos). No se valida: el envio ya quedo admitido.
            plan_valid = False
        elif not plan_valid and not (plan_missing and outcome != "inserted"):
            # El legado con su scope: lo mismo que admit_and_plan_portable_lead_precheckout.
            raise SupabaseError(f"{operation}_invalid_plan")
        return PrecheckoutAdmissionResult(
            outcome=outcome,
            submission_id=submission_id,
            purchase_intent_id=purchase_intent_id,
            plan_outcome=plan_outcome if plan_valid else None,
            plan_reason=plan_reason if plan_valid else None,
            route=route,
            native_flows=native_flows,
        )

    async def admit_and_route_registration_lead_precheckout(
        self,
        *,
        config: CommercialAllyConfig,
        external_submission_id: str,
        raw_payload: dict[str, object],
        canonical_payload: dict[str, object],
        registration_event: str,
        health_brake: str | None,
    ) -> PrecheckoutAdmissionResult:
        """Admit a registration form and route it to its confirmation (own-forms-v1, 4.3 second part).

        ``admit_and_route_registration_lead_precheckout_v1`` (20261127500000) admits the submission as
        always and tries it only on the native flows of the product whose active version fires with
        ``dispara: {evento: intencion, registro: <registration_event>}``; never the legacy. ``ruta`` is
        ``nativo`` when such a flow exists and ``sin_flujo`` when none does (only the admission). With
        ``health_brake`` (``meta_salud:<que>``, D-43.9) no case opens. A 404 is ``SupabaseRpcMissing``
        (the base without the migration: nothing was written). Never logs a value of the lead.
        """
        operation = "registration_lead_precheckout_admission_and_route"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/admit_and_route_registration_lead_precheckout_v1",
            content=json.dumps(
                {
                    "p_tenant_ref": config.tenant_ref,
                    "p_funnel_ref": config.funnel_ref,
                    "p_binding_version": config.binding_version,
                    "p_external_submission_id": external_submission_id,
                    "p_raw_payload": raw_payload,
                    "p_canonical_payload": canonical_payload,
                    "p_registration_event": registration_event,
                    "p_health_brake": health_brake,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code == 404:
            raise SupabaseRpcMissing(f"{operation}_failed: HTTP 404")
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        outcome = row.get("outcome")
        submission_id = row.get("submission_id")
        purchase_intent_id = row.get("purchase_intent_id")
        route = row.get("ruta")
        if outcome not in {"inserted", "duplicate", "semantic_conflict"}:
            raise SupabaseError(f"{operation}_invalid_outcome")
        if not isinstance(submission_id, str) or not submission_id:
            raise SupabaseError(f"{operation}_invalid_submission_id")
        if not isinstance(purchase_intent_id, str) or not purchase_intent_id:
            raise SupabaseError(f"{operation}_invalid_purchase_intent_id")
        if route not in {"nativo", "sin_flujo"}:
            raise SupabaseError(f"{operation}_invalid_route")
        return PrecheckoutAdmissionResult(
            outcome=outcome,
            submission_id=submission_id,
            purchase_intent_id=purchase_intent_id,
            route=route,
            native_flows=_native_flow_outcomes(row.get("flujos")),
        )

    async def get_lead_first_name_inference(
        self, name_key: str
    ) -> FirstNameInference | None:
        """The stored first-name inference for one name key, if any."""
        operation = "lead_first_name_inference_get"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_lead_first_name_inference_v1",
            content=json.dumps({"p_name_key": name_key}),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed")
        rows = _response_rows(response, operation=operation)
        if not rows:
            return None
        row = rows[0]
        result = row.get("result")
        first_name = row.get("first_name")
        if len(rows) != 1 or result not in {"confident", "uncertain"} or (
            first_name is not None and not isinstance(first_name, str)
        ):
            raise SupabaseError(f"{operation}_invalid_row")
        return FirstNameInference(result=result, first_name=first_name)

    async def record_lead_first_name_inference(
        self,
        *,
        name_key: str,
        inference: FirstNameInference,
        model_name: str,
        prompt_version: str,
    ) -> str:
        """Store the first answer for one name key; a later one never overwrites it."""
        operation = "lead_first_name_inference_record"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/record_lead_first_name_inference_v1",
            content=json.dumps(
                {
                    "p_name_key": name_key,
                    "p_result": inference.result,
                    "p_first_name": inference.first_name,
                    "p_model_name": model_name,
                    "p_prompt_version": prompt_version,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed")
        try:
            outcome = response.json()
        except ValueError as exc:
            raise SupabaseError(f"{operation}_invalid_json") from exc
        if outcome not in {"inserted", "existing"}:
            raise SupabaseError(f"{operation}_invalid_outcome")
        return outcome

    async def begin_precheckout_test_first_touch(
        self,
        *,
        command_key: str,
        purchase_intent_id: str,
        allowed_external_user_id: str,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
    ) -> PrecheckoutFirstTouchStart:
        operation = "precheckout_first_touch_begin"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/begin_precheckout_test_first_touch",
            content=json.dumps(
                {
                    "p_command_key": command_key,
                    "p_purchase_intent_id": purchase_intent_id,
                    "p_allowed_external_user_id": allowed_external_user_id,
                    "p_chatwoot_account_id": chatwoot_account_id,
                    "p_chatwoot_inbox_id": chatwoot_inbox_id,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        required_text = (
            "command_id",
            "command_status",
            "target_phone",
            "buyer_name",
            "template_name",
            "template_language",
            "template_category",
            "copy_version",
        )
        if row.get("outcome") not in {"started", "replay"} or any(
            not isinstance(row.get(field), str) or not row[field]
            for field in required_text
        ):
            raise SupabaseError(f"{operation}_invalid_row")
        conversation_id = row.get("chatwoot_conversation_id")
        if (
            not isinstance(conversation_id, int)
            or isinstance(conversation_id, bool)
            or conversation_id < 1
        ):
            raise SupabaseError(f"{operation}_invalid_conversation_id")
        return PrecheckoutFirstTouchStart(
            outcome=row["outcome"],
            command_id=row["command_id"],
            command_status=row["command_status"],
            target_phone=row["target_phone"],
            buyer_name=row["buyer_name"],
            chatwoot_conversation_id=conversation_id,
            template_name=row["template_name"],
            template_language=row["template_language"],
            template_category=row["template_category"],
            copy_version=row["copy_version"],
        )

    async def finish_precheckout_test_first_touch(
        self,
        *,
        command_id: str,
        outcome: str,
        chatwoot_conversation_id: int | None,
        chatwoot_message_id: int | None,
        failure_code: str | None,
    ) -> PrecheckoutFirstTouchFinish:
        operation = "precheckout_first_touch_finish"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/finish_precheckout_test_first_touch",
            content=json.dumps(
                {
                    "p_command_id": command_id,
                    "p_outcome": outcome,
                    "p_chatwoot_conversation_id": chatwoot_conversation_id,
                    "p_chatwoot_message_id": chatwoot_message_id,
                    "p_failure_code": failure_code,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        result_id = rows[0].get("command_id")
        result_status = rows[0].get("command_status")
        if not isinstance(result_id, str) or not isinstance(result_status, str):
            raise SupabaseError(f"{operation}_invalid_row")
        return PrecheckoutFirstTouchFinish(result_id, result_status)

    async def begin_johanna_abandonment_one_shot(
        self,
        *,
        command_key: str,
        purchase_intent_id: str,
        allowed_external_user_id: str,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        scope_key: str,
        scope_version: int,
        expected_generation: int,
    ) -> JohannaAbandonmentOneShotStart:
        operation = "johanna_abandonment_one_shot_begin"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/begin_johanna_abandonment_one_shot",
            content=json.dumps(
                {
                    "p_command_key": command_key,
                    "p_purchase_intent_id": purchase_intent_id,
                    "p_allowed_external_user_id": allowed_external_user_id,
                    "p_chatwoot_account_id": chatwoot_account_id,
                    "p_chatwoot_inbox_id": chatwoot_inbox_id,
                    "p_scope_key": scope_key,
                    "p_scope_version": scope_version,
                    "p_expected_generation": expected_generation,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        required_text = (
            "command_id",
            "command_status",
            "target_phone",
            "buyer_name",
            "buyer_email",
            "product_name",
            "template_name",
            "template_language",
            "template_category",
            "copy_version",
        )
        if row.get("outcome") not in {"started", "replay"} or any(
            not isinstance(row.get(field), str) or not row[field]
            for field in required_text
        ):
            raise SupabaseError(f"{operation}_invalid_row")
        return JohannaAbandonmentOneShotStart(
            outcome=row["outcome"],
            command_id=row["command_id"],
            command_status=row["command_status"],
            target_phone=row["target_phone"],
            buyer_name=row["buyer_name"],
            buyer_email=row["buyer_email"],
            product_name=row["product_name"],
            template_name=row["template_name"],
            template_language=row["template_language"],
            template_category=row["template_category"],
            copy_version=row["copy_version"],
        )

    async def begin_johanna_abandonment_hotmart_auto(
        self,
        *,
        command_key: str,
        hotmart_webhook_event_id: str,
        purchase_intent_id: str,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        scope_key: str,
        scope_version: int,
        expected_generation: int,
    ) -> JohannaAbandonmentOneShotStart:
        operation = "johanna_abandonment_hotmart_auto_begin"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/begin_johanna_abandonment_hotmart_auto_v2",
            content=json.dumps(
                {
                    "p_command_key": command_key,
                    "p_hotmart_webhook_event_id": hotmart_webhook_event_id,
                    "p_purchase_intent_id": purchase_intent_id,
                    "p_chatwoot_account_id": chatwoot_account_id,
                    "p_chatwoot_inbox_id": chatwoot_inbox_id,
                    "p_scope_key": scope_key,
                    "p_scope_version": scope_version,
                    "p_expected_generation": expected_generation,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        required_text = (
            "command_id",
            "command_status",
            "target_phone",
            "buyer_name",
            "buyer_email",
            "product_name",
            "template_name",
            "template_language",
            "template_category",
            "copy_version",
        )
        if row.get("outcome") not in {
            "started",
            "replay",
            "budget_consumed",
        } or any(
            not isinstance(row.get(field), str) or not row[field]
            for field in required_text
        ):
            raise SupabaseError(f"{operation}_invalid_row")
        return JohannaAbandonmentOneShotStart(
            outcome=row["outcome"],
            command_id=row["command_id"],
            command_status=row["command_status"],
            target_phone=row["target_phone"],
            buyer_name=row["buyer_name"],
            buyer_email=row["buyer_email"],
            product_name=row["product_name"],
            template_name=row["template_name"],
            template_language=row["template_language"],
            template_category=row["template_category"],
            copy_version=row["copy_version"],
        )

    async def begin_johanna_payment_failure_hotmart_auto(
        self,
        *,
        command_key: str,
        payment_failure_case_id: str,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
    ) -> JohannaAbandonmentOneShotStart:
        operation = "johanna_payment_failure_hotmart_auto_begin"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/begin_johanna_payment_failure_hotmart_auto",
            content=json.dumps(
                {
                    "p_command_key": command_key,
                    "p_payment_failure_case_id": payment_failure_case_id,
                    "p_chatwoot_account_id": chatwoot_account_id,
                    "p_chatwoot_inbox_id": chatwoot_inbox_id,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        required_text = (
            "command_id",
            "command_status",
            "target_phone",
            "buyer_name",
            "buyer_email",
            "product_name",
            "template_name",
            "template_language",
            "template_category",
            "copy_version",
        )
        if row.get("outcome") not in {
            "started",
            "replay",
            "budget_consumed",
        } or any(
            not isinstance(row.get(field), str) or not row[field]
            for field in required_text
        ):
            raise SupabaseError(f"{operation}_invalid_row")
        return JohannaAbandonmentOneShotStart(
            outcome=row["outcome"],
            command_id=row["command_id"],
            command_status=row["command_status"],
            target_phone=row["target_phone"],
            buyer_name=row["buyer_name"],
            buyer_email=row["buyer_email"],
            product_name=row["product_name"],
            template_name=row["template_name"],
            template_language=row["template_language"],
            template_category=row["template_category"],
            copy_version=row["copy_version"],
        )

    async def prepare_johanna_payment_failure_invalid_contact_retry(
        self,
        *,
        command_key: str,
        payment_failure_case_id: str,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
    ) -> JohannaAbandonmentOneShotStart:
        operation = "johanna_payment_failure_invalid_contact_retry_prepare"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/prepare_johanna_payment_failure_invalid_contact_retry",
            content=json.dumps(
                {
                    "p_command_key": command_key,
                    "p_payment_failure_case_id": payment_failure_case_id,
                    "p_chatwoot_account_id": chatwoot_account_id,
                    "p_chatwoot_inbox_id": chatwoot_inbox_id,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        required_text = (
            "command_id",
            "command_status",
            "target_phone",
            "buyer_name",
            "buyer_email",
            "product_name",
            "template_name",
            "template_language",
            "template_category",
            "copy_version",
        )
        if row.get("outcome") not in {
            "retry_started",
            "not_retryable",
        } or any(
            not isinstance(row.get(field), str) or not row[field]
            for field in required_text
        ):
            raise SupabaseError(f"{operation}_invalid_row")
        return JohannaAbandonmentOneShotStart(
            outcome=row["outcome"],
            command_id=row["command_id"],
            command_status=row["command_status"],
            target_phone=row["target_phone"],
            buyer_name=row["buyer_name"],
            buyer_email=row["buyer_email"],
            product_name=row["product_name"],
            template_name=row["template_name"],
            template_language=row["template_language"],
            template_category=row["template_category"],
            copy_version=row["copy_version"],
        )

    async def finish_johanna_abandonment_one_shot(
        self,
        *,
        command_id: str,
        outcome: str,
        chatwoot_conversation_id: int | None,
        chatwoot_message_id: int | None,
        failure_code: str | None,
    ) -> JohannaAbandonmentOneShotFinish:
        operation = "johanna_abandonment_one_shot_finish"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/finish_johanna_abandonment_one_shot",
            content=json.dumps(
                {
                    "p_command_id": command_id,
                    "p_outcome": outcome,
                    "p_chatwoot_conversation_id": chatwoot_conversation_id,
                    "p_chatwoot_message_id": chatwoot_message_id,
                    "p_failure_code": failure_code,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        result_id = rows[0].get("command_id")
        result_status = rows[0].get("command_status")
        if not isinstance(result_id, str) or not isinstance(result_status, str):
            raise SupabaseError(f"{operation}_invalid_row")
        return JohannaAbandonmentOneShotFinish(result_id, result_status)

    async def admit_johanna_payment_failure(
        self,
        *,
        external_event_id: str,
        payload: dict[str, Any],
        normalized_email: str | None,
        normalized_phone: str | None,
    ) -> PaymentFailureAdmissionResult:
        operation = "johanna_payment_failure_admission"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/admit_johanna_payment_failure",
            content=json.dumps(
                {
                    "p_external_event_id": external_event_id,
                    "p_payload": payload,
                    "p_normalized_email": normalized_email,
                    "p_normalized_phone": normalized_phone,
                },
                ensure_ascii=False,
            ),
        )
        rejection = _deterministic_rejection(response)
        if rejection is not None:
            raise SupabasePermanentError(
                f"{operation}_rejected: {rejection}", reason=rejection
            )
        rows = _response_rows(response, operation=operation)
        if response.status_code != 200 or len(rows) != 1:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        row = rows[0]
        outcome = row.get("outcome")
        case_id = row.get("payment_failure_case_id")
        correlation_outcome = row.get("correlation_outcome")
        case_status = row.get("case_status")
        if outcome not in {"inserted", "duplicate", "semantic_conflict"}:
            raise SupabaseError(f"{operation}_invalid_outcome")
        if not isinstance(case_id, str) or not case_id:
            raise SupabaseError(f"{operation}_invalid_case_id")
        if correlation_outcome not in {
            "resolved",
            "unmatched",
            "ambiguous",
            "conflict",
        }:
            raise SupabaseError(f"{operation}_invalid_correlation")
        if case_status not in {
            "pending_human_review",
            "outbound_started",
            "outbound_accepted",
            "delivery_unknown",
        }:
            raise SupabaseError(f"{operation}_invalid_status")
        return PaymentFailureAdmissionResult(
            outcome,
            case_id,
            correlation_outcome,
            case_status,
        )

    async def admit_and_correlate_hotmart_cart_abandonment(
        self,
        *,
        external_event_id: str,
        payload: dict[str, Any],
        normalized_email: str | None,
        normalized_phone: str | None,
    ) -> CartAbandonmentAdmissionResult:
        """Atomically admit an abandonment and correlate canonical identity."""
        operation = "cart_abandonment_correlation_admission"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/admit_johanna_hotmart_cart_abandonment",
            content=json.dumps(
                {
                    "p_external_event_id": external_event_id,
                    "p_payload": payload,
                    "p_normalized_email": normalized_email,
                    "p_normalized_phone": normalized_phone,
                },
                ensure_ascii=False,
            ),
        )
        rejection = _deterministic_rejection(response)
        if rejection is not None:
            raise SupabasePermanentError(
                f"{operation}_rejected: {rejection}", reason=rejection
            )
        rows = _response_rows(response, operation=operation)
        if response.status_code != 200 or len(rows) != 1:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        row = rows[0]
        if set(row) != {"outcome", "webhook_event_id"}:
            raise SupabaseError(f"{operation}_invalid_row")
        outcome = row.get("outcome")
        if outcome not in {"inserted", "duplicate", "semantic_conflict"}:
            raise SupabaseError(f"{operation}_invalid_outcome")
        webhook_event_id = _required_uuid(row, "webhook_event_id", operation=operation)
        return CartAbandonmentAdmissionResult(outcome, webhook_event_id)

    async def correlate_hotmart_purchase_intent(
        self,
        *,
        webhook_event_id: str,
    ) -> PurchaseIntentCorrelationResult:
        """Correlate one exact durable Hotmart event without creating effects."""
        operation = "hotmart_purchase_intent_correlation"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/correlate_hotmart_purchase_intent",
            content=json.dumps({"p_webhook_event_id": webhook_event_id}),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        correlation_outcome = row.get("outcome")
        if correlation_outcome not in {
            "resolved",
            "unmatched",
            "ambiguous",
            "conflict",
        }:
            raise SupabaseError(f"{operation}_invalid_outcome")
        purchase_intent_id = _optional_string(
            row, "purchase_intent_id", operation=operation
        )
        matched_by = _optional_enum(
            row,
            "matched_by",
            {"email", "phone", "email_and_phone"},
            operation=operation,
        )
        candidate_count = _required_nonnegative_int(
            row, "candidate_count", operation=operation
        )
        manual_handoff_required = row.get("manual_handoff_required")
        if not isinstance(manual_handoff_required, bool):
            raise SupabaseError(f"{operation}_invalid_row")
        if correlation_outcome == "resolved":
            if (
                purchase_intent_id is None
                or matched_by is None
                or candidate_count != 1
                or manual_handoff_required
            ):
                raise SupabaseError(f"{operation}_invalid_row")
        elif (
            purchase_intent_id is not None
            or matched_by is not None
            or not manual_handoff_required
        ):
            raise SupabaseError(f"{operation}_invalid_row")
        return PurchaseIntentCorrelationResult(
            outcome=correlation_outcome,
            purchase_intent_id=purchase_intent_id,
            matched_by=matched_by,
            candidate_count=candidate_count,
            manual_handoff_required=manual_handoff_required,
        )

    async def claim_correlation_preresolution(
        self,
        *,
        tenant_ref: str,
        funnel_ref: str,
        worker_id: str,
    ) -> CorrelationPreresolutionClaim | None:
        operation = "operator_correlation_preresolution_claim"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/claim_operator_correlation_preresolutions",
            content=json.dumps(
                {
                    "p_tenant_ref": tenant_ref,
                    "p_funnel_ref": funnel_ref,
                    "p_worker_id": worker_id,
                    "p_lease_seconds": 120,
                    "p_binding_version": None,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) > 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        if not rows:
            return None
        row = rows[0]
        if set(row) != {
            "webhook_event_id",
            "source_event_type",
            "outcome",
            "claim_token",
            "lease_generation",
        }:
            raise SupabaseError(f"{operation}_invalid_shape")
        try:
            return CorrelationPreresolutionClaim(
                case_id=_required_uuid(
                    row, "webhook_event_id", operation=operation
                ),
                event_type=_required_enum(
                    row,
                    "source_event_type",
                    {
                        "PURCHASE_APPROVED",
                        "PURCHASE_OUT_OF_SHOPPING_CART",
                        "PURCHASE_CANCELED",
                    },
                    operation=operation,
                ),
                outcome=_required_enum(
                    row,
                    "outcome",
                    {"unmatched", "ambiguous", "conflict"},
                    operation=operation,
                ),
                claim_token=_required_uuid(
                    row, "claim_token", operation=operation
                ),
                lease_generation=_required_positive_int(
                    row, "lease_generation", operation=operation
                ),
            )
        except ValueError as exc:
            raise SupabaseError(f"{operation}_invalid_shape") from exc

    async def load_correlation_evidence(
        self,
        *,
        tenant_ref: str,
        funnel_ref: str,
        case_id: str,
        claim_token: str,
        lease_generation: int,
    ) -> CorrelationEvidence:
        operation = "operator_correlation_preresolution_evidence"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_operator_correlation_preresolution_evidence",
            content=json.dumps(
                {
                    "p_tenant_ref": tenant_ref,
                    "p_funnel_ref": funnel_ref,
                    "p_webhook_event_id": case_id,
                    "p_claim_token": claim_token,
                    "p_lease_generation": lease_generation,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1 or set(rows[0]) != {"evidence_data"}:
            raise SupabaseError(f"{operation}_invalid_shape")
        payload = rows[0].get("evidence_data")
        if not isinstance(payload, dict) or set(payload) != {
            "case_id",
            "event_type",
            "outcome",
            "candidates",
            "facts",
        }:
            raise SupabaseError(f"{operation}_invalid_shape")
        candidates_value = payload.get("candidates")
        facts_value = payload.get("facts")
        if not isinstance(candidates_value, list) or not isinstance(facts_value, list):
            raise SupabaseError(f"{operation}_invalid_shape")
        try:
            candidates = tuple(
                CorrelationCandidate(**candidate)
                for candidate in candidates_value
                if isinstance(candidate, dict)
                and set(candidate) == {"candidate_id", "label"}
            )
            facts = tuple(
                CorrelationEvidenceFact(**fact)
                for fact in facts_value
                if isinstance(fact, dict)
                and set(fact)
                == {
                    "evidence_id",
                    "candidate_id",
                    "kind",
                    "value",
                    "independent",
                    "discriminating",
                }
            )
            if len(candidates) != len(candidates_value) or len(facts) != len(
                facts_value
            ):
                raise ValueError("invalid_evidence_shape")
            return CorrelationEvidence(
                case_id=_required_uuid(payload, "case_id", operation=operation),
                event_type=_required_enum(
                    payload,
                    "event_type",
                    {
                        "PURCHASE_APPROVED",
                        "PURCHASE_OUT_OF_SHOPPING_CART",
                        "PURCHASE_CANCELED",
                    },
                    operation=operation,
                ),
                outcome=_required_enum(
                    payload,
                    "outcome",
                    {"ambiguous", "conflict"},
                    operation=operation,
                ),
                candidates=candidates,
                facts=facts,
            )
        except (TypeError, ValueError) as exc:
            raise SupabaseError(f"{operation}_invalid_shape") from exc

    async def complete_correlation_preresolution(
        self,
        *,
        case_id: str,
        claim_token: str,
        lease_generation: int,
        disposition: str,
        recommendation: PreresolutionRecommendation | None,
    ) -> None:
        operation = "operator_correlation_preresolution_complete"
        if disposition not in {
            "recommended",
            "abstained",
            "suppressed_unmatched",
        }:
            raise ValueError("invalid correlation pre-resolution disposition")
        if disposition == "suppressed_unmatched":
            if recommendation is not None:
                raise ValueError("unmatched suppression cannot carry a recommendation")
            candidate_id = None
            evidence: list[dict[str, object]] = []
            model_name = None
            prompt_version = None
            decision_reason_code = None
        else:
            if recommendation is None or recommendation.status != disposition:
                raise ValueError("correlation pre-resolution result mismatch")
            candidate_id = recommendation.candidate_id
            evidence = [
                {"kind": fact.kind, "value": fact.value}
                for fact in recommendation.supporting_facts
            ]
            model_name = recommendation.model_name
            prompt_version = recommendation.prompt_version
            decision_reason_code = recommendation.decision_reason_code
        response = await self._request(
            "POST",
            "/rest/v1/rpc/complete_operator_correlation_preresolution",
            content=json.dumps(
                {
                    "p_webhook_event_id": case_id,
                    "p_claim_token": claim_token,
                    "p_lease_generation": lease_generation,
                    "p_disposition": disposition,
                    "p_recommended_purchase_intent_id": candidate_id,
                    "p_supporting_evidence": evidence,
                    "p_model_name": model_name,
                    "p_prompt_version": prompt_version,
                    "p_decision_reason_code": decision_reason_code,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1 or set(rows[0]) != {"recommendation_ref", "status"}:
            raise SupabaseError(f"{operation}_invalid_shape")
        if rows[0].get("status") != disposition:
            raise SupabaseError(f"{operation}_invalid_shape")
        recommendation_ref = rows[0].get("recommendation_ref")
        if disposition == "recommended":
            _required_uuid(
                {"recommendation_ref": recommendation_ref},
                "recommendation_ref",
                operation=operation,
            )
        elif recommendation_ref is not None:
            raise SupabaseError(f"{operation}_invalid_shape")

    async def release_correlation_preresolution(
        self,
        *,
        case_id: str,
        claim_token: str,
        lease_generation: int,
        failure_code: str,
    ) -> None:
        operation = "operator_correlation_preresolution_release"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/release_operator_correlation_preresolution",
            content=json.dumps(
                {
                    "p_webhook_event_id": case_id,
                    "p_claim_token": claim_token,
                    "p_lease_generation": lease_generation,
                    "p_failure_code": failure_code,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")

    async def claim_slack_correlation_notifications(
        self,
        *,
        tenant_ref: str,
        funnel_ref: str,
        worker_id: str,
        limit: int,
        lease_seconds: int,
        binding_version: int | None,
    ) -> list[SlackCorrelationNotificationClaim]:
        operation = "slack_correlation_projection_claim"
        if isinstance(limit, bool) or limit != 1:
            raise ValueError("limit must be exactly 1")
        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, int)
            or lease_seconds < 30
            or lease_seconds > 900
        ):
            raise ValueError("lease_seconds must be between 30 and 900")
        claim_payload = json.dumps(
            {
                "p_tenant_ref": tenant_ref,
                "p_funnel_ref": funnel_ref,
                "p_worker_id": worker_id,
                "p_limit": limit,
                "p_lease_seconds": lease_seconds,
                "p_binding_version": binding_version,
            }
        )
        response = await self._request(
            "POST",
            "/rest/v1/rpc/claim_slack_correlation_notifications_v2",
            content=claim_payload,
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        is_v3 = False
        if not rows:
            response = await self._request(
                "POST",
                "/rest/v1/rpc/claim_slack_correlation_notifications_v3",
                content=claim_payload,
            )
            if response.status_code != 200:
                raise SupabaseError(
                    f"{operation}_failed: HTTP {response.status_code}"
                )
            rows = _response_rows(response, operation=operation)
            is_v3 = True
        expected_keys = {
            "source_event_id",
            "source_event_type",
            "notification_contract_version",
            "outcome",
            "reason_code",
            "candidate_count",
            "occurred_at",
            "claim_token",
            "lease_generation",
        }
        if is_v3:
            expected_keys.add("recommendation_data")
        claims: list[SlackCorrelationNotificationClaim] = []
        for row in rows:
            if set(row) != expected_keys:
                raise SupabaseError(f"{operation}_invalid")
            outcome = _required_enum(
                row,
                "outcome",
                (
                    {"ambiguous", "conflict"}
                    if is_v3
                    else {"unmatched", "ambiguous", "conflict"}
                ),
                operation=operation,
            )
            source_event_id = _required_uuid(
                row, "source_event_id", operation=operation
            )
            claim_token = _required_uuid(row, "claim_token", operation=operation)
            candidate_count = _required_nonnegative_int(
                row, "candidate_count", operation=operation
            )
            lease_generation = _required_positive_int(
                row, "lease_generation", operation=operation
            )
            notification_contract_version = _required_positive_int(
                row, "notification_contract_version", operation=operation
            )
            if (
                is_v3 and notification_contract_version != 3
            ) or (
                not is_v3 and notification_contract_version not in {1, 2}
            ):
                raise SupabaseError(f"{operation}_invalid")
            recommendation = (
                _parse_correlation_recommendation(
                    row.get("recommendation_data"), operation=operation
                )
                if is_v3
                else None
            )
            occurred_text = _required_string(row, "occurred_at", operation=operation)
            try:
                occurred_at = datetime.fromisoformat(
                    occurred_text.replace("Z", "+00:00")
                )
            except ValueError as exc:
                raise SupabaseError(f"{operation}_invalid") from exc
            if occurred_at.tzinfo is None:
                raise SupabaseError(f"{operation}_invalid")
            if (
                (outcome == "unmatched" and candidate_count != 0)
                or (outcome == "ambiguous" and candidate_count < 2)
                or (outcome == "conflict" and candidate_count < 1)
            ):
                raise SupabaseError(f"{operation}_invalid")
            claims.append(
                SlackCorrelationNotificationClaim(
                    source_event_id=source_event_id,
                    source_event_type=_required_enum(
                        row,
                        "source_event_type",
                        {
                            "PURCHASE_APPROVED",
                            "PURCHASE_OUT_OF_SHOPPING_CART",
                            "PURCHASE_CANCELED",
                        },
                        operation=operation,
                    ),
                    notification_contract_version=notification_contract_version,
                    outcome=outcome,
                    reason_code=_required_string(
                        row, "reason_code", operation=operation
                    ),
                    candidate_count=candidate_count,
                    occurred_at=occurred_at,
                    claim_token=claim_token,
                    lease_generation=lease_generation,
                    recommendation=recommendation,
                )
            )
        return claims

    async def complete_slack_correlation_notification(
        self,
        *,
        source_event_id: str,
        claim_token: str,
        lease_generation: int,
        notification_id: str,
    ) -> None:
        await self._finalize_slack_correlation_notification(
            operation="complete_slack_correlation_notification",
            payload={
                "p_source_event_id": source_event_id,
                "p_claim_token": claim_token,
                "p_lease_generation": lease_generation,
                "p_notification_id": notification_id,
            },
        )

    async def release_slack_correlation_notification(
        self,
        *,
        source_event_id: str,
        claim_token: str,
        lease_generation: int,
        failure_code: str,
    ) -> None:
        await self._finalize_slack_correlation_notification(
            operation="release_slack_correlation_notification",
            payload={
                "p_source_event_id": source_event_id,
                "p_claim_token": claim_token,
                "p_lease_generation": lease_generation,
                "p_failure_code": failure_code,
            },
        )

    async def list_unattended_human_handoffs(
        self,
        *,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        since: str,
        limit: int = 200,
    ) -> list[UnattendedHandoff]:
        """Las derivaciones sin atender de la bandeja, la mas nueva por conversacion.

        ``list_unattended_human_handoffs_v1`` (20261103001000, E-309): solo
        lectura, sin nada de la persona. La usa el aviso de derivaciones sin
        atender (``bridge.handoff_wait_alerts``).
        """
        operation = "unattended_human_handoffs"
        for value in (chatwoot_account_id, chatwoot_inbox_id, limit):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError("invalid unattended handoff query")
        if limit > 500 or not isinstance(since, str) or not since:
            raise ValueError("invalid unattended handoff query")
        response = await self._request(
            "POST",
            "/rest/v1/rpc/list_unattended_human_handoffs_v1",
            content=json.dumps(
                {
                    "p_chatwoot_account_id": chatwoot_account_id,
                    "p_chatwoot_inbox_id": chatwoot_inbox_id,
                    "p_since": since,
                    "p_limit": limit,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        expected_keys = {
            "handoff_request_id",
            "external_conversation_id",
            "primary_reason_code",
            "detail_reason_code",
            "created_at",
        }
        handoffs: list[UnattendedHandoff] = []
        for row in rows:
            if set(row) != expected_keys:
                raise SupabaseError(f"{operation}_invalid")
            created_text = _required_string(row, "created_at", operation=operation)
            try:
                created_at = datetime.fromisoformat(created_text.replace("Z", "+00:00"))
            except ValueError as exc:
                raise SupabaseError(f"{operation}_invalid") from exc
            if created_at.tzinfo is None:
                raise SupabaseError(f"{operation}_invalid")
            handoffs.append(
                UnattendedHandoff(
                    handoff_request_id=_required_uuid(
                        row, "handoff_request_id", operation=operation
                    ),
                    external_conversation_id=_required_positive_int(
                        row, "external_conversation_id", operation=operation
                    ),
                    primary_reason_code=_required_enum(
                        row,
                        "primary_reason_code",
                        {
                            "explicit_human_request",
                            "commercial_exception",
                            "policy_requires_human",
                        },
                        operation=operation,
                    ),
                    detail_reason_code=_optional_string(
                        row, "detail_reason_code", operation=operation
                    ),
                    created_at=created_at,
                )
            )
        return handoffs

    async def get_segment_entry_answers(
        self,
        *,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        chatwoot_conversation_id: int,
    ) -> dict[str, str]:
        """Lo que contesto una conversacion a la pregunta de entrada, por segmento.

        ``get_segment_entry_answers_v1`` (20261103001500, E-317,
        ``campaign-inbound-entry-v1``): solo lectura, sin nada de la persona.
        """
        operation = "segment_entry_answers"
        for value in (chatwoot_account_id, chatwoot_inbox_id, chatwoot_conversation_id):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError("invalid segment entry answers query")
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_segment_entry_answers_v1",
            content=json.dumps(
                {
                    "p_chatwoot_account_id": chatwoot_account_id,
                    "p_chatwoot_inbox_id": chatwoot_inbox_id,
                    "p_chatwoot_conversation_id": chatwoot_conversation_id,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        answers: dict[str, str] = {}
        for row in _response_rows(response, operation=operation):
            if set(row) != {"segment_key", "answer"}:
                raise SupabaseError(f"{operation}_invalid")
            key = _required_string(row, "segment_key", operation=operation)
            answers[key] = _required_enum(row, "answer", {"si", "no"}, operation=operation)
        return answers

    async def record_segment_entry_answer(
        self,
        *,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        chatwoot_conversation_id: int,
        segment_key: str,
        answer: str,
    ) -> str:
        """Registrar la respuesta a la pregunta de entrada (D4 de E-319).

        ``record_segment_entry_answer_v1`` (20261103001500, E-317). Idempotente:
        la primera respuesta queda, y una segunda devuelve ``replayed``.
        """
        operation = "record_segment_entry_answer"
        for value in (chatwoot_account_id, chatwoot_inbox_id, chatwoot_conversation_id):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError("invalid segment entry answer")
        if answer not in ("si", "no") or not isinstance(segment_key, str) or not segment_key:
            raise ValueError("invalid segment entry answer")
        response = await self._request(
            "POST",
            "/rest/v1/rpc/record_segment_entry_answer_v1",
            content=json.dumps(
                {
                    "p_chatwoot_account_id": chatwoot_account_id,
                    "p_chatwoot_inbox_id": chatwoot_inbox_id,
                    "p_chatwoot_conversation_id": chatwoot_conversation_id,
                    "p_segment_key": segment_key,
                    "p_answer": answer,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1 or set(rows[0]) != {"outcome", "answer"}:
            raise SupabaseError(f"{operation}_invalid")
        _required_enum(rows[0], "answer", {"si", "no"}, operation=operation)
        return _required_enum(rows[0], "outcome", {"recorded", "replayed"}, operation=operation)

    async def get_live_agent_knowledge(self, instance: dict[str, str]) -> dict[str, object]:
        """La version viva publicada del conocimiento (``get_live_agent_knowledge_v1``, live-knowledge-v1).

        Solo lectura. Devuelve ``{"knowledge": <fila o null>}``; lo demas lo decide la fuente viva.
        """
        operation = "live_agent_knowledge"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_live_agent_knowledge_v1",
            content=json.dumps({"p_instance": instance}),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        payload = response.json()
        if not isinstance(payload, dict) or "knowledge" not in payload or not (
            payload["knowledge"] is None or isinstance(payload["knowledge"], dict)
        ):
            raise SupabaseError(f"{operation}_invalid")
        return payload

    async def get_live_agent_campaigns(self, instance: dict[str, str]) -> dict[str, object]:
        """La campana publicada de la instancia (``get_live_agent_campaigns_v1``, E-355).

        Solo lectura. Devuelve ``{"campaigns": [...]}``; lo demas lo decide el catalogo vivo.
        """
        operation = "live_agent_campaigns"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_live_agent_campaigns_v1",
            content=json.dumps({"p_instance": instance}),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("campaigns"), list):
            raise SupabaseError(f"{operation}_invalid")
        return payload

    async def get_live_agent_global_pauses(self, instance: dict[str, str]) -> dict[str, object]:
        """Las pausas vivas del agente (``get_live_agent_global_pauses_v1``, agent-global-pause-v1).

        Solo lectura. Devuelve ``{"pauses": [...]}``; la forma de cada una la valida ``LivePauses``.
        """
        operation = "live_agent_global_pauses"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_live_agent_global_pauses_v1",
            content=json.dumps({"p_instance": instance}),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("pauses"), list):
            raise SupabaseError(f"{operation}_invalid")
        return payload

    async def record_agent_global_pause_hold(
        self, instance: dict[str, str], *, pause_id: str, conversation_id: int
    ) -> str:
        """Una conversacion que el turno dejo para el equipo por una pausa (``record_agent_global_pause_hold_v1``).

        Devuelve ``recorded``, ``repeated`` o ``not_active``.
        """
        operation = "agent_global_pause_hold"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/record_agent_global_pause_hold_v1",
            content=json.dumps(
                {
                    "p_instance": instance,
                    "p_pause_id": pause_id,
                    "p_conversation_id": conversation_id,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        payload = response.json()
        outcome = payload.get("outcome") if isinstance(payload, dict) else None
        if outcome not in {"recorded", "repeated", "not_active"}:
            raise SupabaseError(f"{operation}_invalid")
        return str(outcome)

    async def get_live_agent_temporary_instruction(self, instance: dict[str, str]) -> dict[str, object]:
        """La instruccion temporal publicada y vigente (``get_live_agent_temporary_instruction_v1``, 5.3 de Z1).

        Solo lectura. Devuelve ``{"instruction": {...} | None}``; lo demas lo decide la lectura viva.
        """
        operation = "live_agent_temporary_instruction"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_live_agent_temporary_instruction_v1",
            content=json.dumps({"p_instance": instance}),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        payload = response.json()
        if not isinstance(payload, dict) or "instruction" not in payload or not (
            payload["instruction"] is None or isinstance(payload["instruction"], dict)
        ):
            raise SupabaseError(f"{operation}_invalid")
        return payload

    async def get_live_keyword_rules(self, instance: dict[str, str]) -> dict[str, object]:
        """Las reglas de palabra clave publicadas (``get_live_keyword_rules_v1``, keyword-rules-v1).

        Solo lectura. Devuelve ``{"rules": [...]}``; lo demas lo decide ``KeywordRules``.
        """
        operation = "live_keyword_rules"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_live_keyword_rules_v1",
            content=json.dumps({"p_instance": instance}),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("rules"), list):
            raise SupabaseError(f"{operation}_invalid")
        return payload

    async def get_agent_campaign_rests(self, instance: dict[str, str]) -> dict[str, object]:
        """Las campanas en reposo con bloque minimo (``get_agent_campaign_rests_v1``, 4.8).

        Solo lectura: las pausadas y las terminadas hace menos de 14 dias que traen
        ``bloque_minimo``. Devuelve ``{"campaigns": [...]}``; lo demas lo decide el catalogo vivo.
        """
        operation = "agent_campaign_rests"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_agent_campaign_rests_v1",
            content=json.dumps({"p_instance": instance}),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        payload = response.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("campaigns"), list):
            raise SupabaseError(f"{operation}_invalid")
        return payload

    async def claim_slack_handoff_notifications(
        self,
        *,
        worker_id: str,
        limit: int,
        lease_seconds: int,
    ) -> list[SlackHandoffNotificationClaim]:
        """Lease the next human handoff that still owes its Slack card (HND-001)."""
        operation = "slack_handoff_projection_claim"
        if isinstance(limit, bool) or limit != 1:
            raise ValueError("limit must be exactly 1")
        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, int)
            or lease_seconds < 30
            or lease_seconds > 900
        ):
            raise ValueError("lease_seconds must be between 30 and 900")
        response = await self._request(
            "POST",
            "/rest/v1/rpc/claim_slack_handoff_notifications",
            content=json.dumps(
                {
                    "p_worker_id": worker_id,
                    "p_limit": limit,
                    "p_lease_seconds": lease_seconds,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        expected_keys = {
            "handoff_request_id",
            "external_conversation_id",
            "primary_reason_code",
            "detail_reason_code",
            "occurred_at",
            "claim_token",
            "lease_generation",
        }
        claims: list[SlackHandoffNotificationClaim] = []
        for row in rows:
            if set(row) != expected_keys:
                raise SupabaseError(f"{operation}_invalid")
            occurred_text = _required_string(row, "occurred_at", operation=operation)
            try:
                occurred_at = datetime.fromisoformat(
                    occurred_text.replace("Z", "+00:00")
                )
            except ValueError as exc:
                raise SupabaseError(f"{operation}_invalid") from exc
            if occurred_at.tzinfo is None:
                raise SupabaseError(f"{operation}_invalid")
            claims.append(
                SlackHandoffNotificationClaim(
                    handoff_request_id=_required_uuid(
                        row, "handoff_request_id", operation=operation
                    ),
                    external_conversation_id=_required_positive_int(
                        row, "external_conversation_id", operation=operation
                    ),
                    primary_reason_code=_required_enum(
                        row,
                        "primary_reason_code",
                        {
                            "explicit_human_request",
                            "commercial_exception",
                            "policy_requires_human",
                        },
                        operation=operation,
                    ),
                    detail_reason_code=_optional_string(
                        row, "detail_reason_code", operation=operation
                    ),
                    occurred_at=occurred_at,
                    claim_token=_required_uuid(
                        row, "claim_token", operation=operation
                    ),
                    lease_generation=_required_positive_int(
                        row, "lease_generation", operation=operation
                    ),
                )
            )
        return claims

    async def complete_slack_handoff_notification(
        self,
        *,
        handoff_request_id: str,
        claim_token: str,
        lease_generation: int,
        notification_id: str,
    ) -> None:
        # Mismo contrato de respuesta ({"applied": true}) que las correlaciones.
        await self._finalize_slack_correlation_notification(
            operation="complete_slack_handoff_notification",
            payload={
                "p_handoff_request_id": handoff_request_id,
                "p_claim_token": claim_token,
                "p_lease_generation": lease_generation,
                "p_notification_id": notification_id,
            },
        )

    async def release_slack_handoff_notification(
        self,
        *,
        handoff_request_id: str,
        claim_token: str,
        lease_generation: int,
        failure_code: str,
    ) -> None:
        await self._finalize_slack_correlation_notification(
            operation="release_slack_handoff_notification",
            payload={
                "p_handoff_request_id": handoff_request_id,
                "p_claim_token": claim_token,
                "p_lease_generation": lease_generation,
                "p_failure_code": failure_code,
            },
        )

    async def _finalize_slack_correlation_notification(
        self, *, operation: str, payload: dict[str, Any]
    ) -> None:
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps(payload),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if rows != [{"applied": True}]:
            raise SupabaseError(f"{operation}_invalid_row")

    async def list_unresolved_purchase_intent_correlations(
        self,
        *,
        tenant_ref: str,
        funnel_ref: str,
        limit: int = 20,
        webhook_event_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Read masked unresolved correlation evidence without creating an effect."""
        if isinstance(limit, bool) or limit < 1 or limit > 50:
            raise ValueError("limit must be between 1 and 50")
        expected_event_id = (
            _required_uuid(
                {"webhook_event_id": webhook_event_id},
                "webhook_event_id",
                operation="operator_unresolved_correlation_list",
            )
            if webhook_event_id is not None
            else None
        )
        tenant = _required_string(
            {"tenant_ref": tenant_ref},
            "tenant_ref",
            operation="operator_unresolved_correlation_list",
        )
        funnel = _required_string(
            {"funnel_ref": funnel_ref},
            "funnel_ref",
            operation="operator_unresolved_correlation_list",
        )
        return await self._read_operator_correlation_rpc(
            operation="operator_unresolved_correlation_list",
            path="/rest/v1/rpc/list_operator_unresolved_correlations",
            payload={
                "p_tenant_ref": tenant,
                "p_funnel_ref": funnel,
                "p_limit": limit,
                "p_webhook_event_id": expected_event_id,
            },
        )

    async def get_unresolved_purchase_intent_correlation(
        self,
        *,
        tenant_ref: str,
        funnel_ref: str,
        webhook_event_id: str,
    ) -> dict[str, Any] | None:
        """Read one exact unresolved correlation, or return no result."""
        expected_id = _required_uuid(
            {"webhook_event_id": webhook_event_id},
            "webhook_event_id",
            operation="unresolved_purchase_intent_correlation_get",
        )
        tenant = _required_string(
            {"tenant_ref": tenant_ref},
            "tenant_ref",
            operation="operator_unresolved_correlation_get",
        )
        funnel = _required_string(
            {"funnel_ref": funnel_ref},
            "funnel_ref",
            operation="operator_unresolved_correlation_get",
        )
        rows = await self._read_operator_correlation_rpc(
            operation="operator_unresolved_correlation_get",
            path="/rest/v1/rpc/get_operator_unresolved_correlation",
            payload={
                "p_tenant_ref": tenant,
                "p_funnel_ref": funnel,
                "p_webhook_event_id": expected_id,
            },
        )
        if len(rows) > 1:
            raise SupabaseError("unresolved_purchase_intent_correlation_get_ambiguous")
        return rows[0] if rows else None

    async def prepare_operator_correlation_resolution(
        self,
        *,
        tenant_ref: str,
        funnel_ref: str,
        actor_ref: str,
        idempotency_key: str,
        webhook_event_id: str,
        action: str,
        selected_purchase_intent_id: str | None,
        verification_basis: str,
    ) -> dict[str, Any]:
        """Prepare an expiring command without applying a resolution."""
        operation = "operator_correlation_resolution_prepare"
        tenant = _required_string(
            {"tenant_ref": tenant_ref}, "tenant_ref", operation=operation
        )
        funnel = _required_string(
            {"funnel_ref": funnel_ref}, "funnel_ref", operation=operation
        )
        actor = _required_string(
            {"actor_ref": actor_ref}, "actor_ref", operation=operation
        )
        expected_idempotency_key = _required_uuid(
            {"idempotency_key": idempotency_key},
            "idempotency_key",
            operation=operation,
        )
        event_id = _required_uuid(
            {"webhook_event_id": webhook_event_id},
            "webhook_event_id",
            operation=operation,
        )
        candidate_id = None
        if selected_purchase_intent_id is not None:
            candidate_id = _required_uuid(
                {"selected_purchase_intent_id": selected_purchase_intent_id},
                "selected_purchase_intent_id",
                operation=operation,
            )
        response = await self._request(
            "POST",
            "/rest/v1/rpc/prepare_operator_correlation_resolution",
            content=json.dumps(
                {
                    "p_tenant_ref": tenant,
                    "p_funnel_ref": funnel,
                    "p_actor_ref": actor,
                    "p_idempotency_key": expected_idempotency_key,
                    "p_webhook_event_id": event_id,
                    "p_action": action,
                    "p_selected_purchase_intent_id": candidate_id,
                    "p_verification_basis": verification_basis,
                }
            ),
        )
        if response.status_code != 200:
            _raise_operator_correlation_resolution_error(
                response, operation=operation
            )
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1 or not isinstance(rows[0].get("command_data"), dict):
            raise SupabaseError(f"{operation}_invalid_shape")
        return rows[0]["command_data"]

    async def confirm_operator_correlation_resolution(
        self,
        *,
        tenant_ref: str,
        funnel_ref: str,
        actor_ref: str,
        command_id: str,
        expected_action: str,
        expected_purchase_intent_id: str | None,
    ) -> dict[str, Any]:
        """Apply one immutable prepared command or replay its result."""
        operation = "operator_correlation_resolution_confirm"
        tenant = _required_string(
            {"tenant_ref": tenant_ref}, "tenant_ref", operation=operation
        )
        funnel = _required_string(
            {"funnel_ref": funnel_ref}, "funnel_ref", operation=operation
        )
        actor = _required_string(
            {"actor_ref": actor_ref}, "actor_ref", operation=operation
        )
        expected_command_id = _required_uuid(
            {"command_id": command_id}, "command_id", operation=operation
        )
        expected_intent_id = None
        if expected_purchase_intent_id is not None:
            expected_intent_id = _required_uuid(
                {"expected_purchase_intent_id": expected_purchase_intent_id},
                "expected_purchase_intent_id",
                operation=operation,
            )
        response = await self._request(
            "POST",
            "/rest/v1/rpc/confirm_operator_correlation_resolution",
            content=json.dumps(
                {
                    "p_tenant_ref": tenant,
                    "p_funnel_ref": funnel,
                    "p_actor_ref": actor,
                    "p_command_id": expected_command_id,
                    "p_expected_action": expected_action,
                    "p_expected_purchase_intent_id": expected_intent_id,
                }
            ),
        )
        if response.status_code != 200:
            _raise_operator_correlation_resolution_error(
                response, operation=operation
            )
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1 or not isinstance(rows[0].get("resolution_data"), dict):
            raise SupabaseError(f"{operation}_invalid_shape")
        return rows[0]["resolution_data"]

    async def _read_operator_correlation_rpc(
        self,
        *,
        operation: str,
        path: str,
        payload: dict[str, Any],
    ) -> list[dict[str, Any]]:
        response = await self._request(
            "POST",
            path,
            content=json.dumps(payload),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        result: list[dict[str, Any]] = []
        for row in rows:
            case_data = row.get("case_data")
            if not isinstance(case_data, dict):
                raise SupabaseError(f"{operation}_invalid_shape")
            result.append(case_data)
        return result

    # automation-expert-read-v1. Las dos lecturas que no reciben datos de una
    # persona van por GET, que PostgREST corre en una transaccion de solo
    # lectura; la busqueda va por POST para que el nombre viaje en el cuerpo y
    # nunca en una URL. La marca de instancia la arma el bridge.
    async def read_automation_expert_flows_v1(
        self, *, instance: dict[str, object]
    ) -> dict[str, Any]:
        operation = "automation_expert_flows"
        response = await self._request(
            "GET",
            "/rest/v1/rpc/read_automation_expert_flows_v1",
            params={"p_instance": json.dumps(instance, separators=(",", ":"))},
        )
        value = _automation_expert_value(response, operation=operation)
        if not isinstance(value, dict):
            raise SupabaseError(f"{operation}_invalid_shape")
        return value

    async def find_automation_expert_lead_v1(
        self,
        *,
        instance: dict[str, object],
        conversation: int | None,
        issuance_ulid: str | None,
        name: str | None,
    ) -> dict[str, Any]:
        operation = "automation_expert_lookup"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/find_automation_expert_lead_v1",
            content=json.dumps(
                {
                    "p_instance": instance,
                    "p_conversation": conversation,
                    "p_issuance_ulid": issuance_ulid,
                    "p_name": name,
                },
                ensure_ascii=False,
            ),
        )
        value = _automation_expert_value(response, operation=operation)
        if not isinstance(value, dict):
            raise SupabaseError(f"{operation}_invalid_shape")
        return value

    async def read_automation_expert_lead_history_v1(
        self, *, instance: dict[str, object], lead_ref: str
    ) -> dict[str, Any] | None:
        operation = "automation_expert_history"
        response = await self._request(
            "GET",
            "/rest/v1/rpc/read_automation_expert_lead_history_v1",
            params={
                "p_instance": json.dumps(instance, separators=(",", ":")),
                "p_lead_ref": str(uuid.UUID(lead_ref)),
            },
        )
        value = _automation_expert_value(response, operation=operation)
        if value is not None and not isinstance(value, dict):
            raise SupabaseError(f"{operation}_invalid_shape")
        return value

    # automation-expert-read-v1 1.2.0 (migracion 20261025000100): el motor
    # nativo y las ventas por flujo, de solo lectura.
    async def read_automation_expert_native_flows_v1(
        self, *, instance: dict[str, object]
    ) -> dict[str, Any]:
        operation = "automation_expert_native_flows"
        response = await self._request(
            "GET",
            "/rest/v1/rpc/read_automation_expert_native_flows_v1",
            params={"p_instance": json.dumps(instance, separators=(",", ":"))},
        )
        value = _automation_expert_value(response, operation=operation)
        if not isinstance(value, dict):
            raise SupabaseError(f"{operation}_invalid_shape")
        return value

    async def read_automation_expert_native_history_v1(
        self, *, instance: dict[str, object], lead_ref: str
    ) -> dict[str, Any] | None:
        operation = "automation_expert_native_history"
        response = await self._request(
            "GET",
            "/rest/v1/rpc/read_automation_expert_native_history_v1",
            params={
                "p_instance": json.dumps(instance, separators=(",", ":")),
                "p_lead_ref": str(uuid.UUID(lead_ref)),
            },
        )
        value = _automation_expert_value(response, operation=operation)
        if value is not None and not isinstance(value, dict):
            raise SupabaseError(f"{operation}_invalid_shape")
        return value

    async def read_flow_sales_v1(
        self, *, instance: dict[str, object], since: datetime
    ) -> dict[str, Any]:
        operation = "flow_sales"
        response = await self._request(
            "GET",
            "/rest/v1/rpc/read_flow_sales_v1",
            params={
                "p_instance": json.dumps(instance, separators=(",", ":")),
                "p_since": since.astimezone(UTC).isoformat(),
            },
        )
        value = _automation_expert_value(response, operation=operation)
        if not isinstance(value, dict):
            raise SupabaseError(f"{operation}_invalid_shape")
        return value

    async def list_due_hotmart_abandonment_reevaluations(
        self,
        *,
        now: str,
        batch_size: int,
        include_precheckout: bool = False,
    ) -> list[str]:
        """List due timer IDs without exposing purchase-intent PII."""
        operation = "hotmart_abandonment_reevaluation_due_list"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/list_due_hotmart_abandonment_reevaluations_v2",
            content=json.dumps(
                {
                    "p_now": now,
                    "p_batch_size": batch_size,
                    "p_include_precheckout": include_precheckout,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        ids: list[str] = []
        for row in rows:
            reevaluation_id = _required_uuid(
                row, "reevaluation_id", operation=operation
            )
            if reevaluation_id in ids:
                raise SupabaseError(f"{operation}_duplicate_id")
            ids.append(reevaluation_id)
        return ids

    async def reevaluate_hotmart_abandonment_timer(
        self,
        *,
        reevaluation_id: str,
        now: str,
    ) -> HotmartAbandonmentReevaluationResult:
        """Re-read one due intent and terminalize its timer idempotently."""
        operation = "hotmart_abandonment_timer_reevaluation"
        expected_id = _required_uuid(
            {"reevaluation_id": reevaluation_id},
            "reevaluation_id",
            operation=operation,
        )
        response = await self._request(
            "POST",
            "/rest/v1/rpc/reevaluate_hotmart_abandonment_timer",
            content=json.dumps(
                {"p_reevaluation_id": expected_id, "p_now": now}
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        result_id = _required_uuid(row, "reevaluation_id", operation=operation)
        status = _required_enum(
            row, "reevaluation_status", {"completed"}, operation=operation
        )
        outcome = _required_enum(
            row,
            "reevaluation_outcome",
            {
                "cancelled_purchased",
                "blocked_not_authorized",
                "blocked_contact_binding_missing",
                "cancelled_intent_changed",
                "superseded_by_provider_event",
                "blocked_contact",
                "blocked_identity",
                "blocked_handoff",
                "budget_consumed",
                "command_reserved",
            },
            operation=operation,
        )
        completed_at = _required_string(row, "completed_at", operation=operation)
        replayed = row.get("replayed")
        if result_id != expected_id or not isinstance(replayed, bool):
            raise SupabaseError(f"{operation}_invalid_row")
        return HotmartAbandonmentReevaluationResult(
            reevaluation_id=result_id,
            status=status,
            outcome=outcome,
            completed_at=completed_at,
            replayed=replayed,
        )

    async def get_precheckout_delayed_one_shot_command(
        self,
        *,
        reevaluation_id: str,
    ) -> PrecheckoutDelayedOneShotCommand:
        """Read the exact sender context for one reserved precheckout command."""
        operation = "precheckout_delayed_one_shot_command"
        expected_id = _required_uuid(
            {"reevaluation_id": reevaluation_id},
            "reevaluation_id",
            operation=operation,
        )
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_precheckout_delayed_one_shot_command",
            content=json.dumps({"p_reevaluation_id": expected_id}),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        send_authorized = row.get("send_authorized")
        if not isinstance(send_authorized, bool):
            raise SupabaseError(f"{operation}_invalid_row")
        authorization_reason = _optional_enum(
            row,
            "authorization_reason",
            {
                "command_terminal",
                "template_metadata_mismatch",
                "cancelled_purchased",
                "cancelled_intent_changed",
                "superseded_by_provider_event",
                "blocked_identity",
                "blocked_not_authorized",
                "blocked_contact_binding_missing",
                "blocked_contact",
                "blocked_handoff",
            },
            operation=operation,
        )
        buyer_name = _optional_string(row, "buyer_name", operation=operation)
        buyer_email = _optional_string(row, "buyer_email", operation=operation)
        product_name = _optional_string(row, "product_name", operation=operation)
        if send_authorized:
            if (
                authorization_reason is not None
                or not buyer_name
                or not buyer_email
                or not product_name
            ):
                raise SupabaseError(f"{operation}_invalid_authorization")
        elif authorization_reason is None or any(
            value is not None for value in (buyer_name, buyer_email, product_name)
        ):
            raise SupabaseError(f"{operation}_invalid_authorization")
        return PrecheckoutDelayedOneShotCommand(
            command_id=_required_uuid(row, "command_id", operation=operation),
            command_status=_required_enum(
                row,
                "command_status",
                {"request_started", "accepted_by_chatwoot", "delivery_unknown"},
                operation=operation,
            ),
            target_phone=_required_string(row, "target_phone", operation=operation),
            buyer_name=buyer_name,
            buyer_email=buyer_email,
            product_name=product_name,
            template_name=_required_string(row, "template_name", operation=operation),
            template_language=_required_string(
                row, "template_language", operation=operation
            ),
            template_category=_required_string(
                row, "template_category", operation=operation
            ),
            copy_version=_required_string(row, "copy_version", operation=operation),
            send_authorized=send_authorized,
            authorization_reason=authorization_reason,
        )


    async def resume_paused_conversation(
        self,
        *,
        external_conversation_id: int,
        command_key: str,
        reason_code: str,
        quiet_seconds: int | None,
        max_resumes: int = 3,
    ) -> ConversationResumeResult:
        """Lift the durable human pause so the agent can be admitted again."""
        operation = "conversation_resume"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/resume_paused_conversation",
            content=json.dumps(
                {
                    "p_external_conversation_id": external_conversation_id,
                    "p_command_key": command_key,
                    "p_reason_code": reason_code,
                    "p_quiet_seconds": quiet_seconds,
                    "p_max_resumes": max_resumes,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"conversation_resume_failed: HTTP {response.status_code}"
            )
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError("conversation_resume_invalid_shape")
        row = rows[0]
        outcome = row.get("outcome")
        if outcome not in {
            "resumed",
            "replayed",
            "already_active",
            "blocked_contact",
            # La RPC la devuelve desde 20260923000100 (el tope anti-loop) y el
            # cliente no la aceptaba: daba SupabaseError, y en el camino de la
            # etiqueta (E-571) eso reintentaba la entrega 8 veces (E-577).
            "blocked_resume_limit",
            "blocked_pending_handoff",
            "not_found",
        }:
            raise SupabaseError("conversation_resume_invalid_outcome")
        return ConversationResumeResult(
            outcome=outcome,
            conversation_id=row.get("resumed_conversation_id"),
            commercial_case_id=row.get("resumed_commercial_case_id"),
            resume_event_id=row.get("resume_event_id"),
        )

    async def resume_paused_conversation_by_operator(
        self,
        *,
        external_conversation_id: int,
        command_key: str,
        max_resumes: int = 3,
    ) -> ConversationResumeResult:
        """Reanudar por una decision vista de una persona (la etiqueta sacada).

        E-577 (parte 1 de E-539 y D-2 del PR #468):
        ``resume_paused_conversation_by_operator_v1`` (migracion
        20261128200000) devuelve ``not_paused`` sin escribir nada si la
        conversacion del setter no estaba pausada (o esta cerrada, completada
        o bloqueada); si lo estaba, marca atendida la derivacion ``projected``
        que nadie contesto y delega en ``resume_paused_conversation`` con
        ``operator_request``.
        """
        operation = "conversation_resume_by_operator"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/resume_paused_conversation_by_operator_v1",
            content=json.dumps(
                {
                    "p_external_conversation_id": external_conversation_id,
                    "p_command_key": command_key,
                    "p_max_resumes": max_resumes,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"conversation_resume_by_operator_failed: HTTP {response.status_code}"
            )
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError("conversation_resume_by_operator_invalid_shape")
        row = rows[0]
        outcome = row.get("outcome")
        if outcome not in CONVERSATION_RESUME_BY_OPERATOR_OUTCOMES:
            raise SupabaseError("conversation_resume_by_operator_invalid_outcome")
        return ConversationResumeResult(
            outcome=outcome,
            conversation_id=row.get("resumed_conversation_id"),
            commercial_case_id=row.get("resumed_commercial_case_id"),
            resume_event_id=row.get("resume_event_id"),
        )

    async def close_resolved_conversation(
        self,
        *,
        external_conversation_id: int,
        command_key: str,
    ) -> ConversationCloseResult:
        """Cerrar la conversacion del setter que el equipo resolvio en Chatwoot.

        Parte 3 de E-539: ``close_resolved_conversation_v1`` (migracion
        20261128300000) cierra solo una conversacion que tomo el equipo
        (``human_takeover``) y libera al contacto: ``completed``, sin
        ``human_takeover``, ``draft_only`` y la derivacion ``projected``
        atendida. No toca el caso.
        """
        operation = "conversation_close_resolved"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/close_resolved_conversation_v1",
            content=json.dumps(
                {
                    "p_external_conversation_id": external_conversation_id,
                    "p_command_key": command_key,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"conversation_close_resolved_failed: HTTP {response.status_code}"
            )
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError("conversation_close_resolved_invalid_shape")
        row = rows[0]
        outcome = row.get("outcome")
        if outcome not in CONVERSATION_CLOSE_OUTCOMES:
            raise SupabaseError("conversation_close_resolved_invalid_outcome")
        return ConversationCloseResult(
            outcome=outcome,
            conversation_id=row.get("closed_conversation_id"),
            close_event_id=row.get("close_event_id"),
        )

    async def defer_registration_reminder_for_meta_health(
        self,
        *,
        action_id: str,
        worker_id: str,
        lease_generation: int,
        now: str,
        brake: str,
    ) -> str:
        """El freno por salud de Meta del recordatorio de un registro, con la lease vigente (T6, R2).

        ``defer_registration_reminder_for_meta_health_v1`` (20261128400000): ``diferido`` (una hora, sin gastar
        reintentos), ``tarde`` (esa hora cae despues del evento: el caso cierra) o ``no_es_recordatorio`` (no la
        toca). Se llama antes de reservar el intento.
        """
        operation = "registration_reminder_meta_health"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/defer_registration_reminder_for_meta_health_v1",
            content=json.dumps(
                {
                    "p_action_id": action_id,
                    "p_worker_id": worker_id,
                    "p_lease_generation": lease_generation,
                    "p_now": now,
                    "p_brake": brake,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1 or rows[0].get("outcome") not in REGISTRATION_REMINDER_HEALTH_OUTCOMES:
            raise SupabaseError(f"{operation}_invalid_shape")
        return str(rows[0]["outcome"])

    async def claim_conversation_reactivation(
        self,
        *,
        external_conversation_id: int,
        command_key: str,
        reason_code: str,
        template_name: str,
        template_language: str,
        last_inbound_message_id: int,
        inbound_age_seconds: int,
        quiet_seconds: int | None = None,
        max_reactivations: int = 1,
    ) -> ConversationReactivationClaim:
        """Reservar el envio de una plantilla de reactivacion."""
        operation = "conversation_reactivation_claim"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/claim_conversation_reactivation",
            content=json.dumps(
                {
                    "p_external_conversation_id": external_conversation_id,
                    "p_command_key": command_key,
                    "p_reason_code": reason_code,
                    "p_template_name": template_name,
                    "p_template_language": template_language,
                    "p_last_inbound_message_id": last_inbound_message_id,
                    "p_inbound_age_seconds": inbound_age_seconds,
                    "p_quiet_seconds": quiet_seconds,
                    "p_max_reactivations": max_reactivations,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"conversation_reactivation_claim_failed: HTTP {response.status_code}"
            )
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError("conversation_reactivation_claim_invalid_shape")
        row = rows[0]
        outcome = row.get("outcome")
        if outcome not in {
            "claimed",
            "replayed",
            "blocked_contact",
            "blocked_reactivation_limit",
            "blocked_pending_handoff",
            "not_found",
        }:
            raise SupabaseError("conversation_reactivation_claim_invalid_outcome")
        return ConversationReactivationClaim(
            outcome=outcome,
            reactivation_event_id=row.get("reactivation_event_id"),
            conversation_id=row.get("reactivated_conversation_id"),
            commercial_case_id=row.get("reactivated_commercial_case_id"),
        )

    async def mark_human_handoff_attended(
        self,
        *,
        external_conversation_id: int,
        attended_at: str,
    ) -> HumanHandoffAttendance:
        """Registrar que una persona del equipo atendio la derivacion.

        La llama el bridge cuando una persona escribe en la conversacion, que
        es el mismo evento por el que ya pausa la automatizacion. Mientras
        ninguna derivacion quede atendida, la reactivacion y la reanudacion se
        niegan a tocar la conversacion.
        """
        operation = "human_handoff_attendance"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/mark_human_handoff_attended",
            content=json.dumps(
                {
                    "p_external_conversation_id": external_conversation_id,
                    "p_attended_at": attended_at,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"human_handoff_attendance_failed: HTTP {response.status_code}"
            )
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError("human_handoff_attendance_invalid_shape")
        row = rows[0]
        outcome = row.get("outcome")
        if outcome not in {"attended", "noop", "not_found"}:
            raise SupabaseError("human_handoff_attendance_invalid_outcome")
        attended_count = row.get("attended_count")
        if not isinstance(attended_count, int) or isinstance(attended_count, bool):
            raise SupabaseError("human_handoff_attendance_invalid_count")
        return HumanHandoffAttendance(
            outcome=outcome,
            attended_count=attended_count,
            commercial_case_id=row.get("attended_commercial_case_id"),
        )

    async def record_agent_turn_provenance(
        self,
        *,
        tenant_ref: str,
        scope_ref: str,
        turn: AgentTurn,
        occurred_at: str,
        bridge_release: str,
        context_builder_version: str,
    ) -> AgentTurnProvenance:
        """Dejar anotado con que prompt contesto el agente en este turno.

        La RPC resuelve sola el release vigente --- el mas nuevo observado antes
        del turno --- y lo guarda desnormalizado, para que registrar un release
        nuevo no reescriba lo que ya se dijo de un turno viejo. La confianza de
        esa atribucion NO se afirma acá: se calcula despues comparando el mtime
        de los artefactos del release siguiente contra el momento del turno.
        """
        operation = "agent_turn_provenance"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/record_agent_turn_provenance_v1",
            content=json.dumps(
                {
                    "p_tenant_ref": tenant_ref,
                    "p_scope_ref": scope_ref,
                    "p_external_conversation_id": turn.external_conversation_id,
                    "p_turn_digest": turn.turn_digest,
                    "p_occurred_at": occurred_at,
                    "p_outcome": turn.outcome,
                    "p_model_requested": turn.model_requested,
                    "p_model_answered": turn.model_answered,
                    "p_bridge_release": bridge_release,
                    "p_context_builder_version": context_builder_version,
                    "p_context_digest": turn.context_digest,
                    "p_context_added": turn.context_added,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"agent_turn_provenance_failed: HTTP {response.status_code}"
            )
        # La RPC devuelve jsonb, asi que PostgREST manda el objeto pelado y no
        # una lista de filas: `_response_rows` no aplica.
        try:
            body = response.json()
        except ValueError:
            raise SupabaseError("agent_turn_provenance_invalid_body") from None
        if isinstance(body, list) and len(body) == 1 and isinstance(body[0], dict):
            body = body[0]
        if not isinstance(body, dict):
            raise SupabaseError("agent_turn_provenance_invalid_shape")
        outcome = body.get("outcome")
        if outcome not in {"recorded", "recorded_without_release", "replayed"}:
            raise SupabaseError(f"agent_turn_provenance_invalid_outcome: {operation}")
        ordinal = body.get("release_ordinal")
        if ordinal is not None and (
            not isinstance(ordinal, int) or isinstance(ordinal, bool)
        ):
            raise SupabaseError("agent_turn_provenance_invalid_ordinal")
        return AgentTurnProvenance(
            outcome=outcome,
            turn_id=body.get("turn_id"),
            release_digest=body.get("release_digest"),
            release_ordinal=ordinal,
        )

    async def get_agent_turn_provenance(
        self,
        *,
        tenant_ref: str,
        scope_ref: str,
        conversation_ids: list[int],
        window_start: str,
        window_end: str,
    ) -> dict[str, object]:
        """La procedencia del ultimo turno de cada conversacion de la ventana.

        Es lo que lee el paquete de revision diaria para poder decir con que
        version del agente se produjo lo que el revisor esta juzgando.
        """
        if not conversation_ids:
            return {}
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_agent_turn_provenance_v1",
            content=json.dumps(
                {
                    "p_tenant_ref": tenant_ref,
                    "p_scope_ref": scope_ref,
                    "p_conversation_ids": conversation_ids,
                    "p_window_start": window_start,
                    "p_window_end": window_end,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"agent_turn_provenance_read_failed: HTTP {response.status_code}"
            )
        try:
            body = response.json()
        except ValueError:
            raise SupabaseError("agent_turn_provenance_read_invalid_body") from None
        if isinstance(body, list) and len(body) == 1 and isinstance(body[0], dict):
            body = body[0]
        if not isinstance(body, dict):
            raise SupabaseError("agent_turn_provenance_read_invalid_shape")
        return body

    async def settle_conversation_reactivation(
        self,
        *,
        command_key: str,
        status: str,
        provider_message_id: int | None = None,
        failure_reason: str | None = None,
    ) -> ConversationReactivationSettlement:
        """Cerrar una reserva de reactivacion como entregada o fallida."""
        operation = "conversation_reactivation_settlement"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/settle_conversation_reactivation",
            content=json.dumps(
                {
                    "p_command_key": command_key,
                    "p_status": status,
                    "p_provider_message_id": provider_message_id,
                    "p_failure_reason": failure_reason,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(
                "conversation_reactivation_settlement_failed: "
                f"HTTP {response.status_code}"
            )
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(
                "conversation_reactivation_settlement_invalid_shape"
            )
        row = rows[0]
        outcome = row.get("outcome")
        if outcome not in {"settled", "not_found"}:
            raise SupabaseError(
                "conversation_reactivation_settlement_invalid_outcome"
            )
        return ConversationReactivationSettlement(
            outcome=outcome,
            reactivation_event_id=row.get("reactivation_event_id"),
        )

    async def claim_conversation_followup(
        self,
        *,
        external_conversation_id: int,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        external_user_id: str,
        contact_email: str | None,
        command_key: str,
        regime: str,
        template_name: str,
        template_language: str,
        coupon_code: str,
        last_inbound_message_id: int,
        last_outbound_message_id: int,
        inbound_age_seconds: int,
        issuance_ulid: str,
        phone_equivalence: bool = False,
        native_run: NativeSilenceRun | None = None,
    ) -> ConversationFollowupClaim:
        """Reservar el seguimiento con cupon y emitir su link de pago.

        Las barreras durables (compra por telefono o mail, derivacion sin
        atender, pausa, opt-out, uno solo por conversacion) viven en la RPC.
        Una reserva 'claimed' siempre trae el link: sin link no hay boton.

        Con ``phone_equivalence`` (solo el runtime con manifiesto) pega en
        claim_portable_conversation_followup_v1: la misma reserva, con el link
        emitido por reserve_portable_checkout_issuance_v2 (la intencion del
        movil y el opt-out buscados por las dos formas del telefono, 52/521 y
        54/549) y solo para una conversacion adoptada; si no lo es, devuelve
        'blocked_not_template_reply'. Mismo payload, misma lectura de la fila y
        mismos errores: cambia la RPC, y la operacion que nombra el error de
        una respuesta que no es una lista de filas. Sin el flag, la compartida
        de siempre.

        Con ``native_run`` (el barrido nativo, P22-3 de M16) pega en
        claim_flow_engine_silence_v1 (20261101000200): la portable derivada,
        con el flujo, la version y su sha256 delante, y las barreras del flujo
        (su control, su version, la cohorte y la bolsa). Exige
        ``phone_equivalence``: el nativo solo corre con manifiesto.
        """
        if native_run is not None:
            if not phone_equivalence:
                raise ValueError("native_run requires phone_equivalence")
            operation = "flow_engine_silence_claim"
            path = "/rest/v1/rpc/claim_flow_engine_silence_v1"
        elif phone_equivalence:
            operation = "portable_conversation_followup_claim"
            path = "/rest/v1/rpc/claim_portable_conversation_followup_v1"
        else:
            operation = "conversation_followup_claim"
            path = "/rest/v1/rpc/claim_conversation_followup_v1"
        native_args: dict[str, object] = (
            {
                "p_flow_id": native_run.flow_id,
                "p_version": native_run.version,
                "p_definition_sha256": native_run.definition_sha256,
            }
            if native_run is not None
            else {}
        )
        response = await self._request(
            "POST",
            path,
            content=json.dumps(
                {
                    **native_args,
                    "p_external_conversation_id": external_conversation_id,
                    "p_chatwoot_account_id": chatwoot_account_id,
                    "p_chatwoot_inbox_id": chatwoot_inbox_id,
                    "p_external_user_id": external_user_id,
                    "p_contact_email": contact_email,
                    "p_command_key": command_key,
                    "p_regime": regime,
                    "p_template_name": template_name,
                    "p_template_language": template_language,
                    "p_coupon_code": coupon_code,
                    "p_last_inbound_message_id": last_inbound_message_id,
                    "p_last_outbound_message_id": last_outbound_message_id,
                    "p_inbound_age_seconds": inbound_age_seconds,
                    "p_issuance_ulid": issuance_ulid,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"conversation_followup_claim_failed: HTTP {response.status_code}"
            )
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError("conversation_followup_claim_invalid_shape")
        row = rows[0]
        outcome = row.get("outcome")
        if outcome not in FOLLOWUP_CLAIM_OUTCOMES:
            raise SupabaseError("conversation_followup_claim_invalid_outcome")
        claim = ConversationFollowupClaim(
            outcome=outcome,
            followup_event_id=row.get("followup_event_id"),
            checkout_issuance_id=row.get("checkout_issuance_id"),
            checkout_url_final=row.get("checkout_url_final"),
            sck_value=row.get("sck_value"),
        )
        if outcome in {"claimed", "replayed"} and not all(
            isinstance(value, str) and value
            for value in (
                claim.followup_event_id,
                claim.checkout_issuance_id,
                claim.checkout_url_final,
                claim.sck_value,
            )
        ):
            raise SupabaseError("conversation_followup_claim_incomplete")
        return claim

    async def settle_conversation_followup(
        self,
        *,
        command_key: str,
        status: str,
        provider_message_id: int | None = None,
        failure_reason: str | None = None,
    ) -> ConversationFollowupSettlement:
        """Cerrar una reserva de seguimiento como entregada o fallida."""
        operation = "conversation_followup_settlement"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/settle_conversation_followup_v1",
            content=json.dumps(
                {
                    "p_command_key": command_key,
                    "p_status": status,
                    "p_provider_message_id": provider_message_id,
                    "p_failure_reason": failure_reason,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(
                "conversation_followup_settlement_failed: "
                f"HTTP {response.status_code}"
            )
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError("conversation_followup_settlement_invalid_shape")
        row = rows[0]
        outcome = row.get("outcome")
        if outcome not in {"settled", "not_found"}:
            raise SupabaseError(
                "conversation_followup_settlement_invalid_outcome"
            )
        return ConversationFollowupSettlement(
            outcome=outcome,
            followup_event_id=row.get("followup_event_id"),
        )

    async def admit_inbound_commercial_case(
        self,
        *,
        scope_key: str,
        scope_version: int,
        external_conversation_id: int,
        external_user_id: str,
    ) -> InboundCommercialCaseAdmissionResult:
        """Create or replay one canonical draft-only inbound commercial case."""
        return await self._admit_inbound_commercial_case(
            "/rest/v1/rpc/admit_inbound_commercial_case_v2",
            scope_key=scope_key,
            scope_version=scope_version,
            external_conversation_id=external_conversation_id,
            external_user_id=external_user_id,
        )

    async def admit_portable_inbound_commercial_case(
        self,
        *,
        scope_key: str,
        scope_version: int,
        external_conversation_id: int,
        external_user_id: str,
    ) -> InboundCommercialCaseAdmissionResult:
        """The same admission for a runtime with a manifest (ATT1).

        admit_portable_inbound_commercial_case_v1 first adopts the conversation
        a pilot template opened (enabled, with the accepted template and its
        binding) and then delegates to admit_inbound_commercial_case_v2.
        Without an adoption the answer is the v2's. Same body, same outcomes
        and same error mapping as the v2.
        """
        return await self._admit_inbound_commercial_case(
            "/rest/v1/rpc/admit_portable_inbound_commercial_case_v1",
            scope_key=scope_key,
            scope_version=scope_version,
            external_conversation_id=external_conversation_id,
            external_user_id=external_user_id,
        )

    async def _admit_inbound_commercial_case(
        self,
        path: str,
        *,
        scope_key: str,
        scope_version: int,
        external_conversation_id: int,
        external_user_id: str,
    ) -> InboundCommercialCaseAdmissionResult:
        response = await self._request(
            "POST",
            path,
            content=json.dumps(
                {
                    "p_scope_key": scope_key,
                    "p_scope_version": scope_version,
                    "p_external_conversation_id": external_conversation_id,
                    "p_external_user_id": external_user_id,
                },
                ensure_ascii=False,
            ),
        )
        return _inbound_commercial_case_admission_result(response)

    async def reserve_chatwoot_checkout_issuance_v2(
        self,
        *,
        commercial_case_id: str,
        external_user_id: str,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        chatwoot_conversation_id: int,
        trigger_external_message_id: str,
        issuance_ulid: str,
        now: str,
        phone_equivalence: bool = False,
        funnel_ref: str | None = None,
        offer_code: str | None = None,
        campaign_ref: str | None = None,
    ) -> CheckoutIssuanceReservation:
        """Atomically persist one V2 checkout issuance before Chatwoot.

        Con ``phone_equivalence`` (solo el runtime con manifiesto) pega en
        reserve_portable_checkout_issuance_v2: la misma reserva, con la
        intencion del movil y el opt-out buscados por las dos formas del
        telefono (52/521, 54/549). Mismo payload y misma respuesta. Sin el
        flag, la compartida de siempre.

        Con ``funnel_ref`` (varios productos, 2c-3a) pega en
        reserve_portable_checkout_issuance_for_funnel_v1: la portable, con la
        oferta del producto de ese funnel. Exige un binding activo del funnel
        en el mismo inbox; si no, ``blocked_funnel``.

        Con ``offer_code`` (la oferta de la campana del turno, E-410, con
        AGENT_CAMPAIGN_OFFER_LINK_ENABLED) pega en
        reserve_portable_checkout_issuance_for_offer_v1: la de funnel, con esa
        oferta y la clave de la campana (``campaign_ref``). Exige la portable,
        el funnel (con un solo producto, el del principal) y la campana. Si la
        oferta no esta activa en el catalogo del funnel, ``blocked_campaign_offer``.
        Sin ``offer_code`` el pedido es byte a byte el de siempre.
        """

        payload: dict[str, object] = {
            "p_commercial_case_id": commercial_case_id,
            "p_external_user_id": external_user_id,
            "p_chatwoot_account_id": chatwoot_account_id,
            "p_chatwoot_inbox_id": chatwoot_inbox_id,
            "p_chatwoot_conversation_id": chatwoot_conversation_id,
            "p_trigger_external_message_id": trigger_external_message_id,
            "p_issuance_ulid": issuance_ulid,
            "p_now": now,
        }
        if offer_code is not None:
            if not phone_equivalence:
                raise ValueError("an offer reserve is portable: it needs phone_equivalence")
            if funnel_ref is None or campaign_ref is None:
                raise ValueError("an offer reserve needs the funnel_ref and the campaign_ref")
            operation = "portable_checkout_issuance_for_offer_reserve"
            path = "/rest/v1/rpc/reserve_portable_checkout_issuance_for_offer_v1"
            payload["p_funnel_ref"] = funnel_ref
            payload["p_offer_code"] = offer_code
            payload["p_campaign_ref"] = campaign_ref
        elif campaign_ref is not None:
            raise ValueError("a campaign_ref without an offer_code is not a reserve")
        elif funnel_ref is not None:
            if not phone_equivalence:
                raise ValueError("a funnel reserve is portable: it needs phone_equivalence")
            operation = "portable_checkout_issuance_for_funnel_reserve"
            path = "/rest/v1/rpc/reserve_portable_checkout_issuance_for_funnel_v1"
            payload["p_funnel_ref"] = funnel_ref
        elif phone_equivalence:
            operation = "portable_checkout_issuance_v2_reserve"
            path = "/rest/v1/rpc/reserve_portable_checkout_issuance_v2"
        else:
            operation = "chatwoot_checkout_issuance_v2_reserve"
            path = "/rest/v1/rpc/reserve_chatwoot_checkout_issuance_v2"
        response = await self._request(
            "POST",
            path,
            content=json.dumps(payload, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        expected = {
            "outcome", "issuance_id", "issuance_ulid", "purchase_intent_id",
            "source_kind", "checkout_url_final", "source_value", "sck_value",
        }
        if len(rows) != 1 or set(rows[0]) != expected:
            raise SupabaseCommittedResponseError(operation)
        row = rows[0]
        outcome = row.get("outcome")
        allowed = {
            "reserved", "request_started", "request_started_replay", "already_accepted",
            "delivery_unknown", "invalid_request", "blocked_case",
            "blocked_scope", "missing_default_offer", "blocked_contact",
            "blocked_opt_out", "blocked_conversation", "blocked_identity",
            "purchase_already_approved", "replay_conflict",
        }
        if funnel_ref is not None:
            allowed.add("blocked_funnel")
        if offer_code is not None:
            allowed.add("blocked_campaign_offer")
        if outcome not in allowed:
            raise SupabaseCommittedResponseError(operation)
        values = {
            key: _optional_string(row, key, operation=operation)
            for key in expected - {"outcome"}
        }
        populated = all(value is not None for value in values.values())
        empty = all(value is None for value in values.values())
        if outcome in {
            "reserved", "request_started", "request_started_replay",
            "already_accepted", "delivery_unknown",
        } and not populated:
            raise SupabaseCommittedResponseError(operation)
        if outcome == "purchase_already_approved" and not (populated or empty):
            raise SupabaseCommittedResponseError(operation)
        if outcome not in {
            "reserved", "request_started", "request_started_replay", "already_accepted",
            "delivery_unknown", "purchase_already_approved",
        } and not empty:
            raise SupabaseCommittedResponseError(operation)
        if populated:
            for key in ("issuance_id", "purchase_intent_id"):
                try:
                    uuid.UUID(values[key] or "")
                except ValueError as exc:
                    raise SupabaseCommittedResponseError(operation) from exc
            returned_ulid = values["issuance_ulid"] or ""
            source_kind = values["source_kind"]
            source_value = values["source_value"]
            sck_value = values["sck_value"] or ""
            final_url = values["checkout_url_final"] or ""
            if (
                re.fullmatch(r"[0-7][0-9A-HJKMNP-TV-Z]{25}", returned_ulid) is None
                or source_kind not in {"inbound_request", "precheckout_request"}
                or source_value != "hermes"
                or not _sck_carries_hermes_marker(sck_value, returned_ulid)
            ):
                raise SupabaseCommittedResponseError(operation)
            try:
                parsed = urlsplit(final_url)
                query = parse_qs(parsed.query, strict_parsing=True)
            except (TypeError, ValueError) as exc:
                raise SupabaseCommittedResponseError(operation) from exc
            if (
                parsed.scheme != "https"
                or parsed.netloc != "pay.hotmart.com"
                or parsed.fragment
                or set(query) not in _ALLOWED_CHECKOUT_QUERY_KEYS
                or query.get("src") != ["hermes"]
                or query.get("sck") != [sck_value]
                or len(query.get("off", [])) != 1
                or len(query.get("checkoutMode", [])) != 1
                or len(query.get("fbclid", ["x"])) != 1
                or not _CHECKOUT_SAFE_VALUE.fullmatch(query.get("fbclid", ["x"])[0])
            ):
                raise SupabaseCommittedResponseError(operation)
        return CheckoutIssuanceReservation(outcome=outcome, **values)

    async def authorize_chatwoot_checkout_issuance_v2(
        self,
        *,
        issuance_id: str,
        external_user_id: str,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        chatwoot_conversation_id: int,
        trigger_external_message_id: str,
        now: str,
    ) -> CheckoutIssuanceAuthorization:
        """Reauthorize immediately before the Chatwoot POST."""

        operation = "chatwoot_checkout_issuance_v2_authorize"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/authorize_chatwoot_checkout_issuance_v2",
            content=json.dumps({
                "p_issuance_id": issuance_id,
                "p_external_user_id": external_user_id,
                "p_chatwoot_account_id": chatwoot_account_id,
                "p_chatwoot_inbox_id": chatwoot_inbox_id,
                "p_chatwoot_conversation_id": chatwoot_conversation_id,
                "p_trigger_external_message_id": trigger_external_message_id,
                "p_now": now,
            }, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        expected = {"outcome", "issuance_id", "status"}
        if len(rows) != 1 or set(rows[0]) != expected:
            raise SupabaseCommittedResponseError(operation)
        row = rows[0]
        outcome = row.get("outcome")
        if outcome not in {
            "request_started", "request_started_replay", "already_accepted",
            "delivery_unknown", "purchase_already_approved", "invalid_request",
            "blocked_case", "blocked_scope", "blocked_contact",
            "blocked_opt_out", "blocked_conversation", "blocked_identity",
            "blocked_intent",
        }:
            raise SupabaseCommittedResponseError(operation)
        returned_id = _optional_string(row, "issuance_id", operation=operation)
        returned_status = _optional_string(row, "status", operation=operation)
        if outcome == "invalid_request":
            if returned_id is not None or returned_status is not None:
                raise SupabaseCommittedResponseError(operation)
        else:
            if returned_id is None or returned_status not in {
                "reserved", "request_started", "accepted_by_chatwoot",
                "delivery_unknown", "purchase_matched",
            }:
                raise SupabaseCommittedResponseError(operation)
            try:
                uuid.UUID(returned_id)
            except ValueError as exc:
                raise SupabaseCommittedResponseError(operation) from exc
            if returned_id != issuance_id:
                raise SupabaseCommittedResponseError(operation)
        return CheckoutIssuanceAuthorization(outcome, returned_id, returned_status)

    async def finalize_chatwoot_checkout_issuance_v2(
        self,
        *,
        issuance_id: str,
        status: str,
        chatwoot_message_id: int | None,
        failure_code: str | None,
        now: str,
    ) -> CheckoutIssuanceFinalization:
        operation = "chatwoot_checkout_issuance_v2_finalize"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/finalize_chatwoot_checkout_issuance_v2",
            content=json.dumps({
                "p_issuance_id": issuance_id,
                "p_status": status,
                "p_chatwoot_message_id": chatwoot_message_id,
                "p_failure_code": failure_code,
                "p_now": now,
            }, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1 or set(rows[0]) != {"outcome", "issuance_id", "status"}:
            raise SupabaseCommittedResponseError(operation)
        row = rows[0]
        outcome = _required_enum(
            row, "outcome", {"finalized", "already_finalized"}, operation=operation
        )
        returned_id = _required_uuid(row, "issuance_id", operation=operation)
        final_status = _required_enum(
            row,
            "status",
            {"accepted_by_chatwoot", "delivery_unknown", "purchase_matched"},
            operation=operation,
        )
        if returned_id != issuance_id:
            raise SupabaseCommittedResponseError(operation)
        return CheckoutIssuanceFinalization(outcome, returned_id, final_status)

    async def admit_and_correlate_hotmart_checkout_issuance_v2(
        self,
        *,
        external_event_id: str,
        payload: dict[str, Any],
        sck_value: str,
        now: str,
    ) -> CheckoutIssuancePurchaseAdmission:
        """Persist and correlate a Hermes-SCK purchase without identity fallback."""

        operation = "hotmart_checkout_issuance_v2_admit"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/admit_and_correlate_hotmart_checkout_issuance_v2",
            content=json.dumps({
                "p_external_event_id": external_event_id,
                "p_payload": payload,
                "p_sck_value": sck_value,
                "p_now": now,
            }, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        expected = {
            "admission_outcome", "webhook_event_id", "correlation_outcome",
            "issuance_id", "purchase_intent_id", "commercial_case_id",
        }
        if len(rows) != 1 or set(rows[0]) != expected:
            raise SupabaseCommittedResponseError(operation)
        row = rows[0]
        admission_outcome = _required_enum(
            row, "admission_outcome",
            {"inserted", "duplicate", "semantic_conflict"},
            operation=operation,
        )
        webhook_event_id = _required_uuid(
            row, "webhook_event_id", operation=operation
        )
        correlation_outcome = _required_enum(
            row, "correlation_outcome",
            {"matched", "replay", "conflict", "purchase_already_approved",
             "invalid_hermes_sck", "not_found", "invalid_purchase_event",
             "semantic_conflict"},
            operation=operation,
        )
        values = {
            key: _optional_string(row, key, operation=operation)
            for key in ("issuance_id", "purchase_intent_id", "commercial_case_id")
        }
        populated = all(value is not None for value in values.values())
        if correlation_outcome in {
            "matched", "replay", "conflict", "purchase_already_approved"
        }:
            if not populated:
                raise SupabaseCommittedResponseError(operation)
            for value in values.values():
                try:
                    uuid.UUID(value or "")
                except ValueError as exc:
                    raise SupabaseCommittedResponseError(operation) from exc
        elif any(value is not None for value in values.values()):
            raise SupabaseCommittedResponseError(operation)
        return CheckoutIssuancePurchaseAdmission(
            admission_outcome, webhook_event_id, correlation_outcome,
            values["issuance_id"], values["purchase_intent_id"],
            values["commercial_case_id"],
        )

    async def get_chatwoot_payment_link_candidate(
        self,
        *,
        commercial_case_id: str,
        external_user_id: str,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        chatwoot_conversation_id: int,
        max_age_seconds: int,
        now: str,
    ) -> PaymentLinkCandidate:
        operation = "chatwoot_payment_link_candidate"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_chatwoot_payment_link_candidate",
            content=json.dumps({
                "p_commercial_case_id": commercial_case_id,
                "p_external_user_id": external_user_id,
                "p_chatwoot_account_id": chatwoot_account_id,
                "p_chatwoot_inbox_id": chatwoot_inbox_id,
                "p_chatwoot_conversation_id": chatwoot_conversation_id,
                "p_max_age_seconds": max_age_seconds,
                "p_now": now,
            }, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        expected = {
            "outcome", "source_reevaluation_id", "purchase_intent_id",
            "source_submission_id", "sequence_origin_event_ulid",
            "canonical_checkout_url", "submitted_at",
        }
        if set(row) != expected:
            raise SupabaseCommittedResponseError(operation)
        outcome = row.get("outcome")
        allowed = {
            "available", "invalid_request", "blocked_case", "blocked_contact",
            "blocked_conversation", "blocked_identity",
            "missing_precheckout_sequence", "purchase_not_open",
            "invalid_precheckout_sequence", "invalid_checkout_url",
            "precheckout_from_future", "checkout_url_stale",
        }
        if outcome not in allowed:
            raise SupabaseCommittedResponseError(operation)
        values = {
            key: _optional_string(row, key, operation=operation)
            for key in expected - {"outcome"}
        }
        if outcome == "available":
            for key in values:
                if values[key] is None:
                    raise SupabaseCommittedResponseError(operation)
            for key in (
                "source_reevaluation_id", "purchase_intent_id", "source_submission_id"
            ):
                try:
                    uuid.UUID(values[key] or "")
                except ValueError as exc:
                    raise SupabaseCommittedResponseError(operation) from exc
        elif outcome == "checkout_url_stale":
            if values["submitted_at"] is None or any(
                value is not None
                for key, value in values.items()
                if key != "submitted_at"
            ):
                raise SupabaseCommittedResponseError(operation)
        elif any(value is not None for value in values.values()):
            raise SupabaseCommittedResponseError(operation)
        return PaymentLinkCandidate(outcome=outcome, **values)

    async def prepare_chatwoot_payment_link_send(
        self,
        *,
        commercial_case_id: str,
        external_user_id: str,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        chatwoot_conversation_id: int,
        trigger_external_message_id: str,
        max_age_seconds: int,
        source_reevaluation_id: str,
        source_submission_id: str,
        checkout_url_original: str,
        checkout_url_final: str,
        tracking_field: str,
        tracking_value: str,
        tracking_prefix: str,
        now: str,
    ) -> PaymentLinkSendReservation:
        operation = "chatwoot_payment_link_send_prepare"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/prepare_chatwoot_payment_link_send",
            content=json.dumps({
                "p_commercial_case_id": commercial_case_id,
                "p_external_user_id": external_user_id,
                "p_chatwoot_account_id": chatwoot_account_id,
                "p_chatwoot_inbox_id": chatwoot_inbox_id,
                "p_chatwoot_conversation_id": chatwoot_conversation_id,
                "p_trigger_external_message_id": trigger_external_message_id,
                "p_max_age_seconds": max_age_seconds,
                "p_source_reevaluation_id": source_reevaluation_id,
                "p_source_submission_id": source_submission_id,
                "p_checkout_url_original": checkout_url_original,
                "p_checkout_url_final": checkout_url_final,
                "p_tracking_field": tracking_field,
                "p_tracking_value": tracking_value,
                "p_tracking_prefix": tracking_prefix,
                "p_now": now,
            }, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseCommittedResponseError(operation)
        row = rows[0]
        expected = {
            "outcome", "send_command_id", "binding_id", "checkout_url_final",
            "tracking_field", "tracking_value",
        }
        if set(row) != expected:
            raise SupabaseCommittedResponseError(operation)
        outcome = row.get("outcome")
        allowed = {
            "request_started", "already_accepted", "delivery_unknown",
            "invalid_request", "blocked_case", "blocked_contact",
            "blocked_conversation", "blocked_identity",
            "missing_precheckout_sequence", "purchase_not_open",
            "invalid_precheckout_sequence", "invalid_checkout_url",
            "precheckout_from_future", "checkout_url_stale",
            "candidate_changed", "binding_conflict",
        }
        if outcome not in allowed:
            raise SupabaseCommittedResponseError(operation)
        values = {
            key: _optional_string(row, key, operation=operation)
            for key in expected - {"outcome"}
        }
        if outcome == "request_started":
            if any(values[key] is None for key in values):
                raise SupabaseCommittedResponseError(operation)
            for key in ("send_command_id", "binding_id"):
                try:
                    uuid.UUID(values[key] or "")
                except ValueError as exc:
                    raise SupabaseCommittedResponseError(operation) from exc
        elif outcome in {"already_accepted", "delivery_unknown"}:
            if values["send_command_id"] is None or values["binding_id"] is None:
                raise SupabaseCommittedResponseError(operation)
            if any(values[key] is not None for key in (
                "checkout_url_final", "tracking_field", "tracking_value"
            )):
                raise SupabaseCommittedResponseError(operation)
        elif any(value is not None for value in values.values()):
            raise SupabaseCommittedResponseError(operation)
        return PaymentLinkSendReservation(outcome=outcome, **values)

    async def finalize_chatwoot_payment_link_send(
        self,
        *,
        send_command_id: str,
        status: str,
        chatwoot_message_id: int | None,
        failure_code: str | None,
        now: str,
    ) -> PaymentLinkSendFinalization:
        operation = "chatwoot_payment_link_send_finalize"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/finalize_chatwoot_payment_link_send",
            content=json.dumps({
                "p_send_command_id": send_command_id,
                "p_status": status,
                "p_chatwoot_message_id": chatwoot_message_id,
                "p_failure_code": failure_code,
                "p_now": now,
            }, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1 or set(rows[0]) != {"outcome", "send_command_id", "status"}:
            raise SupabaseCommittedResponseError(operation)
        row = rows[0]
        outcome = _required_enum(
            row,
            "outcome",
            {"finalized", "already_finalized", "reconciled"},
            operation=operation,
        )
        final_status = _required_enum(
            row, "status", {"accepted_by_chatwoot", "delivery_unknown"}, operation=operation
        )
        returned_id = _required_uuid(row, "send_command_id", operation=operation)
        if returned_id != send_command_id:
            raise SupabaseCommittedResponseError(operation)
        return PaymentLinkSendFinalization(
            outcome=outcome, send_command_id=returned_id, status=final_status
        )

    async def plan_commercial_ally_post_inbound_discount(
        self,
        *,
        tenant_ref: str,
        funnel_ref: str,
        binding_version: int,
        discount_policy_key: str,
        discount_policy_version: int,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        chatwoot_conversation_id: int,
        chatwoot_message_id: int,
        external_user_id: str,
        inbound_received_at: str,
    ) -> CommercialAllyPostInboundDiscountPlan:
        """Plan at most one deferred discount action after canonical inbound."""
        operation = "commercial_ally_post_inbound_discount_plan"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/plan_commercial_ally_post_inbound_discount",
            content=json.dumps({
                "p_tenant_ref": tenant_ref,
                "p_funnel_ref": funnel_ref,
                "p_binding_version": binding_version,
                "p_discount_policy_key": discount_policy_key,
                "p_discount_policy_version": discount_policy_version,
                "p_chatwoot_account_id": chatwoot_account_id,
                "p_chatwoot_inbox_id": chatwoot_inbox_id,
                "p_chatwoot_conversation_id": chatwoot_conversation_id,
                "p_chatwoot_message_id": chatwoot_message_id,
                "p_external_user_id": external_user_id,
                "p_inbound_received_at": inbound_received_at,
            }, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(
                "commercial_ally_post_inbound_discount_plan_failed: "
                f"HTTP {response.status_code}"
            )
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(
                "commercial_ally_post_inbound_discount_plan_invalid_shape"
            )
        row = rows[0]
        if set(row) != {
            "outcome",
            "recovery_case_id",
            "scheduled_action_id",
            "inbound_message_id",
        }:
            raise SupabaseCommittedResponseError(operation)
        outcome = row.get("outcome")
        allowed_outcomes = {
            "created",
            "already_exists",
            "runtime_not_applicable",
            "discount_policy_not_applicable",
            "identity_not_applicable",
            "conversation_not_applicable",
            "recovery_case_not_applicable",
            "initial_contact_not_applicable",
            "inbound_timing_not_applicable",
        }
        if outcome not in allowed_outcomes:
            raise SupabaseCommittedResponseError(operation)
        if outcome in {"created", "already_exists"}:
            recovery_case_id = _required_uuid(
                row, "recovery_case_id", operation=operation
            )
            scheduled_action_id = _required_uuid(
                row, "scheduled_action_id", operation=operation
            )
            inbound_message_id = _required_uuid(
                row, "inbound_message_id", operation=operation
            )
        else:
            recovery_case_id = _optional_string(
                row, "recovery_case_id", operation=operation
            )
            scheduled_action_id = _optional_string(
                row, "scheduled_action_id", operation=operation
            )
            inbound_message_id = _optional_string(
                row, "inbound_message_id", operation=operation
            )
            if any(identifier is not None for identifier in (
                recovery_case_id,
                scheduled_action_id,
                inbound_message_id,
            )):
                raise SupabaseCommittedResponseError(operation)
        return CommercialAllyPostInboundDiscountPlan(
            outcome=outcome,
            recovery_case_id=recovery_case_id,
            scheduled_action_id=scheduled_action_id,
            inbound_message_id=inbound_message_id,
        )

    async def fetch_pending_events(
        self,
        *,
        limit: int = 10,
        excluded_event_types: tuple[str, ...] = (),
    ) -> list[dict[str, Any]]:
        """Fetch webhook events in 'received' status, oldest first."""
        params = {
            "select": "id,source,external_event_id,event_type,payload",
            "processing_status": "eq.received",
            "order": "received_at.asc,id.asc",
            "limit": str(limit),
        }
        if excluded_event_types:
            params["event_type"] = (
                "not.in.(" + ",".join(excluded_event_types) + ")"
            )
        response = await self._request(
            "GET",
            "/rest/v1/webhook_events",
            params=params,
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"fetch_pending_events_failed: HTTP {response.status_code}"
            )
        try:
            rows = response.json()
        except ValueError as exc:
            raise SupabaseError("fetch_pending_events_invalid_json") from exc
        return rows if isinstance(rows, list) else []

    async def update_event_status(
        self,
        *,
        event_id: str,
        status: str,
        error: str | None = None,
    ) -> None:
        """Update the processing_status of a webhook event."""
        body_dict: dict[str, Any] = {
            "processing_status": status,
            "processed_at": "now()" if status == "processed" else None,
        }
        if error:
            body_dict["processing_error"] = error
        body = json.dumps(body_dict, ensure_ascii=False)
        response = await self._request(
            "PATCH",
            "/rest/v1/webhook_events",
            params={"id": f"eq.{event_id}"},
            content=body,
            prefer="return=minimal",
        )
        if response.status_code not in (200, 204):
            raise SupabaseError(
                f"update_event_status_failed: HTTP {response.status_code}"
            )

    async def get_pilot_runtime_status(
        self,
        *,
        pilot_boundary: PilotBoundaryConfig,
    ) -> PilotRuntimeStatus:
        return await self._get_pilot_runtime_status(
            pilot_boundary=pilot_boundary,
            rpc="get_lancemos_pilot_runtime_status",
            operation="pilot_runtime_status",
        )

    async def get_portable_precheckout_pilot_runtime_status(
        self,
        *,
        pilot_boundary: PilotBoundaryConfig,
    ) -> PilotRuntimeStatus:
        """Runtime status of the scope of the first contact after the form.

        Same row as ``get_pilot_runtime_status``, for a published scope of
        source ``landing`` / ``PRECHECKOUT_FORM_SUBMITTED`` that is not
        ``manual_cohort``.
        """
        return await self._get_pilot_runtime_status(
            pilot_boundary=pilot_boundary,
            rpc="get_portable_precheckout_pilot_runtime_status",
            operation="portable_precheckout_pilot_runtime_status",
        )

    async def get_portable_payment_slip_pilot_runtime_status(
        self,
        *,
        pilot_boundary: PilotBoundaryConfig,
    ) -> PilotRuntimeStatus:
        """Runtime status of the scope of the first contact after a payment slip.

        Same row as ``get_pilot_runtime_status``, for a published scope of
        source ``hotmart`` whose event type is ``PURCHASE_BILLET_PRINTED``.
        """
        return await self._get_pilot_runtime_status(
            pilot_boundary=pilot_boundary,
            rpc="get_portable_payment_slip_pilot_runtime_status",
            operation="portable_payment_slip_pilot_runtime_status",
        )

    async def get_portable_payment_failure_pilot_runtime_status(
        self,
        *,
        pilot_boundary: PilotBoundaryConfig,
    ) -> PilotRuntimeStatus:
        """Runtime status of the own scope of the payment failure (B1).

        Same row as ``get_pilot_runtime_status``, for a published scope of
        source ``hotmart`` that takes ``PURCHASE_CANCELED``.
        """
        return await self._get_pilot_runtime_status(
            pilot_boundary=pilot_boundary,
            rpc="get_portable_payment_failure_pilot_runtime_status",
            operation="portable_payment_failure_pilot_runtime_status",
        )

    async def get_pilot_scope_audience_mode(
        self,
        *,
        pilot_boundary: PilotBoundaryConfig,
    ) -> str:
        """Audience mode of one published pilot scope version, or fail closed.

        ``pilot_scope_versions`` cannot be read through PostgREST (RLS, revoked
        to every API role), so the mode comes from an RPC. A version that is
        not published comes back as SQL null; that and any value other than
        the three known modes raise, and the caller treats it as a block.
        """
        operation = "pilot_scope_audience_mode"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_lancemos_pilot_scope_audience_mode",
            content=json.dumps(
                {
                    "p_scope_key": pilot_boundary.scope_key,
                    "p_scope_version": pilot_boundary.scope_version,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        try:
            mode = response.json()
        except ValueError as exc:
            raise SupabaseError(f"{operation}_invalid_json") from exc
        if mode is None:
            raise SupabaseError(f"{operation}_scope_not_published")
        if not isinstance(mode, str) or mode not in PILOT_SCOPE_AUDIENCE_MODES:
            raise SupabaseError(f"{operation}_invalid_mode")
        return mode

    async def _get_pilot_runtime_status(
        self,
        *,
        pilot_boundary: PilotBoundaryConfig,
        rpc: str,
        operation: str,
    ) -> PilotRuntimeStatus:
        body = {
            "p_scope_key": pilot_boundary.scope_key,
            "p_scope_version": pilot_boundary.scope_version,
            "p_tenant_key": pilot_boundary.tenant_key,
            "p_channel_provider": pilot_boundary.channel_provider,
            "p_channel_account_ref": pilot_boundary.channel_account_ref,
        }
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{rpc}",
            content=json.dumps(body, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"{operation}_failed: HTTP {response.status_code}"
            )
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        try:
            configured = row.get("configured")
            if not isinstance(configured, bool):
                raise ValueError("configured must be boolean")
            runtime_state = row.get("runtime_state")
            if runtime_state is not None and runtime_state not in {
                "inactive", "armed", "paused", "closed",
            }:
                raise ValueError("runtime_state is invalid")
            generation = row.get("runtime_generation")
            if generation is not None and (
                not isinstance(generation, int)
                or isinstance(generation, bool)
                or generation < 0
            ):
                raise ValueError("runtime_generation is invalid")
            reason_code = _required_string(
                row, "reason_code", operation=operation
            )
        except (TypeError, ValueError) as exc:
            raise SupabaseCommittedResponseError(operation) from exc
        return PilotRuntimeStatus(
            configured=configured,
            runtime_state=runtime_state,
            runtime_generation=generation,
            reason_code=reason_code,
        )

    async def plan_cart_recovery(
        self,
        *,
        webhook_event_id: str,
        contact_id: str,
        external_product_id: str,
        product_name: str,
        offer_code: str | None,
        policy_key: str,
        policy_version: int,
        abandoned_at: str,
        chatwoot_account_id: int | None = None,
        chatwoot_inbox_id: int | None = None,
        external_user_id: str | None = None,
        pilot_boundary: PilotBoundaryConfig | None = None,
    ) -> CartRecoveryPlan:
        """Atomically create or reuse the durable cart-recovery plan."""
        identity_values = (
            chatwoot_account_id,
            chatwoot_inbox_id,
            external_user_id,
        )
        if any(value is not None for value in identity_values) and not all(
            value is not None for value in identity_values
        ):
            raise SupabaseError("plan_cart_recovery_incomplete_identity")
        if pilot_boundary is not None and not all(
            value is not None for value in identity_values
        ):
            raise SupabaseError("pilot_plan_cart_recovery_requires_identity")
        if pilot_boundary is not None:
            rpc_name = "plan_lancemos_pilot_cart_recovery"
        elif all(value is not None for value in identity_values):
            rpc_name = "plan_cart_recovery_with_identity"
        else:
            rpc_name = "plan_cart_recovery"
        rpc_body: dict[str, object] = {
            "p_webhook_event_id": webhook_event_id,
            "p_contact_id": contact_id,
            "p_external_product_id": external_product_id,
            "p_product_name": product_name,
            "p_offer_code": offer_code,
            "p_policy_key": policy_key,
            "p_policy_version": policy_version,
            "p_abandoned_at": abandoned_at,
        }
        if rpc_name != "plan_cart_recovery":
            rpc_body.update({
                "p_chatwoot_account_id": chatwoot_account_id,
                "p_chatwoot_inbox_id": chatwoot_inbox_id,
                "p_external_user_id": external_user_id,
            })
        if pilot_boundary is not None:
            rpc_body.update({
                "p_scope_key": pilot_boundary.scope_key,
                "p_scope_version": pilot_boundary.scope_version,
            })
        body = json.dumps(rpc_body, ensure_ascii=False)
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{rpc_name}",
            content=body,
        )
        if response.status_code != 200:
            if rpc_name == "plan_lancemos_pilot_cart_recovery":
                rejection = _pilot_plan_rejection(response)
                if rejection is not None:
                    raise PilotPlanRejectedError(rejection)
            raise SupabaseError(
                f"plan_cart_recovery_failed: HTTP {response.status_code}"
            )
        rows = _response_rows(response, operation="plan_cart_recovery")
        if len(rows) != 1:
            raise SupabaseError("plan_cart_recovery_invalid_shape")
        row = rows[0]
        created = row.get("created")
        if not isinstance(created, bool):
            raise SupabaseError("plan_cart_recovery_invalid_row")
        return CartRecoveryPlan(
            recovery_case_id=_required_string(
                row, "recovery_case_id", operation="plan_cart_recovery"
            ),
            followup_sequence_id=_required_string(
                row, "followup_sequence_id", operation="plan_cart_recovery"
            ),
            scheduled_action_id=_required_string(
                row, "scheduled_action_id", operation="plan_cart_recovery"
            ),
            created=created,
        )

    async def admit_flow_engine_cart(
        self,
        *,
        webhook_event_id: str,
        contact_id: str,
        external_product_id: str,
        product_name: str,
        offer_code: str | None,
        abandoned_at: str,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        destination_phone: str,
        pilot_boundary: PilotBoundaryConfig,
        legacy_policy_key: str,
        legacy_policy_version: int,
        force_legacy: bool = False,
    ) -> FlowEngineAdmission:
        """Admit one cart through the flow engine (contract flow-engine-v1, 7.1).

        The arguments are those of ``plan_cart_recovery`` with the pilot
        boundary: ``destination_phone`` is what goes as ``p_external_user_id``
        there, and the ``p_legacy_*`` are what the fall to the legacy uses. The
        function never raises because of the engine. A call that does not
        answer raises ``FlowEngineAdmissionUnavailable``; an answer that is not
        one of the contract raises ``SupabaseCommittedResponseError`` (the
        admission commits).
        """
        operation = "admit_flow_engine_hotmart_v1"
        body = json.dumps({
            "p_webhook_event_id": webhook_event_id,
            "p_contact_id": contact_id,
            "p_external_product_id": external_product_id,
            "p_product_name": product_name,
            "p_offer_code": offer_code,
            "p_abandoned_at": abandoned_at,
            "p_chatwoot_account_id": chatwoot_account_id,
            "p_chatwoot_inbox_id": chatwoot_inbox_id,
            "p_destination_phone": destination_phone,
            "p_legacy_scope_key": pilot_boundary.scope_key,
            "p_legacy_scope_version": pilot_boundary.scope_version,
            "p_legacy_policy_key": legacy_policy_key,
            "p_legacy_policy_version": legacy_policy_version,
            "p_force_legacy": force_legacy,
        }, ensure_ascii=False)
        try:
            response = await self._request(
                "POST", f"/rest/v1/rpc/{operation}", content=body
            )
        except SupabaseError as exc:
            raise FlowEngineAdmissionUnavailable(f"{operation}_unavailable") from exc
        if _flow_engine_transient_response(response):
            raise FlowEngineAdmissionUnavailable(
                f"{operation}_unavailable: HTTP {response.status_code}"
            )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _committed_response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseCommittedResponseError(f"{operation}_invalid_shape")
        return _flow_engine_admission(rows[0])

    async def mark_flow_engine_request_started(
        self,
        *,
        action_id: str,
        attempt_id: str,
        worker_id: str,
        lease_generation: int,
        now: str,
        person_cap: NativePersonCap | None = None,
    ) -> DeliveryAttempt:
        """Start one attempt of an engine run (contract flow-engine-v1, 7.2).

        With ``person_cap`` (FLOW_ENGINE_NATIVE_PERSON_CAP_ENABLED, E-483 C6)
        the start goes through ``mark_flow_engine_request_started_v2`` with the
        cap of the instance; without it, through the v1, as before.

        ``request_started`` is the attempt of ``mark_followup_request_started``,
        with the same checks. ``rechazado`` raises
        ``PilotRequestStartRejectedError`` (the attempt stays reserved and the
        dispatcher goes on with the batch, as today), and ``terminado`` raises
        ``FlowEngineRunTerminated`` (the base already closed the attempt).
        """
        operation = "mark_flow_engine_request_started_v1"
        body: dict[str, object] = {
            "p_action_id": action_id,
            "p_attempt_id": attempt_id,
            "p_worker_id": worker_id,
            "p_lease_generation": lease_generation,
            "p_now": now,
        }
        if person_cap is not None:
            operation = "mark_flow_engine_request_started_v2"
            body["p_person_cap"] = person_cap.as_json()
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps(body, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        # The function commits before answering (request_started, and the
        # rejection or the close it records): an answer that does not parse is
        # a committed response, never a plain failure, so the dispatcher does
        # not strand the attempt at request_started (as in the legacy start).
        try:
            outcome, reason, attempt = self._flow_engine_started_row(
                response, action_id=action_id, attempt_id=attempt_id,
                lease_generation=lease_generation, operation=operation,
            )
        except SupabaseError as exc:
            raise SupabaseCommittedResponseError(
                f"{operation}_committed_response_invalid"
            ) from exc
        if outcome == "rechazado":
            assert reason is not None
            raise PilotRequestStartRejectedError(reason)
        if outcome == "terminado":
            assert reason is not None
            raise FlowEngineRunTerminated(reason)
        assert attempt is not None
        return attempt

    @staticmethod
    def _flow_engine_started_row(
        response: httpx.Response,
        *,
        action_id: str,
        attempt_id: str,
        lease_generation: int,
        operation: str,
    ) -> tuple[str, str | None, DeliveryAttempt | None]:
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        outcome = _required_enum(
            row, "outcome", set(FLOW_ENGINE_REQUEST_START_OUTCOMES), operation=operation
        )
        if outcome != "request_started":
            reason = _required_string(row, "reason", operation=operation)
            if _FLOW_ENGINE_REASON.fullmatch(reason) is None:
                raise SupabaseError(f"{operation}_invalid_row")
            return outcome, reason, None
        returned_attempt_id = _required_string(row, "id", operation=operation)
        returned_action_id = _required_string(row, "action_id", operation=operation)
        returned_generation = _required_int(row, "lease_generation", operation=operation)
        phase = _required_enum(row, "phase", {"request_started"}, operation=operation)
        if returned_attempt_id != attempt_id:
            raise SupabaseError(f"{operation}_attempt_mismatch")
        if returned_action_id != action_id:
            raise SupabaseError(f"{operation}_action_mismatch")
        if returned_generation != lease_generation:
            raise SupabaseError(f"{operation}_lease_mismatch")
        _required_string(row, "flow_authorization_id", operation=operation)
        _required_int(row, "flow_generation", operation=operation)
        _required_bool(row, "authorization_replayed", operation=operation)
        return outcome, None, DeliveryAttempt(
            attempt_id=returned_attempt_id,
            action_id=returned_action_id,
            idempotency_key=_required_string(row, "idempotency_key", operation=operation),
            attempt_number=_required_int(row, "attempt_number", operation=operation),
            channel=_required_enum(row, "channel", {"whatsapp"}, operation=operation),
            mode=_required_enum(
                row, "mode", {"freeform", "approved_template"}, operation=operation
            ),
            phase=phase,
            lease_generation=returned_generation,
            expected_case_version=_required_int(
                row, "expected_case_version", operation=operation
            ),
            expected_sequence_revision=_required_int(
                row, "expected_sequence_revision", operation=operation
            ),
        )

    async def get_flow_engine_step_context(
        self, action_id: str
    ) -> FlowEngineStepContext | None:
        """The send of an engine step in its pinned version, or None (7.3)."""
        operation = "flow_engine_execution_context_v1"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps({"p_action_id": action_id}),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if not rows:
            return None
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        variables = row.get("template_variables")
        if not isinstance(variables, list) or any(
            not isinstance(item, str) or not item for item in variables
        ):
            raise SupabaseError(f"{operation}_invalid_row")
        button = row.get("template_button")
        if button is not None and (
            not isinstance(button, dict)
            or any(
                not isinstance(key, str) or not isinstance(value, str)
                for key, value in button.items()
            )
        ):
            raise SupabaseError(f"{operation}_invalid_row")
        permission = row.get("entry_permission")
        if permission is not None and (not isinstance(permission, str) or not permission):
            raise SupabaseError(f"{operation}_invalid_row")
        branches = _native_branches(row.get("template_branches"), operation=operation)
        return FlowEngineStepContext(
            flow_id=_required_string(row, "flow_id", operation=operation),
            version=_required_positive_int(row, "version", operation=operation),
            product_ref=_required_string(row, "product_ref", operation=operation),
            flow_key=_required_string(row, "flow_key", operation=operation),
            step_key=_required_string(row, "step_key", operation=operation),
            send_ordinal=_required_positive_int(row, "send_ordinal", operation=operation),
            template_name=_required_string(row, "template_name", operation=operation),
            template_language=_required_string(row, "template_language", operation=operation),
            template_variables=tuple(_step_variable(item) for item in variables),
            template_button=dict(button) if button is not None else None,
            legacy_dispatch_ok=_required_bool(row, "legacy_dispatch_ok", operation=operation),
            entry_permission=permission,
            template_branches=branches,
        )

    async def get_flow_engine_native_payment_failure_context(
        self,
        *,
        action_id: str,
        worker_id: str,
        lease_generation: int,
        now: str,
    ) -> NativePaymentFailureData:
        """The three data of a native refused payment, under the current lease (20261103000900).

        A 55000 (no lease, an action that is not a native refused payment, a
        case without its refusal) is a ``SupabasePermanentError`` with its
        reason. A 404 (the base without the migration) is a ``SupabaseError``.
        """
        operation = "flow_engine_native_payment_failure_context"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_flow_engine_native_payment_failure_context_v1",
            content=json.dumps({
                "p_action_id": action_id,
                "p_worker_id": worker_id,
                "p_lease_generation": lease_generation,
                "p_now": now,
            }),
        )
        if response.status_code != 200:
            rejection = _pilot_plan_rejection(response)
            if rejection is not None:
                raise SupabasePermanentError(f"{operation}_rejected: {rejection}", reason=rejection)
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        if set(row) != {"tipo_de_rechazo", "rechazos", "descuento_previo", "refusal_count", "latest_failed_at"}:
            raise _invalid_row_error(operation)
        values = {
            datum: _required_string(row, datum, operation=operation)
            for datum in NATIVE_PAYMENT_FAILURE_DATA_VALUES
        }
        count = _required_int(row, "refusal_count", operation=operation)
        if any(values[datum] not in allowed for datum, allowed in NATIVE_PAYMENT_FAILURE_DATA_VALUES.items()) \
                or count < 1 or (values["rechazos"] == "varios") != (count >= 2):
            raise _invalid_row_error(operation)
        return NativePaymentFailureData(
            tipo_de_rechazo=values["tipo_de_rechazo"],
            rechazos=values["rechazos"],
            descuento_previo=values["descuento_previo"],
            refusal_count=count,
            latest_failed_at=_required_aware_timestamp(row, "latest_failed_at", operation=operation),
        )

    async def record_flow_engine_native_branch(
        self,
        *,
        action_id: str,
        attempt_id: str,
        worker_id: str,
        lease_generation: int,
        branch_index: int,
        now: str,
    ) -> tuple[str, str]:
        """Record the branch the bridge picked, before the send: ``(outcome, template_name)``.

        The base reads the data again and refuses a branch that is not the first
        one that applies (``flow_engine_native_branch_stale``, a 55000 like the
        others: a ``SupabasePermanentError`` with its reason). Idempotent per
        attempt: the same branch again is ``already_recorded``.
        """
        operation = "record_flow_engine_native_branch"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/record_flow_engine_native_branch_v1",
            content=json.dumps({
                "p_action_id": action_id,
                "p_attempt_id": attempt_id,
                "p_worker_id": worker_id,
                "p_lease_generation": lease_generation,
                "p_branch_index": branch_index,
                "p_now": now,
            }),
        )
        if response.status_code != 200:
            rejection = _pilot_plan_rejection(response)
            if rejection is not None:
                raise SupabasePermanentError(f"{operation}_rejected: {rejection}", reason=rejection)
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1 or set(rows[0]) != {"outcome", "template_name"}:
            raise SupabaseError(f"{operation}_invalid_shape")
        outcome = _required_string(rows[0], "outcome", operation=operation)
        template = _required_string(rows[0], "template_name", operation=operation)
        if outcome not in NATIVE_BRANCH_RECORD_OUTCOMES:
            raise _invalid_row_error(operation)
        return outcome, template

    async def read_flow_engine_routes(
        self, instance: Mapping[str, object]
    ) -> tuple[FlowEngineRoute, ...]:
        """The routes of the flows of the instance (7.4), the cheap read."""
        operation = "read_flow_engine_routes_v1"
        payload = await self._flow_engine_object(
            operation, {"p_instance": dict(instance)}
        )
        routes = payload.get("routes")
        if not isinstance(routes, list) or any(not isinstance(row, dict) for row in routes):
            raise SupabaseError(f"{operation}_invalid_shape")
        result = []
        for row in routes:
            scope = row.get("legacy_scope_key")
            if scope is not None and (not isinstance(scope, str) or not scope):
                raise SupabaseError(f"{operation}_invalid_row")
            generation = _required_int(row, "generation", operation=operation)
            if generation < 0:
                raise SupabaseError(f"{operation}_invalid_row")
            result.append(FlowEngineRoute(
                product_ref=_required_string(row, "product_ref", operation=operation),
                flow_key=_required_string(row, "flow_key", operation=operation),
                executor=_required_enum(
                    row, "executor", set(_FLOW_ENGINE_EXECUTORS), operation=operation
                ),
                legacy_kind=_required_string(row, "legacy_kind", operation=operation),
                legacy_scope_key=scope,
                generation=generation,
                flow_state=_required_enum(
                    row, "flow_state", set(_FLOW_ENGINE_FLOW_STATES), operation=operation
                ),
            ))
        return tuple(result)

    async def read_flow_engine_divergences(
        self,
        instance: Mapping[str, object],
        *,
        only_unnotified: bool,
        limit: int,
    ) -> FlowEngineDivergences:
        """The divergences of the instance and the unnotified count (7.4)."""
        operation = "read_flow_engine_divergences_v1"
        if not 1 <= limit <= 50:
            raise ValueError("limit must be between 1 and 50")
        payload = await self._flow_engine_object(operation, {
            "p_instance": dict(instance),
            "p_only_unnotified": only_unnotified,
            "p_limit": limit,
        })
        unnotified = _required_int(payload, "unnotified", operation=operation)
        rows = payload.get("divergences")
        if unnotified < 0 or not isinstance(rows, list) or any(
            not isinstance(row, dict) for row in rows
        ):
            raise SupabaseError(f"{operation}_invalid_shape")
        result = []
        for row in rows:
            reason = _required_string(row, "reason", operation=operation)
            version = row.get("version")
            if _FLOW_ENGINE_REASON.fullmatch(reason) is None or (
                version is not None
                and (not isinstance(version, int) or isinstance(version, bool) or version < 1)
            ):
                raise SupabaseError(f"{operation}_invalid_row")
            result.append(FlowEngineDivergence(
                divergence_id=_required_string(row, "id", operation=operation),
                kind=_required_enum(
                    row, "kind", set(_FLOW_ENGINE_DIVERGENCE_KINDS), operation=operation
                ),
                reason=reason,
                flow_key=_required_string(row, "flow_key", operation=operation),
                product_ref=_required_string(row, "product_ref", operation=operation),
                version=version,
                count=_required_positive_int(row, "count", operation=operation),
                first_at=_required_string(row, "first_at", operation=operation),
                last_at=_required_string(row, "last_at", operation=operation),
            ))
        return FlowEngineDivergences(unnotified=unnotified, divergences=tuple(result))

    async def mark_flow_engine_divergence_notified(
        self, divergence_id: str, *, notified_at: str
    ) -> bool:
        """Set notified_at once; True when this call set it (7.4)."""
        operation = "mark_flow_engine_divergence_notified_v1"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps({"p_id": divergence_id, "p_notified_at": notified_at}),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise SupabaseError(f"{operation}_invalid_json") from exc
        if not isinstance(payload, bool):
            raise SupabaseError(f"{operation}_invalid_shape")
        return payload

    async def read_flow_engine_native_flows(
        self, instance: Mapping[str, object]
    ) -> tuple[FlowEngineNativeFlow, ...]:
        """The native flows of the instance that are not off (flow-engine-v2)."""
        operation = "read_flow_engine_native_flows_v1"
        payload = await self._flow_engine_object(
            operation, {"p_instance": dict(instance)}
        )
        rows = payload.get("flows")
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise SupabaseError(f"{operation}_invalid_shape")
        result = []
        for row in rows:
            version = row.get("active_version")
            trigger = row.get("trigger")
            if (version is not None and (
                not isinstance(version, int) or isinstance(version, bool) or version < 1
            )) or (trigger is not None and not isinstance(trigger, str)):
                raise SupabaseError(f"{operation}_invalid_row")
            result.append(FlowEngineNativeFlow(
                flow_id=_required_string(row, "flow_id", operation=operation),
                product_ref=_required_string(row, "product_ref", operation=operation),
                flow_key=_required_string(row, "flow_key", operation=operation),
                state=_required_enum(
                    row, "state", set(_FLOW_ENGINE_NATIVE_STATES), operation=operation
                ),
                active_version=version,
                trigger=trigger,
            ))
        return tuple(result)

    async def read_flow_engine_native_silences(
        self, instance: Mapping[str, object]
    ) -> tuple[FlowEngineNativeSilence, ...]:
        """The native agent silences of the instance that run (20261102000300, E-269).

        Fails closed on any shape it does not know: the native sweep runs only
        what it read whole. The definition is kept as read; the sweep checks it
        again before running it.
        """
        operation = "read_flow_engine_native_silences_v1"
        payload = await self._flow_engine_object(
            operation, {"p_instance": dict(instance)}
        )
        rows = payload.get("flows")
        if payload.get("contract") != "flow-engine-v2" or not isinstance(rows, list) or any(
            not isinstance(row, dict) for row in rows
        ):
            raise SupabaseError(f"{operation}_invalid_shape")
        result = []
        for row in rows:
            version = row.get("active_version")
            sha = row.get("definition_sha256")
            definition = row.get("definition")
            state = row.get("state")
            cohort = row.get("cohort_conversation_ids")
            if (
                not isinstance(version, int) or isinstance(version, bool) or version < 1
                or not isinstance(sha, str) or re.fullmatch(r"[0-9a-f]{64}", sha) is None
                or not isinstance(definition, dict)
                or state not in FLOW_ENGINE_NATIVE_ON_STATES
                or (state == "cohorte") != isinstance(cohort, list)
                or (state == "prendido" and cohort is not None)
                or (isinstance(cohort, list) and any(
                    not isinstance(item, int) or isinstance(item, bool) or item <= 0
                    for item in cohort
                ))
            ):
                raise SupabaseError(f"{operation}_invalid_row")
            result.append(FlowEngineNativeSilence(
                flow_id=_required_string(row, "flow_id", operation=operation),
                product_ref=_required_string(row, "product_ref", operation=operation),
                flow_key=_required_string(row, "flow_key", operation=operation),
                state=state,
                active_version=version,
                definition_sha256=sha,
                definition=definition,
                cohort_conversation_ids=(
                    frozenset(cohort) if isinstance(cohort, list) else None
                ),
            ))
        return tuple(result)

    async def enqueue_flow_engine_native_event(
        self, instance: Mapping[str, object], *, webhook_event_id: str
    ) -> bool:
        """Note a purchase for the native admission, before it is applied."""
        operation = "enqueue_flow_engine_native_event_v1"
        return await self._flow_engine_bool(operation, {
            "p_instance": dict(instance), "p_webhook_event_id": webhook_event_id,
        })

    async def read_flow_engine_native_event_queue(
        self, instance: Mapping[str, object], *, limit: int
    ) -> FlowEngineNativeQueue:
        """The applied purchases the native admission has not answered."""
        operation = "read_flow_engine_native_event_queue_v1"
        if not 1 <= limit <= 50:
            raise ValueError("limit must be between 1 and 50")
        payload = await self._flow_engine_object(
            operation, {"p_instance": dict(instance), "p_limit": limit}
        )
        pending = _required_int(payload, "pending", operation=operation)
        rows = payload.get("events")
        if pending < 0 or not isinstance(rows, list) or any(
            not isinstance(row, dict) for row in rows
        ):
            raise SupabaseError(f"{operation}_invalid_shape")
        events = []
        for row in rows:
            attempts = _required_int(row, "attempts", operation=operation)
            event_payload = row.get("payload")
            if attempts < 0 or not isinstance(event_payload, dict):
                raise SupabaseError(f"{operation}_invalid_row")
            events.append(FlowEngineNativeQueuedEvent(
                webhook_event_id=_required_string(row, "webhook_event_id", operation=operation),
                attempts=attempts,
                payload=event_payload,
            ))
        return FlowEngineNativeQueue(pending=pending, events=tuple(events))

    async def finish_flow_engine_native_event(
        self, *, webhook_event_id: str, done: bool, now: str
    ) -> bool:
        """Close a queued purchase (done) or count one more attempt."""
        operation = "finish_flow_engine_native_event_v1"
        return await self._flow_engine_bool(operation, {
            "p_webhook_event_id": webhook_event_id, "p_done": done, "p_now": now,
        })

    async def admit_flow_engine_event(
        self,
        instance: Mapping[str, object],
        flow_event: Mapping[str, object],
        *,
        priority_wins: bool = False,
        payment_failure_by_phone_offers: Sequence[str] | None = None,
        audience: bool = False,
        keyword: bool = False,
    ) -> tuple[FlowEngineNativeAdmissionRow, ...]:
        """The native admission of one normalized event (flow-engine-v2, 4).

        A call that does not answer raises ``FlowEngineAdmissionUnavailable``
        (the purchase stays in the queue). A 22023 or a P0002 is a permanent
        ``SupabasePermanentError`` with its reason: the same event never
        passes. An answer outside the contract is a committed response.

        ``priority_wins`` (E-483, C7, migration 20261112210200) adds
        ``native_priority_wins: true`` to ``p_instance``: a run that starts
        closes the open runs of the flows in its ``prioridad.le_gana_a``.
        Without it the body is exactly the one of before.

        ``payment_failure_by_phone_offers`` (E-483, piece PF, migration
        20261112210400) adds ``native_payment_failure_by_phone_offers`` (the
        list) to ``p_instance``: a payment failure without a form of one of
        those offers enters with the phone of the Hotmart event. ``None`` (the
        flag off) leaves the body exactly the one of before.

        ``audience`` (E-483, for E-484, migration 20261112210600) adds
        ``native_audience: true`` to ``p_instance``: an event with ``fuente:
        audiencia`` (a person of the frozen list of an audience occurrence,
        tied to ``flujo_id`` and ``version``) goes to the native admission of
        that flow. Without it such an event is ``invalid_flow_engine_event``
        (22023), as before, and any other event is admitted exactly the same.

        ``keyword`` (Z2 3.9, migration 20261127400000) adds ``native_keyword:
        true`` to ``p_instance``: an event with ``fuente: palabra_clave`` (the
        Chatwoot conversation whose first message brought the keyword of a
        published rule) goes to the native admission of that rule's flows.
        Without it such an event is ``invalid_flow_engine_event`` (22023).
        """
        operation = "admit_flow_engine_event_v1"
        p_instance = dict(instance)
        if priority_wins:
            p_instance["native_priority_wins"] = True
        if audience:
            p_instance["native_audience"] = True
        if keyword:
            p_instance["native_keyword"] = True
        if payment_failure_by_phone_offers is not None:
            p_instance["native_payment_failure_by_phone_offers"] = list(payment_failure_by_phone_offers)
        body = json.dumps(
            {"p_instance": p_instance, "p_flow_event": dict(flow_event)},
            ensure_ascii=False,
        )
        try:
            response = await self._request(
                "POST", f"/rest/v1/rpc/{operation}", content=body
            )
        except SupabaseError as exc:
            raise FlowEngineAdmissionUnavailable(f"{operation}_unavailable") from exc
        if _flow_engine_transient_response(response):
            raise FlowEngineAdmissionUnavailable(
                f"{operation}_unavailable: HTTP {response.status_code}"
            )
        if response.status_code != 200:
            reason = _deterministic_rejection(response)
            try:
                error_body = response.json()
            except ValueError:
                error_body = None
            code = error_body.get("code") if isinstance(error_body, dict) else None
            if code in {"22023", "P0002"}:
                raise SupabasePermanentError(
                    f"{operation}_rejected", reason=reason or f"{operation}_rejected"
                )
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _committed_response_rows(response, operation=operation)
        if not rows:
            raise SupabaseCommittedResponseError(f"{operation}_invalid_shape")
        result = []
        try:
            for row in rows:
                outcome = _required_enum(
                    row, "outcome", set(FLOW_ENGINE_NATIVE_OUTCOMES), operation=operation
                )
                reason = row.get("reason")
                created = row.get("created")
                if (reason is not None and (
                    not isinstance(reason, str) or _FLOW_ENGINE_REASON.fullmatch(reason) is None
                )) or (created is not None and not isinstance(created, bool)):
                    raise SupabaseError(f"{operation}_invalid_row")
                entry = FlowEngineNativeAdmissionRow(
                    flow_id=_optional_string(row, "flow_id", operation=operation),
                    outcome=outcome,
                    reason=reason,
                    recovery_case_id=_optional_string(row, "recovery_case_id", operation=operation),
                    scheduled_action_id=_optional_string(
                        row, "scheduled_action_id", operation=operation
                    ),
                    created=created,
                )
                if (outcome == "sin_flujo") != (entry.flow_id is None) or (
                    outcome == "motor_arranco"
                    and (entry.recovery_case_id is None or entry.scheduled_action_id is None)
                ) or (outcome == "motor_no_arranca" and reason is None):
                    raise SupabaseError(f"{operation}_invalid_row")
                result.append(entry)
        except SupabaseError as exc:
            raise SupabaseCommittedResponseError(
                f"{operation}_committed_response_invalid"
            ) from exc
        return tuple(result)

    async def read_flow_engine_start_rejections(
        self,
        instance: Mapping[str, object],
        *,
        only_unnotified: bool,
        limit: int,
    ) -> FlowEngineStartRejections:
        """MOT-002: the engine rejections to tell, by flow, phase and reason."""
        operation = "read_flow_engine_start_rejections_v1"
        if not 1 <= limit <= 50:
            raise ValueError("limit must be between 1 and 50")
        payload = await self._flow_engine_object(operation, {
            "p_instance": dict(instance),
            "p_only_unnotified": only_unnotified,
            "p_limit": limit,
        })
        unnotified = _required_int(payload, "unnotified", operation=operation)
        rows = payload.get("rejections")
        if unnotified < 0 or not isinstance(rows, list) or any(
            not isinstance(row, dict) for row in rows
        ):
            raise SupabaseError(f"{operation}_invalid_shape")
        result = []
        for row in rows:
            reason = _required_string(row, "reason", operation=operation)
            version = row.get("version")
            notified = _required_int(row, "notified_count", operation=operation)
            step = _required_int(row, "step", operation=operation)
            if _FLOW_ENGINE_REASON.fullmatch(reason) is None or notified < 0 or step not in {
                1, 10, 100
            } or (
                version is not None
                and (not isinstance(version, int) or isinstance(version, bool) or version < 1)
            ):
                raise SupabaseError(f"{operation}_invalid_row")
            result.append(FlowEngineStartRejection(
                flow_id=_required_string(row, "flow_id", operation=operation),
                flow_key=_required_string(row, "flow_key", operation=operation),
                product_ref=_required_string(row, "product_ref", operation=operation),
                version=version,
                phase=_required_enum(
                    row, "phase", set(_FLOW_ENGINE_REJECTION_PHASES), operation=operation
                ),
                reason=reason,
                count=_required_positive_int(row, "count", operation=operation),
                step=step,
                notified_count=notified,
                first_at=_required_string(row, "first_at", operation=operation),
                last_at=_required_string(row, "last_at", operation=operation),
            ))
        return FlowEngineStartRejections(unnotified=unnotified, rejections=tuple(result))

    async def mark_flow_engine_start_rejection_notified(
        self,
        *,
        flow_id: str,
        phase: str,
        reason: str,
        notified_count: int,
        notified_at: str,
    ) -> bool:
        """Keep the count that was told; True when this call raised the step."""
        operation = "mark_flow_engine_start_rejection_notified_v1"
        return await self._flow_engine_bool(operation, {
            "p_flow_id": flow_id,
            "p_phase": phase,
            "p_reason": reason,
            "p_notified_count": notified_count,
            "p_notified_at": notified_at,
        })

    async def get_flow_engine_native_step_tail(
        self, action_id: str
    ) -> FlowEngineNativeStepTail | None:
        """The label and note data of a native step, or None for any other."""
        operation = "flow_engine_native_step_tail_v1"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps({"p_action_id": action_id}),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise SupabaseError(f"{operation}_invalid_json") from exc
        if payload is None:
            return None
        if not isinstance(payload, dict):
            raise SupabaseError(f"{operation}_invalid_shape")
        label = payload.get("etiquetar")
        for key in ("etiquetar", "producto", "momento"):
            value = payload.get(key)
            if value is not None and not isinstance(value, str):
                raise SupabaseError(f"{operation}_invalid_row")
        labels = payload.get("etiquetas") or []
        if not isinstance(labels, list) or not all(isinstance(item, str) for item in labels):
            raise SupabaseError(f"{operation}_invalid_row")
        return FlowEngineNativeStepTail(
            flow_id=_required_string(payload, "flow_id", operation=operation),
            version=_required_positive_int(payload, "version", operation=operation),
            etiquetar=label,
            producto=payload.get("producto"),
            momento=payload.get("momento"),
            etiquetas=tuple(labels),
        )

    async def get_flow_engine_native_campaign_origin(
        self, action_id: str
    ) -> FlowEngineNativeCampaignOrigin | None:
        """The trigger, offer and landing of a native run (E-321), or None for any other."""
        operation = "flow_engine_native_campaign_origin_v1"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps({"p_action_id": action_id}),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise SupabaseError(f"{operation}_invalid_json") from exc
        if payload is None:
            return None
        if not isinstance(payload, dict):
            raise SupabaseError(f"{operation}_invalid_shape")
        return FlowEngineNativeCampaignOrigin(
            disparador=_required_string(payload, "disparador", operation=operation),
            oferta=_optional_string(payload, "oferta", operation=operation),
            landing=_optional_string(payload, "landing", operation=operation),
        )

    async def _flow_engine_bool(self, operation: str, body: dict[str, object]) -> bool:
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps(body, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise SupabaseError(f"{operation}_invalid_json") from exc
        if not isinstance(payload, bool):
            raise SupabaseError(f"{operation}_invalid_shape")
        return payload

    async def _flow_engine_object(
        self, operation: str, body: dict[str, object]
    ) -> dict[str, Any]:
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps(body, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise SupabaseError(f"{operation}_invalid_json") from exc
        if not isinstance(payload, dict):
            raise SupabaseError(f"{operation}_invalid_shape")
        return payload

    async def plan_payment_failure_recovery(
        self,
        *,
        webhook_event_id: str,
        contact_id: str,
        external_product_id: str,
        product_name: str,
        offer_code: str | None,
        policy_key: str,
        policy_version: int,
        abandoned_at: str,
        chatwoot_account_id: int | None = None,
        chatwoot_inbox_id: int | None = None,
        external_user_id: str | None = None,
        pilot_boundary: PilotBoundaryConfig | None = None,
    ) -> CartRecoveryPlan:
        """Atomically create the portable payment-failure recovery plan."""
        if (
            pilot_boundary is None
            or chatwoot_account_id is None
            or chatwoot_inbox_id is None
            or external_user_id is None
        ):
            raise SupabaseError(
                "portable_payment_failure_plan_requires_scoped_identity"
            )
        operation = "plan_portable_payment_failure_recovery"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps({
                "p_webhook_event_id": webhook_event_id,
                "p_contact_id": contact_id,
                "p_external_product_id": external_product_id,
                "p_product_name": product_name,
                "p_offer_code": offer_code,
                "p_policy_key": policy_key,
                "p_policy_version": policy_version,
                "p_failed_at": abandoned_at,
                "p_chatwoot_account_id": chatwoot_account_id,
                "p_chatwoot_inbox_id": chatwoot_inbox_id,
                "p_external_user_id": external_user_id,
                "p_scope_key": pilot_boundary.scope_key,
                "p_scope_version": pilot_boundary.scope_version,
            }, ensure_ascii=False),
        )
        if response.status_code != 200:
            rejection = _pilot_plan_rejection(response)
            if rejection is not None:
                raise PilotPlanRejectedError(rejection)
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        created = row.get("created")
        if not isinstance(created, bool):
            raise SupabaseError(f"{operation}_invalid_row")
        return CartRecoveryPlan(
            recovery_case_id=_required_string(
                row, "recovery_case_id", operation=operation
            ),
            followup_sequence_id=_required_string(
                row, "followup_sequence_id", operation=operation
            ),
            scheduled_action_id=_required_string(
                row, "scheduled_action_id", operation=operation
            ),
            created=created,
        )

    async def plan_payment_slip_recovery(
        self,
        *,
        webhook_event_id: str,
        contact_id: str,
        external_product_id: str,
        product_name: str,
        offer_code: str | None,
        policy_key: str,
        policy_version: int,
        abandoned_at: str,
        chatwoot_account_id: int | None = None,
        chatwoot_inbox_id: int | None = None,
        external_user_id: str | None = None,
        pilot_boundary: PilotBoundaryConfig | None = None,
    ) -> CartRecoveryPlan:
        """Atomically create the portable payment-slip recovery plan.

        Calcado de ``plan_payment_failure_recovery``: la RPC es la derivada de
        la del pago fallido y conserva sus parametros (``p_failed_at`` es la
        hora de la ficha). Solo con el scope y la identidad del piloto.
        """
        if (
            pilot_boundary is None
            or chatwoot_account_id is None
            or chatwoot_inbox_id is None
            or external_user_id is None
        ):
            raise SupabaseError(
                "portable_payment_slip_plan_requires_scoped_identity"
            )
        operation = "plan_portable_payment_slip_recovery"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps({
                "p_webhook_event_id": webhook_event_id,
                "p_contact_id": contact_id,
                "p_external_product_id": external_product_id,
                "p_product_name": product_name,
                "p_offer_code": offer_code,
                "p_policy_key": policy_key,
                "p_policy_version": policy_version,
                "p_failed_at": abandoned_at,
                "p_chatwoot_account_id": chatwoot_account_id,
                "p_chatwoot_inbox_id": chatwoot_inbox_id,
                "p_external_user_id": external_user_id,
                "p_scope_key": pilot_boundary.scope_key,
                "p_scope_version": pilot_boundary.scope_version,
            }, ensure_ascii=False),
        )
        if response.status_code != 200:
            rejection = _pilot_plan_rejection(response)
            if rejection is not None:
                raise PilotPlanRejectedError(rejection)
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        created = row.get("created")
        if not isinstance(created, bool):
            raise SupabaseError(f"{operation}_invalid_row")
        return CartRecoveryPlan(
            recovery_case_id=_required_string(
                row, "recovery_case_id", operation=operation
            ),
            followup_sequence_id=_required_string(
                row, "followup_sequence_id", operation=operation
            ),
            scheduled_action_id=_required_string(
                row, "scheduled_action_id", operation=operation
            ),
            created=created,
        )

    async def get_portable_payment_slip_send_context(
        self,
        *,
        action_id: str,
        worker_id: str,
        lease_generation: int,
        now: str,
    ) -> PaymentSlipSendContext:
        """The facts of the latest slip of the case, under the current lease.

        A 55000 (no lease, an action that is not ``payment_slip``, a case
        without a resolved slip) is a ``SupabasePermanentError`` with its
        reason: it does not change by retrying.
        """
        operation = "portable_payment_slip_send_context"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_portable_payment_slip_send_context",
            content=json.dumps({
                "p_action_id": action_id,
                "p_worker_id": worker_id,
                "p_lease_generation": lease_generation,
                "p_now": now,
            }),
        )
        if response.status_code != 200:
            rejection = _pilot_plan_rejection(response)
            if rejection is not None:
                raise SupabasePermanentError(
                    f"{operation}_rejected: {rejection}", reason=rejection
                )
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        if set(row) != {
            "webhook_event_id",
            "payment_type",
            "checkout_country_iso",
            "billet_url",
            "billet_barcode",
            "generated_at",
        }:
            raise _invalid_row_error(operation)
        return PaymentSlipSendContext(
            webhook_event_id=_required_uuid(
                row, "webhook_event_id", operation=operation
            ),
            payment_type=_optional_string(row, "payment_type", operation=operation),
            checkout_country_iso=_optional_string(
                row, "checkout_country_iso", operation=operation
            ),
            billet_url=_optional_string(row, "billet_url", operation=operation),
            billet_barcode=_optional_string(
                row, "billet_barcode", operation=operation
            ),
            generated_at=(
                None
                if row.get("generated_at") is None
                else _required_aware_timestamp(
                    row, "generated_at", operation=operation
                )
            ),
        )

    async def get_flow_engine_native_payment_slip_context_v1(
        self,
        *,
        action_id: str,
        worker_id: str,
        lease_generation: int,
        now: str,
    ) -> PaymentSlipSendContext:
        """The latest slip of a native slip case, under the current lease (E-528, C4, 20261113200000).

        The same row and fence as ``get_portable_payment_slip_send_context``, for a case with a native slip run.

        A 55000 (no lease, an action that is not ``payment_slip``, a case
        without a resolved slip) is a ``SupabasePermanentError`` with its
        reason: it does not change by retrying.
        """
        operation = "flow_engine_native_payment_slip_context"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_flow_engine_native_payment_slip_context_v1",
            content=json.dumps({
                "p_action_id": action_id,
                "p_worker_id": worker_id,
                "p_lease_generation": lease_generation,
                "p_now": now,
            }),
        )
        if response.status_code != 200:
            rejection = _pilot_plan_rejection(response)
            if rejection is not None:
                raise SupabasePermanentError(
                    f"{operation}_rejected: {rejection}", reason=rejection
                )
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        if set(row) != {
            "webhook_event_id",
            "payment_type",
            "checkout_country_iso",
            "billet_url",
            "billet_barcode",
            "generated_at",
        }:
            raise _invalid_row_error(operation)
        return PaymentSlipSendContext(
            webhook_event_id=_required_uuid(
                row, "webhook_event_id", operation=operation
            ),
            payment_type=_optional_string(row, "payment_type", operation=operation),
            checkout_country_iso=_optional_string(
                row, "checkout_country_iso", operation=operation
            ),
            billet_url=_optional_string(row, "billet_url", operation=operation),
            billet_barcode=_optional_string(
                row, "billet_barcode", operation=operation
            ),
            generated_at=(
                None
                if row.get("generated_at") is None
                else _required_aware_timestamp(
                    row, "generated_at", operation=operation
                )
            ),
        )

    async def get_portable_payment_failure_send_context(
        self,
        *,
        action_id: str,
        worker_id: str,
        lease_generation: int,
        now: str,
    ) -> PaymentFailureSendContext:
        """What B1 needs to pick its variant, under the current lease.

        A 55000 (no lease, an action that is not ``payment_failure``, a case
        without its latest refusal) is a ``SupabasePermanentError`` with its
        reason: it does not change by retrying.
        """
        operation = "portable_payment_failure_send_context"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_portable_payment_failure_send_context_v1",
            content=json.dumps({
                "p_action_id": action_id,
                "p_worker_id": worker_id,
                "p_lease_generation": lease_generation,
                "p_now": now,
            }),
        )
        if response.status_code != 200:
            rejection = _pilot_plan_rejection(response)
            if rejection is not None:
                raise SupabasePermanentError(
                    f"{operation}_rejected: {rejection}", reason=rejection
                )
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        if set(row) != {
            "refusal_kind",
            "payment_failure_count",
            "latest_failed_at",
            "payment_type",
            "other_coupon_code",
            "other_coupon_expires_at",
        }:
            raise _invalid_row_error(operation)
        refusal_kind = _required_string(row, "refusal_kind", operation=operation)
        count = _required_int(row, "payment_failure_count", operation=operation)
        if refusal_kind not in PAYMENT_FAILURE_REFUSAL_KINDS or count < 1:
            raise _invalid_row_error(operation)
        other_code = _optional_string(row, "other_coupon_code", operation=operation)
        other_expires = (
            None
            if row.get("other_coupon_expires_at") is None
            else _required_aware_timestamp(
                row, "other_coupon_expires_at", operation=operation
            )
        )
        if (other_code is None) != (other_expires is None):
            raise _invalid_row_error(operation)
        return PaymentFailureSendContext(
            refusal_kind=refusal_kind,
            payment_failure_count=count,
            latest_failed_at=_required_aware_timestamp(
                row, "latest_failed_at", operation=operation
            ),
            payment_type=_optional_string(row, "payment_type", operation=operation),
            other_coupon_code=other_code,
            other_coupon_expires_at=other_expires,
        )

    async def record_payment_failure_first_touch(
        self,
        *,
        action_id: str,
        attempt_id: str,
        worker_id: str,
        lease_generation: int,
        variant: str,
        coupon_code: str | None,
        now: str,
    ) -> str:
        """Record the variant of B1 and the coupon it carries, before the send.

        Idempotent per attempt: the same values again are ``already_recorded``.
        A 55000 (no lease, an action that is not B1, another value for the
        same attempt) is a ``SupabasePermanentError`` with its reason.
        """
        operation = "record_payment_failure_first_touch"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/record_payment_failure_first_touch_v1",
            content=json.dumps({
                "p_action_id": action_id,
                "p_attempt_id": attempt_id,
                "p_worker_id": worker_id,
                "p_lease_generation": lease_generation,
                "p_variant": variant,
                "p_coupon_code": coupon_code,
                "p_now": now,
            }),
        )
        if response.status_code != 200:
            rejection = _pilot_plan_rejection(response)
            if rejection is not None:
                raise SupabasePermanentError(
                    f"{operation}_rejected: {rejection}", reason=rejection
                )
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1 or set(rows[0]) != {"outcome"}:
            raise SupabaseError(f"{operation}_invalid_shape")
        return _required_enum(
            rows[0], "outcome", {"recorded", "already_recorded"}, operation=operation
        )

    async def get_payment_failure_followup_context(
        self,
        *,
        action_id: str,
        worker_id: str,
        lease_generation: int,
        now: str,
    ) -> PaymentFailureFollowupContext:
        """Whether the follow-up of a refused payment is B2 or Z, under the lease.

        A 55000 (no lease, an action that is not the follow-up of a refused
        payment) is a ``SupabasePermanentError`` with its reason: it does not
        change by retrying.
        """
        operation = "payment_failure_followup_context"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_payment_failure_followup_context_v1",
            content=json.dumps({
                "p_action_id": action_id,
                "p_worker_id": worker_id,
                "p_lease_generation": lease_generation,
                "p_now": now,
            }),
        )
        if response.status_code != 200:
            rejection = _pilot_plan_rejection(response)
            if rejection is not None:
                raise SupabasePermanentError(
                    f"{operation}_rejected: {rejection}", reason=rejection
                )
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        if set(row) != {"followup_kind", "first_touch_variant", "payment_failure_count"}:
            raise _invalid_row_error(operation)
        variant = _optional_string(row, "first_touch_variant", operation=operation)
        count = _required_int(row, "payment_failure_count", operation=operation)
        if (
            variant is not None and variant not in PAYMENT_FAILURE_FIRST_TOUCH_VARIANTS
        ) or count < 1:
            raise _invalid_row_error(operation)
        return PaymentFailureFollowupContext(
            followup_kind=_required_enum(
                row, "followup_kind", set(PAYMENT_FAILURE_FOLLOWUP_KINDS), operation=operation
            ),
            first_touch_variant=variant,
            payment_failure_count=count,
        )

    async def apply_hotmart_purchase_approved(
        self,
        *,
        webhook_event_id: str,
        buyer_email: str | None,
        buyer_phone: str | None,
        external_product_id: str,
        offer_code: str | None,
        transaction: str,
        approved_at: str,
    ) -> PurchaseCorrelationResult:
        """Atomically correlate a purchase and stop its recovery sequence."""
        body = json.dumps({
            "p_webhook_event_id": webhook_event_id,
            "p_buyer_email": buyer_email,
            "p_buyer_phone": buyer_phone,
            "p_external_product_id": external_product_id,
            "p_offer_code": offer_code,
            "p_transaction": transaction,
            "p_approved_at": approved_at,
        }, ensure_ascii=False)
        response = await self._request(
            "POST",
            "/rest/v1/rpc/apply_hotmart_purchase_approved",
            content=body,
        )
        operation = "apply_hotmart_purchase_approved"
        if response.status_code != 200:
            try:
                error_body = response.json()
            except ValueError:
                error_body = None
            sqlstate = (
                error_body.get("code")
                if isinstance(error_body, dict)
                else None
            )
            error_message = (
                error_body.get("message")
                if isinstance(error_body, dict)
                else None
            )
            permanent_contract_errors = {
                ("22023", "invalid_purchase_correlation_input"),
                ("22023", "webhook_event_not_purchase_approved"),
                ("22023", "purchase_event_invalid_approved_date"),
                ("22023", "purchase_rpc_payload_mismatch"),
                ("22023", "purchase_approved_at_in_future"),
            }
            error_type = (
                SupabasePermanentError
                if (sqlstate, error_message) in permanent_contract_errors
                else SupabaseError
            )
            raise error_type(
                f"{operation}_failed: HTTP {response.status_code}"
            )
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        return PurchaseCorrelationResult(
            outcome=_required_enum(
                row,
                "outcome",
                {"applied", "already_applied", "not_found", "ambiguous"},
                operation=operation,
            ),
            recovery_case_id=_optional_string(
                row, "recovery_case_id", operation=operation
            ),
            matched_by=_optional_enum(
                row,
                "matched_by",
                {"email", "phone", "email_and_phone"},
                operation=operation,
            ),
        )

    async def apply_chatwoot_inbound_opt_out(
        self,
        *,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        chatwoot_conversation_id: int,
        chatwoot_message_id: int,
        external_user_id: str,
        occurred_at: str,
        rule_key: str,
    ) -> InboundOptOutResult:
        """Persist and atomically apply one canonical inbound opt-out."""
        operation = "apply_chatwoot_inbound_opt_out"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps(
                {
                    "p_chatwoot_account_id": chatwoot_account_id,
                    "p_chatwoot_inbox_id": chatwoot_inbox_id,
                    "p_chatwoot_conversation_id": chatwoot_conversation_id,
                    "p_chatwoot_message_id": chatwoot_message_id,
                    "p_external_user_id": external_user_id,
                    "p_occurred_at": occurred_at,
                    "p_rule_key": rule_key,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        return InboundOptOutResult(
            outcome=_required_enum(
                row,
                "outcome",
                {
                    "applied",
                    "already_applied",
                    "recorded_unmatched",
                    "recorded_ambiguous",
                    "evidence_conflict",
                },
                operation=operation,
            ),
            opt_out_event_id=_required_string(
                row, "opt_out_event_id", operation=operation
            ),
            contact_id=_optional_string(
                row, "matched_contact_id", operation=operation
            ),
            affected_cases=_required_int(
                row, "affected_cases", operation=operation
            ),
            affected_actions=_required_int(
                row, "affected_actions", operation=operation
            ),
            affected_attempts=_required_int(
                row, "affected_attempts", operation=operation
            ),
        )

    async def request_cart_renewal(
        self,
        *,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        chatwoot_conversation_id: int,
        chatwoot_message_id: int,
        external_user_id: str,
        occurred_at: str,
    ) -> str:
        """«Quiero mi 10 %» on A2: bring the pending Z of the cart forward.

        ``advanced``: the person had a pending Z in that conversation; the base
        marks it as requested and makes it due now. ``already_requested``: the
        same request again. ``no_pending_last_touch``: nothing to bring forward,
        the message follows the usual path.
        """
        operation = "request_recovery_renewal_v1"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps(
                {
                    "p_chatwoot_account_id": chatwoot_account_id,
                    "p_chatwoot_inbox_id": chatwoot_inbox_id,
                    "p_chatwoot_conversation_id": chatwoot_conversation_id,
                    "p_chatwoot_message_id": chatwoot_message_id,
                    "p_external_user_id": external_user_id,
                    "p_occurred_at": occurred_at,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        return _required_enum(
            rows[0],
            "outcome",
            {"advanced", "already_requested", "no_pending_last_touch"},
            operation=operation,
        )

    async def close_recovery_case_segment_coupon(
        self,
        *,
        action_id: str,
        attempt_id: str,
        worker_id: str,
        lease_generation: int,
        now: str,
    ) -> str:
        """A2 or Z stopped by a campaign coupon: close attempt, sequence and case.

        ``closed``: the case is cancelled, so a later cart starts clean.
        ``case_not_open``: something else closed the case first (E-339).
        """
        operation = "close_recovery_case_segment_coupon_v1"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps(
                {
                    "p_action_id": action_id,
                    "p_attempt_id": attempt_id,
                    "p_worker_id": worker_id,
                    "p_lease_generation": lease_generation,
                    "p_now": now,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        return _required_enum(
            rows[0], "outcome", {"closed", "case_not_open"}, operation=operation
        )

    async def request_cart_renewal_by_reply(
        self,
        *,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        chatwoot_conversation_id: int,
        chatwoot_message_id: int,
        external_user_id: str,
        occurred_at: str,
    ) -> str:
        """A written reply after A2: the same renewal as «Quiero mi 10 %».

        E-267 (20261102000100). Same outcomes as ``request_cart_renewal`` plus
        ``reply_before_last_touch``: the pending Z was created after the
        message, so the message answered A1 and nothing moves. Whether the
        text is an opt-out or a clear no is decided by the bridge before
        calling: the base does not read text.
        """
        operation = "request_recovery_renewal_by_reply_v1"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps(
                {
                    "p_chatwoot_account_id": chatwoot_account_id,
                    "p_chatwoot_inbox_id": chatwoot_inbox_id,
                    "p_chatwoot_conversation_id": chatwoot_conversation_id,
                    "p_chatwoot_message_id": chatwoot_message_id,
                    "p_external_user_id": external_user_id,
                    "p_occurred_at": occurred_at,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        return _required_enum(
            rows[0], "outcome", set(CART_RENEWAL_BY_REPLY_OUTCOMES), operation=operation
        )

    async def get_recovery_coupon_for_conversation(
        self,
        *,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        chatwoot_conversation_id: int,
        external_user_id: str,
    ) -> RecoveryCouponForConversation | None:
        """The personal coupon the agent may name in this turn, or None.

        E-267 (20261102000100): at most one row. ``valid`` carries the code,
        the discount (a fraction, 0.1 = 10 %), the expiry and the ordinal;
        ``renewal_in_progress`` carries none of them. None: no delivered
        coupon is valid and no renewal is on its way (the agent works as
        before).
        """
        operation = "get_recovery_coupon_for_conversation_v1"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps(
                {
                    "p_chatwoot_account_id": chatwoot_account_id,
                    "p_chatwoot_inbox_id": chatwoot_inbox_id,
                    "p_chatwoot_conversation_id": chatwoot_conversation_id,
                    "p_external_user_id": external_user_id,
                },
                ensure_ascii=False,
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) > 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        if not rows:
            return None
        row = rows[0]
        state = _required_enum(
            row, "state", set(RECOVERY_COUPON_TURN_STATES), operation=operation
        )
        ordinal = row.get("ordinal")
        if not isinstance(ordinal, int) or isinstance(ordinal, bool) or ordinal not in (1, 2):
            raise _invalid_row_error(operation)
        if state == "renewal_in_progress":
            if any(row.get(key) is not None for key in ("code", "discount", "expires_at")):
                raise _invalid_row_error(operation)
            return RecoveryCouponForConversation(
                state=state, code=None, discount=None, expires_at=None, ordinal=ordinal
            )
        code = _required_string(row, "code", operation=operation)
        if _RECOVERY_COUPON_CODE_RE.fullmatch(code) is None:
            raise _invalid_row_error(operation)
        raw_discount = row.get("discount")
        if isinstance(raw_discount, bool) or not isinstance(raw_discount, (int, float, str)):
            raise _invalid_row_error(operation)
        try:
            discount = Decimal(str(raw_discount))
        except InvalidOperation as exc:
            raise _invalid_row_error(operation) from exc
        if not discount.is_finite() or not (Decimal(0) < discount < Decimal("0.99")):
            raise _invalid_row_error(operation)
        return RecoveryCouponForConversation(
            state=state,
            code=code,
            discount=discount,
            expires_at=_required_aware_timestamp(row, "expires_at", operation=operation),
            ordinal=ordinal,
        )
    async def has_chatwoot_opt_out_stop(
        self,
        *,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        chatwoot_conversation_id: int,
        external_user_id: str,
    ) -> bool:
        """Check conversation-local and contact-global durable stop facts."""
        operation = "has_chatwoot_opt_out_stop"
        if not external_user_id.isdigit():
            raise SupabaseError(f"{operation}_invalid_external_user_id")
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps(
                {
                    "p_chatwoot_account_id": chatwoot_account_id,
                    "p_chatwoot_inbox_id": chatwoot_inbox_id,
                    "p_chatwoot_conversation_id": chatwoot_conversation_id,
                    "p_external_user_id": external_user_id,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        try:
            result = response.json()
        except ValueError as exc:
            raise SupabaseError(f"{operation}_invalid_json") from exc
        if not isinstance(result, bool):
            raise SupabaseError(f"{operation}_invalid_shape")
        return result

    async def reconcile_chatwoot_opt_out_stop(
        self,
        *,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        chatwoot_conversation_id: int,
        external_user_id: str,
    ) -> InboundOptOutResult:
        """Reconcile a durable pending stop against current identity state."""
        operation = "reconcile_chatwoot_opt_out_stop"
        if not external_user_id.isdigit():
            raise SupabaseError(f"{operation}_invalid_external_user_id")
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps(
                {
                    "p_chatwoot_account_id": chatwoot_account_id,
                    "p_chatwoot_inbox_id": chatwoot_inbox_id,
                    "p_chatwoot_conversation_id": chatwoot_conversation_id,
                    "p_external_user_id": external_user_id,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        return InboundOptOutResult(
            outcome=_required_enum(
                row,
                "outcome",
                {
                    "applied",
                    "already_applied",
                    "recorded_unmatched",
                    "recorded_ambiguous",
                    "evidence_conflict",
                },
                operation=operation,
            ),
            opt_out_event_id=_required_string(
                row, "opt_out_event_id", operation=operation
            ),
            contact_id=_optional_string(
                row, "matched_contact_id", operation=operation
            ),
            affected_cases=_required_int(
                row, "affected_cases", operation=operation
            ),
            affected_actions=_required_int(
                row, "affected_actions", operation=operation
            ),
            affected_attempts=_required_int(
                row, "affected_attempts", operation=operation
            ),
        )

    async def claim_chatwoot_opt_out_projections(
        self,
        *,
        worker_id: str,
        now: str,
        lease_duration: str,
        batch_size: int,
    ) -> list[OptOutProjectionClaim]:
        operation = "claim_chatwoot_opt_out_projections"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps({
                "p_worker_id": worker_id,
                "p_now": now,
                "p_lease_duration": lease_duration,
                "p_batch_size": batch_size,
            }),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        return [
            OptOutProjectionClaim(
                opt_out_event_id=_required_string(
                    row, "opt_out_event_id", operation=operation
                ),
                chatwoot_account_id=_required_int(
                    row, "chatwoot_account_id", operation=operation
                ),
                chatwoot_inbox_id=_required_int(
                    row, "chatwoot_inbox_id", operation=operation
                ),
                chatwoot_conversation_id=_required_int(
                    row, "chatwoot_conversation_id", operation=operation
                ),
                external_user_id=_required_string(
                    row, "external_user_id", operation=operation
                ),
                lease_generation=_required_int(
                    row, "lease_generation", operation=operation
                ),
            )
            for row in rows
        ]

    async def finalize_chatwoot_opt_out_projection(
        self,
        *,
        opt_out_event_id: str,
        worker_id: str,
        lease_generation: int,
        applied: bool,
        error_code: str | None,
        max_attempts: int,
        now: str,
    ) -> str:
        operation = "finalize_chatwoot_opt_out_projection"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps({
                "p_opt_out_event_id": opt_out_event_id,
                "p_worker_id": worker_id,
                "p_lease_generation": lease_generation,
                "p_applied": applied,
                "p_error_code": error_code,
                "p_max_attempts": max_attempts,
                "p_now": now,
            }),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        return _required_enum(
            rows[0],
            "projection_status",
            {"pending", "applied", "retryable_failed", "dead_letter"},
            operation=operation,
        )

    async def claim_human_handoff_projection_effects(
        self,
        *,
        worker_id: str,
        now: str,
        lease_seconds: int,
        batch_size: int,
    ) -> list[HumanHandoffProjectionClaim]:
        operation = "claim_human_handoff_projection_effects"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps({
                "p_worker_id": worker_id,
                "p_now": now,
                "p_lease_seconds": lease_seconds,
                "p_limit": batch_size,
            }),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _committed_response_rows(response, operation=operation)
        return [
            HumanHandoffProjectionClaim(
                effect_id=_required_uuid(row, "effect_id", operation=operation),
                handoff_request_id=_required_uuid(
                    row, "handoff_request_id", operation=operation
                ),
                effect_kind=_required_enum(
                    row,
                    "effect_kind",
                    {"assignment", "private_note"},
                    operation=operation,
                ),
                current_effect_status=_required_enum(
                    row,
                    "current_effect_status",
                    {"pending", "retryable_failed", "delivery_unknown"},
                    operation=operation,
                ),
                attempt_count=_required_positive_int(
                    row, "attempt_count", operation=operation
                ),
                lease_generation=_required_positive_int(
                    row, "lease_generation", operation=operation
                ),
                expected_team_id=_required_positive_int(
                    row, "expected_team_id", operation=operation
                ),
                chatwoot_account_id=_required_positive_int(
                    row, "chatwoot_account_id", operation=operation
                ),
                chatwoot_inbox_id=_required_positive_int(
                    row, "chatwoot_inbox_id", operation=operation
                ),
                chatwoot_conversation_id=_required_positive_int(
                    row, "chatwoot_conversation_id", operation=operation
                ),
                external_user_id=_required_string(
                    row, "external_user_id", operation=operation
                ),
                private_note_body=_required_string(
                    row, "private_note_body", operation=operation
                ),
                idempotency_marker=_required_string(
                    row, "idempotency_marker", operation=operation
                ),
            )
            for row in rows
        ]

    async def request_human_handoff(
        self,
        *,
        recovery_case_id: str,
        command_key: str,
        reason_code: str,
        requested_by: str,
        projection_policy_key: str,
        projection_policy_version: int,
        source_action_id: str,
        source_attempt_id: str,
        worker_id: str,
        lease_generation: int,
        now: str,
    ) -> HumanHandoffRequestResult:
        operation = "request_human_handoff"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps({
                "p_recovery_case_id": recovery_case_id,
                "p_command_key": command_key,
                "p_reason_code": reason_code,
                "p_requested_by": requested_by,
                "p_projection_policy_key": projection_policy_key,
                "p_projection_policy_version": projection_policy_version,
                "p_source_action_id": source_action_id,
                "p_source_attempt_id": source_attempt_id,
                "p_worker_id": worker_id,
                "p_lease_generation": lease_generation,
                "p_now": now,
            }),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _committed_response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseCommittedResponseError(
                f"{operation}_committed_response_invalid"
            )
        row = rows[0]
        return HumanHandoffRequestResult(
            outcome=_required_enum(
                row,
                "outcome",
                {"requested", "already_requested", "evidence_appended"},
                operation=operation,
            ),
            handoff_request_id=_required_uuid(
                row, "handoff_request_id", operation=operation
            ),
            affected_actions=_required_nonnegative_int(
                row, "affected_actions", operation=operation
            ),
            affected_attempts=_required_nonnegative_int(
                row, "affected_attempts", operation=operation
            ),
        )

    async def request_inbound_human_handoff(
        self,
        *,
        commercial_case_id: str,
        command_key: str,
        reason_code: str,
        projection_policy_key: str,
        projection_policy_version: int,
        now: str,
        detail_reason_code: str | None = None,
    ) -> HumanHandoffRequestResult:
        """Atomically stop one inbound case and enqueue its handoff effects."""
        operation = "request_inbound_human_handoff"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps({
                "p_commercial_case_id": commercial_case_id,
                "p_command_key": command_key,
                "p_reason_code": reason_code,
                "p_detail_reason_code": detail_reason_code,
                "p_projection_policy_key": projection_policy_key,
                "p_projection_policy_version": projection_policy_version,
                "p_now": now,
            }),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _committed_response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseCommittedResponseError(
                f"{operation}_committed_response_invalid"
            )
        row = rows[0]
        return HumanHandoffRequestResult(
            outcome=_required_enum(
                row,
                "outcome",
                {"requested", "already_requested"},
                operation=operation,
            ),
            handoff_request_id=_required_uuid(
                row, "handoff_request_id", operation=operation
            ),
            affected_actions=_required_nonnegative_int(
                row, "affected_actions", operation=operation
            ),
            affected_attempts=_required_nonnegative_int(
                row, "affected_attempts", operation=operation
            ),
        )

    async def finalize_human_handoff_projection_effect(
        self,
        *,
        effect_id: str,
        worker_id: str,
        lease_generation: int,
        outcome: str,
        error_code: str | None,
        retry_at: str | None,
        now: str,
    ) -> HumanHandoffProjectionFinalization:
        operation = "finalize_human_handoff_projection_effect"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps({
                "p_effect_id": effect_id,
                "p_worker_id": worker_id,
                "p_lease_generation": lease_generation,
                "p_outcome": outcome,
                "p_error_code": error_code,
                "p_retry_at": retry_at,
                "p_now": now,
            }),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _committed_response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseCommittedResponseError(
                f"{operation}_committed_response_invalid"
            )
        row = rows[0]
        result = HumanHandoffProjectionFinalization(
            effect_status=_required_enum(
                row,
                "effect_status",
                {
                    "applied",
                    "retryable_failed",
                    "delivery_unknown",
                    "conflict",
                    "dead_letter",
                },
                operation=operation,
            ),
            handoff_status=_required_enum(
                row,
                "handoff_status",
                {"projected", "projection_failed", "dead_letter"},
                operation=operation,
            ),
        )

        if result.effect_status != outcome:
            raise SupabaseCommittedResponseError(
                f"{operation}_committed_response_mismatch"
            )
        return result

    async def get_human_handoff_projection_status(
        self,
    ) -> HumanHandoffProjectionStatus:
        operation = "get_human_handoff_projection_status"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content="{}",
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        return HumanHandoffProjectionStatus(
            pending_count=_required_nonnegative_int(
                row, "pending_count", operation=operation
            ),
            retryable_count=_required_nonnegative_int(
                row, "retryable_count", operation=operation
            ),
            delivery_unknown_count=_required_nonnegative_int(
                row, "delivery_unknown_count", operation=operation
            ),
            conflict_count=_required_nonnegative_int(
                row, "conflict_count", operation=operation
            ),
            dead_letter_count=_required_nonnegative_int(
                row, "dead_letter_count", operation=operation
            ),
        )

    async def get_precheckout_delayed_first_touch_readiness(
        self,
    ) -> PrecheckoutDelayedFirstTouchReadiness:
        operation = "get_precheckout_delayed_first_touch_readiness"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content="{}",
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        migration_tracking_complete = _required_bool(
            row, "migration_tracking_complete", operation=operation
        )
        scope_configured = _required_bool(
            row, "scope_configured", operation=operation
        )
        timer_binding_enabled = _required_bool(
            row, "timer_binding_enabled", operation=operation
        )
        first_touch_binding_enabled = _required_bool(
            row, "first_touch_binding_enabled", operation=operation
        )
        runtime_state = row.get("runtime_state")
        if runtime_state is not None and runtime_state not in {
            "inactive", "armed", "paused", "closed",
        }:
            raise SupabaseCommittedResponseError(operation)
        runtime_generation = row.get("runtime_generation")
        timer_binding_generation = row.get("timer_binding_generation")
        for value in (runtime_generation, timer_binding_generation):
            if value is not None and (
                not isinstance(value, int)
                or isinstance(value, bool)
                or value < 0
            ):
                raise SupabaseCommittedResponseError(operation)
        reason_code = _required_string(row, "reason_code", operation=operation)
        if reason_code not in {
            "migration_tracking_incomplete",
            "precheckout_scope_not_configured",
            "precheckout_runtime_not_inactive",
            "timer_binding_disabled",
            "timer_binding_policy_mismatch",
            "first_touch_binding_disabled",
            "precheckout_first_touch_ready",
        }:
            raise SupabaseCommittedResponseError(operation)
        return PrecheckoutDelayedFirstTouchReadiness(
            migration_tracking_complete=migration_tracking_complete,
            scope_configured=scope_configured,
            runtime_state=runtime_state,
            runtime_generation=runtime_generation,
            timer_binding_enabled=timer_binding_enabled,
            timer_binding_generation=timer_binding_generation,
            first_touch_binding_enabled=first_touch_binding_enabled,
            due_count=_required_nonnegative_int(
                row, "due_count", operation=operation
            ),
            reserved_count=_required_nonnegative_int(
                row, "reserved_count", operation=operation
            ),
            request_started_count=_required_nonnegative_int(
                row, "request_started_count", operation=operation
            ),
            delivery_unknown_count=_required_nonnegative_int(
                row, "delivery_unknown_count", operation=operation
            ),
            reason_code=reason_code,
        )

    async def claim_due_followup_actions(
        self,
        *,
        worker_id: str,
        now: str,
        lease_duration: str,
        batch_size: int,
    ) -> list[ScheduledAction]:
        """Claim due actions; PostgreSQL remains the queue authority."""
        body = json.dumps({
            "p_worker_id": worker_id,
            "p_now": now,
            "p_lease_duration": lease_duration,
            "p_batch_size": batch_size,
        }, ensure_ascii=False)
        response = await self._request(
            "POST",
            "/rest/v1/rpc/claim_due_followup_actions",
            content=body,
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"claim_due_followup_actions_failed: HTTP {response.status_code}"
            )
        operation = "claim_due_followup_actions"
        rows = _response_rows(response, operation=operation)
        actions: list[ScheduledAction] = []
        for row in rows:
            actions.append(ScheduledAction(
                action_id=_required_string(row, "id", operation=operation),
                recovery_case_id=_required_string(
                    row, "recovery_case_id", operation=operation
                ),
                followup_sequence_id=_required_string(
                    row, "followup_sequence_id", operation=operation
                ),
                action_type=_required_enum(
                    row,
                    "action_type",
                    {"first_contact_review", "no_reply_review", "reconcile_delivery"},
                    operation=operation,
                ),
                status=_required_enum(
                    row,
                    "status",
                    {"pending", "deferred", "retryable_failed"},
                    operation=operation,
                ),
                due_at=_required_string(row, "due_at", operation=operation),
                expires_at=_required_string(row, "expires_at", operation=operation),
                expected_case_version=_required_int(
                    row, "expected_case_version", operation=operation
                ),
                policy_key=_required_string(row, "policy_key", operation=operation),
                policy_version=_required_int(
                    row, "policy_version", operation=operation
                ),
                step_key=_required_string(row, "step_key", operation=operation),
                anchor_type=_required_string(row, "anchor_type", operation=operation),
                anchor_subject_internal_id=_required_string(
                    row, "anchor_subject_internal_id", operation=operation
                ),
                anchor_observed_at=_required_string(
                    row, "anchor_observed_at", operation=operation
                ),
                lease_owner=_required_string(row, "lease_owner", operation=operation),
                lease_generation=_required_int(
                    row, "lease_generation", operation=operation
                ),
                lease_expires_at=_required_string(
                    row, "lease_expires_at", operation=operation
                ),
                idempotency_key=_required_string(
                    row, "idempotency_key", operation=operation
                ),
            ))
        return actions

    async def get_followup_execution_context(
        self,
        *,
        action_id: str,
        worker_id: str,
        lease_generation: int,
        now: str,
    ) -> FollowupExecutionContext:
        """Read the minimal fenced case context needed before agent reasoning."""
        operation = "get_followup_execution_context"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps({
                "p_action_id": action_id,
                "p_worker_id": worker_id,
                "p_lease_generation": lease_generation,
                "p_now": now,
            }, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        returned_action_id = _required_string(row, "action_id", operation=operation)
        if returned_action_id != action_id:
            raise SupabaseError(f"{operation}_action_mismatch")
        return FollowupExecutionContext(
            action_id=returned_action_id,
            action_type=_required_enum(
                row,
                "action_type",
                {"first_contact_review", "no_reply_review", "reconcile_delivery"},
                operation=operation,
            ),
            step_key=_required_string(row, "step_key", operation=operation),
            recovery_case_id=_required_string(
                row, "recovery_case_id", operation=operation
            ),
            contact_id=_required_string(row, "contact_id", operation=operation),
            source_event_id=_required_string(
                row, "source_event_id", operation=operation
            ),
            buyer_name=_optional_string(row, "buyer_name", operation=operation),
            buyer_email=_optional_string(row, "buyer_email", operation=operation),
            buyer_phone=_optional_string(row, "buyer_phone", operation=operation),
            product_name=_required_string(row, "product_name", operation=operation),
            offer_code=_optional_string(row, "offer_code", operation=operation),
            current_goal=_optional_string(row, "current_goal", operation=operation),
            lead_stage=_required_enum(
                row, "lead_stage", _LEAD_STAGES, operation=operation
            ),
            audience_product_ref=_optional_string(
                row, "flow_engine_audience_product_ref", operation=operation
            ),
        )

    async def get_followup_chatwoot_context(
        self,
        *,
        action_id: str,
        worker_id: str,
        lease_generation: int,
        now: str,
    ) -> ChatwootAuthorityContext:
        """Read fenced external identifiers needed for canonical Chatwoot checks."""
        operation = "get_followup_chatwoot_context"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps({
                "p_action_id": action_id,
                "p_worker_id": worker_id,
                "p_lease_generation": lease_generation,
                "p_now": now,
            }, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        returned_action_id = _required_string(row, "action_id", operation=operation)
        if returned_action_id != action_id:
            raise SupabaseError(f"{operation}_action_mismatch")
        return ChatwootAuthorityContext(
            action_id=returned_action_id,
            action_type=_required_enum(
                row, "action_type",
                {"first_contact_review", "no_reply_review", "reconcile_delivery"},
                operation=operation,
            ),
            chatwoot_account_id=_optional_chatwoot_account_id(
                row, "chatwoot_account_id", operation=operation
            ),
            external_conversation_id=_optional_positive_int(
                row, "external_conversation_id", operation=operation
            ),
            expected_inbox_id=_optional_positive_int(
                row, "expected_inbox_id", operation=operation
            ),
            anchor_external_message_id=_optional_positive_int(
                row, "anchor_external_message_id", operation=operation
            ),
        )

    async def reevaluate_followup_action(
        self,
        *,
        action_id: str,
        worker_id: str,
        lease_generation: int,
        now: str,
        chatwoot_evidence: dict[str, object] | None = None,
        anchor_type: str | None = None,
    ) -> ReevaluationDecision:
        """Apply deterministic guards and atomically persist non-execute results.

        ``anchor_type`` picks the RPC. An action anchored to
        ``precheckout_intent`` (the first contact after the landing form) goes
        through ``reevaluate_portable_precheckout_action``, which first checks
        the stops of that flow (purchase, cart or payment failure, opt-out,
        lost consent) and only then delegates to the shared reevaluation. Every
        other anchor, and no anchor, uses ``reevaluate_followup_action`` as
        before. Both take the same arguments and return the same row.
        """
        operation = (
            "reevaluate_portable_precheckout_action"
            if anchor_type == PRECHECKOUT_INTENT_ANCHOR
            else "reevaluate_followup_action"
        )
        rpc_body: dict[str, object] = {
            "p_action_id": action_id,
            "p_worker_id": worker_id,
            "p_lease_generation": lease_generation,
            "p_now": now,
            "p_chatwoot_checked": chatwoot_evidence is not None,
        }
        if chatwoot_evidence is not None:
            rpc_body.update(chatwoot_evidence)
        body = json.dumps(rpc_body, ensure_ascii=False)
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=body,
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"{operation}_failed: HTTP {response.status_code}"
            )
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        returned_action_id = _required_string(
            row, "action_id", operation=operation
        )
        if returned_action_id != action_id:
            raise SupabaseError(f"{operation}_action_mismatch")
        return ReevaluationDecision(
            action_id=returned_action_id,
            decision=_required_enum(
                row,
                "decision",
                {"execute", "cancel", "pause", "expire", "escalate", "defer"},
                operation=operation,
            ),
            reason_code=_required_string(row, "reason_code", operation=operation),
            case_version=_required_int(row, "case_version", operation=operation),
            sequence_revision=_required_int(
                row, "sequence_revision", operation=operation
            ),
        )

    async def reserve_followup_delivery_attempt(
        self,
        *,
        action_id: str,
        worker_id: str,
        lease_generation: int,
        expected_case_version: int,
        expected_sequence_revision: int,
        channel: str,
        mode: str,
        now: str,
    ) -> DeliveryAttempt:
        """Reserve the durable effect ledger entry for an execute decision."""
        operation = "reserve_followup_delivery_attempt"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps({
                "p_action_id": action_id,
                "p_worker_id": worker_id,
                "p_lease_generation": lease_generation,
                "p_expected_case_version": expected_case_version,
                "p_expected_sequence_revision": expected_sequence_revision,
                "p_channel": channel,
                "p_mode": mode,
                "p_now": now,
            }, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        returned_action_id = _required_string(row, "action_id", operation=operation)
        if returned_action_id != action_id:
            raise SupabaseError(f"{operation}_action_mismatch")
        returned_generation = _required_int(
            row, "lease_generation", operation=operation
        )
        if returned_generation != lease_generation:
            raise SupabaseError(f"{operation}_lease_mismatch")
        returned_case_version = _required_int(
            row, "expected_case_version", operation=operation
        )
        returned_sequence_revision = _required_int(
            row, "expected_sequence_revision", operation=operation
        )
        if (
            returned_case_version != expected_case_version
            or returned_sequence_revision != expected_sequence_revision
        ):
            raise SupabaseError(f"{operation}_revision_mismatch")
        return DeliveryAttempt(
            attempt_id=_required_string(row, "id", operation=operation),
            action_id=returned_action_id,
            idempotency_key=_required_string(
                row, "idempotency_key", operation=operation
            ),
            attempt_number=_required_int(
                row, "attempt_number", operation=operation
            ),
            channel=_required_enum(
                row, "channel", {"whatsapp"}, operation=operation
            ),
            mode=_required_enum(
                row,
                "mode",
                {"freeform", "approved_template"},
                operation=operation,
            ),
            phase=_required_enum(
                row,
                "phase",
                {"reserved", "request_started"},
                operation=operation,
            ),
            lease_generation=returned_generation,
            expected_case_version=returned_case_version,
            expected_sequence_revision=returned_sequence_revision,
        )

    async def mark_followup_request_started(
        self,
        *,
        action_id: str,
        attempt_id: str,
        worker_id: str,
        lease_generation: int,
        now: str,
        pilot_boundary: PilotBoundaryConfig | None = None,
        anchor_type: str | None = None,
    ) -> DeliveryAttempt:
        """Persist the last authorization boundary immediately before HTTP."""
        if anchor_type == "payment_failure":
            if pilot_boundary is None:
                raise SupabaseError("payment_failure_pilot_boundary_required")
            operation = "mark_portable_payment_failure_request_started"
        elif anchor_type == PAYMENT_SLIP_ANCHOR:
            # Derived from the payment failure one: it only starts a
            # payment_slip action and authorizes it against the scope bound to
            # the case with PURCHASE_BILLET_PRINTED.
            if pilot_boundary is None:
                raise SupabaseError("payment_slip_pilot_boundary_required")
            operation = "mark_portable_payment_slip_request_started"
        elif anchor_type == PRECHECKOUT_INTENT_ANCHOR:
            # The first contact after the form only starts through its own
            # RPC: it authorizes against the landing scope bound to the case
            # and checks the stops of the flow again under the opt-out lock.
            # Without the pilot boundary it does not start at all.
            if pilot_boundary is None:
                raise SupabaseError("precheckout_intent_pilot_boundary_required")
            operation = "mark_portable_precheckout_request_started"
        elif pilot_boundary is not None:
            operation = "mark_lancemos_pilot_request_started"
        else:
            operation = "mark_followup_request_started"
        rpc_body: dict[str, object] = {
            "p_action_id": action_id,
            "p_attempt_id": attempt_id,
            "p_worker_id": worker_id,
            "p_lease_generation": lease_generation,
            "p_now": now,
        }
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps(rpc_body, ensure_ascii=False),
        )
        if response.status_code != 200:
            if pilot_boundary is not None:
                # The base refused to start on purpose. It is not a failure
                # of the call: the dispatcher leaves this action and goes on
                # with the rest of the batch.
                rejection = _pilot_request_start_rejection(response)
                if rejection is not None:
                    raise PilotRequestStartRejectedError(rejection)
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        try:
            rows = _response_rows(response, operation=operation)
            if len(rows) != 1:
                raise SupabaseError(f"{operation}_invalid_shape")
            row = rows[0]
            returned_attempt_id = _required_string(row, "id", operation=operation)
            returned_action_id = _required_string(row, "action_id", operation=operation)
            returned_generation = _required_int(
                row, "lease_generation", operation=operation
            )
            phase = _required_enum(
                row, "phase", {"request_started"}, operation=operation
            )
            if returned_attempt_id != attempt_id:
                raise SupabaseError(f"{operation}_attempt_mismatch")
            if returned_action_id != action_id:
                raise SupabaseError(f"{operation}_action_mismatch")
            if returned_generation != lease_generation:
                raise SupabaseError(f"{operation}_lease_mismatch")
            if pilot_boundary is not None:
                _required_string(row, "pilot_authorization_id", operation=operation)
                _required_int(row, "pilot_runtime_generation", operation=operation)
                if not isinstance(row.get("pilot_authorization_replayed"), bool):
                    raise SupabaseError(f"{operation}_invalid_row")
            return DeliveryAttempt(
                attempt_id=returned_attempt_id,
                action_id=returned_action_id,
                idempotency_key=_required_string(
                    row, "idempotency_key", operation=operation
                ),
                attempt_number=_required_int(
                    row, "attempt_number", operation=operation
                ),
                channel=_required_enum(
                    row, "channel", {"whatsapp"}, operation=operation
                ),
                mode=_required_enum(
                    row,
                    "mode",
                    {"freeform", "approved_template"},
                    operation=operation,
                ),
                phase=phase,
                lease_generation=returned_generation,
                expected_case_version=_required_int(
                    row, "expected_case_version", operation=operation
                ),
                expected_sequence_revision=_required_int(
                    row, "expected_sequence_revision", operation=operation
                ),
            )
        except SupabaseError as exc:
            raise SupabaseCommittedResponseError(str(exc)) from exc

    async def finalize_followup_delivery_attempt(
        self,
        *,
        action_id: str,
        attempt_id: str,
        worker_id: str,
        lease_generation: int,
        outcome: str,
        remote_message_id: str | None,
        accepted_message_id: str | None,
        reason_code: str,
        next_attempt_at: str | None,
        reconciliation_deadline: str | None,
        now: str,
    ) -> DeliveryFinalization:
        """Finalize one started non-accepted attempt through the fenced RPC."""
        operation = "finalize_followup_delivery_attempt"
        if outcome == "accepted_by_chatwoot":
            raise SupabaseError(f"{operation}_canonical_acceptance_required")
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps({
                "p_action_id": action_id,
                "p_attempt_id": attempt_id,
                "p_worker_id": worker_id,
                "p_lease_generation": lease_generation,
                "p_outcome": outcome,
                "p_remote_message_id": remote_message_id,
                "p_accepted_message_id": accepted_message_id,
                "p_reason_code": reason_code,
                "p_next_attempt_at": next_attempt_at,
                "p_reconciliation_deadline": reconciliation_deadline,
                "p_now": now,
            }, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        returned_action_id = _required_string(row, "id", operation=operation)
        if returned_action_id != action_id:
            raise SupabaseError(f"{operation}_action_mismatch")
        return DeliveryFinalization(
            action_id=returned_action_id,
            status=_required_enum(
                row,
                "status",
                {
                    "pending",
                    "deferred",
                    "retryable_failed",
                    "delivery_unknown",
                    "accepted_by_chatwoot",
                    "cancelled",
                    "skipped",
                    "expired",
                    "permanent_failed",
                    "superseded",
                },
                operation=operation,
            ),
            terminal_reason=_optional_string(
                row, "terminal_reason", operation=operation
            ),
        )

    async def record_and_finalize_followup_acceptance(
        self,
        *,
        action_id: str,
        attempt_id: str,
        worker_id: str,
        lease_generation: int,
        external_conversation_id: str,
        remote_message_id: str,
        message_content: str,
        now: str,
    ) -> DeliveryFinalization:
        """Atomically persist the canonical accepted message and finalize its attempt."""
        operation = "record_and_finalize_followup_acceptance"
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{operation}",
            content=json.dumps({
                "p_action_id": action_id,
                "p_attempt_id": attempt_id,
                "p_worker_id": worker_id,
                "p_lease_generation": lease_generation,
                "p_external_conversation_id": str(external_conversation_id),
                "p_remote_message_id": str(remote_message_id),
                "p_message_content": message_content,
                "p_now": now,
            }, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        returned_action_id = _required_string(row, "id", operation=operation)
        if returned_action_id != action_id:
            raise SupabaseError(f"{operation}_action_mismatch")
        status = _required_enum(
            row,
            "status",
            {"accepted_by_chatwoot"},
            operation=operation,
        )
        return DeliveryFinalization(
            action_id=returned_action_id,
            status=status,
            terminal_reason=_optional_string(
                row, "terminal_reason", operation=operation
            ),
        )

    # ── Contact lookup ────────────────────────────────────────────

    async def find_contact_by_email(self, email: str) -> ContactMatch | None:
        """Find a contact via a normalised email in contact_points."""
        response = await self._request(
            "GET",
            "/rest/v1/contact_points",
            params={
                "select": (
                    "contact_id,"
                    "normalized_value,"
                    "type,"
                    "contacts!inner("
                    "id,full_name,email,phone,"
                    "contact_permission,lifecycle_status"
                    ")"
                ),
                "normalized_value": f"eq.{email}",
                "type": "eq.email",
                "limit": "2",
            },
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"find_contact_by_email_failed: HTTP {response.status_code}"
            )
        rows = _response_rows(response, operation="find_contact_by_email")
        if not rows:
            return None
        if len(rows) != 1:
            raise SupabaseError("find_contact_by_email_ambiguous")
        row = rows[0]
        contact = row.get("contacts")
        if not isinstance(contact, dict):
            raise SupabaseError("find_contact_by_email_invalid_row")
        return ContactMatch(
            contact_id=_required_string(
                contact, "id", operation="find_contact_by_email"
            ),
            full_name=_optional_string(
                contact, "full_name", operation="find_contact_by_email"
            ),
            email=_optional_string(
                contact, "email", operation="find_contact_by_email"
            ),
            phone=_optional_string(
                contact, "phone", operation="find_contact_by_email"
            ),
            contact_permission=_required_enum(
                contact,
                "contact_permission",
                _CONTACT_PERMISSIONS,
                operation="find_contact_by_email",
            ),
            lifecycle_status=_required_enum(
                contact,
                "lifecycle_status",
                _LIFECYCLE_STATUSES,
                operation="find_contact_by_email",
            ),
            matched_by="email",
        )

    async def find_contact_by_phone(self, phone: str) -> ContactMatch | None:
        """Find a contact via a normalised phone in contact_points."""
        response = await self._request(
            "GET",
            "/rest/v1/contact_points",
            params={
                "select": (
                    "contact_id,"
                    "normalized_value,"
                    "type,"
                    "contacts!inner("
                    "id,full_name,email,phone,"
                    "contact_permission,lifecycle_status"
                    ")"
                ),
                "normalized_value": f"eq.{phone}",
                "type": "eq.phone",
                "limit": "2",
            },
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"find_contact_by_phone_failed: HTTP {response.status_code}"
            )
        rows = _response_rows(response, operation="find_contact_by_phone")
        if not rows:
            return None
        if len(rows) != 1:
            raise SupabaseError("find_contact_by_phone_ambiguous")
        row = rows[0]
        contact = row.get("contacts")
        if not isinstance(contact, dict):
            raise SupabaseError("find_contact_by_phone_invalid_row")
        return ContactMatch(
            contact_id=_required_string(
                contact, "id", operation="find_contact_by_phone"
            ),
            full_name=_optional_string(
                contact, "full_name", operation="find_contact_by_phone"
            ),
            email=_optional_string(
                contact, "email", operation="find_contact_by_phone"
            ),
            phone=_optional_string(
                contact, "phone", operation="find_contact_by_phone"
            ),
            contact_permission=_required_enum(
                contact,
                "contact_permission",
                _CONTACT_PERMISSIONS,
                operation="find_contact_by_phone",
            ),
            lifecycle_status=_required_enum(
                contact,
                "lifecycle_status",
                _LIFECYCLE_STATUSES,
                operation="find_contact_by_phone",
            ),
            matched_by="phone",
        )

    async def find_contact_by_phones(
        self, phones: Sequence[str]
    ) -> ContactMatch | None:
        """Find one contact by any of the equivalent forms of a phone.

        The portable runtime passes the forms that share one canonical WhatsApp
        phone (``bridge.phones.equivalent_whatsapp_phones``): the landing form
        stores ``52`` + 10 digits and Hotmart ``521`` + 10 for the same mobile.
        One contact can own a point for each form, so the lookup is ambiguous
        only when the rows belong to different contacts.
        ``find_contact_by_phone`` stays exact for every other caller.
        """
        operation = "find_contact_by_phones"
        values = tuple(dict.fromkeys(phones))
        if not values or any(
            not isinstance(value, str) or _PHONE_DIGITS_RE.fullmatch(value) is None
            for value in values
        ):
            raise SupabaseError(f"{operation}_invalid_input")
        response = await self._request(
            "GET",
            "/rest/v1/contact_points",
            params={
                "select": (
                    "contact_id,"
                    "normalized_value,"
                    "type,"
                    "contacts!inner("
                    "id,full_name,email,phone,"
                    "contact_permission,lifecycle_status"
                    ")"
                ),
                "normalized_value": f"in.({','.join(values)})",
                "type": "eq.phone",
                # One contact owns at most one point per form; one row more
                # is enough to see a second owner.
                "limit": str(len(values) + 1),
            },
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if not rows:
            return None
        contacts: dict[str, dict[str, Any]] = {}
        for row in rows:
            contact = row.get("contacts")
            if not isinstance(contact, dict):
                raise SupabaseError(f"{operation}_invalid_row")
            contacts[_required_string(contact, "id", operation=operation)] = contact
        if len(contacts) != 1:
            raise SupabaseError(f"{operation}_ambiguous")
        [(contact_id, contact)] = contacts.items()
        return ContactMatch(
            contact_id=contact_id,
            full_name=_optional_string(contact, "full_name", operation=operation),
            email=_optional_string(contact, "email", operation=operation),
            phone=_optional_string(contact, "phone", operation=operation),
            contact_permission=_required_enum(
                contact,
                "contact_permission",
                _CONTACT_PERMISSIONS,
                operation=operation,
            ),
            lifecycle_status=_required_enum(
                contact,
                "lifecycle_status",
                _LIFECYCLE_STATUSES,
                operation=operation,
            ),
            matched_by="phone",
        )

    # ── Contact creation ──────────────────────────────────────────

    async def create_contact(
        self,
        *,
        full_name: str | None,
        email: str | None,
        phone: str | None,
        country_iso: str | None,
    ) -> str:
        """Create a new contact and return its id."""
        body = json.dumps(
            {
                "full_name": full_name,
                "email": email,
                "phone": phone,
                "country_iso": country_iso,
                "lifecycle_status": "lead",
                "contact_permission": "unknown",
            },
            ensure_ascii=False,
        )
        response = await self._request(
            "POST",
            "/rest/v1/contacts",
            content=body,
            prefer="return=representation",
        )
        if response.status_code != 201:
            raise SupabaseError(
                f"create_contact_failed: HTTP {response.status_code}"
            )
        rows = response.json()
        if not isinstance(rows, list) or not rows:
            raise SupabaseError("create_contact_no_id_returned")
        return rows[0]["id"]

    async def create_contact_point(
        self,
        *,
        contact_id: str,
        point_type: str,
        raw_value: str,
        normalized_value: str,
        source: str,
        source_event_id: str,
    ) -> None:
        """Create a contact_point for a contact."""
        body = json.dumps(
            {
                "contact_id": contact_id,
                "type": point_type,
                "raw_value": raw_value,
                "normalized_value": normalized_value,
                "source": source,
                "source_event_id": source_event_id,
            },
            ensure_ascii=False,
        )
        response = await self._request(
            "POST",
            "/rest/v1/contact_points",
            content=body,
            prefer="return=minimal,resolution=ignore-duplicates",
        )
        if response.status_code not in (200, 201, 409):
            raise SupabaseError(
                f"create_contact_point_failed: HTTP {response.status_code}"
            )

    # ── Conversation lookup ───────────────────────────────────────

    async def fetch_conversations(
        self, *, contact_id: str
    ) -> list[ConversationSummary]:
        """Fetch all conversations for a contact."""
        response = await self._request(
            "GET",
            "/rest/v1/conversations",
            params={
                "select": (
                    "id,status,automation_status,human_takeover,"
                    "last_message_direction,last_inbound_at,"
                    "last_outbound_at,paused_until"
                ),
                "contact_id": f"eq.{contact_id}",
                "order": "created_at.desc",
            },
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"fetch_conversations_failed: HTTP {response.status_code}"
            )
        operation = "fetch_conversations"
        rows = _response_rows(response, operation=operation)
        summaries: list[ConversationSummary] = []
        for row in rows:
            human_takeover = row.get("human_takeover")
            if not isinstance(human_takeover, bool):
                raise SupabaseError(f"{operation}_invalid_row")
            summaries.append(
                ConversationSummary(
                    conversation_id=_required_string(
                        row, "id", operation=operation
                    ),
                    status=_required_enum(
                        row, "status", _CONVERSATION_STATUSES,
                        operation=operation,
                    ),
                    automation_status=_required_enum(
                        row, "automation_status", _AUTOMATION_STATUSES,
                        operation=operation,
                    ),
                    human_takeover=human_takeover,
                    last_message_direction=_optional_enum(
                        row,
                        "last_message_direction",
                        {"inbound", "outbound"},
                        operation=operation,
                    ),
                    last_inbound_at=_optional_string(
                        row, "last_inbound_at", operation=operation
                    ),
                    last_outbound_at=_optional_string(
                        row, "last_outbound_at", operation=operation
                    ),
                    paused_until=_optional_string(
                        row, "paused_until", operation=operation
                    ),
                )
            )
        return summaries

    # ── Recovery case lookup ──────────────────────────────────────

    async def fetch_recovery_cases(
        self, *, contact_id: str
    ) -> list[RecoveryCaseSummary]:
        """Fetch all recovery cases for a contact."""
        response = await self._request(
            "GET",
            "/rest/v1/recovery_cases",
            params={
                "select": (
                    "id,status,lead_stage,current_goal,product_name"
                ),
                "contact_id": f"eq.{contact_id}",
                "order": "created_at.desc",
            },
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"fetch_recovery_cases_failed: HTTP {response.status_code}"
            )
        operation = "fetch_recovery_cases"
        rows = _response_rows(response, operation=operation)
        summaries: list[RecoveryCaseSummary] = []
        for row in rows:
            summaries.append(
                RecoveryCaseSummary(
                    recovery_case_id=_required_string(
                        row, "id", operation=operation
                    ),
                    status=_required_enum(
                        row, "status", _RECOVERY_CASE_STATUSES,
                        operation=operation,
                    ),
                    lead_stage=_required_enum(
                        row, "lead_stage", _LEAD_STAGES,
                        operation=operation,
                    ),
                    current_goal=_optional_string(
                        row, "current_goal", operation=operation
                    ),
                    product_name=_required_string(
                        row, "product_name", operation=operation
                    ),
                )
            )
        return summaries

    # ── Channel identity lookup ────────────────────────────────────

    async def fetch_channel_identities(
        self, *, contact_id: str
    ) -> list[ChannelIdentitySummary]:
        """Fetch all channel identities for a contact."""
        response = await self._request(
            "GET",
            "/rest/v1/channel_identities",
            params={
                "select": "id,channel,external_user_id,identity_status",
                "contact_id": f"eq.{contact_id}",
                "order": "created_at.desc",
            },
        )
        if response.status_code != 200:
            raise SupabaseError(
                f"fetch_channel_identities_failed: HTTP {response.status_code}"
            )
        operation = "fetch_channel_identities"
        rows = _response_rows(response, operation=operation)
        summaries: list[ChannelIdentitySummary] = []
        for row in rows:
            summaries.append(
                ChannelIdentitySummary(
                    channel_identity_id=_required_string(
                        row, "id", operation=operation
                    ),
                    channel=_required_enum(
                        row, "channel", _CHANNELS, operation=operation
                    ),
                    external_user_id=_optional_string(
                        row, "external_user_id", operation=operation
                    ),
                    identity_status=_required_enum(
                        row, "identity_status", _IDENTITY_STATUSES,
                        operation=operation,
                    ),
                )
            )
        return summaries

    async def find_active_whatsapp_identities(
        self,
        *,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        external_user_ids: Sequence[str],
    ) -> list[WhatsAppIdentityMatch]:
        """Active WhatsApp identities of one Chatwoot inbox among some ids.

        Read only. The portable inbound path uses it to find the identity a
        person already has under the other form of the same phone (``52…``
        saved by the form, ``521…`` reported by WhatsApp). Only an identity
        bound to this inbox counts, the same condition the durable opt-out and
        the inbound admission apply (``metadata ->> 'inbox_id'``).
        """
        operation = "find_active_whatsapp_identities"
        values = tuple(dict.fromkeys(external_user_ids))
        if (
            not isinstance(chatwoot_account_id, int)
            or isinstance(chatwoot_account_id, bool)
            or chatwoot_account_id <= 0
            or not isinstance(chatwoot_inbox_id, int)
            or isinstance(chatwoot_inbox_id, bool)
            or chatwoot_inbox_id <= 0
            or not values
            or any(
                not isinstance(value, str)
                or _PHONE_DIGITS_RE.fullmatch(value) is None
                for value in values
            )
        ):
            raise SupabaseError(f"{operation}_invalid_input")
        response = await self._request(
            "GET",
            "/rest/v1/channel_identities",
            params={
                "select": "id,contact_id,external_user_id,metadata",
                "channel": "eq.whatsapp",
                "account_id": f"eq.chatwoot:{chatwoot_account_id}",
                "external_user_id": f"in.({','.join(values)})",
                "identity_status": "eq.active",
                "order": "created_at.asc",
            },
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        matches: list[WhatsAppIdentityMatch] = []
        for row in rows:
            external_user_id = _required_string(
                row, "external_user_id", operation=operation
            )
            if external_user_id not in values:
                raise _invalid_row_error(operation)
            metadata = row.get("metadata")
            if metadata is not None and not isinstance(metadata, dict):
                raise _invalid_row_error(operation)
            inbox = (metadata or {}).get("inbox_id")
            if isinstance(inbox, bool) or not isinstance(inbox, (int, str)):
                continue
            if str(inbox) != str(chatwoot_inbox_id):
                continue
            matches.append(
                WhatsAppIdentityMatch(
                    channel_identity_id=_required_string(
                        row, "id", operation=operation
                    ),
                    contact_id=_required_string(
                        row, "contact_id", operation=operation
                    ),
                    external_user_id=external_user_id,
                )
            )
        return matches

    async def find_contact_active_whatsapp_identities(
        self,
        *,
        contact_id: str,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
    ) -> list[WhatsAppIdentityMatch]:
        """Active WhatsApp identities of one contact in one Chatwoot inbox.

        Read only (E-441). Hotmart can report a cart without any phone; when
        the contact already exists (the landing form saved it, with its
        WhatsApp identity), the plan uses that identity. Same inbox condition
        as ``find_active_whatsapp_identities`` (``metadata ->> 'inbox_id'``).
        """
        operation = "find_contact_active_whatsapp_identities"
        if (
            not isinstance(contact_id, str)
            or not contact_id.strip()
            or not isinstance(chatwoot_account_id, int)
            or isinstance(chatwoot_account_id, bool)
            or chatwoot_account_id <= 0
            or not isinstance(chatwoot_inbox_id, int)
            or isinstance(chatwoot_inbox_id, bool)
            or chatwoot_inbox_id <= 0
        ):
            raise SupabaseError(f"{operation}_invalid_input")
        response = await self._request(
            "GET",
            "/rest/v1/channel_identities",
            params={
                "select": "id,contact_id,external_user_id,metadata",
                "contact_id": f"eq.{contact_id}",
                "channel": "eq.whatsapp",
                "account_id": f"eq.chatwoot:{chatwoot_account_id}",
                "identity_status": "eq.active",
                "order": "created_at.asc",
            },
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        matches: list[WhatsAppIdentityMatch] = []
        for row in rows:
            if _required_string(row, "contact_id", operation=operation) != contact_id:
                raise _invalid_row_error(operation)
            external_user_id = _required_string(
                row, "external_user_id", operation=operation
            )
            if _PHONE_DIGITS_RE.fullmatch(external_user_id) is None:
                continue
            metadata = row.get("metadata")
            if metadata is not None and not isinstance(metadata, dict):
                raise _invalid_row_error(operation)
            inbox = (metadata or {}).get("inbox_id")
            if isinstance(inbox, bool) or not isinstance(inbox, (int, str)):
                continue
            if str(inbox) != str(chatwoot_inbox_id):
                continue
            matches.append(
                WhatsAppIdentityMatch(
                    channel_identity_id=_required_string(
                        row, "id", operation=operation
                    ),
                    contact_id=contact_id,
                    external_user_id=external_user_id,
                )
            )
        return matches

    # ── Recovery case creation ────────────────────────────────────

    async def create_recovery_case(
        self,
        *,
        contact_id: str,
        abandonment_event_id: str,
        external_product_id: str | None,
        product_name: str | None,
        offer_code: str | None,
        grace_expires_at: str,
    ) -> str:
        """Create a recovery case and return its id."""
        body = json.dumps(
            {
                "contact_id": contact_id,
                "abandonment_event_id": abandonment_event_id,
                "source": "hotmart",
                "external_product_id": external_product_id,
                "product_name": product_name,
                "offer_code": offer_code,
                "status": "grace_period",
                "lead_stage": "new",
                "grace_expires_at": grace_expires_at,
            },
            ensure_ascii=False,
        )
        response = await self._request(
            "POST",
            "/rest/v1/recovery_cases",
            content=body,
            prefer="return=representation",
        )
        if response.status_code != 201:
            raise SupabaseError(
                f"create_recovery_case_failed: HTTP {response.status_code}"
            )
        rows = response.json()
        if not isinstance(rows, list) or not rows:
            raise SupabaseError("create_recovery_case_no_id_returned")
        return rows[0]["id"]

    # ── Identity resolution attempt logging ────────────────────────

    async def log_resolution_attempt(
        self,
        *,
        recovery_case_id: str,
        channel: str,
        strategy: str,
        status: str,
        confidence: float | None = None,
    ) -> None:
        """Log an identity resolution attempt."""
        body_dict: dict[str, Any] = {
            "recovery_case_id": recovery_case_id,
            "channel": channel,
            "strategy": strategy,
            "status": status,
        }
        if confidence is not None:
            body_dict["confidence"] = confidence
        body = json.dumps(body_dict, ensure_ascii=False)
        response = await self._request(
            "POST",
            "/rest/v1/identity_resolution_attempts",
            content=body,
            prefer="return=minimal",
        )
        if response.status_code != 201:
            raise SupabaseError(
                f"log_resolution_attempt_failed: HTTP {response.status_code}"
            )

    # ── Recovery coupons (migracion 20261018000100) ────────────────

    async def claim_due_recovery_coupons(
        self,
        *,
        now: str,
        worker_id: str,
        lease_seconds: int,
        code_prefix: str,
        lead_seconds: int,
        validity_seconds: int,
        discount: float,
        limit: int,
    ) -> list[RecoveryCouponClaim]:
        """Sembrar el ordinal 1 que toca y reclamar con lease lo que hay que hacer."""
        operation = "recovery_coupon_claim"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/claim_due_recovery_coupons_v1",
            content=json.dumps(
                {
                    "p_now": now,
                    "p_worker": worker_id,
                    "p_lease_seconds": lease_seconds,
                    "p_code_prefix": code_prefix,
                    "p_lead": f"{int(lead_seconds)} seconds",
                    "p_validity": f"{int(validity_seconds)} seconds",
                    "p_discount": discount,
                    "p_limit": limit,
                }
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) > limit:
            raise SupabaseError(f"{operation}_invalid_shape")
        claims: list[RecoveryCouponClaim] = []
        for row in rows:
            code = _required_string(row, "code", operation=operation)
            if _RECOVERY_COUPON_CODE_RE.fullmatch(code) is None:
                raise _invalid_row_error(operation)
            product_id = _required_string(
                row, "external_product_id", operation=operation
            )
            if not product_id.strip():
                raise _invalid_row_error(operation)
            claims.append(
                RecoveryCouponClaim(
                    coupon_id=_required_uuid(row, "coupon_id", operation=operation),
                    recovery_case_id=_required_uuid(
                        row, "recovery_case_id", operation=operation
                    ),
                    code=code,
                    status=_required_enum(
                        row,
                        "status",
                        set(RECOVERY_COUPON_CLAIMABLE_STATUSES),
                        operation=operation,
                    ),
                    external_product_id=product_id.strip(),
                    expires_at=_required_aware_timestamp(
                        row, "expires_at", operation=operation
                    ),
                    attempt_count=_required_positive_int(
                        row, "attempt_count", operation=operation
                    ),
                )
            )
        return claims

    async def settle_recovery_coupon(
        self,
        *,
        coupon_id: str,
        worker_id: str,
        status: str,
        now: str,
        hotmart_coupon_id: int | None = None,
        hotmart_start_ms: int | None = None,
        hotmart_end_ms: int | None = None,
        failure_code: str | None = None,
        next_attempt_at: str | None = None,
    ) -> RecoveryCouponSettlement:
        """El resultado de un intento, con el lease vigente (idempotente)."""
        operation = "recovery_coupon_settle"
        if status not in RECOVERY_COUPON_SETTLE_STATUSES:
            raise ValueError("recovery_coupon_settle_status_invalid")
        response = await self._request(
            "POST",
            "/rest/v1/rpc/settle_recovery_coupon_v1",
            content=json.dumps(
                {
                    "p_coupon_id": coupon_id,
                    "p_worker": worker_id,
                    "p_status": status,
                    "p_hotmart_coupon_id": hotmart_coupon_id,
                    "p_hotmart_start_ms": hotmart_start_ms,
                    "p_hotmart_end_ms": hotmart_end_ms,
                    "p_failure_code": failure_code,
                    "p_next_attempt_at": next_attempt_at,
                    "p_now": now,
                }
            ),
        )
        if response.status_code != 200:
            rejection = _recovery_coupon_rejection(response)
            if rejection is not None:
                raise SupabasePermanentError(
                    f"{operation}_failed: HTTP {response.status_code}",
                    reason=rejection,
                )
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        settled_id = _required_uuid(row, "coupon_id", operation=operation)
        if settled_id != str(uuid.UUID(coupon_id)):
            raise _invalid_row_error(operation)
        settled_status = _required_enum(
            row, "status", set(RECOVERY_COUPON_STATUSES), operation=operation
        )
        if settled_status != status:
            raise _invalid_row_error(operation)
        return RecoveryCouponSettlement(
            coupon_id=settled_id,
            status=settled_status,
            applied=_required_bool(row, "applied", operation=operation),
        )

    async def get_recovery_coupon_for_case(
        self,
        *,
        recovery_case_id: str,
        ordinal: int = 1,
    ) -> RecoveryCouponForCase | None:
        """La lectura del emisor de A1: el cupon de un caso, o None."""
        operation = "recovery_coupon_for_case"
        if ordinal not in (1, 2):
            raise ValueError("recovery_coupon_ordinal_invalid")
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_recovery_coupon_for_case_v1",
            content=json.dumps(
                {"p_recovery_case_id": recovery_case_id, "p_ordinal": ordinal}
            ),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) > 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        if not rows:
            return None
        row = rows[0]
        code = _required_string(row, "code", operation=operation)
        if _RECOVERY_COUPON_CODE_RE.fullmatch(code) is None:
            raise _invalid_row_error(operation)
        verified_at = (
            None
            if row.get("verified_at") is None
            else _required_aware_timestamp(row, "verified_at", operation=operation)
        )
        return RecoveryCouponForCase(
            coupon_id=_required_uuid(row, "coupon_id", operation=operation),
            code=code,
            status=_required_enum(
                row, "status", set(RECOVERY_COUPON_STATUSES), operation=operation
            ),
            expires_at=_required_aware_timestamp(
                row, "expires_at", operation=operation
            ),
            verified_at=verified_at,
        )

    async def get_flow_engine_native_step_coupon(
        self, *, action_id: str
    ) -> FlowEngineNativeStepCoupon | None:
        """El cupon propio de un paso nativo (E-483, C2), o None si el paso no lo lleva."""
        operation = "flow_engine_native_step_coupon"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/get_flow_engine_native_step_coupon_v1",
            content=json.dumps({"p_action_id": action_id}),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) > 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        if not rows:
            return None
        row = rows[0]
        ordinal = row.get("ordinal")
        if not isinstance(ordinal, int) or isinstance(ordinal, bool) or ordinal not in (1, 2):
            raise _invalid_row_error(operation)
        if row.get("coupon_id") is None:
            if any(row.get(key) is not None for key in ("code", "status", "expires_at", "verified_at")):
                raise _invalid_row_error(operation)
            return FlowEngineNativeStepCoupon(ordinal=ordinal, coupon=None)
        code = _required_string(row, "code", operation=operation)
        if _RECOVERY_COUPON_CODE_RE.fullmatch(code) is None:
            raise _invalid_row_error(operation)
        verified_at = (
            None
            if row.get("verified_at") is None
            else _required_aware_timestamp(row, "verified_at", operation=operation)
        )
        return FlowEngineNativeStepCoupon(
            ordinal=ordinal,
            coupon=RecoveryCouponForCase(
                coupon_id=_required_uuid(row, "coupon_id", operation=operation),
                code=code,
                status=_required_enum(
                    row, "status", set(RECOVERY_COUPON_STATUSES), operation=operation
                ),
                expires_at=_required_aware_timestamp(row, "expires_at", operation=operation),
                verified_at=verified_at,
            ),
        )

    async def reserve_recovery_checkout_issuance(
        self,
        *,
        action_id: str,
        worker_id: str,
        lease_generation: int,
        attempt_id: str,
        issuance_ulid: str,
        now: str,
    ) -> RecoveryCheckoutReservation:
        """Reserve the A1 link of the cart case under the dispatcher lease."""
        operation = "recovery_checkout_issuance_reserve"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/reserve_recovery_checkout_issuance_v1",
            content=json.dumps({
                "p_action_id": action_id,
                "p_worker_id": worker_id,
                "p_lease_generation": lease_generation,
                "p_attempt_id": attempt_id,
                "p_issuance_ulid": issuance_ulid,
                "p_now": now,
            }),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        outcome = _required_enum(
            row, "outcome", set(RECOVERY_CHECKOUT_RESERVE_OUTCOMES), operation=operation
        )
        if outcome != "reserved":
            return RecoveryCheckoutReservation(outcome, None, None, None)
        return RecoveryCheckoutReservation(
            outcome=outcome,
            issuance_id=_required_uuid(row, "issuance_id", operation=operation),
            checkout_url_final=_required_string(
                row, "checkout_url_final", operation=operation
            ),
            sck_value=_required_string(row, "sck_value", operation=operation),
        )

    async def authorize_recovery_checkout_issuance(
        self,
        *,
        issuance_id: str,
        action_id: str,
        worker_id: str,
        lease_generation: int,
        now: str,
    ) -> RecoveryCheckoutAuthorization:
        """Move the A1 link to ``request_started`` right before the send."""
        operation = "recovery_checkout_issuance_authorize"
        response = await self._request(
            "POST",
            "/rest/v1/rpc/authorize_recovery_checkout_issuance_v1",
            content=json.dumps({
                "p_issuance_id": issuance_id,
                "p_action_id": action_id,
                "p_worker_id": worker_id,
                "p_lease_generation": lease_generation,
                "p_now": now,
            }),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        rows = _response_rows(response, operation=operation)
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        outcome = _required_enum(
            row, "outcome", set(RECOVERY_CHECKOUT_AUTHORIZE_OUTCOMES), operation=operation
        )
        if outcome != "request_started":
            return RecoveryCheckoutAuthorization(outcome, None, None)
        returned = _required_uuid(row, "issuance_id", operation=operation)
        if returned != issuance_id:
            raise SupabaseCommittedResponseError(operation)
        return RecoveryCheckoutAuthorization(
            outcome, returned, _required_string(row, "status", operation=operation)
        )

    # ── Rechazos de Meta (meta-delivery-rejections-v1, E-284) ─────────

    async def _meta_delivery_rpc(
        self, function: str, payload: dict[str, object], *, operation: str
    ) -> list[dict[str, Any]]:
        response = await self._request(
            "POST",
            f"/rest/v1/rpc/{function}",
            content=json.dumps(payload, ensure_ascii=False),
        )
        if response.status_code != 200:
            raise SupabaseError(f"{operation}_failed: HTTP {response.status_code}")
        return _response_rows(response, operation=operation)

    async def record_meta_delivery_rejection(
        self,
        *,
        chatwoot_account_id: int,
        chatwoot_inbox_id: int,
        external_conversation_id: int,
        chatwoot_message_id: int,
        touch_kind: str,
        meta_error_code: str | None,
        template_name: str | None,
        message_created_at: str,
        retry_of_message_id: int | None,
        close_unreachable: bool,
        now: str,
    ) -> MetaDeliveryRejectionRecord:
        """Registrar un mensaje nuestro que Meta rechazo (idempotente)."""
        operation = "meta_delivery_rejection_record"
        if touch_kind not in META_DELIVERY_TOUCH_KINDS or type(close_unreachable) is not bool:
            raise ValueError("invalid meta delivery rejection")
        rows = await self._meta_delivery_rpc(
            "record_meta_delivery_rejection_v1",
            {
                "p_chatwoot_account_id": chatwoot_account_id,
                "p_chatwoot_inbox_id": chatwoot_inbox_id,
                "p_external_conversation_id": external_conversation_id,
                "p_chatwoot_message_id": chatwoot_message_id,
                "p_touch_kind": touch_kind,
                "p_meta_error_code": meta_error_code,
                "p_template_name": template_name,
                "p_message_created_at": message_created_at,
                "p_retry_of_message_id": retry_of_message_id,
                "p_close_unreachable": close_unreachable,
                "p_now": now,
            },
            operation=operation,
        )
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        return MetaDeliveryRejectionRecord(
            outcome=_required_enum(
                row, "outcome", set(META_DELIVERY_RECORD_OUTCOMES), operation=operation
            ),
            rejection_id=_required_uuid(row, "rejection_id", operation=operation),
            retry_status=_required_enum(
                row, "retry_status", set(META_DELIVERY_RETRY_STATUSES), operation=operation
            ),
            unreachable_outcome=_optional_enum(
                row,
                "unreachable_outcome",
                set(META_DELIVERY_UNREACHABLE_OUTCOMES),
                operation=operation,
            ),
            needs_team_notice=_required_bool(row, "needs_team_notice", operation=operation),
        )

    async def list_due_meta_first_touch_retries(
        self,
        *,
        chatwoot_inbox_id: int,
        max_age_seconds: int,
        limit: int,
        now: str,
    ) -> list[DueMetaFirstTouchRetry]:
        """Los primeros contactos con 131049 que ya pueden reintentarse."""
        operation = "meta_first_touch_retry_list"
        rows = await self._meta_delivery_rpc(
            "list_due_meta_first_touch_retries_v1",
            {
                "p_chatwoot_inbox_id": chatwoot_inbox_id,
                "p_max_age_seconds": max_age_seconds,
                "p_limit": limit,
                "p_now": now,
            },
            operation=operation,
        )
        return [
            DueMetaFirstTouchRetry(
                rejection_id=_required_uuid(row, "rejection_id", operation=operation),
                external_conversation_id=_required_positive_int(
                    row, "external_conversation_id", operation=operation
                ),
                chatwoot_message_id=_required_positive_int(
                    row, "chatwoot_message_id", operation=operation
                ),
            )
            for row in rows
        ]

    async def claim_meta_first_touch_retry(
        self,
        *,
        chatwoot_inbox_id: int,
        chatwoot_message_id: int,
        external_user_id: str,
        contact_email: str | None,
        max_age_seconds: int,
        now: str,
    ) -> MetaFirstTouchRetryClaim:
        """Reservar el unico reintento con las barreras de la base."""
        operation = "meta_first_touch_retry_claim"
        rows = await self._meta_delivery_rpc(
            "claim_meta_first_touch_retry_v1",
            {
                "p_chatwoot_inbox_id": chatwoot_inbox_id,
                "p_chatwoot_message_id": chatwoot_message_id,
                "p_external_user_id": external_user_id,
                "p_contact_email": contact_email,
                "p_max_age_seconds": max_age_seconds,
                "p_now": now,
            },
            operation=operation,
        )
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        outcome = _required_enum(
            row, "outcome", set(META_FIRST_TOUCH_RETRY_CLAIM_OUTCOMES), operation=operation
        )
        rejection_id = (
            None
            if row.get("rejection_id") is None
            else _required_uuid(row, "rejection_id", operation=operation)
        )
        if outcome == "claimed" and rejection_id is None:
            raise _invalid_row_error(operation)
        return MetaFirstTouchRetryClaim(outcome=outcome, rejection_id=rejection_id)

    async def settle_meta_first_touch_retry(
        self,
        *,
        rejection_id: str,
        status: str,
        retry_message_id: int | None,
        failure_reason: str | None,
        now: str,
    ) -> str:
        """Cerrar la reserva del reintento. Devuelve settled o not_found."""
        operation = "meta_first_touch_retry_settle"
        rows = await self._meta_delivery_rpc(
            "settle_meta_first_touch_retry_v1",
            {
                "p_rejection_id": rejection_id,
                "p_status": status,
                "p_retry_message_id": retry_message_id,
                "p_failure_reason": failure_reason,
                "p_now": now,
            },
            operation=operation,
        )
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        return _required_enum(rows[0], "outcome", {"settled", "not_found"}, operation=operation)

    async def mark_meta_delivery_rejection_notified(
        self, *, rejection_id: str, now: str
    ) -> str:
        """Marcar el aviso al equipo de un 131026. marked, replayed o not_found."""
        operation = "meta_delivery_rejection_notified"
        rows = await self._meta_delivery_rpc(
            "mark_meta_delivery_rejection_notified_v1",
            {"p_rejection_id": rejection_id, "p_now": now},
            operation=operation,
        )
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        return _required_enum(
            rows[0], "outcome", {"marked", "replayed", "not_found"}, operation=operation
        )

    async def block_meta_first_touch_retry(
        self, *, rejection_id: str, reason: str, now: str
    ) -> str:
        """Frenar el reintento por lo que vio el bridge (``bridge_<motivo>``)."""
        operation = "meta_first_touch_retry_block"
        rows = await self._meta_delivery_rpc(
            "block_meta_first_touch_retry_v1",
            {"p_rejection_id": rejection_id, "p_reason": reason, "p_now": now},
            operation=operation,
        )
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        return _required_enum(rows[0], "outcome", {"blocked", "not_found"}, operation=operation)

    # ── El rechazo de la cuenta (meta-account-hold-retry-v1, E-348) ───

    async def mark_meta_account_hold_enabled(
        self, *, chatwoot_inbox_id: int, enabled_since: str, now: str, max_gap_seconds: int
    ) -> str:
        """La marca de prendido y el latido: marked, remarked o beat."""
        operation = "meta_account_hold_mark"
        rows = await self._meta_delivery_rpc(
            "mark_meta_account_hold_enabled_v1",
            {
                "p_chatwoot_inbox_id": chatwoot_inbox_id,
                "p_enabled_since": enabled_since,
                "p_now": now,
                "p_max_gap_seconds": max_gap_seconds,
            },
            operation=operation,
        )
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        return _required_enum(
            rows[0], "outcome", {"marked", "remarked", "beat"}, operation=operation
        )

    async def hold_meta_account_rejection(
        self, *, rejection_id: str, max_age_seconds: int, now: str
    ) -> str:
        """Poner en espera un rechazo de la cuenta recien registrado."""
        operation = "meta_account_hold"
        rows = await self._meta_delivery_rpc(
            "hold_meta_account_rejection_v1",
            {"p_rejection_id": rejection_id, "p_max_age_seconds": max_age_seconds, "p_now": now},
            operation=operation,
        )
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        return _required_enum(
            rows[0], "outcome", set(META_ACCOUNT_HOLD_OUTCOMES), operation=operation
        )

    async def release_meta_account_holds(
        self,
        *,
        chatwoot_inbox_id: int,
        codes: list[str],
        account_ok_at: str | None,
        now: str,
    ) -> MetaAccountHoldRelease:
        """Vencer lo que paso el techo y liberar si la cuenta volvio a entregar."""
        operation = "meta_account_hold_release"
        rows = await self._meta_delivery_rpc(
            "release_meta_account_holds_v1",
            {
                "p_chatwoot_inbox_id": chatwoot_inbox_id,
                "p_codes": codes,
                "p_account_ok_at": account_ok_at,
                "p_now": now,
            },
            operation=operation,
        )
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        return MetaAccountHoldRelease(
            released=_required_nonnegative_int(row, "released", operation=operation),
            expired=_required_nonnegative_int(row, "expired", operation=operation),
            waiting=_required_nonnegative_int(row, "waiting", operation=operation),
            held_back=_required_nonnegative_int(row, "held_back", operation=operation),
        )

    async def list_due_meta_account_hold_retries(
        self, *, chatwoot_inbox_id: int, limit: int, now: str
    ) -> list[DueMetaAccountHoldRetry]:
        """Los rechazos de la cuenta que la senal libero y no vencieron."""
        operation = "meta_account_hold_list"
        rows = await self._meta_delivery_rpc(
            "list_due_meta_account_hold_retries_v1",
            {"p_chatwoot_inbox_id": chatwoot_inbox_id, "p_limit": limit, "p_now": now},
            operation=operation,
        )
        return [
            DueMetaAccountHoldRetry(
                rejection_id=_required_uuid(row, "rejection_id", operation=operation),
                external_conversation_id=_required_positive_int(
                    row, "external_conversation_id", operation=operation
                ),
                chatwoot_message_id=_required_positive_int(
                    row, "chatwoot_message_id", operation=operation
                ),
                attempts=_required_nonnegative_int(row, "attempts", operation=operation),
            )
            for row in rows
        ]

    async def claim_meta_account_hold_retry(
        self,
        *,
        chatwoot_inbox_id: int,
        chatwoot_message_id: int,
        external_user_id: str,
        contact_email: str | None,
        codes: list[str],
        now: str,
    ) -> MetaAccountHoldClaim:
        """Reservar el reintento con las barreras de la base."""
        operation = "meta_account_hold_claim"
        rows = await self._meta_delivery_rpc(
            "claim_meta_account_hold_retry_v1",
            {
                "p_chatwoot_inbox_id": chatwoot_inbox_id,
                "p_chatwoot_message_id": chatwoot_message_id,
                "p_external_user_id": external_user_id,
                "p_contact_email": contact_email,
                "p_codes": codes,
                "p_now": now,
            },
            operation=operation,
        )
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        row = rows[0]
        outcome = _required_enum(
            row, "outcome", set(META_ACCOUNT_HOLD_CLAIM_OUTCOMES), operation=operation
        )
        rejection_id = (
            None
            if row.get("rejection_id") is None
            else _required_uuid(row, "rejection_id", operation=operation)
        )
        attempts = (
            0
            if row.get("attempts") is None
            else _required_nonnegative_int(row, "attempts", operation=operation)
        )
        if outcome == "claimed" and (rejection_id is None or attempts < 1):
            raise _invalid_row_error(operation)
        return MetaAccountHoldClaim(outcome=outcome, rejection_id=rejection_id, attempts=attempts)

    async def settle_meta_account_hold_retry(
        self,
        *,
        rejection_id: str,
        status: str,
        retry_message_id: int | None,
        failure_reason: str | None,
        now: str,
    ) -> str:
        """Cerrar la reserva del reintento. Devuelve settled o not_found."""
        operation = "meta_account_hold_settle"
        rows = await self._meta_delivery_rpc(
            "settle_meta_account_hold_retry_v1",
            {
                "p_rejection_id": rejection_id,
                "p_status": status,
                "p_retry_message_id": retry_message_id,
                "p_failure_reason": failure_reason,
                "p_now": now,
            },
            operation=operation,
        )
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        return _required_enum(rows[0], "outcome", {"settled", "not_found"}, operation=operation)

    async def block_meta_account_hold_retry(
        self, *, rejection_id: str, reason: str, now: str
    ) -> str:
        """Frenar el reintento por lo que vio el bridge (``bridge_<motivo>``)."""
        operation = "meta_account_hold_block"
        rows = await self._meta_delivery_rpc(
            "block_meta_account_hold_retry_v1",
            {"p_rejection_id": rejection_id, "p_reason": reason, "p_now": now},
            operation=operation,
        )
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        return _required_enum(rows[0], "outcome", {"blocked", "not_found"}, operation=operation)

    async def requeue_meta_account_hold(
        self,
        *,
        chatwoot_inbox_id: int,
        original_message_id: int,
        retry_message_id: int,
        now: str,
    ) -> str:
        """El reintento volvio rechazado por la cuenta: la fila vuelve a esperar."""
        operation = "meta_account_hold_requeue"
        rows = await self._meta_delivery_rpc(
            "requeue_meta_account_hold_v1",
            {
                "p_chatwoot_inbox_id": chatwoot_inbox_id,
                "p_original_message_id": original_message_id,
                "p_retry_message_id": retry_message_id,
                "p_now": now,
            },
            operation=operation,
        )
        if len(rows) != 1:
            raise SupabaseError(f"{operation}_invalid_shape")
        return _required_enum(
            rows[0], "outcome", set(META_ACCOUNT_HOLD_REQUEUE_OUTCOMES), operation=operation
        )
