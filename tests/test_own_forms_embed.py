"""embed.js en un navegador simulado: el checkout no depende del bridge (A del 30/11).

Corre el ``embed.js`` que sirve el bridge (``render_embed_js``, con la configuracion
real de ``att1-org-b`` del manifiesto de ATT1) adentro de ``node`` con un DOM minimo
escrito aca: se llenan los campos, se envia el formulario y se mira a donde va la
persona. El servidor es un ``fetch`` simulado que contesta lo que contesta el bridge
(los codigos y cuerpos de ``own-forms-v1``, los mismos que fijan los tests de la ruta);
el envio en si no sale del proceso.

Lo que fija: con 2xx, lo de siempre; con 403, 404, 422, 429, 5xx, error de red o
mas de 5 s sin respuesta, la persona sigue igual (el core arma el checkout, o va al
link del bridge, o al que arma el navegador con lo que escribio), un 422 con mensaje
se ve como aviso antes de seguir, y una respuesta tardia no la manda dos veces.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from bridge.own_forms import fallback_checkout_url, render_embed_js

from test_own_forms import CONFIG, FORM, LANDING, MANIFEST, att1_with_forms

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node no esta instalado")

SUBMIT_URL = "https://bridge.example/f/att1-org-b/enviar"
FALLBACK = fallback_checkout_url(CONFIG, LANDING)
PAGE = (
    "https://site.metodoraizana.com.mx/alimenta-tu-tiroides"
    "?utm_source=FB&utm_medium=paid&utm_campaign=c1&fbclid=IwAR0abc"
)
BRIDGE_CHECKOUT = "https://pay.hotmart.com/D98014973Y?off=bmaztyhg&checkoutMode=10&name=del-bridge"

HARNESS = r"""
'use strict';
const vm = require('vm');
const fs = require('fs');
const escenario = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const script = fs.readFileSync(process.argv[3], 'utf8');

const creados = [];
class Nodo {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.childNodes = this.children;
    this.attrs = {};
    this.listeners = {};
    this.className = '';
    this.textContent = '';
    this.value = '';
    this.parentNode = null;
    creados.push(this);
  }
  appendChild(n) { n.parentNode = this; this.children.push(n); return n; }
  insertBefore(n) { return this.appendChild(n); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
  hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k); }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); }
  dispatchEvent(e) { eventos.push(e.type); return true; }
  focus() {}
  get options() { return this.children.filter((c) => c.tagName === 'OPTION'); }
  get selectedIndex() {
    const i = this.options.findIndex((o) => o.selected);
    return i === -1 ? 0 : i;
  }
}
const eventos = [];
const contenedor = new Nodo('div');
contenedor.setAttribute('data-setter-form', 'att1-org-b');
// Lo que escribe la landing en el contenedor (P7: data-setter-evento, data-setter-gracias).
Object.entries(escenario.atributos || {}).forEach(([k, v]) => contenedor.setAttribute(k, v));
const documento = {
  readyState: 'complete',
  currentScript: null,
  cookie: escenario.cookie || '',
  referrer: '',
  head: new Nodo('head'),
  documentElement: new Nodo('html'),
  body: new Nodo('body'),
  createElement: (t) => new Nodo(t),
  createTextNode: (t) => { const n = new Nodo('#text'); n.textContent = t; return n; },
  getElementById: () => null,
  querySelector: () => null,
  querySelectorAll: () => [contenedor],
  addEventListener: () => {},
};

const relojes = new Map();
let siguienteReloj = 1;
const fetches = [];
let pendiente = null;
const llamadasCore = [];
const ubicacion = { href: escenario.pagina };
const ventana = { listeners: {} };
ventana.addEventListener = (t, f) => { (ventana.listeners[t] = ventana.listeners[t] || []).push(f); };
if (escenario.core) {
  ventana.superpowers = { formSubmitted: (c) => { llamadasCore.push(c); return false; } };
}

function respuesta(r) {
  return {
    status: r.status,
    ok: r.status >= 200 && r.status < 300,
    json: () => (r.body === undefined ? Promise.reject(new Error('sin json')) : Promise.resolve(r.body)),
  };
}

