"""El esquema de un flujo como dato (setter-flujo/v1).

Contrato: docs/contracts/flow-definition-v1.md («La definicion formal» y «Las
reglas del validador»); los items de una propuesta, docs/contracts/
flow-change-cycle-v1.md («Que lleva una propuesta»). Este modulo tiene los
tipos, el parseo estricto, las duraciones, las horas, la normalizacion, el
texto libre y el diff por JSON Pointer. Las reglas que cruzan flujos, el
catalogo de plantillas, las advertencias y el ciclo viven en
``flow_validator``.

Es puro: no lee el entorno, no hace red ni toca bases. Nada del bridge lo
importa todavia (pieza 1 de la 1b, el almacen).

Las rutas de los hallazgos son JSON Pointer sobre la lista de items de la
propuesta: ``/0/definicion/topes/bolsa`` es la bolsa del primer item.
"""

from __future__ import annotations

import copy
import functools
import hashlib
import json
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from types import MappingProxyType
from typing import Any
from zoneinfo import available_timezones

from .automation_expert_read import looks_like_identifier
from .flow_audience import (
    AUDIENCE_FORMS,
    DEFAULT_FORM_WINDOW,
    DEFAULT_PER_HOUR,
    DEFAULT_PER_OCCURRENCE,
    PROBLEM_INVALID,
    PROBLEM_MISSING,
    PROBLEM_UNKNOWN,
    Problem,
    EVENT_HOUR_VARIABLE,
    audience_form,
    check_audience_trigger,
    check_evento,
    check_para,
    check_ritmo,
)

SCHEMA = "setter-flujo/v1"

# Las formas. Se usan con fullmatch: un "$" de re acepta un salto de linea al
# final, y la base compara con el texto entero.
_FLOW_KEY = re.compile(r"[a-z][a-z0-9_]{1,39}")
_PRODUCT = re.compile(r"[a-z0-9][a-z0-9-]{0,127}")
_POOL = re.compile(r"[a-z][a-z0-9_-]{1,39}")
_DURATION = re.compile(r"(0|[1-9][0-9]{0,4})(m|h|d)")
_KEY_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
_HOUR = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")
_TEMPLATE_NAME = re.compile(r"[a-z0-9_]{1,512}")
_LANGUAGE = re.compile(r"[a-z]{2}(?:_[A-Z]{2})?")
# La forma del cupon que acepta el boton del seguimiento
# (followup_discount.COUPON_CODE_RE).
_COUPON = re.compile(r"[A-Za-z0-9_-]{1,64}")
# boton.cupon: personal es el codigo por persona que crea el worker del cupon en
# Hotmart y que vence (contrato 1.1, «Los pasos»). Tiene la forma de un codigo,
# asi que la forma no cambia; lo distinguen la regla 15 y la politica compilada.
PERSONAL_COUPON = "personal"
# entra.contesto_a: cualquier_plantilla (P22-1 de M16, esquema 1.3): entra donde la persona contesto una
# plantilla del recuperador, de cualquier flujo, registrado o no, del legado o nativo. Es la adopcion que
# exige hoy el seguimiento con cupon (inbound_adopted_template_conversation, 20261001000500:719-724;
# blocked_not_template_reply, 20261010000100:22-33). Una lista de flujos nombra solo flujos registrados
# (regla 10), y en una instancia sin el legado registrado (Maribel) no puede nombrar a quien adopto.
ANY_TEMPLATE = "cualquier_plantilla"
# A lo sumo dos cupones personales por camino: dos codigos por caso (regla del 17/10).
PERSONAL_COUPONS_PER_PATH = 2
# El codigo de Hotmart del medio de pago (CASHPAYMENT, MERCADO_PAGO...).
_PAYMENT_CODE = re.compile(r"[A-Z][A-Z0-9_]{1,39}")
# La etiqueta de Chatwoot de un segmento, como la valida el manifiesto (_CHATWOOT_LABEL).
_SEGMENT_LABEL = re.compile(r"[a-z0-9][a-z0-9_-]{0,254}")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_REF = re.compile(r"[a-z0-9][a-z0-9-]{0,127}")
# Las formas que exige _flow_change_findings_are_valid: el codigo con la forma
# de los motivos, y la ruta, un JSON Pointer (RFC 6901) vacio o con ~0 y ~1.
_CODE = re.compile(r"[a-z][a-z0-9_:]{0,79}")
_POINTER = re.compile(r"(/([^/~]|~[01])*)*")
_OK_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

EVENTS = ("carrito", "pago_fallido", "ficha_impresa", "ficha_vencida", "compra", "intencion")
RECOVERY_EVENTS = ("carrito", "pago_fallido", "ficha_impresa", "ficha_vencida", "intencion")
FICHA_EVENTS = ("ficha_impresa", "ficha_vencida")
LAST_SPEAKERS = ("agente", "persona")
CONVERSATION_STATES = ("abierta", "resuelta")
PERMISSIONS = ("formulario", "conversacion", "compra")
EXITS = ("compra", "contesta", "ficha_vencida")
# cuando, precio y vence (1.1) son las del bridge para A1, Z y el seguimiento del pago
# rechazado (cart_first_touch.CART_DISCOUNT_VARIABLES, cart_followups.CART_LAST_TOUCH_VARIABLES,
# payment_failure_followups.PAYMENT_FAILURE_FOLLOWUP_VARIABLES): cuando, el momento del
# intento, action.anchor_observed_at (cart_first_touch.py:144); precio, el precio del producto
# que declara la instancia (RECOVERY_DISCOUNT_PRICE, «USD 47»); vence, el vencimiento del cupon
# personal (cart_discount.cart_discount_values). Las dos horas se escriben en la zona del pais
# que sale del prefijo del telefono (country_for_phone y timezone_for_country,
# cart_discount.py:69-82), con la de CDMX si el prefijo no se reconoce.
# hora_evento (4.4, flow-audience-trigger-v1): la hora del ``evento`` declarado en un flujo de audiencia, en la
# zona del pais del telefono de cada persona (flow_audience.event_hour_text). Solo con ``evento`` (regla 1).
VARIABLES = ("nombre", "producto", "medio_de_pago", "cuando", "precio", "vence", "vencimiento",
             EVENT_HOUR_VARIABLE)
# F4 (2026-11-27, flag FLOW_LITERAL_VARIABLES_ENABLED): ademas de un nombre de VARIABLES, un elemento de
# ``variables`` puede ser ``{"texto": "…"}``, un texto fijo que el paso manda tal cual en ese marcador (la
# gramatica del masivo, flow_change_api._bulk_variables). Lo aprueba Dan entero en la pagina de aprobacion.
# D-F4.1: la forma vale con el flag de la instancia (InstanceView.literal_variables); apagado, el
# validador lo rechaza (invalid_value, con su motivo) y la base lo acepta siempre porque nadie lo escribe.
# D-F4.2: de 1 a 400 caracteres (los textos de los borradores de Maribel miden de 217 a 321), en una linea:
# sin salto de linea, tab ni cinco espacios seguidos (Meta rechaza el parametro, error 132018), sin «{{»
# (no es un marcador), sin link (va en un boton) y sin telefono ni mail (identifier_not_allowed, la regla del
# masivo).
LITERAL_KEY = "texto"
LITERAL_MAX_CHARS = 400
_LITERAL_LINK = re.compile(r"(?i)https?://|\bwww\.")
# Un dominio suelto (pay.hotmart.com/X, marca.com.mx): WhatsApp tambien lo vuelve link (template_request._BARE_DOMAIN).
_LITERAL_BARE_DOMAIN = re.compile(
    r"(?i)\b[a-z0-9-]+(\.[a-z0-9-]+)*\.(com|net|org|mx|ar|co|cl|pe|es|us|io|app|link|ly|me|info|site|online|"
    r"shop|store|page|gle|tv|biz|xyz)\b")
# Las que solo valen en un paso con cupon: hablan del cupon personal (regla 5).
COUPON_VARIABLES = ("precio", "vence")
# La que solo vale con un disparador de evento: es la hora del evento (regla 5).
EVENT_VARIABLES = ("cuando",)
# E-528 (C4, P25-1): el vencimiento de la ficha (el dia de impresion en CDMX mas 3, bridge.payment_slip),
# escrito en la zona del pais como el legado (payment_slip_first_touch). Vale solo con ficha_impresa (regla
# 5). No es vence, que es el vencimiento del cupon personal.
FICHA_VARIABLES = ("vencimiento",)
# E-528 (C4, P25-1, D-P25-1): la espera anclada al vencimiento de la ficha,
# ``esperar: {vencimiento: {dias_antes: 0|1, a_las: "HH:MM"}}``. El momento real lo decide el bridge
# (payment_slip_reminders.payment_slip_step_wait): el dia del vencimiento menos dias_antes, a la hora a_las
# de la persona. Una ficha vence el dia de impresion mas FICHA_DUE_DAYS (payment_slip.py:9-13).
DUE_ANCHOR = "vencimiento"
DUE_ANCHOR_KEYS = ("a_las", "dias_antes")
DUE_ANCHOR_DAYS_BEFORE = (0, 1)
FICHA_DUE_DAYS = 3
# T6 (4.3 parte 3, 20261128400000): la espera anclada al evento de un registro,
# ``esperar: {evento: {antes: <duracion>}}``, entre la confirmacion y el recordatorio. El momento real lo decide
# la base al reevaluar (``evento.el`` en ``evento.zona`` menos ``antes``). ``antes`` va de 15 minutos a 72 horas
# (D-REC.1).
EVENT_ANCHOR = "evento"
EVENT_ANCHOR_KEYS = ("antes",)
EVENT_ANCHOR_MIN_MINUTES = 15
EVENT_ANCHOR_MAX_MINUTES = 72 * 60
LINKS = ("checkout", "ficha")
CONDITION_DATA = ("ventana", "medio_de_pago", "tipo_de_rechazo", "rechazos", "descuento_previo")
WINDOW_VALUES = ("abierta", "cerrada")
# Los datos del pago rechazado (esquema 1.4, P-16, E-306): valen solo con el disparador pago_fallido
# (regla 5) y los llena la base al enviar (flow-engine-v2 §27). tipo_de_rechazo es
# payment_failure_refusal_kind del ultimo rechazo del recorrido (insufficient_funds es sin_saldo,
# declined es banco); rechazos, los del recorrido (uno o varios, como payment_failure_count del
# legado); descuento_previo, si la persona ya recibio de nosotros un descuento antes de este rechazo.
PAYMENT_FAILURE_CONDITION_DATA = ("tipo_de_rechazo", "rechazos", "descuento_previo")
CONDITION_VALUES: Mapping[str, tuple[str, ...]] = MappingProxyType({
    "ventana": WINDOW_VALUES,
    "tipo_de_rechazo": ("sin_saldo", "banco"),
    "rechazos": ("uno", "varios"),
    "descuento_previo": ("si", "no"),
})
# La cadena de condiciones (1.4): una condicion como unico paso del si_no de otra, hasta tres niveles, solo
# con pago_fallido. Es como se lee el orden de las cuatro versiones de ATT1 («si ya tenia el descuento, A;
# si no, si van dos rechazos, B; si no, si fue sin saldo, C; si no, D»). La mira la regla 7.
CONDITION_CHAIN_MAX_LEVELS = 3
REPEAT_UNITS = ("persona", "persona_y_oferta", "conversacion")
# cohorte (esquema 1.2, flow-engine-v2 §6): solo un flujo nativo, para los contactos de su cohorte.
FLOW_STATES = ("apagado", "prendido", "pausado", "cohorte")
COHORT = "cohorte"
# etiquetar (esquema 1.2, D4): la etiqueta cliente y una nota privada; lo ejecuta solo el motor nativo.
STEP_TYPES = ("esperar", "plantilla", "conversar", "condicion", "derivar", "etiquetar")
LABELS = ("cliente",)
# La etiqueta de un segmento (E-316, PR-C, segment-labels-v1): ademas de cliente, la de cada
# [[agente.segmentos]] con macro, si la instancia la pasa en InstanceView.segment_labels. La pone el motor
# nativo antes del primer envio, con cualquier disparador. Sus estados, calculados por quien arma la vista.
# libre (flow-chosen-labels-v1): una etiqueta de Chatwoot con su macro, que no es de un segmento vivo.
SEGMENT_LABEL_STATES = ("por_empezar", "vigente", "vencido", "sin_vigencia", "libre")
# nuevo (ciclo 1.7.0, flow-engine-v2 §7): crea un flujo nativo y lo publica en cohorte. No lleva flow_id.
ITEM_TYPES = ("version", "volver", "prender", "apagar", "nuevo")
# Ciclo 1.8.0: el unico valor de la clave a de un prender.
PRENDER_A_COHORT = "cohorte"
NEW_FLOW = "nuevo"
# El contrato del ciclo nombra tres; hasta el motor solo se acepta seguir
# (flow_validator, en_curso_not_supported).
IN_FLIGHT_POLICIES = ("seguir", "cancelar", "migrar")

NO_CAP = "sin_tope"
NEVER = "nunca"
ALWAYS = "siempre"
DRAFT = "borrador"
PUBLISHED = "publicada"
UNRESOLVED_VALUES = ("a_medir", "a_decidir")
TO_CREATE = "a_crear"

DEFAULT_VARIABLES = ("nombre", "producto")
NAME_MAX_CHARS = 60
GOAL_MAX_CHARS = 300
SILENCE_MAX_MINUTES = 30 * 24 * 60
DAY_MINUTES = 24 * 60
# La forma minima que la base mira en un item (_flow_change_items_are_valid).
DEFINITION_MAX_BYTES = 32 * 1024
ITEMS_MAX_BYTES = 256 * 1024
ITEMS_MAX = 10
CLIENT_OK_TEXT_MAX_CHARS = 120
# El esquema llega a unos siete niveles (pasos, condicion, rama, boton). Mas
# alla de esto la definicion se rechaza entera, antes de recorrerla.
MAX_DEPTH = 32
MAX_PATH_CHARS = 512
MAX_TEXT_CHARS = 300

