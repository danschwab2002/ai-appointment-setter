"""La revision del medio del encabezado (G1-17, E1): ``header_media_probe``.

Dato real (``tests/fixtures/header_media/ORIGEN.json``): la cabecera del video que salio el 2026-12-10 a las
compradoras de ATT1 (``att1-vouch-nina-15mb.mp4``, 15.062.393 bytes, H.264 High + AAC LC, por un link de
GHL) y las de las dos imagenes de los masivos de Maribel (el PNG de 1,9 MB del 22/11 y el JPEG de 82 KB del
29/11). Para probar la bajada entera, la cabecera real se rellena con ceros hasta el peso real: el validador
solo lee las cajas y las cabeceras, que son las reales.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import httpx
import pytest

from bridge import header_media_probe as hm

FIXTURES = Path(__file__).parent / "fixtures" / "header_media"
ORIGIN = json.loads((FIXTURES / "ORIGEN.json").read_text(encoding="utf-8"))
MP4_HEAD = (FIXTURES / "att1_vouch_nina_mp4_head_20261210.bin").read_bytes()
MP4_SIZE = ORIGIN["att1_vouch_nina_mp4_head_20261210.bin"]["bytes_del_archivo"]
MP4_LINK = ORIGIN["att1_vouch_nina_mp4_head_20261210.bin"]["link"]
JPEG_HEAD = (FIXTURES / "imagen_en_vivo_800_q70_jpg_head_20261129.bin").read_bytes()
JPEG_SIZE = ORIGIN["imagen_en_vivo_800_q70_jpg_head_20261129.bin"]["bytes_del_archivo"]
PNG_HEAD = (FIXTURES / "plantilla_en_vivo_encabezado_png_head_20261122.bin").read_bytes()
PNG_SIZE = ORIGIN["plantilla_en_vivo_encabezado_png_head_20261122.bin"]["bytes_del_archivo"]
HEVC = (FIXTURES / "hevc_sin_audio_1s_sintetico_20261210.mp4").read_bytes()
H264_MUTE = (FIXTURES / "h264_sin_audio_1s_sintetico_20261210.mp4").read_bytes()
H264_MP3 = (FIXTURES / "h264_mp3_1s_sintetico_20261210.mp4").read_bytes()


def _pad(head: bytes, size: int) -> bytes:
    return head + bytes(size - len(head))


def _probe(url: str, media_type: str, responses: dict[str, httpx.Response]) -> hm.MediaCheck:
    def handler(request: httpx.Request) -> httpx.Response:
        return responses.get(request.url.path, httpx.Response(404))

    return asyncio.run(hm.probe_media(url, media_type, transport=httpx.MockTransport(handler)))


# --- el video real del 10/12 ----------------------------------------------------------------------

def test_the_real_mp4_head_is_the_one_captured() -> None:
    captured = ORIGIN["att1_vouch_nina_mp4_head_20261210.bin"]
    assert len(MP4_HEAD) == 77_294
    assert MP4_HEAD[4:8] == b"ftyp" and MP4_HEAD[36:40] == b"moov"
    assert [s["codec_tag_string"] for s in captured["ffprobe_20261210"]["streams"]] == ["avc1", "mp4a"]


def test_the_real_video_reads_as_h264_and_aac_like_ffprobe() -> None:
    tracks = hm.inspect_mp4(MP4_HEAD)
    assert tracks == hm.Mp4Tracks(video=("avc1",), audio=("mp4a",), audio_object_types=(0x40,))


def test_the_real_video_served_by_its_real_link_passes() -> None:
    url_path = "/" + MP4_LINK.split("/", 3)[3]
    checked = _probe(MP4_LINK, "video", {url_path: httpx.Response(
        200, headers={"content-type": "video/mp4"}, content=_pad(MP4_HEAD, MP4_SIZE))})
    assert checked.ok, checked.problem
    assert (checked.size, checked.content_type, checked.video_codec, checked.audio_codec) == (
        15_062_393, "video/mp4", "avc1", "mp4a")
    assert checked.codecs_text == "H.264 + AAC"
    assert checked.heavy  # 14,4 MB: pasa el aviso blando de 8 MB, no frena
    assert re.fullmatch(r"[0-9a-f]{64}", checked.sha256 or "")


def test_the_real_link_has_the_shape_chatwoot_leaves_untouched() -> None:
    assert hm._link_problem(MP4_LINK, "video") is None


# --- lo que tiene que fallar en un video -----------------------------------------------------------

def test_a_hevc_video_fails_with_131053_in_the_text() -> None:
    checked = hm.check_media_bytes("video", "video/mp4", HEVC)
    assert not checked.ok and "H.265 (HEVC)" in (checked.problem or "") and "131053" in (checked.problem or "")


def test_mp3_audio_inside_mp4a_fails() -> None:
    assert hm.inspect_mp4(H264_MP3).audio_object_types == (0x6B,)
    checked = hm.check_media_bytes("video", "video/mp4", H264_MP3)
    assert not checked.ok and "no AAC" in (checked.problem or "")


def test_a_video_without_audio_passes() -> None:
    checked = hm.check_media_bytes("video", "video/mp4", H264_MUTE)
    assert checked.ok and checked.codecs_text == "H.264, sin audio"


def test_sixteen_megabytes_pass_and_one_more_byte_does_not() -> None:
    assert hm.check_media_bytes("video", "video/mp4", _pad(MP4_HEAD, hm.VIDEO_MAX_BYTES)).ok
    over = _probe("https://cdn.example.org/v.mp4", "video", {"/v.mp4": httpx.Response(
        200, headers={"content-type": "video/mp4"}, content=_pad(MP4_HEAD, hm.VIDEO_MAX_BYTES + 1))})
    assert not over.ok and over.problem == "pesa más de 16 MB" and over.size == hm.VIDEO_MAX_BYTES + 1


def test_not_an_mp4_or_without_index_fails() -> None:
    assert "no es un MP4" in (hm.check_media_bytes("video", "video/mp4", b"<html>drive</html>").problem or "")
    no_moov = MP4_HEAD[:32]  # solo ftyp
    assert "moov" in (hm.check_media_bytes("video", "video/mp4", no_moov).problem or "")


def test_a_drive_or_html_link_fails_on_the_type() -> None:
    checked = _probe("https://drive.example.org/v", "video", {"/v": httpx.Response(
        200, headers={"content-type": "text/html; charset=utf-8"}, content=b"<html></html>")})
    assert not checked.ok and checked.problem == "es text/html: Meta acepta video/mp4"


def test_a_video_link_chatwoot_would_rewrite_fails_before_downloading() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, headers={"content-type": "video/mp4"}, content=MP4_HEAD)

    for url in ("https://cdn.example.org/mi%20video.mp4", "https://CDN.example.org/v.mp4",
                "https://cdn.example.org/v.mp4#t=1"):
        checked = asyncio.run(hm.probe_media(url, "video", transport=httpx.MockTransport(handler)))
        assert not checked.ok and "Chatwoot cambia" in (checked.problem or ""), url
    assert calls == []
    assert "https://" in (_probe("http://cdn.example.org/v.mp4", "video", {}).problem or "")


# --- imagen ---------------------------------------------------------------------------------------

def test_the_real_images_of_maribel_pass() -> None:
    assert hm.inspect_image("image/jpeg", JPEG_HEAD) is None
    assert hm.inspect_image("image/png", PNG_HEAD) is None
    png = hm.check_media_bytes("image", "image/png", _pad(PNG_HEAD, PNG_SIZE))
    assert png.ok and png.heavy and png.size == 1_915_071
    jpeg = hm.check_media_bytes("image", "image/jpeg", _pad(JPEG_HEAD, JPEG_SIZE))
    assert jpeg.ok and not jpeg.heavy


def test_a_palette_png_fails() -> None:
    palette = PNG_HEAD[:25] + bytes([3]) + PNG_HEAD[26:]  # el tipo de color del IHDR real, cambiado a paleta
    assert "en paleta" in (hm.inspect_image("image/png", palette) or "")
    grey = PNG_HEAD[:25] + bytes([0]) + PNG_HEAD[26:]
    assert "escala de grises" in (hm.inspect_image("image/png", grey) or "")
    sixteen = PNG_HEAD[:24] + bytes([16]) + PNG_HEAD[25:]
    assert "16 bits" in (hm.inspect_image("image/png", sixteen) or "")


def test_a_cmyk_or_grey_jpeg_fails() -> None:
    components_at = 156 + 4 + 5  # SOF0 en el byte 156 del JPEG real; los componentes, 5 bytes despues del largo
    assert JPEG_HEAD[components_at] == 3
    cmyk = JPEG_HEAD[:components_at] + bytes([4]) + JPEG_HEAD[components_at + 1:]
    assert "CMYK" in (hm.inspect_image("image/jpeg", cmyk) or "")
    grey = JPEG_HEAD[:components_at] + bytes([1]) + JPEG_HEAD[components_at + 1:]
    assert "escala de grises" in (hm.inspect_image("image/jpeg", grey) or "")


def test_webp_and_a_png_that_is_not_a_png_fail() -> None:
    webp = hm.check_media_bytes("image", "image/webp", b"RIFF\x00\x00\x00\x00WEBPVP8 ")
    assert webp.problem == "es image/webp: Meta acepta png o jpeg"
    assert "no es un PNG" in (hm.check_media_bytes("image", "image/png", JPEG_HEAD).problem or "")


def test_the_media_type_is_closed() -> None:
    with pytest.raises(ValueError):
        hm.check_media_bytes("document", "application/pdf", b"%PDF")
    with pytest.raises(ValueError):
        asyncio.run(hm.probe_media("https://cdn.example.org/a.pdf", "document"))


# --- la revision de imagen de siempre: mismo resultado ------------------------------------------

async def _probe_image_today(url: str, *, transport: httpx.AsyncBaseTransport) -> tuple:
    """``bulk_send_page.probe_image`` tal como estaba en ``origin/main`` 6764f63f (v1.51.0), copiada para
    comparar: devuelve (ok, size, content_type, problem)."""
    if not re.fullmatch(r"https://\S+", url or ""):
        return (False, None, None, "la imagen tiene que ir con https://")
    try:
        async with httpx.AsyncClient(transport=transport, timeout=15.0, follow_redirects=True) as client:
            async with client.stream("GET", url, headers={"User-Agent": "bulk-send-page/1"}) as response:
                if response.status_code != 200:
                    return (False, None, None, f"no se pudo bajar (HTTP {response.status_code})")
                kind = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > 5 * 1024 * 1024:
                        break
    except httpx.HTTPError as error:
        return (False, None, None, f"no se pudo bajar ({type(error).__name__})")
    if kind not in ("image/png", "image/jpeg"):
        return (False, size, kind or None, f"es {kind or 'de un tipo desconocido'}: Meta acepta png o jpeg")
    if size > 5 * 1024 * 1024:
        return (False, size, kind, "pesa más de 5 MB")
    return (True, size, kind, None)


def test_for_an_image_the_result_is_the_one_of_the_bulk_page_until_today() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/png-real":
            return httpx.Response(200, headers={"content-type": "image/png"}, content=_pad(PNG_HEAD, PNG_SIZE))
        if path == "/jpg-real":
            return httpx.Response(200, headers={"content-type": "image/jpeg; charset=binary"},
                                  content=_pad(JPEG_HEAD, JPEG_SIZE))
        if path == "/jpg-5mb":
            return httpx.Response(200, headers={"content-type": "image/jpeg"},
                                  content=_pad(JPEG_HEAD, 5 * 1024 * 1024))
        if path == "/jpg-5mb-mas-1":
            return httpx.Response(200, headers={"content-type": "image/jpeg"},
                                  content=_pad(JPEG_HEAD, 5 * 1024 * 1024 + 1))
        if path == "/gif":
            return httpx.Response(200, headers={"content-type": "image/gif"}, content=b"GIF89a")
        if path == "/webp":
            return httpx.Response(200, headers={"content-type": "image/webp"}, content=b"RIFF")
        if path == "/sin-tipo":
            return httpx.Response(200, content=b"x")
        if path == "/redirige":
            return httpx.Response(302, headers={"location": "https://cdn.example.org/png-real"})
        if path == "/caido":
            raise httpx.ConnectError("caido")
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    urls = [f"https://cdn.example.org/{p}" for p in (
        "png-real", "jpg-real", "jpg-5mb", "jpg-5mb-mas-1", "gif", "webp", "sin-tipo", "redirige", "caido", "no")]
    urls += ["http://cdn.example.org/png-real", "https://cdn.example.org/con espacio", ""]
    for url in urls:
        today = asyncio.run(_probe_image_today(url, transport=transport))
        new = asyncio.run(hm.probe_media(url, "image", transport=transport, timeout=15.0))
        assert (new.ok, new.size, new.content_type, new.problem) == today, url


def test_the_download_estimate_is_weight_times_people() -> None:
    assert hm.download_bytes_estimate(15_062_393, 80) == 1_204_991_440
    assert hm.download_bytes_estimate(None, 80) is None
    assert hm.download_bytes_estimate(82_270, 0) is None
