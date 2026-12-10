"""E-681 (G1-21): la vuelta al agente de una derivacion que nadie del equipo atiende.

Bordes:

* Chatwoot: la misma captura de ATT1 que usa E-309
  (``chatwoot_conversation_inbox_11_conv_50_opt_out_paused_20261017.json``,
  cuenta 2, inbox 11, anonimizada), cortada en un momento. En la captura el
  equipo contesto (3037) antes de que la persona volviera a escribir; el caso de
  la persona que escribe despues de la derivacion y nadie le contesta se arma
  sumando al prefijo real un entrante sintetico con la forma del 2836 (id 2900,
  una hora despues de la derivacion).
* La base: ``mark_human_handoff_attended`` y ``resume_paused_conversation``
  devuelven las formas que ya parsea ``bridge.supabase``
  (``HumanHandoffAttendance``, ``ConversationResumeResult``); la base no
  cambia, asi que no hay fixture nuevo de la base.
* Slack: como en E-309, la tarjeta se valida con ``render_message``.
"""

from __future__ import annotations

import asyncio
import copy
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_handoff_wait_alerts import (
    BASE_URL,
    CONV_50,
    HANDOFF_AT,
    HANDOFF_ID,
    _handoff,
    _Producer,
    _until,
)

from bridge import app as app_module
from bridge.chatwoot import ChatwootClient, StalledChatwootConversation
from bridge.handoff_wait_alerts import (
    DEFAULT_RETURN_AFTER_HOURS,
    RETURN_NOTE,
    RETURN_NOTE_TTL_SECONDS,
    HandoffReturnToAgent,
    HandoffWaitAlertSweeper,
    UnattendedHandoff,
    WaitAlert,
    evaluate_return_to_agent,
)
from bridge.purchase_agent_pause import PURCHASE_PAUSE_NOTE_MARKER_PREFIX
from bridge.supabase import ConversationResumeResult, HumanHandoffAttendance, SupabaseError
from slack_correlation.catalog import EVENT_TEMPLATES, render_message

TWELVE_HOURS = 12 * 3600
LEAD_WROTE_AT = HANDOFF_AT + 3600
DUE = HANDOFF_AT + TWELVE_HOURS


def _lead_wrote_after_the_handoff(**overrides: object) -> tuple[dict, list[dict]]:
    """La 50 hasta la derivacion (2839) y un mensaje de la persona una hora despues."""
    details, messages = _until(2839, **overrides)
    original = next(m for m in CONV_50["messages"] if m["id"] == 2836)
    inbound = copy.deepcopy(original)
    inbound.update({"id": 2900, "created_at": LEAD_WROTE_AT})
    return details, [*messages, inbound]


def _decide(details: dict, messages: list[dict], *, now: int, handoff=None):
    return evaluate_return_to_agent(
        details,
        messages,
        handoff=handoff or _handoff(),
        expected_inbox_id=11,
        now_epoch=now,
        return_after_seconds=TWELVE_HOURS,
    )


# ── el criterio ────────────────────────────────────────────────────────────


def test_it_returns_only_after_the_threshold() -> None:
    details, messages = _lead_wrote_after_the_handoff()
    assert _decide(details, messages, now=DUE - 1) == (None, "return_not_due")
    assert _decide(details, messages, now=DUE) == (2900, None)


def test_it_never_returns_if_the_team_wrote_after_the_handoff() -> None:
    # 3037: el equipo contesto el lunes; 3107, la persona escribio despues.
    details, messages = _until(3107)
    assert _decide(details, messages, now=1791827336 + 3600) == (None, "team_replied")


def test_it_needs_a_message_from_the_person_after_the_handoff() -> None:
    # Hasta 2839 lo ultimo publico es 2836, de antes de derivar.
    details, messages = _until(2839)
    assert _decide(details, messages, now=DUE) == (None, "no_unanswered_inbound")
    # Si lo ultimo es del agente (el aviso de la derivacion), tampoco.
    details, messages = _lead_wrote_after_the_handoff()
    agent = {**messages[-1], "id": 2901, "message_type": 1, "sender": {"type": "agent_bot"}}
    assert _decide(details, [*messages, agent], now=DUE) == (None, "no_unanswered_inbound")


