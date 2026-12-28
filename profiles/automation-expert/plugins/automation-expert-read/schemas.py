"""Los esquemas de las herramientas de lectura del Automation Expert (automation-expert-read-v1)."""

LIST_FLOWS = {
    "name": "list_flows",
    "description": (
        "Lista los flujos de la instancia (primer contacto, carrito, pago fallido, "
        "ficha de pago, reactivación y cupón, más los flujos nativos del motor, como la "
        "bienvenida, con native: true, su estado (cohort = solo la cohorte de prueba) y su "
        "cohorte) con su versión, si están prendidos, sus topes, lo que pasó en los últimos "
        "7 días y, para los flujos del motor, sus ventas (`sales`: compras después de un "
        "envío aceptado, con la regla en `sales.rule`), más lo que corre en código y los "
        "eventos que no disparan nada. `business_flows` dice, por flujo de negocio, quién lo "
        "ejecuta hoy (`executor`: legado, nativo, nativo_en_cohorte, los dos, motor_v1 o "
        "nadie), por qué scope sigue el legado y qué nativos lo hacen, con un `summary` para "
        "contarlo. Un flujo del legado con ruta del motor v1 trae `engine_v1`: su ruta, sus "
        "divergencias y sus rechazos. `client_ok` es el permiso de WhatsApp de la aliada "
        "declarado para la instancia ({quien, medio, fecha}, la forma de ok_del_cliente), o "
        "null si no está declarado. `products` son los productos de la instancia, cada uno con su "
        "ID de Hotmart (`hotmart_product_id`) y su `product_ref`, que es el `producto` de una "
        "propuesta: ahí se reconoce el ID que da la persona. `whatsapp_permission_without_form` de cada "
        "producto dice qué ofertas dan el permiso de WhatsApp en el pago, sin formulario (guía `hotmart`). `shared.native_person_cap` es el tope por persona de los "
        "flujos nuevos y del masivo (prendido o no, cuántos mensajes en cuántas horas, qué "
        "cuenta y qué pasa al llegar); `shared.legacy_person_cap` es el del sistema anterior, "
        "otro tope. Con flow_key devuelve uno solo. Solo lee."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "flow_key": {
                "type": "string",
                "pattern": "^[a-z][a-z0-9_]{1,39}$",
                "description": "La clave de un flujo (precheckout, carrito, pago_fallido, ficha, reactivacion, descuento o la de un flujo nativo), para pedir solo ese.",
            }
        },
        "additionalProperties": False,
    },
}

DRAW_FLOW = {
    "name": "draw_flow",
    "description": (
        "Dibuja los flujos de la instancia como en un editor (disparador, esperas, "
        "plantillas, fin), en un HTML que se adjunta en Slack y se le puede pasar al equipo. "
        "Con flow_key dibuja solo ese flujo; sin flow_key, todos. Devuelve `media`: copiá esa línea MEDIA:... tal cual, sola, al "
        "final de tu respuesta, y Slack adjunta el archivo. El dibujo sale de la misma "
        "lectura que list_flows: decí también los huecos que trae (`gaps`). Solo lee."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "flow_key": {
                "type": "string",
                "pattern": "^[a-z][a-z0-9_]{1,39}$",
                "description": "El flujo que se dibuja. Sin este dato salen todos.",
            }
        },
        "additionalProperties": False,
    },
}

