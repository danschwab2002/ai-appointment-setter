# Teléfono del comprador de Hotmart: código de país repetido (v1)

Hotmart a veces manda `data.buyer.phone` o `data.buyer.checkout_phone` con el código de país dos veces (`+1 1 202 555 0143`). El recuperador lo tomaba como otro número y la persona no recibía nada.

## Regla

`fix_repeated_country_code` (`src/bridge/hotmart.py`) corre en `POST /webhooks/hotmart`, antes de clasificar, guardar o procesar el evento.

- Corrige solo cuando el código repetido deja un largo que ese país no tiene. Un número válido no cambia.
- Países: +1, 34, 51, 52, 54, 56, 57, 58, 502 a 507, 591, 593, 595 y 598.
- El valor que mandó Hotmart queda en `<campo>_original` dentro del mismo payload.
- No pide que el mail coincida: el número original no existe en ningún país.

Se corrige en la entrada porque la base vuelve a leer el teléfono del payload guardado en muchos lugares.

## Fuera de alcance

- El `0` de más después del código (Europa, Venezuela).
- Los eventos ya guardados y los contactos ya creados con el número repetido: no se reparan.
