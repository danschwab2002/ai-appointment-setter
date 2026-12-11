# template-header-media-v1

Versión 1.0.0. G1-17 E3 del plan de imagen y video en las plantillas: el almacén del **medio del encabezado** de una plantilla aprobada, la propuesta del Automation Expert, la página de aprobación y la revisión diaria del link.

Escrito al construirlo, el 2026-12-10, antes del merge: no afirma nada desplegado ni activado.

## 1. Qué es

Una plantilla de WhatsApp con encabezado de imagen o de video necesita, en cada envío, el link del archivo. Meta no usa el ejemplo que se subió al crear la plantilla. Hasta acá ese link vivía solo en el manifiesto (`[plantillas.imagenes]`) o lo traía a mano cada masivo.

Este contrato guarda ese link por plantilla, como dato:

- el AE lo **propone** y lo **valida**;
- un aprobador lo **aprueba**, lo **descarta** o lo **retira** en `/flow-approval/m/<media_id>`;
- el bridge **vuelve a bajar** el archivo una vez por día y avisa si dejó de servir.

**Nada de lo que manda lee esta capa todavía.** Que los flujos y los masivos usen el medio aprobado es E4. Aprobar o retirar un medio hoy no cambia ningún envío, y la página lo dice.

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

Qué hace un masivo con un medio `con_problema` es de E4.

## 7. Las herramientas del AE

Plugin `automation-expert-change` 0.20.0: `propose_template_media`, `validate_template_media` (deja el botón «Revisar y aprobar» con la página `/flow-approval/m/`), `get_template_media` y `list_template_media`. Ninguna aprueba, descarta ni retira.

## 8. Lo que queda para después

- **E4:** que el paso nativo, el modo directo y el masivo lean la capa; que la página diga en qué flujos y masivos vivos aparece el medio; que un masivo no arranque con un medio `con_problema`.
- **E5 (D-i):** el medio de una plantilla que el AE pide crear a Meta. Hoy la tabla exige el nombre de una plantilla que ya existe en el catálogo.
- `list_templates` todavía no dice el formato del encabezado. `list_template_media` dice cuáles tienen un medio aprobado y cuáles tienen la imagen en el manifiesto.
