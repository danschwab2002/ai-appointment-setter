# Contrato: formularios propios (own-forms-v1)

Estado: propuesto el 2026-11-26; revisión del 2026-12-03 (P7, «Evento libre», abajo: el registro sin un PR por evento). Reemplaza al formulario de GHL en las landings de Lancemos (hito «Maribel y ATT1 sin GHL»). La evidencia de funcionamiento va a `docs/operations/` después del primer envío medido.

## Qué es

Un formulario que dibuja el bridge de cada instancia y que, al enviarse, entra directo al recuperador por la misma admisión que hoy usa el adaptador de GHL (`ghl-precheckout-adapter-v1`). Sale de dos formas:

- **Página propia:** `GET /f/<clave>`, el formulario solo en el dominio del bridge.
- **Embebible:** `GET /f/<clave>/embed.js`, que dibuja el formulario en cualquier página adentro de `<div data-setter-form="<clave>"></div>` (o justo después del `<script>` si no hay contenedor).

## La definición (manifiesto)

```toml
[[formularios_propios]]
clave = "att1-org-b"                     # a-z, 0-9, guiones; 3 a 40
landing_id = "alimenta-tu-tiroides"      # la landing de una oferta del manifiesto
# opcionales
aclaracion = "Al enviar, acepto ..."     # default: la frase de los formularios de GHL de hoy
links = [{ texto = "Política de Privacidad", url = "https://..." }]
titulo = ""                              # arriba del formulario
titulo_pagina = "Dra. Nina Garza"        # <title> de la página propia; default [instancia].marca
boton = "Enviar"
origenes = ["https://site.metodoraizana.com.mx"]   # desde dónde se puede enviar el embebible
pais = "MX"                              # país preseleccionado
paises = ["MX", "US"]                    # el selector; ausente o vacío, una lista de 21 países con México primero
gracias_url = "https://..."              # si está, va ahí en vez del checkout
webhooks = ["https://..."]               # copia del envío, como la acción Webhook de GHL
ghl_contacto = { location_id = "...", etiquetas = [], fuente = "formulario propio" }   # el contacto en una subcuenta de GHL por su API
usar_core = true                         # en una página del core, el core arma el checkout
```

Declarar un formulario equivale a listarlo en `[adaptadores.ghl].formularios`: sus envíos entran con `consent.copy_version` de `[consentimiento]` y `whatsapp_contact = true`. Exige el evento `intencion`.

## El envío

`POST /f/<clave>/enviar`, `Content-Type: application/json`, cuerpo de hasta 8 KB:

```json
{"nombre": "...", "email": "...", "telefono": "+52...", "pagina": "<location.href>",
 "referrer": "<document.referrer>", "website": "", "fbc": "<cookie _fbc>", "fbp": "<cookie _fbp>"}
```

Solo un registro con `evento = "libre"` suma `"evento"` y `"gracias"` (P7, abajo); los demás formularios no los mandan y el bridge no los lee.

El bridge arma el mismo `lead.precheckout` 1.1.0 que el adaptador de GHL (mismas reglas de teléfono, incluido el `+521` de México, del `sck` del core y de los caracteres que la base no guarda), con la landing y la oferta del formulario y la atribución de la URL de `pagina` (`fbclid` de la URL o, si no, de `_fbc`). Lo valida con `parse_lead_precheckout` y lo admite por `_admit_portable_lead`, el mismo camino del adaptador: el envío queda en `precheckout_submissions` con el evento como `raw_payload`, y según los flags de la instancia planifica el primer contacto o entra al motor nativo.

Respuestas:

