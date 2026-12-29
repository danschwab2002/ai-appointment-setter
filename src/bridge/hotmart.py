"""Hotmart webhook validation and event classification.

Hotmart does not use HMAC signatures.  Instead, every account has a single
secret token (``hottok``) that Hotmart sends in the ``X-HOTMART-HOTTOK``
header on every request.  Validation is a constant-time string comparison,
fail-closed.
"""

from __future__ import annotations

import hmac
import re
import time
from dataclasses import dataclass
from typing import Any, Literal

from .commercial_ally import CommercialAllyConfig, JOHANNA_COMMERCIAL_ALLY

# ── Event constants (v2.0.0) ─────────────────────────────────────────

EVENT_CART_ABANDONMENT = "PURCHASE_OUT_OF_SHOPPING_CART"
EVENT_PURCHASE_APPROVED = "PURCHASE_APPROVED"
EVENT_PURCHASE_CANCELED = "PURCHASE_CANCELED"
EVENT_VERSION = "2.0.0"
JOHANNA_HOTMART_PRODUCT_ID = JOHANNA_COMMERCIAL_ALLY.hotmart_product_id
JOHANNA_HOTMART_OFFER_CODE = JOHANNA_COMMERCIAL_ALLY.offer_code
SUPPORTED_EVENT_TYPES = frozenset({
    EVENT_CART_ABANDONMENT,
    EVENT_PURCHASE_APPROVED,
    EVENT_PURCHASE_CANCELED,
})
# La ficha de pago (OXXO y parecidos): se genero, o vencio sin pagarse. Desde la
# 1.6.0 el runtime con manifiesto los guarda tal cual llegan, para el
# seguimiento de la ficha sin pagar; no disparan nada.
EVENT_PURCHASE_BILLET_PRINTED = "PURCHASE_BILLET_PRINTED"
EVENT_PURCHASE_EXPIRED = "PURCHASE_EXPIRED"
PAYMENT_SLIP_EVENT_TYPES = frozenset({
    EVENT_PURCHASE_BILLET_PRINTED,
    EVENT_PURCHASE_EXPIRED,
})


# ── Parsed buyer data ────────────────────────────────────────────────


@dataclass(frozen=True)
class HotmartBuyerData:
    """Normalised data extracted from a Hotmart cart-abandonment payload."""

    event_id: str
    event_type: str
    creation_date_ms: int
    buyer_name: str | None
    buyer_email: str | None
    buyer_phone: str | None
    product_id: int | None
    product_name: str | None
    offer_code: str | None
    checkout_country_iso: str | None
    checkout_country_name: str | None
    affiliate: bool | None


@dataclass(frozen=True)
class HotmartPurchaseData:
    """Identifiers required to correlate one approved Hotmart purchase."""

    event_id: str
    creation_date_ms: int
    approved_date_ms: int
    transaction: str
    buyer_email: str | None
    buyer_phone: str | None
    product_id: int
    product_ucode: str | None
    offer_code: str | None
    origin_sck: str | None
    # El nombre del comprador (data.buyer.name), para la variable nombre de un
    # flujo nativo disparado por la compra (flow-engine-v2, seccion 5). No
    # entra en la correlacion.
    buyer_name: str | None = None


@dataclass(frozen=True)
class HotmartPaymentFailureData:
    """Canonical fields for an explicit provider-declined purchase."""

    event_id: str
    creation_date_ms: int
    transaction: str
    status: str
    refusal_reason: str | None
    buyer_email: str | None
    buyer_phone: str | None
    product_id: int
    product_ucode: str | None
    offer_code: str


@dataclass(frozen=True)
class HotmartPaymentSlipData:
    """Los campos canonicos de una ficha de pago generada (OXXO y parecidos).

    Los hechos propios de la ficha (medio, pais, link, referencia, fecha) los
    lee ``bridge.payment_slip.payment_slip_facts``; aca va solo lo que la
    correlaciona, como en el pago fallido.
    """

    event_id: str
    creation_date_ms: int
    transaction: str
    status: str
    payment_type: str | None
    buyer_email: str | None
    buyer_phone: str | None
    product_id: int
    product_ucode: str | None
    offer_code: str


# ── Normalisation helpers ────────────────────────────────────────────

