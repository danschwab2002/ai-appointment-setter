"""Los esquemas de las herramientas de cambio del Automation Expert (flow-change-cycle-v1)."""

_FLOW_ID = {"type": "string", "format": "uuid"}

# automation-expert-local-times-v1 (DAN-278): la hora va como la dijo la persona, y la convierte el sistema.
_PLACE = {"type": "string", "maxLength": 60,
          "description": "El país o la ciudad de esa hora, como lo dijo la persona (Argentina, Miami). Si no lo dijo, preguntalo."}

CONVERTIR_HORA = {
    "name": "convertir_hora",
    "description": (
        "La única forma de saber qué hora es en otro país. Usala siempre antes de escribir una hora en más de un lugar, "
        "antes de un resumen que lleve una hora, y si la persona discute una conversión. Devuelve texto (cópialo tal "
        "cual), cuanto_falta y ahora (el día y la hora de este momento). Sin fecha_hora, solo ahora. Nunca hagas la cuenta."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "fecha_hora": {"type": "string", "maxLength": 40,
                           "description": "Como la dijo la persona, sin convertir y sin zona: AAAA-MM-DDTHH:MM, "
                                          "«hoy 16:00» o «mañana 16:00»."},
            "lugar": _PLACE,
            "en": {"type": "array", "items": {"type": "string"}, "maxItems": 6,
                   "description": "Otros lugares. Argentina, Colombia y México van siempre."},
        },
        "additionalProperties": False,
    },
}

GET_FLOW_DEFINITIONS = {
    "name": "get_flow_definitions",
    "description": (
        "Lee los flujos del almacén: su flow_id, su estado, su versión activa, las versiones que "
        "tiene, la definición activa completa (setter-flujo/v1) y sus toques (cuándo sale cada "
        "mensaje, en horas desde el primero). Cada flujo trae draft_item y draft_base: el ítem y la "
        "base de propose_flow_change, listos para copiar. Solo lee."
    ),
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}

PROPOSE_FLOW_CHANGE = {
    "name": "propose_flow_change",
    "description": (
        "Guarda un borrador de cambio de uno o varios flujos, con el formato setter-flujo/v1: una "
        "versión nueva (la definición completa), volver a una versión publicada, prender o apagar, o un "
        "flujo nuevo (tipo nuevo, sin flow_id, con prender: cohorte y base vacía: se publica solo para la "
        "cohorte de prueba). "
        "Para una versión nueva: copiá draft_item de get_flow_definitions en items, cambiá solo lo "
        "pedido en draft_item.definicion.pasos, y mandá draft_base en base. La respuesta trae toques: "
        "cuándo sale cada mensaje antes y después, en horas desde el primero; comparalos con lo "
        "pedido. Si hay bloqueos, no guarda y los devuelve para corregirlos; si el pedido no cierra, "
        "reason dice qué campo, qué ítem y qué claves faltan o sobran. No aprueba ni publica: eso lo "
        "hace un aprobador desde la página de aprobación, a la que lleva el botón que deja la "
        "validación (sin el botón, el equipo técnico). Para rehacer un borrador, mandá su proposal_id y su "
        "revision."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "minItems": 1,
                "maxItems": 10,
                "description": "Los ítems, con estas claves exactas: version → {producto, flujo, flow_id, "
                               "tipo: \"version\", definicion, en_curso: \"seguir\"} (es draft_item); "
                               "volver → {producto, flujo, flow_id, tipo: \"volver\", version, en_curso}; "
                               "prender o apagar → {producto, flujo, flow_id, tipo}; volver un flujo nativo "
                               "pausado a la cohorte de prueba → {producto, flujo, flow_id, tipo: \"prender\", "
                               "a: \"cohorte\"}; un flujo nuevo → "
                               "{producto, flujo, tipo: \"nuevo\", prender: \"cohorte\", definicion} y, con "
                               "permiso: compra, ok_del_cliente {quien, medio, fecha}. producto y flujo son el "
                               "product_ref y el flow_key del almacén. En las variables de un paso plantilla va "
                               "un nombre por marcador o, si la cuenta lo tiene prendido, un texto fijo "
                               "{texto: \"…\"} (1 a 400 caracteres, una línea, sin links, teléfonos ni mails). "
                               "En cada lugar: definicion lleva producto (el del ítem), pasos [{etiquetar}, {esperar}, "
                               "{plantilla, idioma, variables}], termina {si, vence} y topes {repeticion}; idioma va al "
                               "lado de plantilla y es obligatorio con {a_crear}; ok_del_cliente va en el ítem, con "
                               "quien, medio y fecha, los tres.",
                "items": {"type": "object"},
            },
            "solo_resumen": {
                "type": "boolean",
                "description": "true: no guarda nada; devuelve en conditions_text las condiciones del envío para "
                               "copiar en el resumen. Úsalo antes de resumir un flujo nuevo.",
            },
            "base": {
                "type": "object",
                "description": "Por cada flow_id de los ítems, {active_version: n | null}: la versión que "
                               "leíste (es draft_base). Un flujo nuevo no suma nada: solo, va {}.",
            },
            "purpose": {
                "type": "string",
                "minLength": 1,
                "maxLength": 500,
                "description": "Para qué es el cambio, en una línea, como lo pidió la persona. Sin teléfonos ni mails.",
            },
            "proposal_id": {**_FLOW_ID, "description": "Para rehacer un borrador: su id."},
            "revision": {"type": "integer", "minimum": 1, "description": "Para rehacer: la revisión que leíste."},
        },
        "required": ["items", "base", "purpose"],
        "additionalProperties": False,
    },
}

VALIDATE_FLOW_CHANGE = {
    "name": "validate_flow_change",
    "description": (
        "Valida un borrador guardado contra el catálogo de plantillas y lo deja listo para que un "
        "aprobador lo publique: devuelve la vista previa (qué cambia, campo por campo, a qué se "
        "vuelve si sale mal) y lo que todavía no se sabe (la simulación, lo que está en curso). "
        "Vence a las 24 horas. No publica."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "proposal_id": {**_FLOW_ID, "description": "El id del borrador."},
            "revision": {"type": "integer", "minimum": 1, "description": "La revisión del borrador."},
        },
        "required": ["proposal_id", "revision"],
        "additionalProperties": False,
    },
}

LIST_FLOW_CHANGES = {
    "name": "list_flow_changes",
    "description": (
        "Lista las propuestas de cambio de flujo de la instancia, de la más nueva a la más vieja: su "
        "proposal_id, su estado (borrador, validada, aprobada, publicada, descartada o vencida; "
        "effective_status dice vencida si pasaron las 24 horas), qué flujos toca, para qué era (solo "
        "en las tuyas), las fechas y el último evento. Con estado: abiertas (el default) trae solo las "
        "que siguen vivas, y open dice cuántas abiertas tenés de las 10 que podés tener. Usala para "
        "retomar una propuesta de otra charla: con su proposal_id, get_flow_change la trae entera. "
        "Solo lee."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "estado": {"type": "string", "enum": ["abiertas", "todas"],
                       "description": "abiertas (default): borradores y validadas o aprobadas sin vencer; todas: también las cerradas."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "description": "Cuántas, de 1 a 50 (default 20)."},
        },
        "additionalProperties": False,
    },
}

LIST_TEMPLATES = {
    "name": "list_templates",
    "description": (
        "Lista el catálogo de plantillas de WhatsApp de la bandeja, el mismo que mira la validación: "
        "nombre, idioma, estado (solo una APPROVED se puede usar), categoría (UTILITY o MARKETING), "
        "cuántos marcadores tiene el cuerpo ({{1}}, {{2}}…: uno por variable del paso, en su orden), "
        "el texto del encabezado, del cuerpo y del pie, y los botones (link_cambia: el link lleva un "
        "{{1}} y cambia por persona). Primero las aprobadas. Usala antes de elegir la plantilla de un "
        "paso y para escribir sus variables. Solo lee."
    ),
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}

