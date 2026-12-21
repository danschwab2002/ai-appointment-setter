# Contrato del conector de operaciones Slack V1

- **Estado:** Aceptado, implementado y verificado; despliegue y activación pendientes
- **Fecha:** 2026-09-07
- **Servicio:** `supportmagician-slack-connector`
- **Routing:** canal exclusivo por aliado; en el conector compartido `C0C0YEACVT2` es el canal de Johanna. Desde F-133 (2026-10-23) el canal sale sólo de la configuración (ver §10)
- **Productores autorizados:** `johanna` y `att1`
- **Catálogo:** [Catálogo de mensajes operativos V1](../design/slack-operations-message-catalog-v1.md)

## 1. Frontera de confianza

El conector es el único runtime que posee `SLACK_BOT_TOKEN`. Los bridges no
reciben credenciales de Slack. Cada bridge se autentica ante el conector con un
bearer diferente; el conector deriva `tenant_ref` del bearer y nunca lo acepta
del cuerpo.

El caller no puede elegir canal, workspace, texto, bloques, severidad, título ni
metadata de Slack. Sólo admite un comando cerrado, y el servidor renderiza el
mensaje desde el catálogo versionado.

## 2. Configuración

| Variable | Requerida | Regla |
|---|---:|---|
| `SLACK_INGRESS_ENABLED` | sí | `true` habilita admisión autenticada |
| `SLACK_NOTIFICATIONS_ENABLED` | sí | `true` habilita el worker y `chat.postMessage` |
| `SLACK_INTERACTIONS_ENABLED` | sí | default `false`; habilita resolución interactiva firmada |
| `SLACK_CORRELATION_BACKFILL_ENABLED` | sí | default `false`; habilita sólo el backfill operator-only, incluso con interacciones apagadas |
| `SLACK_CONNECTIVITY_CHECK_ENABLED` | no | valida `auth.test` sin publicar |
| `SLACK_BOT_TOKEN` | para Slack | secreto; sólo token de bot `xoxb-…` |
| `SLACK_TEAM_ID` | para Slack | Team ID exacto esperado |
| `SLACK_TENANT_CHANNELS_JSON` | para Slack | mapa server-owned tenant→Channel ID; IDs únicos; puede contener sólo `johanna` hasta que exista el canal ATT1 |
| `SLACK_TENANT_TOKENS_JSON` | para ingreso | tokens distintos de al menos 32 caracteres; sus claves deben ser exactamente iguales a las de `SLACK_TENANT_CHANNELS_JSON` |
| `SLACK_STORAGE_PATH` | para ingreso o salida | dentro del volumen persistente; default `/app/data/slack-connector.sqlite3` |
| `SLACK_WORKER_ID` | no | identidad opaca del único worker |
| `SLACK_POLL_INTERVAL_SECONDS` | no | entre `1` y `60` segundos; también limita la tasa por canal |
| `SLACK_MAX_NONTERMINAL_NOTIFICATIONS` | no | capacidad durable entre `1` y `100000`; cuenta `pending`, `claimed`, `request_started` y `delivery_unknown`; default `10000` |
| `SLACK_STORAGE_PREFLIGHT_ENABLED` | despliegue | `true` valida/abre el volumen aun con ingreso y efectos apagados |
| `SLACK_ACTIVATION_MODE` | salida | `inactive`, `one_shot` o `continuous` |
| `SLACK_ACTIVATION_GENERATION` | salida | entero durable monotónico; positivo fuera de `inactive` |
| `SLACK_OPERATOR_BEARER_TOKEN` | reconciliación | secreto distinto de ambos bearers productores |
| `SLACK_SIGNING_SECRET` | interacciones | secreto de firma Slack; nunca se registra |
| `SLACK_TENANT_OPERATOR_USER_IDS_JSON` | interacciones | allowlist de Slack User IDs por tenant |
| `SLACK_TENANT_OPERATOR_BACKENDS_JSON` | interacciones | base URL y tokens read/write distintos por tenant; secreto. La base URL es `https`, salvo el bridge del mismo stack declarado en `SLACK_OPERATOR_INTERNAL_HOST` |
| `SLACK_OPERATOR_INTERNAL_HOST` | no | default vacío. `host:puerto` exacto del bridge del mismo stack (`appointment-bridge:8000`), el único backend al que el conector le habla por `http`. Nombre de servicio de una sola etiqueta, en minúsculas, que no sea un número, y puerto explícito; con otra forma el conector no arranca (`invalid_operator_internal_host`). Ver §10 |
| `SLACK_TENANT_CONVERSATION_BASE_URLS_JSON` | no | mapa server-owned tenant→URL base `https` de las conversaciones de Chatwoot (`https://<host>/app/accounts/<cuenta>/conversations`); con ella la tarjeta `HND-001` lleva el botón «Ir a la conversación» construido del lado del servidor desde `component=chatwoot.conversation.<n>`; sin ella la misma tarjeta sale sin botón |
| `SLACK_MUTED_EVENT_CODES` | no | default vacía: salen todos. Lista separada por comas de los avisos que se registran y no se publican. Sólo acepta `HND-006`, `HND-013` e `IDL-001`; cualquier otro valor impide arrancar (`invalid_muted_event_codes`). Vale para todos los tenants del conector. Ver «Avisos callados» |

