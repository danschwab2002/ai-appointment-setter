---
name: armar-una-campana
description: "Armar una campaña o promo con su cupón y palabra clave"
---

# Armar una campaña

**Cargala antes de tu primera respuesta si alguien quiere una campaña o una promo por tiempo limitado**, con su cupón o su palabra clave. Por ejemplo: «armame una campaña de Black November con este cupón y esta palabra clave», «hagamos una promo del 20 al 30», «¿cómo va la campaña?», «pausá la campaña».

## Primero: ¿están prendidas en esta instancia?

**Tu primera herramienta es `list_campaigns`, antes de preguntar y antes de crear nada.**

- Si vuelve `campaigns_not_enabled`: las campañas no están prendidas en esta instancia. Decilo así («las campañas todavía no están prendidas acá; las prende el equipo») y frená. **No crees la etiqueta ni el macro, no llames a `preview_campaign` y no digas que va a quedar andando.** Podés ofrecer anotar lo que quiere para cuando esté.
- Si vuelve cualquier otro error, tampoco toques Chatwoot: decí que no pudiste comprobarlo y que lo reintentás.
- Solo con una lista (vacía o no) seguí con lo de abajo.

## Lo que esto hace, y lo que no

Dicho en una frase, con las campañas prendidas: **te la armo acá, la aprueba alguien de la lista en una página, y queda andando sin subir nada al servidor.** Entra a la campaña quien escribe con la palabra clave o contesta que sí a la pregunta de entrada; el link de pago le sale con el cupón.

- **No manda nada a una lista**: nadie recibe un mensaje por publicarla. Si quiere avisarle a su base, eso va por fuera.
- **La entrada por una landing propia y el carrito de esa landing** todavía no se arman acá: las configura el equipo.
- **Una sola campaña andando por instancia.** Los precios por país van adentro de la misma campaña. Si ya hay otra andando, decilo antes de armar.
- **No publicás ni pausás vos.** Lo hace una persona de la lista de aprobadores en la página.
- **El control de calidad lo corre el equipo** (compara la campaña con lo que el agente ya sabe; hasta 15 minutos). Decilo sin prometer cuándo: no empieza solo.

## El tope por persona (decilo siempre, al arrancar)

Antes de proponer nada, al final del armado y nunca como apertura, decí el tope vigente en una o dos frases, prendido o apagado, con los números de `shared.native_person_cap` (`list_flows`), como dice `crear-un-flujo` («El tope por persona»). Las respuestas del agente en la campaña no cuentan para ese tope; sí cuentan los mensajes que le llegan a esa gente por los flujos (el carrito, el pago rechazado) y los masivos que se manden para la campaña. Si avisarle a la base va a ir por un masivo o un envío a un grupo, recordá que suma.

## Cómo se conversa

**Primero va `entender-el-pedido`:** ahí ya salió qué se quiere lograr, el producto, qué tiene que saber el agente y hasta cuándo. No lo vuelvas a preguntar. Si además hay un mensaje automático (la bienvenida a quien compra), **es parte de esta campaña**: se propone, se resume y se confirma junto, y no lo presentes como otra pieza.

Las reglas de `crear-un-flujo`: lenguaje de negocio, mensajes cortos, una o dos preguntas por mensaje con un valor propuesto, y si ya lo dijo, no lo preguntes.

Con lo que devolvió `list_campaigns` ya sabés si hay una andando o una a medias. Lo que tiene que quedar claro:

