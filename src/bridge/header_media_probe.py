"""La revision del medio del encabezado de una plantilla: imagen o video (G1-17, E1).

Mapa: ``OS/productos/soporte-infoproductores/coordinacion/etapa-1/mapa-g1-17-multimedia-en-plantillas.md``,
§2.4. Meta baja el archivo del link **en cada mensaje** (Chatwoot 4.13 le pasa ``{media_url, media_type}``,
``approved_templates.TemplateHeaderMedia``), asi que el link se revisa antes de mandar: que baje, que sea
del tipo que Meta acepta, que no pase su tope y, adentro del archivo, que el contenido sea el que dice.

* **Imagen:** servida como ``image/png`` o ``image/jpeg``, hasta 5 MB. Adentro: un PNG de 8 bits RGB o RGBA,
  o un JPEG de 8 bits y 3 componentes (lo que Meta acepta para un medio de WhatsApp; paleta, grises, CMYK o
  16 bits no). Aviso blando desde 300 KB (``bulk_send_page``, el 29/11).
* **Video:** servido como ``video/mp4``, hasta 16 MB. Adentro: un MP4 (caja ``ftyp``) cuyo indice (``moov``)
  tiene una pista de video H.264 (``avc1``/``avc3``) y, si tiene audio, AAC (``mp4a`` con AAC). Otro codec
  sale con ``131053`` en cada mensaje. Aviso blando desde 8 MB (decision D-e del mapa).
* **El link del video** tiene que tener la forma estrecha de ``TemplateHeaderMedia`` (la que Chatwoot no
  reescribe). El de la imagen sigue como hasta hoy: https y sin espacios (ver ``probe_media``).

Sin dependencias nuevas: el PNG y el JPEG se leen por sus cabeceras y el MP4 recorriendo cajas (cuatro bytes
de largo y cuatro de tipo). Las funciones de bytes son puras; ``probe_media`` baja el link con ``httpx``
(hasta el tope + 1 byte, siguiendo redirecciones como la revision de imagen de siempre) y las llama.

Nada de esto manda un mensaje ni guarda el archivo: devuelve un ``MediaCheck`` con el problema en castellano.
"""

from __future__ import annotations

import hashlib
import re
import struct
from dataclasses import dataclass

import httpx

from .approved_templates import TemplateHeaderMedia

__all__ = [
    "IMAGE_LIGHT_BYTES",
    "IMAGE_MAX_BYTES",
    "IMAGE_TYPES",
    "VIDEO_LIGHT_BYTES",
    "VIDEO_MAX_BYTES",
    "VIDEO_TYPES",
    "MediaCheck",
    "Mp4Tracks",
    "check_media_bytes",
    "download_bytes_estimate",
    "fetch_media",
    "inspect_image",
    "inspect_mp4",
    "probe_media",
]

IMAGE_TYPES = ("image/png", "image/jpeg")
VIDEO_TYPES = ("video/mp4",)
# Los topes de Meta para el medio de una plantilla (en MiB, como la revision de imagen de siempre).
IMAGE_MAX_BYTES = 5 * 1024 * 1024
VIDEO_MAX_BYTES = 16 * 1024 * 1024
# Desde aca, el aviso blando: no frena, dice que conviene uno mas liviano (D-e).
IMAGE_LIGHT_BYTES = 300 * 1024
VIDEO_LIGHT_BYTES = 8 * 1024 * 1024

