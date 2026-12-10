"""Las reglas de una oferta nueva que suma el Automation Expert (instance-offer-additions-v1, E-684, G1-06 E2).

Una oferta nueva de Hotmart **de un producto que la instancia ya tiene**: el
equipo la pide al AE, el bridge relee Hotmart y la valida, y la base la guarda
(``20261210100000_instance_offer_additions_v1.sql``). Publicarla (sumarla al
binding, al catalogo y al piloto) es de la pagina de aprobacion (E4); hasta
entonces nada de lo que factura lee la tabla.

Este modulo es puro: recibe el manifiesto, la lectura de Hotmart
(:class:`bridge.hotmart_catalog.HotmartProductReading`) y lo vivo de la base
(``taken``), y devuelve los bloqueos, las advertencias y la oferta lista para
guardar. Precio, moneda, nombre y modo de pago salen **solo** de la lectura de
Hotmart, nunca de lo que dijo el modelo.

Bloquean (contrato §3): la forma del codigo y de la URL (422 de entrada); que la
oferta no este en Hotmart bajo ese producto; que ya la acepte la instancia
(declarada en el manifiesto o sumada); que este en ``ofertas_no_sumables``; otra
moneda que la del producto; un modo de pago que no es de pago unico; el tope de
16 ofertas adicionales por producto; una pagina en un dominio que la instancia
no usa (el ``site`` sale de la oferta declarada con ese dominio); una pagina o una
landing ya usadas. Advierten: otro precio que el del producto, el producto que no
esta ``ACTIVE`` en Hotmart, y la instancia sin ``ofertas_no_sumables``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re
from typing import Any
from urllib.parse import urlsplit

from .hotmart_catalog import HotmartOffer, HotmartProductReading
from .hotmart_offers_read import OffersRejected, product_view
from .instance_manifest import InstanceManifest, Offer

__all__ = [
    "CONTRACT",
    "MAX_ADDITIONAL_OFFERS",
    "RULES_VERSION",
    "Evaluation",
    "OfferProposal",
    "OfferProposalInvalid",
    "ProductTarget",
    "derive_landing_id",
    "evaluate",
    "parse_proposal",
    "product_target",
    "reading_fingerprint",
]

CONTRACT = "instance-offer-additions-v1"
RULES_VERSION = 1
# El mismo tope que CommercialAllyConfig (additional_offer_codes, commercial_ally.py).
MAX_ADDITIONAL_OFFERS = 16
ORIGINS = ("pauta", "organico", "otro")
_OFFER_CODE = re.compile(r"[A-Za-z0-9]{4,32}")
_PRODUCT_KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,127}")
_PATH = re.compile(r"/[A-Za-z0-9._~/-]{0,511}")
_LANDING = re.compile(r"[a-z0-9][a-z0-9-]{0,127}")
_PRICE = re.compile(r"[0-9]{1,12}(\.[0-9]{1,2})?")
_SINGLE_PAYMENT_MODES = frozenset({"PAY_IN_FULL", "UNIQUE_PAYMENT"})
_MAX_NAME = 300


class OfferProposalInvalid(ValueError):
    """Un pedido con otra forma: ``code`` cerrado y ``reason`` con el campo, nunca el valor."""

    def __init__(self, code: str, reason: Mapping[str, str]) -> None:
        super().__init__(code)
        self.code = code
        self.reason = dict(reason)


@dataclass(frozen=True)
class OfferProposal:
    """Lo que pide el AE: el producto (clave del manifiesto, o None = el principal), la oferta y donde va."""

    producto: str | None
    codigo: str
    url: str
    origen: str

    @property
    def page_host(self) -> str:
        return (urlsplit(self.url).hostname or "").lower()

    @property
    def page_path(self) -> str:
        return urlsplit(self.url).path


@dataclass(frozen=True)
class ProductTarget:
    """El producto del manifiesto al que se suma: su binding, su precio y moneda, y sus ofertas declaradas."""

    key: str | None
    funnel_ref: str
    binding_version: int
    hotmart_product_id: int
    currency: str
    price: Decimal
    offers: tuple[Offer, ...]
    declared: frozenset[str]
    non_addable: frozenset[str]
    non_addable_declared: bool


@dataclass(frozen=True)
class Evaluation:
    """El resultado: con ``blocks`` vacio, ``offer`` es lo que se guarda (la forma que exige la base)."""

    blocks: tuple[dict[str, str], ...]
    warnings: tuple[dict[str, str], ...]
    offer: dict[str, Any] | None = field(default=None)

    @property
    def ok(self) -> bool:
        return not self.blocks


def _finding(code: str, field_name: str) -> dict[str, str]:
    return {"code": code, "field": field_name}


def parse_proposal(raw: object) -> OfferProposal:
    """La forma del pedido. Un error aca es un 422 de entrada (``offer_invalid``), no un bloqueo."""
    if not isinstance(raw, Mapping):
        raise OfferProposalInvalid("offer_invalid", {"field": "offer", "problem": "not_object"})
    allowed = {"producto", "codigo_oferta", "url", "origen"}
    if set(raw) - allowed or not {"codigo_oferta", "url", "origen"} <= set(raw):
        raise OfferProposalInvalid("offer_invalid", {"field": "offer", "problem": "keys"})
    producto = raw.get("producto")
    if producto is not None and (not isinstance(producto, str) or _PRODUCT_KEY.fullmatch(producto) is None):
        raise OfferProposalInvalid("offer_invalid", {"field": "producto", "problem": "not_a_product_key"})
    code = raw["codigo_oferta"]
    if not isinstance(code, str) or _OFFER_CODE.fullmatch(code) is None:
        raise OfferProposalInvalid("offer_invalid", {"field": "codigo_oferta", "problem": "alphanumeric_4_to_32"})
    origin = raw["origen"]
    if origin not in ORIGINS:
        raise OfferProposalInvalid("offer_invalid", {"field": "origen", "problem": "pauta_organico_or_otro"})
    url = raw["url"]
    if not isinstance(url, str) or len(url) > 600:
        raise OfferProposalInvalid("offer_invalid", {"field": "url", "problem": "https_host_path"})
    parts = urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        port = -1
    if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password or port is not None
            or parts.query or parts.fragment or _PATH.fullmatch(parts.path) is None):
        raise OfferProposalInvalid("offer_invalid", {"field": "url", "problem": "https_host_path"})
    return OfferProposal(producto=producto, codigo=code, url=url, origen=origin)


def product_target(manifest: InstanceManifest, key: str | None) -> ProductTarget:
    """El producto pedido, con su binding. ``OffersRejected`` si la clave no es de la instancia (E1)."""
    view = product_view(manifest, key)
    principal_key = manifest.products[0].key if manifest.products else None
    if view.key == principal_key or not manifest.products:
        funnel_ref, binding_version, offers = manifest.funnel_ref, manifest.binding_version, manifest.offers
    else:
        product = next(p for p in manifest.products if p.key == view.key and p.commerce is not None)
        assert product.commerce is not None
        commerce = product.commerce
        funnel_ref, binding_version, offers = commerce.funnel_ref, commerce.binding_version, commerce.offers
    return ProductTarget(
        key=view.key, funnel_ref=funnel_ref, binding_version=binding_version,
        hotmart_product_id=view.hotmart_product_id, currency=view.currency, price=view.price, offers=offers,
        declared=view.declared, non_addable=view.non_addable, non_addable_declared=view.non_addable_declared,
    )


def _all_declared_offers(manifest: InstanceManifest) -> tuple[Offer, ...]:
    offers = list(manifest.offers)
    for product in manifest.products[1:]:
        if product.commerce is not None:
            offers.extend(product.commerce.offers)
    return tuple(offers)


def derive_landing_id(path: str) -> str | None:
    """El ``landing_id`` de la pagina: los tramos de la ruta unidos con guiones, en minusculas.

    ``/att1/blacknov/ads-a`` -> ``att1-blacknov-ads-a``. La raiz sola no da una landing.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", "-".join(part for part in path.lower().split("/") if part)).strip("-")
    slug = slug[:128].strip("-")
    return slug if _LANDING.fullmatch(slug) else None


