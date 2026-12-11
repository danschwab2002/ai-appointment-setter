"""Dos flujos nativos con el mismo evento: que no se pierda uno en silencio (E-139).

El dato (E-137, medido en att1-db y en el codigo de la v1.20.2, igual en la
v1.20.3): con el mismo evento para la misma persona el motor abre un solo caso
(``recovery_cases.abandonment_event_id`` es unico). Admite los flujos en orden
de ``flow_id`` (``admit_flow_engine_event_v1``, 20261024000200:963), asi que
gana el de ``flow_id`` menor, que para un flujo nuevo es un UUID al azar, y el
otro queda con ``evento_con_otro_flujo`` (20261024000200:680-685; lo prueba
``validate_flow_engine_native.mjs``, «un evento, un caso»).

Hasta esta rama el validador lo decia solo como la advertencia
``same_trigger_unrelated``, solo para un item con definicion (un ``prender`` de
cohorte a todos no la miraba) y la apagaba con una ``prioridad`` que el motor
no respeta para el mismo evento. La simulacion de un ``nuevo`` contaba los
mensajes «si fuera para todos» sin mirar al otro flujo.

Lo que fija esta rama:

* (D1, D2) un flujo nativo que la propuesta toca y deja ``prendido`` o en
  ``cohorte`` con el mismo evento que otro nativo del mismo producto, tambien
  ``prendido`` o en ``cohorte``, es el bloqueo ``same_event_native_flows``. Vale
  igual en la cohorte (decision de Dan del 2026-10-27): ahi la persona tambien
  recibe uno solo, al azar. Una ``prioridad`` no lo levanta (D3);
* la simulacion de un ``nuevo`` (D4) nombra los flujos con los que comparte el
  evento, en ``comparte_el_evento_con``.

Los flujos del legado (el carrito, el pago rechazado, la ficha, el primer
contacto) no entran: los admite otro camino, con su propio evento, y un caso
del carrito convive con uno nativo (``validate_flow_engine_native.mjs``,
«lo de hoy sin cambios»). Para ellos sigue ``same_trigger_unrelated``.

Los catalogos son los capturados de siempre (la bandeja 11 de ATT1 del
2026-10-21, ver test_flow_validator.py); no hay ningun borde externo nuevo.
"""

from __future__ import annotations

import copy
import dataclasses
from typing import Any

import pytest

from test_flow_validator import (
    CLIENT_OK,
    CONFIRMED_STEP,
    check,
    found,
    live,
    native_catalog,
    new_item,
    published,
    run_new,
    welcome,
    world,
)

from bridge import flow_definition as fd
from bridge.flow_change_simulation import build_new_flow_simulation
from bridge.flow_definition import FlowWorld, ProposalItem, WorldFlow

WELCOME_ID = "0000000b-0000-4000-8000-0000000b0001"
SECOND_ID = "0000000b-0000-4000-8000-0000000b0002"
BLOCK = "same_event_native_flows"
OLD_WARNING = "same_trigger_unrelated"


def _native(key: str, flow_id: str, state: str, definition: dict[str, Any] | None = None) -> WorldFlow:
    """Un flujo nativo con su v1 publicada (la bienvenida, si no se dice otra cosa)."""
    written = definition if definition is not None else welcome()
    written = {**written, "flujo": key}
    return WorldFlow(flow_id=flow_id, product_ref="att1", flow_key=key, state=state, active_version=1,
                     generation=1, versions={1: published(written)}, native=True)


def _prender(key: str, flow_id: str, *, a: str | None = None) -> ProposalItem:
    return ProposalItem(producto="att1", flujo=key, flow_id=flow_id, tipo="prender", a=a)


def _apagar(key: str, flow_id: str) -> ProposalItem:
    return ProposalItem(producto="att1", flujo=key, flow_id=flow_id, tipo="apagar")