| Código | Cuerpo | Cuándo |
|---|---|---|
| 200 | `{"status": "received" \| "duplicate" \| "conflict", "checkout_url", "gracias_url"}` | admitido. `checkout_url` es el link de Hotmart como lo arma el core (`off`, `checkoutMode=10`, `name`, `email`, `phone`, `phoneac`, `phonenumber`, UTM, `sck`, `fbclid`) |
| 200 | `{"status": "received", "checkout_url": null, ...}` | el campo trampa vino lleno: no se guarda nada |
| 400 | `{"detail": {"codigo": "cuerpo_invalido"}}` | no es JSON |
| 403 | `{"detail": {"codigo": "origen"}}` | el `Origin` no está en `origenes` ni es el del bridge |
| 413 / 415 | `largo` / `tipo` | cuerpo grande / no es JSON |
| 422 | `{"detail": {"codigo": "nombre" \| "email" \| "telefono", "mensaje"}}` | dato inválido; `mensaje` se le muestra a la persona |
| 422 | `{"detail": {"codigo": "evento"}}` | solo un registro con `evento = "libre"`: la landing no mandó la clave del evento o la mandó con otra forma (P7). Sin `mensaje` ni `checkout_url`; no se guarda nada y la página muestra el error del formulario |
| 429 | `limite` | más de 10 envíos por IP en 10 minutos o 3 por teléfono en una hora (en memoria, por proceso) |
| 503 | `no_disponible` | la base no responde |

Ningún rechazo deja a la persona sin checkout (A del 30/11, propuesto): `embed.js` sigue igual (abajo). Cuando el bridge ya armó el link (el 429 por teléfono, el 422 `telefono` de la validación final y los 503), el rechazo lo trae en `checkout_url`, al lado de `detail`. La intención no se guarda en ningún rechazo.

**Log (C del 30/11, propuesto).** Una línea por envío, siempre como WARNING (el bridge no configura logging y bajo uvicorn solo los warnings llegan a la salida del contenedor), con el mismo arranque para contarla con un grep:

```
own_form outcome=<received|duplicate|conflict|honeypot|rejected|error> status=<código> reason=<motivo|-> form=<clave> [...]
```

Motivos: `origin`, `content_type`, `ip_limit`, `too_large`, `invalid_json`, `nombre`, `email`, `telefono`, `evento`, `phone_limit`, `translation_rejected` (rechazos) y `supabase`, `persist` (errores). Un envío que entró agrega `delivery_id`, `landing`, `offer`, `phone_region`, `has_utm` y `has_fbclid` (y `evento`, solo en un registro con `evento = "libre"`); nunca el nombre, el correo ni el teléfono. La copia a un webhook va en otra línea, `own_form_webhook outcome=sent|failed`.

**Procedencia (C del 30/11, propuesto).** El payload canónico que guarda la base (`precheckout_submissions.canonical_payload`) lleva `source.ingress = own_form:<clave>`; el del adaptador de GHL, `ghl_adapter:<formulario>`. El evento crudo (`raw_payload`) es el `lead.precheckout` 1.1.0 de siempre, sin la clave: el contrato no cambia, y la base solo lee rutas del canónico. Así se separan los dos caminos, y dos formularios propios de la misma landing (en ATT1, `att1-org-a` y `att1-org-b`, los dos con la oferta `bmaztyhg`, porque el producto admite una landing por oferta), con `canonical_payload #>> '{source,ingress}'`. Los envíos de antes no tienen la clave.

Después de responder, si el formulario declara `webhooks`, el bridge les manda en segundo plano, un intento cada uno, `{"event": "own_form.submitted", "version": "1", "form", "created_at", "contact", "landing", "offer", "attribution", "consent"}`.

**El contacto en GHL (own-forms-ghl-contact-v1, propuesto).** Con `OWN_FORMS_GHL_CONTACT_UPSERT_ENABLED` y un formulario que declara `ghl_contacto`, después de responder el bridge hace, un intento, `POST https://services.leadconnectorhq.com/contacts/upsert` con `Authorization: Bearer <token>`, `Version: 2021-07-28` y `{"locationId", "name", "phone", "email", "source"}` (del `buyer` del evento; `source` es `fuente`, por defecto `formulario propio`). `tags` va solo si `etiquetas` no está vacía: en la API reemplaza todas las etiquetas del contacto que ya existe. El token es el de una integración privada de la subcuenta, leído en cada envío del archivo de `OWN_FORMS_GHL_CONTACT_TOKEN_FILE`. Tope de 5 s; una falla, un timeout o un 4xx/5xx no tocan el envío ni el checkout. Log: `own_form_ghl_contact outcome=sent|rejected|failed|skipped form=<clave> [status=<código>] [latency_ms=<n>] [contact_id=<id>] [new=<true|false>]`, sin el token ni datos de la persona. `/ready`: `own_forms_ghl_contact = enabled:<formularios con ghl_contacto>` o `inerte:<OWN_FORMS_ENABLED|OWN_FORMS_GHL_CONTACT_TOKEN_FILE|ghl_contacto>` (solo con el flag). La forma de la respuesta (`{new, contact: {id, ...}, traceId}`) sale de la doc pública de la API v2; falta capturarla.