def reading_fingerprint(reading: HotmartProductReading, offer: HotmartOffer) -> str:
    """La huella de lo leido de Hotmart para esta oferta: si cambia algo, hay que volver a proponer."""
    payload = {
        "producto_id": reading.product.product_id, "estado_del_producto": reading.product.status,
        "codigo": offer.code, "nombre": offer.name, "precio": offer.price, "moneda": offer.currency,
        "modo_de_pago": offer.payment_mode, "principal": offer.is_main_offer,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _price_text(text: str) -> str | None:
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    if not value.is_finite() or value <= 0:
        return None
    normalized = format(value.normalize(), "f")
    return normalized if _PRICE.fullmatch(normalized) else None


def _same_price(text: str, price: Decimal) -> bool:
    try:
        return Decimal(text) == price
    except InvalidOperation:
        return False


def evaluate(
    proposal: OfferProposal,
    *,
    manifest: InstanceManifest,
    target: ProductTarget,
    reading: HotmartProductReading,
    read_at: datetime,
    taken: Sequence[Mapping[str, Any]],
    addition_id: str | None = None,
) -> Evaluation:
    """Corre las reglas. ``taken`` son las vivas de la base (``list_instance_offer_additions_v1``)."""
    blocks: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    others = [row for row in taken if str(row.get("addition_id")) != str(addition_id)]

    # La oferta, de Hotmart y para esta instancia.
    offer = next((item for item in reading.offers if item.code == proposal.codigo), None)
    if offer is None:
        blocks.append(_finding("oferta_no_esta_en_hotmart", "codigo_oferta"))
    if proposal.codigo in target.declared:
        blocks.append(_finding("oferta_ya_declarada", "codigo_oferta"))
    elif any(row.get("codigo") == proposal.codigo for row in others):
        blocks.append(_finding("oferta_ya_sumada", "codigo_oferta"))
    if proposal.codigo in target.non_addable:
        blocks.append(_finding("oferta_no_sumable", "codigo_oferta"))
    price_text: str | None = None
    if offer is not None:
        if offer.currency != target.currency:
            blocks.append(_finding("moneda_distinta_del_producto", "codigo_oferta"))
        if offer.payment_mode not in _SINGLE_PAYMENT_MODES:
            blocks.append(_finding("modo_de_pago_no_unico", "codigo_oferta"))
        price_text = _price_text(offer.price)
        if price_text is None:
            blocks.append(_finding("precio_invalido", "codigo_oferta"))
        elif offer.currency == target.currency and not _same_price(offer.price, target.price):
            warnings.append(_finding("precio_distinto_del_producto", "codigo_oferta"))

    # El tope de ofertas adicionales del producto: las declaradas menos la por defecto, mas las sumadas vivas.
    added = sum(1 for row in others if row.get("funnel_ref") == target.funnel_ref)
    if len(target.offers) - 1 + added + 1 > MAX_ADDITIONAL_OFFERS:
        blocks.append(_finding("tope_de_ofertas", "codigo_oferta"))

    # Donde va el link: un dominio que la instancia ya usa, y una pagina y una landing libres.
    host, path = proposal.page_host, proposal.page_path
    declared_offers = _all_declared_offers(manifest)
    sites = sorted({item.site for item in declared_offers if item.page_host.lower() == host})
    landing_id = derive_landing_id(path)
    site: str | None = None
    if not sites:
        blocks.append(_finding("pagina_en_otro_dominio", "url"))
    elif len(sites) > 1:
        blocks.append(_finding("pagina_en_dominio_ambiguo", "url"))
    else:
        site = sites[0]
    if landing_id is None:
        blocks.append(_finding("landing_no_derivable", "url"))
    pages = {(item.page_host.lower(), item.page_path) for item in declared_offers}
    pages |= {(str(row.get("page_host")), str(row.get("page_path"))) for row in others}
    if (host, path) in pages:
        blocks.append(_finding("pagina_ya_usada", "url"))
    elif site is not None and landing_id is not None:
        landings = {(item.site, item.landing_id) for item in declared_offers}
        landings |= {(str(row.get("site")), str(row.get("landing_id"))) for row in others}
        if (site, landing_id) in landings:
            blocks.append(_finding("landing_ya_usada", "url"))

    if reading.product.status is not None and reading.product.status != "ACTIVE":
        warnings.append(_finding("producto_no_activo_en_hotmart", "producto"))
    if not target.non_addable_declared:
        warnings.append(_finding("ofertas_no_sumables_sin_declarar", "producto"))

    if blocks or offer is None or price_text is None or site is None or landing_id is None:
        return Evaluation(blocks=tuple(blocks), warnings=tuple(warnings))
    name = offer.name[:_MAX_NAME] if offer.name else None
    stored = {
        "producto": target.key,
        "funnel_ref": target.funnel_ref,
        "binding_version": target.binding_version,
        "codigo": offer.code,
        "site": site,
        "landing_id": landing_id,
        "page_host": host,
        "page_path": path,
        "origen": proposal.origen,
        "hotmart": {
            "producto_id": reading.product.product_id,
            "nombre": name or None,
            "precio": price_text,
            "moneda": offer.currency,
            "modo_de_pago": offer.payment_mode,
            "leido_en": read_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "huella": reading_fingerprint(reading, offer),
        },
    }
    return Evaluation(blocks=(), warnings=tuple(warnings), offer=stored)
