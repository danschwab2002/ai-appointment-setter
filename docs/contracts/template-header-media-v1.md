# template-header-media-v1

Versión 1.2.0 (1.0.0: G1-17 E3; 1.1.0: E4, lo que manda lee la capa; 1.2.0: E5, la plantilla nueva con imagen o video). G1-17 E3 del plan de imagen y video en las plantillas: el almacén del **medio del encabezado** de una plantilla aprobada, la propuesta del Automation Expert, la página de aprobación y la revisión diaria del link.

Escrito al construirlo, el 2026-12-10, antes del merge: no afirma nada desplegado ni activado.

## 1. Qué es

Una plantilla de WhatsApp con encabezado de imagen o de video necesita, en cada envío, el link del archivo. Meta no usa el ejemplo que se subió al crear la plantilla. Hasta acá ese link vivía solo en el manifiesto (`[plantillas.imagenes]`) o lo traía a mano cada masivo.

Este contrato guarda ese link por plantilla, como dato:

- el AE lo **propone** y lo **valida**;
- un aprobador lo **aprueba**, lo **descarta** o lo **retira** en `/flow-approval/m/<media_id>`;
- el bridge **vuelve a bajar** el archivo una vez por día y avisa si dejó de servir.

**Desde la 1.1.0 (E4) lo que manda lee esta capa** (§9): el paso nativo de los flujos, el modo directo y el masivo. Aprobar o retirar un medio cambia el envío en el acto, y la página lo dice.

## 2. El flag

`TEMPLATE_MEDIA_LAYER_ENABLED`: apagado por defecto y portable.

Para prenderlo hacen falta:

- `AUTOMATION_EXPERT_CHANGE_ENABLED`;
- `FLOW_APPROVAL_ENABLED`;
- un manifiesto de instancia.

Si falta cualquiera, el bridge no arranca.

Con el flag apagado, las rutas y la página no existen (404 genérico), la revisión diaria no corre y el plugin contesta `template_media_not_enabled`. El bridge no llama a ninguna función de esta migración.

## 3. La base

La migración `20261211200000_template_header_media_v1.sql` crea dos tablas:

- `template_header_media`, con filas permanentes (no se borran);
- `template_header_media_events`, de solo agregar.

Las dos tienen RLS y ningún grant a la API.

### Estados

```
borrador ─▶ validada ─▶ publicada ─▶ retirada
   │            │
   │            ├─▶ vencida (24 h sin aprobar)
   └────────────┴─▶ descartada
```

- Una sola fila `publicada` por `(tenant, aliada, bandeja, plantilla, idioma)`, y una sola abierta (`borrador` o `validada`). Lo garantizan dos índices únicos parciales.
- Hasta 5 abiertas por instancia.
- Lo que se midió del archivo (`sha256`, `bytes`, `content_type`, códecs, hora) queda congelado al validar: la huella (`fingerprint`) lo cubre.
- **Publicar una nueva retira la anterior de la misma plantilla en la misma transacción** (D-f), con `replaced_by` y el evento `template_media_replaced`.

### El estado de la revisión diaria

`check_state` (`ok` o `con_problema`), `last_check_at` y `last_check_problem` son columnas aparte, que solo cambian en una `publicada` y no tocan el estado ni la huella. Un medio con problema **sigue publicado** (D-g).

### Funciones

| Rol | Función |
|---|---|
| `automation_expert_change` | `save_template_header_media_draft_v1`, `record_template_header_media_validation_v1`, `get_template_header_media_v1`, `list_template_header_media_v1` |
| `flow_change_approver` (con la sesión de la página) | `approver_get_template_header_media_v1`, `approver_publish_template_header_media_v1`, `approver_discard_template_header_media_v1`, `approver_retire_template_header_media_v1` |
| `service_role` | `resolve_template_header_media_v1` (las publicadas de una bandeja), `record_template_header_media_check_v1` (el resultado de la revisión diaria) |

Todas son `security definer`; las que escriben toman un candado por instancia. Las del AE y las de la página no tienen `execute` para `anon`, `authenticated` ni `service_role`.

`approver_publish_template_header_media_v1` pide la huella y el `sha256` que el bridge acaba de bajar: si no es el validado, contesta `template_media_file_changed` y no publica.

## 4. Las rutas del AE

Bajo `/internal/automation-expert/v1/template-media`, con la clave del plugin:

- `POST /template-media`: `media` (`plantilla`, `idioma` opcional, `url`), `purpose`, `requested_by`, y `media_id` + `revision` para rehacer. El bridge lee la plantilla del catálogo de la bandeja, **baja el archivo** con `header_media_probe` y corre las reglas. Con bloqueos contesta 422 `template_media_blocked` y no guarda.
- `POST /template-media/{id}/validate`: relee el catálogo y vuelve a bajar el archivo. Si el `sha256` cambió desde que se propuso, bloquea con `medio_cambio`. Sin bloqueos, la base lo congela 24 h y la respuesta trae `approval_url`.
- `GET /template-media?estado=abiertas|todas` y `GET /template-media/{id}`.

