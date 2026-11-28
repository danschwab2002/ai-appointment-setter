"""T6 (4.3 parte 3): el recordatorio antes del evento de un formulario de registro (20261128400000).

Lo que se prueba:

* el esquema: ``esperar: {evento: {antes}}`` (de 15m a 72h) y ``evento`` en un registro; la espera anclada al
  evento solo en un registro con ``evento``;
* la capacidad del motor nativo: con OWN_FORMS_REGISTRATION_REMINDER_ENABLED (y los flags del registro) la
  confirmacion con su recordatorio la ejecuta el nativo; sin el flag, ``recordatorio_registro``; la forma exacta
  (tres pasos, sin boton, sin la salida contesta) es la de la base;
* el validador del AE: publica el recordatorio solo con el runtime que lo corre;
* sin cambio con el flag apagado: el runtime de ``/ready`` es byte a byte el de hoy (sha256 de 1.44.0 fijado);
* el freno por salud de Meta (R2): con la salud sana o sin el flag, ninguna llamada nueva; frenando, la base
  difiere sin reservar intento;
* el cliente de la base, ``/ready``, la pagina de aprobacion y la simulacion.

Lo que la base hace de verdad (el momento, R1, R3, el freno) lo prueba
``tests/sql/followup_engine/validate_own_forms_registration_reminder.mjs`` (PGlite, la cadena entera).

Dato real: el envio del registro es el de #532 (``tests/fixtures/own_forms/att1_own_form_submission_shape_20261126.json``);
la lectura de la salud es la forma del ``estado.json`` de ``meta_salud.py`` (archivo nuestro, no un borde externo).
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from test_flow_engine_native_intent import FIRST_CONTACT
from test_own_forms_registration_confirmation import (
    EVENT,
    _client,
    _confirmation,
    _first_contact_app,
    _health,
    _ready,
    _RegistrationAuthority,
    _settings,
    att1_instance,  # noqa: F401 - el fixture
)

from bridge.flow_definition import check_definition, parse_event_anchor, touch_times
from bridge.flow_engine import (
    ENGINE_CAPABILITIES_NATIVE_REGISTRATION_REMINDER,
    is_registration_reminder,
    native_not_supported,
)
from bridge.flow_validator import NativeRuntime, runtime_runs_registration_reminder
from bridge.supabase import ReevaluationDecision, SupabaseError
from bridge.worker import DurableDispatcher

STEP = copy.deepcopy(FIRST_CONTACT["pasos"][1])
WHEN = {"el": "2026-12-10T20:00", "zona": "America/Mexico_City"}
# NativeRuntime(...).to_json() de origin/main (v1.44.0 + #540, 363e426c), sin el registro y con el registro y
# los toques siguientes: lo que publica /ready hoy en ATT1 y Maribel. Con el flag apagado no puede cambiar.
RUNTIME_OFF_SHA256 = "9ace678b2ee50c3b968d3263e4fd7b2be08da396db6758eb71130f4ecee86658"
RUNTIME_REGISTRATION_SHA256 = "1de221821e83e4dabeb64edb00b587264ddc7b5675297a1d1e230746a6769d70"


def _reminder(**changes: object) -> dict:
    flow = _confirmation(evento=dict(WHEN), pasos=[copy.deepcopy(STEP), {"esperar": {"evento": {"antes": "24h"}}},
                                                   {**copy.deepcopy(STEP), "variables": ["nombre"]}],
                         termina={"si": ["compra"], "vence": "21d"})
    flow.update(changes)
    return flow


# -- El esquema --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("value", "minutes"), [
    ({"evento": {"antes": "24h"}}, 1440),
    ({"evento": {"antes": "15m"}}, 15),
    ({"evento": {"antes": "72h"}}, 4320),
    ({"evento": {"antes": "3d"}}, 4320),
    ({"evento": {"antes": "10m"}}, None),
    ({"evento": {"antes": "73h"}}, None),
    ({"evento": {"antes": "24h", "a_las": "09:00"}}, None),
    ({"evento": "24h"}, None),
    ({"vencimiento": {"dias_antes": 0, "a_las": "09:00"}}, None),
    ("24h", None),
])
def test_the_event_anchor_has_one_shape(value: object, minutes: int | None) -> None:
    assert parse_event_anchor(value) == minutes


def _schema_codes(definition: dict) -> set[tuple[str, str]]:
    return {(finding.code, finding.path) for finding in check_definition(definition)}


def test_the_schema_takes_the_event_of_a_registration() -> None:
    codes = _schema_codes(_reminder())
    assert not {code for code, path in codes if path.startswith(("/evento", "/pasos/1"))}


@pytest.mark.parametrize("definition", [
    # evento en un primer contacto comercial: no hay registro.
    _reminder(dispara={"evento": "intencion"}),
    # La espera anclada al evento sin evento.
    {k: v for k, v in _reminder().items() if k != "evento"},
])
def test_the_event_wait_goes_only_in_a_registration_with_event(definition: dict) -> None:
    assert {path for code, path in _schema_codes(definition) if code == "invalid_value"} & {"/evento", "/pasos/1/esperar"}


def test_the_timeline_says_it_depends_on_the_event() -> None:
    assert touch_times(_reminder())[-1] == {"paso": 2, "sigue": "depende_del_evento"}


# -- La capacidad del motor nativo -------------------------------------------------------------------------


def test_without_the_flag_the_reminder_is_not_yet() -> None:
    codes = native_not_supported(_reminder(), registration=True)
    assert "engine_not_supported:recordatorio_registro" in codes
    # La confirmacion sola no cambia con el flag.
    assert native_not_supported(_confirmation(), registration=True) == ()
    assert native_not_supported(_confirmation(), registration=True, registration_reminder=True) == ()


def test_with_the_flag_the_reminder_runs_natively() -> None:
    assert is_registration_reminder(_reminder()) and not is_registration_reminder(_confirmation())
    assert native_not_supported(_reminder(), registration=True, registration_reminder=True) == ()
    assert ENGINE_CAPABILITIES_NATIVE_REGISTRATION_REMINDER.max_sends_per_path == 2
    # Sin los flags del registro, el disparador (como #532).
    assert "motor_nativo:disparador" in native_not_supported(_reminder(), registration_reminder=True)


@pytest.mark.parametrize("change", [
    {"termina": {"si": ["compra", "contesta"], "vence": "21d"}},
    {"pasos": [STEP, {"esperar": {"evento": {"antes": "24h"}}}, {**STEP, "boton": {"link": "checkout"}}]},
    {"pasos": [STEP, {"esperar": {"evento": {"antes": "24h"}}}, STEP, {"esperar": "1h"}, STEP]},
    {"pasos": [STEP, {"esperar": "1d"}, STEP]},
    {"pasos": [STEP]},
    {"pasos": [STEP, {"esperar": {"evento": {"antes": "24h"}}}, {**STEP, "etiquetar": "cliente"}]},
])
def test_what_the_reminder_still_cannot_do(change: dict) -> None:
    # La forma exacta del recordatorio (la de la base): cada una cae por la forma, no solo por otro tope.
    codes = native_not_supported(_reminder(**change), registration=True, registration_reminder=True)
    assert "engine_not_supported:recordatorio_registro" in codes, (change, codes)


def _runtime(*, reminder: bool, multitouch: bool = True, registration: bool = True) -> NativeRuntime:
    return NativeRuntime(engine_enabled=True, native_intent_enabled=True, native_silence_sweeper=True,
                         cart_touches=True, main_product="att1", native_registration=registration,
                         native_multitouch=multitouch, native_registration_reminder=reminder)


def test_the_ae_publishes_the_reminder_only_with_it_running() -> None:
    import test_flow_validator as tfv

    from bridge.flow_definition import InstanceView

    def findings(runtime: NativeRuntime) -> set[str]:
        instance = InstanceView("lancemos", "att1", frozenset({"att1"}), "America/Mexico_City", runtime=runtime)
        return {finding.code for finding in tfv.run_new(_reminder(), "confirmacion_registro",
                                                        actor="automation_expert", instance=instance)
                if finding.code.startswith(("motor_nativo:", "engine_not_supported:", "native_"))}

    assert findings(_runtime(reminder=False))
    # Sin los toques siguientes no corre (el recordatorio es un toque nativo siguiente).
    assert findings(_runtime(reminder=True, multitouch=False))
    assert findings(_runtime(reminder=True)) == set()


# -- Sin cambio con el flag apagado ------------------------------------------------------------------------


def _sha(runtime: NativeRuntime) -> str:
    return hashlib.sha256(json.dumps(runtime.to_json(), sort_keys=True).encode()).hexdigest()


def test_the_runtime_of_today_does_not_change() -> None:
    base = NativeRuntime(engine_enabled=True, native_intent_enabled=True, native_silence_sweeper=True,
                         cart_touches=True, main_product="att1")
    assert _sha(base) == RUNTIME_OFF_SHA256
    assert _sha(_runtime(reminder=False)) == RUNTIME_REGISTRATION_SHA256
    assert "native_registration_reminder_enabled" not in _runtime(reminder=False).to_json()
    assert _runtime(reminder=True).to_json()["native_registration_reminder_enabled"] is True
    assert runtime_runs_registration_reminder(_runtime(reminder=True))
    assert not runtime_runs_registration_reminder(_runtime(reminder=True, multitouch=False))
    assert not runtime_runs_registration_reminder(_runtime(reminder=True, registration=False))


def test_the_operator_accepts_the_runtime_with_the_reminder() -> None:
    from test_flow_change_operator_script import script as module

    from bridge.flow_change_operator import instance_from_input

    base = {"tenant_ref": "lancemos", "ally_ref": "att1", "products": ["att1"], "time_zone": "America/Mexico_City"}
    on = _runtime(reminder=True)
    assert instance_from_input({**base, "runtime": on.to_json()}).runtime == on
    assert module._runtime_ok(on.to_json())  # noqa: SLF001
    assert not module._runtime_ok({**on.to_json(), "native_registration_reminder_enabled": "si"})  # noqa: SLF001


# -- El freno por salud de Meta (R2) -----------------------------------------------------------------------

NOW = datetime(2026, 12, 9, 20, 0, tzinfo=UTC)


class _Base:
    def __init__(self, outcome: str = "diferido") -> None:
        self.outcome = outcome
        self.calls: list[dict] = []

    async def defer_registration_reminder_for_meta_health(self, **kwargs: object) -> str:
        self.calls.append(kwargs)
        return self.outcome


def _braked(reading: object, *, base: _Base, action_type: str = "no_reply_review", policy: str = "flujo:x",
            enabled: bool = True) -> ReevaluationDecision | None:
    fake = SimpleNamespace(_registration_reminder_health=(lambda: reading) if enabled else None,
                           _supabase=base, _worker_id="w1")
    action = SimpleNamespace(action_id="a1", action_type=action_type, policy_key=policy, lease_generation=4)
    decision = ReevaluationDecision(action_id="a1", decision="execute", reason_code="eligible_for_execution",
                                    case_version=3, sequence_revision=2)
    return asyncio.run(DurableDispatcher._registration_reminder_braked(  # noqa: SLF001
        fake, action=action, decision=decision, now=NOW.isoformat()))  # type: ignore[arg-type]


def _reading(**changes: object) -> dict:
    return {"calidad": "GREEN", "leido_en": (NOW - timedelta(hours=2)).isoformat(), **changes}


def test_a_healthy_number_makes_no_new_call() -> None:
    base = _Base()
    assert _braked(_reading(), base=base) is None
    assert _braked({"calidad": "RED"}, base=base, enabled=False) is None
    assert _braked({"calidad": "RED"}, base=base, action_type="first_contact_review") is None
    assert _braked({"calidad": "RED"}, base=base, policy="att1-carrito") is None
    assert base.calls == []


@pytest.mark.parametrize(("outcome", "decision", "reason"), [
    ("diferido", "defer", "registration_reminder_meta_health"),
    ("tarde", "cancel", "flow_engine_native_registration_reminder_late"),
])
def test_a_brake_defers_or_closes_without_reserving(outcome: str, decision: str, reason: str) -> None:
    base = _Base(outcome)
    got = _braked(_reading(calidad="RED"), base=base)
    assert got is not None and (got.decision, got.reason_code) == (decision, reason)
    [call] = base.calls
    assert call == {"action_id": "a1", "worker_id": "w1", "lease_generation": 4, "now": NOW.isoformat(),
                    "brake": "meta_salud:red"}


def test_a_base_that_does_not_answer_holds_the_reminder_without_reserving() -> None:
    class _Down(_Base):
        async def defer_registration_reminder_for_meta_health(self, **kwargs: object) -> str:
            self.calls.append(kwargs)
            raise SupabaseError("registration_reminder_meta_health_failed: HTTP 404")

    got = _braked(_reading(calidad="RED"), base=_Down())
    assert got is not None and (got.decision, got.reason_code) == ("defer", "registration_reminder_meta_health_unavailable")


def test_without_a_reading_it_brakes_and_another_action_goes_on() -> None:
    base = _Base("no_es_recordatorio")
    assert _braked(None, base=base) is None
    assert base.calls[0]["brake"] == "meta_salud:sin_lectura"


def test_the_client_sends_the_fence_and_reads_the_outcome() -> None:
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"path": request.url.path, "body": json.loads(request.content)})
        return httpx.Response(200, json=[{"outcome": "diferido", "due_at": "2026-12-09T21:00:00Z"}])

    got = asyncio.run(_client(handler).defer_registration_reminder_for_meta_health(
        action_id="a1", worker_id="w1", lease_generation=4, now=NOW.isoformat(), brake="meta_salud:red"))
    assert got == "diferido"
    assert seen == [{"path": "/rest/v1/rpc/defer_registration_reminder_for_meta_health_v1",
                     "body": {"p_action_id": "a1", "p_worker_id": "w1", "p_lease_generation": 4,
                              "p_now": NOW.isoformat(), "p_brake": "meta_salud:red"}}]

    def odd(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{"outcome": "otra"}])

    with pytest.raises(SupabaseError):
        asyncio.run(_client(odd).defer_registration_reminder_for_meta_health(
            action_id="a1", worker_id="w1", lease_generation=4, now=NOW.isoformat(), brake="meta_salud:red"))


# -- /ready ------------------------------------------------------------------------------------------------


def _fresh() -> dict:
    return {"calidad": "GREEN", "leido_en": datetime.now(UTC).isoformat()}


def test_ready_without_the_flag_says_nothing_new(att1_instance: Path, tmp_path: Path) -> None:  # noqa: F811
    from dataclasses import replace

    settings = _settings(att1_instance, health=_health(tmp_path, _fresh()))
    off = _ready(_first_contact_app(settings, _RegistrationAuthority()))
    assert "own_forms_registration_reminder" not in json.dumps(off)
    assert "native_registration_reminder_enabled" not in off["flow_change_runtime"]
    # Prendido sin los toques siguientes: inerte, y el runtime sigue sin la clave.
    inert = _ready(_first_contact_app(replace(settings, own_forms_registration_reminder_enabled=True),
                                      _RegistrationAuthority()))
    assert '"own_forms_registration_reminder": "inerte:FLOW_ENGINE_NATIVE_MULTITOUCH_ENABLED"' in json.dumps(inert)
    assert "native_registration_reminder_enabled" not in inert["flow_change_runtime"]


def test_the_dispatcher_reads_the_health_only_with_the_reminder_running(
        att1_instance: Path, tmp_path: Path) -> None:  # noqa: F811
    from dataclasses import replace

    settings = _settings(att1_instance, health=_health(tmp_path, _fresh()))
    off = _first_contact_app(settings, _RegistrationAuthority())
    inert = _first_contact_app(replace(settings, own_forms_registration_reminder_enabled=True), _RegistrationAuthority())
    on = _first_contact_app(replace(settings, own_forms_registration_reminder_enabled=True,
                                    flow_engine_native_multitouch_enabled=True), _RegistrationAuthority())
    assert off.state.durable_dispatcher._registration_reminder_health is None  # type: ignore[attr-defined]  # noqa: SLF001
    assert inert.state.durable_dispatcher._registration_reminder_health is None  # type: ignore[attr-defined]  # noqa: SLF001
    assert on.state.durable_dispatcher._registration_reminder_health() is not None  # type: ignore[attr-defined]  # noqa: SLF001


def test_ready_with_everything_says_it_reminds(att1_instance: Path, tmp_path: Path) -> None:  # noqa: F811
    from dataclasses import replace

    settings = replace(_settings(att1_instance, health=_health(tmp_path, _fresh())),
                       own_forms_registration_reminder_enabled=True, flow_engine_native_multitouch_enabled=True)
    ready = _ready(_first_contact_app(settings, _RegistrationAuthority()))
    assert '"own_forms_registration_reminder": "recuerda"' in json.dumps(ready)
    assert json.loads(ready["flow_change_runtime"])["native_registration_reminder_enabled"] is True
    no_health = replace(settings, own_forms_registration_meta_health_path=None)
    assert '"own_forms_registration_reminder": "recuerda:sin_salud"' in json.dumps(
        _ready(_first_contact_app(no_health, _RegistrationAuthority())))


# -- La pagina de aprobacion y la simulacion ---------------------------------------------------------------


def test_the_simulation_and_the_page_say_before_the_event() -> None:
    from bridge.flow_approval import _native_touches_lines  # noqa: PLC2701
    from bridge.flow_change_simulation import native_touches

    touches = native_touches(_reminder(), 10)
    assert touches is not None and touches[1]["espera_evento"] == {"antes": "24h"}
    assert "24 horas antes del evento" in _native_touches_lines(touches)