def _version(key: str, flow_id: str, definition: dict[str, Any]) -> ProposalItem:
    return ProposalItem(producto="att1", flujo=key, flow_id=flow_id, tipo="version",
                        definicion={**definition, "flujo": key}, en_curso="seguir", ok_del_cliente=CLIENT_OK)


def _codes(items: list[ProposalItem], flows: list[WorldFlow], *, phase: str = "publish") -> tuple[set, set]:
    result = check(items, in_world=world(*flows), catalog=native_catalog(), phase=phase)
    return {f.code for f in result.blocks}, {f.code for f in result.warnings}


# ----------------------------------------------------------------- a todos: bloqueo


def test_turning_on_for_all_a_native_flow_that_shares_the_event_with_one_on_for_all_is_blocked() -> None:
    # La bienvenida esta prendida para todos y la segunda, probada en la cohorte, se pasa a todos.
    flows = [_native("bienvenida", WELCOME_ID, "prendido"), _native("bienvenida_ae", SECOND_ID, "cohorte")]
    blocks, _ = _codes([_prender("bienvenida_ae", SECOND_ID)], flows)
    assert BLOCK in blocks


def test_the_block_points_at_the_item_and_says_how_to_get_out() -> None:
    flows = [_native("bienvenida", WELCOME_ID, "prendido"), _native("bienvenida_ae", SECOND_ID, "cohorte")]
    result = check([_prender("bienvenida_ae", SECOND_ID)], in_world=world(*flows), catalog=native_catalog())
    [finding] = [f for f in result.blocks if f.code == BLOCK]
    assert finding.path == "/0"
    assert finding.kind == "ciclo" and finding.rule is None
    assert finding.alternative and "pausar" in finding.alternative.lower()


def test_a_declared_priority_does_not_lift_the_block_because_the_engine_does_not_honor_it() -> None:
    # D3: con el mismo evento el motor admite por flow_id y no mira prioridad.
    second = welcome(prioridad={"no_arranca_mientras": ["bienvenida"]})
    flows = [_native("bienvenida", WELCOME_ID, "prendido"),
             _native("bienvenida_ae", SECOND_ID, "cohorte", second)]
    blocks, _ = _codes([_prender("bienvenida_ae", SECOND_ID)], flows)
    assert BLOCK in blocks


def test_a_new_version_of_a_flow_on_for_all_with_the_event_of_another_on_for_all_is_blocked() -> None:
    # Las dos prendidas con eventos distintos no chocan... hasta que una version cambia de evento no se
    # puede (trigger_change_is_another_flow). El caso real: las dos ya estan prendidas (de antes de esta
    # regla) y se publica una version de una: el bloqueo dice que la propuesta deja el choque.
    flows = [_native("bienvenida", WELCOME_ID, "prendido"), _native("bienvenida_ae", SECOND_ID, "prendido")]
    draft = fd.as_draft(flows[1].versions[1])
    blocks, _ = _codes([_version("bienvenida_ae", SECOND_ID, draft)], flows)
    assert BLOCK in blocks


def test_turning_off_the_other_in_the_same_proposal_clears_the_block() -> None:
    flows = [_native("bienvenida", WELCOME_ID, "prendido"), _native("bienvenida_ae", SECOND_ID, "cohorte")]
    blocks, _ = _codes([_apagar("bienvenida", WELCOME_ID), _prender("bienvenida_ae", SECOND_ID)], flows)
    assert BLOCK not in blocks


def test_a_paused_or_off_other_flow_does_not_compete() -> None:
    # Pausado no abre caso (flujo_pausado sale antes del chequeo del evento); apagado ni se admite.
    for state in ("pausado", "apagado"):
        flows = [_native("bienvenida", WELCOME_ID, state), _native("bienvenida_ae", SECOND_ID, "cohorte")]
        blocks, _ = _codes([_prender("bienvenida_ae", SECOND_ID)], flows)
        assert BLOCK not in blocks, state


