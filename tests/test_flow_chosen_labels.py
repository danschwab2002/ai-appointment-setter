"""El flujo pone la etiqueta que se elija y una campana se entra por ella (DAN-267).

Contrato: ``docs/contracts/flow-chosen-labels-v1.md``. Todo detras de ``FLOW_CHOSEN_LABELS_ENABLED``.

Datos: los macros son los de la cuenta 2 (``chatwoot_macros_account_2_20261016.json``) mas dos con la misma
forma; el despacho nativo y el inbox son los dobles de ``test_segment_labels.py``; la campana es la de
``test_agent_campaigns.py`` sin palabra clave ni pregunta.
"""

from __future__ import annotations

import asyncio
import copy
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from test_agent_campaign_label_paths_wiring import _settings
from test_agent_campaigns import CAMPAIGN, FINGERPRINT, LABEL, MACRO, NOW, _context, _Db, _draft, _live
from test_flow_engine_native_dispatch import _dispatcher, _run, _step, _templates
from test_flow_validator import found, run_new, welcome
from test_purchase_agent_pause_after_native_welcome import ACTION_ID, _maribel_pause, _PauseChatwoot
from test_segment_labels import SEGMENT_MACRO_ID, _segment, _SegmentAuthority, _SegmentChatwoot

from bridge import app as app_module
from bridge.agent_campaign_api import register_agent_campaign_routes
from bridge.agent_campaigns import CampaignInvalid, expected_check_sha, parse_campaign
from bridge.app import Settings
from bridge.campaign_approval import render_campaign
from bridge.flow_change_api import EntryRefused
from bridge.flow_definition import InstanceView
from bridge.native_flows import NATIVE_PURCHASE_PERMISSION, apply_native_tail
from bridge.product_label import ProductLabeler
from bridge.purchase_agent_pause import PurchaseAgentPause
from bridge.segment_labels import (
    ORIGIN_CHOSEN,
    ChosenLabels,
    NativeSegmentLabels,
    StaticSegmentLabels,
    automation_expert_segments,
    flows_that_label,
    label_macros,
    segment_labels_setup,
)

FIXTURES = Path(__file__).parent / "fixtures"
ACCOUNT_MACROS = json.loads(
    (FIXTURES / "chatwoot_macros_account_2_20261016.json").read_text(encoding="utf-8"))["macros_account_2"]
FREE = "bienvenida-taller"


def _add(label: str, macro_id: int) -> dict[str, Any]:
    return {"id": macro_id, "name": label, "visibility": "global",
            "actions": [{"action_name": "add_label", "action_params": [label]}]}


class _Macros:
    def __init__(self, *macros: dict[str, Any]) -> None:
        self.macros = [*ACCOUNT_MACROS, *macros]
        self.down = False
        self.reads = 0

    async def list_macros(self) -> list[dict[str, object]]:
        self.reads += 1
        if self.down:
            raise httpx.ConnectError("caido")
        return copy.deepcopy(self.macros)


class _Labeler:
    def __init__(self, label: str = FREE) -> None:
        self.label = label
        self.seen: list[int] = []

    async def ensure(self, conversation_id: int, *, source: str) -> str:
        self.seen.append(conversation_id)
        return "added"


def _chosen(*macros: dict[str, Any]) -> tuple[ChosenLabels, _Macros]:
    client = _Macros(*macros)
    return ChosenLabels(client=client, make_labeler=lambda label, _macro: _Labeler(label)), client


def _label_draft(**changes: Any) -> dict[str, Any]:
    """La campana de siempre, que se entra solo por su etiqueta."""
    draft = _draft(entra_por_etiqueta=True, **changes)
    del draft["palabras_clave"], draft["pregunta_entrada"]
    return draft


def _label_row(context: Any, **changes: Any) -> dict[str, Any]:
    body = parse_campaign(_label_draft(**changes), label_entry=True)
    return {"campaign_id": CAMPAIGN, "status": "publicada", "campaign_key": body["clave"], "segment_version": 1,
            "label": body["etiqueta"], "label_macro_id": body["macro_etiqueta"], "draft": body,
            "fingerprint": FINGERPRINT, "check_sha": expected_check_sha(body, version=1, context=context),
            "approved_at": "2026-11-08T12:00:00+00:00"}


# ------------------------------------------------------------ que etiquetas valen