const contexto = {
  window: ventana,
  document: documento,
  location: ubicacion,
  URL,
  Promise,
  JSON,
  Object,
  Array,
  String,
  CustomEvent: class { constructor(type, init) { this.type = type; this.detail = init && init.detail; } },
  AbortController,
  setTimeout: (f, ms) => { const id = siguienteReloj++; relojes.set(id, { f, ms }); return id; },
  clearTimeout: (id) => { relojes.delete(id); },
  decodeURIComponent,
  fetch: (url, opciones) => {
    fetches.push({ url, cuerpo: JSON.parse(opciones.body), conSenal: !!opciones.signal });
    const f = escenario.fetch;
    if (f.tipo === 'responde') return Promise.resolve(respuesta(f));
    if (f.tipo === 'red') return Promise.reject(new TypeError('Failed to fetch'));
    return new Promise((resolve) => { pendiente = resolve; });
  },
};
ventana.setterForms = undefined;
vm.createContext(contexto);
vm.runInContext(script, contexto);

async function vaciar() { for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r)); }
function correrRelojes() {
  const lista = Array.from(relojes.entries()).sort((a, b) => a[1].ms - b[1].ms);
  relojes.clear();
  lista.forEach(([, r]) => r.f());
  return lista.map(([, r]) => r.ms);
}

