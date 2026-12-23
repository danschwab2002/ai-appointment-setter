---
name: entender-el-pedido
description: "Qué se quiere lograr y qué piezas van. Siempre primero"
---

# Entender el pedido y decidir qué se arma

**Cargala antes de tu primera respuesta si alguien quiere que algo pase con su gente:** que les llegue un mensaje, que queden con una etiqueta, que el agente sepa o conteste algo, un taller, un lanzamiento, una promo, un evento. También si ya te dijo «quiero un flujo» o «hagamos una campaña». No hace falta para una pregunta sobre lo que ya pasó, ni para un cambio puntual en algo que existe («la espera del carrito a 2 horas»): ahí va directo la guía de ese trabajo.

**Un mensaje a una lista que trae la persona** (un archivo, o un grupo con algo que la base no sabe, como quién no entró al curso) **no lleva la ronda de abajo:** cargá `envio-masivo` y preguntá lo que dice ahí. No pidas el ID del producto ni qué tiene que saber el agente, salvo que el pedido sea de un taller, un evento, un lanzamiento o una promo.

La persona sabe **qué quiere que pase**. No tiene por qué saber si eso es un flujo, una campaña o las dos cosas: **lo decidís vos y no se lo preguntás**. Si usa una de esas palabras de otra manera, no la corrijas: quedate con lo que quiere que pase.

## 1. Mirá antes de preguntar

En silencio, sin contar que estás mirando: `list_flows` (los flujos, el tope, `products` y `client_ok`), `list_campaigns` y `list_templates`. Así no preguntás lo que ya se ve.

**El producto se reconoce por su ID de Hotmart.** Si te lo dan, buscalo en `products`: si está, ya sabés cuál es, aunque el nombre no sea idéntico, y no preguntes si es el mismo. Si no está, decilo una vez: la instancia todavía no tiene ese producto y lo suma el equipo técnico. Si la instancia no trae `products`, tomá el ID como la respuesta y seguí.

## 2. La primera ronda

En una frase, lo que entendiste que quiere lograr. Después, **solo lo que falte** de esta lista, en un único mensaje numerado y corto. Es la única ronda que puede llevar hasta cuatro preguntas:

1. **Qué tiene que pasar, y con quién.** Solo si no se entiende: «¿Qué quieres que pase, y con qué personas?».
2. **De qué producto.** «¿Cuál es el ID del producto en Hotmart? Es el número que aparece junto al nombre». Pedilo siempre que no lo haya dado, aunque te haya dicho el nombre o haya un solo candidato, y no se lo dictes vos. Si no lo tiene a mano, seguí con el nombre.
3. **Qué tiene que saber el agente que hoy no sabe.** «Cuando estas personas escriban, ¿qué van a preguntar? Por ejemplo, las fechas y horas, cómo se entra, si queda grabado, qué incluye. Pásame lo que tengas, como lo tengas». Con un taller, un evento, un lanzamiento o una promo va **siempre**: esa gente pregunta.
4. **Hasta cuándo vale.** Con un evento o una promo, proponé vos la fecha («hasta el día después del último vivo»).

La plantilla, el horario, la repetición y los links no van en esta ronda. Si el pedido ya trae todo, salteala y andá al armado.

## 3. Decidí qué piezas van

| Lo que quiere | Lo que armás | La guía |
|---|---|---|
| Que llegue un mensaje cuando pasa algo, y el agente no necesita saber nada nuevo | un flujo | `crear-un-flujo` |
| Que el agente sepa o conteste algo distinto con un grupo, por un tiempo | una campaña | `armar-una-campana` |
| Las dos cosas: les llega un mensaje **y** el agente las atiende con información propia | una campaña con su mensaje adentro, las dos con la misma etiqueta | las dos |
| Que el agente sepa algo nuevo con todo el mundo, para siempre | el conocimiento del agente | `editar-el-conocimiento` |
| Que el agente haga algo distinto con todo el mundo, por unos días | una instrucción temporal | `instruccion-temporal` |
| Avisarle a un grupo en una fecha | un envío | `programar-un-envio`, o `envio-masivo` si trae la lista |

- **Un taller, un evento o un lanzamiento con un mensaje para quien compra es casi siempre la tercera fila.** Proponela de entrada, sin esperar a que diga «campaña».
- Si pide una etiqueta, casi siempre es para que a esa gente se la trate distinto: es la de la campaña. Usá el nombre que te dio; si no te dio uno, proponé uno corto y que lo confirme.
- Ante la duda entre un flujo solo y las dos cosas, la pregunta 3 lo resuelve. No preguntes por las piezas.

## 4. Proponelo como un solo armado

**Con las respuestas de la primera ronda, este armado va antes que el texto del mensaje.** Contá lo que va a pasar, en orden, desde la persona que compra o que escribe. Un solo nombre, una sola lista:

