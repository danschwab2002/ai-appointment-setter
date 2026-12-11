"""La guia del AE dice la verdad sobre el registro a un evento como disparador.

Hasta la v1.51.0, `crear-un-flujo` le decia al Automation Expert que «otro momento (un reembolso, un registro) no
dispara nada» y ponia «cuando alguien se registra a un webinar» como ejemplo de lo que no se puede. Desde la 4.3
(20261127500000) el motor nativo confirma un registro (`dispara: {evento: intencion, registro: <clave>}`) con los
cuatro flags del registro, y desde T6 (20261128400000) manda un recordatorio antes del evento con su flag; el
evento libre (P7, #554, v1.49.0) deja que la landing ponga la clave. ATT1 los tiene prendidos (su /ready del
2026-12-11 00:54Z, v1.51.0: `own_forms_registration: confirma:1`, `own_forms_registration_reminder: recuerda`).

Lo que fija: la guia ya no niega el registro, nombra los flags que el codigo exige (leidos del codigo, no
copiados), y las formas que escribe son las que el motor nativo acepta con los flags y frena sin ellos. Tambien
fija lo que la guia dice del choque entre flujos: el validador separa los registros por la clave del evento
(own-forms-v1 D-43.8, como la base y la simulacion), asi que dos clases conviven y un registro convive con el
primer contacto; dos registros a la misma clave siguen frenando. Si el validador cambia, este test falla y obliga a
corregir la guia.
"""

from __future__ import annotations

import copy
import re
from pathlib import Path

from test_own_forms_registration_confirmation import FIRST_CONTACT, _confirmation, _registration_world_flow

from bridge.flow_definition import EVENT_ANCHOR_MAX_MINUTES, EVENT_ANCHOR_MIN_MINUTES, REGISTRATION_EVENT, FlowWorld
from bridge.flow_engine import native_not_supported
from bridge.flow_validator import NativeRuntime
from bridge.own_forms import REGISTRATION_FLOW_FLAGS

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "profiles" / "automation-expert"
CREATE = PROFILE / "skills" / "flujos" / "crear-un-flujo" / "SKILL.md"
REMINDER_FLAGS = ("OWN_FORMS_REGISTRATION_REMINDER_ENABLED", "FLOW_ENGINE_NATIVE_MULTITOUCH_ENABLED")


def _guide() -> str:
    return CREATE.read_text(encoding="utf-8")


def _how() -> str:
    return _guide().split("## Qué hace hoy y cómo se escribe", 1)[1]


def _line(text: str, marker: str) -> str:
    return next(line for line in text.splitlines() if marker in line)


def test_no_guide_and_not_the_soul_say_that_a_registration_triggers_nothing() -> None:
    texts = [path.read_text(encoding="utf-8") for path in (PROFILE / "skills").rglob("SKILL.md")]
    texts.append((PROFILE / "SOUL.md").read_text(encoding="utf-8"))
    for stale in ("un reembolso, un registro) no dispara nada", "se registra a un webinar o pide un reembolso"):
        assert not any(stale in text for text in texts), stale


def test_the_create_guide_counts_the_registration_among_the_moments() -> None:
    text = _guide()
    assert "el registro a un evento" in _line(text, "2. **Qué lo dispara.**")
    assert "cada uno si la cuenta lo tiene prendido" in _line(text, "2. **Qué lo dispara.**")
    assert "con el registro, a quien se anotó" in _line(text, "3. **A quién le llega.**")
    other = _line(text, "**Otro momento que lo dispare**")
    assert "el registro a un evento sí" in other and "si la cuenta lo tiene prendido" in other
    assert "### El registro a un evento" in text


def test_the_registration_line_names_the_flags_the_code_asks_for() -> None:
    line = _line(_how(), "- **el registro a un evento**")
    for flag in REGISTRATION_FLOW_FLAGS:
        assert f"`{flag}`" in line, flag
    assert "`dispara: {evento: intencion, registro: <clave del evento>}`" in line
    assert "`entra: {permiso: formulario}`" in line and "`termina: {si: [compra]}`" in line
    assert "`repeticion: {una_por: persona, otra_despues_de: nunca}`" in line
    reminder = _line(_how(), "- **el recordatorio antes del evento**")
    for flag in REMINDER_FLAGS:
        assert f"`{flag}`" in reminder, flag
    for needed in ("`motor_nativo:disparador`", "`engine_not_supported:recordatorio_registro`",
                   "sin inventar cuándo se prende", "la confirmación sola", "`same_event_native_flows`"):
        assert needed in reminder, needed


