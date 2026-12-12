"""Lo que dice Hotmart del acceso de una persona (G1-10b, hotmart-club-read-v1).

Antes de derivar un «no puedo entrar», el agente sabe tres cosas, leidas en
Hotmart con el mail que ya tiene el contacto en la base (D7: el agente nunca
pide el correo):

1. si es alumna del Club (el area de miembros del producto) y en que estado;
2. si entro alguna vez;
3. si tiene una compra aprobada con ese correo.

Con eso decide mejor (SOUL comun, «Es cliente»): alumna que nunca entro, el
paso a paso; sin compra aprobada, el plazo de su medio o derivar; si algo no
cierra, derivar. Y al derivar, el equipo recibe el mismo dato en una nota
privada, para no tener que buscarlo en el panel.

**Solo lectura.** Dos ``GET`` (documentacion publica de Hotmart, leida el
2026-12-12):

- ``GET /club/api/v1/users?subdomain=<sub>&email=<mail>``
  (https://developers.hotmart.com/docs/en/v1/club/get-users-club/):
  ``items[]`` con ``email``, ``status`` (``ACTIVE``, ``BLOCKED``,
  ``BLOCKED_BY_OWNER``, ``OVERDUE``), ``type``, ``role``,
  ``first_access_date``, ``last_access_date``, ``access_count``,
  ``purchase_date``. ``subdomain`` es obligatorio (422 sin el) y ``email``
  acepta una parte del correo: por eso se exige el correo igual en la
  respuesta.
- ``GET /payments/api/v1/sales/history?buyer_email=<mail>``
  (https://developers.hotmart.com/docs/en/v1/sales/sales-history/): sin filtro
  de estado devuelve solo ``APPROVED`` y ``COMPLETE``; igual se exige el estado
  en la respuesta, y el producto entre los de la instancia.

**[sin verificar contra una respuesta real]:** los fixtures son los ejemplos
de la documentacion (``tests/fixtures/hotmart_api_club_users_doc_20261212.json``
y ``..._sales_history_doc_20261212.json``). Deuda: capturar con una alumna real
desde el bridge de ATT1, y saber si sus credenciales leen ``/club/`` y cual es
el ``subdomain`` de su Club. Dos cosas que la doc no aclara y el codigo tolera:
las fechas del Club vienen en segundos en el ejemplo (las de ventas en
milisegundos), y no hay ejemplo de una alumna que nunca entro (se toma como
nunca: sin ``first_access_date``, o en 0, o ``access_count`` 0).

**Apagado por defecto.** ``HOTMART_CLUB_READ_ENABLED`` decide si
``build_club_reader`` arma un lector; apagado devuelve ``None`` sin abrir el
archivo de credenciales. Prendido exige ``HOTMART_CLUB_SUBDOMAIN`` y
``HOTMART_API_CREDENTIALS_FILE`` (las mismas credenciales del cupon y del
catalogo).

Reusa ``HotmartApiClient`` (token cacheado e invalidado ante un 401, 429 y 5xx
como transitorios, errores sin URL ni cuerpo). Ningun correo sale al log.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from bridge.hotmart_api import (
    HotmartApiClient,
    HotmartApiError,
    HotmartPermanentError,
    HotmartTransientError,
    load_hotmart_api_credentials,
)

CLUB_READ_ENV = "HOTMART_CLUB_READ_ENABLED"
CLUB_SUBDOMAIN_ENV = "HOTMART_CLUB_SUBDOMAIN"

CLUB_USERS_PATH = "/club/api/v1/users"
SALES_HISTORY_PATH = "/payments/api/v1/sales/history"

# La clave de la entrada del agente (SOUL comun, «Entrada»).
HOTMART_ACCESS_CONTEXT_KEY = "hotmart_access"

HOTMART_ACCESS_NOTE_MARKER_PREFIX = "[supportmagician-derivacion-acceso:"

CLUB_STATUSES = frozenset({"ACTIVE", "BLOCKED", "BLOCKED_BY_OWNER", "OVERDUE"})
APPROVED_STATUSES = frozenset({"APPROVED", "COMPLETE"})

_TRUE = frozenset({"1", "true", "yes", "on"})
# El nombre del subdominio del Club, como lo define la administracion del
# Club: letras, numeros, guiones y guion bajo (el de sandbox es
# ``my_subdomain``).
_SUBDOMAIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}")
_EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s]{1,253}\.[^@\s]{1,63}")
_REQUEST_ID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
# Una fecha de la API: en segundos (10 digitos, el ejemplo del Club) o en
# milisegundos (13, las ventas). De ahi para arriba son milisegundos.
_MS_THRESHOLD = 100_000_000_000

# Lo que dispara la lectura: el mensaje habla del acceso. Se compara sin
# tildes y en minusculas. Default para revisar: la lista es corta a proposito
# (una lectura de mas no rompe nada; una de menos deja al agente como hoy).
# «acceso» a secas no: «¿cuánto dura el acceso?» es una pregunta de compra.
_ACCESS_PHRASES = (
    "mi acceso",
    "sin acceso",
    "no tengo acceso",
    "accedo",
    "acceder",
    "accesar",
    "no puedo entrar",
    "no logro entrar",
    "no me deja entrar",
    "como entro",
    "como ingreso",
    "no puedo ingresar",
    "no me deja ingresar",
    "contrasena",
    "iniciar sesion",
    "inicio de sesion",
    "area de miembros",
    "no me llego",
    "no me ha llegado",
    "no me llega",
    "bloqueado",
    "bloqueada",
)


def club_read_enabled(env: Mapping[str, str]) -> bool:
    """El flag, leido de un mapping (el entorno del proceso o un dict de test)."""
    value = env.get(CLUB_READ_ENV, "")
    return isinstance(value, str) and value.strip().lower() in _TRUE


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def mentions_access(text: Any) -> bool:
    """Si el mensaje habla del acceso al programa (dispara la lectura)."""
    if not isinstance(text, str) or not text.strip():
        return False
    folded = " ".join(_fold(text).split())
    return any(phrase in folded for phrase in _ACCESS_PHRASES)


def normalize_email(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    email = value.strip().lower()
    return email if _EMAIL.fullmatch(email) else None


def mask_email(email: str) -> str:
    """``ma***@gmail.com``: lo que puede ver el agente y decirle a la persona."""
    local, _, domain = email.partition("@")
    return f"{local[:2]}***@{domain}"


def _optional_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def epoch_to_datetime(value: Any) -> datetime | None:
    """Una fecha de Hotmart, en segundos o milisegundos; 0 o nada es ``None``."""
    number = _optional_int(value)
    if number is None or number <= 0:
        return None
    seconds = number / 1000 if number >= _MS_THRESHOLD else number
    try:
        return datetime.fromtimestamp(seconds, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


@dataclass(frozen=True)
class ClubStudent:
    """Una alumna del Club, sin nombre ni ids."""

    status: str | None
    type: str | None
    first_access_at: datetime | None
    last_access_at: datetime | None
    access_count: int | None

    @property
    def ever_entered(self) -> bool:
        if self.first_access_at is not None:
            return True
        return self.access_count is not None and self.access_count > 0


@dataclass(frozen=True)
class AccessReading:
    """Lo leido para un correo. ``None`` en una parte = no se pudo leer.

    ``club_error`` y ``sales_error`` son codigos cortos, sin datos.
    """

    email: str
    student: ClubStudent | None
    club_read: bool
    club_error: str | None
    approved_purchase: bool | None
    sales_error: str | None

    @property
    def club_user(self) -> bool | None:
        if not self.club_read:
            return None
        return self.student is not None


def parse_club_student(body: Any, email: str) -> ClubStudent | None:
    """La alumna con ese correo exacto, o ``None``.

    El filtro ``email`` de Hotmart acepta una parte del correo: se descartan los
    que no son iguales. Si hay mas de una fila igual (otra clase), manda la
    activa y, entre iguales, la que entro.
    """
    items = body.get("items") if isinstance(body, dict) else None
    if items is None:
        return None
    if not isinstance(items, list):
        raise HotmartTransientError("hotmart_club_users_invalid_shape")
    matches: list[ClubStudent] = []
    for item in items:
        if not isinstance(item, dict) or normalize_email(item.get("email")) != email:
            continue
        status = item.get("status")
        kind = item.get("type")
        matches.append(
            ClubStudent(
                status=status if isinstance(status, str) and status else None,
                type=kind if isinstance(kind, str) and kind else None,
                first_access_at=epoch_to_datetime(item.get("first_access_date")),
                last_access_at=epoch_to_datetime(item.get("last_access_date")),
                access_count=_optional_int(item.get("access_count")),
            )
        )
    if not matches:
        return None
    matches.sort(key=lambda s: (s.status != "ACTIVE", not s.ever_entered))
    return matches[0]


def parse_approved_purchase(
    body: Any, email: str, product_ids: Iterable[int]
) -> bool:
    """Si hay una compra ``APPROVED`` o ``COMPLETE`` con ese correo exacto y de
    un producto de la instancia (sin productos conocidos, de cualquiera)."""
    items = body.get("items") if isinstance(body, dict) else None
    if items is None:
        return False
    if not isinstance(items, list):
        raise HotmartTransientError("hotmart_sales_history_invalid_shape")
    wanted = set(product_ids)
    for item in items:
        if not isinstance(item, dict):
            continue
        buyer = item.get("buyer")
        purchase = item.get("purchase")
        product = item.get("product")
        if not isinstance(buyer, dict) or not isinstance(purchase, dict):
            continue
        if normalize_email(buyer.get("email")) != email:
            continue
        if purchase.get("status") not in APPROVED_STATUSES:
            continue
        if wanted:
            product_id = _optional_int(product.get("id")) if isinstance(product, dict) else None
            if product_id not in wanted:
                continue
        return True
    return False


class HotmartClubReader:
    """Lee el Club y las ventas con un ``HotmartApiClient`` ya armado."""

    def __init__(
        self,
        client: HotmartApiClient,
        *,
        subdomain: str,
        product_ids: Iterable[int] = (),
    ) -> None:
        if not isinstance(subdomain, str) or _SUBDOMAIN.fullmatch(subdomain) is None:
            raise ValueError("hotmart_club_subdomain_invalid")
        self._client = client
        self._subdomain = subdomain
        self._product_ids = tuple(
            product_id for product_id in product_ids if isinstance(product_id, int)
        )

    def __repr__(self) -> str:
        return "HotmartClubReader(<redacted>)"

    async def _get_json(self, path: str, params: dict[str, str], operation: str) -> Any:
        response = await self._client._api(
            "GET", path, params=params, operation=operation
        )
        # Todo lo que no es 200 es «no se pudo leer», un 404 incluido: la doc no
        # lo documenta, y tomarlo como lista vacia diria «no es alumna» sin
        # saberlo.
        if response.status_code != 200:
            raise HotmartPermanentError(
                f"{operation}_http_{response.status_code}",
                status_code=response.status_code,
            )
        try:
            return response.json()
        except ValueError:
            raise HotmartTransientError(f"{operation}_invalid_json") from None

    async def read_student(self, email: str) -> ClubStudent | None:
        body = await self._get_json(
            CLUB_USERS_PATH,
            {"subdomain": self._subdomain, "email": email},
            "hotmart_club_users",
        )
        return parse_club_student(body, email)

    async def has_approved_purchase(self, email: str) -> bool:
        body = await self._get_json(
            SALES_HISTORY_PATH,
            {"buyer_email": email},
            "hotmart_sales_history",
        )
        return parse_approved_purchase(body, email, self._product_ids)

    async def read(self, email: str) -> AccessReading:
        """Las dos lecturas; la falla de una no tapa la otra."""
        normalized = normalize_email(email)
        if normalized is None:
            raise ValueError("hotmart_club_email_invalid")
        student: ClubStudent | None = None
        club_read = False
        club_error: str | None = None
        try:
            student = await self.read_student(normalized)
            club_read = True
        except HotmartApiError as exc:
            club_error = exc.code
        approved: bool | None = None
        sales_error: str | None = None
        try:
            approved = await self.has_approved_purchase(normalized)
        except HotmartApiError as exc:
            sales_error = exc.code
        return AccessReading(
            email=normalized,
            student=student,
            club_read=club_read,
            club_error=club_error,
            approved_purchase=approved,
            sales_error=sales_error,
        )


def access_context_entry(reading: AccessReading) -> dict[str, object] | None:
    """La entrada ``hotmart_access`` del agente, o ``None`` si no se leyo nada.

    El correo va enmascarado y la fecha del ultimo acceso queda para la nota
    del equipo. Lo que no se pudo leer no viaja: el agente no confunde «no se
    pudo leer» con «no es alumna».
    """
    entry: dict[str, object] = {}
    if reading.club_read:
        student = reading.student
        entry["club_user"] = student is not None
        if student is not None:
            entry["club_status"] = student.status
            entry["ever_entered"] = student.ever_entered
    if reading.approved_purchase is not None:
        entry["approved_purchase"] = reading.approved_purchase
    if not entry:
        return None
    entry["purchase_email"] = mask_email(reading.email)
    return entry


def _yes_no(value: bool | None) -> str:
    if value is None:
        return "no se pudo leer"
    return "sí" if value else "no"


def access_note_body(reading: AccessReading | None, *, no_email: bool = False) -> str:
    """La nota privada para el equipo al derivar. Texto fijo.

    Lleva el correo entero: es el que el equipo busca en el panel de Hotmart
    para reenviar el acceso (Usuarios del producto, tres puntos, Reenviar
    acceso). La nota es privada y nunca le llega a la persona.
    """
    header = "Lo que dice Hotmart del acceso de esta persona (leído al derivar):"
    if no_email or reading is None:
        return (
            f"{header}\nEl contacto no tiene un correo en la base: no se pudo "
            "buscar en Hotmart. El agente no se lo pide (D7)."
        )
    lines = [header, f"Correo del contacto: {reading.email}"]
    if not reading.club_read:
        lines.append(f"Club: no se pudo leer ({reading.club_error or 'error'}).")
    elif reading.student is None:
        lines.append("Club: no tiene usuario con este correo.")
    else:
        student = reading.student
        if student.ever_entered and student.last_access_at is not None:
            entered = f"sí, última vez {student.last_access_at.date().isoformat()}"
        elif student.ever_entered:
            entered = "sí"
        else:
            entered = "nunca"
        lines.append(
            f"Club: tiene usuario · estado {student.status or 'sin dato'} · entró: {entered}."
        )
    purchase = _yes_no(reading.approved_purchase)
    if reading.approved_purchase is None and reading.sales_error:
        purchase = f"no se pudo leer ({reading.sales_error})"
    lines.append(f"Compra aprobada con este correo: {purchase}.")
    return "\n".join(lines)


def access_note_marker(handoff_request_id: str) -> str:
    """El marcador de idempotencia: una nota por derivacion."""
    if not isinstance(handoff_request_id, str) or not _REQUEST_ID_RE.fullmatch(
        handoff_request_id
    ):
        raise ValueError("handoff_request_id must be a lowercase uuid")
    return f"{HOTMART_ACCESS_NOTE_MARKER_PREFIX}{handoff_request_id}]"


def build_club_reader(
    env: Mapping[str, str],
    *,
    credentials_path: Path | str | None,
    product_ids: Iterable[int] = (),
    transport: httpx.AsyncBaseTransport | None = None,
    api_base_url: str | None = None,
) -> HotmartClubReader | None:
    """El lector, o ``None`` con el flag apagado.

    Apagado no abre el archivo de credenciales ni arma un cliente. Prendido,
    sin subdominio o sin ruta de credenciales, falla con un codigo corto: el
    bridge no arranca a medias.
    """
    if not club_read_enabled(env):
        return None
    subdomain = (env.get(CLUB_SUBDOMAIN_ENV) or "").strip()
    if not subdomain:
        raise ValueError("hotmart_club_subdomain_missing")
    if _SUBDOMAIN.fullmatch(subdomain) is None:
        raise ValueError("hotmart_club_subdomain_invalid")
    if credentials_path is None or not str(credentials_path).strip():
        raise ValueError("hotmart_club_credentials_path_missing")
    credentials = load_hotmart_api_credentials(credentials_path)
    kwargs: dict[str, Any] = {"credentials": credentials, "transport": transport}
    if api_base_url is not None:
        kwargs["api_base_url"] = api_base_url
    return HotmartClubReader(
        HotmartApiClient(**kwargs), subdomain=subdomain, product_ids=product_ids
    )
