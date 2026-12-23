"""Mandar una plantilla a Meta desde el chat con el Automation Expert (template-request-v1 1.4.0, DAN-269).

Dos rutas del AE, solo con ``META_TEMPLATES_CHAT_SUBMIT_ENABLED``:

* ``POST /internal/automation-expert/v1/template-requests/{id}/submit``: manda una
  solicitud **ya validada**. Hace lo mismo que «Mandar a Meta» de la pagina
  (``template_approval``: aprobar, tope por dia, buscar por nombre, crear y
  anotar), con el pedido congelado al validar: del chat no viaja ningun texto.
* ``GET /internal/automation-expert/v1/meta-templates/{name}``: como esta una
  plantilla en Meta ahora, la haya pedido quien la haya pedido. Si esta aprobada
  y no llego al catalogo de la bandeja, pide la sincronizacion y la espera.

**Quien la manda.** El plugin pone el ID de Slack de la sesion de Hermes, nunca el
modelo, y aca se compara con ``FLOW_APPROVAL_SLACK_APPROVERS`` (la regla de
``agent_global_pause``): ``not_an_approver`` si no esta. La base sigue sin darle
al rol del AE permiso para aprobar. El bridge abre, con la clave del aprobador,
una sesion de esa persona que vale para este envio y la revoca al terminar: asi
la solicitud queda aprobada a su nombre con las mismas funciones que la pagina.

**El si.** ``confirmed`` lo calcula el plugin comparando lo que la persona leyo y contesto con el pedido
congelado (``template_confirmation.py``); sin el, ``confirmation_required`` y no sale nada.

**Con imagen o video, solo la pagina** (``template_submit_page_only``): mandarla aprueba tambien ese medio, y en el
chat la persona no lo ve.

Mandar una plantilla a revision no le escribe a nadie. El log lleva la ruta, el id
y el codigo; nunca el texto ni quien la mando.
"""

from __future__ import annotations

import hmac
import logging
import re
import secrets
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request

from .flow_approval import PREFIX as PAGE_PREFIX
from .flow_approval import PageTools, SessionInvalid, StoreRejected, StoreUnavailable, _canonical_uuid, _sha
from .flow_change_api import PREFIX, EntryRefused, _body, _check_keys, _requested_by
from .meta_templates import MetaTemplatesClient, MetaTemplatesError
from .template_status import read_catalog, wait_for_catalog

__all__ = ["ChatSubmit", "check_settings", "register"]

logger = logging.getLogger(__name__)

CONTRACT = "template-request-v1"
CONTRACT_VERSION = "1.4.0"
STATE_MINUTES = 5
SESSION_MINUTES = 10
# Las esperas a que Chatwoot traiga el catalogo, con la persona esperando la respuesta.
CATALOG_WAITS = (2.0, 3.0, 5.0)
_NAME = re.compile(r"^[a-z0-9][a-z0-9_]{0,511}$")
# Los resultados en que Meta ya tiene la plantilla. Lo demas es un motivo de la base o un error del envio.
_ANSWERED = {"enviada", "meta_aprobada", "meta_rechazada", "ya_enviada"}

Submit = Callable[..., Awaitable[tuple[str, str | None]]]


@dataclass(frozen=True)
class ChatSubmit:
    """Lo que las rutas del chat necesitan ademas de la pagina."""

    token: str
    chatwoot: Any
    inbox_id: int
    # Si el aviso de cuando Meta contesta puede salir en el hilo: el AE solo lo promete con esto.
    notices_ready: bool
    git_sha: str = "unknown"
    catalog_waits: tuple[float, ...] = CATALOG_WAITS


def check_settings(settings: Any) -> None:
    if getattr(settings, "meta_templates_chat_submit_enabled", False) and not settings.meta_templates_enabled:
        raise ValueError("META_TEMPLATES_CHAT_SUBMIT_ENABLED requires META_TEMPLATES_ENABLED")