**El modelo nunca manda tipo, peso, códecs ni `sha256`:** el pedido no tiene esos campos, y la respuesta no muestra la huella.

### Bloqueos

| Código | Cuándo |
|---|---|
| `plantilla_declarada_en_el_manifiesto` | la plantilla tiene imagen en `[plantillas.imagenes]`: manda el manifiesto (D-c) |
| `plantilla_no_existe` | no está en el catálogo de la bandeja |
| `idioma_requerido` / `idioma_no_existe` | la plantilla está en varios idiomas, o no en ese |
| `plantilla_no_aprobada` | Meta no la aprobó |
| `plantilla_sin_encabezado_de_medio` | su encabezado no es `IMAGE` ni `VIDEO` |
| `link_invalido` | el link no tiene la forma estrecha de `TemplateHeaderMedia` |
| `medio_no_sirve` | el archivo no baja, no es del tipo, pesa más que el tope de Meta o su contenido no sirve |
| `medio_cambio` | al validar, el archivo no es el que se propuso |

### Avisos (no frenan)

- `medio_pesado`: más de 300 KB una imagen o más de 8 MB un video.
- `reemplaza_medio_publicado`: la plantilla ya tiene un medio aprobado (D-f).

## 5. La página

`/flow-approval/m/<media_id>`, con la misma sesión de «Entrar con Slack», la misma lista de aprobadores (`FLOW_APPROVAL_SLACK_APPROVERS`), el mismo CSRF y el mismo PRG que la página de flujos.

- Muestra la plantilla, el link con un «abrir», el tipo, el peso, los códecs y la hora en que lo midió el bridge. **No incrusta la imagen ni el video** (D-h): el `_CSP` de la página queda igual.
- Con un medio ya aprobado para la plantilla, avisa que este lo reemplaza y que Meta revisó otro archivo.
- **Aprobar** vuelve a bajar el archivo antes de llamar a la base: si no baja (`link_no_baja`) o cambió (`medio_cambio`), no aprueba. Avisa al canal con OPS-005 `medio_aprobado`.
- **Descartar** un borrador o una validada.
- **Retirar** una publicada, sin bajar nada. Avisa con OPS-003 `medio_retirado`.

## 6. La revisión diaria

Con el flag, el bridge corre un lazo que arranca con el proceso y vuelve cada 24 h:

1. lee las publicadas de su bandeja (`resolve_template_header_media_v1`, `service_role`);
2. baja cada archivo con `header_media_probe`;
3. deja `ok`, o `con_problema` con el motivo en una línea (`record_template_header_media_check_v1`).

Un archivo que baja pero con otro `sha256` es un problema («el archivo del link cambió desde que se aprobó»).

La base dice si el estado cambió. Solo entonces el bridge avisa al canal, una vez:

- OPS-006 `medio_con_problema`;
- OPS-005 `medio_volvio_a_bajar` al volver.

Un masivo que usaría un medio `con_problema` no se arma (§9).

## 7. Las herramientas del AE

Plugin `automation-expert-change` 0.20.0 (0.21.0 con §10): `propose_template_media`, `validate_template_media` (deja el botón «Revisar y aprobar» con la página `/flow-approval/m/`), `get_template_media` y `list_template_media`. Ninguna aprueba, descarta ni retira.

## 8. Lo que queda para después

- Que la página diga en qué flujos y masivos vivos aparece el medio antes de retirarlo (quedó afuera de E4).
- ~~E5 (D-i): el medio de una plantilla que el AE pide crear a Meta.~~ Hecho en la 1.2.0 (§10).
- `list_templates` todavía no dice el formato del encabezado. `list_template_media` dice cuáles tienen un medio aprobado y cuáles tienen la imagen en el manifiesto.

## 9. Lo que manda lee la capa (1.1.0, E4)

Con `TEMPLATE_MEDIA_LAYER_ENABLED` (y la clave de `service_role`), el bridge lee los medios `publicada` de su bandeja con `resolve_template_header_media_v1` y los deja en memoria (`bridge/header_media_layer.py`):

- al arrancar, antes de los workers que mandan; cada 60 s; y en el acto después de que la página publica o retira. `/ready` dice lo que dejó la última lectura (`template_header_media: publicados:<n>`, o `sin_lectura` si falló) sin volver a leer la base;
- si una lectura falla, queda la última buena: un medio no desaparece de un envío porque la base tardó una vuelta, y `/ready` no da 503 por esto;
- por nombre de plantilla: si un nombre tiene publicado más de un idioma, la capa no usa ninguno (ambiguo) y lo dice en el log;
- un **video** de la capa cuenta solo con `TEMPLATE_VIDEO_HEADER_ENABLED`; sin ese flag, la capa sirve solo sus imágenes.