_MAX = {"image": IMAGE_MAX_BYTES, "video": VIDEO_MAX_BYTES}
_LIGHT = {"image": IMAGE_LIGHT_BYTES, "video": VIDEO_LIGHT_BYTES}
_TYPES = {"image": IMAGE_TYPES, "video": VIDEO_TYPES}
_MAX_TEXT = {"image": "5 MB", "video": "16 MB"}
_TYPES_TEXT = {"image": "png o jpeg", "video": "video/mp4"}
_WORD = {"image": "la imagen", "video": "el video"}

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Los tipos de color de un PNG: 2 RGB, 6 RGBA (los que acepta Meta); 0 grises, 3 paleta, 4 grises con alfa.
_PNG_COLOR = {0: "en escala de grises", 2: "RGB", 3: "en paleta", 4: "en escala de grises", 6: "RGBA"}
# Los marcadores SOF de un JPEG (todos los SOFn menos DHT C4, JPG C8 y DAC CC).
_JPEG_SOF = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
# Las cajas de un MP4 que contienen otras cajas, en el camino hasta ``stsd``.
_MP4_CONTAINERS = frozenset({b"moov", b"trak", b"mdia", b"minf", b"stbl"})
_H264 = frozenset({"avc1", "avc3"})
# El ``objectTypeIndication`` del ``esds`` de una pista ``mp4a``: 0x40 MPEG-4 Audio (AAC), 0x66-0x68 MPEG-2 AAC.
_AAC_OBJECT_TYPES = frozenset({0x40, 0x66, 0x67, 0x68})
_CODEC_TEXT = {"avc1": "H.264", "avc3": "H.264", "hvc1": "H.265 (HEVC)", "hev1": "H.265 (HEVC)",
               "vp09": "VP9", "av01": "AV1", "mp4v": "MPEG-4 parte 2", "mp4a": "AAC", "ac-3": "AC-3",
               "ec-3": "E-AC-3", "Opus": "Opus", ".mp3": "MP3"}


@dataclass(frozen=True)
class MediaCheck:
    """Lo que se sabe del medio del encabezado: ``problem`` en castellano si no sirve.

    ``size`` son los bytes que bajaron (hasta el tope + 1); ``sha256``, la huella del archivo entero cuando
    bajo entero y sirve. ``video_codec``/``audio_codec`` solo para un video (``audio_codec`` None = sin
    pista de audio).
    """

    ok: bool
    size: int | None = None
    content_type: str | None = None
    problem: str | None = None
    media_type: str = "image"
    sha256: str | None = None
    video_codec: str | None = None
    audio_codec: str | None = None

    @property
    def heavy(self) -> bool:
        """Pasa el aviso blando (300 KB una imagen, 8 MB un video)."""
        return (self.size or 0) > _LIGHT.get(self.media_type, IMAGE_LIGHT_BYTES)

    @property
    def codecs_text(self) -> str | None:
        """«H.264 + AAC» o «H.264, sin audio» para un video que sirve."""
        if self.media_type != "video" or self.video_codec is None:
            return None
        video = _CODEC_TEXT.get(self.video_codec, self.video_codec)
        if self.audio_codec is None:
            return f"{video}, sin audio"
        return f"{video} + {_CODEC_TEXT.get(self.audio_codec, self.audio_codec)}"


@dataclass(frozen=True)
class Mp4Tracks:
    """Lo que dice el indice (``moov``) de un MP4: el codec de cada pista de video y de audio.

    ``audio_object_types``: el ``objectTypeIndication`` del ``esds`` de cada pista ``mp4a`` (None si no se
    pudo leer). ``problem`` si el archivo no es un MP4 legible.
    """

    video: tuple[str, ...] = ()
    audio: tuple[str, ...] = ()
    audio_object_types: tuple[int | None, ...] = ()
    problem: str | None = None


# ---------------------------------------------------------------------------
# Imagen.
# ---------------------------------------------------------------------------

def inspect_image(content_type: str, data: bytes) -> str | None:
    """El problema del contenido de una imagen, o None si es un PNG o JPEG que Meta acepta.

    ``content_type`` es el que sirvio el link (``image/png`` o ``image/jpeg``): el contenido tiene que ser
    ese. Solo mira las cabeceras: alcanza con el principio del archivo.
    """
    if content_type == "image/png":
        return _inspect_png(data)
    if content_type == "image/jpeg":
        return _inspect_jpeg(data)
    return f"es {content_type or 'de un tipo desconocido'}: Meta acepta png o jpeg"


def _inspect_png(data: bytes) -> str | None:
    if not data.startswith(_PNG_SIGNATURE) or len(data) < 29 or data[12:16] != b"IHDR":
        return "dice ser png pero el archivo no es un PNG"
    depth, color = data[24], data[25]
    if color not in (2, 6):
        return f"es un PNG {_PNG_COLOR.get(color, 'de un tipo de color raro')}: Meta acepta PNG RGB o RGBA"
    if depth != 8:
        return f"es un PNG de {depth} bits: Meta acepta 8 bits"
    return None


