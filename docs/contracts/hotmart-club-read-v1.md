# Contrato: lo que dice Hotmart del acceso de una persona (hotmart-club-read-v1)

- **Estado:** propuesta, escrita con el código (G1-10b del programa etapa-1, 2026-12-12). No dice que nada esté desplegado ni activado: el flag está apagado por defecto y la lectura nunca se probó contra la API real (§6).
- **Contrato:** `hotmart-club-read-v1`, versión `0.1.0` (propuesta).
- **Diseño:** «G1-10 · R4: reenviar accesos. Investigación» (vault del OS, `coordinacion/etapa-1/investigacion-g1-10-reenviar-accesos.md` §1 y §3 G1-10b). La API pública de Hotmart no reenvía el acceso (es una acción del panel); sí deja leer.
- **Depende de:** `customer-status-v1` (la ruta «Es cliente» del SOUL común) y la regla D7 (el agente no pide el correo). Reusa `src/bridge/hotmart_api.py` (token y errores) sin cambiarlo.
- **Código:** `src/bridge/hotmart_club.py`, cableado en `src/bridge/app.py`. Flag `HOTMART_CLUB_READ_ENABLED`, apagado por defecto.

## 1. Qué hace

Cuando el mensaje de la persona habla del acceso al programa («no puedo entrar», «no me llegó el acceso», «olvidé mi contraseña»…), el bridge busca el correo del contacto en la base (`contact_points`/`contacts`, por las formas del teléfono del WhatsApp) y lee en Hotmart:

1. si tiene usuario en el Club del producto, y su estado (`ACTIVE`, `BLOCKED`, `BLOCKED_BY_OWNER`, `OVERDUE`);
2. si entró alguna vez (y cuándo fue la última);
3. si tiene una compra `APPROVED` o `COMPLETE` con ese correo, de un producto de la instancia.

Lo deja en la entrada del agente (`hotmart_access`, §3) y, si el turno o uno siguiente de la misma conversación deriva, en una nota privada para el equipo (§4). **Solo lectura:** dos `GET`; no reenvía nada ni escribe en Hotmart ni en la base.

## 2. Los endpoints

Documentación pública de Hotmart, leída el 2026-12-12 **[sin verificar contra una respuesta real: §6]**:

| Endpoint | Qué trae | Doc |
|---|---|---|
| `GET /club/api/v1/users?subdomain=<sub>&email=<mail>` | `items[]`: `user_id`, `name`, `email`, `role`, `status`, `type`, `first_access_date`, `last_access_date`, `access_count`, `purchase_date`, `progress`, `engagement`, `class_id`. `subdomain` obligatorio (422 sin él); `email` acepta una parte del correo. | https://developers.hotmart.com/docs/en/v1/club/get-users-club/ |
| `GET /payments/api/v1/sales/history?buyer_email=<mail>` | `items[]`: `product.id`, `buyer.email`, `purchase.status`, `purchase.approved_date`… Sin filtro de estado devuelve solo `APPROVED` y `COMPLETE`. | https://developers.hotmart.com/docs/en/v1/sales/sales-history/ |

Reglas de lectura (el código no confía en los filtros): cuenta solo la fila con el **correo igual** (el filtro del Club es parcial); una venta cuenta solo con estado `APPROVED` o `COMPLETE` y, si la instancia conoce sus productos, con un `product.id` de los suyos; una fecha puede venir en segundos (el ejemplo del Club) o milisegundos (ventas); «nunca entró» es sin `first_access_date` (o 0) y sin `access_count` mayor que 0. Todo lo que no es 200 (un 404 incluido) es «no se pudo leer», nunca «no es alumna».

## 3. La entrada del agente

`hotmart_access`, solo con lo que se pudo leer:

```json
{
  "club_user": true,
  "club_status": "ACTIVE",
  "ever_entered": false,
  "approved_purchase": true,
  "purchase_email": "us***@hotmart.com"
}
```

`club_status` y `ever_entered` van solo si tiene usuario (la fecha del último acceso queda para la nota del equipo). El correo va **enmascarado** (dos letras, `***`, el dominio): el agente puede nombrarlo para que la persona sepa en qué bandeja buscar, nunca pedirlo. Sin correo en la base, o si las dos lecturas fallan, la entrada no viaja y el agente contesta como hoy. Lo que hace el agente con esto lo dice el SOUL común («Es cliente», bullet «Acceso»): primero el paso a paso del bloque, también si nunca entró; sin compra aprobada, el plazo de su medio o derivar; si algo no cierra, derivar.

## 4. La nota al derivar

Con una lectura vigente en la conversación (§5), toda derivación del entrante deja una nota privada, una por derivación (marcador `[supportmagician-derivacion-acceso:<handoff_request_id>]`), después de la pausa y de la nota del link. Lleva el **correo entero** (es el que el equipo busca en el panel para reenviar: Usuarios del producto → correo → tres puntos → Reenviar acceso), si tiene usuario en el Club, su estado, si entró y cuándo, y si tiene compra aprobada con ese correo; o que el contacto no tiene correo en la base. Una nota que falla nunca frena la derivación.

## 5. Cuándo se lee y cuánto vale

- Dispara un mensaje que habla del acceso (`mentions_access`, una lista corta de frases, sin tildes ni mayúsculas).
- La lectura (o «sin correo») se guarda en memoria por conversación durante 6 h (`HOTMART_ACCESS_CACHE_SECONDS`), con un tope de 500 conversaciones: cubre el «ya probé y nada» que no repite la palabra y la derivación de un turno siguiente. Un reinicio la vacía.
- Al log va el estado leído, nunca el correo.

## 6. Lo que falta verificar (deuda)

- **Capturar con una alumna real** las dos respuestas, desde el bridge de ATT1 con sus credenciales, y guardarlas como fixture. Los fixtures de hoy (`tests/fixtures/hotmart_api_club_users_doc_20261212.json` y `hotmart_api_sales_history_doc_20261212.json`) son los ejemplos de la documentación.
- Si las credenciales de API de cada instancia (las del cupón y el catálogo) leen `/club/` y `/payments/`; y el `subdomain` del Club de cada aliada.
- La unidad real de las fechas del Club, y cómo viene una alumna que nunca entró.
- Si `sales/history` sin `start_date` recorta por fecha (la doc no lo dice).

## 7. Configuración

| Variable | Qué |
|---|---|
| `HOTMART_CLUB_READ_ENABLED` | `true` prende la lectura. Portable. Exige `INSTANCE_MANIFEST_PATH`, `HOTMART_CLUB_SUBDOMAIN` y `HOTMART_API_CREDENTIALS_FILE`, o el bridge no arranca. |
| `HOTMART_CLUB_SUBDOMAIN` | El subdominio del Club de la aliada, como lo define la administración del Club (`[A-Za-z0-9][A-Za-z0-9_-]{0,62}`). |
| `HOTMART_API_CREDENTIALS_FILE` | El mismo archivo del cupón y del catálogo. |
