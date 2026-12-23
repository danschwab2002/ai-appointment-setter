"""Las condiciones de un flujo nuevo que la persona tiene que leer antes del sí, armadas desde su definición.

El resumen lo escribe el modelo y en una charla real omitió que el mensaje sale una sola vez y que vence. Acá se
arman las dos líneas (en tercera persona: sirven con cualquier trato) y se comprueba que la persona las haya leído.

``must_block`` frena el guardado como mucho un turno: si la persona leyó las condiciones antes (hubo una pregunta en
el medio) o el modelo las dijo con otras palabras, el pedido siguiente pasa. Nunca deja a nadie trabado.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
import re
from threading import Lock
import unicodedata

NOT_SHOWN = "summary_conditions_not_shown"
MAX_BLOCKS = 500

# (sesión, condiciones) -> el turno en el que se frenó.
_blocked: OrderedDict[tuple[str, str], object] = OrderedDict()
_lock = Lock()

_DURATION = re.compile(r"(0|[1-9][0-9]{0,4})(m|h|d)")
_MINUTES = {"m": 1, "h": 60, "d": 1440}


def _steps(steps: object) -> list[Mapping]:
    found: list[Mapping] = []
    for step in steps if isinstance(steps, list) else []:
        if isinstance(step, Mapping):
            found.append(step)
            found += _steps(step.get("entonces")) + _steps(step.get("si_no"))
    return found


def _minutes(value: object) -> int | None:
    match = _DURATION.fullmatch(value) if isinstance(value, str) else None
    return int(match[1]) * _MINUTES[match[2]] if match else None


def _words(minutes: int) -> str:
    if minutes % 1440 == 0 and minutes > 1440:
        return f"{minutes // 1440} días"
    if minutes % 60 == 0:
        return "1 hora" if minutes == 60 else f"{minutes // 60} horas"
    return f"{minutes} minutos"


def _defaults(trigger: object) -> tuple[str, str, str | None]:
    """La repetición y el vencimiento que completa el bridge en un flujo nuevo (flow_definition._Defaults)."""
    trigger = trigger if isinstance(trigger, Mapping) else {}
    if "silencio" in trigger:
        return "conversacion", "nunca", None
    if "evento" in trigger:
        return ("persona", "nunca", "1d") if trigger["evento"] == "compra" else ("persona_y_oferta", "0m", "1d")
    return "persona", "7d", "1d" if "palabra_clave" in trigger else None


def _lines(definition: Mapping) -> list[tuple[str, tuple[str, ...]]]:
    """Cada condición: la línea lista para mostrar y lo que tiene que aparecer en lo que leyó la persona."""
    sends = sum("plantilla" in step for step in _steps(definition.get("pasos")))
    if not sends:
        return []
    unit, again, expires = _defaults(definition.get("dispara"))
    caps = definition.get("topes")
    repeat = caps.get("repeticion") if isinstance(caps, Mapping) else None
    if isinstance(repeat, Mapping):
        unit = repeat.get("una_por", unit)
        again = repeat.get("otra_despues_de", again)
    subject = "El mensaje sale" if sends == 1 else "La secuencia arranca"
    per = {"persona": "por persona", "persona_y_oferta": "por persona y oferta",
           "conversacion": "por conversación"}.get(str(unit), "por persona")
    wait = _minutes(again)
    if again == "nunca":
        line = f"{subject} una sola vez {per}: no se repite."
        need = (rf"una (sola )?vez {_plain(per)}",)
    elif not wait:
        line = f"{subject} cada vez que a la persona le vuelve a pasar: se repite."
        need = (r"cada vez que|(?<!no )se repite|vuelve a (salir|pasar)",)
    else:
        line = f"{subject} como mucho una vez {per} cada {_words(wait)}."
        need = (rf"cada {_plain(_words(wait))}",)
    out = [(line, need)]
    ends = definition.get("termina")
    deadline = _minutes(ends.get("vence", expires) if isinstance(ends, Mapping) else expires)
    if deadline:
        span = _words(deadline)
        line = (f"Si no sale en {span}, ya no se envía." if sends == 1
                else f"Lo que no haya salido {span} después del primer disparo ya no se envía.")
        need = (_plain(span), r"no (se )?(le )?(envia|manda|sale|llega)")
        out.append((line, need))
    return out


def for_items(items: object) -> list[tuple[str, tuple[str, ...]]]:
    """Las condiciones de los flujos nuevos de la propuesta. Una versión no cambia la repetición: no se piden."""
    found: list[tuple[str, tuple[str, ...]]] = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, Mapping) and item.get("tipo") == "nuevo" and isinstance(item.get("definicion"), Mapping):
            found += [line for line in _lines(item["definicion"]) if line not in found]
    return found


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFD", re.sub(r"[*_`~>«»\"“”]", "", text).casefold())
    return " ".join("".join(char for char in text if not unicodedata.combining(char)).split())


def missing(shown: str, conditions: list[tuple[str, tuple[str, ...]]]) -> bool:
    text = _plain(shown)
    return any(not re.search(pattern, text) for _, need in conditions for pattern in need)


def text(conditions: list[tuple[str, tuple[str, ...]]]) -> str:
    return "\n".join(f"• {line}" for line, _ in conditions)


def must_block(session: object, turn: object, shown: str, conditions: list[tuple[str, tuple[str, ...]]]) -> bool:
    """Si hay que frenar este pedido. ``turn`` es el turno registrado: otro objeto en cada mensaje de la persona."""
    if not conditions or not missing(shown, conditions):
        return False
    key = (str(session), text(conditions))
    with _lock:
        first = _blocked.setdefault(key, turn)
        while len(_blocked) > MAX_BLOCKS:
            _blocked.popitem(last=False)
    # En el mismo turno la persona todavía no contestó: sigue frenado.
    return first is turn