# template-request-v1 (F-146, parte 5): pedirle una plantilla a Meta. Guarda y valida; quien la manda es
# una persona de la lista, desde la pagina. Ninguna de estas habla con Meta.
_REQUEST_ID = {"type": "string", "format": "uuid"}

PROPOSE_TEMPLATE = {
    "name": "propose_template",
    "description": (
        "Guarda el borrador de una plantilla de WhatsApp que todavía no existe, para mandarla a aprobar a "
        "Meta (template-request-v1). Corre las reglas: con bloqueos no guarda y los devuelve para "
        "corregirlos. La respuesta trae request_id, revision, variables (el orden en que quedan, el mismo "
        "que va en el paso del flujo), warnings y burbuja (el mensaje como lo ve la persona). No manda "
        "nada a Meta. Sin el flag de la instancia contesta template_requests_not_enabled. Para rehacer un "
        "borrador, mandá su request_id y su revision. La guía es pedir-plantilla-a-meta."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "template": {
                "type": "object",
                "description": "nombre (<prefijo de la instancia>_<para qué>_01), idioma (el de las plantillas de "
                               "la instancia), categoria (UTILITY o MARKETING), cuerpo (con los datos entre "
                               "llaves y con nombre: {{nombre}}, {{producto}}), encabezado y pie (opcionales, "
                               "texto fijo), encabezado_medio (opcional, en lugar de encabezado: el media_id de "
                               "la imagen o el video que propusiste con propose_template_media y para_crear, "
                               "ya validado) y botones: lista de {tipo: checkout, texto}, {tipo: ficha, texto}, "
                               "{tipo: url_fija, texto, url} o {tipo: respuesta, texto}. El de link va primero.",
            },
            "purpose": {
                "type": "string",
                "minLength": 1,
                "maxLength": 500,
                "description": "Para qué es la plantilla, en una línea, como lo pidió la persona. Sin teléfonos ni mails.",
            },
            "for_flow": {
                "type": "object",
                "description": "Si es para un flujo guardado: {proposal_id, step}, con step el JSON Pointer del paso "
                               "que la espera con {a_crear: <este nombre>}, por ejemplo /items/0/definicion/pasos/0.",
                "properties": {"proposal_id": _FLOW_ID, "step": {"type": "string"}},
                "required": ["proposal_id", "step"],
                "additionalProperties": False,
            },
            "request_id": {**_REQUEST_ID, "description": "Para rehacer un borrador: su id."},
            "revision": {"type": "integer", "minimum": 1, "description": "Para rehacer: la revisión que leíste."},
        },
        "required": ["template", "purpose"],
        "additionalProperties": False,
    },
}

VALIDATE_TEMPLATE = {
    "name": "validate_template",
    "description": (
        "Valida un borrador guardado y lo congela por 24 horas para que una persona de la lista lo revise "
        "y lo mande a Meta. No manda nada a Meta. Validada y sin bloqueos, si trae can_submit en verdadero, "
        "quien te habla la puede mandar desde el chat: con su sí a confirmation_text, submit_template_to_meta (no hay "
        "botón). Si no, deja en el chat el botón para mandarla desde la página (approval_button)."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "request_id": {**_REQUEST_ID, "description": "El id de la solicitud."},
            "revision": {"type": "integer", "minimum": 1, "description": "La revisión del borrador."},
        },
        "required": ["request_id", "revision"],
        "additionalProperties": False,
    },
}

SUBMIT_TEMPLATE_TO_META = {
    "name": "submit_template_to_meta",
    "description": (
        "Manda a revisión de Meta una plantilla ya validada. Usala solo después de que quien te habla leyó el texto "
        "tal como quedó y dijo que sí a mandarlo: el sistema lo comprueba. Con confirmation_text_not_shown o "
        "confirmation_unclear no salió nada: cerrá tu respuesta con confirmation_text tal cual y esperá su sí en el "
        "mensaje siguiente. No le escribe a ningún lead ni publica un flujo. Solo un "
        "aprobador puede: con not_an_approver, quien te habla no lo es; con template_submit_not_enabled, no está "
        "prendido en esta instancia. En los dos casos la manda un aprobador con el botón. result: enviada (Meta la "
        "está revisando), meta_aprobada, meta_rechazada, ya_enviada (estaba mandada: no se mandó dos veces), "
        "no_llego_a_meta (con send_error_text) o meta_sin_registrar. notice_in_thread dice si el sistema puede "
        "avisar en el hilo cuando Meta conteste: en falso, no prometas un aviso."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "request_id": {**_REQUEST_ID, "description": "El id de la solicitud validada."},
            "revision": {"type": "integer", "minimum": 1, "description": "La revisión que validaste."},
        },
        "required": ["request_id", "revision"],
        "additionalProperties": False,
    },
}

CHECK_TEMPLATE_IN_META = {
    "name": "check_template_in_meta",
    "description": (
        "Mira directo en Meta cómo está una plantilla por su nombre exacto, también una que se pidió por fuera (a mano, "
        "en la cuenta de WhatsApp). Por idioma: status (PENDING, APPROVED, REJECTED, PAUSED…), category y "
        "ready_to_use: si un flujo ya la puede usar. Si está aprobada y faltaba en el catálogo, lo actualiza: puede "
        "tardar unos segundos. found en falso: Meta no tiene ninguna con ese nombre. Solo lee."
    ),
    "parameters": {
        "type": "object",
        "properties": {"name": {"type": "string", "description": "El nombre exacto, como marca_bienvenida_01."}},
        "required": ["name"],
        "additionalProperties": False,
    },
}

LIST_TEMPLATE_REQUESTS = {
    "name": "list_template_requests",
    "description": (
        "Lista las solicitudes de plantilla de la instancia, de la más nueva a la más vieja. Lo que le contás "
        "a la persona sale de resolved.state, que el sistema ya cruzó con el catálogo de WhatsApp; status es "
        "el estado interno y no se lo digas: «aprobada» ahí quiere decir que la aprobó una persona y NO se "
        "mandó a Meta, y «enviada» puede ser un envío que falló (last_send_error). resolved.state sin_confirmar "
        "o catalog_checked en falso: traela con get_template_request antes de afirmar nada. Con estado: "
        "abiertas (el default) trae las vivas; todas, también las cerradas. Solo lee. Antes de contestar con "
        "esto, cargá la guía pedir-plantilla-a-meta."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "estado": {"type": "string", "enum": ["abiertas", "todas"], "description": "abiertas (default) o todas."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "description": "Cuántas, de 1 a 50 (default 20)."},
        },
        "additionalProperties": False,
    },
}

GET_TEMPLATE_REQUEST = {
    "name": "get_template_request",
    "description": (
        "Relee una solicitud de plantilla: el borrador con sus variables en orden, para qué flujo es, la "
        "categoría que pidió y la que dio Meta, el motivo de un rechazo si se conoce, la burbuja, y "
        "resolved.state: cómo va de verdad, ya cruzado con el catálogo de WhatsApp. Lo que le contás a la "
        "persona sale de resolved.state, no de status («aprobada» en status quiere decir que la aprobó una "
        "persona y NO se mandó a Meta). Si el envío falló trae last_send_error, send_attempts y "
        "send_error_text (el motivo en palabras). Solo lee. La guía es pedir-plantilla-a-meta."
    ),
    "parameters": {
        "type": "object",
        "properties": {"request_id": {**_REQUEST_ID, "description": "El id de la solicitud."}},
        "required": ["request_id"],
        "additionalProperties": False,
    },
}