## En el navegador

`embed.js` valida, manda el envío y con un 200 dispara `setter-form:enviado` en el contenedor. Si la página es del core de Lancemos (`window.superpowers.formSubmitted`) y `usar_core` no es `false`, le entrega el contacto al core, que arma el checkout con todo su tracking (incluidos `src` de VTurb y `_gl` de GA4), igual que hoy con el formulario de GHL. Si no, va a `gracias_url` o a `checkout_url`. En el core, la landing se configura con `form: 'propio'`.

**País del teléfono (DAN-288, propuesto).** El selector propone el país de la zona horaria del dispositivo si está en `paises`; si no, el `pais` del formulario. Un número escrito con «+» o «00» usa ese código y no el del selector; en el checkout armado por el navegador va entonces sin `phoneac`. Límite conocido: un número nacional de un país escrito desde un dispositivo de otro puede resultar válido con el código equivocado si la persona no cambia el selector.

**El checkout no depende del bridge (A del 30/11, propuesto).** Si el envío no da 2xx (403, 404, 413, 415, 422, 429, 5xx), falla la red o pasan 5 s sin respuesta, `embed.js` dispara `setter-form:sin-registro` (con el código, 0 si no hubo respuesta) y la persona sigue igual que con un 2xx: en una página del core, el core arma el checkout con lo que escribió; si no, va a `gracias_url`, al `checkout_url` del rechazo o al link que arma el navegador con `checkout_respaldo` (el checkout de la oferta, `off` y `checkoutMode=10`, que el bridge pone en la configuración del script) más nombre, correo, teléfono (`phone`, `phoneac`, `phonenumber`), las UTM, `sck` y `src` de la URL de la página y el `fbclid` de la URL o de `_fbc`. Un 422 con `mensaje` (el teléfono que el servidor no acepta) se muestra como aviso 2,5 s y después sigue. Una respuesta que llega después de los 5 s se ignora. La validación del navegador (nombre de 2 letras, correo con `@`, teléfono de 6 a 15 dígitos) sigue pidiendo corregir antes de enviar. Un formulario de registro nunca va a Hotmart: sigue a su `gracias_url`.

## Activación

`OWN_FORMS_ENABLED=true` por instancia. Apagado, las tres rutas dan 404 y `/ready` no cambia; prendido, `/ready` dice `own_forms: enabled:<n>`. Con el flag prendido el bridge no arranca sin el evento `intencion`, sin `[[formularios_propios]]` o sin el origen público (`OWN_FORMS_PUBLIC_BASE_URL`, o en su defecto `FLOW_APPROVAL_BASE_URL`).

## Registro a un evento (4.3, propuesto el 2026-11-26)

Propuesto, sin desplegar ni activar. Un formulario propio puede ser la inscripción a un evento (una clase gratuita, un vivo) en vez del formulario de la VSL antes del checkout:

```toml
[[formularios_propios]]
clave = "att1-clase-28-11"
landing_id = "alimenta-tu-tiroides"
tipo = "registro"                  # default "precheckout": el de arriba
evento = "clase-28-11"             # a-z, 0-9, guiones; 3 a 40. Solo con tipo = "registro"
gracias_url = "https://..."        # obligatoria con tipo = "registro" (D-43.5)
usar_core = false                  # obligatorio con tipo = "registro" (D-43.5)
```

