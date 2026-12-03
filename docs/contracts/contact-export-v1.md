# contact-export-v1: exportar contactos y listas (propuesta)

Version del contrato: **1.1** (2026-12-03). La 1.1 suma «Las listas para ir a buscar» (al final) sin cambiar nada de
la 1.0: un pedido sin `lista` se valida, se cuenta y se baja igual que antes.

Estado: **propuesto**. Nada de esto corre en ninguna instancia hasta que se publique una version que lo traiga y se
prenda `CONTACT_EXPORT_ENABLED` en esa instancia. Funcion 1.3 de la lista definitiva del 2026-11-20 («Exportar
contactos y listas»), pieza 4 del mapa de las funciones faltantes de Z1 del 2026-11-26 (decisiones D7 y D12).

## Para que

Sin GHL no hay de donde sacar una lista para el mail, un sorteo o la planilla del asesor. Esto la saca de la base
de la instancia: el Automation Expert arma el pedido con filtros y un aprobador baja el CSV en la pagina.

Exportar no manda nada a nadie. Pero es dato personal: ningun telefono, mail ni nombre va al hilo de Slack ni a un
log.

## El circuito

1. Alguien le pide la lista al AE por Slack. El AE llama a `export_contacts` (plugin `automation-expert-change`).
2. El bridge (`POST /internal/automation-expert/v1/contact-exports`) valida los filtros, lee la base y, si hace
   falta, las etiquetas de Chatwoot, cuenta cuantas personas cumplen y guarda el **pedido** (los filtros, las
   columnas, el conteo y quien lo pidio; ningun telefono) con `create_contact_export_v1`.