Los booleanos sólo aceptan `true` o `false`. Una combinación incompleta impide
arrancar. La presencia de credenciales no habilita efectos. Dos tenants no
pueden compartir Channel ID. Hasta el 2026-10-23 el código reservaba
`C0C0YEACVT2` a Johanna (`reserved_johanna_channel`); desde F-133 el canal de
cada tenant sale sólo de `SLACK_TENANT_CHANNELS_JSON`, y en el conector
compartido la configuración sigue siendo `{"johanna":"C0C0YEACVT2"}`. Nunca
se usa el canal de otro aliado como fallback.

## 3. Admisión

### `POST /internal/v1/notifications`

Cabecera obligatoria:

```http
Authorization: Bearer <secreto exclusivo del bridge>
X-Expected-Tenant-Ref: <tenant canónico esperado por el bridge>
Content-Type: application/json
```

El bearer y `X-Expected-Tenant-Ref` se validan antes de leer o persistir el
cuerpo. El tenant esperado debe coincidir exactamente con el tenant derivado del
bearer; la cabecera no selecciona tenant ni sustituye la autenticación. El cuerpo
máximo es 8192 bytes y
sólo admite estas claves:

```json
{
  "event_id": "11111111-1111-4111-8111-111111111111",
  "event_code": "HND-001",
  "dedupe_key": "<sha256 hexadecimal de 64 caracteres>",
  "occurred_at": "2026-09-07T22:00:00Z",
  "subject_ref": "C-1A2B3C4D",
  "reason_code": "manual_handoff_required",
  "component": "chatwoot_projection",
  "state": "pending",
  "count": 1,
  "deadline_at": "2026-09-08T22:00:00Z"
}
```

Requeridos: `event_id`, `event_code`, `dedupe_key` y `occurred_at`. Los demás
son opcionales. No se aceptan nombres, teléfonos, emails, JIDs, texto libre,
URLs, payloads del proveedor, canal, tenant ni bloques Slack.

- `event_code` debe pertenecer a las 49 plantillas V1.
- `dedupe_key` es el SHA-256 de la semántica estable del evento, calculado por el
  productor sin incorporar PII en claro.
- `subject_ref`, cuando existe, usa el formato opaco `C-…`; define el hilo dentro
  del tenant.
- en `HND-001` el `subject_ref` sigue definiendo el hilo pero no se muestra: el
  equipo ve el motivo y `component=chatwoot.conversation.<n>`, y el botón «Ir a la
  conversación» cuando el tenant tiene `SLACK_TENANT_CONVERSATION_BASE_URLS_JSON`.
  El clic en ese botón llega como `block_actions` con `action_id`
  `open_handoff_conversation` y el conector lo reconoce con `200 {}` sin efectos.
- códigos de motivo, componente y estado son identificadores machine-readable,
  no copy libre.

Respuestas:

| HTTP | Resultado |
|---:|---|
| `202` | admitido y persistido como `pending` |
| `200` | replay exacto; no crea ni publica otro aviso |
| `400` | esquema o valor inválido |
| `401` | bearer ausente o inválido |
| `403` | attestation de tenant ausente o distinta del bearer |
| `404` | ingreso deshabilitado |
| `409` | `event_id` o dedupe reutilizado con semántica distinta |
| `413` | cuerpo demasiado grande |
| `503` | storage no disponible o tenant todavía sin canal exclusivo |

Las respuestas `200/202` incluyen `tenant_ref`, `notification_id` y
`delivery_state`; el productor exige que `tenant_ref` coincida con el esperado.
La respuesta no incluye el payload ni secretos.

### Avisos callados

`SLACK_MUTED_EVENT_CODES` calla la publicación, no el evento. El bridge no lo
sabe: admite el aviso como siempre y recibe `202` con `delivery_state=rejected`.
El conector lo guarda ya terminal (`rejected`, `failure_code=muted_by_configuration`):
no entra a la cola, no cuenta para la capacidad, no gasta la activación y el
worker no lo toma. La fila queda, así que sacar el código de la lista no publica
lo viejo: el mismo aviso da `200` o `409`. Sólo sale lo que se admite después.
Un aviso ya admitido como `pending` antes de callar el código se publica igual.