def test_the_block_also_stops_the_draft() -> None:
    # El agente se entera al guardar, no recien al validar.
    flows = [_native("bienvenida", WELCOME_ID, "prendido"), _native("bienvenida_ae", SECOND_ID, "cohorte")]
    blocks, _ = _codes([_prender("bienvenida_ae", SECOND_ID)], flows, phase="draft")
    assert BLOCK in blocks


# ----------------------------------------------------------------- en la cohorte: tambien bloqueo (D2)


def test_a_new_flow_in_the_cohort_with_the_event_of_one_on_for_all_is_blocked() -> None:
    # El caso del AE creando un flujo en Maribel al lado de uno que ya corre.
    flows = [_native("bienvenida", WELCOME_ID, "prendido")]
    result = check([new_item(welcome(), "bienvenida_ae")], actor="automation_expert",
                   in_world=world(*flows), catalog=native_catalog(), draft_base={})
    blocks = [f for f in result.blocks if f.code == BLOCK]
    assert len(blocks) == 1 and blocks[0].path == "/0/definicion/dispara"
    # La vieja advertencia no se repite para el mismo par.
    assert OLD_WARNING not in {f.code for f in result.warnings}


def test_two_flows_in_the_cohort_with_the_same_event_are_blocked() -> None:
    flows = [_native("bienvenida", WELCOME_ID, "cohorte")]
    result = check([new_item(welcome(), "bienvenida_ae")], actor="automation_expert",
                   in_world=world(*flows), catalog=native_catalog(), draft_base={})
    assert BLOCK in {f.code for f in result.blocks}


def test_back_to_the_cohort_next_to_one_on_for_all_is_blocked() -> None:
    flows = [_native("bienvenida", WELCOME_ID, "prendido"), _native("bienvenida_ae", SECOND_ID, "pausado")]
    blocks, _ = _codes([_prender("bienvenida_ae", SECOND_ID, a="cohorte")], flows)
    assert BLOCK in blocks


def test_turning_on_for_all_next_to_one_in_the_cohort_is_blocked() -> None:
    flows = [_native("bienvenida", WELCOME_ID, "cohorte"), _native("bienvenida_ae", SECOND_ID, "pausado")]
    blocks, _ = _codes([_prender("bienvenida_ae", SECOND_ID)], flows)
    assert BLOCK in blocks


def test_another_event_or_another_product_does_not_compete() -> None:
    other_event = _native("bienvenida", WELCOME_ID, "prendido")
    other_event_def = copy.deepcopy(other_event.versions[1])
    other_event_def["dispara"] = {"evento": "carrito"}
    flows = [WorldFlow(flow_id=WELCOME_ID, product_ref="att1", flow_key="bienvenida", state="prendido",
                       active_version=1, generation=1, versions={1: other_event_def}, native=True),
             _native("bienvenida_ae", SECOND_ID, "cohorte")]
    blocks, _ = _codes([_prender("bienvenida_ae", SECOND_ID)], flows)
    assert BLOCK not in blocks


def test_legacy_flows_keep_the_old_warning() -> None:
    # Dos carritos del legado con el mismo disparador: la advertencia de siempre, sin bloqueo.
    from test_flow_validator import _same_trigger

    codes = found(_same_trigger(False))
    assert OLD_WARNING in codes and BLOCK not in codes


def test_one_native_flow_alone_is_clean() -> None:
    flows = [_native("bienvenida_ae", SECOND_ID, "cohorte")]
    blocks, _ = _codes([_prender("bienvenida_ae", SECOND_ID)], flows)
    assert BLOCK not in blocks
    alone = check([new_item(welcome(), "bienvenida_ae")], actor="automation_expert", in_world=world(),
                  catalog=native_catalog(), draft_base={})
    assert not found(alone) & {BLOCK}


# ----------------------------------------------------------------- la simulacion de un nuevo