**El manifiesto manda (D-c):** `WhatsAppTemplateConfig.header_media_for(nombre)` mira primero `[plantillas.imagenes]` y solo si no declara ese nombre, la capa. Así lo leen el modo directo y el paso nativo (con y sin botón de checkout): no hay otro camino. Los envíos que arman sus propios parámetros (A1 con cupón, B1, seguimientos del carrito, ficha, reactivación, descuento) siguen sin medio.

**El validador de flujos** recibe en cada validación (la del AE y la revalidación de la página al publicar) las imágenes del manifiesto más las de la capa, y los videos de la capa (`template_videos`). Un paso nativo con una plantilla de encabezado `VIDEO` y su video publicado pasa; sin el medio, el bloqueo dice que se carga con el AE (`template_media_formats`: los formatos que se cargan con el AE en esta instancia). Sin la capa, los textos y las decisiones son los de antes.

**El masivo:** si la plantilla pide imagen o video y el AE no manda link (o manda el mismo de la capa), va el medio publicado; si ese medio quedó `con_problema` en la revisión diaria, el masivo no se arma (`bulk_send_media_con_problema`, D-g). Con un link distinto del de la capa, manda el link del AE, como antes.

**Vuelta atrás:** retirar los medios en la página y después apagar el flag. Apagar con medios publicados deja bloqueados por el validador a los flujos que los usan, y su envío falla con `approved_template_header_media_not_declared` en vez de salir sin el medio.

## 10. La plantilla nueva con imagen o video (1.2.0, E5)

Con `META_TEMPLATES_MEDIA_ENABLED` (portable; exige `META_TEMPLATES_ENABLED`, `TEMPLATE_MEDIA_LAYER_ENABLED` y `META_APP_ID`, el id numérico de la app de Meta del token de plantillas), el AE pide a Meta una plantilla con encabezado de imagen o de video. La migración `20261211300000_meta_template_request_media_header_v1` solo reemplaza `_meta_template_draft_is_valid(jsonb)` para aceptar la clave nueva del borrador.

1. **El medio, antes que la plantilla.** `propose_template_media` con `para_crear` (`IMAGE` o `VIDEO`), `idioma` y el nombre que va a llevar la plantilla. Si ese nombre e idioma todavía no están en el catálogo, el medio se guarda para él con el formato de `para_crear`; si ya están, se elige como siempre. Sin el flag, `plantilla_nueva_con_medio_apagado`; sin idioma, `idioma_requerido`. No hace falta columna nueva: al validar, la propuesta se rearma con el formato guardado. Después `validate_template_media`, como cualquier medio.
2. **El borrador lo nombra.** `propose_template` con `encabezado_medio` (el `media_id`, un uuid) en lugar de `encabezado`; nunca los dos (`text_or_media_not_both`). El bridge lee el medio con la clave del AE y bloquea si el flag está apagado (`template_header_media_not_enabled`), si no existe (`template_header_media_not_found`), si es de otra plantilla o idioma (`template_header_media_other_template`) o si no está `validada` ni `publicada` (`template_header_media_not_ready`). La burbuja dice «[imagen]» o «[video]».
3. **El pedido congelado** lleva `{"type": "HEADER", "format": "IMAGE"|"VIDEO", "example": {"header_handle": ["<pendiente>"]}}`. El marcador no sale nunca a Meta.
4. **Mandar a Meta** (la página `/flow-approval/t/<id>`, con la sesión del aprobador): primero se busca la plantilla por nombre e idioma, como siempre, así un reintento no vuelve a subir nada. Si no está, el bridge lee el medio, vuelve a bajar el archivo, compara el sha256 con el validado, **publica** el medio si estaba `validada` (el sí a mandar la plantilla es el sí al medio que va en ella, D-i), lo sube con la Resumable Upload API (`POST /<version>/<META_APP_ID>/uploads?file_length&file_type` y `POST /<version>/<upload_id>` con `Authorization: OAuth` y `file_offset: 0`), reemplaza el marcador por el `h` en una copia del pedido y crea la plantilla. El pedido guardado no cambia.
5. **Lo que frena el envío**, cada uno con su texto en la página y guardado como `last_send_error`: `meta_media_not_enabled`, `meta_media_not_ready`, `meta_media_link_failed`, `meta_media_changed` (el archivo cambió desde la validación), `meta_app_id_missing` y `meta_upload_invalid`. Ninguno llega a Meta.

El medio queda publicado antes de que Meta apruebe la plantilla. Es inofensivo: el validador de flujos exige la plantilla aprobada en el catálogo, y apenas Meta la aprueba, la capa ya le sirve el medio (§9).

**Sin captura real:** las respuestas de la subida (`{"id": "upload:…"}` y `{"h": "…"}`) siguen la documentación de Meta; se confirman en E7, con la primera plantilla real y el OK de Dan.

**Vuelta atrás:** apagar el flag (un borrador con `encabezado_medio` se bloquea al validarlo y su envío da `meta_media_not_enabled`). La migración no se deshace mientras haya filas con `encabezado_medio`.
