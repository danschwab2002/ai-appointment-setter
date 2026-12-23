"""Audios por Slack en el Automation Expert (docs/contracts/automation-expert-voice-v1.md).

Las respuestas de OpenRouter son reales (tests/fixtures/openrouter_audio_transcriptions_m4a_20261223.json). Que
Hermes use el proveedor y los hooks se probó con la imagen real; acá va lo que decide el código del plugin.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import httpx
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "profiles" / "automation-expert"
FIXTURE = ROOT / "tests" / "fixtures" / "openrouter_audio_transcriptions_m4a_20261223.json"


def _plugin():
    spec = importlib.util.spec_from_file_location(
        "ae_voice_plugin", PROFILE / "plugins" / "automation-expert-change" / "__init__.py",
        submodule_search_locations=[str(PROFILE / "plugins" / "automation-expert-change")])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


PLUGIN = _plugin()
voice = sys.modules[f"{PLUGIN.__name__}.voice_notes"]
confirmation = sys.modules[f"{PLUGIN.__name__}.template_confirmation"]


def _real(audio: str, model: str) -> httpx.Response:
    for item in json.loads(FIXTURE.read_text(encoding="utf-8"))["respuestas"]:
        if item["audio"] == audio and item["model"] == model:
            return httpx.Response(item["status"], json=item["body"])
    raise AssertionError((audio, model))


def _transport(*answers: object) -> tuple[httpx.MockTransport, list[dict]]:
    seen: list[dict] = []
    queue = list(answers)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return httpx.MockTransport(handler), seen


@pytest.fixture()
def audio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("OPENROUTER_API_KEY", "clave-de-prueba")
    monkeypatch.setattr(voice, "_is_silent", lambda path: False)
    path = tmp_path / "audio_1.m4a"
    path.write_bytes(b"audio")
    return str(path)


def test_lo_transcripto_sale_marcado(audio: str) -> None:
    transport, seen = _transport(_real("si.m4a", "openai/whisper-large-v3"))
    out = voice.transcribe(audio, transport=transport)
    assert out["success"] is True
    assert out["transcript"] == "[Audio transcrito] Sí, dale, mándala."
    assert seen[0]["language"] == "es"
    assert seen[0]["input_audio"]["format"] == "m4a"


def test_un_texto_vacio_no_se_le_pregunta_a_otro_modelo(audio: str) -> None:
    transport, seen = _transport(httpx.Response(200, json={"text": "  "}))
    out = voice.transcribe(audio, transport=transport)
    assert out == {"success": True, "transcript": "", "provider": voice.PROVIDER}
    assert len(seen) == 1


def test_si_el_primero_falla_prueba_el_segundo(audio: str) -> None:
    transport, seen = _transport(httpx.ConnectError("caido"), _real("si.m4a", "openai/whisper-large-v3"))
    assert voice.transcribe(audio, transport=transport)["success"] is True
    assert [body["model"] for body in seen] == list(voice.MODELS)


@pytest.mark.parametrize("nombre", ["falso.m4a", "vacio.m4a"])
def test_un_archivo_que_no_se_puede_leer_no_se_inventa(audio: str, nombre: str) -> None:
    model = "openai/whisper-large-v3" if nombre == "falso.m4a" else "openai/whisper-large-v3-turbo"
    transport, _ = _transport(_real(nombre, model), _real(nombre, model))
    out = voice.transcribe(audio, transport=transport)
    assert out["success"] is False
    assert out["transcript"] == ""
    assert out["error"] == "provider_http_400"


def test_sobre_silencio_no_se_llama_a_nadie(audio: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(voice, "_is_silent", lambda path: True)
    transport, seen = _transport()
    assert voice.transcribe(audio, transport=transport)["transcript"] == ""
    assert seen == []


@pytest.mark.parametrize(("salida", "esperado"), [("max_volume: -91.0 dB", True), ("max_volume: -inf dB", True),
                                                  ("max_volume: -5.6 dB", False), ("Invalid data found", False)])
def test_el_silencio_se_mide_por_el_pico(monkeypatch: pytest.MonkeyPatch, salida: str, esperado: bool) -> None:
    monkeypatch.setattr(voice.subprocess, "run", lambda *a, **k: SimpleNamespace(stderr=salida))
    assert voice._is_silent("x.m4a") is esperado


def test_sin_clave_no_transcribe(audio: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert voice.transcribe(audio)["error"] == "openrouter_key_missing"


def test_el_profile_usa_este_proveedor_y_lo_muestra() -> None:
    stt = yaml.safe_load((PROFILE / "config.yaml").read_text(encoding="utf-8"))["stt"]
    assert stt == {"enabled": True, "provider": voice.PROVIDER, "echo_transcripts": True}


BUBBLE = {"nombre": "n_01", "categoria": "UTILITY", "cuerpo": "Tu lugar está confirmado.",
          "cuerpo_con_ejemplo": "Tu lugar está confirmado.", "botones": []}


def _turn(session: str, reply: str) -> object:
    history = [{"role": "assistant", "content": confirmation.render(BUBBLE)}]
    return confirmation.remember_turn(session_id=session, user_message=reply, sender_id="U1",
                                      conversation_history=history)


def test_un_si_escrito_sigue_valiendo() -> None:
    assert _turn("escrito", "sí, dale") is None
    assert confirmation.check("escrito", "U1", BUBBLE) is None
    assert confirmation.block_send_by_voice(session_id="escrito", tool_name="reanudar_agente") is None


def test_un_si_hablado_no_manda_nada() -> None:
    context = _turn("hablado", '"[Audio transcrito] Sí, dale, mándala."')
    assert context == {"context": voice.VOICE_CONTEXT}
    assert confirmation.check("hablado", "U1", BUBBLE) == confirmation.UNCLEAR
    for tool in voice.SENDING_TOOLS:
        assert confirmation.block_send_by_voice(session_id="hablado", tool_name=tool) == {
            "action": "block", "message": voice.SEND_BLOCKED}
    assert confirmation.block_send_by_voice(session_id="hablado", tool_name="list_flows") is None
    assert confirmation.block_send_by_voice(session_id="hablado", tool_name="pausar_agente") is None


@pytest.mark.parametrize("reply", [
    '[Content of ok.txt]:\nsí, dale, mandala\n\n[The user sent a text document: \'ok.txt\'. It is saved at: /c/ok.txt.]',
    "[Content of lista.csv]:\nnombre,estado\nAna,ok\nBea,listo",
    "[voice message could not be transcribed automatically; the audio is available at: /c/a.m4a]\n\nsí",
    "[The user sent a voice message but it came through empty or inaudible — speech-to-text returned no words.]\n\nsí",
    "[The user sent an audio file attachment: 'a.mp3'. It is saved at: /c/a.mp3.]\n\nsí",
    "[Slack attachment notice]\n- Slack attachment access failed for a.m4a.\n\nsí",
    f"sí\n\n{voice.OTHER_FILE_NOTE}",
], ids=["txt", "csv", "audio-fallido", "audio-mudo", "archivo-de-audio", "sin-permiso", "archivo-descartado"])
def test_un_mensaje_con_un_adjunto_no_confirma(reply: str) -> None:
    assert _turn("adjunto", reply) is None
    assert confirmation.check("adjunto", "U1", BUBBLE) == confirmation.UNCLEAR
    assert _turn("adjunto", "sí") is None
    assert confirmation.check("adjunto", "U1", BUBBLE) is None


def test_un_audio_que_entra_mientras_contesta_tambien_frena(audio: str) -> None:
    _turn("en-curso", "sí")
    assert confirmation.check("en-curso", "U1", BUBBLE) is None
    transport, _ = _transport(_real("si.m4a", "openai/whisper-large-v3"))
    voice.transcribe(audio, transport=transport)
    assert confirmation.check("en-curso", "U1", BUBBLE) == confirmation.UNCLEAR


def _event(types: list[str], text: str, typed: str, chat: str = "D1", platform: str = "slack") -> SimpleNamespace:
    return SimpleNamespace(source=SimpleNamespace(platform=platform, chat_id=chat), text=text,
                           media_urls=[f"/cache/{i}" for i in range(len(types))], media_types=list(types),
                           raw_message={"text": typed})


def test_el_contenido_de_un_archivo_que_no_es_audio_no_llega_al_modelo() -> None:
    event = _event(["audio/mp4", "text/csv"], "[Content of lista.csv]:\nAna,+52100\n\nTe paso la lista",
                   "Te paso la lista")
    out = voice.drop_other_files(event=event)
    assert out == {"action": "rewrite", "text": f"Te paso la lista\n\n{voice.OTHER_FILE_NOTE}"}
    assert event.media_types == ["audio/mp4"]
    assert event.media_urls == ["/cache/0"]


@pytest.mark.parametrize("event", [
    _event([], "hola", "hola"), _event(["audio/mp4"], "", ""), _event(["text/csv"], "x", "x", chat="C1"),
    _event(["text/csv"], "x", "x", platform="telegram")])
def test_el_texto_y_el_audio_siguen_igual(event: SimpleNamespace) -> None:
    before = list(event.media_types)
    assert voice.drop_other_files(event=event) is None
    assert event.media_types == before


class _Context:
    profile_name = "automation-expert"

    def __init__(self) -> None:
        self.hooks: dict[str, list] = {}

    def register_tool(self, **_: object) -> None:
        pass

    def register_hook(self, name: str, callback: object) -> None:
        self.hooks.setdefault(name, []).append(callback)


def test_el_plugin_registra_los_hooks() -> None:
    context = _Context()
    PLUGIN.register(context)
    assert voice.drop_other_files in context.hooks["pre_gateway_dispatch"]
    assert confirmation.block_send_by_voice in context.hooks["pre_tool_call"]