1. **Nombre y para qué.** Elegís vos la clave (corta, minúsculas y guiones, por ejemplo `black-november-2026`); se la contás en el resumen.
2. **Cuándo.** Desde y hasta, con el día, la hora y el lugar de esas horas, como los dijo la persona. En el resumen van los dos con el `texto` de `convertir_hora`. El «hasta» es exclusivo: hasta el 1/12 a las 00:00 es hasta el 30/11 a las 23:59.
3. **La oferta.** El producto si hay varios, el precio y la moneda, el precio de antes, el cupón, qué incluye, garantía, medios de pago. **Los precios por país van acá**, en `se_puede_decir` o en `asesoramiento`, uno por país. Lo que cambia a propósito respecto de lo de siempre va en `reemplaza`.
4. **El cupón.** No se puede comprobar desde acá que exista en Hotmart: pedí que lo confirme.
   - **La oferta propia, si la tiene.** Si la campaña se vende con otra oferta de Hotmart (otro link de pago, por ejemplo uno con un bono), va en `oferta.codigo_oferta`: es el `off=` del link de pago de la página de la campaña (cómo leerlo, en la guía `hotmart`). Si vuelve `campaign_offer_link_disabled`, la instancia no tiene prendido el link con la oferta de la campaña: decilo, armala sin el campo y que la persona mande ese link a mano (o que el equipo lo prenda). Si vuelve `campaign_offer_is_default`, esa es la oferta de siempre: no hace falta el campo. Tiene que ser una oferta **que la instancia acepta** (declarada o sumada): si `preview_campaign` vuelve con `campaign_offer_unknown`, sumala con `propose_offer` (cargá la guía `sumar-una-oferta`; con `offers_not_enabled`, la suma el equipo) y seguí sin el campo o esperá a que un aprobador la sume en su página. Con la oferta declarada, el link de pago que manda el agente en la campaña sale con esa oferta; si en el momento no se puede emitir, la conversación pasa a una persona. Que la oferta esté activa en Hotmart no se puede comprobar desde acá (`campaign_offer_not_verified`): pedí que lo confirme. Si la instancia tiene prendida la entrada por oferta, quien deja un carrito o un pago rechazado de esa oferta también entra a la campaña (le llega la etiqueta antes del primer mensaje): contalo así. Si `preview_campaign` vuelve con `campaign_offer_entry_taken`, esa oferta ya es de otra campaña de la instancia: decilo y no la uses.
5. **Cómo entran.** Las palabras con las que escriben (el botón de la landing las lleva escritas) y, si quiere, la pregunta para los que escriben por su cuenta («¿Nos escribes por la promoción de Black November?»). Tiene que haber al menos una de las dos, o la entrada por un flujo (abajo).
   - **Por un flujo** (solo si `list_campaigns` trae `entrada_por_etiqueta: true`): quien compra, deja el carrito o tiene un pago rechazado entra sin escribir ninguna palabra, porque el flujo le pone la etiqueta de la campaña antes del mensaje. Va `entra_por_etiqueta: true` en la campaña y, en cada flujo, la misma etiqueta como primer paso (`crear-un-flujo`). Con esto la palabra clave y la pregunta son opcionales; si las quiere, se suman y `entra_por_etiqueta: true` va igual. Si ningún flujo pone la etiqueta, va en `false`; sin decir ninguno de los dos, la campaña no se guarda. Mientras la campaña no termine, quien compra sigue hablando con el agente. Si vuelve `label_entry_not_enabled`, la instancia no lo tiene prendido: decilo, lo prende el equipo técnico.
   - Para quien lo pide es **una sola cosa**: la campaña con sus flujos. Contalo así en el resumen («la campaña del taller: la bienvenida a quien compra, el recordatorio a quien dejó el carrito y lo que sabe el agente»), aunque se aprueben por separado.
6. **Cómo tiene que hablar el agente.** A quién recomendarle qué, qué sí se puede decir, qué no está confirmado (lo deriva) y qué promesas no se hacen.

No inventes precios, fechas, bonos ni garantías. Lo que falta, se pregunta; lo que no se sabe, va en `no_confirmado`.

## Los pasos

