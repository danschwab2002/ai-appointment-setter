"""La simulacion de una propuesta, para la vista previa (flow-engine-v1, «La simulacion de una propuesta»).

La T4c. Toma lo que leyo quien valida (el bridge con la clave del rol, o el
comando del operador con ``psql``) y no lee nada por su cuenta:

* ``engine``: la respuesta de ``read_flow_engine_v1`` (seccion 1), que se
  traduce a ``Versions`` con ``engine_flows_from_read``;
* ``history``: la de ``read_flow_engine_history_v1`` (seccion 2), la captura
  v3 de la paridad, que se valida entera antes de usarla (``CaptureV3.from_json``
  rechaza todo lo que no sea su forma cerrada, y la forma es la prueba de
  privacidad);
* los ``ProposalItem`` de la propuesta.

La vigente de cada flujo es la ``active_version`` que dio la lectura del motor
(un flujo apagado no arranca nada), y la propuesta sale de ``proposed_versions``.
Las dos corren sobre la misma historia con las capacidades del motor de la
instancia (``ENGINE_CAPABILITIES_V1``), nunca con las del lienzo.

**El resultado** es lo que queda congelado en ``validation.preview.simulacion``
y lee ``_flow_change_approve`` (migracion 20261021000100):

* ``{"status": "built", "summary": {...}, "summary_sha256": "<64 hex>", "cambios": [...]}``;
* ``{"status": "failed", "reason_code": "..."}`` si la simulacion no se pudo
  armar: la historia vino cortada o con otra forma, la lectura del motor no se
  entiende, o la propuesta trae algo que el motor no ejecuta.

El ``summary_sha256`` es el sha256 del resumen en JSON canonico (claves
ordenadas, sin espacios, UTF-8): lo que se aprobo se puede volver a calcular.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any

from .flow_audience import AudienceSpecInvalid, audience_form, audience_spec
from .flow_definition import FlowWorld, ProposalItem, is_keyword_rule_key, parse_due_anchor, parse_event_anchor
from .flow_engine import (
    ENGINE_CAPABILITIES_V1,
    EngineFlow,
    PlanNotSupported,
    is_registration_trigger,
    native_payment_failure_paths,
    not_supported,
)
from .flow_validator import structural_changes
from .flow_parity import CaptureV3
from .flow_replay import (
    Versions,
    exceptions_for,
    fixed,
    history_from_capture,
    plan_step_keys,
    proposed_versions,
    simulate,
)

__all__ = [
    "CAMBIOS_MAX",
    "NEW_FLOW_COUNTS_CONTRACT",
    "build_native_audience_reach_simulation",
    "build_native_flow_simulation",
    "build_native_uncounted_simulation",
    "build_new_audience_flow_simulation",
    "build_new_flow_simulation",
    "build_new_flows_simulation",
    "build_new_uncounted_flow_simulation",
    "build_simulation",
    "engine_flows_from_read",
    "native_flow_counts_request",
    "native_touches",
    "new_audience_flow_form",
    "new_uncounted_flow",
    "uncounted_trigger",
    "same_audience",
    "summary_sha256",
]

ENGINE_CONTRACT = "flow-engine-v1"
ENGINE_CAPABILITIES = "v1"
# La vista previa muestra los primeros cambios; el resumen los cuenta todos.
CAMBIOS_MAX = 20
_REASON = re.compile(r"[a-z][a-z0-9_:]{0,79}")

READ_INVALID = "flow_engine_read_invalid"
CAPABILITIES_UNKNOWN = "flow_engine_capabilities_unknown"
HISTORY_INVALID = "flow_engine_history_invalid"
MULTI_PRODUCT = "simulation_multi_product"
SIMULATION_ERROR = "simulation_error"


class _Failed(Exception):
    def __init__(self, reason_code: str) -> None:
        super().__init__(reason_code)
        self.reason_code = reason_code if _REASON.fullmatch(reason_code) else SIMULATION_ERROR


def engine_flows_from_read(document: Mapping[str, Any], *, time_zone: str | None = None) -> Versions:
    """Las versiones de cada flujo de una respuesta de ``read_flow_engine_v1``.

    Lo mismo que ``flow_replay.engine_flows_from_definitions`` con el documento
    de la paridad: una ``EngineFlow`` por version, con el ``legacy_kind`` de su
    ruta, la zona fija (la de la version mas vieja con un horario objeto, o la
    de la instancia), la bolsa que trae la version y las excepciones de su
    ``legacy_kind``. Levanta ``ValueError`` si la forma no es la del contrato.
    """
    if not isinstance(document, Mapping) or document.get("contract") != ENGINE_CONTRACT:
        raise ValueError(READ_INVALID)
    flows = document.get("flows")
    if not isinstance(flows, list):
        raise ValueError(READ_INVALID)
    out: dict[tuple[str, str], dict[int, EngineFlow]] = {}
    for flow in flows:
        if not isinstance(flow, Mapping) or not isinstance(flow.get("versions"), list):
            raise ValueError(READ_INVALID)
        route = flow.get("route")
        legacy_kind = route.get("legacy_kind") if isinstance(route, Mapping) else None
        rows = sorted(flow["versions"], key=lambda row: row.get("version") if isinstance(row, Mapping) else 0)
        fixed_zone = time_zone
        for row in rows:
            horario = row.get("definition", {}).get("horario") if isinstance(row, Mapping) else None
            if isinstance(horario, Mapping) and isinstance(horario.get("zona"), str):
                fixed_zone = horario["zona"]
                break
        for row in rows:
            if not isinstance(row, Mapping) or type(row.get("version")) is not int \
                    or not isinstance(row.get("definition"), Mapping) or not isinstance(row.get("pool"), str):
                raise ValueError(READ_INVALID)
            definition = row["definition"]
            engine_flow = EngineFlow(
                flow_id=flow["flow_id"], product_ref=flow["product_ref"], flow_key=flow["flow_key"],
                version=row["version"], definition=MappingProxyType(dict(definition)), legacy_kind=legacy_kind,
                fixed_zone=fixed_zone, pool=row["pool"],
                exceptions=exceptions_for(legacy_kind, plan_step_keys(definition, legacy_kind)),
            )
            out.setdefault(engine_flow.ref, {})[engine_flow.version] = engine_flow
    return MappingProxyType({ref: MappingProxyType(by_version) for ref, by_version in out.items()})


def _with_return_targets(engine: Mapping[str, Any], store: Any, items: Sequence[ProposalItem]) -> Mapping[str, Any]:
    """La lectura del motor con el destino de cada ``volver`` que no trae, sacado del almacen.

    ``read_flow_engine_v1`` devuelve de cada flujo la activa y las versiones con
    recorridos del motor abiertos (20261021000200, seccion 7): un ``volver`` a
    una version publicada que ya no corre no esta ahi, y la simulacion daba
    ``proposal_version_unknown`` (ATT1, 22/10, ``volver att1/carrito 1`` con la
    v2 activa). El almacen (``read_flow_store_v1``) trae todas las versiones
    publicadas: la que falta entra con su definicion y la bolsa como la arma la
    lectura del motor (``topes.bolsa`` o el ``legacy_scope_key`` de la ruta).
    Sin ``volver``, sin almacen o sin esa version en el almacen, la lectura
    queda tal cual.
    """
    wanted = {(item.flow_id, item.version) for item in items if item.tipo == "volver"}
    flows = engine.get("flows")
    if not wanted or not isinstance(store, Mapping) or not isinstance(store.get("flows"), list) \
            or not isinstance(flows, list):
        return engine
    published = {flow.get("flow_id"): flow.get("versions") for flow in store["flows"]
                 if isinstance(flow, Mapping) and isinstance(flow.get("versions"), Mapping)}
    out = []
    for flow in flows:
        if not isinstance(flow, Mapping) or not isinstance(flow.get("versions"), list):
            out.append(flow)
            continue
        present = {row.get("version") for row in flow["versions"] if isinstance(row, Mapping)}
        route = flow.get("route")
        scope = route.get("legacy_scope_key") if isinstance(route, Mapping) else None
        added = []
        for flow_id, number in sorted(wanted, key=lambda pair: (str(pair[0]), pair[1] or 0)):
            definition = (published.get(flow_id) or {}).get(str(number))
            if flow_id != flow.get("flow_id") or number in present or not isinstance(definition, Mapping):
                continue
            topes = definition.get("topes")
            pool = topes.get("bolsa") if isinstance(topes, Mapping) else None
            pool = pool if isinstance(pool, str) else scope
            if isinstance(pool, str):
                added.append({"version": number, "definition": definition, "pool": pool, "in_flight": 0})
        out.append({**flow, "versions": [*flow["versions"], *added]} if added else flow)
    return {**engine, "flows": out}


def _current(document: Mapping[str, Any], versions: Versions) -> dict[tuple[str, str], int | None]:
    """La vigente de cada flujo: la activa de la lectura, si el flujo esta prendido."""
    out: dict[tuple[str, str], int | None] = {}
    for flow in document["flows"]:
        ref = (flow["product_ref"], flow["flow_key"])
        active = flow.get("active_version")
        out[ref] = active if flow.get("state") == "prendido" and active in versions.get(ref, {}) else None
    return out


def summary_sha256(summary: Mapping[str, Any]) -> str:
    canonical = json.dumps(summary, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _simulate(engine: Mapping[str, Any], history_in: Any, items: Sequence[ProposalItem],
              time_zone: str | None, store: Any) -> dict[str, Any]:
    try:
        versions = engine_flows_from_read(_with_return_targets(engine, store, items), time_zone=time_zone)
    except (ValueError, KeyError, TypeError) as error:
        raise _Failed(READ_INVALID) from error
    if (engine.get("engine") or {}).get("capabilities") != ENGINE_CAPABILITIES:
        raise _Failed(CAPABILITIES_UNKNOWN)
    if len({item.producto for item in items}) != 1:
        raise _Failed(MULTI_PRODUCT)
    if isinstance(history_in, Mapping) and history_in.get("ok") is False:
        raise _Failed(str(history_in.get("reason_code") or HISTORY_INVALID))
    try:
        history = history_from_capture(CaptureV3.from_json(history_in))
    except (ValueError, KeyError, TypeError) as error:
        raise _Failed(HISTORY_INVALID) from error
    for item in items:
        if item.tipo == "version":
            codes = not_supported(item.definicion or {}, ENGINE_CAPABILITIES_V1)
            if codes:
                raise _Failed(codes[0])
    current = _current(engine, versions)
    try:
        proposed, chosen = proposed_versions(versions, current, items)
    except ValueError as error:
        raise _Failed(str(error).split(" ", 1)[0].rstrip(":") or SIMULATION_ERROR) from error
    try:
        result = simulate(history, proposed, fixed(current), fixed(chosen), capabilities=ENGINE_CAPABILITIES_V1)
    except PlanNotSupported as error:
        raise _Failed(error.codes[0] if error.codes else SIMULATION_ERROR) from error
    summary = json.loads(json.dumps(dict(result.summary), ensure_ascii=False, default=str))
    return {
        "status": "built",
        "summary": summary,
        "summary_sha256": summary_sha256(summary),
        "cambios": [{"disparo": change.firing_ref, "flujo": change.after.flow[1],
                     "antes": change.before.end, "despues": change.after.end}
                    for change in result.changes[:CAMBIOS_MAX]],
    }


# La simulacion de un flujo nuevo (flow-engine-v2 §14, la 2.2.0): la lectura
# read_flow_engine_native_trigger_counts_v1 cuenta los disparos de su disparador.
NEW_FLOW_COUNTS_CONTRACT = "flow-engine-v2"
NEW_FLOW_NOT_BUILT = "simulation_new_flow_not_built"
NEW_FLOW_MIXED = "simulation_new_flow_mixed"
NEW_FLOW_COUNTS_INVALID = "simulation_new_flow_counts_invalid"
_COUNT_KEYS = frozenset({"contract", "trigger", "product_ref", "since", "until", "events", "people"})


def _count(value: object) -> int:
    if type(value) is not int or value < 0:
        raise _Failed(NEW_FLOW_COUNTS_INVALID)
    return value


def _sharing_the_event(world: FlowWorld | None, product: str, trigger: object) -> list[dict[str, str]]:
    """Los flujos nativos del producto, abiertos al evento, que arrancan con el mismo (E-139).

    El motor abre un solo caso por evento: con uno de estos al lado, «si fuera
    para todos» no le llega a todas esas personas. Pausado no abre caso y
    apagado no se admite, asi que no cuentan.
    """
    if world is None or not isinstance(trigger, str):
        return []
    found = []
    for flow in world.flows:
        definition = flow.active_definition
        if uncounted_trigger(definition) is not None:
            # Z2 3.9 y 4.3 (D-43.8): un flujo de palabra clave o de registro no comparte el evento con nadie.
            continue
        event = simulation_trigger(definition)
        if flow.native and flow.product_ref == product and flow.state in ("prendido", "cohorte") \
                and event == trigger:
            found.append({"flujo": f"{flow.product_ref}/{flow.flow_key}", "estado": flow.state})
    return sorted(found, key=lambda entry: entry["flujo"])


def build_new_flow_simulation(counts: Any, items: Sequence[ProposalItem], *,
                              world: FlowWorld | None = None) -> dict[str, Any]:
    """La simulacion de un item ``nuevo``: cuantos disparos de su disparador hubo y a cuantas personas
    les habria llegado si estuviera para todos.

    ``counts`` es la respuesta de ``read_flow_engine_native_trigger_counts_v1`` para el producto y el
    disparador del flujo nuevo, con la ventana de la vista previa. Es una estimacion con los eventos
    reales: con ``repeticion.otra_despues_de: nunca`` le llega una sola vez a cada persona, y mientras
    este en cohorte solo a los contactos de la cohorte. Nunca levanta.

    Con ``world`` (la foto del almacen que ya leyo quien valida), si otro flujo nativo del producto
    arranca con el mismo evento, el resumen lo nombra en ``comparte_el_evento_con`` (E-139): el motor
    abre un solo caso por evento y uno de los dos no arranca. Sin ninguno, el resumen es el de antes.
    """
    try:
        if len(items) != 1 or not items[0].is_new_flow:
            raise _Failed(NEW_FLOW_MIXED)
        if not isinstance(counts, Mapping) or set(counts) != _COUNT_KEYS \
                or counts.get("contract") != NEW_FLOW_COUNTS_CONTRACT:
            raise _Failed(NEW_FLOW_COUNTS_INVALID)
        item = items[0]
        trigger = simulation_trigger(item.definicion)
        if counts.get("product_ref") != item.producto or counts.get("trigger") != trigger:
            raise _Failed(NEW_FLOW_COUNTS_INVALID)
        events, people = _count(counts.get("events")), _count(counts.get("people"))
        if people > events:
            raise _Failed(NEW_FLOW_COUNTS_INVALID)
        summary = {
            "flujo_nuevo": f"{item.producto}/{item.flujo}", "disparador": trigger,
            "desde": counts.get("since"), "hasta": counts.get("until"),
            "disparos": events, "personas": people, "mensajes_si_fuera_para_todos": people,
            "nace_en": "cohorte",
        }
        touches = native_touches(item.definicion, people)
        if touches is not None:
            summary["toques"] = touches
            _messages_at_most(summary, touches, people)
        sharing = _sharing_the_event(world, item.producto, trigger)
        if sharing:
            summary["comparte_el_evento_con"] = sharing
        return {"status": "built", "summary": summary, "summary_sha256": summary_sha256(summary), "cambios": []}
    except _Failed as failed:
        return {"status": "failed", "reason_code": failed.reason_code}
    except Exception:  # noqa: BLE001 - la vista previa no se cae por la simulacion
        return {"status": "failed", "reason_code": SIMULATION_ERROR}


# La simulacion de un flujo nuevo con disparo por audiencia (E-621): ``dispara`` es ``manual``, ``fecha`` o
# ``cada`` (E-484). No tiene evento, asi que no hay disparos que contar con
# read_flow_engine_native_trigger_counts_v1 (que acepta compra, carrito, pago_fallido, intencion y silencio):
# antes la simulacion quedaba failed con simulation_new_flow_counts_invalid y la pagina no publicaba
# (medido en Maribel, v1.40.0, el 2026-11-16). Lo que se sabe sin leer nada es honesto y alcanza para
# aprobar: un nuevo nace en cohorte, y la cohorte de un flujo que no existe esta vacia, asi que al
# publicarse no le llega a nadie; cada envio arma su lista congelada y solo deja pasar a la cohorte
# (materialize_flow_audience_occurrence_v1, fuera_de_cohorte). Cuantas personas cumplen el ``para`` lo
# cuenta la lista de cada envio (la de un manual la confirma una persona con el conteo, D7). Pasar a todos
# es un prender, con su propuesta y su si.
NEW_AUDIENCE_FLOW_INVALID = "simulation_new_flow_audience_invalid"
_AUDIENCE_CONFIRMS = {"manual": "una_persona_en_la_pagina_de_envios", "fecha": "sola_a_la_hora",
                      "cada": "sola_a_la_hora"}


def new_audience_flow_form(items: Any) -> str | None:
    """``manual``, ``fecha`` o ``cada`` si la propuesta es un solo ``nuevo`` con disparo por audiencia; si no, None.

    Recibe los items tal cual estan guardados (la ruta del agente) o ya leidos (``ProposalItem``). La gemela,
    sin importar el bridge, es ``_new_audience_flow_form`` de ``scripts/flow_change_operator.py``.
    """
    if not isinstance(items, (list, tuple)) or len(items) != 1:
        return None
    item = items[0]
    if isinstance(item, ProposalItem):
        kind, definition = item.tipo, item.definicion
    elif isinstance(item, Mapping):
        kind, definition = item.get("tipo"), item.get("definicion")
    else:
        return None
    if kind != "nuevo" or not isinstance(definition, Mapping):
        return None
    return audience_form(definition.get("dispara"))


def build_new_audience_flow_simulation(items: Sequence[ProposalItem]) -> dict[str, Any]:
    """La simulacion de un ``nuevo`` con disparo por audiencia (E-621), sin leer nada. Nunca levanta.

    ``{"status": "built", "summary": {flujo_nuevo, disparador, dispara, audiencia, ritmo,
    disparos_por_evento: 0, nace_en: "cohorte", cohorte_al_nacer: 0, alcance_al_nacer: 0,
    cuenta_la_lista: "cada_envio", confirma}, "summary_sha256", "cambios": []}``. Vuelve a leer la
    definicion con ``audience_spec`` (la misma lectura que el barredor): una que no sabe leer da
    ``failed`` con ``simulation_new_flow_audience_invalid``.
    """
    try:
        form = new_audience_flow_form(items)
        if form is None or not items[0].is_new_flow:
            raise _Failed(NEW_FLOW_MIXED)
        item = items[0]
        definition = item.definicion
        if not isinstance(definition, Mapping):
            raise _Failed(NEW_AUDIENCE_FLOW_INVALID)
        try:
            spec = audience_spec(definition)
        except AudienceSpecInvalid:
            raise _Failed(NEW_AUDIENCE_FLOW_INVALID) from None
        audience: dict[str, Any] = {"es": spec.status, "producto": spec.product or item.producto}
        if spec.status == "prospecta":
            audience["formulario_en_dias"] = spec.form_window_days
        if spec.labels:
            audience["etiquetas"] = list(spec.labels)
        if spec.excluded:
            audience["excluye"] = list(spec.excluded)
        # 4.5: el pais, solo si el flujo lo pide (sin las claves, el resumen de antes byte a byte).
        if spec.countries:
            audience["paises"] = list(spec.countries)
        if spec.excluded_countries:
            audience["excluye_paises"] = list(spec.excluded_countries)
        trigger = definition.get("dispara")
        body = trigger.get(form) if isinstance(trigger, Mapping) else None
        summary = {
            "flujo_nuevo": f"{item.producto}/{item.flujo}", "disparador": form,
            "dispara": json.loads(json.dumps(body if isinstance(body, Mapping) else {}, ensure_ascii=False)),
            "audiencia": audience,
            "ritmo": {"por_hora": spec.per_hour, "por_ocurrencia": spec.per_occurrence},
            "disparos_por_evento": 0, "nace_en": "cohorte", "cohorte_al_nacer": 0, "alcance_al_nacer": 0,
            "cuenta_la_lista": "cada_envio", "confirma": _AUDIENCE_CONFIRMS[form],
        }
        # 4.4: el evento del que habla el mensaje, solo si el flujo lo declara.
        if isinstance(definition.get("evento"), Mapping):
            summary["evento"] = json.loads(json.dumps(definition["evento"], ensure_ascii=False))
        return {"status": "built", "summary": summary, "summary_sha256": summary_sha256(summary), "cambios": []}
    except _Failed as failed:
        return {"status": "failed", "reason_code": failed.reason_code}
    except Exception:  # noqa: BLE001 - la vista previa no se cae por la simulacion
        return {"status": "failed", "reason_code": SIMULATION_ERROR}


# La simulacion de un cambio sobre un flujo nativo (E-241): prender o apagar (D6) un flujo que
# nacio en el motor. La historia del motor (read_flow_engine_history_v1) es la del
# carrito del legado y exige su ruta (flow_engine_history_cart_route_not_found en una instancia sin
# ella, como Maribel); un flujo nativo no corre sobre esa historia. Se cuentan los disparos de su
# evento con la misma lectura del nuevo.
NATIVE_FLOW_MIXED = "simulation_native_flow_mixed"
NATIVE_FLOW_COUNTS_INVALID = "simulation_native_flow_counts_invalid"
# E-353 (Dan, 2026-11-08) enmienda D6 de E-245, que dejaba solo prender y apagar: una version y un volver
# tambien cuentan los disparos de su evento, asi se publican desde la pagina sin operador. El conteo no
# muestra que cambia paso por paso: eso lo muestra el diff de la vista previa (flow-change-cycle-v1 1.11.0).
# La gemela del script es _NATIVE_ITEM_TYPES.
NATIVE_ITEM_TYPES = frozenset({"prender", "apagar", "version", "volver"})
# A quien llega hoy el flujo que cambia, para decir que mide el conteo de una version o un volver.
_REACH_BY_STATE = {"prendido": "todos", "cohorte": "cohorte"}


def _event_of(definition: object) -> object:
    """Lo que cuenta la simulacion de un flujo nativo: su evento, o ``silencio`` (P22-3, E-269).

    Un silencio en que lo ultimo lo dijo el agente (el seguimiento a 24 h nativo) se cuenta con la vara del
    legado: los seguimientos que salieron en la ventana (``read_flow_engine_native_trigger_counts_v1`` con
    ``p_trigger = silencio``, 20261101000200). La gemela, sin importar el bridge, esta en
    ``scripts/flow_change_operator.py`` (``_simulation_trigger``).
    """
    return simulation_trigger(definition)


SILENCE_COUNTS_TRIGGER = "silencio"

# E-483 (C9): cuantos llegan a cada toque de un nativo de varios toques. La lectura de conteos cuenta
# disparos y personas del evento, no recorridos: del primer toque de un camino solo dice un maximo, y de
# un toque siguiente o de una rama no tiene base. Se dice por toque, con el motivo, y no se inventa.
TOUCH_AT_MOST = "como_maximo"
TOUCH_NO_BASIS = "sin_base"
TOUCH_NEXT = "depende_de_quien_compra_contesta_o_vence_antes"
TOUCH_BRANCH = "la_lectura_no_separa_las_ramas"
# E-528 (C4, E-531): C3 de la ficha nativa sale el dia del vencimiento y contestar no lo corta; le llega a quien
# no pago la ficha antes, y la lectura de conteos cuenta fichas impresas, no pagos.
TOUCH_SLIP_NEXT = "depende_de_quien_paga_la_ficha_antes"


def _path_touches(steps: Sequence[Any]) -> list[tuple[str | None, Mapping[str, Any], Mapping[str, Any] | None]]:
    """Los envios de un camino con la espera que los precede (desde el evento o desde el envio anterior).

    La tercera pieza es la espera anclada al vencimiento de la ficha que lo precede (E-528), o None.
    """
    touches: list[tuple[str | None, Mapping[str, Any], Mapping[str, Any] | None]] = []
    waits: list[str] = []
    anchor: Mapping[str, Any] | None = None
    for step in steps:
        if not isinstance(step, Mapping):
            continue
        if isinstance(step.get("esperar"), str):
            waits.append(step["esperar"])
        elif parse_due_anchor(step.get("esperar")) is not None:
            days, minutes = parse_due_anchor(step["esperar"])  # type: ignore[misc]
            anchor = {"dias_antes": days, "a_las": f"{minutes // 60:02d}:{minutes % 60:02d}"}
        elif parse_event_anchor(step.get("esperar")) is not None:
            # T6: el recordatorio de un registro, antes del evento del flujo.
            anchor = {"antes": step["esperar"]["evento"]["antes"]}
        elif "plantilla" in step:
            touches.append((" + ".join(waits) or None, step, anchor))
            waits = []
            anchor = None
    return touches


def native_touches(definition: object, people: int) -> list[dict[str, Any]] | None:
    """Por toque de un nativo de varios toques: su camino, la espera y cuantos llegan, o que no hay base.

    ``None`` si ningun camino tiene mas de un envio (un toque): el resumen queda como antes. ``people`` es
    lo que conto la lectura (personas con el evento en la ventana): es el maximo del primer toque de un
    flujo sin ramas. Un toque siguiente depende de quien compra, contesta o vence antes, y las ramas del
    pago rechazado (C3) se eligen por un dato que la lectura no separa: los dos van ``sin_base``.
    """
    if not isinstance(definition, Mapping) or not isinstance(definition.get("pasos"), list):
        return None
    steps = definition["pasos"]
    branches = native_payment_failure_paths(definition)
    if branches is None:
        paths: list[tuple[Mapping[str, Any] | None, list[Any]]] = [(None, list(steps))]
    else:
        lead = list(steps[:-1])
        paths = [(condition, lead + list(path)) for condition, path in branches]
    touched = [(index, condition, _path_touches(path)) for index, (condition, path) in enumerate(paths, start=1)]
    if all(len(touches) <= 1 for _, _, touches in touched):
        return None
    out: list[dict[str, Any]] = []
    for path_index, condition, touches in touched:
        for ordinal, (wait, step, anchor) in enumerate(touches, start=1):
            row: dict[str, Any] = {"toque": ordinal, "espera": wait, "plantilla": step.get("plantilla")}
            if anchor is not None and "antes" in anchor:
                # T6: la espera anclada al evento; la pagina la dice con la antelacion.
                row["espera_evento"] = dict(anchor)
            elif anchor is not None:
                # E-528: la espera anclada no es una duracion; la pagina la dice con el dia del vencimiento.
                row["espera_vencimiento"] = dict(anchor)
            if branches is not None:
                row["camino"] = path_index
                row["condicion"] = dict(condition) if isinstance(condition, Mapping) else None
            if ordinal == 1 and branches is None:
                row.update(llegan=people, cota=TOUCH_AT_MOST)
            else:
                reason = TOUCH_BRANCH if ordinal == 1 else TOUCH_SLIP_NEXT if anchor is not None and "antes" not in anchor \
                    else TOUCH_NEXT
                row.update(llegan=None, cota=TOUCH_NO_BASIS, por_que=reason)
            out.append(row)
    return out


def _messages_at_most(summary: dict[str, Any], touches: Sequence[Mapping[str, Any]], people: int) -> None:
    """Con varios toques, ``mensajes_si_fuera_para_todos`` es la cota de arriba: personas por toques del camino
    mas largo, con ``mensajes_cota: como_maximo`` (correccion de la revision, 2026-11-13: antes decia las
    personas, como si cada una recibiera un solo mensaje). Con un toque el resumen es el de antes.
    """
    most = max((row.get("toque") for row in touches if isinstance(row.get("toque"), int)), default=1)
    summary["mensajes_si_fuera_para_todos"] = people * most
    summary["mensajes_cota"] = TOUCH_AT_MOST


# Z2 3.9 y 4.3 parte 2 (deudas de #531 y #532): dos disparadores que la lectura de conteos no sabe contar.
# * ``dispara: {palabra_clave: <regla>}``: simulation_trigger da None y la simulacion quedaba failed con
#   simulation_new_flow_counts_invalid (la pagina no publicaba). Contar no se puede: sin un flujo de la regla
#   la admision es sin_flujo y no deja fila (20261127400000), y read_flow_engine_native_trigger_counts_v1
#   no acepta el disparador.
# * ``dispara: {evento: intencion, registro: <evento>}``: simulation_trigger da intencion y la lectura contaba
#   TODOS los formularios consentidos del producto (los comerciales), no los registros a ese evento: la base no
#   sabe que envio es de un registro (la clave la manda el bridge, D-43.6).
# Lo honesto, como la audiencia (E-621): nace en la cohorte vacia y al publicarse no le llega a nadie.
UNCOUNTED_KEYWORD = "palabra_clave"
UNCOUNTED_REGISTRATION = "registro"
UNCOUNTED_FLOW_INVALID = "simulation_uncounted_flow_invalid"
_UNCOUNTED_WHY = {UNCOUNTED_KEYWORD: "la_base_no_guarda_la_palabra_sin_flujo",
                  UNCOUNTED_REGISTRATION: "la_base_no_separa_los_registros"}


def uncounted_trigger(definition: object) -> tuple[str, str] | None:
    """``("palabra_clave", <regla>)`` o ``("registro", <evento>)`` si el disparador no se cuenta; si no, None."""
    if not isinstance(definition, Mapping):
        return None
    trigger = definition.get("dispara")
    if not isinstance(trigger, Mapping):
        return None
    if set(trigger) == {UNCOUNTED_KEYWORD} and is_keyword_rule_key(trigger.get(UNCOUNTED_KEYWORD)):
        return UNCOUNTED_KEYWORD, trigger[UNCOUNTED_KEYWORD]
    if is_registration_trigger(trigger):
        return UNCOUNTED_REGISTRATION, trigger["registro"]
    return None


def new_uncounted_flow(items: Any) -> tuple[str, str] | None:
    """Lo de ``uncounted_trigger`` si la propuesta es un solo ``nuevo`` con ese disparador; si no, None.

    Recibe los items guardados o ya leidos, como ``new_audience_flow_form``. La gemela es ``_new_uncounted_flow``
    de ``scripts/flow_change_operator.py``.
    """
    if not isinstance(items, (list, tuple)) or len(items) != 1:
        return None
    item = items[0]
    if isinstance(item, ProposalItem):
        kind, definition = item.tipo, item.definicion
    elif isinstance(item, Mapping):
        kind, definition = item.get("tipo"), item.get("definicion")
    else:
        return None
    return uncounted_trigger(definition) if kind == "nuevo" else None


def _sharing_the_key(world: FlowWorld | None, product: str, found: tuple[str, str], own: str | None = None
                     ) -> list[dict[str, str]]:
    """Los flujos abiertos que arrancan con la misma regla (de cualquier producto, D-39.16: el segundo de un
    mensaje no arranca) o con el mismo registro del mismo producto (D-43.8: una confirmacion por evento)."""
    if world is None:
        return []
    out = []
    for flow in world.flows:
        name = f"{flow.product_ref}/{flow.flow_key}"
        if not flow.is_native or flow.state not in ("prendido", "cohorte") or name == own:
            continue
        if uncounted_trigger(flow.active_definition) == found \
                and (found[0] == UNCOUNTED_KEYWORD or flow.product_ref == product):
            out.append({"flujo": name, "estado": flow.state})
    return sorted(out, key=lambda entry: entry["flujo"])


def build_new_uncounted_flow_simulation(items: Sequence[ProposalItem], *,
                                        world: FlowWorld | None = None) -> dict[str, Any]:
    """La simulacion de un ``nuevo`` de palabra clave o de registro, sin leer nada. Nunca levanta.

    ``{"status": "built", "summary": {flujo_nuevo, disparador, clave, sin_lectura, nace_en: "cohorte",
    cohorte_al_nacer: 0, alcance_al_nacer: 0[, comparte_el_evento_con]}, "summary_sha256", "cambios": []}``.
    """
    try:
        found = new_uncounted_flow(items)
        if found is None or not items[0].is_new_flow:
            raise _Failed(NEW_FLOW_MIXED)
        item = items[0]
        kind, key = found
        summary: dict[str, Any] = {
            "flujo_nuevo": f"{item.producto}/{item.flujo}", "disparador": kind, "clave": key,
            "sin_lectura": _UNCOUNTED_WHY[kind], "nace_en": "cohorte", "cohorte_al_nacer": 0, "alcance_al_nacer": 0,
        }
        sharing = _sharing_the_key(world, item.producto, found)
        if sharing:
            summary["comparte_el_evento_con"] = sharing
        return {"status": "built", "summary": summary, "summary_sha256": summary_sha256(summary), "cambios": []}
    except _Failed as failed:
        return {"status": "failed", "reason_code": failed.reason_code}
    except Exception:  # noqa: BLE001 - la vista previa no se cae por la simulacion
        return {"status": "failed", "reason_code": SIMULATION_ERROR}


def build_native_uncounted_simulation(items: Sequence[ProposalItem], *, world: FlowWorld | None) -> dict[str, Any]:
    """Un ``prender``, ``apagar``, ``version`` o ``volver`` de un flujo de palabra clave o de registro, sin conteo.

    Lo mismo que ``build_native_flow_simulation`` sin ``disparos`` ni ``personas`` (no hay lectura que los cuente
    bien): el cambio, a quien llega hoy y, con una version, si cambia la estructura. Nunca levanta.
    """
    try:
        if world is None or len(items) != 1:
            raise _Failed(NATIVE_FLOW_MIXED)
        item = items[0]
        flow = world.flow(item.flow_id) if item.flow_id is not None else None
        if item.tipo not in NATIVE_ITEM_TYPES or flow is None or not flow.is_native:
            raise _Failed(NATIVE_FLOW_MIXED)
        if item.tipo == "version":
            definition: object = item.definicion
        elif item.tipo == "volver":
            definition = flow.versions.get(item.version) if item.version is not None else None
        else:
            definition = flow.active_definition
        found = uncounted_trigger(definition)
        if found is None:
            raise _Failed(UNCOUNTED_FLOW_INVALID)
        summary: dict[str, Any] = {
            "flujo": f"{item.producto}/{item.flujo}", "tipo": item.tipo, "estado_hoy": flow.state,
            "queda_en": flow.state if item.tipo in ("version", "volver")
            else ("apagado" if item.tipo == "apagar" else (item.a or "prendido")),
            "disparador": found[0], "clave": found[1], "sin_lectura": _UNCOUNTED_WHY[found[0]],
        }
        if item.tipo in ("version", "volver"):
            summary["alcance"] = _REACH_BY_STATE.get(flow.state, "nadie_hoy")
            if item.tipo == "volver":
                summary["vuelve_a_version"] = item.version
            active = flow.active_definition
            if isinstance(active, Mapping) and isinstance(definition, Mapping):
                changes = structural_changes(active, definition)
                if changes:
                    summary["cambia_estructura"] = list(changes)
        sharing = _sharing_the_key(world, item.producto, found, own=f"{flow.product_ref}/{flow.flow_key}")
        if sharing:
            summary["comparte_el_evento_con"] = sharing
        return {"status": "built", "summary": summary, "summary_sha256": summary_sha256(summary), "cambios": []}
    except _Failed as failed:
        return {"status": "failed", "reason_code": failed.reason_code}
    except Exception:  # noqa: BLE001 - la vista previa no se cae por la simulacion
        return {"status": "failed", "reason_code": SIMULATION_ERROR}


def simulation_trigger(definition: object) -> str | None:
    """El ``p_trigger`` de la lectura de conteos para una definicion: su evento, ``silencio`` o None."""
    if not isinstance(definition, Mapping):
        return None
    trigger = definition.get("dispara")
    if not isinstance(trigger, Mapping):
        return None
    event = trigger.get("evento")
    if isinstance(event, str):
        return event
    silence = trigger.get("silencio")
    if set(trigger) == {"silencio"} and isinstance(silence, Mapping) and silence.get("lo_ultimo") == "agente":
        return SILENCE_COUNTS_TRIGGER
    return None


def build_new_flows_simulation(inputs: Any, items: Sequence[ProposalItem], *,
                               world: FlowWorld | None = None) -> dict[str, Any]:
    """La simulacion de una propuesta con uno o mas items ``nuevo`` (E-657): cada flujo por separado.

    ``inputs`` trae, en el orden de los items, lo que leyo quien valida para cada uno: ``{"new_flow_counts":
    ...}`` (la lectura de su disparador), ``{"new_flow_audience": True}`` (un disparo por audiencia, sin
    lectura) o ``{"simulation_unavailable": <motivo>}``. Con un solo item el resultado es exactamente el de
    antes. Con varios, el resumen es ``{"flujos": [<resumen de cada uno>]}`` y su sha256 cubre todo; si uno
    no se puede simular, la propuesta queda ``failed`` con el motivo de ese. Dos nuevos de la misma propuesta
    con el mismo evento se nombran en ``comparte_el_evento_con`` (estado ``nuevo``), como con un flujo del
    almacen. Nunca levanta.
    """
    try:
        if not isinstance(inputs, list) or not items or len(inputs) != len(items) \
                or not all(item.is_new_flow for item in items):
            raise _Failed(NEW_FLOW_MIXED)
        built = []
        for data, item in zip(inputs, items):
            if not isinstance(data, Mapping):
                raise _Failed(NEW_FLOW_COUNTS_INVALID)
            unavailable = data.get("simulation_unavailable")
            if isinstance(unavailable, str):
                raise _Failed(unavailable)
            if data.get("new_flow_audience") is True:
                one = build_new_audience_flow_simulation([item])
            elif data.get("new_flow_uncounted") is True:
                one = build_new_uncounted_flow_simulation([item], world=world)
            elif "new_flow_counts" in data:
                one = build_new_flow_simulation(data.get("new_flow_counts"), [item], world=world)
            else:
                raise _Failed(NEW_FLOW_COUNTS_INVALID)
            if one.get("status") != "built":
                raise _Failed(str(one.get("reason_code") or SIMULATION_ERROR))
            built.append(one)
        if len(built) == 1:
            return built[0]
        summaries = [dict(one["summary"]) for one in built]
        events = [None if data.get("new_flow_audience") is True else _twin_key(data, item)
                  for data, item in zip(inputs, items)]
        for index, summary in enumerate(summaries):
            twins = [{"flujo": f"{other.producto}/{other.flujo}", "estado": "nuevo"}
                     for position, other in enumerate(items)
                     if position != index and events[index] is not None and events[position] == events[index]]
            if twins:
                summary["comparte_el_evento_con"] = sorted(
                    list(summary.get("comparte_el_evento_con") or []) + twins, key=lambda entry: entry["flujo"])
        summary = {"flujos": summaries}
        return {"status": "built", "summary": summary, "summary_sha256": summary_sha256(summary), "cambios": []}
    except _Failed as failed:
        return {"status": "failed", "reason_code": failed.reason_code}
    except Exception:  # noqa: BLE001 - la vista previa no se cae por la simulacion
        return {"status": "failed", "reason_code": SIMULATION_ERROR}


def _twin_key(data: Mapping[str, Any], item: ProposalItem) -> object:
    """Con que se comparan dos nuevos de la misma propuesta: el evento; la regla de una palabra clave (de cualquier
    producto, D-39.16: con un mensaje arranca uno solo); o el registro con su producto (D-43.8)."""
    if data.get("new_flow_uncounted") is True:
        found = uncounted_trigger(item.definicion)
        if found is None:
            return None
        return found if found[0] == UNCOUNTED_KEYWORD else (*found, item.producto)
    return simulation_trigger(item.definicion)


def native_flow_counts_request(store: Any, items: Any) -> dict[str, Any] | None:
    """Que lectura pide la simulacion de una propuesta sobre flujos nativos, con lo que ya leyo quien valida.

    ``store`` es la respuesta de ``read_flow_store_v1`` (o la del operador, con la misma forma) e
    ``items``, los de la propuesta tal cual estan guardados. Devuelve:

    * ``None`` si algun item no es de un flujo nativo, o no es de un tipo de ``NATIVE_ITEM_TYPES``
      (un ``nuevo``): la simulacion sigue por la historia del motor, como antes;
    * ``{"product_ref", "trigger"}`` si hay un solo item, de un flujo nativo: el evento es el de la
      definicion que va a quedar (la del item en una ``version``, la del destino en un ``volver``,
      la activa en un ``prender`` o un ``apagar``);
    * ``{"audience_reach": {"product_ref", "flow_id", "version"}}`` si es un ``prender`` o un ``apagar`` de
      un flujo con disparo por audiencia (``manual``, ``fecha``, ``cada``): no tiene evento, se cuenta su
      audiencia de hoy con ``read_flow_audience_reach_v1`` (E-622);
    * ``{"simulation_unavailable": <motivo>}`` si son todos nativos pero no se puede pedir.

    Nativo es lo que dice el almacen (``native``, una ruta del motor sin ``legacy_kind``) o un flujo en
    ``cohorte``, que siempre es nativo (``WorldFlow.is_native``). La gemela, sin importar el bridge,
    esta en ``scripts/flow_change_operator.py`` (``_native_flow_counts_request``).
    """
    if not isinstance(items, list) or not items or not isinstance(store, Mapping) \
            or not isinstance(store.get("flows"), list):
        return None
    flows = {flow.get("flow_id"): flow for flow in store["flows"] if isinstance(flow, Mapping)}
    found = []
    for item in items:
        if not isinstance(item, Mapping) or item.get("tipo") not in NATIVE_ITEM_TYPES:
            return None
        flow = flows.get(item.get("flow_id"))
        if not isinstance(flow, Mapping) or not (flow.get("native") is True or flow.get("state") == "cohorte"):
            return None
        found.append((item, flow))
    if len(found) != 1:
        return {"simulation_unavailable": NATIVE_FLOW_MIXED}
    item, flow = found[0]
    versions = flow.get("versions") if isinstance(flow.get("versions"), Mapping) else {}
    if item["tipo"] == "version":
        definition = item.get("definicion")
    elif item["tipo"] == "volver":
        definition = versions.get(str(item.get("version")))
    else:
        definition = versions.get(str(flow.get("active_version")))
    product = item.get("producto")
    active = versions.get(str(flow.get("active_version")))
    if uncounted_trigger(definition) is not None:
        # Z2 3.9 y 4.3: la palabra clave o el registro no se cuentan; se simula sin lectura.
        return {"native_uncounted": True}
    if item["tipo"] in AUDIENCE_VERSION_ITEM_TYPES and (_is_audience(definition) or _is_audience(active)):
        # E-668: una version o un volver de un flujo de audiencia tampoco tiene evento. Con la misma
        # audiencia que la version activa (D1) se cuenta la de hoy; si cambia, no hay lectura que la cuente.
        if not same_audience(active, definition):
            return {"simulation_unavailable": AUDIENCE_VERSION_CHANGED}
    if (item["tipo"] in AUDIENCE_REACH_ITEM_TYPES or item["tipo"] in AUDIENCE_VERSION_ITEM_TYPES) \
            and _is_audience(definition):
        # Un disparo por audiencia no tiene evento: prender o apagar se simula con cuantas personas
        # cumplen hoy su para (read_flow_audience_reach_v1, E-622); una version o un volver, igual (E-668).
        version = flow.get("active_version")
        if not isinstance(product, str) or not isinstance(flow.get("flow_id"), str) \
                or type(version) is not int:
            return {"simulation_unavailable": NATIVE_FLOW_COUNTS_INVALID}
        return {"audience_reach": {"product_ref": product, "flow_id": flow["flow_id"], "version": version}}
    trigger = _event_of(definition)
    if not isinstance(trigger, str) or not isinstance(product, str):
        return {"simulation_unavailable": NATIVE_FLOW_COUNTS_INVALID}
    return {"product_ref": product, "trigger": trigger}


def build_native_flow_simulation(counts: Any, items: Sequence[ProposalItem], *,
                                 world: FlowWorld | None) -> dict[str, Any]:
    """La simulacion de un ``prender``, ``apagar``, ``version`` o ``volver`` de un flujo nativo (E-241, E-353).

    ``counts`` es la respuesta de ``read_flow_engine_native_trigger_counts_v1`` para el evento del
    flujo en la ventana de la vista previa (7 dias). El evento se vuelve a sacar aca de ``world`` y
    los items (no se cree el que mando quien leyo) y la respuesta tiene que ser de ese producto y ese
    evento. Es la misma estimacion que la de un ``nuevo``: cuantos disparos hubo y de cuantas
    personas; el resumen dice ademas el flujo, el tipo de cambio y el estado de hoy, y nombra en
    ``comparte_el_evento_con`` otro flujo nativo del producto, abierto, con el mismo evento. Una
    ``version`` o un ``volver`` no cambian el estado: dicen ademas a quien llega hoy el flujo (``alcance``),
    porque lo que se cuenta son los eventos de todo el producto y no lo que cambia paso por paso.
    Nunca levanta.
    """
    try:
        if world is None or len(items) != 1:
            raise _Failed(NATIVE_FLOW_MIXED)
        item = items[0]
        flow = world.flow(item.flow_id) if item.flow_id is not None else None
        if item.tipo not in NATIVE_ITEM_TYPES or flow is None or not flow.is_native:
            raise _Failed(NATIVE_FLOW_MIXED)
        if item.tipo == "version":
            definition: object = item.definicion
        elif item.tipo == "volver":
            definition = flow.versions.get(item.version) if item.version is not None else None
        else:
            definition = flow.active_definition
        trigger = _event_of(definition)
        if not isinstance(trigger, str) or not isinstance(counts, Mapping) or set(counts) != _COUNT_KEYS \
                or counts.get("contract") != NEW_FLOW_COUNTS_CONTRACT \
                or counts.get("product_ref") != item.producto or counts.get("trigger") != trigger:
            raise _Failed(NATIVE_FLOW_COUNTS_INVALID)
        try:
            events, people = _count(counts.get("events")), _count(counts.get("people"))
        except _Failed as error:
            raise _Failed(NATIVE_FLOW_COUNTS_INVALID) from error
        if people > events:
            raise _Failed(NATIVE_FLOW_COUNTS_INVALID)
        summary: dict[str, Any] = {
            "flujo": f"{item.producto}/{item.flujo}", "tipo": item.tipo, "estado_hoy": flow.state,
            "queda_en": flow.state if item.tipo in ("version", "volver")
            else ("apagado" if item.tipo == "apagar" else (item.a or "prendido")),
            "disparador": trigger, "desde": counts.get("since"), "hasta": counts.get("until"),
            "disparos": events, "personas": people,
        }
        # Como el nuevo: el conteo es de todas las compras (o carritos) del producto, no de la cohorte.
        if item.tipo == "apagar":
            summary["dejarian_de_recibirlo"] = people
        elif item.tipo in ("version", "volver"):
            summary["alcance"] = _REACH_BY_STATE.get(flow.state, "nadie_hoy")
            if item.tipo == "volver":
                summary["vuelve_a_version"] = item.version
            active = flow.active_definition
            if isinstance(active, Mapping) and isinstance(definition, Mapping):
                # El cambio de estructura (P28, E-357): la pagina lo nombra y pide el segundo paso. Solo cuando
                # lo hay: el resumen de una version que cambia una espera o el mensaje es el de antes.
                changes = structural_changes(active, definition)
                if changes:
                    summary["cambia_estructura"] = list(changes)
        else:
            summary["mensajes_si_fuera_para_todos"] = people
        if item.tipo != "apagar":
            touches = native_touches(definition, people)
            if touches is not None:
                summary["toques"] = touches
                if "mensajes_si_fuera_para_todos" in summary:
                    _messages_at_most(summary, touches, people)
        own = f"{flow.product_ref}/{flow.flow_key}"
        sharing = [entry for entry in _sharing_the_event(world, item.producto, trigger) if entry["flujo"] != own]
        if sharing:
            summary["comparte_el_evento_con"] = sharing
        return {"status": "built", "summary": summary, "summary_sha256": summary_sha256(summary), "cambios": []}
    except _Failed as failed:
        return {"status": "failed", "reason_code": failed.reason_code}
    except Exception:  # noqa: BLE001 - la vista previa no se cae por la simulacion
        return {"status": "failed", "reason_code": SIMULATION_ERROR}


# E-622: prender o apagar un flujo con disparo por audiencia (manual, fecha, cada). No tiene evento, asi que la
# lectura de conteos no sirve (daba simulation_native_flow_counts_invalid y la pagina no publicaba el paso de la
# cohorte a todos). Se cuenta su audiencia de hoy con read_flow_audience_reach_v1 (20261116000100): la misma
# definicion de «compro» y del formulario que la lista congelada, sin telefonos ni contactos. Las etiquetas de
# Chatwoot y la repeticion no las ve la base, y la ocurrencia corta en por_ocurrencia: el numero es un maximo.
AUDIENCE_REACH_CONTRACT = "flow-audience-reach-v1"
AUDIENCE_REACH_INVALID = "simulation_audience_reach_invalid"
AUDIENCE_REACH_UNAVAILABLE = "simulation_audience_reach_unavailable"
AUDIENCE_REACH_ITEM_TYPES = frozenset({"prender", "apagar"})
# E-668 (2026-11-18): una version o un volver de un flujo de audiencia (Maribel, c95d3185: aviso_manual_prueba con
# la repeticion de 7d a 20h) quedaba con simulation_native_flow_counts_invalid y la pagina no la publicaba. Se
# simula con la audiencia de hoy de la version activa cuando la version que queda tiene la misma audiencia (el
# mismo para, el mismo producto y un disparo por audiencia, D1): la lectura (20261116000100) cuenta el para de la
# version activa y la base no sabe contar el de una definicion que todavia no esta publicada. Si la audiencia
# cambia, AUDIENCE_VERSION_CHANGED: la publica el operador con --sin-simulacion. La gemela del script es
# _AUDIENCE_VERSION_ITEM_TYPES.
AUDIENCE_VERSION_ITEM_TYPES = frozenset({"version", "volver"})
AUDIENCE_VERSION_CHANGED = "simulation_audience_version_audience_changed"


def _is_audience(definition: object) -> bool:
    return isinstance(definition, Mapping) and audience_form(definition.get("dispara")) is not None


def same_audience(active: object, destination: object) -> bool:
    """Si las dos definiciones son de audiencia y apuntan a la misma gente: el mismo ``para`` y ``producto`` (E-668).

    La forma del disparo (``manual``, ``fecha``, ``cada``) puede cambiar: la audiencia de hoy es la misma. La
    gemela, sin importar el bridge, es ``_same_audience`` de ``scripts/flow_change_operator.py``.
    """
    return _is_audience(active) and _is_audience(destination) \
        and active.get("para") == destination.get("para") \
        and active.get("producto") == destination.get("producto")  # type: ignore[union-attr]
_REACH_KEYS = frozenset({"contract", "flow_id", "version", "product_ref", "state", "status", "measured_at",
                         "candidates", "opted_out", "already_customer", "matching", "without_contact", "ambiguous",
                         "read_capped"})


def _reach_count(value: object) -> int:
    if type(value) is not int or value < 0:
        raise _Failed(AUDIENCE_REACH_INVALID)
    return value


def build_native_audience_reach_simulation(reach: Any, items: Sequence[ProposalItem], *,
                                           world: FlowWorld | None) -> dict[str, Any]:
    """La simulacion de un ``prender`` o un ``apagar`` de un flujo con disparo por audiencia (E-622).

    ``reach`` es la respuesta de ``read_flow_audience_reach_v1`` para la version activa del flujo. Se vuelve a
    mirar aca, contra ``world`` y el item, que sea de ese flujo, esa version y ese producto, y que los numeros
    cierren. El resumen dice el cambio, a quien apunta el ``para``, cuantas personas lo cumplen hoy, cuantas
    saldrian por envio (el tope de ``por_ocurrencia``) y por que es un maximo. Nunca levanta.
    """
    try:
        if world is None or len(items) != 1:
            raise _Failed(NATIVE_FLOW_MIXED)
        item = items[0]
        flow = world.flow(item.flow_id) if item.flow_id is not None else None
        if item.tipo not in AUDIENCE_REACH_ITEM_TYPES | AUDIENCE_VERSION_ITEM_TYPES or flow is None \
                or not flow.is_native:
            raise _Failed(NATIVE_FLOW_MIXED)
        active = flow.active_definition
        if item.tipo == "version":
            definition: object = item.definicion
        elif item.tipo == "volver":
            definition = flow.versions.get(item.version) if item.version is not None else None
        else:
            definition = active
        if not isinstance(definition, Mapping) or not isinstance(active, Mapping):
            raise _Failed(AUDIENCE_REACH_INVALID)
        if item.tipo in AUDIENCE_VERSION_ITEM_TYPES and not same_audience(active, definition):
            # Se vuelve a mirar aca, sin creerle a quien pidio la lectura (E-668, D1).
            raise _Failed(AUDIENCE_VERSION_CHANGED)
        try:
            spec = audience_spec(definition)
        except AudienceSpecInvalid:
            raise _Failed(AUDIENCE_REACH_INVALID) from None
        if not isinstance(reach, Mapping) or set(reach) != _REACH_KEYS \
                or reach.get("contract") != AUDIENCE_REACH_CONTRACT \
                or reach.get("flow_id") != flow.flow_id or reach.get("version") != flow.active_version \
                or reach.get("product_ref") != item.producto or reach.get("status") != spec.status \
                or type(reach.get("read_capped")) is not bool:
            raise _Failed(AUDIENCE_REACH_INVALID)
        candidates, opted_out = _reach_count(reach.get("candidates")), _reach_count(reach.get("opted_out"))
        customers, matching = _reach_count(reach.get("already_customer")), _reach_count(reach.get("matching"))
        without, ambiguous = _reach_count(reach.get("without_contact")), _reach_count(reach.get("ambiguous"))
        if matching + opted_out + customers > candidates:
            raise _Failed(AUDIENCE_REACH_INVALID)
        audience: dict[str, Any] = {"es": spec.status, "producto": spec.product or item.producto}
        if spec.status == "prospecta":
            audience["formulario_en_dias"] = spec.form_window_days
        if spec.labels:
            audience["etiquetas"] = list(spec.labels)
        if spec.excluded:
            audience["excluye"] = list(spec.excluded)
        # 4.5: el pais, solo si el flujo lo pide (sin las claves, el resumen de antes byte a byte).
        if spec.countries:
            audience["paises"] = list(spec.countries)
        if spec.excluded_countries:
            audience["excluye_paises"] = list(spec.excluded_countries)
        per_send = min(matching, spec.per_occurrence)
        # Por que el numero es un maximo: lo que la base no ve y lo que corta la ocurrencia.
        caveats = []
        if spec.labels or spec.excluded:
            caveats.append("etiquetas_de_chatwoot")
        if spec.countries or spec.excluded_countries:
            # 4.5: la base no mira el pais; lo filtra el bridge al armar la lista.
            caveats.append("pais_del_telefono")
        # topes.repeticion: quien ya recibio una ocurrencia del flujo (la de la cohorte, por ejemplo) puede quedar
        # afuera como repetida; la lista lo mira al armarse.
        caveats.append("repeticion")
        if matching > spec.per_occurrence:
            caveats.append("tope_por_ocurrencia")
        if item.tipo in AUDIENCE_VERSION_ITEM_TYPES:
            stays = flow.state  # una version o un volver no cambian el estado (E-353)
        else:
            stays = "apagado" if item.tipo == "apagar" else (item.a or "prendido")
        summary: dict[str, Any] = {
            "flujo": f"{item.producto}/{item.flujo}", "tipo": item.tipo, "estado_hoy": flow.state,
            "queda_en": stays,
            "disparador": spec.form, "audiencia": audience,
            "ritmo": {"por_hora": spec.per_hour, "por_ocurrencia": spec.per_occurrence},
            "medido_en": reach.get("measured_at"),
            "cumplen_hoy": matching, "con_baja": opted_out, "ya_clientas": customers,
            "sin_contacto": without, "ambiguas": ambiguous, "lectura_al_tope": reach["read_capped"],
            "por_envio": per_send, "cota": TOUCH_AT_MOST, "por_que": caveats,
            "confirma": _AUDIENCE_CONFIRMS[spec.form],
        }
        if item.tipo == "apagar":
            summary["dejarian_de_recibirlo"] = per_send
        elif item.tipo in AUDIENCE_VERSION_ITEM_TYPES:
            # A quien le llega hoy el flujo (E-353): en cohorte, solo a la cohorte, no a esas personas.
            summary["alcance"] = _REACH_BY_STATE.get(flow.state, "nadie_hoy")
            if item.tipo == "volver":
                summary["vuelve_a_version"] = item.version
            changes = structural_changes(active, definition)
            if changes:
                summary["cambia_estructura"] = list(changes)
        return {"status": "built", "summary": summary, "summary_sha256": summary_sha256(summary), "cambios": []}
    except _Failed as failed:
        return {"status": "failed", "reason_code": failed.reason_code}
    except Exception:  # noqa: BLE001 - la vista previa no se cae por la simulacion
        return {"status": "failed", "reason_code": SIMULATION_ERROR}


def build_simulation(engine: Any, history: Any, items: Sequence[ProposalItem], *,
                     time_zone: str | None = None, store: Any = None) -> dict[str, Any]:
    """La simulacion de los items sobre la historia: ``built`` con su resumen, o ``failed`` con el motivo.

    ``store`` es la foto del almacen (``read_flow_store_v1``) que ya leyo quien
    valida: de ahi sale el destino de un ``volver`` que la lectura del motor no
    trae (``_with_return_targets``).

    Nunca levanta: lo que no se puede simular es un ``failed`` y la vista previa
    lo muestra como «la simulacion no se pudo armar».
    """
    try:
        if any(item.is_new_flow for item in items):
            # Un flujo nuevo no tiene historia en el motor: se simula con su propia lectura.
            raise _Failed(NEW_FLOW_NOT_BUILT)
        if not isinstance(engine, Mapping):
            raise _Failed(READ_INVALID)
        return _simulate(engine, history, items, time_zone, store)
    except _Failed as failed:
        return {"status": "failed", "reason_code": failed.reason_code}
    except Exception:  # noqa: BLE001 - la vista previa no se cae por la simulacion
        return {"status": "failed", "reason_code": SIMULATION_ERROR}
