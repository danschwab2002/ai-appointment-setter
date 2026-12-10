"""Las rutas del Automation Expert para sumar una oferta (instance-offer-additions-v1, E-684, G1-06 E2).

El agente propone una oferta nueva de un producto que la instancia ya tiene, la
valida y deja el boton «Revisar y aprobar»; nunca la publica (eso es de la
pagina ``/flow-approval/o/<id>``, E4: hasta entonces el link da 404).

* ``POST .../offer-additions``: relee Hotmart, corre las reglas y guarda (o
  rehace) un borrador. Con bloqueos, 422 y no guarda nada.
* ``POST .../offer-additions/{id}/validate``: relee Hotmart y el manifiesto, vuelve
  a correr las reglas y, sin bloqueos, la base la congela 24 h con su huella.
* ``GET  .../offer-additions`` y ``GET .../offer-additions/{id}``: en que estado estan.

Precio, moneda, nombre y modo de pago salen **solo** de la lectura de Hotmart
del momento (``HotmartCatalogReader.read_product``, hotmart-catalog-read-v1),
nunca de lo que manda el modelo: el pedido no tiene esos campos.

Detras de ``AGENT_OFFER_ADDITIONS_ENABLED`` (apagado por defecto: las rutas no
existen, no se arma el lector de Hotmart y el bridge no llama a ninguna RPC de
ofertas). Usa la clave del plugin y el JWT del rol ``automation_expert_change``,
como las campanas. El log lleva la ruta, el id y el codigo; nunca un valor.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
import hmac
import logging
import os
import re
from typing import Any
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse

from . import instance_offer_additions as rules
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
from .hotmart_catalog import CATALOG_READ_ENV, HotmartCatalogReader, build_catalog_reader, catalog_read_enabled
from .hotmart_offers_read import CREDENTIALS_PATH_ENV, READ_TIMEOUT_SECONDS, OffersRejected, _http_error
from .instance_manifest import InstanceManifest

__all__ = [
    "AGENT_OFFER_ADDITIONS_ENV",
    "CONTRACT_VERSION",
    "ROUTES",
    "OfferAdditionStore",
    "approval_url",
    "build_reader",
    "check_settings",
    "register_agent_offer_routes",
]

logger = logging.getLogger(__name__)

AGENT_OFFER_ADDITIONS_ENV = "AGENT_OFFER_ADDITIONS_ENABLED"
CONTRACT_VERSION = "1.0.0"
ROUTES = f"{PREFIX}/offer-additions"
PAGE_PREFIX = "/flow-approval/o/"
LIST_DEFAULT_LIMIT = 20
LIST_MAX_LIMIT = 50
LIST_STATES = {"abiertas": True, "todas": False}
_PRODUCT_VERSION = re.compile(r"^v?[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$")
_GIT_SHA = re.compile(r"^[0-9a-f]{7,40}$")
_RESULT_STATUS = {
    "instance_offer_open_limit": 409,
    "instance_offer_revision_limit": 409,
    "instance_offer_validation_limit": 409,
    "instance_offer_revision_mismatch": 409,
    "instance_offer_not_draft": 409,
    "instance_offer_expired": 409,
    "instance_offer_code_is_immutable": 409,
    "instance_offer_code_taken": 409,
    "instance_offer_landing_taken": 409,
    "instance_offer_page_taken": 409,
    "instance_offer_reading_changed": 409,
}


class OfferAdditionStore(FlowChangeStore):
    """Las cuatro funciones del agente de 20261210100000, con la clave de su rol."""

    async def save_offer(self, instance: Mapping[str, str], *, addition_id: str | None, revision: int | None,
                         offer: Mapping[str, Any], warnings: list[dict[str, str]], purpose: str,
                         requested_by: str) -> dict[str, Any]:
        return await self._rpc("save_instance_offer_addition_draft_v1", {
            "p_instance": instance, "p_addition_id": addition_id, "p_expected_revision": revision,
            "p_offer": offer, "p_warnings": warnings, "p_purpose": purpose, "p_requested_by_ref": requested_by})

    async def record_offer_validation(self, instance: Mapping[str, str], *, addition_id: str, revision: int,
                                      validator: Mapping[str, Any], result: Mapping[str, Any], reading_sha: str,
                                      requested_by: str) -> dict[str, Any]:
        return await self._rpc("record_instance_offer_addition_validation_v1", {
            "p_instance": instance, "p_addition_id": addition_id, "p_revision": revision,
            "p_validator": validator, "p_result": result, "p_reading_sha": reading_sha,
            "p_requested_by_ref": requested_by})

    async def get_offer(self, instance: Mapping[str, str], addition_id: str) -> dict[str, Any]:
        return await self._rpc("get_instance_offer_addition_v1", {"p_instance": instance,
                                                                  "p_addition_id": addition_id})

    async def list_offers(self, instance: Mapping[str, str], *, only_open: bool, limit: int) -> dict[str, Any]:
        return await self._rpc("list_instance_offer_additions_v1", {"p_instance": instance,
                                                                    "p_only_open": only_open, "p_limit": limit})


def check_settings(settings: Any, env: Mapping[str, str] | None = None) -> None:
    """Lo que exige el flag al arrancar: la lectura de Hotmart, las rutas del agente, la pagina y el manifiesto."""
    if not getattr(settings, "agent_offer_additions_enabled", False):
        return
    values = os.environ if env is None else env
    flag = AGENT_OFFER_ADDITIONS_ENV
    if not catalog_read_enabled(values):
        raise ValueError(f"{flag} requires {CATALOG_READ_ENV}")
    if not getattr(settings, "automation_expert_change_enabled", False):
        raise ValueError(f"{flag} requires AUTOMATION_EXPERT_CHANGE_ENABLED")
    if not getattr(settings, "flow_approval_enabled", False):
        raise ValueError(f"{flag} requires FLOW_APPROVAL_ENABLED")
    if getattr(settings, "instance_manifest", None) is None:
        raise ValueError(f"{flag} requires an instance manifest")


def build_reader(values: Mapping[str, str]) -> HotmartCatalogReader | None:
    """La lectura de Hotmart de E1, con las mismas credenciales (``HOTMART_API_CREDENTIALS_FILE``)."""
    return build_catalog_reader(values, credentials_path=values.get(CREDENTIALS_PATH_ENV))


def approval_url(origin: str, addition_id: str) -> str:
    """El link de la pagina donde un aprobador la publica (E4). Solo lleva el id, que no da acceso."""
    return f"{origin.rstrip('/')}{PAGE_PREFIX}{addition_id}"


def _validator(environ: Mapping[str, str]) -> dict[str, Any] | None:
    """Con que corrio la validacion: la imagen (SETTER_VERSION y GIT_SHA), nunca lo que dice quien llama."""
    version = environ.get("SETTER_VERSION", "").strip()
    sha = environ.get("GIT_SHA", "").strip().lower()
    if not _PRODUCT_VERSION.fullmatch(version) or not _GIT_SHA.fullmatch(sha):
        return None
    return {"contract": rules.CONTRACT, "rules_version": rules.RULES_VERSION, "product_version": version,
            "git_sha": sha}


def _addition_id(value: Any) -> str:
    try:
        return str(UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(status_code=422, detail="invalid_offer_addition_id") from None


def _proposal_view(proposal: rules.OfferProposal, evaluation: rules.Evaluation | None = None) -> dict[str, Any]:
    """Lo que el AE le muestra a la persona: lo pedido y, si paso, lo leido de Hotmart."""
    view: dict[str, Any] = {"producto": proposal.producto, "codigo_oferta": proposal.codigo, "url": proposal.url,
                            "origen": proposal.origen}
    if evaluation is not None and evaluation.offer is not None:
        hotmart = evaluation.offer["hotmart"]
        view["hotmart"] = {key: hotmart[key] for key in ("nombre", "precio", "moneda", "modo_de_pago", "leido_en")}
        view["landing_id"] = evaluation.offer["landing_id"]
    return view


def register_agent_offer_routes(
    app: FastAPI,
    *,
    token: str,
    store: OfferAdditionStore,
    manifest: InstanceManifest,
    reader: HotmartCatalogReader,
    approval_origin: str,
    git_sha: str | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    timeout_seconds: float = READ_TIMEOUT_SECONDS,
) -> None:
    """Las rutas, detras del flag (lo mira quien llama: con el flag apagado no existen)."""
    instance = {"tenant_ref": manifest.tenant_ref, "ally_ref": manifest.ally_ref}
    bridge_sha = git_sha or os.getenv("GIT_SHA", "") or "unknown"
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

    def failure(error: Exception, route: str, addition_id: str | None = None) -> HTTPException:
        if isinstance(error, StoreRejected):
            code, http_status = error.code, error.http_status
        elif isinstance(error, StoreUnavailable):
            code, http_status = error.code, 503
        else:  # pragma: no cover - lo que no se espera, cerrado
            code, http_status = "automation_expert_change_unavailable", 503
        logger.info("offer_addition route=%s addition=%s status=%s code=%s", route, addition_id, http_status, code)
        return HTTPException(status_code=http_status, detail=code)

    def result_failure(result: Mapping[str, Any], route: str, addition_id: str | None) -> HTTPException | None:
        if result.get("ok") is True:
            return None
        code = result.get("reason_code")
        if isinstance(code, str) and code in _RESULT_STATUS:
            logger.info("offer_addition route=%s addition=%s status=409 code=%s", route, addition_id, code)
            return HTTPException(status_code=_RESULT_STATUS[code], detail=code)
        return failure(StoreUnavailable(), route, addition_id)

    def busy() -> None:
        if slots.locked():
            raise HTTPException(status_code=503, detail="automation_expert_change_busy")

    async def evaluate(proposal: rules.OfferProposal, route: str,
                       addition_id: str | None = None) -> rules.Evaluation:
        """Relee Hotmart y lo vivo de la base, y corre las reglas. Sin lectura de Hotmart no hay evaluacion."""
        try:
            target = rules.product_target(manifest, proposal.producto)
        except OffersRejected as error:
            raise _http_error(error) from None
        try:
            reading = await asyncio.wait_for(reader.read_product(target.hotmart_product_id), timeout_seconds)
        except Exception as error:  # noqa: BLE001 - el log lleva solo el tipo y el status de Hotmart
            logger.warning("offer_addition route=%s hotmart_read_failed error_type=%s status=%s", route,
                           type(error).__name__, getattr(error, "status_code", None))
            raise _http_error(error) from None
        if reading is None:
            raise HTTPException(status_code=422, detail="hotmart_product_not_found")
        try:
            listed = await store.list_offers(instance, only_open=True, limit=1)
        except (StoreUnavailable, StoreRejected) as error:
            raise failure(error, route, addition_id) from None
        taken = listed.get("taken")
        if not isinstance(taken, list) or not all(isinstance(row, Mapping) for row in taken):
            raise failure(StoreUnavailable(), route, addition_id)
        return rules.evaluate(proposal, manifest=manifest, target=target, reading=reading, read_at=now(),
                              taken=taken, addition_id=addition_id)

    def parsed(raw: object) -> rules.OfferProposal:
        try:
            return rules.parse_proposal(raw)
        except rules.OfferProposalInvalid as error:
            raise EntryRefused(error.code, error.reason) from None

    @app.post(ROUTES, status_code=201)
    async def propose(request: Request, authorization: str | None = Header(default=None)) -> Any:
        authenticate(authorization)
        body = _check_keys(await _body(request), required={"offer", "purpose", "requested_by"},
                           allowed={"offer", "purpose", "requested_by", "addition_id", "revision"})
        requested_by = _requested_by(body)
        purpose = body["purpose"]
        if not isinstance(purpose, str) or not 1 <= len(purpose) <= 500:
            raise EntryRefused("invalid_body", {"field": "purpose", "problem": "length_1_to_500"})
        if looks_like_identifier(purpose):
            raise EntryRefused("identifier_not_allowed", {"field": "purpose", "problem": "phone_or_mail"})
        addition_id, revision = body.get("addition_id"), body.get("revision")
        if (addition_id is None) != (revision is None) or (
                revision is not None and (type(revision) is not int or revision < 1)):
            raise EntryRefused("invalid_body", {"field": "revision", "problem": "addition_id_and_revision_together"})
        if addition_id is not None:
            addition_id = _addition_id(addition_id)
        proposal = parsed(body["offer"])
        busy()
        async with slots:
            evaluation = await evaluate(proposal, "propose", addition_id)
            if not evaluation.ok:
                logger.info("offer_addition route=propose status=422 code=offer_addition_blocked blocks=%s",
                            len(evaluation.blocks))
                return JSONResponse(status_code=422, content={"detail": "offer_addition_blocked", **envelope({
                    "blocks": list(evaluation.blocks), "warnings": list(evaluation.warnings),
                    "preview": _proposal_view(proposal)})})
            assert evaluation.offer is not None
            try:
                saved = await store.save_offer(instance, addition_id=addition_id, revision=revision,
                                               offer=evaluation.offer, warnings=list(evaluation.warnings),
                                               purpose=purpose, requested_by=requested_by)
            except (StoreUnavailable, StoreRejected) as error:
                raise failure(error, "propose", addition_id) from None
        refused = result_failure(saved, "propose", addition_id)
        if refused is not None:
            raise refused
        saved_id = str(saved.get("addition_id"))
        logger.info("offer_addition route=propose addition=%s status=201 warnings=%s", saved_id,
                    len(evaluation.warnings))
        return envelope({"addition_id": saved_id, "revision": saved.get("revision"), "status": saved.get("status"),
                         "warnings": list(evaluation.warnings), "preview": _proposal_view(proposal, evaluation)})

    @app.post(f"{ROUTES}/{{addition_id}}/validate")
    async def validate_offer(addition_id: str, request: Request,
                             authorization: str | None = Header(default=None)) -> Any:
        authenticate(authorization)
        checked = _addition_id(addition_id)
        body = _check_keys(await _body(request), required={"revision", "requested_by"},
                           allowed={"revision", "requested_by"})
        if type(body["revision"]) is not int:
            raise EntryRefused("invalid_body", {"field": "revision", "problem": "not_an_integer"})
        requested_by = _requested_by(body)
        validator = _validator(os.environ)
        if validator is None:
            logger.info("offer_addition route=validate addition=%s status=503 code=image_identity_missing", checked)
            raise HTTPException(status_code=503, detail="automation_expert_change_unavailable")
        busy()
        async with slots:
            try:
                stored = await store.get_offer(instance, checked)
            except (StoreUnavailable, StoreRejected) as error:
                raise failure(error, "validate", checked) from None
            if stored.get("revision") != body["revision"]:
                raise HTTPException(status_code=409, detail="instance_offer_revision_mismatch")
            if stored.get("status") != "borrador":
                raise HTTPException(status_code=409, detail="instance_offer_not_draft")
            hotmart = stored.get("hotmart")
            if not isinstance(hotmart, Mapping) or not isinstance(hotmart.get("huella"), str):
                raise failure(StoreUnavailable(), "validate", checked)
            try:
                proposal = rules.parse_proposal({"producto": stored.get("producto"),
                                                 "codigo_oferta": stored.get("codigo"),
                                                 "url": stored.get("url"), "origen": stored.get("origen")})
            except rules.OfferProposalInvalid:
                raise failure(StoreUnavailable(), "validate", checked) from None
            evaluation = await evaluate(proposal, "validate", checked)
            blocks = list(evaluation.blocks)
            if evaluation.offer is not None:
                fresh = evaluation.offer
                if fresh["hotmart"]["huella"] != hotmart["huella"]:
                    # Hotmart cambio la oferta (precio, moneda, nombre...) desde que se propuso.
                    blocks.append({"code": "lectura_de_hotmart_cambio", "field": "codigo_oferta"})
                elif any(fresh[key] != stored.get(key) for key in ("producto", "funnel_ref", "binding_version",
                                                                    "site", "landing_id")):
                    # El manifiesto cambio (otro binding, otra landing) desde que se propuso.
                    blocks.append({"code": "instancia_cambio", "field": "producto"})
            result = {"blocks": blocks, "warnings": list(evaluation.warnings)}
            try:
                recorded = await store.record_offer_validation(instance, addition_id=checked,
                                                               revision=body["revision"], validator=validator,
                                                               result=result, reading_sha=hotmart["huella"],
                                                               requested_by=requested_by)
            except (StoreUnavailable, StoreRejected) as error:
                raise failure(error, "validate", checked) from None
        refused = result_failure(recorded, "validate", checked)
        if refused is not None:
            raise refused
        logger.info("offer_addition route=validate addition=%s status=200 blocks=%s warnings=%s", checked,
                    len(blocks), len(evaluation.warnings))
        data: dict[str, Any] = {"addition_id": checked, "status": recorded.get("status"),
                                "fingerprint": recorded.get("fingerprint"), "expires_at": recorded.get("expires_at"),
                                **result, "preview": _proposal_view(proposal, evaluation)}
        if recorded.get("status") == "validada":
            data["approval_url"] = approval_url(approval_origin, checked)
        return envelope(data)

    @app.get(ROUTES)
    async def list_offers(estado: str = "abiertas", limit: str = str(LIST_DEFAULT_LIMIT),
                          authorization: str | None = Header(default=None)) -> Any:
        authenticate(authorization)
        if estado not in LIST_STATES:
            raise EntryRefused("invalid_query", {"field": "estado", "problem": "abiertas_or_todas"})
        if not (limit.isascii() and limit.isdigit()) or not 1 <= int(limit) <= LIST_MAX_LIMIT:
            raise EntryRefused("invalid_query", {"field": "limit", "problem": "between_1_and_50"})
        busy()
        async with slots:
            try:
                listed = await store.list_offers(instance, only_open=LIST_STATES[estado], limit=int(limit))
            except (StoreUnavailable, StoreRejected) as error:
                raise failure(error, "list") from None
        rows = listed.get("additions")
        if not isinstance(rows, list):
            raise failure(StoreUnavailable(), "list")
        logger.info("offer_addition route=list status=200 estado=%s additions=%s", estado, len(rows))
        return envelope({"estado": estado, "additions": rows, "open": listed.get("open"),
                         "open_limit": listed.get("open_limit"), "database_at": listed.get("database_at")})

    @app.get(f"{ROUTES}/{{addition_id}}")
    async def read_offer(addition_id: str, authorization: str | None = Header(default=None)) -> Any:
        authenticate(authorization)
        checked = _addition_id(addition_id)
        busy()
        async with slots:
            try:
                stored = await store.get_offer(instance, checked)
            except (StoreUnavailable, StoreRejected) as error:
                raise failure(error, "read", checked) from None
        logger.info("offer_addition route=read addition=%s status=200", checked)
        keys = ("addition_id", "status", "effective_status", "revision", "producto", "codigo", "url", "origen",
                "landing_id", "hotmart", "advertencias", "purpose", "fingerprint", "validated_at", "expires_at",
                "approved_at", "retired_at", "closed_at", "created_at", "events")
        data = {key: stored.get(key) for key in keys}
        validation = stored.get("validation")
        data["result"] = validation.get("result") if isinstance(validation, Mapping) else None
        data["approval_url"] = (approval_url(approval_origin, checked)
                                if stored.get("status") in ("validada", "publicada") else None)
        return envelope(data)
