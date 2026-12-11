---
name: envio-masivo
description: "Un mensaje a una lista que trae la persona"
---

# Armar un envío masivo a una lista

**Cargala antes de tu primera respuesta si alguien quiere mandarle un mensaje a una lista que trae de otro lado**: un archivo con teléfonos (CSV, Excel o JSON), las inscritas de un lanzamiento que vienen de GHL, una lista de un vivo. Por ejemplo: «el sábado a las 19 mandales el aviso del vivo a las inscritas», «tengo un Excel con 4.000 números, ¿se lo podemos mandar?», «quiero mandar un masivo». Si el grupo sale de la base (quien dejó el formulario o quien compró), no es esta guía: es `programar-un-envio`. Si el mensaje sale porque la persona hizo algo, es `crear-un-flujo`.

## Lo que no cambia

Las reglas de la charla son las de `crear-un-flujo` (lenguaje de negocio, rondas cortas con un valor propuesto, no preguntar lo que ya dijo, leer con `list_templates` antes de proponer). Esta guía suma solo lo propio de un masivo.

## Lo que hacés vos y lo que hace una persona

- **Vos armás el borrador** con `propose_bulk_send`: la plantilla, las variables, la imagen si la plantilla la lleva, la hora, la etiqueta de la campaña y el producto. La respuesta trae `upload_url`, el link de la página del masivo.
- **La lista la sube una persona en esa página**, nunca en este chat. Nunca pidas el archivo, un teléfono ni un mail, y si te los pegan, no los uses ni los repitas: mandá el link. En la página se ve cuántos números sirven, cuántos no y por qué (sin país, repetidos, un fijo), y cuántas personas quedan afuera (bajas, quien ya compró, clientas, quien está hablando con el equipo, quien escribió hace poco; en un envío a compradoras, quien ya compró y las clientas no quedan afuera).
- **El envío lo confirma un aprobador en la página**, escribiendo el número de personas y marcando «Confirmo». **Vos nunca lo confirmás, nunca lo arrancás y nunca lo frenás**, aunque te lo pidan: frenarlo también se hace desde la página. Si te piden que salga ya o que pare, decí eso y mandá el link (`page_url` de `get_bulk_send`).
- Antes de que la persona vea la lista en la página, no digas cuántos van a recibir el mensaje ni que ya salió.

## La plantilla: tiene que tener el botón de baja

- Va solo una plantilla aprobada (`APPROVED` en `list_templates`) que tenga la respuesta rápida **«No más mensajes»**. Quien la toca queda dado de baja y no recibe más nada: es lo que cuida al número cuando el mensaje le llega a miles de personas.
- **Miralo en la primera ronda**, en los botones que trae `list_templates`, antes de hablar de la hora o de la lista. Si la que eligió no lo tiene, decilo en una frase y ofrecé dos caminos: otra plantilla aprobada que sí lo tenga, o pedirle a Meta una igual con ese botón (cargá `pedir-plantilla-a-meta`). Si igual lo intentás, `propose_bulk_send` contesta `bulk_send_template_without_opt_out` y su `next` dice lo mismo.
- No sirve una plantilla cuyo link o encabezado cambie por persona, ni una con documento en el encabezado. Si tiene imagen en el encabezado, hace falta el link https de la imagen (png o jpeg, liviana, menos de 300 KB), salvo que la plantilla ya tenga su imagen o su video aprobado (`list_template_media`): entonces no mandes link y va ese. Si ese medio tiene un problema en el link, `propose_bulk_send` contesta `bulk_send_media_con_problema`: hay que cargar otro con `poner-imagen-o-video`.
- **Video en el encabezado:** sirve solo si la instancia lo tiene prendido; si no, `propose_bulk_send` contesta `bulk_send_template_header_unsupported` y lo decís así. Hace falta el link https directo al MP4 (`header_image_url` o `header_media_url`): H.264 con audio AAC o sin audio, hasta 16 MB (mejor menos de 8 MB), y el link sin espacios, sin `%` ni mayúsculas en el dominio (si vuelve `bulk_send_image_invalid` con `video_link_shape`, pedí que lo suban de nuevo con un nombre sin espacios ni acentos). Un link de Drive o de Dropbox no sirve: tiene que bajar el archivo, no una página. Meta lo baja en cada mensaje, así que en la página se ve cuánto va a bajar en total.
- Las variables van en el orden de los marcadores del cuerpo: un texto fijo, o el primer nombre de cada persona de la lista (`{"de": "nombre"}`). Proponé el primer nombre donde la plantilla saluda.

## La hora y el ritmo (contalo en el resumen)

- La hora que pide es la **hora central**: el envío se reparte alrededor de esa hora, la mitad antes y la mitad después. Si prefiere que arranque a esa hora, se puede (`window_mode: desde_la_hora`). Proponé la central.
- Tiene que ser al menos **una hora** después de ahora (el día antes se deja todo preparado) y como mucho dentro de 30 días. La hora va con su zona: usá la de la instancia y decila.
- Sale de a 2,5 personas por segundo como mucho, y baja solo si Meta tarda en entregar. Un masivo de 4.000 personas dura unos 27 minutos.
- **Se frena solo** si Meta empieza a rechazar, si fallan demasiados envíos o si baja la salud del número, y el equipo recibe un aviso. Un aprobador también lo puede frenar desde la página.

