"""Las reglas del medio del encabezado de una plantilla (template-header-media-v1, G1-17 E3).

Mapa: ``OS/productos/soporte-infoproductores/coordinacion/etapa-1/mapa-g1-17-multimedia-en-plantillas.md``
§2.3 a §2.7. El equipo le pasa al Automation Expert un link https (tipicamente de la biblioteca de medios
de GHL) para una plantilla aprobada cuyo encabezado es una imagen o un video; el bridge lee la plantilla
del catalogo de la bandeja, **baja el archivo** y lo revisa (``header_media_probe``, E1), y recien ahi lo
guarda como borrador. El modelo nunca escribe el tipo, el peso, los codecs ni el sha256: los mide el
bridge.

Puro: sin red ni base. ``target`` elige la plantilla del catalogo; ``evaluate`` arma el medio que se
guarda (o los bloqueos) a partir de lo que midio la revision. Los textos de los bloqueos van en
castellano para que el AE se los diga a la persona.

Reglas (bloquean):

* la plantilla tiene que estar en el catalogo de la bandeja, aprobada, en un idioma (si tiene varios, el
  pedido dice cual), y su encabezado tiene que ser ``IMAGE`` o ``VIDEO``;
* el manifiesto manda (D-c): una plantilla declarada en ``[plantillas.imagenes]`` no se carga por el AE;
* el link tiene la forma estrecha de ``TemplateHeaderMedia`` (la que Chatwoot 4.13 no reescribe);
* el archivo baja, es del tipo del encabezado y pasa la revision de E1 (tipo, contenido, codecs, tope).

Advertencias (no bloquean): pesa mas que el aviso blando (300 KB una imagen, 8 MB un video, D-e), y la
plantilla ya tiene un medio publicado que este reemplazaria al aprobarse (D-f).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
import re
from typing import Any

from .approved_templates import TemplateHeaderMedia
from .header_media_probe import MediaCheck

__all__ = [
    "CONTRACT",
    "HEADER_TYPES",
    "RULES_VERSION",
    "Evaluation",
    "MediaProposal",
    "MediaProposalInvalid",
    "Target",
    "evaluate",
    "header_format_of",
    "parse_proposal",
    "target",
]

CONTRACT = "template-header-media-v1"
RULES_VERSION = 1
# El formato del HEADER en el catalogo de Meta -> el media_type de Chatwoot.
HEADER_TYPES = {"IMAGE": "image", "VIDEO": "video"}
_NAME = re.compile(r"^[a-z0-9_]{1,512}$")
_LANGUAGE = re.compile(r"^[A-Za-z]{2,3}(?:[_-][A-Za-z0-9]{2,8})?$")
_PROPOSAL_KEYS = {"plantilla", "idioma", "url", "para_crear"}


class MediaProposalInvalid(Exception):
    """El pedido del AE no tiene la forma: el codigo cerrado y que campo (nunca el valor)."""

    def __init__(self, code: str, reason: Mapping[str, Any]) -> None:
        super().__init__(code)
        self.code = code
        self.reason = dict(reason)


@dataclass(frozen=True)
class MediaProposal:
    """Lo que manda el AE: la plantilla, el idioma si la plantilla tiene varios, y el link."""

    plantilla: str
    idioma: str | None
    url: str
    # G1-17 E5: ``IMAGE`` o ``VIDEO`` para una plantilla que el AE va a pedir a Meta (todavia no esta en el
    # catalogo). None: una plantilla que ya existe, como en E3.
    para_crear: str | None = None


@dataclass(frozen=True)
class Target:
    """La plantilla elegida del catalogo, o los bloqueos que lo impiden."""

    template_name: str
    language: str | None = None
    header_format: str | None = None
    blocks: tuple[dict[str, str], ...] = ()

    @property
    def ok(self) -> bool:
        return not self.blocks and self.language is not None and self.header_format in HEADER_TYPES

    @property
    def media_type(self) -> str | None:
        return HEADER_TYPES.get(self.header_format or "")


@dataclass(frozen=True)
class Evaluation:
    """El resultado de las reglas. ``media`` es lo que se guarda (la forma de la base) si no hay bloqueos."""

    blocks: tuple[dict[str, str], ...]
    warnings: tuple[dict[str, str], ...]
    media: dict[str, Any] | None

    @property
    def ok(self) -> bool:
        return not self.blocks and self.media is not None


def parse_proposal(raw: object) -> MediaProposal:
    if not isinstance(raw, Mapping):
        raise MediaProposalInvalid("template_media_invalid", {"field": "media", "problem": "not_object"})
    extra = set(raw) - _PROPOSAL_KEYS
    if extra or "plantilla" not in raw or "url" not in raw:
        raise MediaProposalInvalid("template_media_invalid", {"field": "media", "problem": "keys"})
    name, language, url = raw.get("plantilla"), raw.get("idioma"), raw.get("url")
    to_create = raw.get("para_crear")
    if to_create is not None and to_create not in HEADER_TYPES:
        raise MediaProposalInvalid("template_media_invalid", {"field": "para_crear", "problem": "image_or_video"})
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise MediaProposalInvalid("template_media_invalid", {"field": "plantilla", "problem": "template_name"})
    if language is not None and (not isinstance(language, str) or not _LANGUAGE.fullmatch(language)):
        raise MediaProposalInvalid("template_media_invalid", {"field": "idioma", "problem": "language"})
    if not isinstance(url, str) or not url.startswith("https://") or len(url) > 2048:
        raise MediaProposalInvalid("template_media_invalid", {"field": "url", "problem": "https"})
    return MediaProposal(plantilla=name, idioma=language, url=url, para_crear=to_create)


def header_format_of(template: Mapping[str, Any]) -> str | None:
    """El ``format`` del HEADER de una plantilla del catalogo (None sin encabezado)."""
    for component in template.get("components") or ():
        if isinstance(component, Mapping) and component.get("type") == "HEADER":
            fmt = component.get("format", "TEXT")
            return fmt if isinstance(fmt, str) else "OTRO"
    return None


def _block(code: str, field: str, detail: str | None = None) -> dict[str, str]:
    finding = {"code": code, "field": field}
    if detail is not None:
        finding["detail"] = detail[:500]
    return finding


def target(proposal: MediaProposal, templates: Iterable[Mapping[str, Any]], *,
           manifest_images: frozenset[str], allow_new: bool = False) -> Target:
    """La plantilla del catalogo (nombre e idioma) y su formato de encabezado, o por que no.

    ``allow_new`` (G1-17 E5, ``META_TEMPLATES_MEDIA_ENABLED``): con ``para_crear``, una plantilla que todavia
    no esta en el catalogo con ese idioma es el destino, con el formato que dice ``para_crear`` (la plantilla
    que el AE va a pedir a Meta con este medio). Si ya esta, se elige como siempre.
    """
    name = proposal.plantilla
    if name in manifest_images:
        return Target(name, blocks=(_block(
            "plantilla_declarada_en_el_manifiesto", "plantilla",
            "Esta plantilla ya tiene su imagen declarada en la configuracion de la instancia (el repo): esa manda. "
            "Para cambiarla hace falta un cambio en el repo."),))
    named = [template for template in templates if template.get("name") == name]
    if proposal.para_crear is not None:
        if not allow_new:
            return Target(name, blocks=(_block(
                "plantilla_nueva_con_medio_apagado", "para_crear",
                "Pedir a Meta una plantilla con imagen o video no esta prendido en esta instancia."),))
        if proposal.idioma is None:
            return Target(name, blocks=(_block("idioma_requerido", "idioma",
                                               "Para una plantilla nueva hace falta el idioma."),))
        if not any(str(template.get("language", "")).strip() == proposal.idioma for template in named):
            return Target(name, language=proposal.idioma, header_format=proposal.para_crear)
    if not named:
        return Target(name, blocks=(_block("plantilla_no_existe", "plantilla",
                                           "No esta en el catalogo de plantillas de la bandeja."),))
    languages = sorted({str(template.get("language")).strip() for template in named
                        if isinstance(template.get("language"), str)})
    language = proposal.idioma
    if language is None:
        if len(languages) != 1:
            return Target(name, blocks=(_block("idioma_requerido", "idioma",
                                               "La plantilla esta en varios idiomas: " + ", ".join(languages)),))
        language = languages[0]
    chosen = [template for template in named if str(template.get("language", "")).strip() == language]
    if not chosen:
        return Target(name, blocks=(_block("idioma_no_existe", "idioma",
                                           "La plantilla esta en: " + ", ".join(languages)),))
    template = chosen[0]
    blocks: list[dict[str, str]] = []
    if template.get("status") != "APPROVED":
        blocks.append(_block("plantilla_no_aprobada", "plantilla", "Meta todavia no la aprobo (o la freno)."))
    header = header_format_of(template)
    if header not in HEADER_TYPES:
        blocks.append(_block("plantilla_sin_encabezado_de_medio", "plantilla",
                             "Su encabezado no es una imagen ni un video: Meta no deja cambiarlo en una plantilla "
                             "aprobada. Hace falta una plantilla nueva."))
    return Target(name, language=language, header_format=header, blocks=tuple(blocks))


def _utc(moment: datetime) -> str:
    """ISO en UTC con Z, segundos enteros (la forma que exige la base). La hora tiene que traer zona."""
    if moment.tzinfo is None:
        raise ValueError("checked_at_without_time_zone")
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def evaluate(chosen: Target, url: str, check: MediaCheck | None, *, inbox_id: int, checked_at: datetime,
             published: Iterable[Mapping[str, Any]] = ()) -> Evaluation:
    """Las reglas sobre lo que midio la revision del archivo (``check``, None si no se pudo bajar)."""
    if not chosen.ok:
        return Evaluation(blocks=chosen.blocks, warnings=(), media=None)
    media_type = chosen.media_type
    assert media_type is not None and chosen.language is not None and chosen.header_format is not None
    blocks: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    try:
        TemplateHeaderMedia(media_type, url)
    except ValueError:
        blocks.append(_block("link_invalido", "url",
                             "El link tiene que ser https directo al archivo, sin espacios, sin % y sin caracteres "
                             "raros en el nombre: subilo de nuevo con un nombre simple (letras, numeros y guiones)."))
    if check is None or not check.ok or check.media_type != media_type:
        problem = check.problem if check is not None and check.problem else "no se pudo revisar"
        blocks.append(_block("medio_no_sirve", "url", f"El archivo {problem}."))
    elif check.sha256 is None or check.size is None or check.content_type is None:
        blocks.append(_block("medio_no_sirve", "url", "El archivo no bajo entero."))
    if blocks:
        return Evaluation(blocks=tuple(blocks), warnings=(), media=None)
    assert check is not None
    if check.heavy:
        limit = "300 KB" if media_type == "image" else "8 MB"
        warnings.append(_block("medio_pesado", "url",
                               f"Pesa {check.size} bytes, mas de {limit}: Meta lo baja una vez por cada persona."))
    for row in published:
        if (row.get("plantilla") == chosen.template_name and row.get("idioma") == chosen.language
                and row.get("inbox_id") in (None, inbox_id)):
            warnings.append(_block("reemplaza_medio_publicado", "plantilla",
                                   "La plantilla ya tiene un medio aprobado: si se aprueba este, reemplaza al otro."))
            break
    media = {
        "inbox_id": inbox_id, "template_name": chosen.template_name, "language": chosen.language,
        "header_format": chosen.header_format, "media_type": media_type, "url": url, "sha256": check.sha256,
        "bytes": check.size, "content_type": check.content_type,
        "video_codec": check.video_codec if media_type == "video" else None,
        "audio_codec": check.audio_codec if media_type == "video" else None,
        "checked_at": _utc(checked_at),
    }
    return Evaluation(blocks=(), warnings=tuple(warnings), media=media)
