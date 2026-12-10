"""La capa de ofertas sumadas en el bridge (instance-offer-additions-v1, G1-06 E3).

Solo con ``AGENT_OFFER_ADDITIONS_ENABLED``. El binding de la base es el que arma
el manifiesto mas las ofertas sumadas publicadas, al final y en el orden en que
se publicaron. El bridge lee las dos cosas juntas con
``resolve_commercial_ally_runtime_binding_v2``, arma lo esperado (manifiesto +
sumadas cuyo codigo el manifiesto no declara; las que declara quedan absorbidas
y se ignoran), lo compara campo por campo con la fila igual que la v1 y, solo si
coincide, deja esas sumadas en la capa (``OfferOverlay``) que suma
``CommercialAllyConfig.accepted_offer_codes``.

La capa se refresca en cada ``/ready``, cada 60 s con ``OfferOverlayRefresher`` y
cuando alguien llama a ``refresh()`` (la pagina de aprobacion de E4, despues de
publicar o retirar). Si la lectura falla o no coincide, la capa queda como
estaba y ``/ready`` da 503, como con la v1.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import replace
import logging

from bridge.commercial_ally import CommercialAllyConfig, OfferLanding, OfferOverlay

logger = logging.getLogger(__name__)

REFRESH_SECONDS = 60.0


def parse_additions(value: object) -> tuple[OfferLanding, ...]:
    """Las ``sumadas`` de la v2, como landings. Cualquier otra forma: ``ValueError``."""

    if not isinstance(value, list):
        raise ValueError("offer additions must be a list")
    out: list[OfferLanding] = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("offer addition must be an object")
        try:
            landing = OfferLanding(
                offer_code=item["codigo"],
                site=item["site"],
                landing_id=item["landing_id"],
                page_host=item["page_host"],
                page_path=item["page_path"],
            )
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError("offer addition is missing fields") from exc
        out.append(landing)
    codes = [landing.offer_code for landing in out]
    if len(set(codes)) != len(codes):
        raise ValueError("offer additions repeat a code")
    return tuple(out)


def expected_with_additions(
    config: CommercialAllyConfig, additions: Iterable[OfferLanding]
) -> tuple[CommercialAllyConfig, tuple[OfferLanding, ...]]:
    """Lo esperado contra la base y las sumadas que van a la capa.

    Lo esperado = el binding del manifiesto (sin capa) + las sumadas cuyo codigo
    el manifiesto no declara, al final y en el orden recibido. Sin sumadas
    nuevas, lo esperado es el binding del manifiesto tal cual (la comparacion de
    la v1). Un manifiesto con ofertas adicionales sin landings no puede sumar
    landings: ``ValueError``.
    """

    base = replace(config, overlay=None)
    declared = set(base.accepted_offer_codes)
    added = tuple(landing for landing in additions if landing.offer_code not in declared)
    if not added:
        return base, ()
    if base.additional_offer_codes and not base.additional_offer_landings:
        raise ValueError("manifest offers without landings cannot take offer additions")
    expected = replace(
        base,
        additional_offer_codes=(
            *base.additional_offer_codes,
            *(landing.offer_code for landing in added),
        ),
        additional_offer_landings=(*base.additional_offer_landings, *added),
    )
    return expected, added


class OfferOverlayRefresher:
    """Relee el binding con la v2 para cada producto y deja las sumadas en la capa.

    ``resolve(config)`` es la lectura de la base (con la comparacion); la capa se
    toca solo si la lectura coincide. ``refresh()`` es la que llaman el lazo y la
    pagina de aprobacion; ``check()`` es la de ``/ready``, que levanta el error.
    """

    def __init__(
        self,
        *,
        overlay: OfferOverlay,
        configs: Callable[[], Iterable[CommercialAllyConfig]],
        resolve: Callable[
            [CommercialAllyConfig],
            Awaitable[tuple[CommercialAllyConfig, tuple[OfferLanding, ...]]],
        ],
        refresh_seconds: float = REFRESH_SECONDS,
    ) -> None:
        self._overlay = overlay
        self._configs = configs
        self._resolve = resolve
        self._refresh_seconds = refresh_seconds
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self.failures = 0

    @property
    def overlay(self) -> OfferOverlay:
        return self._overlay

    def count(self) -> int:
        return sum(len(self._overlay.codes(config.funnel_ref)) for config in self._configs())

    async def check(self) -> None:
        """Lee y compara cada binding; actualiza la capa. Levanta el error de la lectura."""

        async with self._lock:
            for config in self._configs():
                _, added = await self._resolve(config)
                self._overlay.replace(config.funnel_ref, added)

    async def refresh(self) -> bool:
        """Lo mismo que ``check`` sin levantar: si falla, la capa queda como estaba."""

        try:
            await self.check()
        except Exception as error:  # la lectura de la base puede fallar de muchas formas
            self.failures += 1
            logger.warning(
                "offer_overlay_refresh_failed failures=%s error_type=%s",
                self.failures,
                type(error).__name__,
            )
            return False
        self.failures = 0
        return True

    async def start(self) -> None:
        await self.refresh()
        self._task = asyncio.create_task(self._loop(), name="offer-overlay-refresh")

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self._refresh_seconds)
            await self.refresh()

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None