Con la lista cargada, `/ready` del conector suma `muted_event_codes` (los códigos)
y `muted_notifications` (cuántos se callaron por código, acumulado). Sin ella,
`/ready` no cambia.

### Productor durable desde los bridges

Johanna y cada runtime portable proyectan correlaciones no resueltas desde
`hotmart_purchase_intent_correlations` mediante
`slack_correlation_notification_projection`. El claim está limitado a una fila,
lease de 30–900 segundos y fencing por token/generación. Un runtime portable
también presenta la versión exacta de su binding activo en cada claim.

El productor exige `https` hacia el conector, salvo loopback y salvo el conector
del mismo stack declarado en `SLACK_CONNECTOR_INTERNAL_HOST` del entorno del
bridge (`slack-connector:8000`, misma regla de forma que
`SLACK_OPERATOR_INTERNAL_HOST`). El bridge no cambia de código para usarlo.

Los IDs y dedupe keys enviados al conector se derivan de forma determinista del
evento durable. Un resultado de admisión incierto se reintenta; rechazo explícito,
conflicto semántico o tenant mismatch detienen el worker y degradan `/ready`.
Una finalización Supabase incierta no repite ciegamente Slack: deja vencer el
lease y recupera mediante el mismo ID idempotente. La proyección es default-off y
requiere URL, bearer y worker ID completos.

### `GET /internal/v1/notifications/{event_id}`

Usa el mismo bearer. Sólo devuelve una notificación del tenant derivado. Expone
estado, código de evento y, tras aceptación, la referencia Slack
`channel_id/message_ts/thread_ts`. Un evento de otro tenant se comporta como
`404`.

## 4. Persistencia y estados

SQLite vive exclusivamente en el volumen persistente. El servicio usa WAL,
`synchronous=FULL`, transacciones `BEGIN IMMEDIATE`, constraints únicas y un
lock de instancia del sistema operativo.

```text
pending
  → claimed
  → request_started
      → accepted
      → rejected
      → delivery_unknown
```

- El ack `202` ocurre después del commit durable.
- Un replay exacto reutiliza el registro existente.
- `(tenant_ref,event_id)` y `(tenant_ref,event_code,dedupe_key)` son únicos.
- El worker persiste `request_started` antes de llamar a Slack.
- Una caída antes de `request_started` vuelve a `pending` al reiniciar.
- Una caída, cancelación, timeout, error de transporte o respuesta no verificable
  después de `request_started` termina en `delivery_unknown` y nunca se reintenta
  automáticamente.
- Cualquier `delivery_unknown` durable detiene globalmente el worker, incluso tras
  restart o revalidación de `auth.test`; sólo una reconciliación explícita puede
  desbloquear la salida.
- Un rechazo explícito `ok=false` de Slack termina en `rejected`; tampoco se
  reintenta automáticamente.
- `accepted` exige canal y `ts` exactamente válidos y se finaliza junto con el
  binding durable del hilo.
- El primer `subject_ref` aceptado crea la raíz `(tenant_ref,subject_ref)`; los
  siguientes mensajes del mismo tenant/objeto usan ese `thread_ts`.

El despliegue debe tener **exactamente una réplica y un worker Uvicorn**. Una
segunda instancia que comparta el volumen queda `not_ready`. No se admite
escalar horizontalmente esta implementación SQLite.

## 5. Render y privacidad

`src/slack_correlation/catalog.py` contiene las 49 entradas cerradas: severidad,
título y familia. El mensaje sólo muestra la etiqueta server-owned del tenant,
referencia opaca, códigos cerrados, conteos y timestamps UTC. No admite copy ni
bloques elegidos por el caller.

## 6. Operación

- `GET /health` prueba vida del proceso.
- `GET /ready` es `200` sólo si la combinación activa tiene almacenamiento,
  identidad Slack verificada y worker corriendo.
- `ledger` expone exclusivamente los conteos `pending`, `claimed`,
  `request_started` y `delivery_unknown`; no expone payloads ni identidades.
- `activation` expone modo, generación, presupuesto, consumo y verificación.
- `mode=inactive`: sin ingreso ni efectos.
- `mode=admission_only`: persiste, pero no publica.
- `mode=connectivity_verified`: `auth.test` coincidió; no implica publicación.
- `mode=operational`: ingreso/salida configurados y worker activo.
- `mode=storage_unavailable` o `connectivity_failed`: HTTP `503`.

Los logs no contienen cuerpos, credenciales, firmas ni errores crudos de Slack.

## 7. Activación y reconciliación operator-only