GET_APPROVAL_PAGE = {
    "name": "get_approval_page",
    "description": (
        "El link de la página de aprobación de esta instancia, para pasárselo a la persona: ahí ve todos los "
        "flujos, los pausa y carga su teléfono al grupo de prueba, sin una propuesta abierta. Entra con "
        "«Entrar con Slack». Con approval_page_not_enabled, esta instancia no tiene la página."
    ),
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}

GET_FLOW_CHANGE = {
    "name": "get_flow_change",
    "description": "Relee una propuesta: su estado, sus ítems, su vista previa y sus últimos eventos. Solo lee.",
    "parameters": {
        "type": "object",
        "properties": {"proposal_id": {**_FLOW_ID, "description": "El id de la propuesta."}},
        "required": ["proposal_id"],
        "additionalProperties": False,
    },
}

# automation-expert-chatwoot-v1 (F-143): la herramienta acotada de Chatwoot. Lee y crea; no borra,
# no saca etiquetas y no manda mensajes.
_LABEL_TITLE = {"type": "string", "minLength": 1, "maxLength": 40,
                "description": "El nombre de la etiqueta: letras, números, guion o guion bajo, en minúsculas "
                               "(Chatwoot la pasa a minúsculas). No puede empezar con automation_."}

LIST_CHATWOOT_LABELS = {
    "name": "list_chatwoot_labels",
    "description": (
        "Lista las etiquetas de la cuenta de Chatwoot de esta instancia: título, descripción, color y si "
        "se ve en la barra lateral. Usala antes de crear una, para no repetirla, y antes de ponerle una a "
        "una conversación. Solo lee."
    ),
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}

CREATE_CHATWOOT_LABEL = {
    "name": "create_chatwoot_label",
    "description": (
        "Crea una etiqueta en la cuenta de Chatwoot de esta instancia (por ejemplo cliente, la que pone "
        "el paso etiquetar). Si ya existe, no la toca y vuelve con created: false. No la pone en ninguna "
        "conversación. No hay forma de borrar una etiqueta desde acá."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "title": _LABEL_TITLE,
            "description": {"type": "string", "maxLength": 200,
                            "description": "Para qué es, en una línea. Sin teléfonos ni mails."},
            "color": {"type": "string", "pattern": "^#[0-9a-fA-F]{6}$",
                      "description": "El color en hexadecimal (default #1f93ff)."},
            "show_on_sidebar": {"type": "boolean", "description": "Si se ve en la barra lateral (default true)."},
        },
        "required": ["title"],
        "additionalProperties": False,
    },
}

ADD_CHATWOOT_LABEL_TO_CONVERSATION = {
    "name": "add_chatwoot_label_to_conversation",
    "description": (
        "Le suma una etiqueta que ya existe a una conversación de la bandeja de esta instancia, por su "
        "número de conversación. No saca ninguna otra etiqueta y no manda nada a la persona. Si ya la "
        "tenía, vuelve con changed: false. Usala solo si quien te habla lo pidió en la charla."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "conversation_id": {"type": "integer", "minimum": 1, "description": "El número de la conversación en Chatwoot."},
            "label": _LABEL_TITLE,
        },
        "required": ["conversation_id", "label"],
        "additionalProperties": False,
    },
}

LIST_CHATWOOT_MACROS = {
    "name": "list_chatwoot_macros",
    "description": (
        "Lista los macros de la cuenta de Chatwoot de esta instancia: id, nombre, visibilidad y sus "
        "acciones (por ejemplo add_label con su etiqueta). Sirve para decir qué macro usa la instancia "
        "para pausar, reanudar, dar de baja o poner la etiqueta cliente. Solo lee: no ejecuta ni crea macros."
    ),
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}

CREATE_CHATWOOT_LABEL_MACRO = {
    "name": "create_chatwoot_label_macro",
    "description": (
        "Crea en Chatwoot un macro que solo suma una etiqueta que ya existe (creala antes con "
        "create_chatwoot_label). Si ya hay un macro que hace exactamente eso, lo devuelve con created: false. "
        "Devuelve su id: es macro_etiqueta de una campaña o de una regla de palabra clave. No crea otro tipo "
        "de macro. Llamala solo después de que list_campaigns o list_keyword_rules contestó: sin campañas ni "
        "reglas prendidas, no existe."
    ),
    "parameters": {
        "type": "object",
        "properties": {"label": _LABEL_TITLE},
        "required": ["label"],
        "additionalProperties": False,
    },
}

_TEXTS = {"type": "array", "items": {"type": "string"}}
_QUESTIONS = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {"pregunta": {"type": "string"}, "respuesta": {"type": "string"},
                       "fuente": {"type": "string", "description": "Quién lo dijo y cuándo."}},
        "required": ["pregunta", "respuesta", "fuente"],
        "additionalProperties": False,
    },
}
_CAMPAIGN_OFFER = {
    "type": "object",
    "description": "Los precios van como texto. producto es la clave del producto, no su nombre.",
    "properties": {
        "producto": {"type": "string"}, "precio": {"type": "string"}, "moneda": {"type": "string"},
        "precio_antes": {"type": "string"}, "cupon": {"type": "string"}, "codigo_oferta": {"type": "string"},
        "frenar_descuento_carrito": {"type": "boolean"}, "incluye": _TEXTS, "garantia": {"type": "string"},
        "medios": _TEXTS, "reemplaza": _TEXTS,
    },
    "additionalProperties": False,
}

_CAMPAIGN = {
    "type": "object",
    "description": (
        "La campaña: clave (corta, minúsculas y guiones), nombre (lo que titula el bloque), etiqueta y "
        "macro_etiqueta (de create_chatwoot_label_macro), desde y hasta (AAAA-MM-DDTHH:MM, sin zona y sin convertir; "
        "hasta es exclusivo) y lugar (el país o la ciudad de esas horas, también las de las fases), palabras_clave (lista de 1 a 8) y/o pregunta_entrada "
        "(una línea). entra_por_etiqueta (true: entra quien recibe la etiqueta de la campaña por un flujo que la "
        "pone, por ejemplo al comprar o al dejar el carrito; con esto las palabras clave y la pregunta son "
        "opcionales, y si las lleva va igual. Sin esto, la compra puede pausar al agente y no le contesta. Si "
        "list_campaigns trae entrada_por_etiqueta en verdadero, es obligatorio decir true o false). "
        "instruccion (opcional, hasta 600 caracteres); oferta (opcional: producto, precio y moneda "
        "juntos, precio_antes, cupon, codigo_oferta, incluye, garantia, medios, reemplaza). codigo_oferta es la "
        "oferta de Hotmart de la campaña, si tiene una propia (el off= del link de pago de su página): tiene que "
        "estar declarada en la instancia, no ser la de siempre y la instancia tiene que tener prendido el link con la "
        "oferta de la campaña; con ella el link del agente sale con esa oferta. asesoramiento (lista, "
        "obligatoria); "
        "se_puede_decir, no_confirmado, promesas_prohibidas (listas opcionales); faq y preguntas_del_alta "
        "(listas de {pregunta, respuesta, fuente}). Los precios por país van adentro de la oferta o de "
        "se_puede_decir, no en otra campaña. Si la instancia tiene prendidas las fases: fases (1 a 6, en orden y sin "
        "pisarse: clave corta, nombre, desde, hasta y las secciones que cambian en esa fase) y bloque_minimo "
        "(asesoramiento y, opcional, instruccion, oferta sin cupon ni codigo_oferta, se_puede_decir, no_confirmado, "
        "promesas_prohibidas, faq): lo que el agente sabe fuera de toda fase y con la campaña pausada."
    ),
    "properties": {
        "clave": {"type": "string"},
        "nombre": {"type": "string"},
        "etiqueta": {"type": "string"},
        "macro_etiqueta": {"type": "integer", "description": "El id del macro: un número, sin comillas."},
        "desde": {"type": "string"},
        "hasta": {"type": "string"},
        "lugar": _PLACE,
        "palabras_clave": _TEXTS,
        "pregunta_entrada": {"type": "string"},
        "entra_por_etiqueta": {"type": "boolean"},
        "instruccion": {"type": "string"},
        "oferta": _CAMPAIGN_OFFER,
        "asesoramiento": _TEXTS,
        "se_puede_decir": _TEXTS,
        "no_confirmado": _TEXTS,
        "promesas_prohibidas": _TEXTS,
        "faq": _QUESTIONS,
        "preguntas_del_alta": _QUESTIONS,
    },
    "required": ["clave", "nombre", "etiqueta", "macro_etiqueta", "desde", "hasta", "lugar", "asesoramiento"],
}

