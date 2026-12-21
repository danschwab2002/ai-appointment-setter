"""Closed, PII-minimized operational message catalog."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
import re
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from slack_correlation.case_copy import CODE_TO_EVENT_OUTCOME, commercial_case_copy, operator_task

_DEDUPE_KEY = re.compile(r"^[a-f0-9]{64}$")
_SUBJECT_REF = re.compile(r"^C-[A-Fa-f0-9-]{8,36}$")
_MACHINE_VALUE = re.compile(r"^[a-z0-9][a-z0-9_.:-]{0,79}$")
_SAFE_PERSON_LABEL = re.compile(r"^Persona [1-9][0-9]{0,2}$")
_CHATWOOT_CONVERSATION_COMPONENT = re.compile(
    r"^chatwoot\.conversation\.([1-9][0-9]{0,11})$"
)
HANDOFF_CONVERSATION_LINK_ACTION_ID = "open_handoff_conversation"
HANDOFF_CONVERSATION_LINK_LABEL = "Ir a la conversación"
_RECOMMENDATION_EVIDENCE_KINDS = frozenset(
    {
        "precheckout_time_proximity_minutes",
        "nearest_precheckout_by_at_least_5m",
        "same_product_offer",
        "chatwoot_phone_exact_match",
        "chatwoot_email_exact_match",
        "customer_confirmed_identity",
        "prior_verified_identity",
        "event_email_exact_match",
        "event_phone_exact_match",
    }
)


@dataclass(frozen=True)
class EventTemplate:
    severity: str
    title: str


@dataclass(frozen=True)
class CorrelationRecommendationEvidence:
    kind: str
    value: int | None = None

    def __post_init__(self) -> None:
        if self.kind not in _RECOMMENDATION_EVIDENCE_KINDS:
            raise ValueError("invalid_correlation_recommendation_evidence")
        if self.kind in {
            "precheckout_time_proximity_minutes",
            "nearest_precheckout_by_at_least_5m",
        }:
            if (
                isinstance(self.value, bool)
                or not isinstance(self.value, int)
                or not 0 <= self.value <= 1440
            ):
                raise ValueError("invalid_correlation_recommendation_evidence")
        elif self.value is not None:
            raise ValueError("invalid_correlation_recommendation_evidence")


@dataclass(frozen=True)
class CorrelationRecommendation:
    recommendation_ref: str
    candidate_id: str
    candidate_label: str
    evidence: tuple[CorrelationRecommendationEvidence, ...]
    evidence_fingerprint: str
    model_name: str
    prompt_version: str

    def __post_init__(self) -> None:
        for field_name in ("recommendation_ref", "candidate_id"):
            value = getattr(self, field_name)
            try:
                parsed = UUID(value)
            except (ValueError, TypeError, AttributeError) as exc:
                raise ValueError(f"invalid_{field_name}") from exc
            if str(parsed) != value:
                raise ValueError(f"invalid_{field_name}")
        if _SAFE_PERSON_LABEL.fullmatch(self.candidate_label) is None:
            raise ValueError("invalid_correlation_recommendation_label")
        if not isinstance(self.evidence, tuple) or not 1 <= len(self.evidence) <= 5:
            raise ValueError("invalid_correlation_recommendation_evidence")
        if len(self.evidence) != len(set(self.evidence)):
            raise ValueError("invalid_correlation_recommendation_evidence")
        if _DEDUPE_KEY.fullmatch(self.evidence_fingerprint) is None:
            raise ValueError("invalid_correlation_recommendation_evidence_fingerprint")
        for field_name in ("model_name", "prompt_version"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or _MACHINE_VALUE.fullmatch(value) is None:
                raise ValueError(f"invalid_correlation_recommendation_{field_name}")


EVENT_TEMPLATES: dict[str, EventTemplate] = {
    "HND-001": EventTemplate("p2", "Nueva derivación"),
    "HND-002": EventTemplate("p2", "Derivación sin destino disponible"),
    "HND-003": EventTemplate("p2", "Proyección de derivación fallida"),
    "HND-004": EventTemplate("p4", "Derivación tomada"),
    "HND-005": EventTemplate("p2", "SLA de derivación próximo a vencer"),
    "HND-006": EventTemplate("p2", "Derivación vencida y escalada"),
    "HND-007": EventTemplate("p4", "Derivación resuelta"),
    "HND-008": EventTemplate("p4", "Derivación cambió mientras se atendía"),
    "HND-009": EventTemplate("p2", "Resultado incierto al proyectar la derivación"),
    "HND-010": EventTemplate("p2", "Conflicto al proyectar la derivación"),
    "HND-011": EventTemplate("p2", "Proyección enviada a dead letter"),
    # handoff-wait-alerts-v1 (E-309): la persona volvio a escribir en una
    # conversacion pausada que el equipo dejo, y el agente no contesta.
    "HND-012": EventTemplate("p2", "La persona volvió a escribir en una conversación pausada"),
    # handoff-return-to-agent-v1 (E-681): nadie del equipo contesto una
    # derivacion en N horas y la conversacion volvio al agente.
    "HND-013": EventTemplate("p3", "La conversación volvió al agente"),
    "COR-001": EventTemplate("p2", "Sin coincidencia"),
    "COR-002": EventTemplate("p2", "Coincidencia ambigua"),
    "COR-003": EventTemplate("p2", "Evidencia en conflicto"),
    "COR-004": EventTemplate("p3", "Evidencia cambió"),
    "COR-005": EventTemplate("p2", "Revisión vencida"),
    "COR-006": EventTemplate("p2", "Correlación escalada"),
    "COR-007": EventTemplate("p4", "Candidato vinculado"),
    "COR-008": EventTemplate("p4", "Cerrada sin coincidencia"),
    "COR-009": EventTemplate("p2", "Proyección Slack incierta o dañada"),
    "COR-010": EventTemplate("p2", "Checkout abandonado sin persona"),
    "COR-011": EventTemplate("p2", "Checkout abandonado con varias personas"),
    "COR-012": EventTemplate("p2", "Checkout abandonado con identidad contradictoria"),
    "COR-013": EventTemplate("p2", "Pago no completado sin persona"),
    "COR-014": EventTemplate("p2", "Pago no completado con varias personas"),
    "COR-015": EventTemplate("p2", "Pago no completado con identidad contradictoria"),
    "MSG-001": EventTemplate("p2", "Resultado de envío incierto"),
    "MSG-002": EventTemplate("p2", "Envío falló definitivamente"),
    "MSG-003": EventTemplate("p2", "Retries agotados antes del request"),
    "MSG-004": EventTemplate("p2", "Template requerido no disponible"),
    "MSG-005": EventTemplate("p2", "Inbound admitido pero no procesable"),
    "MSG-006": EventTemplate("p4", "Respuesta automática bloqueada por una guarda"),
    "MSG-007": EventTemplate("p2", "Tarea manual prometida"),
    "SYS-001": EventTemplate("p2", "Servicio o worker no saludable"),
    "SYS-002": EventTemplate("p2", "Cola atrasada"),
    "SYS-003": EventTemplate("p2", "Reconciliación vencida"),
    "SYS-004": EventTemplate("p3", "Dependencia externa degradada"),
    "SYS-005": EventTemplate("p2", "Persistencia no disponible"),
    "SYS-006": EventTemplate("p2", "Propuestas del agente inválidas o no disponibles"),
    "SYS-007": EventTemplate("p2", "Automatización pausada automáticamente"),
    "SYS-008": EventTemplate("p4", "Recuperación confirmada"),
    "SYS-009": EventTemplate("p2", "Drift de configuración o versión"),
    "SEC-001": EventTemplate("p1", "Inconsistencia de tenant, cuenta, inbox o identidad"),
    "SEC-002": EventTemplate("p1", "Anomalía de autenticación o replay"),
    "SEC-003": EventTemplate("p1", "Acción prohibida bloqueada"),
    "SEC-004": EventTemplate("p2", "Credencial rechazada o integración revocada"),
    "SEC-005": EventTemplate("p1", "Posible exposición de datos sensibles"),
    "OPS-001": EventTemplate("p3", "Activación solicitada"),
    "OPS-002": EventTemplate("p4", "Capacidad activada"),
    "OPS-003": EventTemplate("p2", "Capacidad pausada o desactivada"),
    "OPS-004": EventTemplate("p2", "Deploy, migración o cambio de release fallido"),
    "OPS-005": EventTemplate("p4", "Cambio operativo verificado"),
    "OPS-006": EventTemplate("p3", "Revisión de política, copy o release requerida"),
    "DIG-001": EventTemplate("p4", "Resumen operativo diario"),
    "DIG-002": EventTemplate("p4", "Resumen de pendientes por turno"),
    "REV-001": EventTemplate("p4", "Reporte diario listo"),
    # flow-engine-v1, seccion 8: el motor de flujos no pudo admitir un disparo
    # y lo planifico el legado (una fila de flow_engine_divergences).
    "MOT-001": EventTemplate("p2", "El motor no pudo y lo planificó el legado"),
    # flow-engine-v2, seccion 8: el motor no pudo arrancar un flujo (una
    # falla suya: error_interno, la bolsa o la politica compilada).
    "MOT-002": EventTemplate("p2", "El motor no pudo arrancar un flujo"),
    # identity-link-decider-v1 (E-536): el correlador que decide solo ató un
    # carrito en conflicto o mandó la pregunta (IDL-001), y un envío de un
    # carrito atado o de la pregunta salió o falló (IDL-002). Sin teléfonos ni
    # mails: la rama y la regla en el motivo, la conversación en el componente.
    "IDL-001": EventTemplate("p4", "El correlador ató o preguntó"),
    "IDL-002": EventTemplate("p3", "Envío de un carrito atado por el correlador"),
}


@dataclass(frozen=True)
class NotificationCommand:
    event_id: str
    event_code: str
    dedupe_key: str
    occurred_at: datetime
    subject_ref: str | None = None
    reason_code: str | None = None
    component: str | None = None
    state: str | None = None
    count: int | None = None
    deadline_at: datetime | None = None
    review_ref: str | None = None
    recommendation: CorrelationRecommendation | None = None

    def __post_init__(self) -> None:
        try:
            parsed_id = UUID(self.event_id)
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError("invalid_event_id") from exc
        if str(parsed_id) != self.event_id:
            raise ValueError("invalid_event_id")
        if self.event_code not in EVENT_TEMPLATES:
            raise ValueError("invalid_event_code")
        if _DEDUPE_KEY.fullmatch(self.dedupe_key) is None:
            raise ValueError("invalid_dedupe_key")
        if self.occurred_at.tzinfo is None:
            raise ValueError("invalid_occurred_at")
        if self.subject_ref is not None and _SUBJECT_REF.fullmatch(self.subject_ref) is None:
            raise ValueError("invalid_subject_ref")
        for field_name in ("reason_code", "component", "state"):
            value = getattr(self, field_name)
            if value is not None and _MACHINE_VALUE.fullmatch(value) is None:
                raise ValueError(f"invalid_{field_name}")
        if self.count is not None and (
            isinstance(self.count, bool) or not 0 <= self.count <= 1_000_000
        ):
            raise ValueError("invalid_count")
        if self.deadline_at is not None and self.deadline_at.tzinfo is None:
            raise ValueError("invalid_deadline_at")
        if self.event_code == "REV-001":
            try:
                parsed_review_ref = UUID(self.review_ref or "")
            except (ValueError, TypeError, AttributeError) as exc:
                raise ValueError("invalid_review_ref") from exc
            if str(parsed_review_ref) != self.review_ref:
                raise ValueError("invalid_review_ref")
        elif self.review_ref is not None:
            raise ValueError("invalid_review_ref")
        if self.recommendation is not None and self.event_code not in {
            "COR-002",
            "COR-003",
            "COR-011",
            "COR-012",
            "COR-014",
            "COR-015",
        }:
            raise ValueError("invalid_correlation_recommendation_event")


def render_message(
    command: NotificationCommand,
    *,
    tenant_label: str,
    thread_ts: str | None = None,
    review_base_url: str | None = None,
    conversation_base_url: str | None = None,
) -> dict[str, Any]:
    """Render one closed template; callers cannot supply Slack text or blocks."""

    template = EVENT_TEMPLATES[command.event_code]
    if command.event_code in CODE_TO_EVENT_OUTCOME:
        message = _render_pending_correlation(command, tenant_label=tenant_label)
        if thread_ts is not None:
            message["thread_ts"] = thread_ts
        return message
    if command.event_code == "HND-001":
        message = _render_new_handoff(
            command,
            tenant_label=tenant_label,
            conversation_base_url=conversation_base_url,
        )
        if thread_ts is not None:
            message["thread_ts"] = thread_ts
        return message
    if command.event_code in HANDOFF_WAIT_EVENT_CODES:
        message = _render_handoff_wait(
            command,
            tenant_label=tenant_label,
            conversation_base_url=conversation_base_url,
        )
        if thread_ts is not None:
            message["thread_ts"] = thread_ts
        return message
    headline_parts = [f"[{template.severity}] {template.title}", tenant_label]
    if command.subject_ref is not None:
        headline_parts.append(command.subject_ref)
    headline = " · ".join(headline_parts)
    fields = _machine_fields(command)
    message: dict[str, Any] = {
        "text": headline,
        "blocks": [
            {"type": "header", "text": {"type": "plain_text", "text": headline}},
            {"type": "section", "fields": fields},
        ],
        "metadata": {
            "event_type": "supportmagician_operational_event",
            "event_payload": {
                "event_id": command.event_id,
                "event_code": command.event_code,
            },
        },
    }
    if command.event_code == "REV-001":
        base_url = _validate_review_base_url(review_base_url)
        message["blocks"].append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        "<"
                        f"{base_url}/daily-feedback/review/{command.review_ref}"
                        "|Abrir reporte>"
                    ),
                },
            }
        )
        message["unfurl_links"] = False
        message["unfurl_media"] = False
    if thread_ts is not None:
        message["thread_ts"] = thread_ts
    return message


def _machine_fields(command: NotificationCommand) -> list[dict[str, str]]:
    fields = [
        {"type": "mrkdwn", "text": f"*Código*\n`{command.event_code}`"},
        {
            "type": "mrkdwn",
            "text": f"*Ocurrió*\n{command.occurred_at.astimezone(UTC).isoformat().replace('+00:00', 'Z')}",
        },
    ]
    for label, value in (
        ("Motivo", command.reason_code),
        ("Componente", command.component),
        ("Estado", command.state),
        ("Cantidad", command.count),
        (
            "Plazo",
            command.deadline_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
            if command.deadline_at is not None
            else None,
        ),
    ):
        if value is not None:
            fields.append({"type": "mrkdwn", "text": f"*{label}*\n`{value}`"})
    return fields


# E-328: la derivacion por riesgo para la persona (reason_code del agente).
SAFETY_RISK_REASON_CODE = "safety_risk"
SAFETY_RISK_HEADLINE = "Riesgo para la persona: atender ya"


def _render_new_handoff(
    command: NotificationCommand,
    *,
    tenant_label: str,
    conversation_base_url: str | None,
) -> dict[str, Any]:
    """HND-001: the team needs the conversation, not the opaque case code.

    The headline drops ``subject_ref`` (it still drives threading in the store)
    and, when the tenant has a server-owned Chatwoot base URL, the card carries
    one link button built from ``component=chatwoot.conversation.<n>``. Without
    that configuration it is the same card without the button.
    """
    template = EVENT_TEMPLATES[command.event_code]
    headline = f"[{template.severity}] {template.title} · {tenant_label}"
    if command.reason_code == SAFETY_RISK_REASON_CODE:
        # E-328: la persona dijo algo que pone en riesgo su vida o su salud. La
        # tarjeta lo dice arriba, para que no se lea como una derivacion mas.
        headline = f"[URGENTE] {SAFETY_RISK_HEADLINE} · {tenant_label}"
    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": headline}},
        {"type": "section", "fields": _machine_fields(command)},
    ]
    conversation_url = _conversation_url(command, conversation_base_url)
    if conversation_url is not None:
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "action_id": HANDOFF_CONVERSATION_LINK_ACTION_ID,
                        "text": {
                            "type": "plain_text",
                            "text": HANDOFF_CONVERSATION_LINK_LABEL,
                        },
                        "url": conversation_url,
                    }
                ],
            }
        )
    return {
        "text": headline,
        "blocks": blocks,
        "metadata": {
            "event_type": "supportmagician_operational_event",
            "event_payload": {
                "event_id": command.event_id,
                "event_code": command.event_code,
            },
        },
    }


# handoff-wait-alerts-v1 (E-309): los tres avisos de una persona que sigue
# esperando al equipo. Los produce bridge.handoff_wait_alerts.
# HND-013 (E-681, handoff-return-to-agent-v1): la derivacion que nadie atendio
# volvio al agente. Mismo productor y misma tarjeta.
HANDOFF_WAIT_EVENT_CODES = frozenset({"HND-005", "HND-006", "HND-012", "HND-013"})
# Los unicos avisos que SLACK_MUTED_EVENT_CODES puede callar (el conector los
# registra y no los publica). Lista cerrada a proposito: HND-001, HND-005 y
# HND-012 piden que alguien del equipo haga algo y no se pueden callar.
MUTABLE_EVENT_CODES = frozenset({"HND-006", "HND-013", "IDL-001"})
_HANDOFF_WAIT_HEADLINES = {
    "HND-006": "Derivación sin respuesta del equipo",
    "HND-005": "Se cierra la ventana de 24 h de WhatsApp",
    "HND-012": "La persona volvió a escribir en una conversación pausada",
    "HND-013": "La conversación volvió al agente",
}
# Frases cerradas por motivo; un motivo que no esta aca sale como codigo.
_HANDOFF_REASON_TEXT = {
    "explicit_human_request": "pidió hablar con una persona",
    "policy_requires_human": "la política manda el caso a una persona",
    "commercial_exception": "excepción comercial",
    "health_condition": "consulta de salud",
    "agent_turn_failed": "el agente no pudo responder",
    "payment_link_purchase_already_approved": "ya compró y pidió el link",
    "payment_link_conversation_advanced": "la conversación avanzó después del link",
    "customer_link_request": "es clienta y pidió el link",
    "automation_paused": "conversación pausada",
    "safety_risk": "URGENTE: riesgo para la persona",
}


def _handoff_reason_text(reason_code: str | None) -> str:
    if reason_code is None:
        return "sin motivo"
    return _HANDOFF_REASON_TEXT.get(reason_code, f"`{reason_code}`")


def _slack_date(value: datetime) -> str:
    """Una fecha que Slack muestra en la hora de quien lee, con UTC de respaldo."""
    epoch = int(value.timestamp())
    fallback = value.astimezone(UTC).strftime("%Y-%m-%d %H:%MZ")
    return f"<!date^{epoch}^{{date_short_pretty}} {{time}}|{fallback}>"


def _render_handoff_wait(
    command: NotificationCommand,
    *,
    tenant_label: str,
    conversation_base_url: str | None,
) -> dict[str, Any]:
    """HND-005, HND-006, HND-012 y HND-013: una persona que espero al equipo.

    Una frase cerrada con el numero de conversacion, el motivo y las horas de
    espera (``count``), y en el HND-005 la hora en que se cierra la ventana
    (``deadline_at``). Nada de la persona viaja en el comando. Con la base de
    Chatwoot del tenant, el mismo boton que HND-001.
    """
    if (
        not isinstance(tenant_label, str)
        or not tenant_label
        or len(tenant_label) > 100
        or any(ord(character) < 32 or ord(character) == 127 for character in tenant_label)
        or any(character in tenant_label for character in "`<>&")
    ):
        raise ValueError("invalid_tenant_label")
    match = (
        _CHATWOOT_CONVERSATION_COMPONENT.fullmatch(command.component)
        if command.component is not None
        else None
    )
    if match is None:
        raise ValueError("handoff_wait_conversation_required")
    if command.event_code == "HND-005" and command.deadline_at is None:
        raise ValueError("handoff_wait_deadline_required")
    template = EVENT_TEMPLATES[command.event_code]
    conversation = match.group(1)
    hours = command.count if command.count is not None else 0
    reason = _handoff_reason_text(command.reason_code)
    since = _slack_date(command.occurred_at)
    if command.event_code == "HND-006":
        body = (
            f"La conversación *#{conversation}* lleva *{hours} h* esperando "
            f"respuesta del equipo (derivada {since}).\n"
            f"*Motivo:* {reason}."
        )
    elif command.event_code == "HND-005":
        assert command.deadline_at is not None
        body = (
            f"La conversación *#{conversation}* sigue sin respuesta del equipo "
            f"y la ventana de 24 h se cierra {_slack_date(command.deadline_at)}. "
            "Después de esa hora solo se le puede escribir con una plantilla.\n"
            f"*Motivo:* {reason} · derivada hace {hours} h."
        )
    elif command.event_code == "HND-013":
        body = (
            f"Nadie del equipo contestó la conversación *#{conversation}* en "
            f"*{hours} h* (derivada {since}) y la persona escribió después: "
            "la retomó el agente, sin prometer lo que motivó la derivación. "
            "Si alguien del equipo le escribe, el agente vuelve a pausarse.\n"
            f"*Motivo de la derivación:* {reason}."
        )
    else:
        body = (
            f"La conversación *#{conversation}* está pausada y la persona "
            f"escribió hace *{hours} h* ({since}). El equipo fue el último en "
            "escribirle y el agente no contesta mientras siga pausada."
        )
    headline = (
        f"[{template.severity}] {_HANDOFF_WAIT_HEADLINES[command.event_code]}"
        f" · {tenant_label}"
    )
    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": headline}},
        {"type": "section", "text": {"type": "mrkdwn", "text": body}},
        {
            "type": "context",
            "elements": [{"type": "mrkdwn", "text": f"`{command.event_code}`"}],
        },
    ]
    conversation_url = _conversation_url(command, conversation_base_url)
    if conversation_url is not None:
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "action_id": HANDOFF_CONVERSATION_LINK_ACTION_ID,
                        "text": {
                            "type": "plain_text",
                            "text": HANDOFF_CONVERSATION_LINK_LABEL,
                        },
                        "url": conversation_url,
                    }
                ],
            }
        )
    return {
        "text": headline,
        "blocks": blocks,
        "unfurl_links": False,
        "unfurl_media": False,
        "metadata": {
            "event_type": "supportmagician_operational_event",
            "event_payload": {
                "event_id": command.event_id,
                "event_code": command.event_code,
            },
        },
    }


def _conversation_url(
    command: NotificationCommand, conversation_base_url: str | None
) -> str | None:
    if conversation_base_url is None:
        return None
    base_url = validate_conversation_base_url(conversation_base_url)
    if command.component is None:
        return None
    match = _CHATWOOT_CONVERSATION_COMPONENT.fullmatch(command.component)
    if match is None:
        return None
    return f"{base_url}/{match.group(1)}"


def validate_conversation_base_url(value: object) -> str:
    """Accept only an https origin plus path, e.g. ``https://host/app/accounts/1/conversations``."""
    if not isinstance(value, str) or not value:
        raise ValueError("invalid_conversation_base_url")
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError:
        port = -1
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or port is not None
        or not parsed.path.strip("/")
        or parsed.query
        or parsed.fragment
        or any(ord(character) < 33 or ord(character) == 127 for character in value)
        or any(character in value for character in "<>|`\"'")
    ):
        raise ValueError("invalid_conversation_base_url")
    return value.rstrip("/")


