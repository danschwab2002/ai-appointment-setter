"""G1-16 (H5 del mapa «G1-15 y G1-16», 2026-12-10): el masivo cuenta para el tope por persona y lo respeta.

La base (20261211100000) lo mide ``validate_person_cap_bulk_and_registration.mjs`` en PGlite: el masivo enviado o
dudoso le suma al tope del nativo, la confirmacion y el recordatorio de un registro ni cuentan ni se frenan, y
``read_bulk_send_person_cap_v1`` dice que personas de un envio estan en el tope. Ese validador deja la respuesta
real de la lectura en ``tests/fixtures/bulk_send_vetoes/person_cap_read_20261211.json``; aca se usa tal cual.

Aca, el bridge: el cliente (``SupabaseBulkVetoStore.person_cap``), el veto por tanda del motor
(``batch_vetoes`` con el tope: ``tope_por_persona`` a quien no tenia otro motivo, y una lectura que falla frena
como cualquier veto), la pagina (cuantas de las que van ya estan en el tope, solo antes de salir) y el cableado
(sin ``FLOW_ENGINE_NATIVE_PERSON_CAP_ENABLED``, como hasta hoy).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_bulk_send_page import _vetted
from test_bulk_send_worker import (
    CENTER,
    SEND_ID,
    BulkSendSnapshotFrom,
    Clock,
    FakeHealth,
    FakeProducer,
    FakeSender,
    FakeStatus,
    FakeStore,
    FakeTemplates,
    healthy,
)

import bridge.app as app_module
from bridge.app import Settings
from bridge.bulk_send_vetoes import (
    PERSON_CAP_REASON,
    BulkVetoesRejected,
    BulkVetoesUnavailable,
    PersonCapReading,
    SupabaseBulkVetoStore,
)
from bridge.bulk_send_wiring import person_cap_view
from bridge.bulk_send_worker import (
    BatchMember,
    BulkSendWorker,
    BulkSendWorkerConfig,
    PilotPolicy,
    PortfolioLock,
    SlackBulkBrakeNotifier,
    batch_vetoes,
    machine_reason,
)
from bridge.supabase import NativePersonCap

ROOT = Path(__file__).resolve().parents[1]
READ = json.loads((ROOT / "tests/fixtures/bulk_send_vetoes/person_cap_read_20261211.json").read_text("utf-8"))
# El tope con el que corrio la lectura en PGlite (max_sends 2, window_hours 120).
CAP = NativePersonCap(max_sends=READ["tanda"]["max_sends"], window_hours=READ["tanda"]["window_hours"])
INSTANCE = {"tenant_ref": "att1", "ally_ref": "att1"}


def run(coroutine: Any) -> Any:
    return asyncio.run(coroutine)


def _store(handler: Any) -> SupabaseBulkVetoStore:
    return SupabaseBulkVetoStore(base_url="https://att1-rest.internal", service_role_key="clave-de-prueba",
                                 instance=INSTANCE, transport=httpx.MockTransport(handler))


def _answer(body: Any, status: int = 200) -> Any:
    calls: list[tuple[str, dict[str, Any]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.path, json.loads(request.content)))
        return httpx.Response(status, json=body)

    return handler, calls


# --- el cliente ---------------------------------------------------------------------------------


def test_the_client_sends_the_cap_and_reads_the_real_answer() -> None:
    handler, calls = _answer({k: v for k, v in READ["tanda"].items()})
    reading = run(_store(handler).person_cap(send_id=SEND_ID, positions=[0, 1, 2], cap=CAP))
    assert reading == PersonCapReading(max_sends=2, window_hours=120, checked=3, at_cap=frozenset({0}))
    (path, payload), = calls
    assert path == "/rest/v1/rpc/read_bulk_send_person_cap_v1"
    assert payload == {"p_instance": INSTANCE, "p_send_id": SEND_ID, "p_positions": [0, 1, 2],
                       "p_person_cap": {"max_sends": 2, "window_hours": 120}}
    # Sin posiciones, la base mira todas las que van (la pagina).
    handler, calls = _answer(READ["todas"])
    assert run(_store(handler).person_cap(send_id=SEND_ID, positions=None, cap=CAP)).at_cap == frozenset({0})
    assert calls[0][1]["p_positions"] is None


@pytest.mark.parametrize("change", [
    {"at_cap": [7]},             # una posicion que no se pidio
    {"at_cap": [0, 1, 2, 0]},    # mas en el tope que las miradas
    {"max_sends": 4},            # otro tope que el pedido
    {"ok": False},
    {"checked": "3"},
])
def test_an_answer_that_does_not_close_does_not_veto_anyone(change: dict[str, Any]) -> None:
    handler, _ = _answer({**READ["tanda"], **change})
    with pytest.raises(BulkVetoesUnavailable):
        run(_store(handler).person_cap(send_id=SEND_ID, positions=[0, 1, 2], cap=CAP))


def test_the_base_rejection_keeps_its_reason_and_bad_positions_never_leave() -> None:
    handler, _ = _answer({"code": READ["rechazo"]["code"], "message": READ["rechazo"]["message"]}, status=400)
    with pytest.raises(BulkVetoesRejected, match="invalid_bulk_send_person_cap"):
        run(_store(handler).person_cap(send_id=SEND_ID, positions=[0], cap=CAP))
    handler, calls = _answer(READ["tanda"])
    for positions in ([0, 0], [-1], list(range(501))):
        with pytest.raises(ValueError):
            run(_store(handler).person_cap(send_id=SEND_ID, positions=positions, cap=CAP))
    assert calls == []


# --- el veto por tanda --------------------------------------------------------------------------


class FakeBase:
    async def base_vetoes(self, *, list_id: str, product_refs: list[str]) -> dict[int, str]:
        return {3: "baja"}


class NoChatwoot:
    async def vetoes_by_phone(self, phones: Any, *, ignored_reasons: frozenset[str] = frozenset()) -> dict:
        return {}


class FakeCapReader:
    def __init__(self, at_cap: set[int], *, fail: bool = False) -> None:
        self.at_cap, self.fail = at_cap, fail
        self.calls: list[list[int]] = []

    async def person_cap(self, *, send_id: str, positions: Any, cap: Any) -> PersonCapReading:
        self.calls.append(list(positions))
        assert send_id == SEND_ID and cap.as_json() == {"max_sends": 2, "window_hours": 120}
        if self.fail:
            raise BulkVetoesUnavailable("read_bulk_send_person_cap_v1_unavailable")
        at = frozenset(p for p in positions if p in self.at_cap)
        return PersonCapReading(max_sends=2, window_hours=120, checked=len(positions), at_cap=at)


def test_the_lot_vetoes_whoever_is_at_the_cap_and_does_not_hide_other_reasons() -> None:
    reader = FakeCapReader({0, 3})
    vetoes = batch_vetoes(base=FakeBase(), chatwoot=NoChatwoot(), person_cap_reader=reader, person_cap=CAP)
    send = BulkSendSnapshotFrom(FakeStore(Clock(CENTER), 5))
    members = [BatchMember(i, f"57300{i:07d}") for i in range(5)]
    # La 3 sale por la baja (el motivo de antes gana); la 0 por el tope, preparada o no.
    assert run(vetoes(send, members, frozenset({0}))) == {0: PERSON_CAP_REASON, 3: "baja"}
    assert reader.calls == [[0, 1, 2, 4]]
    # El motor lo cierra con este motivo (la forma de bulk_send_recipients.reason).
    assert machine_reason(f"veto:{PERSON_CAP_REASON}") == "veto:tope_por_persona"


def test_without_the_cap_nothing_is_asked_and_the_two_go_together() -> None:
    vetoes = batch_vetoes(base=FakeBase(), chatwoot=NoChatwoot())
    send = BulkSendSnapshotFrom(FakeStore(Clock(CENTER), 5))
    assert run(vetoes(send, [BatchMember(i, f"57300{i:07d}") for i in range(5)], frozenset())) == {3: "baja"}
    with pytest.raises(ValueError):
        batch_vetoes(base=FakeBase(), chatwoot=NoChatwoot(), person_cap=CAP)
    with pytest.raises(ValueError):
        batch_vetoes(base=FakeBase(), chatwoot=NoChatwoot(), person_cap_reader=FakeCapReader(set()))


def _worker(tmp_path: Path, clock: Clock, store: FakeStore, reader: FakeCapReader,
            sender: FakeSender) -> BulkSendWorker:
    config = BulkSendWorkerConfig(instance_key="maribel", lock_dir=tmp_path / "candado", pilot=PilotPolicy())

    async def valid(prepared: Any, phone: str, now: int, audience: str) -> tuple[bool, str]:
        return True, "preparada"

    return BulkSendWorker(
        store=store, sender=sender, revalidate=valid,
        vetoes=batch_vetoes(base=FakeBase(), chatwoot=NoChatwoot(), person_cap_reader=reader, person_cap=CAP),
        status_reader=FakeStatus(), health=FakeHealth(healthy()), lock=PortfolioLock(config.lock_dir),
        templates=FakeTemplates(), config=config,
        notifier=SlackBulkBrakeNotifier(producer=FakeProducer(), clock=clock), clock=clock, sleep=clock.sleep)


def test_the_engine_does_not_send_to_whoever_is_at_the_cap(tmp_path: Path) -> None:
    clock = Clock(CENTER)
    store = FakeStore(clock, 40)
    sender = FakeSender(clock)
    worker = _worker(tmp_path, clock, store, FakeCapReader({1, 30}), sender)
    assert run(worker.tick()).outcome == "terminado"
    for position in (1, 30):
        assert store.recipients[position]["state"] == "vetado"
        assert store.recipients[position]["reason"] == "veto:tope_por_persona"
    assert store.recipients[3]["reason"] == "veto:baja"
    sent = {position for _, position, _, _ in sender.calls}
    assert sent == set(range(40)) - {1, 3, 30}


def test_a_cap_that_cannot_be_read_brakes_like_any_veto(tmp_path: Path) -> None:
    clock = Clock(CENTER)
    store = FakeStore(clock, 40)
    sender = FakeSender(clock)
    worker = _worker(tmp_path, clock, store, FakeCapReader(set(), fail=True), sender)
    assert run(worker.tick()).outcome == "frenado:vetos_no_se_leen" and not sender.calls


# --- la pagina y el cableado --------------------------------------------------------------------


def test_the_page_says_how_many_are_at_the_cap_before_sending() -> None:
    views: list[str] = []

    async def cap(view: Any) -> dict[str, int]:
        views.append(view["send_id"])
        return {"max_sends": 4, "window_hours": 120, "checked": 3, "at_cap": 2}

    page = _vetted(person_cap=cap).page()
    assert "<strong>2</strong> personas ya están en el tope" in page
    assert "4 mensajes en 120 horas" in page and "si siguen así cuando salga el masivo, no les llega" in page
    assert views


def test_the_page_says_when_nobody_is_at_the_cap_or_it_cannot_read_it() -> None:
    async def nobody(view: Any) -> dict[str, int]:
        return {"max_sends": 4, "window_hours": 120, "checked": 3, "at_cap": 0}

    assert "Nadie de las que van está en el tope por persona" in _vetted(person_cap=nobody).page()

    async def broken(view: Any) -> dict[str, int]:
        raise BulkVetoesUnavailable("read_bulk_send_person_cap_v1_unavailable")

    page = _vetted(person_cap=broken).page()
    assert "No se pudo leer el tope por persona" in page and "/confirmar" in page  # informa, no frena


def test_without_the_flag_the_page_does_not_mention_the_cap() -> None:
    assert "tope por persona" not in _vetted().page()


def test_the_wiring_view_counts_the_people_at_the_cap() -> None:
    handler, calls = _answer(READ["todas"])
    view = person_cap_view(_store(handler), CAP)
    assert run(view({"send_id": SEND_ID})) == {"max_sends": 2, "window_hours": 120, "checked": 3, "at_cap": 1}
    assert calls[0][1]["p_positions"] is None


def test_the_app_hands_the_native_cap_to_the_bulk_send_only_with_the_flag() -> None:
    source = (ROOT / "src/bridge/app.py").read_text("utf-8")
    call = source.split("bulk_send = build_bulk_send(", 1)[1].split("app.state.bulk_send = bulk_send", 1)[0]
    assert "person_cap=native_person_cap(settings)" in call
    off = type("S", (), {"flow_engine_native_person_cap_enabled": False})()
    assert app_module.native_person_cap(off) is None  # type: ignore[arg-type]


def test_the_built_bulk_send_reports_the_cap_in_ready(tmp_path: Path) -> None:
    from test_bulk_send_wiring import _build

    on = _build(tmp_path, person_cap=NativePersonCap(max_sends=4, window_hours=120))
    off = _build(tmp_path)
    assert on is not None and off is not None
    assert on.readiness()["bulk_send_person_cap"] == "4/120h"
    assert off.readiness()["bulk_send_person_cap"] == "disabled"


# --- la lectura del AE ---------------------------------------------------------------------------


def _flows(**overrides: Any) -> dict[str, Any]:
    from test_automation_expert_read import _INSTANCE, _settings

    from bridge import automation_expert_read as reader

    raw = json.loads((ROOT / "tests/fixtures/automation_expert/rpc_flows_att1.json").read_text("utf-8"))["result"]
    data, _ = reader.build_flows(raw, instance=_INSTANCE, settings=_settings(**overrides))
    return data["shared"]


def test_the_ae_reads_the_native_cap_with_what_counts_and_what_does_not() -> None:
    cap = _flows(native_person_cap_enabled=True, native_person_cap_max_sends=4,
                 native_person_cap_window_hours=120)["native_person_cap"]
    assert (cap["status"], cap["max_sends"], cap["window_hours"]) == ("on", 4, 120)
    assert "el masivo (enviado o dudoso)" in cap["cuenta"]
    assert "la confirmacion y los recordatorios de un registro a un evento" in cap["no_cuenta"]
    assert cap["provenance"] == {"from": "env", "ref": "FLOW_ENGINE_NATIVE_PERSON_CAP_ENABLED"}
    off = _flows()["native_person_cap"]
    # Apagado trae los numeros que quedan al prenderlo (el recordatorio del AE, D-02).
    assert (off["status"], off["max_sends"], off["window_hours"]) == ("off", 4, 120)


def test_the_ae_settings_come_from_the_bridge_settings() -> None:
    from bridge.automation_expert_read import flow_settings_from

    source = (ROOT / "src/bridge/automation_expert_read.py").read_text("utf-8")
    body = source.split("def flow_settings_from(", 1)[1]
    for name in ("flow_engine_native_person_cap_enabled", "flow_engine_native_person_cap_max_sends",
                 "flow_engine_native_person_cap_window_hours"):
        assert name in body and name in Settings.__dataclass_fields__  # type: ignore[attr-defined]
    assert callable(flow_settings_from)
