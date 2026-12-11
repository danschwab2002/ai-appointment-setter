"""Las dos herramientas de lectura del Automation Expert (automation-expert-read-v1).

Contrato: docs/contracts/automation-expert-read-v1.md, «El plugin». Copia el
cliente del molde del copiloto (plugins/operator-correlation-review/tools.py)
con dos cambios: acepta http solo hacia el nombre exacto del bridge que da la
instalacion, con su puerto, y rechaza una respuesta de otro major del contrato.

Solo lee. No sigue redirecciones, corta a los 15 s, valida los parametros antes
de salir a la red y nunca manda un telefono ni un mail: a un lead se lo busca
por numero de conversacion, por el link de pago (del que sale solo el
identificador de la emision) o por nombre.
"""

from __future__ import annotations

from datetime import datetime, timezone
from importlib import import_module
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

CONTRACT_MAJOR = "1"
PROFILE_NAME = "automation-expert"
TIMEOUT_SECONDS = 15
_FLOW_KEY_RE = re.compile(r"[a-z][a-z0-9_]{1,39}")
_ULID_RE = re.compile(r"[0-7][0-9A-HJKMNP-TV-Z]{25}")
# El sck de un link nuestro termina en hermes|v1|<ULID>, con | o ~ y escapado o no.
_LINK_ISSUANCE_RE = re.compile(
    r"hermes(?:~|\||%7[Cc])v1(?:~|\||%7[Cc])([0-7][0-9A-HJKMNP-TV-Z]{25})(?![0-9A-HJKMNP-TV-Z])"
)
_CURSOR_RE = re.compile(r"[A-Za-z0-9_-]{8,400}")
_EMAIL_RE = re.compile(r"[^\s@]+@[^\s@]+")
_LONG_NUMBER_RE = re.compile(r"\d[\d\s\-.()+]{5,}\d")
_PHONE_SEPARATORS = frozenset(" \t\n\r -.()+")
_FREE_TEXT_FIELDS = frozenset({"label", "explanation", "what", "why"})
# Los codigos que el bridge contesta; cualquier otro se cambia por uno generico.
_BRIDGE_ERRORS = frozenset({
    "automation_expert_authentication_required",
    "invalid_flow_key",
    "invalid_lead_ref",
    "invalid_lookup",
    "identifier_not_allowed",
    "limit_out_of_range",
    "invalid_cursor",
    "flow_not_found",
    "lead_not_found",
    "automation_expert_read_unavailable",
    "automation_expert_response_too_large",
    "automation_expert_busy",
    # E-573: los 422 del resumen de resultados (automation-expert-results-v1).
    "dias_invalid",
    "window_conflict",
    "desde_invalid",
    "hasta_invalid",
    "window_empty",
    "window_too_long",
    # G1-06 E1: las ofertas del producto en Hotmart (hotmart-catalog-read-v1 §7).
    "producto_invalid",
    "producto_desconocido",
    "hotmart_product_not_found",
    "hotmart_read_rejected",
    "hotmart_read_unavailable",
})
_DAY_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
# La clave de un producto del manifiesto (instance_manifest._REF).
_PRODUCT_KEY_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,127}")


