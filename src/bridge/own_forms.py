"""Formularios propios del recuperador (docs/contracts/own-forms-v1.md).

Reemplazan al formulario de GHL sin cambiar lo que pasa despues: un envio se
traduce al mismo ``lead.precheckout`` 1.1.0 que arma el adaptador de GHL
(``ghl_precheckout_adapter``), con sus mismas reglas de borde (telefono, ``sck``
del core, caracteres que la base no guarda), y la ruta lo admite por la misma
admision portable. Lo que cambia es de donde salen los datos: del formulario que
dibuja el bridge (pagina propia o ``embed.js``) y no del cuerpo de GHL.

Puro: sin red, sin base y sin importar ``app``. La definicion de cada formulario
sale de ``[[formularios_propios]]`` del manifiesto (``instance_manifest.OwnForm``).
"""

from __future__ import annotations

import json
import re
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from importlib import resources
from pathlib import Path
from types import MappingProxyType
from urllib.parse import urlencode, urlsplit

import phonenumbers

from .checkout_issuance import generate_issuance_ulid
from .commercial_ally import CommercialAllyConfig, OfferLanding
from .ghl_precheckout_adapter import (
    GhlAdapterRejection,
    _first,
    _phone,
    _search_params,
    _storable,
    _UNSTORABLE,
    compose_lancemos_sck,
)

OWN_FORMS_PATH_PREFIX = "/f"
OWN_FORMS_CONTRACT = "own-forms-v1"
# El cuerpo de un envio: cinco textos cortos. Lo de mas es un abuso.
OWN_FORM_BODY_LIMIT_BYTES = 8 * 1024
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
_EMAIL_MAX_LENGTH = 254
_NAME_MAX_LENGTH = 200
_URL_MAX_LENGTH = 2048
# P7: la clave del evento que manda la landing (el patron de flow_definition y de la base,
# ``^[a-z0-9][a-z0-9-]{2,39}$``) y la pagina de gracias, una URL https.
FREE_EVENT_KEY = re.compile(r"[a-z0-9][a-z0-9-]{2,39}")
_EVENT_MAX_READ = 64
_THANKS_URL = re.compile(r"(?i)https://[^\s\"'<>]+")
_ASCII_TRIM_CHARS = " \t\n\r\f\v"
_UTM_FIELDS = ("utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term")
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_CONFIG_MARKER = "/*__SF_CONFIG__*/null"
# P7: los dos lugares de embed.js que cambian para un registro con ``evento = "libre"``. Para todo
# otro formulario el marcador se borra y el script sale byte a byte como antes de P7.
_FREE_EVENT_BODY_MARKER = "/*__SF_EVENTO_LIBRE_CUERPO__*/"
_FREE_EVENT_THANKS_MARKER = "/*__SF_EVENTO_LIBRE_GRACIAS__*/"
# Despues del cuerpo del envio: la clave del evento y la pagina de gracias de la landing.
_FREE_EVENT_BODY_CODE = (
    "\n      cuerpo.evento = contenedor.getAttribute('data-setter-evento') || '';"
    "\n      cuerpo.gracias = contenedor.getAttribute('data-setter-gracias') || '';"
)
# Sin respuesta util del bridge: la pagina de gracias de la landing si es de un origen declarado
# (la misma regla que aplica el bridge); si no, la del manifiesto, como un registro con evento fijo.
_FREE_EVENT_THANKS_CODE = (
    "(function () {"
    " var crudo = contenedor.getAttribute('data-setter-gracias') || '';"
    " if (crudo.length > 2048 || !/^https:\\/\\/[^\\s\"'<>]+$/i.test(crudo)) return null;"
    " try { var u = new URL(crudo); } catch (e) { return null; }"
    " if (u.protocol !== 'https:' || !u.hostname || u.username || u.password) return null;"
    " var origenes = Array.isArray(CONFIG.gracias_origenes) ? CONFIG.gracias_origenes : [];"
    " return origenes.indexOf(u.origin) !== -1 ? crudo : null;"
    " })() || "
)
# Un 422 ``evento``: la landing no mando a que evento anotar a la persona y el bridge no guardo nada.
# No se muestra «listo» ni se redirige: el error del formulario, como cuando el bridge no anda.
_FREE_EVENT_NO_EVENT_MARKER = "/*__SF_EVENTO_LIBRE_SIN_EVENTO__*/"
_FREE_EVENT_NO_EVENT_CODE = (
    "\n      if (estado === 422 && detalle && typeof detalle === 'object' && detalle.codigo === 'evento') {"
    "\n        mostrar(MENSAJES.red, 'error');"
    "\n        habilitar();"
    "\n        return;"
    "\n      }"
)
# El checkout de Hotmart del core (lancemos/core src/superpowers/checkouts.js).
_HOTMART_CHECKOUT_MODE = "10"
_HOTMART_UTMS = ("source", "medium", "campaign", "content", "term")

