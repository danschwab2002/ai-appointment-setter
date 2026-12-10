# Contrato: la lectura de Hotmart, productos y ofertas (hotmart-catalog-read-v1)

- **Estado:** propuesta, escrita con el código (MP-16 del plan de multiproducto, E-574, 2026-11-15). Describe la interfaz que van a usar MP-17 (sincronización diaria) y MP-18 (`read_hotmart_product` del AE); no dice que nada esté desplegado ni activado, y ningún camino vivo la llama todavía.
- **Contrato:** `hotmart-catalog-read-v1`, versión `1.0.0` (propuesta). La `1.0.0` suma la lectura de ofertas del Automation Expert (§7, G1-06 E1, E-683); el major 1 es el que acepta el plugin de lectura del AE. Lo de §1 a §6 no cambia.
- **Diseño:** «Multiproducto: el plan de implementación» (vault del OS, `coordinacion/etapa-1/multiproducto-plan-de-implementacion.md` §3 MP-16 y §4 F6).
- **Depende de:** `product-card-v1` §2 (el mínimo al que se vuelca lo leído). Reusa `src/bridge/hotmart_api.py` (token y errores) sin cambiarlo.
- **Código:** `src/bridge/hotmart_catalog.py`. Flag `HOTMART_CATALOG_READ_ENABLED`, apagado por defecto.

## 1. Qué hace

Lee de la API de productos de Hotmart lo que el mínimo de `product-card-v1` necesita y el usuario no tiene que tipear: el ID, el nombre, el hotlink, y cada oferta con su código, precio, moneda y cuál es la principal. **Solo lectura:** dos `GET`; no crea, cambia ni borra nada en Hotmart.

## 2. Los endpoints

Documentación pública de Hotmart, leída el 2026-11-15 **[sin verificar contra una respuesta real: §6]**:

| Endpoint | Qué trae | Doc |
|---|---|---|
| `GET /products/api/v1/products` (filtros `id`, `status`, `format`; `max_results`, `page_token`) | `items[]`: `id`, `name`, `ucode` (UUID), `status`, `format`, `is_subscription`, `warranty_period` | https://developers.hotmart.com/docs/en/v1/product/product-list/ |
| `GET /products/api/v1/products/:ucode/offers` (`max_results`, `page_token`) | `items[]`: `code`, `name`, `description`, `price.value` (double), `price.currency_code`, `payment_mode`, `is_currency_conversion_enabled`, `is_smart_recovery_enabled`, `is_main_offer`, `direct_offer_link_for_creator` | https://developers.hotmart.com/docs/en/v1/product/product-offers/ |

La lista de productos **no trae el hotlink**: sale del `direct_offer_link_for_creator` de cada oferta (`https://pay.hotmart.com/<hotlink>?off=<codigo>`), solo si el host es `pay.hotmart.com`, la ruta es un único segmento con la forma `[A-Za-z0-9]{4,32}` y el `off=` es el código de esa misma oferta.

## 3. La interfaz

- `build_catalog_reader(env, credentials_path=…)`: con el flag apagado devuelve `None` **sin abrir el archivo de credenciales**. Prendido, lee el mismo archivo `KEY=VALUE` que el cupón (`HOTMART_CLIENT_ID`, `HOTMART_CLIENT_SECRET`, `HOTMART_BASIC`).
- `HotmartCatalogReader.read_product(product_id)`: el producto con todas sus ofertas (`HotmartProductReading`), o `None` si la cuenta no lo tiene.
- `find_product(product_id)`, `list_products(status=…)`, `list_offers(ucode)`.
- `minimo_from_reading(reading)`: los campos del mínimo (`nombre`, `hotmart.producto_id`, `hotmart.hotlink`, `ofertas[].codigo`/`precio`/`moneda`/`por_defecto`) y las advertencias. Falta lo que es del usuario: `clave`, `no_se_puede_prometer`, `texto_libre`, `otros_montos`, `relaciones`.

## 4. Reglas

