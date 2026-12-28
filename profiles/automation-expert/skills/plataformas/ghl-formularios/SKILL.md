---
name: ghl-formularios
description: "Formularios de GHL: cómo llegan, permiso de WhatsApp, mail"
---

# Los formularios de GHL

Cargala cuando preguntan cómo llega el formulario de la landing, qué permiso da o por qué no se atan una persona y su compra. Por ejemplo: «¿cómo llega el formulario?», «¿por qué no le escribió a alguien que dejó sus datos?».

**Cómo llega.** Cuando alguien envía un formulario de la landing, un workflow de GHL con el disparador *Form submitted* y la acción *Webhook* le manda un POST al bridge, a `POST /webhooks/adapters/ghl/lead-precheckout` (`src/bridge/app.py`, `GHL_PRECHECKOUT_ADAPTER_PATH`). El adaptador lo traduce al evento canónico `lead.precheckout` (la intención) y lo admite por el mismo camino que un formulario de landing. Contrato: `docs/contracts/ghl-precheckout-adapter-v1.md`.

**El permiso de WhatsApp.** Solo entran los formularios listados en la configuración del adaptador, y cada envío sale con permiso de WhatsApp: listar un formulario afirma que muestra la aclaración del consentimiento. Es el permiso `formulario` de los flujos: sin permiso de esa persona, un flujo con `permiso: formulario` no le escribe. En el carrito y el pago rechazado el formulario no es la única forma: también vale el aviso de la página de pago. Antes de decir que falta un formulario, mirá la guía `hotmart` («De dónde sale el permiso»).

**El mail.** GHL manda el mail del contacto de GHL (`contact.email`), no lo que la persona tipeó en ese envío. Si el teléfono y el mail quedaron en dos contactos distintos de GHL, la intención puede no atarse a la compra.

**Qué dispara.** La intención es el disparador `intencion` del primer contacto. El carrito y el pago rechazado la usan como permiso si no hay un aviso en la página de pago que lo dé.

**El token.** GHL no firma el pedido: lo autentica un token propio del adaptador. Un pedido sin el token se rechaza sin decir por qué.
