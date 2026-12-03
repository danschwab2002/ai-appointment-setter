"""P7: el formulario de registro sin un PR por evento (own-forms-v1, «Evento libre»).

Un formulario de registro declarado una vez con ``evento = "libre"`` toma la clave del evento y la pagina
de gracias de la landing (``data-setter-evento`` y ``data-setter-gracias``). El bridge valida la clave con
el patron de siempre y la pagina contra ``origenes``, y manda la clave a la misma entrada de la base
(``p_registration_event``, D-43.6). La base no cambia.

Lo que se prueba:

* el manifiesto: ``evento = "libre"`` carga sin clave fija y exige ``origenes``, ``gracias_url`` y
  ``usar_core = false``; un registro con evento fijo carga igual que antes;
* la validacion de la clave y la regla de la pagina de gracias, la misma en Python y en ``embed.js``;
* el patron de la clave es el de la base y el del esquema de flujos, y la base admite sin mandar nada
  cuando ningun flujo confirma esa clave (``ruta = sin_flujo``, leido del SQL de 20261127500000; lo
  ejecuta ``validate_own_forms_registration_confirmation.mjs`` con «otro evento»);
* el bridge: dos landings con dos eventos sobre el mismo formulario, cada envio con su clave y su pagina;
  un evento inventado entra sin flujo; una clave o una pagina mala se rechaza sin guardar nada;
* byte a byte: un registro con evento fijo y un formulario de precheckout no leen lo que mande el
  navegador, y su ``embed.js`` es el de la v1.48.1;
* ``embed.js`` del evento libre en un navegador simulado (el harness de ``test_own_forms_embed``).

Dato real: el envio es la forma del de prueba de ``att1-org-b`` (``test_own_forms.BUYER``, del
``lead.precheckout`` capturado el 16/11 en att1-db, comprador sintetico) y la instancia es la de ATT1.
``evento`` y ``gracias`` no vienen de un borde externo: los pone nuestro ``embed.js`` leyendo dos atributos
que escribe el equipo en la landing.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from test_flow_engine_native_intent import ATT1_INSTANCE, _engine, _RouteAuthority
from test_instance_wiring import _first_contact_app, _first_contact_settings
from test_own_forms import BUYER, FORM, att1_with_forms
from test_own_forms_embed import FALLBACK, NODE, SUBMIT_URL, run

from bridge.flow_definition import _REGISTRATION_EVENT
from bridge.instance_manifest import (
    OWN_FORM_DEFAULT_DISCLAIMER,
    OWN_FORM_KIND_REGISTRATION,
    ManifestError,
    OwnForm,
)
from bridge.own_forms import (
    FREE_EVENT_KEY,
    OwnFormRejection,
    OwnFormSubmission,
    free_registration_target,
    landing_thanks_page,
    render_embed_js,
)
from bridge.supabase import PrecheckoutAdmissionResult

ROOT = Path(__file__).resolve().parents[1]
needs_node_rule = pytest.mark.skipif(NODE is None, reason="node no esta instalado")
SITE = "https://site.metodoraizana.com.mx"
BASE = "https://setter-att1.example"
THANKS = f"{SITE}/gracias"
FIXED_EVENT = "clase-28-11"
SUBMISSION_ID = "00000000-0000-4000-8000-00000000a707"
INTENT_ID = "00000000-0000-4000-8000-00000000b707"

FREE = {
    "clave": "att1-registro",
    "landing_id": "alimenta-tu-tiroides",
    "origenes": [SITE],
    "tipo": "registro",
    "evento": "libre",
    "gracias_url": THANKS,
    "usar_core": False,
}


def _free_form() -> OwnForm:
    return att1_with_forms([FREE]).own_forms[0]


# -- El manifiesto ------------------------------------------------------------------------------------------


def test_the_manifest_reads_a_free_event_registration() -> None:
    form = _free_form()
    assert form.is_registration and form.free_event
    assert form.registration_event is None
    assert (form.thanks_url, form.origins, form.use_core) == (THANKS, (SITE,), False)


def test_a_fixed_event_registration_loads_as_before() -> None:
    form = att1_with_forms([{**FREE, "evento": FIXED_EVENT}]).own_forms[0]
    assert (form.registration_event, form.free_event) == (FIXED_EVENT, False)
    assert form == OwnForm(key="att1-registro", landing_id="alimenta-tu-tiroides",
                           disclaimer=OWN_FORM_DEFAULT_DISCLAIMER, page_title=form.page_title, origins=(SITE,),
                           thanks_url=THANKS, use_core=False, kind=OWN_FORM_KIND_REGISTRATION,
                           registration_event=FIXED_EVENT)
    assert FORM.free_event is False  # att1-org-b, el de precheckout


@pytest.mark.parametrize(("change", "message"), [
    ({"origenes": None}, 'evento = "libre" exige origenes'),
    ({"origenes": []}, 'evento = "libre" exige origenes'),
    ({"gracias_url": None}, "exige gracias_url"),
    ({"usar_core": True}, "exige usar_core = false"),
    ({"tipo": "precheckout"}, 'evento solo vale con tipo = "registro"'),
])
def test_what_a_free_event_registration_requires(change: dict, message: str) -> None:
    # None = la clave no esta.
    item = {key: value for key, value in {**FREE, **change}.items() if value is not None}
    with pytest.raises(ManifestError, match=re.escape(message)):
        att1_with_forms([item])


# -- La clave y la pagina de gracias ------------------------------------------------------------------------


def _submission(**fields: str) -> OwnFormSubmission:
    return OwnFormSubmission.from_json({"nombre": BUYER["name"], "email": BUYER["email"],
                                        "telefono": BUYER["phone"], **fields})


def test_the_event_and_the_thanks_page_come_from_the_landing() -> None:
    form = _free_form()
    target = free_registration_target(form, _submission(evento="clase-15-01", gracias=f"{SITE}/gracias-15-01?x=1"))
    assert (target.event, target.thanks_url, target.thanks_rejected) == ("clase-15-01", f"{SITE}/gracias-15-01?x=1", None)
    # Sin pagina, la del manifiesto, sin motivo: no es un error.
    target = free_registration_target(form, _submission(evento="vivo-20-01"))
    assert (target.event, target.thanks_url, target.thanks_rejected) == ("vivo-20-01", THANKS, None)


@pytest.mark.parametrize("event", [
    "", "ab", "Clase-15", "-clase", "clase_15", "clase 15", "clase-15-01 ", "a" * 41, "clase/15", "clase.15",
])
def test_an_event_key_outside_the_pattern_is_refused(event: str) -> None:
    with pytest.raises(OwnFormRejection) as refused:
        free_registration_target(_free_form(), _submission(evento=event))
    assert refused.value.code == "evento"


PORT_ORIGIN = "https://site.metodoraizana.com.mx:8443"
ORIGINS = (SITE, PORT_ORIGIN)
# La regla comun de la pagina de gracias (landing_thanks_page y el codigo de embed.js): (URL, motivo o None).
THANKS_CASES = [
    (f"{SITE}/gracias-x", None),
    ("HTTPS://site.metodoraizana.com.mx/g", None),            # el esquema sin importar mayusculas
    ("https://SITE.metodoraizana.com.mx/g", None),            # el host tampoco
    ("https://site.metodoraizana.com.mx:443/g", None),        # :443 es el puerto por defecto
    (f"{PORT_ORIGIN}/g", None),                               # un origen declarado con puerto
    ("https://site.metodoraizana.com.mx:8444/g", "origen"),   # otro puerto
    ("https://otro.example/gracias", "origen"),
    ("https://site.metodoraizana.com.mx.evil.example/g", "origen"),
    ("https://site.metodoraizana.com.mx@evil.example/g", "credenciales"),
    ("https://user:pass@site.metodoraizana.com.mx/g", "credenciales"),
    ("http://site.metodoraizana.com.mx/g", "forma"),
    ("/gracias-x", "forma"),                                  # relativa: no se resuelve contra la pagina
    ("gracias-x", "forma"),
    ("//site.metodoraizana.com.mx/g", "forma"),
    ("javascript:alert(1)", "forma"),
    ("https://site.metodoraizana.com.mx:99999/g", "forma"),
    ("https://site.metodoraizana.com.mx/gra cias", "forma"),
    (f"{SITE}/" + "x" * 2048, "forma"),
]


@pytest.mark.parametrize(("thanks", "reason"), THANKS_CASES)
def test_the_thanks_page_rule(thanks: str, reason: str | None) -> None:
    url, why, _host = landing_thanks_page(thanks, ORIGINS)
    assert (url, why) == ((thanks, None) if reason is None else (None, reason))


def test_a_bad_thanks_page_does_not_stop_the_registration() -> None:
    # Va la del manifiesto, con el motivo y el host para el log; nunca la URL.
    target = free_registration_target(_free_form(), _submission(evento="clase-15-01", gracias="/gracias-x?mail=a@b.c"))
    assert (target.event, target.thanks_url, target.thanks_rejected) == ("clase-15-01", THANKS, "forma")
    target = free_registration_target(_free_form(), _submission(evento="clase-15-01", gracias="https://otro.example/g"))
    assert (target.thanks_url, target.thanks_rejected, target.thanks_host) == (THANKS, "origen", "otro.example")


JS_RULE = r"""
'use strict';
const fs = require('fs');
const datos = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const salida = datos.casos.map((crudo) => {
  const contenedor = { getAttribute: () => crudo };
  const CONFIG = { gracias_origenes: datos.origenes };
  return eval(datos.codigo + 'null');
});
process.stdout.write(JSON.stringify(salida));
"""


@needs_node_rule
def test_embed_applies_the_same_thanks_page_rule(tmp_path: Path) -> None:
    from bridge.own_forms import _FREE_EVENT_THANKS_CODE

    cases = [thanks for thanks, _reason in THANKS_CASES] + ["", "  https://site.metodoraizana.com.mx/g"]
    (tmp_path / "datos.json").write_text(json.dumps(
        {"casos": cases, "origenes": list(ORIGINS), "codigo": _FREE_EVENT_THANKS_CODE}), encoding="utf-8")
    (tmp_path / "regla.js").write_text(JS_RULE, encoding="utf-8")
    done = subprocess.run([NODE, str(tmp_path / "regla.js"), str(tmp_path / "datos.json")],
                          capture_output=True, text=True, timeout=30, check=False)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [landing_thanks_page(raw, ORIGINS)[0] for raw in cases]


# -- La base: el patron y la admision sin flujo ------------------------------------------------------------


MIGRATION = ROOT / "supabase" / "migrations" / "20261127500000_own_forms_registration_confirmation_v1.sql"


def test_the_event_pattern_is_the_one_of_the_base_and_of_the_flows() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    [base] = re.findall(r"p_registration_event !~ '\^([^']+)\$'", sql)
    # Todo evento que el bridge deja pasar la base lo acepta (nunca invalid_registration_event).
    assert base == FREE_EVENT_KEY.pattern == _REGISTRATION_EVENT.pattern


def test_the_sql_admits_an_event_without_flow_as_sin_flujo_with_no_case_or_plan() -> None:
    # Leido del SQL: sin un flujo nativo cuya version activa dispare con {evento: intencion, registro: <clave>},
    # la entrada admite el envio y devuelve sin_flujo, sin caso ni plan. Lo ejecuta en PGlite
    # validate_own_forms_registration_confirmation.mjs (seccion 3, «otro evento»).
    sql = MIGRATION.read_text(encoding="utf-8")
    body = sql[sql.index("create function public.admit_and_route_registration_lead_precheckout_v1("):]
    selection = body.index("jsonb_build_object('evento', 'intencion', 'registro', p_registration_event)")
    admission = body.index("from public.admit_portable_observed_lead_precheckout(")
    no_flow = body.index("if cardinality(v_flow_ids) = 0 then")
    assert selection < admission < no_flow
    branch = body[no_flow:body.index("end if;", no_flow)]
    assert "'sin_flujo'::text, '[]'::jsonb" in branch and "return;" in branch
    assert "recovery_case" not in branch and "plan" not in branch.replace("plan_", "")
    validator = (ROOT / "tests" / "sql" / "followup_engine" / "validate_own_forms_registration_confirmation.mjs")
    text = validator.read_text(encoding="utf-8")
    assert "register_(other, { event: 'vivo-30-11' })" in text and "none.ruta !== 'sin_flujo'" in text


# -- El bridge ----------------------------------------------------------------------------------------------


class _Base(_RouteAuthority):
    """La base del formulario con la entrada del registro; ``sin_flujo`` si ningun flujo es de la clave."""

    def __init__(self, flows_for: frozenset[str] = frozenset()) -> None:
        super().__init__()
        self.registration_calls: list[dict[str, object]] = []
        self.flows_for = flows_for

    async def admit_and_route_registration_lead_precheckout(self, **kwargs: object) -> object:
        self.registration_calls.append(kwargs)
        if kwargs["registration_event"] in self.flows_for:
            from test_flow_engine_native_intent import _row
            return PrecheckoutAdmissionResult(outcome="inserted", submission_id=SUBMISSION_ID,
                                              purchase_intent_id=INTENT_ID, route="nativo",
                                              native_flows=(_row("motor_arranco"),))
        return PrecheckoutAdmissionResult(outcome="inserted", submission_id=SUBMISSION_ID,
                                          purchase_intent_id=INTENT_ID, route="sin_flujo", native_flows=())


@pytest.fixture
def att1_instance(tmp_path: Path) -> Path:
    target = tmp_path / "instancia"
    shutil.copytree(ATT1_INSTANCE, target)
    return target


def _settings(att1_instance: Path, tmp_path: Path) -> object:
    settings = _first_contact_settings(att1_instance)
    landing = settings.commercial_ally_config.offer_landings[0].landing_id  # type: ignore[union-attr]
    forms = (
        OwnForm(key="att1-registro", landing_id=landing, disclaimer=OWN_FORM_DEFAULT_DISCLAIMER, origins=(SITE,),
                thanks_url=THANKS, use_core=False, kind=OWN_FORM_KIND_REGISTRATION, free_event=True),
        OwnForm(key="att1-clase-28-11", landing_id=landing, disclaimer=OWN_FORM_DEFAULT_DISCLAIMER, origins=(SITE,),
                thanks_url=THANKS, use_core=False, kind=OWN_FORM_KIND_REGISTRATION,
                registration_event=FIXED_EVENT),
        OwnForm(key="att1-org-b", landing_id=landing, disclaimer=OWN_FORM_DEFAULT_DISCLAIMER, origins=(SITE,)),
    )
    health = tmp_path / "estado.json"
    from datetime import UTC, datetime
    health.write_text(json.dumps({"att1": {"calidad": "GREEN", "leido_en": datetime.now(UTC).isoformat()}}),
                      encoding="utf-8")
    manifest = replace(settings.instance_manifest, own_forms=forms)  # type: ignore[arg-type]
    settings = replace(settings, instance_manifest=manifest, own_forms_enabled=True, own_forms_public_base_url=BASE,
                       own_forms_registration_flow_enabled=True,
                       own_forms_registration_meta_health_path=str(health),
                       own_forms_registration_meta_health_key="att1")
    return _engine(settings, flow_engine_native_intent_enabled=True)


def _send(app: object, form_key: str, page: str, **extra: str) -> httpx.Response:
    body = {"nombre": BUYER["name"], "email": BUYER["email"], "telefono": BUYER["phone"],
            "pagina": page, "referrer": "", "website": "", "fbc": "", "fbp": "", **extra}

    async def post() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)  # type: ignore[arg-type]
        async with httpx.AsyncClient(transport=transport, base_url=BASE) as client:
            return await client.post(f"/f/{form_key}/enviar", content=json.dumps(body),
                                     headers={"Content-Type": "application/json", "Origin": SITE})

    return asyncio.run(post())


def _lines(caplog: pytest.LogCaptureFixture, start: str) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith(start)]


def test_two_landings_two_events_on_the_same_form(
    att1_instance: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # La verificacion de P7 en el diseno: dos landings con dos eventos sobre el mismo formulario declarado,
    # cada una dispara su propia confirmacion.
    settings = _settings(att1_instance, tmp_path)
    base = _Base(flows_for=frozenset({"clase-15-01", "vivo-20-01"}))
    app = _first_contact_app(settings, base)

    with caplog.at_level("INFO", logger="bridge.app"):
        one = _send(app, "att1-registro", f"{SITE}/clase-15-01", evento="clase-15-01",
                    gracias=f"{SITE}/gracias-clase-15-01")
        two = _send(app, "att1-registro", f"{SITE}/vivo-20-01", evento="vivo-20-01", gracias=f"{SITE}/gracias-vivo")

    assert (one.status_code, two.status_code) == (200, 200), (one.text, two.text)
    assert one.json()["gracias_url"] == f"{SITE}/gracias-clase-15-01"
    assert two.json()["gracias_url"] == f"{SITE}/gracias-vivo"
    assert [call["registration_event"] for call in base.registration_calls] == ["clase-15-01", "vivo-20-01"]
    assert [call["health_brake"] for call in base.registration_calls] == [None, None]
    # Nunca el primer contacto comercial.
    assert (len(base.route_calls), len(base.plan_calls), len(base.admission_calls)) == (0, 0, 0)
    admitted = _lines(caplog, "own_form_registration_admitted")
    assert ["evento=clase-15-01" in admitted[0], "evento=vivo-20-01" in admitted[1]] == [True, True]
    assert all("route=nativo" in line for line in admitted)
    outcomes = _lines(caplog, "own_form outcome=received")
    assert outcomes[0].endswith("evento=clase-15-01") and outcomes[1].endswith("evento=vivo-20-01")
    assert not any(BUYER["email"] in line or BUYER["phone"] in line for line in admitted + outcomes)


def test_an_invented_event_is_admitted_without_a_flow(
    att1_instance: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings = _settings(att1_instance, tmp_path)
    base = _Base(flows_for=frozenset({"clase-15-01"}))

    with caplog.at_level("INFO", logger="bridge.app"):
        response = _send(_first_contact_app(settings, base), "att1-registro", SITE, evento="evento-inventado")

    assert response.status_code == 200
    assert response.json()["gracias_url"] == THANKS
    [call] = base.registration_calls
    assert call["registration_event"] == "evento-inventado"
    assert (len(base.route_calls), len(base.plan_calls), len(base.admission_calls)) == (0, 0, 0)
    [line] = _lines(caplog, "own_form_registration_admitted")
    assert "route=sin_flujo" in line and "flows=-" in line


@pytest.mark.parametrize(("extra", "reason"), [
    ({}, "evento_faltante"),
    ({"evento": "Clase 15", "gracias": f"{SITE}/gracias"}, "evento_invalido"),
])
def test_without_a_valid_event_nothing_is_stored_and_the_line_can_be_alerted(
    att1_instance: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture, extra: dict, reason: str
) -> None:
    settings = _settings(att1_instance, tmp_path)
    base = _Base(flows_for=frozenset({"clase-15-01"}))

    with caplog.at_level("INFO", logger="bridge.app"):
        response = _send(_first_contact_app(settings, base), "att1-registro", SITE, **extra)

    assert response.status_code == 422
    # Sin mensaje ni checkout: embed.js muestra el error del formulario, un registro nunca va a Hotmart.
    assert response.json() == {"detail": {"codigo": "evento"}}
    assert (len(base.registration_calls), len(base.route_calls), len(base.admission_calls)) == (0, 0, 0)
    assert _lines(caplog, "own_form_free_event_rejected") == [
        f"own_form_free_event_rejected form=att1-registro reason={reason}"]
    [line] = _lines(caplog, "own_form outcome=")
    assert line.startswith("own_form outcome=rejected status=422 reason=evento form=att1-registro")


@pytest.mark.parametrize(("gracias", "reason", "host"), [
    ("/gracias-x?mail=ana@example.com", "forma", "-"),
    ("https://otro.example/gracias?mail=ana@example.com", "origen", "otro.example"),
])
def test_a_bad_thanks_page_still_registers_with_the_manifest_one(
    att1_instance: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture, gracias: str, reason: str, host: str
) -> None:
    settings = _settings(att1_instance, tmp_path)
    base = _Base(flows_for=frozenset({"clase-15-01"}))

    with caplog.at_level("INFO", logger="bridge.app"):
        response = _send(_first_contact_app(settings, base), "att1-registro", SITE, evento="clase-15-01",
                         gracias=gracias)

    assert response.status_code == 200 and response.json()["gracias_url"] == THANKS
    assert [call["registration_event"] for call in base.registration_calls] == ["clase-15-01"]
    [line] = _lines(caplog, "own_form_free_event_thanks_rejected")
    assert line == f"own_form_free_event_thanks_rejected form=att1-registro evento=clase-15-01 reason={reason} host={host}"
    assert not any("mail=" in r.getMessage() for r in caplog.records)


def test_the_own_page_of_a_free_event_form_is_404(att1_instance: Path, tmp_path: Path) -> None:
    # La pagina propia no tiene landing que diga el evento: todo envio desde ahi seria un 422.
    app = _first_contact_app(_settings(att1_instance, tmp_path), _Base())

    async def get(path: str) -> int:
        transport = httpx.ASGITransport(app=app)  # type: ignore[arg-type]
        async with httpx.AsyncClient(transport=transport, base_url=BASE) as client:
            return (await client.get(path)).status_code

    assert asyncio.run(get("/f/att1-registro")) == 404
    assert asyncio.run(get("/f/att1-registro/embed.js")) == 200
    assert asyncio.run(get("/f/att1-clase-28-11")) == 200


def test_with_a_registration_flag_off_the_free_form_goes_as_today_with_its_event_checked(
    att1_instance: Path, tmp_path: Path
) -> None:
    # D-P7.4 / D-43.4: con un flag del registro apagado, va como un registro sin el registro activo (como uno
    # de precheckout), pero la clave y la pagina se validan igual.
    settings = replace(_settings(att1_instance, tmp_path), own_forms_registration_flow_enabled=False)  # type: ignore[type-var]
    base = _Base(flows_for=frozenset({"clase-15-01"}))
    ok = _send(_first_contact_app(settings, base), "att1-registro", SITE, evento="clase-15-01",
               gracias=f"{SITE}/gracias-15-01")
    assert ok.status_code == 200 and ok.json()["gracias_url"] == f"{SITE}/gracias-15-01"
    assert (len(base.registration_calls), len(base.route_calls)) == (0, 1)
    bad = _send(_first_contact_app(settings, _Base()), "att1-registro", SITE)
    assert bad.status_code == 422


def test_a_fixed_event_registration_ignores_what_the_browser_sends(att1_instance: Path, tmp_path: Path) -> None:
    settings = _settings(att1_instance, tmp_path)
    plain, extra = _Base(), _Base()
    first = _send(_first_contact_app(settings, plain), "att1-clase-28-11", SITE)
    second = _send(_first_contact_app(settings, extra), "att1-clase-28-11", SITE,
                   evento="otro-evento", gracias="https://otro.example/gracias")
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json() and second.json()["gracias_url"] == THANKS
    assert [call["registration_event"] for call in plain.registration_calls + extra.registration_calls] == [
        FIXED_EVENT, FIXED_EVENT]


def _stable(payload: object) -> object:
    # El id y la hora del evento cambian en cada envio (un ULID nuevo, como el adaptador de GHL).
    data = json.loads(json.dumps(payload, default=str))
    assert isinstance(data, dict)
    for key in ("id", "created_at"):
        data.pop(key)
    return data


def test_a_precheckout_form_ignores_what_the_browser_sends(
    att1_instance: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings = _settings(att1_instance, tmp_path)
    plain, extra = _Base(), _Base()
    with caplog.at_level("INFO", logger="bridge.app"):
        first = _send(_first_contact_app(settings, plain), "att1-org-b", SITE)
        second = _send(_first_contact_app(settings, extra), "att1-org-b", SITE,
                       evento="clase-15-01", gracias=f"{SITE}/gracias")
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json() and first.json()["gracias_url"] is None
    [a], [b] = plain.route_calls, extra.route_calls
    assert _stable(a["raw_payload"]) == _stable(b["raw_payload"])
    assert plain.registration_calls == extra.registration_calls == []
    one, two = (re.sub(r" delivery_id=\S+", "", line) for line in _lines(caplog, "own_form outcome="))
    assert one == two and "evento=" not in one


# -- embed.js: byte a byte ----------------------------------------------------------------------------------

# El embed.js que sirve la v1.48.1 (origin/main 0609d6bc, 2026-12-03) para att1-org-b (precheckout) y para
# un registro con evento fijo, con la misma configuracion de test_own_forms_embed. P7 no cambia un byte de
# ninguno de los dos. Si alguien cambia embed.js o form.css a proposito, actualiza estos hashes en su PR.
EMBED_SHA256_V1_48_1 = {
    "precheckout": "af5a7f7b29ca0d3b7acab6185790b7f6227a5736e3bd6032d4be81cedb27f0e8",
    "registro_fijo": "04ebaac06354877e2b9e7af6baf2bb19f7fd44858e4ef874ad02b4694b4fafe9",
}
FIXED = {**FREE, "clave": "att1-clase", "evento": "clase-10-12"}


def _embed(form: object) -> str:
    return render_embed_js(form, submit_url=SUBMIT_URL, fallback_checkout=FALLBACK)


def test_the_embed_of_the_other_forms_is_the_one_of_v1_48_1() -> None:
    fixed = att1_with_forms([FIXED]).own_forms[0]
    assert hashlib.sha256(_embed(FORM).encode()).hexdigest() == EMBED_SHA256_V1_48_1["precheckout"]
    assert hashlib.sha256(_embed(fixed).encode()).hexdigest() == EMBED_SHA256_V1_48_1["registro_fijo"]


def test_the_free_event_code_lives_only_between_the_markers() -> None:
    free = _embed(_free_form())
    for script in (_embed(FORM), free):
        assert "__SF_EVENTO_LIBRE" not in script
    assert "data-setter-evento" in free and "data-setter-evento" not in _embed(FORM)
    config = json.loads(free.split("var CONFIG = ", 1)[1].split(";\n", 1)[0])
    assert (config["evento_libre"], config["gracias_origenes"]) == (True, [SITE])
    plain = json.loads(_embed(FORM).split("var CONFIG = ", 1)[1].split(";\n", 1)[0])
    assert "evento_libre" not in plain and "gracias_origenes" not in plain


# -- embed.js en un navegador simulado ----------------------------------------------------------------------

needs_node = pytest.mark.skipif(NODE is None, reason="node no esta instalado")
LANDING_ATTRS = {"data-setter-evento": "clase-15-01", "data-setter-gracias": f"{SITE}/gracias-clase-15-01"}
OK = {"tipo": "responde", "status": 200, "body": {"status": "received", "checkout_url": "https://pay.hotmart.com/x",
                                                  "gracias_url": f"{SITE}/gracias-clase-15-01"}}


@needs_node
def test_the_free_event_form_sends_the_event_and_the_thanks_page_of_the_landing(tmp_path: Path) -> None:
    out = run(tmp_path, form=_free_form(), pagina=f"{SITE}/clase", atributos=LANDING_ATTRS, fetch=OK)
    cuerpo = out["fetches"][0]["cuerpo"]
    assert (cuerpo["evento"], cuerpo["gracias"]) == ("clase-15-01", f"{SITE}/gracias-clase-15-01")
    assert out["href"] == f"{SITE}/gracias-clase-15-01"


@needs_node
@pytest.mark.parametrize(("gracias", "destination"), [
    (f"{SITE}/gracias-clase-15-01", f"{SITE}/gracias-clase-15-01"),
    ("https://otro.example/gracias", THANKS),
    ("/gracias-relativa", THANKS),
    ("HTTPS://site.metodoraizana.com.mx:443/g", "HTTPS://site.metodoraizana.com.mx:443/g"),
    (None, THANKS),
])
def test_without_the_bridge_it_goes_to_the_landing_thanks_page_never_to_hotmart(
    tmp_path: Path, gracias: str | None, destination: str
) -> None:
    attrs = {"data-setter-evento": "clase-15-01"}
    if gracias is not None:
        attrs["data-setter-gracias"] = gracias
    out = run(tmp_path, form=_free_form(), pagina=f"{SITE}/clase", atributos=attrs,
              fetch={"tipo": "responde", "status": 500})
    assert out["href"] == destination
    assert out["eventos"] == ["setter-form:sin-registro"]


@needs_node
def test_a_missing_event_shows_the_form_error_and_stays(tmp_path: Path) -> None:
    out = run(tmp_path, form=_free_form(), pagina=f"{SITE}/clase", atributos={},
              fetch={"tipo": "responde", "status": 422, "body": {"detail": {"codigo": "evento"}}})
    assert out["href"] == f"{SITE}/clase"
    assert "sf-error" in out["clase"]
    assert out["mensaje"] == "No pudimos enviar tus datos. Intenta de nuevo en un momento."
    assert out["fetches"][0]["cuerpo"]["evento"] == ""


@needs_node
def test_the_other_forms_send_the_same_eight_fields_even_with_the_attributes(tmp_path: Path) -> None:
    fixed = att1_with_forms([FIXED]).own_forms[0]
    for index, form in enumerate((FORM, fixed)):
        folder = tmp_path / str(index)
        folder.mkdir()
        out = run(folder, form=form, atributos=LANDING_ATTRS, fetch={"tipo": "responde", "status": 500})
        assert set(out["fetches"][0]["cuerpo"]) == {
            "nombre", "email", "telefono", "pagina", "referrer", "website", "fbc", "fbp"}
    assert out["href"] == f"{SITE}/gracias"  # el registro fijo, a la del manifiesto