def test_the_bounds_the_guide_says_are_the_bounds_of_the_code() -> None:
    how = _how()
    assert (EVENT_ANCHOR_MIN_MINUTES, EVENT_ANCHOR_MAX_MINUTES) == (15, 72 * 60)
    assert "(`antes` de 15m a 72h)" in how
    assert "de 3 a 40 entre minúsculas, números y guiones" in how
    for key, fits in (("abc", True), ("clase-15-01", True), ("a" * 40, True), ("ab", False), ("a" * 41, False),
                      ("Clase-15", False), ("-clase", False)):
        assert (REGISTRATION_EVENT.fullmatch(key) is not None) is fits, key


def _guide_confirmation() -> dict:
    """La confirmacion como la escribe la guia: un paso, permiso formulario, solo la compra, una vez por persona."""
    flow = _confirmation(dispara={"evento": "intencion", "registro": "clase-15-01"})
    flow["entra"] = {"permiso": "formulario", "contesto_a": []}
    flow["termina"] = {**flow.get("termina", {}), "si": ["compra"]}
    return flow


def _guide_reminder() -> dict:
    flow = _guide_confirmation()
    send = copy.deepcopy(FIRST_CONTACT["pasos"][1])
    flow.update({"evento": {"el": "2026-12-20T20:00", "zona": "America/Mexico_City"},
                 "pasos": [send, {"esperar": {"evento": {"antes": "24h"}}}, copy.deepcopy(send)],
                 "termina": {"si": ["compra"], "vence": "21d"}})
    return flow


def test_the_shapes_the_guide_writes_run_only_with_their_flags() -> None:
    confirmation = _guide_confirmation()
    assert native_not_supported(confirmation, registration=True) == ()
    assert "motor_nativo:disparador" in native_not_supported(confirmation)
    reminder = _guide_reminder()
    assert native_not_supported(reminder, registration=True, registration_reminder=True) == ()
    assert "engine_not_supported:recordatorio_registro" in native_not_supported(reminder, registration=True)
    # Contestar no corta el recordatorio: con contesta en termina.si, la forma no es la que el motor ejecuta.
    replied = {**reminder, "termina": {"si": ["compra", "contesta"], "vence": "21d"}}
    assert "engine_not_supported:recordatorio_registro" in native_not_supported(
        replied, registration=True, registration_reminder=True)


def test_what_the_guide_says_about_other_registrations_is_what_the_validator_does() -> None:
    """Dos registros a eventos distintos, o un registro y el primer contacto, conviven; a la misma clave, frenan.

    Hasta el fix de _native_event el validador comparaba solo ``dispara.evento`` y la guia lo declaraba como
    limite. Ahora separa por la clave (D-43.8), como la base y la simulacion.
    """
    import test_flow_validator as tfv

    from bridge.flow_definition import InstanceView, WorldFlow

    runtime = NativeRuntime(engine_enabled=True, native_intent_enabled=True, native_silence_sweeper=True,
                            cart_touches=True, main_product="att1", native_registration=True)
    instance = InstanceView("lancemos", "att1", frozenset({"att1"}), "America/Mexico_City", runtime=runtime)
    first_contact = {key: value for key, value in FIRST_CONTACT.items()
                     if key not in ("esquema", "flujo", "producto", "estado")}
    neighbours = {
        "otro evento": (_registration_world_flow(flow_key="registro_otra_clase", event="clase-30-11"), False),
        "primer contacto": (WorldFlow(flow_id="00000000-0000-4000-8000-00000000d499", product_ref="att1",
                                      flow_key="primer_contacto", state="prendido", active_version=1,
                                      versions={1: first_contact}, native=True), False),
        "mismo evento": (_registration_world_flow(flow_key="registro_misma_clase"), True),
    }
    for name, (neighbour, blocked) in neighbours.items():
        world = FlowWorld(flows=(*tfv.world().flows, neighbour))
        findings = tfv.run_new(_confirmation(), "confirmacion_registro", actor="automation_expert",
                               instance=instance, in_world=world)
        assert ("same_event_native_flows" in {finding.code for finding in findings}) is blocked, name
    how = _how()
    assert "otro flujo de registro (aunque sea de otro evento)" not in how
    reminder = _line(how, "- **el recordatorio antes del evento**")
    for said in ("dos clases con su confirmación conviven", "un registro convive con el primer contacto",
                 "Dos flujos de registro al mismo evento (la misma clave)", "`same_event_native_flows`"):
        assert said in reminder, said