- **D-43.5.** Un formulario de registro exige `gracias_url` y `usar_core = false`: la persona que se anotó a una clase nunca termina en el checkout de Hotmart.
- **D-43.3 · la admisión.** Con `OWN_FORMS_REGISTRATION_FLOW_ENABLED`, `OWN_FORMS_ENABLED`, `FLOW_ENGINE_ENABLED` y `FLOW_ENGINE_NATIVE_INTENT_ENABLED` prendidos, el envío de un formulario de registro se admite con `admit_portable_observed_lead_precheckout` (el `lead.precheckout` 1.1.0 de siempre, guardado en `precheckout_submissions`) y **no se planifica nada**: ni el primer contacto comercial del legado ni un flujo nativo de `intencion`. La respuesta HTTP es la misma. Log: `own_form_registration_admitted form=<clave> evento=<clave> product=<producto> admission=<...> flow=sin_ruteo_de_la_base submission_id=<id>` (solo ids y códigos).
- **D-43.4 · los flags.** Con cualquiera de los cuatro apagado, un formulario de registro va exactamente como hoy (como uno de `precheckout`). El bridge arranca igual; `/ready` dice `own_forms_registration: inerte:<flags que faltan>` con el flag del registro prendido, o `admite_sin_flujo:<formularios de registro>` con los cuatro. Sin el flag, `/ready` no cambia.
- **La confirmación** la manda un flujo con `dispara: {evento: intencion, registro: <evento>}` (flow-definition-v1, D-43.2), desde la segunda parte (abajo). Sin ella, la regla 14 no lo deja publicar y **no sale ningún mensaje**.
- **La pieza de la base (segunda parte, propuesta el 2026-11-27, migración `20261127500000`, sin desplegar ni activar).** Con los cuatro flags, el bridge manda el envío a `admit_and_route_registration_lead_precheckout_v1` con la clave del evento del formulario (`p_registration_event`: el envío crudo no la trae, medido en el envío de prueba de ATT1 del 2026-11-26) y el freno por salud (`p_health_brake`). La base admite el envío como siempre y lo prueba solo en los flujos nativos del producto cuya versión activa tiene `dispara: {evento: intencion, registro: <esa clave>}`; nunca el legado. Sin un flujo así: `ruta = sin_flujo` y solo la admisión. Una base sin la entrada (404): lo de la primera parte, con `own_form_registration_rpc_missing` en el log.
  - **D-43.6 · el disparador.** `_flow_engine_native_trigger` reconoce `{evento: intencion, registro: <clave>}` (y nada más, con la clave del esquema) como `intencion`: el caso, el permiso (el envío consentido que lo disparó), la reevaluación con los frenos del legado, el arranque con los locks `chatwoot-opt-out-user`, el tope por persona (§35) y la forma de los pasos (`nativo:intencion`) son los del primer contacto nativo. El caso lleva `context.registration_event`.
  - **D-43.7 · una sola confirmación.** La capacidad `intencion:registro` del motor nativo (`ENGINE_CAPABILITIES_NATIVE_REGISTRATION`) es la del primer contacto de un toque: una plantilla con nombre y producto, sin botón declarado ni espera después. La base dice lo mismo (`motor_nativo:forma` con dos plantillas). Un recordatorio antes del evento queda para otra pieza.
  - **D-43.8 · la separación.** El formulario comercial no toma un flujo de registro (la selección excluye `dispara.registro`) y su toque nativo de 24 h no cuenta una confirmación. La repetición de D21 cuenta los recorridos comerciales entre sí y los de registro solo con el mismo evento: una confirmación enviada no le quita el primer contacto comercial a nadie, ni al revés, y un segundo registro al mismo evento es `ya_disparado` (con `otra_despues_de: nunca`). El doble caso con el primer contacto del legado no frena una confirmación. Límite aceptado: mientras el caso de la confirmación está abierto (sale sin espera), el legado de ATT1 ve un caso del formulario de la persona y no planifica su primer contacto comercial de ese momento (`precheckout_contact_already_planned`), como con un primer contacto nativo.
  - **D-43.9 · el freno por salud de Meta.** El bridge lee la salud con la misma lectura y el mismo veredicto que el disparo por audiencia (`FLOW_AUDIENCE_META_HEALTH_PATH`, `FLOW_AUDIENCE_META_HEALTH_KEY`, `health_verdict`: rojo o amarillo, `BLOCKED`, límite de 2.000 o menos, lectura de más de 26 h o ilegible). Con un freno, la base no crea contacto, ancla ni caso: cada flujo deja `motor_no_arranca` con `meta_salud:<qué>` en `flow_engine_native_intent_admissions` y en `flow_engine_start_rejections` (MOT-002 lo avisa). Sin el archivo, frena (`meta_salud:sin_lectura`). Como en la audiencia, el freno se mira al admitir y no otra vez al mandar: la confirmación sale sin espera.
  - **D-43.10 · la regla 14.** Con los cuatro flags el bridge publica `native_registration_enabled: true` en el runtime de `/ready` y la regla 14 deja publicar el flujo; apagado, el runtime es el de hoy (la clave no aparece) y el flujo sigue «todavía no».
  - **D-43.11 · `/ready`.** Con los cuatro flags, `own_forms_registration: confirma:<formularios de registro>`, y `:sin_salud` al final si falta el archivo de la salud.

