"""La revision diaria del link de cada medio aprobado (template-header-media-v1, G1-17 E3, D-g).

Una vez por dia (y al arrancar), con ``TEMPLATE_MEDIA_LAYER_ENABLED``, el bridge lee los medios publicados de su
bandeja (``resolve_template_header_media_v1``), **vuelve a bajar cada archivo** con ``header_media_probe`` y
deja el resultado en la base (``record_template_header_media_check_v1``): ``ok`` si bajo y el sha256 es el
aprobado; ``con_problema`` con el motivo en una linea si no.

El recheo **no cambia el estado** del medio ni lo retira: es una marca (``check_state``) que la pagina muestra y
que el freno del masivo va a leer en E4. Cuando el estado cambia (ok -> con_problema o al reves) la base lo
dice (``changed``) y el bridge avisa al canal una sola vez: OPS-006 ``medio_con_problema`` o OPS-005
``medio_volvio_a_bajar``. El log lleva el id y el codigo; nunca el link.

Usa la clave de ``service_role``, como los vetos del masivo.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
import logging
from typing import Any

from .flow_change_api import FlowChangeStore
from .header_media_probe import MediaCheck, probe_media

__all__ = ["NOTICE_PROBLEM", "NOTICE_RECOVERED", "RECHECK_SECONDS", "TemplateMediaRechecker"]

logger = logging.getLogger(__name__)

RECHECK_SECONDS = 24 * 60 * 60
PROBE_TIMEOUT_SECONDS = 60.0
PROBLEM_MAX = 300
NOTICE_PROBLEM = "OPS-006"
NOTICE_RECOVERED = "OPS-005"

Notify = Callable[[str, str, str, str], Awaitable[None]]
"""``notify(event_code, what, key_ref, dedupe_key)``: el aviso al canal (``flow_approval.approval_notice``)."""


def _problem(check: MediaCheck | None, approved_sha: object, error: BaseException | None) -> str | None:
    """El motivo en una linea, o None si el archivo es el aprobado."""
    if error is not None:
        return f"el link no bajo ({type(error).__name__})"[:PROBLEM_MAX]
    assert check is not None
    if not check.ok:
        return (check.problem or "el link no sirve").replace("\n", " ")[:PROBLEM_MAX]
    if check.sha256 != approved_sha:
        return "el archivo del link cambio desde que se aprobo"
    return None


class TemplateMediaRechecker:
    """El lazo diario. ``run_once()`` es lo que corre cada vuelta; las pruebas lo llaman directo."""

    def __init__(self, *, store: FlowChangeStore, instance: Mapping[str, str], inbox_id: int,
                 probe: Callable[[str, str], Awaitable[MediaCheck]] | None = None,
                 notify: Notify | None = None, now: Callable[[], datetime] = lambda: datetime.now(UTC),
                 recheck_seconds: float = RECHECK_SECONDS, probe_timeout: float = PROBE_TIMEOUT_SECONDS) -> None:
        self._store = store
        self._instance = dict(instance)
        self._inbox_id = inbox_id
        self._probe = probe or (lambda url, media_type: probe_media(url, media_type))
        self._notify = notify
        self._now = now
        self._recheck_seconds = recheck_seconds
        self._probe_timeout = probe_timeout
        self._task: asyncio.Task[None] | None = None
        self.failures = 0
        self.last_run: dict[str, int] = {}

    async def run_once(self) -> dict[str, int]:
        """Revisa cada publicado. Devuelve los conteos (``revisados``, ``ok``, ``con_problema``, ``avisos``)."""
        counts = {"revisados": 0, "ok": 0, "con_problema": 0, "avisos": 0}
        found = await self._store._rpc("resolve_template_header_media_v1", {
            "p_instance": self._instance, "p_inbox_id": self._inbox_id})
        media = found.get("media")
        if not isinstance(media, list):
            raise ValueError("template_media_resolve_invalid_shape")
        for item in media:
            if not isinstance(item, Mapping) or not isinstance(item.get("media_id"), str):
                continue
            media_id = item["media_id"]
            check: MediaCheck | None = None
            error: BaseException | None = None
            try:
                check = await asyncio.wait_for(self._probe(str(item.get("url")), str(item.get("tipo"))),
                                               self._probe_timeout)
            except Exception as caught:  # noqa: BLE001 - el log lleva solo el tipo
                error = caught
            problem = _problem(check, item.get("sha256"), error)
            sha = check.sha256 if check is not None and check.sha256 else None
            result = await self._store._rpc("record_template_header_media_check_v1", {
                "p_instance": self._instance, "p_media_id": media_id, "p_sha256": sha, "p_problem": problem})
            counts["revisados"] += 1
            state = result.get("check_state")
            counts["ok" if state == "ok" else "con_problema"] += 1
            logger.info("template_media_recheck media=%s check_state=%s changed=%s", media_id, state,
                        result.get("changed") is True)
            if result.get("changed") is True and self._notify is not None:
                name = str(item.get("plantilla") or "plantilla").lower().replace("_", "-")
                key_ref = f"medio-{name}"[:60].rstrip("-")
                day = self._now().date().isoformat()
                if state == "con_problema":
                    await self._notify(NOTICE_PROBLEM, "medio_con_problema", key_ref, f"{media_id}:{day}:problema")
                else:
                    await self._notify(NOTICE_RECOVERED, "medio_volvio_a_bajar", key_ref, f"{media_id}:{day}:ok")
                counts["avisos"] += 1
        self.last_run = counts
        return counts

    async def refresh(self) -> bool:
        try:
            await self.run_once()
        except Exception as error:  # noqa: BLE001 - la base o la red pueden fallar de muchas formas
            self.failures += 1
            logger.warning("template_media_recheck_failed failures=%s error_type=%s", self.failures,
                           type(error).__name__)
            return False
        self.failures = 0
        return True

    async def start(self) -> None:
        # La primera vuelta no frena el arranque: corre en el lazo.
        self._task = asyncio.create_task(self._loop(), name="template-media-recheck")

    async def _loop(self) -> None:
        while True:
            await self.refresh()
            await asyncio.sleep(self._recheck_seconds)

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None