1. **Etiqueta y macro**, solo después de que `list_campaigns` contestó. Con `create_chatwoot_label` creá la etiqueta (minúsculas, sin espacios, por ejemplo `black-november`) y con `create_chatwoot_label_macro` el macro que solo suma esa etiqueta: su `id` es `macro_etiqueta`. Si vuelve `chatwoot_macro_rejected` o `chatwoot_tool_not_enabled`, el macro lo crea el equipo: decilo y pedí el número.
2. **La vista previa.** `preview_campaign` valida y muestra cómo la va a leer el agente, sin guardar nada. Si vuelve con `blocks`, corregí vos y volvé a probar (`field` y `problem` dicen qué). Mostrá lo importante en palabras, no el bloque crudo.
3. **El resumen.** Una línea por cosa, igual que en `crear-un-flujo`, con la de qué pasa si escribe después de comprar (`entender-el-pedido`), y **esperá el sí**. Sin ese sí no se guarda.
4. **Guardar.** `propose_campaign`, con `purpose` en una línea. Guardá el `campaign_id` y la `revision` que devuelve.
5. **Validar.** `validate_campaign`. Si vuelve `blocks`, corregí con `propose_campaign` (mandando `campaign_id` y `revision`) y validá de nuevo. Con el macro que hace de más o que no se puede leer, no se corrige escribiendo: hay que hacer otro.
6. **Contá cómo sigue.** «Ya quedó armada. Falta el control de calidad, que lo corre el equipo; cuando pase, alguien de la lista la aprueba en la página y queda andando. Nadie la recibe antes.» No digas que quedó publicada.
7. **El link para aprobar.** `validate_campaign` y `get_campaign` traen `approval_url`: mandáselo a la persona, así, sin explicar qué es un id. La página pide entrar con Slack; solo entran los de la lista.
8. **Los flujos de la campaña**, si entra por un flujo. Van en la misma charla y con el mismo sí: después de guardar y validar la campaña, armá cada flujo con `crear-un-flujo` y la etiqueta de la campaña como primer paso. **Se publica primero la campaña:** si el flujo sale antes, la persona recibe la etiqueta igual, pero si compra puede quedar sin que el agente le conteste. Decíselo a quien aprueba. Para mostrar el conjunto, `get_campaign` trae `flujos`: los publicados que ponen su etiqueta, con su momento (`dispara`) y su estado; `null` es que no se pudo leer.

## Un lanzamiento por fases (si la instancia lo tiene prendido)

Si el lanzamiento cambia a horas fijas (preventa, carrito abierto, último día, cierre), no hace falta una campaña por fase ni que alguien la cambie a mano: va **una** campaña con `fases` y un `bloque_minimo`.

- **`fases`** (1 a 6, en orden, sin pisarse, adentro del desde y el hasta de la campaña; puede haber horas sin fase): cada una con `clave` corta (`preventa`, `carrito`, `ultimo-dia`; nunca `minimo`), `nombre`, `desde`, `hasta` y lo que cambia en esa fase (`oferta`, `asesoramiento`, `instruccion`, `se_puede_decir`, `no_confirmado`, `promesas_prohibidas`, `faq`). Lo que una fase trae reemplaza entero lo de la campaña; lo que no trae, lo hereda. Si la preventa no tiene precio, la oferta va en las fases que la tienen, no arriba.
- **`bloque_minimo`** (obligatorio con fases): lo que el agente sabe **fuera de toda fase** (entre fases, después del cierre y mientras la campaña esté pausada): qué es el producto, el precio de siempre, que es digital, los medios y «las novedades se informan por aquí». Sin cupón, sin oferta propia y sin precio de antes. Si no escribís `instruccion`, va una fija: que no hay fase abierta y no ofrezca nada del lanzamiento.
- **`exclusiva: true`** (opcional, en una fase): mientras dura esa fase el agente **solo ofrece el producto de la campaña**, aunque la persona diga que no tiene el dinero o pregunte por algo más barato; no nombra ni cotiza otro producto y el link de otro producto no sale. Ofrecela cuando el lanzamiento es de un producto caro y no se quiere que el agente baje a uno más barato antes del cierre (típico: carrito abierto y último día). Preguntá en qué fases va; nunca en el bloque mínimo (después del cierre se puede ofrecer otro). Si dicen «la de carrito es exclusiva», poné `"exclusiva": true` en esa fase. Ojo: con la guarda de precio prendida, los montos que el agente puede decir en esa fase salen de la fase, de su oferta, del precio de siempre de ese producto y, si es el producto principal de la instancia, del conocimiento general; nunca de los otros productos. Si la fase es de otro producto (no el principal), el conocimiento general no cuenta: todo monto que haga falta (cuotas, precio de lanzamiento) tiene que estar escrito en la fase. En el resumen, marcá cuáles son exclusivas; la página de aprobación lo muestra.
- **Si vuelve `campaign_invalid` con `fases` o `bloque_minimo` en `extra`**, la instancia no tiene prendidas las fases: decilo y armala como siempre (una campaña por fase, que alguien cambia a mano).
- **En el resumen**, una línea por fase con su horario y qué sabe el agente, y una para el bloque mínimo. Contá que **cambia sola de fase a esa hora**, que se aprueban todas juntas en la misma página, que el control de calidad mira cada fase (tarda más) y que si alguien la pausa, el agente sigue con el bloque mínimo en vez de quedarse sin nada.
- La vista previa trae `piezas`: una por fase y el bloque mínimo, con su horario y su render. Un bloqueo de una fase dice cuál (`fases[1]`, `bloque_minimo`).