# Hotmart normally sends DDI and digits without "+". Accept conventional
# display separators, but reject letters, JID suffixes, and other content
# before normalization.
_NON_DIGIT = re.compile(r"\D")
_PHONE_INPUT = re.compile(r"\+?[0-9 ()-]+")
_INTERNATIONAL_PHONE_DIGITS = re.compile(r"[1-9][0-9]{7,14}")
_TRANSACTION_REFERENCE = re.compile(r"HP[A-Z0-9]{6,62}")
_PAYMENT_FAILURE_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
_MAX_DATETIME_TIMESTAMP_MS = 253_402_300_799_999


def normalize_email(raw: str | None) -> str | None:
    """Lower-case and trim an email, returning ``None`` if empty."""
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().lower()
    return cleaned or None


def _normalize_payment_failure_email(raw: object) -> str | None:
    """Match the payment-failure RPC's space trim and email predicate."""
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip(" ").lower()
    if _PAYMENT_FAILURE_EMAIL.fullmatch(cleaned) is None:
        return None
    return cleaned


def normalize_phone(raw: str | None) -> str | None:
    """Validate phone syntax and return bare digits, or ``None``."""
    if not isinstance(raw, str) or _PHONE_INPUT.fullmatch(raw) is None:
        return None
    digits = _NON_DIGIT.sub("", raw)
    return digits if _INTERNATIONAL_PHONE_DIGITS.fullmatch(digits) else None


# DAN-287: Hotmart a veces repite el codigo de pais (1 + 1XXXXXXXXXX). Cada
# patron exige un largo que ese pais no tiene, asi que un numero valido no
# entra: el largo sobra aunque los digitos se parezcan.
_REPEATED_COUNTRY_CODE = tuple(
    re.compile(pattern)
    for pattern in (
        r"(1)1([2-9][0-9]{9})",
        r"(52)52(1?[0-9]{10})",
        r"(54)54(9?[0-9]{10})",
        r"(57|58)\1([0-9]{10})",
        r"(34|51|56)\1([0-9]{9})",
        r"(593|595)\1([0-9]{9})",
        r"(502|503|504|505|506|507|591|598)\1([0-9]{8})",
    )
)
_BUYER_PHONE_KEYS = ("phone", "checkout_phone")


def _without_repeated_country_code(raw: object) -> str | None:
    """Los digitos sin el codigo repetido, o ``None`` si no hay nada que sacar."""
    digits = normalize_phone(raw) if isinstance(raw, str) else None
    if digits is None:
        return None
    for pattern in _REPEATED_COUNTRY_CODE:
        match = pattern.fullmatch(digits)
        if match is not None:
            return match[1] + match[2]
    return None


def fix_repeated_country_code(payload: Any) -> Any:
    """Corrige el telefono del comprador antes de guardar y procesar el evento.

    Se hace en la entrada porque la base vuelve a leer el telefono del payload
    guardado en muchos lugares. El valor que mando Hotmart queda en
    ``<campo>_original``. Sin nada que corregir devuelve el mismo objeto.
    """
    data = payload.get("data") if isinstance(payload, dict) else None
    buyer = data.get("buyer") if isinstance(data, dict) else None
    if not isinstance(buyer, dict):
        return payload
    fixed: dict[str, str] = {}
    for key in _BUYER_PHONE_KEYS:
        value = _without_repeated_country_code(buyer.get(key))
        if value is not None:
            fixed[key] = value
            fixed[f"{key}_original"] = buyer[key]
    if not fixed:
        return payload
    return {**payload, "data": {**data, "buyer": {**buyer, **fixed}}}