1. **El precio** se vuelca como texto decimal (`"10"`, `"1397.5"`), por `repr` del double, con **hasta dos decimales**. Un texto se acepta solo con punto decimal y hasta dos decimales (`"1.397"` se rechaza: puede ser 1397 con punto de miles). Una oferta sin precio finito mayor que 0 o sin moneda de tres letras (se pasa a mayúsculas; no se chequea contra la lista ISO) **se descarta con advertencia** (`offer_skipped:<codigo>:price_invalid`), no se adivina. Un `payment_mode` distinto de `PAY_IN_FULL` o `UNIQUE_PAYMENT` advierte `payment_mode:<codigo>:<modo>`: en una suscripción o en cuotas el precio puede ser por período.
2. **La oferta por defecto** es la que Hotmart marca `is_main_offer` (un valor que no es booleano se lee como `false` y advierte `offer:<codigo>:is_main_offer_invalid`). Si no hay exactamente una, ninguna queda marcada y se advierte `main_offer_count:<n>`: lo elige el usuario (el mínimo exige exactamente una).
3. **El hotlink**: el `off=` del link tiene que ser el código de la oferta, byte a byte (con otra capitalización no se lee, a propósito). Si las ofertas dan más de uno, va `null` con `hotlink_ambiguous`; si ninguna lo da, `null` con `hotlink_missing`.
4. **Un producto que no está `ACTIVE`** se lee igual y se advierte `product_status:<estado>`. Un nombre de más de 80 caracteres advierte `name_too_long` (el mínimo lo rechazaría).
5. **Paginado entero o error:** se siguen los `next_page_token` hasta el final. Un token repetido es `…_pagination_loop` y pasar el tope de páginas (20 de 50) es `…_too_many_pages`: nunca se devuelve una lista cortada, porque la sincronización (MP-17) leería una oferta faltante como «desapareció».
6. **Errores**, con los tipos de `hotmart_api.py` y códigos cortos sin URL ni cuerpo: 401 (invalida el token), 429 y 5xx son transitorios; el resto de 4xx, permanentes. Un 404 en la **primera página** de la búsqueda por ID es «no está» (la doc dice que un valor que no existe responde 404); en una página siguiente es un error; un 404 en las ofertas de un producto ya encontrado es un error. Un cuerpo que no es JSON o no tiene la forma es transitorio.
7. **El ID se exige igual** en la respuesta: un filtro `id` que Hotmart ignore no devuelve otro producto. El `ucode` se valida como UUID antes de armar la ruta.

## 5. El flag

`HOTMART_CATALOG_READ_ENABLED`, apagado por defecto. En este contrato lo lee el módulo de un mapping que le pasa quien lo use; el que lo cablee en la configuración del bridge (MP-17) lo suma a `Settings` y a `.env.example`. Apagado no cambia nada: en `0.1.0` ningún módulo del bridge importaba `hotmart_catalog`; desde la `1.0.0` lo importa solo `hotmart_offers_read.py` (§7), que con el flag apagado no registra la ruta, no abre el archivo de credenciales ni relee el manifiesto (lo prueban `tests/test_hotmart_catalog.py` y `tests/test_hotmart_offers_read.py`). El flag sigue leyéndose del entorno, no de `Settings`.

## 6. Lo que se midió (F6, E-680, 2026-12-10) y lo que falta

**Medido** contra la cuenta real de ATT1, desde adentro de su bridge (`setter-bridge:v1.48.1`), con sus credenciales de lectura y solo `GET`. La respuesta quedó en `tests/fixtures/hotmart_api_products_list_att1_20261210.json` y `…_product_offers_att1_20261210.json`, y `tests/test_hotmart_catalog.py` la lee entera:

- El filtro `id` **filtra**: la búsqueda de 5071808 devolvió un solo producto, en una cuenta con 28.
- `price.value` llega como **número** (entero en las ofertas de 47 USD; `842.24` en una de MXN).
- `direct_offer_link_for_creator` llega en las 11 ofertas, pero con la forma `https://pay.hotmart.com?off=<codigo>`, **sin el hotlink en la ruta**. La lectura marca esas ofertas con `link_without_hotlink` y, si ninguna da el hotlink, el mínimo advierte `hotlink_not_in_api` en lugar de `hotlink_missing`: el hotlink lo pone el usuario o sale del manifiesto de la instancia (`[[hotmart.ofertas]]` ya lo tiene). `hotlink_missing` queda para un link con otra forma.
- La oferta principal (`is_main_offer`) es una sola.

**Sigue sin medir:** qué responde la búsqueda de un ID que no existe (200 vacío o 404), el máximo real de `max_results`, y una cuenta con más de una página. El texto de abajo es el de la versión `0.1.0`, antes de la medición.

