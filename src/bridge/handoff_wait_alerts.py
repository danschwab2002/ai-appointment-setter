"""Avisar por Slack cuando una persona derivada al equipo sigue esperando.

E-309 (P-20 del plan del 2026-11-02; diagnostico E-308). La tarjeta HND-001 sale
en el momento de derivar y despues nadie vuelve a avisar. Medido el 2026-11-02
sobre produccion, solo lectura: en Maribel 3 de las 4 derivaciones seguian sin
una sola respuesta (66 a 126 h, la ventana de 24 h ya cerrada); en ATT1 la
mediana es de 6,1 h, el fin de semana de 59 h, y una sola persona contesta.

Tres avisos, al canal de Slack de la aliada por su conector (el mismo productor
que HND-001, MSG-002 y MOT-002):

* ``unattended`` (HND-006): una derivacion lleva N horas corridas sin
  respuesta del equipo (2 por defecto). Sin corte por horario (Dan, 03/11: «no
  es necesario un corte por horario», E-309b): a las 2 h de una derivacion del
  sabado a la noche sale el aviso, aunque el equipo no atienda a esa hora.
* ``window_closing`` (HND-005): faltan 2 h para que se cierre la ventana de 24 h
  de WhatsApp de una persona derivada que nadie contesto. Despues de eso el
  equipo solo puede escribirle con una plantilla.
* ``paused_reply`` (HND-012): una conversacion pausada (sin derivacion
  pendiente) donde el equipo fue el ultimo en escribir y la persona volvio a
  escribir. El agente no contesta por la pausa y nadie lo ve (E-308, punto 8:
  12 de las 14 conversaciones esperando en ATT1 no eran derivaciones).

Ninguno lleva datos de la persona: el numero de conversacion, el motivo, las
horas de espera y, en el de la ventana, la hora en que se cierra. El link a
Chatwoot lo arma el conector con su configuracion por tenant.

Un aviso por conversacion y ciclo. El ciclo es la derivacion (``unattended``),
el ultimo mensaje de la persona (``window_closing``) o el primer mensaje que
nadie contesto (``paused_reply``). El ``event_id`` sale del ciclo, asi que
volver a admitirlo despues de un reinicio da ``duplicate`` (o 409 si cambio
algun numero) en el conector, que no lo vuelve a publicar. En memoria se
recuerda lo admitido para no pedirlo en cada barrido.

Piezas, separadas a proposito:

* ``evaluate_wait_alerts`` es el criterio, puro y sin
  red, sobre el detalle de la conversacion (GET show), su historial y la
  derivacion sin atender que devuelve la base. Se testean contra capturas.
* ``HandoffWaitAlertSweeper`` es el worker recurrente: pide a la base las
  derivaciones sin atender, lista las conversaciones abiertas de la bandeja,
  lee solo las que pueden avisar y admite los avisos en el conector.

Contrato: ``docs/contracts/handoff-wait-alerts-v1.md``.

La vuelta al agente (E-681, G1-21, ``docs/contracts/handoff-return-to-agent-v1.md``):
con ``HandoffReturnToAgent`` cableado, el mismo barrido devuelve al agente una
derivacion que lleva N horas (12 por defecto) sin respuesta del equipo cuando
la persona escribio despues y la ventana de 24 h sigue abierta. Usa los caminos
que ya existen para que una conversacion deje de estar derivada (marcar la
atencion, la reanudacion durable y la etiqueta por el macro de reanudacion),
admite el turno pendiente con la identidad del monitor de trabadas y avisa con
``HND-013``. ``evaluate_return_to_agent`` es el criterio, puro.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import re
import time
import uuid
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from bridge.chatwoot import MAX_CONVERSATION_SCAN_PAGES, ChatwootProtocolError
from bridge.purchase_agent_pause import purchase_pause_note_present
from bridge.slack_notifications import NotificationProducer
from slack_correlation.catalog import NotificationCommand
from slack_correlation.producer import ConnectorRejected, ConnectorSemanticConflict

logger = logging.getLogger(__name__)

UNATTENDED_EVENT_CODE = "HND-006"
WINDOW_CLOSING_EVENT_CODE = "HND-005"
PAUSED_REPLY_EVENT_CODE = "HND-012"
RETURNED_TO_AGENT_EVENT_CODE = "HND-013"
ALERT_KINDS = ("unattended", "window_closing", "paused_reply", "returned_to_agent")
_EVENT_CODES = {
    "unattended": UNATTENDED_EVENT_CODE,
    "window_closing": WINDOW_CLOSING_EVENT_CODE,
    "paused_reply": PAUSED_REPLY_EVENT_CODE,
    "returned_to_agent": RETURNED_TO_AGENT_EVENT_CODE,
}
# La ventana de servicio de Meta: 24 h desde el ultimo mensaje de la persona.
SERVICE_WINDOW_SECONDS = 86_400
# Dan (03/11): avisar cuando faltan 2 h, para que el equipo conteste con texto
# y no con plantilla. E-486: configurable por instancia
# (HANDOFF_WAIT_ALERT_WINDOW_WARNING_HOURS, 1-20, default 2 = lo de siempre).
# Con 4, el recordatorio sale a las 20 h del ultimo mensaje: junto con el de
# las 2 h de HND-006 queda el "2 h y 20 h" del plan, sin un tipo de aviso nuevo.
DEFAULT_WINDOW_WARNING_HOURS = 2
WINDOW_WARNING_SECONDS = DEFAULT_WINDOW_WARNING_HOURS * 3600
DEFAULT_AFTER_HOURS = 2
DEFAULT_MAX_AGE_HOURS = 168
DEFAULT_SCAN_INTERVAL_SECONDS = 600.0
# El listado (sin detalle) de las abiertas con actividad en la semana. Un envio
# masivo deja miles (Maribel, 2026-11-22: ~1.700; el del 2026-11-29, ~3.600) y
# con 10 paginas el aviso quedaba ciego la semana siguiente. Es un tope: el
# barrido termina en el corte de la ventana o al final de la lista.
DEFAULT_MAX_PAGES = MAX_CONVERSATION_SCAN_PAGES
DEFAULT_MAX_CONVERSATIONS_PER_SCAN = 60
PAUSED_REPLY_REASON = "automation_paused"
# handoff-return-to-agent-v1 (E-681): las horas sin respuesta del equipo tras
# las que una derivacion vuelve al agente. 12 por defecto (D-1, conservador:
# el aviso HND-006 sale a las 2 h y el equipo tiene medio dia para contestar);
# entre 4 y 23, y siempre mas que HANDOFF_WAIT_ALERT_AFTER_HOURS.
DEFAULT_RETURN_AFTER_HOURS = 12
RETURN_AFTER_HOURS_RANGE = (4, 23)
# D-2: no se devuelve si a la ventana de 24 h le quedan menos de 15 minutos:
# el agente no llegaria a contestar con texto.
RETURN_WINDOW_MARGIN_SECONDS = 15 * 60
# La clave de la reanudacion: una por derivacion, asi que la base da
# 'replayed' y nunca reanuda dos veces por la misma (^[a-z0-9:_-]{1,200}$).
RETURN_COMMAND_PREFIX = "handoff-return:"
# D-3: cuanto dura la instruccion de contexto despues de la devolucion. Va en
# todos los turnos del agente en esa conversacion durante ese lapso (el turno
# pendiente puede reintentarse o la persona escribir de nuevo enseguida).
RETURN_NOTE_TTL_SECONDS = 3600
RETURN_NOTE_KIND = "vuelta_al_agente"
RETURN_NOTE_KEY = "vuelta-al-agente"
RETURN_NOTE_VERSION = 1
RETURN_NOTE_TEXT = (
    "# Nadie del equipo pudo contestar\n"
    "Esta conversacion se le habia pasado al equipo y nadie del equipo pudo "
    "contestarle a la persona. Segui vos la conversacion desde su ultimo mensaje. "
    "No prometas lo que motivo que se la pasaras al equipo (una excepcion, un "
    "precio, una gestion que solo hace una persona) ni digas que ya lo resolvieron. "
    "Si no podes resolverlo vos, decile que el equipo le escribe en cuanto pueda."
)
_NAMESPACE = uuid.UUID("5d0f3a52-6c1e-4f6b-9b51-0e3f8f7c2a09")
_MACHINE_REASON = re.compile(r"^[a-z0-9][a-z0-9_.:-]{0,79}$")


@dataclass(frozen=True)
class UnattendedHandoff:
    """La derivacion mas nueva sin atender de una conversacion (list_unattended_human_handoffs_v1)."""

    handoff_request_id: str
    external_conversation_id: int
    primary_reason_code: str
    detail_reason_code: str | None
    created_at: datetime

    @property
    def reason_code(self) -> str:
        detail = self.detail_reason_code
        if isinstance(detail, str) and _MACHINE_REASON.fullmatch(detail):
            return detail
        return self.primary_reason_code


@dataclass(frozen=True)
class WaitAlert:
    """Un aviso que toca, con todo lo que va a la tarjeta y nada de la persona."""

    kind: str
    conversation_id: int
    cycle_key: str
    reason_code: str
    waiting_since_epoch: int
    waited_hours: int
    deadline_epoch: int | None = None

    def event_id(self, *, account_id: int, inbox_id: int) -> str:
        return str(uuid.uuid5(_NAMESPACE, self._material(account_id, inbox_id)))

    def _material(self, account_id: int, inbox_id: int) -> str:
        return f"handoff-wait-v1:{account_id}:{inbox_id}:{self.cycle_key}"

    def command(self, *, account_id: int, inbox_id: int) -> NotificationCommand:
        material = self._material(account_id, inbox_id)
        return NotificationCommand(
            event_id=self.event_id(account_id=account_id, inbox_id=inbox_id),
            event_code=_EVENT_CODES[self.kind],
            dedupe_key=hashlib.sha256(material.encode("utf-8")).hexdigest(),
            occurred_at=datetime.fromtimestamp(self.waiting_since_epoch, UTC),
            reason_code=self.reason_code,
            component=f"chatwoot.conversation.{self.conversation_id}",
            state="pending",
            count=self.waited_hours,
            deadline_at=(
                datetime.fromtimestamp(self.deadline_epoch, UTC)
                if self.deadline_epoch is not None
                else None
            ),
        )


@dataclass(frozen=True)
class _Message:
    message_id: int
    message_type: int
    created_at: int
    sender_type: str | None


def _positive_int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def _conversational_messages(messages: Sequence[object]) -> list[_Message]:
    """Los mensajes publicos conversacionales, ordenados por id de Chatwoot.

    Mismo criterio que el monitor de estancadas y la reactivacion: las notas
    privadas y las actividades (``message_type`` 2) no participan, y un tipo
    publico desconocido o un id o una fecha ilegibles invalidan el historial.
    """
    parsed: list[_Message] = []
    for message in messages:
        if not isinstance(message, dict):
            raise ChatwootProtocolError("invalid_messages_payload")
        if message.get("private") is not False:
            continue
        message_type = message.get("message_type")
        if not isinstance(message_type, int) or isinstance(message_type, bool):
            raise ChatwootProtocolError("invalid_message_type")
        if message_type == 2:
            continue
        if message_type not in (0, 1, 3):
            raise ChatwootProtocolError("invalid_message_type")
        message_id = _positive_int(message.get("id"))
        created_at = _positive_int(message.get("created_at"))
        if message_id is None:
            raise ChatwootProtocolError("invalid_message_id")
        if created_at is None:
            raise ChatwootProtocolError("invalid_message_timestamp")
        sender = message.get("sender")
        sender_type = sender.get("type") if isinstance(sender, dict) else None
        parsed.append(
            _Message(
                message_id=message_id,
                message_type=message_type,
                created_at=created_at,
                sender_type=sender_type if isinstance(sender_type, str) else None,
            )
        )
    parsed.sort(key=lambda item: item.message_id)
    return parsed


def _is_team(message: _Message) -> bool:
    # Un saliente publico de un usuario de Chatwoot: el mismo criterio con el
    # que el bridge marca attended_at (filtering.py) y con el que E-308 midio.
    # El agente sale como agent_bot y no cuenta.
    return message.message_type in (1, 3) and message.sender_type == "user"


def _is_contact(message: _Message) -> bool:
    return message.message_type == 0 and message.sender_type == "contact"


def _labels(details: Mapping[str, object]) -> tuple[str, ...]:
    labels = details.get("labels")
    if labels is None:
        return ()
    if not isinstance(labels, list) or any(not isinstance(label, str) for label in labels):
        raise ChatwootProtocolError("invalid_conversation_labels")
    return tuple(labels)


def evaluate_wait_alerts(
    details: object,
    messages: Sequence[object],
    *,
    handoff: UnattendedHandoff | None,
    expected_inbox_id: int,
    now_epoch: int,
    after_seconds: int,
    max_age_seconds: int,
    window_warning_seconds: int = WINDOW_WARNING_SECONDS,
) -> tuple[tuple[WaitAlert, ...], str | None]:
    """Decidir que avisos tocan en una conversacion, o por que ninguno.

    Devuelve los avisos que ya vencieron (puede haber dos: la derivacion sin
    respuesta y la ventana por cerrarse) o, sin avisos, el motivo. Ningun camino
    mira el texto de un mensaje.
    """
    if (
        isinstance(now_epoch, bool)
        or not isinstance(now_epoch, int)
        or now_epoch <= 0
        or isinstance(after_seconds, bool)
        or not isinstance(after_seconds, int)
        or after_seconds <= 0
        or isinstance(max_age_seconds, bool)
        or not isinstance(max_age_seconds, int)
        or max_age_seconds <= 0
        or isinstance(window_warning_seconds, bool)
        or not isinstance(window_warning_seconds, int)
        or not 0 < window_warning_seconds < SERVICE_WINDOW_SECONDS
    ):
        raise ValueError("invalid handoff wait evaluation configuration")
    if not isinstance(details, dict):
        raise ChatwootProtocolError("invalid_conversation_payload")
    conversation_id = _positive_int(details.get("id"))
    if conversation_id is None or details.get("inbox_id") != expected_inbox_id:
        raise ChatwootProtocolError("invalid_conversation_scope")
    if handoff is not None and handoff.external_conversation_id != conversation_id:
        raise ValueError("handoff does not belong to the conversation")
    if details.get("status") != "open":
        return (), "conversation_not_open"
    labels = _labels(details)
    if "automation_opted_out" in labels:
        # E-308: las bajas «No mas mensajes» son 11 de las 14 que esperaban en
        # ATT1. La persona pidio que no le escriban: no hay a quien contestar.
        return (), "contact_opted_out"
    history = _conversational_messages(messages)

    if handoff is not None:
        handoff_epoch = int(handoff.created_at.timestamp())
        # attended_at se escribe con el webhook del mensaje del equipo; si el
        # historial ya lo muestra, la derivacion esta atendida aunque la marca
        # todavia no haya llegado.
        if any(_is_team(item) and item.created_at >= handoff_epoch for item in history):
            return (), "team_replied"
        waited_hours = max(0, (now_epoch - handoff_epoch) // 3600)
        alerts: list[WaitAlert] = []
        if now_epoch >= handoff_epoch + after_seconds:
            alerts.append(
                WaitAlert(
                    kind="unattended",
                    conversation_id=conversation_id,
                    cycle_key=f"unattended:{handoff.handoff_request_id}",
                    reason_code=handoff.reason_code,
                    waiting_since_epoch=handoff_epoch,
                    waited_hours=waited_hours,
                )
            )
        inbound = [item for item in history if _is_contact(item)]
        if inbound:
            last_inbound = max(inbound, key=lambda item: item.message_id)
            closes = last_inbound.created_at + SERVICE_WINDOW_SECONDS
            if closes - window_warning_seconds <= now_epoch < closes:
                alerts.append(
                    WaitAlert(
                        kind="window_closing",
                        conversation_id=conversation_id,
                        cycle_key=f"window:{conversation_id}:{last_inbound.message_id}",
                        reason_code=handoff.reason_code,
                        waiting_since_epoch=handoff_epoch,
                        waited_hours=waited_hours,
                        deadline_epoch=closes,
                    )
                )
        if alerts:
            return tuple(alerts), None
        return (), "handoff_not_due"

    if "automation_paused" not in labels:
        return (), "not_paused"
    if not history:
        return (), "no_conversational_history"
    last = history[-1]
    if not _is_contact(last):
        return (), "last_message_not_from_contact"
    outgoing = [item for item in history if item.message_type in (1, 3)]
    if not outgoing:
        return (), "no_outgoing_message"
    last_outgoing = outgoing[-1]
    if not _is_team(last_outgoing):
        # Pausada despues de que el agente escribio (la pausa al comprar, una
        # confirmacion de baja): no es la conversacion que el equipo tomo y
        # dejo. Queda afuera a proposito (D5 de E-309).
        return (), "last_outgoing_not_team"
    unanswered = [
        item
        for item in history
        if _is_contact(item) and item.message_id > last_outgoing.message_id
    ]
    first = unanswered[0]
    if now_epoch - first.created_at > max_age_seconds:
        return (), "too_old"
    if now_epoch < first.created_at + after_seconds:
        return (), "paused_reply_not_due"
    return (
        (
            WaitAlert(
                kind="paused_reply",
                conversation_id=conversation_id,
                cycle_key=f"paused:{conversation_id}:{first.message_id}",
                reason_code=PAUSED_REPLY_REASON,
                waiting_since_epoch=first.created_at,
                waited_hours=max(0, (now_epoch - first.created_at) // 3600),
            ),
        ),
        None,
    )


def _assignee_present(details: Mapping[str, object]) -> bool:
    meta = details.get("meta")
    if meta is None:
        return False
    if not isinstance(meta, dict):
        raise ChatwootProtocolError("invalid_conversation_payload")
    return meta.get("assignee") is not None


def evaluate_return_to_agent(
    details: object,
    messages: Sequence[object],
    *,
    handoff: UnattendedHandoff,
    expected_inbox_id: int,
    now_epoch: int,
    return_after_seconds: int,
) -> tuple[int | None, str | None]:
    """Decidir si una derivacion sin atender vuelve al agente (E-681).

    Devuelve el id del mensaje de la persona que quedo sin contestar, o el
    motivo por el que no vuelve. Vuelve solo si: la conversacion sigue abierta,
    sin baja, sin una persona asignada y sin la nota de una compra; nadie del
    equipo escribio despues de la derivacion; pasaron ``return_after_seconds``
    desde la derivacion; el ultimo mensaje publico es de la persona y es
    posterior a la derivacion; y a su ventana de 24 h le quedan al menos 15
    minutos. Ningun camino mira el texto de un mensaje.
    """
    if (
        isinstance(now_epoch, bool)
        or not isinstance(now_epoch, int)
        or now_epoch <= 0
        or isinstance(return_after_seconds, bool)
        or not isinstance(return_after_seconds, int)
        or not 0 < return_after_seconds < SERVICE_WINDOW_SECONDS
    ):
        raise ValueError("invalid handoff return evaluation configuration")
    if not isinstance(details, dict):
        raise ChatwootProtocolError("invalid_conversation_payload")
    conversation_id = _positive_int(details.get("id"))
    if conversation_id is None or details.get("inbox_id") != expected_inbox_id:
        raise ChatwootProtocolError("invalid_conversation_scope")
    if handoff.external_conversation_id != conversation_id:
        raise ValueError("handoff does not belong to the conversation")
    if details.get("status") != "open":
        return None, "conversation_not_open"
    if "automation_opted_out" in _labels(details):
        return None, "contact_opted_out"
    if _assignee_present(details):
        # Una persona tomo la conversacion (asignada a alguien, no al team).
        return None, "assigned_to_person"
    if purchase_pause_note_present(
        message for message in messages if isinstance(message, dict)
    ):
        # E-100: la persona compro; la conversacion es del equipo.
        return None, "purchase_pause"
    history = _conversational_messages(messages)
    handoff_epoch = int(handoff.created_at.timestamp())
    if any(_is_team(item) and item.created_at >= handoff_epoch for item in history):
        return None, "team_replied"
    if now_epoch < handoff_epoch + return_after_seconds:
        return None, "return_not_due"
    if not history:
        return None, "no_unanswered_inbound"
    last = history[-1]
    if not _is_contact(last) or last.created_at < handoff_epoch:
        return None, "no_unanswered_inbound"
    if now_epoch > last.created_at + SERVICE_WINDOW_SECONDS - RETURN_WINDOW_MARGIN_SECONDS:
        return None, "window_closed"
    return last.message_id, None


@dataclass(frozen=True)
class HandoffReturnNote:
    """La instruccion de contexto del turno que retoma el agente (E-681).

    Con la forma de un ``system`` extra de Hermes (``ExtraSystemBlock``): la
    procedencia guarda clave, version, sha256 y ``kind``, nunca el texto.
    """

    kind: str = RETURN_NOTE_KIND

    @property
    def key(self) -> str:
        return RETURN_NOTE_KEY

    @property
    def version(self) -> int:
        return RETURN_NOTE_VERSION

    @property
    def rendered(self) -> str:
        return RETURN_NOTE_TEXT

    @property
    def sha256(self) -> str:
        return hashlib.sha256(RETURN_NOTE_TEXT.encode("utf-8")).hexdigest()


RETURN_NOTE = HandoffReturnNote()
_RETURN_OK_OUTCOMES = frozenset({"resumed", "replayed", "already_active"})


class HandoffReturnToAgent:
    """Devuelve al agente una derivacion que nadie del equipo atendio (E-681).

    Los pasos son los que ya existen para que una conversacion deje de estar
    derivada, en el orden que exige la base:

    1. ``mark_human_handoff_attended``: la derivacion deja de estar pendiente
       (sin esto la reanudacion da ``blocked_pending_handoff``). Desde aca la
       base ya no la devuelve como sin atender: no se puede devolver dos veces.
    2. ``resume_paused_conversation`` con la clave ``handoff-return:<id>`` y el
       motivo ``inbound_after_quiet_period``: apaga ``human_takeover`` y deja la
       fila de ``conversation_resume_events``, que es el registro de cada
       devolucion. Respeta el tope de reanudaciones de la conversacion.
    3. La etiqueta ``automation_paused`` sale por el macro de reanudacion.
    4. El turno pendiente entra a la bandeja durable con la identidad del
       monitor de trabadas, y la instruccion de contexto queda en memoria para
       los turnos de esa conversacion durante una hora.
    """

    def __init__(
        self,
        *,
        chatwoot: object,
        supabase: object,
        admit_turn: Callable[[str, dict[str, object]], bool],
        inbox_id: int,
        after_hours: int = DEFAULT_RETURN_AFTER_HOURS,
        max_resumes: int = 3,
        allow_any_scoped_sender: bool = False,
        clock: Callable[[], float] = time.time,
    ) -> None:
        low, high = RETURN_AFTER_HOURS_RANGE
        if (
            isinstance(after_hours, bool)
            or not isinstance(after_hours, int)
            or not low <= after_hours <= high
            or isinstance(inbox_id, bool)
            or not isinstance(inbox_id, int)
            or inbox_id <= 0
            or isinstance(max_resumes, bool)
            or not isinstance(max_resumes, int)
            or max_resumes < 1
            or not callable(admit_turn)
        ):
            raise ValueError("invalid handoff return configuration")
        self._chatwoot = chatwoot
        self._supabase = supabase
        self._admit_turn = admit_turn
        self._inbox_id = inbox_id
        self._after_hours = after_hours
        self._max_resumes = max_resumes
        self._allow_any_scoped_sender = allow_any_scoped_sender
        self._clock = clock
        self._notes: dict[int, float] = {}

    @property
    def after_hours(self) -> int:
        return self._after_hours

    @property
    def after_seconds(self) -> int:
        return self._after_hours * 3600

    def note_for(self, conversation_id: int) -> HandoffReturnNote | None:
        """La instruccion para un turno de esta conversacion, si volvio hace menos de una hora."""
        now = self._clock()
        for key, at in list(self._notes.items()):
            if now - at > RETURN_NOTE_TTL_SECONDS:
                del self._notes[key]
        return RETURN_NOTE if conversation_id in self._notes else None

    async def return_to_agent(
        self,
        handoff: UnattendedHandoff,
        *,
        labels: Sequence[str],
        now_epoch: int,
    ) -> str:
        """Devolver la conversacion. ``returned`` o el paso que la freno."""
        conversation_id = handoff.external_conversation_id
        command_key = f"{RETURN_COMMAND_PREFIX}{handoff.handoff_request_id.lower()}"
        if not re.fullmatch(r"[a-z0-9:_-]{1,200}", command_key):
            return "invalid_handoff_id"
        attendance = await self._supabase.mark_human_handoff_attended(  # type: ignore[attr-defined]
            external_conversation_id=conversation_id,
            attended_at=datetime.fromtimestamp(now_epoch, UTC).isoformat(),
        )
        if attendance.outcome != "attended":
            # 'noop': alguien del equipo la atendio entre la lectura y ahora.
            return f"mark_{attendance.outcome}"
        handoff_epoch = int(handoff.created_at.timestamp())
        try:
            resumed = await self._supabase.resume_paused_conversation(  # type: ignore[attr-defined]
                external_conversation_id=conversation_id,
                command_key=command_key,
                reason_code="inbound_after_quiet_period",
                quiet_seconds=max(0, now_epoch - handoff_epoch),
                max_resumes=self._max_resumes,
            )
        except Exception as exc:  # noqa: BLE001 - incluye el tope de reanudaciones
            logger.warning(
                "handoff_return_resume_failed conversation=%s error_type=%s",
                conversation_id,
                type(exc).__name__,
            )
            return "resume_failed"
        if resumed.outcome not in _RETURN_OK_OUTCOMES:
            return f"resume_{resumed.outcome}"
        if "automation_paused" in labels:
            try:
                await self._chatwoot.clear_conversation_label(  # type: ignore[attr-defined]
                    conversation_id=conversation_id,
                    label="automation_paused",
                )
            except Exception as exc:  # noqa: BLE001 - queda en el log y en /ready
                logger.warning(
                    "handoff_return_label_not_cleared conversation=%s error_type=%s",
                    conversation_id,
                    type(exc).__name__,
                )
                return "label_not_cleared"
        self._notes[conversation_id] = self._clock()
        return "returned"

    async def admit_pending_turn(self, conversation_id: int, *, now_epoch: int) -> str:
        """El turno pendiente a la bandeja durable, con la identidad del monitor de trabadas."""
        try:
            turn = await self._chatwoot.pending_inbound_turn(  # type: ignore[attr-defined]
                conversation_id=conversation_id,
                expected_inbox_id=self._inbox_id,
                allow_any_scoped_sender=self._allow_any_scoped_sender,
                now_epoch=now_epoch,
            )
            if turn is None:
                return "turn_not_pending"
            admitted = self._admit_turn(turn.delivery_id, turn.payload)
        except Exception as exc:  # noqa: BLE001 - lo toma el monitor o el proximo mensaje
            logger.warning(
                "handoff_return_turn_not_admitted conversation=%s error_type=%s",
                conversation_id,
                type(exc).__name__,
            )
            return "turn_not_admitted"
        return "turn_admitted" if admitted else "turn_already_admitted"


class HandoffWaitAlertSweeper:
    """Barre la bandeja y avisa por Slack a quien sigue esperando al equipo."""

    def __init__(
        self,
        *,
        chatwoot: object,
        supabase: object,
        producer: NotificationProducer,
        account_id: int,
        inbox_id: int,
        after_hours: int = DEFAULT_AFTER_HOURS,
        max_age_hours: int = DEFAULT_MAX_AGE_HOURS,
        window_warning_hours: int = DEFAULT_WINDOW_WARNING_HOURS,
        scan_interval_seconds: float = DEFAULT_SCAN_INTERVAL_SECONDS,
        max_pages: int = DEFAULT_MAX_PAGES,
        max_conversations_per_scan: int = DEFAULT_MAX_CONVERSATIONS_PER_SCAN,
        clock: Callable[[], float] = time.time,
        returner: HandoffReturnToAgent | None = None,
    ) -> None:
        if returner is not None and (
            not isinstance(returner, HandoffReturnToAgent)
            or returner.after_hours <= after_hours
        ):
            # La vuelta al agente siempre despues del aviso HND-006.
            raise ValueError("invalid handoff wait alert configuration")
        for value in (account_id, inbox_id, after_hours, max_age_hours, window_warning_hours):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError("invalid handoff wait alert configuration")
        if (
            producer is None
            or not 1 <= after_hours <= 72
            or not 24 <= max_age_hours <= 720
            or not 1 <= window_warning_hours <= 20
            or isinstance(scan_interval_seconds, bool)
            or not isinstance(scan_interval_seconds, (int, float))
            or not math.isfinite(scan_interval_seconds)
            or not 60 <= scan_interval_seconds <= 3600
            or not 1 <= max_pages <= MAX_CONVERSATION_SCAN_PAGES
            or not 1 <= max_conversations_per_scan <= 200
        ):
            raise ValueError("invalid handoff wait alert configuration")
        self._chatwoot = chatwoot
        self._supabase = supabase
        self._producer = producer
        self._account_id = account_id
        self._inbox_id = inbox_id
        self._after_seconds = after_hours * 3600
        self._after_hours = after_hours
        self._max_age_seconds = max_age_hours * 3600
        self._window_warning_seconds = window_warning_hours * 3600
        self._scan_interval_seconds = float(scan_interval_seconds)
        self._max_pages = max_pages
        self._max_conversations_per_scan = max_conversations_per_scan
        self._clock = clock
        self._admitted: set[str] = set()
        self._returner = returner
        self._returned: set[str] = set()
        self._task: asyncio.Task[None] | None = None
        self._stopping = asyncio.Event()
        self._last_scan_state = "never"
        self._last_scan_summary = "never"

    @property
    def last_scan_state(self) -> str:
        return self._last_scan_state

    @property
    def last_scan_summary(self) -> str:
        return self._last_scan_summary

    @property
    def after_hours(self) -> int:
        return self._after_hours

    @property
    def returner(self) -> HandoffReturnToAgent | None:
        return self._returner

    async def run_once(self) -> dict[str, int]:
        """Un barrido. Devuelve los conteos (nunca un numero de persona)."""
        counts: Counter[str] = Counter()
        now_epoch = int(self._clock())
        since_epoch = now_epoch - self._max_age_seconds
        handoffs = await self._supabase.list_unattended_human_handoffs(  # type: ignore[attr-defined]
            chatwoot_account_id=self._account_id,
            chatwoot_inbox_id=self._inbox_id,
            since=datetime.fromtimestamp(since_epoch, UTC).isoformat(),
            limit=200,
        )
        by_conversation = {item.external_conversation_id: item for item in handoffs}
        counts["unattended_handoffs"] = len(by_conversation)
        listed = await self._chatwoot.list_recent_conversations_with_messages(  # type: ignore[attr-defined]
            expected_inbox_id=self._inbox_id,
            statuses=("open",),
            active_since_epoch=since_epoch,
            max_pages=self._max_pages,
            include_messages=False,
        )
        counts["open"] = len(listed)
        candidates: list[int] = []
        open_ids: set[int] = set()
        for entry in listed:
            summary = entry.get("conversation") if isinstance(entry, dict) else None
            if not isinstance(summary, dict):
                raise ChatwootProtocolError("invalid_conversation_payload")
            conversation_id = _positive_int(summary.get("id"))
            if conversation_id is None:
                raise ChatwootProtocolError("invalid_conversation_scope")
            open_ids.add(conversation_id)
            labels = _labels(summary)
            if "automation_opted_out" in labels:
                counts["contact_opted_out"] += 1
                continue
            if conversation_id in by_conversation or "automation_paused" in labels:
                candidates.append(conversation_id)
        not_open = set(by_conversation) - open_ids
        if not_open:
            counts["handoff_not_open"] = len(not_open)
        if len(candidates) > self._max_conversations_per_scan:
            counts["over_scan_cap"] = len(candidates) - self._max_conversations_per_scan
            # Primero las derivaciones (lo que mas urge), despues las pausadas.
            candidates.sort(key=lambda item: (item not in by_conversation, item))
            candidates = candidates[: self._max_conversations_per_scan]
        failed = False
        for conversation_id in candidates:
            if self._stopping.is_set():
                break
            entry = await self._chatwoot.get_conversation_with_messages(  # type: ignore[attr-defined]
                conversation_id=conversation_id,
                expected_inbox_id=self._inbox_id,
            )
            details = entry.get("conversation") if isinstance(entry, dict) else None
            messages = entry.get("messages") if isinstance(entry, dict) else None
            if not isinstance(messages, list):
                raise ChatwootProtocolError("invalid_messages_payload")
            handoff = by_conversation.get(conversation_id)
            if self._returner is not None and handoff is not None:
                returned = await self._maybe_return(
                    details, messages, handoff, now_epoch=now_epoch, counts=counts
                )
                if returned is None:
                    failed = True
                elif returned:
                    continue
            alerts, skip = evaluate_wait_alerts(
                details,
                messages,
                handoff=by_conversation.get(conversation_id),
                expected_inbox_id=self._inbox_id,
                now_epoch=now_epoch,
                after_seconds=self._after_seconds,
                max_age_seconds=self._max_age_seconds,
                window_warning_seconds=self._window_warning_seconds,
            )
            if not alerts:
                counts[skip or "nothing_due"] += 1
                continue
            for alert in alerts:
                if not await self._admit(alert, counts):
                    failed = True
        self._last_scan_state = "error" if failed else "healthy"
        self._last_scan_summary = (
            " ".join(f"{key}={value}" for key, value in sorted(counts.items())) or "nothing"
        )
        logger.info("handoff_wait_scan %s", self._last_scan_summary)
        return dict(counts)

    async def _maybe_return(
        self,
        details: object,
        messages: list[object],
        handoff: UnattendedHandoff,
        *,
        now_epoch: int,
        counts: Counter[str],
    ) -> bool | None:
        """La vuelta al agente de una derivacion (E-681).

        True si la conversacion volvio (no se evaluan los avisos de espera),
        False si no tocaba o la frenaron la base o el equipo, None si fallo un
        paso que hay que mirar (el barrido queda en ``error``).
        """
        returner = self._returner
        assert returner is not None
        if handoff.handoff_request_id in self._returned:
            counts["return_already_done"] += 1
            return False
        message_id, skip = evaluate_return_to_agent(
            details,
            messages,
            handoff=handoff,
            expected_inbox_id=self._inbox_id,
            now_epoch=now_epoch,
            return_after_seconds=returner.after_seconds,
        )
        if message_id is None:
            if skip != "return_not_due":
                counts[f"return_skipped_{skip}"] += 1
            return False
        assert isinstance(details, dict)
        conversation_id = handoff.external_conversation_id
        # Antes del primer paso: pase lo que pase, esta derivacion no se
        # intenta devolver otra vez en este proceso. Despues de un reinicio,
        # la base ya no la lista (quedo marcada) o da 'replayed'.
        self._returned.add(handoff.handoff_request_id)
        outcome = await returner.return_to_agent(
            handoff, labels=_labels(details), now_epoch=now_epoch
        )
        counts[f"return_{outcome}"] += 1
        if outcome != "returned":
            logger.warning(
                "handoff_return_not_done conversation=%s outcome=%s",
                conversation_id,
                outcome,
            )
            if outcome in {"resume_failed", "label_not_cleared", "invalid_handoff_id"}:
                return None
            return False
        turn = await returner.admit_pending_turn(conversation_id, now_epoch=now_epoch)
        counts[turn] += 1
        handoff_epoch = int(handoff.created_at.timestamp())
        waited_hours = max(0, (now_epoch - handoff_epoch) // 3600)
        logger.info(
            "handoff_wait_returned_to_agent conversation=%s reason=%s waited_hours=%s turn=%s",
            conversation_id,
            handoff.reason_code,
            waited_hours,
            turn,
        )
        await self._admit(
            WaitAlert(
                kind="returned_to_agent",
                conversation_id=conversation_id,
                cycle_key=f"returned:{handoff.handoff_request_id}",
                reason_code=handoff.reason_code,
                waiting_since_epoch=handoff_epoch,
                waited_hours=waited_hours,
            ),
            counts,
        )
        return True

    async def _admit(self, alert: WaitAlert, counts: Counter[str]) -> bool:
        """Admitir un aviso. Devuelve False solo si hay que reintentarlo."""
        command = alert.command(account_id=self._account_id, inbox_id=self._inbox_id)
        if command.event_id in self._admitted:
            counts["already_admitted"] += 1
            return True
        try:
            receipt = await self._producer.admit(command)
        except ConnectorSemanticConflict:
            # El mismo ciclo ya se admitio con otro numero (las horas de espera
            # de otra corrida): el conector no lo vuelve a publicar.
            self._admitted.add(command.event_id)
            counts["already_admitted"] += 1
            return True
        except ConnectorRejected:
            # Rechazo terminal del conector: reintentarlo cada 10 min no lo
            # arregla. Queda en el log y en el resumen.
            self._admitted.add(command.event_id)
            counts["rejected"] += 1
            logger.warning(
                "handoff_wait_alert_rejected kind=%s conversation=%s",
                alert.kind,
                alert.conversation_id,
            )
            return True
        except Exception as exc:  # noqa: BLE001 - el proximo barrido reintenta
            counts["admit_failed"] += 1
            logger.warning(
                "handoff_wait_alert_admit_failed kind=%s conversation=%s error_type=%s",
                alert.kind,
                alert.conversation_id,
                type(exc).__name__,
            )
            return False
        self._admitted.add(command.event_id)
        if getattr(receipt, "status", None) == "duplicate":
            counts["already_admitted"] += 1
            return True
        counts[f"admitted_{alert.kind}"] += 1
        logger.info(
            "handoff_wait_alert_admitted kind=%s conversation=%s reason=%s waited_hours=%s",
            alert.kind,
            alert.conversation_id,
            alert.reason_code,
            alert.waited_hours,
        )
        return True

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._stopping.clear()
            self._task = asyncio.create_task(self._run(), name="handoff-wait-alerts")

    async def stop(self) -> None:
        if self._task is None:
            self._last_scan_state = "stopped"
            return
        self._stopping.set()
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None
        self._last_scan_state = "stopped"

    async def _run(self) -> None:
        while not self._stopping.is_set():
            try:
                await self.run_once()
            except Exception as exc:  # noqa: BLE001
                self._last_scan_state = "error"
                logger.warning(
                    "handoff_wait_scan_failed error_type=%s", type(exc).__name__
                )
            try:
                await asyncio.wait_for(
                    self._stopping.wait(), timeout=self._scan_interval_seconds
                )
            except TimeoutError:
                pass


__all__: Sequence[str] = (
    "ALERT_KINDS",
    "DEFAULT_RETURN_AFTER_HOURS",
    "HandoffReturnNote",
    "HandoffReturnToAgent",
    "HandoffWaitAlertSweeper",
    "RETURN_AFTER_HOURS_RANGE",
    "RETURN_NOTE",
    "UnattendedHandoff",
    "WaitAlert",
    "evaluate_return_to_agent",
    "evaluate_wait_alerts",
)
