"""Las horas las convierte este código, nunca el modelo (automation-expert-local-times-v1, DAN-278).

En una charla real el modelo dijo que las 16:00 de Argentina eran las 21:00, las 19:00 y las 18:00 de Colombia, y guardó
el envío a las 19:00 de Argentina mientras decía 16:00. Acá:

- ``resolve`` lee la hora como la dijo la persona («2026-12-23T16:00» y «Argentina») y arma el instante. Una hora que ya viene
  con zona se rechaza: esa cuenta la hizo el modelo.
- ``describe`` escribe ese instante en cada país. El modelo copia ese texto.
- ``unseen`` compara lo que se va a guardar con lo que leyó la persona. Si no lo leyó, no se guarda.
- ``correct`` revisa las equivalencias que escribió el modelo («16:00 de Argentina (21:00 de Colombia)») y arregla la errada.
- ``annotate`` suma a la respuesta de cada herramienta sus horas ya escritas en cada país.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
import json
import re
from threading import Lock
import unicodedata
from zoneinfo import ZoneInfo, available_timezones

from . import template_confirmation
from .template_confirmation import _text as message_text

WITH_ZONE = "hora_con_zona"
INVALID = "hora_invalida"
NO_PLACE = "falta_el_lugar"
UNKNOWN_PLACE = "lugar_desconocido"
MANY_ZONES = "lugar_con_varias_zonas"
NOT_SHOWN = "hora_no_mostrada"
SAVED_DIFFERENT = "hora_guardada_distinta"

NOTES = {
    WITH_ZONE: "Mandá la hora como la dijo la persona, sin zona, sin Z y sin convertirla (2026-12-23T16:00), y en lugar, el "
               "país o la ciudad que nombró. La conversión la hace el sistema.",
    INVALID: "La hora va como AAAA-MM-DDTHH:MM, «hoy HH:MM» o «mañana HH:MM». No se guardó nada.",
    NO_PLACE: "Falta lugar: el país o la ciudad de esa hora, como lo dijo la persona. Si no lo dijo, preguntáselo.",
    UNKNOWN_PLACE: "No reconozco ese lugar. Mandá el país, una ciudad grande o la zona IANA (America/Bogota).",
    MANY_ZONES: "Ese país tiene varias horas. Preguntale a la persona de qué ciudad y mandá la ciudad.",
    NOT_SHOWN: "No se guardó nada: lo último que leyó la persona no dice esta hora. Fijate que sea la que pidió. Si lo es, "
               "copiá texto tal cual en tu respuesta, pedí el sí y guardá recién con su respuesta. Si no, corregila.",
    SAVED_DIFFERENT: "El sistema guardó otra hora que la pedida. Decíselo a la persona con texto y no lo des por listo.",
    "saved": "Es la hora que quedó guardada. Copiá texto tal cual al contarlo; no la conviertas ni la reescribas.",
    "converted": "Copiá texto tal cual. Si la persona discute la conversión, esta es la correcta: decilo con respeto y no la "
                 "cambies ni hagas la cuenta vos.",
}

_COUNTRIES: Mapping[str, str] = {
    "Argentina": "America/Argentina/Buenos_Aires", "Colombia": "America/Bogota", "México": "America/Mexico_City",
    "Perú": "America/Lima", "Ecuador": "America/Guayaquil", "Chile": "America/Santiago",
    "Venezuela": "America/Caracas", "Bolivia": "America/La_Paz", "Paraguay": "America/Asuncion",
    "Uruguay": "America/Montevideo", "Costa Rica": "America/Costa_Rica", "Guatemala": "America/Guatemala",
    "El Salvador": "America/El_Salvador", "Honduras": "America/Tegucigalpa", "Nicaragua": "America/Managua",
    "Panamá": "America/Panama", "República Dominicana": "America/Santo_Domingo", "Puerto Rico": "America/Puerto_Rico",
    "España": "Europe/Madrid", "Cuba": "America/Havana",
}
_ALIASES: Mapping[str, str] = {
    "cdmx": "America/Mexico_City", "ciudad de mexico": "America/Mexico_City", "mejico": "America/Mexico_City",
    "buenos aires": "America/Argentina/Buenos_Aires", "bogota": "America/Bogota", "medellin": "America/Bogota",
    "cali": "America/Bogota", "guadalajara": "America/Mexico_City", "quito": "America/Guayaquil",
    "nueva york": "America/New_York", "miami": "America/New_York", "florida": "America/New_York",
    "los angeles": "America/Los_Angeles", "california": "America/Los_Angeles", "houston": "America/Chicago",
    "texas": "America/Chicago", "sao paulo": "America/Sao_Paulo", "brasilia": "America/Sao_Paulo",
    "utc": "UTC", "gmt": "UTC",
}
_ADJECTIVES: Mapping[str, str] = {
    "argentina": "Argentina", "colombiana": "Colombia", "mexicana": "México", "peruana": "Perú", "ecuatoriana": "Ecuador",
    "chilena": "Chile", "venezolana": "Venezuela", "boliviana": "Bolivia", "paraguaya": "Paraguay", "uruguaya": "Uruguay",
    "espanola": "España",
}
_MANY = frozenset({"estados unidos", "eeuu", "ee uu", "ee.uu.", "ee. uu.", "usa", "us", "canada", "brasil", "australia", "rusia"})
# Los países que se muestran siempre, después del que dijo la persona.
SHOWN = ("America/Argentina/Buenos_Aires", "America/Bogota", "America/Mexico_City")
_DAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


PLACE_CODES = frozenset({NO_PLACE, UNKNOWN_PLACE, MANY_ZONES})


class TimeRefused(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
        self.field: str | None = None

    def out(self, field: str | None = None) -> dict[str, object]:
        out: dict[str, object] = {"error": self.code, "note": NOTES[self.code]}
        if field:
            out["reason"] = {"field": field}
        return out


def _plain(text: str) -> str:
    """Sin acentos ni mayúsculas, con el mismo largo que el original cuando no trae marcas sueltas."""
    text = unicodedata.normalize("NFC", text)
    return "".join(unicodedata.normalize("NFD", char)[0] for char in text).lower()


@lru_cache(maxsize=1)
def _places() -> dict[str, str]:
    found: dict[str, str] = {}
    for zone in sorted(available_timezones()):
        if "/" in zone and not zone.startswith(("Etc/", "SystemV/", "posix/", "right/")):
            found.setdefault(_plain(zone.rsplit("/", 1)[-1].replace("_", " ")), zone)
    found.update(_ALIASES)
    found.update({_plain(name): zone for name, zone in _COUNTRIES.items()})
    return found


def zone_of(place: object) -> str:
    if not isinstance(place, str) or not place.strip():
        raise TimeRefused(NO_PLACE)
    if place.strip() in available_timezones():
        return place.strip()
    name = re.sub(r"^(la )?(hora )?((de|en) )?", "", _plain(place).strip()).strip()
    if name in _MANY:
        raise TimeRefused(MANY_ZONES)
    zone = _places().get(name) or _COUNTRIES.get(_ADJECTIVES.get(name, ""))
    # «Medellín, Colombia» o «Colombia (Bogotá)».
    if zone is None:
        zones = {_places()[part] for part in re.split(r"\s*[,()/]\s*", name) if part in _places()}
        zone = zones.pop() if len(zones) == 1 else None
    if zone is None:
        raise TimeRefused(UNKNOWN_PLACE)
    return zone


def name_of(zone: str) -> str:
    for name, country_zone in _COUNTRIES.items():
        if country_zone == zone:
            return "Ciudad de México" if name == "México" else name
    return {"America/New_York": "Nueva York", "America/Los_Angeles": "Los Ángeles"}.get(
        zone, zone.rsplit("/", 1)[-1].replace("_", " "))


_LOCAL = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2})[T ]([0-9]{2}:[0-9]{2})(?::00)?")
_RELATIVE = re.compile(r"(hoy|manana)(?: a las?)? ([0-9]{1,2}):([0-9]{2})")
_ZONED = re.compile(r"[0-9]{2}(?::[0-9]{2}(?:\.[0-9]+)?)?\s*(z|utc|gmt|[+-][0-9]{2}:?[0-9]{2})$", re.IGNORECASE)


def _now() -> datetime:
    return datetime.now(UTC)


def resolve(local: object, place: object, *, now: datetime | None = None) -> tuple[datetime, str]:
    """El instante de esa hora en ese lugar, y su zona. La hora llega como la dijo la persona."""
    if not isinstance(local, str) or not local.strip():
        raise TimeRefused(INVALID)
    if "T" in local and _ZONED.search(local.strip()):
        raise TimeRefused(WITH_ZONE)
    zone = zone_of(place)
    tz = ZoneInfo(zone)
    relative = _RELATIVE.fullmatch(_plain(local).strip())
    match = _LOCAL.fullmatch(local.strip())
    try:
        if relative is not None:
            day = (now or _now()).astimezone(tz).date() + timedelta(days=relative[1] == "manana")
            naive = datetime(day.year, day.month, day.day, int(relative[2]), int(relative[3]))
        elif match is not None:
            naive = datetime.fromisoformat(f"{match[1]}T{match[2]}")
        else:
            raise ValueError
    except ValueError:
        raise TimeRefused(INVALID) from None
    moment = naive.replace(tzinfo=tz)
    # La hora que se saltea cuando un país adelanta el reloj no existe.
    if moment.astimezone(UTC).astimezone(tz).replace(tzinfo=None) != naive:
        raise TimeRefused(INVALID)
    return moment.astimezone(UTC), zone


def iso(moment: datetime, zone: str) -> str:
    return moment.astimezone(ZoneInfo(zone)).isoformat(timespec="seconds")


def _zones(first: str, extra: tuple[str, ...] = ()) -> list[str]:
    return list(dict.fromkeys((first, *extra, *SHOWN)))


def describe(moment: datetime, zone: str, extra: tuple[str, ...] = ()) -> str:
    """«miércoles 23/12/2026, 16:00 de Argentina = 14:00 de Colombia = 13:00 de Ciudad de México»."""
    first = moment.astimezone(ZoneInfo(zone))
    parts = []
    for each in _zones(zone, extra):
        local = moment.astimezone(ZoneInfo(each))
        other = "" if local.date() == first.date() else f" del {_DAYS[local.weekday()]} {local:%d/%m}"
        parts.append(f"{local:%H:%M} de {name_of(each)}{other}")
    return f"{_DAYS[first.weekday()]} {first:%d/%m/%Y}, " + " = ".join(parts)


def _distance(moment: datetime, now: datetime) -> str:
    minutes = round((moment - now).total_seconds() / 60)
    if minutes < 0:
        return "esa hora ya pasó"
    days, rest = divmod(minutes, 1440)
    hours, left = divmod(rest, 60)
    return "falta " + " ".join(f"{n} {unit}" for n, unit in ((days, "d"), (hours, "h"), (left, "min")) if n or unit == "min")


def convert(params: Mapping[str, object], *, now: datetime | None = None) -> dict[str, object]:
    """La herramienta convertir_hora. Sin fecha_hora, la hora de ahora."""
    now = now or _now()
    raw = params.get("en")
    extra = tuple(zone_of(place) for place in (raw if isinstance(raw, list) else [raw] if raw else []))
    local, place = params.get("fecha_hora"), params.get("lugar")
    present = zone_of(place) if place else SHOWN[0]
    out: dict[str, object] = {"ahora": describe(now, present, extra)}
    if local is not None:
        moment, zone = resolve(local, place, now=now)
        out |= {"fecha_hora": f"{moment.astimezone(ZoneInfo(zone)):%Y-%m-%dT%H:%M}", "lugar": place,
                "texto": describe(moment, zone, extra), "cuanto_falta": _distance(moment, now), "note": NOTES["converted"]}
    return out


@dataclass(frozen=True)
class Mention:
    start: int
    end: int
    clock_start: int
    clock_end: int
    hour: int
    minute: int
    zone: str | None

    def at(self, near: datetime) -> datetime | None:
        """El instante de esta hora, el día de near en ese lugar."""
        if self.zone is None:
            return None
        return near.astimezone(ZoneInfo(self.zone)).replace(hour=self.hour, minute=self.minute, second=0, microsecond=0)


_CLOCK = (r"(?<![0-9:/.,$])(?P<{0}h>[01]?[0-9]|2[0-4])(?:[:.](?P<{0}m>[0-5][0-9]))?(?![0-9/]|[:.,][0-9]|\s*%)"
          r"\s*(?P<{0}u>hs?\b\.?|horas?\b|a\.? ?m\b\.?|p\.? ?m\b\.?|de la (?:manana|tarde|noche))?")


@lru_cache(maxsize=1)
def _mention() -> re.Pattern[str]:
    names = {*(_plain(name) for name in _COUNTRIES), *_ALIASES, "tijuana", "cancun", "hermosillo", "monterrey", "madrid",
             "lima", "santiago", "caracas", "chicago", "denver", "phoenix"}
    place = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
    adjective = "|".join(_ADJECTIVES)
    soft = r"[\s*_]*"
    return re.compile(
        rf"(?:{_CLOCK.format('a')}(?:{soft},?{soft}(?:\(?hora de |\(?hora en |de |en |\()(?P<ap>{place})\b"
        rf"|{soft},?{soft}\(?(?:hora |de la hora )(?P<aj>{adjective})\b)?"
        rf"|(?:en |[•\-*]{soft})(?P<bp>{place}){soft}(?::|son|serian|seria|es|van a ser|va a ser){soft}(?:a? ?las? )?{soft}{_CLOCK.format('b')})")


def mentions(text: str) -> list[Mention]:
    """Las horas que dice el texto, con el lugar si lo trae pegado. Un número suelto no es una hora."""
    plain = _plain(text)
    found = []
    for match in _mention().finditer(plain):
        side = "a" if match["ah"] is not None else "b"
        hour, minute, unit = int(match[f"{side}h"]), match[f"{side}m"], match[f"{side}u"] or ""
        place = match["ap"] or match["bp"]
        zone = (_places()[place] if place else _COUNTRIES[_ADJECTIVES[match["aj"]]] if match["aj"] else None)
        before = plain[max(0, match.start() - 8):match.start()]
        if minute is None and not unit and not (re.search(r"\blas? [*_]*$", before) and (zone or hour)):
            continue
        # «24 horas» es una duración, no una hora, salvo que venga con «las».
        if unit.startswith("hora") and zone is None and not re.search(r"\blas? $", before):
            continue
        letters = re.sub(r"[^a-z]", "", unit)
        if letters in ("pm", "delatarde", "delanoche") and hour < 12:
            hour += 12
        elif letters in ("am", "delamanana") and hour == 12:
            hour = 0
        if hour == 24:
            hour = 0
        found.append(Mention(match.start(), match.end(), match.start(f"{side}h"),
                             match.end(f"{side}u") if match[f"{side}u"] else
                             match.end(f"{side}m") if minute else match.end(f"{side}h"),
                             hour, int(minute or 0), zone))
    return found


_LINK = re.compile(r"[\s*_]*(?:[(=≈·/|,;]|[—–-]|o sea,?|es decir,?|que son|que es|que seria[n]?|equivalen? a|son|serian|y|"
                   r"\n[\s•*-]*)?[\s*_(]*(?:(?:que )?(?:son|serian) )?(?:a )?(?:las? )?[\s*_]*")
_AND_AT = re.compile(r"\by (a )?las? ")
_QUOTED = re.compile(r"\b(no|dec[ií]s|dices|dijiste|dijo|dije|decia|confund\w*|equivoc\w*|error|pedi\w*|antes|en vez de|en lugar de)\b")
_DATE = re.compile(r"(?<![0-9])([0-3]?[0-9])/([01]?[0-9])(?:/(20[0-9]{2}))?(?![0-9])")


_MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre",
           "diciembre")
_DAY_OF_MONTH = re.compile(rf"\b([0-3]?[0-9])(?:ro|°|º)? de ({'|'.join(_MONTHS)})\b(?: (?:de|del) (20[0-9]{{2}}))?")


def _days(plain: str, now: datetime) -> list[tuple[int, datetime]]:
    """Los días que dice el texto («23/12», «10 de abril»), con su posición."""
    raw = [(m.start(), int(m[1]), int(m[2]), m[3]) for m in _DATE.finditer(plain)]
    raw += [(m.start(), int(m[1]), _MONTHS.index(m[2]) + 1, m[3]) for m in _DAY_OF_MONTH.finditer(plain)]
    found = []
    for position, day, month, year in sorted(raw):
        try:
            value = datetime(int(year or now.year), month, day, 12, tzinfo=UTC)
            # Sin año, una fecha de hace más de seis meses es del año que viene.
            found.append((position, value.replace(year=value.year + 1) if not year and value < now - timedelta(days=180) else value))
        except ValueError:
            continue
    return found


def _moment(plain: str, group: list[Mention], anchor: Mention, now: datetime) -> datetime:
    """El instante del que habla el grupo. El día importa cuando un país cambia de horario en el medio.

    Vale la fecha escrita antes en la misma línea. Si no hay, alcanza con que la equivalencia esté bien en cualquiera de
    los días del texto, o hoy: ante la duda no se toca.
    """
    days = _days(plain, now)
    line = plain.rfind("\n", 0, group[0].start) + 1
    here = [day for position, day in days if line <= position < group[0].start]
    options = here[-1:] or [day for _, day in days] + [now]
    for day in options:
        moment = anchor.at(day)
        if all((m.hour, m.minute) == ((there := moment.astimezone(ZoneInfo(m.zone))).hour, there.minute) for m in group):
            return moment
    before = [day for position, day in days if position < group[0].start]
    return anchor.at((here or before or [now])[-1])


def _groups(text: str) -> Iterator[list[Mention]]:
    """Horas que el texto da como el mismo momento: pegadas por un paréntesis, un igual, «son las», «o sea»."""
    plain, group = _plain(text), []
    for mention in mentions(text):
        if mention.zone is None:
            if len(group) > 1:
                yield group
            group = []
            continue
        between = plain[group[-1].end:mention.start] if group else ""
        if group and _LINK.fullmatch(between) and not _AND_AT.search(between):
            group.append(mention)
            continue
        if len(group) > 1:
            yield group
        group = [mention]
    if len(group) > 1:
        yield group


def _said(text: str) -> set[tuple[int, int, str]]:
    return {(m.hour, m.minute, m.zone) for m in mentions(text) if m.zone is not None}


def correct(text: str, *, asked: str = "", now: datetime | None = None) -> str:
    """El mismo texto con cada equivalencia bien. Vale la hora que dijo la persona; si no está, la primera.

    Solo toca horas unidas como el mismo momento. Una frase que cita o niega («no las 21:00», «me decís que…») queda igual.
    """
    now, plain, said = now or _now(), _plain(text), _said(asked)
    edits: list[tuple[int, int, str]] = []
    for group in _groups(text):
        opening = max(plain.rfind(mark, 0, group[0].start) for mark in (".", "\n", "?", "!", ":")) + 1
        if _QUOTED.search(plain[opening:group[0].start]):
            continue
        anchor = next((m for m in group if (m.hour, m.minute, m.zone) in said), group[0])
        moment = _moment(plain, group, anchor, now)
        for mention in group:
            right = moment.astimezone(ZoneInfo(mention.zone))
            if (right.hour, right.minute) != (mention.hour, mention.minute):
                edits.append((mention.clock_start, mention.clock_end, f"{right:%H:%M}"))
    text = unicodedata.normalize("NFC", text)
    for start, end, clock in reversed(edits):
        text = text[:start] + clock + text[end:]
    return text


_DAY_WORD = re.compile(rf"\bhoy\b|(?<!la )\bmanana\b|\b(?:{'|'.join(map(_plain, _DAYS))})\b")


def unseen(shown: str, reply: str, times: list[tuple[datetime, str]], *, asked: str = "",
           earlier: tuple[str, ...] = (), now: datetime | None = None) -> dict[str, object] | None:
    """None si la persona leyó (o acaba de decir) cada hora, con su día y su lugar. Si no, el rechazo con el texto.

    La hora tiene que estar en lo último que leyó. Si ahí no hay ningún día, vale el del último mensaje que tenga uno."""
    now = now or _now()
    read = f"{correct(shown, asked=asked or reply, now=now)}\n{reply}"
    said = mentions(read)
    plain = next((text for text in map(_plain, (read, *earlier)) if _days(text, now) or _DAY_WORD.search(text)), "")
    missing = []
    for moment, zone in times:
        local = moment.astimezone(ZoneInfo(zone))
        same = any(m.zone is not None and (m.hour, m.minute) == ((there := moment.astimezone(ZoneInfo(m.zone))).hour,
                                                                there.minute) for m in said)
        days = {(day.day, day.month) for _, day in _days(plain, now)}
        weekdays = _plain(_DAYS[local.weekday()])
        today = (local.date() - now.astimezone(ZoneInfo(zone)).date()).days
        # Si no hay ningún día escrito, vale «hoy» o «mañana», o el día de la semana.
        day = ((local.day, local.month) in days if days else
               re.search(r"\bhoy\b", plain) is not None and today == 0
               or re.search(r"(?<!la )\bmanana\b", plain) is not None and today == 1
               or re.search(rf"\b{weekdays}\b", plain) is not None and 0 <= today < 7)
        if not (same and day):
            missing.append((moment, zone))
    if not missing:
        return None
    return {"error": NOT_SHOWN, "texto": "\n".join(describe(m, z) for m, z in missing), "note": NOTES[NOT_SHOWN]}


def flow_times(items: object) -> list[tuple[datetime, str]]:
    """Los momentos con fecha de una propuesta de flujo: dispara.fecha y evento. Lo que no tiene la forma lo dice el bridge."""
    found = []
    for item in items if isinstance(items, list) else []:
        body = item.get("definicion") if isinstance(item, Mapping) else None
        if not isinstance(body, Mapping):
            continue
        trigger = body.get("dispara")
        for value in (trigger.get("fecha") if isinstance(trigger, Mapping) else None, body.get("evento")):
            if isinstance(value, Mapping):
                try:
                    found.append(resolve(value.get("el"), value.get("zona")))
                except TimeRefused:
                    continue
    return found


_INSTANT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]{1,6})?)?(Z|[+-][0-9]{2}:?[0-9]{2})")
MAX_INSTANTS = 40


def _instants(value: object) -> Iterator[str]:
    if isinstance(value, Mapping):
        for key, inner in value.items():
            if key != "generated_at":
                yield from _instants(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _instants(inner)
    elif isinstance(value, str) and _INSTANT.fullmatch(value):
        yield value


def annotate(**kwargs: object) -> str | None:
    """transform_tool_result: «horas» con cada instante de la respuesta escrito en cada país."""
    result = kwargs.get("result")
    if not isinstance(result, str) or '"horas"' in result or not _INSTANT.search(result):
        return None
    try:
        payload = json.loads(result)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    hours: dict[str, str] = {}
    for raw in _instants(payload):
        if raw not in hours:
            if len(hours) == MAX_INSTANTS:
                payload["horas_note"] = "Hay más horas que las escritas acá: para esas, convertir_hora."
                break
            try:
                hours[raw] = describe(datetime.fromisoformat(raw.replace("Z", "+00:00")), SHOWN[0])
            except ValueError:
                continue
    if not hours:
        return None
    payload["horas"] = hours
    return json.dumps(payload, ensure_ascii=False)


MAX_SESSIONS = 200
# Lo que dijo la persona en la charla, por sesión: con eso se sabe cuál de dos horas distintas es la suya.
_asked: OrderedDict[str, str] = OrderedDict()
# Lo que leyó antes del último mensaje, del más nuevo al más viejo.
_earlier: OrderedDict[str, tuple[str, ...]] = OrderedDict()
_lock = Lock()


def asked_in(session: object) -> str:
    with _lock:
        return _asked.get(session, "") if isinstance(session, str) else ""


def earlier_in(session: object) -> tuple[str, ...]:
    with _lock:
        return _earlier.get(session, ()) if isinstance(session, str) else ()


def remember_turn(**kwargs: object) -> dict[str, str] | None:
    """pre_llm_call: lo que dijo la persona. Si la respuesta anterior se corrigió, el modelo se entera: su historial no lo dice."""
    session, history = kwargs.get("session_id"), kwargs.get("conversation_history")
    if not isinstance(session, str) or not session:
        return None
    history = [m for m in history if isinstance(m, Mapping)] if isinstance(history, list) else []
    before = "\n".join(message_text(m.get("content")) for m in history if m.get("role") == "user")[-4000:]
    answers = [text for m in reversed(history) if m.get("role") == "assistant"
               and (text := message_text(m.get("content"))).strip()]
    with _lock:
        _earlier[session] = tuple(answers[1:6])
        _earlier.move_to_end(session)
        while len(_earlier) > MAX_SESSIONS:
            _earlier.popitem(last=False)
        _asked[session] = f"{before}\n{message_text(kwargs.get('user_message'))}"[-4000:]
        _asked.move_to_end(session)
        while len(_asked) > MAX_SESSIONS:
            _asked.popitem(last=False)
    # Lo que leyó es lo corregido: contra eso se comprueba también el sí a una plantilla.
    template_confirmation.replace_shown(session, lambda text: correct(text, asked=before))
    shown = answers[0] if answers else ""
    read = correct(shown, asked=before)
    if read == unicodedata.normalize("NFC", shown):
        return None
    return {"context": "[Sistema] En tu mensaje anterior convertiste mal una hora. La persona leyó esto, ya corregido:\n\n"
                       f"{read}\n\nPara cualquier hora usá convertir_hora y copiá su texto."}


def correct_reply(**kwargs: object) -> str | None:
    """transform_llm_output: la respuesta con cada equivalencia bien, o None si no hay nada que corregir."""
    said = kwargs.get("response_text")
    if not isinstance(said, str):
        return None
    read = correct(said, asked=asked_in(kwargs.get("session_id")))
    return read if read != unicodedata.normalize("NFC", said) else None
