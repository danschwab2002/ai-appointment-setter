# Contrato `lead.precheckout` V1 — Lancemos → bridge

- **Estado:** V1.0.0 y V1.1.0 desplegados; compatibilidad V1.0.0 preservada y matriz productiva V1.1.0 verificada para los seis pares; admisión durable con teléfono inválido verificada sin autoridad WhatsApp; first-touch selectivo activo y con entrega productiva acreditada
- **Versiones externas:** `1.0.0`, `1.1.0`
- **Endpoint:** `POST /webhooks/lead`
- **Emisor previsto:** `/api/lead` server-side de la landing
- **Segundo emisor (bridge 1.2.0, apagado por defecto con `GHL_PRECHECKOUT_ADAPTER_ENABLED`):** el adaptador del formulario de GHL, `POST /webhooks/adapters/ghl/lead-precheckout`, que traduce el webhook de GHL a este evento `1.1.0` con `source.system = "landing"` y lo admite por la admisión portable. Ver [ghl-precheckout-adapter-v1.md](ghl-precheckout-adapter-v1.md).

## Propósito y límite

El evento prueba que una persona presionó **Continuar al pago**. Crea o enlaza una
`purchase_intent`; no prueba que abrió Hotmart, abandonó ni falló un pago. V1.0.0
no concede autorización. V1.1.0 aporta evidencia versionada de una autorización
comercial explícita para WhatsApp, pero el request outbound continúa sujeto a
reevaluación temporal, stops autoritativos y presupuesto compartido.

La ausencia de un evento posterior nunca se convierte en abandono. Sólo
`PURCHASE_OUT_OF_SHOPPING_CART` confirma abandono y sólo `PURCHASE_APPROVED`
confirma compra. La extensión diferida puede ofrecer ayuda después de 60 minutos
basándose únicamente en el formulario autorizado; su copy no puede afirmar
abandono, intento de pago ni ausencia de compra.

## Transporte autenticado

```text
POST /webhooks/lead
Content-Type: application/json; charset=utf-8
User-Agent: lancemos-lead-relay/1.0
X-Lancemos-Event: lead.precheckout
X-Lancemos-Delivery: <mismo ULID que body.id>
X-Lancemos-Signature: sha256=<HMAC-SHA256 hex del body crudo>
```

El bridge limita el body a 64 KiB, calcula el HMAC sobre los bytes recibidos y
usa comparación constante antes de parsear JSON. Después valida que ambos
headers de identidad coincidan con el body y que `created_at` esté dentro de la
ventana configurada.

El secreto vive sólo en los runtimes server-side. Nunca se expone en JavaScript
del navegador, query strings, logs o Git.

## Alcance implementado

El singleton legado de Johanna acepta únicamente la relación cerrada de seis
pares publicada abajo. Cada runtime con manifiesto explícito acepta las landings
declaradas en su propio binding: la de la oferta por defecto y, desde la
migración `20260930000200`, una por cada oferta de `additional_offer_landings`
(ver "Varias landings por binding" abajo). No hereda la relación multi-par de
Johanna aunque copie alguno de sus valores.

```text
site       = <site de la landing>
landing_id = <landing declarada>
offer.code = <oferta de esa landing>
hotlink    = <hotlink del binding>
```

Un payload que no coincide exactamente con una landing del binding configurado
se clasifica como inválido y devuelve `400 invalid_lead_precheckout_payload`. En
runtimes con manifiesto explícito, el bridge envía tenant, funnel y versión
server-owned a la RPC portable; ésta exige la fila durable activa exacta y vuelve
a comprobar todo el scope comercial canónico contra esa fila. Sin manifiesto, la
RPC legada de Johanna aplica los seis pares exactos y rechaza cualquier cruce
entre ellos.

### Varias landings por binding (migración `20260930000200`)

Una aliada vende el mismo producto con una oferta por landing, y sus landings
pueden estar en sitios y hosts distintos. En un runtime con manifiesto explícito
la terna `(source.site, source.landing_id, offer.code)` tiene que ser la de una
landing del binding, con el host y la ruta de `source.page_url` de esa misma
landing:

- la landing de la oferta por defecto: `lead_site`, `lead_landing_id`,
  `lead_page_host`, `lead_page_path` y `offer_code`;
- la de cada oferta adicional, declarada en `additional_offer_landings` (un
  objeto `offer_code`, `site`, `landing_id`, `page_host`, `page_path` por oferta,
  en el orden de `additional_offer_codes`). El manifiesto v2 la llena desde
  `[[hotmart.ofertas]]`.

Un par cruzado (la oferta de una landing en la página de otra, el sitio o el host
de otra landing, o una oferta sin landing declarada) se rechaza con `400` en el
bridge y con `observed_precheckout_assurance_mismatch` u
`observed_precheckout_raw_canonical_mismatch` en la RPC. Sin
`additional_offer_landings` el formulario entra solo por la landing de la oferta
por defecto, como antes. La intención es una por oferta: la misma persona en dos
landings deja dos intenciones, y el carrito y el pago fallido de cada oferta se
correlacionan con la suya.

