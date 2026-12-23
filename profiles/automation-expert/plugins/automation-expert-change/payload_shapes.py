"""Lo que el modelo escribe casi bien, acomodado antes de mandarlo al bridge.

Solo arreglos sin pérdida y vistos en charlas con el modelo real: un número como texto, un texto donde va una lista,
una clave en el nivel equivocado. Lo que admite dos lecturas no se toca: lo rechaza el bridge, que dice qué campo es.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

_CAMPAIGN_LISTS = ("palabras_clave", "asesoramiento", "se_puede_decir", "no_confirmado", "promesas_prohibidas")
_CAMPAIGN_OPTIONAL_LISTS = ("se_puede_decir", "no_confirmado", "promesas_prohibidas", "faq", "preguntas_del_alta")
_OFFER_LISTS = ("incluye", "medios", "reemplaza")
_OFFER_TEXTS = ("producto", "precio", "moneda", "precio_antes", "cupon", "codigo_oferta", "garantia")


def _listed(holder: dict, keys: tuple[str, ...]) -> None:
    for key in keys:
        if isinstance(holder.get(key), str) and holder[key].strip():
            holder[key] = [holder[key]]


def _unlisted(holder: dict, keys: tuple[str, ...]) -> None:
    """Una lista opcional vacía es no decir nada, y el bridge la rechaza."""
    for key in keys:
        if holder.get(key) == []:
            del holder[key]


def _sections(raw: dict) -> dict:
    """Las claves de contenido de una campaña, de una fase o del bloque mínimo."""
    out = {key: value for key, value in raw.items() if value is not None}
    _listed(out, _CAMPAIGN_LISTS)
    _unlisted(out, _CAMPAIGN_OPTIONAL_LISTS)
    offer = out.get("oferta")
    if isinstance(offer, Mapping):
        offer = {key: value for key, value in offer.items() if value is not None}
        for key in _OFFER_TEXTS:
            if type(offer.get(key)) in (int, float):
                offer[key] = f"{offer[key]:g}" if type(offer[key]) is float else str(offer[key])
        _listed(offer, _OFFER_LISTS)
        _unlisted(offer, _OFFER_LISTS)
        out["oferta"] = offer
    return out


def campaign(raw: object) -> object:
    if not isinstance(raw, Mapping):
        return raw
    out = _sections(dict(raw))
    # El purpose de propose_campaign, metido adentro de la campaña: va aparte y acá sobra.
    out.pop("proposito", None)
    macro = out.get("macro_etiqueta")
    if isinstance(macro, str) and macro.strip().isdecimal():
        out["macro_etiqueta"] = int(macro.strip())
    # list_campaigns lo llama entrada_por_etiqueta y la campaña, entra_por_etiqueta.
    if "entrada_por_etiqueta" in out and "entra_por_etiqueta" not in out:
        out["entra_por_etiqueta"] = out.pop("entrada_por_etiqueta")
    if out.get("entra_por_etiqueta") in ("true", "false"):
        out["entra_por_etiqueta"] = out["entra_por_etiqueta"] == "true"
    if isinstance(out.get("fases"), list):
        out["fases"] = [_sections(dict(phase)) if isinstance(phase, Mapping) else phase for phase in out["fases"]]
    if isinstance(out.get("bloque_minimo"), Mapping):
        out["bloque_minimo"] = _sections(dict(out["bloque_minimo"]))
    return out


def _item(raw: Mapping, language: Callable[[], str | None]) -> dict:
    item = dict(raw)
    if "flow" in item and "flujo" not in item:
        item["flujo"] = item.pop("flow")
    definition = item.get("definicion")
    if not isinstance(definition, Mapping):
        return item
    definition = dict(definition)
    if "ok_del_cliente" in definition and item.get("ok_del_cliente") in (None, definition["ok_del_cliente"]):
        item["ok_del_cliente"] = definition.pop("ok_del_cliente")
    if "repeticion" in definition:
        caps = definition.get("topes", {})
        if isinstance(caps, Mapping) and "repeticion" not in caps:
            definition["topes"] = {**caps, "repeticion": definition.pop("repeticion")}
    if item.get("tipo") == "nuevo":
        if "producto" not in item and "producto" in definition:
            item["producto"] = definition["producto"]
        if "producto" not in definition and "producto" in item:
            definition["producto"] = item["producto"]
    if isinstance(definition.get("pasos"), list):
        definition["pasos"] = [_step(step, language) for step in definition["pasos"]]
    item["definicion"] = definition
    return item


def _step(raw: object, language: Callable[[], str | None]) -> object:
    if not isinstance(raw, Mapping) or "plantilla" not in raw:
        return raw
    step = dict(raw)
    template = step["plantilla"]
    if isinstance(template, Mapping):
        template = dict(template)
        for key in ("idioma", "variables", "boton"):
            if key in template and step.get(key) in (None, template[key]):
                step[key] = template.pop(key)
        step["plantilla"] = template
        # Sin la plantilla en el catálogo, el bridge no puede completar el idioma.
        if "a_crear" in template and "idioma" not in step and (found := language()):
            step["idioma"] = found
    return step


def flow_items(raw: object, language: Callable[[], str | None]) -> object:
    """``language``: el idioma de las plantillas de la instancia si es uno solo; se pide solo si hace falta."""
    if not isinstance(raw, list):
        return raw
    return [_item(item, language) if isinstance(item, Mapping) else item for item in raw]
