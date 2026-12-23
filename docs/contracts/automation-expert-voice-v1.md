# automation-expert-voice-v1: audios por mensaje directo al Automation Expert

Versión 1.0.0 (DAN-271). Vale para el profile `automation-expert`. Los audios que mandan las clientas por
WhatsApp son otra cosa: [chatwoot-audio-transcription-v1](chatwoot-audio-transcription-v1.md).

## Qué pasa con un audio

1. Hermes lo baja de Slack con el token del bot (scope `files:read`).
2. Lo transcribe el proveedor `automation-expert-voice` del plugin `automation-expert-change`
   (`stt.provider` en `config.yaml`), por OpenRouter `/api/v1/audio/transcriptions`, en español y con
   `OPENROUTER_API_KEY`, la misma clave del modelo. Modelos: `openai/whisper-large-v3` y, solo si ese falla,
   `openai/whisper-large-v3-turbo`. Un texto vacío es una respuesta: no se prueba el otro.
3. El texto sale con la marca `[Audio transcrito]`. Hermes se lo muestra a la persona (`🎙️ "…"`) **antes** de
   que el agente haga nada, y el agente recibe además una instrucción para ese turno.

## Cuando no se puede

| Caso | Qué recibe el agente |
|---|---|
| Sin voz (pico menor a −50 dB, medido con `ffmpeg`) o texto vacío | la nota de Hermes «empty or inaudible»: pide reenviarlo o escribirlo |
| Archivo vacío, que no es audio, ilegible, mayor a 25 MB, o el proveedor caído | la nota de Hermes «could not be transcribed» |
| Sin `files:read` | el aviso de Hermes de que no pudo acceder al adjunto |

## Confirmaciones

Un sí dicho por audio **no vale** como sí:

- `submit_template_to_meta`: lo comprueba `template_confirmation`; contesta `confirmation_unclear`. Hace falta
  el sí por escrito.
- `add_chatwoot_label_to_conversation`, `add_to_test_group` y `reanudar_agente`: el hook `pre_tool_call` los
  bloquea en un turno hablado. `pausar_agente` sí corre: frenar no le escribe a nadie.
- Lo mismo si entra un audio (de cualquier charla) mientras el turno está en curso.
- Publicar, aprobar y confirmar envíos sigue siendo solo de la página.
- Para `submit_template_to_meta` tampoco vale un mensaje que traiga cualquier adjunto (archivo, imagen o audio
  que no se pudo transcribir), aunque diga «sí»: el sí se manda solo, escrito.

Se reconoce por la marca: un texto escrito que la traiga se trata como hablado.

## Archivos que no son audio

`files:read` deja bajar cualquier archivo, y Hermes pega el contenido de los de texto en el mensaje. El hook
`pre_gateway_dispatch` los saca y le dice al agente que no los puede leer.

**Límite conocido:** un archivo mandado **mientras el agente está contestando** entra por la cola de Hermes, que no
pasa por ese hook; en ese caso su contenido puede llegar al modelo (no confirma ningún envío).

## Lo que hay que hacer en cada instancia

Primero el profile y después el permiso: con el permiso y el profile viejo, Hermes intenta instalar Whisper local
en el momento y falla.

1. `hermes_instancia.py aplicar --solo automation-expert --reiniciar` con la versión que trae este contrato.
2. En la app de Slack del Automation Expert: **OAuth & Permissions** → **Bot Token Scopes** → `files:read` →
   **Reinstall to Workspace**. Si el bot token cambia, volver a cargarlo (runbook de la app).

Vuelta atrás: sacar el scope y reinstalar (los audios vuelven a no poder leerse, como antes); el profile se vuelve
con `aplicar` desde la versión anterior. No hay migración ni variable nueva.