def test_it_needs_the_24_hour_window_open_with_a_margin() -> None:
    details, messages = _lead_wrote_after_the_handoff()
    closes = LEAD_WROTE_AT + 86_400
    assert _decide(details, messages, now=closes - 15 * 60) == (2900, None)
    assert _decide(details, messages, now=closes - 15 * 60 + 1) == (None, "window_closed")


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"status": "resolved"}, "conversation_not_open"),
        ({"labels": ["automation_paused", "automation_opted_out"]}, "contact_opted_out"),
        ({"meta": {"assignee": {"id": 7, "type": "user"}}}, "assigned_to_person"),
    ],
)
def test_closed_opted_out_or_assigned_conversations_stay_with_the_team(
    overrides: dict, reason: str
) -> None:
    details, messages = _lead_wrote_after_the_handoff(**overrides)
    assert _decide(details, messages, now=DUE) == (None, reason)


def test_a_purchase_keeps_the_conversation_with_the_team() -> None:
    details, messages = _lead_wrote_after_the_handoff()
    note = {**messages[-1], "id": 2899, "private": True, "message_type": 1,
            "sender": {"type": "agent_bot"},
            "content": f"{PURCHASE_PAUSE_NOTE_MARKER_PREFIX}x] compro"}
    assert _decide(details, [*messages[:-1], note, messages[-1]], now=DUE) == (
        None,
        "purchase_pause",
    )


def test_an_impossible_threshold_is_rejected() -> None:
    details, messages = _lead_wrote_after_the_handoff()
    with pytest.raises(ValueError):
        evaluate_return_to_agent(details, messages, handoff=_handoff(), expected_inbox_id=11,
                                 now_epoch=DUE, return_after_seconds=86_400)


# ── la tarjeta ─────────────────────────────────────────────────────────────


def test_the_catalog_knows_hnd_013_and_the_card_has_no_person_data() -> None:
    assert EVENT_TEMPLATES["HND-013"].severity == "p3"
    alert = WaitAlert(
        kind="returned_to_agent",
        conversation_id=50,
        cycle_key=f"returned:{HANDOFF_ID}",
        reason_code="policy_requires_human",
        waiting_since_epoch=HANDOFF_AT,
        waited_hours=12,
    )
    command = alert.command(account_id=2, inbox_id=11)
    assert command.event_code == "HND-013"
    rendered = render_message(command, tenant_label="ATT1", conversation_base_url=BASE_URL)
    assert rendered["text"] == "[p3] La conversación volvió al agente · ATT1"
    body = rendered["blocks"][1]["text"]["text"]
    for phrase in ("*#50*", "*12 h*", "la retomó el agente", "la política manda el caso a una persona"):
        assert phrase in body
    assert rendered["blocks"][-1]["elements"][0]["url"] == f"{BASE_URL}/50"


# ── el barredor con la vuelta ──────────────────────────────────────────────


@dataclass
class _Chatwoot:
    entries: dict[int, tuple[dict, list[dict]]]
    cleared: list[int] = field(default_factory=list)
    pending: list[int] = field(default_factory=list)
    clear_error: Exception | None = None

    async def list_recent_conversations_with_messages(self, **kwargs):
        return [{"conversation": details} for details, _ in self.entries.values()]

    async def get_conversation_with_messages(self, *, conversation_id, expected_inbox_id):
        details, messages = self.entries[conversation_id]
        return {"conversation": details, "messages": messages}

    async def clear_conversation_label(self, *, conversation_id, label):
        assert label == "automation_paused"
        if self.clear_error is not None:
            raise self.clear_error
        self.cleared.append(conversation_id)
        return True

    async def pending_inbound_turn(self, *, conversation_id, expected_inbox_id,
                                   allow_any_scoped_sender, now_epoch):
        self.pending.append(conversation_id)
        return StalledChatwootConversation(
            delivery_id=f"stalled-chatwoot:{conversation_id}:2900",
            payload={"id": 2900, "_stalled_monitor": {"version": 1}},
        )