def _inspect_jpeg(data: bytes) -> str | None:
    if not data.startswith(b"\xff\xd8"):
        return "dice ser jpeg pero el archivo no es un JPEG"
    offset = 2
    while offset + 4 <= len(data):
        if data[offset] != 0xFF:
            return "el JPEG no se puede leer"
        marker = data[offset + 1]
        if marker == 0xFF:  # relleno entre segmentos
            offset += 1
            continue
        if marker in (0x01, *range(0xD0, 0xD8)):  # sin largo
            offset += 2
            continue
        (length,) = struct.unpack(">H", data[offset + 2:offset + 4])
        if marker in _JPEG_SOF:
            frame = data[offset + 4:offset + 2 + length]
            if len(frame) < 6:
                return "el JPEG no se puede leer"
            precision, components = frame[0], frame[5]
            if precision != 8:
                return f"es un JPEG de {precision} bits: Meta acepta 8 bits"
            if components != 3:
                kind = "en escala de grises" if components == 1 else (
                    "CMYK" if components == 4 else f"de {components} componentes")
                return f"es un JPEG {kind}: Meta acepta JPEG a color (RGB)"
            return None
        if marker == 0xDA or length < 2:  # empieza la imagen sin haber dicho como es
            break
        offset += 2 + length
    return "el JPEG no se puede leer"


# ---------------------------------------------------------------------------
# Video.
# ---------------------------------------------------------------------------

def _boxes(data: bytes, start: int, end: int):
    """Las cajas entre ``start`` y ``end``: (tipo, inicio del contenido, fin). Corta en la primera que no
    entra entera (un archivo cortado: lo que sigue no se lee)."""
    offset = start
    while offset + 8 <= end:
        size, kind = struct.unpack(">I4s", data[offset:offset + 8])
        header = 8
        if size == 1:
            if offset + 16 > end:
                return
            (size,) = struct.unpack(">Q", data[offset + 8:offset + 16])
            header = 16
        elif size == 0:
            size = end - offset
        if size < header:
            return
        yield kind, offset + header, min(offset + size, end), offset + size <= end
        offset += size


def _find(data: bytes, start: int, end: int, kind: bytes) -> tuple[int, int] | None:
    for found, body, stop, whole in _boxes(data, start, end):
        if found == kind and whole:
            return body, stop
    return None


def _esds_object_type(data: bytes, start: int, end: int) -> int | None:
    """El ``objectTypeIndication`` del ``DecoderConfigDescriptor`` (tag 4) del ``esds`` de una pista ``mp4a``."""
    found = _find(data, start, end, b"esds")
    if found is None:
        return None
    body, stop = found
    offset = body + 4  # version y flags

    def descriptor(at: int) -> tuple[int, int, int] | None:
        if at >= stop:
            return None
        tag, at, length = data[at], at + 1, 0
        for _ in range(4):
            if at >= stop:
                return None
            byte = data[at]
            at += 1
            length = (length << 7) | (byte & 0x7F)
            if not byte & 0x80:
                break
        return tag, at, length

    found_es = descriptor(offset)
    if found_es is None or found_es[0] != 0x03:
        return None
    _, at, _ = found_es
    if at + 3 > stop:
        return None
    flags = data[at + 2]
    at += 3
    if flags & 0x80:  # streamDependenceFlag
        at += 2
    if flags & 0x40 and at < stop:  # URL_Flag
        at += 1 + data[at]
    if flags & 0x20:  # OCRstreamFlag
        at += 2
    config = descriptor(at)
    if config is None or config[0] != 0x04 or config[1] >= stop:
        return None
    return data[config[1]]


