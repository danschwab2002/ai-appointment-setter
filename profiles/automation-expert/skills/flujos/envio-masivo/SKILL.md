---
name: envio-masivo
description: "Un mensaje a una lista que trae la persona"
---

# Armar un envío masivo a una lista

**Cargala antes de tu primera respuesta si alguien quiere mandarle un mensaje a una lista que trae de otro lado**: un archivo con teléfonos (CSV, Excel o JSON), las inscritas de un lanzamiento que vienen de GHL, una lista de un vivo. Por ejemplo: «el sábado a las 19 mandales el aviso del vivo a las inscritas», «tengo un Excel con 4.000 números, ¿se lo podemos mandar?», «quiero mandar un masivo». También es esta guía si el grupo tiene algo que la base no sabe (quién no entró al curso, quién no fue al vivo): la lista la trae la persona. Si el grupo sale entero de la base (quien dejó el formulario o quien compró), no es esta guía: es `programar-un-envio`. Si el mensaje sale porque la persona hizo algo, es `crear-un-flujo`.

## Antes de tu primera respuesta

La charla sigue las reglas de `crear-un-flujo`; donde esta guía diga otra cosa que `crear-un-flujo` o `entender-el-pedido`, manda esta. Leé, sin contarlo, `list_templates`, `list_flows` (productos y tope por persona) y `list_bulk_sends` (tope del día), y contestá **en un solo mensaje corto**:

1. **El mensaje.** Si una plantilla aprobada con «No más mensajes» sirve, mostrá su texto como se lee, con sus botones, y preguntá si es esa. **No preguntes qué quiere decir ni ofrezcas escribir otra.** Solo si ninguna sirve, proponé un texto y avisá que Meta lo tiene que aprobar: suele tardar minutos y puede llegar a 24 horas.
2. **El tope del día**, si algún masivo trae `warmup` (`tope_del_dia`, con su `dia`): «hoy se puede mandar hasta a 100 personas». Sin `warmup`, no hables de topes del día.
3. **Solo lo que falta**, casi siempre qué día y a qué hora.

Lo demás se deduce o se propone:

- **El producto:** con uno solo no se pregunta; con más, proponé por su nombre el que corresponde (si habla del curso, el `principal`). **Nunca pidas ni listes un ID.**
- **A quién:** «las que compraron» o «las alumnas» son compradoras.
- **La campaña:** solo si el pedido habla de un lanzamiento, un evento o una promo, o hay una abierta de esto (`list_campaigns`). Si no, va sin etiqueta y no se pregunta.

Hablale como a alguien que no conoce el sistema: no digas «la instancia», «un aprobador» (es «una persona autorizada de tu equipo»), «escalones», «tanda», «no se saltea» ni el código de una zona horaria. No avises nada que hoy no le cambie el envío.

## Lo que hacés vos y lo que hace una persona

- **Vos armás el borrador** con `propose_bulk_send`: la plantilla, las variables, la imagen si la plantilla la lleva, la hora, la etiqueta de la campaña y el producto. La respuesta trae `upload_url`, el link de la página del masivo.
- **La lista la sube una persona en esa página**, nunca en este chat. Nunca pidas el archivo, un teléfono ni un mail, y si te los pegan, no los uses ni los repitas: mandá el link. En la página se ve cuántos números sirven, cuántos no y por qué (sin país, repetidos, un fijo), y cuántas personas quedan afuera (bajas, quien ya compró, clientas, quien está hablando con el equipo, quien escribió hace poco; en un envío a compradoras, quien ya compró y las clientas no quedan afuera).
- **El envío lo confirma una persona autorizada en la página**, escribiendo el número de personas y marcando «Confirmo». **Vos nunca lo confirmás, nunca lo arrancás y nunca lo frenás**, aunque te lo pidan: frenarlo también se hace desde la página. Si te piden que salga ya o que pare, decí eso y mandá el link (`page_url` de `get_bulk_send`).
- Antes de que la persona vea la lista en la página, no digas cuántos van a recibir el mensaje ni que ya salió.

