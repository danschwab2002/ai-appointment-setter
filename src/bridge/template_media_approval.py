"""La pagina del medio del encabezado de una plantilla (template-header-media-v1, G1-17 E3).

Rutas, solo con ``TEMPLATE_MEDIA_LAYER_ENABLED`` (apagado no existen y dan 404), con la misma sesion de
«Entrar con Slack», la misma lista de aprobadores, el mismo CSRF y el mismo PRG que la pagina de flujos:

* ``GET  /flow-approval/m/{id}``: la plantilla, el link con lo que midio el bridge (tipo, peso, codecs, la
  hora) y, si la plantilla ya tiene otro medio aprobado, que este lo reemplaza. **No incrusta la imagen ni
  el video** (D-h): un link «abrir» alcanza y el ``_CSP`` de la pagina queda igual.
* ``POST .../publish``: «Aprobar». **El si de una persona de la lista.** Antes de llamar a la base el bridge
  vuelve a **bajar el archivo**: si no baja o el sha256 no es el validado, frena («el archivo cambio»). Con
  el sha256 recien bajado llama a ``approver_publish_template_header_media_v1``, que retira en la misma
  transaccion el medio anterior de la plantilla (D-f). Avisa al canal (OPS-005 ``medio_aprobado``).
* ``POST .../discard``: «Descartar», un borrador o una validada.
* ``POST .../retire``: «Retirar» una publicada (OPS-003 ``medio_retirado``). No baja nada: retirar tiene que
  poder hacerse siempre.

**Desde E4 lo que manda lee la capa** (``header_media_layer``): aprobar o retirar cambia el envio en el
acto (``refresh``), y la pagina lo dice. El log lleva la ruta, el id y el codigo; nunca el link ni IDs de Slack.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
import logging
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, Response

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
from .header_media_probe import MediaCheck, probe_media

__all__ = ["render_media", "routes"]

logger = logging.getLogger(__name__)

DISCARD_DEFAULT_REASON = "descartado desde la pagina de aprobacion"
RETIRE_DEFAULT_REASON = "retirado desde la pagina de aprobacion"
PROBE_TIMEOUT_SECONDS = 60.0

_STATE = {
    "borrador": ("Sin validar", "chip--warn", "El agente todavía no lo validó: no se puede aprobar."),
    "validada": ("Esperando el sí", "chip--info", "Listo para revisar. No cambia nada hasta que lo apruebes."),
    "publicada": ("Aprobado", "chip--ok", "Es el medio de esta plantilla."),
    "retirada": ("Retirado", None, "Ya no es el medio de esta plantilla."),
    "vencida": ("Vencido", None, "Pasaron 24 horas sin aprobarlo: hay que volver a validarlo."),
    "descartada": ("Descartado", None, "No se aprobó."),
}
_WORD = {"image": "la imagen", "video": "el video"}
_DONE_OK = {"publicada": "Listo: el medio quedó aprobado.", "ya_publicada": "Ya estaba aprobado.",
            "descartada": "Descartado.", "retirada": "Listo: el medio quedó retirado.",
            "ya_retirada": "Ya estaba retirado."}
_DONE_WARN = {
    "link_no_baja": "El link no bajó y sin revisarlo no se aprueba. Probá de nuevo en un rato.",
    "medio_cambio": "El archivo del link cambió desde que se validó. Pedile al agente que lo vuelva a proponer.",
    "template_media_file_changed": "El archivo del link cambió desde que se validó. Pedile al agente que lo vuelva "
                                   "a proponer.",
    "template_media_expired": "Pasaron 24 horas desde que se validó. Pedile al agente que lo vuelva a validar.",
    "template_media_not_validated": "El medio no está validado: el agente tiene que validarlo antes.",
    "template_media_final": "Ya no se puede: el medio se cerró.",
    "template_media_fingerprint_mismatch": "El medio cambió desde que lo abriste. Volvé a abrirlo y miralo de nuevo.",
    "template_media_fingerprint_invalid": "El medio cambió desde que lo abriste. Volvé a abrirlo y miralo de nuevo.",
    "flow_store_text_invalid": "El motivo no se pudo guardar: escribilo en una línea.",
    "template_media_not_published": "Solo se puede retirar un medio aprobado.",
}


class _Calls:
    """Las funciones de la pagina (20261211200000), con el cliente y la clave de la pagina."""

    def __init__(self, store: Any) -> None:
        self._rpc: Callable[[str, Mapping[str, Any]], Awaitable[dict[str, Any]]] = store._rpc

    async def get(self, instance: Mapping[str, str], session: str, media_id: str) -> dict[str, Any]:
        return await self._rpc("approver_get_template_header_media_v1", {
            "p_instance": instance, "p_session_hash": session, "p_media_id": media_id})

    async def publish(self, instance: Mapping[str, str], session: str, media_id: str, fingerprint: str,
                      sha256: str) -> dict[str, Any]:
        return await self._rpc("approver_publish_template_header_media_v1", {
            "p_instance": instance, "p_session_hash": session, "p_media_id": media_id,
            "p_fingerprint": fingerprint, "p_sha256": sha256})

    async def discard(self, instance: Mapping[str, str], session: str, media_id: str, reason: str) -> dict[str, Any]:
        return await self._rpc("approver_discard_template_header_media_v1", {
            "p_instance": instance, "p_session_hash": session, "p_media_id": media_id, "p_reason": reason})

    async def retire(self, instance: Mapping[str, str], session: str, media_id: str, reason: str) -> dict[str, Any]:
        return await self._rpc("approver_retire_template_header_media_v1", {
            "p_instance": instance, "p_session_hash": session, "p_media_id": media_id, "p_reason": reason})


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
            return moment.astimezone(ZoneInfo(time_zone)).strftime("%d/%m/%Y %H:%M") + f" ({time_zone})"
        return moment.strftime("%d/%m/%Y %H:%M UTC")
    except (ValueError, KeyError):
        return value


def _size(value: object) -> str:
    if not isinstance(value, int):
        return "—"
    if value >= 1024 * 1024:
        return f"{value / (1024 * 1024):.1f} MB"
    return f"{max(1, round(value / 1024))} KB"


_CODEC = {"avc1": "H.264", "avc3": "H.264", "mp4a": "AAC"}


def _codecs(medio: Mapping[str, Any]) -> str | None:
    video = medio.get("video_codec")
    if not isinstance(video, str):
        return None
    audio = medio.get("audio_codec")
    text = _CODEC.get(video, video)
    return f"{text} + {_CODEC.get(audio, audio)}" if isinstance(audio, str) else f"{text}, sin audio"


def _actions(found: Mapping[str, Any], media_id: str, *, csrf: str) -> str:
    status = found.get("effective_status") or found.get("status")
    path = f"{PREFIX}/m/{_esc(media_id)}"
    parts: list[str] = []
    if status == "validada" and isinstance(found.get("fingerprint"), str):
        parts.append(f'<form method="post" action="{path}/publish">{_hidden("csrf_token", csrf)}'
                     f'{_hidden("fingerprint", found.get("fingerprint"))}'
                     '<button type="submit" class="button primary">Aprobar</button></form>'
                     '<p class="meta">Antes de aprobarlo se vuelve a bajar el archivo del link: si cambió, '
                     "no se aprueba.</p>")
    if status == "publicada":
        parts.append(f'<form method="post" action="{path}/retire">{_hidden("csrf_token", csrf)}'
                     f'<input type="text" name="motivo" maxlength="{DISCARD_REASON_MAX}" '
                     'placeholder="Motivo (opcional)" autocomplete="off">'
                     '<button type="submit" class="button">Retirar</button></form>')
    if status in ("borrador", "validada"):
        parts.append(f'<div class="divider"></div><form method="post" action="{path}/discard">'
                     f'{_hidden("csrf_token", csrf)}'
                     f'<input type="text" name="motivo" maxlength="{DISCARD_REASON_MAX}" '
                     'placeholder="Motivo (opcional)" autocomplete="off">'
                     '<button type="submit" class="button">Descartar</button></form>')
    return "".join(parts)


def render_media(found: Mapping[str, Any], media_id: str, *, csrf: str = "", done: Mapping[str, str] | None = None,
                 time_zone: str | None = None) -> str:
    """El cuerpo de la pagina. Sin el id, la huella, el sha256 ni IDs de Slack a la vista; sin incrustar el medio."""
    status = str(found.get("effective_status") or found.get("status"))
    label, chip, meaning = _STATE.get(status, ("—", None, ""))
    medio = found.get("medio") if isinstance(found.get("medio"), Mapping) else {}
    kind = medio.get("tipo")
    word = _WORD.get(str(kind), "el medio")
    url = medio.get("url")
    warnings = [item for item in found.get("advertencias") or [] if isinstance(item, Mapping)]
    notes = ""
    current = found.get("publicada_actual")
    if isinstance(current, Mapping) and status in ("borrador", "validada"):
        notes += ('<div class="notice notice--warn"><p>Esta plantilla ya tiene un medio aprobado '
                  f'(<a href="{_esc(current.get("url"))}" rel="noopener noreferrer" target="_blank">abrir</a>). '
                  "Si aprobás este, reemplaza al otro. Meta revisó el ejemplo que se subió al crear la plantilla, no "
                  "este archivo: mirá que diga lo mismo.</p></div>")
    if any(item.get("code") == "medio_pesado" for item in warnings):
        notes += ('<div class="notice notice--warn"><p>El archivo es pesado: Meta lo baja una vez por cada '
                  "persona a la que se le manda. En un masivo grande conviene uno más liviano.</p></div>")
    recheck = found.get("recheo") if isinstance(found.get("recheo"), Mapping) else {}
    if status == "publicada" and recheck.get("estado") == "con_problema":
        notes += ('<div class="notice notice--warn"><p>La revisión diaria encontró un problema con el link: '
                  f"{_esc(recheck.get('problema'))}. Mientras no se arregle, un mensaje con esta plantilla puede "
                  "fallar en Meta.</p></div>")
    codecs = _codecs(medio)
    side = (f'<section class="panel panel--side"><div class="panel-heading"><h2>{_esc(label)}</h2>'
            f"<p>{_esc(meaning)}</p></div>"
            f'<div class="panel-body">{_actions(found, media_id, csrf=csrf)}</div></section>')
    what = ('<section class="panel"><div class="panel-heading"><h2>Qué cambia si lo aprobás</h2></div>'
            '<div class="panel-body"><ul>'
            f"<li>Queda como {_esc(word)} del encabezado de la plantilla <strong>"
            f"{_esc(found.get('plantilla'))}</strong>.</li>"
            "<li><strong>Cambia los envíos en el acto:</strong> los flujos y los masivos que usan esta plantilla "
            "salen con este archivo (un masivo, si no trae otro link). Un video sale solo si la instancia tiene "
            "prendido el video en plantillas.</li>"
            "<li>Solo archivos públicos: nada con datos de personas (capturas de chats, comprobantes).</li>"
            "</ul></div></section>")
    return (f'<header class="page-header"><p class="meta"><a href="{PREFIX}/">Aprobación de flujos</a></p>'
            f"<h1>{_esc(word.capitalize())} de la plantilla {_esc(found.get('plantilla'))}</h1>"
            f'<div class="meta">{_chip(label, chip)}</div></header>'
            f"{_done(done or {})}{notes}"
            '<div class="layout"><div class="stack">'
            '<section class="panel"><div class="panel-heading"><h2>El medio</h2></div>'
            '<div class="panel-body">'
            f"<p>Plantilla: <strong>{_esc(found.get('plantilla'))}</strong> · idioma {_esc(found.get('idioma'))} · "
            f"encabezado {_esc('imagen' if kind == 'image' else 'video')}</p>"
            f'<p>Link: <code>{_esc(url)}</code> · <a href="{_esc(url)}" rel="noopener noreferrer" '
            'target="_blank">abrir</a></p>'
            f"<p>Archivo: <strong>{_esc(medio.get('content_type'))}</strong>, {_esc(_size(medio.get('bytes')))}"
            + (f", {_esc(codecs)}" if codecs else "") + "</p>"
            f'<p class="meta">Revisado por el bridge el {_esc(_when(medio.get("medido_en"), time_zone))}. '
            "Se vuelve a bajar al aprobar.</p>"
            f"<p>Para qué: {_esc(found.get('purpose'))}</p>"
            "</div></section>"
            f"{what}"
            f"</div>{side}</div>")


def routes(*, probe: Callable[[str, str], Awaitable[MediaCheck]] | None = None,
           probe_timeout: float = PROBE_TIMEOUT_SECONDS,
           refresh: Callable[[], Awaitable[bool]] | None = None) -> Callable[[FastAPI, PageTools], None]:
    """Las rutas, para ``register_flow_approval_routes(extra_routes=...)``.

    ``probe``: la revision del archivo (``header_media_probe.probe_media``), inyectable para las pruebas.
    ``refresh`` (G1-17 E4): el de la capa viva (``HeaderMediaLayerRefresher.refresh``), para que publicar o
    retirar se note en el envio en el acto y no a los 60 s. Sin el, nada cambia.
    """
    measure = probe or (lambda url, media_type: probe_media(url, media_type))

    def register(app: FastAPI, tools: PageTools) -> None:
        instance = tools.instance
        calls = _Calls(tools.store)

        def login() -> Response:
            return tools.logged_out(_login(None))

        def not_found(title: str) -> Response:
            return _page(title, "No existe ese medio en esta instancia.", 404)

        @app.get(PREFIX + "/m/{media_id}")
        async def media_page(media_id: str, request: Request) -> Response:
            if not _canonical_uuid(media_id):
                return _page("Medio", "No existe ese medio.", 404)
            who = await tools.who(request)
            if who is None:
                return login()
            user, secret = who
            try:
                found = await calls.get(instance, _sha(secret), media_id)
            except SessionInvalid:
                return login()
            except StoreRejected:
                return not_found("Medio")
            except StoreUnavailable:
                logger.info("flow_approval route=media status=503")
                return _page("Medio", "El almacén no contestó. Probá en un rato.", 503)
            logger.info("flow_approval route=media media=%s status=%s", media_id, found.get("status"))
            csrf = tools.config.csrf_token(secret)
            body = render_media(found, media_id, csrf=csrf, done=_done_from_query(request, tools.config, secret),
                                time_zone=tools.time_zone)
            return HTMLResponse(_shell("Medio de plantilla", body, user=user, csrf=csrf, show_user_id=False))

        async def fresh_sha(found: Mapping[str, Any]) -> str:
            """Vuelve a bajar el archivo: el sha256 de hoy, o el codigo que frena."""
            medio = found.get("medio") if isinstance(found.get("medio"), Mapping) else {}
            try:
                check = await asyncio.wait_for(measure(str(medio.get("url")), str(medio.get("tipo"))), probe_timeout)
            except Exception as error:  # noqa: BLE001 - el log lleva solo el tipo; el link no
                logger.warning("flow_approval route=media_publish probe_failed error_type=%s", type(error).__name__)
                return "link_no_baja"
            if not check.ok or check.sha256 is None:
                return "link_no_baja"
            if check.sha256 != medio.get("sha256"):
                return "medio_cambio"
            return check.sha256

        @app.post(PREFIX + "/m/{media_id}/publish")
        async def media_publish(media_id: str, request: Request) -> Response:
            title = "Aprobar"
            if not _canonical_uuid(media_id):
                return _page(title, "No existe ese medio.", 404)
            checked = await tools.write_form(request, title=title, fields={"csrf_token", "fingerprint"})
            if isinstance(checked, Response):
                return checked
            user, secret, form = checked
            page = f"{PREFIX}/m/{media_id}"
            session = _sha(secret)
            if not _FINGERPRINT.fullmatch(form["fingerprint"]):
                return tools.back(secret, page, hecho="template_media_fingerprint_invalid")
            try:
                found = await calls.get(instance, session, media_id)
                if found.get("status") == "publicada":
                    return tools.back(secret, page, hecho="ya_publicada")
                medio = found.get("medio") if isinstance(found.get("medio"), Mapping) else {}
                sha = str(medio.get("sha256") or "0" * 64)
                if found.get("effective_status") == "validada":
                    if form["fingerprint"] != found.get("fingerprint"):
                        return tools.back(secret, page, hecho="template_media_fingerprint_mismatch")
                    sha = await fresh_sha(found)
                    if sha in ("link_no_baja", "medio_cambio"):
                        logger.info("flow_approval route=media_publish media=%s result=%s", media_id, sha)
                        return tools.back(secret, page, hecho=sha)
                # Si no esta validada, la base contesta por que no (vencida, sin validar, cerrada).
                result = await calls.publish(instance, session, media_id, form["fingerprint"], sha)
            except SessionInvalid:
                return login()
            except StoreRejected as rejected:
                if rejected.code == "template_media_not_found":
                    return not_found(title)
                return tools.back(secret, page, hecho=rejected.code)
            except StoreUnavailable:
                return _page(title, "El almacén no contestó. Probá en un rato.", 503)
            if result.get("ok") is not True:
                code = str(result.get("reason_code") or "template_media_final")
                logger.info("flow_approval route=media_publish media=%s result=%s", media_id, code)
                return tools.back(secret, page, hecho=code)
            if result.get("replayed") is True:
                return tools.back(secret, page, hecho="ya_publicada")
            if refresh is not None:
                await refresh()
            notice = "sin_conector"
            if tools.notify is not None:
                notice = await tools.notify(NOTICE_PUBLISHED, "medio_aprobado", _key_ref(found), user, media_id)
            logger.info("flow_approval route=media_publish media=%s result=publicada replaced=%s notice=%s",
                        media_id, result.get("replaced") is not None, notice)
            return tools.back(secret, page, hecho="publicada", aviso=notice)

        @app.post(PREFIX + "/m/{media_id}/discard")
        async def media_discard(media_id: str, request: Request) -> Response:
            title = "Descartar"
            if not _canonical_uuid(media_id):
                return _page(title, "No existe ese medio.", 404)
            checked = await tools.write_form(request, title=title, fields={"csrf_token"},
                                             optional=frozenset({"motivo"}))
            if isinstance(checked, Response):
                return checked
            _, secret, form = checked
            page = f"{PREFIX}/m/{media_id}"
            reason = form.get("motivo", "").strip() or DISCARD_DEFAULT_REASON
            try:
                result = await calls.discard(instance, _sha(secret), media_id, reason)
            except SessionInvalid:
                return login()
            except StoreRejected as rejected:
                if rejected.code == "template_media_not_found":
                    return not_found(title)
                return tools.back(secret, page, hecho=rejected.code)
            except StoreUnavailable:
                return _page(title, "El almacén no contestó. Probá en un rato.", 503)
            code = "descartada" if result.get("ok") is True else str(result.get("reason_code") or
                                                                       "template_media_final")
            logger.info("flow_approval route=media_discard media=%s result=%s", media_id, code)
            return tools.back(secret, page, hecho=code)

        @app.post(PREFIX + "/m/{media_id}/retire")
        async def media_retire(media_id: str, request: Request) -> Response:
            title = "Retirar"
            if not _canonical_uuid(media_id):
                return _page(title, "No existe ese medio.", 404)
            checked = await tools.write_form(request, title=title, fields={"csrf_token"},
                                             optional=frozenset({"motivo"}))
            if isinstance(checked, Response):
                return checked
            user, secret, form = checked
            page = f"{PREFIX}/m/{media_id}"
            session = _sha(secret)
            reason = form.get("motivo", "").strip() or RETIRE_DEFAULT_REASON
            try:
                found = await calls.get(instance, session, media_id)
                result = await calls.retire(instance, session, media_id, reason)
            except SessionInvalid:
                return login()
            except StoreRejected as rejected:
                if rejected.code == "template_media_not_found":
                    return not_found(title)
                return tools.back(secret, page, hecho=rejected.code)
            except StoreUnavailable:
                return _page(title, "El almacén no contestó. Probá en un rato.", 503)
            if result.get("ok") is not True:
                code = str(result.get("reason_code") or "template_media_final")
                logger.info("flow_approval route=media_retire media=%s result=%s", media_id, code)
                return tools.back(secret, page, hecho=code)
            if result.get("replayed") is True:
                return tools.back(secret, page, hecho="ya_retirada")
            if refresh is not None:
                await refresh()
            notice = "sin_conector"
            if tools.notify is not None:
                notice = await tools.notify(NOTICE_PAUSED, "medio_retirado", _key_ref(found), user, media_id)
            logger.info("flow_approval route=media_retire media=%s result=retirada notice=%s", media_id, notice)
            return tools.back(secret, page, hecho="retirada", aviso=notice)

    return register


def _key_ref(found: Mapping[str, Any]) -> str:
    """El nombre corto del aviso: ``medio-<plantilla>`` en minusculas y guiones, hasta 60."""
    name = str(found.get("plantilla") or "plantilla").lower().replace("_", "-")
    return f"medio-{name}"[:60].rstrip("-")