### 6.1 Lo que faltaba medir (texto de la 0.1.0)

Los fixtures (`tests/fixtures/hotmart_api_products_list_doc_20261114.json`, `…_product_offers_doc_20261114.json`) son **los ejemplos de la documentación, no capturas**. Antes de que MP-17 prenda el flag hay que capturar F6: las dos respuestas reales, en solo lectura, con las credenciales de la instancia adentro de su contenedor, enmascaradas, y correr el parser contra ellas. Sin verificar: si `id` filtra de verdad, qué responde la búsqueda de un ID que no existe (200 vacío o 404), el máximo real de `max_results`, si `price.value` viene como número o como texto y si `direct_offer_link_for_creator` llega en producción. **Riesgo a cerrar con F6:** un 404 de una ruta o un permiso mal armado también se leería como «no está», y MP-17 no lo puede distinguir de un producto borrado hasta ver el `error` real del cuerpo; y si `id` no filtra, una cuenta con más de 1.000 productos termina en `too_many_pages`. **Plan B** (el `__NUXT_DATA__` del checkout público, sin credenciales) y **plan C** (a mano) no están en `0.1.0`: el plan B necesita una página capturada cruda, que hoy no está en `tests/fixtures/` (los `hotmart_checkout_*` guardan solo un resumen).

## 7. La lectura de ofertas del Automation Expert (1.0.0, G1-06 E1)

Escrito con el código (E-683, 2026-12-10), antes del merge: describe la interfaz, no dice que nada esté desplegado ni activado. Es el E1 del mapa G1-06 («que el equipo sume una oferta nueva de Hotmart sin Dan», vault del OS, `coordinacion/etapa-1/mapa-g1-06-ofertas-por-el-ae.md` §2.3 y §3). **Solo lectura:** no escribe en la base ni en Hotmart, y nada de lo que factura lee esta ruta.

### 7.1 La ruta

`GET /internal/automation-expert/v1/hotmart/ofertas[?producto=<clave>]`, con el token de la lectura del AE (`Authorization: Bearer <AUTOMATION_EXPERT_READ_TOKEN>`, el mismo de `automation-expert-read-v1`) y su tope de dos pedidos a la vez.

- Existe solo con `AUTOMATION_EXPERT_READ_ENABLED` **y** `HOTMART_CATALOG_READ_ENABLED`. Con cualquiera apagado no se registra y contesta 404, como las demás rutas apagadas del AE. Código: `src/bridge/hotmart_offers_read.py`, registrado desde `results_read.register` (como el resumen de resultados, E-573), así `app.py` no cambia.
- Prendido, al arrancar arma el lector con `HOTMART_API_CREDENTIALS_FILE` (el archivo del cupón) y relee el manifiesto de `INSTANCE_MANIFEST_PATH` (el mismo que lee `Settings.from_env`). Sin uno de los dos, el bridge no arranca, con un error que nombra la variable y nunca un valor.
- `producto`: la clave de un producto de `[[productos]]`; sin el parámetro, el principal. Sin `[[productos]]`, cualquier clave es el principal (como `offer_codes_of_product`, E-410). Una clave con otra forma (`[a-z0-9][a-z0-9-]{0,127}`), repetida o con otro parámetro al lado es `422 producto_invalid`; una que no es de la instancia, `422 producto_desconocido`. Ninguna de las dos sale a Hotmart.
- Lee con `HotmartCatalogReader.read_product(<product_id del manifiesto>)`, con un tope de 12 s para toda la lectura (el plugin espera 15).

### 7.2 La respuesta

```json
{
  "contract": "hotmart-catalog-read-v1",
  "contract_version": "1.0.0",
  "producto": {"clave": null, "hotmart_producto_id": 5071808, "nombre": "Alimenta tu Tiroides",
               "estado_en_hotmart": "ACTIVE", "moneda": "USD", "precio": "47"},
  "ofertas": [
    {"codigo": "bmaztyhg", "nombre": "VSL | ORG | A | 47USD 🟢", "precio": "47", "moneda": "USD",
     "modo_de_pago": "PAY_IN_FULL", "principal": true, "estado": "declarada", "avisos": []}
  ],
  "conteo": {"declarada": 4, "no_sumable": 2, "sumable": 5},
  "declaradas_que_hotmart_no_lista": [],
  "no_sumables_que_hotmart_no_lista": [],
  "avisos": [],
  "leido_en": "2026-12-10T04:00:00Z"
}
```