def inspect_mp4(data: bytes) -> Mp4Tracks:
    """Las pistas de un MP4 por su indice (``moov``), recorriendo cajas. Alcanza con el principio del archivo
    si el indice va adelante (``faststart``); si va al final, hace falta el archivo entero."""
    first = next(_boxes(data, 0, len(data)), None)
    if first is None or first[0] != b"ftyp":
        return Mp4Tracks(problem="dice ser video/mp4 pero el archivo no es un MP4")
    moov = _find(data, 0, len(data), b"moov")
    if moov is None:
        return Mp4Tracks(problem="no se encontró el índice del video (la caja moov)")
    video: list[str] = []
    audio: list[str] = []
    object_types: list[int | None] = []
    for kind, body, stop, whole in _boxes(data, *moov):
        if kind != b"trak" or not whole:
            continue
        mdia = _find(data, body, stop, b"mdia")
        if mdia is None:
            continue
        hdlr = _find(data, *mdia, b"hdlr")
        handler = data[hdlr[0] + 8:hdlr[0] + 12] if hdlr is not None and hdlr[1] - hdlr[0] >= 12 else b""
        minf = _find(data, *mdia, b"minf")
        stbl = _find(data, *minf, b"stbl") if minf is not None else None
        stsd = _find(data, *stbl, b"stsd") if stbl is not None else None
        if stsd is None or stsd[1] - stsd[0] < 16:
            continue
        entry_start = stsd[0] + 8  # version, flags y la cantidad de entradas
        entry = next(_boxes(data, entry_start, stsd[1]), None)
        if entry is None:
            continue
        codec = entry[0].decode("latin-1")
        if handler == b"vide":
            video.append(codec)
        elif handler == b"soun":
            audio.append(codec)
            # mp4a: 28 bytes de la entrada de audio (v0) antes de sus cajas hijas.
            object_types.append(_esds_object_type(data, entry[1] + 28, entry[2]) if codec == "mp4a" else None)
    return Mp4Tracks(video=tuple(video), audio=tuple(audio), audio_object_types=tuple(object_types))


def _video_problem(tracks: Mp4Tracks) -> str | None:
    if tracks.problem is not None:
        return tracks.problem
    if not tracks.video:
        return "el MP4 no tiene una pista de video"
    if len(tracks.video) > 1:
        return "el MP4 tiene más de una pista de video"
    if tracks.video[0] not in _H264:
        return (f"el video es {_CODEC_TEXT.get(tracks.video[0], tracks.video[0])}: Meta acepta H.264 "
                "(con otro códec cada mensaje falla con 131053)")
    if len(tracks.audio) > 1:
        return "el MP4 tiene más de una pista de audio"
    for codec, object_type in zip(tracks.audio, tracks.audio_object_types, strict=True):
        if codec != "mp4a" or (object_type is not None and object_type not in _AAC_OBJECT_TYPES):
            name = _CODEC_TEXT.get(codec, codec) if codec != "mp4a" else "MPEG en mp4a (no AAC)"
            return f"el audio es {name}: Meta acepta AAC o sin audio (con otro, cada mensaje falla con 131053)"
    return None


# ---------------------------------------------------------------------------
# La revision entera.
# ---------------------------------------------------------------------------

def check_media_bytes(media_type: str, content_type: str | None, data: bytes, *,
                      truncated: bool = False) -> MediaCheck:
    """La revision de lo que bajo del link (puro). ``truncated``: se corto la bajada al pasar el tope.

    Para una imagen, el orden de los chequeos es el de la revision de siempre (tipo, despues peso) y
    despues el contenido.
    """
    if media_type not in _MAX:
        raise ValueError("header_media_type_invalid")
    kind = (content_type or "").split(";", 1)[0].strip().lower()
    size = len(data)
    if kind not in _TYPES[media_type]:
        return MediaCheck(False, size=size, content_type=kind or None, media_type=media_type,
                          problem=f"es {kind or 'de un tipo desconocido'}: Meta acepta {_TYPES_TEXT[media_type]}")
    if truncated or size > _MAX[media_type]:
        return MediaCheck(False, size=size, content_type=kind, media_type=media_type,
                          problem=f"pesa más de {_MAX_TEXT[media_type]}")
    if size == 0:
        return MediaCheck(False, size=0, content_type=kind, media_type=media_type, problem="el archivo está vacío")
    if media_type == "image":
        problem = inspect_image(kind, data)
        if problem is not None:
            return MediaCheck(False, size=size, content_type=kind, media_type=media_type, problem=problem)
        return MediaCheck(True, size=size, content_type=kind, media_type=media_type,
                          sha256=hashlib.sha256(data).hexdigest())
    tracks = inspect_mp4(data)
    problem = _video_problem(tracks)
    video_codec = tracks.video[0] if tracks.video else None
    audio_codec = tracks.audio[0] if tracks.audio else None
    if problem is not None:
        return MediaCheck(False, size=size, content_type=kind, media_type=media_type, problem=problem,
                          video_codec=video_codec, audio_codec=audio_codec)
    return MediaCheck(True, size=size, content_type=kind, media_type=media_type,
                      sha256=hashlib.sha256(data).hexdigest(), video_codec=video_codec, audio_codec=audio_codec)


