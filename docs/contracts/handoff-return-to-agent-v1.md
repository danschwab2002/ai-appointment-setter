# La vuelta al agente de una derivación que nadie atiende (handoff-return-to-agent-v1)

- **Estado:** contrato de la construcción (E-681, G1-21 del roadmap de diciembre). Apagado por defecto (`HANDOFF_RETURN_TO_AGENT_ENABLED`).
- **Decisión de Dan:** roadmap de diciembre, D7: «el agente cubre, con la vuelta al agente si nadie atiende». En diciembre el equipo de Lancemos atiende sin Brayan.
- **Sin migración.** **Código:** `src/bridge/handoff_wait_alerts.py` (`evaluate_return_to_agent`, `HandoffReturnToAgent`), `ChatwootClient.pending_inbound_turn` en `src/bridge/chatwoot.py`, la tarjeta `HND-013` en `src/slack_correlation/catalog.py`.

## El problema

Cuando el agente deriva y nadie del equipo contesta, la conversación queda parada: la derivación sin atender bloquea la reanudación (`blocked_pending_handoff`, [handoff-attendance-v1](handoff-attendance-v1.md)) y lo único que pasa es el aviso `HND-006` a las N horas ([handoff-wait-alerts-v1](handoff-wait-alerts-v1.md)). La salida era siempre de una persona. Este contrato suma una salida automática, acotada, para cuando la persona escribió y nadie le contestó.

## Cuándo vuelve

El barrido de los avisos (`HandoffWaitAlertSweeper`, cada 10 min) evalúa, por cada derivación sin atender de la bandeja (`list_unattended_human_handoffs_v1`), y antes de los avisos de espera, que se cumpla **todo**:

1. pasaron `HANDOFF_RETURN_TO_AGENT_AFTER_HOURS` horas corridas desde la derivación (12 por defecto; entre 4 y 23, y siempre más que `HANDOFF_WAIT_ALERT_AFTER_HOURS`, así el `HND-006` sale antes);
2. la conversación está abierta, sin `automation_opted_out`, sin una persona asignada (`meta.assignee`) y sin la nota privada de una compra (E-100);
3. nadie del equipo escribió después de la derivación (un saliente público de un `user`, el criterio de `attended_at`);
4. el último mensaje público es de la persona y es posterior a la derivación (lo que el agente dijo al derivar no cuenta como respuesta, y si lo último es del agente no hay nada que retomar);
5. a la ventana de 24 h de ese mensaje le quedan al menos 15 minutos.

Si algo no se cumple, la derivación sigue con sus avisos de siempre. El motivo queda en el resumen del barrido (`return_skipped_<motivo>`); el que todavía no vence no se cuenta.

## Cómo vuelve: los caminos que ya existen

1. **`mark_human_handoff_attended`** con la hora del barrido. Es la misma marca que pone el bridge cuando una persona del equipo escribe, y sin ella la reanudación da `blocked_pending_handoff`. Si da `noop` (alguien atendió entre la lectura y la marca) no sigue. Desde acá la base ya no lista esa derivación como sin atender.
2. **`resume_paused_conversation`** con la clave `handoff-return:<handoff_request_id>`, el motivo `inbound_after_quiet_period` y `quiet_seconds` = el tiempo desde la derivación, con el tope de reanudaciones de la instancia (`CONVERSATION_RESUME_MAX`). Apaga `human_takeover` y deja la fila en `conversation_resume_events`: **ese es el registro de cada devolución** (se distinguen de las demás reanudaciones por el prefijo de `command_key`). La misma clave da `replayed`, nunca una segunda reanudación.
3. **La etiqueta `automation_paused`** sale con el macro de reanudación (`clear_conversation_label`, `CHATWOOT_RESUME_MACRO_ID`), si estaba.
4. **El turno pendiente** entra a la bandeja durable con la identidad y el payload del monitor de trabadas (`stalled-chatwoot:<conversación>:<mensaje>`, `admit_recovery` con su enfriamiento y su tope). Si el monitor también lo ve, la bandeja lo da por repetido y el agente contesta una sola vez. Lo procesa el worker de siempre, con todas sus guardas.
5. **La instrucción de contexto** queda en memoria para esa conversación durante una hora y va como último `system` de cada turno del agente en ese lapso: nadie del equipo pudo contestar, que siga él, que no prometa lo que motivó la derivación y que, si no lo puede resolver, diga que el equipo le escribe en cuanto pueda. La procedencia del turno la nombra por clave (`vuelta-al-agente`), versión, sha256 y `kind` (`vuelta_al_agente`), nunca por el texto.
6. **El aviso `HND-013`** («La conversación volvió al agente») al canal de la aliada, por el mismo conector y con la misma tarjeta que `HND-006`: número de conversación, horas sin respuesta, cuándo se derivó, el motivo y el botón a Chatwoot. Nada de la persona. Un aviso por derivación (`event_id` del ciclo `returned:<handoff_request_id>`).