- Las ofertas van en el orden de Hotmart, con lo que da §4 (precio como texto, moneda en mayúsculas; una oferta sin precio o sin moneda se descarta con su advertencia en `avisos`). `principal` es `is_main_offer` de Hotmart, que no tiene por qué ser la `por_defecto` del manifiesto (en ATT1 no lo es).
- `estado`, uno de tres: **`declarada`** (el código está en `[[hotmart.ofertas]]` del producto o de otro producto de la instancia con el mismo producto de Hotmart), **`no_sumable`** (está en `ofertas_no_sumables` de alguno de esos productos) o **`sumable`**. La primera gana.
- `avisos` de una oferta, solo informativos (no cambian el estado): `moneda_distinta_del_producto`, `precio_distinto_del_producto` (misma moneda, otro precio que el `precio` del manifiesto) y `modo_de_pago_no_unico` (un `payment_mode` que no es `PAY_IN_FULL` ni `UNIQUE_PAYMENT`). Qué de eso bloquea una propuesta es del E2.
- `avisos` de la lectura: los de §4 y, si el producto no declara `ofertas_no_sumables`, `ofertas_no_sumables_sin_declarar` (la instancia no dijo qué ofertas quedan afuera a propósito).
- `declaradas_que_hotmart_no_lista` y `no_sumables_que_hotmart_no_lista`: códigos del manifiesto que la cuenta no lista bajo ese producto.

### 7.3 Los errores

Códigos cerrados, en `detail`, sin la URL ni el cuerpo de Hotmart (el log lleva solo el tipo de la excepción y el status de Hotmart):

| Status | `detail` | Cuándo |
|---|---|---|
| 401 | `automation_expert_authentication_required` | sin el token de lectura del AE |
| 422 | `producto_invalid`, `producto_desconocido` | §7.1 |
| 422 | `hotmart_product_not_found` | la cuenta no tiene el `product_id` del manifiesto |
| 502 | `hotmart_read_rejected` | un 4xx de Hotmart que no es 401 ni 429 (permiso, ruta), o el paginado pasado de tope |
| 503 | `hotmart_read_unavailable` | 401, 429, 5xx, timeout, error de red, un cuerpo que no se lee, o más de 12 s |
| 503 | `automation_expert_busy` | ya hay dos lecturas del AE en curso |

### 7.4 La herramienta

`read_hotmart_offers` en el plugin `automation-expert-read` (0.5.0), con un único parámetro opcional `producto`, validado antes de salir a la red. Pasa los códigos de §7.3 tal cual; un 404 (flag apagado) o cualquier otro código lo cambia por `automation_expert_read_unavailable`.

### 7.5 El campo del manifiesto

`ofertas_no_sumables`, opcional, en `[hotmart]` y en `[productos.hotmart]`: lista de códigos de oferta (la forma de `codigo`), sin repetir, hasta 64. No carga si un código está declarado en las ofertas de la misma tabla, ni si lo declara otro producto con el mismo producto de Hotmart. Solo lo lee esta ruta: no cambia el binding ni nada de lo que factura (lo prueba `test_without_the_field_the_manifest_is_the_same`).

### 7.6 Las pruebas que la fijan

`tests/test_hotmart_offers_read.py`, con la captura real de §6 y el manifiesto real de ATT1 (`tests/fixtures/instances/att1-85a2d1f-20261203/instancia.toml`, 4 ofertas declaradas): las 4 salen `declarada`; con `ofertas_no_sumables = ["83utgyow", "aqfwecjt"]` (las dos están entre las 11 de la captura) esas salen `no_sumable` y las otras 5 `sumable`; sin el campo, 7 `sumable` y el aviso. Además: el token, el flag apagado (404, sin abrir credenciales ni manifiesto), el bridge entero con y sin el flag, y los errores de Hotmart derivados de la captura (403, 500, cuerpo que no es JSON, producto que no está, demora) sin que el cuerpo salga en la respuesta.

**Sin verificar:** la lectura contra la cuenta real desde la ruta (la captura de §6 es del lector, no de la ruta) y el tiempo real de las tres llamadas a Hotmart contra el tope de 12 s.
