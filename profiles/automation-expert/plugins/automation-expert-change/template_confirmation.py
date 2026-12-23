"""El sí de la persona antes de mandar una plantilla a Meta (template-request-v1 1.4.0, §8, DAN-269).

Lo comprueba este código, no el modelo. ``remember_turn`` (hook ``pre_llm_call`` de Hermes) guarda por sesión qué
fue lo último que leyó la persona y qué contestó. ``check`` lo compara con el pedido congelado al validar: el
mensaje anterior del asistente tiene que mostrar el texto, la categoría y los botones de **esa** revisión (los datos
que cambian por persona, con cualquier ejemplo), y la respuesta tiene que ser un sí. Si algo cambió después de mostrarlo, el texto ya no coincide y no sale.

``mistyped_link`` compara el link fijo de un botón con los que la persona pegó en la charla: el modelo a veces copia mal
una letra, y ese link queda clavado en la plantilla.

Vive en la memoria del proceso y nunca se escribe en el log: si Hermes se reinicia, se vuelve a preguntar.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from html import unescape
import re
from threading import Lock
import unicodedata
from urllib.parse import urlsplit

MAX_SESSIONS = 200
# Un sí es corto. Uno largo trae otra cosa adentro, y se vuelve a preguntar.
MAX_REPLY = 400
CATEGORY_WORDS = {"UTILITY": "utilidad", "MARKETING": "marketing"}

NOT_SHOWN = "confirmation_text_not_shown"
UNCLEAR = "confirmation_unclear"
WRONG_LINK = "confirmation_link_differs"
PRODUCT_MARK = "[el producto que compró]"
_MARK = re.compile(r"\[[a-z_]{1,40}\]")
_LINK = re.compile(r"https?://[^\s<>|\"«»]+")

_YES = re.compile(
    r"\b(si|sii+|sip|yes|dale|ok|okay|okey|oka|listo|perfecto|excelente|genial|vale|claro|adelante|confirmo|"
    r"confirmad[oa]|aprobad[oa]|aprueb[oa]|de acuerdo|correcto|hazlo|hacelo|esta bien|asi esta|me gusta|va|"
    r"(re)?(manda|envia)(la|lo|sela|selo)?)\b|:\+1:|:thumbsup:|:white_check_mark:|\U0001f44d|\u2705")
# «No hay problema», «no me preocupa» o «después vemos el flujo» no frenan: no son un no ni un cambio.
_HARMLESS = re.compile(
    r"\bno (hay|tengo) (ningun )?(problema|drama|cambios?)\b|\bno mas mensajes\b|\bno pasa nada\b|\bno te preocupes\b|"
    r"\bno (me )?(preocupa|importa|molesta)\b|\bno (lo )?sabia\b|\b(despues|luego) (vemos|seguimos|armamos|hacemos)\b")
_QUESTION = re.compile(r"[^.!?\n]*\?")
_BUT = re.compile(
    r"\b(no|nop|nope|pero|espera|esperame|aguanta|todavia|aun|antes|despues|luego|cambi\w*|modific\w*|correg\w*|corrig\w*|"
    r"agreg\w*|quit\w*|saca\w*|sumale|ponle|ponele|mejor|salvo|excepto)\b")


@dataclass(frozen=True)
class _Turn:
    shown: str
    reply: str
    sender: str
    links: frozenset[str]


_turns: OrderedDict[str, _Turn] = OrderedDict()
_lock = Lock()


def _text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(part["text"] for part in content
                         if isinstance(part, Mapping) and isinstance(part.get("text"), str))
    return ""


def _plain(text: str) -> str:
    """Sin formato de Slack, comillas ni espacios de más, para comparar lo que se lee."""
    text = re.sub(r"[*_`~>«»\"“”]", "", unicodedata.normalize("NFC", text))
    return " ".join(text.split()).casefold()


def _reply_words(text: str) -> str:
    text = unicodedata.normalize("NFD", text.casefold())
    return " ".join("".join(char for char in text if not unicodedata.combining(char)).split())


def _links(text: str) -> set[str]:
    return {link.rstrip(".,;:!?)]'*_") for link in _LINK.findall(unescape(text))}


def remember_turn(**kwargs: object) -> None:
    """pre_llm_call: lo último que leyó la persona y lo que contestó. No agrega nada al pedido del modelo."""
    session = kwargs.get("session_id")
    if not isinstance(session, str) or not session:
        return None
    reply = _text(kwargs.get("user_message"))
    history = kwargs.get("conversation_history")
    shown, links = "", _links(reply)
    for message in reversed(history if isinstance(history, list) else []):
        if not isinstance(message, Mapping):
            continue
        if message.get("role") == "user":
            links |= _links(_text(message.get("content")))
        elif message.get("role") == "assistant" and not shown.strip():
            shown = _text(message.get("content"))
    with _lock:
        _turns[session] = _Turn(shown=shown, reply=reply, sender=str(kwargs.get("sender_id") or ""),
                                links=frozenset(links))
        _turns.move_to_end(session)
        while len(_turns) > MAX_SESSIONS:
            _turns.popitem(last=False)
    return None


def _turn(session: object) -> _Turn | None:
    with _lock:
        return _turns.get(session) if isinstance(session, str) else None


def mistyped_link(session: object, buttons: object) -> dict[str, str] | None:
    """El link fijo que no es ninguno de los que pegó la persona, con el suyo del mismo sitio. None si no hay con qué."""
    turn = _turn(session)
    for button in buttons if turn is not None and isinstance(buttons, list) else []:
        link = (button.get("url") or button.get("link")) if isinstance(button, Mapping) else None
        if not isinstance(link, str) or button.get("tipo") != "url_fija" or link in turn.links:
            continue
        site = urlsplit(link).netloc.lower()
        for said in sorted(turn.links):
            if urlsplit(said).netloc.lower() == site and said.rstrip("/") != link.rstrip("/"):
                return {"guardado": link, "de_la_persona": said}
    return None


def _shows(shown: str, body: str) -> bool:
    """Si lo que leyó trae ese texto, con cualquier ejemplo en los datos que cambian por persona."""
    pieces = _plain(_MARK.sub("\x00", body)).split("\x00")
    return re.search(".{1,120}?".join(re.escape(piece) for piece in pieces), shown) is not None


def _parts(bubble: Mapping[str, object]) -> list[str] | None:
    """Lo que la persona tiene que haber leído, o None si el pedido no trae su vista previa."""
    body, category = bubble.get("cuerpo"), CATEGORY_WORDS.get(str(bubble.get("categoria")))
    if not isinstance(body, str) or not body.strip() or category is None:
        return None
    parts = [body, category]
    parts += [str(bubble[key]) for key in ("encabezado", "pie") if bubble.get(key)]
    buttons = bubble.get("botones")
    for button in buttons if isinstance(buttons, list) else []:
        parts.append(str(button.get("texto")))
        if button.get("tipo") == "url_fija":
            parts.append(str(button.get("link")))
    return parts


def _with_examples(line: str, bubble: Mapping[str, object]) -> str:
    """Los datos con el ejemplo del pedido, salvo el producto: el del pedido es siempre el principal de la cuenta."""
    marked, example = str(bubble.get("cuerpo")), str(bubble.get("cuerpo_con_ejemplo"))
    names = _MARK.findall(marked)
    found = re.fullmatch("(.+?)".join(re.escape(piece) for piece in _MARK.split(marked)), example, re.DOTALL)
    values = dict(zip(names, found.groups(), strict=True)) if found is not None else {}
    values["[producto]"] = PRODUCT_MARK
    return _MARK.sub(lambda match: values.get(match.group(0), match.group(0)), line)


def render(bubble: Mapping[str, object]) -> str | None:
    """El mensaje que la persona confirma, armado con lo congelado. El asistente lo copia tal cual."""
    if _parts(bubble) is None:
        return None
    lines = [str(bubble[key]) for key in ("encabezado", "cuerpo", "pie") if bubble.get(key)]
    lines = [_with_examples(line, bubble) for line in lines]
    quoted = "\n".join(f"> {line}".rstrip() for line in "\n\n".join(lines).split("\n"))
    buttons = bubble.get("botones")
    named = [f"«{button.get('texto')}»" + (f" ({button.get('link')})" if button.get("link") else "")
             for button in (buttons if isinstance(buttons, list) else [])]
    with_buttons = f"Con {'los botones' if len(named) > 1 else 'el botón'} " + ", ".join(named) if named else "Sin botones"
    if PRODUCT_MARK in quoted:
        with_buttons = f"Donde dice {PRODUCT_MARK} va el nombre de su producto, sin corchetes. {with_buttons}"
    return (f"{quoted}\n\n{with_buttons}. Va como mensaje de {CATEGORY_WORDS[str(bubble['categoria'])]}.\n\n"
            "¿La mando a Meta así?")


def check(session: object, sender: str, bubble: Mapping[str, object]) -> str | None:
    """None si la persona leyó este pedido y dijo que sí; si no, por qué no."""
    parts = _parts(bubble)
    turn = _turn(session)
    if parts is None or turn is None or turn.sender != sender:
        return NOT_SHOWN
    shown = _plain(turn.shown)
    if any(not _shows(shown, part) for part in parts):
        return NOT_SHOWN
    if mistyped_link(session, bubble.get("botones")) is not None:
        return WRONG_LINK
    reply = _HARMLESS.sub("", _reply_words(turn.reply))
    if len(turn.reply) > MAX_REPLY or not _YES.search(_QUESTION.sub("", reply)) or _BUT.search(reply):
        return UNCLEAR
    return None
