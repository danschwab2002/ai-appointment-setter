"""El modelo del motor de flujos: las capacidades, el plan, el arranque y la puerta.

Diseno de la T3a (2026-10-17), §3.1, sobre el diseno del motor de flujos
(2026-10-16), §1.0, §2.8 a §2.10. Es la gemela en Python de lo que la base
decide para un flujo del motor; la simulacion (``flow_replay``) la llama
sobre la captura de ATT1, y la T4 la va a armar desde la base.

**Lo que decide, y lo que recibe como hecho.** Decide solo lo que dice la
definicion: si arranca (el permiso pedido, la repeticion,
``no_arranca_mientras`` y si otro flujo le gana), el plan (las esperas, la
plantilla, el plazo y la bolsa) y, en la puerta, el plazo, el horario, los
topes, el estado del flujo y las salidas escritas. Todo lo demas es un hecho
con hora (``GateFacts``): la baja, la compra, la toma humana, la respuesta,
el conflicto de compra y la vida de la intencion. El control y la bolsa
llegan como protocolos (``ControlLine`` y ``BolsaLedger``), para que la
captura, la base o una prueba los armen.

**La puerta** (``evaluate_gate``) sigue el orden de la reevaluacion compartida
(``20260805000300_per_case_conversation_anchor.sql:256-404``) y despues el de
la autorizacion (``20260930000300_pilot_scope_audience_mode.sql:459-640``), con
las excepciones de capa ``sql`` y ``despacho`` del catalogo
(``flow_parity.EXCEPTIONS_V1``) aplicadas a todo flujo del motor. El orden lo
fija ``tests/fixtures/flow_simulation/gate_cases.json``. Dos diferencias con
el legado, a proposito:

* **la version activa no frena** a un recorrido en curso (decision 3; el
  ciclo, ``flow-change-cycle-v1.md:154-159``): el control se mira solo por su
  estado, como en ``flow_parity.eligible_at``;
* **la primera hora elegible** sale de ``first_eligible``, que junta el control,
  la franja y la bolsa como lo hace ``flow_parity.eligible_at``: cada condicion
  que falta da la primera hora en que puede cumplirse y se vuelve a mirar todo
  desde la mayor.

**Varios toques.** Desde la T2.1 (2026-10-21), ``ENGINE_CAPABILITIES_V1`` manda
hasta tres envios por camino, con la espera entre uno y otro: los de la forma
de su flujo del legado (``flow_policy.STEPS_BY_LEGACY_KIND``; el carrito de ATT1
tiene tres). La vista previa del lienzo (``PREVIEW_CAPABILITIES``) no tiene
limite. Los dos siguen la regla del legado
(``20260813000100_absolute_followup_deadlines.sql``): cada paso despues del
primero se mide desde el primer envio aceptado (``:337-350``) y todos comparten
el vencimiento del primero (``:355``, ``:380``).

Es puro: no lee el entorno, no hace red ni toca bases. No importa
``flow_parity``: el orden de los imports es ``flow_parity -> flow_engine ->
flow_schedule / flow_definition``.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import Any, Protocol

from .flow_definition import (
    ANY_TEMPLATE,
    PAYMENT_FAILURE_CONDITION_DATA,
    condition_chain,
    DEFAULT_VARIABLES,
    MAX_DEPTH,
    NEVER,
    NO_CAP,
    PERSONAL_COUPON,
    PERSONAL_COUPONS_PER_PATH,
    REGISTRATION_EVENT,
    REGISTRATION_KEY,
    TO_CREATE,
    TemplateLiteral,
    is_literal_variable,
    is_keyword_rule_key,
    is_pool,
    parse_due_anchor,
    parse_duration,
    parse_event_anchor,
    parse_flow_ref,
    step_type,
    trigger_of,
)
from .flow_audience import AUDIENCE_FORMS, EVENT_HOUR_VARIABLE, PERMISSION_BY_STATUS, audience_form
from .flow_policy import STEPS_BY_LEGACY_KIND
from .flow_schedule import DEFAULT_ZONE, LAST_MINUTE, Franja, franja_of, is_open, next_open

__all__ = [
    "ENGINE_CAPABILITIES_NATIVE", "ENGINE_CAPABILITIES_NATIVE_AUDIENCE", "ENGINE_CAPABILITIES_NATIVE_KEYWORD", "NATIVE_KEYWORD_TRIGGER", "NATIVE_KEYWORD_VARIABLES", "NATIVE_AUDIENCE_FORMS", "NATIVE_AUDIENCE_VARIABLES", "NATIVE_AUDIENCE_PERMISSIONS", "NATIVE_AUDIENCE_TRIGGER", "ENGINE_CAPABILITIES_NATIVE_MULTITOUCH", "ENGINE_CAPABILITIES_NATIVE_PAYMENT_FAILURE", "ENGINE_CAPABILITIES_NATIVE_CART_MULTITOUCH", "NATIVE_COUPON_FIRST_VARIABLES", "NATIVE_COUPON_NEXT_VARIABLES", "NATIVE_MAX_PERSONAL_COUPONS", "NATIVE_PERSONAL_COUPON_BUTTON", "NATIVE_PERSONAL_COUPON_TRIGGERS", "NATIVE_MULTITOUCH_TRIGGERS", "NATIVE_TOUCH_STEP_PREFIX", "ENGINE_CAPABILITIES_NATIVE_SILENCE", "ENGINE_CAPABILITIES_NATIVE_REGISTRATION", "ENGINE_CAPABILITIES_NATIVE_REGISTRATION_REMINDER", "ENGINE_CAPABILITIES_NATIVE_PURCHASE_REMINDER", "is_purchase_reminder", "REGISTRATION_TRIGGER", "is_registration_reminder", "is_registration_trigger", "ENGINE_CAPABILITIES_V1", "LEGACY_REASON_PARAMETERS", "NATIVE_CAPABILITIES_BY_TRIGGER", "ENGINE_CAPABILITIES_NATIVE_PAYMENT_SLIP", "NATIVE_PAYMENT_SLIP_DUE_ANCHORS", "NATIVE_PAYMENT_SLIP_TRIGGER", "NATIVE_PAYMENT_SLIP_VARIABLES", "NATIVE_SILENCE_TRIGGER", "LEGACY_REASON_TO_MOTIVO", "PREVIEW_CAPABILITIES", "PROPOSED_TO_CONTRACT_OWNER",
    "BolsaLedger", "ControlLine", "Eligible", "EngineCapabilities", "EngineFlow", "Firing", "FlowRef",
    "GateDecision", "GateFacts", "PersonView", "Plan", "PlanInvalid", "PlanNotSupported", "PlannedStep",
    "RunView", "StartDecision", "evaluate_gate", "first_eligible", "legacy_motivo", "native_audience_form", "native_not_supported", "native_payment_failure_branches", "native_payment_failure_paths", "native_trigger_key", "native_variables_fit", "is_native_personal_coupon_button", "not_supported", "plan_start",
    "plan_steps", "pool_zone", "step_start", "wins",
]

NOT_SUPPORTED = "engine_not_supported"
# D-43.2 (4.3): la capacidad que un motor declara cuando ejecuta ``dispara.registro``. Desde la segunda parte
# (20261127500000) la declara el motor nativo, solo con el registro prendido en el bridge
# (``native_not_supported(..., registration=True)``, D-43.10); el legado, nunca.
REGISTRATION_TRIGGER = "intencion:registro"
# Mas envios por camino de los que ejecuta el motor (las capacidades).
TOO_MANY_SENDS = "demasiados_envios"
# El estado del control que deja arrancar (pilot_runtime_controls.runtime_state).
ARMED = "armed"
# El motivo de un control que no esta armado (§2.9 del diseno): solo paused es
# flujo_pausado; closed es el flujo apagado; inactive (una version activada
# sin armar) no tiene motivo en el contrato.
CONTROL_REASON: Mapping[str, str | None] = MappingProxyType({
    "paused": "flujo_pausado",
    "closed": "flujo_apagado",
    "inactive": None,
})
# Las excepciones del catalogo (flow_parity.EXCEPTIONS_V1) que cambian lo que
# decide la puerta. Las de capa sql y despacho las tiene todo flujo del motor
# (§2.8); sin ellas, la puerta hace lo que dice el esquema.
TAKEOVER_ONLY_IN_ITS_CONVERSATION = "toma_humana_en_su_conversacion"
NO_WINDOW_ESCALATES = "sin_horario_escala"
LIVE_INTENT = "intencion_viva"
PURCHASE_CONFLICT_STOPS_ALL = "conflicto_de_compra_frena_todo"
# Las decisiones de la puerta.
DECISIONS = ("mandar", "esperar", "cancelar", "pausar", "escalar", "vencer")
_MAX_STEPS = 10_000


def _require_aware(at: datetime) -> None:
    if not isinstance(at, datetime) or at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("instant_without_zone")


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


# ---------------------------------------------------------------------------
# Las capacidades (§2.10 del diseno). La regla 14 de la T2 las importa.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class EngineCapabilities:
    """Lo que el motor ejecuta. Todo lo demas es «todavia no» (``engine_not_supported``)."""

    triggers: frozenset[str]          # "carrito", "pago_fallido", "intencion", "silencio:agente", "silencio:persona"
    step_types: frozenset[str]        # "esperar", "plantilla"
    max_sends_per_path: int | None    # 3 en la v1; None (sin limite) solo en la vista previa del lienzo
    waits_between_sends: bool         # una espera despues de un envio y antes del siguiente
    variables: frozenset[str]         # "nombre", "producto"
    buttons: frozenset[str]           # "checkout"
    exits: frozenset[str]             # "compra", y "contesta" solo con un silencio
    relations_between_engine_flows_only: bool
    # E-483: la salida contesta tambien con un disparo de evento (el nativo de varios toques: la
    # reevaluacion corta el toque siguiente con la respuesta, prospect_replied).
    reply_exit_with_events: bool = False
    # F4 (20261127300000): el texto fijo de un marcador, ``{"texto": …}`` en variables. Lo manda el envio
    # nativo generico (worker._compose_native_step_proposal); el legado, el silencio y la ficha no (D-F4.3).
    literal_variables: bool = False


ENGINE_CAPABILITIES_V1 = EngineCapabilities(
    triggers=frozenset({"carrito", "pago_fallido", "intencion", "silencio:agente", "silencio:persona"}),
    step_types=frozenset({"esperar", "plantilla"}),
    max_sends_per_path=3,
    waits_between_sends=True,
    # cuando, precio y vence (1.1): las llena el bridge en A1, Z y el seguimiento del pago rechazado.
    variables=frozenset({"nombre", "producto", "cuando", "precio", "vence"}),
    buttons=frozenset({"checkout"}),
    exits=frozenset({"compra", "contesta"}),
    relations_between_engine_flows_only=True,
)
# La v1 sin limite de envios por camino, y nada mas distinto: la vista previa del
# lienzo de flujos (diseno de la T3a, §5.3 y §6).
PREVIEW_CAPABILITIES = dataclasses.replace(ENGINE_CAPABILITIES_V1, max_sends_per_path=None)


def _max_sends(steps: object, depth: int = 0) -> int:
    """Los envios del camino que mas tiene: cada plantilla y cada conversar, y de una condicion la rama con mas.

    Copiada de ``flow_validator._max_sends`` (``flow_validator.py:537-548``), que
    es privada; la ata con la politica la tabla de equivalencias de
    ``tests/test_flow_engine_shared_cases.py``.
    """
    if not isinstance(steps, list) or depth > MAX_DEPTH:
        return 0
    total = 0
    for step in steps:
        kind = step_type(step)
        if kind in ("plantilla", "conversar"):
            total += 1
        elif kind == "condicion":
            total += max(_max_sends(step.get(name), depth + 1) for name in ("entonces", "si_no"))
    return total


def _walk_steps(steps: object, depth: int = 0) -> list[Mapping[str, Any] | object]:
    """Todos los pasos, ramas de una condicion incluidas, en el orden en que se escriben."""
    if not isinstance(steps, list) or depth > MAX_DEPTH:
        return []
    out: list[Mapping[str, Any] | object] = []
    for step in steps:
        out.append(step)
        if step_type(step) == "condicion":
            for name in ("entonces", "si_no"):
                out.extend(_walk_steps(step.get(name), depth + 1))
    return out


def not_supported(definition: Mapping[str, Any], capabilities: EngineCapabilities = ENGINE_CAPABILITIES_V1
                  ) -> tuple[str, ...]:
    """Los codigos engine_not_supported:<que> de la definicion, en orden; vacio si el motor la ejecuta.

    Los envios por camino se cuentan con la regla de flow_validator._max_sends (flow_validator.py:537-548:
    cada plantilla y cada conversar, y de una condicion la rama con mas), copiada, no importada.

    Mira, en este orden: el disparador, el tipo de cada paso (con sus variables
    y su boton), una espera despues de un envio (entre dos envios, solo si las
    capacidades no la admiten; despues del ultimo, siempre), los envios por
    camino y las salidas. Lo que la definicion no trae no se marca: la forma la mira la
    regla 1. Las relaciones con un flujo del legado necesitan el mundo, y las
    mira la regla 14 (``relation_with_legacy_flow``), no esta funcion.
    """
    found: list[str] = []

    def add(what: str) -> None:
        code = f"{NOT_SUPPORTED}:{what}"
        if code not in found:
            found.append(code)

    trigger = trigger_of(definition) if isinstance(definition.get("dispara"), Mapping) else None
    if "dispara" in definition:
        if trigger is None:
            add("disparo_desconocido")
        elif trigger.kind == "silencio":
            silence = definition["dispara"].get("silencio")
            speaker = silence.get("lo_ultimo") if isinstance(silence, Mapping) else None
            if f"silencio:{speaker}" not in capabilities.triggers:
                add("disparo_silencio")
        elif trigger.is_keyword:
            # Z2 3.9: la palabra clave (el valor es la clave de una regla, no un evento).
            if NATIVE_KEYWORD_TRIGGER not in capabilities.triggers:
                add("disparo_palabra_clave")
        elif trigger.event not in capabilities.triggers:
            add(f"disparo_{trigger.event or 'desconocido'}")
        # D-43.2 (4.3): el filtro del formulario de registro. Ningun motor lo ejecuta todavia (la base no
        # rutea un envio de registro a un flujo): «todavia no», para que el AE no lo publique.
        if REGISTRATION_KEY in definition["dispara"] and REGISTRATION_TRIGGER not in capabilities.triggers:
            add("disparo_registro")
    steps = definition.get("pasos")
    for step in _walk_steps(steps):
        kind = step_type(step)
        if kind not in capabilities.step_types:
            add(kind or "desconocido")
            continue
        if kind == "plantilla":
            assert isinstance(step, Mapping)
            for variable in step.get("variables") or ():
                if is_literal_variable(variable) or isinstance(variable, Mapping):
                    # F4: el texto fijo no es un nombre; lo manda solo un motor que lo sabe armar.
                    if not capabilities.literal_variables:
                        add("variable_texto")
                elif variable not in capabilities.variables:
                    add(f"variable_{variable}")
            button = step.get("boton")
            if isinstance(button, Mapping) and button.get("link") not in capabilities.buttons:
                add(f"boton_{button.get('link')}")
    if isinstance(steps, list):
        # Una espera despues del ultimo envio no lleva a nada; una entre dos envios
        # vale si las capacidades la admiten.
        sends_seen = 0
        wait_after_send = False
        waited_a_minute = False
        for step in steps:
            kind = step_type(step)
            if kind in ("plantilla", "conversar"):
                if sends_seen and not waited_a_minute:
                    # Dos envios seguidos: el segundo tiene que esperar al menos un minuto (T2.1).
                    add("espera_entre_envios")
                sends_seen += 1
                wait_after_send = waited_a_minute = False
            elif kind == "esperar" and sends_seen:
                wait_after_send = True
                minutes = parse_duration(step.get("esperar")) if isinstance(step, Mapping) else None
                waited_a_minute = waited_a_minute or minutes is None or minutes > 0
                if not capabilities.waits_between_sends:
                    add("espera_despues_del_envio")
        if wait_after_send:
            add("espera_despues_del_envio")
    if capabilities.max_sends_per_path is not None and _max_sends(steps) > capabilities.max_sends_per_path:
        add(TOO_MANY_SENDS)
    ends = definition.get("termina")
    exits = ends.get("si") if isinstance(ends, Mapping) else None
    for exit_name in exits if isinstance(exits, list) else ():
        if exit_name not in capabilities.exits:
            add(f"salida_{exit_name}")
        elif exit_name == "contesta" and trigger is not None and trigger.kind == "evento" \
                and not capabilities.reply_exit_with_events:
            # Con un disparo de evento, contesta es «todavia no» (diseno, §2.10).
            add("contesta_con_disparo_de_evento")
    return tuple(found)


# El motor nativo de flow-engine-v2 (§9, el PR 2 en 20261024000200): ejecuta un flujo que nace en el
# motor, sin legado, disparado por la compra o, desde 20261028000200 (E-161, §19), por el carrito
# abandonado, desde 20261030000200 (E-207, §23), por el pago rechazado y, desde 20261101000100 (E-247,
# §25; el bridge, E-252), por el formulario (``intencion``: el primer contacto, que cortan solos el
# carrito, el pago rechazado, la compra, la baja y la derivacion, con el freno del legado). Un solo envio
# (las formas de pasos ``nativo:compra``, ``nativo:carrito``, ``nativo:pago_fallido`` y
# ``nativo:intencion``), con las
# variables que declara el paso de entre ``nombre`` y ``producto`` (E-115, 20261026000100), sin boton
# declarado, y el paso ``etiquetar`` (lo ejecuta el bridge, PR 3; la regla 5 lo deja solo con la
# compra). La salida ``compra`` (la del carrito: la compra corta el caso antes del envio, el freno de la
# reevaluacion). La plantilla puede traer botones de URL fija y de respuesta rapida: no llevan parametro
# (los mira la regla 13 contra el catalogo, flow-engine-v2 2.6.0). ``buttons`` vacio es el ``boton`` que
# declara el paso, no los botones de la plantilla.
ENGINE_CAPABILITIES_NATIVE = EngineCapabilities(
    triggers=frozenset({"compra", "carrito", "pago_fallido", "intencion"}),
    step_types=frozenset({"esperar", "plantilla", "etiquetar"}),
    max_sends_per_path=1,
    waits_between_sends=False,
    variables=frozenset({"nombre", "producto"}),
    buttons=frozenset(),
    exits=frozenset({"compra"}),
    relations_between_engine_flows_only=True,
    # F4: el texto fijo, en la compra, el carrito, el pago rechazado, el formulario y (por las que se derivan de
    # estas) la audiencia; la base marca esas formas con texto_fijo (20261127300000).
    literal_variables=True,
)
# El disparador nativo del seguimiento a 24 h con cupon (P22-1 de M16): un silencio en el que lo ultimo lo
# dijo el agente. El silencio con lo ultimo de la persona (la reactivacion) sigue fuera del motor nativo.
NATIVE_SILENCE_TRIGGER = "silencio:agente"
# Lo que el motor nativo ejecuta con ese silencio: lo que hace el barrido del legado
# (``followup_discount.ConversationFollowupSweeper``), que manda en el momento del barrido. Un solo envio,
# sin espera; la plantilla con las variables del paso, de entre nombre y producto; el boton del checkout
# con un cupon fijo (``boton: {link: checkout, cupon: <codigo>}``: ``parse_followup_template`` exige ese
# boton primero y, despues, nada o la respuesta rapida «No más mensajes», E-272); y las salidas compra y
# contesta. Lo ejecutan la reserva nativa de la base
# (``claim_flow_engine_silence_v1``, P22-2, 20261101000200) y el barrido nativo del bridge
# (``native_silence.NativeSilenceSweepers``, P22-3, E-269), con la ventana de 24 a 72 h del legado.
ENGINE_CAPABILITIES_NATIVE_SILENCE = EngineCapabilities(
    triggers=frozenset({"silencio:agente"}),
    step_types=frozenset({"plantilla"}),
    max_sends_per_path=1,
    waits_between_sends=False,
    variables=frozenset({"nombre", "producto"}),
    buttons=frozenset({"checkout"}),
    exits=frozenset({"compra", "contesta"}),
    relations_between_engine_flows_only=True,
)
# U4 (flow-engine-v2 §37, 20261128100000): con FLOW_LITERAL_VARIABLES_ENABLED, el seguimiento manda un texto fijo
# como tercera variable (``[nombre, producto, {texto: …}]``, el ``{{3}}`` de FollowupTemplate.params). Sin el flag,
# las de arriba: el texto fijo es ``variable_texto``.
ENGINE_CAPABILITIES_NATIVE_SILENCE_LITERAL = dataclasses.replace(
    ENGINE_CAPABILITIES_NATIVE_SILENCE, literal_variables=True)
# El pago rechazado nativo con sus ramas (P-16, E-306, flow-engine-v2 §27): lo de los eventos, mas la
# condicion (solo con los datos del pago rechazado, en una cadena al final, cada rama con una sola
# plantilla) y el boton del checkout, sin cupon o con un cupon fijo (el link nuestro con
# ``offDiscount=<codigo>``, como el seguimiento con cupon). El cupon personal es la fase B. Un envio por
# camino: la condicion elige uno. Lo ejecutan la base (20261103000900) y el envio del bridge (A5). Desde
# E-483 (C3, 20261112210300), con las capacidades de varios toques de abajo, cada rama puede seguir con sus
# toques (B1, esperar, B2 o Z, como el legado de ATT1).
ENGINE_CAPABILITIES_NATIVE_PAYMENT_FAILURE = dataclasses.replace(
    ENGINE_CAPABILITIES_NATIVE,
    step_types=ENGINE_CAPABILITIES_NATIVE.step_types | {"condicion"},
    buttons=frozenset({"checkout"}),
)
NATIVE_PAYMENT_FAILURE_TRIGGER = "pago_fallido"
# E-483 (C1 y C5 del mapa del 12/11, 20261112210000): el carrito, el formulario y el pago rechazado nativos
# mandan hasta tres toques, con la espera entre uno y otro (la forma de la base suma native_touch_2 y
# native_touch_3). Con mas de un envio: la salida contesta escrita (la reevaluacion corta el toque siguiente
# con la respuesta), el boton solo en el primero y sin condicion despues de un envio; el pago rechazado elige
# su rama antes del primer envio y cada rama lleva su seguimiento (C3, 20261112210300). La compra (la bienvenida)
# sigue de un envio. El bridge manda los toques siguientes solo con FLOW_ENGINE_NATIVE_MULTITOUCH_ENABLED.
NATIVE_MULTITOUCH_TRIGGERS = frozenset({"carrito", "intencion", NATIVE_PAYMENT_FAILURE_TRIGGER})
NATIVE_MAX_SENDS = 3
NATIVE_TOUCH_STEP_PREFIX = "native_touch_"
ENGINE_CAPABILITIES_NATIVE_MULTITOUCH = dataclasses.replace(
    ENGINE_CAPABILITIES_NATIVE,
    max_sends_per_path=NATIVE_MAX_SENDS,
    waits_between_sends=True,
    exits=frozenset({"compra", "contesta"}),
    reply_exit_with_events=True,
)
ENGINE_CAPABILITIES_NATIVE_PAYMENT_FAILURE_MULTITOUCH = dataclasses.replace(
    ENGINE_CAPABILITIES_NATIVE_PAYMENT_FAILURE,
    max_sends_per_path=NATIVE_MAX_SENDS,
    waits_between_sends=True,
    exits=frozenset({"compra", "contesta"}),
    reply_exit_with_events=True,
)
# E-483 (C2 del mapa del 12/11, 20261112210500): el cupon propio por persona en el carrito y en el pago
# rechazado sin cadena, en cualquier toque. El boton es ``{link: checkout, cupon: personal}``: el primer cupon
# del camino es el ordinal 1 del caso y el segundo el 2 (dos por caso como maximo, ``PERSONAL_COUPONS_PER_PATH``,
# como la tabla ``recovery_coupons``); vence a las 24 h de la hora del toque y el bridge lo dice en la hora del
# pais. Con el cupon, el toque puede decir ``precio`` y ``vence`` y, solo el primer envio (su ancla es el
# evento), ``cuando``. La compra, el formulario y el seguimiento no lo llevan; en la cadena del pago rechazado
# tampoco (su politica es una sola para todas las ramas). El bridge lo arma solo con
# FLOW_ENGINE_NATIVE_PERSONAL_COUPON_ENABLED.
NATIVE_PERSONAL_COUPON_TRIGGERS = frozenset({"carrito", NATIVE_PAYMENT_FAILURE_TRIGGER})
NATIVE_PERSONAL_COUPON_BUTTON: Mapping[str, str] = MappingProxyType({"link": "checkout", "cupon": PERSONAL_COUPON})
NATIVE_MAX_PERSONAL_COUPONS = PERSONAL_COUPONS_PER_PATH
# Las variables de un toque con el cupon propio, en el orden en que las admite la base (coupon_variables_de).
NATIVE_COUPON_FIRST_VARIABLES = ("nombre", "producto", "cuando", "precio", "vence")
NATIVE_COUPON_NEXT_VARIABLES = ("nombre", "producto", "precio", "vence")
ENGINE_CAPABILITIES_NATIVE_CART_MULTITOUCH = dataclasses.replace(
    ENGINE_CAPABILITIES_NATIVE_MULTITOUCH,
    variables=frozenset(NATIVE_COUPON_FIRST_VARIABLES),
    buttons=frozenset({"checkout"}),
)
ENGINE_CAPABILITIES_NATIVE_PAYMENT_FAILURE_MULTITOUCH = dataclasses.replace(
    ENGINE_CAPABILITIES_NATIVE_PAYMENT_FAILURE_MULTITOUCH,
    variables=frozenset(NATIVE_COUPON_FIRST_VARIABLES),
)
# E-528 (C4 del mapa del 12/11, P25 de M16): la ficha de OXXO impresa y sin pagar, nativa. Dos toques como el
# legado de ATT1 (att1-ficha v3): C1 a la hora de la impresion (con la espera de gracia) y C3 el dia del
# vencimiento a las 09:00 de la persona, con la espera anclada al vencimiento entre los dos
# (``esperar: {vencimiento: {dias_antes: 0, a_las: "09:00"}}``, D-P25-1). El ancla es la de C3 del legado
# (``payment_slip_reminders.PAYMENT_SLIP_STEPS``): una constante del codigo (D-P25-2); C2 no va (D-P25-4).
# Las variables: nombre, producto, medio_de_pago (la tienda, «OXXO») y vencimiento (el dia en que vence). El
# boton es el link a la ficha, sin cupon. La salida compra y ficha_vencida (el corte del codigo, hoy > el
# vencimiento, D-P25-3); contesta no, a proposito: contestar no corta C3 (20261019000800, la secuencia del
# caso es de una ficha), un «no» claro si (F-150, en el bridge). La base lo abre (20261113200000) y el
# validador lo deja publicar solo con FLOW_ENGINE_NATIVE_PAYMENT_SLIP_ENABLED (NativeRuntime.native_payment_slip).
NATIVE_PAYMENT_SLIP_TRIGGER = "ficha_impresa"
NATIVE_PAYMENT_SLIP_MAX_SENDS = 2
NATIVE_PAYMENT_SLIP_VARIABLES = ("nombre", "producto", "medio_de_pago", "vencimiento")
# (dias_antes, minutos de a_las): solo C3, el dia del vencimiento a las 09:00.
NATIVE_PAYMENT_SLIP_DUE_ANCHORS = frozenset({(0, 9 * 60)})
NATIVE_PAYMENT_SLIP_BUTTON: Mapping[str, str] = MappingProxyType({"link": "ficha"})
ENGINE_CAPABILITIES_NATIVE_PAYMENT_SLIP = EngineCapabilities(
    triggers=frozenset({NATIVE_PAYMENT_SLIP_TRIGGER}),
    step_types=frozenset({"esperar", "plantilla"}),
    max_sends_per_path=NATIVE_PAYMENT_SLIP_MAX_SENDS,
    waits_between_sends=True,
    variables=frozenset(NATIVE_PAYMENT_SLIP_VARIABLES),
    buttons=frozenset({"ficha"}),
    exits=frozenset({"compra", "ficha_vencida"}),
    relations_between_engine_flows_only=True,
)
# Las variables del seguimiento, en su orden: las que manda el barrido (FollowupTemplate.params).
FOLLOWUP_VARIABLES = ("nombre", "producto")


def is_followup_literal_variables(variables: object) -> bool:
    """U4 (§37): ``[nombre, producto, {texto: …}]``, el texto fijo en el ``{{3}}`` del seguimiento.

    El barrido manda siempre el nombre en ``{{1}}`` y el producto en ``{{2}}`` (FollowupTemplate.params): el texto
    va tercero y es uno solo (D-U4.2).
    """
    return (isinstance(variables, list) and len(variables) == len(FOLLOWUP_VARIABLES) + 1
            and variables[:len(FOLLOWUP_VARIABLES)] == list(FOLLOWUP_VARIABLES)
            and is_literal_variable(variables[-1]))
# La ventana del silencio nativo, en minutos (P22-3, E-269): la del barrido del legado, de 24 a 72 h.
NATIVE_SILENCE_MIN_MINUTES = 24 * 60
NATIVE_SILENCE_MAX_MINUTES = 72 * 60
# El permiso con el que entra cada disparador nativo (``_flow_engine_native_unsupported``, 20261028000200):
# la compra con ``compra`` (la regla 17: una sola plantilla de utilidad) y el carrito con ``formulario``
# (la intencion con consentimiento que la admision portable correlaciono con ese carrito), y el pago
# rechazado tambien con ``formulario`` (20261030000200, E-207: la intencion con la que la admision portable
# correlaciono ese rechazo, como el pago rechazado del legado con ``consented_intent``). El formulario
# (``intencion``, 20261101000100, E-247; el bridge, E-252) entra con ``formulario``: el envio consentido que
# lo disparo. El silencio del agente entra con ``conversacion`` (P22-1 de M16): la persona nos escribio en
# esa conversacion, como el seguimiento con cupon del legado.
NATIVE_PERMISSION_BY_TRIGGER: Mapping[str, str] = MappingProxyType(
    {"compra": "compra", "carrito": "formulario", "pago_fallido": "formulario", "intencion": "formulario",
     # 4.3 (D-43.6): el registro entra como el formulario, con el envio consentido que lo disparo.
     REGISTRATION_TRIGGER: "formulario",
     # E-528 (C4): la ficha, con la intencion que la admision v2 correlaciono con esa ficha.
     NATIVE_PAYMENT_SLIP_TRIGGER: "formulario",
     NATIVE_SILENCE_TRIGGER: "conversacion"})
# Las capacidades del motor nativo, por disparador (P22-1 de M16, flow-engine-v2 §24). Los tres eventos
# tienen las de ``ENGINE_CAPABILITIES_NATIVE``; el silencio con lo ultimo del agente (el seguimiento a 24 h
# con cupon), las suyas. Un disparador que no esta aca no lo ejecuta el motor nativo: la regla 14 lo mide
# con ``ENGINE_CAPABILITIES_NATIVE`` y da ``motor_nativo:disparador``, como antes. Los eventos salen de
# ``ENGINE_CAPABILITIES_NATIVE.triggers``: un evento nativo nuevo se suma ahi y en
# ``NATIVE_PERMISSION_BY_TRIGGER``, como hasta ahora.
# 4.3 segunda parte (D-43.7, 20261127500000): la confirmacion de un registro a un evento. El formulario propio
# de registro (``dispara: {evento: intencion, registro: <clave>}``) con las capacidades del primer contacto
# nativo de un toque: una sola plantilla con nombre y producto, sin boton declarado y sin espera despues del
# envio, y la salida compra. Una sola confirmacion: los toques siguientes (un recordatorio antes del evento)
# no entran aunque el bridge mande varios toques. La base dice lo mismo (``motor_nativo:forma`` con dos).
ENGINE_CAPABILITIES_NATIVE_REGISTRATION = dataclasses.replace(
    ENGINE_CAPABILITIES_NATIVE,
    triggers=ENGINE_CAPABILITIES_NATIVE.triggers | {REGISTRATION_TRIGGER},
)
# T6 (4.3 parte 3, 20261128400000): la confirmacion y su recordatorio antes del evento. Dos envios (la
# confirmacion y el recordatorio), la espera anclada al evento en el medio, nombre y producto (y el texto fijo),
# sin boton y solo la salida compra (D-REC.7: contestar no corta el recordatorio). La forma exacta la mira
# ``_native_registration_reminder_not_supported``; la base dice lo mismo (``_flow_engine_native_registration_
# reminder``). Solo con ``registration_reminder`` (OWN_FORMS_REGISTRATION_REMINDER_ENABLED y los del registro).
ENGINE_CAPABILITIES_NATIVE_REGISTRATION_REMINDER = dataclasses.replace(
    ENGINE_CAPABILITIES_NATIVE_REGISTRATION,
    max_sends_per_path=2,
    waits_between_sends=True,
)
NATIVE_CAPABILITIES_BY_TRIGGER: Mapping[str, EngineCapabilities] = MappingProxyType({
    **{event: ENGINE_CAPABILITIES_NATIVE for event in sorted(ENGINE_CAPABILITIES_NATIVE.triggers)},
    **{event: ENGINE_CAPABILITIES_NATIVE_MULTITOUCH for event in sorted(NATIVE_MULTITOUCH_TRIGGERS)},
    "carrito": ENGINE_CAPABILITIES_NATIVE_CART_MULTITOUCH,
    NATIVE_PAYMENT_FAILURE_TRIGGER: ENGINE_CAPABILITIES_NATIVE_PAYMENT_FAILURE_MULTITOUCH,
    NATIVE_SILENCE_TRIGGER: ENGINE_CAPABILITIES_NATIVE_SILENCE,
    # E-528 (C4): la ficha; native_trigger_key la da solo con payment_slip (el flag del bridge).
    NATIVE_PAYMENT_SLIP_TRIGGER: ENGINE_CAPABILITIES_NATIVE_PAYMENT_SLIP,
    # 4.3 (D-43.10): el registro; native_trigger_key lo da solo con registration (los flags del registro).
    REGISTRATION_TRIGGER: ENGINE_CAPABILITIES_NATIVE_REGISTRATION,
})
# Con que repite cada disparador nativo: un evento, por persona o por persona y oferta; el silencio, como
# el legado, una vez por conversacion y nunca otra (el indice unico de ``conversation_followup_events``
# por conversacion, 20260928000400:119-121, no deja una segunda).
NATIVE_EVENT_REPEAT_UNITS = ("persona", "persona_y_oferta")
NATIVE_REPEAT_BY_TRIGGER: Mapping[str, tuple[str, ...]] = MappingProxyType({
    **{event: NATIVE_EVENT_REPEAT_UNITS for event in sorted(ENGINE_CAPABILITIES_NATIVE.triggers)},
    NATIVE_SILENCE_TRIGGER: ("conversacion",),
    # 4.3 (D-43.8): por persona (o persona y oferta), contado solo entre los registros al mismo evento.
    REGISTRATION_TRIGGER: NATIVE_EVENT_REPEAT_UNITS,
})
# E-483, para E-484 (20261112210600): el disparo por audiencia (``dispara.fecha``, ``dispara.cada`` o
# ``dispara.manual``). La persona de la lista congelada de una ocurrencia entra a la admision nativa atada al
# flujo y a su version (``fuente: audiencia``), con la forma ``nativo:audiencia``: hasta tres toques con nombre y
# producto, sin boton y sin cupon, y la salida contesta escrita si hay mas de uno. Entra con permiso
# ``formulario`` (prospectas) o ``compra`` (clientas). La base lo abre siempre (como los varios toques); lo que
# deja publicarlo o no es el flag: ``native_not_supported(..., audience=True)`` solo con
# FLOW_ENGINE_NATIVE_MULTITOUCH_ENABLED (``NativeRuntime.native_multitouch``); sin el, la audiencia es
# ``motor_nativo:disparador``, como antes.
NATIVE_AUDIENCE_TRIGGER = "audiencia"
# El disparo por audiencia de E-484: una sola fuente, ``flow_audience`` (las tres formas y el permiso de cada
# ``para.es``: prospecta con formulario, clienta con compra). Aca son alias para quien ya los importaba.
NATIVE_AUDIENCE_FORMS = AUDIENCE_FORMS
NATIVE_AUDIENCE_PERMISSIONS = frozenset(PERMISSION_BY_STATUS.values())
# 4.4 (flow-audience-trigger-v1, D-44.1): la audiencia suma hora_evento, la hora del ``evento`` del flujo en la
# zona de cada persona (la llena el bridge, worker; la base la deja pasar desde 20261126700000).
NATIVE_AUDIENCE_VARIABLES = ("nombre", "producto", EVENT_HOUR_VARIABLE)
ENGINE_CAPABILITIES_NATIVE_AUDIENCE = dataclasses.replace(
    ENGINE_CAPABILITIES_NATIVE_MULTITOUCH,
    triggers=frozenset({NATIVE_AUDIENCE_TRIGGER}),
    variables=frozenset(NATIVE_AUDIENCE_VARIABLES),
)
# Z2 3.9 (keyword-flow-trigger-v1, 20261127400000): ``dispara: {palabra_clave: <clave de una regla>}``. Cuando el
# primer mensaje de una conversacion que abrio la persona trae la palabra de esa regla, el bridge le pasa la
# conversacion a la admision nativa (``fuente: palabra_clave``) y la base elige los flujos de la regla. La forma
# ``nativo:palabra_clave``: hasta tres toques con nombre y producto, sin boton despues del primero y sin cupon,
# la salida contesta escrita si hay mas de uno (como la audiencia). Entra con permiso ``conversacion`` (la
# persona nos escribio, D-Z2.3) y sin ``contesto_a`` (no es una respuesta a una plantilla). La base lo abre
# siempre; lo que deja publicarlo es ``native_not_supported(..., keyword=True)``, solo con
# KEYWORD_RULES_ENABLED, FLOW_ENGINE_ENABLED y KEYWORD_FLOW_TRIGGER_ENABLED (``NativeRuntime.native_keyword``).
NATIVE_KEYWORD_TRIGGER = "palabra_clave"
NATIVE_KEYWORD_VARIABLES = ("nombre", "producto")
ENGINE_CAPABILITIES_NATIVE_KEYWORD = dataclasses.replace(
    ENGINE_CAPABILITIES_NATIVE_MULTITOUCH,
    triggers=frozenset({NATIVE_KEYWORD_TRIGGER}),
    variables=frozenset(NATIVE_KEYWORD_VARIABLES),
)


def native_audience_form(definition: Mapping[str, Any]) -> str | None:
    """``fecha``, ``cada`` o ``manual`` si ``dispara`` es exactamente una de ellas con un objeto (E-484).

    La forma es la de ``flow_audience.audience_form``; el motor exige ademas que el valor sea un objeto,
    como ``_flow_engine_native_trigger`` en la base (20261112210600).
    """
    trigger = definition.get("dispara")
    key = audience_form(trigger)
    return key if key is not None and isinstance(trigger.get(key), Mapping) else None


# Las variables que el bridge sabe llenar en un paso nativo de la compra
# (``_flow_engine_native_steps('nativo:compra')``, ``variables_de``): el paso manda las que declara, en
# su orden, al menos una y ninguna repetida; otra lista es ``variables_differ`` (20261026000100).
NATIVE_PURCHASE_VARIABLES = ("nombre", "producto")


def native_variables_fit(variables: object, allowed: tuple[str, ...] = NATIVE_PURCHASE_VARIABLES, *,
                         literal: bool = False) -> bool:
    """Las variables de un paso nativo: una lista no vacia, sin nombres repetidos, de ``allowed``.

    El mismo criterio que el compilador de la base con ``variables_de`` (20261026000100) y, con el cupon
    propio, con ``coupon_variables_de`` (20261112210500). Con ``literal`` (F4, una forma con ``texto_fijo``,
    20261127300000), tambien ``{"texto": …}``, que puede repetirse; su texto lo mira la regla 1.
    """
    if not isinstance(variables, list) or not variables:
        return False
    names = [item for item in variables if isinstance(item, str)]
    return (
        all(item in allowed for item in names)
        and all(isinstance(item, str) or (literal and is_literal_variable(item)) for item in variables)
        and len(set(names)) == len(names)
    )


def is_native_personal_coupon_button(button: object) -> bool:
    """Si el boton es exactamente el del cupon propio: ``{link: checkout, cupon: personal}`` (E-483, C2)."""
    return isinstance(button, Mapping) and dict(button) == dict(NATIVE_PERSONAL_COUPON_BUTTON)
# Los motivos con los que la base no abre ni admite un flujo nativo (``_flow_engine_native_unsupported``).
NATIVE_UNSUPPORTED_TRIGGER = "motor_nativo:disparador"
NATIVE_UNSUPPORTED_PERMISSION = "motor_nativo:permiso"
NATIVE_UNSUPPORTED_REPEAT = "motor_nativo:repeticion"
NATIVE_UNSUPPORTED_PRIORITY = "motor_nativo:prioridad"


def is_registration_trigger(trigger: object) -> bool:
    """``{evento: intencion, registro: <clave>}`` y nada mas, con la clave del esquema (4.3, D-43.6).

    Es lo mismo que reconoce la base (``_flow_engine_native_trigger``, 20261127500000).
    """
    return (
        isinstance(trigger, Mapping)
        and set(trigger) == {"evento", REGISTRATION_KEY}
        and trigger.get("evento") == "intencion"
        and isinstance(trigger.get(REGISTRATION_KEY), str)
        and REGISTRATION_EVENT.fullmatch(trigger[REGISTRATION_KEY]) is not None
    )


# DAN-272 (20261223100000): el mensaje de la compra y, a lo sumo, un recordatorio. La respuesta de la persona lo
# corta (salida contesta escrita). Solo con FLOW_ENGINE_PURCHASE_REMINDER_ENABLED; sin el, un solo envio (regla 17).
ENGINE_CAPABILITIES_NATIVE_PURCHASE_REMINDER = dataclasses.replace(
    ENGINE_CAPABILITIES_NATIVE,
    max_sends_per_path=2,
    waits_between_sends=True,
    exits=frozenset({"compra", "contesta"}),
    reply_exit_with_events=True,
)


def is_purchase_reminder(definition: Mapping[str, Any]) -> bool:
    """Si la definicion es un flujo de la compra con mas de un envio (el mensaje y su recordatorio)."""
    steps = definition.get("pasos")
    return (definition.get("dispara") == {"evento": "compra"} and isinstance(steps, list)
            and sum(1 for step in steps if step_type(step) == "plantilla") > 1)


def is_registration_reminder(definition: Mapping[str, Any]) -> bool:
    """Si la definicion es un registro con ``evento`` o con una espera anclada al evento (T6, 20261128400000).

    No dice si la forma es la que el motor ejecuta (eso lo mira ``_native_registration_reminder_not_supported``):
    dice que la definicion pide el recordatorio. Es la misma condicion con la que la base entra a su forma.
    """
    if not is_registration_trigger(definition.get("dispara")):
        return False
    if "evento" in definition:
        return True
    steps = definition.get("pasos")
    return isinstance(steps, list) and any(
        step_type(step) == "esperar" and isinstance(step, Mapping) and isinstance(step.get("esperar"), Mapping)
        and "evento" in step["esperar"] for step in steps)


def _native_registration_reminder_not_supported(definition: Mapping[str, Any], add: Callable[[str], None]) -> None:
    """La forma del recordatorio (T6, 20261128400000): confirmacion, espera anclada al evento, recordatorio.

    Exactamente tres pasos: una plantilla, ``{esperar: {evento: {antes}}}`` con ``antes`` de 15m a 72h, y otra
    plantilla; ningun boton; ``evento`` con ``el`` y ``zona`` (la regla 1 mira su forma); y sin la salida
    contesta (D-REC.7). Lo mismo que ``_flow_engine_native_registration_reminder`` de la base.
    """
    steps = definition.get("pasos")
    shaped = (isinstance(steps, list) and len(steps) == 3
              and step_type(steps[0]) == "plantilla" and step_type(steps[2]) == "plantilla"
              and step_type(steps[1]) == "esperar" and isinstance(steps[1], Mapping)
              and set(steps[1]) == {"esperar"} and parse_event_anchor(steps[1].get("esperar")) is not None
              and all(isinstance(steps[i], Mapping) and isinstance(steps[i].get("plantilla"), str)
                      and set(steps[i]) <= {"plantilla", "idioma", "variables"} for i in (0, 2)))
    event = definition.get("evento")
    if not shaped or not isinstance(event, Mapping) or set(event) != {"el", "zona"}:
        add(f"{NOT_SUPPORTED}:recordatorio_registro")
    ends = definition.get("termina")
    exits = ends.get("si") if isinstance(ends, Mapping) else None
    if isinstance(exits, list) and "contesta" in exits:
        add(f"{NOT_SUPPORTED}:recordatorio_registro")


def native_trigger_key(definition: Mapping[str, Any], *, audience: bool = False,
                       payment_slip: bool = False, keyword: bool = False, registration: bool = False) -> str | None:
    """El disparador nativo de la definicion (``compra``, ``carrito``, ``pago_fallido`` o ``silencio:agente``).

    ``None`` si ``dispara`` no es exactamente un evento o un silencio que el motor nativo ejecuta. Con
    ``audience`` (E-483, para E-484: FLOW_ENGINE_NATIVE_MULTITOUCH_ENABLED), tambien ``audiencia`` para un
    disparo por fecha, cada cierto tiempo o manual; sin el, ``None`` como antes. Con ``payment_slip``
    (E-528, C4: FLOW_ENGINE_NATIVE_PAYMENT_SLIP_ENABLED), tambien ``ficha_impresa``; sin el, ``None``. Con
    ``keyword`` (Z2 3.9, ``NativeRuntime.native_keyword``), tambien ``palabra_clave`` para
    ``dispara: {palabra_clave: <clave>}`` con una clave con forma; sin el, ``None``.
    """
    trigger = definition.get("dispara")
    if not isinstance(trigger, Mapping):
        return None
    if set(trigger) == {NATIVE_KEYWORD_TRIGGER}:
        return NATIVE_KEYWORD_TRIGGER if keyword and is_keyword_rule_key(trigger[NATIVE_KEYWORD_TRIGGER]) else None
    if payment_slip and dict(trigger) == {"evento": NATIVE_PAYMENT_SLIP_TRIGGER}:
        return NATIVE_PAYMENT_SLIP_TRIGGER
    if is_registration_trigger(trigger):
        # 4.3 (D-43.10): con los flags del registro, ``intencion:registro``; sin ellos, None como antes.
        return REGISTRATION_TRIGGER if registration else None
    if native_audience_form(definition) is not None:
        return NATIVE_AUDIENCE_TRIGGER if audience else None
    if set(trigger) == {"evento"}:
        event = trigger.get("evento")
        key = event if isinstance(event, str) and event in ENGINE_CAPABILITIES_NATIVE.triggers else None
    elif set(trigger) == {"silencio"}:
        silence = trigger.get("silencio")
        speaker = silence.get("lo_ultimo") if isinstance(silence, Mapping) else None
        key = f"silencio:{speaker}" if isinstance(speaker, str) else None
    else:
        key = None
    return key if key in NATIVE_CAPABILITIES_BY_TRIGGER else None


def _native_silence_not_supported(definition: Mapping[str, Any], add: Callable[[str], None], *,
                                  literal: bool = False) -> None:
    """Lo que el silencio nativo exige ademas de sus capacidades: la conversacion adoptada y el cupon fijo.

    La reserva del legado, que el nativo reusa (P22-2), solo manda en una conversacion adoptada, de
    cualquier plantilla (``blocked_not_template_reply``): ``contesto_a`` tiene que ser
    ``cualquier_plantilla``. Una lista de flujos no la filtra, y vacio (cualquiera que nos escribio) no
    es lo que hace. Y el envio lleva el boton del checkout con el cupon: sin boton el barrido no manda
    (``followup_template_button_missing``), y el codigo personal es del carrito, no del seguimiento.
    """
    entry = definition.get("entra")
    if not isinstance(entry, Mapping) or entry.get("contesto_a") != ANY_TEMPLATE:
        add(f"{NOT_SUPPORTED}:contesto_a")
    # La ventana del silencio que ejecuta el barrido nativo (P22-3, E-269): la del legado, de 24 a 72 h
    # (followup_discount.py, DEFAULT_MIN/MAX_INBOUND_AGE_SECONDS), con desde antes que hasta, y las
    # conversaciones escritas. Menos de 24 h manda dentro de la ventana de servicio, contra la regla de 24 h
    # de silencio; mas de 72 h le escribe al historico el dia que se prende (decision de Dan, 2026-09-28).
    trigger = definition.get("dispara")
    silence = trigger.get("silencio") if isinstance(trigger, Mapping) else None
    since = parse_duration(silence.get("desde")) if isinstance(silence, Mapping) else None
    until = parse_duration(silence.get("hasta")) if isinstance(silence, Mapping) else None
    states = silence.get("conversaciones") if isinstance(silence, Mapping) else None
    if since is None or until is None \
            or not NATIVE_SILENCE_MIN_MINUTES <= since < until <= NATIVE_SILENCE_MAX_MINUTES \
            or not isinstance(states, list) or not states:
        add(f"{NOT_SUPPORTED}:silencio_ventana")
    # El barrido corta siempre con la compra (la reserva) y con la respuesta (la relectura, _still_waiting):
    # la definicion lo tiene que decir.
    ends = definition.get("termina")
    exits = ends.get("si") if isinstance(ends, Mapping) else None
    if not isinstance(exits, list) or not {"compra", "contesta"} <= set(exits):
        add(f"{NOT_SUPPORTED}:salida_compra_y_contesta")
    for step in _walk_steps(definition.get("pasos")):
        if step_type(step) != "plantilla" or not isinstance(step, Mapping):
            continue
        # FollowupTemplate.params manda siempre {{1}} nombre y {{2}} producto (followup_discount.py:129-153) y,
        # con ``literal`` (U4, FLOW_LITERAL_VARIABLES_ENABLED), un texto fijo en el {{3}}.
        variables = step.get("variables")
        if variables != list(FOLLOWUP_VARIABLES) and not (literal and is_followup_literal_variables(variables)):
            add(f"{NOT_SUPPORTED}:variables_seguimiento")
        button = step.get("boton")
        if not isinstance(button, Mapping) or button.get("link") != "checkout" or "cupon" not in button:
            add(f"{NOT_SUPPORTED}:boton_sin_cupon")
        elif button.get("cupon") == PERSONAL_COUPON:
            add(f"{NOT_SUPPORTED}:cupon_personal")


def _payment_failure_path_problem(steps: object) -> str | None:
    """Lo que la base no ejecuta de una rama de la cadena del pago rechazado; None si la ejecuta.

    El espejo de ``_flow_engine_native_payment_failure_path_shape`` (20261112210300, E-483, C3): la rama
    empieza con su plantilla y despues, hasta ``NATIVE_MAX_SENDS`` envios en total, una o mas esperas que
    suman al menos un minuto y una plantilla sin boton; termina en una plantilla. Una condicion adentro de
    una rama, despues de su primer envio, elegiria despues de mandar (``condicion_despues_de_un_envio``).
    """
    if not isinstance(steps, list) or not steps or step_type(steps[0]) != "plantilla":
        return "rama_de_un_envio"
    sends, waited, waiting = 1, 0, False
    for step in steps[1:]:
        kind = step_type(step)
        if kind == "esperar":
            minutes = parse_duration(step.get("esperar")) if isinstance(step, Mapping) else None
            if minutes is None:
                return "rama_de_un_envio"
            waited, waiting = waited + minutes, True
            continue
        if kind == "condicion":
            return "condicion_despues_de_un_envio"
        if kind != "plantilla":
            return "rama_de_un_envio"
        if not waiting or waited < 1:
            return "espera_entre_envios"
        if sends >= NATIVE_MAX_SENDS:
            return TOO_MANY_SENDS
        if isinstance(step, Mapping) and "boton" in step:
            return "boton_despues_del_primer_envio"
        sends, waited, waiting = sends + 1, 0, False
    return "espera_despues_del_envio" if waiting else None


def _payment_failure_path_waits(steps: list[Any]) -> tuple[int, ...]:
    """Las esperas entre los envios de una rama valida, en minutos (``()`` con un solo envio)."""
    waits: list[int] = []
    waited = 0
    for step in steps[1:]:
        if step_type(step) == "esperar":
            waited += parse_duration(step.get("esperar")) or 0
        else:
            waits.append(waited)
            waited = 0
    return tuple(waits)


def native_payment_failure_paths(definition: Mapping[str, Any]
                                 ) -> tuple[tuple[Mapping[str, Any] | None, tuple[Any, ...]], ...] | None:
    """Las ramas de un pago rechazado nativo con condicion: ``(condicion, camino)`` en orden; None sin condicion.

    La primera rama cuya condicion se cumple gana; la ultima (``None``) es el ``si_no`` final. Es la forma
    que ejecutan la base y el bridge (flow-engine-v2 §27 y, desde E-483 C3, 20261112210300): la cadena es el
    ultimo paso, y cada rama es su primer envio y, opcional, sus toques siguientes con espera (B1, esperar,
    B2 o Z), todas con las mismas esperas: la condicion se elige una sola vez, antes del primer envio, y el
    toque siguiente sale de la rama que se eligio. Con otra forma, ``None`` tambien: la mira
    ``native_not_supported``.
    """
    steps = definition.get("pasos")
    if not isinstance(steps, list) or not steps or step_type(steps[-1]) != "condicion":
        return None
    chain = condition_chain(steps[-1])
    if chain is None:
        return None
    paths: list[tuple[Mapping[str, Any] | None, tuple[Any, ...]]] = []
    for condition, branch in chain:
        if _payment_failure_path_problem(branch) is not None:
            return None
        assert isinstance(branch, list)
        paths.append((condition, tuple(branch)))
    if len({_payment_failure_path_waits(list(path)) for _, path in paths}) != 1:
        return None
    return tuple(paths)


def native_payment_failure_branches(definition: Mapping[str, Any]
                                    ) -> tuple[tuple[Mapping[str, Any] | None, Mapping[str, Any]], ...] | None:
    """Las ramas de un pago rechazado nativo con condicion: ``(condicion, plantilla)`` en orden; None sin condicion.

    ``plantilla`` es el primer envio de cada rama: el que elige el bridge y registra la base (lo que da
    ``template_branches``). El camino entero de cada una lo da ``native_payment_failure_paths``.
    """
    paths = native_payment_failure_paths(definition)
    if paths is None:
        return None
    return tuple((condition, path[0]) for condition, path in paths)


def _native_payment_failure_not_supported(definition: Mapping[str, Any], add: Callable[[str], None]) -> None:
    """Lo que el pago rechazado nativo exige ademas de sus capacidades (flow-engine-v2 §27).

    La condicion, solo con los datos del pago rechazado, en una cadena que es el ultimo paso, con una sola
    plantilla por rama (sin esperas adentro: la gracia es una sola, antes de elegir). El boton, sin cupon o
    con un codigo fijo: ``cupon: personal`` todavia no (la fase B). Desde E-483 (C3, 20261112210300) cada
    rama puede seguir con sus toques siguientes (B1, esperar, B2 o Z), con las mismas esperas en todas.
    """
    steps = definition.get("pasos")
    walked = _walk_steps(steps)
    for step in walked:
        kind = step_type(step)
        if kind == "condicion" and isinstance(step, Mapping):
            condition = step.get("condicion")
            datum = condition.get("dato") if isinstance(condition, Mapping) else None
            if datum not in PAYMENT_FAILURE_CONDITION_DATA:
                add(f"{NOT_SUPPORTED}:condicion_dato")
        elif kind == "plantilla" and isinstance(step, Mapping):
            button = step.get("boton")
            # E-483 (C2, 20261112210500): sin la cadena, el cupon propio va (lo mira
            # _native_personal_coupon_not_supported); en la cadena, todavia no.
            if isinstance(button, Mapping) and button.get("cupon") == PERSONAL_COUPON and any(
                    step_type(other) == "condicion" for other in walked):
                add(f"{NOT_SUPPORTED}:cupon_personal")
    if not isinstance(steps, list):
        return
    conditions = [index for index, step in enumerate(steps) if step_type(step) == "condicion"]
    if not conditions:
        return
    if conditions != [len(steps) - 1]:
        add(f"{NOT_SUPPORTED}:condicion_no_al_final")
        return
    chain = condition_chain(steps[-1]) or ()
    # E-483 (C3, 20261112210300): cada rama, un camino de hasta tres envios; lo que no, con su motivo.
    for _, branch in chain:
        problem = _payment_failure_path_problem(branch)
        if problem is not None:
            add(f"{NOT_SUPPORTED}:{problem}")
    if native_payment_failure_paths(definition) is None and not any(
            _payment_failure_path_problem(branch) for _, branch in chain):
        # Todas las ramas son caminos que la base ejecuta, pero con esperas distintas: la politica es una sola.
        add(f"{NOT_SUPPORTED}:ramas_con_otras_esperas")


def _native_multitouch_not_supported(definition: Mapping[str, Any], key: str | None,
                                     add: Callable[[str], None], *, purchase_reminder: bool = False) -> None:
    """Lo que un nativo de varios toques exige ademas de sus capacidades (E-483, 20261112210000).

    Lo mismo que mira la base: con mas de un envio, la salida contesta escrita, el boton solo en el primer
    envio y ninguna condicion despues de un envio. El pago rechazado con una plantilla antes de su cadena,
    tampoco: elegiria la rama despues de un envio. Sus ramas si pueden seguir con toques (C3,
    20261112210300): la condicion va antes del primer envio y cada rama lleva su seguimiento; con mas de un
    envio por rama, tambien la salida contesta.
    """
    steps = definition.get("pasos")
    if not isinstance(steps, list):
        return
    sends = [index for index, step in enumerate(steps) if step_type(step) in ("plantilla", "conversar")]
    has_condition = any(step_type(step) == "condicion" for step in steps)
    if key == NATIVE_PAYMENT_FAILURE_TRIGGER and sends and has_condition:
        add(f"{NOT_SUPPORTED}:condicion_despues_de_un_envio")
    # E-483 (C3, 20261112210300): las ramas de la cadena con mas de un envio cortan con la respuesta, como
    # cualquier nativo de varios toques: la salida contesta escrita.
    if key == NATIVE_PAYMENT_FAILURE_TRIGGER and not sends and has_condition:
        chain = condition_chain(steps[-1]) if step_type(steps[-1]) == "condicion" else None
        multi = any(isinstance(branch, list)
                    and sum(1 for step in branch if step_type(step) in ("plantilla", "conversar")) > 1
                    for _, branch in chain or ())
        ends = definition.get("termina")
        exits = ends.get("si") if isinstance(ends, Mapping) else None
        if multi and (not isinstance(exits, list) or "contesta" not in exits):
            add(f"{NOT_SUPPORTED}:varios_envios_sin_contesta")
    if len(sends) <= 1 or (key not in NATIVE_MULTITOUCH_TRIGGERS
                           and key not in (NATIVE_AUDIENCE_TRIGGER, NATIVE_KEYWORD_TRIGGER)
                           and not purchase_reminder):
        return
    ends = definition.get("termina")
    exits = ends.get("si") if isinstance(ends, Mapping) else None
    if not isinstance(exits, list) or "contesta" not in exits:
        add(f"{NOT_SUPPORTED}:varios_envios_sin_contesta")
    if has_condition:
        add(f"{NOT_SUPPORTED}:condicion_despues_de_un_envio")
    for index in sends[1:]:
        step = steps[index]
        if isinstance(step, Mapping) and "boton" in step and not (
                key in NATIVE_PERSONAL_COUPON_TRIGGERS and is_native_personal_coupon_button(step.get("boton"))):
            # E-483 (C2, 20261112210500): el del cupon propio si puede ir en un toque siguiente.
            add(f"{NOT_SUPPORTED}:boton_despues_del_primer_envio")


def _native_personal_coupon_not_supported(definition: Mapping[str, Any], key: str | None,
                                          add: Callable[[str], None]) -> None:
    """El cupon propio y las variables de cada paso nativo (E-483, C2, 20261112210500).

    Lo mismo que miran la base (``_flow_engine_native_unsupported``) y el compilador (``coupon_variables_de``):
    el cupon propio solo como ``{link: checkout, cupon: personal}``, solo en el carrito y en el pago rechazado
    (``NATIVE_PERSONAL_COUPON_TRIGGERS``) y a lo sumo dos por camino; en el carrito no hay otro boton. Las
    variables: nombre y producto; con el cupon, tambien precio y vence, y cuando solo en el primer envio.
    """
    steps = definition.get("pasos")
    top = steps if isinstance(steps, list) else []
    personal_sends = 0
    sends = 0
    for step in _walk_steps(steps):
        if step_type(step) != "plantilla" or not isinstance(step, Mapping):
            continue
        button = step.get("boton")
        personal = isinstance(button, Mapping) and button.get("cupon") == PERSONAL_COUPON
        in_path = any(step is item for item in top)
        if personal and (key not in NATIVE_PERSONAL_COUPON_TRIGGERS or not is_native_personal_coupon_button(button)):
            add(f"{NOT_SUPPORTED}:cupon_personal")
        elif key == "carrito" and button is not None and not personal:
            add(f"{NOT_SUPPORTED}:boton_sin_cupon_personal")
        allowed = NATIVE_AUDIENCE_VARIABLES if key == NATIVE_AUDIENCE_TRIGGER else NATIVE_PURCHASE_VARIABLES
        if personal and in_path and key in NATIVE_PERSONAL_COUPON_TRIGGERS:
            allowed = NATIVE_COUPON_FIRST_VARIABLES if sends == 0 else NATIVE_COUPON_NEXT_VARIABLES
        if not native_variables_fit(step.get("variables"), allowed, literal=True):
            add(f"{NOT_SUPPORTED}:variables_differ")
        if in_path:
            sends += 1
            personal_sends += 1 if personal else 0
    if personal_sends > NATIVE_MAX_PERSONAL_COUPONS:
        add(f"{NOT_SUPPORTED}:cupones_personales_de_mas")


def _native_payment_slip_not_supported(definition: Mapping[str, Any], add: Callable[[str], None]) -> None:
    """Lo que la ficha nativa exige ademas de sus capacidades (E-528, C4; la base, 20261113200000).

    La forma del legado de ATT1: C1 y, opcional, C3. Antes de C1, solo esperas de duracion (la gracia); entre
    C1 y C3, exactamente la espera anclada de C3 (``NATIVE_PAYMENT_SLIP_DUE_ANCHORS``); otra ancla, otra
    espera entre los dos o una espera despues del ultimo, no. El boton, si esta, es el link a la ficha sin
    cupon. Las variables de cada envio, de ``NATIVE_PAYMENT_SLIP_VARIABLES``, sin repetidas.
    """
    steps = definition.get("pasos")
    if not isinstance(steps, list):
        return
    sends = 0
    anchored = False
    durations_after_send = False
    for step in steps:
        kind = step_type(step)
        if kind == "esperar" and isinstance(step, Mapping):
            anchor = parse_due_anchor(step.get("esperar"))
            if anchor is not None:
                if sends != 1 or anchored or anchor not in NATIVE_PAYMENT_SLIP_DUE_ANCHORS:
                    add(f"{NOT_SUPPORTED}:espera_anclada")
                anchored = True
            elif sends:
                durations_after_send = True
        elif kind == "plantilla" and isinstance(step, Mapping):
            if sends == 1 and (not anchored or durations_after_send):
                add(f"{NOT_SUPPORTED}:espera_anclada")
            button = step.get("boton")
            if button is not None and (not isinstance(button, Mapping)
                                       or dict(button) != dict(NATIVE_PAYMENT_SLIP_BUTTON)):
                add(f"{NOT_SUPPORTED}:boton_ficha")
            if not native_variables_fit(step.get("variables"), NATIVE_PAYMENT_SLIP_VARIABLES):
                add(f"{NOT_SUPPORTED}:variables_differ")
            sends += 1


def native_not_supported(definition: Mapping[str, Any], *, audience: bool = False,
                         payment_slip: bool = False, keyword: bool = False, registration: bool = False,
                         literal: bool = False, registration_reminder: bool = False,
                         purchase_reminder: bool = False) -> tuple[str, ...]:
    """Lo que el motor nativo no ejecuta de una definicion, en orden; vacio si la ejecuta.

    Es la regla 14 de un flujo nativo (flow-engine-v2 §9): lo que la base mira al abrirlo y al admitirlo
    (``_flow_engine_native_unsupported``, 20261024000200 y 20261028000200: el disparador, el permiso que
    le corresponde, la repeticion, la prioridad y un solo envio), y lo que el compilador de la politica
    rechaza con las formas ``nativo:compra`` y ``nativo:carrito`` (un envio, variables de ``nombre`` y
    ``producto``, sin espera despues del envio).

    Las capacidades son por disparador (``NATIVE_CAPABILITIES_BY_TRIGGER``, P22-1 de M16): con el
    silencio en que lo ultimo lo dijo el agente, las de ``ENGINE_CAPABILITIES_NATIVE_SILENCE``, el
    permiso ``conversacion``, ``contesto_a: cualquier_plantilla``, una vez por conversacion y nunca otra,
    y el boton del checkout con un cupon fijo. Con un disparador que el motor nativo no ejecuta, las de
    los eventos, como antes.

    ``audience`` (E-483, para E-484, 20261112210600) es FLOW_ENGINE_NATIVE_MULTITOUCH_ENABLED: con el, un
    disparo por audiencia tiene las capacidades de ``ENGINE_CAPABILITIES_NATIVE_AUDIENCE`` y entra con
    permiso ``formulario`` o ``compra``; sin el, ``motor_nativo:disparador`` como cualquier disparador que el
    nativo no ejecuta.

    ``payment_slip`` (E-528, C4, 20261113200000) es FLOW_ENGINE_NATIVE_PAYMENT_SLIP_ENABLED: con el, la ficha
    impresa tiene las capacidades de ``ENGINE_CAPABILITIES_NATIVE_PAYMENT_SLIP`` y la forma de
    ``_native_payment_slip_not_supported``; sin el, ``motor_nativo:disparador`` como antes.

    ``keyword`` (Z2 3.9, 20261127400000) es ``NativeRuntime.native_keyword``: con el, la palabra clave tiene las
    capacidades de ``ENGINE_CAPABILITIES_NATIVE_KEYWORD``, entra con permiso ``conversacion`` y sin
    ``contesto_a``; sin el, ``motor_nativo:disparador`` como antes.

    ``registration`` (4.3 segunda parte, 20261127500000) son los cuatro flags del registro
    (``OWN_FORMS_REGISTRATION_FLOW_ENABLED``, ``OWN_FORMS_ENABLED``, ``FLOW_ENGINE_ENABLED`` y
    ``FLOW_ENGINE_NATIVE_INTENT_ENABLED``): con ellos, ``dispara: {evento: intencion, registro: <clave>}`` tiene
    las capacidades de ``ENGINE_CAPABILITIES_NATIVE_REGISTRATION`` (una sola confirmacion); sin ellos,
    ``motor_nativo:disparador`` como antes.

    ``literal`` (U4, §37, 20261128100000) es FLOW_LITERAL_VARIABLES_ENABLED: con el, el silencio del agente acepta
    un texto fijo como tercera variable (``ENGINE_CAPABILITIES_NATIVE_SILENCE_LITERAL`` e
    ``is_followup_literal_variables``); sin el, ``variable_texto`` y ``variables_seguimiento`` como antes. Los
    demas disparadores no cambian: sus capacidades ya traen el texto fijo (F4).

    ``purchase_reminder`` (DAN-272, 20261223100000) es FLOW_ENGINE_PURCHASE_REMINDER_ENABLED: con el, el flujo de
    la compra admite un segundo envio (``ENGINE_CAPABILITIES_NATIVE_PURCHASE_REMINDER``); sin el, uno solo.

    ``registration_reminder`` (T6, 20261128400000) es OWN_FORMS_REGISTRATION_REMINDER_ENABLED con los flags del
    registro: con el, un registro con ``evento`` o con la espera anclada al evento tiene las capacidades de
    ``ENGINE_CAPABILITIES_NATIVE_REGISTRATION_REMINDER`` y la forma de ``_native_registration_reminder_not_supported``;
    sin el, ``recordatorio_registro`` (y lo que ya decian las capacidades de una sola confirmacion).
    """
    found: list[str] = []

    def add(code: str) -> None:
        if code not in found:
            found.append(code)

    key = native_trigger_key(definition, audience=audience, payment_slip=payment_slip, keyword=keyword, registration=registration)
    if key is None:
        add(NATIVE_UNSUPPORTED_TRIGGER)
    capabilities = ENGINE_CAPABILITIES_NATIVE_AUDIENCE if key == NATIVE_AUDIENCE_TRIGGER \
        else ENGINE_CAPABILITIES_NATIVE_KEYWORD if key == NATIVE_KEYWORD_TRIGGER \
        else NATIVE_CAPABILITIES_BY_TRIGGER.get(key or "", ENGINE_CAPABILITIES_NATIVE)
    if key == NATIVE_SILENCE_TRIGGER and literal:
        # U4: el texto fijo como tercera variable del seguimiento (la forma la mira _native_silence_not_supported).
        capabilities = ENGINE_CAPABILITIES_NATIVE_SILENCE_LITERAL
    reminder = key == REGISTRATION_TRIGGER and is_registration_reminder(definition)
    if reminder and registration_reminder:
        # T6: la confirmacion y su recordatorio (la forma la mira _native_registration_reminder_not_supported).
        capabilities = ENGINE_CAPABILITIES_NATIVE_REGISTRATION_REMINDER
    elif reminder:
        # T6: sin el flag del recordatorio, «todavia no» (la base tampoco lo abre sin la forma exacta).
        add(f"{NOT_SUPPORTED}:recordatorio_registro")
    second_purchase_send = purchase_reminder and is_purchase_reminder(definition)
    if second_purchase_send:
        capabilities = ENGINE_CAPABILITIES_NATIVE_PURCHASE_REMINDER
    entry = definition.get("entra")
    permission = entry.get("permiso") if isinstance(entry, Mapping) else None
    if key == NATIVE_AUDIENCE_TRIGGER:
        if permission not in NATIVE_AUDIENCE_PERMISSIONS:
            add(NATIVE_UNSUPPORTED_PERMISSION)
    elif key == NATIVE_KEYWORD_TRIGGER:
        # La persona abrio la conversacion con el link: no es una respuesta a una plantilla (D-39.5).
        replied_to = entry.get("contesto_a") if isinstance(entry, Mapping) else None
        if permission != "conversacion" or replied_to not in (None, []):
            add(NATIVE_UNSUPPORTED_PERMISSION)
    elif permission != NATIVE_PERMISSION_BY_TRIGGER.get(key or "compra"):
        add(NATIVE_UNSUPPORTED_PERMISSION)
    caps = definition.get("topes")
    repeat = caps.get("repeticion") if isinstance(caps, Mapping) else None
    units = NATIVE_REPEAT_BY_TRIGGER.get(key or "", NATIVE_EVENT_REPEAT_UNITS)
    if not isinstance(repeat, Mapping) or repeat.get("una_por") not in units:
        add(NATIVE_UNSUPPORTED_REPEAT)
    elif key == NATIVE_SILENCE_TRIGGER and repeat.get("otra_despues_de") != NEVER:
        add(NATIVE_UNSUPPORTED_REPEAT)
    elif repeat.get("otra_despues_de") != NEVER and parse_duration(repeat.get("otra_despues_de")) is None:
        add(NATIVE_UNSUPPORTED_REPEAT)
    priority = definition.get("prioridad")
    if isinstance(priority, Mapping) and "no_arranca_mientras" in priority \
            and not isinstance(priority.get("no_arranca_mientras"), list):
        add(NATIVE_UNSUPPORTED_PRIORITY)
    # El disparo por audiencia ya lo miro native_trigger_key: not_supported lo lee sin dispara (trigger_of
    # lo da como Trigger("audiencia", "<forma>") y la forma no es un disparador de las capacidades).
    shape = {k: v for k, v in definition.items() if k != "dispara"} if key == NATIVE_AUDIENCE_TRIGGER \
        else definition
    for code in not_supported(shape, capabilities):
        add(code)
    _native_multitouch_not_supported(definition, key, add, purchase_reminder=second_purchase_send)
    if key == NATIVE_SILENCE_TRIGGER:
        _native_silence_not_supported(definition, add, literal=literal)
    if key == NATIVE_PAYMENT_FAILURE_TRIGGER:
        _native_payment_failure_not_supported(definition, add)
    if key == NATIVE_PAYMENT_SLIP_TRIGGER:
        _native_payment_slip_not_supported(definition, add)
    else:
        _native_personal_coupon_not_supported(definition, key, add)
    if reminder and registration_reminder:
        _native_registration_reminder_not_supported(definition, add)
    return tuple(found)


class PlanNotSupported(ValueError):
    """La definicion trae algo que las capacidades no ejecutan. ``codes`` son los de ``not_supported``."""

    def __init__(self, codes: tuple[str, ...]) -> None:
        super().__init__(codes[0] if codes else NOT_SUPPORTED)
        self.codes = codes


class PlanInvalid(ValueError):
    """La definicion no tiene la forma que el plan lee (un horario, una espera o un vence que no se leen).

    ``str(error)`` es el codigo: ``plan_horario_invalid``, ``plan_wait_invalid``,
    ``plan_without_send``, ``plan_vence_invalid`` o ``plan_topes_invalid``.
    """


# ---------------------------------------------------------------------------
# El flujo, el disparo y el plan.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class EngineFlow:
    """Una version de un flujo que ejecuta el motor."""

    flow_id: str
    product_ref: str
    flow_key: str
    version: int
    definition: Mapping[str, Any]     # publicada y normalizada (flow_definition.as_published, :982)
    legacy_kind: str | None
    fixed_zone: str | None            # WorldFlow.fixed_zone (flow_definition.py:764-772)
    pool: str
    exceptions: frozenset[str]

    @property
    def ref(self) -> FlowRef:
        return (self.product_ref, self.flow_key)


FlowRef = tuple[str, str]             # (product_ref, flow_key)


@dataclass(frozen=True)
class Firing:
    """Un disparo: el evento que puede arrancar un recorrido."""

    source_ref: str                   # el id interno del evento, el firing_ref de send_timings
    event: str                        # "carrito" | "pago_fallido" | "intencion"
    at: datetime                      # creation_date (resolution.py:283-286) o submitted_at
    received_at: datetime
    product_ref: str
    offer_ref: str | None
    contact_ref: str | None           # el contacto del caso (excepcion 6); None si no se sabe
    intent_refs: frozenset[str]       # las correlaciones resueltas: hasta dos
    permission: str | None            # el permiso que tiene la persona (entra.permiso), o None


@dataclass(frozen=True)
class PlannedStep:
    """Un envio del plan."""

    index: int                        # 0, 1, 2...
    after: timedelta                  # el paso 0, desde el disparo; los demas, desde el primer envio
                                      # aceptado (la regla del legado, 20260813000100:337-350). No es opcional.
    template: str
    language: str
    variables: tuple[str | TemplateLiteral, ...]   # F4: el texto fijo como TemplateLiteral (hashable)
    button: str | None
    step_key: str | None              # el del legado en ese indice (flow_policy.STEPS_BY_LEGACY_KIND), o None


@dataclass(frozen=True)
class Plan:
    """Lo que un recorrido va a hacer, segun la definicion de su version."""

    steps: tuple[PlannedStep, ...]    # hasta tres con ENGINE_CAPABILITIES_V1
    expires_after: timedelta          # desde el disparo, el mismo para todos los pasos (20260813000100:355, :380)
    franja: Franja
    pool: str
    per_day: int | None               # None con sin_tope (flow_definition.py:77)
    total: int | None
    exits: frozenset[str]


def _cap(caps: Mapping[str, Any], key: str) -> int | None:
    value = caps.get(key)
    if value == NO_CAP:
        return None
    if not _is_int(value) or value < 1:
        raise PlanInvalid("plan_topes_invalid")
    return value


def _legacy_step_key(legacy_kind: str | None, index: int) -> str | None:
    """El ``step_key`` del paso ``index`` de la forma del flujo del legado, o None si no tiene."""
    shape = STEPS_BY_LEGACY_KIND.get(legacy_kind or "", ())
    return shape[index].step_key if index < len(shape) else None


def plan_steps(flow: EngineFlow, firing: Firing, *,
               capabilities: EngineCapabilities = ENGINE_CAPABILITIES_V1) -> Plan:
    """El plan de la definicion de ``flow`` para ``firing``.

    No compila la politica: ``compile_policy`` rechaza los envios de mas sobre
    la forma de su flujo del legado, y la vista previa necesita N. Usa los mismos
    ayudantes (``franja_of``, ``parse_duration``), y los ata
    ``tests/test_flow_engine_shared_cases.py``. Mira, en este orden, el
    horario, lo que las capacidades no ejecutan (``PlanNotSupported``), las
    esperas y los envios, el vence y los topes; el primero que falla es el
    error. El flow_id, la version y el legacy_kind no los mira: los valida el
    almacen.

    Las esperas antes del primer envio se suman y se cuentan desde el disparo.
    Despues, cada envio se cuenta desde el primero: su ``after`` es la suma de
    las esperas entre el primero y el. Es la regla del legado (cada toque a
    ``min(accepted_at) + delay``), no la del esquema (cada espera desde la
    anterior): las dos dan lo mismo mientras ningun toque salga tarde.

    El plan de la v1 no depende del disparo: ``firing`` queda en la firma para
    la T4, que arma el plan desde la base.
    """
    definition = flow.definition
    try:
        franja = franja_of(definition.get("horario"), fixed_zone=flow.fixed_zone)
    except ValueError as error:
        raise PlanInvalid("plan_horario_invalid") from error
    codes = not_supported(definition, capabilities)
    if codes:
        raise PlanNotSupported(codes)
    steps = definition.get("pasos")
    if not isinstance(steps, list):
        raise PlanInvalid("plan_without_send")
    planned: list[PlannedStep] = []
    waited = 0
    for step in steps:
        kind = step_type(step)
        if kind == "esperar":
            minutes = parse_duration(step["esperar"])
            if minutes is None:
                raise PlanInvalid("plan_wait_invalid")
            waited += minutes
            continue
        assert kind == "plantilla"  # not_supported ya freno los demas tipos
        template = step["plantilla"]
        if isinstance(template, Mapping):
            template = template.get(TO_CREATE)
        button = step.get("boton")
        planned.append(PlannedStep(
            index=len(planned),
            after=timedelta(minutes=waited),
            template=template if isinstance(template, str) else "",
            language=step.get("idioma") if isinstance(step.get("idioma"), str) else "",
            variables=tuple(TemplateLiteral(item["texto"]) if is_literal_variable(item) else item
                            for item in (step.get("variables") or DEFAULT_VARIABLES)),
            button=button.get("link") if isinstance(button, Mapping) else None,
            step_key=_legacy_step_key(flow.legacy_kind, len(planned)),
        ))
        if len(planned) == 1:
            waited = 0
    if not planned:
        raise PlanInvalid("plan_without_send")
    ends = definition.get("termina")
    deadline = parse_duration(ends.get("vence")) if isinstance(ends, Mapping) else None
    if deadline is None or deadline < 1:
        raise PlanInvalid("plan_vence_invalid")
    caps = definition.get("topes")
    if not isinstance(caps, Mapping):
        raise PlanInvalid("plan_topes_invalid")
    pool = caps.get("bolsa", flow.pool)
    if not is_pool(pool):
        raise PlanInvalid("plan_topes_invalid")
    exits = ends.get("si") if isinstance(ends, Mapping) else None
    return Plan(
        steps=tuple(planned),
        expires_after=timedelta(minutes=deadline),
        franja=franja,
        pool=pool,
        per_day=_cap(caps, "por_dia"),
        total=_cap(caps, "total"),
        exits=frozenset(exits) if isinstance(exits, list) else frozenset(),
    )


# ---------------------------------------------------------------------------
# La persona y el arranque.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RunView:
    """Un recorrido, visto desde la persona y la puerta."""

    run_ref: str
    flow: FlowRef
    version: int
    firing: Firing
    started_at: datetime              # desde cuando el paso 0 mira la puerta: el disparo mas su espera;
                                      # lo adelanta F#11 (20260904000100:142-154)
    sends: tuple[datetime, ...]       # vacio antes del primer envio
    closed_at: datetime | None        # None: en curso (espera, pausado, abierto para siempre)

    def open_at(self, at: datetime) -> bool:
        """En curso en ``at``: ya llego su disparo y todavia no se cerro."""
        return self.firing.received_at <= at and (self.closed_at is None or self.closed_at > at)


@dataclass(frozen=True)
class PersonView:                     # por contacto y producto (principio 13)
    runs: tuple[RunView, ...]
    winners_fired: tuple[Firing, ...]


@dataclass(frozen=True)
class StartDecision:
    starts: bool
    reason: str | None                # §2.9: ya_en_curso, no_arranca_mientras:<flujo>, no_entra:permiso, le_gano:<flujo>
    joins_run: str | None             # la repeticion que se suma como evidencia (F#11)


def _same_key(unit: object, run: RunView, firing: Firing) -> bool:
    """Si el recorrido es de la misma clave de repeticion que el disparo.

    La persona ya es el contacto y el producto (``PersonView``). Con
    ``persona_y_oferta`` mira ademas la oferta; con ``persona`` y con
    ``conversacion`` (la de un silencio, que la v1 no simula) no.
    """
    return unit != "persona_y_oferta" or run.firing.offer_ref == firing.offer_ref


# El formulario en el motor nativo (20261101000100, bloque 5c; D2 del diseno de M16): la repeticion es la
# de D21 del legado y no la generica. La alinea la simulacion con la base (R5): solo para ``intencion``.
NATIVE_INTENT_EVENT = "intencion"


def _is_native_intent(flow: EngineFlow) -> bool:
    """Un flujo nativo (sin ``legacy_kind``) que dispara el formulario."""
    if flow.legacy_kind is not None or not isinstance(flow.definition.get("dispara"), Mapping):
        return False
    trigger = trigger_of(flow.definition)
    return trigger is not None and trigger.event == NATIVE_INTENT_EVENT


def _native_intent_repeat(flow: EngineFlow, firing: Firing, person: PersonView, *,
                          flows: Mapping[FlowRef, EngineFlow], unit: object,
                          again: object) -> StartDecision | None:
    """La repeticion de un flujo nativo del formulario, como ``_flow_engine_admit_native_flow`` (5c).

    Mira los recorridos nativos de ``intencion`` de la persona, de cualquier flujo (no solo el propio):
    uno en curso es ``ya_en_curso``; uno cerrado frena solo si tuvo un envio dentro de
    ``otra_despues_de``, contado desde el envio y no desde el arranque (con ``nunca``, cualquier envio),
    y entonces es ``ya_disparado``, el codigo de la base. Un recorrido que el carrito corto sin mandar
    nada no frena. No suma el disparo al recorrido: la base no lo hace.
    """
    arrived = firing.received_at

    def native_intent(run: RunView) -> bool:
        other = flows.get(run.flow)
        if run.flow == flow.ref:
            return True
        return other is not None and _is_native_intent(other)

    runs = [run for run in person.runs
            if native_intent(run) and run.firing.received_at <= arrived and _same_key(unit, run, firing)]
    if any(run.open_at(arrived) for run in runs):
        return StartDecision(False, "ya_en_curso", None)
    minutes = None if again == NEVER else parse_duration(again)
    for run in runs:
        for sent in run.sends:
            if sent <= arrived and (minutes is None or sent + timedelta(minutes=minutes) > arrived):
                return StartDecision(False, "ya_disparado", None)
    return None


def plan_start(flow: EngineFlow, firing: Firing, person: PersonView, *,
               flows: Mapping[FlowRef, EngineFlow]) -> StartDecision:
    """Si el disparo arranca un recorrido de ``flow``, con la persona hasta ese instante.

    Mira, en este orden (el contrato de lectura, «Los motivos»):

    1. el permiso que pide ``entra.permiso``: si la persona no lo tiene,
       ``no_entra:permiso``;
    2. la repeticion (``topes.repeticion``): un recorrido del mismo flujo, de la
       misma clave, en curso cuando llega el disparo, es ``ya_en_curso`` y el
       disparo se suma a el (``joins_run``, F#11); uno cerrado frena si no paso
       ``otra_despues_de`` desde su ultimo envio, o siempre con ``nunca``. Con un
       flujo nativo del formulario, la de D21 de la base (``_native_intent_repeat``:
       de cualquier flujo nativo de ``intencion``, y ``ya_disparado`` si ya mando);
    3. ``prioridad.no_arranca_mientras``: un recorrido en curso de ese flujo, de
       la misma clave, es ``no_arranca_mientras:<flujo>``;
    4. si un flujo que le gana (``prioridad.le_gana_a`` de otro) ya disparo para
       la persona: ``le_gano:<flujo>``.

    Sin contacto, la persona no se conoce: no mira la repeticion ni
    ``no_arranca_mientras``, y el replay lo anota como algo que no sabe. El
    estado del flujo no lo mira: un flujo apagado no tiene version (su
    disparo ni se registra) y el pausado lo ve la puerta por el control.
    """
    if firing.product_ref != flow.product_ref:
        raise ValueError("firing_product_differs_from_flow")
    definition = flow.definition
    entry = definition.get("entra")
    required = entry.get("permiso") if isinstance(entry, Mapping) else None
    if required is not None and firing.permission != required:
        return StartDecision(False, "no_entra:permiso", None)
    caps = definition.get("topes") if isinstance(definition.get("topes"), Mapping) else {}
    repeat = caps.get("repeticion") if isinstance(caps.get("repeticion"), Mapping) else {}
    unit = repeat.get("una_por")
    arrived = firing.received_at
    if firing.contact_ref is not None:
        if _is_native_intent(flow):
            repeated = _native_intent_repeat(flow, firing, person, flows=flows, unit=unit,
                                             again=repeat.get("otra_despues_de"))
            if repeated is not None:
                return repeated
        else:
            own = [run for run in person.runs
                   if run.flow == flow.ref and run.firing.received_at <= arrived and _same_key(unit, run, firing)]
            for run in own:
                if run.open_at(arrived):
                    return StartDecision(False, "ya_en_curso", run.run_ref)
            again = repeat.get("otra_despues_de")
            for run in own:
                if again == NEVER:
                    return StartDecision(False, "ya_en_curso", None)
                minutes = parse_duration(again)
                if minutes and run.sends and run.sends[-1] + timedelta(minutes=minutes) > arrived:
                    return StartDecision(False, "ya_en_curso", None)
        priority = definition.get("prioridad") if isinstance(definition.get("prioridad"), Mapping) else {}
        for value in priority.get("no_arranca_mientras") or ():
            other = parse_flow_ref(value, flow.product_ref)
            if other is None:
                continue
            if any(run.flow == other and run.open_at(arrived) and _same_key(unit, run, firing)
                   for run in person.runs):
                return StartDecision(False, f"no_arranca_mientras:{other[1]}", None)
    for winner_flow in flows.values():
        if winner_flow.ref == flow.ref:
            continue
        priority = winner_flow.definition.get("prioridad")
        beaten = priority.get("le_gana_a") if isinstance(priority, Mapping) else None
        if not any(parse_flow_ref(value, winner_flow.product_ref) == flow.ref for value in beaten or ()):
            continue
        trigger = trigger_of(winner_flow.definition)
        if trigger is None or trigger.event is None:
            continue
        if any(fired.event == trigger.event and fired.product_ref == winner_flow.product_ref
               and fired.received_at <= arrived for fired in person.winners_fired):
            return StartDecision(False, f"le_gano:{winner_flow.flow_key}", None)
    return StartDecision(True, None, None)


def wins(winner: Firing, loser_contact: str | None, loser_intent: str | None, *, route: str,
         product_ref: str, run_open_at: Callable[[str, datetime], bool], at: datetime | None) -> bool:
    """Por persona: el recorrido del disparo es del contacto y del producto, y esta en curso en at.
    Con at None alcanza con que el recorrido exista y run_open_at no se llama (flow_parity.py:798-799, :813):
    es como lo llama winners_without_cancel (:897), que despues vuelve a mirar con la hora (:904).
    Por intencion: loser_intent esta en winner.intent_refs.

    Es la regla de ``le_gana_a`` (``_portable_precheckout_stop_reason``,
    ``20261001000200:293-313``), copiada de ``flow_parity._wins``
    (``flow_parity.py:793-813``). ``run_open_at`` recibe el ``source_ref`` del
    disparo y la hora; el contacto del disparo es el de su caso
    (``winner.contact_ref``), y sin caso no gana por persona.
    """
    if winner.product_ref != product_ref:
        return False
    if route == "intencion":
        return loser_intent is not None and loser_intent in winner.intent_refs
    if route != "persona" or loser_contact is None:
        return False
    if winner.contact_ref is None or winner.contact_ref != loser_contact:
        return False
    return at is None or run_open_at(winner.source_ref, at)


# ---------------------------------------------------------------------------
# La puerta.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class GateFacts:                      # los hechos con hora que no decide la definicion (§2.10)
    blocked_at: datetime | None       # la baja
    purchase_at: datetime | None      # la compra, segun la salida compra y sus excepciones
    takeover_at: datetime | None
    replied_at: datetime | None       # solo despues de un envio
    purchase_conflict_open: bool      # 4c
    intent_alive_until: datetime | None   # 4: None si no se sabe
    unknown: frozenset[str]           # lo que la historia no trae (§4.3): "baja", "respuesta", "compra"...


NO_FACTS = GateFacts(None, None, None, None, False, None, frozenset())


class ControlLine(Protocol):
    def state_at(self, at: datetime) -> str: ...
    def next_armed(self, at: datetime) -> datetime | None: ...


class BolsaLedger(Protocol):
    def counts_before(self, at: datetime, zone: str) -> tuple[int, int]: ...
    # (total, del dia local). El libro observado cuenta < at; el predicho, <= at con lo ya concedido (§2.2).


@dataclass(frozen=True)
class Eligible:
    at: datetime | None               # E, o None si no llega antes de vencer
    moved_by: tuple[str, ...]         # "control", "franja", "bolsa_dia", en el orden en que la movieron
    stopped_by: str | None            # "bolsa_total", "control_sin_volver", "sin_apertura", "vencio"


def _midnight(zone: str) -> Franja:
    """La franja de 00:00: su proxima apertura es la proxima medianoche local."""
    return Franja(always=False, zone=zone, start_minute=0, end_minute=LAST_MINUTE)


def first_eligible(start: datetime, expires: datetime, *, franja: Franja, control: ControlLine,
                   bolsa: BolsaLedger, zone: str, per_day: int | None, total: int | None) -> Eligible:
    """E: el primer instante >= start con el control armado, la franja abierta y la bolsa con cupo, antes de vencer.

    Como ``flow_parity.eligible_at`` (``flow_parity.py:568-606``), sobre
    protocolos: cada condicion que falta da la primera hora en que puede
    cumplirse (el proximo ``armed``, la proxima apertura, la proxima medianoche
    local de ``zone``) y se vuelve a mirar todo desde la mayor. Con el tope
    total agotado no vuelve: las autorizaciones no bajan. ``moved_by`` dice que
    movio la hora, en orden; dos que la mueven a la misma hora van por nombre.
    """
    _require_aware(start)
    _require_aware(expires)
    at = start
    moved: list[str] = []
    for _ in range(_MAX_STEPS):
        if at >= expires:
            return Eligible(None, tuple(moved), "vencio")
        waits: list[tuple[datetime, str]] = []
        if control.state_at(at) != ARMED:
            armed = control.next_armed(at)
            if armed is None:
                return Eligible(None, tuple(moved), "control_sin_volver")
            waits.append((armed, "control"))
        if not is_open(franja, at):
            opens = next_open(franja, at)
            if opens is None:
                return Eligible(None, tuple(moved), "sin_apertura")
            waits.append((opens, "franja"))
        total_count, daily_count = bolsa.counts_before(at, zone)
        if total is not None and total_count >= total:
            return Eligible(None, tuple(moved), "bolsa_total")
        if per_day is not None and daily_count >= per_day:
            midnight = next_open(_midnight(zone), at)
            assert midnight is not None
            waits.append((midnight, "bolsa_dia"))
        if not waits:
            return Eligible(at, tuple(moved), None)
        at = max(when for when, _ in waits)
        moved.extend(why for when, why in sorted(waits, key=lambda item: item[1]) if when == at)
    raise ValueError("first_eligible_does_not_converge")  # pragma: no cover


@dataclass(frozen=True)
class GateDecision:
    decision: str                     # "mandar" | "esperar" | "cancelar" | "pausar" | "escalar" | "vencer"
    reason: str | None                # la lista cerrada de §2.9
    next_at: datetime | None          # con "esperar": la hora en que vuelve a mirar
    eligible: Eligible | None


def _happened(at: datetime | None, now: datetime) -> bool:
    return at is not None and at <= now


def _allowed_sends(plan: Plan, capabilities: EngineCapabilities) -> int:
    if capabilities.max_sends_per_path is None:
        return len(plan.steps)
    return min(len(plan.steps), capabilities.max_sends_per_path)


def pool_zone(flow: EngineFlow, plan: Plan) -> str:
    """La zona del dia local de la bolsa: la del horario, o la zona fija del flujo, o UTC (§2.6 del diseno)."""
    return plan.franja.zone or flow.fixed_zone or DEFAULT_ZONE


def step_start(run: RunView, plan: Plan) -> datetime:
    """Desde cuando mira la puerta el paso que le toca al recorrido.

    El paso 0, desde ``started_at``. Cada paso siguiente, desde el primer envio
    mas su ``after`` (``20260813000100:337-350``), y nunca antes que el envio
    anterior: un ``due_at`` que ya paso sale al tomarlo.
    """
    if not run.sends:
        return run.started_at
    step = plan.steps[len(run.sends)]
    return max(run.sends[0] + step.after, run.sends[-1])


def evaluate_gate(flow: EngineFlow, run: RunView, plan: Plan, facts: GateFacts, now: datetime, *,
                  control: ControlLine, bolsa: BolsaLedger,
                  capabilities: EngineCapabilities = ENGINE_CAPABILITIES_V1) -> GateDecision:
    """Lo que decide la puerta para el paso que le toca a ``run`` en ``now``.

    El orden, de la reevaluacion compartida (§1.0 del diseno, del 1 al 12) y
    despues de la autorizacion (del 1 al 11):

    1. vencido (``expires_at <= now``): ``vencer``, ``vencio``;
    2. la baja: ``cancelar``, ``baja``;
    3. la compra, si la definicion tiene la salida ``compra``: ``cancelar``, ``compro``;
    5. la toma humana: ``pausar``, ``tomada_por_el_equipo``. Con la excepcion 1
       mira solo la conversacion del caso, que nace con el primer envio;
    9. el limite de envios (el plan, o las capacidades): ``cancelar``,
       ``completo``. Con la v1 y un envio hecho, nunca ``mandar``;
    -  un paso cuya hora no llego: ``esperar`` hasta esa hora, sin motivo;
    10. la franja cerrada: sin apertura antes de vencer, ``escalar`` con la
        excepcion 3 (``vencer`` sin ella), ``sin_horario``; si no, ``esperar``,
        ``fuera_de_horario``;
    12. la respuesta despues de un envio: ``cancelar``, ``contesto``;
    y de la autorizacion: el control sin armar (6, ``flujo_pausado``,
    ``flujo_apagado`` o sin motivo), la intencion que dejo de estar viva (9,
    excepcion 4, ``ya_no_entra``), el tope total y el del dia (11,
    ``tope_del_flujo``) y el conflicto de compra sin resolver (4c, sin motivo).

    Con ``esperar``, ``next_at`` es la primera hora elegible (``first_eligible``)
    si la hay, o el vencimiento: lo que no vuelve (el tope total, la intencion,
    el conflicto, el control que no se rearma) espera hasta vencer, como el
    arranque que el legado rechaza y reintenta. ``GateFacts.unknown`` no lo mira:
    lo que no se sabe lo cuenta el replay.
    """
    _require_aware(now)
    expires = run.firing.at + plan.expires_after
    sent = len(run.sends)
    exceptions = flow.exceptions
    if now >= expires:
        return GateDecision("vencer", "vencio", None, None)
    if _happened(facts.blocked_at, now):
        return GateDecision("cancelar", "baja", None, None)
    if "compra" in plan.exits and _happened(facts.purchase_at, now):
        return GateDecision("cancelar", "compro", None, None)
    if _happened(facts.takeover_at, now) and (sent or TAKEOVER_ONLY_IN_ITS_CONVERSATION not in exceptions):
        return GateDecision("pausar", "tomada_por_el_equipo", None, None)
    if sent >= _allowed_sends(plan, capabilities):
        return GateDecision("cancelar", "completo", None, None)
    start = step_start(run, plan)
    if now < start:
        return GateDecision("esperar", None, start, None)
    zone = pool_zone(flow, plan)

    def eligible_from(origin: datetime) -> Eligible:
        return first_eligible(origin, expires, franja=plan.franja, control=control, bolsa=bolsa, zone=zone,
                              per_day=plan.per_day, total=plan.total)

    eligible = eligible_from(start)
    if eligible.at is not None and eligible.at < now:
        # Se mira tarde: la hora que explica el envio es la de ahora.
        eligible = eligible_from(now)
    wait_until = eligible.at if eligible.at is not None else expires

    def wait(reason: str | None, until: datetime | None = None) -> GateDecision:
        return GateDecision("esperar", reason, until or wait_until, eligible)

    if not is_open(plan.franja, now):
        opens = next_open(plan.franja, now)
        if opens is None or opens >= expires:
            decision = "escalar" if NO_WINDOW_ESCALATES in exceptions else "vencer"
            return GateDecision(decision, "sin_horario", None, eligible)
        return wait("fuera_de_horario")
    if sent and _happened(facts.replied_at, now):
        return GateDecision("cancelar", "contesto", None, eligible)
    state = control.state_at(now)
    if state != ARMED:
        return wait(CONTROL_REASON.get(state))
    if LIVE_INTENT in exceptions and facts.intent_alive_until is not None and now >= facts.intent_alive_until:
        return wait("ya_no_entra", expires)
    total_count, daily_count = bolsa.counts_before(now, zone)
    if plan.total is not None and total_count >= plan.total:
        return wait("tope_del_flujo", expires)
    if plan.per_day is not None and daily_count >= plan.per_day:
        return wait("tope_del_flujo")
    if PURCHASE_CONFLICT_STOPS_ALL in exceptions and facts.purchase_conflict_open:
        return wait(None, expires)
    return GateDecision("mandar", None, None, eligible)


# ---------------------------------------------------------------------------
# Los motivos (§2.9 del diseno).
# ---------------------------------------------------------------------------

# La tabla de §2.9 del diseno del motor, codigo por codigo: el codigo de hoy
# (sin el prefijo pilot_scope_rejected:) y el motivo del contrato de lectura
# (automation-expert-read-v1.md:170-219). None es «sin motivo»: el contrato no
# le da uno. Los parametros van como en el contrato (<flujo>, <motivo>,
# <regla>): los completa quien conoce el flujo o la regla.
# pilot_case_binding_conflict es ya_en_curso con la repeticion y
# no_arranca_mientras:<flujo> con un caso de otro flujo: el codigo no lo dice,
# lo dice plan_start.
LEGACY_REASON_TO_MOTIVO: Mapping[str, str | None] = MappingProxyType({
    "expired": "vencio",
    "reevaluation_expired": "vencio",
    "expired_after_worker_crash": "vencio",
    "contact_blocked": "baja",
    "contact_authorization_denied": "baja",
    "contact_opted_out": "baja",
    "precheckout_prior_opt_out": "baja",
    "pilot_audience_consented_intent_prior_opt_out": "baja",
    "pilot_chatwoot_opt_out_stop": "baja",
    "pending_chatwoot_opt_out_stop": "baja",
    "purchase_detected": "compro",
    "intent_purchased": "compro",
    "purchase_by_identity": "compro",
    "intent_purchase_ambiguous": "compro",
    "known_purchase_before_recovery_plan": "compro",
    "superseded_by_provider_event": "le_gano:<flujo>",
    "human_takeover_active": "tomada_por_el_equipo",
    "human_handoff_requested": "tomada_por_el_equipo",
    "chatwoot_conversation_blocked": "tomada_por_el_equipo",
    "precheckout_conversation_handoff": "tomada_por_el_equipo",
    "prospect_replied": "contesto",
    "purchase_reversed": "ya_no_entra",
    "lead_wrote_meanwhile": "contesto",
    "no_business_window_before_expiry": "sin_horario",
    "business_window_closed": "fuera_de_horario",
    "pilot_runtime_not_armed": "flujo_pausado",
    "flujo_pausado": "flujo_pausado",
    "flujo_apagado": "flujo_apagado",
    "pilot_case_binding_conflict": "ya_en_curso",
    "precheckout_contact_already_planned": "ya_en_curso",
    "pilot_audience_intent_unresolved": "no_entra:permiso",
    "pilot_audience_intent_scope_mismatch": "no_entra:permiso",
    "pilot_audience_consented_intent_not_authorized": "no_entra:permiso",
    "pilot_audience_consented_intent_phone_mismatch": "no_entra:permiso",
    "pilot_audience_consented_intent_contact_phone_mismatch": "no_entra:permiso",
    "pilot_audience_consented_intent_binding_unavailable": "no_entra:permiso",
    "pilot_audience_consented_intent_submission_missing": "no_entra:permiso",
    "precheckout_intent_not_live": "ya_no_entra",
    "precheckout_authorization_lost": "ya_no_entra",
    "pilot_audience_consented_intent_not_live": "ya_no_entra",
    "pilot_daily_budget_exhausted": "tope_del_flujo",
    "pilot_total_budget_exhausted": "tope_del_flujo",
    "pilot_contact_proactive_cap_reached": "tope_por_persona",
    "identity_not_authorized": "identidad:<motivo>",
    # La reevaluacion escala porque el bridge no pudo verificar la conversacion en Chatwoot
    # (chatwoot_checked = false, 20260805000300_per_case_conversation_anchor.sql:377-379): no se sabe
    # si la conversacion es del inbox de la instancia (automation-expert-read-v1.md:190). En ATT1 la
    # causo, en 16 A2 del 20/10, el bug que arreglo la v1.15.5 (#286). T2.2.
    "chatwoot_authority_unavailable": "identidad:<motivo>",
    "contact_authorization_unknown": "identidad:<motivo>",
    "approved_template_mismatch": "meta:<regla>",
    "approved_template_header_media_not_declared": "meta:<regla>",
    "template_parameters_missing": "meta:nombre",
    "greeting_name_refused": "meta:<regla>",
    "delivery_uncertain_or_failed": "envio_incierto",
    "request_start_response_invalid": "envio_incierto",
    "accepted_by_chatwoot": "completo",
    "policy_exhausted": "completo",
    "automatic_message_limit_reached": "completo",
    "pilot_scope_version_mismatch": None,
    "pilot_contact_not_in_cohort": None,
    "payment_failure_correlation_unresolved": None,
    "precheckout_contact_ambiguous": None,
    "create_recovery_case_failed": None,
})
# Las asignaciones que no estan en el contrato y van como propuesta a su dueno
# (§2.9 del diseno, «Tres de esas asignaciones»), no como un hecho: el codigo y
# el motivo propuesto. La tercera propone un motivo para un codigo que la tabla
# deja sin motivo.
PROPOSED_TO_CONTRACT_OWNER: Mapping[str, str] = MappingProxyType({
    "known_purchase_before_recovery_plan": "compro",
    "flujo_pausado": "flujo_pausado",
    "flujo_apagado": "flujo_apagado",
    "payment_failure_correlation_unresolved": "no_entra:permiso",
})
# El parametro de un motivo de la tabla, cuando el codigo del legado ya lo dice
# (identidad:<motivo> con chatwoot_authority_unavailable es identidad:conversacion).
# Lo completa legacy_motivo; la tabla queda con los parametros del contrato.
LEGACY_REASON_PARAMETERS: Mapping[str, str] = MappingProxyType({
    "chatwoot_authority_unavailable": "conversacion",
})


def legacy_motivo(code: str | None) -> str | None:
    """El motivo del contrato de un codigo del legado, con su parametro si el codigo lo dice."""
    motivo = LEGACY_REASON_TO_MOTIVO.get(code or "")
    parameter = LEGACY_REASON_PARAMETERS.get(code or "")
    if motivo is not None and parameter is not None and motivo.endswith(":<motivo>"):
        return motivo[: -len("<motivo>")] + parameter
    return motivo