PREVIEW_CAMPAIGN = {
    "name": "preview_campaign",
    "description": (
        "Valida una campaña contra esta instancia y muestra cómo la va a leer el agente, sin guardar nada. "
        "Vuelve con ok, blocks (qué corregir), warnings y preview (render, vigencia, palabras clave y el link de "
        "WhatsApp para el botón)."
    ),
    "parameters": {
        "type": "object",
        "properties": {"campaign": _CAMPAIGN},
        "required": ["campaign"],
        "additionalProperties": False,
    },
}

PROPOSE_CAMPAIGN = {
    "name": "propose_campaign",
    "description": (
        "Guarda o rehace el borrador de una campaña. No la publica: nadie la recibe hasta que un aprobador la "
        "apruebe en la página. Para rehacer, mandá campaign_id y revision; una validada también se puede rehacer "
        "(por ejemplo, si el control de calidad dejó preguntas)."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "campaign": _CAMPAIGN,
            "purpose": {"type": "string", "minLength": 1, "maxLength": 500,
                        "description": "Para qué es, en una línea, como lo pidió la persona. Sin teléfonos ni mails."},
            "campaign_id": {"type": "string", "format": "uuid"},
            "revision": {"type": "integer", "minimum": 1},
        },
        "required": ["campaign", "purpose"],
        "additionalProperties": False,
    },
}

VALIDATE_CAMPAIGN = {
    "name": "validate_campaign",
    "description": (
        "Valida el borrador guardado: revisa la instancia y que el macro sume exactamente la etiqueta. Sin "
        "bloqueos queda congelado 24 horas y hay que correrle el control de calidad (lo hace el equipo). Después, "
        "un aprobador la abre en la página y la publica. Solo valida."
    ),
    "parameters": {
        "type": "object",
        "properties": {"campaign_id": {"type": "string", "format": "uuid"}, "revision": {"type": "integer", "minimum": 1}},
        "required": ["campaign_id", "revision"],
        "additionalProperties": False,
    },
}

GET_CAMPAIGN = {
    "name": "get_campaign",
    "description": (
        "Relee una campaña: su estado, la vista previa, lo que dio el control de calidad (check_report: veredicto, "
        "items y, si trae criterio, avisos que no frenan) y si tiene un control limpio anotado (check_clean). "
        "check_clean no asegura el botón de publicar: lo decide la página, según el conocimiento vigente. Solo lee."
    ),
    "parameters": {
        "type": "object",
        "properties": {"campaign_id": {"type": "string", "format": "uuid"}},
        "required": ["campaign_id"],
        "additionalProperties": False,
    },
}

LIST_CAMPAIGNS = {
    "name": "list_campaigns",
    "description": (
        "Las campañas de la instancia y en qué estado están. estado: abiertas (por defecto) o todas. Solo lee. "
        "Con campaigns_not_enabled las campañas no están prendidas en esta instancia: no crees etiqueta ni macro."
    ),
    "parameters": {
        "type": "object",
        "properties": {"estado": {"type": "string", "enum": ["abiertas", "todas"]}},
        "additionalProperties": False,
    },
}

# keyword-rules-v1 (Z1 3.9): la regla «texto del link -> etiqueta».
_KEYWORD_RULE = {
    "type": "object",
    "description": (
        "La regla: clave (corta, minúsculas, dígitos y guiones), nombre (para la página), palabra_clave (el "
        "texto que trae escrito el link de WhatsApp, tal cual; cuenta si el primer mensaje de la conversación lo "
        "trae, sin importar mayúsculas, acentos ni puntuación), etiqueta y macro_etiqueta (de "
        "create_chatwoot_label_macro: un macro que solo suma esa etiqueta). No lleva flujo: la regla solo pone la "
        "etiqueta y le avisa al agente que el mensaje es el texto de un link."
    ),
}

PREVIEW_KEYWORD_RULE = {
    "name": "preview_keyword_rule",
    "description": (
        "Valida una regla de palabra clave contra esta instancia sin guardar nada. Vuelve con ok, blocks (qué "
        "corregir: la palabra choca con una campaña o con otra regla, la etiqueta o el macro ya los usa el "
        "producto, el macro hace algo más que sumar la etiqueta) y preview con el link wa.me para el botón."
    ),
    "parameters": {
        "type": "object",
        "properties": {"rule": _KEYWORD_RULE},
        "required": ["rule"],
        "additionalProperties": False,
    },
}

PROPOSE_KEYWORD_RULE = {
    "name": "propose_keyword_rule",
    "description": (
        "Guarda o rehace el borrador de una regla de palabra clave y devuelve approval_url, el link de la página "
        "donde un aprobador la publica. No la publica: no pone ninguna etiqueta hasta ese sí. Para rehacer, mandá "
        "rule_id y revision."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "rule": _KEYWORD_RULE,
            "purpose": {"type": "string", "minLength": 1, "maxLength": 500,
                        "description": "Para qué es, en una línea, como lo pidió la persona. Sin teléfonos ni mails."},
            "rule_id": {"type": "string", "format": "uuid"},
            "revision": {"type": "integer", "minimum": 1},
        },
        "required": ["rule", "purpose"],
        "additionalProperties": False,
    },
}

GET_KEYWORD_RULE = {
    "name": "get_keyword_rule",
    "description": (
        "Relee una regla de palabra clave: estado (borrador, publicada, pausada, descartada), si se está usando "
        "(serving: served o el motivo de por qué no) y el link de la página. Solo lee."
    ),
    "parameters": {
        "type": "object",
        "properties": {"rule_id": {"type": "string", "format": "uuid"}},
        "required": ["rule_id"],
        "additionalProperties": False,
    },
}

LIST_KEYWORD_RULES = {
    "name": "list_keyword_rules",
    "description": (
        "Las reglas de palabra clave de la instancia y su estado. estado: abiertas (por defecto) o todas. Solo "
        "lee. Con keyword_rules_not_enabled no están prendidas en esta instancia: no crees etiqueta ni macro."
    ),
    "parameters": {
        "type": "object",
        "properties": {"estado": {"type": "string", "enum": ["abiertas", "todas"]}},
        "additionalProperties": False,
    },
}

# E-486 (8d): sumar a alguien al grupo de prueba de un flujo en cohorte.
ADD_TO_TEST_GROUP = {
    "name": "add_to_test_group",
    "description": (
        "Suma a una persona al grupo de prueba (cohorte) de un flujo nativo que está en cohorte. Solo agrega, "
        "hasta 5 personas. Va por el número de conversación de Chatwoot o por el teléfono, uno de los dos: "
        "usalo solo con el dato que te dio un aprobador; nunca pidas un teléfono primero. Con not_an_approver, "
        "quien te habla no es aprobador: pasale el link de get_approval_page. Con cohort_tool_not_enabled, "
        "esta instancia no lo tiene prendido. La respuesta nunca trae el teléfono: no lo repitas."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "product": {"type": "string", "description": "La clave del producto del flujo (product_ref)."},
            "flow": {"type": "string", "description": "La clave del flujo (flow_key)."},
            "conversation_id": {"type": "integer", "minimum": 1,
                                "description": "El número de conversación de Chatwoot de la persona."},
            "phone": {"type": "string", "maxLength": 32,
                      "description": "El teléfono de la persona, con código de país."},
        },
        "required": ["product", "flow"],
        "additionalProperties": False,
    },
}