## El calentamiento del número (si la respuesta trae `warmup`)

- Algunas instancias tienen el calentamiento prendido: un número sube de a escalones (por ejemplo 500, 1.000 y 5.000 personas), una tanda grande por día y más grande solo si la anterior salió bien. Ahí `get_bulk_send`, `list_bulk_sends` y `propose_bulk_send` traen `warmup`: el tope del día de la hora pedida (`tope_del_dia`), desde cuándo se puede la próxima (`proxima`) y, con la lista subida, si este masivo entra (`este_masivo.entra`).
- Si no entra, contalo con el `detalle` tal cual (es el mismo texto que ve el aprobador en la página) y ofrecé partirlo en masivos de hasta ese tope, uno por día, o moverlo de día. La página no deja confirmar uno que no entra, y si igual llega a la hora sin entrar, se frena solo antes de mandar.
- Sin `warmup` en la respuesta, esta instancia no lo tiene: no lo menciones.

## El tope por persona (decilo siempre, al arrancar)

- **En tu primera respuesta, antes de la plantilla y de la hora**, leé `shared.native_person_cap` de `list_flows` y decí el tope en una o dos frases, prendido o apagado, como dice `crear-un-flujo` («El tope por persona»). Por ejemplo, prendido: «Antes de arrancar, un recordatorio: hoy a cada persona le llegan como mucho 4 mensajes cada 5 días, sumando los flujos y los masivos. A quien ya llegó, el masivo la saltea: no le llega.» Apagado: «el tope de mensajes por persona hoy está apagado; cuando se prenda va a ser de 4 cada 5 días, y el masivo va a saltear a quien ya llegó». Con los números de la herramienta.
- Con el tope prendido, una persona recibe como mucho `max_sends` mensajes en su ventana, sumando los flujos y los masivos. A quien ya está en el tope **el masivo no le llega**: el sistema la saltea al mandar. La confirmación y los recordatorios de un registro a un evento no cuentan ni se frenan.
- **Si son varios masivos a la misma lista** (el aviso, el recordatorio, el «estamos en vivo»), contalos: si con los flujos que ya le escriben a esa gente pasan el tope dentro de la ventana, decilo con el número («son 5 mensajes en 5 días y el tope es 4: el último no les va a llegar a las que ya recibieron los otros»).
- No ves quiénes son. Con la lista revisada y antes de que salga, `get_bulk_send` trae `person_cap`: cuántas de las que van ya están en el tope (`at_cap` de `checked`). Contalo así: «de las 3.200 que van, 140 ya llegaron al tope: a esas no les va a salir». Es una foto: al mandar se vuelve a mirar. Si trae `error`, decí que no se pudo leer y que la página lo muestra. Si preguntan por qué salieron menos que las que iban, contalo con esos números y mandá el link.

## El producto y la campaña

- El producto del envío sirve para que no le llegue a quien ya lo compró (en un envío a compradoras, para saber de qué alumnas se trata). Con un solo producto en la instancia no hace falta preguntarlo.
- Si es parte de una campaña, la etiqueta de la campaña se le pone a cada conversación, así el agente sabe de qué se trata cuando contestan. Si no nombra ninguna, preguntá si es parte de una campaña; si no, va sin etiqueta.

## A quién va: prospectos o compradoras

- **Por defecto el masivo va a prospectos** (`audience` sin mandar, o `prospectos`): quien ya compró el producto del envío y quien tiene la etiqueta `cliente` quedan afuera, porque no tiene sentido ofrecerle algo que ya tiene.
- **`audience: compradoras` va solo cuando el envío es explícitamente PARA quienes ya compraron**: pedir testimonios, una encuesta, un aviso a las alumnas (una clase en vivo, un cambio de acceso). Ahí no se saltean quienes compraron ni las clientas. **Nunca para ofrecerles el mismo producto** ni para una oferta de venta: eso es un masivo a prospectos.
- Con compradoras siguen afuera igual las bajas (también las de GHL), los bloqueados, quien está conversando con el equipo y quien escribió en las últimas 6 horas. El producto se pide igual: queda como registro de para qué alumnas es.
- **Decíselo al dueño en el resumen, con esas palabras**: «va a compradoras: no se saltea a quien ya compró ni a las clientas». La página del masivo lo muestra arriba de todo. Si no queda claro si es para compradoras, preguntalo; no lo supongas.

## El resumen

Antes de armarlo, en una sola ronda: qué quiere lograr, la plantilla (y que tiene «No más mensajes»), el tope por persona si este masivo lo pasa para alguien, las variables, la hora central con su zona, el producto, a quién va (prospectos o compradoras), la etiqueta de la campaña si va, el ritmo y los frenos, y que la lista la sube y el envío lo confirma un aprobador en la página. Con el OK, llamá a `propose_bulk_send` y mandá `upload_url` tal cual con lo que dice `upload_note`.

## Después

- Para saber cómo va, `get_bulk_send` (con el id que devolvió el borrador) o `list_bulk_sends`. Contá el estado y los números que traen: cuántas personas sirven, cuántas quedaron afuera y por qué, y cuántas salieron, fallaron o quedaron sin saber. Nunca traen un teléfono.
- Con `bulk_send_not_enabled`, esta instancia no tiene el masivo prendido: decilo así y no armes nada por otro lado.