@dataclass
class _Supabase:
    handoffs: list[UnattendedHandoff]
    mark_outcome: str = "attended"
    resume_outcome: str = "resumed"
    resume_error: Exception | None = None
    marks: list[dict] = field(default_factory=list)
    resumes: list[dict] = field(default_factory=list)

    async def list_unattended_human_handoffs(self, **kwargs):
        return self.handoffs

    async def mark_human_handoff_attended(self, **kwargs):
        self.marks.append(kwargs)
        return HumanHandoffAttendance(
            outcome=self.mark_outcome,
            attended_count=1 if self.mark_outcome == "attended" else 0,
            commercial_case_id="case-1",
        )

    async def resume_paused_conversation(self, **kwargs):
        self.resumes.append(kwargs)
        if self.resume_error is not None:
            raise self.resume_error
        return ConversationResumeResult(
            outcome=self.resume_outcome,
            conversation_id="conv-1",
            commercial_case_id="case-1",
            resume_event_id="event-1" if self.resume_outcome == "resumed" else None,
        )


def _setup(now: int, **supabase_kw: Any):
    chatwoot = _Chatwoot(entries={50: _lead_wrote_after_the_handoff()})
    supabase = _Supabase(handoffs=[_handoff()], **supabase_kw)
    producer = _Producer()
    admitted: list[tuple[str, dict]] = []
    clock = {"now": float(now)}

    def admit_turn(delivery_id: str, payload: dict) -> bool:
        admitted.append((delivery_id, payload))
        return True

    returner = HandoffReturnToAgent(
        chatwoot=chatwoot,
        supabase=supabase,
        admit_turn=admit_turn,
        inbox_id=11,
        max_resumes=3,
        clock=lambda: clock["now"],
    )
    sweeper = HandoffWaitAlertSweeper(
        chatwoot=chatwoot,
        supabase=supabase,
        producer=producer,
        account_id=2,
        inbox_id=11,
        clock=lambda: clock["now"],
        returner=returner,
    )
    return sweeper, returner, chatwoot, supabase, producer, admitted, clock


def test_the_sweeper_returns_the_conversation_to_the_agent() -> None:
    sweeper, returner, chatwoot, supabase, producer, admitted, clock = _setup(DUE)
    counts = asyncio.run(sweeper.run_once())

    assert counts["return_returned"] == 1
    assert counts["turn_admitted"] == 1
    assert counts["admitted_returned_to_agent"] == 1
    # El camino de siempre: la atencion, la reanudacion con su clave y la etiqueta.
    assert supabase.marks == [{
        "external_conversation_id": 50,
        "attended_at": datetime.fromtimestamp(DUE, UTC).isoformat(),
    }]
    assert supabase.resumes == [{
        "external_conversation_id": 50,
        "command_key": f"handoff-return:{HANDOFF_ID}",
        "reason_code": "inbound_after_quiet_period",
        "quiet_seconds": TWELVE_HOURS,
        "max_resumes": 3,
    }]
    assert chatwoot.cleared == [50]
    # El turno pendiente, con la identidad del monitor de trabadas.
    assert admitted == [("stalled-chatwoot:50:2900", {"id": 2900, "_stalled_monitor": {"version": 1}})]
    # El aviso de que volvio, no el de la espera.
    assert [c.event_code for c in producer.commands] == ["HND-013"]
    assert producer.commands[0].component == "chatwoot.conversation.50"
    assert sweeper.last_scan_state == "healthy"
    # La instruccion va en los turnos de esa conversacion durante una hora.
    assert returner.note_for(50) is RETURN_NOTE
    assert returner.note_for(51) is None
    clock["now"] += RETURN_NOTE_TTL_SECONDS + 1
    assert returner.note_for(50) is None


def test_the_note_tells_the_agent_not_to_promise_what_caused_the_handoff() -> None:
    text = RETURN_NOTE.rendered
    assert "nadie del equipo pudo contestar" in text
    assert "No prometas" in text
    assert "el equipo le escribe en cuanto pueda" in text
    assert RETURN_NOTE.kind == "vuelta_al_agente"
    assert len(RETURN_NOTE.sha256) == 64


