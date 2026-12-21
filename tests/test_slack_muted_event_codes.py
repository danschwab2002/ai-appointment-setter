"""SLACK_MUTED_EVENT_CODES: callar un aviso de Slack calla solo la publicacion.

De punta a punta: el productor real del bridge le habla al conector real (ASGI)
y el worker publica en un Slack falso. El bridge no sabe que un aviso esta
callado; el conector lo registra terminal y no lo publica.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
import uuid

import httpx
import pytest
from test_handoff_return_to_agent import DUE, _setup

from bridge.identity_link import IdentityLinkNotice, IdentityLinkNotifier
from slack_correlation.app import SlackConnectorSettings, create_app
from slack_correlation.catalog import MUTABLE_EVENT_CODES, NotificationCommand
from slack_correlation.client import SlackMessageReference
from slack_correlation.producer import SlackConnectorProducer
from slack_correlation.store import MUTED_FAILURE_CODE, NotificationCapacityError, NotificationStore
from slack_correlation.worker import NotificationWorker

TOKEN = "j" * 32
CODES = ("HND-001", "HND-005", "HND-006", "HND-012", "HND-013", "IDL-001", "IDL-002")


@dataclass
class _Slack:
    messages: list[str] = field(default_factory=list)

    async def post_message(self, *, channel_id: str, message: dict) -> SlackMessageReference:
        self.messages.append(message["text"])
        return SlackMessageReference(channel_id, f"1788800000.{len(self.messages):06d}")


def _settings(path: Path, muted: tuple[str, ...] = (), **extra: object) -> SlackConnectorSettings:
    return SlackConnectorSettings(
        ingress_enabled=True,
        team_id="T12345678",
        tenant_channels={"att1": "C0ATT1CHANNEL"},
        storage_path=str(path / "slack.sqlite3"),
        tenant_tokens={"att1": TOKEN},
        muted_event_codes=frozenset(muted),
        **extra,  # type: ignore[arg-type]
    )


@dataclass
class _Connector:
    producer: SlackConnectorProducer
    client: httpx.AsyncClient
    slack: _Slack
    worker: NotificationWorker

    async def drain(self) -> list[str]:
        """Publica todo lo pendiente y devuelve los textos publicados."""
        while await self.worker.run_once():
            pass
        return self.slack.messages

    async def ready(self) -> dict:
        return (await self.client.get("/ready")).json()


@asynccontextmanager
async def _connector(settings: SlackConnectorSettings) -> AsyncIterator[_Connector]:
    store = NotificationStore(settings.storage_path)
    app = create_app(settings, store=store)
    transport = httpx.ASGITransport(app=app)
    producer = SlackConnectorProducer(
        base_url="http://127.0.0.1",
        bearer_token=TOKEN,
        expected_tenant_ref="att1",
        transport=transport,
    )
    slack = _Slack()
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            worker = NotificationWorker(
                store=store,
                slack_client=slack,
                tenant_channels=settings.tenant_channels,
                tenant_labels={"att1": "ATT1"},
                worker_id="slack-worker-1",
                team_id=settings.team_id,
            )
            yield _Connector(producer, client, slack, worker)
    await producer.aclose()


def _run(settings: SlackConnectorSettings, body: Callable[[_Connector], Awaitable[None]]) -> None:
    async def main() -> None:
        async with _connector(settings) as connector:
            await body(connector)

    asyncio.run(main())


def _command(code: str, number: int = 1, *, count: int = 2) -> NotificationCommand:
    material = f"{code}:{number}"
    is_wait = code in {"HND-005", "HND-006", "HND-012", "HND-013"}
    return NotificationCommand(
        event_id=str(uuid.uuid5(uuid.NAMESPACE_URL, material)),
        event_code=code,
        dedupe_key=uuid.uuid5(uuid.NAMESPACE_URL, material).hex * 2,
        occurred_at=datetime(2026, 12, 21, tzinfo=UTC),
        reason_code="ata:regla:r1" if code.startswith("IDL") else "explicit_human_request",
        component="chatwoot.conversation.50",
        state="pending",
        count=count if is_wait else None,
        deadline_at=datetime(2026, 12, 22, tzinfo=UTC) if code == "HND-005" else None,
    )


@pytest.mark.parametrize("muted", sorted(MUTABLE_EVENT_CODES))
def test_each_muted_code_is_recorded_and_the_others_go_out(tmp_path: Path, muted: str) -> None:
    async def body(connector: _Connector) -> None:
        for code in CODES:
            receipt = await connector.producer.admit(_command(code))
            assert receipt.status == "admitted"
            assert receipt.delivery_state == ("rejected" if code == muted else "pending")
        assert len(await connector.drain()) == len(CODES) - 1
        ready = await connector.ready()
        assert ready["muted_event_codes"] == [muted]
        assert ready["muted_notifications"] == {muted: 1}
        # Nada queda en la cola, y el conector sigue sano.
        assert ready["status"] == "ok"
        assert set(ready["ledger"].values()) == {0}

    _run(_settings(tmp_path, (muted,)), body)


def test_without_the_list_everything_goes_out_and_ready_does_not_change(tmp_path: Path) -> None:
    async def body(connector: _Connector) -> None:
        for code in CODES:
            assert (await connector.producer.admit(_command(code))).delivery_state == "pending"
        assert len(await connector.drain()) == len(CODES)
        ready = await connector.ready()
        assert "muted_event_codes" not in ready and "muted_notifications" not in ready

    _run(_settings(tmp_path), body)


def test_the_conversation_returns_to_the_agent_with_hnd_013_muted(tmp_path: Path) -> None:
    sweeper, returner, chatwoot, supabase, _, admitted, _ = _setup(DUE)

    async def body(connector: _Connector) -> None:
        sweeper._producer = connector.producer
        counts = await sweeper.run_once()
        assert counts["return_returned"] == 1 and counts["turn_admitted"] == 1
        assert len(supabase.marks) == len(supabase.resumes) == len(admitted) == 1
        assert chatwoot.cleared == [50]
        assert returner.note_for(50) is not None
        assert sweeper.last_scan_state == "healthy"
        assert await connector.drain() == []
        assert (await connector.ready())["muted_notifications"] == {"HND-013": 1}

    _run(_settings(tmp_path, ("HND-013",)), body)


def test_unmuting_does_not_publish_what_was_muted(tmp_path: Path) -> None:
    # La derivacion sigue sin atender cuando se saca HND-006 de la lista: los dos
    # servicios se reinician y el barrido la vuelve a admitir, con mas horas.
    muted_sweeper, *_ = _setup(DUE - 5 * 3600)

    async def while_muted(connector: _Connector) -> None:
        muted_sweeper._producer = connector.producer
        assert (await muted_sweeper.run_once())["admitted_unattended"] == 1
        assert (await muted_sweeper.run_once())["already_admitted"] == 1
        await connector.producer.admit(_command("IDL-001"))
        assert await connector.drain() == []

    _run(_settings(tmp_path, ("HND-006", "IDL-001")), while_muted)

    later_sweeper, *_ = _setup(DUE - 3600)

    async def after_unmuting(connector: _Connector) -> None:
        later_sweeper._producer = connector.producer
        assert (await later_sweeper.run_once())["already_admitted"] == 1
        assert later_sweeper.last_scan_state == "healthy"
        assert (await connector.producer.admit(_command("IDL-001"))).status == "duplicate"
        assert await connector.drain() == []
        # Lo nuevo vuelve a salir.
        await connector.producer.admit(_command("HND-006", 2))
        assert len(await connector.drain()) == 1

    _run(_settings(tmp_path), after_unmuting)


def test_the_correlator_marks_its_notice_as_told_with_idl_001_muted(tmp_path: Path) -> None:
    notice = IdentityLinkNotice(
        notice_key="decision:33333333-3333-4333-8333-333333333333", kind="decision", branch="ata",
        decided_by="regla:R1", outcome=None, conversation_id=7,
        occurred_at=datetime(2026, 12, 21, tzinfo=UTC),
    )
    pending = [notice]

    class Store:
        async def read_identity_link_notices(self, **_: object) -> list[IdentityLinkNotice]:
            return list(pending)

        async def mark_identity_link_notice(self, *, notice_key: str, **_: object) -> bool:
            pending.clear()
            return True

    async def body(connector: _Connector) -> None:
        notifier = IdentityLinkNotifier(
            store=Store(), producer=connector.producer, tenant_ref="t", funnel_ref="f"
        )
        assert await notifier.run_once() == 1
        assert pending == [] and await notifier.run_once() == 0
        assert await connector.drain() == []

    _run(_settings(tmp_path, ("IDL-001",)), body)


def test_a_full_queue_does_not_bounce_a_muted_notification(tmp_path: Path) -> None:
    store = NotificationStore(tmp_path / "slack.sqlite3")
    store.initialize()
    store.admit(tenant_ref="att1", command=_command("HND-001"), max_nonterminal=1)
    with pytest.raises(NotificationCapacityError):
        store.admit(tenant_ref="att1", command=_command("HND-006"), max_nonterminal=1)
    muted = store.admit(
        tenant_ref="att1", command=_command("HND-006"), max_nonterminal=1, muted=True
    )
    assert muted.state == "rejected"


def test_a_muted_row_survives_a_restart_and_a_backup(tmp_path: Path) -> None:
    store = NotificationStore(tmp_path / "slack.sqlite3")
    store.initialize()
    command = _command("HND-006")
    store.admit(tenant_ref="att1", command=command, muted=True)
    store.recover_incomplete()
    store.backup_to(tmp_path / "backup.sqlite3")
    NotificationStore.restore_from(tmp_path / "backup.sqlite3", tmp_path / "restored.sqlite3")
    record = NotificationStore(tmp_path / "restored.sqlite3").get(
        tenant_ref="att1", notification_id=command.event_id
    )
    assert record is not None
    assert (record.state, record.failure_code) == ("rejected", MUTED_FAILURE_CODE)


@pytest.mark.parametrize(
    "value",
    ["HND-001", "HND-005", "HND-012", "IDL-002", "HND-006,HND-001", "HND-06", "hnd-006",
     "HND-006;HND-013", "HND-006,", "*", "true"],
)
def test_a_code_that_cannot_be_muted_or_is_misspelled_stops_the_start(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("SLACK_MUTED_EVENT_CODES", value)
    with pytest.raises(ValueError, match="SLACK_MUTED_EVENT_CODES only accepts HND-006,HND-013,IDL-001"):
        SlackConnectorSettings.from_env()


def test_create_app_also_checks_the_codes(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="invalid_muted_event_codes"):
        create_app(_settings(tmp_path, ("HND-001",)))


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, set()), ("", set()), ("  ", set()), ("HND-006", {"HND-006"}),
     (" HND-006, HND-013 ,IDL-001", {"HND-006", "HND-013", "IDL-001"})],
)
def test_the_variable_is_optional(
    monkeypatch: pytest.MonkeyPatch, value: str | None, expected: set[str]
) -> None:
    if value is None:
        monkeypatch.delenv("SLACK_MUTED_EVENT_CODES", raising=False)
    else:
        monkeypatch.setenv("SLACK_MUTED_EVENT_CODES", value)
    assert SlackConnectorSettings.from_env().muted_event_codes == expected