_TOP_KEYS = (
    "esquema", "flujo", "producto", "nombre", "version", "estado", "dispara", "para", "entra",
    "pasos", "termina", "horario", "topes", "prioridad", "ritmo", "evento",
)
# Los disparadores (E-484): un evento, un silencio, o una de las tres formas del
# disparo por audiencia (flow_audience), que van con ``para`` y, opcional, ``ritmo``.
TRIGGER_KEYS = ("evento", "silencio") + AUDIENCE_FORMS + ("palabra_clave",)
# Z2 3.9 (keyword-flow-trigger-v1, D-Z2.1): ``dispara: {palabra_clave: <clave de una regla>}``. El flujo nombra
# la regla de ``keyword_rules`` (la clave de la regla aprobada en la pagina ``/w/``); la regla no nombra al
# flujo (D-39.1 sigue: una regla con ``flujo`` se rechaza). Lo admite el motor nativo cuando el primer mensaje
# de una conversacion que abrio la persona trae la palabra de esa regla.
KEYWORD_TRIGGER = "palabra_clave"
# La forma de la clave de una regla (``keyword_rules.parse_rule``): minusculas, digitos y guiones, hasta 64.
_KEYWORD_RULE_KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
# D-43.2 (4.3, confirmacion de registro): ``dispara: {evento: intencion, registro: <clave>}`` toma solo los
# envios de un formulario propio de registro cuyo ``evento`` es esa clave ([[formularios_propios]],
# ``tipo = "registro"``). No es otro disparador (``trigger_of`` sigue viendo ``intencion``): es un filtro del
# formulario que la regla 14 marca «todavia no» hasta que la base sepa rutearlo.
REGISTRATION_KEY = "registro"
_REGISTRATION_EVENT = re.compile(r"[a-z0-9][a-z0-9-]{2,39}")
# La misma forma, para quien la necesita afuera (el motor nativo, 4.3 parte 2; la base: 20261127500000).
REGISTRATION_EVENT = _REGISTRATION_EVENT
_STEP_KEYS: Mapping[str, tuple[str, ...]] = {
    "esperar": ("esperar",),
    "plantilla": ("plantilla", "idioma", "variables", "boton"),
    "conversar": ("conversar",),
    "condicion": ("condicion", "entonces", "si_no"),
    "derivar": ("derivar",),
    "etiquetar": ("etiquetar",),
}
_UNIT_MINUTES = {"m": 1, "h": 60, "d": DAY_MINUTES}

KIND_FORM = "forma"
KIND_PROTECTION = "proteccion"
KIND_NOT_YET = "todavia_no"
KIND_CYCLE = "ciclo"
KIND_WARNING = "advertencia"
FINDING_KINDS = (KIND_FORM, KIND_PROTECTION, KIND_NOT_YET, KIND_CYCLE, KIND_WARNING)


# ---------------------------------------------------------------------------
# Los hallazgos.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Finding:
    """Un bloqueo o una advertencia, con la forma que acepta la base.

    ``to_json`` da lo que acepta ``_flow_change_findings_are_valid``: las
    claves ``rule``, ``code``, ``kind`` y ``path`` siempre, y ``limit``,
    ``reason`` y ``alternative`` cuando hay texto.
    """

    rule: int | None
    code: str
    kind: str
    path: str
    limit: str | None = None
    reason: str | None = None
    alternative: str | None = None

    def __post_init__(self) -> None:
        if self.rule is not None and (not _is_int(self.rule) or not 1 <= self.rule <= 17):
            raise ValueError("finding_rule_invalid")
        if not isinstance(self.code, str) or not _CODE.fullmatch(self.code):
            raise ValueError("finding_code_invalid")
        if self.kind not in FINDING_KINDS:
            raise ValueError("finding_kind_invalid")
        if not isinstance(self.path, str) or len(self.path) > MAX_PATH_CHARS or not _POINTER.fullmatch(
            self.path
        ):
            raise ValueError("finding_path_invalid")
        for text in (self.limit, self.reason, self.alternative):
            if text is not None and not is_clean_text(text, MAX_TEXT_CHARS):
                raise ValueError("finding_text_invalid")

    def to_json(self) -> dict[str, object]:
        out: dict[str, object] = {
            "rule": self.rule, "code": self.code, "kind": self.kind, "path": self.path,
        }
        if self.limit is not None:
            out["limit"] = self.limit
        if self.reason is not None:
            out["reason"] = self.reason
        if self.alternative is not None:
            out["alternative"] = self.alternative
        return out

    @property
    def item_index(self) -> int | None:
        """El indice del item al que apunta la ruta, si apunta a uno."""
        parts = self.path.split("/")
        if len(parts) >= 2 and parts[1].isascii() and parts[1].isdigit():
            return int(parts[1])
        return None

    @property
    def definition_path(self) -> str | None:
        """La ruta adentro de la definicion del item (``/topes/bolsa``), o None."""
        parts = self.path.split("/")
        if len(parts) >= 3 and self.item_index is not None and parts[2] == "definicion":
            return "".join("/" + part for part in parts[3:])
        return None


@dataclass(frozen=True)
class CodeSpec:
    """Un codigo del catalogo cerrado, con su regla, su tipo y sus textos."""

    code: str
    rule: int | None
    kind: str
    reason: str
    limit: str | None = None
    alternative: str | None = None

    def at(self, path: str, *, reason: str | None = None, alternative: str | None = None) -> Finding:
        return Finding(
            rule=self.rule, code=self.code, kind=self.kind, path=path, limit=self.limit,
            reason=reason if reason is not None else self.reason,
            alternative=alternative if alternative is not None else self.alternative,
        )


def _spec(code: str, rule: int | None, kind: str, reason: str, *,
          limit: str | None = None, alternative: str | None = None) -> CodeSpec:
    return CodeSpec(code=code, rule=rule, kind=kind, reason=reason, limit=limit,
                    alternative=alternative)


UNKNOWN_KEY = _spec(
    "unknown_key", 1, KIND_FORM,
    "Esa clave no está en el esquema setter-flujo/v1, y una clave desconocida rechaza la definición entera.",
    alternative="Sacar la clave, o escribirla con el nombre que tiene en el esquema.",
)
INVALID_VALUE = _spec(
    "invalid_value", 1, KIND_FORM,
    "El valor no tiene la forma que el esquema pide para esa clave.",
    alternative="Escribirlo con una de las formas de la definición formal del esquema.",
)
DUPLICATE_KEY = _spec(
    "duplicate_key", 1, KIND_FORM,
    "La misma clave aparece dos veces en un objeto: lo que se aprobaría no sería exactamente lo que se guarda.",
    alternative="Dejar la clave una sola vez.",
)
REQUIRED_KEY_MISSING = _spec(
    "required_key_missing", 1, KIND_FORM,
    "Falta una clave obligatoria, y no tiene un valor por defecto que se pueda completar.",
    alternative="Completarla.",
)
REQUIRED_KEY_MISSING_CYCLE = _spec(
    "required_key_missing", None, KIND_CYCLE,
    "Un flujo con versión recibe la definición completa, desde la versión publicada y sin valores por defecto.",
    alternative="Copiar la clave de la versión publicada.",
)
VERSION_SET_BY_CYCLE = _spec(
    "version_set_by_cycle", 1, KIND_FORM,
    "La versión y el estado los pone el ciclo al publicar, nunca la conversación.",
    alternative="Sacar version y dejar estado en borrador.",
)
DEFAULT_POOL_INVALID = _spec(
    "default_pool_invalid", 1, KIND_FORM,
    "La bolsa por defecto, <producto>-<flujo>, no cumple la forma de una bolsa: empieza con una letra y tiene hasta 40 caracteres.",
    alternative="Escribir topes.bolsa.",
)
IDENTIFIER_NOT_ALLOWED = _spec(
    "identifier_not_allowed", None, KIND_CYCLE,
    "El texto tiene un tramo con forma de teléfono o un mail, y en una definición no van datos de una persona.",
    alternative="Escribirlo sin el teléfono ni el mail.",
)

# Los codigos que emite este modulo. flow_validator suma los suyos y arma el
# catalogo cerrado.
DEFINITION_CODES: tuple[CodeSpec, ...] = (
    UNKNOWN_KEY, INVALID_VALUE, DUPLICATE_KEY, REQUIRED_KEY_MISSING, REQUIRED_KEY_MISSING_CYCLE,
    VERSION_SET_BY_CYCLE, DEFAULT_POOL_INVALID, IDENTIFIER_NOT_ALLOWED,
)


# ---------------------------------------------------------------------------
# Las formas sueltas.
# ---------------------------------------------------------------------------

def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def is_unresolved(value: object) -> bool:
    """``a_medir`` o ``a_decidir``: un valor que todavia no se sabe."""
    return isinstance(value, str) and value in UNRESOLVED_VALUES


@dataclass(frozen=True)
class TemplateLiteral:
    """El texto fijo de un marcador (``{"texto": "…"}`` en ``variables``, F4), como lo lleva el bridge.

    Es hashable a proposito: el envio nativo arma conjuntos con las variables del paso.
    """

    text: str


def is_literal_variable(value: object) -> bool:
    """Si el elemento de ``variables`` tiene la forma del texto fijo: un objeto con ``texto`` solo, de texto."""
    return isinstance(value, Mapping) and set(value) == {LITERAL_KEY} and isinstance(value[LITERAL_KEY], str)


def literal_text_problem(text: object) -> str | None:
    """Lo que tiene mal el texto fijo de un marcador (D-F4.2), o None. El telefono y el mail los mira aparte la
    regla de identificadores (``identifier_not_allowed``)."""
    if not isinstance(text, str) or not text.strip() or len(text) > LITERAL_MAX_CHARS:
        return f"El texto fijo de una variable va de 1 a {LITERAL_MAX_CHARS} caracteres."
    if any(character in text for character in "\n\r\t") or "     " in text:
        return "El texto fijo va en una línea: sin saltos de línea, tabs ni cinco espacios seguidos (Meta lo rechaza)."
    if "{{" in text:
        return "El texto fijo no lleva «{{»: no es un marcador de la plantilla."
    if _LITERAL_LINK.search(text) or _LITERAL_BARE_DOMAIN.search(text):
        return "El texto fijo no lleva links: un link va en un botón."
    return None


def literal_from_variable(value: object) -> TemplateLiteral | None:
    """El ``TemplateLiteral`` de un elemento de ``variables`` bien formado (forma y D-F4.2), o None."""
    if not is_literal_variable(value):
        return None
    assert isinstance(value, Mapping)
    text = value[LITERAL_KEY]
    if literal_text_problem(text) is not None or has_control_or_format(text) or looks_like_identifier(text):
        return None
    return TemplateLiteral(text)


def variable_label(value: object) -> str:
    """Como se nombra un elemento de ``variables`` en un texto para una persona: el nombre, o el texto fijo."""
    if isinstance(value, TemplateLiteral):
        return f"«{value.text}»"
    if is_literal_variable(value):
        assert isinstance(value, Mapping)
        return f"«{value[LITERAL_KEY]}»"
    return str(value)


def parse_duration(value: object) -> int | None:
    """Los minutos de una duracion (``0m``, ``60m``, ``24h``, ``1d``), o None."""
    if not isinstance(value, str):
        return None
    match = _DURATION.fullmatch(value)
    if match is None:
        return None
    return int(match.group(1)) * _UNIT_MINUTES[match.group(2)]


def parse_due_anchor(value: object) -> tuple[int, int] | None:
    """``(dias_antes, minutos de a_las)`` de una espera anclada al vencimiento, o None (E-528, P25-1).

    La forma es exacta: ``{vencimiento: {dias_antes: 0|1, a_las: "HH:MM"}}``, sin otras claves.
    """
    if not isinstance(value, Mapping) or set(value) != {DUE_ANCHOR}:
        return None
    anchor = value[DUE_ANCHOR]
    if not isinstance(anchor, Mapping) or set(anchor) != set(DUE_ANCHOR_KEYS):
        return None
    days = anchor.get("dias_antes")
    if not _is_int(days) or days not in DUE_ANCHOR_DAYS_BEFORE:
        return None
    hour = parse_hour(anchor.get("a_las"))
    return None if hour is None else (days, hour)


def parse_event_anchor(value: object) -> int | None:
    """Los minutos de ``antes`` de una espera anclada al evento de un registro, o None (T6, 20261128400000).

    La forma es exacta: ``{evento: {antes: <duracion>}}``, sin otras claves, con ``antes`` de 15m a 72h.
    """
    if not isinstance(value, Mapping) or set(value) != {EVENT_ANCHOR}:
        return None
    anchor = value[EVENT_ANCHOR]
    if not isinstance(anchor, Mapping) or set(anchor) != set(EVENT_ANCHOR_KEYS):
        return None
    minutes = parse_duration(anchor.get("antes"))
    if minutes is None or not EVENT_ANCHOR_MIN_MINUTES <= minutes <= EVENT_ANCHOR_MAX_MINUTES:
        return None
    return minutes


def is_registration_dispara(trigger: object) -> bool:
    """``{evento: intencion, registro: <clave>}`` y nada mas, con la clave del esquema (4.3, D-43.6)."""
    return (isinstance(trigger, Mapping) and set(trigger) == {"evento", REGISTRATION_KEY}
            and trigger.get("evento") == "intencion" and isinstance(trigger.get(REGISTRATION_KEY), str)
            and _REGISTRATION_EVENT.fullmatch(trigger[REGISTRATION_KEY]) is not None)