def test_only_a_macro_that_adds_one_free_label_counts() -> None:
    two = {"id": 90, "actions": [*_add("doble", 1)["actions"], *_add("doble", 1)["actions"]]}
    other = {"id": 91, "actions": [{"action_name": "remove_label", "action_params": ["resta"]}]}
    found_macros = label_macros([*ACCOUNT_MACROS, _add(FREE, 52), _add(FREE, 51), _add("cliente", 60),
                                 _add("automation_x", 61), _add("Con Espacio", 62), two, other])
    assert found_macros == {FREE: 51}


def test_a_failed_read_keeps_the_last_list_and_a_new_label_is_seen_without_restarting() -> None:
    chosen, client = _chosen(_add(FREE, 51))
    assert asyncio.run(chosen.refresh()) is True and chosen.labels == (FREE,)
    client.down = True
    assert asyncio.run(chosen.refresh()) is False and chosen.labels == (FREE,)
    client.down = False
    client.macros.append(_add("carrito-taller", 53))
    # El envio de una etiqueta que no esta en memoria la busca una vez.
    assert asyncio.run(chosen.labeler("carrito-taller")).label == "carrito-taller"  # type: ignore[union-attr]
    reads = client.reads
    assert asyncio.run(chosen.labeler("carrito-taller")) is not None and client.reads == reads
    assert asyncio.run(chosen.labeler("cliente")) is None and client.reads == reads


# ------------------------------------------------------------ el validador


def _instance(*labels: tuple[str, str]) -> InstanceView:
    from test_flow_validator import SEGMENT_INSTANCE

    return replace(SEGMENT_INSTANCE, segment_labels=labels)


@pytest.mark.parametrize(("event", "permission"), [
    ("compra", "compra"), ("carrito", "formulario"), ("pago_fallido", "formulario"), ("intencion", "formulario")])
def test_the_chosen_label_goes_first_with_every_trigger(event: str, permission: str) -> None:
    flow = welcome(dispara={"evento": event}, entra={"permiso": permission},
                   pasos=[{"etiquetar": FREE}, welcome()["pasos"][0]])
    codes = found(run_new(flow, key="taller", instance=_instance((FREE, "libre"))))
    assert not {code for code in codes if "etiquetar" in code or "label" in code or code == "invalid_value"}
    # Con el flag apagado la etiqueta no esta en la vista.
    assert "invalid_value" in found(run_new(flow, key="taller"))


def test_a_purchase_can_carry_the_chosen_label_and_the_client() -> None:
    step = welcome()["pasos"][0]
    view = _instance((FREE, "libre"), ("otra", "libre"))
    good = found(run_new(welcome(pasos=[{"etiquetar": FREE}, step, {"etiquetar": "cliente"}]), instance=view))
    assert not {code for code in good if "etiquetar" in code}
    for steps in ([step, {"etiquetar": FREE}], [{"etiquetar": FREE}, {"etiquetar": "otra"}, step]):
        assert "etiquetar_segment_not_before_template" in found(run_new(welcome(pasos=steps), instance=view))
    for steps in ([{"etiquetar": "cliente"}, step], [step, {"etiquetar": "cliente"}, {"etiquetar": "cliente"}]):
        assert "etiquetar_not_after_template" in found(run_new(welcome(pasos=steps), instance=view))


# ------------------------------------------------------------ el motor


def _plan(label: str | None, *, segments: tuple[Any, ...] = (), now: datetime = NOW,
          macros: tuple[dict[str, Any], ...] = ()) -> tuple[Any, _Macros]:
    chosen, client = _chosen(*macros)
    source = StaticSegmentLabels(segments, {segment.label: _Labeler(segment.label) for segment in segments})
    labels = NativeSegmentLabels(source=source, clock=lambda: now, chosen=chosen)
    return asyncio.run(labels.plan(_SegmentAuthority(label=label), action_id="a")), client


def test_a_label_that_is_not_of_a_campaign_is_put_and_does_not_keep_the_agent() -> None:
    plan, _ = _plan(FREE, macros=(_add(FREE, 51),))
    assert plan.segment.origin == ORIGIN_CHOSEN
    assert asyncio.run(plan.before_send(200)) == "added"
    assert plan.agent_keeps is False