(async () => {
  const campo = (nombre) => creados.find((n) => n.tagName === 'INPUT' && n.name === nombre);
  campo('nombre').value = escenario.nombre;
  campo('email').value = escenario.email;
  campo('telefono').value = escenario.telefono;
  const form = creados.find((n) => n.tagName === 'FORM');
  const mensaje = creados.find((n) => n.className.indexOf('sf-mensaje') === 0);
  const boton = creados.find((n) => n.tagName === 'BUTTON');
  // La persona vuelve con «atras»: el navegador restaura la pagina de su cache
  // (bfcache) y dispara pageshow con persisted; despues intenta enviar de nuevo.
  async function volver() {
    (ventana.listeners.pageshow || []).forEach((f) => f({ type: 'pageshow', persisted: escenario.vuelve.persisted }));
    const restaurado = { deshabilitado: !!boton.disabled, boton: boton.textContent, mensaje: mensaje.textContent };
    form.listeners.submit[0]({ preventDefault() {} });
    await vaciar();
    return { ...restaurado, envios: fetches.length, despues: boton.textContent };
  }
  let vuelta = null;
  form.listeners.submit[0]({ preventDefault() {} });
  await vaciar();
  if (escenario.vuelve && escenario.vuelve.momento === 'en-curso') vuelta = await volver();
  const antes = { href: ubicacion.href, mensaje: mensaje.textContent, clase: mensaje.className };
  const tiempos = [];
  for (let ronda = 0; ronda < 3 && relojes.size; ronda++) {
    tiempos.push(...correrRelojes());
    await vaciar();
  }
  const despuesDeRelojes = ubicacion.href;
  if (pendiente && escenario.fetch.tardia) {
    pendiente(respuesta(escenario.fetch.tardia));
    await vaciar();
    tiempos.push(...correrRelojes());
    await vaciar();
  }
  if (escenario.vuelve && escenario.vuelve.momento === 'despues') vuelta = await volver();
  process.stdout.write(JSON.stringify({
    vuelta,
    antes,
    tiempos,
    despuesDeRelojes,
    href: ubicacion.href,
    mensaje: mensaje.textContent,
    clase: mensaje.className,
    fetches,
    core: llamadasCore,
    eventos,
  }));
})().catch((e) => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
"""


def run(
    tmp_path: Path, *, form=FORM, fallback: str | None = FALLBACK, zone: str = "UTC", **escenario: object
) -> dict:
    values = {
        "pagina": PAGE,
        "nombre": "Ana Prueba",
        "email": "ana@example.com",
        "telefono": "5512345678",
        "cookie": "",
        "core": False,
    }
    values.update(escenario)
    script = render_embed_js(form, submit_url=SUBMIT_URL, fallback_checkout=fallback)
    (tmp_path / "embed.js").write_text(script, encoding="utf-8")
    (tmp_path / "escenario.json").write_text(json.dumps(values), encoding="utf-8")
    (tmp_path / "harness.js").write_text(HARNESS, encoding="utf-8")
    done = subprocess.run(
        [NODE, str(tmp_path / "harness.js"), str(tmp_path / "escenario.json"), str(tmp_path / "embed.js")],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env={"TZ": zone},
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def query(url: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(url).query)


def test_ok_goes_to_the_checkout_of_the_bridge_as_before(tmp_path: Path) -> None:
    out = run(tmp_path, fetch={"tipo": "responde", "status": 200, "body": {
        "status": "received", "checkout_url": BRIDGE_CHECKOUT, "gracias_url": None}})
    assert out["href"] == BRIDGE_CHECKOUT
    assert out["eventos"] == ["setter-form:enviado"]
    assert out["fetches"][0]["url"] == SUBMIT_URL
    assert out["fetches"][0]["cuerpo"]["telefono"] == "+525512345678"
    assert out["fetches"][0]["conSenal"] is True


@pytest.mark.parametrize("status", [403, 404, 413, 415, 429, 500, 502, 503])
def test_any_non_2xx_without_core_still_reaches_hotmart(tmp_path: Path, status: int) -> None:
    # Sin cuerpo util (un 404 de Traefik, un 502 del proxy): el link lo arma el navegador.
    out = run(tmp_path, fetch={"tipo": "responde", "status": status})
    assert out["href"].startswith("https://pay.hotmart.com/D98014973Y?")
    q = query(out["href"])
    assert q["off"] == ["bmaztyhg"] and q["checkoutMode"] == ["10"]
    assert q["name"] == ["Ana Prueba"] and q["email"] == ["ana@example.com"]
    assert q["phone"] == ["+525512345678"]
    assert q["phoneac"] == ["52"] and q["phonenumber"] == ["5512345678"]
    assert q["utm_source"] == ["FB"] and q["utm_campaign"] == ["c1"]
    assert q["fbclid"] == ["IwAR0abc"]
    assert out["eventos"] == ["setter-form:sin-registro"]
    assert "sf-error" not in out["clase"]


def test_the_checkout_the_bridge_already_built_is_used_on_a_refusal(tmp_path: Path) -> None:
    out = run(tmp_path, fetch={"tipo": "responde", "status": 503, "body": {
        "detail": {"codigo": "no_disponible"}, "checkout_url": BRIDGE_CHECKOUT}})
    assert out["href"] == BRIDGE_CHECKOUT


def test_network_error_still_reaches_hotmart_with_the_fbc_cookie(tmp_path: Path) -> None:
    out = run(
        tmp_path,
        pagina="https://site.metodoraizana.com.mx/alimenta-tu-tiroides",
        cookie="_fbc=fb.1.1732000000000.IwAR-cookie",
        fetch={"tipo": "red"},
    )
    q = query(out["href"])
    assert q["off"] == ["bmaztyhg"] and q["fbclid"] == ["IwAR-cookie"]
    assert "utm_source" not in q


def test_core_page_hands_the_contact_to_the_core_on_a_refusal(tmp_path: Path) -> None:
    out = run(tmp_path, core=True, fetch={"tipo": "responde", "status": 403, "body": {
        "detail": {"codigo": "origen"}}})
    assert out["core"] == [
        {"full_name": "Ana Prueba", "email": "ana@example.com", "phone": "+525512345678"}
    ]
    assert out["href"] == PAGE


def test_timeout_after_five_seconds_continues_and_a_late_answer_is_ignored(tmp_path: Path) -> None:
    out = run(tmp_path, fetch={"tipo": "cuelga", "tardia": {
        "status": 200, "body": {"status": "received", "checkout_url": BRIDGE_CHECKOUT}}})
    assert out["antes"]["href"] == PAGE  # todavia esperando
    assert 5000 in out["tiempos"]
    assert out["despuesDeRelojes"].startswith("https://pay.hotmart.com/D98014973Y?")
    assert out["href"] == out["despuesDeRelojes"]  # la respuesta tardia no la manda de nuevo
    assert out["eventos"] == ["setter-form:sin-registro"]


def test_phone_the_server_refuses_is_a_warning_then_the_checkout(tmp_path: Path) -> None:
    mensaje = "Revisa tu número de WhatsApp: no parece un número válido."
    out = run(tmp_path, fetch={"tipo": "responde", "status": 422, "body": {
        "detail": {"codigo": "telefono", "mensaje": mensaje}}})
    assert out["antes"]["href"] == PAGE
    assert out["antes"]["mensaje"] == mensaje and "sf-aviso" in out["antes"]["clase"]
    assert 2500 in out["tiempos"]
    assert out["href"].startswith("https://pay.hotmart.com/D98014973Y?")


def test_limit_is_not_a_dead_end(tmp_path: Path) -> None:
    out = run(tmp_path, fetch={"tipo": "responde", "status": 429, "body": {
        "detail": {"codigo": "limite"}, "checkout_url": BRIDGE_CHECKOUT}})
    assert out["href"] == BRIDGE_CHECKOUT


def test_registration_form_goes_to_its_thanks_page_never_to_hotmart(tmp_path: Path) -> None:
    registro = att1_with_forms([{
        "clave": "att1-clase",
        "landing_id": "alimenta-tu-tiroides",
        "origenes": ["https://site.metodoraizana.com.mx"],
        "tipo": "registro",
        "evento": "clase-10-12",
        "gracias_url": "https://site.metodoraizana.com.mx/gracias",
        "usar_core": False,
    }]).own_forms[0]
    out = run(tmp_path, form=registro, fetch={"tipo": "responde", "status": 500})
    assert out["href"] == "https://site.metodoraizana.com.mx/gracias"


def test_without_a_fallback_link_an_old_config_shows_the_error_as_before(tmp_path: Path) -> None:
    out = run(tmp_path, fallback=None, fetch={"tipo": "red"})
    assert out["href"] == PAGE
    assert "sf-error" in out["clase"]


def test_client_side_phone_check_still_asks_to_fix_an_impossible_number(tmp_path: Path) -> None:
    out = run(tmp_path, telefono="123", fetch={"tipo": "responde", "status": 200, "body": {}})
    assert out["fetches"] == []
    assert out["href"] == PAGE
    assert "sf-error" in out["clase"]


OK_CHECKOUT = {"tipo": "responde", "status": 200, "body": {
    "status": "received", "checkout_url": BRIDGE_CHECKOUT, "gracias_url": None}}


@pytest.mark.parametrize("fetch", [OK_CHECKOUT, {"tipo": "responde", "status": 503}, {"tipo": "red"}])
def test_back_from_hotmart_restores_a_form_that_can_be_sent_again(tmp_path: Path, fetch: dict) -> None:
    # PR #219 de maribel-vanessa-elprotocolo (02/12): al volver con «atras», el
    # navegador restauraba la pagina con el boton en «Enviando…» y deshabilitado.
    out = run(tmp_path, fetch=fetch, vuelve={"momento": "despues", "persisted": True})
    assert out["href"] != PAGE  # se fue al checkout antes de volver
    vuelta = out["vuelta"]
    assert vuelta["deshabilitado"] is False
    assert vuelta["boton"] == (FORM.button or "Enviar")
    assert vuelta["mensaje"] == ""
    assert vuelta["envios"] == 2  # el segundo envio sale
    assert vuelta["despues"] == "Enviando…"


def test_back_from_the_core_checkout_also_restores_the_form(tmp_path: Path) -> None:
    # Con core, el formulario queda en «Enviando…» y navega el core.
    out = run(tmp_path, core=True, fetch=OK_CHECKOUT, vuelve={"momento": "despues", "persisted": True})
    assert out["vuelta"]["deshabilitado"] is False
    assert out["vuelta"]["envios"] == 2


def test_a_send_still_in_flight_is_not_duplicated_by_a_restore(tmp_path: Path) -> None:
    out = run(tmp_path, fetch={"tipo": "cuelga"}, vuelve={"momento": "en-curso", "persisted": True})
    vuelta = out["vuelta"]
    assert vuelta["deshabilitado"] is True and vuelta["boton"] == "Enviando…"
    assert vuelta["envios"] == 1
    # Y el envio de antes sigue su curso: a los 5 s va al checkout igual.
    assert out["despuesDeRelojes"].startswith("https://pay.hotmart.com/D98014973Y?")
    assert len(out["fetches"]) == 1


def test_a_normal_pageshow_does_not_touch_the_form(tmp_path: Path) -> None:
    out = run(tmp_path, fetch=OK_CHECKOUT, vuelve={"momento": "despues", "persisted": False})
    assert out["vuelta"]["deshabilitado"] is True
    assert out["vuelta"]["envios"] == 1


def test_manifest_fixture_is_the_att1_one() -> None:
    # El formulario y la oferta de estos tests son los de att1-org-b en ATT1.
    assert FORM.key == "att1-org-b" and LANDING.offer_code == "bmaztyhg"
    assert MANIFEST.own_forms[0].use_core is True
    assert FALLBACK == "https://pay.hotmart.com/D98014973Y?off=bmaztyhg&checkoutMode=10"