class _NoRedirectHandler(HTTPRedirectHandler):
    """Rechaza toda redireccion: el token nunca viaja a otro pedido."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        del req, fp, code, msg, headers, newurl
        return None


def _profile_setting(name: str) -> str:
    """Lee del .env del profile (agent.secret_scope), y si no hay Hermes, del entorno."""
    try:
        get_secret = import_module("agent.secret_scope").get_secret
    except ImportError:
        return os.getenv(name, "")
    return get_secret(name, "") or ""


def _validated_base_url() -> str:
    base_url = _profile_setting("AUTOMATION_EXPERT_API_URL").strip().rstrip("/")
    parsed = urlparse(base_url)
    if (
        parsed.hostname is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path
    ):
        raise ValueError("automation_expert_api_url_invalid")
    if parsed.scheme == "https":
        return base_url
    # http solo hacia el nombre exacto del bridge que da la instalacion, con su
    # puerto: un nombre de una sola etiqueta se puede resolver en la tailnet
    # (ndots:0), y ahi el token viajaria en claro a otra maquina.
    internal = _profile_setting("AUTOMATION_EXPERT_INTERNAL_HOST").strip()
    if (
        parsed.scheme == "http"
        and internal
        and parsed.port is not None
        and parsed.netloc == internal
    ):
        return base_url
    raise ValueError("automation_expert_api_url_invalid")


def _api_settings() -> tuple[str, str]:
    base_url = _validated_base_url()
    token = _profile_setting("AUTOMATION_EXPERT_API_TOKEN").strip()
    if len(token) < 32:
        raise ValueError("automation_expert_api_token_invalid")
    return base_url, token


def looks_like_identifier(value: str) -> bool:
    """La misma regla que el bridge: un mail, o siete caracteres numericos seguidos."""
    if _EMAIL_RE.search(value):
        return True
    run = 0
    for character in value:
        if character in _PHONE_SEPARATORS:
            continue
        run = run + 1 if character.isnumeric() else 0
        if run >= 7:
            return True
    return False


def _mask(value: str) -> str:
    value = _EMAIL_RE.sub("<tapado>", value)
    return _LONG_NUMBER_RE.sub(
        lambda match: "<tapado>" if sum(c.isdigit() for c in match.group(0)) >= 7 else match.group(0),
        value,
    )


def _mask_free_text(payload: object) -> object:
    """Tapa un mail o un numero largo solo en los campos de texto libre.

    Nunca toca los campos ya validados como uuid, fecha o numero de
    conversacion: tapar siete digitos seguidos en todo romperia uuids.
    """
    if isinstance(payload, dict):
        return {
            key: (_mask(value) if key in _FREE_TEXT_FIELDS and isinstance(value, str)
                  else _mask_free_text(value))
            for key, value in payload.items()
        }
    if isinstance(payload, list):
        return [_mask_free_text(item) for item in payload]
    return payload


def _request(method: str, path: str, body: dict[str, object] | None = None) -> dict[str, object]:
    try:
        base_url, token = _api_settings()
    except ValueError as exc:
        return {"error": str(exc)}
    headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
    data = None
    if body is not None:
        data = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = Request(f"{base_url}{path}", method=method, data=data, headers=headers)
    try:
        with build_opener(_NoRedirectHandler()).open(request, timeout=TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        try:
            error_payload = json.loads(exc.read().decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, OSError):
            error_payload = None
        detail = error_payload.get("detail") if isinstance(error_payload, dict) else None
        if isinstance(detail, str) and detail in _BRIDGE_ERRORS:
            return {"error": detail}
        if exc.code == 401:
            return {"error": "automation_expert_authentication_required"}
        return {"error": "automation_expert_read_unavailable"}
    except (URLError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError, OSError):
        return {"error": "automation_expert_read_unavailable"}
    if not isinstance(payload, dict):
        return {"error": "automation_expert_response_invalid"}
    version = payload.get("contract_version")
    if not isinstance(version, str) or version.split(".", 1)[0] != CONTRACT_MAJOR:
        return {"error": "automation_expert_contract_unsupported"}
    return _mask_free_text(payload)  # type: ignore[return-value]


def _dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def list_flows(params: dict[str, object], **kwargs: object) -> str:
    """Los flujos de la instancia, o uno solo si se pide su clave."""
    del kwargs
    flow_key = params.get("flow_key")
    if flow_key is None:
        return _dumps(_request("GET", "/internal/automation-expert/v1/flows"))
    if not isinstance(flow_key, str) or not _FLOW_KEY_RE.fullmatch(flow_key):
        return _dumps({"error": "invalid_flow_key"})
    return _dumps(_request("GET", f"/internal/automation-expert/v1/flows/{flow_key}"))


def _lookup_body(params: dict[str, object]) -> dict[str, object]:
    keys = [key for key in ("conversation", "link", "name") if params.get(key) is not None]
    if len(keys) != 1:
        raise ValueError("invalid_lookup")
    key = keys[0]
    value = params[key]
    if key == "conversation":
        if isinstance(value, str):
            text = value.strip().lstrip("#")
            if looks_like_identifier(text):
                raise ValueError("identifier_not_allowed")
            if not re.fullmatch(r"[0-9]{1,6}", text):
                raise ValueError("invalid_lookup")
            value = int(text)
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("invalid_lookup")
        if value >= 1_000_000:
            raise ValueError("identifier_not_allowed")
        if value < 1:
            raise ValueError("invalid_lookup")
        return {"conversation": value}
    if key == "link":
        # Del link sale solo el identificador de la emision: el resto, con su
        # fbclid, no sale del plugin.
        if not isinstance(value, str):
            raise ValueError("invalid_lookup")
        match = _LINK_ISSUANCE_RE.search(value)
        if match is None:
            raise ValueError("invalid_lookup")
        return {"issuance": match.group(1)}
    if not isinstance(value, str):
        raise ValueError("invalid_lookup")
    if looks_like_identifier(value):
        raise ValueError("identifier_not_allowed")
    name = " ".join(value.split())
    if not 3 <= len(name) <= 80:
        raise ValueError("invalid_lookup")
    return {"name": name}


def lead_history(params: dict[str, object], **kwargs: object) -> str:
    """Lo que le paso o le va a pasar a un lead, y por que.

    Con lead_ref va directo a la historia. Con una llave, busca primero: si hay
    varios candidatos, los devuelve para que el agente pregunte cual es.
    """
    del kwargs
    limit = params.get("limit", 50)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        return _dumps({"error": "limit_out_of_range"})
    cursor = params.get("cursor")
    if cursor is not None and (not isinstance(cursor, str) or not _CURSOR_RE.fullmatch(cursor)):
        return _dumps({"error": "invalid_cursor"})
    lead_ref = params.get("lead_ref")
    if lead_ref is not None:
        if any(params.get(key) is not None for key in ("conversation", "link", "name")):
            return _dumps({"error": "invalid_lookup"})
        try:
            lead_ref = str(UUID(str(lead_ref)))
        except ValueError:
            return _dumps({"error": "invalid_lead_ref"})
    else:
        try:
            body = _lookup_body(params)
        except ValueError as exc:
            return _dumps({"error": str(exc)})
        found = _request("POST", "/internal/automation-expert/v1/leads/lookup", body)
        if "error" in found:
            return _dumps(found)
        data = found.get("data")
        if not isinstance(data, dict) or data.get("result") != "found":
            return _dumps(found)
        lead_ref = data.get("lead_ref")
        try:
            lead_ref = str(UUID(str(lead_ref)))
        except ValueError:
            return _dumps({"error": "automation_expert_response_invalid"})
    query = f"?limit={limit}" + (f"&cursor={cursor}" if cursor else "")
    return _dumps(_request("GET", f"/internal/automation-expert/v1/leads/{lead_ref}/history{query}"))


def _drawings_dir() -> Path:
    """La cache de documentos del profile, de donde Hermes adjunta lo que nombra un MEDIA:."""
    try:
        home = Path(import_module("hermes_constants").get_hermes_home())
    except (ImportError, AttributeError):
        home = Path(os.getenv("HERMES_HOME") or tempfile.gettempdir())
    return home / "cache" / "documents" / "automation-expert"


def draw_flow(params: dict[str, object], **kwargs: object) -> str:
    """El dibujo en un HTML listo para adjuntar en Slack: con flow_key solo ese flujo; sin flow_key, todos."""
    del kwargs
    flow_key = params.get("flow_key")
    if flow_key is not None and (not isinstance(flow_key, str) or not _FLOW_KEY_RE.fullmatch(flow_key)):
        return _dumps({"error": "invalid_flow_key"})
    payload = _request("GET", "/internal/automation-expert/v1/flows")
    if "error" in payload:
        return _dumps(payload)
    flows = (payload.get("data") or {}).get("flows") or []  # type: ignore[union-attr]
    keys = [f.get("flow_key") for f in flows if isinstance(f, dict)]
    if flow_key is not None and flow_key not in keys:
        return _dumps({"error": "flow_not_found"})
    dibujo = import_module(f"{__package__}.dibujo" if __package__ else "dibujo")
    html, avisos, errores = dibujo.armar_dibujo(payload, flow_key)
    if html is None:
        return _dumps({"error": "automation_expert_drawing_invalid", "detail": errores[:5]})
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = dibujo.guardar(html, _drawings_dir(), f"flujos-{stamp}.html")  # Slack muestra el nombre: sin la clave
    gaps = payload.get("gaps") or []
    if flow_key is not None:  # los huecos de otro flujo no son de este dibujo
        gaps = [g for g in gaps if not (isinstance(g, dict) and str(g.get("scope", "")).startswith("flow:")
                                        and g.get("scope") != f"flow:{flow_key}")]
    return _dumps({
        "media": f"MEDIA:{path}",
        "flows": [flow_key] if flow_key is not None else keys,
        "read_at": payload.get("database_at"),
        "warnings": avisos,
        "gaps": gaps,
    })


# Las skills del agente (E-349): SKILL.md del profile, en profiles/automation-expert/skills/, que Hermes
# lista en el system prompt. Esta es la unica herramienta para leerlas: el toolset nativo `skills` trae
# tambien `skill_manage`, que escribe, asi que aca se pisa solo `skill_view` y `skill_manage` no existe
# para el agente (docs/contracts/automation-expert-read-v1.md).
SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"
SKILL_CATEGORIES = ("flujos", "ofertas", "medios", "plataformas")  # autonomous-ai-agents/ es de Hermes: no se lee
SKILL_MAX_BYTES = 32 * 1024


def _skill_files() -> dict[str, Path]:
    """Las skills del producto, por nombre."""
    return {path.parent.name: path for category in SKILL_CATEGORIES for path in (SKILLS_DIR / category).glob("*/SKILL.md")}


def skill_view(params: dict[str, object], **kwargs: object) -> str:
    """El contenido de una skill del profile. Solo lee; el nombre se busca en una lista cerrada."""
    del kwargs
    files = _skill_files()
    name = params.get("name")
    if not isinstance(name, str) or name not in files:
        return _dumps({"error": "skill_not_found", "skills": sorted(files)})
    try:
        text = files[name].read_text(encoding="utf-8")
    except OSError:
        return _dumps({"error": "skill_unavailable"})
    if len(text.encode("utf-8")) > SKILL_MAX_BYTES:
        return _dumps({"error": "skill_too_large"})
    return _dumps({"success": True, "name": name, "content": text})


def read_library(params: dict[str, object], **kwargs: object) -> str:
    """El nombre viejo de skill_view, para las sesiones abiertas antes de E-349.

    Hermes reusa el system prompt de una sesion abierta (agent/conversation_loop.py:965), asi que esas
    charlas siguen pidiendo read_library, y los temas de antes se llaman igual que las skills. Se saca
    cuando ninguna instancia tenga sesiones anteriores a E-349 (retention_days, 7 dias despues de subir).
    """
    tema = params.get("tema")
    if isinstance(tema, str) and tema in _skill_files():
        return skill_view({"name": tema}, **kwargs)
    return _dumps({"error": "read_library_moved", "use": "skill_view", "skills": sorted(_skill_files())})


def results_summary(params: dict[str, object], **kwargs: object) -> str:
    """Como venimos: el resumen de resultados del bridge (automation-expert-results-v1).

    Con dias (1 a 90) o con desde/hasta (AAAA-MM-DD); sin nada, los ultimos 7 dias.
    Los parametros se validan antes de salir a la red y viajan solo como fechas o un numero.
    """
    del kwargs
    query: dict[str, str] = {}
    dias = params.get("dias")
    if dias is not None:
        if isinstance(dias, bool) or not isinstance(dias, int) or not 1 <= dias <= 90:
            return _dumps({"error": "dias_invalid"})
        query["dias"] = str(dias)
    for key in ("desde", "hasta"):
        value = params.get(key)
        if value is None:
            continue
        if not isinstance(value, str) or not _DAY_RE.fullmatch(value):
            return _dumps({"error": f"{key}_invalid"})
        query[key] = value
    if "dias" in query and "desde" in query:
        return _dumps({"error": "window_conflict"})
    suffix = "?" + "&".join(f"{k}={v}" for k, v in query.items()) if query else ""
    return _dumps(_request("GET", f"/internal/automation-expert/v1/resultados/resumen{suffix}"))


def read_hotmart_offers(params: dict[str, object], **kwargs: object) -> str:
    """Las ofertas del producto en Hotmart y su estado para la instancia (G1-06 E1).

    Sin producto, el principal. Cada oferta sale declarada (en el manifiesto),
    no_sumable (la instancia la deja afuera a proposito) o sumable. Solo lee: con
    HOTMART_CATALOG_READ_ENABLED apagado el bridge contesta 404 y el agente dice
    que no pudo leer.
    """
    del kwargs
    producto = params.get("producto")
    if producto is None:
        return _dumps(_request("GET", "/internal/automation-expert/v1/hotmart/ofertas"))
    if not isinstance(producto, str) or not _PRODUCT_KEY_RE.fullmatch(producto):
        return _dumps({"error": "producto_invalid"})
    return _dumps(_request("GET", f"/internal/automation-expert/v1/hotmart/ofertas?producto={producto}"))
