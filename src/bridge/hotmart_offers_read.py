"""Las ofertas del producto en Hotmart, para el Automation Expert (G1-06, E1).

``GET /internal/automation-expert/v1/hotmart/ofertas[?producto=<clave>]`` lee con
``HotmartCatalogReader.read_product`` (hotmart-catalog-read-v1) el producto de
Hotmart de un producto declarado de la instancia (el principal sin ``producto``)
y devuelve cada oferta con su codigo, nombre, precio, moneda, modo de pago, si es
la principal en Hotmart, y su estado para esta instancia:

- ``declarada``: esta en el manifiesto (en ese producto o en otro con el mismo
  producto de Hotmart);
- ``no_sumable``: esta en ``ofertas_no_sumables`` del manifiesto;
- ``sumable``: ninguna de las dos.

Solo lectura: dos ``GET`` a Hotmart (y el token) y nada mas. No escribe en la base
ni en Hotmart, y nada de lo que factura lee esta ruta.

Va detras de ``HOTMART_CATALOG_READ_ENABLED`` (apagado por defecto) y de la lectura
del AE (``AUTOMATION_EXPERT_READ_ENABLED``): la registra
:func:`bridge.results_read.register`, que ``app.py`` ya llama adentro del bloque de
la lectura del AE con su token y su tope de pedidos, como el resumen de resultados
(E-573). Apagado, la ruta no se registra (404), no se abre el archivo de
credenciales ni se relee el manifiesto: el bridge queda igual que sin este modulo.

El manifiesto se relee de ``INSTANCE_MANIFEST_PATH`` al arrancar, el mismo archivo
que lee ``Settings.from_env`` (montado en solo lectura), porque ``register`` no
recibe el manifiesto. Las credenciales salen de ``HOTMART_API_CREDENTIALS_FILE``, el
mismo archivo que usa el cupon.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
import logging
import os
from pathlib import Path
import re

from fastapi import FastAPI, Header, HTTPException, Request, status

from bridge.hotmart_api import HotmartPermanentError
from bridge.hotmart_catalog import (
    HotmartCatalogReader,
    HotmartProductReading,
    build_catalog_reader,
    catalog_read_enabled,
)
from bridge.instance_manifest import InstanceManifest

logger = logging.getLogger(__name__)

ROUTE = "/internal/automation-expert/v1/hotmart/ofertas"
CONTRACT = "hotmart-catalog-read-v1"
# Major 1: el plugin de lectura del AE rechaza cualquier otro (automation-expert-read-v1).
CONTRACT_VERSION = "1.0.0"
MANIFEST_PATH_ENV = "INSTANCE_MANIFEST_PATH"
CREDENTIALS_PATH_ENV = "HOTMART_API_CREDENTIALS_FILE"
# El plugin espera 15 s en total; la lectura son hasta tres pedidos a Hotmart.
READ_TIMEOUT_SECONDS = 12.0
_PRODUCT_KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,127}")
_SINGLE_PAYMENT_MODES = frozenset({"PAY_IN_FULL", "UNIQUE_PAYMENT"})

DECLARADA = "declarada"
NO_SUMABLE = "no_sumable"
SUMABLE = "sumable"


class OffersRejected(ValueError):
    """Un pedido que no se puede contestar; ``code`` es corto y sin datos."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ProductView:
    """Lo que el manifiesto dice de un producto, para cruzarlo con Hotmart."""

    key: str | None
    hotmart_product_id: int
    currency: str
    price: Decimal
    declared: frozenset[str]
    non_addable: frozenset[str]
    non_addable_declared: bool


def product_view(manifest: InstanceManifest, product_key: str | None) -> ProductView:
    """El producto pedido: el principal sin clave, o el de ``[[productos]]`` con esa clave.

    ``declared`` y ``non_addable`` juntan las de todos los productos de la instancia
    con el mismo producto de Hotmart: una oferta que acepta otro producto (ATT2 con
    ofertas de ATT1) no es sumable para este.
    """
    if product_key is not None and _PRODUCT_KEY.fullmatch(product_key) is None:
        raise OffersRejected("producto_invalid")
    tables: list[tuple[str | None, int, str, Decimal, frozenset[str], tuple[str, ...]]] = []
    principal_key = manifest.products[0].key if manifest.products else None
    tables.append((
        principal_key,
        manifest.hotmart_product_id,
        manifest.currency,
        manifest.price,
        frozenset(offer.code for offer in manifest.offers),
        manifest.non_addable_offer_codes,
    ))
    for product in manifest.products[1:]:
        commerce = product.commerce
        if commerce is None:
            continue
        tables.append((
            product.key,
            commerce.hotmart_product_id,
            commerce.currency,
            commerce.price,
            frozenset(offer.code for offer in commerce.offers),
            commerce.non_addable_offer_codes,
        ))
    if product_key is None or not manifest.products:
        # Sin [[productos]], cualquier clave es el principal (como offer_codes_of_product).
        chosen = tables[0]
    else:
        found = [table for table in tables if table[0] == product_key]
        if not found:
            raise OffersRejected("producto_desconocido")
        chosen = found[0]
    key, product_id, currency, price, _, own_non_addable = chosen
    same = [table for table in tables if table[1] == product_id]
    declared = frozenset().union(*(table[4] for table in same))
    non_addable = frozenset().union(*(table[5] for table in same))
    return ProductView(
        key=key,
        hotmart_product_id=product_id,
        currency=currency,
        price=price,
        declared=declared,
        non_addable=non_addable,
        non_addable_declared=bool(own_non_addable),
    )


def _same_price(text: str, price: Decimal) -> bool:
    try:
        return Decimal(text) == price
    except InvalidOperation:
        return False