COUNTS = {"contract": "flow-engine-v2", "since": "2026-10-20T15:00:00Z", "until": "2026-10-27T15:00:00Z",
          "events": 3, "people": 3, "product_ref": "att1", "trigger": "compra"}


def test_the_new_flow_simulation_names_the_flows_that_share_its_event() -> None:
    item = new_item(welcome(), "bienvenida_ae")
    flows = FlowWorld([_native("bienvenida", WELCOME_ID, "prendido"),
                       _native("otra", "0000000b-0000-4000-8000-0000000b0003", "apagado")])
    built = build_new_flow_simulation(COUNTS, [item], world=flows)
    assert built["status"] == "built"
    assert built["summary"]["comparte_el_evento_con"] == [{"flujo": "att1/bienvenida", "estado": "prendido"}]


def test_the_new_flow_simulation_without_competitors_is_the_same_as_before() -> None:
    item = new_item(welcome(), "bienvenida_ae")
    before = build_new_flow_simulation(COUNTS, [item])
    assert build_new_flow_simulation(COUNTS, [item], world=FlowWorld([])) == before
    assert "comparte_el_evento_con" not in before["summary"]


def test_the_welcome_step_is_the_captured_utility_template() -> None:
    # Guarda contra un cambio de los helpers: la definicion de prueba es la nativa de siempre.
    assert welcome()["pasos"][0] == CONFIRMED_STEP


# ----------------------------------------------------------------- el registro es parte del evento (D-43.8)
#
# El dato: el formulario de registro de ATT1 (``att1-registro-prueba`` del manifiesto de la instancia, en el
# producto ``att1``, con ``evento = "prueba-lanzamiento"``) y su /ready del 2026-12-11 00:54Z con la v1.51.0
# (``own_forms_registration: confirma:1``). Los flujos vivos de ATT1 leidos en att1-db el 2026-12-11 (solo
# lectura): ``bienvenida`` (compra, nativo, prendido), ``pago_rechazado`` (pago_fallido, nativo, cohorte) y
# ``carrito`` (del legado); ningun flujo de intencion ni de registro todavia. La base separa por la clave: el
# formulario comercial no toma un flujo de registro y el envio de un registro prueba solo los flujos con
# ``dispara = {evento: intencion, registro: <esa clave>}`` (20261127500000, own-forms-v1 D-43.8). Hasta esta
# rama el validador comparaba solo ``dispara.evento``: dos clases con confirmacion a la vez, o una confirmacion
# junto a un primer contacto nativo, frenaban con same_event_native_flows. La simulacion ya separaba.

ATT1_EVENT = "prueba-lanzamiento"
OTHER_EVENT = "clase-15-01"
REGISTRATION_ID = "0000000b-0000-4000-8000-0000000b0010"
OTHER_REGISTRATION_ID = "0000000b-0000-4000-8000-0000000b0011"
FIRST_CONTACT_ID = "0000000b-0000-4000-8000-0000000b0012"


def _registration_runtime_instance():
    from test_flow_validator import INSTANCE

    from bridge.flow_validator import NativeRuntime

    runtime = NativeRuntime(engine_enabled=True, native_intent_enabled=True, native_silence_sweeper=True,
                            cart_touches=True, main_product="att1", native_registration=True)
    return dataclasses.replace(INSTANCE, runtime=runtime)


def _registration(event: str = ATT1_EVENT) -> dict[str, Any]:
    from test_own_forms_registration_confirmation import _confirmation

    return _confirmation(dispara={"evento": "intencion", "registro": event})


def _first_contact() -> dict[str, Any]:
    from test_own_forms_registration_confirmation import FIRST_CONTACT

    return copy.deepcopy(FIRST_CONTACT)