def test_the_same_handoff_is_never_returned_twice() -> None:
    sweeper, _, chatwoot, supabase, producer, admitted, _ = _setup(DUE)
    asyncio.run(sweeper.run_once())
    # La base todavia la listaria (por ejemplo, si la marca no se vio): igual no.
    counts = asyncio.run(sweeper.run_once())
    assert counts["return_already_done"] == 1
    assert len(supabase.marks) == 1
    assert len(supabase.resumes) == 1
    assert len(admitted) == 1
    # Sin vuelta, la derivacion sigue con sus avisos de espera de siempre.
    assert [c.event_code for c in producer.commands].count("HND-013") == 1


def test_before_the_threshold_only_the_wait_alert_goes_out() -> None:
    sweeper, _, chatwoot, supabase, producer, admitted, _ = _setup(DUE - 1)
    counts = asyncio.run(sweeper.run_once())
    assert counts["admitted_unattended"] == 1
    assert supabase.marks == [] and admitted == []
    assert [c.event_code for c in producer.commands] == ["HND-006"]


def test_if_the_team_answered_meanwhile_nothing_is_returned() -> None:
    # La lectura todavia la daba sin atender, pero la base dice 'noop'.
    sweeper, _, chatwoot, supabase, producer, admitted, _ = _setup(DUE, mark_outcome="noop")
    counts = asyncio.run(sweeper.run_once())
    assert counts["return_mark_noop"] == 1
    assert supabase.resumes == [] and chatwoot.cleared == [] and admitted == []
    assert "HND-013" not in [c.event_code for c in producer.commands]
    assert sweeper.last_scan_state == "healthy"


def test_the_team_reply_in_the_history_wins_over_the_threshold() -> None:
    sweeper, _, chatwoot, supabase, producer, admitted, _ = _setup(1791827336 + 3600)
    chatwoot.entries[50] = _until(3107)
    counts = asyncio.run(sweeper.run_once())
    assert counts["return_skipped_team_replied"] == 1
    assert supabase.marks == []


@pytest.mark.parametrize("outcome", ["blocked_pending_handoff", "blocked_contact", "not_found"])
def test_a_resume_the_base_refuses_does_not_touch_chatwoot(outcome: str) -> None:
    sweeper, _, chatwoot, supabase, producer, admitted, _ = _setup(DUE, resume_outcome=outcome)
    counts = asyncio.run(sweeper.run_once())
    assert counts[f"return_resume_{outcome}"] == 1
    assert chatwoot.cleared == [] and admitted == []
    assert "HND-013" not in [c.event_code for c in producer.commands]


def test_a_failed_step_leaves_the_scan_in_error_without_a_card() -> None:
    # El tope de reanudaciones llega como error del cliente (no es una salida que parsee).
    sweeper, _, chatwoot, supabase, producer, admitted, _ = _setup(
        DUE, resume_error=SupabaseError("conversation_resume_invalid_outcome")
    )
    counts = asyncio.run(sweeper.run_once())
    assert counts["return_resume_failed"] == 1
    assert sweeper.last_scan_state == "error"
    # Sin tarjeta de vuelta; el aviso de espera de siempre sigue su curso.
    assert "HND-013" not in [c.event_code for c in producer.commands]

    sweeper, _, chatwoot, supabase, producer, admitted, _ = _setup(DUE)
    chatwoot.clear_error = httpx.ConnectError("boom")
    counts = asyncio.run(sweeper.run_once())
    assert counts["return_label_not_cleared"] == 1
    assert admitted == []
    assert "HND-013" not in [c.event_code for c in producer.commands]
    assert sweeper.last_scan_state == "error"


def test_a_turn_already_in_the_inbox_is_not_admitted_again() -> None:
    sweeper, _, chatwoot, supabase, producer, admitted, _ = _setup(DUE)
    returner = sweeper.returner
    assert returner is not None
    returner._admit_turn = lambda delivery_id, payload: False  # type: ignore[method-assign]
    counts = asyncio.run(sweeper.run_once())
    assert counts["turn_already_admitted"] == 1
    assert [c.event_code for c in producer.commands] == ["HND-013"]