# Encargo 6 del masivo manejado por el AE (piezas 7 y 11): el borrador y su lectura. Confirmar, arrancar y
# frenar son de la pagina; la lista se sube ahi, nunca en el chat.
PROPOSE_BULK_SEND = {
    "name": "propose_bulk_send",
    "description": (
        "Guarda el borrador de un envío masivo a una lista que trae la persona (CSV, Excel o JSON) y devuelve "
        "upload_url: el link de la página donde un aprobador sube la lista, la revisa y confirma el envío. "
        "Nunca pidas la lista, un teléfono ni un mail en el chat: mandá upload_url tal cual con upload_note. "
        "La plantilla tiene que estar aprobada (APPROVED en list_templates) y tener la respuesta rápida "
        "«No más mensajes»; si no la tiene, vuelve bulk_send_template_without_opt_out y next dice qué ofrecer "
        "(pedirla a Meta con pedir-plantilla-a-meta). template_variables va en el orden de los marcadores "
        "del cuerpo: un texto fijo o {\"de\": \"nombre\"} para el primer nombre de cada persona de la lista. "
        "fecha_hora es la hora central del envío y lugar, de dónde es esa hora: los dos como los dijo la persona, sin "
        "convertir (al menos 1 hora y como mucho 30 días adelante). La persona tiene que haber leído esa hora antes: "
        "sale de convertir_hora. cuando.texto es la hora guardada: cópialo. El envío se reparte alrededor de esa hora (window_mode centrada, el default) o arranca a "
        "esa hora (desde_la_hora). header_image_url (o header_media_url, es lo mismo) solo si la plantilla tiene "
        "imagen o video en el encabezado: el link https del archivo. Si la plantilla tiene video y vuelve "
        "bulk_send_template_header_unsupported, esta instancia no tiene el video prendido. "
        "product_refs: los productos del envío (quien ya los compró queda afuera); con un solo producto en la "
        "instancia se puede omitir. audience: prospectos (el default: quien ya compró el producto y las clientas "
        "quedan afuera) o compradoras (solo si el envío es PARA quienes ya compraron: testimonios, encuestas, "
        "avisos a alumnas; ahí no se saltean, nunca para ofrecerles el mismo producto). "
        "Si el pedido no cierra, reason dice qué campo. Con bulk_send_not_enabled, "
        "esta instancia no tiene el masivo prendido. No confirma, no arranca, no frena y no manda nada."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "template_name": {"type": "string", "description": "El nombre de la plantilla del catálogo."},
            "template_language": {"type": "string",
                                  "description": "Su idioma (es_MX); solo si la plantilla está en más de uno."},
            "template_variables": {
                "type": "array",
                "items": {"anyOf": [
                    {"type": "string"},
                    {"type": "object", "properties": {"de": {"type": "string", "enum": ["nombre"]}},
                     "required": ["de"], "additionalProperties": False},
                ]},
                "description": "Una por marcador del cuerpo, en orden.",
            },
            "header_image_url": {"type": "string",
                                 "description": "https de la imagen o del video (MP4) del encabezado."},
            "header_media_url": {"type": "string",
                                 "description": "Lo mismo que header_image_url, con otro nombre."},
            "fecha_hora": {"type": "string", "maxLength": 40,
                           "description": "La hora central, como la dijo la persona: AAAA-MM-DDTHH:MM, sin zona."},
            "lugar": _PLACE,
            "campaign_label": {"type": "string",
                               "description": "La etiqueta de la campaña que se le pone a cada conversación."},
            "product_refs": {"type": "array", "items": {"type": "string"},
                             "description": "Los productos del envío."},
            "window_mode": {"type": "string", "enum": ["centrada", "desde_la_hora"]},
            "audience": {"type": "string", "enum": ["prospectos", "compradoras"],
                         "description": ("A quién va: prospectos (default) o compradoras (un envío para quienes "
                                         "ya compraron; no se saltean ni las que compraron ni las clientas).")},
        },
        "required": ["template_name", "fecha_hora", "lugar"],
        "additionalProperties": False,
    },
}

GET_BULK_SEND = {
    "name": "get_bulk_send",
    "description": (
        "Relee un masivo: su estado (borrador, confirmado, preparando, enviando, terminado o frenado), la "
        "plantilla y la hora, y los conteos de la lista (cuántas personas sirven, cuántas quedaron afuera y por "
        "qué) y del envío por estado. Con el tope por persona prendido y la lista revisada, antes de salir, "
        "person_cap dice cuántas de las que van ya están en el tope (at_cap de checked). page_url es el link "
        "de su página. Nunca trae un teléfono. Solo lee."
    ),
    "parameters": {
        "type": "object",
        "properties": {"send_id": {**_FLOW_ID, "description": "El id del masivo."}},
        "required": ["send_id"],
        "additionalProperties": False,
    },
}

LIST_BULK_SENDS = {
    "name": "list_bulk_sends",
    "description": (
        "Los masivos de la instancia, del más nuevo al más viejo, con su estado y sus conteos. limit de 1 a 50 "
        "(20 por defecto). Nunca trae un teléfono. Solo lee."
    ),
    "parameters": {
        "type": "object",
        "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50}},
        "additionalProperties": False,
    },
}

# 5.4 (agent-global-pause-v1, D4 y D10 del mapa Z1): pausar al agente comercial. Frenar no manda nada.
PAUSAR_AGENTE = {
    "name": "pausar_agente",
    "description": (
        "Pausa al agente comercial: deja de contestar en todas las conversaciones (alcance todas), en las que "
        "tienen una etiqueta de Chatwoot (alcance etiqueta, valor = la etiqueta) o en las de un producto "
        "(alcance producto, valor = la clave del producto). No manda nada a nadie y no toca los flujos, que "
        "tienen su propia pausa en la página. Lo que entre durante la pausa queda en Chatwoot para el equipo. "
        "Solo a pedido de un aprobador: con not_an_approver, quien te habla no lo es. hasta es opcional (con "
        "lugar, entre 5 minutos y 7 días): sin hasta, sigue hasta que alguien la saque. motivo, siempre."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "alcance": {"type": "string", "enum": ["todas", "etiqueta", "producto"]},
            "valor": {"type": "string", "maxLength": 64,
                      "description": "La etiqueta o la clave del producto. Con todas, no va."},
            "hasta": {"type": "string", "maxLength": 40,
                      "description": "Cuándo se levanta sola: AAAA-MM-DDTHH:MM o «hoy 21:00», sin zona. Va con lugar."},
            "lugar": _PLACE,
            "motivo": {"type": "string", "maxLength": 500, "description": "Por qué, en una frase."},
        },
        "required": ["alcance", "motivo"],
        "additionalProperties": False,
    },
}

REANUDAR_AGENTE = {
    "name": "reanudar_agente",
    "description": (
        "Saca una pausa del agente (su pause_id sale de estado_pausa). El agente vuelve a contestar desde el "
        "próximo mensaje de cada persona: lo que entró durante la pausa no se contesta para atrás. Solo a "
        "pedido de un aprobador."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "pause_id": {"type": "string", "format": "uuid"},
            "motivo": {"type": "string", "maxLength": 500},
        },
        "required": ["pause_id"],
        "additionalProperties": False,
    },
}