def _link_problem(url: str, media_type: str) -> str | None:
    word = _WORD[media_type]
    if not re.fullmatch(r"https://\S+", url or ""):
        return f"{word} tiene que ir con https://"
    if media_type == "video":
        try:
            TemplateHeaderMedia("video", url)
        except ValueError:
            return ("el link del video tiene caracteres que Chatwoot cambia al mandarlo (un espacio, un %, "
                    "una mayúscula en el dominio…): subilo con un nombre sin espacios ni acentos")
    return None


async def probe_media(url: str, media_type: str, *, transport: httpx.AsyncBaseTransport | None = None,
                      timeout: float = 30.0) -> MediaCheck:
    """Baja el link (hasta el tope + 1 byte) y lo revisa con ``check_media_bytes``.

    El link de una imagen se revisa como siempre (https y sin espacios: el resultado para una imagen que
    hoy pasa la revision del masivo y es un PNG o JPEG valido es el mismo). El de un video tiene que tener
    ademas la forma estrecha de ``TemplateHeaderMedia``.
    """
    checked, _ = await fetch_media(url, media_type, transport=transport, timeout=timeout)
    return checked


async def fetch_media(url: str, media_type: str, *, transport: httpx.AsyncBaseTransport | None = None,
                      timeout: float = 30.0) -> tuple[MediaCheck, bytes | None]:
    """Lo mismo que ``probe_media``, y ademas el archivo: los bytes solo si sirve (G1-17 E5).

    Lo usa la subida a Meta de una plantilla nueva con medio: el archivo que se sube es el que se acaba de
    bajar y revisar, con su sha256, nunca uno guardado.
    """
    if media_type not in _MAX:
        raise ValueError("header_media_type_invalid")
    problem = _link_problem(url, media_type)
    if problem is not None:
        return MediaCheck(False, problem=problem, media_type=media_type), None
    limit = _MAX[media_type]
    chunks: list[bytes] = []
    size = 0
    truncated = False
    try:
        async with httpx.AsyncClient(transport=transport, timeout=timeout, follow_redirects=True) as client:
            async with client.stream("GET", url, headers={"User-Agent": "header-media-probe/1"}) as response:
                if response.status_code != 200:
                    return MediaCheck(False, problem=f"no se pudo bajar (HTTP {response.status_code})",
                                      media_type=media_type), None
                content_type = response.headers.get("content-type")
                kind = (content_type or "").split(";", 1)[0].strip().lower()
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if kind in _TYPES[media_type]:
                        chunks.append(chunk)
                    if size > limit:
                        truncated = True
                        break
    except httpx.HTTPError as error:
        return MediaCheck(False, problem=f"no se pudo bajar ({type(error).__name__})", media_type=media_type), None
    data = b"".join(chunks)
    if kind not in _TYPES[media_type]:
        # Lo que bajo no se guarda (no es del tipo): el peso es el que se conto.
        return MediaCheck(False, size=size, content_type=kind or None, media_type=media_type,
                          problem=f"es {kind or 'de un tipo desconocido'}: Meta acepta {_TYPES_TEXT[media_type]}"), None
    checked = check_media_bytes(media_type, kind, data, truncated=truncated)
    return checked, (data if checked.ok else None)


def download_bytes_estimate(size: int | None, people: int | None) -> int | None:
    """Lo que Meta va a bajar del link en un masivo: el peso por persona (lo baja en cada mensaje)."""
    if not size or not people or people < 0:
        return None
    return size * people
