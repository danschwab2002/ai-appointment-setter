"""Chatwoot control-plane API client."""

from __future__ import annotations

import asyncio
import copy
import fcntl
import hashlib
import math
import os
import re
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

import httpx

from bridge.audio_transcription import needs_audio_transcription
from bridge.inbound_attachments import attachment_without_text_kinds
from bridge.filtering import (
    classify_chatwoot_event,
    matches_allowed_whatsapp_identity,
    matches_allowed_whatsapp_phone,
)
from bridge.lead_decline import detect_declared_payment, detect_lead_decline
from bridge.reply_splitter import reply_batch_hash, reply_part_hash

# Decision y reason code del agente que viajan como content_attributes del
# mensaje publicado (los lee la revision diaria). Mismo alfabeto que los
# reason codes del contrato de salida del agente.
_AGENT_DECISION_MARKER_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")

# La marca del primer toque de un flujo nativo con ``entra.permiso: compra``
# (la bienvenida tras la compra, E-204). Va junto a
# ``recovery_first_touch_hash``, que se queda: el primer toque se sigue
# reconociendo como nuestro, pero ``payment_link_coupon`` no lo cuenta como
# toque de recuperacion (a quien compro no le corresponde el 10 %).
FLOW_ENGINE_PURCHASE_WELCOME_MARKER = "flow_engine_purchase_welcome"

# La marca del unico reintento de un primer contacto que Meta rechazo con
# 131049 (E-284): el id del mensaje rechazado. Va junto a
# ``recovery_first_touch_hash``; el registro de rechazos la lee para no
# reintentar nunca un reintento.
FIRST_TOUCH_RETRY_MARKER = "recovery_first_touch_retry_of"

# Los estados de una conversacion en Chatwoot 4.13 (enum ``status``).
_CONVERSATION_STATUSES = frozenset({"open", "resolved", "pending", "snoozed"})

# Margen del corte del listado del monitor de trabadas sobre su ventana
# (``max_age_seconds``): cubre la diferencia entre el reloj del bridge y el de
# Chatwoot. Ninguna candidata queda debajo del corte, porque su ultimo mensaje
# esta dentro de la ventana y ``last_activity_at`` nunca es anterior a el.
_STALLED_LISTING_MARGIN_SECONDS = 3_600

# Tope de paginas (25 conversaciones cada una) de los barridos por actividad
# (trabadas y derivaciones sin atender). Era 20: un envio masivo deja miles de
# abiertas con actividad reciente (Maribel, 2026-11-22: ~1.700; el del
# 2026-11-29, ~3.600) y el barrido no llegaba nunca a su corte. 400 paginas son
# 10.000 conversaciones; el barrido igual termina en el corte de su ventana.
# Es tambien el tope del seguimiento con cupon (y su barrido
# nativo de silencio), de la reactivacion, del registro de rechazos de Meta y
# del indice de etiquetas de las audiencias.
MAX_CONVERSATION_SCAN_PAGES = 400
# El default de esos barridos: 200 paginas, 5.000 conversaciones por estado
# (el del masivo del 2026-11-29 son ~3.600 mas las que ya estaban abiertas).
DEFAULT_CONVERSATION_SCAN_PAGES = 200


def _stalled_listing_item_cannot_qualify(conversation: dict[str, object]) -> bool:
    """El item del listado ya descarta la conversacion como trabada.

    Solo mira campos que el listado trae (captura del inbox 9, 2026-10-01) y
    que el candidato exige igual en el detalle: ``can_reply`` en ``true`` y
    sin la etiqueta ``automation_paused``. Si falta un campo o no tiene la
    forma esperada, no descarta: el detalle decide como antes.
    """
    if conversation.get("can_reply") is False:
        return True
    labels = conversation.get("labels")
    return isinstance(labels, list) and "automation_paused" in labels


def _listing_int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


# Lo reciente no se asienta: margen por el mismo segundo y por el reloj.
SETTLE_MIN_AGE_SECONDS = 120


class SettledConversationMemo:
    """Las conversaciones que un barrido ya leyo enteras y que no pueden cambiar.

    Un envio masivo deja miles de conversaciones con actividad reciente (Maribel,
    inbox 13, 2026-11-22: ~3.600 plantillas) y casi todas quedan igual durante
    dias: la plantilla y nada mas. Un barrido que pide el show y los mensajes de
    cada una en cada vuelta hace ~7.200 llamadas cada pocos minutos. Esta memoria
    guarda, por conversacion, el ``last_activity_at`` con que se leyo y el motivo
    con que se descarto, solo para motivos que dependen unicamente de los
    mensajes (y no del reloj, de las etiquetas ni del contacto). Mientras el
    listado traiga el mismo ``last_activity_at``, no hay mensaje nuevo: ningun
    mensaje es posterior a esa marca (medido el 2026-10-01 en el inbox 9), asi
    que uno nuevo la mueve, y el motivo sigue valiendo sin volver a leer.

    Un item sin ``last_activity_at`` entero o con otra marca se lee entero, como
    antes. La memoria vive en el proceso (un reinicio la vacia y el primer
    barrido lee todo) y en cada barrido completo queda solo con lo que el
    listado volvio a traer: lo que sale de la ventana se olvida.

    Uso: ``begin()`` antes de listar, ``lookup(item)`` desde el filtro del
    listado, ``settle(details, motivo)`` despues de evaluar, ``commit()`` al
    terminar el barrido sin error. Un barrido que falla no toca lo guardado.
    """

    def __init__(self) -> None:
        self._settled: dict[int, tuple[int, str]] = {}
        self._next: dict[int, tuple[int, str]] = {}

    def __len__(self) -> int:
        return len(self._settled)

    def begin(self) -> None:
        self._next = {}

    def lookup(self, item: dict[str, object]) -> str | None:
        """El motivo guardado si el item del listado no tuvo actividad nueva."""
        conversation_id = _listing_int(item.get("id"))
        activity = _listing_int(item.get("last_activity_at"))
        if conversation_id is None or activity is None:
            return None
        entry = self._settled.get(conversation_id)
        if entry is None or entry[0] != activity:
            return None
        self._next[conversation_id] = entry
        return entry[1]

    def settle(self, details: object, reason: str, *, now_epoch: int) -> None:
        """Guardar el motivo con la marca de actividad del show que se evaluo.

        No guarda una conversacion con actividad de hace menos de
        ``SETTLE_MIN_AGE_SECONDS``: ``last_activity_at`` va en segundos, y un
        mensaje que entra en el mismo segundo que la lectura (o con el reloj
        de Chatwoot corrido) no la movería. Esa conversacion se relee en la
        vuelta siguiente.
        """
        if not isinstance(details, dict):
            return
        conversation_id = _listing_int(details.get("id"))
        activity = _listing_int(details.get("last_activity_at"))
        if conversation_id is None or activity is None:
            return
        if now_epoch - activity < SETTLE_MIN_AGE_SECONDS:
            return
        self._next[conversation_id] = (activity, reason)

    def commit(self) -> None:
        self._settled = self._next
        self._next = {}


class ChatwootProtocolError(RuntimeError):
    """Raised when Chatwoot returns an unexpected response shape."""


class ChatwootHistoryScanLimitError(ChatwootProtocolError):
    """Raised when required messages exceed the bounded history scan."""


class ChatwootReplyDeliveryUnknownError(ChatwootProtocolError):
    """Raised when a reply POST may have succeeded and must not be repeated."""


class ChatwootAssignmentConflictError(ChatwootProtocolError):
    """Raised when a handoff would overwrite a different assigned team."""


class ChatwootHandoffConflictError(ChatwootProtocolError):
    """Raised when existing handoff evidence is contradictory."""


class ChatwootHandoffDeliveryUnknownError(ChatwootProtocolError):
    """Raised when a private-note POST may have succeeded."""


@dataclass(frozen=True)
class CanonicalConversationSnapshot:
    """Bounded, validated facts read directly from Chatwoot."""

    conversation_id: int
    inbox_id: int
    status: str
    can_reply: bool
    labels: tuple[str, ...]
    anchor_found: bool
    inbound_after_anchor: bool
    human_activity_after_anchor: bool
    checkpoint_message_id: int | None
    checkpoint_created_at: int | None
    human_assignee_present: bool = False
    # F-150 (E-263): la persona escribio un rechazo claro despues del ancla
    # (bridge.lead_decline). El recordatorio de la ficha (C3) lo usa para no
    # salir; nada mas lo lee.
    declined_after_anchor: bool = False
    # E-486 (item 5.2): la hora (epoch) del ultimo «ya pague» / «voy a pagar»
    # afirmado despues del ancla, o None. El despachador la compara con su
    # reloj (72 h) antes de A2, Z y B2.
    declared_payment_at: int | None = None

    @property
    def automation_paused(self) -> bool:
        return "automation_paused" in self.labels or self.human_assignee_present


@dataclass(frozen=True)
class ContactConversation:
    """Una conversacion de un contacto en un inbox, como la ve el primer toque.

    ``last_inbound_at`` es el ``created_at`` del ultimo mensaje publico de la
    persona (``message_type`` 0, remitente ``contact``), con o sin texto: una
    imagen sola cuenta. Es ``None`` cuando no se leyo el historial (la
    conversacion no tuvo actividad dentro de la ventana pedida) o cuando la
    persona no escribio en los ultimos mensajes leidos.
    """

    conversation_id: int
    status: str
    last_activity_at: int
    labels: tuple[str, ...]
    assignee_present: bool
    team_present: bool
    last_inbound_at: int | None

    @property
    def with_team(self) -> bool:
        """La tiene el equipo: un agente o un equipo asignado, o la pausa."""
        return (
            self.assignee_present
            or self.team_present
            or "automation_paused" in self.labels
        )


# Chatwoot devuelve como mucho 20 conversaciones de un contacto, las mas
# activas, sin paginar (``Contacts::ConversationsController#index``:
# ``order(last_activity_at: :desc).limit(20)``, leido el 2026-10-29 en el
# contenedor de produccion). Con 20, la lista puede estar cortada y no se
# decide sobre ella. Medido ese dia: como mucho 5 por contacto en un inbox.
_CONTACT_CONVERSATIONS_PAGE_LIMIT = 20


def _last_contact_inbound_at(
    messages: list[dict[str, object]],
    *,
    conversation_id: int,
    contact_id: int,
) -> int | None:
    """El ``created_at`` del ultimo mensaje publico de la persona, o ``None``."""
    latest: int | None = None
    for message in messages:
        if message.get("message_type") != 0 or message.get("private") is not False:
            continue
        sender = message.get("sender")
        if not isinstance(sender, dict) or sender.get("type") != "contact":
            continue
        created_at = message.get("created_at")
        if (
            not isinstance(created_at, int)
            or isinstance(created_at, bool)
            or created_at <= 0
            or message.get("conversation_id") != conversation_id
            or sender.get("id") != contact_id
        ):
            raise ChatwootProtocolError("invalid_contact_inbound_message")
        if latest is None or created_at > latest:
            latest = created_at
    return latest


@dataclass(frozen=True)
class StalledChatwootConversation:
    """A deterministic synthetic webhook admission for one canonical inbound."""

    delivery_id: str
    payload: dict[str, object]


class TeamMessageTimestampError(ChatwootProtocolError):
    """Raised when a team message exists but its timestamp is unreadable."""


def seconds_since_last_team_message(
    messages: list[dict[str, object]], *, now_epoch: int
) -> int | None:
    """Segundos desde el ultimo mensaje publico escrito por una persona.

    Un mensaje del equipo es un saliente publico cuyo ``sender`` es un ``user``
    de Chatwoot; los del agente salen como ``agent_bot`` y no cuentan, y las
    actividades de sistema (``message_type`` 2) tampoco, porque asignar una
    conversacion no es atender a nadie.

    Devuelve ``None`` cuando no hay ningun mensaje del equipo. Si encuentra uno
    pero no puede leer su fecha, falla cerrado con
    ``TeamMessageTimestampError``: tratar ese caso como silencio reactivaria una
    conversacion que alguien podria estar atendiendo ahora mismo.
    """
    latest: int | None = None
    for message in messages:
        if message.get("private") is not False:
            continue
        if message.get("message_type") not in (1, 3):
            continue
        sender = message.get("sender")
        if not isinstance(sender, dict) or sender.get("type") != "user":
            continue
        created_at = message.get("created_at")
        if not isinstance(created_at, int) or isinstance(created_at, bool):
            raise TeamMessageTimestampError("team_message_timestamp_invalid")
        if created_at <= 0:
            raise TeamMessageTimestampError("team_message_timestamp_invalid")
        if latest is None or created_at > latest:
            latest = created_at
    if latest is None:
        return None
    return max(0, now_epoch - latest)