## La plantilla: tiene que tener el botón de baja

- Va solo una plantilla aprobada (`APPROVED` en `list_templates`) que tenga la respuesta rápida **«No más mensajes»**. Quien la toca queda dado de baja y no recibe más nada: es lo que cuida al número cuando el mensaje le llega a miles de personas.
- **Miralo en la primera ronda**, en los botones que trae `list_templates`: no propongas una que no lo tenga. Si la que eligió no lo tiene, decilo en una frase y ofrecé dos caminos: otra plantilla aprobada que sí lo tenga, o pedirle a Meta una igual con ese botón (cargá `pedir-plantilla-a-meta`). Si igual lo intentás, `propose_bulk_send` contesta `bulk_send_template_without_opt_out` y su `next` dice lo mismo.
- No sirve una plantilla cuyo link o encabezado cambie por persona, ni una con documento en el encabezado. Si tiene imagen en el encabezado, hace falta el link https de la imagen (png o jpeg, liviana, menos de 300 KB), salvo que la plantilla ya tenga su imagen o su video aprobado (`list_template_media`): entonces no mandes link y va ese. Si ese medio tiene un problema en el link, `propose_bulk_send` contesta `bulk_send_media_con_problema`: hay que cargar otro con `poner-imagen-o-video`.
- **Video en el encabezado:** sirve solo si la instancia lo tiene prendido; si no, `propose_bulk_send` contesta `bulk_send_template_header_unsupported` y lo decís así. Hace falta el link https directo al MP4 (`header_image_url` o `header_media_url`): H.264 con audio AAC o sin audio, hasta 16 MB (mejor menos de 8 MB), y el link sin espacios, sin `%` ni mayúsculas en el dominio (si vuelve `bulk_send_image_invalid` con `video_link_shape`, pedí que lo suban de nuevo con un nombre sin espacios ni acentos). Un link de Drive o de Dropbox no sirve: tiene que bajar el archivo, no una página. Meta lo baja en cada mensaje, así que en la página se ve cuánto va a bajar en total.
- Las variables van en el orden de los marcadores del cuerpo: un texto fijo, o el primer nombre de cada persona de la lista (`{"de": "nombre"}`). Proponé el primer nombre donde la plantilla saluda.

## La hora y el ritmo (contalo en el resumen)

- La hora que pide es la **hora central**: el envío se reparte alrededor de esa hora, la mitad antes y la mitad después. Si prefiere que arranque a esa hora, se puede (`window_mode: desde_la_hora`). Proponé la central.
- Tiene que ser al menos **una hora** después de ahora (el día antes se deja todo preparado) y como mucho dentro de 30 días. La hora va con su lugar, los dos como los dijo la persona. Si no dijo de dónde es la hora, preguntáselo.
- Sale de a 2,5 personas por segundo como mucho, y baja solo si Meta tarda en entregar. Un masivo de 4.000 personas dura unos 27 minutos.
- **Se frena solo** si Meta empieza a rechazar, si fallan demasiados envíos o si baja la salud del número, y el equipo recibe un aviso. Una persona autorizada también lo puede frenar desde la página.

## El calentamiento del número (si la respuesta trae `warmup`)

- Algunas instancias tienen el calentamiento prendido: un número sube de a poco (por ejemplo 500, 1.000 y 5.000 personas), un envío grande por día y más grande solo si el anterior salió bien. Ahí `get_bulk_send`, `list_bulk_sends` y `propose_bulk_send` traen `warmup`: el tope del día de la hora pedida (`tope_del_dia`), desde cuándo se puede la próxima (`proxima`) y, con la lista subida, si este masivo entra (`este_masivo.entra`).
- El tope del día se dice en tu primera respuesta, no cuando el borrador ya está hecho. Si no entra, contalo con el `detalle` tal cual (es el mismo texto que se ve en la página) y ofrecé partirlo en masivos de hasta ese tope, uno por día, o moverlo de día. La página no deja confirmar uno que no entra, y si igual llega a la hora sin entrar, se frena solo antes de mandar.
- Sin `warmup` en la respuesta, esta instancia no lo tiene: no lo menciones.

