---
name: exportar-contactos
description: "Listas de contactos, y de carritos para ir a buscar, en CSV"
---

# Pedir una lista de contactos

**Cargala antes de tu primera respuesta si alguien quiere una lista de personas de la base**: para mandarles un mail desde otra herramienta, para un sorteo, para la planilla del asesor. Por ejemplo: «pasame las que compraron para el mail», «necesito la lista de las que dejaron el formulario la semana pasada y no compraron», «exportame los contactos con la etiqueta black-2026», «pasame los carritos que hay que ir a buscar». Si lo que quiere es mandarles un mensaje por WhatsApp, no es esta guía: es `programar-un-envio` o `envio-masivo`.

## Lo que hacés vos y lo que hace una persona

- **Vos armás el pedido** con `export_contacts`: los filtros y, si hace falta, las columnas. La respuesta trae `matched_count` (cuántas personas cumplen) y `page_url`, el link de la página.
- **El archivo lo baja un aprobador en esa página**, con «Entrar con Slack». Se baja **una sola vez** y el link **vence a los 30 minutos**: si se pasa, se pide de nuevo.
- **Nunca pegues ni pidas teléfonos, mails o nombres en este chat**, ni siquiera de una persona. El archivo es lo único que los trae. Si alguien te pide «decime los teléfonos», contestá que van en el archivo y mandá el link.
- Exportar no le manda nada a nadie.

## Los filtros (todos opcionales)

- **Etiquetas de Chatwoot**: `etiquetas` (tiene al menos una) y `sin_etiquetas` (no tiene ninguna). Si no sabés cómo se llama la etiqueta, mirala con `list_chatwoot_labels`. Por defecto se miran las conversaciones de los últimos 90 días (`etiquetas_dias`, hasta 365).
- **Compró o no**: `compro: true` o `compro: false`. Con `producto`, solo ese producto.
- **Dejó el formulario en unas fechas**: `formulario_desde` y `formulario_hasta` (AAAA-MM-DD, en la zona de la instancia, las dos incluidas). Con `producto`, solo el formulario de ese producto.
- **País del teléfono**: `paises` con el código de dos letras (MX, CO, AR).
- **Las bajas no salen** (quien tocó «No más mensajes»): `opted_out_excluded` dice cuántas quedaron afuera. Incluilas (`incluir_bajas: true`) solo si la persona lo pide con esas palabras, y avisale que esas personas pidieron no recibir más mensajes.

## La lista para ir a buscar (carritos y pagos rechazados)

Cuando alguien quiere **los carritos abandonados o los pagos rechazados que hay que ir a buscar a mano**: «pasame los carritos para ir a buscar», «el reporte dice 12 para ir a buscar, ¿quiénes son?», «quiero la lista de los rechazados de ayer». Es la misma cuenta que el reporte del recuperador en el canal: quienes el sistema no contactó, no compraron después y no están esperando el primer mensaje.

- **`lista`**: `carrito_sin_contacto` o `pago_rechazado`. Una por pedido: si quiere las dos, son dos pedidos.
- **`desde`** (obligatorio) y **`hasta`** (si no viene, hasta ahora): `AAAA-MM-DD` (el día entero, en la zona de la instancia; `hasta` incluido) o la hora exacta con su `lugar`, como la dice el reporte (`2026-12-02T10:00` y `México`). Si viene del reporte, usá el mismo período que el reporte para que el número coincida.
- **La ventana es de 31 días como máximo.** Para más, son varios pedidos.
- **Con `lista` no van otros filtros** (ni etiquetas, ni compró, ni países, ni bajas): sale la lista entera del período.
- **Las columnas** por defecto: nombre, teléfono, mail, producto, oferta, cuándo, motivo (por qué no se le escribió; en los rechazos, también el motivo del rechazo), baja y número de conversación. Se puede pedir un subconjunto de esas; las de la exportación de siempre no van acá.
- **La baja no se saca**: quien pidió «No más mensajes» por WhatsApp sale con `baja` en `si`. Avisale a la persona que esas no quieren mensajes por WhatsApp.
- La respuesta trae `list_summary`: cuántas personas hubo en el período, cuántas contactó el sistema, cuántas compraron sin mensaje, cuántas esperan el primero, cuántas hay que ir a buscar y por qué (`por_motivo`: `sin_telefono`, `sin_whatsapp`, `apagado` = el mensaje automático no está prendido para ese caso, `otro`). Decí esos números en palabras; los nombres y teléfonos van solo en el archivo, como siempre.

## Las columnas

Por defecto: nombre, teléfono (con el código de país), mail, etiquetas, si compró y la fecha del último formulario. Se pueden sumar `pais`, `baja` y `productos` (los que compró). Si es para un mail, proponé las de por defecto.

## El resumen

Antes de pedirla, en una sola ronda: para qué es, quiénes entran (los filtros en palabras), las columnas y que la baja un aprobador en la página en los próximos 30 minutos. Con el OK, llamá a `export_contacts` y mandá el número y `page_url` tal cual con lo que dice `note`.

## Después

- Para saber si ya se bajó, `get_contact_export` con el `export_id`: el estado (pendiente, bajado o vencido) y cuántas filas salieron.
- Con `contact_export_not_enabled`, esta instancia no tiene la exportación prendida: decilo así y no la armes por otro lado.
- Con `contact_export_too_large` en una lista para ir a buscar, el período tiene demasiados eventos: pedila en partes más cortas.
- Con `contact_export_labels_unavailable`, Chatwoot no dio las etiquetas enteras: probá de nuevo en un rato o pedila sin filtro ni columna de etiquetas. Con `contact_export_rate_limited`, se pidieron demasiadas en la última hora.