def test_the_returner_must_come_after_the_wait_alert() -> None:
    chatwoot = _Chatwoot(entries={})
    supabase = _Supabase(handoffs=[])
    for hours in (3, 24, True):
        with pytest.raises(ValueError):
            HandoffReturnToAgent(chatwoot=chatwoot, supabase=supabase,
                                 admit_turn=lambda d, p: True, inbox_id=11, after_hours=hours)
    returner = HandoffReturnToAgent(chatwoot=chatwoot, supabase=supabase,
                                    admit_turn=lambda d, p: True, inbox_id=11, after_hours=4)
    with pytest.raises(ValueError):
        HandoffWaitAlertSweeper(chatwoot=chatwoot, supabase=supabase, producer=_Producer(),
                                account_id=2, inbox_id=11, after_hours=4, returner=returner)
    assert DEFAULT_RETURN_AFTER_HOURS == 12


# ── el turno pendiente en Chatwoot ─────────────────────────────────────────


def _pending_client(labels: list[str]) -> ChatwootClient:
    def conversation() -> dict[str, object]:
        return {
            "id": 2,
            "inbox_id": 7,
            "status": "open",
            "can_reply": True,
            "labels": labels,
            "meta": {"sender": {"identifier": None, "phone_number": "+12025550123",
                                "blocked": False}},
            "contact_inbox": {},
        }

    message = {
        "id": 20,
        "conversation_id": 2,
        "created_at": 800,
        "message_type": 0,
        "private": False,
        "content": "Hola",
        "sender": {"type": "contact", "id": 20},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"payload": [message]})
        return httpx.Response(200, json=conversation())

    from test_chatwoot import ALLOWED_JID

    return ChatwootClient(
        base_url="https://chatwoot.example.test",
        account_id=1,
        access_token="control-token",
        allowed_jid=ALLOWED_JID,
        transport=httpx.MockTransport(handler),
    )


def test_the_pending_turn_has_the_identity_of_the_stalled_monitor() -> None:
    turn = asyncio.run(_pending_client([]).pending_inbound_turn(
        conversation_id=2, expected_inbox_id=7, now_epoch=900
    ))
    assert turn is not None
    assert turn.delivery_id == "stalled-chatwoot:2:20"
    assert turn.payload["_stalled_monitor"] == {"version": 1}
    assert turn.payload["id"] == 20


def test_while_the_pause_label_is_on_there_is_no_pending_turn() -> None:
    turn = asyncio.run(_pending_client(["automation_paused"]).pending_inbound_turn(
        conversation_id=2, expected_inbox_id=7, now_epoch=900
    ))
    assert turn is None


def test_outside_the_24_hour_window_there_is_no_pending_turn() -> None:
    turn = asyncio.run(_pending_client([]).pending_inbound_turn(
        conversation_id=2, expected_inbox_id=7, now_epoch=800 + 86_401
    ))
    assert turn is None


# ── el cableado ────────────────────────────────────────────────────────────


def _settings_from_env(monkeypatch: pytest.MonkeyPatch):
    from test_handoff_wait_alerts_wiring import _settings_from_env as base

    return base(monkeypatch)