@pytest.mark.parametrize("label", ["cliente", None, "sin-macro"])
def test_without_a_usable_label_there_is_no_plan(label: str | None) -> None:
    assert _plan(label)[0] is None


def test_the_campaign_label_is_put_before_it_starts_and_after_it_ends() -> None:
    campaign = _segment(keeps_agent=True)
    assert campaign.valid_from is not None and campaign.valid_until is not None
    for now, keeps in ((campaign.valid_from - timedelta(days=1), True), (campaign.valid_from, True),
                       (campaign.valid_until, False)):
        plan, client = _plan(campaign.label, segments=(campaign,), now=now)
        assert plan.agent_keeps is False  # todavia no se puso
        asyncio.run(plan.before_send(200))
        assert plan.agent_keeps is keeps
        assert client.reads == 0
    # Una campana sin entra_por_etiqueta: la compra pausa al agente como siempre.
    plan, _ = _plan(campaign.label, segments=(replace(campaign, keeps_agent=False),), now=campaign.valid_from)
    asyncio.run(plan.before_send(200))
    assert plan.agent_keeps is False


def test_the_client_after_a_chosen_label_is_put_too() -> None:
    authority = _SegmentAuthority()
    tail = asyncio.run(authority.get_flow_engine_native_step_tail("a"))
    assert tail is not None
    client = _Labeler("cliente")

    async def read(_action: str) -> Any:
        return replace(tail, etiquetar=LABEL, etiquetas=(LABEL, "cliente"))

    async def only_first(_action: str) -> Any:
        return replace(tail, etiquetar=LABEL, etiquetas=(LABEL,))

    class _Notes:
        async def ensure_marked_private_note(self, **_: object) -> bool:
            return True

    def run(reader: Any) -> str:
        return asyncio.run(apply_native_tail(
            SimpleNamespace(get_flow_engine_native_step_tail=reader),  # type: ignore[arg-type]
            action_id=ACTION_ID, conversation_id=200, inbox_id=11, labeler=client, notes=_Notes()))

    assert run(only_first) == "sin_cola" and client.seen == []
    assert run(read) != "sin_cola" and client.seen == [200]


def _dispatch(tmp_path: Path, *, keeps_agent: bool, permission: str = NATIVE_PURCHASE_PERMISSION,
              failures: int = 0) -> tuple[_SegmentChatwoot, _PauseChatwoot]:
    authority = _SegmentAuthority(step=_step(entry_permission=permission))
    for name in ("action", "attempt", "context"):
        setattr(authority, name, replace(getattr(authority, name), action_id=ACTION_ID))
    chatwoot = _SegmentChatwoot(failures=failures)
    dispatcher = _dispatcher(authority, chatwoot, tmp_path)
    segment = _segment(keeps_agent=keeps_agent)
    labeler = ProductLabeler(client=chatwoot.client(), label=segment.label, macro_id=SEGMENT_MACRO_ID)
    dispatcher._native_segment_labels = NativeSegmentLabels(
        source=StaticSegmentLabels([segment], {segment.label: labeler}),
        clock=lambda: datetime(2026, 11, 25, tzinfo=UTC), chosen=_chosen()[0])
    pause = _PauseChatwoot()
    dispatcher._purchase_pause_after_native_welcome = _maribel_pause(pause, inbox_id=11)
    _run(dispatcher)
    assert len(_templates(chatwoot)) == 1
    return chatwoot, pause


def test_the_buyer_is_labeled_before_the_welcome_and_stays_with_the_agent(tmp_path: Path) -> None:
    chatwoot, pause = _dispatch(tmp_path, keeps_agent=True)
    assert chatwoot.order() == ["segmento", "plantilla"]
    assert pause.paused == []


def test_the_buyer_stays_when_the_label_lands_on_the_second_try(tmp_path: Path) -> None:
    chatwoot, pause = _dispatch(tmp_path, keeps_agent=True, failures=1)
    assert chatwoot.order() == ["segmento", "plantilla", "segmento"]
    assert pause.paused == []


def test_without_the_label_or_the_campaign_the_buyer_is_paused_as_always(tmp_path: Path) -> None:
    _, pause = _dispatch(tmp_path / "a", keeps_agent=True, failures=2)
    assert [call["conversation_id"] for call in pause.paused] == [200]
    _, pause = _dispatch(tmp_path / "b", keeps_agent=False)
    assert [call["conversation_id"] for call in pause.paused] == [200]