# Los paises del selector, en este orden, cuando el formulario no declara los
# suyos: el publico de las aliadas de Lancemos (Mexico primero).
DEFAULT_COUNTRIES = (
    "MX", "US", "CO", "AR", "PE", "CL", "EC", "VE", "GT", "ES", "DO", "CR",
    "PA", "UY", "BO", "PY", "HN", "SV", "NI", "PR", "CA",
)
COUNTRY_NAMES: Mapping[str, str] = MappingProxyType(
    {
        "MX": "México", "US": "Estados Unidos", "CO": "Colombia", "AR": "Argentina",
        "PE": "Perú", "CL": "Chile", "EC": "Ecuador", "VE": "Venezuela",
        "GT": "Guatemala", "ES": "España", "DO": "República Dominicana",
        "CR": "Costa Rica", "PA": "Panamá", "UY": "Uruguay", "BO": "Bolivia",
        "PY": "Paraguay", "HN": "Honduras", "SV": "El Salvador", "NI": "Nicaragua",
        "PR": "Puerto Rico", "CA": "Canadá", "BR": "Brasil", "CU": "Cuba",
        "IT": "Italia", "FR": "Francia", "DE": "Alemania", "GB": "Reino Unido",
        "CH": "Suiza",
    }
)

# Las zonas horarias (IANA, zone.tab, mas los nombres viejos que aun mandan los navegadores) de cada
# pais que el selector puede ofrecer: con la del dispositivo se propone el pais.
COUNTRY_TIME_ZONES: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "MX": (
            "America/Mexico_City",
            "America/Cancun",
            "America/Merida",
            "America/Monterrey",
            "America/Matamoros",
            "America/Chihuahua",
            "America/Ciudad_Juarez",
            "America/Ojinaga",
            "America/Mazatlan",
            "America/Bahia_Banderas",
            "America/Hermosillo",
            "America/Tijuana",
        ),
        "US": (
            "America/New_York",
            "America/Detroit",
            "America/Kentucky/Louisville",
            "America/Kentucky/Monticello",
            "America/Indiana/Indianapolis",
            "America/Indiana/Vincennes",
            "America/Indiana/Winamac",
            "America/Indiana/Marengo",
            "America/Indiana/Petersburg",
            "America/Indiana/Vevay",
            "America/Chicago",
            "America/Indiana/Tell_City",
            "America/Indiana/Knox",
            "America/Menominee",
            "America/North_Dakota/Center",
            "America/North_Dakota/New_Salem",
            "America/North_Dakota/Beulah",
            "America/Denver",
            "America/Boise",
            "America/Phoenix",
            "America/Los_Angeles",
            "America/Anchorage",
            "America/Juneau",
            "America/Sitka",
            "America/Metlakatla",
            "America/Yakutat",
            "America/Nome",
            "America/Adak",
            "Pacific/Honolulu",
            "America/Indianapolis",
            "America/Louisville",
            "US/Eastern",
            "US/Central",
            "US/Mountain",
            "US/Pacific",
        ),
        "CO": (
            "America/Bogota",
        ),
        "AR": (
            "America/Argentina/Buenos_Aires",
            "America/Argentina/Cordoba",
            "America/Argentina/Salta",
            "America/Argentina/Jujuy",
            "America/Argentina/Tucuman",
            "America/Argentina/Catamarca",
            "America/Argentina/La_Rioja",
            "America/Argentina/San_Juan",
            "America/Argentina/Mendoza",
            "America/Argentina/San_Luis",
            "America/Argentina/Rio_Gallegos",
            "America/Argentina/Ushuaia",
            "America/Buenos_Aires",
            "America/Cordoba",
            "America/Mendoza",
            "America/Rosario",
            "America/Catamarca",
            "America/Jujuy",
        ),
        "PE": (
            "America/Lima",
        ),
        "CL": (
            "America/Santiago",
            "America/Coyhaique",
            "America/Punta_Arenas",
            "Pacific/Easter",
        ),
        "EC": (
            "America/Guayaquil",
            "Pacific/Galapagos",
        ),
        "VE": (
            "America/Caracas",
        ),
        "GT": (
            "America/Guatemala",
        ),
        "ES": (
            "Europe/Madrid",
            "Africa/Ceuta",
            "Atlantic/Canary",
        ),
        "DO": (
            "America/Santo_Domingo",
        ),
        "CR": (
            "America/Costa_Rica",
        ),
        "PA": (
            "America/Panama",
        ),
        "UY": (
            "America/Montevideo",
        ),
        "BO": (
            "America/La_Paz",
        ),
        "PY": (
            "America/Asuncion",
        ),
        "HN": (
            "America/Tegucigalpa",
        ),
        "SV": (
            "America/El_Salvador",
        ),
        "NI": (
            "America/Managua",
        ),
        "PR": (
            "America/Puerto_Rico",
        ),
        "CA": (
            "America/St_Johns",
            "America/Halifax",
            "America/Glace_Bay",
            "America/Moncton",
            "America/Goose_Bay",
            "America/Blanc-Sablon",
            "America/Toronto",
            "America/Iqaluit",
            "America/Atikokan",
            "America/Winnipeg",
            "America/Resolute",
            "America/Rankin_Inlet",
            "America/Regina",
            "America/Swift_Current",
            "America/Edmonton",
            "America/Cambridge_Bay",
            "America/Inuvik",
            "America/Vancouver",
            "America/Creston",
            "America/Dawson_Creek",
            "America/Fort_Nelson",
            "America/Whitehorse",
            "America/Dawson",
        ),
        "BR": (
            "America/Noronha",
            "America/Belem",
            "America/Fortaleza",
            "America/Recife",
            "America/Araguaina",
            "America/Maceio",
            "America/Bahia",
            "America/Sao_Paulo",
            "America/Campo_Grande",
            "America/Cuiaba",
            "America/Santarem",
            "America/Porto_Velho",
            "America/Boa_Vista",
            "America/Manaus",
            "America/Eirunepe",
            "America/Rio_Branco",
        ),
        "CU": (
            "America/Havana",
        ),
        "IT": (
            "Europe/Rome",
        ),
        "FR": (
            "Europe/Paris",
        ),
        "DE": (
            "Europe/Berlin",
            "Europe/Busingen",
        ),
        "GB": (
            "Europe/London",
        ),
        "CH": (
            "Europe/Zurich",
        ),
    }
)

