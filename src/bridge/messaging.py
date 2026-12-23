"""Messaging abstraction layer for recovery first-touch messages.

Abstracts the channel (Evolution, WABA) behind a single interface so the
recovery workflow doesn't change when migrating from Evolution to the
official Meta WhatsApp Business API. See ADR-0004.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable, Protocol

from bridge.approved_templates import TemplateHeaderMedia


class HeaderMediaLookup(Protocol):
    """La capa viva de medios (``header_media_layer.HeaderMediaLayer``): nombre -> medio, o None."""

    def get(self, template_name: str | None) -> TemplateHeaderMedia | None: ...
from bridge.chatwoot import ChatwootClient, ChatwootProtocolError
from bridge.hotmart import normalize_phone
from bridge.lead_first_name import (
    TEMPLATE_NEUTRAL_GREETING,
    template_greeting_name_is_safe,
)
from bridge.payment_slip import PAYMENT_SLIP_TEMPLATE_PARAMETERS
from bridge.phones import (
    equivalent_whatsapp_phones,
    same_whatsapp_phone,
    whatsapp_delivery_phone,
    whatsapp_phone_region,
)

import httpx

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FirstTouchResult:
    """Result of sending a first-touch recovery message."""

    status: str  # "sent" | "blocked" | "failed"
    conversation_id: int | None
    message_id: int | None
    reason: str | None = None


@dataclass(frozen=True)
class FirstTouchRecipient:
    """The Chatwoot recipient of a first touch, resolved before the final gate.

    ``wa_id`` is the number Meta receives, digits only: the ``source_id`` of
    the Chatwoot contact the template goes through or, when no contact exists
    yet, the delivery form the new contact is created with
    (``bridge.phones.whatsapp_delivery_phone``). ``contact_id`` and
    ``source_id`` are set only for a contact that already exists.
    """

    wa_id: str
    contact_id: int | None = None
    source_id: str | None = None

    def __post_init__(self) -> None:
        if (self.contact_id is None) != (self.source_id is None):
            raise ValueError("invalid_first_touch_recipient")


FIRST_TOUCH_RECIPIENT_MISMATCH = "chatwoot_recipient_phone_mismatch"
_WA_ID_RE = re.compile(r"[1-9][0-9]{6,14}")


def first_touch_recipient_matches(
    recipient: FirstTouchRecipient,
    *,
    phone: str | None,
) -> bool:
    """True when the resolved ``wa_id`` is the consented phone, in any form."""
    return _WA_ID_RE.fullmatch(recipient.wa_id) is not None and same_whatsapp_phone(
        recipient.wa_id, phone
    )


# Body variables a first-contact template may declare, by manifest name
# (docs/referencia-manifiesto.md, ``parametros``).
TEMPLATE_BODY_PARAMETERS = ("nombre", "producto")

# The trigger of the first contact after the landing form: the ``anchor_type``
# of the action planned by ``admit_and_plan_portable_lead_precheckout``.
PRECHECKOUT_INTENT_TRIGGER = "precheckout_intent"
# The first contact after the form has its own approved template. Without it
# nothing is sent: it never goes out with the cart template.
FIRST_TOUCH_TEMPLATE_NOT_CONFIGURED = "first_touch_template_not_configured"
# G3 de Maribel (E-177). La persona escribio dentro de la ventana de
# FIRST_TOUCH_ACTIVE_CONVERSATION_GUARD_SECONDS: el primer toque no sale.
FIRST_TOUCH_CONTACT_ACTIVE_CONVERSATION = "contact_active_conversation"
# Con FIRST_TOUCH_REUSE_OPEN_CONVERSATION_ENABLED, una conversacion abierta del
# contacto la tiene el equipo (agente o equipo asignado, o automation_paused).
FIRST_TOUCH_CONTACT_CONVERSATION_WITH_TEAM = "contact_conversation_with_team"
# The trigger of the first contact after a payment slip (OXXO and the like):
# the ``anchor_type`` of the action ``plan_portable_payment_slip_recovery``
# plans. Like the form, it has its own template and no fallback; its values
# and its URL button are built by ``bridge.payment_slip_first_touch``.
PAYMENT_SLIP_TRIGGER = "payment_slip"


@dataclass(frozen=True)
class PaymentSlipStepTemplate:
    """The approved template of one reminder of a payment slip (C2, C3).

    ``step_key`` is the step of the slip policy that sends it
    (``payment_slip_reminders.PAYMENT_SLIP_STEPS``); its variables come from
    ``PAYMENT_SLIP_TEMPLATE_PARAMETERS``, like C1, and its URL button is the
    slip.
    """

    step_key: str
    name: str
    category: str
    body_parameters: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.step_key.strip() or not self.name.strip():
            raise ValueError("invalid_payment_slip_step_template")
        if self.category not in {"MARKETING", "UTILITY"}:
            raise ValueError("invalid_payment_slip_step_category")
        declared = self.body_parameters
        if (
            not isinstance(declared, tuple)
            or not 1 <= len(declared) <= len(PAYMENT_SLIP_TEMPLATE_PARAMETERS)
            or any(item not in PAYMENT_SLIP_TEMPLATE_PARAMETERS for item in declared)
            or len(set(declared)) != len(declared)
        ):
            raise ValueError("invalid_template_body_parameters")


@dataclass(frozen=True)
class WhatsAppTemplateConfig:
    """Approved Chatwoot WABA templates and their body placeholders.

    ``first_touch_body_parameters``, ``payment_failure_body_parameters`` and
    ``precheckout_body_parameters`` are the body variables an instance declares
    for each template, in placeholder order. ``None`` keeps the
    ``first_touch_parameter`` behavior, which is what every runtime without an
    instance manifest uses.

    ``precheckout_name`` is the template of the first contact after the landing
    form (trigger ``precheckout_intent``). Unlike the payment failure, which
    borrows the cart template when it has none, this trigger has no fallback:
    without ``precheckout_name`` it has no template at all
    (``first_touch_name_for`` returns ``None``) and nothing is sent.

    ``payment_failure_category`` is the Meta category of the payment failure
    template when it differs from ``category`` (a cart template approved as
    MARKETING and a payment failure one approved as UTILITY). ``None`` keeps
    the single ``category`` for every template, as before.

    ``payment_slip_name`` is the template of the first contact after a payment
    slip (trigger ``payment_slip``). It has no fallback either: without it
    ``first_touch_name_for`` returns ``None`` and nothing is sent, never the
    cart template. Its variables come from ``PAYMENT_SLIP_TEMPLATE_PARAMETERS``
    (the store and the due date are not the case's), so ``body_values`` and
    ``params`` do not build them: the dispatcher hands the sender the
    parameters ``payment_slip_first_touch`` built, with the URL button.

    ``payment_slip_steps`` are the templates of the reminders that follow C1,
    one per step key. A step without its template does not go out.

    ``header_media`` pairs a template name with the image or video of its
    HEADER (``TemplateHeaderMedia``), for the templates approved with a media
    header. Meta fixes the format of the header per template, so the media
    goes by name: ``params`` puts it in ``processed_params.header`` for that
    template whatever the trigger, and the direct dispatcher hands it to
    ``parse_approved_template``. Empty (the default), nothing changes.

    ``media_layer`` (G1-17 E4, ``TEMPLATE_MEDIA_LAYER_ENABLED``) is the live
    layer of media approved by the team (``header_media_layer``). It is read
    only for a name that ``header_media`` does not declare: the manifest
    always wins. ``None`` (the default, and the flag off): exactly the
    manifest, as before. It does not take part in equality.
    """

    first_touch_name: str
    followup_name: str | None
    language: str
    category: str
    first_touch_parameter: str = "content"
    payment_failure_name: str | None = None
    first_touch_body_parameters: tuple[str, ...] | None = None
    payment_failure_body_parameters: tuple[str, ...] | None = None
    payment_failure_category: str | None = None
    precheckout_name: str | None = None
    precheckout_body_parameters: tuple[str, ...] | None = None
    payment_slip_name: str | None = None
    payment_slip_body_parameters: tuple[str, ...] | None = None
    payment_slip_category: str | None = None
    payment_slip_steps: tuple[PaymentSlipStepTemplate, ...] = ()
    header_media: tuple[tuple[str, TemplateHeaderMedia], ...] = ()
    media_layer: HeaderMediaLookup | None = field(default=None, compare=False, repr=False)
    # E-664: lo que va en ``nombre`` cuando el nombre del caso no pasa
    # ``template_greeting_name_is_safe`` (``lead_first_name.TEMPLATE_NEUTRAL_GREETING``).
    # Por defecto, prendido (D1 de E-664). ``None`` deja el cierre de antes:
    # ``template_parameters_missing`` sin reintento. Solo lo lee el modo directo
    # del dispatcher; Johanna no pasa por ahi.
    neutral_greeting: str | None = TEMPLATE_NEUTRAL_GREETING

    def __post_init__(self) -> None:
        if self.neutral_greeting is not None:
            if (
                not isinstance(self.neutral_greeting, str)
                or self.neutral_greeting != " ".join(self.neutral_greeting.split())
                or not template_greeting_name_is_safe(self.neutral_greeting)
            ):
                raise ValueError("invalid_template_neutral_greeting")
        if not isinstance(self.header_media, tuple) or not all(
            isinstance(item, tuple)
            and len(item) == 2
            and isinstance(item[0], str)
            and item[0].strip() == item[0]
            and item[0]
            and isinstance(item[1], TemplateHeaderMedia)
            for item in self.header_media
        ):
            raise ValueError("invalid_template_header_media")
        media_names = [name for name, _ in self.header_media]
        if len(set(media_names)) != len(media_names):
            raise ValueError("duplicate_template_header_media")
        if not isinstance(self.payment_slip_steps, tuple) or not all(
            isinstance(step, PaymentSlipStepTemplate) for step in self.payment_slip_steps
        ):
            raise ValueError("invalid_payment_slip_steps")
        step_keys = [step.step_key for step in self.payment_slip_steps]
        if len(set(step_keys)) != len(step_keys):
            raise ValueError("duplicate_payment_slip_step")
        if self.payment_slip_steps and self.payment_slip_name is None:
            # A reminder only follows the first contact of a slip.
            raise ValueError("payment_slip_steps_without_template")
        for declared in (
            self.first_touch_body_parameters,
            self.payment_failure_body_parameters,
            self.precheckout_body_parameters,
        ):
            if declared is None:
                continue
            if (
                not isinstance(declared, tuple)
                or not 1 <= len(declared) <= len(TEMPLATE_BODY_PARAMETERS)
                or any(item not in TEMPLATE_BODY_PARAMETERS for item in declared)
                or len(set(declared)) != len(declared)
            ):
                raise ValueError("invalid_template_body_parameters")
        if (
            self.payment_failure_body_parameters is not None
            and self.payment_failure_name is None
        ):
            raise ValueError("payment_failure_body_parameters_without_template")
        if self.precheckout_name is not None and not self.precheckout_name.strip():
            raise ValueError("invalid_precheckout_template_name")
        if (
            self.precheckout_body_parameters is not None
            and self.precheckout_name is None
        ):
            raise ValueError("precheckout_body_parameters_without_template")
        if self.payment_failure_category is not None:
            if self.payment_failure_name is None:
                raise ValueError("payment_failure_category_without_template")
            if self.payment_failure_category not in {"MARKETING", "UTILITY"}:
                raise ValueError("invalid_payment_failure_category")
        if self.payment_slip_name is not None and not self.payment_slip_name.strip():
            raise ValueError("invalid_payment_slip_template_name")
        declared_slip = self.payment_slip_body_parameters
        if declared_slip is not None:
            if self.payment_slip_name is None:
                raise ValueError("payment_slip_body_parameters_without_template")
            if (
                not isinstance(declared_slip, tuple)
                or not 1 <= len(declared_slip) <= len(PAYMENT_SLIP_TEMPLATE_PARAMETERS)
                or any(item not in PAYMENT_SLIP_TEMPLATE_PARAMETERS for item in declared_slip)
                or len(set(declared_slip)) != len(declared_slip)
            ):
                raise ValueError("invalid_template_body_parameters")
        if self.payment_slip_category is not None:
            if self.payment_slip_name is None:
                raise ValueError("payment_slip_category_without_template")
            if self.payment_slip_category not in {"MARKETING", "UTILITY"}:
                raise ValueError("invalid_payment_slip_category")

    def header_media_for(self, template_name: str | None) -> TemplateHeaderMedia | None:
        """The media of the HEADER of ``template_name``, or ``None``."""
        for name, media in self.header_media:
            if name == template_name:
                return media
        if self.media_layer is not None:
            # G1-17 E4: solo lo que el manifiesto no declara (D-c).
            return self.media_layer.get(template_name)
        return None

    def payment_slip_step(self, step_key: str) -> PaymentSlipStepTemplate | None:
        """The template of the slip reminder ``step_key``, or ``None``."""
        for step in self.payment_slip_steps:
            if step.step_key == step_key:
                return step
        return None

    def first_touch_name_for(self, *, trigger_kind: str | None) -> str | None:
        """The first-contact template this trigger sends, or ``None``.

        ``None`` only for the first contact after the form without its own
        template: the caller fails closed instead of sending another one.
        """
        if trigger_kind == PRECHECKOUT_INTENT_TRIGGER:
            return self.precheckout_name
        if trigger_kind == PAYMENT_SLIP_TRIGGER:
            # Its own template or nothing: a slip never goes out with the cart
            # one (the first contact names the store and the due date).
            return self.payment_slip_name
        if trigger_kind == "payment_failure" and self.payment_failure_name is not None:
            return self.payment_failure_name
        return self.first_touch_name

    def category_for(self, *, trigger_kind: str | None) -> str:
        """The Meta category of the first-contact template this trigger uses."""
        if (
            trigger_kind == PAYMENT_SLIP_TRIGGER
            and self.payment_slip_name is not None
            and self.payment_slip_category is not None
        ):
            return self.payment_slip_category
        if (
            trigger_kind == "payment_failure"
            and self.payment_failure_name is not None
            and self.payment_failure_category is not None
        ):
            return self.payment_failure_category
        return self.category

    def declared_body_parameters(
        self, *, trigger_kind: str | None
    ) -> tuple[str, ...] | None:
        """The declared variables of the first-contact template this trigger uses."""
        if trigger_kind == PRECHECKOUT_INTENT_TRIGGER:
            # Its own template or nothing: never the variables of the cart one.
            return self.precheckout_body_parameters
        if trigger_kind == PAYMENT_SLIP_TRIGGER:
            return self.payment_slip_body_parameters
        if trigger_kind == "payment_failure" and self.payment_failure_name is not None:
            return self.payment_failure_body_parameters
        return self.first_touch_body_parameters

    def body_values(
        self,
        *,
        trigger_kind: str | None,
        buyer_name: str | None,
        product_name: str | None,
    ) -> dict[str, str] | None:
        """``{"1": ..., "2": ...}`` from the declared variables, or ``None``.

        Each value has its whitespace collapsed to single spaces: Meta refuses
        a body parameter with a new line, a tab or more than four consecutive
        spaces, and a name from Hotmart can carry any of them. The direct
        dispatcher renders the text it hashes from these same values and the
        sender puts them in ``processed_params``, so both stay identical.
        Without a declaration (Johanna) nothing changes.

        ``None`` for the payment slip: the store and the due date are not
        values of the case, ``payment_slip_first_touch`` builds them.
        """
        if trigger_kind == PAYMENT_SLIP_TRIGGER:
            return None
        declared = self.declared_body_parameters(trigger_kind=trigger_kind)
        if declared is None:
            return None
        source = {"nombre": buyer_name or "", "producto": product_name or ""}
        return {
            str(position): " ".join(source[parameter].split())
            for position, parameter in enumerate(declared, start=1)
        }

    def body_parameters_missing(
        self,
        *,
        trigger_kind: str | None,
        buyer_name: str | None,
        product_name: str | None,
    ) -> bool:
        """True when a variable the first-contact template needs has no value."""
        declared = self.declared_body_parameters(trigger_kind=trigger_kind)
        if declared is None:
            # Without a declaration, the check of today: only the two-variable
            # template requires its values.
            declared = (
                ("nombre", "producto")
                if self.first_touch_parameter == "buyer_name_and_product"
                else ()
            )
        source = {"nombre": buyer_name, "producto": product_name}
        # Only the values of the case: the store and the due date of a payment
        # slip are checked where they are built.
        return any(
            not isinstance(source[parameter], str) or not source[parameter].strip()
            for parameter in declared
            if parameter in source
        )

    def params(
        self,
        *,
        content: str,
        followup: bool,
        buyer_name: str | None = None,
        product_name: str | None = None,
        trigger_kind: str | None = None,
    ) -> dict[str, object]:
        name = (
            self.followup_name
            if followup
            else self.first_touch_name_for(trigger_kind=trigger_kind)
        )
        if name is None:
            raise ValueError("template_disabled")
        if not followup and trigger_kind == PAYMENT_SLIP_TRIGGER:
            # Its parameters (four variables and the URL button) are built by
            # payment_slip_first_touch; this config cannot build them.
            raise ValueError("payment_slip_template_params_required")
        body = {"1": content}
        declared = (
            None
            if followup
            else self.body_values(
                trigger_kind=trigger_kind,
                buyer_name=buyer_name,
                product_name=product_name,
            )
        )
        if declared is not None:
            body = declared
        elif not followup and self.first_touch_parameter == "buyer_name":
            body = {"1": buyer_name or ""}
        elif (
            not followup
            and self.first_touch_parameter == "buyer_name_and_product"
        ):
            body = {"1": buyer_name or "", "2": product_name or ""}
        processed: dict[str, object] = {"body": body}
        media = self.header_media_for(name)
        if media is not None:
            processed["header"] = media.processed_header()
        return {
            "name": name,
            "category": (
                self.category
                if followup
                else self.category_for(trigger_kind=trigger_kind)
            ),
            "language": self.language,
            "processed_params": processed,
        }


@dataclass(frozen=True)
class FinalMetaEffect:
    """Complete final Meta effect constructed before the provider boundary."""

    delivery_id: str
    action_kind: str
    mode: str
    target_phone: str
    content: str
    template_name: str
    template_language: str

    def validate(self) -> None:
        if (
            not self.delivery_id.strip()
            or self.action_kind not in {"first_touch", "followup"}
            or self.mode != "approved_template"
            or re.fullmatch(r"\+[1-9]\d{6,14}", self.target_phone) is None
            or not self.content.strip()
            or not self.template_name.strip()
            or not self.template_language.strip()
        ):
            raise ValueError("invalid_final_meta_effect")

    def sanitized_evidence(self) -> dict[str, object]:
        self.validate()
        return {
            "schema_version": 1,
            "status": "final_meta_gate_closed",
            "action_kind": self.action_kind,
            "mode": self.mode,
            "delivery_id_sha256": hashlib.sha256(
                self.delivery_id.encode("utf-8")
            ).hexdigest(),
            "target_sha256": hashlib.sha256(
                self.target_phone.encode("utf-8")
            ).hexdigest(),
            "content_sha256": hashlib.sha256(
                self.content.encode("utf-8")
            ).hexdigest(),
            "template_name": self.template_name,
            "template_language": self.template_language,
        }


class FinalMetaEffectGate:
    """Allow the final Meta call or durably record a sanitized blocked effect."""

    def __init__(self, *, enabled: bool, evidence_dir: Path) -> None:
        if type(enabled) is not bool:
            raise ValueError("invalid_final_meta_gate")
        self._enabled = enabled
        self._evidence_dir = evidence_dir

    def authorize(self, effect: FinalMetaEffect) -> bool:
        evidence = effect.sanitized_evidence()
        if self._enabled:
            return True

        directory = self._evidence_dir
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(directory, 0o700)
        digest = evidence["delivery_id_sha256"]
        assert isinstance(digest, str)
        path = directory / f"{digest}.json"
        temporary = directory / f".{digest}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
        encoded = (json.dumps(evidence, sort_keys=True) + "\n").encode("utf-8")
        try:
            descriptor = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                try:
                    existing = path.read_bytes()
                except OSError as exc:
                    raise ValueError("final_meta_effect_conflict") from exc
                if existing != encoded:
                    raise ValueError("final_meta_effect_conflict")
            directory_fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            temporary.unlink(missing_ok=True)
        return False


class MessageSender(Protocol):
    """Interface for sending recovery first-touch messages."""

    async def send_first_touch(
        self,
        *,
        phone: str,
        buyer_name: str | None,
        buyer_email: str | None,
        product_name: str | None,
        content: str,
        delivery_id: str,
        require_existing_contact: bool = False,
        trigger_kind: str | None = None,
        greeting_name: str | None = None,
        recipient: FirstTouchRecipient | None = None,
        template_params: dict[str, object] | None = None,
        purchase_welcome: bool = False,
        during_active_conversation: bool = False,
    ) -> FirstTouchResult: ...

    async def resolve_first_touch_recipient(
        self,
        *,
        phone: str,
    ) -> FirstTouchRecipient: ...

    async def send_first_touch_to_conversation(
        self,
        *,
        conversation_id: int,
        phone: str,
        buyer_name: str,
        content: str,
        delivery_id: str,
        greeting_name: str | None = None,
    ) -> FirstTouchResult: ...

    async def send_followup(
        self,
        *,
        conversation_id: int,
        phone: str,
        content: str,
        delivery_id: str,
        template_params: dict[str, object] | None = None,
    ) -> FirstTouchResult: ...


_INDIVIDUAL_JID_RE = re.compile(r"([1-9]\d{6,14})@s\.whatsapp\.net")
_PHONE_INPUT_RE = re.compile(r"\+?[0-9 ()-]+")


def allowed_phone_from_jid(allowed_jid: str | None) -> str | None:
    """Extract digits only from one canonical individual WhatsApp JID."""
    if not isinstance(allowed_jid, str):
        return None
    match = _INDIVIDUAL_JID_RE.fullmatch(allowed_jid)
    return match.group(1) if match is not None else None


def is_allowed_whatsapp_target(
    phone: str | None,
    allowed_jid: str | None,
) -> bool:
    """Validate and compare one outbound phone against the configured JID."""
    if not isinstance(phone, str) or _PHONE_INPUT_RE.fullmatch(phone) is None:
        return False
    normalized = normalize_phone(phone)
    allowed_phone = allowed_phone_from_jid(allowed_jid)
    return normalized is not None and normalized == allowed_phone


def _template_name(greeting_name: str | None, buyer_name: str | None) -> str | None:
    """The template variable: the greeting name when present, else the full name."""
    if isinstance(greeting_name, str) and greeting_name.strip():
        return greeting_name.strip()
    return buyer_name


def _to_e164(digits: str) -> str:
    """Convert bare digits (from Hotmart) to E.164 format for Chatwoot.

    Hotmart sends phone as DDI + number without '+': '5531999999999'.
    Chatwoot expects '+5531999999999'.
    """
    return f"+{digits}" if not digits.startswith("+") else digits


class ChatwootMessageSender:
    """Send WhatsApp messages through the configured Chatwoot inbox.

    Creates a contact, creates a conversation, and sends the first message
    via AgentBot — all through the Chatwoot REST API. The inbox may be backed
    by Evolution or by the official WABA integration; that durable provider is
    bound separately by the pilot scope.
    """

    def __init__(
        self,
        *,
        chatwoot: ChatwootClient,
        inbox_id: int,
        allowed_jid: str | None,
        dynamic_recipient_enabled: bool = False,
        template: WhatsAppTemplateConfig | None = None,
        whatsapp_equivalence_enabled: bool = False,
        on_conversation_opened: Callable[[int], Awaitable[object]] | None = None,
        on_product_conversation_opened: Callable[[int, str | None], Awaitable[object]] | None = None,
        active_conversation_guard_seconds: int = 0,
        reuse_open_conversation: bool = False,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """``on_conversation_opened`` corre despues de cada plantilla de primer
        contacto que salio, con la conversacion; hoy, la etiqueta de producto.
        Es de falla blanda: si lanza, el envio sigue contando como enviado.
        ``on_product_conversation_opened`` es lo mismo con mas de un producto
        (E-350): recibe tambien el producto de la plantilla, y va en lugar del
        otro. Con un solo producto no se pasa.

        Las dos de G3 (E-177) solo miran un contacto que ya existe, y apagadas
        (0 y False, el default) el primer toque es exactamente el de antes:

        * ``active_conversation_guard_seconds``: si la persona escribio en
          alguna conversacion del inbox dentro de esa ventana, el primer toque
          se frena con ``contact_active_conversation``. La bienvenida de una
          compra (``during_active_conversation``) no la mira (DAN-276).
        * ``reuse_open_conversation``: la plantilla sale en la conversacion
          abierta mas activa del contacto en vez de abrir otra; si alguna
          abierta la tiene el equipo, se frena con
          ``contact_conversation_with_team``.
        """
        if (allowed_jid is None and not dynamic_recipient_enabled) or (
            allowed_jid is not None and dynamic_recipient_enabled
        ):
            raise ValueError("exactly one recipient authority is required")
        if type(whatsapp_equivalence_enabled) is not bool:
            raise ValueError("invalid whatsapp equivalence flag")
        if whatsapp_equivalence_enabled and not dynamic_recipient_enabled:
            # The equivalent forms of a phone only exist for the portable
            # binding. A sender tied to one fixed JID keeps comparing exactly.
            raise ValueError("whatsapp equivalence requires the dynamic recipient")
        if (
            type(active_conversation_guard_seconds) is not int
            or active_conversation_guard_seconds < 0
        ):
            raise ValueError("invalid active conversation guard")
        if type(reuse_open_conversation) is not bool:
            raise ValueError("invalid open conversation reuse flag")
        self._active_conversation_guard_seconds = active_conversation_guard_seconds
        self._reuse_open_conversation = reuse_open_conversation
        self._clock = clock
        self._chatwoot = chatwoot
        self._inbox_id = inbox_id
        self._allowed_jid = allowed_jid
        self._dynamic_recipient_enabled = dynamic_recipient_enabled
        self._template = template
        self._whatsapp_equivalence_enabled = whatsapp_equivalence_enabled
        self._on_conversation_opened = on_conversation_opened
        self._on_product_conversation_opened = on_product_conversation_opened

    @property
    def whatsapp_equivalence_enabled(self) -> bool:
        """True when this sender resolves the recipient by its equivalent forms."""
        return self._whatsapp_equivalence_enabled

    def _is_target_allowed(self, phone: str | None) -> bool:
        if self._dynamic_recipient_enabled:
            return (
                isinstance(phone, str)
                and _PHONE_INPUT_RE.fullmatch(phone) is not None
                and normalize_phone(phone) is not None
            )
        return is_allowed_whatsapp_target(phone, self._allowed_jid)

    async def resolve_first_touch_recipient(
        self,
        *,
        phone: str,
    ) -> FirstTouchRecipient:
        """Find the Chatwoot contact a first touch will go through.

        Only reads. Chatwoot matches a contact by its exact phone number, and
        the same mobile can be there under either form (``52…`` created by an
        earlier send, ``521…`` created by the person writing in). Both forms
        are searched:

        * one contact exists: it is the recipient, with its ``source_id``;
        * both exist (the same person twice): the one in the delivery form
          (``whatsapp_delivery_phone``), which is where Chatwoot puts the
          reply: the ``521…`` contact in Mexico and the ``54…`` one in
          Argentina, with a warning that never carries the number;
        * none exists: the recipient is the delivery form, and the contact is
          created with it when the send starts.

        The dispatcher calls this before the final Meta gate, so the gate
        hashes the number Meta will really receive. A Chatwoot failure raises
        ``ChatwootProtocolError`` or ``httpx.HTTPError``.
        """
        if not self._whatsapp_equivalence_enabled:
            raise ValueError("whatsapp_equivalence_disabled")
        normalized = normalize_phone(phone)
        if normalized is None or not self._is_target_allowed(phone):
            raise ChatwootProtocolError("invalid_recipient_phone")
        delivery = whatsapp_delivery_phone(normalized)
        assert delivery is not None
        found: list[tuple[int, str]] = []
        in_delivery_form: tuple[int, str] | None = None
        for variant in equivalent_whatsapp_phones(normalized):
            binding = await self._chatwoot.find_contact_inbox_by_phone(
                inbox_id=self._inbox_id,
                phone_number=_to_e164(variant),
            )
            if binding is not None:
                found.append(binding)
                if variant == delivery:
                    in_delivery_form = binding
        if not found:
            return FirstTouchRecipient(wa_id=delivery)
        if len(found) > 1:
            logger.warning(
                "first_touch_recipient_duplicated_in_chatwoot inbox_id=%s "
                "region=%s contact_ids=%s",
                self._inbox_id,
                whatsapp_phone_region(normalized),
                ",".join(str(contact_id) for contact_id, _ in found),
            )
        # With both contacts, the one Chatwoot resolves the reply to: the
        # same form the send uses when it has to create the contact. Chatwoot
        # has no normalizer for Mexico (the reply lands on the 521... contact)
        # and normalizes Argentina to 54... first. Picking the WhatsApp form
        # for both sent an Argentine template through the 549... contact while
        # the reply landed on the 54... one, in another conversation.
        contact_id, source_id = (
            in_delivery_form if in_delivery_form is not None else found[0]
        )
        return FirstTouchRecipient(
            wa_id=source_id,
            contact_id=contact_id,
            source_id=source_id,
        )

    async def send_first_touch(
        self,
        *,
        phone: str,
        buyer_name: str | None,
        buyer_email: str | None,
        product_name: str | None = None,
        content: str,
        delivery_id: str,
        require_existing_contact: bool = False,
        trigger_kind: str | None = None,
        greeting_name: str | None = None,
        recipient: FirstTouchRecipient | None = None,
        template_params: dict[str, object] | None = None,
        purchase_welcome: bool = False,
        during_active_conversation: bool = False,
        before_send: Callable[[int], Awaitable[object]] | None = None,
    ) -> FirstTouchResult:
        """Send the first template; ``greeting_name`` fills ``{{1}}`` when given.

        ``buyer_name`` stays the full name: it names the Chatwoot contact that
        this call may create. ``greeting_name`` is only the template variable.

        ``recipient`` is the Chatwoot recipient already resolved by
        ``resolve_first_touch_recipient`` (the dispatcher does it before the
        final Meta gate): the contact is not searched again. Without it, a
        sender with the WhatsApp equivalence on resolves it here; one with the
        equivalence off (every runtime without a manifest) searches the exact
        phone, as before.

        ``template_params`` are the parameters the dispatcher already built
        for a template outside the manifest (A1 of the cart with the personal
        coupon, with its checkout button): they go to Chatwoot as given, so
        what the final gate hashed is what Meta sends.

        ``purchase_welcome`` (E-204): el primer toque de un flujo nativo con
        ``entra.permiso: compra``. Llega a ``send_first_message`` y marca el
        mensaje para que no cuente como toque de recuperacion (el cupon del
        link del agente). Apagado no cambia nada de lo que sale.

        ``during_active_conversation`` (DAN-276): sale aunque la persona haya
        escrito dentro de la ventana. Es la bienvenida que dispara una compra:
        quien compra suele estar escribiendo en ese momento. El freno de la
        conversacion que tiene el equipo sigue. Apagado, la ventana de siempre.

        ``before_send`` (E-316, segment-labels-v1): corre con la conversacion ya
        elegida o creada, justo antes de la plantilla. Es la etiqueta de un
        segmento que pone el motor nativo, para que la conversacion ya la tenga
        cuando la persona conteste. Falla blanda, como ``on_conversation_opened``:
        si lanza, la plantilla sale igual. Sin el, nada cambia.
        """
        normalized = normalize_phone(phone)
        if normalized is None:
            return FirstTouchResult(
                status="blocked",
                conversation_id=None,
                message_id=None,
                reason="invalid_phone",
            )
        if not self._is_target_allowed(phone):
            return FirstTouchResult(
                status="blocked",
                conversation_id=None,
                message_id=None,
                reason="target_not_allowed",
            )
        if (
            self._template is not None
            and self._template.first_touch_name_for(trigger_kind=trigger_kind) is None
        ):
            # The first contact after the form without its own template. It is
            # blocked before any Chatwoot call: no contact, no conversation and
            # never the cart template.
            return FirstTouchResult(
                status="blocked",
                conversation_id=None,
                message_id=None,
                reason=FIRST_TOUCH_TEMPLATE_NOT_CONFIGURED,
            )
        if trigger_kind == PAYMENT_SLIP_TRIGGER and template_params is None:
            # The first contact after a slip only goes out with the parameters
            # the dispatcher built (the store, the due date and the button of
            # the slip). Blocked before any Chatwoot call.
            return FirstTouchResult(
                status="blocked",
                conversation_id=None,
                message_id=None,
                reason="template_parameters_missing",
            )
        if self._template is not None and self._template.body_parameters_missing(
            trigger_kind=trigger_kind,
            buyer_name=buyer_name,
            product_name=product_name,
        ):
            return FirstTouchResult(
                status="blocked",
                conversation_id=None,
                message_id=None,
                reason="template_parameters_missing",
            )

        if recipient is not None and not self._whatsapp_equivalence_enabled:
            return FirstTouchResult(
                status="blocked",
                conversation_id=None,
                message_id=None,
                reason="recipient_not_supported",
            )

        e164 = _to_e164(normalized)

        try:
            if self._whatsapp_equivalence_enabled and recipient is None:
                recipient = await self.resolve_first_touch_recipient(phone=phone)
            if recipient is not None:
                if not first_touch_recipient_matches(recipient, phone=normalized):
                    # Fail closed: the Chatwoot contact found for this phone
                    # would deliver to a number that is not the consented one.
                    return FirstTouchResult(
                        status="blocked",
                        conversation_id=None,
                        message_id=None,
                        reason=FIRST_TOUCH_RECIPIENT_MISMATCH,
                    )
                e164 = _to_e164(recipient.wa_id)
            if recipient is not None and recipient.contact_id is not None:
                assert recipient.source_id is not None
                contact_binding: tuple[int, str] | None = (
                    recipient.contact_id,
                    recipient.source_id,
                )
            elif recipient is not None:
                # Resolved without a contact: there is nothing to find yet.
                contact_binding = None
            else:
                contact_binding = await self._chatwoot.find_contact_inbox_by_phone(
                    inbox_id=self._inbox_id,
                    phone_number=e164,
                )
            created_contact = False
            if contact_binding is None:
                if require_existing_contact:
                    raise ChatwootProtocolError("existing_contact_required")
                created_contact = True
                created_contact_id = await self._chatwoot.create_contact(
                    inbox_id=self._inbox_id,
                    name=buyer_name,
                    phone_number=e164,
                    email=buyer_email,
                )
                contact_binding = await self._chatwoot.find_contact_inbox_by_phone(
                    inbox_id=self._inbox_id,
                    phone_number=e164,
                )
                if (
                    contact_binding is None
                    or contact_binding[0] != created_contact_id
                ):
                    raise ChatwootProtocolError("contact_inbox_binding_missing")
                if recipient is not None and contact_binding[1] != recipient.wa_id:
                    # The final gate recorded ``recipient.wa_id`` as the
                    # target. Chatwoot gave the new contact another source:
                    # nothing was sent, and nothing is sent to it.
                    return FirstTouchResult(
                        status="blocked",
                        conversation_id=None,
                        message_id=None,
                        reason="contact_inbox_source_mismatch",
                    )
            contact_id, source_id = contact_binding
            existing: int | FirstTouchResult | None = None
            if not created_contact:
                # Un contacto recien creado no tiene conversaciones: no se lee.
                existing = await self._existing_conversation_for(
                    contact_id,
                    during_active_conversation=during_active_conversation,
                )
            if isinstance(existing, FirstTouchResult):
                return existing
            if existing is not None:
                conversation_id = existing
            else:
                conversation_id = await self._chatwoot.create_conversation(
                    inbox_id=self._inbox_id,
                    contact_id=contact_id,
                    source_id=source_id,
                )
            if before_send is not None:
                await self._before_first_message(before_send, conversation_id)
            welcome_kwargs: dict[str, object] = (
                {"purchase_welcome": True} if purchase_welcome is True else {}
            )
            result = await self._chatwoot.send_first_message(
                conversation_id=conversation_id,
                content=content,
                delivery_id=delivery_id,
                **welcome_kwargs,
                template_params=(
                    template_params
                    if template_params is not None
                    else self._template.params(
                        content=content,
                        followup=False,
                        buyer_name=_template_name(greeting_name, buyer_name),
                        product_name=product_name,
                        trigger_kind=trigger_kind,
                    )
                    if self._template is not None
                    else None
                ),
            )
        except ChatwootProtocolError as exc:
            return FirstTouchResult(
                status="failed",
                conversation_id=None,
                message_id=None,
                reason=str(exc),
            )
        except httpx.HTTPError:
            return FirstTouchResult(
                status="failed",
                conversation_id=None,
                message_id=None,
                reason="chatwoot_http_error",
            )

        message_id_raw = result.get("message_id")
        message_id = (
            message_id_raw
            if isinstance(message_id_raw, int)
            and not isinstance(message_id_raw, bool)
            else None
        )
        await self._conversation_opened(conversation_id, product_name=product_name)
        return FirstTouchResult(
            status="sent",
            conversation_id=conversation_id,
            message_id=message_id,
        )

    async def _existing_conversation_for(
        self, contact_id: int, *, during_active_conversation: bool = False
    ) -> int | FirstTouchResult | None:
        """G3 (E-177): frena, elige la conversacion abierta o deja crear otra.

        Devuelve un ``FirstTouchResult`` bloqueado, el id de la conversacion
        abierta donde va la plantilla, o ``None`` para crear una nueva (lo de
        siempre). Con las dos apagadas no lee nada. Un error de Chatwoot sube
        y ``send_first_touch`` lo cierra como ``failed``, igual que la
        busqueda del contacto. Con ``during_active_conversation`` no mira
        la ventana.
        """
        guard = (
            0 if during_active_conversation else self._active_conversation_guard_seconds
        )
        if guard == 0 and not self._reuse_open_conversation:
            return None
        now = int(self._clock())
        since = now - guard if guard > 0 else None
        conversations = await self._chatwoot.list_contact_conversations(
            contact_id=contact_id,
            inbox_id=self._inbox_id,
            messages_since_epoch=since,
        )
        if since is not None:
            for conversation in conversations:
                inbound_at = conversation.last_inbound_at
                if inbound_at is not None and inbound_at >= since:
                    logger.info(
                        "first_touch_blocked reason=%s conversation=%s "
                        "seconds_since_inbound=%s",
                        FIRST_TOUCH_CONTACT_ACTIVE_CONVERSATION,
                        conversation.conversation_id,
                        now - inbound_at,
                    )
                    return FirstTouchResult(
                        status="blocked",
                        conversation_id=None,
                        message_id=None,
                        reason=FIRST_TOUCH_CONTACT_ACTIVE_CONVERSATION,
                    )
        if not self._reuse_open_conversation:
            return None
        open_conversations = [
            conversation
            for conversation in conversations
            if conversation.status == "open"
        ]
        if not open_conversations:
            return None
        with_team = [
            conversation for conversation in open_conversations if conversation.with_team
        ]
        if with_team:
            logger.info(
                "first_touch_blocked reason=%s conversation=%s",
                FIRST_TOUCH_CONTACT_CONVERSATION_WITH_TEAM,
                with_team[0].conversation_id,
            )
            return FirstTouchResult(
                status="blocked",
                conversation_id=None,
                message_id=None,
                reason=FIRST_TOUCH_CONTACT_CONVERSATION_WITH_TEAM,
            )
        # La lista viene de la mas activa a la menos.
        chosen = open_conversations[0].conversation_id
        logger.info("first_touch_reuses_open_conversation conversation=%s", chosen)
        return chosen

    async def _before_first_message(
        self, before_send: Callable[[int], Awaitable[object]], conversation_id: int
    ) -> None:
        try:
            await before_send(conversation_id)
        except Exception:
            # La etiqueta del segmento no frena la plantilla (E-316).
            logger.warning(
                "first_touch_before_send_failed conversation=%s", conversation_id
            )

    async def _conversation_opened(
        self, conversation_id: int, product_name: str | None = None
    ) -> None:
        if self._on_conversation_opened is None and self._on_product_conversation_opened is None:
            return
        try:
            if self._on_product_conversation_opened is not None:
                await self._on_product_conversation_opened(conversation_id, product_name)
            else:
                assert self._on_conversation_opened is not None
                await self._on_conversation_opened(conversation_id)
        except Exception:
            # La plantilla ya salio: lo que cuelga de aca no la deshace.
            logger.warning(
                "conversation_opened_hook_failed conversation=%s", conversation_id
            )

    async def send_first_touch_to_conversation(
        self,
        *,
        conversation_id: int,
        phone: str,
        buyer_name: str,
        content: str,
        delivery_id: str,
        greeting_name: str | None = None,
        template_params: dict[str, object] | None = None,
    ) -> FirstTouchResult:
        """Send a first-touch template in an existing canonical conversation.

        ``template_params`` (masivo por el AE, encargo 9): los parametros ya armados
        de una plantilla que no es la del manifiesto (la del masivo, con sus
        variables fijas y su imagen), como en ``send_first_touch``. Con ellos no
        hace falta la plantilla del sender ni el nombre. Sin ellos, nada cambia.
        """
        if not self._is_target_allowed(phone):
            return FirstTouchResult("blocked", None, None, "target_not_allowed")
        if (
            not isinstance(conversation_id, int)
            or isinstance(conversation_id, bool)
            or conversation_id < 1
            or (template_params is None and (not buyer_name.strip() or self._template is None))
        ):
            return FirstTouchResult(
                "blocked", conversation_id, None, "invalid_first_touch"
            )
        try:
            result = await self._chatwoot.send_followup_message(
                conversation_id=conversation_id,
                content=content,
                delivery_id=delivery_id,
                template_params=(
                    template_params
                    if template_params is not None
                    else self._template.params(  # type: ignore[union-attr]
                        content=content,
                        followup=False,
                        buyer_name=_template_name(greeting_name, buyer_name),
                    )
                ),
            )
        except ChatwootProtocolError:
            return FirstTouchResult(
                "failed", conversation_id, None, "chatwoot_protocol_error"
            )
        except httpx.HTTPError:
            return FirstTouchResult(
                "failed", conversation_id, None, "chatwoot_http_error"
            )
        message_id = result.get("message_id")
        if not isinstance(message_id, int) or isinstance(message_id, bool):
            message_id = None
        await self._conversation_opened(conversation_id)
        return FirstTouchResult("sent", conversation_id, message_id)

    async def send_followup(
        self,
        *,
        conversation_id: int,
        phone: str,
        content: str,
        delivery_id: str,
        template_params: dict[str, object] | None = None,
    ) -> FirstTouchResult:
        """Send a follow-up without creating another Chatwoot conversation.

        ``template_params`` is the approved template the dispatcher built and
        the final gate hashed (a payment slip reminder, with its button): it
        goes as is, and the follow-up template of the instance is not needed.
        Without it, the follow-up template of the instance, as before.
        """
        if not self._is_target_allowed(phone):
            return FirstTouchResult(
                status="blocked",
                conversation_id=None,
                message_id=None,
                reason="target_not_allowed",
            )
        if (
            not isinstance(conversation_id, int)
            or isinstance(conversation_id, bool)
            or conversation_id <= 0
        ):
            return FirstTouchResult(
                status="blocked",
                conversation_id=None,
                message_id=None,
                reason="invalid_conversation_id",
            )
        if (
            template_params is None
            and self._template is not None
            and self._template.followup_name is None
        ):
            return FirstTouchResult(
                status="blocked",
                conversation_id=conversation_id,
                message_id=None,
                reason="followup_template_disabled",
            )

        try:
            result = await self._chatwoot.send_followup_message(
                conversation_id=conversation_id,
                content=content,
                delivery_id=delivery_id,
                template_params=(
                    template_params
                    if template_params is not None
                    else (
                        self._template.params(content=content, followup=True)
                        if self._template is not None
                        else None
                    )
                ),
            )
        except ChatwootProtocolError as exc:
            return FirstTouchResult(
                status="failed",
                conversation_id=conversation_id,
                message_id=None,
                reason=str(exc),
            )
        except httpx.HTTPError:
            return FirstTouchResult(
                status="failed",
                conversation_id=conversation_id,
                message_id=None,
                reason="chatwoot_http_error",
            )

        message_id_raw = result.get("message_id")
        message_id = (
            message_id_raw
            if isinstance(message_id_raw, int)
            and not isinstance(message_id_raw, bool)
            else None
        )
        return FirstTouchResult(
            status="sent",
            conversation_id=conversation_id,
            message_id=message_id,
        )