def build_offers_body(
    reading: HotmartProductReading, view: ProductView, *, read_at: datetime
) -> dict[str, object]:
    """La respuesta: cada oferta de Hotmart con su estado para la instancia.

    El orden es el de Hotmart. ``avisos`` de una oferta solo informan (no cambian
    el estado): moneda o precio distintos de los del producto, o un modo de pago
    que no es de pago unico.
    """
    offers: list[dict[str, object]] = []
    counts = {DECLARADA: 0, NO_SUMABLE: 0, SUMABLE: 0}
    for offer in reading.offers:
        if offer.code in view.declared:
            state = DECLARADA
        elif offer.code in view.non_addable:
            state = NO_SUMABLE
        else:
            state = SUMABLE
        counts[state] += 1
        notes: list[str] = []
        if offer.currency != view.currency:
            notes.append("moneda_distinta_del_producto")
        elif not _same_price(offer.price, view.price):
            notes.append("precio_distinto_del_producto")
        if offer.payment_mode is not None and offer.payment_mode not in _SINGLE_PAYMENT_MODES:
            notes.append("modo_de_pago_no_unico")
        offers.append({
            "codigo": offer.code,
            "nombre": offer.name,
            "precio": offer.price,
            "moneda": offer.currency,
            "modo_de_pago": offer.payment_mode,
            "principal": offer.is_main_offer,
            "estado": state,
            "avisos": notes,
        })
    listed = {offer.code for offer in reading.offers}
    warnings = list(reading.warnings)
    if not view.non_addable_declared:
        warnings.append("ofertas_no_sumables_sin_declarar")
    product = reading.product
    return {
        "contract": CONTRACT,
        "contract_version": CONTRACT_VERSION,
        "producto": {
            "clave": view.key,
            "hotmart_producto_id": product.product_id,
            "nombre": product.name,
            "estado_en_hotmart": product.status,
            "moneda": view.currency,
            "precio": format(view.price.normalize(), "f"),
        },
        "ofertas": offers,
        "conteo": counts,
        # Una declarada que Hotmart no lista (borrada, o de otro producto).
        "declaradas_que_hotmart_no_lista": sorted(view.declared - listed),
        "no_sumables_que_hotmart_no_lista": sorted(view.non_addable - listed),
        "avisos": warnings,
        "leido_en": read_at.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
    }


def _http_error(exc: Exception) -> HTTPException:
    """El error de Hotmart, como un codigo cerrado y sin cuerpo."""
    if isinstance(exc, OffersRejected):
        return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=exc.code)
    if isinstance(exc, HotmartPermanentError):
        # Un 4xx de Hotmart (permiso, ruta): reintentar no cambia nada.
        return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="hotmart_read_rejected")
    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="hotmart_read_unavailable")


def _load_manifest(env: Mapping[str, str]) -> InstanceManifest:
    path = (env.get(MANIFEST_PATH_ENV) or "").strip()
    if not path:
        raise ValueError("HOTMART_CATALOG_READ_ENABLED requires INSTANCE_MANIFEST_PATH")
    return InstanceManifest.from_toml_file(Path(path))


def register_offers(
    app: FastAPI,
    *,
    require_token: Callable[[str | None], None],
    busy: Callable[[], None],
    slots: asyncio.Semaphore,
    env: Mapping[str, str] | None = None,
    manifest: InstanceManifest | None = None,
    reader: HotmartCatalogReader | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    timeout_seconds: float = READ_TIMEOUT_SECONDS,
) -> bool:
    """Suma la ruta. Con ``HOTMART_CATALOG_READ_ENABLED`` apagado no hace nada (404).

    Prendido, arma el lector y relee el manifiesto al arrancar: sin credenciales o
    sin manifiesto el bridge no arranca, con un error que nombra la variable y
    nunca un valor (como el cupon).
    """
    values = os.environ if env is None else env
    if not catalog_read_enabled(values):
        return False
    the_manifest = manifest if manifest is not None else _load_manifest(values)
    the_reader = reader
    if the_reader is None:
        the_reader = build_catalog_reader(values, credentials_path=values.get(CREDENTIALS_PATH_ENV))
        assert the_reader is not None  # el flag esta prendido

    @app.get(ROUTE)
    async def automation_expert_hotmart_offers(
        request: Request,
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> dict[str, object]:
        require_token(authorization)
        params = request.query_params
        if set(params) - {"producto"} or len(params.getlist("producto")) > 1:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="producto_invalid")
        try:
            view = product_view(the_manifest, params.get("producto"))
        except OffersRejected as exc:
            raise _http_error(exc) from None
        busy()
        async with slots:
            try:
                reading = await asyncio.wait_for(
                    the_reader.read_product(view.hotmart_product_id), timeout_seconds
                )
            except Exception as exc:  # noqa: BLE001 - el log lleva solo el tipo y el status de Hotmart
                logger.warning(
                    "automation_expert_read_failed route=hotmart_ofertas error_type=%s status=%s",
                    type(exc).__name__,
                    getattr(exc, "status_code", None),
                )
                raise _http_error(exc) from None
        if reading is None:
            # La cuenta de Hotmart de la instancia no tiene el producto del manifiesto.
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="hotmart_product_not_found"
            )
        body = build_offers_body(reading, view, read_at=now())
        logger.info("automation_expert_access route=hotmart_ofertas status=200")
        return body

    return True


__all__ = [
    "CONTRACT",
    "CONTRACT_VERSION",
    "DECLARADA",
    "NO_SUMABLE",
    "ROUTE",
    "SUMABLE",
    "OffersRejected",
    "ProductView",
    "build_offers_body",
    "product_view",
    "register_offers",
]
