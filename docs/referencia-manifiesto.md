# Referencia del manifiesto de instancia (`instancia.toml`, esquema `setter-instancia/v2`)

Para quien instala el setter en un negocio nuevo. El manifiesto describe **una instancia**: una aliada, con su número de WhatsApp, su producto y sus ofertas. Vive en la raíz del repo privado de la instancia. **Ningún campo es secreto:** tokens, hottok y claves van en las variables del servicio, nunca acá.

Se valida sin red ni secretos:

```sh
uv run python -m bridge.instance_cli validate <carpeta-de-la-instancia>
```

Sale con 0 si es válido y con 1 si no, y dice en castellano qué campo está mal y por qué. También lista qué flujos se pueden prender y qué le falta a cada uno, y si `[adaptadores.ghl]` tiene la aceptación del riesgo.

El formato es TOML: lo lee la biblioteca estándar de Python, sin dependencias, y no convierte en booleano un código de oferta como `no` u `off`. Un ejemplo completo y real es el manifiesto de ATT1 en `tests/fixtures/instances/att1/instancia.toml`.

## Nivel superior

| Campo | Qué es | Si está mal |
|---|---|---|
| `schema` | Siempre `"setter-instancia/v2"` | No carga |
| `producto` | Versión del setter que usa la instancia, `"v1.0.0"`. Es el tag de la imagen que se despliega | No carga |
| `eventos` | Qué hechos le llegan a esta instancia: `intencion` (formulario de la landing, directo por `/webhooks/lead` o por el adaptador de GHL), `carrito` (abandono en Hotmart), `pago_fallido`, `compra`, `entrante` (mensaje de WhatsApp), `ficha_impresa` (la ficha de pago en efectivo, `PURCHASE_BILLET_PRINTED`) | Un evento desconocido no carga. Un evento ausente deja apagados los flujos que dependen de él |

## `[instancia]`

| Campo | Qué es | Ejemplo |
|---|---|---|
| `tenant_ref` | La empresa que opera la instancia | `"lancemos"` |
| `ally_ref` | La aliada. Es la identidad de la instancia | `"att1"` |
| `funnel_ref` | El embudo dentro de la empresa. Junto con `tenant_ref` y `binding_version` forma la clave del binding en la base | `"att1"` |
| `binding_version` | Sube cuando cambia algo del binding que la base tiene que registrar | `1` |
| `marca` | Cómo se nombra a la aliada en los mensajes del sistema | `"Dra. Nina Garza"` |
| `zona_horaria` | Zona IANA de la aliada; ordena horarios y reportes | `"America/Mexico_City"` |

Los `*_ref` son slugs: minúsculas, números y guiones.

## `[hotmart]`

| Campo | Qué es |
|---|---|
| `product_id` | ID numérico del producto en Hotmart |
| `hotlink` | El código del checkout (`pay.hotmart.com/<hotlink>`) |
| `product_name` | Nombre del producto tal como lo nombra la aliada |
| `moneda` | Tres letras mayúsculas: `"USD"` |
| `precio` | Texto decimal (`"47"`) o entero. Un número con decimales de TOML (`47.0`) no se acepta, para no perder precisión |
| `ofertas_no_sumables` | Opcional (G1-06 E1). Lista de códigos de oferta del producto en Hotmart que la instancia deja afuera a propósito (en ATT1, la de la recuperación de GHL y la del order bump: `["83utgyow", "aqfwecjt"]`). No puede repetir un código ni nombrar una oferta declarada (acá o en otro producto con el mismo producto de Hotmart). Solo lo lee la lectura de ofertas del Automation Expert (`read_hotmart_offers`), que las marca `no_sumable`; no cambia el binding. Vale igual en `[productos.hotmart]` |

### `[[hotmart.ofertas]]`, una por cada landing

| Campo | Qué es |
|---|---|
| `codigo` | El `off=` de Hotmart |
| `site` | Slug del sitio de la landing |
| `landing_id` | Slug de la landing dentro del sitio |
| `url` | `https://host/ruta` de la landing, sin query ni fragmento |
| `origen` | `pauta`, `organico` u `otro`. Es lo que después separa ventas de anuncios y orgánicas |
| `por_defecto` | Exactamente una oferta lleva `true`: es la del link cuando no se sabe qué landing vio la persona |

Reglas: al menos una oferta, códigos sin repetir y una sola oferta por landing. El link de pago se arma con la oferta de la landing que vio la persona. Una oferta que no está en esta lista nunca sale en un link, salvo una **sumada** desde la página de aprobación (instance-offer-additions-v1, con `AGENT_OFFER_ADDITIONS_ENABLED`): el bridge la suma encima de esta lista, al final, sin tocar el archivo.

**Declarar una oferta sumada.** Si un PR pasa al manifiesto una oferta que se sumó desde la página, va **al final de la lista, en el orden en que se sumaron y con la misma landing** (`site`, `landing_id` y `url`): así queda absorbida y el binding de la base no cambia. Puesta en otro lugar o con otra landing, choca con la base y el `/ready` del bridge da 503. `scripts/add_instance_offers.py --verificar` dice de cada sumada si es de la página, absorbida o choca ([`instalar.md`](instalar.md), paso 9).

## `[chatwoot]`

| Campo | Qué es |
|---|---|
| `account_id` | Cuenta de Chatwoot de la aliada |
| `inbox_id` | Inbox de WhatsApp de la aliada |
| `equipo_derivacion` | Opcional. Team de Chatwoot al que se derivan las conversaciones que necesitan una persona |

## `[inbound]` y `[consentimiento]`

| Campo | Qué es |
|---|---|
| `inbound.scope_key` / `scope_version` | El alcance con el que se admiten mensajes entrantes. Cambiar la versión obliga a registrar el alcance nuevo en la base |
| `consentimiento.copy_version` | Versión del texto de consentimiento de contacto por WhatsApp que ve la persona en el formulario |
| `consentimiento.ok_del_cliente` | Opcional (desde F-151). El permiso de WhatsApp de la aliada para los flujos con permiso de compra, `{ quien = "…", medio = "…", fecha = "AAAA-MM-DD" }`: quién lo dio, por qué medio y desde qué fecha. El Automation Expert lo lee en `list_flows` (`client_ok`) y lo copia a cada flujo nuevo que lo exige, en vez de preguntarlo cada vez. Las mismas reglas que el `ok_del_cliente` de una propuesta: `quien` y `medio` de hasta 120 caracteres, y una fecha que existe; si no se cumplen, el bridge no arranca. Sin el campo, el agente lo busca en la última propuesta publicada o lo pregunta |

