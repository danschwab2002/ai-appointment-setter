# El flujo pone la etiqueta que se elija, y una campaña se entra por ella

- **Estado:** escrito al construir DAN-267, el 2026-12-22, antes de cualquier despliegue. Describe la interfaz; no dice que esté activa en ninguna instancia.
- **Contrato:** `flow-chosen-labels-v1`, versión `1.0.0`.
- **Flag:** `FLOW_CHOSEN_LABELS_ENABLED`, apagado por defecto. Exige `FLOW_ENGINE_SEGMENT_LABELS_ENABLED` y `AGENT_CAMPAIGN_LABEL_PATHS_ENABLED`; sin ellos el bridge no arranca.
- **Migración:** `20261222100000_flow_chosen_labels_v1.sql`, antes de prender el flag. Sin tablas ni permisos nuevos.
- **Depende de:** [segment-labels-v1](segment-labels-v1.md) y [agent-campaigns-v1](agent-campaigns-v1.md).

## Para qué

Quien compra un taller, o deja el carrito, recibe un mensaje y desde ese momento el agente tiene que hablarle con la información de ese taller. Antes, el flujo solo podía poner `cliente` o la etiqueta de un segmento, y a una campaña del Automation Expert se entraba únicamente escribiendo una palabra clave o contestando una pregunta.

## 1. La etiqueta en el flujo

```yaml
pasos:
  - etiquetar: bienvenida_taller   # primero: antes de la plantilla
  - plantilla: bienvenida_taller_01
  - etiquetar: cliente             # opcional, solo con la compra: después
```

- **Cualquier disparador:** compra, carrito, pago rechazado y formulario. Una etiqueta elegida por flujo; `cliente` puede ir además, después de la plantilla.
- **Qué etiquetas valen:** las que tienen en la cuenta de Chatwoot un macro que solo suma esa etiqueta. Con dos macros iguales se usa el de id menor. Quedan afuera `cliente` y las `automation_*`.
- **Cuándo se leen:** al proponer, validar, publicar y listar flujos, y al enviar una etiqueta que no está en memoria. Una etiqueta recién creada se ve sin reiniciar. Si Chatwoot no contesta, queda la última lista.
- **El validador** le da el estado `libre` a la que no es de una campaña o segmento vivo. La de una campaña lleva su vigencia, como antes.
- **El envío:** la etiqueta se pone antes de la plantilla y, si falla, se reintenta una vez después. Nunca frena el mensaje. Se pone también si la campaña todavía no empezó o ya terminó.
- **La base:** `flow_engine_native_step_tail_v1` suma `etiquetas`, todas las del camino en orden. `etiquetar` sigue siendo la primera. Sin esto, `cliente` no se pondría cuando va después de otra.

### Lo que hace `cliente` y no cambia

Deja una nota privada con el producto y la fecha, y el agente la lee como «ya compró». Si la base no tiene la compra, esa etiqueta marca como clienta del producto **principal** (customer-status-v1). Por eso, en un flujo de otro producto de la instancia conviene no sumarla.

## 2. La campaña se entra por su etiqueta

La campaña lleva `entra_por_etiqueta: true`. Con eso `palabras_clave` y `pregunta_entrada` son opcionales; las tres puertas se combinan. `false` es lo mismo que no ponerlo en una campaña guardada.

**Al escribirla hay que decirlo:** con el flag prendido, `POST …/campaigns` y `…/campaigns/preview` rechazan una campaña sin el campo (`campaign_invalid`, `say_true_or_false`); el plugin del Automation Expert le suma una `note` con lo que pasa en cada caso. Con el modelo real, el Automation Expert a veces lo omitía cuando sumaba también una pregunta, y la compra pausaba al agente. Las ya guardadas sin el campo se siguen leyendo igual.

- **Con la etiqueta y la campaña vigente**, el agente contesta con el bloque de la campaña desde el primer mensaje. Es la lectura de etiquetas de siempre: no importa quién la puso.
- **Antes de empezar**, contesta sin el bloque; cuando empieza, lo usa solo. **Al terminar**, deja de usarlo.
- **Quien ya está en otra campaña** queda con las dos etiquetas. Si las dos están vigentes van los dos bloques, por prioridad y con los topes de segment-knowledge-v1.
- **La compra no apaga al agente.** En una instancia que lo pausa al comprar, no lo pausa en una conversación con la etiqueta de una campaña con `entra_por_etiqueta` que no terminó. Vale para la bienvenida y para una segunda compra que no arranca flujo. Si la etiqueta no se pudo poner, o Chatwoot no contesta, se pausa como siempre.
- **No reanuda a nadie:** una conversación que ya estaba pausada sigue pausada.
- Una campaña sin el campo se comporta igual que antes, también con el flag prendido.

**El orden:** primero se publica la campaña y después los flujos. Si un flujo sale antes, la etiqueta se pone igual, pero la compra puede pausar al agente.

## 3. La campaña y sus flujos, juntos

La unión es la etiqueta: los flujos de una campaña son los que la ponen en su versión activa. No hay una tabla que los relacione.

- `GET …/campaigns/{id}` suma `flujos`: `nombre`, `producto`, `flujo`, `dispara`, `estado` y `version`. `null` si no se pudo leer el almacén.
- La página de aprobación muestra «Los flujos de la campaña» y la puerta de entrada por etiqueta.
- `GET …/campaigns` suma `entrada_por_etiqueta` (true o false).
- `list_flows` suma las etiquetas a `allowed_labels`.

La campaña y cada flujo se siguen aprobando por separado.

## 4. Apagado

- La campaña con `entra_por_etiqueta` devuelve `campaign_invalid` con `problem: label_entry_not_enabled`, y una ya publicada deja de servirse.
- El flujo con una etiqueta elegida devuelve `invalid_value`. Uno ya publicado sigue mandando la plantilla, sin poner esa etiqueta.
- No se leen los macros ni las etiquetas al comprar.

**Volver atrás:** apagar el flag. La migración puede quedar: suma una clave a la respuesta y acepta un campo más.

## 5. Pruebas

- `tests/test_flow_chosen_labels.py`
- `tests/sql/followup_engine/validate_flow_chosen_labels.mjs` (la cadena entera, con la compra capturada y un carrito)
