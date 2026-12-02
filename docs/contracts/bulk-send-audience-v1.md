# Contrato: a quién va un masivo (bulk-send-audience-v1)

Estado: propuesto el 2026-12-01. Amplía el masivo manejado por el Automation Expert (migraciones `20261125000200` a `20261125000400`). La evidencia de funcionamiento irá a `docs/operations/` después del primer masivo a compradoras medido.

## Por qué

Los vetos del masivo sacan siempre, sin forma de apagarlo, a quien ya compró el producto del envío (motivo `compro`) y a quien tiene la etiqueta `cliente` en Chatwoot (motivo `clienta`). Sirve para ofrecer algo, pero impide un envío pensado PARA quienes ya compraron. Medido el 2026-12-01 contra la base de ATT1 para un pedido de testimonios: de 200 compradoras, 122 caerían en `compro` y 58 en `clienta`; pasarían 73.

## El campo

`audience`, en el borrador del masivo, con dos valores cerrados:

| Valor | Para qué | Qué no veta |
|---|---|---|
| `prospectos` (default) | Ofrecer algo a quien todavía no lo tiene. Es el comportamiento anterior a este contrato. | Nada: vetan los siete motivos. |
| `compradoras` | Un envío explícitamente PARA quienes ya compraron: pedir testimonios, una encuesta, un aviso a las alumnas. Nunca para ofrecerles el mismo producto. | `compro` y `clienta`. |

Con `compradoras` siguen vetando igual `baja`, `baja_ghl`, `bloqueado`, `con_equipo` y `escribio_hace_poco`. Los dos motivos se descartan **antes** de resolver la precedencia de `REASON_PRECEDENCE`: quien compró y además pidió la baja queda afuera por `baja`, y la etiqueta `cliente` no tapa que la persona esté con el equipo o haya escrito en las últimas 6 h.

El producto del envío (`product_refs`) se sigue pidiendo igual con las dos audiencias: queda como registro de para qué alumnas es el envío.

## Dónde vive

- **La base** (`20261201000100_bulk_send_audience_v1.sql`): la columna `bulk_sends.audience text not null default 'prospectos'` con el check `bulk_sends_audience_check` (los dos valores). `create_bulk_send_v1(p_instance, p_send)` acepta `p_send.audience` opcional (sin ella o `null`, `prospectos`; otro valor o tipo, `22023 bulk_send_invalid`). `_bulk_send_view` la muestra, así que la leen `read_bulk_send_v1`, `read_bulk_sends_v1` y `approver_read_bulk_send_v1`. Mismas firmas y permisos que antes. `read_bulk_list_base_vetoes_v1` no cambia: sigue devolviendo `compro`; el descarte lo hace el bridge.
- **El bridge** respeta la audiencia en los tres lugares donde se veta:
  1. la revisión de la lista entera desde la página (`BulkListVetoReviewer` → `apply_list_vetoes` → `build_list_vetoes`, con el lector de Chatwoot `ChatwootVetoReader`);
  2. los vetos de cada tanda del motor (`batch_vetoes` con `ChatwootBatchVetoSource`, la audiencia viaja en `BulkSendSnapshot.audience`);
  3. la preparación por conversación y la revalidación antes de mandar (`prepare_bulk_send` y `revalidate_prepared`, con `SendSnapshot.audience`; los vetos de la base de último momento en `base_vetoes_for_prepare`).
- Una vista sin la clave (una base sin la migración) se lee como `prospectos`. Un valor fuera de los dos no se adivina: el motor no lee ese envío, preparar para con `audiencia_desconocida` y la revisión de la lista falla cerrado.

## Quién lo pide

Solo el Automation Expert, con `propose_bulk_send` (`POST /internal/automation-expert/v1/bulk-sends`, campo `audience`). La ruta rechaza un valor fuera de los dos con `422 bulk_send_invalid` y `reason.field = "audience"`. Si la base no guarda la audiencia pedida (falta la migración), contesta `503 bulk_send_audience_unavailable` en vez de devolver un borrador que iría a prospectos. `get_bulk_send` y `list_bulk_sends` devuelven `audience`.

La guía `envio-masivo` del AE dice cuándo usar `compradoras` y que hay que decírselo al dueño en el resumen. La página del masivo lo muestra arriba de todo: «Envío a compradoras: no se saltean quienes ya compraron el producto ni las que tienen la etiqueta cliente», y sigue mostrando cuántas personas quedaron afuera por cada motivo. El aprobador confirma en la página como siempre.

## Lo que no cambia

- La confirmación, el ritmo, los frenos, el calentamiento y la purga.
- Las audiencias de los flujos (`flow_audience`, `para.es: prospecta | clienta`): son otra pieza.