def _render_pending_correlation(
    command: NotificationCommand, *, tenant_label: str
) -> dict[str, Any]:
    if (
        not isinstance(tenant_label, str)
        or not tenant_label
        or len(tenant_label) > 100
        or any(ord(character) < 32 or ord(character) == 127 for character in tenant_label)
        or any(character in tenant_label for character in "`<>&")
    ):
        raise ValueError("invalid_tenant_label")
    if command.subject_ref is None or not command.subject_ref.startswith("C-"):
        raise ValueError("correlation_case_id_required")
    try:
        case_id = str(UUID(command.subject_ref[2:]))
    except ValueError as exc:
        raise ValueError("correlation_case_id_required") from exc
    event_type, outcome = CODE_TO_EVENT_OUTCOME[command.event_code]
    copy = commercial_case_copy(event_type)
    title = copy.title(outcome)
    explanation = copy.problem(outcome)
    count = command.count or 0
    possible_people = (
        "No encontramos personas posibles."
        if count == 0
        else f"Encontramos {count} persona posible."
        if count == 1
        else f"Encontramos {count} personas posibles."
    )
    recommendation_text = _render_recommendation(command.recommendation)
    operator_instruction = (
        "revisá la evidencia y confirmá o corregí la sugerencia."
        if command.recommendation is not None
        else operator_task(copy, outcome)
    )
    headline = f"{title} · {tenant_label}"
    return {
        "text": headline,
        "blocks": [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": title,
                },
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f"*{tenant_label}*\n{copy.situation}\n\n"
                        f"*Cuál es el problema:* {explanation}\n"
                        f"{recommendation_text}"
                        f"*Qué tenés que hacer:* {operator_instruction}\n"
                        f"{possible_people}\n\n"
                        f"*Mientras esté pendiente:* {copy.impact}"
                    ),
                },
            },
            *(
                [
                    {
                        "type": "actions",
                        "elements": [
                            {
                                "type": "button",
                                "action_id": "review_operator_correlation",
                                "text": {"type": "plain_text", "text": copy.button},
                                "style": "primary",
                                "value": case_id,
                            }
                        ],
                    }
                ]
                if outcome != "unmatched"
                else []
            ),
        ],
        "metadata": {
            "event_type": "supportmagician_operational_event",
            "event_payload": {
                "event_id": command.event_id,
                "event_code": command.event_code,
                "case_id": case_id,
            },
        },
    }