3. Al hilo vuelven **solo el conteo y el link** de la pagina (`/flow-approval/exportar/<id>`), con su vencimiento.
4. En la pagina entra un aprobador con «Entrar con Slack» (la misma sesion y la misma lista de aprobadores que la
   pagina de aprobacion de flujos y la del masivo). Ve los filtros, cuantas coincidian al pedirlo y un boton
   «Bajar el CSV». Si entra sin sesion (o con la sesion vencida, tambien al apretar «Bajar el CSV»), el id del
   pedido viaja en el `state` de OAuth con el prefijo `e` (`e<id><secreto>`, como `t`, `c` e `i` en las otras
   paginas) y el callback lo devuelve a `/flow-approval/exportar/<id>`, no a la portada. Esto supera D-13.8
   («se abre el link de nuevo»): ya no hace falta volver a abrir el link del hilo (deuda de #520).
5. Al bajarlo, el bridge vuelve a leer la base y las etiquetas en ese momento (el CSV es de ahora, no del momento
   del pedido), arma el CSV y recien despues marca el pedido como bajado. **Se baja una vez**: un segundo intento,
   o uno pasados **30 minutos** desde el pedido, no baja nada.

## Quien es una persona

Un telefono, en su forma canonica (`_whatsapp_phone_canonical`: `52`/`54` + 10 para Mexico y Argentina), que
aparece en alguna de estas fuentes de la base de la instancia:

| Fuente | Que aporta |
|---|---|
| `contacts` (`phone`), `contact_points` (`phone`) y `channel_identities` (`whatsapp`) | el telefono, el nombre (`full_name`) y el mail (`email`) del contacto |
| `purchase_intents` del tenant (el formulario de la landing) | el telefono, el mail, la fecha y el producto de cada formulario; el nombre sale del `canonical_payload.lead.full_name` de su envio (`precheckout_submissions`) |
| las compras aprobadas de Hotmart sin reembolso ni contracargo, atadas al tenant (`portable_hotmart_purchase_correlations`) | el telefono, el nombre y el mail del comprador, y el producto comprado. Es la misma lectura que «compro» en la audiencia y en los vetos del masivo |
| `contact_opt_out_events` (`whatsapp`) y `contact_authorizations` denegadas vigentes | la baja («No más mensajes»), por el telefono en cualquiera de sus formas o por el contacto. La misma regla que los vetos del masivo |
| Chatwoot (`ChatwootLabelIndex`, el listado de conversaciones de la bandeja) | las etiquetas, por telefono, de las conversaciones con actividad en los ultimos `etiquetas_dias` (90 por defecto, hasta 365) |

El nombre y el mail se eligen en ese orden: el del contacto, el del formulario mas nuevo, el del comprador mas nuevo.

Supuesto: **una base por instancia** (`contacts` no lleva `tenant_ref`). Medido en solo lectura el 2026-11-26: en
la base de ATT1 y en la de Maribel `purchase_intents` tiene un solo `tenant_ref` y `channel_identities` una sola
cuenta.

## Los filtros (`filtros`)

Todos opcionales; sin ninguno, salen todas las personas que no se dieron de baja.

| Clave | Que hace |
|---|---|
| `etiquetas` | tiene al menos una de estas etiquetas de Chatwoot (hasta 10) |
| `sin_etiquetas` | no tiene ninguna de estas (hasta 10) |
| `compro` | `true`: compro; `false`: no compro |
| `producto` | un producto de la instancia (`funnel_ref`): `compro` y el formulario se miran solo para ese producto. Solo junto con `compro` o con la ventana del formulario |
| `formulario_desde`, `formulario_hasta` | dejo un formulario entre esas fechas (`AAAA-MM-DD`, en la zona de la instancia, las dos incluidas; una sola alcanza) |
| `paises` | el pais del telefono (ISO de dos letras, hasta 10), por el indicativo |
| `incluir_bajas` | `false` por defecto: las bajas no salen |
| `etiquetas_dias` | cuantos dias de conversaciones se miran para las etiquetas (1 a 365, 90 por defecto) |

## Las columnas (`columnas`)

Por defecto: `nombre`, `telefono` (E.164: Mexico `+52` + 10, Argentina `+549` + 10, el resto `+` y los digitos),
`email`, `etiquetas` (separadas por `;`), `compro` (`si`/`no`) y `ultimo_formulario` (ISO 8601 en la zona de la
instancia). Opcionales: `pais`, `baja` (`si`/`no`) y `productos` (los comprados, separados por `;`).

Toda celda que empieza con `=`, `+`, `-`, `@`, tabulador o retorno se escribe con un apostrofo adelante (la misma
regla `_SAFE_CSV_START` de la bajada del masivo), para que la planilla no la lea como formula. El telefono va con
`+` adelante, asi que siempre lleva el apostrofo.

## Topes

- La lectura de la base va en paginas de 1.000 personas con cursor por telefono, y corta en **20.000**: una
  instancia con mas personas devuelve `contact_export_too_large` en vez de un CSV a medias.
- Si hacen falta las etiquetas (filtro o columna) y Chatwoot no las da enteras, no sale nada
  (`contact_export_labels_unavailable`): una lista por etiqueta no sale a medias.
- Hasta 20 pedidos por instancia por hora.

## La base (`20261126300000_contact_export_v1.sql`)

Tabla `contact_exports` (sin telefonos). Funciones del bridge, solo `service_role`: `create_contact_export_v1`,
`read_contact_export_v1` y `read_contact_export_people_v1`. Funciones de la pagina, solo `flow_change_approver`, con
la sesion de «Entrar con Slack»: `approver_read_contact_export_v1`, `approver_read_contact_export_people_v1` (solo
con el pedido sin bajar y sin vencer) y `approver_mark_contact_export_downloaded_v1` (una vez, antes del
vencimiento). Interna, de nadie: `_contact_export_people`.

## Las listas para ir a buscar (1.1)

P2 / R5 del diseno del lanzamiento operado desde el AE (2026-12-02). El reporte al equipo del OS
(`reporte_equipo.py`, en `/opt/meta-salud/` del VPS) dice cuantos carritos abandonados y pagos rechazados hay que ir
a buscar a mano; esta es la lista de quienes son. Se pide con `export_contacts` como cualquier otra y se baja igual:
el AE recibe el conteo y el link, y el CSV lo baja un aprobador en la pagina, una vez y en 30 minutos.

**Los filtros.** `lista` (`carrito_sin_contacto` o `pago_rechazado`), `desde` (obligatorio) y `hasta` (opcional: si
no viene, ahora; el bridge guarda ese instante en el pedido, asi la pagina lee la misma ventana). Cada uno es
`AAAA-MM-DD` (el dia entero en la zona de la instancia: `desde` desde su comienzo, `hasta` incluido) o un instante
ISO 8601 con zona (`hasta` no incluido). Con `lista` no va ningun otro filtro (`contact_export_filter_invalid`,
`problem: not_with_lista`), y sin `lista` no van ni `desde` ni `hasta`.

**Quien sale.** Las mismas reglas que el reporte al equipo (su LEEME, decisiones D-c, D-d y D-f), para que el numero
del reporte y las filas del CSV coincidan:

| | |
|---|---|
| Los eventos | los de Hotmart de la base de la instancia recibidos en `[desde, hasta)`: `PURCHASE_OUT_OF_SHOPPING_CART` para `carrito_sin_contacto`, `PURCHASE_CANCELED` para `pago_rechazado` |
| Una persona | el mail del comprador (en minusculas); sin mail, los ultimos 10 digitos del telefono; sin ninguno, el evento. Los eventos repetidos cuentan una vez |
| Contactada | algun evento de la persona tiene un caso con un toque aceptado por Chatwoot (`followup_delivery_attempts.outcome = accepted_by_chatwoot`): no sale |
| Compro | un `PURCHASE_APPROVED` del mismo mail o los mismos ultimos 10 digitos, de cualquier oferta, recibido despues del evento: no sale |
| En espera | una accion viva del caso (`scheduled_actions.status` en `pending`, `deferred`, `retryable_failed` o `delivery_unknown`, los del indice `scheduled_actions_one_live_per_sequence_idx`) o el caso en `grace_period` o `active`: no sale (todavia le va a llegar el primer mensaje) |
| Pago pendiente cancelado | en `pago_rechazado`, la persona cuyos cancelados son todos `payment_failure_refusal_kind = not_a_refusal` (transferencia, efectivo) no es un rechazo: no sale |
| El motivo | por que no se la contacto, en este orden: sin telefono en Hotmart, no se encontro su WhatsApp (caso `unreachable`), el mensaje automatico no esta prendido para ese caso (`processing_error` de piloto sin armar, producto sin flujos, piloto fuera de alcance, medio no habilitado, flujo apagado), otro |

Medido el 2026-12-03 en solo lectura contra las bases de ATT1 y de Maribel, en ventanas de 1, 7 y 30 dias: los conteos
de esta lectura y los del reporte coincidieron (personas, contactadas, en espera, para ir a buscar y su motivo,
pendientes cancelados). Los estados reales de los eventos estan en
`tests/fixtures/contact_export/recover_event_states_20261203.json`.

**Las bajas no se sacan**, como en el reporte: quien pidio «No mas mensajes» por WhatsApp sale con `baja` = `si`.

**Las columnas** (todas por defecto, o un subconjunto): `nombre`, `telefono` (E.164, como el resto de la exportacion;
vacio si Hotmart no lo trajo), `email`, `producto` (el nombre en Hotmart), `oferta` (el codigo), `cuando` (el ultimo
evento de la persona, ISO 8601 en la zona de la instancia), `motivo` (por que no se le escribio; en un rechazo,
primero el motivo del rechazo en castellano), `baja` (`si`/`no`) y `conversacion` (el numero de Chatwoot, si el caso
tiene una). Los de cada persona salen de su evento mas nuevo que los traiga. Las columnas de la 1.0 no van con
`lista`, y estas no van sin ella.

**Lo que vuelve al AE.** El conteo (`matched_count`, las personas para ir a buscar), `list_summary` (eventos,
personas, contactadas, compraron sin mensaje, en espera, pendientes cancelados, para ir a buscar y `por_motivo`) y la
ventana resuelta (`window`, en UTC). Ningun dato personal.

**Topes.** La ventana es de 31 dias como maximo (`contact_export_filter_invalid`, `field: hasta`, `problem:
window_over_31_days`; la base lo vuelve a mirar). Hasta 20.000 eventos en la ventana; con mas,
`contact_export_too_large` (se pide en partes mas cortas). El limite de 20 pedidos por hora se mira al guardar el
pedido, despues de leer los eventos, como en la exportacion de siempre.

**La base (`20261203100000_contact_export_recover_lists_v1.sql`).** La restriccion de columnas de `contact_exports`
acepta el segundo juego, y `create_contact_export_v1` (reescrita, mismos permisos) exige ese juego con `lista` y el de
siempre sin ella. Funcion del bridge, solo `service_role`: `read_contact_export_recover_v1`. Funcion de la pagina, solo
`flow_change_approver`, con la sesion y el pedido pendiente: `approver_read_contact_export_recover_v1` (la lista sale
del pedido guardado). Internas, de nadie: `_contact_export_recover_events` y `_contact_export_check_recover`. Supone,
como el resto, una base por instancia: `webhook_events` no lleva `tenant_ref`.

**Flag.** No hay uno propio: va detras de `CONTACT_EXPORT_ENABLED`. Un bridge con este codigo y una base sin la
migracion sigue exportando como antes; solo un pedido con `lista` falla (503) hasta aplicarla.

## El flag

`CONTACT_EXPORT_ENABLED` (apagado por defecto). Sin el, las rutas del AE y de la pagina no existen (404), el bridge
no llama a ninguna de estas funciones y `/ready` no cambia. Con el, exige `AUTOMATION_EXPERT_CHANGE_ENABLED`,
`FLOW_APPROVAL_ENABLED` con `FLOW_APPROVAL_BASE_URL`, el manifiesto de la instancia y `SUPABASE_BASE_URL` con
`SUPABASE_SERVICE_ROLE_KEY`, y `/ready` dice `contact_export: enabled`.
