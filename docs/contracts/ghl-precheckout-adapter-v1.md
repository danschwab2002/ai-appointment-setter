# Contrato: adaptador del formulario de GHL a `lead.precheckout` (v1)

- **Estado:** contrato v1, escrito antes de la implementación (2026-09-30) e implementado en el bridge 1.2.0, apagado por defecto. La aceptación escrita del riesgo y sus guardas ([Riesgos](#riesgos)) son del bridge 1.3.0 (sin publicar). No describe nada desplegado.
- **Endpoint:** `POST /webhooks/adapters/ghl/lead-precheckout`
- **Emisor:** la acción *Webhook* de un workflow de GHL con disparador *Form submitted*. Es la forma medida el 2026-09-29 por el receptor temporal `ghl-capture-att1` (workflow `b3304158-ec6b-4491-8057-92f695da3db1`).
- **Salida:** `lead.precheckout` `1.1.0` ([lead-precheckout-v1.md](lead-precheckout-v1.md)), validado por `parse_lead_precheckout` y admitido por `admit_portable_observed_lead_precheckout`, el mismo camino que un formulario de landing en un runtime con manifiesto. Con `PORTABLE_PRECHECKOUT_FIRST_CONTACT_ENABLED`, la admisión es `admit_and_plan_portable_lead_precheckout`, que además planifica el primer contacto ([portable-precheckout-first-contact-v1.md](portable-precheckout-first-contact-v1.md)); la respuesta HTTP es la misma.
- **Origen:** [ADR-0021](../decisions/0021-setter-producto-instalable.md), punto 8 (el centro solo entiende eventos canónicos y cada fuente entra por un adaptador), y la decisión del 2026-09-29 de que el formulario de ATT1 entra por un adaptador del webhook de GHL. Consentimiento: decisión `2026-09-29-att1-consentimiento-por-aclaracion-al-enviar-sin-casilla`.

## Propósito y límite

Traduce el POST que GHL manda cuando alguien envía un formulario de la landing al evento canónico, y lo admite por el camino de siempre. No escribe nada propio, no guarda el cuerpo de GHL (en `precheckout_submissions` queda solo el evento traducido) y no decide nada comercial: si el envío termina en un primer contacto lo decide el flujo del formulario, con su propio flag y su propio contrato.

Listar un formulario en `[adaptadores.ghl].formularios` afirma dos cosas que el adaptador no puede verificar:

1. que el formulario muestra la aclaración de `consentimiento.copy_version`, porque cada envío sale con `whatsapp_contact = true`;
2. que el envío es el paso previo al checkout de la oferta de esa landing, el mismo hecho que `lead.precheckout` registra.

Un formulario se suma a la lista solo después de verificar las dos.

## Transporte

```text
POST /webhooks/adapters/ghl/lead-precheckout
Content-Type: application/json
X-Setter-Adapter-Token: <token>        (opcional si el token va en el cuerpo)
```

- **Autenticación.** GHL no firma. La autenticación es `GHL_PRECHECKOUT_ADAPTER_TOKEN` (32 caracteres o más), en el header `X-Setter-Adapter-Token` o en `customData.setter_token`. La acción *Webhook* estándar (la medida) manda `customData` en el cuerpo; que acepte headers no está medido. Si los acepta, se prefiere el header. Se compara en tiempo constante.
  - Un header presente y distinto da `401` sin leer el cuerpo.
  - Sin header, el pedido no está autenticado hasta leer `customData`: un cuerpo que no se puede leer (tipo de medio, tamaño, JSON inválido, clave repetida, no es un objeto) da `401 invalid_adapter_token`, igual que un token ausente. Quien no tiene el token no distingue por qué se rechazó; el motivo real queda en el log. Con el header correcto, esos rechazos son los `400` y `413` de [Respuestas](#respuestas).
  - Header y cuerpo presentes y distintos: `401`.
  - El token nunca va en la ruta ni en la query: el access log de uvicorn las registra.
- **El token es la única barrera.** El id del formulario y las URL de las landings son públicos (el id está en la URL del widget; las URL, en los anuncios). Quien lea el token en la configuración del workflow de GHL, es decir cualquier usuario de la subcuenta, puede admitir intenciones con cualquier teléfono y `whatsapp_contact = true`. La lista de formularios y la resolución de la landing filtran errores de configuración, no a quien tiene el token. Ver [Riesgos](#riesgos).
- **Content-Type.** El tipo de medio tiene que ser `application/json`; el charset es opcional. El `User-Agent` no se valida (`axios/0.21.4` es un detalle interno de GHL).
- **Tamaño.** Cuerpo de 64 KiB como máximo, igual que `/webhooks/lead`. Las capturas miden 2,7 KB y 4,6 KB.
- **Claves repetidas.** GHL pone los campos personalizados como claves de primer nivel con su nombre visible, en el mismo espacio que `email`, `phone` y `contact_id`. Un objeto JSON con una clave repetida, en cualquier nivel, da `400 ghl_invalid_payload`: el adaptador nunca elige en silencio cuál de las dos vale.
- **Frescura.** No hay ventana: GHL no manda la hora del envío (`date_created` es el alta del contacto). La defensa contra un replay es el token.

## Configuración

- `GHL_PRECHECKOUT_ADAPTER_ENABLED`, `false` por defecto. Con `false`, la ruta responde `503`.
- Prendido, el bridge no arranca si falta alguna de estas condiciones:
  - manifiesto v2 (`INSTANCE_MANIFEST_PATH`);
  - `"intencion"` en `eventos`;
  - `[adaptadores.ghl]` con al menos un formulario;
  - un token de 32 caracteres o más, distinto de todo otro secreto y valor de texto de la configuración del bridge (`LEAD_PRECHECKOUT_SECRET`, `CHATWOOT_WEBHOOK_SECRET`, el token del primer contacto, los de Hotmart, Slack, Supabase, Hermes, OpenRouter, etc.): lo lee cualquier usuario de la subcuenta de GHL, y repetido le daría esa otra autoridad;
- Apagado, ninguna de esas condiciones se evalúa: un runtime sin token ni manifiesto arranca igual que hoy.
- No depende de `LEAD_PRECHECKOUT_ENABLED` ni de su secreto.
- `/ready` agrega `ghl_precheckout_adapter: enabled:<n>-forms` solo con el flag prendido, y nunca responde `503` por el flag. Con `landing_por_formulario` (abajo) agrega además `ghl_form_landings: <modo>:<n>`, también solo con el flag prendido y sin los ids.
- La guarda del riesgo no depende del flag: cuelga de que el manifiesto tenga `[adaptadores.ghl]` (abajo).

```toml
eventos = ["carrito", "pago_fallido", "compra", "entrante", "intencion"]

[adaptadores.ghl]
formularios = ["EgDqRl2xWc59YjVW1q8W", "Om5FpIg5Sr5ce7nSkuPy"]   # attributionSource.mediumId; 20 alfanuméricos
# Opcionales, las dos o ninguna (1.4.0): en qué landing vive cada formulario.
landing_por_formulario = { Om5FpIg5Sr5ce7nSkuPy = "alimenta-tu-tiroides-d" }
landing_por_formulario_modo = "sombra"   # o "activo"
```

### La landing de un formulario declarado (1.4.0)

`attributionSource.url` es la página donde **empezó la visita**, no siempre la del formulario. Medido en ATT1 el 2026-10-08, con los envíos de GHL cruzados contra la base por huella:

- dos de los 14 envíos reales del formulario de la landing B (`UHTaDn8feKiqALhjGFFF`) llegaron con la URL de la landing D, donde esa gente había entrado por un anuncio. El adaptador les dio la oferta de la D, y el carrito de la oferta de la B de una de ellas no cruzó;
- un envío del formulario de la landing D (`Om5FpIg5Sr5ce7nSkuPy`) llegó con la URL de una página que no es landing del manifiesto, y quedó en `422 ghl_landing_unknown`. Su carrito, 41 minutos después, figuró «sin formulario».

El formulario sí dice dónde se llenó. `landing_por_formulario` va del id del formulario al `landing_id` de una oferta de `[[hotmart.ofertas]]`, y `landing_por_formulario_modo` dice qué hace el adaptador con eso:

| Modo | La landing sale de | El log (`form_landing=`) |
|---|---|---|
| sin la clave | la URL, como antes | `-` |
| `sombra` | la URL, como antes: el evento y la respuesta no cambian | `would_fix:<landing_id>` cuando el formulario la habría cambiado, también si la URL sola da `ghl_landing_unknown` o `ghl_landing_ambiguous` |
| `activo` | el formulario declarado | `fixed:<landing_id>` cuando difiere de la URL o la URL no la resuelve |

- Si las dos coinciden, el log dice `same`. Un formulario que no está declarado sigue por la URL (`-`): así va uno que vive en más de una página, como `EgDqRl2xWc59YjVW1q8W` (en ads-a y en org-a).
- **La atribución sigue saliendo de la query de `attributionSource.url`**, también cuando la landing sale del formulario: es la del anuncio por el que llegó la visita. Una URL que no se puede partir deja la atribución de la query vacía (el `fbclid` del objeto sigue valiendo) y nunca da `500`.
- El manifiesto no carga si una de las dos claves falta, si un formulario declarado no está en `formularios`, o si el `landing_id` no es el de exactamente una oferta. Un binding armado de otra forma, al que le falte esa landing, no cae en silencio a la URL: en `activo` da `422 ghl_landing_unknown` y en `sombra` sigue con la URL; en los dos el log dice `form_landing_missing:<landing_id>`.
- **Cómo se prende:** primero `sombra`. Las líneas `would_fix` (warning) dicen cuántos envíos se habrían corregido y cuáles. Después, `activo`.
- **Vuelta atrás:** sacar las dos claves y redesplegar. Recién después se puede volver a una versión anterior a la 1.4.0, porque el parser de esa versión no conoce las claves y no carga un manifiesto que las tenga.

### La aceptación escrita del riesgo

El token es la única barrera del adaptador ([Riesgos](#riesgos)). Para que las intenciones que admite se usen como permiso de contacto o como audiencia, el responsable de la instancia lo acepta por escrito en el manifiesto, con tres claves opcionales en `[adaptadores.ghl]`:

```toml
[adaptadores.ghl]
formularios = ["EgDqRl2xWc59YjVW1q8W"]
riesgo_aceptado_por = "<COMPLETAR: nombre de quien decide>"
riesgo_aceptado_el = 2026-10-01            # fecha TOML, sin hora
riesgo_contrato = "ghl-precheckout-adapter-v1"
```

El marcador entre `<` y `>` no carga: se reemplaza por el nombre de quien decide.

- **Todas o ninguna.** Con una o dos de las tres, el manifiesto no carga.
- `riesgo_aceptado_por` es el nombre de quien decide, sin `<` ni `>`: el marcador del ejemplo copiado sin editar no carga.
- `riesgo_aceptado_el` es una fecha TOML: un texto o una fecha con hora no cargan. Es el día en que se aceptó, así que no puede ser posterior a hoy (con un día de margen sobre la fecha UTC, por quien firma al este de UTC).
- `riesgo_contrato` tiene que ser `ghl-precheckout-adapter-v1`, el contrato vigente. Otro valor es un error de carga: una aceptación escrita contra otra versión de este contrato tiene que verse, no degradar en silencio.
- No hay una clave de estado: la presencia completa es la aceptación. No caduca ni se ata a la lista de formularios (sumar un formulario ya es un cambio firmado del manifiesto).
- El producto solo la lee. La escribe a mano quien decide, en el repo de la instancia; ningún código del producto la genera.

**Qué bloquea la falta de aceptación.** La guarda cuelga de la sección y no de `GHL_PRECHECKOUT_ADAPTER_ENABLED`: apagar el flag no saca de la base las intenciones que el adaptador ya admitió.

| Manifiesto | Qué pasa |
|---|---|
| Sin `[adaptadores.ghl]`, sin `intencion` o sin `precheckout` ni `pago_fallido` prendidos | No aplica. `/ready` no suma la clave |
| Sin `[adaptadores.ghl]`, con `intencion` y `precheckout` o `pago_fallido` prendido | Arranca, con un warning en cada arranque, y `/ready` dice `ghl_adapter_risk: no_adapter_section`. No bloquea: si la instancia usó el adaptador, sus intenciones siguen en la base y estos flujos las tratan como las de una landing |
| Con la sección, sin aceptación | No arranca con `flujos.precheckout` ni `flujos.pago_fallido` en `true` (el pago fallido concede el permiso desde la intención en cualquier `audience_mode`). Con `LANCEMOS_PILOT_BOUNDARY_ENABLED`, tampoco arranca si el scope del piloto de `LANCEMOS_PILOT_SCOPE_KEY` es de audiencia `consented_intent` o `consented_intent_in_cohort`, ni si ese modo no se puede leer. `/ready` dice `ghl_adapter_risk: not_accepted` |
| Con la sección y la aceptación | Esos flujos y esas audiencias arrancan. `/ready` dice `ghl_adapter_risk: accepted:<fecha>:<contrato>` |

- **La guarda de audiencia lee la base.** El `audience_mode` vive en `pilot_scope_versions`, que el bridge no puede leer por PostgREST. Lo lee con `get_lancemos_pilot_scope_audience_mode(text, integer)` (migración `20261001000300`, solo para `service_role`), que devuelve el modo de una versión publicada o `null`. Se lee en el arranque, antes de levantar cualquier worker, y otra vez en `/ready`. Con la aceptación, sin la sección o sin la frontera del piloto no se lee nada.
- **Falla cerrado.** Solo `manual_cohort` pasa. Una audiencia con consentimiento es `ghl_adapter_risk_not_accepted`; una lectura que falla, un scope sin publicar (`null`), un modo desconocido o un bridge sin Supabase son `ghl_adapter_risk_audience_unavailable`. En el arranque, el bridge no arranca; en `/ready`, `503` con ese `detail`. El chequeo va después del estado del scope del piloto: un scope sin configurar sigue respondiendo su motivo de siempre.
- **Quién aceptó no sale en `/ready`.** La clave lleva la fecha y el contrato. El nombre va solo al log de arranque: un warning por arranque, `ghl_adapter_risk acceptance=accepted by=… on=… contract=…`, o `acceptance=absent …` sin aceptación.
- `instance_cli validate` informa la aceptación (quién, cuándo, qué contrato). Un flujo bajo la guarda prendido con la sección y sin aceptación es un **error**, no un aviso: ese manifiesto no arranca nunca. Con la sección, avisa además que quitarla no saca las intenciones de la base.
- **Orden de despliegue.** Un bridge 1.2.0 no carga un manifiesto con las claves nuevas (la sección solo aceptaba `formularios`). Primero la migración `20261001000300` y la imagen 1.3.0, después el manifiesto con la aceptación.

## Forma de entrada (medida)

Hay dos capturas del 2026-09-29, anonimizadas, en `tests/fixtures/ghl/`. Cada una es un sobre con `_capture` (origen, fecha, qué es, qué se anonimizó y qué relaciones entre los objetos de atribución se midieron en el original), `headers` (los que mandó GHL) y `payload` (el cuerpo tal cual). El adaptador solo ve `payload`.

- **El cuerpo.** Es un objeto plano con los campos estándar del contacto (`contact_id`, `full_name`, `email`, `phone`, `date_created`, `tags`, `country`, `timezone`, `location`), más `workflow`, `triggerData`, `customData` y tres objetos de atribución:
  - `attributionSource`, de primer nivel: el envío que disparó el workflow. En el envío real de `ads-a` viene con `url`, `medium = "form"`, `mediumId` y un `fbEventId` propio del envío (distinto del del primer toque);
  - `contact.attributionSource`: el primer toque del contacto;
  - `contact.lastAttributionSource`: el último toque.
- **La prueba del editor de GHL.** Llega con `attributionSource = {}`. No es un envío.
- **Campos personalizados.** Cuando el workflow agrega campos personalizados, van como claves de primer nivel con el nombre visible del campo.
- **Datos que no sirven.**
  - `country` dice `US` para teléfonos de México, así que no sirve para el país.
  - Los campos estructurados de UTM pierden datos: GHL guarda `campaign` en minúsculas en el primer toque, y `utm_id` solo existe en la URL.

## Mapeo

| `lead.precheckout` | De dónde sale | Regla |
|---|---|---|
| `id` | aleatorio | ULID nuevo en cada traducción (`generate_issuance_ulid`). No sale de ningún campo de GHL: ver [Reintentos](#reintentos) |
| `event`, `version` | fijos | `lead.precheckout`, `1.1.0` |
| `created_at` | reloj del bridge | Momento de la traducción, en UTC con `Z` |
| `source.system` | fijo | `landing` (lo exigen el parser y la RPC). La procedencia no va en el evento: desde el 30/11 (propuesto) el payload canónico que guarda la base lleva `source.ingress = ghl_adapter:<formulario>`, y el de un formulario propio `own_form:<clave>` (`own-forms-v1`, «Procedencia») |
| `source.site`, `source.landing_id` | `attributionSource.url`; en modo `activo`, el formulario declarado en `landing_por_formulario` ([arriba](#la-landing-de-un-formulario-declarado-140)) | Host en minúsculas y ruta, sin query ni fragmento, comparados exactos contra `[[hotmart.ofertas]]` con una barra final tolerada de los dos lados (en la URL del envío y en la `url` de la oferta, que el manifiesto acepta con barra). Sin coincidencia: `422 ghl_landing_unknown`; más de una: `422 ghl_landing_ambiguous` |
| `source.page_url` | la oferta resuelta | `https://<host><ruta>` de la oferta del manifiesto: la query del envío (`?test=yes`, UTM) no pasa |
| `source.aliado` | manifiesto | `instancia.marca` |
| `data.buyer.name` | `full_name`, si falta `first_name` + `last_name` | Sin lo que la base no guarda (abajo) y recortado; vacío: `400` |
| `data.buyer.email` | `email` | Recorte y minúsculas; fuera de forma, de más de 254 caracteres (el tope de una dirección SMTP; pasados ~2,7 KB no entra en la fila del índice `purchase_intents_one_observed_email_idx` y la RPC fallaría en cada entrega), o con algo que la base no guarda: `400` (nunca se reescribe a otra dirección) |
| `data.buyer.phone`, `phone_country_code`, `phone_national` | `phone` | `phonenumbers` sin región por defecto, después de normalizar el móvil mexicano con el `1` heredado (abajo). `phone` es el E.164 de `phonenumbers`; `phone_country_code`, el código de país; `phone_national`, los dígitos de `phone` que siguen al código. Un número que no se puede parsear, inválido, o de menos de 8 o más de 15 dígitos en total (`phonenumbers` da válidos números de 7, como los de Niue, y la RPC exige `^[1-9][0-9]{7,14}$`): `422 ghl_phone_unusable`, porque la admisión portable 1.1.0 los rechaza en cada entrega. Fuera de eso, el número se manda como lo guardó GHL: no se inserta el `9` de Argentina |
| `data.checkout_country` | región del teléfono | `{iso, source: "phone_country_code"}` |
| `data.product` | `[hotmart]` | `hotlink`, `product_name`, `precio`, `moneda`; `id = null` |
| `data.offer.code`, `data.checkout_url` | la oferta resuelta | `https://pay.hotmart.com/<hotlink>?off=<oferta>` |
| `data.attribution.utm_*` | query de `attributionSource.url` | Decodificada; `""` si falta. Nunca de los campos estructurados de GHL |
| `data.attribution.sck` | query de `attributionSource.url` | Ver abajo |
| `data.attribution.fbclid` | query de `attributionSource.url`; si no está, `attributionSource.fbclid` | Gana el de la URL, que es el que ve la landing. `""` si no hay ninguno |
| `data.attribution.referrer` | `attributionSource.referrer` | `""` si es `null` |
| `data.consent` | manifiesto | `marketing_optin = true`, `whatsapp_contact = true`, `copy_version = [consentimiento].copy_version` |
| `dedupe_key` | derivado | `<site>:<oferta>:<email normalizado>` |

### Lo que la base no guarda

`U+0000` no entra en un texto de `jsonb` (la RPC falla con `22P05`) y un surrogate suelto no se codifica en UTF-8. El parser deja pasar los dos, así que un evento con uno fallaría en cada entrega: `503`, y GHL reintentaría sin fin. Cualquiera los pone en la URL de la landing (`?utm_campaign=%00`). El adaptador los quita del nombre y de toda la atribución (`utm_*`, `sck`, `fbclid`, `referrer`) y conserva el lead; un email con uno de ellos da `400`. Los demás caracteres de control pasan como vienen, igual que por `/webhooks/lead`: la base los guarda.

### Móviles de México con `+521`

México dejó de marcar el `1` de los móviles en 2019, y `phonenumbers` 9.0.37 da inválido un `+521` seguido de 10 dígitos (y válido el mismo número sin el `1`). Antes de validar, `+521` seguido de exactamente 10 dígitos pasa a `+52` seguido de esos 10. Es traducción de formato, no una decisión comercial: sin ella, un lead mexicano guardado así por GHL se perdería entero con `422`. Ningún otro prefijo se reescribe. Las otras fuentes del mismo teléfono no normalizan: ver [Riesgos](#riesgos).

### El `sck`

Es el port literal del compositor del core de Lancemos (`readSck` y `sanearCampoSck`, estándares E01, E02, E10 y E13), así el link del agente conserva la misma etiqueta que habría compuesto la landing:

- **Con alguna UTM**, `utm_id` incluido: `utm_source~utm_term~utm_content~utm_medium~utm_campaign`, y `~utm_id` al final si vino. Las posiciones vacías se mantienen. Saneo de cada campo:
  - NFD sin diacríticos y sin caracteres de control;
  - `~` pasa a `-` y los espacios a `-`;
  - se elimina todo lo que quede fuera de `[A-Za-z0-9._~-]`;
  - se colapsan los guiones repetidos y se recortan en los bordes.
- **Sin UTM**: el `sck` de la URL, con controles quitados, espacios colapsados y recortado.
- **Sin ninguna de las dos**: `""`. No se inventa atribución.

El adaptador no valida el alfabeto ni el largo. La emisión del link descarta un `sck` fuera de `[A-Za-z0-9._|~-]{1,255}` y lo registra, igual que para una landing. La prueba son los vectores capturados del core (`tests/fixtures/lancemos_core_sck_*.json`).

## Qué no hace

- No lee `contact.attributionSource` (primer toque), ni `contact.lastAttributionSource`, ni los campos estructurados de UTM.
- No usa `fbEventId` para nada.
- No lee los tags (en la subcuenta de ATT1 los pone la automatización de recuperación de GHL), ni los campos personalizados, ni `country`, `timezone`, `contact_source` o `customData` fuera de `setter_token`.
- No acepta la prueba del editor de GHL ni cualquier POST sin `attributionSource` de primer nivel: `422 ghl_not_a_form_submission`.
- No trata distinto los envíos con `?test=yes`: son intenciones reales.
- No reintenta: si la admisión responde `503`, reintenta GHL.
- No verifica el envío contra GHL (no lee el contacto por la API de GHL).

## Respuestas

| HTTP | Cuándo |
|---|---|
| `200` | `received`, `duplicate` o `conflict`, con el cuerpo de `/webhooks/lead`: `status`, `delivery_id`, `purchase_intent_id`, `activation_authorized = false`, `contact_authorized = false`. Es el mismo con el primer contacto prendido: el resultado del plan no viaja a GHL |
| `400` | JSON inválido (`ghl_invalid_json`); una clave repetida, un cuerpo que no es un objeto, o faltan `contact_id`, `email`, `phone` o el nombre (`ghl_invalid_payload`); `Content-Type` distinto (`invalid_ghl_transport`). Sin header, todo lo que impide leer el cuerpo (JSON inválido, clave repetida, no es un objeto, `Content-Type`) es `401`: el token todavía no se leyó |
| `401` | Token ausente o distinto, o sin header un cuerpo que no se puede leer (`invalid_adapter_token`) |
| `413` | Cuerpo mayor a 64 KiB (`ghl_adapter_body_too_large`), con el header correcto; sin header, `401` |
| `422` | `ghl_not_a_form_submission`, `ghl_form_not_allowed`, `ghl_landing_unknown`, `ghl_landing_ambiguous`, `ghl_phone_unusable` o `ghl_translation_rejected`. Ninguno toca la base |
| `503` | Adaptador apagado (`ghl_precheckout_adapter_not_enabled`), base no configurada (`supabase_not_configured`) o admisión no disponible (`ghl_precheckout_persist_unavailable`) |

## Reintentos

Cada entrega, reintento de GHL incluido, es una submission nueva con su propio `id` aleatorio y su propio `created_at`. La admisión la enlaza a la misma intención viva (misma oferta, mismo email y mismo teléfono): responde `received`, no crea otra intención y no deja ninguna fila en `precheckout_submission_conflicts`. Las dos submissions quedan válidas para el consentimiento.

El `id` no puede ser determinista. Con el mismo `id` y otro `created_at`, la admisión inserta un conflicto en `precheckout_submission_conflicts`, y `_portable_consented_intent_reason` (migración `20260930000100`) descarta para siempre toda submission con un conflicto sin resolver. Nada resuelve esos conflictos, y de esa función dependen el permiso del pago fallido y la audiencia del piloto (migración `20260930000300`): un reintento de GHL dejaría a esa persona sin contacto.

El costo es que la base no distingue un reintento de un segundo envío del mismo contacto: los dos suman una submission a la intención.

## Logs

Una línea por pedido: resultado, motivo (en un `401` sin header por un cuerpo ilegible, `invalid_adapter_token/<motivo real>`), id del formulario, landing, oferta, `delivery_id`, región del teléfono (también en `ghl_phone_unusable`), si hubo UTM o fbclid y, al final, `form_landing=` con lo que hizo la landing declarada del formulario (`-`, `same`, `would_fix:<landing_id>`, `fixed:<landing_id>` o `form_landing_missing:<landing_id>`). Un envío que no queda admitido (toda respuesta distinta de `200`, salvo el adaptador apagado) sale como warning: el bridge no configura logging, y bajo uvicorn solo los warnings llegan a la salida del contenedor. La admisión sale como info, salvo cuando el formulario cambia o habría cambiado la landing (`would_fix`, `fixed`, `form_landing_missing`): esa también sale como warning, porque es lo que se cuenta para decidir si se pasa a `activo` y, después, cuántas veces corrige. Con el primer contacto prendido hay una segunda línea, con el resultado del plan (ids y códigos; warning solo si el plan falló). Nunca el nombre, el email, el teléfono, la IP, el `userAgent`, `contact_id`, el `fbclid`, `fbEventId`, la query, el token ni el cuerpo.

## Riesgos

- **El token es la única barrera.** Con el token, cualquiera admite intenciones con `whatsapp_contact = true` para cualquier teléfono, y una intención que entró por el adaptador no se distingue en la base de la de una landing (`source.system` es `landing` en las dos). Mientras esas intenciones no disparen mensajes, el daño se limita a filas en la base. Por eso es **condición para prender** `[flujos].precheckout` (el primer contacto del formulario), `[flujos].pago_fallido` (que concede el permiso desde la intención) o una audiencia `consented_intent` o `consented_intent_in_cohort`, una de estas dos cosas:
  - una verificación fuera de banda de cada envío: leer el contacto por la API de GHL con `contact_id` y comparar teléfono y email. No existe todavía;
  - la aceptación explícita del riesgo por el responsable de la instancia, por escrito en el manifiesto ([La aceptación escrita del riesgo](#la-aceptación-escrita-del-riesgo)).

  El arranque y `/ready` hacen cumplir las tres partes de la condición: los dos flujos con el manifiesto solo, y la audiencia leyendo el scope del piloto en la base. La guarda de audiencia mira el scope de `LANCEMOS_PILOT_SCOPE_KEY`; el del primer contacto no hace falta mirarlo, porque sin aceptación `flujos.precheckout` no arranca.
- **Quitar la sección no saca las intenciones de la base.** La guarda cuelga de `[adaptadores.ghl]`. Una instancia que usó el adaptador y después quita la sección deja de estar bajo la guarda, y las intenciones que el adaptador ya admitió siguen vivas y se tratan como las de una landing. El bridge lo avisa (`ghl_adapter_risk: no_adapter_section`, con un warning en cada arranque) solo si la instancia recibe `intencion` y tiene prendido `precheckout` o `pago_fallido`. No lo avisa una instancia sin la sección que tenga solo `carrito` con un scope de audiencia con consentimiento: detectarlo exigiría leer la base en instancias que nunca declararon el adaptador. La sección no se quita con intenciones vivas admitidas por el adaptador.
- **Una base que no responde al arrancar.** Con la sección, sin aceptación y la frontera del piloto prendida, el arranque depende de leer el scope: si la base no responde, el bridge no arranca y el orquestador lo reinicia hasta que responda. Lo mismo pasa con una base sin la migración `20261001000300`.
- **El móvil mexicano normalizado y las fuentes que no normalizan.** La intención de un `+521…` queda con `normalized_phone = 52…`, sin el `1`. Hotmart guarda los dígitos tal cual (`hotmart.normalize_phone`) y el `wa_id` de WhatsApp de un móvil mexicano lleva el `1`. Hasta la migración `20261001000100` el permiso del pago fallido, la audiencia y la correlación comparaban el teléfono exacto, y ese lead quedaba sin contacto, sin aviso. Desde esa migración el runtime portable compara las dos formas (`52…` ≡ `521…`, `54…` ≡ `549…`) sin reescribir lo guardado: ver [commercial-ally-runtime-v1.md](commercial-ally-runtime-v1.md#equivalencia-de-teléfonos-de-whatsapp-2026-10-01-migración-20261001000100). Con qué forma se manda sale de una medición del 2026-10-01 sobre el Chatwoot de producción, en otro inbox; en ATT1 se confirma en el E2E.
- **El contacto que vuelve.** La admisión reusa la intención viva sin actualizar `purchase_intents.submitted_at`, y la correlación del pago filtra por esa fecha (migración `20260820000100`). Un contacto que vuelve a enviar el formulario después de `max_lookback`, con una intención viva, no correlaciona. Es del producto y le pasa igual a una landing directa; el adaptador no lo empeora ni lo arregla.

## Prueba de conformidad

Es la condición para prenderlo.

- **Fixtures.** Cada envío real capturado, anonimizado y con fecha y origen, es un fixture en `tests/fixtures/ghl/`. Las variantes de prueba se derivan de ellos: cambiar `mediumId`, quitar un campo, mover un objeto de atribución real, repetir la entrega, repetir una clave. Nunca un payload de GHL escrito de cero.
- **Lo que verifica la suite:**
  1. el evento que produce, con el reloj fijo, pasa `parse_lead_precheckout` con el binding de la instancia y, salvo el `id` aleatorio, es igual a su golden (`tests/fixtures/ghl/expected/`);
  2. la landing y la oferta resueltas son las de la URL o, con `landing_por_formulario` en `activo`, las del formulario declarado; en `sombra` el evento es el mismo que sin la clave;
  3. dos traducciones del mismo cuerpo dan `id` distintos y válidos (ULID de 26 caracteres, Crockford);
  4. un formulario fuera de la lista, una landing desconocida, un teléfono inutilizable o una clave repetida dan `4xx` sin tocar la base;
  5. contra la RPC real (PGlite, `tests/sql/followup_engine/validate_ghl_precheckout_adapter.mjs`): dos entregas del mismo golden producen dos submissions de la misma intención, cero filas en `precheckout_submission_conflicts`, y el envío sigue elegible para el consentimiento (`consented_intent_ok`). Un caso de control con el mismo `id` y otro `created_at` sí deja el conflicto, y documenta por qué el `id` no puede ser determinista.
- **Envío nuevo.** Uno que la suite no acepte se agrega como fixture antes de cambiar el adaptador.
- **Los teléfonos de los fixtures no son reservados.** Conservan región, validez, tipo y largo, así que son números marcables en rangos reales (un fijo argentino, un número mexicano de la característica 475, y en las variantes de las pruebas, uno de Roma): pueden ser de terceros. Un fixture de GHL, o una variante, se reproduce contra un bridge real solo sin salida posible: todos los `[flujos]` en `false` y `DURABLE_OUTBOUND_ENABLED=false`. En un stack que pueda mandar mensajes (el primer contacto del formulario, `PORTABLE_PRECHECKOUT_FIRST_CONTACT_ENABLED`), no se reproduce: se captura un envío propio con un teléfono de prueba.

## Lo que este contrato no sabe todavía

- Si todo envío real trae `attributionSource` de primer nivel: hay uno medido.
- Si la acción *Webhook* estándar acepta headers.
- Cuándo reintenta GHL y ante qué códigos.
- Con qué forma guarda GHL los móviles de México (`+52` o `+521`): la única captura mexicana viene sin el `1`. Tampoco cómo llega ese mismo móvil en el pago fallido de Hotmart del producto de ATT1: no hay un evento capturado. El runtime portable compara las dos formas (ver [Riesgos](#riesgos)).
- Qué hace el formulario después del envío: si abre el checkout.
- Si el formulario `Om5FpIg5Sr5ce7nSkuPy` (landing `-d`) muestra la aclaración de `att1-whatsapp-contact-v1`.