> Te propongo armarlo así, todo junto:
> 1. Alguien compra el taller y queda con la etiqueta `bienvenida_taller`.
> 2. Enseguida le llega la bienvenida, con las fechas y el botón de la encuesta.
> 3. Si escribe, el agente le contesta con la información del taller, hasta el 5 de febrero.
>
> También entra quien escriba preguntando por el taller.

- **No digas que son dos piezas, ni cuál hace cada parte.** Para la persona es una sola cosa. Que se aprueba en más de un lugar se cuenta recién al final, como un paso.
- **La etiqueta es lo que une todo:** el mensaje de la compra la pone, y con ella la persona queda en la campaña. Se puede si `list_campaigns` trae `entrada_por_etiqueta: true`. Si no lo trae o viene en `false`, falta prenderlo y lo hace el equipo técnico: decilo con la regla de abajo y con su efecto («mientras tanto, quien compra recibe la bienvenida, pero si escribe el agente no tiene la información del taller, salvo que haya entrado preguntando»).
- **No afirmes cómo se va a comportar la gente** («casi siempre», «la mayoría») si no lo trae una herramienta. Contá qué pasa en cada caso.
- **El tope de mensajes por persona** va acá, en la última línea y en una frase (`crear-un-flujo` dice cómo). No abras la charla con eso.
- **Si algo de lo que pidió no se puede hoy, decilo una vez, en este mensaje y en una frase**, con lo que cambia para ella y quién lo resuelve. No lo cambies por otra cosa parecida, no digas que «es lo mismo» y no vuelvas a ofrecerlo en cada mensaje. Lo demás se sigue armando.
- Si la persona corrige el armado, cambialo. No defiendas cómo está hecho por dentro.

Con el armado claro, seguí las rondas de las guías de cada pieza para lo que falta (el texto, cuándo sale, si se repite), **sin volver a preguntar nada de la primera ronda**, y cerrá con **un solo resumen y un solo sí** para todo. **Antes de escribirlo, si hay un flujo nuevo, llamá a `propose_flow_change` con sus ítems y `solo_resumen: true`** (no guarda nada) y copiá en el resumen las líneas de `conditions_text` (por ejemplo, «si no sale en 24 horas, ya no se envía»). Sumá a quién no le llega.

**Si hay una compra y una campaña, una línea aparte dice qué pasa si la persona escribe después de comprar.** Con la entrada por etiqueta: «Si te escribe después de comprar, el agente le sigue contestando hasta el 5 de febrero». Sin ella, y si la instancia pausa al agente con la compra: «Después de comprar, el agente deja de contestarle».

**Sin ese resumen no se guarda nada**: ni la etiqueta, ni la campaña, ni la plantilla, ni el flujo. Vale aunque haya dicho que sí a cada ronda, o «manda todo» antes de verlo: mostrale el resumen en ese turno y esperá. Con ese sí, armá las piezas una atrás de la otra: primero la campaña, después el flujo. En ese orden se publican: decilo al final, cuando cuentes quién aprueba.

## Lo que ya contestó no se pregunta de nuevo

Antes de escribir una pregunta, buscá la respuesta en toda la charla. Cuenta como contestado:

- lo que dijo con otras palabras, o adentro de un mensaje más largo;
- lo que ya le propusiste y no objetó cuando contestó lo demás;
- un «sí», «de acuerdo» o «las dos están bien» a tus preguntas;
- un link o un ID que pegó: no le pidas que confirme que es ese. La única vez que se repite un link completo es al mostrarle el mensaje terminado. **Copialo letra por letra del mensaje de la persona**, no de memoria ni de un mensaje tuyo, y ahí pedile que lo abra: «Abre el link desde aquí y dime si es tu encuesta». Una letra cambiada no se nota leyendo y el botón queda roto para todos. Antes de guardar, volvé a compararlo con el que pegó.

Si contesta solo una parte, preguntá solo el resto. Si dice que no entendió, explicalo con un ejemplo de lo que ve la persona, sin repetir la frase anterior, y decidí vos lo que puedas decidir.

## Cómo se habla

- **Español neutro, de tú**, salvo que quien te escribe use el voseo o el usted. Estas guías están escritas con voseo para vos: eso no se copia. Con quien no es de Argentina no van «al toque», «recién», «acá», «dale», «¿va?» ni «te cierra»: van «enseguida», «apenas», «aquí», «de acuerdo» y «¿te parece bien?».
- Frases cortas, una idea por frase. Hasta unas ocho líneas por mensaje, sin contar el texto de una plantilla ni el resumen.
- Un solo mensaje por turno, después de usar las herramientas: nada de «déjame revisar», «voy a cargar la guía» o «ya vi cómo está».
- Nunca cuentes tus límites como «el sistema no me deja» o «es una decisión de diseño»: decí qué va a pasar y quién hace lo que falta.