def due_anchor_max_minutes(value: object) -> int | None:
    """Lo mas que puede esperar una espera anclada, contado desde la impresion; None si no lo es.

    Desde la medianoche del dia de impresion hasta el dia del vencimiento menos ``dias_antes`` a ``a_las``:
    cota de arriba para la regla 12 (``termina.vence`` despues de las esperas).
    """
    anchor = parse_due_anchor(value)
    if anchor is None:
        return None
    days, hour = anchor
    return (FICHA_DUE_DAYS - days) * DAY_MINUTES + hour


def parse_hour(value: object) -> int | None:
    """Los minutos desde la medianoche de una hora ``HH:MM``, o None."""
    if not isinstance(value, str):
        return None
    match = _HOUR.fullmatch(value)
    if match is None:
        return None
    return int(match.group(1)) * 60 + int(match.group(2))


# Lo que no entra en ninguna cadena de un item: los controles (Cc), los de
# formato y direccion (Cf), un sustituto UTF-16 suelto (Cs, de U+D800 a U+DFFF:
# no se puede escribir en UTF-8 ni guardar en un jsonb) y los separadores de
# linea y de parrafo (Zl y Zp, U+2028 y U+2029: el texto es de una linea).
_FORBIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})


def has_control_or_format(text: str) -> bool:
    """Si el texto tiene un caracter de categoria Unicode Cc, Cf, Cs, Zl o Zp.

    Es mas amplio que la clase de la base (``_flow_store_free_text_is_valid``),
    a proposito: incluye U+200D, asi que un emoji compuesto no entra.
    """
    return any(unicodedata.category(character) in _FORBIDDEN_CATEGORIES for character in text)


def is_clean_text(text: object, max_chars: int) -> bool:
    """Texto de una linea, sin controles ni bidi, de 1 a ``max_chars`` caracteres."""
    return (
        isinstance(text, str)
        and bool(text.strip())
        and len(text) <= max_chars
        and not has_control_or_format(text)
    )


@functools.lru_cache(maxsize=1)
def _iana_zones() -> frozenset[str]:
    return frozenset(available_timezones())


def is_iana_zone(value: object) -> bool:
    return isinstance(value, str) and value in _iana_zones()


def is_flow_key(value: object) -> bool:
    return isinstance(value, str) and _FLOW_KEY.fullmatch(value) is not None


def is_product_ref(value: object) -> bool:
    return isinstance(value, str) and _PRODUCT.fullmatch(value) is not None


def is_pool(value: object) -> bool:
    return isinstance(value, str) and _POOL.fullmatch(value) is not None


def is_template_name(value: object) -> bool:
    return isinstance(value, str) and _TEMPLATE_NAME.fullmatch(value) is not None


def is_coupon_code(value: object) -> bool:
    return isinstance(value, str) and _COUPON.fullmatch(value) is not None


def is_personal_coupon(value: object) -> bool:
    """Si ``boton.cupon`` es el codigo por persona (``personal``), no un codigo fijo."""
    return value == PERSONAL_COUPON


def is_flow_id(value: object) -> bool:
    return isinstance(value, str) and _UUID.fullmatch(value) is not None


def parse_flow_ref(value: object, own_product: str | None) -> tuple[str, str] | None:
    """(producto, flujo) de una referencia: ``carrito`` o ``att2/carrito``.

    Sin producto propio, una referencia sin producto no se puede resolver.
    """
    if not isinstance(value, str):
        return None
    if "/" in value:
        product, _, key = value.partition("/")
        if is_product_ref(product) and is_flow_key(key):
            return product, key
        return None
    if is_flow_key(value) and own_product is not None:
        return own_product, value
    return None


def is_flow_ref_shape(value: object) -> bool:
    if not isinstance(value, str):
        return False
    if "/" in value:
        product, _, key = value.partition("/")
        return is_product_ref(product) and is_flow_key(key)
    return is_flow_key(value)


def step_type(step: object) -> str | None:
    """El tipo de un paso: la unica clave de tipo que tiene, o None."""
    if not isinstance(step, Mapping):
        return None
    types = [kind for kind in STEP_TYPES if kind in step]
    return types[0] if len(types) == 1 else None


def condition_chain(step: object) -> tuple[tuple[Mapping[str, Any] | None, object], ...] | None:
    """Las ramas de una cadena de condiciones (1.4), en el orden en que se eligen; None si no es una condicion.

    Cada rama es ``(condicion, pasos)``: la primera cuya condicion se cumple gana, y la ultima, con
    ``None``, es el ``si_no`` final (``[]`` si falta). Sigue el ``si_no`` mientras su unico paso sea otra
    condicion, hasta ``CONDITION_CHAIN_MAX_LEVELS`` niveles; una condicion mas abajo queda como pasos de
    la ultima rama (la regla 7 la frena). No valida la forma: la mira la regla 1.
    """
    if step_type(step) != "condicion":
        return None
    branches: list[tuple[Mapping[str, Any] | None, object]] = []
    current: object = step
    while True:
        assert isinstance(current, Mapping)
        condition = current.get("condicion")
        branches.append((condition if isinstance(condition, Mapping) else None, current.get("entonces")))
        rest = current.get("si_no", [])
        if (len(branches) < CONDITION_CHAIN_MAX_LEVELS and isinstance(rest, list) and len(rest) == 1
                and step_type(rest[0]) == "condicion"):
            current = rest[0]
            continue
        branches.append((None, rest))
        return tuple(branches)


def depth_of(value: object) -> int:
    """Los niveles de anidamiento de un valor JSON, sin recursion."""
    deepest = 0
    stack: list[tuple[object, int]] = [(value, 0)]
    while stack:
        current, level = stack.pop()
        if isinstance(current, Mapping):
            children: Iterable[object] = current.values()
        elif isinstance(current, list):
            children = current
        else:
            deepest = max(deepest, level)
            continue
        deepest = max(deepest, level + 1)
        if level + 1 > MAX_DEPTH + 1:
            return level + 1
        stack.extend((child, level + 1) for child in children)
    return deepest


def json_size(value: object) -> int | None:
    """Los bytes del texto de un ``jsonb`` de Postgres (separadores con espacio, UTF-8).

    None si el valor no es JSON: un ``NaN``, un objeto de Python o un sustituto
    UTF-16 suelto, que no se puede escribir en UTF-8 (``UnicodeEncodeError``).
    """
    try:
        text = json.dumps(value, ensure_ascii=False, separators=(", ", ": "), allow_nan=False)
        return len(text.encode("utf-8"))
    except (TypeError, ValueError, RecursionError):
        return None


# ---------------------------------------------------------------------------
# JSON Pointer.
# ---------------------------------------------------------------------------

Segment = str | int


def json_pointer(segments: Iterable[Segment]) -> str:
    """Un JSON Pointer (RFC 6901): ``~`` se escribe ``~0`` y ``/``, ``~1``."""
    return "".join(
        "/" + str(segment).replace("~", "~0").replace("/", "~1") for segment in segments
    )


def finding_path(segments: Sequence[Segment]) -> str:
    """La ruta de un hallazgo: hasta 512 caracteres y sin controles.

    Una clave desconocida puede traer cualquier cosa. Si la ruta no entra o
    tiene un control, el hallazgo apunta al padre.
    """
    current = list(segments)
    while current:
        pointer = json_pointer(current)
        if len(pointer) <= MAX_PATH_CHARS and not has_control_or_format(pointer):
            return pointer
        current.pop()
    return ""


_MISSING = object()