def test_the_cart_is_labeled_before_its_template(tmp_path: Path) -> None:
    chatwoot, pause = _dispatch(tmp_path, keeps_agent=True, permission="formulario")
    assert chatwoot.order() == ["segmento", "plantilla"] and pause.paused == []


# ------------------------------------------------------------ la compra repetida


class _LabeledChatwoot(_PauseChatwoot):
    def __init__(self, labels: dict[int, list[str]], *, down: bool = False) -> None:
        super().__init__()
        self.labels = labels
        self.down = down

    async def get_conversation_labels(self, *, conversation_id: int) -> list[str]:
        if self.down:
            raise httpx.ConnectError("caido")
        return self.labels[conversation_id]


def _buy_again(chatwoot: _LabeledChatwoot, agent_labels: Any) -> str:
    class _Base:
        async def read_purchase_agent_pause_conversations(self, **_: object) -> Any:
            return SimpleNamespace(outcome="found", conversation_ids=tuple(chatwoot.labels))

    pause: PurchaseAgentPause = replace(_maribel_pause(chatwoot), supabase=_Base(), agent_labels=agent_labels)
    purchase = SimpleNamespace(buyer_email="a@example.test", buyer_phone=None, approved_date_ms=1797980000000)
    return asyncio.run(pause.pause_buyer(webhook_event_id=ACTION_ID, purchase=purchase))  # type: ignore[arg-type]


def test_a_second_purchase_does_not_turn_the_agent_off_in_the_campaign() -> None:
    def labels() -> frozenset[str]:
        return frozenset({LABEL})

    chatwoot = _LabeledChatwoot({9: [LABEL, "cliente"]})
    assert _buy_again(chatwoot, labels) == "campaign" and chatwoot.paused == [] and chatwoot.notes == []
    # Otra conversacion de la misma persona, sin la etiqueta, se pausa.
    chatwoot = _LabeledChatwoot({9: [LABEL], 10: ["cliente"]})
    assert _buy_again(chatwoot, labels) == "paused"
    assert [call["conversation_id"] for call in chatwoot.paused] == [10]
    # Sin campana, con el flag apagado o si Chatwoot no contesta, se pausa como siempre.
    for current, down in ((lambda: frozenset(), False), (None, False), (labels, True)):
        chatwoot = _LabeledChatwoot({9: [LABEL]}, down=down)
        assert _buy_again(chatwoot, current) == "paused" and len(chatwoot.paused) == 1


# ------------------------------------------------------------ la campana


def test_a_campaign_can_be_entered_only_by_its_label() -> None:
    parsed = parse_campaign(_label_draft(), label_entry=True)
    assert parsed["entra_por_etiqueta"] is True and "palabras_clave" not in parsed
    both = parse_campaign(_draft(entra_por_etiqueta=True), label_entry=True)
    assert both["palabras_clave"] == ["Black November"] and both["entra_por_etiqueta"] is True
    # false no se guarda: es la campana de siempre, y sin otra puerta no entra nadie.
    assert parse_campaign(_draft(entra_por_etiqueta=False), label_entry=True) == parse_campaign(_draft())
    for draft, field, problem in (
        ({**_label_draft(), "entra_por_etiqueta": False}, "palabras_clave", "keyword_or_question_required"),
        ({**_label_draft(), "entra_por_etiqueta": "si"}, "entra_por_etiqueta", "not_a_boolean"),
    ):
        with pytest.raises(CampaignInvalid) as caught:
            parse_campaign(draft, label_entry=True)
        assert (caught.value.reason["field"], caught.value.reason["problem"]) == (field, problem)


class _Store:
    def __init__(self, draft: dict[str, Any]) -> None:
        self.row = {"revision": 1, "status": "borrador", "segment_version": 1, "draft": draft}
        self.saved: list[dict[str, Any]] = []
        self.validated = 0

    async def save_campaign(self, _refs: object, *, draft: dict[str, Any], **_: Any) -> dict[str, Any]:
        self.saved.append(draft)
        return {"ok": True, "campaign_id": CAMPAIGN, "revision": 1, "status": "borrador"}

    async def get_campaign(self, _refs: object, _campaign_id: str) -> dict[str, Any]:
        return self.row

    async def record_validation(self, *_: Any, **__: Any) -> dict[str, Any]:
        self.validated += 1
        return {"ok": True, "status": "validada"}