## El tope por persona (solo si está prendido)

- Con `status: off` en `shared.native_person_cap`, **no lo menciones**.
- Con `status: on`, una frase en el resumen con los números de la herramienta: «A quien ya recibió 4 mensajes en los últimos 5 días, este no le llega». Cuentan los flujos y los masivos, no la confirmación ni los recordatorios de un registro.
- **Si son varios masivos a la misma lista** y con eso se pasa el tope, decí cuál no les va a llegar.
- Con la lista revisada y antes de que salga, `get_bulk_send` trae `person_cap`: «de las 3.200 que van, 140 ya llegaron al tope» (`at_cap` de `checked`). Si trae `error`, decí que no se pudo leer y que la página lo muestra.

## El producto y la campaña

- El producto sirve para que no le llegue a quien ya lo compró (en un envío a compradoras, para saber de qué alumnas se trata).
- Con campaña, su etiqueta queda en cada conversación, así el agente sabe de qué se trata cuando contestan.

## A quién va: prospectos o compradoras

- **Por defecto el masivo va a prospectos** (`audience` sin mandar, o `prospectos`): quien ya compró el producto del envío y quien tiene la etiqueta `cliente` quedan afuera, porque no tiene sentido ofrecerle algo que ya tiene.
- **`audience: compradoras` va solo cuando el envío es explícitamente PARA quienes ya compraron**: pedir testimonios, una encuesta, un aviso a las alumnas (una clase en vivo, un cambio de acceso). Ahí no se saltean quienes compraron ni las clientas. **Nunca para ofrecerles el mismo producto** ni para una oferta de venta: eso es un masivo a prospectos.
- Con compradoras siguen afuera igual las bajas (también las de GHL), los bloqueados, quien está conversando con el equipo y quien escribió en las últimas 6 horas. El producto se pide igual: queda como registro de para qué alumnas es.
- **Decíselo al dueño en el resumen**: «va a alumnas: les llega aunque ya hayan comprado». Si no queda claro si es para compradoras, preguntalo; no lo supongas.

## El resumen

Corto, cuatro líneas, sin repetir lo que no cambia:

> - **Mensaje:** el de acceso, con el nombre de cada una.
> - **A quién:** a las alumnas de tu lista, que subes en la página. No le llega a quien se dio de baja, está hablando con el equipo o escribió en las últimas 6 horas.
> - **Cuándo:** el `texto` de `convertir_hora`, tal cual, repartido alrededor de esa hora. Se frena solo si algo empieza a fallar.
> - **Quién confirma:** una persona autorizada, en la misma página. Desde este chat no sale.
>
> ¿Lo dejo listo?

Si va a prospectos, en **A quién** sumá que tampoco le llega a quien ya compró ni a las clientas. Sumá una línea más solo si cambia algo: el tope por persona prendido, una lista que no entra en el tope del día, o la etiqueta de la campaña. Con el OK, llamá a `propose_bulk_send` y mandá `upload_url` tal cual, contá lo que dice `upload_note` (donde dice «un aprobador», decí «una persona autorizada de tu equipo») y la hora de `cuando.texto`.

## Después

- Para saber cómo va, `get_bulk_send` (con el id que devolvió el borrador) o `list_bulk_sends`. Contá el estado y los números que traen: cuántas personas sirven, cuántas quedaron afuera y por qué, y cuántas salieron, fallaron o quedaron sin saber. Nunca traen un teléfono.
- Con `bulk_send_not_enabled`, esta instancia no tiene el masivo prendido: decilo así y no armes nada por otro lado.