def _world_flow(key: str, flow_id: str, state: str, definition: dict[str, Any]) -> WorldFlow:
    written = {name: value for name, value in definition.items() if name not in ("esquema", "flujo", "producto",
                                                                                   "estado")}
    return WorldFlow(flow_id=flow_id, product_ref="att1", flow_key=key, state=state, active_version=1,
                     generation=1, versions={1: written}, native=True)


def _att1_live() -> list[WorldFlow]:
    """Los dos nativos vivos de ATT1 (compra y pago rechazado), que no comparten evento con nadie."""
    return [_native("bienvenida", WELCOME_ID, "prendido"),
            _native("pago_rechazado", SECOND_ID, "cohorte", {**welcome(), "dispara": {"evento": "pago_fallido"}})]


def _new_registration_codes(neighbours: list[WorldFlow], event: str = ATT1_EVENT) -> set[str]:
    findings = run_new(_registration(event), "confirmacion_registro", in_world=FlowWorld([*_att1_live(), *neighbours]),
                       instance=_registration_runtime_instance())
    return {finding.code for finding in findings}


@pytest.mark.parametrize("state", ["prendido", "cohorte"])
def test_two_registrations_to_different_events_live_together(state: str) -> None:
    # Dos clases con confirmacion a la vez: el envio de cada clase prueba solo los flujos con su clave.
    other = _world_flow("confirmacion_otra_clase", OTHER_REGISTRATION_ID, state, _registration(OTHER_EVENT))
    assert BLOCK not in _new_registration_codes([other])


@pytest.mark.parametrize("state", ["prendido", "cohorte"])
def test_two_registrations_to_the_same_event_still_block(state: str) -> None:
    # La misma clave: la base los prueba a los dos y a la persona le llega una sola confirmacion.
    other = _world_flow("confirmacion_bis", OTHER_REGISTRATION_ID, state, _registration(ATT1_EVENT))
    assert BLOCK in _new_registration_codes([other])


@pytest.mark.parametrize("state", ["prendido", "cohorte"])
def test_a_registration_lives_next_to_a_native_first_contact(state: str) -> None:
    # El formulario comercial no toma un flujo de registro: un primer contacto nativo no comparte el evento.
    first = _world_flow("primer_contacto", FIRST_CONTACT_ID, state, _first_contact())
    assert BLOCK not in _new_registration_codes([first])
    # Y al reves: un primer contacto nativo nuevo junto a la confirmacion prendida.
    registration = _world_flow("confirmacion_registro", REGISTRATION_ID, state, _registration())
    findings = run_new(_first_contact(), "primer_contacto", in_world=FlowWorld([*_att1_live(), registration]),
                       instance=_registration_runtime_instance())
    assert BLOCK not in {finding.code for finding in findings}


def test_two_native_first_contacts_still_block() -> None:
    # El caso de siempre (E-139) no cambia: dos de intencion sin registro, mismo evento.
    first = _world_flow("primer_contacto", FIRST_CONTACT_ID, "prendido", _first_contact())
    findings = run_new(_first_contact(), "primer_contacto_ae", in_world=FlowWorld([*_att1_live(), first]),
                       instance=_registration_runtime_instance())
    assert BLOCK in {finding.code for finding in findings}


def test_turning_on_a_registration_next_to_another_event_is_clean_and_next_to_the_same_is_blocked() -> None:
    # Un prender (sin definicion en el item) mira la definicion activa: la misma regla.
    mine = _world_flow("confirmacion_registro", REGISTRATION_ID, "cohorte", _registration())
    other = _world_flow("confirmacion_otra_clase", OTHER_REGISTRATION_ID, "prendido", _registration(OTHER_EVENT))
    same = _world_flow("confirmacion_bis", OTHER_REGISTRATION_ID, "prendido", _registration())
    item = _prender("confirmacion_registro", REGISTRATION_ID)
    instance = _registration_runtime_instance()
    for neighbour, blocked in ((other, False), (same, True)):
        result = check([item], in_world=FlowWorld([*_att1_live(), mine, neighbour]), catalog=native_catalog(),
                       instance=instance)
        assert (BLOCK in {f.code for f in result.blocks}) is blocked, neighbour.flow_key


