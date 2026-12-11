---
name: poner-imagen-o-video
description: "La imagen o el video del encabezado de una plantilla"
---

# La imagen o el video del encabezado de una plantilla

**Cargala antes de tu primera respuesta si alguien quiere poner, cambiar o sacar la imagen o el video de una plantilla**, preguntar qué medio está saliendo, avisar que un link dejó de andar, o pedir a Meta una plantilla nueva con imagen o video.

**Qué cambia cuando un aprobador aprueba el medio**, contalo así antes de proponerlo: desde ese momento, cada flujo y cada masivo que usa esa plantilla manda ese archivo, sin esperar a nadie. Si la plantilla ya tenía un medio aprobado, el nuevo lo reemplaza. Si la configuración de la instancia ya le declara una imagen a esa plantilla, esa manda y no se cambia desde acá.

Si la herramienta contesta `template_media_not_enabled`, esto no está prendido en la instancia: decilo y lo hace el equipo. No sigas.

## Una plantilla que ya existe

1. **Cuál.** Con `list_templates`, la plantilla aprobada (el nombre exacto) y su idioma si tiene más de uno. Tiene que tener encabezado de imagen o de video: Meta no deja agregarle uno a una plantilla aprobada. Si no lo tiene, hace falta una plantilla nueva (abajo).
2. **El archivo.** Pedí el link https directo al archivo, subido a los archivos de GHL con un nombre simple (letras, números y guiones). Una imagen png o jpeg, mejor de menos de 300 KB. Un video MP4 en H.264, con audio AAC o sin audio, hasta 16 MB y mejor de menos de 8 MB. Solo archivos públicos: nada con datos de personas.
3. **Proponer y validar.** `propose_template_media` con la plantilla, el link y para qué es; después `validate_template_media`, que deja el botón para que un aprobador lo revise y lo apruebe en la página. Tipo, peso y codecs los mide el sistema al bajar el archivo: nunca los pongas vos. Con `blocks`, decí el motivo en una frase y no insistas. Los `warnings` (archivo pesado, reemplaza al aprobado) contalos tal cual.
4. **En qué quedó.** `get_template_media` o `list_template_media`. Si la revisión diaria del link encontró un problema (`con_problema`), decilo: un masivo con esa plantilla no se arma hasta que se cargue un link que ande.

Sacarlo lo hace un aprobador con «Retirar» en la página del medio, no vos. Sin medio aprobado, un envío con esa plantilla no sale y un flujo nuevo con ella no se publica, hasta que se cargue otro.

## Una plantilla nueva con imagen o video

Solo si la instancia lo tiene prendido; si `propose_template_media` contesta `plantilla_nueva_con_medio_apagado`, decí que pedir plantillas con imagen o video no está prendido y ofrecé la plantilla con encabezado de texto.

1. **El medio primero.** Con `pedir-plantilla-a-meta` acordá el nombre (con el número siguiente) y el texto. Después `propose_template_media` con ese nombre, el idioma de las plantillas de la instancia, el link y `para_crear`: `IMAGE` o `VIDEO`. Validalo con `validate_template_media`. No hace falta que un aprobador lo apruebe todavía, pero la validación dura 24 horas: la plantilla tiene que mandarse a Meta antes.
2. **La plantilla lo nombra.** En `propose_template`, `encabezado_medio` con el `media_id` del paso anterior, en lugar de `encabezado`. La burbuja dice «[imagen]» o «[video]» donde va el archivo. Con `template_header_media_not_ready`, el medio venció o no está validado: rehacelo con `propose_template_media` (su `media_id` y `revision`) y validalo.
3. **Mandar a Meta** lo hace un aprobador desde la página de la solicitud, como siempre. Al mandar, el sistema aprueba ese medio, lo vuelve a bajar y se lo sube a Meta. Si el archivo cambió desde que lo validaste, no sale: hay que proponerlo de nuevo.

Cuando Meta la aprueba, la plantilla ya sale con ese archivo en los flujos y los masivos.