## Evento libre (P7, propuesto el 2026-12-03)

Propuesto, sin desplegar ni activar. Mapa: `2026-12-02-diseno-lanzamiento-operado-desde-el-ae` §2 P7. Hasta acá cada evento era un formulario declarado (`evento = "clase-28-11"`), o sea un PR al manifiesto por evento. Con `evento = "libre"` el formulario se declara una vez y la clave la pone la landing:

```toml
[[formularios_propios]]
clave = "att1-registro"
landing_id = "alimenta-tu-tiroides"
tipo = "registro"
evento = "libre"
origenes = ["https://site.metodoraizana.com.mx"]   # obligatorio con evento = "libre"
gracias_url = "https://site.metodoraizana.com.mx/gracias"   # la de respaldo
usar_core = false
```

```html
<div data-setter-form="att1-registro"
     data-setter-evento="clase-15-01"
     data-setter-gracias="https://site.metodoraizana.com.mx/gracias-clase-15-01"></div>
<script src="https://<bridge>/f/att1-registro/embed.js" async></script>
```

- **D-P7.1 · el manifiesto.** `evento = "libre"` vale solo con `tipo = "registro"`, y además de `gracias_url` y `usar_core = false` (D-43.5) exige `origenes` no vacío: la página de gracias de la landing se valida contra ellos. `libre` queda reservado: no es la clave de un evento.
- **D-P7.2 · el envío.** `embed.js` de ese formulario suma al cuerpo `evento` (el `data-setter-evento` del contenedor) y `gracias` (el `data-setter-gracias`), vacíos si el atributo no está. El `lead.precheckout` 1.1.0 no cambia: la clave no viaja en el evento crudo, la pasa el bridge (D-43.6).
- **D-P7.3 · la validación.** El bridge exige `evento` con el patrón de siempre (`^[a-z0-9][a-z0-9-]{2,39}$`, el de `dispara.registro` y el que la base exige en `p_registration_event`). Sin clave, o con otra forma, no hay a qué evento anotar a la persona: 422 `evento`, sin `mensaje` ni `checkout_url`, no se guarda nada, y una línea propia para alertarlo, `own_form_free_event_rejected form=<clave> reason=evento_faltante|evento_invalido`. La página de gracias **no frena el registro**: si `gracias` no vino, o no cumple la regla de D-P7.5, el envío se admite igual con la `gracias_url` del manifiesto, y si vino y no cumple queda `own_form_free_event_thanks_rejected form=<clave> evento=<clave> reason=forma|credenciales|origen host=<host o ->` (nunca la URL, que puede traer datos en la query). Se valida con los flags del registro prendidos o apagados.
- **D-P7.4 · la admisión.** Con los cuatro flags del registro (D-43.4), la clave validada va a `admit_and_route_registration_lead_precheckout_v1` como `p_registration_event`, igual que la de un formulario con evento fijo; el `200` lleva en `gracias_url` la página que se usó (la de la landing o la del manifiesto). La base no cambia: si ningún flujo nativo del producto dispara con `{evento: intencion, registro: <esa clave>}`, admite el envío y devuelve `ruta = sin_flujo` sin caso ni mensaje (20261127500000). O sea: **una clave bien formada que no tiene flujo** (inventada, o mal escrita pero con la forma del patrón) se guarda y no manda nada, con `own_form_registration_admitted ... evento=<clave> route=sin_flujo` en el log; **una clave con otra forma o ausente** no se guarda (D-P7.3). Con algún flag apagado, el formulario va como hoy va un registro sin el registro activo (como uno de `precheckout`, D-43.4), con la clave y la página validadas igual.
- **D-P7.5 · la página de gracias y el navegador.** La regla es una sola, en el bridge y en `embed.js`: sirve una URL absoluta que empieza con `https://` (el esquema sin importar mayúsculas; una ruta relativa no se resuelve contra la página), de hasta 2.048 caracteres, sin espacios ni `"'<>`, sin usuario ni clave, cuyo origen normalizado (esquema y host en minúsculas, sin el `:443` por defecto, como `URL.origin`) es uno de `origenes` (el bridge se los pasa a `embed.js` como `gracias_origenes`). Así `HTTPS://Host/x` y `https://host:443/x` valen en los dos lados, y `/gracias` en ninguno. En el navegador: con 2xx va a `gracias_url` de la respuesta; con un 422 `evento`, muestra el error del formulario («No pudimos enviar tus datos…»), no dice «listo» y no redirige; sin otra respuesta útil (cualquier otro no 2xx, red, 5 s), a la `data-setter-gracias` si cumple la regla y si no a la `gracias_url` del manifiesto. Nunca a Hotmart.
- **D-P7.6 · byte a byte.** Un registro con evento fijo y todo formulario de `precheckout` no cambian: el bridge no lee `evento` ni `gracias` de su envío, su `embed.js` no los manda, y el script que sirve el bridge es el mismo de la v1.48.1 (el código del evento libre vive entre tres marcadores de `embed.js` que se borran para los demás formularios; lo fija un test con el sha256 de la v1.48.1).
- **D-P7.7 · sin página propia.** `GET /f/<clave>` de un formulario con `evento = "libre"` responde 404: la página propia no tiene una landing que diga el evento, y todo envío desde ahí sería un 422. El embebible (`/f/<clave>/embed.js`) se sirve igual; si la landing no tiene el contenedor con `data-setter-evento`, el que crea el script no lo trae y el envío da el error de D-P7.5.
- **Cómo lo opera el equipo.** El flujo de confirmación se arma en el AE con la clave del evento (`dispara: {evento: intencion, registro: clase-15-01}`) y la misma clave va en `data-setter-evento` de la landing. Una clave nueva no pide PR, deploy ni reinicio.
- **Lo que no hace:** el bridge no sabe qué claves tienen flujo, así que no avisa de una clave de la landing sin confirmación (es un `sin_flujo` en el log); la simulación de un flujo comercial sigue contando estos registros (Riesgos, abajo).