def test_a_registration_is_not_the_same_trigger_as_the_legacy_first_contact() -> None:
    # El envio de un registro no planifica el primer contacto del legado (D-43.3): no es el mismo disparador.
    legacy = live("precheckout", legacy_kind="precheckout")
    assert _trigger_of_legacy_is_intencion(legacy)
    findings = run_new(_registration(), "confirmacion_registro", in_world=world(legacy),
                       instance=_registration_runtime_instance())
    assert OLD_WARNING not in {finding.code for finding in findings}


def _trigger_of_legacy_is_intencion(flow: WorldFlow) -> bool:
    definition = flow.active_definition
    return isinstance(definition, dict) and definition.get("dispara") == {"evento": "intencion"}


@pytest.mark.parametrize(("neighbour_definition", "state"), [
    (lambda: _registration(OTHER_EVENT), "prendido"),
    (lambda: _registration(ATT1_EVENT), "prendido"),
    (lambda: _registration(ATT1_EVENT), "cohorte"),
    (lambda: _registration(ATT1_EVENT), "pausado"),
    (_first_contact, "prendido"),
])
def test_the_validator_and_the_simulation_agree_on_who_shares_the_registration(neighbour_definition, state) -> None:
    # El mismo criterio en los dos: el validador frena exactamente cuando la simulacion nombra al otro flujo.
    from bridge.flow_change_simulation import build_new_uncounted_flow_simulation
    from bridge.flow_definition import parse_items

    neighbour = _world_flow("vecino", OTHER_REGISTRATION_ID, state, neighbour_definition())
    flows = FlowWorld([*_att1_live(), neighbour])
    blocked = BLOCK in {f.code for f in run_new(_registration(), "confirmacion_registro", in_world=flows,
                                                 instance=_registration_runtime_instance())}
    item = {"producto": "att1", "flujo": "confirmacion_registro", "tipo": "nuevo", "prender": "cohorte",
            "definicion": {k: v for k, v in _registration().items() if k not in ("esquema", "flujo", "producto",
                                                                                 "estado")}}
    built = build_new_uncounted_flow_simulation(parse_items([item]), world=flows)
    assert built["status"] == "built", built
    shared = [entry["flujo"] for entry in built["summary"].get("comparte_el_evento_con") or []]
    assert blocked is ("att1/vecino" in shared)


def test_the_unsupported_trigger_text_names_every_trigger_the_native_engine_starts() -> None:
    # La regla 14 con motor_nativo:disparador: el texto nombra todo lo que native_trigger_key acepta con los flags.
    from bridge.flow_engine import native_trigger_key
    from bridge.flow_validator import ENGINE_NOT_SUPPORTED_NATIVE_TRIGGER as spec

    flags = {"audience": True, "payment_slip": True, "keyword": True, "registration": True}
    shapes = {
        "la compra": {"evento": "compra"}, "el carrito": {"evento": "carrito"},
        "el pago rechazado": {"evento": "pago_fallido"}, "el formulario": {"evento": "intencion"},
        "el silencio": {"silencio": {"lo_ultimo": "agente"}},
        "el registro a un evento": {"evento": "intencion", "registro": ATT1_EVENT},
        "la ficha impresa": {"evento": "ficha_impresa"}, "una palabra clave": {"palabra_clave": "clase"},
    }
    for words, trigger in shapes.items():
        assert native_trigger_key({"dispara": trigger}, **flags) is not None, trigger
        assert words in spec.reason, words
    assert "una audiencia" in spec.reason and "{fecha|cada|manual: ...}" in spec.alternative
    for written in ("{evento: intencion, registro: <clave>}", "{evento: ficha_impresa}", "{palabra_clave: <clave>}"):
        assert written in spec.alternative, written