Ejemplo (el de Maribel, 01/11):

```toml
[consentimiento]
copy_version = "maribel-whatsapp-contact-v1"
ok_del_cliente = { quien = "los clientes de Maribel al llenar el formulario de la landing", medio = "checkbox de consentimiento de WhatsApp del formulario de la landing", fecha = "2026-09-01" }
```

## `[plantillas]`

Una entrada por cada plantilla de Meta, con `{ nombre = "...", idioma = "es_MX" }`. Los lugares posibles son `precheckout`, `carrito`, `pago_fallido`, `reactivacion`, `descuento`, `ficha`, `ficha_vence_manana`, `ficha_vence_hoy` e `identidad`. El nombre y el idioma tienen que ser **exactamente** los aprobados en Meta: una plantilla aprobada en otro idioma es otra plantilla. Una plantilla que todavía no existe se omite, y el flujo que la usa no se puede prender.

Las plantillas de primer contacto (`precheckout`, `carrito` y `pago_fallido`) aceptan una clave opcional, `parametros`: las variables del cuerpo aprobado, en el orden en que la plantilla las numera.

```toml
carrito = { nombre = "att1_carrito_abandonado_01", idioma = "es_MX", parametros = ["nombre"] }
```

| Valor | Qué va en esa variable |
|---|---|
| `"nombre"` | El nombre con que se saluda a la persona: el saludo que calcula el envío si lo hay, o el nombre completo que trajo el evento |
| `"producto"` | El nombre del producto que guardó el caso de recuperación |

- Van una o dos variables, sin repetir. `["nombre"]` llena solo `{{1}}`; `["producto", "nombre"]` pone el producto en `{{1}}` y el nombre en `{{2}}`.
- Sin `parametros` vale `["nombre", "producto"]`, que es lo que el bridge manda hoy.
- La lista tiene que coincidir con el cuerpo aprobado en Meta: si la plantilla tiene una sola variable y se le mandan dos, Meta puede rechazar el envío. El bridge no lo verifica contra el catálogo al arrancar. Con `DURABLE_APPROVED_TEMPLATE_DIRECT_ENABLED=true` el dispatcher lo verifica en cada envío: lee el catálogo del inbox y, si los marcadores del cuerpo no son exactamente los declarados, no manda y deja `approved_template_mismatch` ([approved-template-direct-dispatch-v1.md](contracts/approved-template-direct-dispatch-v1.md)).
- Si una variable declarada llega vacía (un carrito sin nombre), el envío se bloquea con `template_parameters_missing`. Una variable que la plantilla no declara no se exige.
- El bridge usa las de `carrito`, las de `pago_fallido` y, con `PORTABLE_PRECHECKOUT_FIRST_CONTACT_ENABLED`, las de `precheckout` (el primer contacto del formulario).
- `reactivacion` y `descuento` arman sus variables en su propio código: `parametros` ahí no carga. La de `descuento` es la plantilla del seguimiento con cupón (1.5.0): `{{1}}` es el nombre, `{{2}}` el producto y, si el texto también lleva el código, `{{3}}` el cupón. El cupón va siempre en el botón de URL, que es uno solo y apunta a `https://pay.hotmart.com/{{1}}`.

Con `carrito` o `pago_fallido` en `true` y la salida por WABA, el bridge no arranca si las variables del servicio no nombran la misma plantilla que el manifiesto: `WABA_FIRST_TOUCH_TEMPLATE_NAME` tiene que ser `carrito.nombre`, `WABA_PAYMENT_FAILURE_TEMPLATE_NAME` tiene que ser `pago_fallido.nombre` (si está definida) y `WABA_TEMPLATE_LANGUAGE` tiene que ser el `idioma` de las dos. Por eso `carrito` y `pago_fallido` prendidos a la vez tienen que estar aprobadas en el mismo idioma. Con el flujo en `false`, sus `parametros` no se usan.

**`ficha` tiene su propio vocabulario**: `parametros` elige de `"nombre"`, `"producto"`, `"tienda"` (la de la fila de `[[ficha.medios]]`, por ejemplo OXXO) y `"vencimiento"` (la fecha en español, «jueves 22 de octubre»), de una a cuatro. Sin `parametros` vale `["nombre", "producto", "tienda", "vencimiento"]`, el orden de la plantilla aprobada de ATT1. Su botón de URL es el de la ficha y su base la da la fila (`boton_prefijo`). Con `PORTABLE_HOTMART_PAYMENT_SLIP_ENABLED`, `WABA_PAYMENT_SLIP_TEMPLATE_NAME` tiene que ser `ficha.nombre` ([portable-payment-slip-first-contact-v1.md](contracts/portable-payment-slip-first-contact-v1.md)).

**`ficha_vence_manana` y `ficha_vence_hoy` son los recordatorios del vencimiento** (C2, el día anterior, y C3, el día del vencimiento; desde la 1.13.0). Opcionales, y solo con `ficha`: uno sin `[plantillas].ficha` no carga. Usan el vocabulario de `ficha` y el mismo botón; sin `parametros` valen el orden de las plantillas aprobadas de ATT1: `["nombre", "tienda", "producto", "vencimiento"]` para `ficha_vence_manana` y `["nombre", "tienda", "producto"]` para `ficha_vence_hoy`. Declarado uno, el bridge exige su nombre en `WABA_PAYMENT_SLIP_DUE_EVE_TEMPLATE_NAME` (o `_DUE_DAY_`) y su categoría en `..._CATEGORY`, con el mismo `idioma` que `ficha`. Cuándo sale cada uno lo decide el bridge con el vencimiento de la ficha; que salga, la política del scope de la ficha, que tiene que tener los pasos `payment_slip_due_eve` y `payment_slip_due_day` después de `payment_slip_first_contact` ([portable-payment-slip-reminders-v1.md](contracts/portable-payment-slip-reminders-v1.md)).

**`urls_fijas`** (opcional) **ya no tiene efecto**: se sigue aceptando con su forma de siempre (hasta 20 URLs con `https://`, sin espacios ni datos y sin repetir) para no romper manifiestos. Desde E-362, el link del botón fijo de una plantilla pedida por el Automation Expert lo define el dueño en la conversación y lo ve completo quien aprueba ([template-request-v1](contracts/template-request-v1.md)). No es una plantilla: no lleva nombre ni idioma.