## Recordatorio antes del evento (T6, propuesto el 2026-11-28)

Migración `20261128400000_own_forms_registration_reminder_v1.sql`, detrás de `OWN_FORMS_REGISTRATION_REMINDER_ENABLED` (apagado), sin desplegar ni activar. Mapa: `2026-11-28-mapa-t6-recordatorio-antes-del-evento` (opción C).

```yaml
dispara: {evento: intencion, registro: clase-10-12}
evento: {el: "2026-12-10T20:00", zona: America/Mexico_City}
pasos:
  - plantilla: <la confirmacion>
  - esperar: {evento: {antes: "24h"}}   # de 15m a 72h
  - plantilla: <el recordatorio>
termina: {si: [compra], vence: 21d}     # sin contesta
```

- **D-T6.1 · un recordatorio.** La v1 lleva uno (dos envíos con la confirmación). El segundo recordatorio de D-REC.1 (1 h antes) queda para otra pieza: con dos, el que llega tarde tendría que saltar al siguiente sin mandar, y el motor encadena un paso solo cuando el anterior se acepta.
- **D-T6.2 · el momento lo decide la base, sin gastar reintentos.** La espera compila a un minuto y el paso de la política lleva `registration_event_at` (UTC) y `registration_reminder_before_minutes`. La reevaluación difiere (`defer`, `registration_reminder_not_due`) hasta `evento - antes`, como difiere el horario: no reserva intento ni toca `execution_attempt_count`. No sale, y el caso cierra (`cancelled`), si `evento - antes` ya había pasado cuando se aceptó la confirmación (`flow_engine_native_registration_reminder_late`, D-REC.4), si faltaban menos de 2 h (`..._too_close`, D-REC.3), si cae después de `termina.vence` (`..._after_expiry`, D-REC.10) o con el evento pasado (`flow_engine_native_event_passed`). Fuera de horario se difiere al próximo horario, y si ese cae después del evento, `..._late` (D-REC.5).
- **D-T6.3 · R1, contestar no lo corta.** La secuencia del registro con recordatorio es `followup_sequences.reason = 'registration_reminder'` (nueva), con la exención de la ficha en la reevaluación (`prospect_replied` no lo cancela). La ventana de 24 h cerrada y la conversación resuelta ya no frenaban un toque nativo siguiente (`approved_template`, 20261019000600), y por lo mismo la adopción de la conversación por el agente no lo cuenta como pendiente: la prueba lo fija, sin tocar `admit_portable_inbound_commercial_case_v1`.
- **D-T6.4 · R3, el carrito no le gana (decisión de Dan del 28/11).** En un caso con recordatorio, `superseded_by_provider_event` (la intención clasificada como carrito o pago rechazado, o un caso `hotmart` abierto del producto) no lo cancela ni en la reevaluación ni en el arranque. Lo cortan la baja y la compra, y siguen los otros frenos del formulario: la conversación derivada (`precheckout_conversation_handoff`), la intención que ya no vive y el permiso perdido. Como `_portable_precheckout_stop_reason` sale en el carrito sin mirar la baja de Chatwoot ni la derivación, en ese caso las vuelve a mirar `_flow_engine_native_registration_reminder_late_stops` (privada). Una confirmación sola no cambia.
- **D-T6.5 · R2, la salud de Meta.** Antes de reservar el intento del recordatorio, con la salud frenando (el veredicto de D-43.9), el bridge llama a `defer_registration_reminder_for_meta_health_v1` (solo `service_role`, con la lease): difiere una hora sin gastar reintentos o, si esa hora cae después del evento o del vencimiento, lo cierra (`..._late`). Con la salud sana, ninguna llamada nueva. Sin el archivo de la salud, frena (fail-closed). El aviso por SYS-007 de D-REC.9 queda para otra pieza.
- **D-T6.6 · los flags.** El recordatorio es un toque nativo siguiente: corre con su flag, los cuatro del registro y `FLOW_ENGINE_NATIVE_MULTITOUCH_ENABLED`. Con su flag y alguno de los otros apagado, `/ready` dice `own_forms_registration_reminder: inerte:<los que faltan>`; con todos, `recuerda` (`:sin_salud` sin el archivo), y el runtime publica `native_registration_reminder_enabled: true`. Sin su flag, `/ready` y el runtime no cambian, y la regla 14 marca `engine_not_supported:recordatorio_registro`.
- **D-T6.7 · ATT1.** No se prende en ATT1 (decisión de Dan del 28/11): un caso abierto hasta el evento frenaría el primer contacto comercial del legado de esa persona (`precheckout_contact_already_planned`).
- **Lo que no hace todavía:** `hora_evento` en el recordatorio (la regla 14 la marca `variable_hora_evento`; el texto fijo de F4 sí entra), el segundo recordatorio, el aviso por SYS-007 y la cota estática de la regla 12 contra la antelación del registro (la base lo cierra con `..._after_expiry`).