class ChatwootClient:
    """Perform deterministic control-plane operations in Chatwoot."""

    def __init__(
        self,
        *,
        base_url: str,
        account_id: int,
        access_token: str,
        allowed_jid: str | None = None,
        agent_bot_access_token: str | None = None,
        agent_bot_id: int | None = None,
        reply_dir: Path | None = None,
        pause_macro_id: int | None = None,
        resume_macro_id: int | None = None,
        opt_out_macro_id: int | None = None,
        confirmation_attempts: int = 10,
        confirmation_delay_seconds: float = 0.5,
        transport: httpx.AsyncBaseTransport | None = None,
        accept_attachment_without_text: bool = False,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._account_id = account_id
        self._access_token = access_token
        self._allowed_jid = allowed_jid
        self._agent_bot_access_token = agent_bot_access_token
        self._agent_bot_id = agent_bot_id
        self._reply_dir = reply_dir
        self._pause_macro_id = pause_macro_id
        self._resume_macro_id = resume_macro_id
        self._opt_out_macro_id = opt_out_macro_id
        self._confirmation_attempts = confirmation_attempts
        self._confirmation_delay_seconds = confirmation_delay_seconds
        self._transport = transport
        # E-315 (INBOUND_ATTACHMENT_WITHOUT_TEXT_ENABLED): un adjunto sin texto
        # de la persona cuenta como disparador, para el monitor de trabadas y
        # para la guarda de envio, como ya cuenta un audio.
        self._accept_attachment_without_text = accept_attachment_without_text
        # meta-enforcement-brakes-v1: el filtro que marca en el catalogo las
        # plantillas que no salen. None (el default) deja ``get_inbox`` igual.
        self._catalog_filter: Callable[[dict[str, object]], dict[str, object]] | None = None
        # Y el ultimo control antes de mandar una plantilla (nombre, idioma) ->
        # motivo o None: con motivo no sale (ChatwootProtocolError).
        self._template_brake: Callable[[str, str], str | None] | None = None

    @property
    def account_id(self) -> int:
        return self._account_id

    def with_catalog_filter(
        self,
        catalog_filter: Callable[[dict[str, object]], dict[str, object]],
        *,
        template_brake: Callable[[str, str], str | None] | None = None,
    ) -> ChatwootClient:
        """Una copia que pasa el inbox de ``get_inbox`` por ``catalog_filter``.

        La usan solo los envios que inicia el bridge (frenos ante Meta,
        meta-enforcement-brakes-v1): el resto sigue con el cliente original.
        ``template_brake`` es el ultimo control de los envios con plantilla que
        no leen el catalogo (``send_first_message``, ``send_followup_message`` y
        las plantillas del AgentBot): con motivo, no sale. Comparte todo lo demas.
        """
        clone = copy.copy(self)
        clone._catalog_filter = catalog_filter
        clone._template_brake = template_brake
        return clone

    def _check_template_brake(self, template_params: object) -> None:
        if self._template_brake is None or not isinstance(template_params, dict):
            return
        name, language = template_params.get("name"), template_params.get("language")
        if not isinstance(name, str) or not isinstance(language, str):
            return
        reason = self._template_brake(name, language)
        if reason is not None:
            raise ChatwootProtocolError(f"meta_enforcement:{reason}")

    async def list_stalled_conversations(
        self,
        *,
        expected_inbox_id: int,
        stale_after_seconds: float = 120,
        max_age_seconds: float = 86_400,
        max_pages: int = 5,
        allow_any_scoped_sender: bool = False,
        now_epoch: float | None = None,
    ) -> list[StalledChatwootConversation]:
        """List bounded, replyable conversations whose latest public message stalled.

        Pide las abiertas ordenadas por ``last_activity_at`` descendente
        (explicito: no depende del default de Chatwoot) y corta en la primera
        con actividad anterior a la ventana (``max_age_seconds`` mas un
        margen): de ahi para abajo ninguna puede ser candidata, porque una
        candidata tiene su ultimo mensaje dentro de la ventana. Asi el barrido
        depende de las conversaciones con actividad reciente y no del total de
        abiertas, que en ATT1 crece con cada plantilla sin respuesta (234 el
        2026-10-18, 175 de gente que nunca escribio).

        Falla cerrado si se agotan las paginas antes del corte o del final de
        la lista, si un item no trae ``last_activity_at`` o si el orden no es
        el pedido. Una conversacion que recibe actividad durante el barrido
        sube al principio de la lista y puede quedar afuera de esta pasada; la
        toma la siguiente. Por eso un ``all_count`` que cambia entre paginas
        ya no corta el barrido: con la lista ordenada, una conversacion nueva
        entra arriba y solo repite una que ya se vio.

        No pide el detalle ni los mensajes de un item del listado que ya dice
        que no puede ser candidata: ``can_reply`` en ``false`` (sin un entrante
        en las ultimas 24 h de WhatsApp) o la etiqueta ``automation_paused``.
        Un envio masivo deja miles de abiertas con actividad reciente y sin
        respuesta (Maribel, inbox 13, 2026-11-22: ~1.700); leerlas una por una
        no terminaba nunca. Un item sin esos campos se sigue leyendo entero.
        """
        if (
            not isinstance(expected_inbox_id, int)
            or isinstance(expected_inbox_id, bool)
            or expected_inbox_id <= 0
            or not math.isfinite(stale_after_seconds)
            or stale_after_seconds < 0
            or not math.isfinite(max_age_seconds)
            or max_age_seconds < stale_after_seconds
            or not 1 <= max_pages <= MAX_CONVERSATION_SCAN_PAGES
            or not isinstance(allow_any_scoped_sender, bool)
        ):
            raise ValueError("invalid stalled conversation scan configuration")
        observed_at = time.time() if now_epoch is None else now_epoch
        if not math.isfinite(observed_at):
            raise ValueError("invalid stalled conversation scan clock")
        active_since = observed_at - max_age_seconds - _STALLED_LISTING_MARGIN_SECONDS
        path = f"/api/v1/accounts/{self._account_id}/conversations"
        candidates: list[StalledChatwootConversation] = []
        seen_conversations: set[int] = set()
        listed: set[int] = set()
        previous_activity: int | None = None
        reached_end = False
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            for page_number in range(1, max_pages + 1):
                response = await client.get(
                    path,
                    params={
                        "status": "open",
                        "inbox_id": str(expected_inbox_id),
                        "page": str(page_number),
                        "sort_by": "last_activity_at_desc",
                    },
                )
                response.raise_for_status()
                conversations, all_count = self._parse_conversation_page(
                    response,
                    expected_page=page_number,
                )
                if not conversations:
                    reached_end = True
                    break
                for conversation in conversations:
                    conversation_id = conversation.get("id")
                    inbox_id = conversation.get("inbox_id")
                    if (
                        not isinstance(conversation_id, int)
                        or isinstance(conversation_id, bool)
                        or conversation_id <= 0
                        or inbox_id != expected_inbox_id
                    ):
                        raise ChatwootProtocolError("invalid_conversation_scope")
                    activity = conversation.get("last_activity_at")
                    if (
                        not isinstance(activity, int)
                        or isinstance(activity, bool)
                        or activity <= 0
                    ):
                        raise ChatwootProtocolError("invalid_conversation_activity")
                    if previous_activity is not None and activity > previous_activity:
                        raise ChatwootProtocolError("conversation_order_unexpected")
                    previous_activity = activity
                    if activity < active_since:
                        reached_end = True
                        break
                    listed.add(conversation_id)
                    if conversation_id in seen_conversations:
                        continue
                    seen_conversations.add(conversation_id)
                    if _stalled_listing_item_cannot_qualify(conversation):
                        continue
                    details_path = (
                        f"/api/v1/accounts/{self._account_id}"
                        f"/conversations/{conversation_id}"
                    )
                    details_response = await client.get(details_path)
                    details_response.raise_for_status()
                    try:
                        details = details_response.json()
                    except ValueError as exc:
                        raise ChatwootProtocolError("invalid_json") from exc
                    if (
                        not isinstance(details, dict)
                        or details.get("id") != conversation_id
                        or details.get("inbox_id") != expected_inbox_id
                    ):
                        raise ChatwootProtocolError("invalid_conversation_scope")
                    details = dict(details)
                    details["messages"] = await self.get_conversation_messages(
                        conversation_id=conversation_id,
                        limit=20,
                    )
                    candidate = self._stalled_conversation_candidate(
                        details,
                        expected_inbox_id=expected_inbox_id,
                        stale_after_seconds=stale_after_seconds,
                        max_age_seconds=max_age_seconds,
                        allow_any_scoped_sender=allow_any_scoped_sender,
                        now_epoch=observed_at,
                    )
                    if candidate is not None:
                        candidates.append(candidate)
                if reached_end or len(listed) >= all_count:
                    reached_end = True
                    break
        if not reached_end:
            raise ChatwootProtocolError("conversation_scan_incomplete")
        return candidates

    @staticmethod
    def _parse_conversation_page(
        response: httpx.Response,
        *,
        expected_page: int,
    ) -> tuple[list[dict[str, object]], int]:
        try:
            body = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        data = body.get("data") if isinstance(body, dict) else None
        payload = data.get("payload") if isinstance(data, dict) else None
        meta = data.get("meta") if isinstance(data, dict) else None
        all_count = meta.get("all_count") if isinstance(meta, dict) else None
        current_page = meta.get("current_page") if isinstance(meta, dict) else None
        has_current_page = isinstance(meta, dict) and "current_page" in meta
        if (
            not isinstance(payload, list)
            or not all(isinstance(item, dict) for item in payload)
            or not isinstance(all_count, int)
            or isinstance(all_count, bool)
            or all_count < 0
            or (
                has_current_page
                and (type(current_page) is not int or current_page != expected_page)
            )
        ):
            raise ChatwootProtocolError("invalid_conversations_payload")
        return payload, all_count

    def _stalled_conversation_candidate(
        self,
        conversation: dict[str, object],
        *,
        expected_inbox_id: int,
        stale_after_seconds: float,
        max_age_seconds: float,
        allow_any_scoped_sender: bool,
        now_epoch: float,
    ) -> StalledChatwootConversation | None:
        if (
            conversation.get("status") != "open"
            or conversation.get("can_reply") is not True
        ):
            return None
        labels = conversation.get("labels")
        meta = conversation.get("meta")
        messages = conversation.get("messages")
        if (
            not isinstance(labels, list)
            or not all(isinstance(label, str) for label in labels)
            or "automation_paused" in labels
            or not isinstance(meta, dict)
            or meta.get("assignee") is not None
            or not isinstance(messages, list)
            or not all(isinstance(message, dict) for message in messages)
        ):
            return None
        contact = meta.get("sender")
        if not isinstance(contact, dict) or contact.get("blocked") is True:
            return None
        conversation_id = conversation["id"]
        assert isinstance(conversation_id, int)
        public_records = [
            message for message in messages if message.get("private") is False
        ]
        if any(
            type(message.get("message_type")) is not int
            or message.get("message_type") not in {0, 1, 2}
            for message in public_records
        ):
            return None
        public_messages = [
            message
            for message in public_records
            if message.get("message_type") in {0, 1}
        ]
        if not public_messages:
            return None
        latest = max(
            public_messages,
            key=lambda message: (
                message.get("id")
                if isinstance(message.get("id"), int)
                and not isinstance(message.get("id"), bool)
                else -1
            ),
        )
        message_id = latest.get("id")
        created_at = latest.get("created_at")
        content = latest.get("content")
        sender = latest.get("sender")
        # E-315: con el flag, un ultimo mensaje que es solo un adjunto (imagen,
        # sticker, documento) tambien es candidato, como si fuera texto.
        attachment_only = (
            self._accept_attachment_without_text
            and attachment_without_text_kinds(latest) is not None
        )
        if (
            not isinstance(message_id, int)
            or isinstance(message_id, bool)
            or message_id <= 0
            or latest.get("conversation_id") != conversation_id
            or not isinstance(created_at, int)
            or isinstance(created_at, bool)
            or latest.get("message_type") != 0
            or not (
                attachment_only or (isinstance(content, str) and content.strip())
            )
            or not isinstance(sender, dict)
            or sender.get("type") != "contact"
        ):
            return None
        age = now_epoch - created_at
        if age < stale_after_seconds or age > max_age_seconds:
            return None
        minimal_conversation = {
            "id": conversation_id,
            "inbox_id": expected_inbox_id,
            "status": "open",
            "can_reply": True,
            "labels": list(labels),
            "meta": {
                "sender": contact,
                "assignee": None,
            },
            "contact_inbox": conversation.get("contact_inbox"),
        }
        payload = {
            "event": "message_created",
            "id": message_id,
            "content": content,
            "created_at": created_at,
            "message_type": "incoming",
            "private": False,
            "sender": sender,
            "account": {"id": self._account_id},
            "inbox": {"id": expected_inbox_id},
            "conversation": minimal_conversation,
            "_stalled_monitor": {"version": 1},
        }
        if attachment_only:
            payload["attachments"] = latest.get("attachments")
        decision = classify_chatwoot_event(
            payload,
            allowed_jid=self._allowed_jid,
            agent_bot_id=self._agent_bot_id,
            expected_account_id=self._account_id,
            expected_inbox_id=expected_inbox_id,
            allow_any_scoped_sender=allow_any_scoped_sender,
        )
        if not decision.accepted:
            return None
        return StalledChatwootConversation(
            delivery_id=f"stalled-chatwoot:{conversation_id}:{message_id}",
            payload=payload,
        )

    async def get_canonical_conversation_snapshot(
        self,
        *,
        conversation_id: int,
        expected_inbox_id: int,
        anchor_message_id: int | None,
        anchor_observed_at_epoch: int | None = None,
        message_limit: int = 100,
        expected_jid: str | None = None,
    ) -> CanonicalConversationSnapshot:
        """Read and validate current conversation facts from Chatwoot.

        Absence of a requested anchor is represented explicitly; callers must
        fail closed rather than interpreting a bounded history as complete.
        """
        if conversation_id <= 0 or expected_inbox_id <= 0:
            raise ValueError("conversation and inbox IDs must be positive")
        if message_limit < 1 or message_limit > 100:
            raise ValueError("message_limit must be between 1 and 100")

        path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/conversations/{conversation_id}"
        )
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.get(path)
            response.raise_for_status()

        try:
            details = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        if not isinstance(details, dict) or details.get("id") != conversation_id:
            raise ChatwootProtocolError("invalid_conversation_payload")
        inbox_id = details.get("inbox_id")
        status = details.get("status")
        can_reply = details.get("can_reply")
        labels = details.get("labels")
        if (
            not isinstance(inbox_id, int)
            or isinstance(inbox_id, bool)
            or inbox_id != expected_inbox_id
            or status not in {"open", "pending", "snoozed", "resolved"}
            or not isinstance(can_reply, bool)
            or not isinstance(labels, list)
            or not all(isinstance(label, str) and label for label in labels)
        ):
            raise ChatwootProtocolError("invalid_conversation_authority")
        if not self._is_authorized_conversation(
            response,
            conversation_id=conversation_id,
            expected_jid=expected_jid,
        ):
            raise ChatwootProtocolError("conversation_identity_mismatch")
        meta = details.get("meta")
        if not isinstance(meta, dict):
            raise ChatwootProtocolError("invalid_conversation_authority")
        sender = meta.get("sender")
        if not isinstance(sender, dict) or sender.get("blocked") is True:
            raise ChatwootProtocolError("conversation_contact_blocked")
        assignee = meta.get("assignee")
        if assignee is not None and not isinstance(assignee, dict):
            raise ChatwootProtocolError("invalid_conversation_authority")
        human_assignee_present = isinstance(assignee, dict)

        messages, history_boundary_reached = await self._get_canonical_messages(
            conversation_id=conversation_id,
            anchor_message_id=anchor_message_id,
            anchor_observed_at_epoch=anchor_observed_at_epoch,
            limit=message_limit,
        )
        anchor_index: int | None = None
        normalized: list[tuple[int, int, int, bool, object]] = []
        for index, message in enumerate(messages):
            message_id = message.get("id")
            created_at = message.get("created_at")
            message_type = message.get("message_type")
            private = message.get("private")
            if (
                not isinstance(message_id, int)
                or isinstance(message_id, bool)
                or not isinstance(created_at, int)
                or isinstance(created_at, bool)
                or message_type not in (0, 1, 2)
                or not isinstance(private, bool)
            ):
                raise ChatwootProtocolError("invalid_canonical_message")
            normalized.append(
                (message_id, created_at, message_type, private, message.get("sender"))
            )
            if anchor_message_id is not None and message_id == anchor_message_id:
                anchor_index = index

        after_anchor = (
            [
                item for item in normalized
                if anchor_observed_at_epoch is None or item[1] > anchor_observed_at_epoch
            ]
            if anchor_message_id is None
            else (
                normalized[anchor_index + 1 :]
                if anchor_index is not None
                else []
            )
        )
        inbound = any(
            message_type == 0 and not private
            for _, _, message_type, private, _ in after_anchor
        )
        human_activity = any(
            message_type == 1
            and not private
            and isinstance(sender, dict)
            and sender.get("type") != "agent_bot"
            for _, _, message_type, private, sender in after_anchor
        )
        # F-150: lo que escribio la persona despues del ancla (el toque
        # anterior), en orden, para el «no» claro.
        inbound_after_ids = [
            message_id
            for message_id, _, message_type, private, _ in after_anchor
            if message_type == 0 and not private
        ]
        contents = {message.get("id"): message.get("content") for message in messages}
        declined = (
            detect_lead_decline(
                [contents.get(message_id) for message_id in sorted(inbound_after_ids)]
            )
            is not None
        )
        created = {message_id: created_at for message_id, created_at, *_ in normalized}
        declared_payment_at = next(
            (
                created[message_id]
                for message_id in sorted(inbound_after_ids, reverse=True)
                if detect_declared_payment([contents.get(message_id)]) is not None
            ),
            None,
        )
        checkpoint = messages[-1] if messages else None
        checkpoint_id = checkpoint.get("id") if checkpoint else None
        checkpoint_at = checkpoint.get("created_at") if checkpoint else None
        if checkpoint_id is not None and not isinstance(checkpoint_id, int):
            raise ChatwootProtocolError("invalid_canonical_message")
        if checkpoint_at is not None and not isinstance(checkpoint_at, int):
            raise ChatwootProtocolError("invalid_canonical_message")
        return CanonicalConversationSnapshot(
            conversation_id=conversation_id,
            inbox_id=inbox_id,
            status=status,
            can_reply=can_reply,
            labels=tuple(sorted(set(labels))),
            anchor_found=(
                anchor_index is not None
                if anchor_message_id is not None
                else history_boundary_reached
            ),
            inbound_after_anchor=inbound,
            human_activity_after_anchor=human_activity,
            checkpoint_message_id=checkpoint_id,
            checkpoint_created_at=checkpoint_at,
            human_assignee_present=human_assignee_present,
            declined_after_anchor=declined,
            declared_payment_at=declared_payment_at,
        )

    async def _get_canonical_messages(
        self,
        *,
        conversation_id: int,
        anchor_message_id: int | None,
        anchor_observed_at_epoch: int | None,
        limit: int,
    ) -> tuple[list[dict[str, object]], bool]:
        """Page backwards until the anchor boundary is proven or limit is hit."""
        path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/conversations/{conversation_id}/messages"
        )
        messages_by_id: dict[int, dict[str, object]] = {}
        before: int | None = None
        boundary_reached = False

        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            while len(messages_by_id) < limit:
                response = await client.get(
                    path,
                    params={"before": str(before)} if before is not None else None,
                )
                response.raise_for_status()
                page = self._parse_messages(response)
                if not page:
                    boundary_reached = True
                    break

                page_ids: list[int] = []
                page_times: list[int] = []
                added = 0
                for message in page:
                    message_id = message.get("id")
                    created_at = message.get("created_at")
                    if (
                        not isinstance(message_id, int)
                        or isinstance(message_id, bool)
                        or not isinstance(created_at, int)
                        or isinstance(created_at, bool)
                    ):
                        raise ChatwootProtocolError("invalid_canonical_message")
                    page_ids.append(message_id)
                    page_times.append(created_at)
                    if message_id not in messages_by_id:
                        messages_by_id[message_id] = message
                        added += 1

                if anchor_message_id is not None and anchor_message_id in page_ids:
                    boundary_reached = True
                    break
                if (
                    anchor_message_id is None
                    and anchor_observed_at_epoch is not None
                    and min(page_times) <= anchor_observed_at_epoch
                ):
                    boundary_reached = True
                    break
                if len(page) < 20:
                    boundary_reached = True
                    break
                if added == 0:
                    raise ChatwootProtocolError("canonical_history_did_not_advance")
                before = min(page_ids)

        ordered = [
            message
            for _, message in sorted(messages_by_id.items(), key=lambda item: item[0])
        ]
        return ordered[-limit:], boundary_reached

    async def send_agent_bot_reply(
        self,
        *,
        conversation_id: int,
        trigger_message_id: int,
        delivery_id: str,
        content: str,
        part_index: int = 1,
        part_count: int = 1,
        prior_parts: tuple[str, ...] = (),
        expected_inbox_id: int | None = None,
        expected_jid: str | None = None,
        pre_send_authorizer: Callable[[], Awaitable[bool]] | None = None,
        agent_decision: str | None = None,
        agent_reason_code: str | None = None,
        template_params: dict[str, object] | None = None,
    ) -> dict[str, object]:
        """Authorize and send one idempotent part of a public AgentBot reply.

        ``agent_decision`` y ``agent_reason_code`` son la decision del agente
        que produjo este mensaje (``ask_question``, ``send_payment_link``,
        ``handoff``...). Van como ``content_attributes`` del mensaje en
        Chatwoot para que la revision diaria pueda mostrar por que el agente
        contesto lo que contesto; no cambian la idempotencia ni el contenido.

        Con ``template_params`` la parte sale como plantilla de WhatsApp:
        Chatwoot manda la plantilla y guarda ``content`` solo para mostrarlo.
        La idempotencia es la misma que la de una parte de texto.
        """
        if (
            self._agent_bot_access_token is None
            or self._agent_bot_id is None
            or self._reply_dir is None
            or (expected_jid is None and self._allowed_jid is None)
        ):
            raise ChatwootProtocolError("agent_bot_reply_not_configured")
        for marker in (agent_decision, agent_reason_code):
            if marker is not None and (
                not isinstance(marker, str)
                or _AGENT_DECISION_MARKER_RE.fullmatch(marker) is None
            ):
                raise ChatwootProtocolError("invalid_agent_decision_marker")
        if template_params is not None and (
            not isinstance(template_params, dict) or not template_params
        ):
            raise ChatwootProtocolError("invalid_reply_template_params")
        if (
            not isinstance(part_index, int)
            or isinstance(part_index, bool)
            or not isinstance(part_count, int)
            or isinstance(part_count, bool)
            or not 1 <= part_index <= part_count <= 4
            or len(prior_parts) != part_index - 1
            or any(not isinstance(part, str) or not part for part in prior_parts)
        ):
            raise ChatwootProtocolError("invalid_reply_part")
        _ = delivery_id
        batch_hash = reply_batch_hash(
            conversation_id=conversation_id,
            trigger_message_id=trigger_message_id,
        )
        reply_hash = reply_part_hash(
            batch_hash=batch_hash,
            part_index=part_index,
            part_count=part_count,
        )
        reply_dir_fd = self._open_private_reply_dir()
        lock_fd = -1
        try:
            lock_fd = os.open(
                f".{batch_hash}.processing.lock",
                os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0),
                0o600,
                dir_fd=reply_dir_fd,
            )
            lock_stat = os.fstat(lock_fd)
            if (
                not stat.S_ISREG(lock_stat.st_mode)
                or lock_stat.st_uid != os.getuid()
            ):
                raise ChatwootProtocolError("unsafe_reply_lock")
            os.fchmod(lock_fd, 0o600)
            await self._acquire_lock(lock_fd)
            return await self._authorize_and_send(
                conversation_id=conversation_id,
                trigger_message_id=trigger_message_id,
                batch_hash=batch_hash,
                reply_hash=reply_hash,
                content=content,
                part_index=part_index,
                part_count=part_count,
                prior_parts=prior_parts,
                reply_dir_fd=reply_dir_fd,
                expected_inbox_id=expected_inbox_id,
                expected_jid=expected_jid,
                pre_send_authorizer=pre_send_authorizer,
                agent_decision=agent_decision,
                agent_reason_code=agent_reason_code,
                template_params=template_params,
            )
        finally:
            if lock_fd >= 0:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
                os.close(lock_fd)
            os.close(reply_dir_fd)

    def _open_private_reply_dir(self) -> int:
        reply_dir = self._reply_dir
        if reply_dir is None:
            raise ChatwootProtocolError("agent_bot_reply_not_configured")
        reply_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0)
        directory_fd = os.open(reply_dir, flags)
        directory_stat = os.fstat(directory_fd)
        if (
            not stat.S_ISDIR(directory_stat.st_mode)
            or directory_stat.st_uid != os.getuid()
        ):
            os.close(directory_fd)
            raise ChatwootProtocolError("unsafe_reply_dir")
        os.fchmod(directory_fd, 0o700)
        return directory_fd

    @staticmethod
    def _claim_reply_delivery(
        *,
        reply_dir_fd: int,
        batch_hash: str,
        reply_hash: str,
        part_count: int,
    ) -> bool:
        if part_count > 1:
            legacy_journal_name = f".{batch_hash}.posting"
            try:
                legacy_fd = os.open(
                    legacy_journal_name,
                    os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                    dir_fd=reply_dir_fd,
                )
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise ChatwootProtocolError("unsafe_reply_journal") from exc
            else:
                try:
                    legacy_stat = os.fstat(legacy_fd)
                    if (
                        not stat.S_ISREG(legacy_stat.st_mode)
                        or legacy_stat.st_uid != os.getuid()
                        or legacy_stat.st_mode & 0o077
                    ):
                        raise ChatwootProtocolError("unsafe_reply_journal")
                finally:
                    os.close(legacy_fd)
                return False

        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        flags |= getattr(os, "O_NOFOLLOW", 0)
        journal_name = f".{reply_hash}.posting"
        try:
            journal_fd = os.open(
                journal_name,
                flags,
                0o600,
                dir_fd=reply_dir_fd,
            )
        except FileExistsError:
            existing_fd = os.open(
                journal_name,
                os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=reply_dir_fd,
            )
            try:
                existing_stat = os.fstat(existing_fd)
                if (
                    not stat.S_ISREG(existing_stat.st_mode)
                    or existing_stat.st_uid != os.getuid()
                    or existing_stat.st_mode & 0o077
                ):
                    raise ChatwootProtocolError("unsafe_reply_journal")
            finally:
                os.close(existing_fd)
            return False
        try:
            journal_stat = os.fstat(journal_fd)
            if (
                not stat.S_ISREG(journal_stat.st_mode)
                or journal_stat.st_uid != os.getuid()
            ):
                raise ChatwootProtocolError("unsafe_reply_journal")
            os.fchmod(journal_fd, 0o600)
            if os.write(journal_fd, b"posting\n") != len(b"posting\n"):
                raise OSError("short_reply_journal_write")
            os.fsync(journal_fd)
        finally:
            os.close(journal_fd)
        os.fsync(reply_dir_fd)
        return True

    @staticmethod
    async def _acquire_lock(lock_fd: int) -> None:
        while True:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                await asyncio.sleep(0.01)

    async def _authorize_and_send(
        self,
        *,
        conversation_id: int,
        trigger_message_id: int,
        batch_hash: str,
        reply_hash: str,
        content: str,
        part_index: int,
        part_count: int,
        prior_parts: tuple[str, ...],
        reply_dir_fd: int,
        expected_inbox_id: int | None,
        expected_jid: str | None,
        pre_send_authorizer: Callable[[], Awaitable[bool]] | None,
        agent_decision: str | None = None,
        agent_reason_code: str | None = None,
        template_params: dict[str, object] | None = None,
    ) -> dict[str, object]:
        agent_bot_access_token = self._agent_bot_access_token
        if agent_bot_access_token is None:
            raise ChatwootProtocolError("agent_bot_reply_not_configured")
        conversation_path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/conversations/{conversation_id}"
        )
        labels_path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/conversations/{conversation_id}/labels"
        )
        messages_path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/conversations/{conversation_id}/messages"
        )
        authorization_kwargs = {
            "conversation_path": conversation_path,
            "labels_path": labels_path,
            "conversation_id": conversation_id,
            "trigger_message_id": trigger_message_id,
            "batch_hash": batch_hash,
            "reply_hash": reply_hash,
            "content": content,
            "part_index": part_index,
            "part_count": part_count,
            "prior_parts": prior_parts,
            "expected_inbox_id": expected_inbox_id,
            "expected_jid": expected_jid,
        }
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as control_client:
            authorization_result = await self._current_authorization_result(
                control_client=control_client,
                **authorization_kwargs,
            )
        if authorization_result is not None:
            return authorization_result

        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as final_client:
            authorization_result = await self._current_authorization_result(
                control_client=final_client,
                **authorization_kwargs,
            )
            if authorization_result is not None:
                return authorization_result
            if pre_send_authorizer is not None:
                authorized = await pre_send_authorizer()
                if authorized is not True:
                    return {
                        "status": "blocked",
                        "reason": "pre_send_authorization_denied",
                    }
                authorization_result = await self._current_authorization_result(
                    control_client=final_client,
                    **authorization_kwargs,
                )
                if authorization_result is not None:
                    return authorization_result
            if not self._claim_reply_delivery(
                reply_dir_fd=reply_dir_fd,
                batch_hash=batch_hash,
                reply_hash=reply_hash,
                part_count=part_count,
            ):
                raise ChatwootReplyDeliveryUnknownError("reply_delivery_unknown")
            marker_attributes: dict[str, object] = {
                "appointment_setter_reply_hash": reply_hash,
            }
            if part_count > 1:
                marker_attributes.update(
                    {
                        "appointment_setter_reply_batch_hash": batch_hash,
                        "appointment_setter_reply_part_index": part_index,
                        "appointment_setter_reply_part_count": part_count,
                    }
                )
            if agent_decision is not None:
                marker_attributes["appointment_setter_decision"] = agent_decision
            if agent_reason_code is not None:
                marker_attributes["appointment_setter_reason_code"] = (
                    agent_reason_code
                )
            message_body: dict[str, object] = {
                "content": content,
                "message_type": "outgoing",
                "private": False,
                "content_type": "text",
                "content_attributes": marker_attributes,
            }
            if template_params is not None:
                message_body["template_params"] = template_params
            response = await final_client.post(
                messages_path,
                headers={"api_access_token": agent_bot_access_token},
                json=message_body,
            )
            response.raise_for_status()
        try:
            message = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        sender = message.get("sender") if isinstance(message, dict) else None
        message_id = message.get("id") if isinstance(message, dict) else None
        attributes = (
            message.get("content_attributes") if isinstance(message, dict) else None
        )
        if (
            not isinstance(message_id, int)
            or isinstance(message_id, bool)
            or message.get("conversation_id") != conversation_id
            or message.get("message_type") != 1
            or message.get("private") is not False
            or message.get("content") != content
            or not isinstance(attributes, dict)
            or attributes.get("appointment_setter_reply_hash") != reply_hash
            or (
                part_count > 1
                and (
                    attributes.get("appointment_setter_reply_batch_hash")
                    != batch_hash
                    or attributes.get("appointment_setter_reply_part_index")
                    != part_index
                    or attributes.get("appointment_setter_reply_part_count")
                    != part_count
                )
            )
            or not isinstance(sender, dict)
            or sender.get("type") != "agent_bot"
            or sender.get("id") != self._agent_bot_id
        ):
            raise ChatwootProtocolError("invalid_agent_bot_message")
        return {"status": "sent", "message_id": message_id}

    async def _current_authorization_result(
        self,
        *,
        control_client: httpx.AsyncClient,
        conversation_path: str,
        labels_path: str,
        conversation_id: int,
        trigger_message_id: int,
        batch_hash: str,
        reply_hash: str,
        content: str,
        part_index: int,
        part_count: int,
        prior_parts: tuple[str, ...],
        expected_inbox_id: int | None,
        expected_jid: str | None,
    ) -> dict[str, object] | None:
        conversation_response = await control_client.get(conversation_path)
        conversation_response.raise_for_status()
        if expected_inbox_id is not None:
            block_reason = self._conversation_reply_block_reason(
                conversation_response,
                conversation_id=conversation_id,
                expected_inbox_id=expected_inbox_id,
            )
            if block_reason is not None:
                return {"status": "blocked", "reason": block_reason}
        if not self._is_authorized_conversation(
            conversation_response,
            conversation_id=conversation_id,
            expected_jid=expected_jid,
        ):
            return {"status": "blocked", "reason": "jid_not_authorized"}
        if self._conversation_has_assignee(
            conversation_response,
            conversation_id=conversation_id,
        ):
            return {"status": "blocked", "reason": "human_assignee_present"}

        labels_response = await control_client.get(labels_path)
        labels_response.raise_for_status()
        if "automation_paused" in self._parse_labels(labels_response):
            return {"status": "blocked", "reason": "automation_paused"}

        messages = await self.get_conversation_messages(
            conversation_id=conversation_id,
            limit=2000,
            required_message_ids=(trigger_message_id,),
        )
        trigger_index = next(
            (
                index
                for index, message in enumerate(messages)
                if message.get("id") == trigger_message_id
            ),
            None,
        )
        if trigger_index is None:
            raise ChatwootProtocolError("trigger_message_not_found")
        trigger_message = messages[trigger_index]
        trigger_sender = trigger_message.get("sender")
        trigger_content = trigger_message.get("content")
        trigger_has_text = isinstance(trigger_content, str) and bool(
            trigger_content.strip()
        )
        # Una nota de voz llega sin texto y con un adjunto de audio: el agente la
        # leyo transcripta, asi que su respuesta tambien sale. Con el texto como
        # unica condicion se descartaba sin log (ATT1, conv 1, 05/10/2026).
        if not (
            trigger_message.get("private") is False
            and trigger_message.get("message_type") == 0
            and isinstance(trigger_sender, dict)
            and trigger_sender.get("type") == "contact"
            and (
                trigger_has_text
                or needs_audio_transcription(trigger_message)
                # E-315: el agente leyo el adjunto como texto de sistema, o es
                # el aviso de la derivacion del segundo. Solo con el flag.
                or (
                    self._accept_attachment_without_text
                    and attachment_without_text_kinds(trigger_message) is not None
                )
            )
        ):
            return {"status": "blocked", "reason": "invalid_trigger_message"}

        for message in messages:
            attributes = message.get("content_attributes")
            sender = message.get("sender")
            if (
                isinstance(attributes, dict)
                and attributes.get("appointment_setter_reply_hash") == reply_hash
                and isinstance(sender, dict)
                and sender.get("type") == "agent_bot"
                and sender.get("id") == self._agent_bot_id
            ):
                message_id = message.get("id")
                if not (
                    isinstance(message_id, int)
                    and not isinstance(message_id, bool)
                    and message.get("conversation_id") == conversation_id
                    and message.get("message_type") == 1
                    and message.get("private") is False
                    and message.get("content") == content
                    and (
                        part_count == 1
                        or (
                            attributes.get("appointment_setter_reply_batch_hash")
                            == batch_hash
                            and attributes.get("appointment_setter_reply_part_index")
                            == part_index
                            and attributes.get("appointment_setter_reply_part_count")
                            == part_count
                        )
                    )
                ):
                    raise ChatwootProtocolError("invalid_agent_bot_message")
                return {"status": "duplicate", "message_id": message_id}

        prior_indices: list[int] = []
        for message in messages[trigger_index + 1 :]:
            if message.get("private") is not False:
                continue
            message_type = message.get("message_type")
            if type(message_type) is not int or message_type not in {0, 1, 2}:
                return {"status": "blocked", "reason": "conversation_advanced"}
            if message_type == 2:
                continue
            attributes = message.get("content_attributes")
            sender = message.get("sender")
            # E-380: sin el flag, un adjunto sin texto de la persona no tiene
            # turno propio. Si frenara esta respuesta, nadie la contestaria.
            if (
                not self._accept_attachment_without_text
                and message_type == 0
                and isinstance(sender, dict)
                and sender.get("type") == "contact"
                and attachment_without_text_kinds(message) is not None
            ):
                continue
            prior_index = (
                attributes.get("appointment_setter_reply_part_index")
                if isinstance(attributes, dict)
                else None
            )
            if (
                part_count > 1
                and isinstance(sender, dict)
                and sender.get("type") == "agent_bot"
                and sender.get("id") == self._agent_bot_id
                and isinstance(attributes, dict)
                and attributes.get("appointment_setter_reply_batch_hash")
                == batch_hash
                and attributes.get("appointment_setter_reply_part_count")
                == part_count
                and isinstance(prior_index, int)
                and not isinstance(prior_index, bool)
                and 1 <= prior_index < part_index
            ):
                expected_hash = hashlib.sha256(
                    f"{batch_hash}:{prior_index}:{part_count}".encode("utf-8")
                ).hexdigest()
                if not (
                    attributes.get("appointment_setter_reply_hash") == expected_hash
                    and message.get("conversation_id") == conversation_id
                    and message.get("message_type") == 1
                    and message.get("content") == prior_parts[prior_index - 1]
                ):
                    raise ChatwootProtocolError("invalid_agent_bot_message")
                prior_indices.append(prior_index)
                continue
            if (
                message_type == 1
                and isinstance(sender, dict)
                and sender.get("type") != "agent_bot"
            ):
                return {"status": "blocked", "reason": "human_intervention"}
            return {"status": "blocked", "reason": "conversation_advanced"}
        if prior_indices != list(range(1, part_index)):
            return {"status": "blocked", "reason": "reply_sequence_incomplete"}
        return None

    @staticmethod
    def _conversation_reply_block_reason(
        response: httpx.Response,
        *,
        conversation_id: int,
        expected_inbox_id: int,
    ) -> str | None:
        if (
            not isinstance(expected_inbox_id, int)
            or isinstance(expected_inbox_id, bool)
            or expected_inbox_id <= 0
        ):
            raise ChatwootProtocolError("invalid_expected_inbox_id")
        try:
            conversation = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        if not isinstance(conversation, dict) or conversation.get("id") != conversation_id:
            raise ChatwootProtocolError("invalid_conversation_payload")
        if conversation.get("inbox_id") != expected_inbox_id:
            return "conversation_scope_changed"
        if conversation.get("status") != "open":
            return "conversation_not_open"
        if conversation.get("can_reply") is not True:
            return "conversation_not_replyable"
        meta = conversation.get("meta")
        sender = meta.get("sender") if isinstance(meta, dict) else None
        if not isinstance(sender, dict):
            raise ChatwootProtocolError("invalid_conversation_payload")
        if sender.get("blocked") is not False:
            return "contact_blocked"
        return None

    @staticmethod
    def _conversation_has_assignee(
        response: httpx.Response,
        *,
        conversation_id: int,
    ) -> bool:
        try:
            conversation = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        if not isinstance(conversation, dict) or conversation.get("id") != conversation_id:
            raise ChatwootProtocolError("invalid_conversation_payload")
        meta = conversation.get("meta")
        if not isinstance(meta, dict):
            raise ChatwootProtocolError("invalid_conversation_payload")
        return meta.get("assignee") is not None

    def _is_authorized_conversation(
        self,
        response: httpx.Response,
        *,
        conversation_id: int,
        expected_jid: str | None = None,
    ) -> bool:
        try:
            conversation = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        if not isinstance(conversation, dict) or conversation.get("id") != conversation_id:
            raise ChatwootProtocolError("invalid_conversation_payload")
        meta = conversation.get("meta")
        sender = meta.get("sender") if isinstance(meta, dict) else None
        contact_inbox_value = conversation.get("contact_inbox")
        if not isinstance(sender, dict):
            return False
        if contact_inbox_value is None:
            contact_inbox: dict[str, object] = {}
        elif isinstance(contact_inbox_value, dict):
            contact_inbox = contact_inbox_value
        else:
            return False
        identifier_present = (
            "identifier" in sender and sender.get("identifier") is not None
        )
        source_present = (
            "source_id" in contact_inbox
            and contact_inbox.get("source_id") is not None
        )
        using_phone_fallback = not identifier_present and not source_present
        identifier = (
            sender.get("identifier")
            if identifier_present
            else contact_inbox.get("source_id")
            if source_present
            else sender.get("phone_number")
        )
        allowed_jid = expected_jid or self._allowed_jid
        if using_phone_fallback:
            return matches_allowed_whatsapp_phone(
                identifier,
                allowed_jid=allowed_jid,
            )
        return matches_allowed_whatsapp_identity(
            identifier,
            allowed_jid=allowed_jid,
        )

    async def validate_conversation_authority(
        self,
        *,
        conversation_id: int,
        expected_inbox_id: int,
        expected_jid: str | None = None,
    ) -> None:
        """Fail closed unless Chatwoot confirms the configured inbox and JID."""
        if conversation_id <= 0 or expected_inbox_id <= 0:
            raise ValueError("conversation and inbox IDs must be positive")
        path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/conversations/{conversation_id}"
        )
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.get(path)
            response.raise_for_status()
        try:
            conversation = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        if (
            not isinstance(conversation, dict)
            or conversation.get("id") != conversation_id
            or conversation.get("inbox_id") != expected_inbox_id
        ):
            raise ChatwootProtocolError("invalid_conversation_authority")
        if not self._is_authorized_conversation(
            response,
            conversation_id=conversation_id,
            expected_jid=expected_jid,
        ):
            raise ChatwootProtocolError("conversation_identity_mismatch")

    async def _get_handoff_conversation(
        self,
        *,
        conversation_id: int,
        expected_inbox_id: int,
        expected_jid: str | None = None,
    ) -> dict[str, object]:
        if conversation_id <= 0 or expected_inbox_id <= 0:
            raise ValueError("conversation and inbox IDs must be positive")
        path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/conversations/{conversation_id}"
        )
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.get(path)
            response.raise_for_status()
        try:
            conversation = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        if (
            not isinstance(conversation, dict)
            or conversation.get("id") != conversation_id
            or conversation.get("inbox_id") != expected_inbox_id
        ):
            raise ChatwootProtocolError("invalid_conversation_authority")
        if not self._is_authorized_conversation(
            response,
            conversation_id=conversation_id,
            expected_jid=expected_jid,
        ):
            raise ChatwootProtocolError("conversation_identity_mismatch")
        return conversation

    @staticmethod
    def _handoff_assignment_state(
        conversation: dict[str, object], *, expected_team_id: int
    ) -> str:
        meta = conversation.get("meta")
        if not isinstance(meta, dict):
            raise ChatwootProtocolError("invalid_handoff_assignment_payload")
        assignee = meta.get("assignee")
        team = meta.get("team")
        if assignee is not None:
            assignee_id = assignee.get("id") if isinstance(assignee, dict) else None
            if (
                not isinstance(assignee_id, int)
                or isinstance(assignee_id, bool)
                or assignee_id <= 0
            ):
                raise ChatwootProtocolError("invalid_handoff_assignee")
            assignee_type = meta.get("assignee_type")
            if assignee_type == "User":
                return "existing_human"
            if assignee_type != "AgentBot":
                raise ChatwootProtocolError("invalid_handoff_assignee_type")
        if team is None:
            return "unassigned"
        team_id = team.get("id") if isinstance(team, dict) else None
        if (
            not isinstance(team_id, int)
            or isinstance(team_id, bool)
            or team_id <= 0
        ):
            raise ChatwootProtocolError("invalid_handoff_team")
        if team_id == expected_team_id:
            return "expected_team"
        raise ChatwootAssignmentConflictError("unexpected_team")

    async def ensure_handoff_assignment(
        self,
        *,
        conversation_id: int,
        expected_inbox_id: int,
        expected_team_id: int,
        expected_jid: str | None = None,
    ) -> str:
        """Assign the expected team only when no person or team owns the case."""
        if expected_team_id <= 0:
            raise ValueError("expected team ID must be positive")
        conversation = await self._get_handoff_conversation(
            conversation_id=conversation_id,
            expected_inbox_id=expected_inbox_id,
            expected_jid=expected_jid,
        )
        state = self._handoff_assignment_state(
            conversation, expected_team_id=expected_team_id
        )
        if state == "existing_human":
            return state
        if state == "expected_team":
            return state

        path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/conversations/{conversation_id}/assignments"
        )
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.post(path, json={"team_id": expected_team_id})
            response.raise_for_status()

        for attempt in range(self._confirmation_attempts):
            confirmed = await self._get_handoff_conversation(
                conversation_id=conversation_id,
                expected_inbox_id=expected_inbox_id,
                expected_jid=expected_jid,
            )
            state = self._handoff_assignment_state(
                confirmed, expected_team_id=expected_team_id
            )
            if state in {"existing_human", "expected_team"}:
                return "team_assigned"
            if attempt + 1 < self._confirmation_attempts:
                await asyncio.sleep(self._confirmation_delay_seconds)
        raise ChatwootProtocolError("handoff_assignment_not_confirmed")

    async def _get_conversation_in_inbox(
        self, *, conversation_id: int, expected_inbox_id: int
    ) -> dict[str, object]:
        """The conversation show, only when it belongs to the expected inbox."""
        if conversation_id <= 0 or expected_inbox_id <= 0:
            raise ValueError("conversation and inbox IDs must be positive")
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.get(
                f"/api/v1/accounts/{self._account_id}/conversations/{conversation_id}"
            )
            response.raise_for_status()
        try:
            conversation = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        if (
            not isinstance(conversation, dict)
            or conversation.get("id") != conversation_id
            or conversation.get("inbox_id") != expected_inbox_id
        ):
            raise ChatwootProtocolError("invalid_conversation_authority")
        return conversation

    async def pause_purchased_conversation(
        self,
        *,
        conversation_id: int,
        expected_inbox_id: int,
        team_id: int | None,
    ) -> str:
        """Pause the agent in a buyer's conversation and hand it to the team (E-100).

        The conversation comes from the base, which matched it to the buyer
        (``read_purchase_agent_pause_conversations_v1``); here only the inbox
        is checked, like ``ensure_marked_private_note``. First the
        ``automation_paused`` label (the pause macro, confirmed by reading),
        which blocks every send of the agent; then, with a team, the team
        assignment when nobody owns the conversation. A person or the team
        already there are left as they are; another team raises
        ``ChatwootAssignmentConflictError`` after the label is on.

        Returns ``team_assigned``, ``existing_human``, ``expected_team`` or
        ``no_team``.
        """
        await self._get_conversation_in_inbox(
            conversation_id=conversation_id, expected_inbox_id=expected_inbox_id
        )
        await self.ensure_conversation_label(
            conversation_id=conversation_id, label="automation_paused"
        )
        if team_id is None:
            return "no_team"
        if team_id <= 0:
            raise ValueError("team ID must be positive")
        conversation = await self._get_conversation_in_inbox(
            conversation_id=conversation_id, expected_inbox_id=expected_inbox_id
        )
        state = self._handoff_assignment_state(conversation, expected_team_id=team_id)
        if state != "unassigned":
            return state
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.post(
                f"/api/v1/accounts/{self._account_id}"
                f"/conversations/{conversation_id}/assignments",
                json={"team_id": team_id},
            )
            response.raise_for_status()
        for attempt in range(self._confirmation_attempts):
            confirmed = await self._get_conversation_in_inbox(
                conversation_id=conversation_id, expected_inbox_id=expected_inbox_id
            )
            state = self._handoff_assignment_state(confirmed, expected_team_id=team_id)
            if state in {"existing_human", "expected_team"}:
                return "team_assigned"
            if attempt + 1 < self._confirmation_attempts:
                await asyncio.sleep(self._confirmation_delay_seconds)
        raise ChatwootProtocolError("purchase_pause_assignment_not_confirmed")

    async def ensure_private_handoff_note(
        self,
        *,
        conversation_id: int,
        expected_inbox_id: int,
        expected_jid: str | None = None,
        note_body: str,
        idempotency_marker: str,
        create_if_missing: bool,
    ) -> bool:
        """Find or create exactly one private note identified by a stable marker."""
        if not note_body.strip() or len(note_body) > 1800:
            raise ValueError("private note body must contain 1 to 1800 characters")
        if (
            not idempotency_marker.startswith("[supportmagician-handoff:")
            or not idempotency_marker.endswith("]")
            or len(idempotency_marker) > 300
        ):
            raise ValueError("invalid handoff idempotency marker")
        await self._get_handoff_conversation(
            conversation_id=conversation_id,
            expected_inbox_id=expected_inbox_id,
            expected_jid=expected_jid,
        )
        messages = await self.get_conversation_messages(
            conversation_id=conversation_id,
            limit=2000,
            require_history_boundary=True,
        )
        marker_count = 0
        for message in messages:
            content = message.get("content")
            if not isinstance(content, str) or idempotency_marker not in content:
                continue
            if message.get("private") is not True or message.get("message_type") != 1:
                raise ChatwootHandoffConflictError(
                    "handoff_marker_on_non_private_message"
                )
            marker_count += 1
        if marker_count > 1:
            raise ChatwootHandoffConflictError(
                "duplicate_handoff_private_note_marker"
            )
        if marker_count == 1:
            return True
        if not create_if_missing:
            return False

        content = f"{note_body.rstrip()}\n\n{idempotency_marker}"
        if len(content) > 2200:
            raise ValueError("private handoff note is too long")
        path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/conversations/{conversation_id}/messages"
        )
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url,
                headers={"api_access_token": self._access_token},
                transport=self._transport,
                timeout=15,
            ) as client:
                response = await client.post(
                    path,
                    json={
                        "content": content,
                        "message_type": "outgoing",
                        "private": True,
                    },
                )
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ChatwootHandoffDeliveryUnknownError(
                "private_note_delivery_unknown"
            ) from exc
        try:
            created = response.json()
        except ValueError as exc:
            raise ChatwootHandoffDeliveryUnknownError(
                "private_note_invalid_response"
            ) from exc
        if (
            not isinstance(created, dict)
            or not isinstance(created.get("id"), int)
            or created.get("conversation_id") != conversation_id
            or created.get("private") is not True
            or created.get("message_type") != 1
            or created.get("content") != content
        ):
            raise ChatwootHandoffDeliveryUnknownError(
                "private_note_unconfirmed_response"
            )
        return True

    async def ensure_marked_private_note(
        self,
        *,
        conversation_id: int,
        expected_inbox_id: int,
        note_body: str,
        idempotency_marker: str,
    ) -> bool:
        """Find or create one private note with a stable marker (flow-engine-v2).

        The note of a native flow step (``etiquetar: cliente``): the same
        marker never writes a second note, so a retried step is a no-op.
        Returns True when the note exists after the call. A marker on a public
        message, or twice, is a conflict; a POST that may have landed is
        ``ChatwootHandoffDeliveryUnknownError``.
        """
        if not note_body.strip() or len(note_body) > 1800:
            raise ValueError("private note body must contain 1 to 1800 characters")
        if (
            # La nota de un paso nativo, la del link al derivar (F-034, D8) o
            # la de la compra que pausa al agente (E-100), o la del link que
            # no salio por la guarda de precio (E-564, price-guard-v1 §4), o la
            # de lo que dice Hotmart del acceso al derivar (G1-10b).
            not idempotency_marker.startswith(
                (
                    "[supportmagician-flujo:",
                    "[supportmagician-derivacion-link:",
                    "[supportmagician-compra-pausa:",
                    "[supportmagician-guarda-precio:",
                    "[supportmagician-derivacion-acceso:",
                )
            )
            or not idempotency_marker.endswith("]")
            or len(idempotency_marker) > 300
        ):
            raise ValueError("invalid flow note idempotency marker")
        if conversation_id <= 0 or expected_inbox_id <= 0:
            raise ValueError("conversation and inbox IDs must be positive")
        # La conversacion es la que acaba de aceptar la plantilla del paso: se
        # verifica que exista y sea del inbox, sin volver a mirar la identidad
        # (el envio ya la verifico contra el telefono del caso).
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.get(
                f"/api/v1/accounts/{self._account_id}/conversations/{conversation_id}"
            )
            response.raise_for_status()
        try:
            conversation = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        if (
            not isinstance(conversation, dict)
            or conversation.get("id") != conversation_id
            or conversation.get("inbox_id") != expected_inbox_id
        ):
            raise ChatwootProtocolError("invalid_conversation_authority")
        messages = await self.get_conversation_messages(
            conversation_id=conversation_id,
            limit=2000,
            require_history_boundary=True,
        )
        marker_count = 0
        for message in messages:
            content = message.get("content")
            if not isinstance(content, str) or idempotency_marker not in content:
                continue
            if message.get("private") is not True or message.get("message_type") != 1:
                raise ChatwootHandoffConflictError("flow_marker_on_non_private_message")
            marker_count += 1
        if marker_count > 1:
            raise ChatwootHandoffConflictError("duplicate_flow_private_note_marker")
        if marker_count == 1:
            return True
        content = f"{note_body.rstrip()}\n\n{idempotency_marker}"
        path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/conversations/{conversation_id}/messages"
        )
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url,
                headers={"api_access_token": self._access_token},
                transport=self._transport,
                timeout=15,
            ) as client:
                response = await client.post(
                    path,
                    json={"content": content, "message_type": "outgoing", "private": True},
                )
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ChatwootHandoffDeliveryUnknownError(
                "flow_private_note_delivery_unknown"
            ) from exc
        try:
            created = response.json()
        except ValueError as exc:
            raise ChatwootHandoffDeliveryUnknownError(
                "flow_private_note_invalid_response"
            ) from exc
        if (
            not isinstance(created, dict)
            or not isinstance(created.get("id"), int)
            or created.get("conversation_id") != conversation_id
            or created.get("private") is not True
            or created.get("content") != content
        ):
            raise ChatwootHandoffDeliveryUnknownError(
                "flow_private_note_unconfirmed_response"
            )
        return True

    async def get_conversation_messages(
        self,
        *,
        conversation_id: int,
        limit: int = 20,
        required_message_ids: tuple[int, ...] = (),
        require_history_boundary: bool = False,
    ) -> list[dict[str, object]]:
        """Read a bounded canonical conversation history from Chatwoot."""
        if limit <= 0:
            raise ValueError("limit must be positive")
        path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/conversations/{conversation_id}/messages"
        )
        collected: dict[int, dict[str, object]] = {}
        required_ids = set(required_message_ids)
        before: int | None = None
        max_pages = 100
        reached_history_boundary = False
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            for _ in range(max_pages):
                params = {"before": before} if before is not None else None
                response = await client.get(path, params=params)
                response.raise_for_status()
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise ChatwootProtocolError("invalid_json") from exc
                messages = (
                    payload.get("payload") if isinstance(payload, dict) else None
                )
                if not isinstance(messages, list) or not all(
                    isinstance(message, dict) for message in messages
                ):
                    raise ChatwootProtocolError("invalid_messages_payload")
                if not messages:
                    reached_history_boundary = True
                    break
                page_ids: list[int] = []
                for message in messages:
                    message_id = message.get("id")
                    if not isinstance(message_id, int) or isinstance(message_id, bool):
                        raise ChatwootProtocolError("invalid_message_id")
                    page_ids.append(message_id)
                    collected[message_id] = message
                if len(messages) < 20:
                    reached_history_boundary = True
                    break
                if len(collected) >= limit and required_ids.issubset(collected):
                    break
                next_before = min(page_ids)
                if before is not None and next_before >= before:
                    raise ChatwootProtocolError("messages_cursor_did_not_advance")
                before = next_before
        missing_required_ids = required_ids.difference(collected)
        if require_history_boundary and not reached_history_boundary:
            raise ChatwootHistoryScanLimitError("history_boundary_beyond_scan_limit")
        if not reached_history_boundary and (
            missing_required_ids or len(collected) < limit
        ):
            raise ChatwootHistoryScanLimitError("required_messages_beyond_scan_limit")
        ordered_ids = sorted(collected)
        selected_ids = set(ordered_ids[-limit:]) | required_ids.intersection(collected)
        return [collected[message_id] for message_id in sorted(selected_ids)]

    async def ensure_conversation_label(
        self,
        *,
        conversation_id: int,
        label: str,
        expected_inbox_id: int | None = None,
        expected_jid: str | None = None,
    ) -> bool:
        """Ensure a label exists, returning whether Chatwoot was changed."""
        if expected_jid is not None:
            if expected_inbox_id is None:
                raise ValueError("expected inbox is required with expected JID")
            await self.validate_conversation_authority(
                conversation_id=conversation_id,
                expected_inbox_id=expected_inbox_id,
                expected_jid=expected_jid,
            )
        path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/conversations/{conversation_id}/labels"
        )
        headers = {"api_access_token": self._access_token}
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers=headers,
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.get(path)
            response.raise_for_status()
            labels = self._parse_labels(response)
            if label in labels:
                return False

            if self._pause_macro_id is None:
                raise ChatwootProtocolError("pause_macro_not_configured")
            macro_path = (
                f"/api/v1/accounts/{self._account_id}"
                f"/macros/{self._pause_macro_id}/execute"
            )
            response = await client.post(
                macro_path,
                json={"conversation_ids": [conversation_id]},
            )
            response.raise_for_status()

            for _ in range(self._confirmation_attempts):
                if self._confirmation_delay_seconds > 0:
                    await asyncio.sleep(self._confirmation_delay_seconds)
                response = await client.get(path)
                response.raise_for_status()
                if label in self._parse_labels(response):
                    return True

            raise ChatwootProtocolError("macro_label_not_confirmed")

    async def clear_conversation_label(
        self,
        *,
        conversation_id: int,
        label: str,
        expected_inbox_id: int | None = None,
        expected_jid: str | None = None,
    ) -> bool:
        """Remove a label, returning whether Chatwoot was changed.

        Simetrica de ``ensure_conversation_label``: la etiqueta se saca
        ejecutando el macro de reanudacion y despues se confirma leyendo, porque
        Chatwoot aplica los macros de forma asincrona.
        """
        if expected_jid is not None:
            if expected_inbox_id is None:
                raise ValueError("expected inbox is required with expected JID")
            await self.validate_conversation_authority(
                conversation_id=conversation_id,
                expected_inbox_id=expected_inbox_id,
                expected_jid=expected_jid,
            )
        path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/conversations/{conversation_id}/labels"
        )
        headers = {"api_access_token": self._access_token}
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers=headers,
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.get(path)
            response.raise_for_status()
            if label not in self._parse_labels(response):
                return False

            if self._resume_macro_id is None:
                raise ChatwootProtocolError("resume_macro_not_configured")
            macro_path = (
                f"/api/v1/accounts/{self._account_id}"
                f"/macros/{self._resume_macro_id}/execute"
            )
            response = await client.post(
                macro_path,
                json={"conversation_ids": [conversation_id]},
            )
            response.raise_for_status()

            for _ in range(self._confirmation_attempts):
                if self._confirmation_delay_seconds > 0:
                    await asyncio.sleep(self._confirmation_delay_seconds)
                response = await client.get(path)
                response.raise_for_status()
                if label not in self._parse_labels(response):
                    return True

            raise ChatwootProtocolError("macro_label_not_cleared")

    async def apply_opt_out_macro(
        self,
        *,
        conversation_id: int,
        expected_account_id: int,
        expected_inbox_id: int,
        expected_jid: str,
    ) -> None:
        """Apply and verify the dedicated durable opt-out projection macro."""
        if self._opt_out_macro_id is None:
            raise ChatwootProtocolError("opt_out_macro_not_configured")
        if expected_account_id != self._account_id:
            raise ChatwootProtocolError("invalid_conversation_authority")
        await self.validate_conversation_authority(
            conversation_id=conversation_id,
            expected_inbox_id=expected_inbox_id,
            expected_jid=expected_jid,
        )
        labels_path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/conversations/{conversation_id}/labels"
        )
        macro_path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/macros/{self._opt_out_macro_id}/execute"
        )
        headers = {"api_access_token": self._access_token}
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers=headers,
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.get(labels_path)
            response.raise_for_status()
            if {
                "automation_opted_out",
                "automation_paused",
            }.issubset(self._parse_labels(response)):
                return
            response = await client.post(
                macro_path,
                json={"conversation_ids": [conversation_id]},
            )
            response.raise_for_status()
            for _ in range(self._confirmation_attempts):
                if self._confirmation_delay_seconds > 0:
                    await asyncio.sleep(self._confirmation_delay_seconds)
                response = await client.get(labels_path)
                response.raise_for_status()
                labels = self._parse_labels(response)
                if {
                    "automation_opted_out",
                    "automation_paused",
                }.issubset(labels):
                    return
        raise ChatwootProtocolError("opt_out_macro_postconditions_not_confirmed")

    async def get_conversation_labels(self, *, conversation_id: int) -> list[str]:
        """Las etiquetas de una conversacion. Solo lee."""
        path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/conversations/{conversation_id}/labels"
        )
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.get(path)
            response.raise_for_status()
            return self._parse_labels(response)

    async def get_macro_actions(self, *, macro_id: int) -> list[dict[str, object]]:
        """Las acciones de un macro de la cuenta. Solo lee.

        Chatwoot responde ``{"payload": {..., "actions": [{"action_name": ...,
        "action_params": [...]}]}}`` (leido en el codigo de la instancia del VPS
        el 2026-10-16: ``macros/show.json.jbuilder`` y ``models/_macro``). Un
        macro de otra cuenta, o personal de otro usuario, da 404.
        """
        path = f"/api/v1/accounts/{self._account_id}/macros/{macro_id}"
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.get(path)
            response.raise_for_status()
            try:
                payload = response.json()
            except ValueError as exc:
                raise ChatwootProtocolError("invalid_json") from exc
        macro = payload.get("payload") if isinstance(payload, dict) else None
        actions = macro.get("actions") if isinstance(macro, dict) else None
        if not isinstance(actions, list) or not all(
            isinstance(action, dict) for action in actions
        ):
            raise ChatwootProtocolError("invalid_macro_payload")
        return actions

    async def list_macros(self) -> list[dict[str, object]]:
        """Los macros de la cuenta que ve la clave de control. Solo lee.

        ``{"payload": [{"id", "name", "visibility", "actions", ...}]}``.
        """
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.get(f"/api/v1/accounts/{self._account_id}/macros")
            response.raise_for_status()
            try:
                payload = response.json()
            except ValueError as exc:
                raise ChatwootProtocolError("invalid_json") from exc
        macros = payload.get("payload") if isinstance(payload, dict) else None
        if not isinstance(macros, list) or not all(isinstance(macro, dict) for macro in macros):
            raise ChatwootProtocolError("invalid_macro_payload")
        return macros

    async def execute_macro(self, *, macro_id: int, conversation_id: int) -> None:
        """Ejecuta un macro sobre una conversacion.

        Chatwoot lo encola en un job y responde 200 antes de aplicarlo: volver de
        aca no prueba que ya este aplicado.
        """
        path = f"/api/v1/accounts/{self._account_id}/macros/{macro_id}/execute"
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.post(
                path,
                json={"conversation_ids": [conversation_id]},
            )
            response.raise_for_status()

    @staticmethod
    def _parse_labels(response: httpx.Response) -> list[str]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        labels = payload.get("payload") if isinstance(payload, dict) else None
        if not isinstance(labels, list) or not all(
            isinstance(label, str) for label in labels
        ):
            raise ChatwootProtocolError("invalid_labels_payload")
        return labels

    @staticmethod
    def _parse_messages(response: httpx.Response) -> list[dict[str, object]]:
        try:
            payload = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        messages = payload.get("payload") if isinstance(payload, dict) else None
        if not isinstance(messages, list) or not all(
            isinstance(message, dict) for message in messages
        ):
            raise ChatwootProtocolError("invalid_messages_payload")
        return messages

    # ── Contact and conversation creation (recovery first-touch) ───

    async def find_contact_by_phone(
        self,
        *,
        inbox_id: int,
        phone_number: str,
    ) -> int | None:
        """Return one exact, unblocked contact linked to the target inbox."""
        binding = await self._find_contact_inbox_binding(
            inbox_id=inbox_id,
            phone_number=phone_number,
            require_source_id=False,
        )
        return binding[0] if binding is not None else None

    async def find_contact_inbox_by_phone(
        self,
        *,
        inbox_id: int,
        phone_number: str,
    ) -> tuple[int, str] | None:
        """Return the exact contact and its WABA inbox source identifier."""
        binding = await self._find_contact_inbox_binding(
            inbox_id=inbox_id,
            phone_number=phone_number,
            require_source_id=True,
        )
        if binding is None:
            return None
        contact_id, source_id = binding
        assert source_id is not None
        return contact_id, source_id

    async def _find_contact_inbox_binding(
        self,
        *,
        inbox_id: int,
        phone_number: str,
        require_source_id: bool,
    ) -> tuple[int, str | None] | None:
        if (
            not isinstance(inbox_id, int)
            or isinstance(inbox_id, bool)
            or inbox_id <= 0
        ):
            raise ChatwootProtocolError("invalid_inbox_id")
        path = f"/api/v1/accounts/{self._account_id}/contacts/search"
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.get(path, params={"q": phone_number})
            response.raise_for_status()
        try:
            body = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        if not isinstance(body, dict) or not isinstance(body.get("payload"), list):
            raise ChatwootProtocolError("invalid_contact_search_payload")

        exact_matches: dict[int, tuple[bool, bool, str | None]] = {}
        for contact in body["payload"]:
            if not isinstance(contact, dict):
                raise ChatwootProtocolError("invalid_contact_search_payload")
            contact_id = contact.get("id")
            candidate_phone = contact.get("phone_number")
            blocked = contact.get("blocked")
            contact_inboxes = contact.get("contact_inboxes")
            if (
                not isinstance(contact_id, int)
                or isinstance(contact_id, bool)
                or contact_id <= 0
                or not isinstance(candidate_phone, str)
                or not candidate_phone
                or not isinstance(blocked, bool)
                or not isinstance(contact_inboxes, list)
            ):
                raise ChatwootProtocolError("invalid_contact_search_result")
            linked_inbox_ids: set[int] = set()
            linked_source_ids: set[str] = set()
            for contact_inbox in contact_inboxes:
                inbox = (
                    contact_inbox.get("inbox")
                    if isinstance(contact_inbox, dict)
                    else None
                )
                linked_id = inbox.get("id") if isinstance(inbox, dict) else None
                if (
                    not isinstance(linked_id, int)
                    or isinstance(linked_id, bool)
                    or linked_id <= 0
                ):
                    raise ChatwootProtocolError("invalid_contact_search_result")
                linked_inbox_ids.add(linked_id)
                if linked_id == inbox_id:
                    source_id = contact_inbox.get("source_id")
                    if require_source_id and (
                        not isinstance(source_id, str) or not source_id.strip()
                    ):
                        raise ChatwootProtocolError("invalid_contact_inbox_source")
                    if isinstance(source_id, str) and source_id:
                        linked_source_ids.add(source_id)
            if len(linked_source_ids) > 1:
                raise ChatwootProtocolError("ambiguous_contact_inbox_source")
            linked_source_id = (
                next(iter(linked_source_ids)) if linked_source_ids else None
            )
            if candidate_phone != phone_number:
                continue
            previous_blocked, previous_linked, previous_source_id = exact_matches.get(
                contact_id, (False, False, None)
            )
            if (
                previous_source_id is not None
                and linked_source_id is not None
                and previous_source_id != linked_source_id
            ):
                raise ChatwootProtocolError("ambiguous_contact_inbox_source")
            exact_matches[contact_id] = (
                previous_blocked or blocked,
                previous_linked or inbox_id in linked_inbox_ids,
                previous_source_id or linked_source_id,
            )

        if len(exact_matches) > 1:
            raise ChatwootProtocolError("ambiguous_contact_match")
        if not exact_matches:
            return None
        contact_id, (blocked, linked_to_inbox, source_id) = next(
            iter(exact_matches.items())
        )
        if blocked:
            raise ChatwootProtocolError("contact_blocked")
        if not linked_to_inbox:
            raise ChatwootProtocolError("contact_not_linked_to_inbox")
        if require_source_id and source_id is None:
            raise ChatwootProtocolError("contact_inbox_source_missing")
        return contact_id, source_id

    async def create_contact(
        self,
        *,
        inbox_id: int,
        name: str | None,
        phone_number: str,
        email: str | None = None,
    ) -> int:
        """Create a contact in Chatwoot and return its numeric ID.

        ``phone_number`` must be in E.164 format (``+`` + DDI + number).
        """
        path = f"/api/v1/accounts/{self._account_id}/contacts"
        body_dict: dict[str, object] = {
            "inbox_id": inbox_id,
            "phone_number": phone_number,
            "blocked": False,
        }
        if name is not None:
            body_dict["name"] = name
        if email is not None:
            body_dict["email"] = email
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.post(path, json=body_dict)
            response.raise_for_status()
        try:
            payload = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        if not isinstance(payload, dict):
            raise ChatwootProtocolError("invalid_contact_payload")
        contact_id = payload.get("id")
        embedded = payload.get("payload")
        if not isinstance(contact_id, int) or isinstance(contact_id, bool):
            if isinstance(embedded, dict):
                nested_contact = embedded.get("contact")
                if isinstance(nested_contact, dict):
                    contact_id = nested_contact.get("id")
                else:
                    contact_id = embedded.get("id")
            elif (
                isinstance(embedded, list)
                and embedded
                and isinstance(embedded[0], dict)
            ):
                contact_id = embedded[0].get("id")
        if not isinstance(contact_id, int) or isinstance(contact_id, bool):
            raise ChatwootProtocolError("invalid_contact_id")
        return contact_id

    async def create_conversation(
        self,
        *,
        inbox_id: int,
        contact_id: int,
        source_id: str,
    ) -> int:
        """Create a conversation for a contact in an inbox.

        Returns the numeric conversation ID.
        """
        path = f"/api/v1/accounts/{self._account_id}/conversations"
        body: dict[str, object] = {
            "inbox_id": inbox_id,
            "contact_id": contact_id,
            "source_id": source_id,
        }
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.post(path, json=body)
            response.raise_for_status()
        try:
            payload = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        if not isinstance(payload, dict):
            raise ChatwootProtocolError("invalid_conversation_payload")
        conversation = payload
        conversation_id = conversation.get("id")
        if not isinstance(conversation_id, int) or isinstance(
            conversation_id, bool
        ):
            raise ChatwootProtocolError("invalid_conversation_id")
        return conversation_id

    async def list_contact_conversations(
        self,
        *,
        contact_id: int,
        inbox_id: int,
        messages_since_epoch: int | None = None,
        messages_limit: int = 20,
        on_truncated: Callable[[], None] | None = None,
    ) -> list[ContactConversation]:
        """Las conversaciones del contacto en el inbox. Solo lee.

        ``GET /contacts/{id}/conversations`` trae todas las del contacto, de
        cualquier inbox, con su estado, ``last_activity_at``, etiquetas y
        asignacion (``meta.assignee`` y ``meta.team`` aparecen solo cuando
        hay). Se quedan las del inbox, de la mas activa a la menos.

        Con ``messages_since_epoch``, a cada conversacion con actividad desde
        esa marca se le leen los ultimos ``messages_limit`` mensajes, como en
        el barrido de trabadas, para saber cuando escribio la persona por
        ultima vez. Un entrante dentro de la ventana mueve
        ``last_activity_at``, asi que una conversacion sin actividad desde la
        marca no puede tenerlo y no se lee.

        Falla cerrado (``ChatwootProtocolError``) ante un item mal formado, de
        otro contacto, o una lista que puede venir cortada. Con ``on_truncated``,
        quien llama sabe que decide con una parte: se lo avisa y devuelve lo que
        vino, las mas activas.
        """
        if (
            not isinstance(contact_id, int)
            or isinstance(contact_id, bool)
            or contact_id <= 0
            or not isinstance(inbox_id, int)
            or isinstance(inbox_id, bool)
            or inbox_id <= 0
            or (
                messages_since_epoch is not None
                and (
                    not isinstance(messages_since_epoch, int)
                    or isinstance(messages_since_epoch, bool)
                    or messages_since_epoch <= 0
                )
            )
            or not isinstance(messages_limit, int)
            or isinstance(messages_limit, bool)
            or messages_limit <= 0
        ):
            raise ValueError("invalid contact conversations read")
        path = (
            f"/api/v1/accounts/{self._account_id}/contacts/{contact_id}/conversations"
        )
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.get(path)
            response.raise_for_status()
        try:
            body = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        payload = body.get("payload") if isinstance(body, dict) else None
        if not isinstance(payload, list) or not all(
            isinstance(item, dict) for item in payload
        ):
            raise ChatwootProtocolError("invalid_contact_conversations_payload")
        if len(payload) >= _CONTACT_CONVERSATIONS_PAGE_LIMIT:
            if on_truncated is None:
                raise ChatwootProtocolError("contact_conversations_truncated")
            on_truncated()
        conversations: list[ContactConversation] = []
        seen: set[int] = set()
        for item in payload:
            conversation_id = item.get("id")
            if (
                not isinstance(conversation_id, int)
                or isinstance(conversation_id, bool)
                or conversation_id <= 0
                or conversation_id in seen
            ):
                raise ChatwootProtocolError("invalid_contact_conversation")
            seen.add(conversation_id)
            if item.get("inbox_id") != inbox_id:
                continue
            status = item.get("status")
            activity = item.get("last_activity_at")
            labels = item.get("labels")
            meta = item.get("meta")
            sender = meta.get("sender") if isinstance(meta, dict) else None
            if (
                status not in _CONVERSATION_STATUSES
                or not isinstance(activity, int)
                or isinstance(activity, bool)
                or activity <= 0
                or not isinstance(labels, list)
                or not all(isinstance(label, str) for label in labels)
                or not isinstance(meta, dict)
                or not isinstance(sender, dict)
            ):
                raise ChatwootProtocolError("invalid_contact_conversation")
            if sender.get("id") != contact_id:
                raise ChatwootProtocolError("contact_conversation_scope_mismatch")
            conversations.append(
                ContactConversation(
                    conversation_id=conversation_id,
                    status=str(status),
                    last_activity_at=activity,
                    labels=tuple(labels),
                    assignee_present=meta.get("assignee") is not None,
                    team_present=meta.get("team") is not None,
                    last_inbound_at=None,
                )
            )
        conversations.sort(
            key=lambda conversation: (
                conversation.last_activity_at,
                conversation.conversation_id,
            ),
            reverse=True,
        )
        if messages_since_epoch is None:
            return conversations
        read: list[ContactConversation] = []
        for conversation in conversations:
            if conversation.last_activity_at < messages_since_epoch:
                read.append(conversation)
                continue
            messages = await self.get_conversation_messages(
                conversation_id=conversation.conversation_id,
                limit=messages_limit,
            )
            read.append(
                ContactConversation(
                    conversation_id=conversation.conversation_id,
                    status=conversation.status,
                    last_activity_at=conversation.last_activity_at,
                    labels=conversation.labels,
                    assignee_present=conversation.assignee_present,
                    team_present=conversation.team_present,
                    last_inbound_at=_last_contact_inbound_at(
                        messages,
                        conversation_id=conversation.conversation_id,
                        contact_id=contact_id,
                    ),
                )
            )
        return read

    async def send_first_message(
        self,
        *,
        conversation_id: int,
        content: str,
        delivery_id: str,
        template_params: dict[str, object] | None = None,
        purchase_welcome: bool = False,
        retry_of_message_id: int | None = None,
    ) -> dict[str, object]:
        """Send the first outbound message to a conversation via AgentBot.

        Unlike ``send_agent_bot_reply``, this does not require a trigger
        message — it initiates the conversation.

        ``purchase_welcome`` (E-204): la bienvenida de un flujo nativo con
        ``entra.permiso: compra``. Suma ``flow_engine_purchase_welcome: true``
        a ``content_attributes``, junto a ``recovery_first_touch_hash``. La
        validacion de la respuesta sigue siendo la del hash.

        ``retry_of_message_id`` (E-284): el unico reintento de un primer
        contacto que Meta rechazo con 131049. Suma
        ``recovery_first_touch_retry_of`` (el id del mensaje rechazado) a
        ``content_attributes``: el registro de rechazos lo reconoce como
        reintento y nunca lo vuelve a reintentar. Sin el, el cuerpo es el de
        siempre.
        """
        if not isinstance(purchase_welcome, bool):
            raise ValueError("invalid purchase_welcome")
        if retry_of_message_id is not None and (
            not isinstance(retry_of_message_id, int)
            or isinstance(retry_of_message_id, bool)
            or retry_of_message_id <= 0
            or purchase_welcome
        ):
            raise ValueError("invalid retry_of_message_id")
        if (
            self._agent_bot_access_token is None
            or self._agent_bot_id is None
        ):
            raise ChatwootProtocolError("agent_bot_not_configured")
        self._check_template_brake(template_params)

        reply_hash = hashlib.sha256(
            f"first:{conversation_id}:{delivery_id}".encode("utf-8")
        ).hexdigest()
        messages_path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/conversations/{conversation_id}/messages"
        )
        body: dict[str, object] = {
            "content": content,
            "message_type": "outgoing",
            "private": False,
            "content_type": "text",
            "content_attributes": {
                "recovery_first_touch_hash": reply_hash,
                **({FLOW_ENGINE_PURCHASE_WELCOME_MARKER: True} if purchase_welcome else {}),
                **(
                    {FIRST_TOUCH_RETRY_MARKER: retry_of_message_id}
                    if retry_of_message_id is not None
                    else {}
                ),
            },
        }
        if template_params is not None:
            body["template_params"] = template_params
        async with httpx.AsyncClient(
            base_url=self._base_url,
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.post(
                messages_path,
                headers={"api_access_token": self._agent_bot_access_token},
                json=body,
            )
            response.raise_for_status()
        try:
            message = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        if not isinstance(message, dict):
            raise ChatwootProtocolError("invalid_message_payload")
        message_id = message.get("id")
        attributes = message.get("content_attributes")
        if (
            not isinstance(message_id, int)
            or isinstance(message_id, bool)
            or message_id <= 0
            or message.get("conversation_id") != conversation_id
            or message.get("message_type") != 1
            or message.get("private") is not False
            or message.get("content") != content
            or not isinstance(attributes, dict)
            or attributes.get("recovery_first_touch_hash") != reply_hash
        ):
            raise ChatwootProtocolError("invalid_sent_message")
        return {"status": "sent", "message_id": message_id}

    async def send_followup_message(
        self,
        *,
        conversation_id: int,
        content: str,
        delivery_id: str,
        template_params: dict[str, object] | None = None,
    ) -> dict[str, object]:
        """Send one durable follow-up into an existing conversation."""
        if self._agent_bot_access_token is None or self._agent_bot_id is None:
            raise ChatwootProtocolError("agent_bot_not_configured")
        if (
            not isinstance(conversation_id, int)
            or isinstance(conversation_id, bool)
            or conversation_id <= 0
        ):
            raise ChatwootProtocolError("invalid_conversation_id")

        self._check_template_brake(template_params)
        followup_hash = hashlib.sha256(
            f"followup:{delivery_id}".encode("utf-8")
        ).hexdigest()
        messages_path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/conversations/{conversation_id}/messages"
        )
        body: dict[str, object] = {
            "content": content,
            "message_type": "outgoing",
            "private": False,
            "content_type": "text",
            "content_attributes": {
                "recovery_followup_hash": followup_hash,
            },
        }
        if template_params is not None:
            body["template_params"] = template_params
        async with httpx.AsyncClient(
            base_url=self._base_url,
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.post(
                messages_path,
                headers={"api_access_token": self._agent_bot_access_token},
                json=body,
            )
            response.raise_for_status()
        try:
            message = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        if not isinstance(message, dict):
            raise ChatwootProtocolError("invalid_message_payload")
        message_id = message.get("id")
        attributes = message.get("content_attributes")
        sender = message.get("sender")
        sender_id = sender.get("id") if isinstance(sender, dict) else None
        if (
            not isinstance(message_id, int)
            or isinstance(message_id, bool)
            or message_id <= 0
            or message.get("conversation_id") != conversation_id
            or message.get("message_type") != 1
            or message.get("private") is not False
            or message.get("content") != content
            or not isinstance(attributes, dict)
            or attributes.get("recovery_followup_hash") != followup_hash
            or not isinstance(sender, dict)
            or sender.get("type") != "agent_bot"
            or not isinstance(sender_id, int)
            or isinstance(sender_id, bool)
            or sender_id != self._agent_bot_id
        ):
            raise ChatwootProtocolError("invalid_sent_message")
        return {"status": "sent", "message_id": message_id}

    async def get_inbox(self, *, inbox_id: int) -> dict[str, object]:
        """Leer un inbox canonico, con su catalogo de plantillas aprobadas.

        El barredor de reactivacion lo consulta en cada barrido a proposito: si
        Meta da de baja o pausa la plantilla, el catalogo lo refleja y el envio
        se corta, en vez de seguir produciendo mensajes rechazados contra una
        plantilla que el bridge cree vigente porque esta en una variable de
        entorno.
        """
        if (
            not isinstance(inbox_id, int)
            or isinstance(inbox_id, bool)
            or inbox_id <= 0
        ):
            raise ValueError("invalid inbox id")
        path = f"/api/v1/accounts/{self._account_id}/inboxes/{inbox_id}"
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.get(path)
            response.raise_for_status()
        try:
            payload = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        if not isinstance(payload, dict) or payload.get("id") != inbox_id:
            raise ChatwootProtocolError("invalid_inbox_payload")
        if self._catalog_filter is not None:
            return self._catalog_filter(payload)
        return payload

    async def sync_inbox_templates(self, *, inbox_id: int) -> None:
        """Pedirle a Chatwoot que relea las plantillas del inbox desde Meta (F-146 parte 4).

        Corre aparte en Chatwoot: el catalogo cambia un rato despues. Sin esto,
        su programador lo hace con hasta 3 horas de atraso. No se lee el cuerpo
        de la respuesta.
        """
        if not isinstance(inbox_id, int) or isinstance(inbox_id, bool) or inbox_id <= 0:
            raise ValueError("invalid inbox id")
        path = f"/api/v1/accounts/{self._account_id}/inboxes/{inbox_id}/sync_templates"
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.post(path)
            response.raise_for_status()

    async def list_open_conversations_with_messages(
        self,
        *,
        expected_inbox_id: int,
        max_pages: int = 5,
        messages_limit: int = 30,
    ) -> list[dict[str, object]]:
        """Listar las conversaciones abiertas del inbox con su historial.

        Trae los hechos y no aplica ningun criterio: quien decide que hacer con
        cada conversacion es ``bridge.reactivation``. Falla cerrado si la
        paginacion no cierra, con el mismo contrato que
        ``list_stalled_conversations``: un barrido incompleto que devuelve una
        lista corta se leeria como 'no hay a quien reactivar'.
        """
        if (
            not isinstance(expected_inbox_id, int)
            or isinstance(expected_inbox_id, bool)
            or expected_inbox_id <= 0
            or not 1 <= max_pages <= MAX_CONVERSATION_SCAN_PAGES
            or not isinstance(messages_limit, int)
            or isinstance(messages_limit, bool)
            or messages_limit <= 0
        ):
            raise ValueError("invalid open conversation scan configuration")
        path = f"/api/v1/accounts/{self._account_id}/conversations"
        collected: list[dict[str, object]] = []
        seen_conversations: set[int] = set()
        expected_all_count: int | None = None
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            for page_number in range(1, max_pages + 1):
                response = await client.get(
                    path,
                    params={
                        "status": "open",
                        "inbox_id": str(expected_inbox_id),
                        "page": str(page_number),
                    },
                )
                response.raise_for_status()
                conversations, all_count = self._parse_conversation_page(
                    response,
                    expected_page=page_number,
                )
                if expected_all_count is None:
                    expected_all_count = all_count
                elif all_count != expected_all_count:
                    raise ChatwootProtocolError("conversation_count_changed")
                if not conversations:
                    break
                for conversation in conversations:
                    conversation_id = conversation.get("id")
                    inbox_id = conversation.get("inbox_id")
                    if (
                        not isinstance(conversation_id, int)
                        or isinstance(conversation_id, bool)
                        or conversation_id <= 0
                        or inbox_id != expected_inbox_id
                    ):
                        raise ChatwootProtocolError("invalid_conversation_scope")
                    if conversation_id in seen_conversations:
                        continue
                    seen_conversations.add(conversation_id)
                    details_path = (
                        f"/api/v1/accounts/{self._account_id}"
                        f"/conversations/{conversation_id}"
                    )
                    details_response = await client.get(details_path)
                    details_response.raise_for_status()
                    try:
                        details = details_response.json()
                    except ValueError as exc:
                        raise ChatwootProtocolError("invalid_json") from exc
                    if (
                        not isinstance(details, dict)
                        or details.get("id") != conversation_id
                        or details.get("inbox_id") != expected_inbox_id
                    ):
                        raise ChatwootProtocolError("invalid_conversation_scope")
                    messages = await self.get_conversation_messages(
                        conversation_id=conversation_id,
                        limit=messages_limit,
                    )
                    collected.append(
                        {"conversation": dict(details), "messages": messages}
                    )
                if all_count is not None and len(seen_conversations) >= all_count:
                    break
        if (
            expected_all_count is not None
            and len(seen_conversations) < expected_all_count
        ):
            raise ChatwootProtocolError("conversation_scan_incomplete")
        return collected

    async def list_recent_conversations_with_messages(
        self,
        *,
        expected_inbox_id: int,
        statuses: tuple[str, ...],
        active_since_epoch: int,
        max_pages: int = 5,
        messages_limit: int = 30,
        include_messages: bool = True,
        skip_listing_item: Callable[[dict[str, object]], bool] | None = None,
    ) -> list[dict[str, object]]:
        """Listar las conversaciones con actividad reciente, con su historial.

        Con ``include_messages=False`` cada item es ``{"conversation": <item del
        listado>}`` (id, estado, etiquetas, ``last_activity_at``), sin pedir el
        show ni los mensajes: lo usa el aviso de derivaciones sin atender
        (``bridge.handoff_wait_alerts``), que lee el historial solo de las
        conversaciones que pueden avisar.

        Pide cada estado por separado, ordenado por ``last_activity_at``
        descendente (explicito: no depende del default de Chatwoot), y corta en
        la primera conversacion con actividad anterior a
        ``active_since_epoch``: de ahi para abajo todas son mas viejas. Ningun
        mensaje es posterior a esa marca y resolver la actualiza (medido el
        2026-10-01 en el inbox 9), asi que una conversacion con un mensaje
        dentro de la ventana nunca queda debajo del corte.

        Existe porque el equipo resuelve a mano las conversaciones para ordenar
        su bandeja, tambien las que atendio solo el agente: un barrido que lee
        solo ``status=open`` no ve a quien el seguimiento tiene que escribirle.

        Trae los hechos y no aplica ningun criterio. Falla cerrado si se agotan
        las paginas antes del corte o del final de la lista, si un item no trae
        ``last_activity_at`` o si el orden no es el pedido: un barrido
        incompleto se leeria como 'no hay a quien'. Una conversacion que recibe
        actividad durante el barrido sube al principio de la lista y puede
        quedar afuera de esta pasada; la toma la siguiente.

        ``skip_listing_item`` (opcional) recibe cada item del listado que esta
        dentro de la ventana, antes de pedir su show y sus mensajes. Si
        devuelve ``True``, el item no se lee ni se devuelve: es quien llama el
        que sabe que ese item ya no puede ser de su criterio (los barridos del
        seguimiento, de la reactivacion y de Meta tras un envio masivo, que
        deja miles de conversaciones con actividad reciente). El corte, el
        orden y el conteo del listado no cambian: el item igual cuenta como
        listado.
        """
        if (
            not isinstance(expected_inbox_id, int)
            or isinstance(expected_inbox_id, bool)
            or expected_inbox_id <= 0
            or (skip_listing_item is not None and not callable(skip_listing_item))
            or not isinstance(statuses, tuple)
            or not statuses
            or len(set(statuses)) != len(statuses)
            or not set(statuses) <= _CONVERSATION_STATUSES
            or not isinstance(active_since_epoch, int)
            or isinstance(active_since_epoch, bool)
            or active_since_epoch <= 0
            or not 1 <= max_pages <= MAX_CONVERSATION_SCAN_PAGES
            or not isinstance(messages_limit, int)
            or isinstance(messages_limit, bool)
            or messages_limit <= 0
            or type(include_messages) is not bool
        ):
            raise ValueError("invalid recent conversation scan configuration")
        path = f"/api/v1/accounts/{self._account_id}/conversations"
        collected: list[dict[str, object]] = []
        seen_conversations: set[int] = set()
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            for status in statuses:
                listed: set[int] = set()
                previous_activity: int | None = None
                reached_end = False
                for page_number in range(1, max_pages + 1):
                    response = await client.get(
                        path,
                        params={
                            "status": status,
                            "inbox_id": str(expected_inbox_id),
                            "page": str(page_number),
                            "sort_by": "last_activity_at_desc",
                        },
                    )
                    response.raise_for_status()
                    conversations, all_count = self._parse_conversation_page(
                        response,
                        expected_page=page_number,
                    )
                    if not conversations:
                        reached_end = True
                        break
                    for conversation in conversations:
                        conversation_id = conversation.get("id")
                        if (
                            not isinstance(conversation_id, int)
                            or isinstance(conversation_id, bool)
                            or conversation_id <= 0
                            or conversation.get("inbox_id") != expected_inbox_id
                        ):
                            raise ChatwootProtocolError("invalid_conversation_scope")
                        activity = conversation.get("last_activity_at")
                        if (
                            not isinstance(activity, int)
                            or isinstance(activity, bool)
                            or activity <= 0
                        ):
                            raise ChatwootProtocolError(
                                "invalid_conversation_activity"
                            )
                        if previous_activity is not None and activity > previous_activity:
                            raise ChatwootProtocolError("conversation_order_unexpected")
                        previous_activity = activity
                        if activity < active_since_epoch:
                            reached_end = True
                            break
                        listed.add(conversation_id)
                        if conversation_id in seen_conversations:
                            continue
                        seen_conversations.add(conversation_id)
                        if skip_listing_item is not None and skip_listing_item(
                            conversation
                        ):
                            continue
                        if not include_messages:
                            collected.append({"conversation": conversation})
                            continue
                        collected.append(
                            await self._conversation_with_messages(
                                client,
                                conversation_id=conversation_id,
                                expected_inbox_id=expected_inbox_id,
                                messages_limit=messages_limit,
                            )
                        )
                    if reached_end or len(listed) >= all_count:
                        reached_end = True
                        break
                if not reached_end:
                    raise ChatwootProtocolError("conversation_scan_incomplete")
        return collected

    async def get_conversation_with_messages(
        self,
        *,
        conversation_id: int,
        expected_inbox_id: int,
        messages_limit: int = 30,
    ) -> dict[str, object]:
        """El detalle de una conversacion (GET show) y su historial.

        Lo mismo que trae cada item de ``list_recent_conversations_with_messages``,
        para una sola: ``{"conversation": <show>, "messages": [...]}``. El show
        trae el ultimo mensaje con ``additional_attributes.template_params``,
        que la API de mensajes no devuelve.
        """
        async with httpx.AsyncClient(
            base_url=self._base_url,
            headers={"api_access_token": self._access_token},
            transport=self._transport,
            timeout=15,
        ) as client:
            return await self._conversation_with_messages(
                client,
                conversation_id=conversation_id,
                expected_inbox_id=expected_inbox_id,
                messages_limit=messages_limit,
            )

    async def pending_inbound_turn(
        self,
        *,
        conversation_id: int,
        expected_inbox_id: int,
        allow_any_scoped_sender: bool = False,
        now_epoch: float | None = None,
    ) -> StalledChatwootConversation | None:
        """El entrante pendiente de una conversacion, como lo admitiria el monitor de trabadas.

        handoff-return-to-agent-v1 (E-681): cuando una derivacion sin atender
        vuelve al agente, el turno pendiente entra a la bandeja durable con la
        MISMA identidad (``stalled-chatwoot:<conversacion>:<mensaje>``) y el
        MISMO payload que armaria ``list_stalled_conversations``: si el monitor
        tambien lo ve, la bandeja da la entrega por repetida y el agente no
        contesta dos veces. Lee el detalle y los mensajes como el monitor (los
        ultimos 20) y aplica el mismo criterio, sin la espera minima y con la
        ventana de 24 h de WhatsApp como edad maxima. None si no hay un
        entrante que contestar (por ejemplo, si la etiqueta de pausa sigue).
        """
        entry = await self.get_conversation_with_messages(
            conversation_id=conversation_id,
            expected_inbox_id=expected_inbox_id,
            messages_limit=20,
        )
        details = dict(entry["conversation"])  # type: ignore[arg-type]
        details["messages"] = entry["messages"]
        observed_at = time.time() if now_epoch is None else now_epoch
        if not math.isfinite(observed_at):
            raise ValueError("invalid pending inbound clock")
        return self._stalled_conversation_candidate(
            details,
            expected_inbox_id=expected_inbox_id,
            stale_after_seconds=0,
            max_age_seconds=86_400,
            allow_any_scoped_sender=allow_any_scoped_sender,
            now_epoch=observed_at,
        )

    async def _conversation_with_messages(
        self,
        client: httpx.AsyncClient,
        *,
        conversation_id: int,
        expected_inbox_id: int,
        messages_limit: int,
    ) -> dict[str, object]:
        details_response = await client.get(
            f"/api/v1/accounts/{self._account_id}/conversations/{conversation_id}"
        )
        details_response.raise_for_status()
        try:
            details = details_response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        if (
            not isinstance(details, dict)
            or details.get("id") != conversation_id
            or details.get("inbox_id") != expected_inbox_id
        ):
            raise ChatwootProtocolError("invalid_conversation_scope")
        messages = await self.get_conversation_messages(
            conversation_id=conversation_id,
            limit=messages_limit,
        )
        return {"conversation": dict(details), "messages": messages}

    async def send_reactivation_template(
        self,
        *,
        conversation_id: int,
        content: str,
        command_key: str,
        template_params: dict[str, object],
    ) -> dict[str, object]:
        """Mandar la plantilla de reactivacion a una conversacion existente.

        Sale como el AgentBot, no como un usuario de Chatwoot: un saliente de un
        ``user`` es justamente lo que pausa la automatizacion, y reactivar
        pausando seria contraproducente. La marca ``reactivation_command_key``
        queda en el mensaje para poder cruzar, desde Chatwoot, que envio
        corresponde a que fila de auditoria.
        """
        return await self._send_agent_bot_template(
            conversation_id=conversation_id,
            content=content,
            marker_key="reactivation_command_key",
            command_key=command_key,
            template_params=template_params,
            error_prefix="reactivation",
        )

    async def send_followup_template(
        self,
        *,
        conversation_id: int,
        content: str,
        command_key: str,
        template_params: dict[str, object],
    ) -> dict[str, object]:
        """Mandar la plantilla del seguimiento con cupon.

        Mismo camino que la reactivacion (sale como el AgentBot, para no pausar
        la conversacion) con otra marca: ``conversation_followup_command_key``
        cruza el mensaje con su fila de ``conversation_followup_events``.
        """
        return await self._send_agent_bot_template(
            conversation_id=conversation_id,
            content=content,
            marker_key="conversation_followup_command_key",
            command_key=command_key,
            template_params=template_params,
            error_prefix="followup",
        )

    async def _send_agent_bot_template(
        self,
        *,
        conversation_id: int,
        content: str,
        marker_key: str,
        command_key: str,
        template_params: dict[str, object],
        error_prefix: str,
    ) -> dict[str, object]:
        if self._agent_bot_access_token is None or self._agent_bot_id is None:
            raise ChatwootProtocolError("agent_bot_not_configured")
        if (
            not isinstance(conversation_id, int)
            or isinstance(conversation_id, bool)
            or conversation_id <= 0
        ):
            raise ChatwootProtocolError("invalid_conversation_id")
        if not isinstance(content, str) or not content.strip():
            raise ChatwootProtocolError(f"invalid_{error_prefix}_content")
        if not isinstance(command_key, str) or not command_key.strip():
            raise ChatwootProtocolError(f"invalid_{error_prefix}_command_key")
        if not isinstance(template_params, dict) or not template_params:
            raise ChatwootProtocolError(f"invalid_{error_prefix}_template_params")
        self._check_template_brake(template_params)

        messages_path = (
            f"/api/v1/accounts/{self._account_id}"
            f"/conversations/{conversation_id}/messages"
        )
        body: dict[str, object] = {
            "content": content,
            "message_type": "outgoing",
            "private": False,
            "content_type": "text",
            "content_attributes": {
                marker_key: command_key,
            },
            "template_params": template_params,
        }
        async with httpx.AsyncClient(
            base_url=self._base_url,
            transport=self._transport,
            timeout=15,
        ) as client:
            response = await client.post(
                messages_path,
                headers={"api_access_token": self._agent_bot_access_token},
                json=body,
            )
            response.raise_for_status()
        try:
            message = response.json()
        except ValueError as exc:
            raise ChatwootProtocolError("invalid_json") from exc
        if not isinstance(message, dict):
            raise ChatwootProtocolError("invalid_message_payload")
        message_id = message.get("id")
        attributes = message.get("content_attributes")
        sender = message.get("sender")
        sender_id = sender.get("id") if isinstance(sender, dict) else None
        if (
            not isinstance(message_id, int)
            or isinstance(message_id, bool)
            or message_id <= 0
            or message.get("conversation_id") != conversation_id
            or message.get("message_type") != 1
            or message.get("private") is not False
            or not isinstance(attributes, dict)
            or attributes.get(marker_key) != command_key
            or not isinstance(sender, dict)
            or sender.get("type") != "agent_bot"
            or not isinstance(sender_id, int)
            or isinstance(sender_id, bool)
            or sender_id != self._agent_bot_id
        ):
            raise ChatwootProtocolError("invalid_sent_message")
        return {"status": "sent", "message_id": message_id}