def test_it_is_off_by_default(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from test_handoff_wait_alerts_wiring import _att1_app, _get_ready

    for name in ("HANDOFF_RETURN_TO_AGENT_ENABLED", "HANDOFF_RETURN_TO_AGENT_AFTER_HOURS"):
        monkeypatch.delenv(name, raising=False)
    settings = _settings_from_env(monkeypatch)
    assert settings.handoff_return_to_agent_enabled is False
    assert settings.handoff_return_to_agent_after_hours == 12
    app = _att1_app(tmp_path)
    assert not any(key.startswith("handoff_return") for key in _get_ready(app))
    # Con los avisos prendidos y la vuelta apagada, /ready dice "off".
    (tmp_path / "alerts").mkdir()
    app = _att1_app(tmp_path / "alerts", handoff_wait_alerts_enabled=True)
    assert app.state.handoff_wait_alert_sweeper.returner is None
    assert _get_ready(app)["handoff_return_to_agent"] == "off"


def test_the_variables_are_read_and_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HANDOFF_RETURN_TO_AGENT_AFTER_HOURS", "8")
    assert _settings_from_env(monkeypatch).handoff_return_to_agent_after_hours == 8
    monkeypatch.setenv("HANDOFF_RETURN_TO_AGENT_ENABLED", "si")
    with pytest.raises(ValueError, match="HANDOFF_RETURN_TO_AGENT_ENABLED must be true or false"):
        _settings_from_env(monkeypatch)
    monkeypatch.setenv("HANDOFF_RETURN_TO_AGENT_ENABLED", "false")
    base = _settings_from_env(monkeypatch)
    for hours in (3, 24):
        with pytest.raises(ValueError, match="4-23"):
            app_module._validate_handoff_wait_alerts(
                replace(base, handoff_return_to_agent_after_hours=hours)
            )


def test_on_it_needs_the_alerts_the_resume_and_a_later_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = replace(
        _settings_from_env(monkeypatch),
        handoff_return_to_agent_enabled=True,
        conversation_resume_enabled=True,
        chatwoot_resume_macro_id=5,
    )
    with pytest.raises(ValueError, match="requires HANDOFF_WAIT_ALERTS_ENABLED"):
        app_module._validate_handoff_wait_alerts(base)
    on = replace(base, handoff_wait_alerts_enabled=True)
    with pytest.raises(ValueError, match="greater than HANDOFF_WAIT_ALERT_AFTER_HOURS"):
        app_module._validate_handoff_wait_alerts(
            replace(on, handoff_wait_alert_after_hours=12)
        )
    with pytest.raises(ValueError, match="CONVERSATION_RESUME_ENABLED"):
        app_module._validate_handoff_wait_alerts(replace(on, chatwoot_resume_macro_id=None))
    with pytest.raises(ValueError, match="CONVERSATION_RESUME_ENABLED"):
        app_module._validate_handoff_wait_alerts(replace(on, conversation_resume_enabled=False))


def test_on_with_the_att1_manifest_it_wires_the_returner(tmp_path: Path) -> None:
    from test_handoff_wait_alerts_wiring import _att1_app, _get_ready

    app = _att1_app(
        tmp_path,
        handoff_wait_alerts_enabled=True,
        handoff_return_to_agent_enabled=True,
        conversation_resume_enabled=True,
        chatwoot_resume_macro_id=5,
    )
    returner = app.state.handoff_wait_alert_sweeper.returner
    assert isinstance(returner, HandoffReturnToAgent)
    assert returner.after_hours == 12
    assert _get_ready(app)["handoff_return_to_agent"] == "12h"


def test_the_flag_is_a_portable_capability() -> None:
    assert "handoff_return_to_agent_enabled" in app_module.PORTABLE_RUNTIME_BOOLEAN_CAPABILITIES


# ── la instruccion en el pedido a Hermes y en la procedencia ───────────────


def test_the_note_reaches_hermes_and_the_provenance_names_it_without_text(tmp_path: Path) -> None:
    import hashlib
    import json

    from bridge.hermes import HermesShadowProcessor

    bodies: list[dict[str, Any]] = []
    turns: list[Any] = []

    class _Recorder:
        async def record_agent_turn(self, *, turn: Any) -> None:
            turns.append(turn)

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(503, json={"detail": "x"})

    processor = HermesShadowProcessor(
        base_url="https://hermes.example.test/v1", api_key="k", model_name="m",
        shadow_dir=tmp_path / "shadow", transport=httpx.MockTransport(handler),
        provenance_recorder=_Recorder(), system_prompt="# Base",
    )
    asyncio.run(processor.run(delivery_id="d-1", context={"conversation_ref": "50", "messages": []},
                              extra_system=(RETURN_NOTE,)))
    [body] = bodies
    assert [m["content"].split("\n", 1)[0] for m in body["messages"][:2]] == [
        "# Base", "# Nadie del equipo pudo contestar"]
    [turn] = turns
    [entry] = turn.context_added["segments"]
    assert entry == {"key": "vuelta-al-agente", "version": 1,
                     "sha256": hashlib.sha256(RETURN_NOTE.rendered.encode()).hexdigest(),
                     "kind": "vuelta_al_agente"}
    assert "prometas" not in json.dumps(turn.context_added, ensure_ascii=False)
