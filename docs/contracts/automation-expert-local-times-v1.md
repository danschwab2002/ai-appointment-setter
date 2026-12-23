# automation-expert-local-times-v1

Versión 1.0.0 (DAN-278). El Automation Expert no calcula horas: las convierte el plugin `automation-expert-change` con la base de zonas horarias. El bridge no cambia: sigue recibiendo ISO 8601 con zona.

## Por qué

En una charla real el modelo dijo que las 16:00 de Argentina eran las 21:00, las 19:00 y las 18:00 de Colombia. Cuando la persona le dio la cuenta bien (14:00), escribió «16:00 de Argentina» y mandó `2026-12-23T19:00:00-03:00`: la hora UTC con el huso de Argentina.

## La entrada

- La hora va como la dijo la persona: `AAAA-MM-DDTHH:MM`, `hoy HH:MM` o `mañana HH:MM`, **sin zona**. `lugar` es el país o la ciudad de esa hora, o una zona IANA.
- «Hoy» y «mañana» son los de ese lugar.

| Herramienta | Hora | Lugar |
|---|---|---|
| `propose_bulk_send` | `fecha_hora` | `lugar` |
| `preview_campaign`, `propose_campaign` | `desde`, `hasta`, y los de cada fase | `campaign.lugar`, uno para toda la campaña |
| `pausar_agente` | `hasta` | `lugar` |
| `preview_temporary_instruction`, `propose_temporary_instruction` | `hasta` | `lugar` |
| `export_contacts` | `filtros.desde`, `filtros.hasta`, si llevan hora | `filtros.lugar` |
| `propose_flow_change` | `dispara.fecha.el`, `evento.el` | su `zona`, como siempre |

| Rechazo | Cuándo |
|---|---|
| `hora_con_zona` | La hora trae una zona o una `Z`: la cuenta la hizo el modelo |
| `hora_invalida` | No tiene la forma, o no existe (el salto del cambio de horario) |
| `falta_el_lugar`, `lugar_desconocido` | Hay que preguntar de dónde es la hora |
| `lugar_con_varias_zonas` | Estados Unidos, Canadá, Brasil, Australia o Rusia sin ciudad |

## Antes de guardar

`propose_bulk_send`, `propose_campaign`, `propose_temporary_instruction` y `propose_flow_change` comparan cada hora con lo último que leyó la persona y con lo que contestó: tienen que decir ese día y esa hora con su lugar. Si lo último que leyó no trae ningún día, vale el de la respuesta anterior más cercana que lo traiga. Si no, `hora_no_mostrada`, con el `texto` para mostrar. Mostrado tal cual, el pedido siguiente pasa. Una hora ya guardada vuelve en `cuando.texto`; en un masivo sale de la hora que devolvió la base, y si es otra, lo dice.

`pausar_agente` no espera un sí: frenar no manda nada. La hora vuelve en `cuando.texto`.

## Lo que lee la persona

- `convertir_hora` devuelve una hora escrita en cada país, cuánto falta y la hora de ahora. No llama al bridge.
- Cada respuesta de una herramienta con instantes suma `horas`: el mismo instante en Argentina, Colombia y México.
- Si la respuesta final une dos horas como el mismo momento («16:00 de Argentina (21:00 de Colombia)») y no lo son, se corrige antes de mandarla. Vale la hora que dijo la persona; si no está, la primera. Lo que cita o niega no se toca.

## Límites

- Una hora suelta, sin otra al lado para comparar, no se corrige en el texto. El freno al guardar sí la compara.
- Los flujos que se repiten (`dispara.cada`) muestran su hora, pero no pasan por el freno: no tienen un día único.
- Sin un turno registrado (Hermes recién reiniciado en medio de una respuesta) el freno no compara.
