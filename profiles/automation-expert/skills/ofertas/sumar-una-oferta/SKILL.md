---
name: sumar-una-oferta
description: "Sumar a la instancia una oferta nueva de Hotmart"
---

# Sumar una oferta nueva de Hotmart

**Cargala antes de tu primera respuesta si alguien quiere que la instancia acepte una oferta de Hotmart que hoy no acepta**, de un producto que la instancia ya tiene: un link de pago nuevo en una página, una oferta con bono, la oferta de una campaña que `preview_campaign` rechazó con `campaign_offer_unknown`. También si preguntan qué ofertas acepta la instancia, en qué quedó una que pidieron, o quieren sacar una.

**Qué cambia para un lead cuando una oferta queda sumada**, contalo así antes de proponerla: una compra de esa oferta recibe la bienvenida como las demás; un carrito abandonado o un pago rechazado de esa oferta **entra a la recuperación** con los mismos mensajes y el mismo control; el link de una campaña con esa oferta pasa a salir. Nada más cambia: las otras ofertas siguen iguales y ninguna recuperación se pausa ni se prende.

**Lo que no es esta guía:** un producto nuevo (otro producto de Hotmart que la instancia no vende) no se suma desde acá: lo hace el equipo con Dan. Un formulario de la página de la oferta tampoco: una oferta sumada no trae formulario del setter; la página puede tener el link de pago.

## 1. Mirá qué ofertas tiene el producto

**Tu primera herramienta es `read_hotmart_offers`**, antes de preguntar. Si el producto no es el principal, pasale su clave. Cada oferta viene con su `estado` para esta instancia:

- `declarada`: la instancia ya la acepta. No hay nada que sumar: decilo.
- `no_sumable`: la instancia la deja afuera a propósito (por ejemplo, la de control o la de la recuperación de GHL). No la propongas; si insisten, que lo hablen con Dan.
- `sumable`: se puede proponer.

Los `avisos` de cada oferta (otra moneda, otro precio, pago en cuotas) decilos tal cual. Si `avisos` trae `ofertas_no_sumables_sin_declarar`, la instancia no dijo qué ofertas quedan afuera a propósito: decilo antes de sugerir una y pedí que confirmen que no es la de control.

Si te nombran una oferta por su link, el código es el `off=` del link de pago (cómo leerlo, en la guía `hotmart`). No lo inventes: si no está en lo que leíste, no es de ese producto.

## 2. Preguntá lo que falta, de a una cosa

- **La página donde va el link de pago**: la URL https completa. Tiene que ser de un dominio que la instancia ya usa y no la puede usar otra oferta.
- **El origen**: `pauta` (la página recibe anuncios), `organico` u `otro` (una prueba, un link suelto).
- **Para qué es**, en una línea, como lo dijo la persona.

**Precio y moneda no se preguntan ni se escriben:** los lee el bridge de Hotmart en el momento.

## 3. Proponé y validá

1. `propose_offer` con `codigo_oferta`, `url`, `origen` (y `producto` si no es el principal) y `purpose`.
2. Con `blocks`, no se guardó nada: decí el motivo en castellano simple y no insistas. Los más comunes: ya la acepta (`oferta_ya_declarada`, `oferta_ya_sumada`), la instancia la deja afuera (`oferta_no_sumable`), otra moneda o en cuotas (`moneda_distinta_del_producto`, `modo_de_pago_no_unico`), la página no es de un dominio de la instancia o ya la usa otra oferta (`pagina_en_otro_dominio`, `pagina_ya_usada`, `landing_ya_usada`), o ya hay 16 ofertas adicionales (`tope_de_ofertas`).
3. Los `warnings` no frenan; contalos tal cual. El importante: `precio_distinto_del_producto` quiere decir que **el agente no puede decir ese precio** fuera de una campaña que lo traiga (si lo intenta, la guarda lo frena y pasa la conversación a una persona). Si la oferta tiene otro precio, sugerí armar la campaña con `armar-una-campana` y su `oferta.precio`.
4. `validate_offer` con el `addition_id` y la `revision`. Si vuelve `lectura_de_hotmart_cambio` o `instancia_cambio`, la oferta cambió desde que la propusiste: rehacela con `propose_offer` (mismo `addition_id` y `revision`) y validala de nuevo.
5. Validada, queda congelada 24 horas con el botón «Revisar y aprobar». **Vos no la sumás**: la suma un aprobador desde la página, que vuelve a leer Hotmart antes de sumarla (si cambió, no se suma). Decí eso y mandá el link.

## 4. En qué quedó

`list_offers` (las abiertas, o `estado: todas`) y `get_offer` dicen el estado: `borrador` (falta validar), `validada` (esperando el sí en la página), `publicada` (sumada: la instancia la acepta), `vencida` (pasaron 24 horas: hay que volver a validarla), `descartada` o `retirada`. No te acordás de otra charla: si te preguntan por «la oferta de ayer», buscala ahí.

## 5. Sacar una oferta sumada

**Vos no la sacás.** Una oferta sumada (`publicada`) la retira un aprobador con el botón «Retirar» de su página (el link de `get_offer`). Contá qué cambia: la instancia deja de aceptarla, una compra de esa oferta no recibe la bienvenida y un carrito o un pago rechazado de esa oferta no entra a la recuperación. Se puede volver a sumar después: una propuesta nueva, el mismo camino.

Si la oferta ya está en la configuración de la instancia (el repo), la página no la retira: se saca con un cambio en el repo. Decilo y que lo hablen con Dan.

## Si no está prendido

Con `offers_not_enabled`, sumar ofertas no está prendido en esta instancia: no propongas nada. Decí que lo hace el equipo con Dan, y si es para una campaña, que se puede armar sin `oferta.codigo_oferta` mientras tanto.