LEAD_HISTORY = {
    "name": "lead_history",
    "description": (
        "Cuenta qué le pasó o le va a pasar a un lead y por qué: formulario, eventos de "
        "Hotmart, flujos, plantillas, entrega de Meta, respuestas, derivaciones y "
        "compra. Se pide con UNA llave: el número de conversación de Chatwoot, el link "
        "de pago pegado, o el nombre (si hay varios, devuelve candidatos para "
        "preguntar). Nunca se busca por teléfono ni por mail. Con lead_ref se pide la "
        "historia de un candidato ya elegido. Solo lee."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "conversation": {
                "type": "integer",
                "minimum": 1,
                "maximum": 999999,
                "description": "El número de conversación de Chatwoot (el de la URL).",
            },
            "link": {
                "type": "string",
                "description": "El link de pago que se le mandó. Del link sale solo el identificador de la emisión.",
            },
            "name": {
                "type": "string",
                "minLength": 3,
                "maxLength": 80,
                "description": "El nombre de la persona, o el principio de su primer nombre.",
            },
            "lead_ref": {
                "type": "string",
                "format": "uuid",
                "description": "El lead_ref de un candidato devuelto por una búsqueda anterior.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 100,
                "default": 50,
                "description": "Cuántos momentos traer por página.",
            },
            "cursor": {
                "type": "string",
                "description": "El next_cursor de la página anterior.",
            },
        },
        "additionalProperties": False,
    },
}

READ_LIBRARY = {
    "name": "read_library",
    "description": "Nombre viejo de skill_view, solo para charlas anteriores: usá skill_view.",
    "parameters": {
        "type": "object",
        "properties": {"tema": {"type": "string", "description": "El nombre de la guía."}},
        "additionalProperties": False,
    },
}

SKILL_VIEW = {
    "name": "skill_view",
    "description": (
        "Carga una de las guías de la lista de skills del sistema, por su nombre: cómo crear, cambiar "
        "o pasar un flujo, y qué hay que saber de Hotmart, los formularios de GHL, Chatwoot y WhatsApp. "
        "No trae nada de la instancia ni de una persona. Solo lee: las guías no se crean ni se corrigen."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "El nombre de la guía, como figura en la lista de skills."},
        },
        "required": ["name"],
        "additionalProperties": False,
    },
}

RESULTS_SUMMARY = {
    "name": "results_summary",
    "description": (
        "Cómo venimos: las ventas recuperadas (por un link nuestro y atribuibles por el caso o "
        "por la persona), la comisión del productor en USD, los mensajes de los flujos aceptados, "
        "las compras aprobadas de todo origen y el costo de Meta de una ventana en días de la "
        "instancia, comparados con los mismos días justo antes (cortados a la misma hora si hoy "
        "va parcial). Trae `lineas`, el resumen ya escrito: decilo con esas palabras y no hagas "
        "cuentas. `por_flujo` dice qué flujo vendió. Nombrá los `gaps` tal cual: lo que la "
        "instancia no mide (las conversaciones, el costo del modelo, a veces el costo de Meta). "
        "Sin dias ni desde, los últimos 7 días. Solo lee."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "dias": {"type": "integer", "minimum": 1, "maximum": 90,
                     "description": "Los últimos N días, hoy incluido. No va junto con desde."},
            "desde": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
                      "description": "El primer día (AAAA-MM-DD), en la zona de la instancia."},
            "hasta": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
                      "description": "El último día (AAAA-MM-DD), incluido. Sin este dato, hoy."},
        },
        "additionalProperties": False,
    },
}

READ_HOTMART_OFFERS = {
    "name": "read_hotmart_offers",
    "description": (
        "Las ofertas que tiene el producto en Hotmart, leídas en el momento: código, nombre, precio, "
        "moneda, modo de pago y si es la principal en Hotmart. Cada una trae su `estado` para esta "
        "instancia: `declarada` (ya la acepta el setter), `no_sumable` (la instancia la deja afuera a "
        "propósito: no la propongas) o `sumable`. Los `avisos` de una oferta (otra moneda, otro "
        "precio, pago en cuotas) decilos tal cual. Si `avisos` trae `ofertas_no_sumables_sin_declarar`, "
        "la instancia no dijo qué ofertas quedan afuera: decilo antes de sugerir una. Sin producto, el "
        "principal. Solo lee: no suma ninguna oferta."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "producto": {"type": "string", "pattern": "^[a-z0-9][a-z0-9-]{0,127}$",
                         "description": "La clave del producto en la instancia. Sin este dato, el principal."},
        },
        "additionalProperties": False,
    },
}