ESTADO_PAUSA = {
    "name": "estado_pausa",
    "description": (
        "Si el agente está pausado: las pausas vivas (alcance, hasta, quién la pidió y por qué, cuántas "
        "conversaciones quedaron para el equipo), las últimas levantadas y los productos que se pueden pausar "
        "solos. Solo lee. Con agent_pause_not_enabled, la instancia no lo tiene prendido."
    ),
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}


# agent-temporary-instruction-v1 (5.3 de Z1): la instruccion temporal para todas las conversaciones.
_INSTRUCTION_TEXT = {
    "type": "string", "minLength": 1, "maxLength": 600,
    "description": ("Lo que el agente tiene que tener en cuenta en todas las conversaciones, en una o dos frases, "
                    "como lo diría el equipo («Hoy no ofrezcas cupón», «Si preguntan por el vivo, se movió al "
                    "jueves 19 h»). Hasta 600 caracteres. Sin links, teléfonos, mails ni montos de dinero: el "
                    "precio y los links salen del conocimiento."),
}
_INSTRUCTION_UNTIL = {
    "type": "string",
    "description": ("Hasta cuándo vale: AAAA-MM-DDTHH:MM, como lo dijo la persona, sin zona y sin convertir. "
                    "Obligatorio, en el futuro y a lo sumo 7 días desde ahora. Después el agente la deja de usar solo."),
}

PREVIEW_TEMPORARY_INSTRUCTION = {
    "name": "preview_temporary_instruction",
    "description": (
        "Valida una instrucción temporal y muestra cómo la va a leer el agente (con el encabezado fijo del "
        "producto), sin guardar nada. Vuelve con ok, blocks (qué corregir: link, teléfono o mail, monto, la "
        "fecha) y preview. Con temporary_instruction_not_enabled, esta instancia no la tiene prendida."
    ),
    "parameters": {
        "type": "object",
        "properties": {"texto": _INSTRUCTION_TEXT, "hasta": _INSTRUCTION_UNTIL, "lugar": _PLACE},
        "required": ["texto", "hasta", "lugar"],
        "additionalProperties": False,
    },
}

PROPOSE_TEMPORARY_INSTRUCTION = {
    "name": "propose_temporary_instruction",
    "description": (
        "Propone la instrucción temporal. No la publica: el agente no la usa hasta que un aprobador la apruebe en "
        "la página (approval_url, vale 24 horas). Proponer otra reemplaza a la que esperaba el sí. No manda nada a "
        "nadie."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "texto": _INSTRUCTION_TEXT,
            "hasta": _INSTRUCTION_UNTIL,
            "lugar": _PLACE,
            "purpose": {"type": "string", "minLength": 1, "maxLength": 500,
                        "description": "Para qué es, en una línea, como lo pidió la persona. Sin teléfonos ni mails."},
        },
        "required": ["texto", "hasta", "lugar", "purpose"],
        "additionalProperties": False,
    },
}

GET_TEMPORARY_INSTRUCTION = {
    "name": "get_temporary_instruction",
    "description": (
        "Relee una instrucción temporal: su estado (validada, publicada, terminada, retirada, vencida, "
        "descartada), hasta cuándo vale y approval_url (la página para aprobarla o retirarla). Solo lee."
    ),
    "parameters": {
        "type": "object",
        "properties": {"instruction_id": {"type": "string", "format": "uuid"}},
        "required": ["instruction_id"],
        "additionalProperties": False,
    },
}

LIST_TEMPORARY_INSTRUCTIONS = {
    "name": "list_temporary_instructions",
    "description": (
        "Las instrucciones temporales de la instancia, de la más nueva a la más vieja, y cuál está andando "
        "(live_instruction_id). limit de 1 a 50 (10 por defecto). Solo lee. Con temporary_instruction_not_enabled, "
        "esta instancia no la tiene prendida: no la propongas."
    ),
    "parameters": {
        "type": "object",
        "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50}},
        "additionalProperties": False,
    },
}


# 1.3 (contact-export-v1): exportar contactos. El agente pide con filtros; el CSV lo baja un aprobador en la pagina.
EXPORT_CONTACTS = {
    "name": "export_contacts",
    "description": (
        "Pide una lista de contactos de la base en CSV (para el mail, un sorteo, la planilla del asesor) y "
        "devuelve matched_count (cuántas personas cumplen) y page_url: el link de la página donde un aprobador "
        "la baja una sola vez, dentro de los 30 minutos. Mandá el número y page_url tal cual con note: nunca "
        "pegues ni pidas teléfonos, mails o nombres en el chat. Sin filtros salen todas las personas que no "
        "pidieron «No más mensajes» (opted_out_excluded dice cuántas bajas quedaron afuera). Si el pedido no "
        "cierra, reason dice qué campo. Con contact_export_not_enabled, esta instancia no tiene la exportación "
        "prendida. No manda nada a nadie. Para la lista de carritos abandonados o pagos rechazados que hay que ir a "
        "buscar a mano (la del reporte del recuperador), filtros.lista con desde y hasta, sin ningún otro filtro: "
        "list_summary trae los conteos (personas, contactadas, compraron_sin_mensaje, en_espera, para_ir_a_buscar y "
        "por_motivo)."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "filtros": {
                "type": "object",
                "properties": {
                    "etiquetas": {"type": "array", "items": {"type": "string"}, "maxItems": 10,
                                  "description": "Tiene al menos una de estas etiquetas de Chatwoot."},
                    "sin_etiquetas": {"type": "array", "items": {"type": "string"}, "maxItems": 10,
                                      "description": "No tiene ninguna de estas etiquetas."},
                    "compro": {"type": "boolean", "description": "true: compró; false: no compró."},
                    "producto": {"type": "string",
                                 "description": "Un producto de la instancia: acota compro y el formulario."},
                    "formulario_desde": {"type": "string", "description": "Dejó un formulario desde AAAA-MM-DD."},
                    "formulario_hasta": {"type": "string", "description": "Dejó un formulario hasta AAAA-MM-DD."},
                    "paises": {"type": "array", "items": {"type": "string"}, "maxItems": 10,
                               "description": "El país del teléfono, ISO de dos letras (MX, CO)."},
                    "incluir_bajas": {"type": "boolean",
                                      "description": "Solo si la persona lo pide: incluye las bajas."},
                    "etiquetas_dias": {"type": "integer", "minimum": 1, "maximum": 365,
                                       "description": "Días de conversaciones para las etiquetas (90)."},
                    "lista": {"type": "string", "enum": ["carrito_sin_contacto", "pago_rechazado"],
                              "description": "La lista para ir a buscar: carritos abandonados o pagos rechazados "
                                             "a los que el sistema no les escribió, que no compraron después y que "
                                             "no esperan el primer mensaje. Va solo con desde y hasta."},
                    "desde": {"type": "string",
                              "description": "Con lista: desde AAAA-MM-DD (el día entero, en la zona de la "
                                             "instancia) o una hora exacta, AAAA-MM-DDTHH:MM, con lugar. Obligatorio."},
                    "hasta": {"type": "string",
                              "description": "Con lista: hasta AAAA-MM-DD (incluido) o una hora exacta, "
                                             "AAAA-MM-DDTHH:MM, con lugar (no incluida). Sin hasta, hasta ahora."},
                    "lugar": {**_PLACE, "description": "Solo si desde o hasta llevan hora: el lugar de esa hora."},
                },
                "additionalProperties": False,
            },
            "columnas": {
                "type": "array",
                "items": {"type": "string", "enum": ["nombre", "telefono", "email", "etiquetas", "compro",
                                                     "ultimo_formulario", "pais", "baja", "productos", "producto",
                                                     "oferta", "cuando", "motivo", "conversacion"]},
                "description": ("Por defecto nombre, telefono, email, etiquetas, compro y ultimo_formulario. Con "
                                "lista, otras: nombre, telefono, email, producto, oferta, cuando, motivo, baja y "
                                "conversacion (todas por defecto)."),
            },
        },
        "additionalProperties": False,
    },
}