**`identidad` es la pregunta del correlador que decide solo** (E-536, bloque B; [identity-link-decider-v1.md](contracts/identity-link-decider-v1.md) §7). Es parte del alta por defecto de una instancia (decisión de Dan del 13/11), aunque solo la usa `IDENTITY_LINK_ASK_ENABLED=true`. Acepta `parametros` de su vocabulario: `"nombre"` (el saludo del formulario), `"producto"` y `"marca"` (`instancia.marca`, el nombre con que se presenta la aliada); sin `parametros` vale `["nombre", "producto", "marca"]`, la numeración del texto aprobado. La plantilla se pide en Meta por instancia (nombre sugerido `<aliada>_compra_iniciada_01`, MARKETING, es_MX) con el cuerpo «Hola {{1}}, te escribe el equipo de {{3}}. Vimos que empezaste tu compra de {{2}}. Si fuiste tú y quieres ayuda para terminarla, aquí estamos.» y dos respuestas rápidas: «Sí, fui yo» y «No más mensajes» (la segunda es la baja de siempre). Con el flag prendido y sin `identidad`, el bridge no arranca.

```toml
identidad = { nombre = "maribel_compra_iniciada_01", idioma = "es_MX" }
```

**`[plantillas.imagenes]`** (opcional, E-370): la imagen fija del encabezado de una plantilla, una por plantilla y la misma para todos. La clave es el nombre de la plantilla en Meta y el valor, la URL pública:

```toml
[plantillas.imagenes]
att1_bono_01 = "https://recursos.ejemplo.com/imagenes/bono.png"
```