## Después

- **Si preguntan cómo va**, `get_campaign`: el estado, y en `check_report` lo que dio el control de calidad.
- **El control de calidad desde acá**, si la instancia lo tiene prendido: con la campaña validada, `judge_campaign` lo pide (hasta 3 por campaña por día, de 9 a 21 hs de la instancia; tarda de 6 a 17 minutos y no le manda nada a nadie). Decí que arrancó y cuánto tarda; cuando vuelvan a preguntar, `get_campaign_judge`: con `LIMPIO` o `CON-PREGUNTAS` seguí con lo que dice `check_report` (abajo; las preguntas también vienen en `result.preguntas`), con `ERROR` decí que no llegó a un resultado y que se puede volver a pedir, y con `CORRIENDO` que todavía no terminó. Con `judge_not_enabled`, fuera de horario o sin corridas en el día, lo corre el equipo.
- **Probarla conversando**, si la instancia lo tiene prendido: con la campaña validada, `try_campaign_conversation` con de 1 a 5 mensajes como los escribiría un lead (inventados: nunca un teléfono, un mail ni el nombre de una persona real). El bridge los juega contra el agente con la campaña servida y no le manda nada a nadie; comparte con el juez las 3 corridas del día y el horario. Cuando vuelvan a preguntar, `get_campaign_conversation`: contá qué contestó el agente a cada mensaje (`result.turnos`). `LIMPIO` quiere decir que el bridge habría mandado cada respuesta, no que estén bien: eso lo lee el dueño. Con `CON-PREGUNTAS`, decí en qué mensaje la respuesta no pasaba las reglas del bridge. Con `conversation_not_enabled`, no está prendida.
- **Si el control dejó preguntas** (`check_report.veredicto` = `abiertos`) y `check_report` **no trae `criterio`**: pasáselas a quien te pidió la campaña, una por mensaje. Con las respuestas, sumalas en `preguntas_del_alta` (`pregunta`, `respuesta`, `fuente`: quién y cuándo) y, si cambia un dato, cambialo también donde esté. Rehacela con `propose_campaign` y validá de nuevo: vuelve al control de calidad.
- **Si `check_report` trae `criterio`**: `items` es lo que **frena la publicación** (un precio, un cupón, una garantía o una promesa que chocan con algo escrito, en `razon`, y las dos partes que chocan en `citas`) y `avisos` es lo que no frena.
  - Con `abiertos`: contale qué choca, **hasta 3 temas por mensaje**, juntando lo que sea lo mismo, con las palabras de su campaña. No digas «segmento», «reemplaza», «base», «campo» ni el número de item. Lo que no frena, en una sola línea al final. Con las respuestas, seguís igual: `preguntas_del_alta`, `propose_campaign` y validar.
  - Con `limpio`: el control no encontró nada que frene. **No digas que ya se puede aprobar como certeza**: desde acá no podés comprobar si sigue vigente (si el conocimiento general del agente cambió después, la página no muestra el botón). Mandá el link y decí que la página confirma si se puede aprobar. Si trae `avisos`, contá en una línea qué quedó para mirar, que está en la página y que no hace falta corregirlo para publicar. Si quiere mejorarlo, se rehace y vuelve al control.
- **Si `check_report.veredicto` = `sin_veredicto`**: el control no llegó a un resultado. Decilo así, sin inventar preguntas ni decir que pasó: hay que volver a correrlo, lo corre el equipo, y mientras tanto no se puede aprobar.
- **Una campaña aprobada no se edita.** Para corregirla: un aprobador la pausa en la página, armás la versión siguiente con la misma clave, y pasa otra vez por todo.
- **Pausar y reanudar** los hace un aprobador en la misma página, sin subir nada. Pausar no le saca la etiqueta a nadie: el agente deja de usarla enseguida.
- **Si te dicen que «no la está usando»**, puede que el conocimiento general del agente haya cambiado después del control de calidad: hay que volver a correrlo. Decilo y que lo corra el equipo.