def _json_equal(left: object, right: object) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        return left.keys() == right.keys() and all(_json_equal(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_json_equal(a, b) for a, b in zip(left, right))
    if isinstance(left, (Mapping, list)) or isinstance(right, (Mapping, list)):
        return False
    return type(left) is type(right) and left == right


def json_equal(left: object, right: object) -> bool:
    """Igualdad de JSON: ``1`` no es ``true`` ni ``1.0``, y el orden de las claves no importa."""
    return _json_equal(left, right)


@dataclass(frozen=True)
class Change:
    """Una diferencia campo por campo: la ruta, el valor de antes y el de despues."""

    path: str
    before: object
    after: object


def diff(before: object, after: object, *, prefix: Sequence[Segment] = ()) -> tuple[Change, ...]:
    """Las diferencias entre dos valores JSON, por JSON Pointer.

    Una clave que falta de un lado va con ``None`` de ese lado y ``present``
    en la otra; una lista se compara posicion por posicion.
    """
    changes: list[Change] = []
    stack: list[tuple[tuple[Segment, ...], object, object]] = [(tuple(prefix), before, after)]
    while stack:
        segments, left, right = stack.pop()
        if isinstance(left, Mapping) and isinstance(right, Mapping):
            keys = list(left) + [key for key in right if key not in left]
            for key in reversed(keys):
                stack.append((segments + (key,), left.get(key, _MISSING), right.get(key, _MISSING)))
            continue
        if isinstance(left, list) and isinstance(right, list):
            for index in reversed(range(max(len(left), len(right)))):
                stack.append((
                    segments + (index,),
                    left[index] if index < len(left) else _MISSING,
                    right[index] if index < len(right) else _MISSING,
                ))
            continue
        if left is _MISSING and right is _MISSING:
            continue
        if left is _MISSING or right is _MISSING or not _json_equal(left, right):
            changes.append(Change(
                path=json_pointer(segments),
                before=None if left is _MISSING else left,
                after=None if right is _MISSING else right,
            ))
    return tuple(changes)


# ---------------------------------------------------------------------------
# El parseo estricto.
# ---------------------------------------------------------------------------

class StrictJSONError(ValueError):
    """El JSON no se puede leer (``invalid_json``) o repite una clave (``duplicate_key``)."""

    def __init__(self, code: str, path: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.path = path

    @property
    def finding(self) -> Finding | None:
        """El hallazgo de la regla 1 para una clave repetida, con su ruta en el documento."""
        if self.code != DUPLICATE_KEY.code:
            return None
        return DUPLICATE_KEY.at(self.path)


class _DuplicatedObject(dict):  # type: ignore[type-arg]
    duplicate_key: str = ""


def _object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    seen: dict[str, Any] = {}
    duplicate: str | None = None
    for key, value in pairs:
        if key in seen and duplicate is None:
            duplicate = key
        seen[key] = value
    if duplicate is None:
        return seen
    marked = _DuplicatedObject(seen)
    marked.duplicate_key = duplicate
    return marked


def _reject_constant(name: str) -> object:
    raise ValueError(f"non_finite_number:{name}")


def _finite_float(text: str) -> float:
    value = float(text)
    if value in (float("inf"), float("-inf")) or value != value:
        raise ValueError("non_finite_number")
    return value


def _is_utf8_text(text: str) -> bool:
    """Si el texto se puede escribir en UTF-8: no tiene un sustituto UTF-16 suelto."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _has_lone_surrogate(value: object) -> bool:
    """Si alguna clave o cadena del valor JSON tiene un sustituto UTF-16 suelto."""
    stack: list[object] = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, str):
            if not _is_utf8_text(current):
                return True
        elif isinstance(current, dict):
            if not all(_is_utf8_text(key) for key in current):
                return True
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
    return False


def loads_strict(text: str | bytes) -> Any:
    """Lee JSON sin perdonar: una clave repetida es ``duplicate_key``, con su ruta.

    ``NaN``, ``Infinity`` y un numero que no entra en un float son
    ``invalid_json``, y tambien un sustituto UTF-16 suelto en una clave o en
    una cadena (``\\ud83d`` sin su pareja): ``json.loads`` lo decodifica, pero
    no es texto, no se escribe en UTF-8 y un ``jsonb`` no lo guarda. Los
    enteros quedan ``int``; que un valor sea entero y no ``bool`` ni ``float``
    lo mira la regla de cada clave.
    """
    if isinstance(text, (bytes, bytearray)):
        try:
            text = bytes(text).decode("utf-8")
        except UnicodeDecodeError as error:
            raise StrictJSONError("invalid_json") from error
    if not isinstance(text, str):
        raise StrictJSONError("invalid_json")
    try:
        value = json.loads(
            text, object_pairs_hook=_object_pairs, parse_constant=_reject_constant,
            parse_float=_finite_float,
        )
    except (ValueError, RecursionError) as error:
        raise StrictJSONError("invalid_json") from error
    # Un documento con un sustituto suelto no es texto: se rechaza entero, antes
    # que una clave repetida.
    if _has_lone_surrogate(value):
        raise StrictJSONError("invalid_json")
    # La primera clave repetida, en el orden del documento.
    stack: list[tuple[tuple[Segment, ...], object]] = [((), value)]
    while stack:
        segments, current = stack.pop()
        if isinstance(current, _DuplicatedObject):
            raise StrictJSONError(
                DUPLICATE_KEY.code, finding_path(segments + (current.duplicate_key,)),
            )
        if isinstance(current, dict):
            stack.extend((segments + (key,), child) for key, child in reversed(list(current.items())))
        elif isinstance(current, list):
            stack.extend((segments + (index,), child) for index, child in reversed(list(enumerate(current))))
    return value


# ---------------------------------------------------------------------------
# La instancia, el catalogo y el mundo.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class InstanceRuntime:
    """Lo que el bridge de esta instancia ejecuta de verdad (E-353).

    La definicion puede ser valida y el flujo no salir nunca: el primer contacto nativo solo corre con
    ``FLOW_ENGINE_NATIVE_INTENT_ENABLED``, el silencio nativo solo con su barredor y en el producto
    principal, y un carrito con ruta en ``motor`` va al legado si el bridge no corre sus toques. Lo arma ``create_app`` con su configuracion; ``None`` en la vista (el comando del
    operador, que corre afuera del bridge) es «no se sabe», y el validador no bloquea por lo que no sabe.
    """

    engine_enabled: bool
    native_intent_enabled: bool
    native_silence_sweeper: bool
    cart_touches: bool
    main_product: str

    def __post_init__(self) -> None:
        if not all(isinstance(value, bool) for value in (
                self.engine_enabled, self.native_intent_enabled, self.native_silence_sweeper, self.cart_touches)):
            raise ValueError("instance_runtime_invalid")
        if not is_product_ref(self.main_product):
            raise ValueError("instance_runtime_invalid")

    def to_json(self) -> dict[str, Any]:
        return {"engine_enabled": self.engine_enabled, "native_intent_enabled": self.native_intent_enabled,
                "native_silence_sweeper": self.native_silence_sweeper, "cart_touches": self.cart_touches,
                "main_product": self.main_product}


@dataclass(frozen=True)
class InstanceView:
    """La instancia: el par (tenant, aliada), sus productos y la zona por defecto.

    No supone un solo producto. En esta pieza los productos los da quien
    llama; la fuente (los bindings activos o el manifiesto) es de la pieza 2.
    """

    tenant_ref: str
    ally_ref: str
    products: frozenset[str]
    time_zone: str | None = None
    # E-316: las etiquetas de segmento que puede poner etiquetar, cada una con su estado a la hora de
    # armar la vista (el validador no mira el reloj). Vacio: solo cliente, como antes.
    segment_labels: tuple[tuple[str, str], ...] = ()
    # E-353: lo que ejecuta el bridge de la instancia. None: no se sabe, y no se bloquea por eso.
    runtime: InstanceRuntime | None = None
    # E-370: las plantillas con su imagen de encabezado declarada en el manifiesto. Vacio: ninguna.
    template_images: frozenset[str] = frozenset()
    # G1-17 E4 (template-header-media-v1): las plantillas con un video de encabezado publicado en la capa
    # (solo con TEMPLATE_MEDIA_LAYER_ENABLED y TEMPLATE_VIDEO_HEADER_ENABLED). Vacio: ninguna, como antes.
    template_videos: frozenset[str] = frozenset()
    # G1-17 E4: los formatos de encabezado que el equipo puede cargar con el AE (``IMAGE`` con
    # TEMPLATE_MEDIA_LAYER_ENABLED; ``VIDEO`` ademas con TEMPLATE_VIDEO_HEADER_ENABLED). Para ellos, el bloqueo de un
    # medio sin declarar dice que se carga con el AE. Vacio (el default): el texto de antes.
    template_media_formats: frozenset[str] = frozenset()
    # F4 (D-F4.1): FLOW_LITERAL_VARIABLES_ENABLED del bridge. False (el default, y el comando del operador sin
    # la clave): un ``{"texto": …}`` en variables es invalid_value, como antes de F4.
    literal_variables: bool = False
    # Z2 3.9 (keyword-flow-trigger-v1): las claves de las reglas de palabra clave que el bridge sirve ahora.
    # None: no se sabe (sin KEYWORD_RULES_ENABLED, o quien llama no las tiene), y no se bloquea por eso.
    keyword_rules: frozenset[str] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.literal_variables, bool):
            raise ValueError("instance_literal_variables_invalid")
        if self.keyword_rules is not None and (not isinstance(self.keyword_rules, frozenset) or not all(
            is_keyword_rule_key(key) for key in self.keyword_rules
        )):
            raise ValueError("instance_keyword_rules_invalid")
        if not isinstance(self.template_images, frozenset) or not all(
            isinstance(name, str) for name in self.template_images
        ):
            raise ValueError("instance_template_images_invalid")
        if not isinstance(self.template_videos, frozenset) or not all(
            isinstance(name, str) for name in self.template_videos
        ) or self.template_videos & self.template_images:
            raise ValueError("instance_template_videos_invalid")
        if not isinstance(self.template_media_formats, frozenset) or not self.template_media_formats <= {
            "IMAGE", "VIDEO"
        }:
            raise ValueError("instance_template_media_formats_invalid")
        if not isinstance(self.tenant_ref, str) or not _REF.fullmatch(self.tenant_ref):
            raise ValueError("instance_tenant_ref_invalid")
        if not isinstance(self.ally_ref, str) or not _REF.fullmatch(self.ally_ref):
            raise ValueError("instance_ally_ref_invalid")
        if not isinstance(self.products, frozenset) or not self.products or not all(
            is_product_ref(product) for product in self.products
        ):
            raise ValueError("instance_products_invalid")
        if self.time_zone is not None and not isinstance(self.time_zone, str):
            raise ValueError("instance_time_zone_invalid")
        if not isinstance(self.segment_labels, tuple) or not all(
            isinstance(entry, tuple) and len(entry) == 2
            and isinstance(entry[0], str) and _SEGMENT_LABEL.fullmatch(entry[0]) is not None
            and entry[0] not in LABELS and not entry[0].startswith("automation_")
            and entry[1] in SEGMENT_LABEL_STATES
            for entry in self.segment_labels
        ) or len({entry[0] for entry in self.segment_labels}) != len(self.segment_labels):
            raise ValueError("instance_segment_labels_invalid")

    @property
    def segment_label_states(self) -> Mapping[str, str]:
        """La etiqueta de cada segmento que etiquetar puede poner, con su estado."""
        return MappingProxyType(dict(self.segment_labels))

    @property
    def labels(self) -> tuple[str, ...]:
        """Lo que etiquetar acepta en esta instancia: cliente y las de sus segmentos."""
        return LABELS + tuple(label for label, _ in self.segment_labels)

    @property
    def single_product(self) -> str | None:
        return next(iter(self.products)) if len(self.products) == 1 else None


@dataclass(frozen=True)
class TemplateCatalog:
    """El catalogo de plantillas de la bandeja, como lo publica Chatwoot.

    ``catalog_sha256`` es el sha256 del JSON canonico de ``message_templates``
    (claves ordenadas, sin espacios, UTF-8): la huella de lo que se miro.
    """

    templates: tuple[Mapping[str, Any], ...]
    catalog_sha256: str

    @classmethod
    def from_inbox_payload(cls, payload: object) -> TemplateCatalog:
        """Lee ``GET /inboxes/<id>`` de Chatwoot.

        Sin ``message_templates``, o con algo que no se puede escribir como JSON
        en UTF-8 (un sustituto UTF-16 suelto, un valor que no es JSON), no hay
        huella de lo que se miro: ``ValueError("template_catalog_unavailable")``.
        """
        if not isinstance(payload, Mapping):
            raise ValueError("template_catalog_unavailable")
        templates = payload.get("message_templates")
        if not isinstance(templates, list):
            raise ValueError("template_catalog_unavailable")
        try:
            canonical = json.dumps(templates, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            fingerprint = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        except (TypeError, ValueError, RecursionError) as error:
            raise ValueError("template_catalog_unavailable") from error
        return cls(
            templates=tuple(template for template in templates if isinstance(template, Mapping)),
            catalog_sha256=fingerprint,
        )

    def named(self, name: str) -> tuple[Mapping[str, Any], ...]:
        return tuple(template for template in self.templates if template.get("name") == name)

    def languages(self, name: str) -> tuple[str, ...]:
        """Los idiomas en que la plantilla esta en el catalogo, sin repetir."""
        found: list[str] = []
        for template in self.named(name):
            language = template.get("language")
            if isinstance(language, str) and language.strip() not in found:
                found.append(language.strip())
        return tuple(found)


# Quien ejecuta un flujo, como lo dice ``read_flow_store_v1`` desde 20261108000100 (``route_executor``): el
# motor, el legado o nadie (None: el flujo no tiene ruta). ``ROUTE_NOT_READ`` es una foto sin ese dato
# (la base todavia sin la migracion, o una prueba): no se sabe, y el validador no bloquea por lo que no sabe.
ROUTE_MOTOR = "motor"
ROUTE_LEGACY = "legado"
ROUTE_NOT_READ = "no_leida"
_ROUTE_EXECUTORS = (ROUTE_MOTOR, ROUTE_LEGACY, ROUTE_NOT_READ, None)


@dataclass(frozen=True)
class WorldFlow:
    """Un flujo de la instancia en el almacen: su control y sus versiones publicadas.

    ``versions`` son las definiciones publicadas, normalizadas, con su numero.
    Tiene que traer al menos la activa, la mas vieja con un horario objeto (o
    ``declared_fixed_zone``) y el destino de un ``volver``.
    """

    flow_id: str
    product_ref: str
    flow_key: str
    state: str = "apagado"
    active_version: int | None = None
    generation: int = 0
    versions: Mapping[int, Mapping[str, Any]] = field(default_factory=dict)
    declared_fixed_zone: str | None = None
    # El flujo del legado que ejecuta (carrito, pago_fallido, precheckout), si tiene: con el,
    # el validador mira al publicar que la definicion compile a su politica (regla 14, T2.1).
    legacy_kind: str | None = None
    # Un flujo nativo (flow-engine-v2 §2): nacio en el motor, sin legado. La regla 14 se mira con las
    # capacidades del motor nativo y la 16 no aplica. Un flujo en cohorte siempre es nativo.
    native: bool = False
    # Quien ejecuta el flujo hoy (E-353): ver ``ROUTE_MOTOR`` y los demas.
    route_executor: str | None = ROUTE_NOT_READ

    def __post_init__(self) -> None:
        if self.route_executor not in _ROUTE_EXECUTORS:
            raise ValueError("world_flow_route_executor_invalid")
        if not is_flow_id(self.flow_id):
            raise ValueError("world_flow_id_invalid")
        if not is_product_ref(self.product_ref) or not is_flow_key(self.flow_key):
            raise ValueError("world_flow_identity_invalid")
        if self.state not in FLOW_STATES:
            raise ValueError("world_flow_state_invalid")
        if not _is_int(self.generation) or self.generation < 0:
            raise ValueError("world_flow_generation_invalid")
        if self.legacy_kind is not None and not isinstance(self.legacy_kind, str):
            raise ValueError("world_flow_legacy_kind_invalid")
        if not isinstance(self.versions, Mapping) or not all(
            _is_int(number) and number > 0 and isinstance(definition, Mapping)
            for number, definition in self.versions.items()
        ):
            raise ValueError("world_flow_versions_invalid")
        if self.active_version is None:
            if self.state != "apagado":
                raise ValueError("world_flow_on_without_version")
        elif not _is_int(self.active_version) or self.active_version not in self.versions:
            raise ValueError("world_flow_active_version_missing")
        computed = self._zone_from_versions()
        if computed is not None and self.declared_fixed_zone is not None and (
            computed != self.declared_fixed_zone
        ):
            raise ValueError("world_flow_fixed_zone_mismatch")

    def _zone_from_versions(self) -> str | None:
        for number in sorted(self.versions):
            horario = self.versions[number].get("horario")
            if isinstance(horario, Mapping) and isinstance(horario.get("zona"), str):
                return horario["zona"]
        return None

    @property
    def active_definition(self) -> Mapping[str, Any] | None:
        return None if self.active_version is None else self.versions[self.active_version]

    @property
    def is_native(self) -> bool:
        return self.native is True or self.state == COHORT

    @property
    def fixed_zone(self) -> str | None:
        """La zona del flujo: la de su version mas vieja con un horario objeto.

        Es la del invariante 4 de la base: se elige al crear el flujo y despues
        no cambia, aunque en el medio haya versiones con ``siempre``.
        """
        computed = self._zone_from_versions()
        return computed if computed is not None else self.declared_fixed_zone


class FlowWorld:
    """La foto del almacen para una instancia: todos sus flujos, de todos sus productos."""

    def __init__(self, flows: Iterable[WorldFlow]) -> None:
        self._flows = tuple(flows)
        by_id: dict[str, WorldFlow] = {}
        by_key: dict[tuple[str, str], WorldFlow] = {}
        for flow in self._flows:
            if not isinstance(flow, WorldFlow):
                raise ValueError("world_flow_invalid")
            if flow.flow_id in by_id:
                raise ValueError("world_flow_id_repeated")
            if (flow.product_ref, flow.flow_key) in by_key:
                raise ValueError("world_flow_key_repeated")
            by_id[flow.flow_id] = flow
            by_key[(flow.product_ref, flow.flow_key)] = flow
        self._by_id = by_id
        self._by_key = by_key

    @property
    def flows(self) -> tuple[WorldFlow, ...]:
        return self._flows

    def flow(self, flow_id: str) -> WorldFlow | None:
        return self._by_id.get(flow_id)

    def find(self, product_ref: str, flow_key: str) -> WorldFlow | None:
        return self._by_key.get((product_ref, flow_key))

    def base_for(self, items: Sequence[ProposalItem]) -> dict[str, dict[str, int | None]]:
        """La base de la validacion, con la forma de ``_flow_store_base``.

        Todos los flujos de la instancia con su version activa; los de la
        propuesta, ademas con su generacion.
        """
        item_ids = {item.flow_id for item in items if item.flow_id is not None}
        base: dict[str, dict[str, int | None]] = {}
        for flow in self._flows:
            entry: dict[str, int | None] = {"active_version": flow.active_version}
            if flow.flow_id in item_ids:
                entry["generation"] = flow.generation
            base[flow.flow_id] = entry
        return base

    def draft_base_for(self, items: Sequence[ProposalItem]) -> dict[str, dict[str, int | None]]:
        """La version que lee quien propone: ``{flow_id: {active_version}}`` de los flujos de los items."""
        base: dict[str, dict[str, int | None]] = {}
        for item in items:
            flow = self._by_id.get(item.flow_id) if item.flow_id is not None else None
            if flow is not None and item.flow_id is not None:
                base[item.flow_id] = {"active_version": flow.active_version}
        return base


# ---------------------------------------------------------------------------
# Los items de una propuesta.
# ---------------------------------------------------------------------------

class ProposalItemsInvalid(ValueError):
    """Los items no tienen la forma minima del ciclo: ``flow_change_items_invalid``."""

    code = "flow_change_items_invalid"

    def __init__(self, detail: str, *, missing: Sequence[str] = (), extra: Sequence[str] = ()) -> None:
        super().__init__(f"{self.code}:{detail}")
        self.detail = detail
        self.item: int | None = None
        self.missing = tuple(sorted(missing))
        self.extra = tuple(sorted(extra))

    def reason(self) -> dict[str, Any]:
        """El motivo para quien armo los items: el codigo, el item y los nombres de las claves, nunca un valor."""
        out: dict[str, Any] = {"field": "items", "code": self.detail}
        if self.item is not None:
            out["item"] = self.item
        if self.missing:
            out["missing"] = list(self.missing)
        if self.extra:
            out["extra"] = [_key_name(key) for key in self.extra[:10]]
        return out


def _key_name(key: object) -> str:
    """Una clave que sobra, tal cual si tiene forma de clave; si no, sin su texto (lo escribio el modelo)."""
    return key if isinstance(key, str) and _KEY_NAME.fullmatch(key) else "<otra>"


@dataclass(frozen=True)
class ProposalItem:
    """Un item de una propuesta: una version, volver, prender o apagar un flujo, o un flujo nuevo.

    ``to_json`` da lo que acepta ``_flow_change_items_are_valid`` cuando la
    definicion esta normalizada y ``en_curso`` es ``seguir``. Un ``nuevo``
    (ciclo 1.7.0) no lleva ``flow_id``: el flujo todavia no existe, y su
    identidad es (``producto``, ``flujo``). Lleva ``prender``, que vale solo
    ``cohorte`` (lo mira el validador: ``new_flow_must_start_in_cohort``).
    """

    producto: str
    flujo: str
    flow_id: str | None
    tipo: str
    definicion: Mapping[str, Any] | None = None
    version: int | None = None
    en_curso: str | None = None
    ok_del_cliente: Mapping[str, Any] | None = None
    prender: str | None = None
    # Ciclo 1.8.0: un prender puede llevar a: cohorte (de pausado a la cohorte
    # de prueba de un flujo nativo). Sin a, prender lleva a prendido.
    a: str | None = None

    def __post_init__(self) -> None:
        _check_item_envelope(
            producto=self.producto, flujo=self.flujo, flow_id=self.flow_id, tipo=self.tipo,
            definicion=self.definicion, version=self.version, en_curso=self.en_curso,
            ok_del_cliente=self.ok_del_cliente, prender=self.prender,
        )
        if self.a is not None and (self.tipo != "prender" or self.a != PRENDER_A_COHORT):
            raise ProposalItemsInvalid("a_invalid")

    @classmethod
    def from_json(cls, value: object) -> ProposalItem:
        if not isinstance(value, Mapping):
            raise ProposalItemsInvalid("item_not_object")
        tipo = value.get("tipo")
        if tipo not in ITEM_TYPES:
            raise ProposalItemsInvalid("tipo_invalid")
        keys = set(value)
        identity = {"producto", "flujo", "flow_id", "tipo"}
        if tipo == NEW_FLOW:
            required = {"producto", "flujo", "tipo", "definicion", "prender"}
            allowed = required | {"ok_del_cliente"}
        elif tipo == "version":
            required = identity | {"definicion", "en_curso"}
            allowed = required | {"ok_del_cliente"}
        elif tipo == "volver":
            required = allowed = identity | {"version", "en_curso"}
        elif tipo == "prender":
            required = identity
            allowed = identity | {"a"}
        else:
            required = allowed = identity
        if not required <= keys or not keys <= allowed:
            raise ProposalItemsInvalid("keys_invalid", missing=required - keys, extra=keys - allowed)
        return cls(
            producto=value["producto"], flujo=value["flujo"], flow_id=value.get("flow_id"), tipo=tipo,
            definicion=value.get("definicion"), version=value.get("version"),
            en_curso=value.get("en_curso"), ok_del_cliente=value.get("ok_del_cliente"),
            prender=value.get("prender"), a=value.get("a"),
        )

    def to_json(self) -> dict[str, Any]:
        if self.tipo == NEW_FLOW:
            new: dict[str, Any] = {
                "producto": self.producto, "flujo": self.flujo, "tipo": self.tipo,
                "definicion": copy.deepcopy(dict(self.definicion or {})), "prender": self.prender,
            }
            if self.ok_del_cliente is not None:
                new["ok_del_cliente"] = copy.deepcopy(dict(self.ok_del_cliente))
            return new
        out: dict[str, Any] = {
            "producto": self.producto, "flujo": self.flujo, "flow_id": self.flow_id,
            "tipo": self.tipo,
        }
        if self.tipo == "version":
            out["definicion"] = copy.deepcopy(dict(self.definicion or {}))
            out["en_curso"] = self.en_curso
            if self.ok_del_cliente is not None:
                out["ok_del_cliente"] = copy.deepcopy(dict(self.ok_del_cliente))
        elif self.tipo == "volver":
            out["version"] = self.version
            out["en_curso"] = self.en_curso
        elif self.tipo == "prender" and self.a is not None:
            out["a"] = self.a
        return out

    @property
    def is_content(self) -> bool:
        return self.tipo in ("version", "volver", NEW_FLOW)

    @property
    def is_new_flow(self) -> bool:
        return self.tipo == NEW_FLOW

    @property
    def identity(self) -> str:
        """La identidad del item para no repetir clases: el flow_id, o producto/flujo de un nuevo."""
        return self.flow_id if self.flow_id is not None else f"{NEW_FLOW}:{self.producto}/{self.flujo}"

    def with_definition(self, definition: Mapping[str, Any]) -> ProposalItem:
        return ProposalItem(
            producto=self.producto, flujo=self.flujo, flow_id=self.flow_id, tipo=self.tipo,
            definicion=definition, version=self.version, en_curso=self.en_curso,
            ok_del_cliente=self.ok_del_cliente, prender=self.prender, a=self.a,
        )


def _check_item_envelope(
    *, producto: object, flujo: object, flow_id: object, tipo: object, definicion: object,
    version: object, en_curso: object, ok_del_cliente: object, prender: object = None,
) -> None:
    if tipo not in ITEM_TYPES:
        raise ProposalItemsInvalid("tipo_invalid")
    if tipo == NEW_FLOW:
        if flow_id is not None or version is not None or en_curso is not None:
            raise ProposalItemsInvalid("keys_invalid")
        if not is_product_ref(producto):
            raise ProposalItemsInvalid("producto_invalid")
        if not is_flow_key(flujo):
            raise ProposalItemsInvalid("flujo_invalid")
        if not isinstance(definicion, Mapping):
            raise ProposalItemsInvalid("definicion_invalid")
        if not isinstance(prender, str):
            raise ProposalItemsInvalid("prender_invalid")
        if ok_del_cliente is not None and not isinstance(ok_del_cliente, Mapping):
            raise ProposalItemsInvalid("ok_del_cliente_invalid")
        return
    if prender is not None:
        raise ProposalItemsInvalid("keys_invalid")
    if not is_flow_id(flow_id):
        raise ProposalItemsInvalid("flow_id_invalid")
    if not is_product_ref(producto):
        raise ProposalItemsInvalid("producto_invalid")
    if not is_flow_key(flujo):
        raise ProposalItemsInvalid("flujo_invalid")
    if tipo == "version":
        if not isinstance(definicion, Mapping):
            raise ProposalItemsInvalid("definicion_invalid")
        if en_curso not in IN_FLIGHT_POLICIES:
            raise ProposalItemsInvalid("en_curso_invalid")
        if version is not None:
            raise ProposalItemsInvalid("keys_invalid")
        if ok_del_cliente is not None and not isinstance(ok_del_cliente, Mapping):
            raise ProposalItemsInvalid("ok_del_cliente_invalid")
    elif tipo == "volver":
        if not _is_int(version) or not 1 <= version <= 999_999_999:
            raise ProposalItemsInvalid("version_invalid")
        if en_curso not in IN_FLIGHT_POLICIES:
            raise ProposalItemsInvalid("en_curso_invalid")
        if definicion is not None or ok_del_cliente is not None:
            raise ProposalItemsInvalid("keys_invalid")
    elif definicion is not None or version is not None or en_curso is not None or (
        ok_del_cliente is not None
    ):
        raise ProposalItemsInvalid("keys_invalid")


def parse_items(value: object) -> tuple[ProposalItem, ...]:
    """Los items de una propuesta: de 1 a 10, y por flujo a lo sumo uno de contenido y uno de estado."""
    if not isinstance(value, list) or not 1 <= len(value) <= ITEMS_MAX:
        raise ProposalItemsInvalid("items_count_invalid")
    parsed = []
    for index, item in enumerate(value):
        try:
            parsed.append(ProposalItem.from_json(item))
        except ProposalItemsInvalid as error:
            error.item = index
            raise
    items = tuple(parsed)
    check_item_classes(items)
    return items


def check_item_classes(items: Sequence[ProposalItem]) -> None:
    """Por flujo, a lo sumo un item de contenido (version o volver) y uno de estado."""
    seen: set[tuple[str, bool]] = set()
    for item in items:
        mark = (item.identity, item.is_content)
        if mark in seen:
            raise ProposalItemsInvalid("item_class_repeated")
        seen.add(mark)


def as_draft(definition: Mapping[str, Any]) -> dict[str, Any]:
    """Una definicion publicada como punto de partida de un borrador: sin version y en borrador.

    Es como arranca el agente desde la version publicada (contrato del
    esquema, «Las cinco piezas»).
    """
    draft = {key: copy.deepcopy(value) for key, value in definition.items() if key != "version"}
    draft["estado"] = DRAFT
    return draft


def touch_times(definition: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Cuando sale cada plantilla de los pasos de arriba, en horas desde la primera.

    Es la cuenta que el agente tiene que comparar con lo que le pidieron: una
    espera que cambia mueve todos los toques que vienen despues. Se cuenta solo
    el camino de arriba: desde una ``condicion``, una conversacion o una
    derivacion, lo que sigue depende del lead, y la lista termina ahi con
    ``sigue: "depende_del_lead"``. Sin una espera legible no se cuenta nada.
    """
    steps = definition.get("pasos")
    if not isinstance(steps, list):
        return []
    out: list[dict[str, Any]] = []
    minutes = 0
    started = False
    for index, step in enumerate(steps):
        if not isinstance(step, Mapping):
            return out
        if "esperar" in step:
            if started and parse_due_anchor(step.get("esperar")) is not None:
                # E-528 (P25-1): lo que sigue sale el dia del vencimiento de la ficha, no a una hora fija.
                out.append({"paso": index + 1, "sigue": "depende_del_vencimiento"})
                return out
            if started and parse_event_anchor(step.get("esperar")) is not None:
                # T6: lo que sigue sale antes del evento del flujo, no a una hora fija desde el primero.
                out.append({"paso": index + 1, "sigue": "depende_del_evento"})
                return out
            wait = parse_duration(step.get("esperar"))
            if wait is None:
                return out
            if started:
                minutes += wait
        elif "plantilla" in step:
            started = True
            out.append({"paso": index + 1, "plantilla": step.get("plantilla"),
                        "horas_desde_el_primero": round(minutes / 60, 2)})
        elif "etiquetar" in step:
            # No manda nada: la etiqueta y la nota van despues del envio (esquema 1.2).
            continue
        else:
            if out:
                out.append({"paso": index + 1, "sigue": "depende_del_lead"})
            return out
    return out


def as_published(definition: Mapping[str, Any], version: int) -> dict[str, Any]:
    """Una definicion normalizada como la guarda la publicacion: con su numero y publicada.

    Es lo que escribe ``_flow_change_publish`` en ``flow_definitions`` (el
    invariante 1 de la base pide ``version`` y ``estado: publicada``).
    """
    if not _is_int(version) or version < 1:
        raise ValueError("published_version_invalid")
    published = _ordered({key: copy.deepcopy(value) for key, value in definition.items()})
    published["version"] = version
    published["estado"] = PUBLISHED
    return _ordered(published)


# ---------------------------------------------------------------------------
# La regla 1: la forma de una definicion.
# ---------------------------------------------------------------------------

class _Collector:
    def __init__(self, base: Sequence[Segment], labels: Sequence[str] = LABELS,
                 literal_variables: bool = False) -> None:
        self.base = tuple(base)
        self.findings: list[Finding] = []
        # Lo que acepta etiquetar (E-316): cliente y, con la instancia, sus segmentos.
        self.labels = tuple(labels)
        # F4 (D-F4.1): si un elemento de variables puede ser {"texto": …}.
        self.literal_variables = literal_variables

    def add(self, spec: CodeSpec, segments: Sequence[Segment], *, reason: str | None = None) -> None:
        self.findings.append(spec.at(finding_path(self.base + tuple(segments)), reason=reason))


def _check_text(out: _Collector, value: object, segments: tuple[Segment, ...],
                max_chars: int | None, what: str) -> None:
    if not isinstance(value, str) or not value.strip() or (
        max_chars is not None and len(value) > max_chars
    ):
        limit = f" de hasta {max_chars} caracteres" if max_chars is not None else ""
        out.add(INVALID_VALUE, segments, reason=f"{what} es un texto{limit}, que no puede quedar vacío.")


def _check_enum(out: _Collector, value: object, segments: tuple[Segment, ...],
                allowed: Sequence[str]) -> None:
    if is_unresolved(value):
        return
    if not isinstance(value, str) or value not in allowed:
        out.add(INVALID_VALUE, segments, reason="Vale uno de: " + ", ".join(allowed) + ".")


def _check_duration(out: _Collector, value: object, segments: tuple[Segment, ...],
                    *, extra: Sequence[str] = ()) -> None:
    if is_unresolved(value) or (isinstance(value, str) and value in extra):
        return
    if parse_duration(value) is None:
        accepted = " o ".join(("una duración (0m, 60m, 24h, 1d)", *extra))
        out.add(INVALID_VALUE, segments, reason=f"Vale {accepted}.")


def _check_list(out: _Collector, value: object, segments: tuple[Segment, ...],
                check: Any) -> None:
    if not isinstance(value, list):
        out.add(INVALID_VALUE, segments, reason="Va una lista.")
        return
    for index, element in enumerate(value):
        check(element, segments + (index,))


def _check_keys(out: _Collector, value: Mapping[str, Any], segments: tuple[Segment, ...],
                allowed: Sequence[str]) -> None:
    for key in value:
        if key not in allowed:
            out.add(UNKNOWN_KEY, segments + (key,))


def check_definition(definition: object, *, published: bool = False,
                     path: Sequence[Segment] = (), labels: Sequence[str] = LABELS,
                     literal_variables: bool = False) -> tuple[Finding, ...]:
    """La regla 1 sobre una definicion ya normalizada, mas los textos sin identificadores.

    ``published`` acepta ``version`` y ``estado: publicada`` (el destino de un
    ``volver``); en un borrador son ``version_set_by_cycle``. Lo que tiene
    regla propia queda para esa regla: el disparador (2), las horas y la zona
    del horario (8) y los numeros de los topes (9). ``literal_variables`` (F4) deja
    pasar ``{"texto": …}`` en las variables de un paso.
    """
    out = _Collector(path, labels, literal_variables)
    if not isinstance(definition, Mapping):
        out.add(INVALID_VALUE, (), reason="Una definición es un objeto.")
        return tuple(out.findings)
    if depth_of(definition) > MAX_DEPTH:
        out.add(INVALID_VALUE, (), reason="La definición tiene más niveles de los que admite el esquema.")
        return tuple(out.findings)
    # El tamano se mide primero. Lo que pasa de los 32 KiB no corre los chequeos
    # por cadena: el de identificadores de la 1a (looks_like_identifier) es
    # cuadratico en un tramo largo sin @ (63 s con 250 000 caracteres). Sin
    # tamano (no es JSON, por ejemplo con un sustituto suelto) se mira cada
    # cadena, que es lineal, para dar su ruta, pero no los identificadores.
    size = json_size(definition)
    if size is None:
        out.add(INVALID_VALUE, (), reason="La definición no es JSON.")
    elif size > DEFINITION_MAX_BYTES:
        out.add(INVALID_VALUE, (), reason=f"La definición pasa de {DEFINITION_MAX_BYTES} bytes.")

    _check_keys(out, definition, (), _TOP_KEYS)
    for key in ("flujo", "nombre", "dispara", "pasos"):
        if key not in definition:
            out.add(REQUIRED_KEY_MISSING, (key,))
    for key in ("esquema", "estado"):
        if key not in definition:
            out.add(REQUIRED_KEY_MISSING, (key,))

    if "esquema" in definition and definition["esquema"] != SCHEMA:
        out.add(INVALID_VALUE, ("esquema",), reason=f"El esquema es {SCHEMA}.")
    if "flujo" in definition and not is_flow_key(definition["flujo"]):
        out.add(INVALID_VALUE, ("flujo",), reason="La clave de un flujo empieza con una letra y lleva minúsculas, dígitos o _, hasta 40.")
    if "producto" in definition and not is_product_ref(definition["producto"]):
        out.add(INVALID_VALUE, ("producto",), reason="El producto tiene la forma del manifiesto: minúsculas, dígitos o -, hasta 128.")
    if "nombre" in definition:
        _check_text(out, definition["nombre"], ("nombre",), NAME_MAX_CHARS, "El nombre")
    if "version" in definition:
        if not published:
            out.add(VERSION_SET_BY_CYCLE, ("version",))
        elif not _is_int(definition["version"]) or definition["version"] < 1:
            out.add(INVALID_VALUE, ("version",), reason="La versión es un entero mayor que 0.")
    if "estado" in definition:
        estado = definition["estado"]
        expected = PUBLISHED if published else DRAFT
        if estado == PUBLISHED and not published:
            out.add(VERSION_SET_BY_CYCLE, ("estado",))
        elif estado != expected:
            out.add(INVALID_VALUE, ("estado",), reason=f"El estado es {expected}.")

    if "dispara" in definition:
        _check_trigger(out, definition["dispara"])
    if "para" in definition:
        _add_problems(out, check_para(definition["para"]))
        para = definition["para"]
        # E-483 (correccion de la revision, 2026-11-13): «compro» se mira en el producto del flujo en la lista,
        # el armado y la admision de la base; un para.producto distinto diria otra cosa.
        if isinstance(para, Mapping) and isinstance(para.get("producto"), str) \
                and isinstance(definition.get("producto"), str) and para["producto"] != definition["producto"]:
            out.add(INVALID_VALUE, ("para", "producto"),
                    reason="para.producto es el producto del flujo: la compra se mira en ese producto.")
    if "ritmo" in definition:
        _add_problems(out, check_ritmo(definition["ritmo"]))
    _check_event(out, definition)
    if "entra" in definition:
        _check_entry(out, definition["entra"])
    if "pasos" in definition:
        steps = definition["pasos"]
        if isinstance(steps, list) and not steps:
            out.add(INVALID_VALUE, ("pasos",), reason="Un flujo tiene al menos un paso.")
        else:
            _check_steps(out, steps, ("pasos",))
    if "termina" in definition:
        _check_exits(out, definition["termina"])
    if "horario" in definition:
        _check_schedule(out, definition["horario"])
    if "topes" in definition:
        _check_caps(out, definition["topes"])
    if "prioridad" in definition:
        _check_priority(out, definition["prioridad"])

    if size is None or size <= DEFINITION_MAX_BYTES:
        _check_strings(out, definition, ())
    if size is not None and size <= DEFINITION_MAX_BYTES:
        _check_identifiers(out, definition)
    return tuple(out.findings)


def _check_event(out: _Collector, definition: Mapping[str, Any]) -> None:
    """4.4 (D-44.5): ``evento`` solo con un disparo por audiencia, y ``hora_evento`` solo con ``evento``.

    Van en la regla 1 (``invalid_value``) y no en un codigo nuevo: sin ``evento`` no hay de donde sacar la hora,
    y con un evento o un silencio ``evento`` no tiene a quien hablarle. Sin las dos claves no dice nada.
    """
    has_event = "evento" in definition
    # T6 (20261128400000): un registro a un evento tambien declara la fecha de su evento, para el recordatorio.
    registration = is_registration_dispara(definition.get("dispara"))
    if has_event:
        _add_problems(out, check_evento(definition["evento"]))
        if audience_form(definition.get("dispara")) is None and not registration:
            out.add(INVALID_VALUE, ("evento",),
                    reason="evento va solo con un envío por fecha, cada cierto tiempo o manual, o con un registro.")
    for step, segments in _iter_steps(definition.get("pasos"), ("pasos",)):
        if (step_type(step) == "esperar" and isinstance(step, Mapping)
                and parse_event_anchor(step.get("esperar")) is not None and not (registration and has_event)):
            out.add(INVALID_VALUE, segments + ("esperar",),
                    reason="Esperar hasta antes del evento va solo en un registro con evento (el y zona).")
        variables = step.get("variables") if step_type(step) == "plantilla" else None
        if not isinstance(variables, list):
            continue
        for index, variable in enumerate(variables):
            if variable == EVENT_HOUR_VARIABLE and not has_event:
                out.add(INVALID_VALUE, segments + ("variables", index),
                        reason="hora_evento es la hora del evento del flujo: sumá evento con el y zona.")


def _add_problems(out: _Collector, problems: Iterable[Problem]) -> None:
    """Los problemas de forma de ``flow_audience`` como hallazgos de la regla 1."""
    specs = {PROBLEM_UNKNOWN: UNKNOWN_KEY, PROBLEM_INVALID: INVALID_VALUE, PROBLEM_MISSING: REQUIRED_KEY_MISSING}
    for problem in problems:
        out.add(specs[problem.kind], problem.path, reason=problem.reason)


def _check_trigger(out: _Collector, trigger: object) -> None:
    if not isinstance(trigger, Mapping):
        out.add(INVALID_VALUE, ("dispara",), reason="dispara es un objeto con evento o con silencio.")
        return
    _check_keys(out, trigger, ("dispara",), TRIGGER_KEYS + (REGISTRATION_KEY,))
    if REGISTRATION_KEY in trigger:
        segments = ("dispara", REGISTRATION_KEY)
        if trigger.get("evento") != "intencion":
            out.add(INVALID_VALUE, segments, reason="registro solo va con evento: intencion.")
        value = trigger[REGISTRATION_KEY]
        if not isinstance(value, str) or _REGISTRATION_EVENT.fullmatch(value) is None:
            out.add(INVALID_VALUE, segments,
                    reason="registro es la clave del evento de un formulario de registro (a-z, 0-9, guiones).")
    for form in AUDIENCE_FORMS:
        if form in trigger:
            _add_problems(out, check_audience_trigger(form, trigger[form]))
    if "evento" in trigger:
        _check_enum(out, trigger["evento"], ("dispara", "evento"), EVENTS)
    if KEYWORD_TRIGGER in trigger and not is_keyword_rule_key(trigger[KEYWORD_TRIGGER]):
        out.add(INVALID_VALUE, ("dispara", KEYWORD_TRIGGER),
                reason="palabra_clave es la clave de una regla de palabra clave (a-z, 0-9, guiones, hasta 64).")
    if "silencio" in trigger:
        silence = trigger["silencio"]
        segments = ("dispara", "silencio")
        if not isinstance(silence, Mapping):
            out.add(INVALID_VALUE, segments, reason="silencio es un objeto.")
            return
        _check_keys(out, silence, segments, ("lo_ultimo", "desde", "hasta", "conversaciones"))
        for key in ("lo_ultimo", "desde", "hasta"):
            if key not in silence:
                out.add(REQUIRED_KEY_MISSING, segments + (key,))
        if "lo_ultimo" in silence:
            _check_enum(out, silence["lo_ultimo"], segments + ("lo_ultimo",), LAST_SPEAKERS)
        for key in ("desde", "hasta"):
            if key in silence:
                _check_duration(out, silence[key], segments + (key,))
        if "conversaciones" in silence:
            _check_list(out, silence["conversaciones"], segments + ("conversaciones",),
                        lambda value, at: _check_enum(out, value, at, CONVERSATION_STATES))


def is_keyword_rule_key(value: object) -> bool:
    """Si ``value`` tiene la forma de la clave de una regla de palabra clave (Z2 3.9)."""
    return isinstance(value, str) and _KEYWORD_RULE_KEY.fullmatch(value) is not None


def _check_flow_ref(out: _Collector, value: object, segments: tuple[Segment, ...]) -> None:
    if is_unresolved(value):
        return
    if not is_flow_ref_shape(value):
        out.add(INVALID_VALUE, segments, reason="Un flujo se nombra con su clave, o con <producto>/<flujo> si es de otro producto.")


def _check_entry(out: _Collector, entry: object) -> None:
    if not isinstance(entry, Mapping):
        out.add(INVALID_VALUE, ("entra",), reason="entra es un objeto.")
        return
    _check_keys(out, entry, ("entra",), ("permiso", "contesto_a"))
    if "permiso" in entry:
        _check_enum(out, entry["permiso"], ("entra", "permiso"), PERMISSIONS)
    if "contesto_a" in entry:
        replied_to = entry["contesto_a"]
        if isinstance(replied_to, str):
            # El unico texto que admite: cualquier plantilla del recuperador (1.3).
            if replied_to != ANY_TEMPLATE:
                out.add(INVALID_VALUE, ("entra", "contesto_a"),
                        reason=f"contesto_a es una lista de flujos, o {ANY_TEMPLATE}.")
            return
        _check_list(out, replied_to, ("entra", "contesto_a"),
                    lambda value, at: _check_flow_ref(out, value, at))


def _check_steps(out: _Collector, steps: object, segments: tuple[Segment, ...]) -> None:
    if not isinstance(steps, list):
        out.add(INVALID_VALUE, segments, reason="Los pasos son una lista.")
        return
    for index, step in enumerate(steps):
        _check_step(out, step, segments + (index,))


def _check_step(out: _Collector, step: object, segments: tuple[Segment, ...]) -> None:
    if not isinstance(step, Mapping):
        out.add(INVALID_VALUE, segments, reason="Un paso es un objeto.")
        return
    kind = step_type(step)
    if kind is None:
        out.add(INVALID_VALUE, segments, reason="Un paso tiene exactamente un tipo: " + ", ".join(STEP_TYPES) + ".")
        return
    _check_keys(out, step, segments, _STEP_KEYS[kind])
    value = step[kind]
    if kind == "esperar":
        if isinstance(value, Mapping):
            # E-528 (P25-1): la espera anclada al vencimiento de la ficha (la regla 5 la deja solo con
            # ficha_impresa).
            # T6 (20261128400000): o la espera anclada al evento de un registro (_check_event la deja solo ahi).
            if parse_due_anchor(value) is None and parse_event_anchor(value) is None:
                out.add(INVALID_VALUE, segments + ("esperar",),
                        reason="Una espera anclada se escribe {vencimiento: {dias_antes: 0 o 1, a_las: \"HH:MM\"}}"
                               " o, en un registro, {evento: {antes: <de 15m a 72h>}}.")
        else:
            _check_duration(out, value, segments + ("esperar",))
    elif kind == "plantilla":
        _check_template_step(out, step, segments)
    elif kind == "conversar":
        _check_text(out, value, segments + ("conversar",), GOAL_MAX_CHARS, "El objetivo")
    elif kind == "derivar":
        _check_text(out, value, segments + ("derivar",), None, "La nota")
    elif kind == "etiquetar":
        _check_enum(out, value, segments + ("etiquetar",), out.labels)
    else:
        _check_condition_step(out, step, segments)


def _check_template_step(out: _Collector, step: Mapping[str, Any], segments: tuple[Segment, ...]) -> None:
    template = step["plantilla"]
    if isinstance(template, Mapping):
        _check_keys(out, template, segments + ("plantilla",), (TO_CREATE,))
        if TO_CREATE not in template:
            out.add(REQUIRED_KEY_MISSING, segments + ("plantilla", TO_CREATE))
        elif not is_template_name(template[TO_CREATE]):
            out.add(INVALID_VALUE, segments + ("plantilla", TO_CREATE),
                    reason="El nombre propuesto tiene la forma de un nombre de plantilla de Meta.")
    elif not is_template_name(template):
        out.add(INVALID_VALUE, segments + ("plantilla",),
                reason="Una plantilla se nombra como en Meta (minúsculas, dígitos y _), o con {a_crear: <nombre>}.")
    if "idioma" in step:
        language = step["idioma"]
        if not is_unresolved(language) and (
            not isinstance(language, str) or not _LANGUAGE.fullmatch(language)
        ):
            out.add(INVALID_VALUE, segments + ("idioma",), reason="El idioma se escribe como en Meta: es_MX.")
    if "variables" in step:
        _check_list(out, step["variables"], segments + ("variables",),
                    lambda value, at: _check_variable(out, value, at))
    if "boton" in step:
        button = step["boton"]
        at = segments + ("boton",)
        if not isinstance(button, Mapping):
            out.add(INVALID_VALUE, at, reason="boton es un objeto con link y, opcional, cupon.")
            return
        _check_keys(out, button, at, ("link", "cupon"))
        if "link" not in button:
            out.add(REQUIRED_KEY_MISSING, at + ("link",))
        else:
            _check_enum(out, button["link"], at + ("link",), LINKS)
        if "cupon" in button and not is_unresolved(button["cupon"]) and not is_coupon_code(button["cupon"]):
            out.add(INVALID_VALUE, at + ("cupon",), reason="El código del cupón lleva letras, dígitos, _ o -, hasta 64.")


def _check_variable(out: _Collector, value: object, at: tuple[Segment, ...]) -> None:
    """Un elemento de ``variables``: un nombre de VARIABLES o, con el flag (F4), ``{"texto": …}``."""
    if not isinstance(value, Mapping):
        _check_enum(out, value, at, VARIABLES)
        return
    if not out.literal_variables:
        out.add(INVALID_VALUE, at, reason="Esta cuenta todavía no acepta un texto fijo en las variables "
                                          "({texto: …}): va uno de " + ", ".join(VARIABLES) + ".")
        return
    _check_keys(out, value, at, (LITERAL_KEY,))
    if LITERAL_KEY not in value:
        out.add(REQUIRED_KEY_MISSING, at + (LITERAL_KEY,))
        return
    problem = literal_text_problem(value[LITERAL_KEY])
    if problem is not None:
        out.add(INVALID_VALUE, at + (LITERAL_KEY,), reason=problem)


def _check_condition_step(out: _Collector, step: Mapping[str, Any], segments: tuple[Segment, ...]) -> None:
    condition = step["condicion"]
    at = segments + ("condicion",)
    if not isinstance(condition, Mapping):
        out.add(INVALID_VALUE, at, reason="condicion es un objeto con dato y es.")
    else:
        _check_keys(out, condition, at, ("dato", "es"))
        for key in ("dato", "es"):
            if key not in condition:
                out.add(REQUIRED_KEY_MISSING, at + (key,))
        datum = condition.get("dato")
        if "dato" in condition:
            _check_enum(out, datum, at + ("dato",), CONDITION_DATA)
        if "es" in condition:
            def check_value(value: object, where: tuple[Segment, ...]) -> None:
                if is_unresolved(value):
                    return
                if datum in CONDITION_VALUES:
                    _check_enum(out, value, where, CONDITION_VALUES[datum])
                elif datum == "medio_de_pago":
                    if not isinstance(value, str) or not _PAYMENT_CODE.fullmatch(value):
                        out.add(INVALID_VALUE, where, reason="Un medio de pago se escribe con el código de Hotmart, como CASHPAYMENT.")
                elif not isinstance(value, str):
                    out.add(INVALID_VALUE, where, reason="Los valores de una condición son textos.")
            _check_list(out, condition["es"], at + ("es",), check_value)
    if "entonces" not in step:
        out.add(REQUIRED_KEY_MISSING, segments + ("entonces",))
    else:
        _check_steps(out, step["entonces"], segments + ("entonces",))
    if "si_no" in step:
        _check_steps(out, step["si_no"], segments + ("si_no",))


def _check_exits(out: _Collector, exits: object) -> None:
    if not isinstance(exits, Mapping):
        out.add(INVALID_VALUE, ("termina",), reason="termina es un objeto con si y vence.")
        return
    _check_keys(out, exits, ("termina",), ("si", "vence"))
    if "si" in exits:
        _check_list(out, exits["si"], ("termina", "si"),
                    lambda value, at: _check_enum(out, value, at, EXITS))
    if "vence" in exits:
        _check_duration(out, exits["vence"], ("termina", "vence"))


def _check_schedule(out: _Collector, schedule: object) -> None:
    if schedule == ALWAYS or is_unresolved(schedule):
        return
    if not isinstance(schedule, Mapping):
        out.add(INVALID_VALUE, ("horario",), reason="El horario es un objeto con zona, desde y hasta, o la palabra siempre.")
        return
    _check_keys(out, schedule, ("horario",), ("zona", "desde", "hasta"))
    for key in ("zona", "desde", "hasta"):
        if key in schedule and not isinstance(schedule[key], str):
            out.add(INVALID_VALUE, ("horario", key), reason="Va un texto.")


def _check_caps(out: _Collector, caps: object) -> None:
    if not isinstance(caps, Mapping):
        out.add(INVALID_VALUE, ("topes",), reason="topes es un objeto.")
        return
    _check_keys(out, caps, ("topes",), ("bolsa", "por_dia", "total", "repeticion"))
    if "bolsa" in caps and not is_unresolved(caps["bolsa"]) and not is_pool(caps["bolsa"]):
        out.add(INVALID_VALUE, ("topes", "bolsa"), reason="La bolsa empieza con una letra y lleva minúsculas, dígitos, _ o -, hasta 40.")
    if "repeticion" in caps:
        repeat = caps["repeticion"]
        at = ("topes", "repeticion")
        if not isinstance(repeat, Mapping):
            out.add(INVALID_VALUE, at, reason="repeticion es un objeto con una_por y otra_despues_de.")
            return
        _check_keys(out, repeat, at, ("una_por", "otra_despues_de"))
        if "una_por" in repeat:
            _check_enum(out, repeat["una_por"], at + ("una_por",), REPEAT_UNITS)
        if "otra_despues_de" in repeat:
            _check_duration(out, repeat["otra_despues_de"], at + ("otra_despues_de",), extra=(NEVER,))


def _check_priority(out: _Collector, priority: object) -> None:
    if not isinstance(priority, Mapping):
        out.add(INVALID_VALUE, ("prioridad",), reason="prioridad es un objeto con le_gana_a y no_arranca_mientras.")
        return
    _check_keys(out, priority, ("prioridad",), ("le_gana_a", "no_arranca_mientras"))
    for key in ("le_gana_a", "no_arranca_mientras"):
        if key in priority:
            _check_list(out, priority[key], ("prioridad", key),
                        lambda value, at: _check_flow_ref(out, value, at))


def _check_strings(out: _Collector, value: object, segments: tuple[Segment, ...]) -> None:
    """Toda cadena con un caracter Cc, Cf, Cs, Zl o Zp es ``invalid_value``, con su ruta."""
    stack: list[tuple[tuple[Segment, ...], object]] = [(segments, value)]
    while stack:
        at, current = stack.pop()
        if isinstance(current, str):
            if has_control_or_format(current):
                out.add(INVALID_VALUE, at, reason="El texto tiene un carácter de control, de formato o de dirección, un separador de línea o un sustituto suelto (categorías Cc, Cf, Zl, Zp y Cs).")
        elif isinstance(current, Mapping):
            stack.extend((at + (key,), child) for key, child in reversed(list(current.items())))
        elif isinstance(current, list):
            stack.extend((at + (index,), child) for index, child in reversed(list(enumerate(current))))


def _iter_steps(steps: object, segments: tuple[Segment, ...]) -> Iterable[tuple[Mapping[str, Any], tuple[Segment, ...]]]:
    if not isinstance(steps, list):
        return
    for index, step in enumerate(steps):
        if not isinstance(step, Mapping):
            continue
        yield step, segments + (index,)
        if step_type(step) == "condicion":
            for branch in ("entonces", "si_no"):
                yield from _iter_steps(step.get(branch), segments + (index, branch))


def _check_identifiers(out: _Collector, definition: Mapping[str, Any]) -> None:
    """``nombre``, ``conversar`` y ``derivar`` sin un mail ni un tramo con forma de telefono.

    Es la regla de la 1a (automation-expert-read-v1, «Datos personales»), por
    tramo y no sumando los digitos del texto. Marca una fecha ISO como
    telefono: se resuelve donde entra texto libre largo (pieza 4).
    """
    name = definition.get("nombre")
    if isinstance(name, str) and looks_like_identifier(name):
        out.add(IDENTIFIER_NOT_ALLOWED, ("nombre",))
    for step, segments in _iter_steps(definition.get("pasos"), ("pasos",)):
        for key in ("conversar", "derivar"):
            text = step.get(key)
            if step_type(step) == key and isinstance(text, str) and looks_like_identifier(text):
                out.add(IDENTIFIER_NOT_ALLOWED, segments + (key,))
        # F4: el texto fijo de una variable, como el texto de un masivo (flow_change_api._bulk_variables).
        variables = step.get("variables") if step_type(step) == "plantilla" else None
        if isinstance(variables, list):
            for index, variable in enumerate(variables):
                if is_literal_variable(variable) and looks_like_identifier(variable[LITERAL_KEY]):
                    out.add(IDENTIFIER_NOT_ALLOWED, segments + ("variables", index, LITERAL_KEY))


def check_client_ok(value: object, *, path: Sequence[Segment]) -> tuple[Finding, ...]:
    """``ok_del_cliente``: ``{quien, medio, fecha}`` exactos, como lo mira la base.

    ``quien`` y ``medio`` son texto libre de hasta 120 caracteres, sin
    controles; ``fecha`` es AAAA-MM-DD y una fecha que existe.
    """
    out = _Collector(path)
    if not isinstance(value, Mapping):
        out.add(INVALID_VALUE, (), reason="ok_del_cliente es un objeto con quien, medio y fecha.")
        return tuple(out.findings)
    _check_keys(out, value, (), ("quien", "medio", "fecha"))
    for key in ("quien", "medio", "fecha"):
        if key not in value:
            out.add(REQUIRED_KEY_MISSING, (key,))
    for key in ("quien", "medio"):
        if key in value:
            text = value[key]
            if not isinstance(text, str) or not text.strip() or len(text) > CLIENT_OK_TEXT_MAX_CHARS:
                out.add(INVALID_VALUE, (key,), reason=f"Es un texto de hasta {CLIENT_OK_TEXT_MAX_CHARS} caracteres.")
    if "fecha" in value and not _is_date(value["fecha"]):
        out.add(INVALID_VALUE, ("fecha",), reason="La fecha se escribe AAAA-MM-DD.")
    _check_strings(out, value, ())
    return tuple(out.findings)


def _is_date(value: object) -> bool:
    if not isinstance(value, str) or not _OK_DATE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


# ---------------------------------------------------------------------------
# La normalizacion.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Trigger:
    """El disparador de una definicion: ``evento`` (con su valor si se sabe), ``silencio``, ``audiencia`` o
    ``palabra_clave``.

    Con ``audiencia`` (E-484), ``event`` es la forma: ``fecha``, ``cada`` o ``manual``. Con ``palabra_clave``
    (Z2 3.9), ``event`` es la clave de la regla, si tiene forma.
    """

    kind: str
    event: str | None = None

    @property
    def is_purchase(self) -> bool:
        return self.kind == "evento" and self.event == "compra"

    @property
    def is_recovery(self) -> bool:
        return self.kind == "evento" and self.event in RECOVERY_EVENTS

    @property
    def event_known(self) -> bool:
        return self.kind == "silencio" or self.event is not None

    @property
    def is_audience(self) -> bool:
        return self.kind == "audiencia"

    @property
    def is_keyword(self) -> bool:
        return self.kind == KEYWORD_TRIGGER


def trigger_of(definition: Mapping[str, Any]) -> Trigger | None:
    """El disparador, si hay exactamente uno. Un evento sin valor conocido va con ``event`` en None."""
    trigger = definition.get("dispara")
    if not isinstance(trigger, Mapping):
        return None
    present = [key for key in TRIGGER_KEYS if key in trigger]
    if len(present) != 1:
        return None
    if present[0] == "silencio":
        return Trigger("silencio")
    if present[0] in AUDIENCE_FORMS:
        return Trigger("audiencia", audience_form(trigger))
    if present[0] == KEYWORD_TRIGGER:
        key = trigger[KEYWORD_TRIGGER]
        return Trigger(KEYWORD_TRIGGER, key if is_keyword_rule_key(key) else None)
    event = trigger["evento"]
    return Trigger("evento", event if isinstance(event, str) and event in EVENTS else None)


@dataclass(frozen=True)
class NormalizedDefinition:
    definition: dict[str, Any]
    findings: tuple[Finding, ...]


class _NoDefault:
    def __init__(self, spec: CodeSpec = REQUIRED_KEY_MISSING) -> None:
        self.spec = spec


def default_schedule(*, time_zone: str | None, other_schedules: Sequence[object]) -> object:
    """El horario por defecto de un flujo nuevo, o ``_NoDefault``.

    La zona de la instancia y la franja de los otros flujos, si todos
    coinciden; si alguno es ``siempre``, todos tienen que serlo.
    """
    if not other_schedules:
        return _NoDefault()
    if other_schedules[0] == ALWAYS:
        return ALWAYS if all(schedule == ALWAYS for schedule in other_schedules) else _NoDefault()
    franja = _common_franja(other_schedules)
    if franja is None or time_zone is None:
        return _NoDefault()
    return {"zona": time_zone, "desde": franja[0], "hasta": franja[1]}


def _common_franja(other_schedules: Sequence[object]) -> tuple[str, str] | None:
    """La franja (desde, hasta) si todos los otros horarios son objetos con la misma, valida."""
    franjas: set[tuple[str, str]] = set()
    for schedule in other_schedules:
        if not isinstance(schedule, Mapping):
            return None
        since, until = schedule.get("desde"), schedule.get("hasta")
        if parse_hour(since) is None or parse_hour(until) is None:
            return None
        assert isinstance(since, str) and isinstance(until, str)
        franjas.add((since, until))
    if len(franjas) != 1:
        return None
    return franjas.pop()


class _Defaults:
    """Los valores por defecto de un flujo nuevo, cada uno de la linea del esquema que lo fija.

    En modo ``fill`` los completa (o deja ``required_key_missing`` de la
    regla 1 cuando no se pueden calcular); en modo ``report`` no completa
    nada y deja ``required_key_missing`` sin regla por cada clave que habria
    aparecido: un flujo con version recibe la definicion completa.
    """

    def __init__(self, definition: dict[str, Any], *, fill: bool, out: _Collector,
                 instance: InstanceView, other_schedules: Sequence[object],
                 catalog: TemplateCatalog | None) -> None:
        self.definition = definition
        self.fill = fill
        self.out = out
        self.instance = instance
        self.other_schedules = other_schedules
        self.catalog = catalog
        self.trigger = trigger_of(definition)

    def run(self) -> None:
        trigger = self.trigger
        definition = self.definition
        silence = definition.get("dispara", {}).get("silencio") if isinstance(definition.get("dispara"), Mapping) else None
        if isinstance(silence, dict):
            self._key(silence, ("dispara", "silencio"), "conversaciones", lambda: ["abierta"])

        entry = self._container(definition, (), "entra")
        if entry is not None:
            if trigger is not None:
                # Z2 3.9 (D-Z2.3): la palabra clave entra con conversacion: la persona nos escribio.
                self._key(entry, ("entra",), "permiso",
                          lambda: "conversacion" if trigger.kind in ("silencio", KEYWORD_TRIGGER)
                          else "formulario")
            self._key(entry, ("entra",), "contesto_a", lambda: [])

        steps = definition.get("pasos")
        if isinstance(steps, list):
            self._steps(steps, ("pasos",))

        exits = self._container(definition, (), "termina")
        if exits is not None and trigger is not None:
            if trigger.event_known:
                self._key(exits, ("termina",), "si",
                          lambda: [] if trigger.is_purchase else ["compra"])
            # Z2 3.9 (D-Z2.4): la palabra clave tambien vence a 1d (la politica compilada lo exige).
            if trigger.kind in ("evento", KEYWORD_TRIGGER):
                self._key(exits, ("termina",), "vence", lambda: "1d")

        self._schedule()

        caps = self._container(definition, (), "topes")
        if caps is not None:
            self._pool(caps)
            if trigger is not None and trigger.event_known:
                limits = (10, 150) if trigger.is_recovery else (NO_CAP, NO_CAP)
                self._key(caps, ("topes",), "por_dia", lambda: limits[0])
                self._key(caps, ("topes",), "total", lambda: limits[1])
                repeat = self._container(caps, ("topes",), "repeticion")
                if repeat is not None:
                    if trigger.kind == "silencio":
                        pair = ("conversacion", NEVER)
                    elif trigger.is_audience or trigger.is_keyword:
                        # DEFAULT_REVISAR_DAN (mapa §2.3): la misma persona, otra vez a los 7 dias. Z2 3.9
                        # (D-Z2.4): la palabra clave, igual.
                        pair = ("persona", "7d")
                    elif trigger.is_purchase:
                        pair = ("persona", NEVER)
                    else:
                        pair = ("persona_y_oferta", "0m")
                    self._key(repeat, ("topes", "repeticion"), "una_por", lambda: pair[0])
                    self._key(repeat, ("topes", "repeticion"), "otra_despues_de", lambda: pair[1])

        if trigger is not None and trigger.is_audience:
            # E-484: el ritmo y la ventana del formulario, escritos, para que la vista previa los muestre.
            # DEFAULT_REVISAR_DAN (D10): 200 por hora y 1.000 por ocurrencia; 30 dias de formulario.
            para = definition.get("para")
            if isinstance(para, dict) and para.get("es") == "prospecta":
                self._key(para, ("para",), "formulario_en", lambda: DEFAULT_FORM_WINDOW)
            ritmo = self._container(definition, (), "ritmo")
            if ritmo is not None:
                self._key(ritmo, ("ritmo",), "por_hora", lambda: DEFAULT_PER_HOUR)
                self._key(ritmo, ("ritmo",), "por_ocurrencia", lambda: DEFAULT_PER_OCCURRENCE)

        priority = self._container(definition, (), "prioridad")
        if priority is not None:
            self._key(priority, ("prioridad",), "le_gana_a", lambda: [])
            self._key(priority, ("prioridad",), "no_arranca_mientras", lambda: [])

    def _container(self, parent: dict[str, Any], segments: tuple[Segment, ...],
                   key: str) -> dict[str, Any] | None:
        """El objeto ``parent[key]``: si falta, se crea (fill) o se reporta una vez (report)."""
        if key not in parent:
            if not self.fill:
                self.out.add(REQUIRED_KEY_MISSING_CYCLE, segments + (key,))
                return None
            parent[key] = {}
        value = parent[key]
        return value if isinstance(value, dict) else None

    def _key(self, parent: dict[str, Any], segments: tuple[Segment, ...], key: str,
             compute: Any) -> None:
        if key in parent:
            return
        if not self.fill:
            self.out.add(REQUIRED_KEY_MISSING_CYCLE, segments + (key,))
            return
        value = compute()
        if isinstance(value, _NoDefault):
            self.out.add(value.spec, segments + (key,))
            return
        parent[key] = value

    def _steps(self, steps: list[Any], segments: tuple[Segment, ...]) -> None:
        for index, step in enumerate(steps):
            if not isinstance(step, dict):
                continue
            at = segments + (index,)
            kind = step_type(step)
            if kind == "plantilla":
                self._key(step, at, "idioma", lambda step=step: self._language(step))
                self._key(step, at, "variables", lambda: list(DEFAULT_VARIABLES))
            elif kind == "condicion":
                self._key(step, at, "si_no", lambda: [])
                for branch in ("entonces", "si_no"):
                    if isinstance(step.get(branch), list):
                        self._steps(step[branch], at + (branch,))

    def _language(self, step: Mapping[str, Any]) -> object:
        name = step.get("plantilla")
        if self.catalog is None or not is_template_name(name) or is_unresolved(name):
            return _NoDefault()
        languages = self.catalog.languages(name)
        return languages[0] if len(languages) == 1 else _NoDefault()

    def _schedule(self) -> None:
        definition = self.definition
        if "horario" not in definition:
            if not self.fill:
                self.out.add(REQUIRED_KEY_MISSING_CYCLE, ("horario",))
                return
            value = default_schedule(time_zone=self.instance.time_zone,
                                     other_schedules=self.other_schedules)
            if isinstance(value, _NoDefault):
                self.out.add(REQUIRED_KEY_MISSING, ("horario",))
            else:
                definition["horario"] = value
            return
        schedule = definition["horario"]
        if not isinstance(schedule, dict):
            return
        self._key(schedule, ("horario",), "zona",
                  lambda: self.instance.time_zone if self.instance.time_zone is not None else _NoDefault())
        franja = _common_franja(self.other_schedules)
        self._key(schedule, ("horario",), "desde", lambda: franja[0] if franja else _NoDefault())
        self._key(schedule, ("horario",), "hasta", lambda: franja[1] if franja else _NoDefault())

    def _pool(self, caps: dict[str, Any]) -> None:
        def compute() -> object:
            product = self.definition.get("producto")
            key = self.definition.get("flujo")
            if not is_product_ref(product) or not is_flow_key(key):
                # Sin producto o sin clave valida ya hay otro bloqueo; la bolsa espera.
                return _SKIP
            pool = f"{product}-{key}"
            return pool if is_pool(pool) else _NoDefault(DEFAULT_POOL_INVALID)

        if "bolsa" in caps:
            return
        if not self.fill:
            self.out.add(REQUIRED_KEY_MISSING_CYCLE, ("topes", "bolsa"))
            return
        value = compute()
        if value is _SKIP:
            return
        if isinstance(value, _NoDefault):
            self.out.add(value.spec, ("topes", "bolsa"))
            return
        caps["bolsa"] = value


_SKIP = object()


_SUB_ORDER: Mapping[str, tuple[str, ...]] = {
    "dispara": TRIGGER_KEYS + (REGISTRATION_KEY,),
    "para": ("es", "etiquetas", "producto", "formulario_en", "excluye", "paises", "excluye_paises"),
    "ritmo": ("por_hora", "por_ocurrencia"),
    "evento": ("el", "zona"),
    "entra": ("permiso", "contesto_a"),
    "termina": ("si", "vence"),
    "horario": ("zona", "desde", "hasta"),
    "topes": ("bolsa", "por_dia", "total", "repeticion"),
    "prioridad": ("le_gana_a", "no_arranca_mientras"),
}


def _reorder(value: object, order: Sequence[str]) -> object:
    """El objeto con sus claves en el orden del esquema; las demas, despues, como llegaron."""
    if not isinstance(value, Mapping):
        return value
    ordered = {key: value[key] for key in order if key in value}
    for key, child in value.items():
        if key not in ordered:
            ordered[key] = child
    return ordered


def _reorder_steps(steps: object, depth: int = 0) -> object:
    if not isinstance(steps, list) or depth > MAX_DEPTH:
        return steps
    ordered: list[object] = []
    for step in steps:
        kind = step_type(step)
        if kind is None:
            ordered.append(step)
            continue
        current = _reorder(step, _STEP_KEYS[kind])
        assert isinstance(current, dict)
        if kind == "plantilla" and isinstance(current.get("boton"), Mapping):
            current["boton"] = _reorder(current["boton"], ("link", "cupon"))
        if kind == "condicion":
            current["condicion"] = _reorder(current["condicion"], ("dato", "es"))
            for branch in ("entonces", "si_no"):
                if branch in current:
                    current[branch] = _reorder_steps(current[branch], depth + 1)
        ordered.append(current)
    return ordered


def _ordered(definition: Mapping[str, Any]) -> dict[str, Any]:
    """La definicion con las claves en el orden del esquema. No cambia ningun valor."""
    ordered = _reorder(definition, _TOP_KEYS)
    assert isinstance(ordered, dict)
    for key, order in _SUB_ORDER.items():
        if key in ordered:
            ordered[key] = _reorder(ordered[key], order)
    trigger = ordered.get("dispara")
    if isinstance(trigger, dict) and isinstance(trigger.get("silencio"), Mapping):
        trigger["silencio"] = _reorder(trigger["silencio"], ("lo_ultimo", "desde", "hasta", "conversaciones"))
    caps = ordered.get("topes")
    if isinstance(caps, dict) and isinstance(caps.get("repeticion"), Mapping):
        caps["repeticion"] = _reorder(caps["repeticion"], ("una_por", "otra_despues_de"))
    if "pasos" in ordered:
        ordered["pasos"] = _reorder_steps(ordered["pasos"])
    return ordered


def normalize_definition(
    definition: Mapping[str, Any],
    *,
    new_flow: bool,
    instance: InstanceView,
    other_schedules: Sequence[object] = (),
    catalog: TemplateCatalog | None = None,
    path: Sequence[Segment] = (),
) -> NormalizedDefinition:
    """Normaliza un borrador y le aplica la regla 1.

    Siempre completa ``esquema``, ``estado: borrador`` y ``producto`` (si la
    instancia tiene uno solo). Un flujo nuevo recibe los valores por defecto
    del esquema; uno con version, la definicion completa: cada clave que
    habria aparecido es ``required_key_missing`` sin regla, y no se completa.
    ``other_schedules`` son los horarios de las versiones activas de los
    otros flujos de la instancia (para el horario por defecto).
    """
    out = _Collector(path)
    if not isinstance(definition, Mapping):
        out.add(INVALID_VALUE, (), reason="Una definición es un objeto.")
        return NormalizedDefinition(definition={}, findings=tuple(out.findings))
    if depth_of(definition) > MAX_DEPTH:
        out.add(INVALID_VALUE, (), reason="La definición tiene más niveles de los que admite el esquema.")
        return NormalizedDefinition(definition=dict(definition), findings=tuple(out.findings))
    normalized: dict[str, Any] = copy.deepcopy(dict(definition))
    normalized.setdefault("esquema", SCHEMA)
    normalized.setdefault("estado", DRAFT)
    if "producto" not in normalized and instance.single_product is not None:
        normalized["producto"] = instance.single_product
    _Defaults(normalized, fill=new_flow, out=out, instance=instance,
              other_schedules=other_schedules, catalog=catalog).run()
    normalized = _ordered(normalized)
    findings = list(out.findings)
    findings.extend(check_definition(normalized, path=path, labels=instance.labels,
                                     literal_variables=instance.literal_variables))
    return NormalizedDefinition(definition=normalized, findings=tuple(_dedupe(findings)))


def _dedupe(findings: Iterable[Finding]) -> list[Finding]:
    seen: set[tuple[str, int | None, str]] = set()
    unique: list[Finding] = []
    for finding in findings:
        mark = (finding.code, finding.rule, finding.path)
        if mark not in seen:
            seen.add(mark)
            unique.append(finding)
    return unique


def dedupe_findings(findings: Iterable[Finding]) -> list[Finding]:
    """Un hallazgo por codigo, regla y ruta, en el orden en que aparecieron."""
    return _dedupe(findings)