def _str(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _opaque_sck(value: Any) -> str | None:
    if not isinstance(value, str) or value == "":
        return None
    return value


def _int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _bool(value: Any) -> bool | None:
    if not isinstance(value, bool):
        return None
    return value


def parse_hotmart_payload(
    payload: object,
    *,
    config: CommercialAllyConfig | None = None,
) -> HotmartBuyerData | None:
    """Extract normalised buyer data from a Hotmart v2.0.0 payload.

    Returns ``None`` if the payload is structurally invalid.
    """
    event = _json_object(payload)
    data = _json_object(event.get("data"))
    buyer = _json_object(data.get("buyer"))
    product = _json_object(data.get("product"))
    offer = _json_object(data.get("offer"))
    country = _json_object(data.get("checkout_country"))

    event_id = _str(event.get("id"))
    creation_date = _int(event.get("creation_date"))
    buyer_email = normalize_email(buyer.get("email"))
    buyer_phone = normalize_phone(buyer.get("phone"))
    if buyer_phone is None:
        buyer_phone = normalize_phone(buyer.get("checkout_phone"))
    product_id = _int(product.get("id"))
    product_name = _str(product.get("name"))
    offer_code = _str(offer.get("code"))
    if (
        event_id is None
        or event.get("event") != EVENT_CART_ABANDONMENT
        or event.get("version") != EVENT_VERSION
        or creation_date is None
        or not 0 < creation_date <= _MAX_DATETIME_TIMESTAMP_MS
        or (buyer_email is None and buyer_phone is None)
        or product_id is None
        or product_id < 1
        or product_name is None
        or offer_code is None
        or (
            config is not None
            and (
                product_id != config.hotmart_product_id
                or offer_code not in config.accepted_offer_codes
            )
        )
    ):
        return None

    return HotmartBuyerData(
        event_id=event_id,
        event_type=EVENT_CART_ABANDONMENT,
        creation_date_ms=creation_date,
        buyer_name=_str(buyer.get("name")),
        buyer_email=buyer_email,
        buyer_phone=buyer_phone,
        product_id=product_id,
        product_name=product_name,
        offer_code=offer_code,
        checkout_country_iso=_str(country.get("iso")),
        checkout_country_name=_str(country.get("name")),
        affiliate=_bool(data.get("affiliate")),
    )


def parse_hotmart_purchase_payload(
    payload: object,
    *,
    config: CommercialAllyConfig | None = None,
) -> HotmartPurchaseData | None:
    """Extract the fail-closed correlation fields from PURCHASE_APPROVED v2."""
    event = _json_object(payload)
    data = _json_object(event.get("data"))
    buyer = _json_object(data.get("buyer"))
    product = _json_object(data.get("product"))
    purchase = _json_object(data.get("purchase"))
    offer = _json_object(purchase.get("offer"))
    origin = _json_object(purchase.get("origin"))

    event_id = _str(event.get("id"))
    creation_date = _int(event.get("creation_date"))
    approved_date = _int(purchase.get("approved_date"))
    transaction = _str(purchase.get("transaction"))
    product_id = _int(product.get("id"))
    buyer_email = normalize_email(buyer.get("email"))
    buyer_phone = normalize_phone(buyer.get("checkout_phone"))
    if (
        event_id is None
        or event.get("event") != EVENT_PURCHASE_APPROVED
        or event.get("version") != EVENT_VERSION
        or purchase.get("status") != "APPROVED"
        or creation_date is None
        or not 0 <= creation_date <= _MAX_DATETIME_TIMESTAMP_MS
        or approved_date is None
        or not 0 <= approved_date <= _MAX_DATETIME_TIMESTAMP_MS
        or transaction is None
        or _TRANSACTION_REFERENCE.fullmatch(transaction) is None
        or product_id is None
        or (buyer_email is None and buyer_phone is None)
        # Una compra frena la recuperacion con cualquier oferta del producto:
        # tambien la que entra por una oferta que el setter no ofrece.
        or (config is not None and product_id != config.hotmart_product_id)
    ):
        return None

    return HotmartPurchaseData(
        event_id=event_id,
        creation_date_ms=creation_date,
        approved_date_ms=approved_date,
        transaction=transaction,
        buyer_email=buyer_email,
        buyer_phone=buyer_phone,
        product_id=product_id,
        product_ucode=_str(product.get("ucode")),
        offer_code=_str(offer.get("code")),
        origin_sck=_opaque_sck(origin.get("sck")),
        buyer_name=_str(buyer.get("name")),
    )

def parse_hotmart_payment_failure_payload(
    payload: object,
    *,
    config: CommercialAllyConfig = JOHANNA_COMMERCIAL_ALLY,
) -> HotmartPaymentFailureData | None:
    """Parse a scoped Hotmart purchase canceled by the provider."""
    event = _json_object(payload)
    data = _json_object(event.get("data"))
    buyer = _json_object(data.get("buyer"))
    product = _json_object(data.get("product"))
    purchase = _json_object(data.get("purchase"))
    offer = _json_object(purchase.get("offer"))
    payment = _json_object(purchase.get("payment"))

    event_id = _str(event.get("id"))
    creation_date = _int(event.get("creation_date"))
    transaction = _str(purchase.get("transaction"))
    buyer_email = _normalize_payment_failure_email(buyer.get("email"))
    buyer_phone = normalize_phone(buyer.get("checkout_phone"))
    if buyer_phone is None:
        buyer_phone = normalize_phone(buyer.get("phone"))
    product_id = _int(product.get("id"))
    offer_code = _str(offer.get("code"))
    refusal_reason = _str(payment.get("refusal_reason"))
    if (
        event_id is None
        or event.get("event") != EVENT_PURCHASE_CANCELED
        or event.get("version") != EVENT_VERSION
        or creation_date is None
        or not 0 < creation_date <= _MAX_DATETIME_TIMESTAMP_MS
        or transaction is None
        or _TRANSACTION_REFERENCE.fullmatch(transaction) is None
        or purchase.get("status") != "CANCELED"
        or (buyer_email is None and buyer_phone is None)
        or product_id != config.hotmart_product_id
        or offer_code not in config.accepted_offer_codes
    ):
        return None

    assert product_id is not None and offer_code is not None
    return HotmartPaymentFailureData(
        event_id=event_id,
        creation_date_ms=creation_date,
        transaction=transaction,
        status="CANCELED",
        refusal_reason=refusal_reason,
        buyer_email=buyer_email,
        buyer_phone=buyer_phone,
        product_id=product_id,
        product_ucode=_str(product.get("ucode")),
        offer_code=offer_code,
    )


def parse_hotmart_payment_failure_buyer_payload(
    payload: object,
    *,
    config: CommercialAllyConfig,
) -> HotmartBuyerData | None:
    """Return the portable buyer projection for one scoped payment failure."""
    failure = parse_hotmart_payment_failure_payload(payload, config=config)
    if failure is None:
        return None
    event = _json_object(payload)
    data = _json_object(event.get("data"))
    buyer = _json_object(data.get("buyer"))
    product = _json_object(data.get("product"))
    country = _json_object(data.get("checkout_country"))
    product_name = _str(product.get("name"))
    if product_name != config.product_name:
        return None
    return HotmartBuyerData(
        event_id=failure.event_id,
        event_type=EVENT_PURCHASE_CANCELED,
        creation_date_ms=failure.creation_date_ms,
        buyer_name=_str(buyer.get("name")),
        buyer_email=failure.buyer_email,
        buyer_phone=failure.buyer_phone,
        product_id=failure.product_id,
        product_name=product_name,
        offer_code=failure.offer_code,
        checkout_country_iso=_str(country.get("iso")),
        checkout_country_name=_str(country.get("name")),
        affiliate=_bool(data.get("affiliate")),
    )


def parse_hotmart_payment_slip_payload(
    payload: object,
    *,
    config: CommercialAllyConfig,
) -> HotmartPaymentSlipData | None:
    """Una ficha generada (``PURCHASE_BILLET_PRINTED``) del producto y oferta del binding.

    Calcado del pago fallido: misma transaccion, mismo email y mismo telefono
    (primero ``checkout_phone``). No filtra por medio ni pais: eso lo hace el
    worker con la tabla ``[[ficha.medios]]``.
    """
    event = _json_object(payload)
    data = _json_object(event.get("data"))
    buyer = _json_object(data.get("buyer"))
    product = _json_object(data.get("product"))
    purchase = _json_object(data.get("purchase"))
    offer = _json_object(purchase.get("offer"))
    payment = _json_object(purchase.get("payment"))

    event_id = _str(event.get("id"))
    creation_date = _int(event.get("creation_date"))
    transaction = _str(purchase.get("transaction"))
    buyer_email = _normalize_payment_failure_email(buyer.get("email"))
    buyer_phone = normalize_phone(buyer.get("checkout_phone"))
    if buyer_phone is None:
        buyer_phone = normalize_phone(buyer.get("phone"))
    product_id = _int(product.get("id"))
    offer_code = _str(offer.get("code"))
    if (
        event_id is None
        or event.get("event") != EVENT_PURCHASE_BILLET_PRINTED
        or event.get("version") != EVENT_VERSION
        or creation_date is None
        or not 0 < creation_date <= _MAX_DATETIME_TIMESTAMP_MS
        or transaction is None
        or _TRANSACTION_REFERENCE.fullmatch(transaction) is None
        or purchase.get("status") != "BILLET_PRINTED"
        or (buyer_email is None and buyer_phone is None)
        or product_id != config.hotmart_product_id
        or offer_code not in config.accepted_offer_codes
    ):
        return None

    assert product_id is not None and offer_code is not None
    return HotmartPaymentSlipData(
        event_id=event_id,
        creation_date_ms=creation_date,
        transaction=transaction,
        status="BILLET_PRINTED",
        payment_type=_str(payment.get("type")),
        buyer_email=buyer_email,
        buyer_phone=buyer_phone,
        product_id=product_id,
        product_ucode=_str(product.get("ucode")),
        offer_code=offer_code,
    )


def parse_hotmart_payment_slip_buyer_payload(
    payload: object,
    *,
    config: CommercialAllyConfig,
) -> HotmartBuyerData | None:
    """La proyeccion portable del comprador de una ficha del binding.

    Como el pago fallido, exige el nombre del producto del binding. El pais se
    lee de ``data.purchase.checkout_country``, donde llega en las fichas
    capturadas el 2026-10-18, y si falta de ``data.checkout_country``.
    """
    slip = parse_hotmart_payment_slip_payload(payload, config=config)
    if slip is None:
        return None
    event = _json_object(payload)
    data = _json_object(event.get("data"))
    buyer = _json_object(data.get("buyer"))
    product = _json_object(data.get("product"))
    purchase = _json_object(data.get("purchase"))
    country = _json_object(purchase.get("checkout_country")) or _json_object(
        data.get("checkout_country")
    )
    product_name = _str(product.get("name"))
    if product_name != config.product_name:
        return None
    return HotmartBuyerData(
        event_id=slip.event_id,
        event_type=EVENT_PURCHASE_BILLET_PRINTED,
        creation_date_ms=slip.creation_date_ms,
        buyer_name=_str(buyer.get("name")),
        buyer_email=slip.buyer_email,
        buyer_phone=slip.buyer_phone,
        product_id=slip.product_id,
        product_name=product_name,
        offer_code=slip.offer_code,
        checkout_country_iso=_str(country.get("iso")),
        checkout_country_name=_str(country.get("name")),
        affiliate=_bool(data.get("affiliate")),
    )


# ── Decision types ───────────────────────────────────────────────────

HotmartAction = Literal["persist", "ignore"]


@dataclass(frozen=True)
class HotmartDecision:
    accepted: bool
    reason: str
    action: HotmartAction
    event_id: str | None
    event_type: str | None


# ── Header validation ────────────────────────────────────────────────


def verify_hotmart_token(
    *, received_token: str, expected_token: str, secondary_token: str | None = None
) -> bool:
    """Return whether the X-HOTMART-HOTTOK header matches a configured token.

    Hotmart issues one hottok per account: ``secondary_token`` is the one of a
    second account that sells another product of the same instance.
    """
    received = received_token.encode("utf-8")
    matches = hmac.compare_digest(received, expected_token.encode("utf-8"))
    if secondary_token:
        matches |= hmac.compare_digest(received, secondary_token.encode("utf-8"))
    return matches


# ── Anti-replay ─────────────────────────────────────────────────────


def _creation_date_to_seconds(creation_date: Any) -> float | None:
    """Convert Hotmart's epoch-millis ``creation_date`` to seconds.

    Returns ``None`` if the value is not a valid number.
    """
    if isinstance(creation_date, bool) or not isinstance(creation_date, (int, float)):
        return None
    return creation_date / 1000.0


def is_stale_event(
    *, creation_date: Any, max_age_seconds: int, now: float | None = None
) -> bool | None:
    """Return ``True`` if the event is older than ``max_age_seconds``.

    Returns ``None`` if the ``creation_date`` cannot be parsed, signalling
    the caller to reject the event for a different reason.
    """
    event_seconds = _creation_date_to_seconds(creation_date)
    if event_seconds is None:
        return None
    current = now if now is not None else time.time()
    return abs(current - event_seconds) > max_age_seconds


# E-283: hasta cuanto atras se procesa un evento con hottok valido y id nuevo. Hotmart
# reintenta a los 13, 15 y 30 minutos (log del proxy del 19/09) y una caida del
# bridge ya duro 15 horas (502 del 16 al 17/09): tres dias cubren un fin de semana.
HOTMART_LATE_MAX_AGE_SECONDS = 72 * 3600

FRESHNESS_FRESH = "fresh"
FRESHNESS_LATE = "late"
FRESHNESS_STALE = "stale"


@dataclass(frozen=True)
class HotmartFreshness:
    """Que tan viejo llega un evento de Hotmart (E-283).

    ``verdict``: ``fresh`` (dentro de ``max_age_seconds``, en los dos sentidos),
    ``late`` (del pasado, mas viejo que ``max_age_seconds`` pero dentro de
    ``late_max_age_seconds``: el reintento de Hotmart, que llega a los 13, 15 y
    30 minutos) o ``stale`` (mas viejo que eso, o del futuro mas alla de
    ``max_age_seconds``). ``age_seconds`` es entero y negativo si viene del
    futuro.
    """

    verdict: str
    age_seconds: int

    @property
    def is_late(self) -> bool:
        return self.verdict == FRESHNESS_LATE

    @property
    def is_stale(self) -> bool:
        return self.verdict == FRESHNESS_STALE


def hotmart_event_freshness(
    *,
    creation_date: Any,
    max_age_seconds: int,
    late_max_age_seconds: int = HOTMART_LATE_MAX_AGE_SECONDS,
    now: float | None = None,
) -> HotmartFreshness | None:
    """La frescura de un evento por su ``creation_date``; ``None`` si no se lee.

    El replay no lo frena esta ventana sino la base: ``webhook_events`` es unica
    por ``(source, external_event_id)`` y no se purga, asi que el mismo evento
    reenviado (por Hotmart o por un tercero que lo capturo) sale ``duplicate``.
    La ventana larga acota cuanto atras se acepta un id nuevo.
    """
    event_seconds = _creation_date_to_seconds(creation_date)
    if event_seconds is None:
        return None
    current = now if now is not None else time.time()
    age = current - event_seconds
    if abs(age) <= max_age_seconds:
        verdict = FRESHNESS_FRESH
    elif 0 < age <= late_max_age_seconds:
        verdict = FRESHNESS_LATE
    else:
        verdict = FRESHNESS_STALE
    return HotmartFreshness(verdict=verdict, age_seconds=int(age))


# ── Payload classification ───────────────────────────────────────────


def _json_object(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def classify_hotmart_event(
    payload: object, *, payment_slip_events: bool = False
) -> HotmartDecision:
    """Classify a Hotmart webhook payload before any persistence.

    ``payment_slip_events`` also accepts the payment-slip events
    (``PAYMENT_SLIP_EVENT_TYPES``); without it they stay unsupported, as before
    1.6.0.

    The payload shape (v2.0.0)::

        {
          "id": "uuid-string",
          "creation_date": 1632411406874,
          "event": "PURCHASE_OUT_OF_SHOPPING_CART",
          "version": "2.0.0",
          "data": { ... }
        }
    """
    event = _json_object(payload)
    event_id = event.get("id")
    if not isinstance(event_id, str) or not event_id.strip():
        return HotmartDecision(
            False, "missing_event_id", "ignore", None, None
        )

    event_type = event.get("event")
    supported = (
        SUPPORTED_EVENT_TYPES | PAYMENT_SLIP_EVENT_TYPES
        if payment_slip_events
        else SUPPORTED_EVENT_TYPES
    )
    if not isinstance(event_type, str) or event_type not in supported:
        return HotmartDecision(
            False, "unsupported_event_type", "ignore", event_id, event_type
        )

    version = event.get("version")
    if not isinstance(version, str) or version != EVENT_VERSION:
        return HotmartDecision(
            False, "unsupported_version", "ignore", event_id, event_type
        )

    return HotmartDecision(
        True, "accepted", "persist", event_id, event_type
    )
