"""La pagina de una oferta sumada por el Automation Expert (instance-offer-additions-v1 1.3.0, G1-06 E4 y E5).

Rutas, solo con ``AGENT_OFFER_ADDITIONS_ENABLED`` (apagado no existen y dan 404), con
la misma sesion de «Entrar con Slack», la misma lista de aprobadores, el mismo CSRF y
el mismo PRG que la pagina de flujos:

* ``GET  /flow-approval/o/{id}``: la oferta en lenguaje de negocio: el producto, la
  oferta con su nombre y precio leidos de Hotmart (con la hora), la pagina donde va el
  link y que cambia para un lead si se aprueba.
* ``POST .../publish``: «Aprobar y sumar». **El si de una persona de la lista.** Antes de
  llamar a la base el bridge relee la fila (la huella), **relee Hotmart** (si la oferta
  cambio de nombre, precio, moneda o modo de pago, o ya no esta, frena: «volve a
  validar»; si Hotmart no contesta, frena: «proba de nuevo») y relee el binding con la
  v2 (manifiesto + sumadas publicadas, la misma comparacion del ``/ready``). Con eso arma
  el plan como ``add_instance_offers.build_plan`` (viejas = lo que leyo, nuevas = viejas +
  esta) y llama a ``approver_publish_instance_offer_v1``, que corre el mismo SQL que el
  script en una transaccion. Si sale, refresca la capa en el acto y avisa al canal.
* ``POST .../discard``: «Descartar», un borrador o una validada.
* ``POST .../retire``: «Retirar» una publicada (1.3.0, E5). No relee Hotmart: retirar
  tiene que poder hacerse siempre. Relee el binding con la v2 y arma ``retire_plan``
  (las listas de hoy y las mismas sin esta oferta) para
  ``approver_retire_instance_offer_v1``. Frena si el manifiesto ya declara la oferta
  (absorbida): sacarla de la fila dejaria la base distinta del manifiesto y el
  ``/ready`` en 503; esa se saca con un PR al repo de la instancia. Si sale, refresca la
  capa en el acto y avisa al canal (OPS-003 ``oferta_retirada``).

Lo que se publica es la fila guardada, atada por la huella: nunca algo del formulario.
El log lleva la ruta, el id y el codigo; nunca nombres ni IDs de Slack.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping
import dataclasses
from datetime import datetime
import logging
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, Response

from .commercial_ally import CommercialAllyConfig, OfferLanding
from .flow_approval import (
    _FINGERPRINT,
    DISCARD_REASON_MAX,
    NOTICE_PAUSED,
    NOTICE_PUBLISHED,
    PREFIX,
    PageTools,
    SessionInvalid,
    StoreRejected,
    StoreUnavailable,
    _canonical_uuid,
    _chip,
    _done_from_query,
    _esc,
    _hidden,
    _login,
    _page,
    _sha,
    _shell,
)
from .hotmart_catalog import HotmartProductReading
from .instance_offer_additions import reading_fingerprint

__all__ = ["hotmart_problem", "publish_plan", "render_offer", "retire_plan", "routes"]

logger = logging.getLogger(__name__)

DISCARD_DEFAULT_REASON = "descartada desde la pagina de aprobacion"
RETIRE_DEFAULT_REASON = "retirada desde la pagina de aprobacion"
HOTMART_TIMEOUT_SECONDS = 15.0

_STATE = {
    "borrador": ("Sin validar", "chip--warn", "El agente todavía no la validó: no se puede aprobar."),
    "validada": ("Esperando el sí", "chip--info",
                 "Lista para revisar. No cambia nada para nadie hasta que la apruebes."),
    "publicada": ("Sumada", "chip--ok", "La instancia acepta esta oferta como cualquier otra del producto."),
    "retirada": ("Retirada", None, "La instancia dejó de aceptar esta oferta."),
    "vencida": ("Vencida", None, "Pasaron 24 horas sin aprobarla: hay que volver a validarla."),
    "descartada": ("Descartada", None, "No se sumó."),
}
_DONE_OK = {"publicada": "Listo: la oferta quedó sumada.", "ya_publicada": "Ya estaba sumada.",
            "descartada": "Descartada.", "retirada": "Listo: la oferta quedó retirada.",
            "ya_retirada": "Ya estaba retirada."}
_DONE_WARN = {
    "hotmart_no_contesta": "Hotmart no contestó y sin leerla no se aprueba. Probá de nuevo en un rato.",
    "oferta_cambio_en_hotmart": "La oferta cambió en Hotmart (o ya no está) desde que se validó. "
                                "Pedile al agente que la vuelva a validar.",
    "binding_no_cierra": "La configuración de la instancia no coincide con la base ahora mismo. "
                         "No se sumó nada: probá en un rato.",
    "instance_offer_binding_not_active": "El producto de esta oferta ya no tiene esa configuración activa. "
                                         "Pedile al agente que la vuelva a proponer.",
    "add_offer_binding_changed": "La configuración del producto cambió mientras aprobabas. No se sumó nada: "
                                 "volvé a abrir la oferta y aprobala de nuevo.",
    "add_offer_pilot_scope_changed": "La recuperación cambió mientras aprobabas. No se sumó nada: probá de nuevo.",
    "add_offer_intent_scope_taken": "Esa oferta ya la usa otra configuración en la base. No se sumó nada.",
    "add_offer_default_intent_scope_missing": "A la oferta principal del producto le falta su configuración de "
                                              "intención. No se sumó nada: avisale a Dan.",
    "add_offer_catalog_default_missing": "Al producto le falta su fila por defecto del catálogo. "
                                         "No se sumó nada: avisale a Dan.",
    "add_offer_verification_failed": "La verificación del final no cerró. No se sumó nada: avisale a Dan.",
    "instance_offer_plan_invalid": "La oferta ya está en la configuración del producto. No se sumó nada.",
    "instance_offer_expired": "Pasaron 24 horas desde que se validó. Pedile al agente que la vuelva a validar.",
    "instance_offer_not_validated": "La oferta no está validada: el agente tiene que validarla antes.",
    "instance_offer_final": "Ya no se puede: la oferta se cerró.",
    "instance_offer_fingerprint_mismatch": "La oferta cambió desde que la abriste. Volvé a abrirla y mirala de nuevo.",
    "instance_offer_fingerprint_invalid": "La oferta cambió desde que la abriste. Volvé a abrirla y mirala de nuevo.",
    "flow_store_text_invalid": "El motivo no se pudo guardar: escribilo en una línea.",
    "instance_offer_not_published": "Solo se puede retirar una oferta sumada.",
    "oferta_declarada_en_el_manifiesto": "Esta oferta ya está en la configuración de la instancia (el repo). "
                                         "Retirarla desde acá dejaría la instancia sin poder arrancar: se saca "
                                         "con un cambio en el repo. Avisale a Dan.",
    "oferta_no_esta_en_el_binding": "La configuración de la base no tiene esta oferta ahora mismo. No se retiró "
                                    "nada: probá en un rato.",
}


class _Calls:
    """Las funciones de la pagina (20261210200000), con el cliente y la clave de la pagina."""

    def __init__(self, store: Any) -> None:
        self._rpc: Callable[[str, Mapping[str, Any]], Awaitable[dict[str, Any]]] = store._rpc

    async def get(self, instance: Mapping[str, str], session: str, addition_id: str) -> dict[str, Any]:
        return await self._rpc("approver_get_instance_offer_v1", {
            "p_instance": instance, "p_session_hash": session, "p_addition_id": addition_id})

    async def publish(self, instance: Mapping[str, str], session: str, addition_id: str, fingerprint: str,
                      plan: list[dict[str, Any]]) -> dict[str, Any]:
        return await self._rpc("approver_publish_instance_offer_v1", {
            "p_instance": instance, "p_session_hash": session, "p_addition_id": addition_id,
            "p_fingerprint": fingerprint, "p_plan": plan})

    async def discard(self, instance: Mapping[str, str], session: str, addition_id: str,
                      reason: str) -> dict[str, Any]:
        return await self._rpc("approver_discard_instance_offer_v1", {
            "p_instance": instance, "p_session_hash": session, "p_addition_id": addition_id, "p_reason": reason})

    async def retire(self, instance: Mapping[str, str], session: str, addition_id: str, reason: str,
                     plan: list[dict[str, Any]]) -> dict[str, Any]:
        return await self._rpc("approver_retire_instance_offer_v1", {
            "p_instance": instance, "p_session_hash": session, "p_addition_id": addition_id, "p_reason": reason,
            "p_plan": plan})


# ---------------------------------------------------------------------------
# Lo puro: el plan y la relectura de Hotmart.
# ---------------------------------------------------------------------------

def _landing_of(addition: Mapping[str, Any]) -> OfferLanding:
    url = str(addition.get("url") or "")
    host_path = url.removeprefix("https://")
    host, _, path = host_path.partition("/")
    return OfferLanding(offer_code=str(addition["codigo"]), site=str(addition["site"]),
                        landing_id=str(addition["landing_id"]), page_host=host, page_path="/" + path)


def _landings_json(landings: Iterable[OfferLanding]) -> list[dict[str, str]]:
    return [dataclasses.asdict(landing) for landing in landings]


def publish_plan(expected: CommercialAllyConfig, addition: Mapping[str, Any]) -> list[dict[str, Any]]:
    """El plan de ``add_instance_offers.build_plan`` para una sumada.

    ``expected`` es lo que el bridge leyo y comparo contra la base (manifiesto + sumadas
    publicadas): sus listas son las viejas, que el SQL exige en su ``where``; las nuevas son
    esas mas esta oferta al final.
    """
    landing = _landing_of(addition)
    old_codes = list(expected.additional_offer_codes)
    old_landings = _landings_json(expected.additional_offer_landings)
    return [{
        "tenant_ref": expected.tenant_ref, "funnel_ref": expected.funnel_ref,
        "binding_version": expected.binding_version,
        "new_codes": [*old_codes, landing.offer_code], "new_landings": [*old_landings, dataclasses.asdict(landing)],
        "offers": [{"offer_code": landing.offer_code, "landing_id": landing.landing_id}],
        "old_codes": old_codes, "old_landings": old_landings,
    }]


def retire_plan(expected: CommercialAllyConfig, addition: Mapping[str, Any]) -> list[dict[str, Any]]:
    """El plan de retirar (E5): las listas de hoy y las mismas sin esta oferta.

    ``expected`` es lo que el bridge leyo y comparo contra la base (manifiesto + sumadas
    publicadas): la oferta tiene que estar en sus listas y no en el manifiesto.
    """
    code = str(addition["codigo"])
    old_landings = _landings_json(expected.additional_offer_landings)
    return [{
        "tenant_ref": expected.tenant_ref, "funnel_ref": expected.funnel_ref,
        "binding_version": expected.binding_version,
        "old_codes": list(expected.additional_offer_codes), "old_landings": old_landings,
        "new_codes": [item for item in expected.additional_offer_codes if item != code],
        "new_landings": [item for item in old_landings if item["offer_code"] != code],
    }]


def hotmart_problem(reading: HotmartProductReading | None, addition: Mapping[str, Any]) -> str | None:
    """None si Hotmart dice hoy lo mismo que se valido (la huella de la lectura); el codigo si no."""
    hotmart = addition.get("hotmart") if isinstance(addition.get("hotmart"), Mapping) else {}
    if reading is None:
        return "oferta_cambio_en_hotmart"
    offer = next((item for item in reading.offers if item.code == addition.get("codigo")), None)
    if offer is None or reading_fingerprint(reading, offer) != hotmart.get("huella"):
        return "oferta_cambio_en_hotmart"
    return None


# ---------------------------------------------------------------------------
# La pagina.
# ---------------------------------------------------------------------------

def _done(done: Mapping[str, str]) -> str:
    code = done.get("hecho")
    if not code:
        return ""
    if code in _DONE_OK:
        return f'<div class="notice notice--ok" role="status"><p>{_esc(_DONE_OK[code])}</p></div>'
    text = _DONE_WARN.get(code, "No se pudo completar. Probá de nuevo en un rato.")
    return f'<div class="notice notice--warn" role="status"><p>{_esc(text)}</p></div>'


def _when(value: object, time_zone: str | None) -> str:
    if not isinstance(value, str):
        return "—"
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if time_zone:
            moment = moment.astimezone(ZoneInfo(time_zone))
            return moment.strftime("%d/%m/%Y %H:%M") + f" ({time_zone})"
        return moment.strftime("%d/%m/%Y %H:%M UTC")
    except (ValueError, KeyError):
        return value


def _actions(found: Mapping[str, Any], addition_id: str, *, csrf: str) -> str:
    status = found.get("effective_status") or found.get("status")
    path = f"{PREFIX}/o/{_esc(addition_id)}"
    parts: list[str] = []
    if status == "validada" and isinstance(found.get("fingerprint"), str):
        parts.append(f'<form method="post" action="{path}/publish">{_hidden("csrf_token", csrf)}'
                     f'{_hidden("fingerprint", found.get("fingerprint"))}'
                     '<button type="submit" class="button primary">Aprobar y sumar</button></form>'
                     '<p class="meta">Queda sumada sin subir nada. Antes de sumarla se vuelve a leer la oferta '
                     "en Hotmart: si cambió, no se suma.</p>")
    if status == "publicada":
        parts.append(f'<form method="post" action="{path}/retire">{_hidden("csrf_token", csrf)}'
                     f'<input type="text" name="motivo" maxlength="{DISCARD_REASON_MAX}" '
                     'placeholder="Motivo (opcional)" autocomplete="off">'
                     '<button type="submit" class="button">Retirar</button></form>'
                     '<p class="meta">Si la retirás, la instancia deja de aceptar esta oferta: una compra no recibe '
                     "la bienvenida y un carrito o un pago rechazado de esta oferta no entra a la recuperación. "
                     "Se puede volver a sumar después.</p>")
    if status in ("borrador", "validada"):
        parts.append(f'<div class="divider"></div><form method="post" action="{path}/discard">'
                     f'{_hidden("csrf_token", csrf)}'
                     f'<input type="text" name="motivo" maxlength="{DISCARD_REASON_MAX}" '
                     'placeholder="Motivo (opcional)" autocomplete="off">'
                     '<button type="submit" class="button">Descartar</button></form>')
    return "".join(parts)


def render_offer(found: Mapping[str, Any], addition_id: str, *, product_name: str | None, csrf: str = "",
                 done: Mapping[str, str] | None = None, time_zone: str | None = None) -> str:
    """El cuerpo de la pagina. Sin el id, la huella ni IDs de Slack a la vista."""
    status = str(found.get("effective_status") or found.get("status"))
    label, chip, meaning = _STATE.get(status, ("—", None, ""))
    hotmart = found.get("hotmart") if isinstance(found.get("hotmart"), Mapping) else {}
    code = found.get("codigo")
    warnings = [item for item in found.get("advertencias") or [] if isinstance(item, Mapping)]
    warn_html = ""
    if any(item.get("code") == "precio_distinto_del_producto" for item in warnings):
        warn_html += ('<div class="notice notice--warn"><p>El precio de esta oferta es distinto del precio del '
                      "producto. Fuera de una campaña que traiga su precio, el agente no lo puede decir: si lo "
                      "intenta, la guarda lo frena y deriva.</p></div>")
    if any(item.get("code") == "ofertas_no_sumables_sin_declarar" for item in warnings):
        warn_html += ('<div class="notice notice--warn"><p>Esta instancia no dijo qué ofertas quedan afuera a '
                      "propósito (la de control, la de GHL). Revisá que esta no sea una de esas.</p></div>")
    side = (f'<section class="panel panel--side"><div class="panel-heading"><h2>{_esc(label)}</h2>'
            f"<p>{_esc(meaning)}</p></div>"
            f'<div class="panel-body">{_actions(found, addition_id, csrf=csrf)}</div></section>')
    what = (
        '<section class="panel"><div class="panel-heading"><h2>Qué cambia para un lead si la aprobás</h2></div>'
        '<div class="panel-body"><ul>'
        "<li><strong>Una compra</strong> de esta oferta recibe la bienvenida, como las demás ofertas del producto.</li>"
        "<li><strong>Un carrito abandonado o un pago rechazado</strong> de esta oferta entra a la recuperación de la "
        "instancia, con los mismos mensajes y el mismo control de siempre.</li>"
        "<li><strong>El link de una campaña</strong> con esta oferta pasa a salir.</li>"
        "<li>Nada más cambia: las otras ofertas siguen iguales y ninguna recuperación se pausa ni se prende.</li>"
        "</ul></div></section>")
    return (f'<header class="page-header"><p class="meta"><a href="{PREFIX}/">Aprobación de flujos</a></p>'
            f'<h1>Sumar la oferta {_esc(code)}</h1>'
            f'<div class="meta">{_chip(label, chip)}</div></header>'
            f"{_done(done or {})}{warn_html}"
            '<div class="layout"><div class="stack">'
            '<section class="panel"><div class="panel-heading"><h2>La oferta</h2></div>'
            '<div class="panel-body">'
            f"<p>Producto: <strong>{_esc(product_name or found.get('producto') or '—')}</strong></p>"
            f"<p>Oferta de Hotmart: <strong>{_esc(code)}</strong> · {_esc(hotmart.get('nombre') or 'sin nombre')}</p>"
            f"<p>Precio: <strong>{_esc(hotmart.get('precio'))} {_esc(hotmart.get('moneda'))}</strong>, "
            f"pago único</p>"
            f'<p class="meta">Leído de Hotmart el {_esc(_when(hotmart.get("leido_en"), time_zone))}. '
            "Se vuelve a leer al aprobar.</p>"
            f"<p>Página donde va el link: <code>{_esc(found.get('url'))}</code></p>"
            f"<p>Para qué: {_esc(found.get('purpose'))}</p>"
            "</div></section>"
            f"{what}"
            f"</div>{side}</div>")


def routes(*, reader: Any, configs: Callable[[], Iterable[CommercialAllyConfig]],
           resolve: Callable[[CommercialAllyConfig], Awaitable[tuple[CommercialAllyConfig, tuple[OfferLanding, ...]]]],
           refresh: Callable[[], Awaitable[bool]] | None,
           hotmart_timeout: float = HOTMART_TIMEOUT_SECONDS) -> Callable[[FastAPI, PageTools], None]:
    """Las rutas, para ``register_flow_approval_routes(extra_routes=...)``.

    ``reader``: la lectura de Hotmart de E1 (``read_product``). ``configs``: los bindings del
    manifiesto (el de cada producto). ``resolve``: la lectura v2 que compara contra la base
    (``resolve_commercial_ally_runtime_binding_v2``): devuelve lo esperado. ``refresh``: el de la
    capa (``OfferOverlayRefresher.refresh``), para que se note en el acto.
    """
    def register(app: FastAPI, tools: PageTools) -> None:
        instance = tools.instance
        calls = _Calls(tools.store)

        def login() -> Response:
            return tools.logged_out(_login(None))

        def not_found(title: str) -> Response:
            return _page(title, "No existe esa oferta en esta instancia.", 404)

        @app.get(PREFIX + "/o/{addition_id}")
        async def offer_page(addition_id: str, request: Request) -> Response:
            if not _canonical_uuid(addition_id):
                return _page("Oferta", "No existe esa oferta.", 404)
            who = await tools.who(request)
            if who is None:
                return login()
            user, secret = who
            try:
                found = await calls.get(instance, _sha(secret), addition_id)
            except SessionInvalid:
                return login()
            except StoreRejected:
                return not_found("Oferta")
            except StoreUnavailable:
                logger.info("flow_approval route=offer status=503")
                return _page("Oferta", "El almacén no contestó. Probá en un rato.", 503)
            logger.info("flow_approval route=offer addition=%s status=%s", addition_id, found.get("status"))
            csrf = tools.config.csrf_token(secret)
            names = {config.funnel_ref: config.product_name for config in configs()}
            body = render_offer(found, addition_id, product_name=names.get(str(found.get("funnel_ref"))), csrf=csrf,
                                done=_done_from_query(request, tools.config, secret), time_zone=tools.time_zone)
            return HTMLResponse(_shell("Oferta sumada", body, user=user, csrf=csrf, show_user_id=False))

        async def plan_for(found: Mapping[str, Any]) -> list[dict[str, Any]] | str:
            """Relee Hotmart y el binding; el plan, o el codigo que frena."""
            hotmart = found.get("hotmart") if isinstance(found.get("hotmart"), Mapping) else {}
            try:
                reading = await asyncio.wait_for(reader.read_product(int(hotmart.get("producto_id"))),
                                                 hotmart_timeout)
            except Exception as error:  # noqa: BLE001 - el log lleva solo el tipo y el status de Hotmart
                logger.warning("flow_approval route=offer_publish hotmart_read_failed error_type=%s status=%s",
                               type(error).__name__, getattr(error, "status_code", None))
                return "hotmart_no_contesta"
            problem = hotmart_problem(reading, found)
            if problem is not None:
                return problem
            config = next((item for item in configs() if item.funnel_ref == found.get("funnel_ref")), None)
            if config is None or config.binding_version != found.get("binding_version"):
                return "instance_offer_binding_not_active"
            try:
                expected, _ = await resolve(config)
            except Exception as error:  # noqa: BLE001 - la lectura del binding puede fallar de muchas formas
                logger.warning("flow_approval route=offer_publish binding_read_failed error_type=%s",
                               type(error).__name__)
                return "binding_no_cierra"
            return publish_plan(expected, found)

        @app.post(PREFIX + "/o/{addition_id}/publish")
        async def offer_publish(addition_id: str, request: Request) -> Response:
            title = "Aprobar y sumar"
            if not _canonical_uuid(addition_id):
                return _page(title, "No existe esa oferta.", 404)
            checked = await tools.write_form(request, title=title, fields={"csrf_token", "fingerprint"})
            if isinstance(checked, Response):
                return checked
            user, secret, form = checked
            page = f"{PREFIX}/o/{addition_id}"
            session = _sha(secret)
            if not _FINGERPRINT.fullmatch(form["fingerprint"]):
                return tools.back(secret, page, hecho="instance_offer_fingerprint_invalid")
            try:
                found = await calls.get(instance, session, addition_id)
                if found.get("status") == "publicada":
                    return tools.back(secret, page, hecho="ya_publicada")
                if found.get("effective_status") == "validada":
                    if form["fingerprint"] != found.get("fingerprint"):
                        return tools.back(secret, page, hecho="instance_offer_fingerprint_mismatch")
                    plan = await plan_for(found)
                    if isinstance(plan, str):
                        logger.info("flow_approval route=offer_publish addition=%s result=%s", addition_id, plan)
                        return tools.back(secret, page, hecho=plan)
                else:
                    plan = []  # la base contesta por que no (vencida, sin validar, cerrada)
                result = await calls.publish(instance, session, addition_id, form["fingerprint"], plan)
            except SessionInvalid:
                return login()
            except StoreRejected as rejected:
                if rejected.code == "instance_offer_not_found":
                    return not_found(title)
                return tools.back(secret, page, hecho=rejected.code)
            except StoreUnavailable:
                return _page(title, "El almacén no contestó. Probá en un rato.", 503)
            if result.get("ok") is not True:
                code = str(result.get("reason_code") or "instance_offer_final")
                logger.info("flow_approval route=offer_publish addition=%s result=%s", addition_id, code)
                return tools.back(secret, page, hecho=code)
            if result.get("replayed") is True:
                return tools.back(secret, page, hecho="ya_publicada")
            # Que se note ya, sin esperar el lazo de 60 s.
            refreshed = await refresh() if refresh is not None else False
            notice = "sin_conector"
            if tools.notify is not None:
                notice = await tools.notify(NOTICE_PUBLISHED, "oferta_sumada", f"oferta-{str(found['codigo']).lower()}",
                                            user, addition_id)
            logger.info("flow_approval route=offer_publish addition=%s result=publicada refresh=%s notice=%s",
                        addition_id, refreshed, notice)
            return tools.back(secret, page, hecho="publicada", aviso=notice)

        @app.post(PREFIX + "/o/{addition_id}/discard")
        async def offer_discard(addition_id: str, request: Request) -> Response:
            title = "Descartar"
            if not _canonical_uuid(addition_id):
                return _page(title, "No existe esa oferta.", 404)
            checked = await tools.write_form(request, title=title, fields={"csrf_token"},
                                             optional=frozenset({"motivo"}))
            if isinstance(checked, Response):
                return checked
            _, secret, form = checked
            page = f"{PREFIX}/o/{addition_id}"
            reason = form.get("motivo", "").strip() or DISCARD_DEFAULT_REASON
            try:
                result = await calls.discard(instance, _sha(secret), addition_id, reason)
            except SessionInvalid:
                return login()
            except StoreRejected as rejected:
                if rejected.code == "instance_offer_not_found":
                    return not_found(title)
                return tools.back(secret, page, hecho=rejected.code)
            except StoreUnavailable:
                return _page(title, "El almacén no contestó. Probá en un rato.", 503)
            code = "descartada" if result.get("ok") is True else str(result.get("reason_code") or "instance_offer_final")
            logger.info("flow_approval route=offer_discard addition=%s result=%s", addition_id, code)
            return tools.back(secret, page, hecho=code)

        async def retire_plan_for(found: Mapping[str, Any]) -> list[dict[str, Any]] | str:
            """Relee el binding (sin Hotmart); el plan de retirar, o el codigo que frena."""
            code = found.get("codigo")
            config = next((item for item in configs() if item.funnel_ref == found.get("funnel_ref")), None)
            if config is None or config.binding_version != found.get("binding_version"):
                return "instance_offer_binding_not_active"
            if code in dataclasses.replace(config, overlay=None).accepted_offer_codes:
                return "oferta_declarada_en_el_manifiesto"
            try:
                expected, _ = await resolve(config)
            except Exception as error:  # noqa: BLE001 - la lectura del binding puede fallar de muchas formas
                logger.warning("flow_approval route=offer_retire binding_read_failed error_type=%s",
                               type(error).__name__)
                return "binding_no_cierra"
            if code not in expected.additional_offer_codes:
                return "oferta_no_esta_en_el_binding"
            return retire_plan(expected, found)

        @app.post(PREFIX + "/o/{addition_id}/retire")
        async def offer_retire(addition_id: str, request: Request) -> Response:
            title = "Retirar"
            if not _canonical_uuid(addition_id):
                return _page(title, "No existe esa oferta.", 404)
            checked = await tools.write_form(request, title=title, fields={"csrf_token"},
                                             optional=frozenset({"motivo"}))
            if isinstance(checked, Response):
                return checked
            user, secret, form = checked
            page = f"{PREFIX}/o/{addition_id}"
            session = _sha(secret)
            reason = form.get("motivo", "").strip() or RETIRE_DEFAULT_REASON
            try:
                found = await calls.get(instance, session, addition_id)
                if found.get("status") == "retirada":
                    return tools.back(secret, page, hecho="ya_retirada")
                if found.get("status") != "publicada":
                    return tools.back(secret, page, hecho="instance_offer_not_published")
                plan = await retire_plan_for(found)
                if isinstance(plan, str):
                    logger.info("flow_approval route=offer_retire addition=%s result=%s", addition_id, plan)
                    return tools.back(secret, page, hecho=plan)
                result = await calls.retire(instance, session, addition_id, reason, plan)
            except SessionInvalid:
                return login()
            except StoreRejected as rejected:
                if rejected.code == "instance_offer_not_found":
                    return not_found(title)
                return tools.back(secret, page, hecho=rejected.code)
            except StoreUnavailable:
                return _page(title, "El almacén no contestó. Probá en un rato.", 503)
            if result.get("ok") is not True:
                code = str(result.get("reason_code") or "instance_offer_final")
                logger.info("flow_approval route=offer_retire addition=%s result=%s", addition_id, code)
                return tools.back(secret, page, hecho=code)
            if result.get("replayed") is True:
                return tools.back(secret, page, hecho="ya_retirada")
            # Que se note ya: la capa deja de aceptar la oferta sin esperar el lazo de 60 s.
            refreshed = await refresh() if refresh is not None else False
            notice = "sin_conector"
            if tools.notify is not None:
                notice = await tools.notify(NOTICE_PAUSED, "oferta_retirada", f"oferta-{str(found['codigo']).lower()}",
                                            user, addition_id)
            logger.info("flow_approval route=offer_retire addition=%s result=retirada refresh=%s notice=%s",
                        addition_id, refreshed, notice)
            return tools.back(secret, page, hecho="retirada", aviso=notice)

    return register