- La URL tiene que ser `https`, con el host en minúscula y con nombre (una IP no carga), sin puerto, sin `%`, sin espacios y de hasta 1.000 caracteres: es la forma que Chatwoot 4.13 le pasa a Meta sin cambiarla ([approved-template-direct-dispatch-v1](contracts/approved-template-direct-dispatch-v1.md#encabezado-de-imagen-o-de-video-e-160-sin-publicar)). Otra URL no carga. Meta la baja, así que tiene que ser pública: el bridge no comprueba que exista ni que sea JPEG o PNG, y una que Meta no baja falla al entregar con `131053`. Probala con un envío real antes de publicar el flujo.
- La lee el paso de un flujo nativo y el envío genérico del modo directo. Sin la tabla, nada cambia. Una versión del bridge anterior a E-370 no arranca con esta tabla: primero la versión, después la tabla.
- Una plantilla con encabezado de imagen en el catálogo y sin declarar acá no sale: el validador lo dice al proponer el flujo y el envío cierra con `approved_template_header_media_not_declared`. Una declarada que en el catálogo no tiene encabezado de imagen tampoco sale (`approved_template_mismatch`).
- El seguimiento por silencio y los envíos propios del sistema anterior (A1 con cupón, la ficha, los seguimientos del carrito) no mandan el encabezado: la plantilla con imagen sigue sin salir por ahí.
- **El medio cargado por el AE (G1-17, [template-header-media-v1](contracts/template-header-media-v1.md)).** Con `TEMPLATE_MEDIA_LAYER_ENABLED`, una plantilla que no está acá puede tener su imagen o su video aprobado en la página `/flow-approval/m/<id>`, sin PR, y los envíos de arriba lo usan igual que si estuviera declarado. **Lo de acá manda:** si una plantilla está en `[plantillas.imagenes]`, el medio de la capa no se usa y el AE no puede proponerle uno.

**Las plantillas de B1 en variantes, de A2 y Z del carrito y del seguimiento del pago rechazado (B2 o Z) no van en `[plantillas]`**: son del runtime, con sus variables de entorno (`WABA_PAYMENT_FAILURE_TEMPLATE_COUPON` y las otras tres de B1, `RECOVERY_CART_*_TEMPLATE_NAME`, y `WABA_PAYMENT_FAILURE_TEMPLATE_SECOND_TOUCH` y `_LAST_TOUCH`), y comparten el `idioma` de las demás. El bridge las verifica contra el catálogo del inbox en cada envío ([portable-payment-failure-followup-v1.md](contracts/portable-payment-failure-followup-v1.md)).

Para `precheckout` vale la misma regla con `WABA_PRECHECKOUT_TEMPLATE_NAME`, que tiene que ser `precheckout.nombre` y compartir `WABA_TEMPLATE_LANGUAGE` y `WABA_TEMPLATE_CATEGORY` con las otras. No tiene préstamo: sin esa variable, el primer contacto del formulario no sale, y nunca usa la plantilla del carrito ([portable-precheckout-first-contact-v1.md](contracts/portable-precheckout-first-contact-v1.md)).

## `[agente]`

| Campo | Qué es |
|---|---|
| `modelo` | El nombre del modelo (profile de Hermes) que responde por esta instancia |
| `conocimiento` | Ruta, relativa a la carpeta de la instancia, del archivo de conocimiento (contrato en `docs/contracts/commercial-knowledge-v1.md`) |

### `[[agente.segmentos]]`, opcional (E-311)

Un segmento: una etiqueta de la conversación de Chatwoot que, mientras el segmento está vigente, le suma al agente un conocimiento extra como un `system` aparte, después del base. Contrato: [segment-knowledge-v1.md](contracts/segment-knowledge-v1.md). Lo carga el bridge solo con `AGENT_SEGMENTS_ENABLED`; sin el flag, la declaración no cambia nada.

```toml
[[agente.segmentos]]
clave = "campana-de-prueba"                                # slug, único
etiqueta = "campana-de-prueba"                             # la etiqueta de Chatwoot que lo activa
conocimiento = "conocimiento/segmentos/campana-de-prueba-v1.toml"
prioridad = 10                                             # menor va primero
# macro_etiqueta = 123                                     # opcional: el macro que solo suma la etiqueta (para el motor)
# palabras_clave = ["Black November"]                      # opcional (E-317): la palabra clave del primer mensaje
# pregunta_entrada = "¿Nos escribes por Black November?"   # opcional (E-317): la pregunta a quien escribe sin ella
```

| Campo | Qué es | Si falta o está mal |
|---|---|---|
| `clave` | El slug del segmento; la misma `clave` de la cabecera de su archivo | No carga |
| `etiqueta` | La etiqueta de Chatwoot, en minúsculas. No puede ser `cliente` (sigue por `customer_status`), `automation_paused`, `automation_opted_out` ni la etiqueta de un producto | No carga |
| `conocimiento` | Ruta relativa al `.toml` del segmento, que se llama `<clave>-v<N>.toml`; no puede ser el conocimiento base | No carga |
| `prioridad` | Entero de 0 a 1000. Menor va primero y manda en lo que se contradiga. Dos segmentos con la misma prioridad y vigencias que se pisan no cargan | No carga |
| `macro_etiqueta` | Opcional. El id del macro de Chatwoot que solo suma la etiqueta. Hoy no lo usa nadie: es para el paso `etiquetar` del motor | No carga si no es un entero positivo |
| `palabras_clave` | Opcional (E-317, [campaign-inbound-entry-v1.md](contracts/campaign-inbound-entry-v1.md)). De 1 a 8 palabras clave con las que esperamos que la persona empiece la conversación (por ejemplo «Black November»). Se buscan **contenidas en cualquier parte del primer mensaje**, sin acentos, mayúsculas ni espacios de más, como palabras enteras: no hace falta que el mensaje sea el texto exacto del botón. Pide `macro_etiqueta`. Solo actúa con `CAMPAIGN_INBOUND_ENTRY_ENABLED`. Hoy se declara acá; que la configure el Automation Expert es el encargo siguiente | No carga si falta el macro, si una palabra clave no tiene letras ni números, pasa de 80 caracteres o se repite (también entre segmentos) |
| `pregunta_entrada` | Opcional (E-317). Una línea de hasta 200 caracteres: lo que el agente le pregunta a quien escribe por su cuenta sin la palabra clave. Pide `macro_etiqueta`. Dos segmentos con la pregunta y vigencias que se pisan no arrancan (D5) | No carga si falta el macro o pasa del largo |

Hasta 8 segmentos; la clave, la etiqueta, el archivo y el macro no se repiten. La vigencia va en el archivo del segmento, no acá.

## `[[campanas]]`, opcional (E-321)

Por dónde entra una campaña sin que la persona lo diga: las landings (y, de respaldo, las ofertas propias) cuyo recorrido nativo lleva la etiqueta del segmento de la campaña antes del primer envío. Contrato: [campaign-entry-v1.md](contracts/campaign-entry-v1.md). Lo usa el bridge solo con `FLOW_ENGINE_CAMPAIGN_ENTRY_ENABLED`; sin el flag, la declaración no cambia nada.

```toml
[[campanas]]
segmento = "black-november-2026"   # la clave de un [[agente.segmentos]] con macro_etiqueta
landings = ["bn-a"]                # landing_id de ofertas declaradas
ofertas = ["bnoffer1"]             # opcional: las ofertas propias de la campaña
```

| Campo | Qué es | Si falta o está mal |
|---|---|---|
| `segmento` | La clave de un `[[agente.segmentos]]` que tiene `macro_etiqueta` | No carga |
| `landings` | Lista de `landing_id` de ofertas declaradas (`[hotmart]` o `[[productos]]`), cada uno de una sola oferta | No carga |
| `ofertas` | Opcional. Lista de códigos de ofertas declaradas | No carga |

Al menos una landing o una oferta. Una landing, una oferta o un segmento no van en dos campañas.

## `[flujos]`

Los seis flujos, cada uno `true` o `false`: `inbound`, `precheckout`, `carrito`, `pago_fallido`, `reactivacion` y `descuento`. Es el estado **declarado** de la instancia. Un flujo en `true` exige su evento en `eventos` y su plantilla en `[plantillas]`; si falta alguno, el manifiesto no carga. `inbound = true` exige además el conocimiento aprobado.

| Flujo | Evento que lo dispara | Plantilla |
|---|---|---|
| `inbound` | `entrante` | — |
| `precheckout` | `intencion` | `precheckout` |
| `carrito` | `carrito` | `carrito` |
| `pago_fallido` | `pago_fallido` | `pago_fallido` |
| `reactivacion` | `entrante` | `reactivacion` |
| `descuento` | `entrante` | `descuento` |
| `ficha` (opcional) | `ficha_impresa` | `ficha` |

El flujo declarado es el techo: el mensaje sale recién cuando además está prendido el flag del servicio ([instance-runtime-v2.md](contracts/instance-runtime-v2.md)). Para `precheckout` ese flag es `PORTABLE_PRECHECKOUT_FIRST_CONTACT_ENABLED`: el envío del formulario con consentimiento planifica un único primer contacto, demorado, con la plantilla `precheckout`. Con `[adaptadores.ghl]` en el manifiesto, `precheckout` y `pago_fallido` en `true` exigen además la aceptación escrita del riesgo del adaptador (abajo): sin ella el bridge no arranca y `validate` da error.

**`descuento` es el seguimiento con cupón** (desde la 1.5.0, [ADR-0023](decisions/0023-el-cupon-con-manifiesto-reusa-descuento.md)). A quien contestó una plantilla nuestra, recibió la respuesta del agente y se quedó callado entre 24 y 72 h sin comprar, le manda una vez la plantilla de `[plantillas].descuento`, con el cupón en el botón. Su flag es `CONVERSATION_FOLLOWUP_ENABLED`, y con él el bridge exige:

- que `CONVERSATION_FOLLOWUP_TEMPLATE_NAME` y `CONVERSATION_FOLLOWUP_TEMPLATE_LANGUAGE` nombren la plantilla de `[plantillas].descuento`, y que `CONVERSATION_FOLLOWUP_PRODUCT_NAME` sea `hotmart.product_name`;
- un horario en `CONVERSATION_FOLLOWUP_SEND_HOURS`, `HH-HH` en la hora de `instancia.zona_horaria` (`09-21`). `00-24` manda a cualquier hora, y hay que escribirlo;
- 24 h de silencio o más en `CONVERSATION_FOLLOWUP_MIN_AGE_SECONDS`, salvo en la prueba con `CONVERSATION_FOLLOWUP_ONLY_PHONE`.

El mismo flujo es el techo del descuento posterior a la respuesta (`CHATWOOT_POST_INBOUND_DISCOUNT_PLANNING_ENABLED`), que nació con el binding v1: no corre junto al agente de Corte B y no manda mensajes, porque deja la acción diferida. `validate` informa el flujo, no cuál de los dos flags lo usa. Contrato: [conversation-followup-discount-v1.md](contracts/conversation-followup-discount-v1.md), sección *En un runtime con manifiesto*.

**`ficha` es opcional** (desde la ficha de pago, C1): un manifiesto que no la declara carga igual que antes y la ficha queda apagada. En `true` exige, además del evento y la plantilla, al menos una fila habilitada en `[[ficha.medios]]`, y su flag es `PORTABLE_HOTMART_PAYMENT_SLIP_ENABLED`. Usa la intención del formulario como permiso, igual que `precheckout` y `pago_fallido`, así que con `[adaptadores.ghl]` también exige la aceptación escrita del riesgo.

## `[[ficha.medios]]`, opcional

Qué medio de pago en qué país tiene una ficha a la que se le puede escribir. Una fila por medio y país; un país nuevo entra agregando una fila, sin tocar el código.

```toml
[[ficha.medios]]
medio = "CASHPAYMENT"
pais = "MX"
tienda = "OXXO"
zona_horaria = "America/Mexico_City"
referencia_largo = 34
vencimiento_digitos = [19, 26]
vencimiento_dias_si_falta = 3
boton_prefijo = "https://customer-local-latam.ebanx.com/print/oxxo?hash="
habilitada = true
```

| Campo | Qué es |
|---|---|
| `medio` y `pais` | El `payment.type` y el país del checkout de Hotmart que matchean la fila |
| `tienda` | Dónde se paga; va a la variable `"tienda"` |
| `zona_horaria` | La del país: con ella se calcula el día del vencimiento y si la ficha ya venció |
| `referencia_largo` y `vencimiento_digitos` | El largo de `billet_barcode` y los dígitos (desde 1, inclusive) que traen el vencimiento en `AAAAMMDD` |
| `vencimiento_dias_si_falta` | Si la referencia no trae la fecha, el vencimiento es el día de generada más estos días |
| `boton_prefijo` | La base del link de la ficha; tiene que coincidir con la del botón aprobado en Meta, y lo que sigue es el sufijo del botón |
| `habilitada` | `false` deja la fila escrita sin mandar nada |

Una ficha que no matchea ninguna fila habilitada queda `ignored` con `payment_slip_method_not_enabled`; una cuyo link no empieza con `boton_prefijo`, con `payment_slip_url_prefix_mismatch`; una ficha ya vencida al componer no se manda (`payment_slip_expired`). Una fila mal escrita no carga el manifiesto.

## `[guardas]`

| Campo | Qué es |
|---|---|
| `terminos_sensibles` | Raíces de palabras sensibles de la vertical (`"levotiroxin"` cubre levotiroxina) |
| `acciones_sensibles` | Raíces de acciones (`"dejar"`, `"dosis"`) |

Un mensaje que nombra un término junto con una acción se deriva a una persona sin pasar por el agente.

## `[guarda_precio]`, opcional (E-564)

Los montos legítimos que el agente dice y no están en ningún texto que recibe (`docs/contracts/price-guard-v1.md` §8). Solo los lee la guarda de precio, con `AGENT_PRICE_GUARD_MODE=bloquea`; no tocan el conocimiento firmado.

```toml
[guarda_precio]
montos_extra = [
  { monto = "47", moneda = "USD", que_es = "precio Black en dólares" },
]
```

| Campo | Qué es | Si está mal |
|---|---|---|
| `montos_extra[].monto` | Decimal mayor que 0, en texto (`"47"`) o entero | No carga |
| `montos_extra[].moneda` | Código ISO 4217 en mayúsculas (`USD`, `MXN`) | No carga |
| `montos_extra[].que_es` | Qué es ese monto, para quien revisa | No carga si está vacío |

## `[[permisos.avisos]]`, opcional (E-628)

Los avisos de permiso de WhatsApp que una persona ve **en el paso**, sin formulario: en el checkout de Hotmart o pegado al botón de compra de una landing (`docs/contracts/permission-registry-v1.md` §8). Con `PERMISSION_NOTICE_CONNECTOR_ENABLED=true` el bridge los carga en la base al arrancar y, por cada carrito o pago rechazado con teléfono de una oferta cubierta que va a la admisión nativa, escribe el permiso antes de admitir. Apagado, no se usan.

Cada aviso es una afirmación de quien firma el manifiesto, como un formulario de `[adaptadores.ghl]`: que la página publicada muestra **ese texto exacto** desde `vigente_desde`, y que se midió (`medido_en`) antes de declararlo. Un texto nuevo es una `copy_version` nueva y un `ref` nuevo: la base no deja cambiar un aviso ya cargado. Para cerrar uno se le pone `vigente_hasta`; los permisos que ya dio siguen valiendo.

```toml
[[permisos.avisos]]
ref = "maribel-combo-checkout-v1"
conector = "hotmart_checkout"
ofertas = ["<oferta-del-combo>"]
url = "https://pay.hotmart.com/<hotlink>?off=<oferta-del-combo>"
copy_version = "maribel-whatsapp-checkout-v1"
texto = "Al continuar, aceptas que El Protocolo te contacte por WhatsApp ..."
casilla = "ninguna"
medido_en = 2026-11-18T15:00:00Z
medido_por = "E-6xx, captura de la página publicada"
vigente_desde = 2026-11-18T15:00:00Z
ventana_horas = 24
```

| Campo | Qué es | Si está mal |
|---|---|---|
| `ref` | Id estable del aviso (minúsculas, números, punto, guiones) | No carga; dos iguales tampoco |
| `conector` | `hotmart_checkout` (el aviso está en la página de pago) o `landing` (pegado al botón de compra) | No carga |
| `producto` | Opcional: la `clave` de un `[[productos]]`. Sin él, el principal | No carga si no es un producto declarado |
| `ofertas` | Las ofertas que cubre, declaradas en el producto. En `hotmart_checkout`, vacío = todo el producto | No carga si nombra una oferta ajena |
| `usos` | Opcional, `["recuperacion"]` (el único en v1; la difusión es una decisión aparte) | No carga con otro uso |
| `url` | La URL `https://` donde está el aviso | No carga |
| `copy_version` | La versión del texto | No carga |
| `texto` | El texto exacto, byte a byte como se publicó (hasta 4000 caracteres). La base guarda su sha256 en UTF-8 | No carga si está vacío |
| `casilla` | `ninguna`, `opcional_sin_premarcar` u `obligatoria` | No carga |
| `medido_en`, `medido_por` | Cuándo y quién midió la página publicada | No carga sin zona horaria |
| `vigente_desde` | Desde cuándo vale; nunca antes de `medido_en`. Un evento anterior no da permiso | No carga |
| `vigente_hasta` | Opcional: el cierre del aviso. Al arrancar, el bridge lo cierra en la base | No carga si es anterior a `vigente_desde` |
| `ventana_horas` | La ventana para entrar de cada permiso (1 a 720): el `max_lookback` del scope de la oferta en `hotmart_purchase_intent_scopes` (24 h al instalar) | No carga |
| `oferta_exclusiva` | Solo `landing`, obligatoria y `true`: la oferta se llega **solo** desde esa landing (un link directo al checkout se salta el aviso). Una oferta en avisos de dos landings distintas no es exclusiva de ninguna | No carga |
| `requiere_src` | Solo `landing`, opcional: el `origin.src` (o `sck`) que tiene que traer un pago rechazado. El carrito no trae `src` y no se le exige | No carga en un aviso de checkout |

Con un aviso de checkout y uno de landing que cubren el mismo evento, el permiso sale del de checkout (la persona escribió el teléfono debajo del aviso).

## `[slack]` y `[revision_diaria]`, opcionales

| Campo | Qué es |
|---|---|
| `slack.canal` | ID del canal de la aliada (`C...`) |
| `revision_diaria.revisores` | Quién revisa las conversaciones en la revisión diaria |

## `[adaptadores]`, opcional

Un adaptador traduce lo que manda una fuente externa a un evento canónico, que después entra por el mismo camino que el de una landing. Hoy hay uno: el del formulario de GHL, que convierte el webhook de un workflow de GHL en una `intencion` ([ghl-precheckout-adapter-v1.md](contracts/ghl-precheckout-adapter-v1.md)).

```toml
eventos = ["carrito", "pago_fallido", "compra", "entrante", "intencion"]

[adaptadores.ghl]
formularios = ["EgDqRl2xWc59YjVW1q8W", "Om5FpIg5Sr5ce7nSkuPy"]
# Opcionales, las tres o ninguna: la aceptación escrita del riesgo del adaptador.
riesgo_aceptado_por = "<COMPLETAR: nombre de quien decide>"
riesgo_aceptado_el = 2026-10-01
riesgo_contrato = "ghl-precheckout-adapter-v1"
# Opcionales, las dos o ninguna (1.4.0): en qué landing vive cada formulario.
landing_por_formulario = { Om5FpIg5Sr5ce7nSkuPy = "alimenta-tu-tiroides-d" }
landing_por_formulario_modo = "sombra"
```

El marcador entre `<` y `>` no carga: se reemplaza por el nombre de quien decide.

| Campo | Qué es | Si está mal |
|---|---|---|
| `adaptadores.ghl.formularios` | Los formularios de GHL cuyos envíos entran como `intencion`. Cada uno es el id que llega en `attributionSource.mediumId` del webhook: 20 letras o números | No carga |
| `adaptadores.ghl.riesgo_aceptado_por` | Opcional. Quién acepta el riesgo del adaptador: el responsable de la instancia. Texto no vacío, sin `<` ni `>` | No carga. El marcador del ejemplo tampoco |
| `adaptadores.ghl.riesgo_aceptado_el` | Opcional. Cuándo lo aceptó. Una fecha TOML sin comillas ni hora (`2026-10-01`), no posterior a hoy (un día de margen sobre la fecha UTC) | Un texto, una fecha con hora o una fecha futura no cargan |
| `adaptadores.ghl.riesgo_contrato` | Opcional. Contra qué contrato lo aceptó. Tiene que ser `"ghl-precheckout-adapter-v1"`, el vigente | Otro valor no carga: la aceptación es de otra versión del contrato |
| `adaptadores.ghl.landing_por_formulario` | Opcional (1.4.0), con el modo. En qué landing vive cada formulario: `{ <formulario> = "<landing_id>" }`. GHL manda la página donde empezó la visita, que no siempre es la del formulario ([contrato](contracts/ghl-precheckout-adapter-v1.md#la-landing-de-un-formulario-declarado-140)). Un formulario que vive en más de una página no se declara | No carga si un formulario no está en `formularios`, si el `landing_id` no es el de exactamente una oferta, o si la tabla está vacía |
| `adaptadores.ghl.landing_por_formulario_modo` | Opcional (1.4.0), con la tabla. `"sombra"`: la landing sigue saliendo de la URL y el log anota cuándo el formulario la habría cambiado. `"activo"`: la landing sale del formulario | Otro valor no carga |

Reglas: al menos un formulario, sin repetir, y `intencion` en `eventos`; si no, el manifiesto no carga. La landing y la oferta salen de la URL del envío, comparada con las `url` de `[[hotmart.ofertas]]`, salvo para un formulario declarado en `landing_por_formulario` con el modo `"activo"`. Sin la sección, o con `[adaptadores]` vacío, no hay adaptador.

**Listar un formulario es una afirmación.** Cada envío traducido se admite con `whatsapp_contact = true`, así que listar un formulario afirma que muestra la aclaración de `consentimiento.copy_version` y que su envío es el paso previo al checkout de la oferta de su landing. Se suma a la lista solo después de verificar las dos.

La sección sola no prende nada: el adaptador corre con `GHL_PRECHECKOUT_ADAPTER_ENABLED` y su token en las variables del servicio.

### La aceptación del riesgo

El token del adaptador es su única barrera y lo lee cualquier usuario de la subcuenta de GHL; una intención que entró por el adaptador no se distingue en la base de la de una landing (sección *Riesgos* del contrato). Para usar esas intenciones como permiso de contacto o como audiencia, quien decide por la instancia lo acepta por escrito con las tres claves `riesgo_*`.

- **Las tres o ninguna.** Con una o dos, el manifiesto no carga. No hay una clave de estado: la presencia completa es la aceptación.
- **Se escriben a mano.** Ningún código del producto las genera ni las completa. Van en el repo de la instancia, por PR, con el nombre y la fecha de quien decide.
- **Sin la aceptación, y con la sección en el manifiesto**, el bridge no arranca con `precheckout` ni `pago_fallido` en `true`, esté o no prendido `GHL_PRECHECKOUT_ADAPTER_ENABLED`. `validate` lo marca como error. Con la frontera del piloto prendida tampoco arranca si el scope del piloto es de audiencia `consented_intent` o `consented_intent_in_cohort`: eso vive en la base y `validate` no lo ve, lo avisa.
- **Con la aceptación**, esos flujos y esas audiencias se pueden prender. `validate` informa quién, cuándo y qué contrato; `/ready` informa la fecha y el contrato, nunca el nombre.
- **Quitar la sección no saca de la base las intenciones que el adaptador ya admitió.** Sin la sección el bridge deja de exigir la aceptación y las trata como las de una landing; `validate` lo avisa. La sección no se quita mientras haya intenciones vivas admitidas por el adaptador.
- **Orden al actualizar.** Un bridge anterior a 1.3.0 no carga un manifiesto con estas claves: primero la imagen nueva, después el manifiesto con la aceptación.

La guarda completa, con lo que responde `/ready` en cada caso, está en [ghl-precheckout-adapter-v1.md](contracts/ghl-precheckout-adapter-v1.md), *La aceptación escrita del riesgo*.

## `[[formularios_propios]]`, opcional

El formulario que dibuja el bridge en una landing, en vez del de GHL ([own-forms-v1.md](contracts/own-forms-v1.md)). Una tabla por formulario; exige `intencion` en `eventos`. El bloque de abajo son solo los campos del tipo y del evento; el resto (`aclaracion`, `links`, `pais`, `paises`, `webhooks`, `ghl_contacto`…) está en el contrato.

```toml
[[formularios_propios]]
clave = "att1-registro"                 # a-z, 0-9, guiones; 3 a 40
landing_id = "alimenta-tu-tiroides"     # la landing de una sola oferta
tipo = "registro"                       # default "precheckout"
evento = "libre"                        # o la clave fija de un evento: "clase-28-11"
origenes = ["https://site.metodoraizana.com.mx"]
gracias_url = "https://site.metodoraizana.com.mx/gracias"
usar_core = false
```

| Campo | Qué es | Si está mal |
|---|---|---|
| `tipo` | `"precheckout"` (el default: el formulario antes del checkout) o `"registro"` (la inscripción a una clase o un vivo, que nunca va a Hotmart) | Otro valor no carga |
| `evento` | Solo con `tipo = "registro"`. La clave del evento (a-z, 0-9, guiones, de 3 a 40), la misma que nombra el flujo de confirmación en `dispara.registro`. Con `"libre"` (P7) el formulario se declara una vez y la clave la pone la landing en `data-setter-evento`: un evento nuevo no pide PR | Sin `evento` en un registro, con otra forma o en un `precheckout`, no carga |
| `origenes` | Desde dónde se puede enviar el embebible (`https://dominio`, sin ruta). Con `evento = "libre"` es obligatorio: la página de gracias que manda la landing (`data-setter-gracias`) tiene que ser de uno de ellos | Con `evento = "libre"` y sin `origenes`, no carga |
| `gracias_url` | A dónde va la persona después de anotarse. Obligatoria en un registro. Con `evento = "libre"` es la de respaldo: la que se usa si la landing no manda la suya o si el bridge no contesta y la de la landing no es de un origen declarado | Sin ella en un registro, no carga |
| `usar_core` | En un registro, `false` obligatorio: el core armaría el checkout | `true` en un registro no carga |

Con `evento = "libre"`, la landing lleva `<div data-setter-form="<clave>" data-setter-evento="clase-15-01" data-setter-gracias="https://…">`. Sin clave, o con una clave mal formada, el envío se rechaza (422 `evento`), no se guarda y la página muestra el error del formulario. Una página de gracias que no es `https://` absoluta o no es de un origen de `origenes` no frena el registro: va la `gracias_url` y queda una línea en el log. Una clave bien formada que ningún flujo confirma se admite sin mandar nada. `/f/<clave>` de un formulario libre da 404: se usa solo embebido en la landing. La sección sola no prende nada: los formularios corren con `OWN_FORMS_ENABLED` y el registro con los flags de *Registro a un evento* del contrato.

## `[[productos]]`, opcional

Los productos de la aliada. Atan cada producto con su sección del conocimiento y le ponen a cada conversación la etiqueta del producto en Chatwoot, para que el equipo vea en el inbox de qué producto es. Con un solo producto, lo que se vende sale de `[hotmart]`.

```toml
[[productos]]
clave = "att1"
etiqueta = "att1"
macro_etiqueta = 12
```

| Campo | Qué es | Si está mal |
|---|---|---|
| `clave` | La misma `clave` que la sección del producto en el conocimiento (`[[productos]]` del archivo de `agente.conocimiento`). Un slug en minúsculas | No carga |
| `etiqueta` | Opcional, con el macro. La etiqueta de Chatwoot del producto: minúsculas, números, guiones y guiones bajos. No puede ser `automation_paused` ni `automation_opted_out` | No carga |
| `macro_etiqueta` | Opcional, con la etiqueta. El id del macro de Chatwoot que suma esa etiqueta | No carga si no es un entero positivo. El bridge no arranca si es el macro de pausa, de reanudar o de baja |

**Varios productos (paso 2c).** El primero de la lista es el **principal**: lo suyo sale de `[hotmart]` y del `funnel_ref` y el `binding_version` de `[instancia]`, como siempre. Desde el segundo, cada producto es su propio binding en la base y trae su funnel y su Hotmart, con las mismas claves que `[hotmart]`:

```toml
[[productos]]
clave = "att1"            # el principal: sin funnel ni hotmart propios
etiqueta = "att1"
macro_etiqueta = 7

[[productos]]
clave = "att2"
funnel_ref = "att2"
binding_version = 1
etiqueta = "att2"
macro_etiqueta = 8

[productos.hotmart]
product_id = 8437428
hotlink = "…"
product_name = "…"
moneda = "USD"
precio = "67"

[[productos.hotmart.ofertas]]
codigo = "…"
site = "…"
landing_id = "…"
url = "https://…"
origen = "pauta"
por_defecto = true
```

| Campo | Qué es | Si está mal |
|---|---|---|
| `funnel_ref`, `binding_version` | Solo desde el segundo producto. El binding de ese producto en la base. El `funnel_ref` no puede repetirse entre productos (tampoco con el de `[instancia]`) | No carga |
| `[productos.hotmart]` | Solo desde el segundo producto. Lo mismo que `[hotmart]`, con sus ofertas | No carga |

Reglas:

- **Hasta 8 productos.** El principal y siete más. El principal no puede traer `funnel_ref`, `binding_version` ni `hotmart`: los suyos están arriba.
- **El ruteo tiene que poder separarlos.** No pueden repetirse entre productos: el par (producto de Hotmart, oferta), la landing (`site`/`landing_id`), la página (host y ruta de la `url`), la `clave`, la `etiqueta` ni el `macro_etiqueta`. Dos productos pueden compartir un producto de Hotmart si sus ofertas no se pisan (ATT2 se vendió con ofertas del producto de ATT1); en ese caso, el `hotlink` y el `product_name` tienen que ser los mismos, porque son los de Hotmart.
- **Con más de un producto, el bridge enruta todo por producto** (pasos 2c-2 a 2c-3b, [commercial-ally-runtime-v1](contracts/commercial-ally-runtime-v1.md)). Los eventos de Hotmart y los formularios van al binding de su producto; el link sale con la oferta y el hotlink del producto que nombra el agente; la etiqueta y lo que hizo la persona son de cada producto. Para que el link de un producto salga, el catálogo del scope entrante tiene que traer sus ofertas con su `funnel_ref` y una por defecto. Con uno, nada cambia.
- **Solo el principal tiene flujos de recuperación.** Los eventos y formularios de los demás productos se admiten en su funnel (la historia, la correlación y los frenos los ven), pero no se planifica nada para ellos: sus flujos llegan con el motor de flujos.
- **`/ready` verifica el binding de cada producto.** Con más de uno, publica también `commercial_ally_bindings` con cuántos son. Si falta uno, o no coincide con el manifiesto, responde 503 `commercial_ally_binding_unavailable`.
- **El conocimiento y los productos se atan por la clave** (desde E-563). Con `[[productos]]`, un conocimiento de un solo producto (como el v9 de Maribel) es el del principal; uno por producto tiene que traer la sección del principal y ninguna de un producto que el manifiesto no declare. Si no, `validate` lo marca como error y el bridge no arranca. Un producto que no es el principal puede no tener sección: `validate` lo avisa, y el agente sabe de él solo su nombre (el `product_name` de su Hotmart) y lo que le diga una campaña vigente que lo nombre en `oferta.producto`. Sin la sección no se ata nada, y el conocimiento puede tener una sección o varias. Detalle en [commercial-knowledge-v1](contracts/commercial-knowledge-v1.md), «El conocimiento y los `[[productos]]` del manifiesto».
- **El `funnel_ref` de un producto que no es el principal conviene que sea su `clave`.** Los flujos nativos (`producto` en `setter-flujo/v1`) y la siembra (`provision_instance_product.py`) van por el `funnel_ref`, y el agente, las etiquetas y `oferta.producto` de las campañas por la `clave`: con las dos iguales, `forever-young` es lo mismo en todos lados.
- **La etiqueta va por un macro, nunca por el endpoint de etiquetas.** `POST /conversations/{id}/labels` reemplaza la lista entera y puede borrar `automation_paused`; la acción `add_label` de un macro solo suma. El macro se crea en la cuenta de la aliada, **global** y con **una sola acción**: `add_label` con la etiqueta del producto. Antes de usarlo, el bridge lo lee. Si hace cualquier otra cosa, o no existe, no lo ejecuta nunca y el etiquetado queda apagado hasta el próximo arranque, con `product_label_macro_invalid` en el log.
- **Cuándo se pone.** Cuando la persona escribe (antes de la admisión y de la pausa: la etiqueta dice de qué producto es la conversación, la atienda el agente o una persona) y cuando una plantilla de primer contacto sale. Las conversaciones que ya existían se etiquetan la próxima vez que la persona escribe.
- **Con más de un producto, cada uno con su etiqueta.** Cuando la persona escribe, la conversación lleva la etiqueta de cada producto que aparece en lo que hizo (formularios, carritos, pagos y compras de su funnel); sin nada, ninguna, porque no se adivina el producto. Cuando sale un link, la del producto del link. Con una plantilla, la del principal: hoy solo el principal tiene flujos. `/ready` publica `product_label_<clave>` por producto en vez de `product_label`.
- **Falla blanda.** Una etiqueta que no sale no frena la respuesta ni la plantilla: queda `product_label_failed` en el log y se reintenta en el próximo mensaje. `/ready` publica `product_label`: `unverified` (todavía no se leyó el macro), `ready` o `disabled:<motivo>`, sin responder 503.
- **Orden al actualizar.** Un bridge sin `[[productos]]` (hasta 1.9.0) no carga un manifiesto con esta sección: primero la imagen nueva, después el manifiesto.
- **Lo que ve el agente (2b).** Con `[[productos]]`, cada turno del agente lleva `products` (la clave y el nombre de cada producto) y `person_activity` (lo que hizo la persona en los últimos 30 días: formularios, carritos, pagos rechazados, fichas y compras, con su producto y su hora), y el agente dice en `product` de qué producto es el link que pide. El detalle está en [commercial-ally-runtime-v1](contracts/commercial-ally-runtime-v1.md), «Los productos y lo que hizo la persona». Hace falta la migración `20261016000200` aplicada en la base de la instancia: sin ella, el agente contesta igual, sin `person_activity`, y queda `person_activity_lookup_failed` en el log. El SOUL común tiene que ser el de la misma versión del producto: uno anterior no conoce `product` y pide el link sin él, lo que con un solo producto sigue funcionando.

- **Los flujos del segundo producto (E-350).** Un flujo nativo es de un producto (`producto` en `setter-flujo/v1`), y el carrito, el pago rechazado, la compra y la intención de un producto que no es el principal entran a sus flujos nativos desde esta versión. Solo los flujos nativos: lo del legado (el scope del piloto, el motor v1, A2/Z, la ficha impresa y el seguimiento por silencio) sigue siendo del principal. Sin flujo nativo prendido o en cohorte para el evento, el evento queda `ignored`, como antes. La siembra de cada producto va con `scripts/provision_instance_product.py`.

## Relación con el binding v1

Mientras los caminos del bridge lean el binding de una aliada (`CommercialAllyConfig`, `docs/contracts/commercial-ally-runtime-v1.md`), el manifiesto v2 se traduce a él: la oferta por defecto es la del binding, y las demás landings van en `additional_offer_codes`, así un carrito o un pago fallido que entra por cualquier landing de la instancia se admite. El sitio, la landing y la URL de cada una van en `additional_offer_landings`, así también se admite el formulario del precheckout de cada landing (migración `20260930000200`); la fila del binding en la base tiene que declarar las mismas, o el bridge ve drift. El test `test_johanna_manifest_produces_the_binding_in_code_plus_its_other_landing_offers` prueba que el manifiesto de Johanna produce el binding que hoy está en el código, y que lo único que suma son sus otras cinco landings.