GET_CONTACT_EXPORT = {
    "name": "get_contact_export",
    "description": (
        "Relee un pedido de exportación: su estado (pendiente, bajado o vencido), cuántas personas "
        "coincidían y, si ya se bajó, cuántas filas. page_url solo mientras está pendiente. Nunca trae un "
        "teléfono, un mail ni un nombre. Solo lee."
    ),
    "parameters": {
        "type": "object",
        "properties": {"export_id": {**_FLOW_ID, "description": "El id del pedido."}},
        "required": ["export_id"],
        "additionalProperties": False,
    },
}

# agent-campaign-judge-v1 (4.9, F-163): el control de calidad de una campana validada, pedido desde aca.
JUDGE_CAMPAIGN = {
    "name": "judge_campaign",
    "description": (
        "Pide el control de calidad (el juez) de una campaña validada. Corre en el bridge en segundo plano y "
        "tarda de 6 a 17 minutos: contesta enseguida con status corriendo. Hasta 3 por campaña por día y solo de "
        "09:00 a 21:00 de la instancia (si no, agent_campaign_judge_outside_hours o "
        "agent_campaign_judge_daily_limit). No manda nada a nadie. El resultado se lee con get_campaign_judge. "
        "Con judge_not_enabled lo corre el equipo."
    ),
    "parameters": {
        "type": "object",
        "properties": {"campaign_id": {"type": "string", "format": "uuid"}},
        "required": ["campaign_id"],
        "additionalProperties": False,
    },
}

GET_CAMPAIGN_JUDGE = {
    "name": "get_campaign_judge",
    "description": (
        "La última corrida del control de calidad de una campaña: resultado CORRIENDO, LIMPIO, CON-PREGUNTAS "
        "o ERROR; en result.preguntas lo que frena (hasta 10) y en result.avisos lo que no; cuántas lleva hoy "
        "(runs_today de daily_limit) y si se puede pedir otra ahora (can_start_now). Solo lee."
    ),
    "parameters": {
        "type": "object",
        "properties": {"campaign_id": {"type": "string", "format": "uuid"}},
        "required": ["campaign_id"],
        "additionalProperties": False,
    },
}


TRY_CAMPAIGN_CONVERSATION = {
    "name": "try_campaign_conversation",
    "description": (
        "Prueba una campaña validada conversando: le pasás de 1 a 5 mensajes de un lead inventado (sin teléfonos "
        "ni mails, hasta 300 caracteres cada uno) y el bridge los juega uno por uno contra el agente comercial con "
        "la campaña servida, sin mandarle nada a nadie. Corre en segundo plano (uno o dos minutos): contesta "
        "enseguida con status corriendo. Comparte con judge_campaign el tope de 3 por campaña por día y la franja "
        "de 09:00 a 21:00 de la instancia. La transcripción se lee con get_campaign_conversation. Con "
        "conversation_not_enabled la instancia no lo tiene prendido."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "campaign_id": {"type": "string", "format": "uuid"},
            "mensajes": {"type": "array", "minItems": 1, "maxItems": 5,
                         "items": {"type": "string", "minLength": 1, "maxLength": 300}},
        },
        "required": ["campaign_id", "mensajes"],
        "additionalProperties": False,
    },
}

GET_CAMPAIGN_CONVERSATION = {
    "name": "get_campaign_conversation",
    "description": (
        "La última conversación de ensayo de una campaña: resultado CORRIENDO, LIMPIO (el bridge habría mandado "
        "una respuesta a cada mensaje), CON-PREGUNTAS (en algún mensaje la respuesta no pasaba las reglas del "
        "bridge) o ERROR; en result.turnos cada mensaje con lo que contestó el agente. Si ultima_corrida es juez, "
        "la última corrida fue el control de calidad. Solo lee."
    ),
    "parameters": {
        "type": "object",
        "properties": {"campaign_id": {"type": "string", "format": "uuid"}},
        "required": ["campaign_id"],
        "additionalProperties": False,
    },
}


# live-knowledge-v1 (pieza 5.5): el conocimiento base, por secciones. Ninguna lo publica.
_KNOWLEDGE_CHANGES = {
    "type": "object",
    "minProperties": 1,
    "description": (
        "Las secciones que cambian, enteras, con la misma forma que en get_knowledge: identidad, voz, oferta, "
        "contenido, no_confirmado, promesas_prohibidas, limites_sensibles, faq, pagos, se_puede_decir, o "
        "productos.<clave> en un conocimiento por producto. Cada una reemplaza la sección entera; null saca faq, "
        "pagos o se_puede_decir. Lo que no nombrás queda igual. La cabecera no se toca."
    ),
}

GET_KNOWLEDGE = {
    "name": "get_knowledge",
    "description": (
        "Lee el conocimiento vigente del agente comercial: de dónde sale (el archivo de la instancia o una versión "
        "viva aprobada), qué recibe hoy el agente, y las secciones editables tal cual, para copiarlas y cambiarlas. "
        "Solo lee. Con knowledge_not_enabled esto no está prendido en la instancia: el cambio va por el repo."
    ),
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}

PREVIEW_KNOWLEDGE_CHANGE = {
    "name": "preview_knowledge_change",
    "description": (
        "Valida un cambio del conocimiento contra esta instancia (el mismo cargador del bridge, los precios del "
        "catálogo y los productos) y muestra el diff contra lo vigente, sin guardar. Vuelve con ok, blocks (qué "
        "corregir), warnings y diff."
    ),
    "parameters": {
        "type": "object",
        "properties": {"cambios": _KNOWLEDGE_CHANGES},
        "required": ["cambios"],
        "additionalProperties": False,
    },
}

PROPOSE_KNOWLEDGE_CHANGE = {
    "name": "propose_knowledge_change",
    "description": (
        "Guarda un cambio del conocimiento como versión validada, por 24 horas, y devuelve el link de la página "
        "(approval_url). No la publica: el agente no la usa hasta que un aprobador la apruebe ahí. No se puede "
        "aprobar mientras haya una campaña o un segmento en vigencia."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "cambios": _KNOWLEDGE_CHANGES,
            "purpose": {"type": "string", "minLength": 1, "maxLength": 500,
                        "description": "Qué cambia y por qué, en una línea, como lo pidió la persona. Sin teléfonos ni mails."},
        },
        "required": ["cambios", "purpose"],
        "additionalProperties": False,
    },
}

GET_KNOWLEDGE_CHANGE = {
    "name": "get_knowledge_change",
    "description": (
        "Relee una versión del conocimiento: su estado, el diff, si el agente la está usando (serving) y el link "
        "de la página. Solo lee."
    ),
    "parameters": {
        "type": "object",
        "properties": {"knowledge_id": {"type": "string", "format": "uuid"}},
        "required": ["knowledge_id"],
        "additionalProperties": False,
    },
}

LIST_KNOWLEDGE_CHANGES = {
    "name": "list_knowledge_changes",
    "description": (
        "Las versiones del conocimiento de la instancia y en qué estado están. estado: abiertas (por defecto: "
        "la que está en uso y las que esperan el sí) o todas. Solo lee."
    ),
    "parameters": {
        "type": "object",
        "properties": {"estado": {"type": "string", "enum": ["abiertas", "todas"]}},
        "additionalProperties": False,
    },
}