def register(app: FastAPI, tools: PageTools, *, chat: ChatSubmit, meta: MetaTemplatesClient, submit: Submit,
             describe_error: Callable[[object], str]) -> None:
    store, instance, config = tools.store, tools.instance, tools.config

    def authenticate(authorization: str | None) -> None:
        expected = f"Bearer {chat.token}"
        if authorization is None or not hmac.compare_digest(authorization.encode("utf-8"), expected.encode("utf-8")):
            raise HTTPException(status_code=401, detail="automation_expert_change_authentication_required",
                                headers={"WWW-Authenticate": "Bearer"})

    def envelope(data: Mapping[str, Any]) -> dict[str, Any]:
        return {"contract": CONTRACT, "contract_version": CONTRACT_VERSION, "instance": dict(instance),
                "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                "bridge_git_sha": chat.git_sha, "data": dict(data)}

    async def open_session(user: str) -> str:
        """El hash de la sesion de un solo envio, a nombre de quien lo pidio (ya comparado con la lista)."""
        state, session = _sha(secrets.token_urlsafe(32)), _sha(secrets.token_urlsafe(32))
        begun = await store.begin_oidc(instance, state_hash=state, nonce_hash=_sha(secrets.token_urlsafe(32)),
                                       return_path=f"{PAGE_PREFIX}/",
                                       expires_at=tools.now() + timedelta(minutes=STATE_MINUTES))
        if begun.get("ok") is not True:
            raise StoreUnavailable()
        await store.consume_oidc(instance, state_hash=state)
        await store.create_session(instance, state_hash=state, session_hash=session, team_id=config.slack_team_id,
                                   user_id=user, expires_at=tools.now() + timedelta(minutes=SESSION_MINUTES))
        return session

    async def close_session(session: str) -> None:
        try:
            await store.revoke_session(instance, session_hash=session)
        except (SessionInvalid, StoreRejected, StoreUnavailable):
            # Vence sola a los SESSION_MINUTES, y su secreto no salio de este pedido.
            logger.info("template_request route=submit session=not_revoked")

    @app.post(f"{PREFIX}/template-requests/{{request_id}}/submit")
    async def submit_template_request(request_id: str, request: Request,
                                      authorization: str | None = Header(default=None)) -> Any:
        authenticate(authorization)
        if not _canonical_uuid(request_id):
            raise HTTPException(status_code=422, detail="invalid_request_id")
        body = _check_keys(await _body(request), required={"revision", "requested_by", "confirmed"},
                           allowed={"revision", "requested_by", "confirmed"})
        if type(body["revision"]) is not int:
            raise EntryRefused("invalid_body", {"field": "revision", "problem": "not_an_integer"})
        if type(body["confirmed"]) is not bool:
            raise EntryRefused("invalid_body", {"field": "confirmed", "problem": "not_a_boolean"})
        user = _requested_by(body)
        if user not in config.approvers:
            logger.info("template_request route=submit request_id=%s status=403 code=not_an_approver", request_id)
            raise HTTPException(status_code=403, detail="not_an_approver")
        if body["confirmed"] is not True:
            logger.info("template_request route=submit request_id=%s status=409 code=confirmation_required", request_id)
            raise HTTPException(status_code=409, detail="confirmation_required")
        session: str | None = None
        try:
            session = await open_session(user)
            found = await store.get_template_request(instance, session_hash=session, request_id=request_id)
            if found.get("revision") != body["revision"]:
                raise HTTPException(status_code=409, detail="meta_template_revision_mismatch")
            draft = found.get("draft")
            if isinstance(draft, Mapping) and draft.get("encabezado_medio") is not None:
                raise HTTPException(status_code=409, detail="template_submit_page_only")
            fingerprint = found.get("fingerprint")
            if not isinstance(fingerprint, str):
                raise HTTPException(status_code=409, detail="meta_template_not_validated")
            result, state = await submit(request_id=request_id, session=session, fingerprint=fingerprint)
        except StoreRejected as rejected:
            missing = rejected.code == "meta_template_request_not_found"
            raise HTTPException(status_code=404 if missing else 409, detail=rejected.code) from None
        except (SessionInvalid, StoreUnavailable):
            logger.info("template_request route=submit request_id=%s status=503", request_id)
            raise HTTPException(status_code=503, detail="automation_expert_change_unavailable") from None
        finally:
            if session is not None:
                await close_session(session)
        logger.info("template_request route=submit request_id=%s result=%s", request_id, result)
        if result.startswith("meta_template_"):
            raise HTTPException(status_code=409, detail=result)
        answered = result in _ANSWERED
        unrecorded = result == "meta_sin_registrar"
        return envelope({
            "request_id": request_id, "template_name": found.get("template_name"),
            "result": result if answered or unrecorded else "no_llego_a_meta", "status": state,
            "send_error_text": None if answered or unrecorded else describe_error(result),
            "notice_in_thread": chat.notices_ready})

    @app.get(f"{PREFIX}/meta-templates/{{name}}")
    async def check_meta_template(name: str, authorization: str | None = Header(default=None)) -> Any:
        authenticate(authorization)
        if not _NAME.fullmatch(name):
            raise EntryRefused("invalid_query", {"field": "name", "problem": "not_a_template_name"})
        try:
            templates = await meta.find_by_name(name)
        except MetaTemplatesError as error:
            logger.info("template_request route=check status=503 code=%s", error.code)
            raise HTTPException(status_code=503, detail="meta_templates_unavailable") from None
        approved = {template.language for template in templates if template.status == "APPROVED"}

        def usable(catalog: list[Mapping[str, Any]] | None) -> set[object]:
            return {row.get("language") for row in catalog or ()
                    if row.get("name") == name and str(row.get("status", "")).upper() == "APPROVED"}

        catalog = await read_catalog(chat.chatwoot, chat.inbox_id) if approved else None
        if approved and not approved <= usable(catalog):
            catalog = await wait_for_catalog(chat.chatwoot, chat.inbox_id, lambda rows: approved <= usable(rows),
                                             chat.catalog_waits)
        ready = usable(catalog) & approved
        logger.info("template_request route=check status=200 found=%s ready=%s", len(templates), len(ready))
        return envelope({"name": name, "found": bool(templates), "templates": [
            {"language": template.language, "status": template.status, "category": template.category,
             "rejected_reason": template.rejected_reason if template.status == "REJECTED" else None,
             "ready_to_use": template.language in ready} for template in templates]})