`one_shot` asigna presupuesto durable `1` a una generación. El consumo ocurre en
la misma transacción que `request_started`, por lo que un restart no repone el
presupuesto. Reutilizar una generación con otro modo o retrocederla falla
cerrado. Una generación nueva también se rechaza mientras exista cualquier
`claimed`, `request_started` o `delivery_unknown`. `continuous` sólo acepta una generación nueva después de que el operador
haya verificado una generación `one_shot` consumida mediante
`POST /internal/v1/operator/verify-activation`.

`POST /internal/v1/operator/reconcile-delivery` exige el bearer operador y un
schema cerrado. `confirm_delivered` requiere `tenant_ref`, UUID,
`message_ts` y `thread_ts` opcional; el canal proviene exclusivamente del binding
tenant→canal y del registro admitido. `confirm_not_delivered` no acepta evidencia Slack, audita la
decisión y reencola de forma segura; si corresponde a la generación one-shot
vigente, repone su presupuesto. Ambas decisiones se registran en el audit ledger.
Los bearers productores no autorizan ninguna ruta operador.

## 8. Backup y restore

`python -m slack_correlation.store backup` usa backup online consistente de
SQLite, valida integridad/schema y publica atómicamente con permisos `0600`.
`restore` exige destino offline mediante el mismo instance lock, valida antes de
reemplazar y usa copia temporal, `fsync` y rename atómico. La validación exige las
tablas, columnas, claves, índices únicos, checks, foreign keys, singleton de
activación e invariantes lógicos exactos de V6; `user_version` por sí solo no es
suficiente. Restore admite snapshots V2–V5 sólo tras rechazar objetos ejecutables
o ajenos, migrarlos en una transacción única sobre la copia temporal y validar V6
antes del rename. Antes de publicar, checkpoint/quiesce el destino anterior,
elimina sus sidecars `-wal`/`-shm` y hace `fsync` del directorio; después usa rename
atómico y otro `fsync` del directorio.
Véase el runbook operativo de backup/restore.

## 9. Extensión interactiva

Botones, modales y actualización de mensajes se rigen por el contrato
`slack-correlation-resolution-v1`. Permanecen default-off y exigen firma Slack,
anti-replay durable, allowlist tenant/canal/usuario y revalidación contra
Supabase Cloud. Events API, Incoming Webhooks y Socket Mode siguen fuera de
alcance.

## 10. Un conector por instancia (F-133)

Cada instancia nueva corre su propio conector en su stack, con su propia app de
Slack ([`deploy/slack-app-manifest-instancia-v1.json`](../../deploy/slack-app-manifest-instancia-v1.json)).
No hay variables de un solo tenant: es el mismo conector, con **una sola clave** en
cada mapa `SLACK_TENANT_*_JSON` (la `ally_ref` de la instancia). La forma de la
configuración:

```
SLACK_TENANT_CHANNELS_JSON={"<ally_ref>":"<Channel ID de la instancia>"}
SLACK_TENANT_OPERATOR_USER_IDS_JSON={"<ally_ref>":["<User ID>"]}
SLACK_TENANT_OPERATOR_BACKENDS_JSON={"<ally_ref>":{"base_url":"http://appointment-bridge:8000","read_token":"…","write_token":"…"}}
SLACK_OPERATOR_INTERNAL_HOST=appointment-bridge:8000
```

Del lado del bridge, `SLACK_CONNECTOR_BASE_URL=http://slack-connector:8000` y
`SLACK_CONNECTOR_INTERNAL_HOST=slack-connector:8000`.

Reglas de la excepción `http`:

- sólo hacia el `host:puerto` declarado, y la URL tiene que ser exactamente
  `http://<host:puerto>` (con o sin `/` final): otro servicio, otro puerto, una
  ruta o un usuario se rechazan;
- un dominio con puntos o una IP no entran ni en la variable: `http` hacia afuera
  no se puede declarar;
- sin la variable (el default, y el conector compartido de Johanna y ATT1) todo
  backend sigue exigiendo `https`.

Es un control compensatorio, no la prueba de que el tráfico no sale del host: el
nombre lo resuelve el DNS del contenedor (misma regla que
`AUTOMATION_EXPERT_INTERNAL_HOST` y la excepción `authority_internal_http` de la
revisión diaria).

La app de cada instancia recibe a Slack por HTTP con firma (`/slack/interactions`,
HMAC `v0`, 300 s de tolerancia) y sólo pide `chat:write`. Sin Socket Mode, sin
Events API y sin slash commands.

**La revisión diaria** (`daily_feedback_app.py`) valida `SLACK_CONNECTOR_BASE_URL`
por su cuenta. Con la misma `SLACK_CONNECTOR_INTERNAL_HOST` en su entorno acepta
el conector del stack por `http`, con esta misma regla, y `/ready` lo declara como
la excepción `slack_connector_internal_http` (ver `daily-feedback-production-v1.md`).
Sin la variable, sigue exigiendo `https`.