La autoridad PostgreSQL de Johanna se publica como una relación inmutable y
cerrada de seis pares `landing_ref → offer_ref`; no admite ofertas comodín:

```text
ads-a → bxjge6zq
ads-b → mgbgpp19
ads-c → s1qfxm7m
org-a → jtt6fcsm
org-b → ecyu87q0
org-c → ulhzpw9a
```

La misma relación se vuelve a comprobar en admisión, creación/reutilización de
la intención, scheduling, reevaluación y autorización final del comando. Cada
oferta tiene scopes exactos de correlación Hotmart y timer. El límite piloto
histórico 1/1 no concede autoridad a esta ruta: el efecto usa
`johanna-precheckout-delayed-first-touch-production / 1`, con control
`inactive / 0` para conservar el contrato de readiness del runtime y con
`PRECHECKOUT_DELAYED_OUTBOUND_ENABLED` como gate externo. Publicar la relación
no recorre submissions, timers ni commands históricos.

## Payload

Se aceptan exactamente las claves declaradas por el contrato externo:

```text
id, event, version, created_at, source, data, dedupe_key
```

El adapter valida recursivamente:

- ULID y versión exactos; `version` no se recorta ni normaliza y cualquier variante
  devuelve HTTP 400 antes de invocar la RPC;
- relación conocida `landing_id → offer.code`;
- host/path HTTPS de landing;
- email normalizado `lower + trim`;
- composición teléfono = prefijo + número nacional;
- teléfono real por país con `phonenumbers`;
- producto, hotlink, moneda y checkout oficial;
- `dedupe_key = site:offer:email_normalizado`;
- consentimiento exacto según la versión externa.

Los demás textos usan una única regla de borde en parser y RPC: sólo se recorta
whitespace ASCII (`space`, tab, CR/LF, form feed y vertical tab). Whitespace Unicode
no se normaliza implícitamente.

Consentimiento V1.0.0:

```text
marketing_optin=false
notice=<texto no vacío>
```

Consentimiento V1.1.0:

```text
marketing_optin=true
whatsapp_contact=true
copy_version=johanna-precheckout-whatsapp-disclosure-v1
```

El relay server-side fija esos valores después de la interacción correspondiente
en la landing; no toma `copy_version` ni la autoridad desde parámetros libres del
navegador. El HMAC cubre el body exacto.

La RPC vuelve a comprobar que el timestamp, scope, nombre, país, producto, oferta,
precio, moneda, checkout y dedupe raw firmados coincidan con su representación
canónica. También exige que `data.buyer.email` normalizado coincida con
`identity.email` y, cuando el teléfono es válido, que
`buyer.phone == '+' + phone_country_code + phone_national` y que esa composición
coincida con `identity.phone`. Una divergencia
produce `observed_precheckout_raw_canonical_mismatch` o
`observed_precheckout_identity_mismatch` y rollback total.

En V1.0.0, un teléfono presente pero inválido no invalida la intención: se
persiste como `normalized_phone=NULL`, `tracking_incomplete` y sin autoridad. En
V1.1.0 se conserva la admisión durable y la identidad útil por email, pero el
teléfono inválido se representa como `normalized_phone=NULL`,
`whatsapp_contact_authorized=false` y `activation_authorized=false`; no se crea
timer ni se concede autoridad de contacto.

## Representación durable

La RPC legada `admit_observed_lead_precheckout` y la RPC de manifiesto explícito
`admit_portable_observed_lead_precheckout` escriben atómicamente:

```text
precheckout_submissions
purchase_intents
purchase_intent_submissions
```

Invariantes V1.0.0:

```text
contract_version=1.0.0
provisional=false
provider_observed=true
activation_authorized=false
whatsapp_contact_authorized=false
```

Invariantes V1.1.0:

```text
contract_version=1.1.0
provisional=false
provider_observed=true
consent.copy_version=johanna-precheckout-whatsapp-disclosure-v1

si identity.phone_valid=true:
  activation_authorized=true
  whatsapp_contact_authorized=true

si identity.phone_valid=false:
  identity.phone ausente
  activation_authorized=false
  whatsapp_contact_authorized=false
```

`id` deduplica retries exactos. Un body distinto bajo el mismo ID registra
`semantic_conflict`. Para el alcance inicial, submissions distintas del mismo
email/oferta reutilizan una intención viva. Una V1.1.0 válida puede promover la
misma intención consistente de `false|false` a `true|true`; una V1.0.0 posterior
no revoca esa evidencia porque expresa ausencia de opt-in, no opt-out. Un teléfono
contradictorio marca `identity_conflict`, revoca ambas marcas locales y no concede
contacto.

