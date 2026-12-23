"""Las rutas del Automation Expert para las solicitudes de plantilla (template-request-v1, F-146 parte 2).

El agente redacta una plantilla con el duenio, la guarda como borrador y la
valida; nunca la aprueba ni la manda (eso es de la pagina de aprobacion y del
bridge, partes 3 y 4). Nada de este modulo llama a Meta.

* ``POST /internal/automation-expert/v1/template-requests``: crea o rehace un
  borrador. Corre las reglas (template_request.check) con el catalogo de la
  bandeja si se puede leer; con bloqueos contesta 422
  ``template_request_draft_blocked`` y no guarda.
* ``POST /internal/automation-expert/v1/template-requests/{id}/validate``:
  vuelve a correr las reglas sobre lo guardado, con el catalogo (obligatorio) y,
  si viene de una propuesta de flujo, con el paso ``{a_crear: <nombre>}`` que la
  espera; sin bloqueos arma el pedido exacto de Meta y la burbuja, y la base la
  congela 24 horas con su huella.
* ``GET /internal/automation-expert/v1/template-requests``: las solicitudes y en
  que estado estan (``?estado=abiertas`` o ``todas``, ``&limit=`` de 1 a 50).
* ``GET /internal/automation-expert/v1/template-requests/{id}``: relee una.

Detras de ``META_TEMPLATES_ENABLED`` (apagado por defecto): sin el flag las
rutas no existen. Usa la misma clave del plugin (``AUTOMATION_EXPERT_CHANGE_TOKEN``)
y el mismo JWT del rol ``automation_expert_change`` que las rutas de cambio de
flujos (flow_change_api.py), nunca el de ``service_role``.

El log lleva la ruta, el id, los conteos y el codigo; nunca el texto de la
plantilla, el «para que» ni una clave.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import os
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, fields, is_dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse

from . import template_request as rules
from .flow_change_api import (
    PREFIX,
    EntryRefused,
    FlowChangeStore,
    StoreRejected,
    StoreUnavailable,
    _body,
    _check_keys,
    _requested_by,
    looks_like_identifier,
)
from .flow_definition import TemplateCatalog
from .template_approval import describe_send_error

__all__ = [
    "CONTRACT",
    "CONTRACT_VERSION",
    "DAILY_CAP_DEFAULT",
    "TemplateRequestStore",
    "check_settings",
    "parse_daily_cap",
    "register_template_request_routes",
]

logger = logging.getLogger(__name__)

CONTRACT = rules.CONTRACT
CONTRACT_VERSION = "1.4.0"
LIST_DEFAULT_LIMIT = 20
LIST_MAX_LIMIT = 50
LIST_STATES = {"abiertas": True, "todas": False}
# La lista no trae el intento ni el borrador: se releen, de a una y con tope, solo las que los necesitan.
LIST_DETAIL_MAX = 10
# Leer el estado no espera a un Chatwoot lento: sin catalogo, se contesta sin confirmar.
CATALOG_READ_TIMEOUT_SECONDS = 5.0
# D8: las solicitudes que se mandan a Meta por dia y por instancia. La base acepta de 1 a 20.
DAILY_CAP_DEFAULT = 5
DAILY_CAP_MAX = 20
_ACCESS_TOKEN_MIN_CHARS = 32
_WABA_ID = re.compile(r"^[0-9]{6,32}$")
_GRAPH_VERSION = re.compile(r"^v[0-9]{1,3}\.[0-9]{1,2}$")
_PRODUCT_VERSION = re.compile(r"^v?[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$")
_GIT_SHA = re.compile(r"^[0-9a-f]{7,40}$")
_SLACK_CHANNEL = re.compile(r"^[CDG][A-Z0-9]{8,20}$")
# D-57.1: el canal de la aliada, para la solicitud nueva que llega sin hilo. Un DM no es "el canal de la aliada".
_ALLY_SLACK_CHANNEL = re.compile(r"^[CG][A-Z0-9]{8,20}$")
_SLACK_THREAD_TS = re.compile(r"^[0-9]{1,12}\.[0-9]{1,8}$")
_POINTER = re.compile(r"^(/[a-z0-9_]{1,40}){1,16}$")
_RESULT_STATUS = {
    "meta_template_open_limit": 409,
    "meta_template_revision_limit": 409,
    "meta_template_validation_limit": 409,
    "meta_template_revision_mismatch": 409,
    "meta_template_not_draft": 409,
    "meta_template_request_expired": 409,
    "meta_template_name_taken": 409,
}


class TemplateRequestStore(FlowChangeStore):
    """Las cuatro funciones del agente de 20261102000200, con la clave de su rol (y la relectura de la propuesta)."""

    async def save_request(self, instance: Mapping[str, str], *, request_id: str | None, revision: int | None,
                           draft: Mapping[str, Any], purpose: str, proposal_id: str | None,
                           step_pointer: str | None, requested_by: str,
                           slack_thread: tuple[str, str | None] | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "p_instance": instance, "p_request_id": request_id, "p_expected_revision": revision,
            "p_draft": draft, "p_purpose": purpose, "p_proposal_id": proposal_id,
            "p_step_pointer": step_pointer, "p_requested_by_ref": requested_by}
        if slack_thread is None:
            return await self._rpc("save_meta_template_request_draft_v1", payload)
        return await self._rpc("save_meta_template_request_draft_v2", {
            **payload, "p_slack_channel": slack_thread[0], "p_slack_thread_ts": slack_thread[1]})

    async def record_request_validation(self, instance: Mapping[str, str], *, request_id: str, revision: int,
                                        validator: Mapping[str, Any], result: Mapping[str, Any],
                                        meta_request: Mapping[str, Any] | None, preview: Mapping[str, Any],
                                        requested_by: str) -> dict[str, Any]:
        return await self._rpc("record_meta_template_request_validation_v1", {
            "p_instance": instance, "p_request_id": request_id, "p_revision": revision,
            "p_validator": validator, "p_result": result, "p_meta_request": meta_request,
            "p_preview": preview, "p_requested_by_ref": requested_by})

    async def get_request(self, instance: Mapping[str, str], request_id: str) -> dict[str, Any]:
        return await self._rpc("get_meta_template_request_v1", {"p_instance": instance,
                                                               "p_request_id": request_id})

    async def list_requests(self, instance: Mapping[str, str], *, only_open: bool, limit: int) -> dict[str, Any]:
        return await self._rpc("list_meta_template_requests_v1", {"p_instance": instance,
                                                                 "p_only_open": only_open, "p_limit": limit})


def check_settings(settings: Any) -> None:
    """Lo que exige el flag al arrancar (diseno de F-146, §8).

    Sin la pagina de aprobacion no hay quien apruebe, y sin las rutas de cambio
    del agente no hay quien redacte. El envio a Meta (parte 3) exige ademas el
    token, solo de plantillas y distinto de todo otro valor de la configuracion,
    el WABA, la version de la Graph API y el tope por dia.
    """
    if not getattr(settings, "meta_templates_enabled", False):
        return
    if not getattr(settings, "automation_expert_change_enabled", False):
        raise ValueError("META_TEMPLATES_ENABLED requires AUTOMATION_EXPERT_CHANGE_ENABLED")
    if not getattr(settings, "flow_approval_enabled", False):
        raise ValueError("META_TEMPLATES_ENABLED requires FLOW_APPROVAL_ENABLED")
    if settings.instance_manifest is None:
        raise ValueError("META_TEMPLATES_ENABLED requires an instance manifest")
    token = getattr(settings, "meta_templates_access_token", None) or ""
    if len(token) < _ACCESS_TOKEN_MIN_CHARS or any(character.isspace() for character in token):
        raise ValueError("META_TEMPLATES_ENABLED requires META_TEMPLATES_ACCESS_TOKEN")
    if not _WABA_ID.fullmatch(getattr(settings, "meta_waba_id", None) or ""):
        raise ValueError("META_TEMPLATES_ENABLED requires META_WABA_ID")
    if not _GRAPH_VERSION.fullmatch(getattr(settings, "meta_graph_api_version", "") or ""):
        raise ValueError("META_GRAPH_API_VERSION must look like v23.0")
    cap = getattr(settings, "meta_templates_daily_cap", DAILY_CAP_DEFAULT)
    if type(cap) is not int or not 1 <= cap <= DAILY_CAP_MAX:
        raise ValueError("META_TEMPLATES_DAILY_CAP must be between 1 and 20")
    if is_dataclass(settings):
        clashing = sorted(
            other.name for other in fields(settings)
            if other.name != "meta_templates_access_token"
            and isinstance(value := getattr(settings, other.name), str) and value
            and hmac.compare_digest(token.encode("utf-8", "surrogatepass"), value.encode("utf-8", "surrogatepass"))
        )
        if clashing:
            raise ValueError("META_TEMPLATES_ACCESS_TOKEN must differ from every other secret and value of the "
                             "bridge configuration; it equals " + ", ".join(clashing))


def parse_daily_cap(raw: str) -> int:
    """``META_TEMPLATES_DAILY_CAP``, vacio el valor por defecto. Lo que no es un entero en el rango no arranca."""
    text = raw.strip()
    if not text:
        return DAILY_CAP_DEFAULT
    if not (text.isascii() and text.isdigit()) or not 1 <= int(text) <= DAILY_CAP_MAX:
        raise ValueError("META_TEMPLATES_DAILY_CAP must be between 1 and 20")
    return int(text)


def _request_id(value: str) -> str:
    try:
        return str(UUID(value))
    except (ValueError, AttributeError):
        raise HTTPException(status_code=422, detail="invalid_request_id") from None


def _catalog_names(catalog: TemplateCatalog) -> list[tuple[str, str]]:
    return [(str(t.get("name")), str(t.get("language", "")).strip()) for t in catalog.templates
            if isinstance(t.get("name"), str)]


@dataclass(frozen=True)
class _Context:
    instance: dict[str, str]
    inbox_id: int
    git_sha: str


def _validator(environ: Mapping[str, str]) -> dict[str, Any] | None:
    """Con que corrio la validacion: la imagen (SETTER_VERSION y GIT_SHA), nunca lo que dice quien llama."""
    version = environ.get("SETTER_VERSION", "").strip()
    sha = environ.get("GIT_SHA", "").strip().lower()
    if not _PRODUCT_VERSION.fullmatch(version) or not _GIT_SHA.fullmatch(sha):
        return None
    return {"contract": CONTRACT, "rules_version": rules.RULES_VERSION, "product_version": version, "git_sha": sha}


def _for_flow(body: Mapping[str, Any]) -> tuple[str | None, str | None]:
    link = body.get("for_flow")
    if link is None:
        return None, None
    if not isinstance(link, Mapping) or set(link) != {"proposal_id", "step"} \
            or not isinstance(link.get("step"), str) or not _POINTER.fullmatch(link["step"]):
        raise EntryRefused("invalid_body", {"field": "for_flow", "problem": "proposal_id_and_step_pointer"})
    try:
        proposal_id = str(UUID(str(link["proposal_id"])))
    except ValueError:
        raise EntryRefused("invalid_body", {"field": "for_flow.proposal_id", "problem": "not_a_uuid"}) from None
    return proposal_id, link["step"]


def _slack_thread(body: Mapping[str, Any]) -> tuple[str, str | None] | None:
    """El canal y el hilo de Slack donde se pidio, para avisar ahi cuando Meta conteste (parte 4)."""
    link = body.get("slack_thread")
    if link is None:
        return None
    if not isinstance(link, Mapping) or set(link) != {"channel", "thread_ts"}:
        raise EntryRefused("invalid_body", {"field": "slack_thread", "problem": "channel_and_thread_ts"})
    channel, thread_ts = link["channel"], link["thread_ts"]
    if not isinstance(channel, str) or not _SLACK_CHANNEL.fullmatch(channel) \
            or not (thread_ts is None or (isinstance(thread_ts, str) and _SLACK_THREAD_TS.fullmatch(thread_ts))):
        raise EntryRefused("invalid_body", {"field": "slack_thread", "problem": "not_a_slack_thread"})
    return channel, thread_ts


def register_template_request_routes(app: FastAPI, *, token: str, store: TemplateRequestStore, chatwoot: Any,
                                     tenant_ref: str, ally_ref: str, inbox_id: int,
                                     template_context: rules.TemplateContext, git_sha: str | None = None,
                                     ally_slack_channel: str | None = None,
                                     utility_brake: Callable[[], str | None] | None = None,
                                     header_media: Callable[[Mapping[str, str], str], Awaitable[Mapping[str, Any]]]
                                     | None = None,
                                     chat_submitters: frozenset[str] | None = None,
                                     notices_ready: bool = False) -> None:
    """Las rutas, detras del flag (lo mira quien llama: con el flag apagado no existen).

    El manejador de ``EntryRefused`` es el de las rutas de cambio de flujos, que
    el flag exige prendidas.

    ``ally_slack_channel`` es ``[slack].canal`` del manifiesto (D-57.1, 1.3.1): una
    solicitud nueva que llega sin hilo de Slack se guarda con ese canal y sin hilo,
    y el aviso de Meta sale en la raiz del canal en vez de quedar ``no_thread``. Sin
    canal declarado (o con uno que la base no aceptaria) se guarda como antes.

    ``utility_brake`` (meta-enforcement-brakes-v1, D4): con los frenos ante Meta
    prendidos, desde la segunda recategorizacion seguida de la cuenta el pedido
    nuevo de una plantilla de UTILIDAD se frena con 409 y el motivo que devuelve
    (``meta_recategorization_streak``). Marketing sigue. None, como siempre.

    ``header_media`` (G1-17 E5, ``META_TEMPLATES_MEDIA_ENABLED``): la lectura de un medio de la capa
    (``get_template_header_media_v1``). Con ella, un borrador con ``encabezado_medio`` arma el pedido con
    encabezado de imagen o video; sin ella, ``encabezado_medio`` se bloquea
    (``template_header_media_not_enabled``).

    ``chat_submitters`` (DAN-269, ``META_TEMPLATES_CHAT_SUBMIT_ENABLED``): la lista de aprobadores. Con ella,
    validar contesta ``can_submit``: si quien pide puede mandarla a Meta desde el chat. Con imagen o video, falso:
    la manda la pagina, donde se ve el medio. None: no se nombra.

    ``notices_ready`` (DAN-269): si el aviso de cuando Meta contesta puede salir en el hilo. Va como
    ``notice_in_thread`` al validar y al leer una solicitud: sin el, el agente no promete el aviso.
    """
    if ally_slack_channel is not None and not _ALLY_SLACK_CHANNEL.fullmatch(ally_slack_channel):
        logger.warning("template_request ally_slack_channel=invalid fallback=off")
        ally_slack_channel = None
    context = _Context(instance={"tenant_ref": tenant_ref, "ally_ref": ally_ref}, inbox_id=inbox_id,
                       git_sha=git_sha or os.getenv("GIT_SHA", "") or "unknown")
    slots = asyncio.Semaphore(2)

    def authenticate(authorization: str | None) -> None:
        expected = f"Bearer {token}"
        if authorization is None or not hmac.compare_digest(authorization.encode("utf-8"),
                                                            expected.encode("utf-8")):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                                detail="automation_expert_change_authentication_required",
                                headers={"WWW-Authenticate": "Bearer"})

    def busy() -> None:
        if slots.locked():
            raise HTTPException(status_code=503, detail="automation_expert_change_busy")

    def envelope(data: Mapping[str, Any]) -> dict[str, Any]:
        return {"contract": CONTRACT, "contract_version": CONTRACT_VERSION, "instance": dict(context.instance),
                "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                "bridge_git_sha": context.git_sha, "data": dict(data)}

    def failure(error: Exception, route: str, request_id: str | None = None) -> HTTPException:
        if isinstance(error, StoreRejected):
            code, http_status = error.code, error.http_status
        elif isinstance(error, StoreUnavailable):
            code, http_status = error.code, 503
        else:  # pragma: no cover - lo que no se espera, cerrado
            code, http_status = "automation_expert_change_unavailable", 503
        logger.info("template_request route=%s request_id=%s status=%s code=%s", route, request_id,
                    http_status, code)
        return HTTPException(status_code=http_status, detail=code)

    def result_failure(result: Mapping[str, Any], route: str, request_id: str | None) -> HTTPException | None:
        if result.get("ok") is True:
            return None
        code = result.get("reason_code")
        if isinstance(code, str) and code in _RESULT_STATUS:
            logger.info("template_request route=%s request_id=%s status=409 code=%s", route, request_id, code)
            return HTTPException(status_code=_RESULT_STATUS[code], detail=code)
        return failure(StoreUnavailable(), route, request_id)

    async def catalog(required: bool) -> TemplateCatalog | None:
        try:
            inbox = await chatwoot.get_inbox(inbox_id=context.inbox_id)
            return TemplateCatalog.from_inbox_payload({"message_templates": inbox["message_templates"]})
        except Exception:  # noqa: BLE001 - un Chatwoot caido: al validar no se sigue, al proponer si
            if required:
                raise HTTPException(status_code=503, detail="template_catalog_unavailable") from None
            logger.info("template_request catalog=unavailable required=false")
            return None

    async def catalog_for_read() -> tuple[Mapping[str, Any], ...] | None:
        try:
            found = await asyncio.wait_for(catalog(required=False), CATALOG_READ_TIMEOUT_SECONDS)
        except TimeoutError:
            logger.info("template_request route=read catalog=timeout")
            return None
        return None if found is None else found.templates

    def send_error_text(stored: Mapping[str, Any]) -> str | None:
        code = stored.get("last_send_error")
        return describe_send_error(code) if isinstance(code, str) else None

    async def read_details(rows: list[Mapping[str, Any]],
                           templates: tuple[Mapping[str, Any], ...] | None) -> dict[str, dict[str, Any]]:
        """El intento y el borrador de las filas que los necesitan. Una falla corta: las demas quedan sin confirmar."""
        named = {template.get("name") for template in templates or ()}
        wanted = [row for row in rows if row.get("status") == "enviada"
                  or (row.get("status") in rules.RESOLVES_AGAINST_CATALOG and row.get("template_name") in named)]
        details: dict[str, dict[str, Any]] = {}
        for row in wanted[:LIST_DETAIL_MAX]:
            try:
                details[str(row.get("request_id"))] = await store.get_request(context.instance,
                                                                              str(row.get("request_id")))
            except (StoreUnavailable, StoreRejected):
                logger.info("template_request route=list detail=unavailable")
                break
        return details

    def findings(result: rules.TemplateResult) -> dict[str, Any]:
        return result.to_json()

    @app.post(f"{PREFIX}/template-requests", status_code=201)
    async def propose(request: Request, authorization: str | None = Header(default=None)) -> Any:
        authenticate(authorization)
        body = _check_keys(await _body(request), required={"template", "purpose", "requested_by"},
                           allowed={"template", "purpose", "requested_by", "request_id", "revision", "for_flow",
                                    "slack_thread"})
        requested_by = _requested_by(body)
        purpose = body["purpose"]
        if not isinstance(purpose, str) or not 1 <= len(purpose) <= 500:
            raise EntryRefused("invalid_body", {"field": "purpose", "problem": "length_1_to_500"})
        if looks_like_identifier(purpose):
            raise EntryRefused("identifier_not_allowed", {"field": "purpose", "problem": "phone_or_mail"})
        request_id, revision = body.get("request_id"), body.get("revision")
        if (request_id is None) != (revision is None) or (
                revision is not None and (type(revision) is not int or revision < 1)):
            raise EntryRefused("invalid_body", {"field": "revision", "problem": "request_id_and_revision_together"})
        if request_id is not None:
            request_id = _request_id(request_id) if isinstance(request_id, str) else _request_id("")
        proposal_id, step = _for_flow(body)
        slack_thread = _slack_thread(body)
        # D-57.1/D-57.2: solo la solicitud nueva cae al canal de la aliada. Rehacer sin hilo deja el que tenia
        # (save_..._v2 lo pisaria con la raiz del canal).
        if slack_thread is None and request_id is None and ally_slack_channel is not None:
            slack_thread = (ally_slack_channel, None)
        try:
            draft = rules.parse_template(body["template"])
        except rules.TemplateRequestInvalid as error:
            raise EntryRefused(error.code, error.reason) from None
        if utility_brake is not None and draft.category == "UTILITY":
            braked = utility_brake()
            if braked is not None:
                logger.info("template_request status=409 code=%s", braked)
                raise HTTPException(status_code=409, detail=braked)
        busy()
        async with slots:
            found = await catalog(required=False)
            result = rules.check(draft, template_context,
                                 catalog_names=None if found is None else _catalog_names(found))
            header_format = await media_format(draft, result, "propose")
            if not result.ok:
                logger.info("template_request route=propose status=422 code=template_request_draft_blocked "
                            "blocks=%s", len(result.blocks))
                return JSONResponse(status_code=422, content={
                    "detail": "template_request_draft_blocked", **envelope(findings(result))})
            try:
                saved = await store.save_request(context.instance, request_id=request_id, revision=revision,
                                                 draft=draft.to_json(), purpose=purpose, proposal_id=proposal_id,
                                                 step_pointer=step, requested_by=requested_by,
                                                 slack_thread=slack_thread)
            except (StoreUnavailable, StoreRejected) as error:
                raise failure(error, "propose", request_id) from None
        refused = result_failure(saved, "propose", request_id)
        if refused is not None:
            raise refused
        logger.info("template_request route=propose request_id=%s status=201 warnings=%s",
                    saved.get("request_id"), len(result.warnings))
        return envelope({"request_id": saved.get("request_id"), "revision": saved.get("revision"),
                         "status": saved.get("status"), "variables": list(draft.variables),
                         "warnings": findings(result)["warnings"],
                         "burbuja": rules.bubble(draft, template_context, header_media_format=header_format)})

    async def media_format(draft: rules.Draft, result: rules.TemplateResult, route: str) -> str | None:
        """G1-17 E5: el formato del medio del encabezado, o un bloqueo en ``result`` que dice por que no."""
        if draft.header_media is None:
            return None
        if header_media is None:
            result.block("template_header_media_not_enabled", "/encabezado_medio",
                         "Pedir una plantilla con imagen o video no está prendido en esta instancia.")
            return None
        try:
            media = await header_media(context.instance, draft.header_media)
        except StoreRejected:
            result.block("template_header_media_not_found", "/encabezado_medio",
                         "No existe ese medio en esta instancia: proponelo con propose_template_media.")
            return None
        except StoreUnavailable as error:
            raise failure(error, route, None) from None
        if media.get("plantilla") != draft.name or media.get("idioma") != draft.language:
            result.block("template_header_media_other_template", "/encabezado_medio",
                         "Ese medio es de otra plantilla o de otro idioma: proponelo para esta, con para_crear.")
            return None
        if media.get("effective_status", media.get("status")) not in ("validada", "publicada"):
            result.block("template_header_media_not_ready", "/encabezado_medio",
                         "El medio todavía no está validado (o venció): validalo con validate_template_media.")
            return None
        header_format = media.get("formato")
        if header_format not in rules.HEADER_MEDIA_FORMATS:
            raise failure(StoreUnavailable(), route, None)
        return str(header_format)

    @app.post(f"{PREFIX}/template-requests/{{request_id}}/validate")
    async def validate_request(request_id: str, request: Request,
                               authorization: str | None = Header(default=None)) -> Any:
        authenticate(authorization)
        checked = _request_id(request_id)
        body = _check_keys(await _body(request), required={"revision", "requested_by"},
                           allowed={"revision", "requested_by"})
        if type(body["revision"]) is not int:
            raise EntryRefused("invalid_body", {"field": "revision", "problem": "not_an_integer"})
        requested_by = _requested_by(body)
        validator = _validator(os.environ)
        if validator is None:
            logger.info("template_request route=validate request_id=%s status=503 code=image_identity_missing",
                        checked)
            raise HTTPException(status_code=503, detail="automation_expert_change_unavailable")
        busy()
        async with slots:
            try:
                stored = await store.get_request(context.instance, checked)
            except (StoreUnavailable, StoreRejected) as error:
                raise failure(error, "validate", checked) from None
            if stored.get("revision") != body["revision"]:
                raise HTTPException(status_code=409, detail="meta_template_revision_mismatch")
            if stored.get("status") != "borrador":
                raise HTTPException(status_code=409, detail="meta_template_not_draft")
            try:
                draft = rules.draft_from_stored(stored.get("draft"))
            except rules.TemplateRequestInvalid:
                raise failure(StoreUnavailable(), "validate", checked) from None
            if utility_brake is not None and draft.category == "UTILITY":
                braked = utility_brake()
                if braked is not None:
                    logger.info("template_request status=409 code=%s", braked)
                    raise HTTPException(status_code=409, detail=braked)
            found = await catalog(required=True)
            assert found is not None
            result = rules.check(draft, template_context, catalog_names=_catalog_names(found))
            proposal_id, step = stored.get("proposal_id"), stored.get("step_pointer")
            if isinstance(proposal_id, str) and isinstance(step, str):
                try:
                    proposal = await store.get_proposal(context.instance, proposal_id)
                except (StoreUnavailable, StoreRejected) as error:
                    raise failure(error, "validate", checked) from None
                target = rules.step_at(proposal.get("items"), step)
                item = re.match(r"^/items/[0-9]+/definicion", step)
                definition = rules.step_at(proposal.get("items"), item.group(0)) if item else None
                rules.check_for_step(draft, definition, target, result)
            header_format = await media_format(draft, result, "validate")
            meta = (rules.meta_request(draft, template_context, header_media_format=header_format)
                    if result.ok else None)
            preview = {"burbuja": rules.bubble(draft, template_context, header_media_format=header_format),
                       "catalog_sha256": found.catalog_sha256}
            try:
                recorded = await store.record_request_validation(
                    context.instance, request_id=checked, revision=body["revision"], validator=validator,
                    result=findings(result), meta_request=meta, preview=preview, requested_by=requested_by)
            except (StoreUnavailable, StoreRejected) as error:
                raise failure(error, "validate", checked) from None
        refused = result_failure(recorded, "validate", checked)
        if refused is not None:
            raise refused
        logger.info("template_request route=validate request_id=%s status=200 blocks=%s warnings=%s",
                    checked, len(result.blocks), len(result.warnings))
        submit = {} if chat_submitters is None else {
            "can_submit": requested_by in chat_submitters and draft.header_media is None}
        submit["notice_in_thread"] = notices_ready
        return envelope({"request_id": checked, "status": recorded.get("status"), **submit,
                         "fingerprint": recorded.get("fingerprint"), "expires_at": recorded.get("expires_at"),
                         **findings(result), "preview": preview})

    @app.get(f"{PREFIX}/template-requests")
    async def list_template_requests(estado: str = "abiertas", limit: str = str(LIST_DEFAULT_LIMIT),
                                     authorization: str | None = Header(default=None)) -> Any:
        """Las solicitudes de la instancia y en que estado estan. Solo lee."""
        authenticate(authorization)
        if estado not in LIST_STATES:
            raise EntryRefused("invalid_query", {"field": "estado", "problem": "abiertas_or_todas"})
        if not (limit.isascii() and limit.isdigit()) or not 1 <= int(limit) <= LIST_MAX_LIMIT:
            raise EntryRefused("invalid_query", {"field": "limit", "problem": "between_1_and_50"})
        busy()
        async with slots:
            try:
                listed = await store.list_requests(context.instance, only_open=LIST_STATES[estado],
                                                   limit=int(limit))
            except (StoreUnavailable, StoreRejected) as error:
                raise failure(error, "list") from None
            rows = listed.get("requests")
            if not isinstance(rows, list):
                raise failure(StoreUnavailable(), "list")
            rows = [row for row in rows if isinstance(row, Mapping)]
            needs_catalog = any(row.get("status") in rules.RESOLVES_AGAINST_CATALOG for row in rows)
            templates = await catalog_for_read() if needs_catalog else None
            details = await read_details(rows, templates) if needs_catalog else {}
        answered = []
        for row in rows:
            detail = details.get(str(row.get("request_id")), {})
            merged = {**row, "last_send_error": detail.get("last_send_error"),
                      "send_attempts": detail.get("send_attempts"), "draft": detail.get("draft")}
            answered.append({**row, "last_send_error": merged["last_send_error"],
                             "send_attempts": merged["send_attempts"], "send_error_text": send_error_text(merged),
                             "resolved": rules.resolve_state(merged, templates)})
        rows = answered
        logger.info("template_request route=list status=200 estado=%s requests=%s", estado, len(rows))
        return envelope({"estado": estado, "requests": rows, "open": listed.get("open"),
                         "open_limit": listed.get("open_limit"), "database_at": listed.get("database_at")})

    @app.get(f"{PREFIX}/template-requests/{{request_id}}")
    async def read_template_request(request_id: str, authorization: str | None = Header(default=None)) -> Any:
        authenticate(authorization)
        checked = _request_id(request_id)
        busy()
        async with slots:
            try:
                stored = await store.get_request(context.instance, checked)
            except (StoreUnavailable, StoreRejected) as error:
                raise failure(error, "read", checked) from None
            templates = await catalog_for_read() if stored.get("status") in rules.RESOLVES_AGAINST_CATALOG else None
        logger.info("template_request route=read request_id=%s status=200", checked)
        keys = ("request_id", "status", "effective_status", "revision", "template_name", "language",
                "category_requested", "draft", "purpose", "proposal_id", "step_pointer", "fingerprint",
                "validated_at", "expires_at", "approved_at", "approved_by_kind", "sent_at", "send_attempts",
                "last_send_error", "meta_status",
                "meta_category", "recategorized", "meta_rejected_reason", "in_catalog_at", "closed_at",
                "created_at", "events")
        data = {key: stored.get(key) for key in keys}
        validation = stored.get("validation")
        data["preview"] = validation.get("preview") if isinstance(validation, Mapping) else None
        data["result"] = validation.get("result") if isinstance(validation, Mapping) else None
        data["send_error_text"] = send_error_text(stored)
        data["resolved"] = rules.resolve_state(stored, templates)
        data["notice_in_thread"] = notices_ready
        return envelope(data)