def _render_recommendation(
    recommendation: CorrelationRecommendation | None,
) -> str:
    if recommendation is None:
        return ""
    evidence_lines = "\n".join(
        f"• {_recommendation_evidence_text(item)}" for item in recommendation.evidence
    )
    return (
        "*Sugerencia de la IA:* este caso probablemente pertenece a "
        f"*{recommendation.candidate_label}*.\n"
        f"*Por qué:*\n{evidence_lines}\n\n"
    )


def _recommendation_evidence_text(
    evidence: CorrelationRecommendationEvidence,
) -> str:
    if evidence.kind == "precheckout_time_proximity_minutes":
        return f"El preformulario se completó {evidence.value} minutos antes del evento."
    if evidence.kind == "nearest_precheckout_by_at_least_5m":
        return f"Es el preformulario más cercano al evento ({evidence.value} min)."
    return {
        "same_product_offer": "El producto y la oferta coinciden.",
        "chatwoot_phone_exact_match": "El teléfono coincide con una conversación previa verificada.",
        "chatwoot_email_exact_match": "El email coincide con un registro previo verificado.",
        "customer_confirmed_identity": "El cliente confirmó esta identidad.",
        "prior_verified_identity": "Existe una asociación de identidad verificada previamente.",
        "event_email_exact_match": "El email del evento coincide con esta persona.",
        "event_phone_exact_match": "El teléfono del evento coincide con esta persona.",
    }[evidence.kind]


def _validate_review_base_url(value: str | None) -> str:
    if not isinstance(value, str):
        raise ValueError("invalid_review_base_url")
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("invalid_review_base_url")
    return value.rstrip("/")