En la RPC portable (migración `20261223200000`), una submission con el mismo
teléfono y otro email deja de ser conflicto cuando ella y la intención viva tienen
permiso de WhatsApp: la intención queda con el último email. Sigue siendo conflicto
si el email ya es de otra intención viva, si cambia el teléfono o si la submission
no trae permiso. Una submission con permiso limpia el `identity_conflict` que dejó
un evento de Hotmart cuando la intención conserva el permiso de WhatsApp; el
conflicto entre formularios apaga los dos permisos y no se limpia.

Una correlación `resolved` de `PURCHASE_OUT_OF_SHOPPING_CART` conserva las marcas
V1.1.0 para que el timer pueda reevaluarlas. Compra, `conflict`, `ambiguous`,
opt-out, takeover y cualquier restricción autoritativa siguen prevaleciendo.

Ambas RPC son `SECURITY DEFINER`, fijan `search_path` y sólo `service_role`
recibe `EXECUTE`. La RPC portable además bloquea la fila exacta de
`commercial_ally_runtime_bindings` con estado `active`. La admisión portable no
crea timers, actions, commands, secuencias, mensajes, delivery attempts ni
llamadas a Hermes; la extensión first-touch legada descrita abajo no se porta en
este corte.

## Extensión first-touch diferido

- **Estado:** contrato, timer, reserva one-shot y conexión al worker/sender desplegados; gate outbound selectivo activo y entrega `delivered` acreditada; dispatcher general no requerido.
- **Diseño:** [first-touch diferido desde precheckout](../design/precheckout-delayed-first-touch.md).

Una admisión V1.1.0 nueva y autorizada crea o reutiliza localmente y de forma atómica un
timer durable:

```text
observed_at = submitted_at
due_at = submitted_at + 60 minutos
source_kind = precheckout_intent
```

Un replay exacto conserva el mismo intent y timer. Una submission V1.1.0
autorizada posterior para la misma intención mantiene ese único timer, actualiza
su fuente y reinicia `due_at` a 60 minutos desde su propio `submitted_at`; una
submission anterior no puede adelantarlo. V1.0.0, consentimiento falso,
teléfono inválido, conflicto durable o lifecycle distinto de
`waiting_for_purchase` no programan.

Al vencer, PostgreSQL vuelve a comprobar consentimiento, lifecycle, compra,
opt-out, takeover, ownership, scope, producto, oferta y account/inbox. Un evento
Hotmart específico ya admitido prevalece y terminaliza el timer sin mensaje
genérico. Sólo la ausencia de esa señal y de todos los stops permite competir por
el ledger físico compartido.

La reserva deja la command en `reserved`, no en request-start. Inmediatamente
antes del POST, el RPC de autoridad comparte locks con los stop writers, vuelve a
comprobar las mismas autoridades y recién entonces cambia atómicamente a
`request_started`; oculta nombre/email/producto y terminaliza sin envío cuando
aparece un stop. Commands `reserved` se reproyectan sin POST tras una falla y un
`request_started` recuperado termina `delivery_unknown` sin resend. La cancelación
durante el sender o su
finalización corta el proceso hijo aislado del POST y ejecuta una persistencia
`delivery_unknown` protegida y acotada, incluso ante cancelaciones repetidas; una
confirmación ausente exige reconciliación, y replay/restart hacen cero POST
adicionales.

El template definido para esta situación es
`johanna_interes_precheckout_01`, `es_EC`, `MARKETING`, copy version
`johanna-precheckout-delayed-first-touch-v1`. Producción exige aprobación Meta
del body exacto y sincronización en Chatwoot; este contrato no las presume.

## Respuestas

| HTTP | Resultado |
|---|---|
| `200` | `received`, `duplicate` o `conflict`, después de admisión durable |
| `400` | JSON, forma o headers incoherentes |
| `401` | firma inválida o evento stale/futuro |
| `413` | body mayor a 64 KiB |
| `503` | receiver apagado/configuración o persistencia no disponible |

El emisor puede reintentar el mismo `id`; los retries son idempotentes. En este
corte, la respuesta conserva `activation_authorized=false` y
`contact_authorized=false`: no pretende proyectar el estado durable final porque
una colisión de identidad puede negar la autoridad dentro de la transacción. La
fuente autoritativa es `purchase_intents`, no la respuesta de transporte.

## Diferencias deliberadas respecto del documento fuente

1. Hotmart mantiene `POST /webhooks/hotmart` y Hottok. Los eventos se normalizan
   internamente, pero no comparten la puerta ni el secreto de la landing.
2. Silencio después del pre-checkout no autoriza inferir abandono. La extensión
   desplegada permite, sólo bajo sus gates finales, un first-touch veraz después de 60 minutos, sin atribuir a
   Hotmart un evento inexistente.
3. V1.0.0 bloquea todo contacto proactivo; V1.1.0 supera el gate local de
   autorización y continúa bloqueado por reevaluación y fronteras comerciales.
4. La respuesta llega después de persistir durably; no se usa una cola en memoria.
5. No existe fallback a email en este corte: teléfono inválido queda para revisión.
6. El wording concreto se administra en la landing. El relay sólo puede emitir
   V1.1.0 mientras ese wording corresponda a la `copy_version` contractual.
