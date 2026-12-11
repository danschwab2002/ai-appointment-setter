"""La capa viva de medios por plantilla en el bridge (template-header-media-v1, G1-17 E4).

Solo con ``TEMPLATE_MEDIA_LAYER_ENABLED``. Los medios **publicados** de la bandeja
(``resolve_template_header_media_v1``, la RPC de ``service_role`` de E3) quedan en
memoria, nombre de plantilla -> ``TemplateHeaderMedia``, y los lee
``WhatsAppTemplateConfig.header_media_for`` **despues** del manifiesto: lo que
declara ``[plantillas.imagenes]`` manda siempre (D-c).

Un video de la capa cuenta solo con ``TEMPLATE_VIDEO_HEADER_ENABLED`` (``allow_video``):
sin ese flag, el validador y el envio ven la capa solo con sus imagenes, igual que
ven hoy el manifiesto.

Se refresca cada 60 s (``HeaderMediaLayerRefresher``), en el acto despues de que la
pagina publica o retira un medio, y en cada ``/ready``. Si la lectura falla, la capa
queda como estaba (lo ultimo que se leyo bien) y reintenta a los 60 s: un medio no
desaparece de un envio porque la base tardo una vuelta.

Por nombre y no por idioma: el envio busca el medio por nombre
(``header_media_for(name)``). Si un nombre tiene publicado mas de un idioma, la capa
no usa ninguno (ambiguo) y lo dice en el log; el envio de esa plantilla falla como
hoy sin medio declarado, en vez de mandar el de otro idioma.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
import logging
from types import MappingProxyType
from .approved_templates import TemplateHeaderMedia

__all__ = ["HeaderMediaLayer", "HeaderMediaLayerRefresher", "LayerEntry", "REFRESH_SECONDS", "entries_from_resolve",
           "names_by_format"]

logger = logging.getLogger(__name__)

REFRESH_SECONDS = 60.0
CHECK_PROBLEM = "con_problema"


@dataclass(frozen=True)
class LayerEntry:
    """Un medio publicado: el medio, el id de la fila y el resultado del ultimo recheo."""

    media: TemplateHeaderMedia
    media_id: str
    check_state: str | None = None

    @property
    def has_problem(self) -> bool:
        return self.check_state == CHECK_PROBLEM


def entries_from_resolve(found: object, *, allow_video: bool) -> dict[str, LayerEntry]:
    """Lo que devuelve ``resolve_template_header_media_v1``, como nombre -> medio.

    Una forma que no es la de la RPC levanta ``ValueError`` (la capa queda como estaba).
    Una fila suelta que no sirve (link que Chatwoot reescribiria, tipo desconocido, un
    video sin ``allow_video``) se saltea con su log: no tumba a las demas.
    """
    if not isinstance(found, Mapping) or not isinstance(found.get("media"), list):
        raise ValueError("template_media_resolve_invalid_shape")
    seen: dict[str, list[LayerEntry]] = {}
    for item in found["media"]:
        if not isinstance(item, Mapping):
            raise ValueError("template_media_resolve_invalid_item")
        name, media_id = item.get("plantilla"), item.get("media_id")
        if not isinstance(name, str) or not name or not isinstance(media_id, str):
            raise ValueError("template_media_resolve_invalid_item")
        media_type = item.get("tipo")
        if media_type == "video" and not allow_video:
            logger.info("header_media_layer skip media=%s reason=video_flag_off", media_id)
            continue
        try:
            media = TemplateHeaderMedia(str(media_type), str(item.get("url")))
        except ValueError as error:
            logger.warning("header_media_layer skip media=%s reason=%s", media_id, error)
            continue
        if item.get("formato") not in (None, media.header_format):
            logger.warning("header_media_layer skip media=%s reason=format_mismatch", media_id)
            continue
        check_state = item.get("recheo")
        seen.setdefault(name, []).append(
            LayerEntry(media=media, media_id=media_id,
                       check_state=check_state if isinstance(check_state, str) else None))
    out: dict[str, LayerEntry] = {}
    for name, entries in seen.items():
        if len(entries) != 1:
            logger.warning("header_media_layer skip template=%s reason=several_languages count=%s",
                           name, len(entries))
            continue
        out[name] = entries[0]
    return out


class HeaderMediaLayer:
    """La foto en memoria. ``get(name)`` es lo que lee ``header_media_for``; nunca llama a la base."""

    def __init__(self, entries: Mapping[str, LayerEntry] | None = None) -> None:
        self._entries: Mapping[str, LayerEntry] = MappingProxyType(dict(entries or {}))

    def replace(self, entries: Mapping[str, LayerEntry]) -> None:
        # Una sola asignacion: un lector concurrente ve la foto vieja o la nueva, nunca una mezcla.
        self._entries = MappingProxyType(dict(entries))

    def get(self, template_name: str | None) -> TemplateHeaderMedia | None:
        entry = self._entries.get(template_name) if isinstance(template_name, str) else None
        return entry.media if entry is not None else None

    def entry(self, template_name: str | None) -> LayerEntry | None:
        return self._entries.get(template_name) if isinstance(template_name, str) else None

    def names(self, header_format: str) -> frozenset[str]:
        """Los nombres con un medio de ese formato (``IMAGE`` o ``VIDEO``)."""
        return frozenset(name for name, entry in self._entries.items()
                         if entry.media.header_format == header_format)

    def __len__(self) -> int:
        return len(self._entries)


class HeaderMediaLayerRefresher:
    """Relee los publicados y deja la capa. ``refresh()`` no levanta; ``check()`` si."""

    def __init__(self, *, layer: HeaderMediaLayer,
                 resolve: Callable[[], Awaitable[object]], allow_video: bool,
                 refresh_seconds: float = REFRESH_SECONDS) -> None:
        self._layer = layer
        self._resolve = resolve
        self._allow_video = allow_video
        self._refresh_seconds = refresh_seconds
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self.failures = 0

    @property
    def layer(self) -> HeaderMediaLayer:
        return self._layer

    async def check(self) -> None:
        async with self._lock:
            entries = entries_from_resolve(await self._resolve(), allow_video=self._allow_video)
            self._layer.replace(entries)

    async def refresh(self) -> bool:
        try:
            await self.check()
        except Exception as error:  # noqa: BLE001 - la base o la red pueden fallar de muchas formas
            self.failures += 1
            logger.warning("header_media_layer_refresh_failed failures=%s error_type=%s",
                           self.failures, type(error).__name__)
            return False
        self.failures = 0
        return True

    async def start(self) -> None:
        await self.refresh()
        self._task = asyncio.create_task(self._loop(), name="header-media-layer-refresh")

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


def names_by_format(layer: HeaderMediaLayer | None, manifest_images: Iterable[str]) -> tuple[frozenset[str], frozenset[str]]:
    """(imagenes, videos) que ve el validador: las del manifiesto mas las de la capa que el manifiesto no declara."""
    images = frozenset(manifest_images)
    if layer is None:
        return images, frozenset()
    return images | (layer.names("IMAGE") - images), layer.names("VIDEO") - images