class _Chatwoot:
    async def get_macro_actions(self, *, macro_id: int) -> list[dict[str, Any]]:
        return [{"action_name": "add_label", "action_params": [LABEL]}]

    async def get_inbox(self, *, inbox_id: int) -> dict[str, Any]:
        return {}


def _routes(context: Any, store: _Store) -> TestClient:
    app = FastAPI()

    @app.exception_handler(EntryRefused)
    async def refused(_request: Request, error: EntryRefused) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": error.code, "reason": error.reason})

    register_agent_campaign_routes(app, token="c" * 48, store=store, chatwoot=_Chatwoot(), context=context,
                                   approval_origin="https://bridge.example.org", git_sha="a" * 40)
    return TestClient(app, headers={"Authorization": "Bearer " + "c" * 48})


def test_writing_a_campaign_has_to_say_if_a_flow_brings_people_in(tmp_path: Path) -> None:
    # Con el modelo real: el flujo de la compra ponia la etiqueta y la campana no lo decia, y la compra pausaba al agente.
    store = _Store({})
    context = replace(_context(tmp_path), label_entry_enabled=True)
    client = _routes(context, store)
    body = {"purpose": "El taller", "requested_by": {"slack_user": "U01ASKER00"}}
    for path, extra in (("campaigns/preview", {}), ("campaigns", body)):
        url = f"/internal/automation-expert/v1/{path}"
        refused = client.post(url, json={"campaign": _draft(), **extra})
        assert refused.status_code == 422 and refused.json()["detail"] == "campaign_invalid"
        assert refused.json()["reason"] == {"field": "entra_por_etiqueta", "problem": "say_true_or_false"}
        for value in (True, False):
            assert client.post(url, json={"campaign": _draft(entra_por_etiqueta=value), **extra}).status_code < 300
    assert [draft.get("entra_por_etiqueta") for draft in store.saved] == [True, None]
    # Con el flag apagado no se pide.
    off = _routes(replace(context, label_entry_enabled=False), store)
    assert off.post("/internal/automation-expert/v1/campaigns/preview", json={"campaign": _draft()}).status_code == 200


