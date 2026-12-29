# Contrato: un recordatorio después del mensaje de la compra (`purchase-reminder-v1`)

- **Versión:** 1.0.0. Migración `20261223100000_flow_engine_purchase_reminder_v1.sql`. Describe la interfaz; no dice que nada esté desplegado ni activado.
- **Flag:** `FLOW_ENGINE_PURCHASE_REMINDER_ENABLED`, por instancia, apagado por defecto.
- **Pedido:** que la mayor cantidad de compradoras llene la encuesta que va en el mensaje de la compra (DAN-272).

## La regla 17

La decisión de Dan del 2026-10-15 es que la compra da permiso para **un solo** mensaje de utilidad. Sin el flag sigue igual. Prender el flag en una instancia cambia esa regla para esa instancia (dos mensajes de utilidad) y lo decide Dan.

## Qué abre el flag

Un flujo nativo de la compra (`dispara: {evento: compra}`, `entra: {permiso: compra}`) puede tener **dos** envíos:

```yaml
pasos:
  - plantilla: bienvenida_con_encuesta
  - esperar: 48h
  - plantilla: recordatorio_encuesta
  - etiquetar: cliente          # opcional, como hoy
termina: {si: [contesta], vence: 7d}
```

- Las dos plantillas, de utilidad (regla 17).
- La salida `contesta` escrita, al menos un minuto entre los dos envíos, sin espera al final, sin botón en el segundo y sin condición. Tres envíos, no.
- `vence` tiene que ser mayor que la espera: si vence antes, el recordatorio no sale y la validación no lo avisa.
- La espera se cuenta desde que Chatwoot aceptó el primer mensaje.

## Quién completó la encuesta

**El sistema no lo sabe** (supuesto de esta versión: no hay integración con el formulario). El recordatorio le llega a todas las compradoras que no respondieron el primer mensaje, así que su texto tiene que contemplar que ya la hayan completado.

## Qué frena el recordatorio

| Qué pasa antes de que salga | Resultado |
| - | - |
| La persona escribe después del primer mensaje | se cancela (`prospect_replied`) |
| La conversación está derivada o pausada (`automation_paused`) | queda pausado (`chatwoot_conversation_blocked`); si se reanuda dentro de `vence`, puede salir |
| Baja | se cancela al registrarse la baja |
| Reembolso, contracargo o disputa de esa transacción **registrado en la base** | se cancela (`purchase_reversed`). **Hoy el bridge no guarda esos avisos de Hotmart**, así que en los hechos un reembolso no lo frena |
| La compra se repite o el aviso llega dos veces | no suma envíos |
| El flag se apaga con recorridos en curso | el segundo cierra sin salir (`flow_engine_native_purchase_reminder_disabled`) |

El tope por persona cuenta los dos mensajes.

## Límites

- No convive con `PURCHASE_AGENT_PAUSE_AFTER_NATIVE_WELCOME_ENABLED` (la pausa dejaría el recordatorio sin salir): el bridge no arranca.
- Agregarlo a una bienvenida publicada es una versión nueva: solo lo reciben las compras posteriores. Quien ya recibió la bienvenida no entra de nuevo.
- No hay corte por etiqueta propia («ya completó la encuesta»). El equipo puede frenar el de una persona derivando la conversación.

## Automation Expert

`list_flows` suma `shared.purchase_reminder: {status: "on", max_reminders: 1, how: "<cómo armarlo y explicarlo>"}` **solo con el flag prendido**. Sin esa clave, después de la compra sale un solo mensaje y el asistente lo dice así.

## Pruebas

`tests/sql/followup_engine/validate_flow_engine_purchase_reminder.mjs` (PGlite, cadena entera) y `tests/test_purchase_reminder.py`.