## Riesgos y límites

- La ruta es pública: la barrera es el origen, el campo trampa y el límite por IP y por teléfono. Un script que falsifique el `Origin` puede registrar una intención con consentimiento para un teléfono ajeno (el mismo riesgo del token del adaptador de GHL). Turnstile queda para una versión siguiente.
- El límite es en memoria: se reinicia con el bridge. Pasarlo no frena la compra (A del 30/11): no se guarda la intención.
- Con el bridge caído o rechazando, la venta sigue pero el recuperador no ve a esa persona: el motivo queda en la línea `own_form outcome=` (o, sin respuesta del bridge, en ningún lado: solo el `setter-form:sin-registro` de la página).
- **La simulación de un flujo comercial de `intencion` todavía cuenta los registros.** La simulación de un flujo de registro (`dispara: {evento: intencion, registro: <evento>}`) no cuenta nada y no comparte el evento con los comerciales (deuda de #532, `flow-change-cycle-v1`). Al revés no: la de un `nuevo`, `prender` o `version` de un flujo comercial de `intencion` cuenta con `read_flow_engine_native_trigger_counts_v1` todos los formularios consentidos del producto, también los de registro, porque la base no sabe qué envío es de un registro (la clave del evento la manda el bridge, D-43.6). Con registros en el mismo producto (el mismo funnel), el número es un máximo. Separarlos pide que la base guarde la clave del evento con el envío.
- La página propia no dispara pixel; el embebible tampoco (lo dispara la página que lo aloja).