def test_a_campaign_saved_without_saying_it_still_validates_and_serves(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SETTER_VERSION", "1.57.0")
    monkeypatch.setenv("GIT_SHA", "a" * 40)
    context = replace(_context(tmp_path), label_entry_enabled=True)
    store = _Store(parse_campaign(_draft()))
    answer = _routes(context, store).post(f"/internal/automation-expert/v1/campaigns/{CAMPAIGN}/validate", json={
        "revision": 1, "requested_by": {"slack_user": "U01ASKER00"}})
    assert answer.status_code == 200 and store.validated == 1, answer.text
    body = parse_campaign(_draft())
    row = {**_label_row(context), "draft": body, "check_sha": expected_check_sha(body, version=1, context=context)}
    live = _live(context, _Db([row]))
    asyncio.run(live.refresh())
    assert "served=1" in live.status_line()


def test_with_the_flag_off_the_campaign_says_why() -> None:
    with pytest.raises(CampaignInvalid) as caught:
        parse_campaign(_label_draft())
    assert caught.value.code == "campaign_invalid"
    assert caught.value.reason == {"field": "entra_por_etiqueta", "problem": "label_entry_not_enabled"}


def test_who_has_the_label_gets_the_campaign_only_while_it_runs(tmp_path: Path) -> None:
    context = replace(_context(tmp_path), label_entry_enabled=True)
    live = _live(context, _Db([_label_row(context, hasta="2026-12-01T00:00:00-06:00")]))
    assert asyncio.run(live.refresh()) is True
    start, end = datetime(2026, 11, 20, 6, tzinfo=UTC), datetime(2026, 12, 1, 6, tzinfo=UTC)
    for now, active in ((start - timedelta(seconds=1), 0), (start, 1), (end - timedelta(seconds=1), 1), (end, 0)):
        assert len(live.select(labels={LABEL, "cliente"}, now=now).active) == active
    assert live.select(labels={"cliente"}, now=NOW).active == ()


def _setup(tmp_path: Path, *, entry: bool = True, macros: _Macros | None = None) -> Any:
    context = replace(_context(tmp_path), label_entry_enabled=True)
    row = _label_row(context)
    if not entry:
        body = parse_campaign(_draft())
        row = {**row, "draft": body, "check_sha": expected_check_sha(body, version=1, context=context)}
    live = _live(context, _Db([row]))
    setup = segment_labels_setup(_settings(context, flow_chosen_labels_enabled=True),
                                 macros or _Macros(_add(LABEL, MACRO), _add(FREE, 51)), live=live)
    asyncio.run(live.refresh())
    asyncio.run(setup.refresh())
    return setup


def test_the_validator_and_the_ae_see_the_campaign_and_the_free_labels(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    assert setup.validator_labels(NOW) == [
        {"etiqueta": LABEL, "segmento": "black-november-2026", "estado": "vigente"},
        {"etiqueta": FREE, "segmento": FREE, "estado": "libre"}]
    seen = automation_expert_segments(setup.current_segments(), [], now=NOW, chosen=setup.chosen_labels())
    assert seen["allowed_labels"] == ["cliente", LABEL, FREE]


def test_only_a_campaign_entered_by_label_keeps_the_agent(tmp_path: Path) -> None:
    assert _setup(tmp_path / "a").agent_labels() == frozenset({LABEL})
    assert _setup(tmp_path / "b", entry=False).agent_labels() == frozenset()


def test_the_flag_needs_the_two_label_flags(tmp_path: Path) -> None:
    context = _context(tmp_path)
    for changes, live in (({}, None), ({"flow_engine_segment_labels_enabled": False}, _live(context, _Db([])))):
        with pytest.raises(ValueError, match="FLOW_CHOSEN_LABELS_ENABLED requires"):
            segment_labels_setup(_settings(context, flow_chosen_labels_enabled=True, **changes), _Macros(), live=live)


def test_the_flag_is_off_by_default_and_portable() -> None:
    assert Settings.__dataclass_fields__["flow_chosen_labels_enabled"].default is False
    assert "flow_chosen_labels_enabled" in app_module.PORTABLE_RUNTIME_BOOLEAN_CAPABILITIES


# ------------------------------------------------------------ el conjunto


STORE = {"flows": [
    {"flow_key": "bienvenida", "product_ref": "taller", "state": "cohorte", "active_version": 2, "versions": {
        "1": {"pasos": [{"plantilla": "a"}]},
        "2": {"nombre": "Bienvenida", "dispara": {"evento": "compra"}, "pasos": [{"etiquetar": LABEL}, {"plantilla": "a"}]}}},
    {"flow_key": "carrito", "product_ref": "taller", "state": "cohorte", "active_version": 1, "versions": {
        "1": {"nombre": "Carrito", "dispara": {"evento": "carrito"}, "pasos": [{"etiquetar": LABEL}, {"plantilla": "b"}]}}},
    {"flow_key": "otro", "product_ref": "taller", "state": "cohorte", "active_version": 1, "versions": {
        "1": {"pasos": [{"etiquetar": "otra"}, {"plantilla": "b"}]}}},
    {"flow_key": "sin_publicar", "product_ref": "taller", "state": "borrador", "active_version": None, "versions": {}},
]}


def test_the_flows_of_a_campaign_are_the_ones_whose_active_version_puts_its_label() -> None:
    flows = flows_that_label(STORE, LABEL)
    assert [(flow["nombre"], flow["dispara"], flow["version"]) for flow in flows] == [
        ("Bienvenida", "compra", 2), ("Carrito", "carrito", 1)]
    assert flows_that_label({}, LABEL) == []


def test_the_page_shows_the_label_door_and_the_flows() -> None:
    found_campaign = {"status": "validada", "draft": parse_campaign(_label_draft(), label_entry=True)}

    def page(flows: list[dict[str, Any]] | None) -> str:
        return render_campaign(found_campaign, CAMPAIGN, serving=None, can_publish=False, check_stale=False, flows=flows)

    shown = page(flows_that_label(STORE, LABEL))
    assert f"Quien recibe la etiqueta «{LABEL}» por un flujo." in shown
    assert "Los flujos de la campaña" in shown and "Bienvenida: " in shown and "Carrito: " in shown
    assert "Todavía ningún flujo publicado" in page([])
    assert "Los flujos de la campaña" not in page(None)