## Nunca dos veces, nunca encima del equipo

- **La misma derivación no vuelve dos veces:** el barrido la recuerda en memoria antes del primer paso; después de un reinicio la base ya no la lista (quedó marcada), y si la listara, la clave de la reanudación da `replayed`.
- **Si el equipo escribió después de la derivación, no vuelve:** lo ve el historial (paso 3 del criterio) o la marca (`noop`).
- Si el equipo escribe después de la vuelta, el bridge pausa como siempre (la etiqueta y `attended_at`).
- Si el agente vuelve a derivar, es una derivación nueva, con su propio ciclo; el tope de reanudaciones de la conversación corta la vuelta y vuelta.

## Lo que falla

Un paso que falla deja el barrido en `error` (y en `/ready`) y no manda `HND-013`: la reanudación que no responde o que el cliente no entiende (el tope de reanudaciones, `blocked_resume_limit`, llega así: el cliente de Python no lo acepta como salida), y la etiqueta que no sale. Una reanudación que la base niega (`blocked_pending_handoff`, `blocked_contact`, `not_found`) se cuenta y no toca Chatwoot. **Ojo:** en esos casos la marca del paso 1 ya quedó, así que la derivación deja de listarse como sin atender y no vuelve a avisar; el `HND-006` ya salió a las 2 h. Si el turno pendiente no entra a la bandeja, la conversación ya volvió: la toma el monitor de trabadas o el próximo mensaje de la persona.

## Lo que exige

`HANDOFF_WAIT_ALERTS_ENABLED` (con todo lo suyo: manifiesto, Supabase, Chatwoot y el conector de Slack), `CONVERSATION_RESUME_ENABLED`, `CHATWOOT_RESUME_MACRO_ID` y el worker de Chatwoot (la bandeja durable). Sin alguno, el bridge no arranca con el flag prendido. El conector de Slack tiene que ser de la misma versión o posterior: `HND-013` vive en su catálogo. Con `HND-013` en `SLACK_MUTED_EVENT_CODES` del conector, la conversación vuelve igual y solo falta la tarjeta.

## `/ready` y los logs

Con los avisos prendidos, `/ready` suma `handoff_return_to_agent`: `off` o las horas (`12h`). Lo que hizo cada barrido va en `handoff_wait_alerts_last_scan` (`return_returned`, `turn_admitted`, `turn_already_admitted`, `return_mark_noop`, `return_resume_<salida>`, `return_skipped_<motivo>`, `return_already_done`). Logs: `handoff_wait_returned_to_agent conversation=… reason=… waited_hours=… turn=…` y `handoff_wait_return_note conversation=…` (en `LOGGED_INFO_EVENTS`), y los warnings `handoff_return_not_done`, `handoff_return_resume_failed`, `handoff_return_label_not_cleared` y `handoff_return_turn_not_admitted`. Sin teléfonos ni textos.

## Lo que este contrato no cubre

- La instrucción vive en memoria: después de un reinicio dentro de la hora, el turno sale sin ella.
- No mide si la persona quedó atendida después de la vuelta. Eso es la evidencia del despliegue, para `docs/operations/`.
- `attended_at` de una derivación devuelta no es una persona que contestó: para medir atención real hay que descontar las derivaciones con una fila `handoff-return:` en `conversation_resume_events`.
