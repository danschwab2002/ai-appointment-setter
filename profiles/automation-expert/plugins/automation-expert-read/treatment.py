"""El trato de la respuesta: a quien no escribe de vos no le llega voseo.

Las guías y el SOUL están escritos de vos y el modelo lo copia aunque se le diga que no. ``remember_treatment``
(hook ``pre_llm_call``) mira si la persona vosea en la charla; si no, ``without_voseo`` (hook
``transform_llm_output``) pasa a tuteo las formas de una lista cerrada. No toca citas, código, links ni plantillas.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Mapping
import re
from threading import Lock

MAX_SESSIONS = 200

_PERSON_VOSEO = re.compile(
    r"\b(vos|sos|tenés|tenes|podés|podes|querés|queres|sabés|hacés|decís|necesitás|armás|mirá|fijate|pasame|"
    r"decime|contame|che)\b", re.IGNORECASE)

# Una lista y no una regla por terminación: «estarás», «podrás» o «elegí» (yo) no son voseo.
_FORMS = dict(pair.split(":") for pair in """
sos:eres tenés:tienes podés:puedes querés:quieres sabés:sabes hacés:haces ponés:pones decís:dices venís:vienes
preferís:prefieres escribís:escribes seguís:sigues pedís:pides elegís:eliges abrís:abres subís:subes
necesitás:necesitas confirmás:confirmas mandás:mandas pensás:piensas esperás:esperas contás:cuentas
mostrás:muestras probás:pruebas cerrás:cierras armás:armas usás:usas llamás:llamas revisás:revisas
cambiás:cambias dejás:dejas avisás:avisas cargás:cargas copiás:copias pasás:pasas buscás:buscas agregás:agregas
sacás:sacas publicás:publicas aprobás:apruebas guardás:guardas tocás:tocas lanzás:lanzas empezás:empiezas
entendés:entiendes conocés:conoces vendés:vendes leés:lees creés:crees volvés:vuelves tildás:marcas
pasame:pásame decime:dime contame:cuéntame mandame:mándame avisame:avísame escribime:escríbeme escribinme:escríbeme
mostrame:muéstrame confirmame:confírmame fijate:fíjate revisalo:revísalo abrilo:ábrelo probalo:pruébalo
mirá:mira contá:cuenta avisá:avisa pasá:pasa mandá:manda confirmá:confirma revisá:revisa esperá:espera usá:usa
tené:ten poné:pon hacé:haz andá:ve abrí:abre entrá:entra probá:prueba dejá:deja armá:arma cargá:carga
copiá:copia agregá:agrega pensá:piensa sumá:suma sacá:saca cambiá:cambia decí:di
""".split())

_PRONOUNS = (("con vos", "contigo"), ("a vos", "a ti"), ("para vos", "para ti"), ("de vos", "de ti"),
             ("por vos", "por ti"), ("en vos", "en ti"), ("vos", "tú"))
_WORD = re.compile(r"\b(" + "|".join([p for p, _ in _PRONOUNS] + sorted(_FORMS, key=len, reverse=True)) + r")\b",
                   re.IGNORECASE)
_TABLE = {**_FORMS, **dict(_PRONOUNS)}
# Lo que no se reescribe: código, links, citas entre comillas y los datos de una plantilla.
_KEEP = re.compile(r"(```.*?```|`[^`\n]*`|https?://\S+|«[^»]*»|\"[^\"\n]*\"|“[^”]*”|\{\{[^}]*\}\})", re.DOTALL)

_voseo: OrderedDict[str, bool] = OrderedDict()
_lock = Lock()


def _own_words(content: object) -> str:
    if isinstance(content, list):
        content = "\n".join(p["text"] for p in content if isinstance(p, Mapping) and isinstance(p.get("text"), str))
    if not isinstance(content, str):
        return ""
    return _KEEP.sub(" ", "\n".join(line for line in content.split("\n") if not line.lstrip().startswith(">")))


def remember_treatment(**kwargs: object) -> None:
    session = kwargs.get("session_id")
    if not isinstance(session, str) or not session:
        return
    history = kwargs.get("conversation_history")
    said = [_own_words(m.get("content")) for m in (history if isinstance(history, list) else [])
            if isinstance(m, Mapping) and m.get("role") == "user"]
    said.append(_own_words(kwargs.get("user_message")))
    with _lock:
        _voseo[session] = any(_PERSON_VOSEO.search(text) for text in said)
        _voseo.move_to_end(session)
        while len(_voseo) > MAX_SESSIONS:
            _voseo.popitem(last=False)


def _replace(match: re.Match) -> str:
    found = match.group(0)
    new = _TABLE[found.lower()]
    return new[0].upper() + new[1:] if found[0].isupper() else new


def to_tuteo(text: str) -> str:
    """Las líneas citadas (una plantilla como la ve la persona) quedan como están."""
    parts = _KEEP.split(text)
    for index in range(0, len(parts), 2):
        lines = parts[index].split("\n")
        starts_line = index == 0 or parts[index - 1].endswith("\n")
        for number, line in enumerate(lines):
            if line.lstrip().startswith(">") and (number or starts_line):
                continue
            lines[number] = _WORD.sub(_replace, line)
        parts[index] = "\n".join(lines)
    return "".join(parts)


def without_voseo(**kwargs: object) -> str | None:
    """transform_llm_output: None si no hay nada que cambiar o si no se sabe cómo escribe la persona."""
    session, said = kwargs.get("session_id"), kwargs.get("response_text")
    with _lock:
        voseo = _voseo.get(session) if isinstance(session, str) else None
    if voseo is not False or not isinstance(said, str):
        return None
    changed = to_tuteo(said)
    return changed if changed != said else None
