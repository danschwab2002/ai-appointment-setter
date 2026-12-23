"""Audios y archivos que llegan por Slack (automation-expert-voice-v1).

La transcripción la hace este proveedor, registrado en Hermes, y no el de fábrica: cada texto sale marcado con
``MARK``, así el agente y el código saben que fue hablado llegue por donde llegue (también mientras el agente está
contestando). Hermes le muestra a la persona lo transcripto antes de que el agente haga nada.
"""

from __future__ import annotations

import base64
import logging
import os
import re
import subprocess
from collections.abc import Mapping
from pathlib import Path

import httpx

logger = logging.getLogger(__name__)

PROVIDER = "automation-expert-voice"
MARK = "[Audio transcrito]"
URL = "https://openrouter.ai/api/v1/audio/transcriptions"
# El segundo entra solo si el primero falla. Medido el 2026-12-23 con audios MP4/AAC como los de Slack: con ruido
# sin voz turbo inventa «Gracias.» y el primero a veces devuelve vacío y a veces lo mismo;
# microsoft/mai-transcribe-2, el respaldo del bridge, contesta 400 a ese formato.
MODELS = ("openai/whisper-large-v3", "openai/whisper-large-v3-turbo")
# Por debajo de este pico no hay voz, y los dos modelos inventan frases sobre el silencio.
SILENCE_DB = -50.0
_FORMATS = {".ogg": "ogg", ".oga": "ogg", ".opus": "ogg", ".mp3": "mp3", ".mpga": "mp3", ".mpeg": "mp3", ".wav": "wav",
            ".m4a": "m4a", ".mp4": "m4a", ".aac": "aac", ".flac": "flac", ".webm": "webm"}
_PEAK = re.compile(r"max_volume:\s*(-?[\d.]+|-inf) dB")

# submit_template_to_meta no está: su sí lo comprueba template_confirmation.
SENDING_TOOLS = frozenset({"add_chatwoot_label_to_conversation", "add_to_test_group", "reanudar_agente"})
VOICE_CONTEXT = (
    "[Sistema] Este mensaje llegó como audio. Lo que sigue a «[Audio transcrito]» es la transcripción automática, y la "
    "persona ya la vio. Puede tener errores en nombres, números o links: confirmalos antes de usarlos. Si no se "
    "entiende, decilo y pedí que lo repita o lo escriba: no adivines. Un sí dicho por audio no alcanza para mandar "
    "nada ni para algo que mande mensajes: decí qué entendiste y pedí la confirmación por escrito. Si era el sí a un "
    "texto que le mostraste (una plantilla), cerrá tu respuesta con ese texto completo, igual que antes.")
SEND_BLOCKED = (
    "No se hizo: llegó un audio. Decile a la persona qué entendiste y qué vas a hacer, y pedile que lo confirme por "
    "escrito.")
OTHER_FILE_NOTE = (
    "[Sistema] La persona adjuntó un archivo que no es un audio. No lo podés abrir ni leer: decíselo. Una lista de "
    "contactos no va por el chat: se sube en la página.")

_heard = 0


def heard() -> int:
    """Cuántos audios se transcribieron desde que arrancó el proceso."""
    return _heard


def _is_silent(path: str) -> bool:
    try:
        out = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", path, "-vn", "-af", "volumedetect", "-f", "null",
                              "-"], capture_output=True, text=True, timeout=30, check=False).stderr
    except (OSError, subprocess.TimeoutExpired):
        return False
    peak = _PEAK.search(out)
    return peak is not None and float(peak.group(1)) < SILENCE_DB


def transcribe(file_path: str, *, transport: httpx.BaseTransport | None = None) -> dict[str, object]:
    """El texto del audio, marcado. Vacío si no hay voz; con error si no se pudo."""
    global _heard
    _heard += 1
    failed = {"success": False, "transcript": "", "provider": PROVIDER}
    path = Path(file_path)
    audio_format = _FORMATS.get(path.suffix.lower())
    key = os.environ.get("OPENROUTER_API_KEY", "")
    if audio_format is None or not key:
        return {**failed, "error": "unsupported_format" if key else "openrouter_key_missing"}
    if _is_silent(file_path):
        logger.info("automation_expert_voice_silent")
        return {"success": True, "transcript": "", "provider": PROVIDER}
    try:
        data = base64.b64encode(path.read_bytes()).decode("ascii")
    except OSError:
        return {**failed, "error": "audio_not_readable"}
    error = "provider_unavailable"
    for model in MODELS:
        try:
            with httpx.Client(transport=transport, timeout=httpx.Timeout(65.0, connect=5.0)) as client:
                response = client.post(URL, headers={"Authorization": f"Bearer {key}"}, json={
                    "model": model, "input_audio": {"data": data, "format": audio_format}, "language": "es"})
            body = response.json() if response.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            error, body = "provider_transport_error", None
        else:
            error = f"provider_http_{response.status_code}" if response.status_code != 200 else "provider_invalid_body"
        text = body.get("text") if isinstance(body, Mapping) else None
        if isinstance(text, str):
            usage = body.get("usage") if isinstance(body.get("usage"), Mapping) else {}
            # Sin el texto: en el log no queda lo que dijo nadie.
            logger.info("automation_expert_voice_ok model=%s seconds=%s cost=%s", model, usage.get("seconds"),
                        usage.get("cost"))
            text = " ".join(text.split())
            # Vacío es «no hay palabras»: no se le pregunta a otro modelo, que puede inventarlas.
            return {"success": True, "transcript": f"{MARK} {text}" if text else "", "provider": PROVIDER}
        logger.warning("automation_expert_voice_failed model=%s reason=%s", model, error)
    return {**failed, "error": error}


def provider(base: type) -> object:
    """El proveedor, sobre la clase base que trae Hermes (``TranscriptionProvider``)."""

    class AutomationExpertVoice(base):
        name = PROVIDER

        def is_available(self) -> bool:
            return bool(os.environ.get("OPENROUTER_API_KEY"))

        def transcribe(self, file_path: str, **_: object) -> dict[str, object]:
            return transcribe(file_path)

    return AutomationExpertVoice()


def drop_other_files(**kwargs: object) -> dict[str, str] | None:
    """pre_gateway_dispatch: con ``files:read`` Hermes baja cualquier archivo; al modelo solo le llegan los audios."""
    event = kwargs.get("event")
    source = getattr(event, "source", None)
    platform = getattr(source, "platform", None)
    if str(getattr(platform, "value", platform) or "").lower() != "slack":
        return None
    # Fuera del mensaje directo lo descarta automation-expert-read; un rewrite acá le ganaría a ese skip.
    if not str(getattr(source, "chat_id", "") or "").startswith("D"):
        return None
    urls, types = getattr(event, "media_urls", None) or [], getattr(event, "media_types", None) or []
    audio = [index for index, kind in enumerate(types) if str(kind).startswith("audio/")]
    if len(audio) == len(types):
        return None
    urls[:] = [urls[index] for index in audio if index < len(urls)]
    types[:] = [types[index] for index in audio]
    # El texto del evento puede traer el contenido del archivo pegado: se vuelve a lo que la persona escribió.
    raw = getattr(event, "raw_message", None)
    typed = str(raw.get("text") or "").strip() if isinstance(raw, Mapping) else ""
    return {"action": "rewrite", "text": f"{typed}\n\n{OTHER_FILE_NOTE}".strip()}