# instance-offer-additions-v1 (E-684, G1-06 E2): sumar a la instancia una oferta nueva de un producto que ya
# tiene. Precio y moneda los lee el bridge de Hotmart; publicarla es de la pagina.
_OFFER = {
    "type": "object",
    "description": (
        "La oferta: codigo_oferta (el código de Hotmart, de read_hotmart_offers con estado sumable), url (la "
        "página https donde va el link de pago, en un dominio que la instancia ya usa), origen (pauta, organico u "
        "otro) y producto (la clave del producto, solo si no es el principal). No lleva precio ni moneda: los lee "
        "el bridge de Hotmart."
    ),
    "properties": {
        "producto": {"type": "string"},
        "codigo_oferta": {"type": "string"},
        "url": {"type": "string"},
        "origen": {"type": "string", "enum": ["pauta", "organico", "otro"]},
    },
    "required": ["codigo_oferta", "url", "origen"],
    "additionalProperties": False,
}

PROPOSE_OFFER = {
    "name": "propose_offer",
    "description": (
        "Guarda o rehace el borrador de una oferta nueva para la instancia. El bridge relee Hotmart y la revisa: "
        "con blocks no guarda nada (la oferta ya la acepta la instancia, la dejó afuera a propósito, es de otra "
        "moneda o en cuotas, la página no es de un dominio de la instancia o ya la usa otra oferta). warnings no "
        "frenan (otro precio que el del producto: fuera de una campaña con su precio, el agente no lo puede decir). "
        "No la suma: después va validate_offer. Para rehacer, mandá addition_id y revision."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "offer": _OFFER,
            "purpose": {"type": "string", "minLength": 1, "maxLength": 500,
                        "description": "Para qué es, en una línea, como lo pidió la persona. Sin teléfonos ni mails."},
            "addition_id": {"type": "string", "format": "uuid"},
            "revision": {"type": "integer", "minimum": 1},
        },
        "required": ["offer", "purpose"],
        "additionalProperties": False,
    },
}

VALIDATE_OFFER = {
    "name": "validate_offer",
    "description": (
        "Valida el borrador de una oferta: relee Hotmart y la instancia y, sin bloqueos, la deja congelada 24 horas "
        "con el botón «Revisar y aprobar». La suma un aprobador desde la página. Solo valida."
    ),
    "parameters": {
        "type": "object",
        "properties": {"addition_id": {"type": "string", "format": "uuid"},
                       "revision": {"type": "integer", "minimum": 1}},
        "required": ["addition_id", "revision"],
        "additionalProperties": False,
    },
}

GET_OFFER = {
    "name": "get_offer",
    "description": (
        "Relee una oferta propuesta: estado (borrador, validada, publicada, retirada, vencida, descartada), lo "
        "leído de Hotmart, lo que dio la validación y el link de la página. Solo lee."
    ),
    "parameters": {
        "type": "object",
        "properties": {"addition_id": {"type": "string", "format": "uuid"}},
        "required": ["addition_id"],
        "additionalProperties": False,
    },
}

LIST_OFFERS = {
    "name": "list_offers",
    "description": (
        "Las ofertas propuestas o sumadas de la instancia y su estado. estado: abiertas (por defecto) o todas. Solo "
        "lee. Con offers_not_enabled, sumar ofertas no está prendido en esta instancia."
    ),
    "parameters": {
        "type": "object",
        "properties": {"estado": {"type": "string", "enum": ["abiertas", "todas"]}},
        "additionalProperties": False,
    },
}


# template-header-media-v1 (G1-17 E3): el medio del encabezado de una plantilla aprobada. Tipo, peso y codecs los
# mide el bridge al bajar el archivo; aprobarlo es de la pagina.
_TEMPLATE_MEDIA = {
    "type": "object",
    "description": (
        "El medio: plantilla (el nombre exacto, de list_templates, aprobada y con encabezado de imagen o video), "
        "idioma (solo si la plantilla está en más de uno) y url (el link https directo al archivo, subido a los "
        "archivos de GHL con un nombre simple: letras, números y guiones). No lleva tipo, peso ni codecs: los mide "
        "el bridge al bajarlo. Solo archivos públicos: nada con datos de personas. Para una plantilla que todavía "
        "no existe y vas a pedir a Meta con imagen o video: para_crear (IMAGE o VIDEO) e idioma, con el nombre "
        "que va a llevar; después su media_id va en encabezado_medio de propose_template."
    ),
    "properties": {
        "plantilla": {"type": "string"},
        "idioma": {"type": "string"},
        "url": {"type": "string"},
        "para_crear": {"type": "string", "enum": ["IMAGE", "VIDEO"]},
    },
    "required": ["plantilla", "url"],
    "additionalProperties": False,
}

PROPOSE_TEMPLATE_MEDIA = {
    "name": "propose_template_media",
    "description": (
        "Guarda o rehace el borrador del medio (la imagen o el video) del encabezado de una plantilla aprobada. El "
        "bridge baja el archivo y lo revisa: con blocks no guarda nada (la plantilla no existe, no está aprobada, "
        "su encabezado no es de imagen ni video, el manifiesto ya le declara una imagen, el link no es directo o el "
        "archivo no sirve para Meta). warnings no frenan (el archivo es pesado; la plantilla ya tiene un medio "
        "aprobado y este lo reemplaza). No lo aprueba: después va validate_template_media. Para rehacer, mandá "
        "media_id y revision. Aprobado, lo usan los flujos y los masivos de esa plantilla en el acto: avisale eso a la persona."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "media": _TEMPLATE_MEDIA,
            "purpose": {"type": "string", "minLength": 1, "maxLength": 500,
                        "description": "Para qué es, en una línea, como lo pidió la persona. Sin teléfonos ni mails."},
            "media_id": {"type": "string", "format": "uuid"},
            "revision": {"type": "integer", "minimum": 1},
        },
        "required": ["media", "purpose"],
        "additionalProperties": False,
    },
}

VALIDATE_TEMPLATE_MEDIA = {
    "name": "validate_template_media",
    "description": (
        "Valida el borrador de un medio: vuelve a bajar el archivo y a leer la plantilla y, sin bloqueos, lo deja "
        "congelado 24 horas con el botón «Revisar y aprobar». Si el archivo del link cambió desde que se propuso, "
        "bloquea (medio_cambio): hay que proponerlo de nuevo. Lo aprueba un aprobador desde la página. Solo valida."
    ),
    "parameters": {
        "type": "object",
        "properties": {"media_id": {"type": "string", "format": "uuid"},
                       "revision": {"type": "integer", "minimum": 1}},
        "required": ["media_id", "revision"],
        "additionalProperties": False,
    },
}

GET_TEMPLATE_MEDIA = {
    "name": "get_template_media",
    "description": (
        "Relee un medio propuesto: estado (borrador, validada, publicada, retirada, vencida, descartada), lo que "
        "midió el bridge del archivo, la revisión diaria del link (ok o con_problema) y el link de la página. Solo "
        "lee."
    ),
    "parameters": {
        "type": "object",
        "properties": {"media_id": {"type": "string", "format": "uuid"}},
        "required": ["media_id"],
        "additionalProperties": False,
    },
}

LIST_TEMPLATE_MEDIA = {
    "name": "list_template_media",
    "description": (
        "Los medios propuestos o aprobados de la instancia y su estado, qué plantillas ya tienen un medio aprobado "
        "y cuáles tienen la imagen declarada en el manifiesto. estado: abiertas (por defecto) o todas. Solo lee. "
        "Con template_media_not_enabled, el medio por plantilla no está prendido en esta instancia."
    ),
    "parameters": {
        "type": "object",
        "properties": {"estado": {"type": "string", "enum": ["abiertas", "todas"]}},
        "additionalProperties": False,
    },
}
