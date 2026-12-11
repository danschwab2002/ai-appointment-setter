"""Las rutas del Automation Expert para el medio del encabezado de una plantilla (template-header-media-v1, G1-17 E3).

El agente propone el link de una imagen o un video para una plantilla aprobada con encabezado de medio, lo
valida y deja el boton «Revisar y aprobar»; nunca lo publica (eso es de la pagina ``/flow-approval/m/<id>``).

* ``POST .../template-media``: lee la plantilla del catalogo de la bandeja, **baja el archivo** y lo revisa
  (``header_media_probe``), corre las reglas y guarda (o rehace) un borrador. Con bloqueos, 422 y no guarda.
* ``POST .../template-media/{id}/validate``: relee el catalogo y vuelve a bajar el archivo; si el sha256
  cambio o la plantilla cambio, bloquea; sin bloqueos, la base lo congela 24 h con su huella.
* ``GET  .../template-media`` y ``GET .../template-media/{id}``: en que estado estan, y que plantillas
  tienen un medio publicado.

Tipo, peso, codecs y sha256 salen **solo** de lo que bajo el bridge, nunca del modelo: el pedido no tiene
esos campos. Detras de ``TEMPLATE_MEDIA_LAYER_ENABLED`` (apagado por defecto: las rutas no existen y el
bridge no llama a ninguna RPC de medios). Usa la clave del plugin y el JWT del rol
``automation_expert_change``, como las ofertas. El log lleva la ruta, el id y el codigo; nunca el link.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
import hmac
import logging
import os
import re
from typing import Any
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse

from . import template_header_media as rules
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
from .header_media_probe import MediaCheck, probe_media

__all__ = [
    "CONTRACT_VERSION",
    "ROUTES",
    "TEMPLATE_MEDIA_LAYER_ENV",
    "MediaProbe",
    "TemplateMediaStore",
    "approval_url",
    "check_settings",
    "register_template_media_routes",
]

logger = logging.getLogger(__name__)

TEMPLATE_MEDIA_LAYER_ENV = "TEMPLATE_MEDIA_LAYER_ENABLED"
# G1-17 E5: el AE pide a Meta una plantilla con imagen o video.
META_TEMPLATES_MEDIA_ENV = "META_TEMPLATES_MEDIA_ENABLED"
_META_APP_ID = re.compile(r"^[0-9]{5,20}$")
CONTRACT_VERSION = "1.0.0"
ROUTES = f"{PREFIX}/template-media"
PAGE_PREFIX = "/flow-approval/m/"
LIST_DEFAULT_LIMIT = 20
LIST_MAX_LIMIT = 50
LIST_STATES = {"abiertas": True, "todas": False}
# Bajar un video de 16 MB puede tardar: el tope de la revision entera.
PROBE_TIMEOUT_SECONDS = 60.0
_PRODUCT_VERSION = re.compile(r"^v?[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$")
_GIT_SHA = re.compile(r"^[0-9a-f]{7,40}$")
_RESULT_STATUS = {
    "template_media_open_limit": 409,
    "template_media_revision_limit": 409,
    "template_media_validation_limit": 409,
    "template_media_revision_mismatch": 409,
    "template_media_not_draft": 409,
    "template_media_expired": 409,
    "template_media_template_is_immutable": 409,
    "template_media_template_taken": 409,
    "template_media_file_changed": 409,
}

# (url, media_type) -> lo que midio la revision. Inyectable para las pruebas.
MediaProbe = Callable[[str, str], Awaitable[MediaCheck]]


class TemplateMediaStore(FlowChangeStore):
    """Las cuatro funciones del agente de 20261211200000, con la clave de su rol."""

    async def save_media(self, instance: Mapping[str, str], *, media_id: str | None, revision: int | None,
                         media: Mapping[str, Any], warnings: list[dict[str, str]], purpose: str,
                         requested_by: str) -> dict[str, Any]:
        return await self._rpc("save_template_header_media_draft_v1", {
            "p_instance": instance, "p_media_id": media_id, "p_expected_revision": revision, "p_media": media,
            "p_warnings": warnings, "p_purpose": purpose, "p_requested_by_ref": requested_by})

    async def record_validation(self, instance: Mapping[str, str], *, media_id: str, revision: int,
                                validator: Mapping[str, Any], result: Mapping[str, Any], sha256: str,
                                requested_by: str) -> dict[str, Any]:
        return await self._rpc("record_template_header_media_validation_v1", {
            "p_instance": instance, "p_media_id": media_id, "p_revision": revision, "p_validator": validator,
            "p_result": result, "p_sha256": sha256, "p_requested_by_ref": requested_by})

    async def get_media(self, instance: Mapping[str, str], media_id: str) -> dict[str, Any]:
        return await self._rpc("get_template_header_media_v1", {"p_instance": instance, "p_media_id": media_id})

    async def list_media(self, instance: Mapping[str, str], *, only_open: bool, limit: int) -> dict[str, Any]:
        return await self._rpc("list_template_header_media_v1", {"p_instance": instance,
                                                                 "p_only_open": only_open, "p_limit": limit})


def check_settings(settings: Any) -> None:
    """Lo que exige el flag al arrancar: las rutas del agente, la pagina y el manifiesto."""
    if not getattr(settings, "template_media_layer_enabled", False):
        return
    flag = TEMPLATE_MEDIA_LAYER_ENV
    if not getattr(settings, "automation_expert_change_enabled", False):
        raise ValueError(f"{flag} requires AUTOMATION_EXPERT_CHANGE_ENABLED")
    if not getattr(settings, "flow_approval_enabled", False):
        raise ValueError(f"{flag} requires FLOW_APPROVAL_ENABLED")
    if getattr(settings, "instance_manifest", None) is None:
        raise ValueError(f"{flag} requires an instance manifest")


def check_media_settings(settings: Any) -> None:
    """G1-17 E5: lo que exige META_TEMPLATES_MEDIA_ENABLED al arrancar."""
    if not getattr(settings, "meta_templates_media_enabled", False):
        return
    flag = META_TEMPLATES_MEDIA_ENV
    if not getattr(settings, "meta_templates_enabled", False):
        raise ValueError(f"{flag} requires META_TEMPLATES_ENABLED")
    if not getattr(settings, "template_media_layer_enabled", False):
        raise ValueError(f"{flag} requires {TEMPLATE_MEDIA_LAYER_ENV}")
    app_id = getattr(settings, "meta_app_id", None)
    if not isinstance(app_id, str) or not _META_APP_ID.fullmatch(app_id):
        raise ValueError(f"{flag} requires META_APP_ID (the numeric id of the Meta app)")


def approval_url(origin: str, media_id: str) -> str:
    """El link de la pagina donde un aprobador lo publica. Solo lleva el id, que no da acceso."""
    return f"{origin.rstrip('/')}{PAGE_PREFIX}{media_id}"


def _validator(environ: Mapping[str, str]) -> dict[str, Any] | None:
    """Con que corrio la validacion: la imagen (SETTER_VERSION y GIT_SHA), nunca lo que dice quien llama."""
    version = environ.get("SETTER_VERSION", "").strip()
    sha = environ.get("GIT_SHA", "").strip().lower()
    if not _PRODUCT_VERSION.fullmatch(version) or not _GIT_SHA.fullmatch(sha):
        return None
    return {"contract": rules.CONTRACT, "rules_version": rules.RULES_VERSION, "product_version": version,
            "git_sha": sha}


def _media_id(value: Any) -> str:
    try:
        return str(UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(status_code=422, detail="invalid_template_media_id") from None


def _check_view(check: MediaCheck | None) -> dict[str, Any] | None:
    """Lo que el AE le dice a la persona del archivo: tipo, peso, codecs. Nunca el sha256."""
    if check is None:
        return None
    return {"sirve": check.ok, "tipo": check.media_type, "content_type": check.content_type, "bytes": check.size,
            "codecs": check.codecs_text, "pesado": check.heavy if check.ok else None, "problema": check.problem}


def register_template_media_routes(
    app: FastAPI,
    *,
    token: str,
    store: TemplateMediaStore,
    chatwoot: Any,
    tenant_ref: str,
    ally_ref: str,
    inbox_id: int,
    manifest_images: frozenset[str],
    approval_origin: str,
    probe: MediaProbe | None = None,
    new_templates: bool = False,
    git_sha: str | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    probe_timeout: float = PROBE_TIMEOUT_SECONDS,
) -> None:
    """Las rutas, detras del flag (lo mira quien llama: con el flag apagado no existen).

    ``new_templates`` (G1-17 E5, ``META_TEMPLATES_MEDIA_ENABLED``): acepta ``para_crear``, el medio de una
    plantilla que el AE va a pedir a Meta. Sin el, ``para_crear`` se bloquea.
    """
    instance = {"tenant_ref": tenant_ref, "ally_ref": ally_ref}
    bridge_sha = git_sha or os.getenv("GIT_SHA", "") or "unknown"
    measure: MediaProbe = probe or (lambda url, media_type: probe_media(url, media_type))
    slots = asyncio.Semaphore(2)

    def authenticate(authorization: str | None) -> None:
        expected = f"Bearer {token}"
        if authorization is None or not hmac.compare_digest(authorization.encode("utf-8"), expected.encode("utf-8")):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                                detail="automation_expert_change_authentication_required",
                                headers={"WWW-Authenticate": "Bearer"})

    def envelope(data: Mapping[str, Any]) -> dict[str, Any]:
        return {"contract": rules.CONTRACT, "contract_version": CONTRACT_VERSION, "instance": dict(instance),
                "generated_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                "bridge_git_sha": bridge_sha, "data": dict(data)}

    def failure(error: Exception, route: str, media_id: str | None = None) -> HTTPException:
        if isinstance(error, StoreRejected):
            code, http_status = error.code, error.http_status
        elif isinstance(error, StoreUnavailable):
            code, http_status = error.code, 503
        else:  # pragma: no cover - lo que no se espera, cerrado
            code, http_status = "automation_expert_change_unavailable", 503
        logger.info("template_media route=%s media=%s status=%s code=%s", route, media_id, http_status, code)
        return HTTPException(status_code=http_status, detail=code)

    def result_failure(result: Mapping[str, Any], route: str, media_id: str | None) -> HTTPException | None:
        if result.get("ok") is True:
            return None
        code = result.get("reason_code")
        if isinstance(code, str) and code in _RESULT_STATUS:
            logger.info("template_media route=%s media=%s status=409 code=%s", route, media_id, code)
            return HTTPException(status_code=_RESULT_STATUS[code], detail=code)
        return failure(StoreUnavailable(), route, media_id)

    def busy() -> None:
        if slots.locked():
            raise HTTPException(status_code=503, detail="automation_expert_change_busy")

    async def catalog(route: str) -> TemplateCatalog:
        try:
            inbox = await chatwoot.get_inbox(inbox_id=inbox_id)
            return TemplateCatalog.from_inbox_payload({"message_templates": inbox["message_templates"]})
        except Exception:  # noqa: BLE001 - sin catalogo no se sabe que encabezado tiene la plantilla
            logger.info("template_media route=%s status=503 code=template_catalog_unavailable", route)
            raise HTTPException(status_code=503, detail="template_catalog_unavailable") from None

    async def published(route: str, media_id: str | None) -> list[Mapping[str, Any]]:
        try:
            listed = await store.list_media(instance, only_open=True, limit=1)
        except (StoreUnavailable, StoreRejected) as error:
            raise failure(error, route, media_id) from None
        rows = listed.get("published")
        if not isinstance(rows, list) or not all(isinstance(row, Mapping) for row in rows):
            raise failure(StoreUnavailable(), route, media_id)
        return [row for row in rows if row.get("media_id") != media_id]

    async def evaluate(proposal: rules.MediaProposal, route: str,
                       media_id: str | None = None) -> tuple[rules.Evaluation, MediaCheck | None]:
        """Relee el catalogo, baja el archivo y corre las reglas."""
        chosen = rules.target(proposal, (await catalog(route)).templates, manifest_images=manifest_images,
                              allow_new=new_templates)
        if not chosen.ok:
            return rules.Evaluation(blocks=chosen.blocks, warnings=(), media=None), None
        assert chosen.media_type is not None
        try:
            check: MediaCheck | None = await asyncio.wait_for(measure(proposal.url, chosen.media_type),
                                                              probe_timeout)
        except Exception as error:  # noqa: BLE001 - el log lleva solo el tipo; el link no
            logger.info("template_media route=%s probe_failed error_type=%s", route, type(error).__name__)
            check = None
        others = await published(route, media_id)
        return rules.evaluate(chosen, proposal.url, check, inbox_id=inbox_id, checked_at=now(),
                              published=others), check

    def parsed(raw: object) -> rules.MediaProposal:
        try:
            return rules.parse_proposal(raw)
        except rules.MediaProposalInvalid as error:
            raise EntryRefused(error.code, error.reason) from None

    def preview(proposal: rules.MediaProposal, evaluation: rules.Evaluation | None,
                check: MediaCheck | None) -> dict[str, Any]:
        view: dict[str, Any] = {"plantilla": proposal.plantilla, "idioma": proposal.idioma, "url": proposal.url,
                                "archivo": _check_view(check)}
        if evaluation is not None and evaluation.media is not None:
            view["idioma"] = evaluation.media["language"]
            view["formato"] = evaluation.media["header_format"]
        return view

    @app.post(ROUTES, status_code=201)
    async def propose(request: Request, authorization: str | None = Header(default=None)) -> Any:
        authenticate(authorization)
        body = _check_keys(await _body(request), required={"media", "purpose", "requested_by"},
                           allowed={"media", "purpose", "requested_by", "media_id", "revision"})
        requested_by = _requested_by(body)
        purpose = body["purpose"]
        if not isinstance(purpose, str) or not 1 <= len(purpose) <= 500:
            raise EntryRefused("invalid_body", {"field": "purpose", "problem": "length_1_to_500"})
        if looks_like_identifier(purpose):
            raise EntryRefused("identifier_not_allowed", {"field": "purpose", "problem": "phone_or_mail"})
        media_id, revision = body.get("media_id"), body.get("revision")
        if (media_id is None) != (revision is None) or (
                revision is not None and (type(revision) is not int or revision < 1)):
            raise EntryRefused("invalid_body", {"field": "revision", "problem": "media_id_and_revision_together"})
        if media_id is not None:
            media_id = _media_id(media_id)
        proposal = parsed(body["media"])
        busy()
        async with slots:
            evaluation, check = await evaluate(proposal, "propose", media_id)
            if not evaluation.ok:
                logger.info("template_media route=propose status=422 code=template_media_blocked blocks=%s",
                            len(evaluation.blocks))
                return JSONResponse(status_code=422, content={"detail": "template_media_blocked", **envelope({
                    "blocks": list(evaluation.blocks), "warnings": list(evaluation.warnings),
                    "preview": preview(proposal, evaluation, check)})})
            assert evaluation.media is not None
            try:
                saved = await store.save_media(instance, media_id=media_id, revision=revision,
                                               media=evaluation.media, warnings=list(evaluation.warnings),
                                               purpose=purpose, requested_by=requested_by)
            except (StoreUnavailable, StoreRejected) as error:
                raise failure(error, "propose", media_id) from None
        refused = result_failure(saved, "propose", media_id)
        if refused is not None:
            raise refused
        saved_id = str(saved.get("media_id"))
        logger.info("template_media route=propose media=%s status=201 warnings=%s", saved_id,
                    len(evaluation.warnings))
        return envelope({"media_id": saved_id, "revision": saved.get("revision"), "status": saved.get("status"),
                         "warnings": list(evaluation.warnings), "preview": preview(proposal, evaluation, check)})

    @app.post(f"{ROUTES}/{{media_id}}/validate")
    async def validate_media(media_id: str, request: Request,
                             authorization: str | None = Header(default=None)) -> Any:
        authenticate(authorization)
        checked = _media_id(media_id)
        body = _check_keys(await _body(request), required={"revision", "requested_by"},
                           allowed={"revision", "requested_by"})
        if type(body["revision"]) is not int:
            raise EntryRefused("invalid_body", {"field": "revision", "problem": "not_an_integer"})
        requested_by = _requested_by(body)
        validator = _validator(os.environ)
        if validator is None:
            logger.info("template_media route=validate media=%s status=503 code=image_identity_missing", checked)
            raise HTTPException(status_code=503, detail="automation_expert_change_unavailable")
        busy()
        async with slots:
            try:
                stored = await store.get_media(instance, checked)
            except (StoreUnavailable, StoreRejected) as error:
                raise failure(error, "validate", checked) from None
            if stored.get("revision") != body["revision"]:
                raise HTTPException(status_code=409, detail="template_media_revision_mismatch")
            if stored.get("status") != "borrador":
                raise HTTPException(status_code=409, detail="template_media_not_draft")
            medio = stored.get("medio")
            if not isinstance(medio, Mapping) or not isinstance(medio.get("sha256"), str) \
                    or not isinstance(medio.get("url"), str):
                raise failure(StoreUnavailable(), "validate", checked)
            try:
                proposal = rules.parse_proposal({
                    "plantilla": stored.get("plantilla"), "idioma": stored.get("idioma"), "url": medio["url"],
                    # G1-17 E5: si la plantilla todavia no esta en el catalogo, es una para crear.
                    **({"para_crear": stored.get("formato")} if new_templates else {})})
            except rules.MediaProposalInvalid:
                raise failure(StoreUnavailable(), "validate", checked) from None
            evaluation, check = await evaluate(proposal, "validate", checked)
            blocks = list(evaluation.blocks)
            if evaluation.media is not None:
                fresh = evaluation.media
                if fresh["sha256"] != medio["sha256"]:
                    # El archivo del link cambio desde que se propuso.
                    blocks.append({"code": "medio_cambio", "field": "url",
                                   "detail": "El archivo del link cambio desde que se propuso: volve a proponerlo."})
                elif fresh["header_format"] != stored.get("formato"):
                    blocks.append({"code": "plantilla_cambio", "field": "plantilla"})
            result = {"blocks": blocks, "warnings": list(evaluation.warnings)}
            try:
                recorded = await store.record_validation(instance, media_id=checked, revision=body["revision"],
                                                         validator=validator, result=result,
                                                         sha256=medio["sha256"], requested_by=requested_by)
            except (StoreUnavailable, StoreRejected) as error:
                raise failure(error, "validate", checked) from None
        refused = result_failure(recorded, "validate", checked)
        if refused is not None:
            raise refused
        logger.info("template_media route=validate media=%s status=200 blocks=%s warnings=%s", checked,
                    len(blocks), len(evaluation.warnings))
        data: dict[str, Any] = {"media_id": checked, "status": recorded.get("status"),
                                "fingerprint": recorded.get("fingerprint"), "expires_at": recorded.get("expires_at"),
                                **result, "preview": preview(proposal, evaluation, check)}
        if recorded.get("status") == "validada":
            data["approval_url"] = approval_url(approval_origin, checked)
        return envelope(data)

    @app.get(ROUTES)
    async def list_media(estado: str = "abiertas", limit: str = str(LIST_DEFAULT_LIMIT),
                         authorization: str | None = Header(default=None)) -> Any:
        authenticate(authorization)
        if estado not in LIST_STATES:
            raise EntryRefused("invalid_query", {"field": "estado", "problem": "abiertas_or_todas"})
        if not (limit.isascii() and limit.isdigit()) or not 1 <= int(limit) <= LIST_MAX_LIMIT:
            raise EntryRefused("invalid_query", {"field": "limit", "problem": "between_1_and_50"})
        busy()
        async with slots:
            try:
                listed = await store.list_media(instance, only_open=LIST_STATES[estado], limit=int(limit))
            except (StoreUnavailable, StoreRejected) as error:
                raise failure(error, "list") from None
        rows = listed.get("media")
        if not isinstance(rows, list):
            raise failure(StoreUnavailable(), "list")
        logger.info("template_media route=list status=200 estado=%s media=%s", estado, len(rows))
        return envelope({"estado": estado, "media": rows, "published": listed.get("published"),
                         "manifest": sorted(manifest_images), "open": listed.get("open"),
                         "open_limit": listed.get("open_limit"), "database_at": listed.get("database_at")})

    @app.get(f"{ROUTES}/{{media_id}}")
    async def read_media(media_id: str, authorization: str | None = Header(default=None)) -> Any:
        authenticate(authorization)
        checked = _media_id(media_id)
        busy()
        async with slots:
            try:
                stored = await store.get_media(instance, checked)
            except (StoreUnavailable, StoreRejected) as error:
                raise failure(error, "read", checked) from None
        logger.info("template_media route=read media=%s status=200", checked)
        keys = ("media_id", "status", "effective_status", "revision", "plantilla", "idioma", "formato", "medio",
                "recheo", "advertencias", "purpose", "fingerprint", "validated_at", "expires_at", "approved_at",
                "retired_at", "replaced_by", "closed_at", "created_at", "publicada_actual", "events")
        data = {key: stored.get(key) for key in keys}
        validation = stored.get("validation")
        data["result"] = validation.get("result") if isinstance(validation, Mapping) else None
        data["approval_url"] = (approval_url(approval_origin, checked)
                                if stored.get("status") in ("validada", "publicada") else None)
        return envelope(data)
