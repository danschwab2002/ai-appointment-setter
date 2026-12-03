"""La fase exclusiva (R1, agent-campaign-phases-v1 1.1): solo el producto del lanzamiento hasta el cierre.

El dato real que la motiva (medicion del 2026-12-03, solo lectura): Maribel declara
``[[productos]]`` con Forever Young a USD 199 en su manifiesto de ``origin/main``, y
``guard_from_manifest`` suma ese precio a los permitidos de **todos** los turnos; el
agente, ademas, puede pedir el link de Forever Young. El conocimiento vigente (v10 de
Maribel, v15 de ATT1) no nombra otro producto con precio.

Fixtures:

* ``instances/maribel-980e91c-20261203``: el ``instancia.toml`` y el ``knowledge-v10.toml``
  de ``danschwab2002/setter-instancia-maribel`` en ``980e91c`` (main del 2026-12-03 05:22Z),
  sin tocar (ver su ``ORIGEN.txt``).
* ``instances/att1-85a2d1f-20261203``: el ``instancia.toml`` y el ``knowledge-v15.toml`` de
  ``setter-instancia-att1`` en ``85a2d1f`` (main del 2026-12-03 03:50Z), sin tocar.
* Las respuestas del agente son las de F2 (``price_guard/agent_replies_maribel_20261113.json``,
  casos maribel-040 y maribel-003). Donde el test cambia el monto por el de Forever Young
  (USD 199, el del manifiesto real), lo dice.
* La campana de El Protocolo de Maribel es FICTICIA en su forma (fechas, clave, textos); su
  oferta lleva los valores reales de la campana ``prueba-interna-2026-11-09`` (MXN 1397,
  7 dias). La de ATT1 es la Black real capturada (``price_guard/agent_campaigns_20261113.json``)
  partida en fases por el test.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_agent_campaign_phases import KEY, _live, _phased, _phases_context, _row
from test_agent_campaigns import CAMPAIGN
from test_price_guard_turn import (
    CONTEXT,
    _derive,
    _Hermes,
    _proposal,
    _Recorder,
    _result,
)

from bridge.agent_campaigns import (
    CampaignContext,
    CampaignInvalid,
    campaign_pieces,
    exclusive_piece_keys,
    expected_check_sha,
    load_campaign_segment,
    parse_campaign,
    phased_check_sha,
    piece_check_shas,
    pieces_preview,
)
from bridge.campaign_approval import render_campaign
from bridge.commercial_knowledge import CommercialKnowledge
from bridge.hermes import (
    EXCLUSIVE_PHASE_OTHER_PRODUCT,
    HermesShadowProcessor,
    agent_turn_failure_to_hand_off,
    retry_correction,
)
from bridge.instance_manifest import InstanceManifest
from bridge.price_guard import Amount, guard_from_manifest
from bridge.segment_knowledge import EXCLUSIVE_HEADING, SegmentCatalog, TurnSegment

FIXTURES = Path(__file__).parent / "fixtures"
MARIBEL = FIXTURES / "instances" / "maribel-980e91c-20261203"
ATT1 = FIXTURES / "instances" / "att1-85a2d1f-20261203"
MARIBEL_MANIFEST = InstanceManifest.from_toml_file(MARIBEL / "instancia.toml")
MARIBEL_BASE = CommercialKnowledge.from_toml_file(MARIBEL / "conocimiento" / "knowledge-v10.toml")
ATT1_MANIFEST = InstanceManifest.from_toml_file(ATT1 / "instancia.toml")
ATT1_BASE = CommercialKnowledge.from_toml_file(ATT1 / "conocimiento" / "knowledge-v15.toml")

USD_199 = Amount(currency="USD", value=Decimal("199"))
MXN_1397 = Amount(currency="MXN", value=Decimal("1397"))
MXN_1204_31 = Amount(currency="MXN", value=Decimal("1204.31"))
USD_47 = Amount(currency="USD", value=Decimal("47"))


def _f2(case: str) -> str:
    data = json.loads(
        (FIXTURES / "price_guard" / "agent_replies_maribel_20261113.json").read_text(encoding="utf-8")
    )
    [found] = [item for item in data["casos"] if item["caso"] == case]
    return str(found["respuesta"])


# maribel-040: «El precio es MXN 1.397, con el IVA incluido.»
GOOD_REPLY = _f2("maribel-040")
# El mismo, con el precio de Forever Young del manifiesto real (la mutacion es del test).
FOREVER_YOUNG_REPLY = GOOD_REPLY.replace("MXN 1.397", "USD 199")
# maribel-003 sin el link que agrega el bridge (con send_payment_link el reply no lleva la URL).
LINK_REPLY = _f2("maribel-003").split("\n", 1)[0]
assert "MXN 1.397" in GOOD_REPLY and "USD 199" in FOREVER_YOUNG_REPLY and "http" not in LINK_REPLY

MARIBEL_PRODUCTS = tuple(product.key for product in MARIBEL_MANIFEST.products)
assert MARIBEL_PRODUCTS == ("maribel", "forever-young")


def _maribel_context() -> CampaignContext:
    return CampaignContext(
        manifest=MARIBEL_MANIFEST,
        base=MARIBEL_BASE,
        manifest_catalog=SegmentCatalog((), len(MARIBEL_BASE.render().encode("utf-8"))),
        phases_enabled=True,
    )


def _protocolo(*, exclusive: Any = True, product: str | None = None) -> dict[str, Any]:
    """El lanzamiento de El Protocolo (ficticio en su forma; la oferta, con los valores reales)."""
    offer: dict[str, Any] = {"precio": "1397", "moneda": "MXN", "garantia": "7 días"}
    if product is not None:
        offer["producto"] = product
        offer["precio"], offer["moneda"] = "199", "USD"
    carrito: dict[str, Any] = {
        "clave": "carrito", "nombre": "Carrito abierto", "desde": "2027-01-15T15:00:00Z",
        "hasta": "2027-01-20T06:00:00Z", "oferta": offer,
        "asesoramiento": ["Con tarjeta de crédito se puede pagar a 3, 6, 9 o 12 meses."],
    }
    if exclusive is not None:
        carrito["exclusiva"] = exclusive
    return {
        "clave": "lanzamiento-protocolo-2027", "nombre": "Lanzamiento El Protocolo",
        "etiqueta": "lanzamiento-protocolo", "macro_etiqueta": 88,
        "desde": "2027-01-10T15:00:00Z", "hasta": "2027-01-20T06:00:00Z",
        "palabras_clave": ["Protocolo enero"],
        "asesoramiento": ["Es el lanzamiento de enero de El Protocolo Biohacking +."],
        "fases": [
            {"clave": "preventa", "nombre": "Preventa", "desde": "2027-01-10T15:00:00Z",
             "hasta": "2027-01-15T15:00:00Z",
             "asesoramiento": ["En la preventa se anota la lista de espera: todavía no hay link de pago."]},
            carrito,
        ],
        "bloque_minimo": {"asesoramiento": ["Es un programa digital, de por vida; se paga por Hotmart."]},
    }


def _block(draft: dict[str, Any], phase: str, context: CampaignContext | None = None) -> TurnSegment:
    context = context or _maribel_context()
    body = parse_campaign(draft, phases=True)
    [piece] = [piece for piece in campaign_pieces(body) if piece.phase == phase]
    return TurnSegment(segment=load_campaign_segment(piece.draft, version=1, context=context),
                       agent_replies_before=0)


def _maribel_processor(tmp_path: Path, hermes: _Hermes, recorder: _Recorder | None = None) -> HermesShadowProcessor:
    return HermesShadowProcessor(
        base_url="https://hermes.example.test/v1",
        api_key="test-hermes-key",
        model_name="agente-comercial",
        shadow_dir=tmp_path / "shadow",
        transport=httpx.MockTransport(hermes),
        system_prompt=MARIBEL_BASE.render(),
        provenance_recorder=recorder,
        product_keys=MARIBEL_PRODUCTS,
        price_guard=guard_from_manifest(MARIBEL_MANIFEST),
    )


def _with_product(proposal: str, product: str) -> str:
    body = json.loads(proposal)
    body["product"] = product
    return json.dumps(body, ensure_ascii=False)


def _link(product: str) -> str:
    return _with_product(_proposal(LINK_REPLY, "send_payment_link", "payment_link_requested"), product)


def _run(processor: HermesShadowProcessor, *blocks: TurnSegment) -> None:
    asyncio.run(processor.run(delivery_id="turno-71", context=dict(CONTEXT), extra_system=blocks))


# ------------------------------------------------------------------- el dato real


def test_the_real_maribel_manifest_allows_forever_young_in_every_turn_today() -> None:
    """El hueco medido el 03/12: el precio de Forever Young es permitido en todo turno."""
    guard = guard_from_manifest(MARIBEL_MANIFEST)
    assert guard.structured == frozenset({MXN_1397, USD_199})
    allowed = guard.allowed_for_turn(texts=(MARIBEL_BASE.render(),))
    assert USD_199 in allowed and MXN_1204_31 in allowed
    # Y el conocimiento vigente no nombra otro producto con precio: sus montos son los del principal.
    from bridge.price_guard import allowed_text, extract_amounts

    assert extract_amounts(allowed_text(MARIBEL_BASE.render())) == frozenset({MXN_1397, MXN_1204_31})
    assert extract_amounts(allowed_text(ATT1_BASE.render())) == frozenset({USD_47})
    assert ATT1_MANIFEST.products == ()


# ------------------------------------------------------------------- la forma


def test_a_phase_keeps_exclusiva_only_when_it_is_true() -> None:
    marked = parse_campaign(_protocolo(exclusive=True), phases=True)
    assert marked["fases"][1]["exclusiva"] is True
    unmarked = parse_campaign(_protocolo(exclusive=False), phases=True)
    assert unmarked == parse_campaign(_protocolo(exclusive=None), phases=True)
    assert "exclusiva" not in unmarked["fases"][1]
    assert exclusive_piece_keys(marked) == ("lanzamiento-protocolo-2027--carrito",)
    assert exclusive_piece_keys(unmarked) == ()


@pytest.mark.parametrize("value", ["si", 1, None])
def test_exclusiva_has_to_be_a_boolean(value: object) -> None:
    draft = _protocolo()
    draft["fases"][1]["exclusiva"] = value
    with pytest.raises(CampaignInvalid) as error:
        parse_campaign(draft, phases=True)
    assert error.value.reason == {"field": "fases[1].exclusiva", "problem": "not_a_boolean"}


def test_the_minimal_block_and_a_campaign_without_phases_cannot_be_exclusive() -> None:
    draft = _protocolo()
    draft["bloque_minimo"]["exclusiva"] = True
    with pytest.raises(CampaignInvalid) as error:
        parse_campaign(draft, phases=True)
    assert error.value.reason["field"] == "bloque_minimo"
    flat = {key: value for key, value in _protocolo().items() if key not in ("fases", "bloque_minimo")}
    with pytest.raises(CampaignInvalid):
        parse_campaign({**flat, "exclusiva": True}, phases=True)


# ------------------------------------------------- sin exclusiva, byte a byte igual

# Calculados con el codigo de ec92dc97 (main del 2026-12-03, antes de la fase exclusiva) sobre
# ``_phased()`` de ``test_agent_campaign_phases``: ``expected_check_sha`` y el sha256 de cada render.
BEFORE_CHECK_SHA = "17e66f4e3c1265e263c6a6641c80eba95f25a2337f923b87fd5182c0b71540b8"
BEFORE_RENDER_SHA256 = {
    "black-november-2026--preventa": "abedf18a1132e823c4677d04c94777be54ca9b4d94897152a37dfd99fdd3a5a0",
    "black-november-2026--carrito": "34cb31f5f7f3b4b75ceb5e778180d71c62b1286a7b1bbda39892e9b484ffc102",
    "black-november-2026--ultimo-dia": "937cb01006c864f6e64c90119d8a1f6c402c095cb0011f614f821d5125e8367d",
    "black-november-2026--minimo": "867a27c36a514fc51f51b0e7baeec573362d0826c811b89c7a6022a3658c10e6",
}



def test_a_campaign_without_exclusiva_renders_previews_and_hashes_as_before(tmp_path: Path) -> None:
    """Todas las campanas de hoy: ningun render, ninguna vista previa ni huella cambia."""
    context = _phases_context(tmp_path)
    body = parse_campaign(_phased(), phases=True)
    shas = piece_check_shas(body, version=1, context=context)
    # La huella es la del contrato 1.0: sin la clave «exclusivas».
    assert expected_check_sha(body, version=1, context=context) == phased_check_sha(shas)
    # Los valores que daba el codigo de ec92dc97 (main antes de este cambio) para esta misma
    # campana, calculados corriendo ese arbol: la huella y el sha256 del render de cada pieza.
    assert expected_check_sha(body, version=1, context=context) == BEFORE_CHECK_SHA
    renders = {}
    for piece in campaign_pieces(body):
        assert not piece.exclusive
        segment = load_campaign_segment(piece.draft, version=1, context=context)
        assert not segment.knowledge.exclusive
        assert EXCLUSIVE_HEADING not in segment.rendered
        renders[piece.key] = hashlib.sha256(segment.rendered.encode("utf-8")).hexdigest()
    assert renders == BEFORE_RENDER_SHA256
    assert all("exclusiva" not in entry for entry in pieces_preview(body, context=context) or [])


def test_a_campaign_without_exclusiva_keeps_the_guard_and_the_link_of_today(tmp_path: Path) -> None:
    """La misma respuesta con USD 199 y el link de Forever Young salen como hoy, al primer intento."""
    block = _block(_protocolo(exclusive=None), "carrito")
    for name, answers in (("precio", [_proposal(FOREVER_YOUNG_REPLY)]), ("link", [_link("forever-young")])):
        hermes = _Hermes(answers)
        recorder = _Recorder()
        processor = _maribel_processor(tmp_path / name, hermes, recorder)
        _run(processor, block)
        assert len(hermes.requests) == 1
        stored = _result(tmp_path / name)
        assert stored["status"] == "completed"
        assert recorder.turns[0].context_added["price_guard"]["outcome"] == "passed"


# ------------------------------------------------------------- el render y la huella


def test_only_the_exclusive_phase_carries_the_fixed_section(tmp_path: Path) -> None:
    context = _maribel_context()
    marked = parse_campaign(_protocolo(), phases=True)
    unmarked = parse_campaign(_protocolo(exclusive=None), phases=True)
    for with_flag, without_flag in zip(campaign_pieces(marked), campaign_pieces(unmarked)):
        rendered = load_campaign_segment(with_flag.draft, version=1, context=context).rendered
        plain = load_campaign_segment(without_flag.draft, version=1, context=context).rendered
        if with_flag.phase == "carrito":
            assert rendered.startswith(plain.rstrip("\n"))
            assert rendered.endswith(
                f"\n\n{EXCLUSIVE_HEADING}\n\nHasta el cierre de esta fase no ofrezcas ni nombres otro producto "
                "ni su precio, aunque la persona diga que no tiene el dinero o pregunte por algo más barato: "
                "ofrecé las formas de pago de este bloque y pedí su enlace. Si insiste en otro producto, "
                "decile que hoy la propuesta es esta, sin nombrarlo. Esto sí cambia el enlace de pago: en "
                "esta fase solo sale el de este producto.\n"
            )
        else:
            # La preventa y el bloque minimo (despues del cierre se puede ofrecer otro) no cambian.
            assert rendered == plain


def test_marking_a_phase_exclusive_changes_the_approved_fingerprint(tmp_path: Path) -> None:
    """Lo aprobado es con o sin exclusividad: una fila aprobada sin ella no se sirve marcada."""
    context = _phases_context(tmp_path)
    draft = _phased()
    draft["fases"][1]["exclusiva"] = True
    body = parse_campaign(draft, phases=True)
    plain = parse_campaign(_phased(), phases=True)
    marked_sha = expected_check_sha(body, version=1, context=context)
    assert marked_sha != expected_check_sha(plain, version=1, context=context)
    # Las huellas de cada pieza no cambian: el juez lee el TOML del segmento, que no lleva la marca.
    assert piece_check_shas(body, version=1, context=context) == piece_check_shas(plain, version=1, context=context)
    assert marked_sha == phased_check_sha(piece_check_shas(body, version=1, context=context),
                                          exclusive=(f"{KEY}--carrito",))

    catalog, *_ = _live(context, [_row(context, draft)])
    carrito = [segment for segment in catalog.segments if segment.key == f"{KEY}--carrito"]
    assert len(carrito) == 1 and carrito[0].knowledge.exclusive and EXCLUSIVE_HEADING in carrito[0].rendered
    assert [segment.key for segment in catalog.segments if segment.knowledge.exclusive] == [f"{KEY}--carrito"]

    stale = _row(context, draft, check_sha=expected_check_sha(plain, version=1, context=context))
    catalog, *_ = _live(context, [stale])
    assert catalog.segments == ()


def test_the_preview_and_the_approval_page_say_exclusiva() -> None:
    context = _maribel_context()
    body = parse_campaign(_protocolo(), phases=True)
    preview = pieces_preview(body, context=context)
    assert preview is not None
    assert [entry.get("exclusiva") for entry in preview] == [None, True, None]
    found = {"status": "validada", "effective_status": "validada", "draft": body, "valid_from": body["desde"],
             "valid_until": body["hasta"], "validation": {"preview": {"render": "x", "piezas": preview}}}
    page = render_campaign(found, CAMPAIGN, serving=None, can_publish=False, check_stale=False, time_zone="UTC")
    assert page.count("<strong>Exclusiva:</strong>") == 1
    assert page.index("Fase: Carrito abierto") < page.index("<strong>Exclusiva:</strong>")
    plain = parse_campaign(_protocolo(exclusive=None), phases=True)
    found["draft"] = plain
    found["validation"] = {"preview": {"render": "x", "piezas": pieces_preview(plain, context=context)}}
    assert "Exclusiva" not in render_campaign(found, CAMPAIGN, serving=None, can_publish=False, check_stale=False,
                                              time_zone="UTC")


# ------------------------------------------------------------------ la guarda (a)


def test_an_exclusive_turn_of_the_principal_allows_the_piece_its_product_and_the_base() -> None:
    guard = guard_from_manifest(MARIBEL_MANIFEST)
    block = _block(_protocolo(), "carrito")
    allowed = guard.allowed_for_exclusive_turn(product="maribel", blocks=(block,), context=CONTEXT,
                                               principal="maribel", texts=(MARIBEL_BASE.render(),))
    # El base es del principal: entra su MXN 1.204,31 (knowledge-v10.toml:264). Forever Young no.
    assert allowed == frozenset({MXN_1397, MXN_1204_31})
    assert guard.blocked(FOREVER_YOUNG_REPLY, allowed) == (USD_199,)
    assert guard.blocked(GOOD_REPLY, allowed) == ()


# maribel-040 con el monto sin IVA que el v10 manda decir desde otros paises (la mutacion es
# del test: F2 no trae ninguna respuesta real con ese monto).
SIN_IVA_REPLY = GOOD_REPLY.replace("MXN 1.397, con el IVA incluido", "MXN 1.204,31 más impuestos")


@pytest.mark.parametrize(("product", "requests", "outcome"), [(None, 1, "passed"), ("forever-young", 2, "handoff")])
def test_the_base_amount_passes_in_the_principal_phase_and_not_in_another_product_phase(
    tmp_path: Path, product: str | None, requests: int, outcome: str
) -> None:
    assert "MXN 1.204,31" in SIN_IVA_REPLY
    hermes = _Hermes([_proposal(SIN_IVA_REPLY)] * requests)
    recorder = _Recorder()
    _run(_maribel_processor(tmp_path, hermes, recorder), _block(_protocolo(product=product), "carrito"))
    assert len(hermes.requests) == requests
    record = recorder.turns[0].context_added["price_guard"]
    assert record["outcome"] == outcome
    if product is not None:
        assert record["attempts"][0]["blocked"] == [{"monto": "1204.31", "moneda": "MXN"}]


def test_an_exclusive_phase_of_forever_young_allows_its_price_and_not_the_principal() -> None:
    guard = guard_from_manifest(MARIBEL_MANIFEST)
    block = _block(_protocolo(product="forever-young"), "carrito")
    from bridge.price_guard import exclusive_product

    assert exclusive_product((block,), "maribel") == "forever-young"
    allowed = guard.allowed_for_exclusive_turn(product="forever-young", blocks=(block,), context=CONTEXT)
    assert allowed == frozenset({USD_199})


def test_the_other_segments_of_the_turn_do_not_count_in_an_exclusive_turn() -> None:
    guard = guard_from_manifest(MARIBEL_MANIFEST)
    exclusive = _block(_protocolo(), "carrito")
    other = _block(_protocolo(exclusive=None, product="forever-young"), "carrito")
    allowed = guard.allowed_for_exclusive_turn(product="maribel", blocks=(exclusive, other), context=CONTEXT)
    assert USD_199 not in allowed


def test_the_exclusive_turn_in_att1_keeps_the_principal_price(tmp_path: Path) -> None:
    """ATT1 no declara [[productos]]: el principal es el unico producto y su USD 47 sigue permitido."""
    context = CampaignContext(manifest=ATT1_MANIFEST, base=ATT1_BASE,
                              manifest_catalog=SegmentCatalog((), len(ATT1_BASE.render().encode("utf-8"))),
                              phases_enabled=True, offer_link_enabled=True)
    row = json.loads((FIXTURES / "price_guard" / "agent_campaigns_20261113.json").read_text(encoding="utf-8"))["att1"][0]
    black = dict(row["draft"])
    offer = black.pop("oferta")
    offer.pop("codigo_oferta")  # sin el flag del link con oferta en este test
    black.update({"desde": "2026-11-12T17:00:00+00:00", "hasta": "2026-12-01T06:00:00+00:00",
                  "fases": [{"clave": "carrito", "nombre": "Carrito", "desde": "2026-11-12T17:00:00+00:00",
                             "hasta": "2026-12-01T06:00:00+00:00", "oferta": offer, "exclusiva": True}],
                  "bloque_minimo": {"asesoramiento": ["Es un programa digital."]}})
    block = _block(black, "carrito", context)
    guard = guard_from_manifest(ATT1_MANIFEST)
    allowed = guard.allowed_for_exclusive_turn(product=None, blocks=(block,), context=CONTEXT)
    assert allowed == frozenset({USD_47})
    # Sin [[productos]] no hay otro link: el pedido del link pasa como siempre.
    hermes = _Hermes([_proposal("El Black cuesta USD 47. Te envío el enlace:", "send_payment_link",
                                "payment_link_requested")])
    processor = HermesShadowProcessor(
        base_url="https://hermes.example.test/v1", api_key="test-hermes-key", model_name="agente-comercial",
        shadow_dir=tmp_path / "shadow", transport=httpx.MockTransport(hermes), system_prompt=ATT1_BASE.render(),
        price_guard=guard,
    )
    _run(processor, block)
    assert len(hermes.requests) == 1 and _result(tmp_path)["status"] == "completed"


def test_without_products_the_exclusive_product_is_the_principal_whatever_the_offer_says(tmp_path: Path) -> None:
    """La Black real de ATT1 trae ``producto = "alimenta-tu-tiroides"`` sin [[productos]] en el manifiesto.

    El test le cambia el precio de la fase a USD 37 (la mutacion es del test): el USD 47 de siempre
    sale del manifiesto del principal, no de la pieza.
    """
    context = CampaignContext(manifest=ATT1_MANIFEST, base=ATT1_BASE,
                              manifest_catalog=SegmentCatalog((), len(ATT1_BASE.render().encode("utf-8"))),
                              phases_enabled=True)
    row = json.loads((FIXTURES / "price_guard" / "agent_campaigns_20261113.json").read_text(encoding="utf-8"))["att1"][0]
    black = dict(row["draft"])
    offer = dict(black.pop("oferta"), precio="37")
    offer.pop("codigo_oferta")
    assert offer["producto"] == "alimenta-tu-tiroides"
    black.update({"desde": "2026-11-12T17:00:00+00:00", "hasta": "2026-12-01T06:00:00+00:00",
                  "fases": [{"clave": "carrito", "nombre": "Carrito", "desde": "2026-11-12T17:00:00+00:00",
                             "hasta": "2026-12-01T06:00:00+00:00", "oferta": offer, "exclusiva": True}],
                  "bloque_minimo": {"asesoramiento": ["Es un programa digital."]}})
    hermes = _Hermes([_proposal("Alimenta Tu Tiroides cuesta USD 47.")])
    recorder = _Recorder()
    processor = HermesShadowProcessor(
        base_url="https://hermes.example.test/v1", api_key="test-hermes-key", model_name="agente-comercial",
        shadow_dir=tmp_path / "shadow", transport=httpx.MockTransport(hermes), system_prompt=ATT1_BASE.render(),
        provenance_recorder=recorder, price_guard=guard_from_manifest(ATT1_MANIFEST),
    )
    _run(processor, _block(black, "carrito", context))
    assert len(hermes.requests) == 1
    assert recorder.turns[0].context_added["price_guard"]["outcome"] == "passed"


# ------------------------------------------------------- el turno del agente (a y b)


def test_forever_young_price_in_an_exclusive_turn_is_retried(tmp_path: Path) -> None:
    hermes = _Hermes([_proposal(FOREVER_YOUNG_REPLY), _proposal(GOOD_REPLY)])
    recorder = _Recorder()
    _run(_maribel_processor(tmp_path, hermes, recorder), _block(_protocolo(), "carrito"))
    assert len(hermes.requests) == 2
    correction = hermes.requests[1]["messages"][-1]["content"]
    assert "USD 199" in correction and "MXN 1.397" in correction and "MXN 1.204,31" in correction
    assert _result(tmp_path)["proposal"]["reply"] == GOOD_REPLY  # type: ignore[index]
    assert recorder.turns[0].context_added["price_guard"]["outcome"] == "retried_ok"


def test_the_link_of_another_product_is_retried_without_handing_off(tmp_path: Path) -> None:
    hermes = _Hermes([_link("forever-young"), _link("maribel")])
    _run(_maribel_processor(tmp_path, hermes), _block(_protocolo(), "carrito"))
    assert len(hermes.requests) == 2
    assert hermes.requests[1]["messages"][-1]["content"] == retry_correction(EXCLUSIVE_PHASE_OTHER_PRODUCT)
    stored = _result(tmp_path)
    assert stored["status"] == "completed" and stored["proposal"]["product"] == "maribel"  # type: ignore[index]


def test_the_link_of_another_product_twice_fails_with_its_own_reason(tmp_path: Path) -> None:
    hermes = _Hermes([_link("forever-young"), _link("forever-young")])
    processor = _maribel_processor(tmp_path, hermes)
    _run(processor, _block(_protocolo(), "carrito"))
    stored = _result(tmp_path)
    assert stored["status"] == "failed" and stored["reason"] == EXCLUSIVE_PHASE_OTHER_PRODUCT
    # El link de otro producto no se le pasa al equipo para que lo mande.
    assert "payment_link_requested" not in stored and "payment_link_product" not in stored
    assert agent_turn_failure_to_hand_off(processor, delivery_id="turno-71") == EXCLUSIVE_PHASE_OTHER_PRODUCT


def test_the_link_of_the_campaign_product_passes_at_the_first_attempt(tmp_path: Path) -> None:
    hermes = _Hermes([_link("maribel")])
    _run(_maribel_processor(tmp_path, hermes), _block(_protocolo(), "carrito"))
    assert len(hermes.requests) == 1 and _result(tmp_path)["status"] == "completed"


def test_the_preventa_of_the_same_campaign_is_not_exclusive(tmp_path: Path) -> None:
    hermes = _Hermes([_link("forever-young")])
    _run(_maribel_processor(tmp_path, hermes), _block(_protocolo(), "preventa"))
    assert len(hermes.requests) == 1 and _result(tmp_path)["status"] == "completed"


class _ExclusiveTurn(HermesShadowProcessor):
    """El procesador real con la fase exclusiva en el turno (el bridge de prueba no tiene catalogo)."""

    async def run(self, *, delivery_id: str, context: dict[str, object], extra_system: Any = ()) -> None:
        await super().run(delivery_id=delivery_id, context=context,
                          extra_system=(_block(_protocolo(), "carrito"),))


def test_the_bridge_hands_off_with_exclusive_phase_other_product(tmp_path: Path) -> None:
    hermes = _Hermes([_link("forever-young"), _link("forever-young")])
    processor = _ExclusiveTurn(
        base_url="https://hermes.example.test/v1", api_key="test-hermes-key", model_name="agente-comercial",
        shadow_dir=tmp_path / "shadow", transport=httpx.MockTransport(hermes), system_prompt=MARIBEL_BASE.render(),
        product_keys=MARIBEL_PRODUCTS,
    )
    chatwoot, supabase = _derive(tmp_path, processor)
    assert chatwoot.reply_calls == []  # ni la respuesta ni el link salen
    assert [call["detail_reason_code"] for call in supabase.handoff_calls] == [EXCLUSIVE_PHASE_OTHER_PRODUCT]
    assert chatwoot.notes == []  # no es la nota de la guarda: ese link no se manda


def test_the_fixture_dates_are_the_captured_ones() -> None:
    origin = (MARIBEL / "ORIGEN.txt").read_text(encoding="utf-8")
    assert "980e91c8101569f97f26dab476856de544e5c6bb" in origin
    assert "85a2d1f21f071589d04aeed5537c79d4fcaea8e8" in (ATT1 / "ORIGEN.txt").read_text(encoding="utf-8")
    assert "2026-12-03" in origin
