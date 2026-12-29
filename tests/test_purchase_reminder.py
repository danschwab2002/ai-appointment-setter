"""El recordatorio despues del mensaje de la compra (DAN-272, FLOW_ENGINE_PURCHASE_REMINDER_ENABLED).

Con el flag apagado todo sigue como antes: un solo envio, un segundo toque que no sale y ninguna clave nueva.
La base (dos envios, frenos y una sola vez) la mide ``validate_flow_engine_purchase_reminder.mjs``.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

import test_flow_validator as tfv
from bridge.app import Settings, _validate_purchase_reminder
from bridge.flow_definition import InstanceView
from bridge.flow_engine import native_not_supported
from bridge.flow_validator import NativeRuntime
from bridge.worker import NATIVE_PURCHASE_REMINDER_DISABLED
from test_e483_native_multitouch import SEND, _cart, _following
from test_flow_engine_native_dispatch import (
    _NativeAuthority,
    _NativeChatwoot,
    _dispatcher,
    _run,
    _templates,
)

TWO = [SEND, {"esperar": "48h"}, SEND]


def _purchase(**changes: Any) -> dict[str, Any]:
    return _cart(**{"dispara": {"evento": "compra"}, "entra": {"permiso": "compra", "contesto_a": []},
                    "pasos": TWO, **changes})


def test_off_the_purchase_stays_one_send() -> None:
    assert "engine_not_supported:demasiados_envios" in native_not_supported(_purchase())


def test_on_the_purchase_admits_exactly_one_reminder() -> None:
    assert native_not_supported(_purchase(), purchase_reminder=True) == ()
    three = _purchase(pasos=[*TWO, {"esperar": "1h"}, SEND])
    assert "engine_not_supported:demasiados_envios" in native_not_supported(three, purchase_reminder=True)


@pytest.mark.parametrize(("change", "code"), [
    ({"termina": {"si": ["compra"], "vence": "4d"}}, "engine_not_supported:varios_envios_sin_contesta"),
    ({"pasos": [SEND, SEND]}, "engine_not_supported:espera_entre_envios"),
    ({"pasos": [SEND, {"esperar": "1h"}, SEND, {"esperar": "1h"}]}, "engine_not_supported:espera_despues_del_envio"),
    ({"pasos": [SEND, {"esperar": "1h"}, {**SEND, "boton": {"link": "checkout"}}]},
     "engine_not_supported:boton_despues_del_primer_envio"),
])
def test_on_what_a_reminder_still_cannot_do(change: dict[str, Any], code: str) -> None:
    assert code in native_not_supported(_purchase(**change), purchase_reminder=True)


def test_the_flag_changes_nothing_in_a_one_send_welcome_or_in_a_cart() -> None:
    welcome = _purchase(pasos=[SEND], termina={"si": ["compra", "contesta"], "vence": "4d"})
    assert native_not_supported(welcome, purchase_reminder=True) == native_not_supported(welcome)
    assert native_not_supported(_cart(), purchase_reminder=True) == native_not_supported(_cart())


def _runtime(**flags: bool) -> NativeRuntime:
    return NativeRuntime(engine_enabled=True, native_intent_enabled=True, native_silence_sweeper=True,
                         cart_touches=True, main_product="att1", **flags)


def test_the_runtime_only_publishes_the_key_when_on() -> None:
    assert "native_purchase_reminder_enabled" not in _runtime().to_json()
    assert _runtime(native_purchase_reminder=True).to_json()["native_purchase_reminder_enabled"] is True


def _findings(**flags: bool) -> set[str]:
    definition = tfv._three_touch_form()
    definition.update({"dispara": {"evento": "compra"}, "entra": {"permiso": "compra", "contesto_a": []},
                       "pasos": definition["pasos"][:3]})
    definition["pasos"][-1].pop("boton", None)
    definition["pasos"][0].pop("boton", None)
    instance = InstanceView("lancemos", "att1", frozenset({"att1"}), "America/Mexico_City",
                            runtime=_runtime(**flags))
    found = tfv.run_new(definition, "bienvenida", actor="automation_expert", instance=instance)
    return {finding.code for finding in found}


def test_the_validator_applies_rule_17_without_the_flag_and_lifts_only_the_second_send_with_it() -> None:
    off = _findings()
    on = _findings(native_purchase_reminder=True)
    assert "purchase_permission_requires_single_utility_send" in off
    assert "purchase_permission_requires_single_utility_send" not in on
    assert "native_multitouch_not_running" in off and "native_multitouch_not_running" not in on


def _purchase_following(authority: _NativeAuthority) -> _NativeAuthority:
    authority = _following(authority)
    authority.step = replace(authority.step, entry_permission="compra")
    return authority


@pytest.mark.parametrize("multitouch", [False, True])
def test_without_the_flag_the_reminder_closes_and_sends_nothing(tmp_path: Path, multitouch: bool) -> None:
    authority = _purchase_following(_NativeAuthority())
    chatwoot = _NativeChatwoot()
    dispatcher = _dispatcher(authority, chatwoot, tmp_path)
    dispatcher._native_multitouch_enabled = multitouch

    _run(dispatcher)

    assert _templates(chatwoot) == []
    [closed] = authority.finalizations
    assert closed["reason_code"] == NATIVE_PURCHASE_REMINDER_DISABLED
    assert closed["next_attempt_at"] is None


@pytest.mark.parametrize(("pause", "engine", "error"), [
    (True, True, "incompatible"), (False, False, "requires"),
])
def test_the_bridge_does_not_start_with_a_combination_that_would_hide_the_reminder(
    pause: bool, engine: bool, error: str,
) -> None:
    class Flags:
        flow_engine_purchase_reminder_enabled = True
        flow_engine_enabled = engine
        dispatcher_enabled = True
        purchase_agent_pause_after_native_welcome_enabled = pause

    with pytest.raises(ValueError, match=error):
        _validate_purchase_reminder(Flags())  # type: ignore[arg-type]


def test_the_setting_is_off_by_default() -> None:
    assert Settings.__dataclass_fields__["flow_engine_purchase_reminder_enabled"].default is False