# Lo que ve la persona cuando el envio no sirve. El codigo va al log.
USER_MESSAGES: Mapping[str, str] = MappingProxyType(
    {
        "nombre": "Escribe tu nombre completo.",
        "email": "Revisa tu correo.",
        "telefono": "Revisa tu número de WhatsApp: no parece un número válido.",
    }
)


class OwnFormRejection(ValueError):
    """El envio no puede ser un ``lead.precheckout``. ``str()`` es solo el codigo."""

    def __init__(self, code: str, *, phone_region: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.phone_region = phone_region

    @property
    def user_message(self) -> str:
        return USER_MESSAGES.get(self.code, "Revisa tus datos e intenta de nuevo.")


@dataclass(frozen=True)
class OwnFormSubmission:
    """Lo que manda el navegador, ya leido como texto (sin validar)."""

    name: str
    email: str
    phone: str
    page_url: str
    referrer: str
    honeypot: str
    fbc: str = ""
    # P7: lo que pone la landing de un formulario de registro con ``evento = "libre"``
    # (``data-setter-evento`` y ``data-setter-gracias``). Los demas formularios no lo leen.
    event: str = ""
    thanks: str = ""

    @classmethod
    def from_json(cls, body: object) -> OwnFormSubmission:
        if not isinstance(body, Mapping):
            raise OwnFormRejection("cuerpo_invalido")

        def text(key: str) -> str:
            value = body.get(key, "")
            return value if isinstance(value, str) else ""

        return cls(
            name=text("nombre"),
            email=text("email"),
            phone=text("telefono"),
            page_url=text("pagina")[:_URL_MAX_LENGTH],
            referrer=text("referrer")[:_URL_MAX_LENGTH],
            honeypot=text("website"),
            fbc=text("fbc")[:512],
            event=text("evento")[:_EVENT_MAX_READ],
            thanks=text("gracias")[:_URL_MAX_LENGTH + 1],
        )


@dataclass(frozen=True)
class OwnFormTranslation:
    event: dict[str, object]  # lead.precheckout 1.1.0, listo para parse_lead_precheckout
    checkout_url: str
    phone_region: str
    has_utm: bool
    has_fbclid: bool


def _clean(value: str) -> str | None:
    cleaned = _storable(value).strip(_ASCII_TRIM_CHARS)
    return cleaned or None


def _fbclid_from_fbc(fbc: str) -> str:
    # La cookie _fbc es fb.<subdominio>.<creacion>.<fbclid>: el cuarto campo.
    parts = fbc.split(".", 3)
    return parts[3] if len(parts) == 4 and parts[0] == "fb" else ""


def hotmart_checkout_url(
    config: CommercialAllyConfig,
    landing: OfferLanding,
    *,
    name: str,
    email: str,
    phone: str,
    country_code: str,
    national: str,
    attribution: Mapping[str, str],
) -> str:
    """El link de Hotmart que arma el core al enviar el formulario (checkouts.js).

    ``off``, ``checkoutMode=10``, el contacto prellenado (con el telefono partido
    en ``phoneac`` + ``phonenumber``), las UTM, ``sck`` y ``fbclid``. No lleva
    ``src`` (la clave de VTurb es de la pagina del core, que arma su propio link
    cuando el formulario esta embebido en ella) ni el ``_gl`` de GA4.
    """

    params: list[tuple[str, str]] = [
        ("off", landing.offer_code),
        ("checkoutMode", _HOTMART_CHECKOUT_MODE),
        ("name", name),
        ("email", email),
        ("phone", phone),
        ("phoneac", country_code),
        ("phonenumber", national),
    ]
    for key in _HOTMART_UTMS:
        value = attribution.get(f"utm_{key}", "")
        if value:
            params.append((f"utm_{key}", value))
    if attribution.get("sck"):
        params.append(("sck", attribution["sck"]))
    if attribution.get("fbclid"):
        params.append(("fbclid", attribution["fbclid"]))
    return f"https://pay.hotmart.com/{config.product_hotlink}?{urlencode(params)}"


def fallback_checkout_url(config: CommercialAllyConfig, landing: OfferLanding) -> str:
    """El checkout de la oferta del formulario, sin contacto ni atribucion.

    A del 30/11: va en la configuracion de ``embed.js`` para que, fuera de una
    pagina del core y sin respuesta util del bridge, la persona llegue igual a
    Hotmart. El navegador le suma lo que escribio y la atribucion de la pagina.
    """

    params = [("off", landing.offer_code), ("checkoutMode", _HOTMART_CHECKOUT_MODE)]
    return f"https://pay.hotmart.com/{config.product_hotlink}?{urlencode(params)}"


def translate_own_form_submission(
    submission: OwnFormSubmission,
    *,
    config: CommercialAllyConfig,
    landing: OfferLanding,
    now: datetime,
) -> OwnFormTranslation:
    """El ``lead.precheckout`` 1.1.0 de un envio de un formulario propio.

    El mismo evento que ``translate_ghl_form_submission``: misma forma, mismo
    ``id`` nuevo por envio, mismo ``dedupe_key``, mismo ``page_url`` (el de la
    landing declarada) y el consentimiento de la instancia. La landing sale de la
    definicion del formulario (D2); la atribucion, de la URL de la pagina donde
    esta el formulario.
    """

    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    instant = now.astimezone(UTC)

    name = _clean(submission.name)
    if name is None or len(name.replace(" ", "")) < 2 or len(name) > _NAME_MAX_LENGTH:
        raise OwnFormRejection("nombre")
    email_raw = _clean(submission.email)
    email = email_raw.lower() if email_raw is not None else ""
    if (
        _EMAIL.fullmatch(email) is None
        or _UNSTORABLE.search(email) is not None
        or len(email) > _EMAIL_MAX_LENGTH
    ):
        raise OwnFormRejection("email")
    phone_raw = _clean(submission.phone)
    if phone_raw is None or not phone_raw.startswith("+"):
        raise OwnFormRejection("telefono", phone_region="unknown")
    try:
        phone, country_code, national, region = _phone(phone_raw)
    except GhlAdapterRejection as exc:
        raise OwnFormRejection("telefono", phone_region=exc.phone_region) from None

    try:
        query = urlsplit(submission.page_url).query
    except ValueError:
        query = ""
    params = _search_params(query)
    fbclid = _first(params, "fbclid") or _fbclid_from_fbc(submission.fbc)
    attribution = {field: _first(params, field) for field in _UTM_FIELDS}
    attribution["sck"] = compose_lancemos_sck(query)
    attribution["fbclid"] = fbclid
    attribution["referrer"] = submission.referrer
    attribution = {field: _storable(value) for field, value in attribution.items()}

    price = config.product_price
    event: dict[str, object] = {
        "id": generate_issuance_ulid(
            timestamp_ms=(instant - _EPOCH) // timedelta(milliseconds=1)
        ),
        "event": "lead.precheckout",
        "version": "1.1.0",
        "created_at": instant.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "source": {
            "system": "landing",
            "site": landing.site,
            "aliado": config.lead_ally_name,
            "landing_id": landing.landing_id,
            "page_url": f"https://{landing.page_host}{landing.page_path}",
        },
        "data": {
            "buyer": {
                "name": name,
                "email": email,
                "phone": phone,
                "phone_country_code": country_code,
                "phone_national": national,
            },
            "product": {
                "hotlink": config.product_hotlink,
                "id": None,
                "name": config.product_name,
                "price": int(price) if price == price.to_integral_value() else float(price),
                "currency": config.currency,
            },
            "offer": {"code": landing.offer_code},
            "checkout_url": (
                f"https://pay.hotmart.com/{config.product_hotlink}?off={landing.offer_code}"
            ),
            "checkout_country": {"iso": region, "source": "phone_country_code"},
            "attribution": attribution,
            "consent": {
                "marketing_optin": True,
                "whatsapp_contact": True,
                "copy_version": config.consent_copy_version,
            },
        },
        "dedupe_key": f"{landing.site}:{landing.offer_code}:{email}",
    }
    checkout_url = hotmart_checkout_url(
        config,
        landing,
        name=name,
        email=email,
        phone=phone,
        country_code=country_code,
        national=national,
        attribution=attribution,
    )
    return OwnFormTranslation(
        event=event,
        checkout_url=checkout_url,
        phone_region=region,
        has_utm=any(_first(params, f"utm_{field}") for field in (*_HOTMART_UTMS, "id")),
        has_fbclid=bool(fbclid),
    )


def webhook_copy(event: Mapping[str, object], *, form_key: str) -> dict[str, object]:
    """Lo que se le manda a un webhook declarado: el contacto y de donde vino.

    Paridad con la accion *Webhook* de GHL (D9). Sin el ``id`` interno ni el
    ``dedupe_key``.
    """

    data = event["data"]
    source = event["source"]
    assert isinstance(data, Mapping) and isinstance(source, Mapping)
    return {
        "event": "own_form.submitted",
        "version": "1",
        "form": form_key,
        "created_at": event["created_at"],
        "contact": data["buyer"],
        "landing": {
            "site": source["site"],
            "landing_id": source["landing_id"],
            "page_url": source["page_url"],
        },
        "offer": data["offer"],
        "attribution": data["attribution"],
        "consent": data["consent"],
    }


# ------------------------------------------------------------------ contacto en GHL

# own-forms-ghl-contact-v1: crear o actualizar el contacto en una subcuenta de GHL por
# su API, con el token de una integracion privada de esa subcuenta (en vez del webhook
# entrante de GHL, que es premium y cobra por ejecucion). Forma de la documentacion
# publica de la API v2 (openapi de GoHighLevel/highlevel-api-docs, apps/contacts.json,
# commit d9cbcd5 del 2026-05-01, leida el 2026-12-01): servidor
# services.leadconnectorhq.com, ``Version`` 2021-07-28, cuerpo ``UpsertContactDto``
# (solo ``locationId`` obligatorio) y respuesta ``{new, contact: {id, ...}, traceId}``.
GHL_CONTACTS_UPSERT_URL = "https://services.leadconnectorhq.com/contacts/upsert"
GHL_API_VERSION = "2021-07-28"
# Lo que espera el bridge por la respuesta de GHL: va en segundo plano, despues de
# contestarle a la persona, y no tiene que ocupar el proceso.
GHL_CONTACT_TIMEOUT_SECONDS = 5.0
_GHL_CONTACT_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def ghl_contact_upsert_body(
    event: Mapping[str, object], *, contact: object
) -> dict[str, object]:
    """El cuerpo de ``POST /contacts/upsert`` para un envio (``contact``: ``OwnFormGhlContact``).

    ``locationId``, ``name``, ``phone`` (E.164, el del ``buyer``), ``email`` y ``source``.
    ``tags`` solo si el formulario declara etiquetas: en la API, mandarlo reemplaza
    todas las del contacto que ya existe, y una lista vacia se las borraria.
    """

    data = event["data"]
    assert isinstance(data, Mapping)
    buyer = data["buyer"]
    assert isinstance(buyer, Mapping)
    body: dict[str, object] = {
        "locationId": contact.location_id,  # type: ignore[attr-defined]
        "name": buyer["name"],
        "phone": buyer["phone"],
        "email": buyer["email"],
        "source": contact.source,  # type: ignore[attr-defined]
    }
    tags = tuple(contact.tags)  # type: ignore[attr-defined]
    if tags:
        body["tags"] = list(tags)
    return body


def ghl_contact_upsert_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Version": GHL_API_VERSION,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


@dataclass(frozen=True)
class GhlContactUpsertResult:
    """Lo que se registra de una llamada: sin el token ni datos de la persona."""

    outcome: str  # sent | rejected
    status: int
    contact_id: str | None = None
    new: bool | None = None


def ghl_contact_upsert_result(status_code: int, body: object) -> GhlContactUpsertResult:
    """El resultado de la respuesta de GHL. Un 2xx es ``sent``; cualquier otro, ``rejected``.

    De un 2xx solo se toman ``contact.id`` (si tiene forma de id) y ``new``. La doc
    declara 200 en la version 2021-07-28 y 201 en la v3: se acepta todo 2xx.
    """

    if not 200 <= status_code < 300:
        return GhlContactUpsertResult(outcome="rejected", status=status_code)
    contact_id: str | None = None
    new: bool | None = None
    if isinstance(body, Mapping):
        contact = body.get("contact")
        if isinstance(contact, Mapping):
            raw_id = contact.get("id")
            if isinstance(raw_id, str) and _GHL_CONTACT_ID.fullmatch(raw_id):
                contact_id = raw_id
        raw_new = body.get("new")
        if isinstance(raw_new, bool):
            new = raw_new
    return GhlContactUpsertResult(
        outcome="sent", status=status_code, contact_id=contact_id, new=new
    )


def read_ghl_contact_token(path: object) -> str | None:
    """El token de la integracion privada, leido del archivo montado; None si no se puede.

    Se lee en cada envio (rotar el token es reemplazar el archivo, sin reiniciar). Nunca
    se loguea ni se devuelve en ``/ready``.
    """

    if path is None:
        return None
    try:
        token = Path(str(path)).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    if not token or any(char.isspace() for char in token):
        return None
    return token


# ------------------------------------------------------------------ registro (4.3)

# D-43.3: como se admite el envio de un formulario propio. ``hoy``: por la admision de siempre
# (``_admit_portable_lead``, con el primer contacto del legado o el motor nativo de ``intencion`` segun
# los flags de la instancia). ``registro_sin_flujo``: un formulario de registro con
# OWN_FORMS_REGISTRATION_FLOW_ENABLED y el motor: nunca el primer contacto comercial (ni el del legado
# ni un flujo nativo de ``intencion`` sin ``registro``). Desde la segunda parte (20261127500000) lo
# admite ``admit_and_route_registration_lead_precheckout_v1``, que lo prueba solo en los flujos con
# ``dispara.registro`` igual a su evento: la confirmacion; sin un flujo asi, solo queda guardado.
OWN_FORM_ADMISSION_TODAY = "hoy"
OWN_FORM_ADMISSION_REGISTRATION = "registro_sin_flujo"
# Los flags que exige el registro (D5 del mapa Z1: el suyo y los del motor de flujos).
REGISTRATION_FLOW_FLAGS = (
    "OWN_FORMS_REGISTRATION_FLOW_ENABLED",
    "OWN_FORMS_ENABLED",
    "FLOW_ENGINE_ENABLED",
    "FLOW_ENGINE_NATIVE_INTENT_ENABLED",
)


def registration_flow_missing(
    *,
    registration_enabled: bool,
    own_forms_enabled: bool,
    flow_engine_enabled: bool,
    native_intent_enabled: bool,
) -> tuple[str, ...]:
    """Los flags que faltan para que un formulario de registro se admita como registro (D-43.4).

    Vacio = el registro esta activo. Con cualquiera apagado, el formulario de registro va como hoy.
    """

    values = (registration_enabled, own_forms_enabled, flow_engine_enabled, native_intent_enabled)
    return tuple(name for name, on in zip(REGISTRATION_FLOW_FLAGS, values, strict=True) if not on)


def registration_health_brake(reading: Mapping[str, object] | None, *, now: datetime) -> str | None:
    """El freno por salud de Meta de la confirmacion de un registro (4.3, D-43.9), o None si deja salir.

    Es el mismo veredicto que el del disparo por audiencia (``flow_audience_sweeper.health_verdict``, E-484):
    rojo o amarillo, Meta en ``BLOCKED``, un limite de mensajeria de 2.000 o menos, una lectura vieja (mas de
    26 h) o que no se puede leer frenan. Sin lectura (el archivo no esta configurado o no se lee), frena:
    fail-closed, como la audiencia. El motivo es ``meta_salud:<que>``, lo que la base guarda.
    """

    from .flow_audience_sweeper import health_verdict

    verdict = health_verdict(reading, now=now)
    return None if verdict.allows else verdict.brake_reason


def own_form_admission(form: object, *, registration_active: bool) -> str:
    """``registro_sin_flujo`` para un formulario de registro con el registro activo; si no, ``hoy``."""

    if registration_active and getattr(form, "is_registration", False) is True:
        return OWN_FORM_ADMISSION_REGISTRATION
    return OWN_FORM_ADMISSION_TODAY


@dataclass(frozen=True)
class FreeRegistrationTarget:
    """P7: a que evento se anota un envio y a donde va la persona despues.

    ``thanks_rejected`` es el motivo por el que no se uso la pagina de la landing (``forma``,
    ``credenciales`` u ``origen``), o None. Una pagina mala no frena el registro: va la del manifiesto.
    """

    event: str
    thanks_url: str | None
    thanks_rejected: str | None = None
    thanks_host: str | None = None


def landing_thanks_page(raw: str, origins: tuple[str, ...]) -> tuple[str | None, str | None, str | None]:
    """La regla comun de la pagina de gracias de la landing (P7), la misma que aplica ``embed.js``.

    Devuelve ``(url, motivo, host)``: la URL tal cual vino si sirve, o None con el motivo. Sirve una URL
    absoluta ``https://`` (el esquema sin importar mayusculas; una ruta relativa no se resuelve contra la
    pagina), de hasta 2.048 caracteres, sin espacios ni ``"'<>``, sin usuario ni clave, cuyo origen
    normalizado (esquema y host en minusculas, sin el ``:443`` por defecto) es uno de ``origenes``.
    """

    if len(raw) > _URL_MAX_LENGTH or _THANKS_URL.fullmatch(raw) is None:
        return None, "forma", None
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return None, "forma", None
    host = parts.hostname
    if parts.scheme.lower() != "https" or not host:
        return None, "forma", None
    if parts.username is not None or parts.password is not None:
        return None, "credenciales", host
    origin = f"https://{host}" + (f":{port}" if port is not None and port != 443 else "")
    if origin not in origins:
        return None, "origen", host
    return raw, None, host


def free_registration_target(form: object, submission: OwnFormSubmission) -> FreeRegistrationTarget:
    """P7: la clave del evento y la pagina de gracias de un envio a un registro con ``evento = "libre"``.

    La clave es la que manda la landing (``data-setter-evento``), con el patron de siempre: a-z, 0-9 y
    guiones, de 3 a 40, empezando por letra o numero (el de ``dispara.registro`` y el que exige la base
    en ``p_registration_event``). Sin clave: ``OwnFormRejection("evento")``; no hay a que anotarla.

    La pagina de gracias es la de la landing (``data-setter-gracias``) si cumple ``landing_thanks_page``;
    si no vino o no cumple, la ``gracias_url`` del manifiesto, con el motivo en ``thanks_rejected``.
    """

    event = submission.event
    if FREE_EVENT_KEY.fullmatch(event) is None:
        raise OwnFormRejection("evento")
    raw = submission.thanks
    manifest = form.thanks_url  # type: ignore[attr-defined]
    if not raw:
        return FreeRegistrationTarget(event, manifest)
    url, reason, host = landing_thanks_page(raw, tuple(form.origins))  # type: ignore[attr-defined]
    if url is None:
        return FreeRegistrationTarget(event, manifest, thanks_rejected=reason, thanks_host=host)
    return FreeRegistrationTarget(event, url)


# ------------------------------------------------------------------ limits


class SlidingWindowLimiter:
    """Un limite en memoria por clave: ``limit`` eventos cada ``window_s`` segundos.

    Por proceso (el bridge corre un worker de uvicorn). Es la barrera barata
    contra un bot (D4); Turnstile queda para despues.
    """

    def __init__(self, limit: int, window_s: float, *, max_keys: int = 50_000) -> None:
        self.limit = limit
        self.window_s = window_s
        self.max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str, *, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        if len(self._hits) > self.max_keys:
            self._hits.clear()
        hits = self._hits.setdefault(key, deque())
        while hits and current - hits[0] >= self.window_s:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(current)
        return True


# ------------------------------------------------------------------ assets


def _asset(name: str) -> str:
    return resources.files("bridge").joinpath("own_forms_assets", name).read_text(
        encoding="utf-8"
    )


def country_options(countries: tuple[str, ...]) -> list[dict[str, str]]:
    options = []
    for iso in countries:
        code = phonenumbers.country_code_for_region(iso)
        if code:
            options.append(
                {"iso": iso, "nombre": COUNTRY_NAMES.get(iso, iso), "prefijo": str(code)}
            )
    return options


def effective_countries(form: object) -> tuple[str, ...]:
    """Los paises que dibuja el selector del formulario.

    D-PD.1: si el formulario no declara ``paises``, o declara la lista vacia, van
    ``DEFAULT_COUNTRIES`` (lo que dice own-forms-v1). Sin selector, embed.js manda
    ``+`` y los digitos escritos: los 10 digitos de un celular de Mexico salian como
    un numero de Brasil invalido (``+55...``) y la persona no llegaba al checkout.
    Una lista vacia no se lee como «sin selector» porque ese formulario no sirve
    para nadie que escriba su numero sin indicativo.
    D-PD.2: el orden de ``DEFAULT_COUNTRIES``, con Mexico primero.
    D-PD.3: si ``pais`` no esta en ``DEFAULT_COUNTRIES``, va primero, para que el
    selector lo muestre elegido (con lista declarada, el manifiesto ya exige que
    este adentro).
    """

    declared = tuple(form.countries)  # type: ignore[attr-defined]
    if declared:
        return declared
    default = form.default_country  # type: ignore[attr-defined]
    if default in DEFAULT_COUNTRIES:
        return DEFAULT_COUNTRIES
    return (default, *DEFAULT_COUNTRIES)


def render_embed_js(
    form: object, *, submit_url: str, fallback_checkout: str | None = None
) -> str:
    """``embed.js`` con la configuracion del formulario inyectada.

    ``fallback_checkout`` (``fallback_checkout_url``) y ``gracias_url`` son a
    donde sigue la persona si el bridge no contesta 2xx (A del 30/11).
    """

    config = {
        "clave": form.key,  # type: ignore[attr-defined]
        "enviar_url": submit_url,
        "titulo": form.title,  # type: ignore[attr-defined]
        "boton": form.button,  # type: ignore[attr-defined]
        "aclaracion": form.disclaimer,  # type: ignore[attr-defined]
        "links": [
            {"texto": text, "url": url}
            for text, url in form.links  # type: ignore[attr-defined]
        ],
        "pais_por_defecto": form.default_country,  # type: ignore[attr-defined]
        "paises": country_options(effective_countries(form)),
        "zonas": {
            zone: iso
            for iso in effective_countries(form)
            for zone in COUNTRY_TIME_ZONES.get(iso, ())
        },
        "etiquetas": {
            "nombre": "Nombre completo",
            "email": "Correo electrónico",
            "telefono": "WhatsApp",
        },
        "css": _asset("form.css"),
        "usar_core": form.use_core,  # type: ignore[attr-defined]
        "gracias_url": form.thanks_url,  # type: ignore[attr-defined]
        "checkout_respaldo": fallback_checkout,
    }
    free_event = getattr(form, "free_event", False) is True
    if free_event:
        # P7: solo en este formulario; los demas llevan la configuracion de siempre.
        config["evento_libre"] = True
        config["gracias_origenes"] = list(form.origins)  # type: ignore[attr-defined]
    # Seguro dentro de un <script>: sin "</" ni separadores de linea de JS.
    payload = (
        json.dumps(config, ensure_ascii=False)
        .replace("</", "<\\/")
        .replace(" ", "\\u2028")
        .replace(" ", "\\u2029")
    )
    source = _asset("embed.js")
    if source.count(_CONFIG_MARKER) != 1:
        raise RuntimeError("embed.js must contain the config marker exactly once")
    for marker, code in (
        (_FREE_EVENT_BODY_MARKER, _FREE_EVENT_BODY_CODE),
        (_FREE_EVENT_THANKS_MARKER, _FREE_EVENT_THANKS_CODE),
        (_FREE_EVENT_NO_EVENT_MARKER, _FREE_EVENT_NO_EVENT_CODE),
    ):
        if source.count(marker) != 1:
            raise RuntimeError(f"embed.js must contain {marker} exactly once")
        source = source.replace(marker, code if free_event else "")
    return source.replace(_CONFIG_MARKER, payload)


def _html_escape(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#x27;")
    )


def render_page_html(form: object, *, embed_url: str) -> str:
    """La pagina propia: el formulario solo, con su propio ``embed.js``."""

    return (
        _asset("page.html")
        .replace("{{TITULO_PAGINA}}", _html_escape(form.page_title))  # type: ignore[attr-defined]
        .replace("{{CLAVE}}", _html_escape(form.key))  # type: ignore[attr-defined]
        .replace("{{EMBED_URL}}", _html_escape(embed_url))
    )
