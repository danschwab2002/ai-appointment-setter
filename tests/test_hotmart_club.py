"""G1-10b: lo que dice Hotmart del acceso de una persona (hotmart-club-read-v1).

Antes de derivar un «no puedo entrar», el bridge lee en Hotmart, con el mail
que el contacto ya tiene en la base (D7: el agente no lo pide), si es alumna
del Club, si entro alguna vez y si tiene una compra aprobada. Lo deja en la
entrada del agente (``hotmart_access``) y, si deriva, en una nota privada.

FIXTURES (los dos son ejemplos de la documentacion, NO capturas):

* ``hotmart_api_club_users_doc_20261212.json``: el ejemplo 200 de
  «Get Students» (code_examples/v1/club/get-club-users-response.md,
  https://developers.hotmart.com/docs/en/v1/club/get-users-club/), leido el
  2026-12-12 de los datos publicos del sitio.
* ``hotmart_api_sales_history_doc_20261212.json``: el ejemplo 200 de
  «Sales History» (code_examples/v1/sales/get-sales-history-response.md,
  https://developers.hotmart.com/docs/en/v1/sales/sales-history/).

DEUDA: capturar con una alumna real, desde el bridge de ATT1 con sus
credenciales (y saber si leen ``/club/`` y cual es el subdominio de su Club).
Lo que se DERIVA de los ejemplos esta marcado en cada prueba: la doc no trae
una alumna que nunca entro, ni una venta aprobada.
"""

from __future__ import annotations

import asyncio
import copy
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from bridge import app as app_module
from bridge.app import Settings, create_app
from bridge.hotmart_api import HotmartApiClient, HotmartApiCredentials
from bridge.hotmart_club import (
    CLUB_READ_ENV,
    CLUB_SUBDOMAIN_ENV,
    CLUB_USERS_PATH,
    HOTMART_ACCESS_CONTEXT_KEY,
    SALES_HISTORY_PATH,
    AccessReading,
    ClubStudent,
    HotmartClubReader,
    access_context_entry,
    access_note_body,
    access_note_marker,
    build_club_reader,
    club_read_enabled,
    epoch_to_datetime,
    mask_email,
    mentions_access,
    parse_approved_purchase,
    parse_club_student,
)
from bridge.supabase import ContactMatch, SupabaseError
from test_handoff_link_note import HANDOFF_REQUEST_ID, _NoteChatwoot, _NoteSupabase
from test_webhook import StubChatwootClient, StubShadowProcessor, _post, _signed_headers
from test_whatsapp_inbound_equivalence import FORM_ID, SECRET, _manifest_settings, _text_webhook

FIXTURES = Path(__file__).parent / "fixtures"
TOKEN = "token-de-prueba-g110b"
SUBDOMAIN = "my_subdomain"  # el valor de prueba de la doc (sandbox)
SECRET_VALUE = "secreto-unico-de-prueba-g110b"


def _doc(name: str) -> dict[str, Any]:
    data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    assert data["_origen"]["clase"] == "sintetico segun doc, no capturado"
    return data["respuestas"]["200"]


CLUB = _doc("hotmart_api_club_users_doc_20261212.json")
SALES = _doc("hotmart_api_sales_history_doc_20261212.json")
BUYER_EMAIL = "user.two@hotmart.com"  # la alumna BUYER, ACTIVE, del ejemplo
SALES_EMAIL = "ian@teste.com"  # el comprador del ejemplo de ventas
SALES_PRODUCT = 2125812


def _approved_sales(email: str = BUYER_EMAIL) -> dict[str, Any]:
    """DERIVADO: el ejemplo de ventas con el estado APPROVED (la doc dice que sin
    filtro devuelve APPROVED y COMPLETE; su ejemplo trae UNDER_ANALISYS) y el
    correo de la alumna del ejemplo del Club."""
    body = copy.deepcopy(SALES)
    body["items"][0]["purchase"]["status"] = "APPROVED"
    body["items"][0]["buyer"]["email"] = email
    return body


def _never_entered_club() -> dict[str, Any]:
    """DERIVADO: la alumna BUYER del ejemplo sin ``first_access_date`` ni
    ``last_access_date`` y con ``access_count`` 0. SUPOSICION: asi se ve una
    alumna que nunca entro (la doc no lo muestra; capturar con una real)."""
    body = copy.deepcopy(CLUB)
    student = body["items"][1]
    del student["first_access_date"]
    del student["last_access_date"]
    student["access_count"] = 0
    return body


class FakeHotmart:
    """Un Hotmart de mentira que contesta con los ejemplos de la doc."""

    def __init__(self, routes: dict[str, httpx.Response]):
        self.routes = routes
        self.calls: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if "oauth/token" in request.url.path:
            return httpx.Response(200, json={"access_token": TOKEN, "expires_in": 172799})
        assert request.method == "GET", "la lectura nunca escribe"
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        response = self.routes.get(request.url.path)
        assert response is not None, f"pedido inesperado: {request.url.path}"
        return response

    def reader(self, product_ids: tuple[int, ...] = ()) -> HotmartClubReader:
        client = HotmartApiClient(
            credentials=HotmartApiCredentials(
                client_id="id", client_secret=SECRET_VALUE, basic="b"
            ),
            transport=httpx.MockTransport(self.handler),
        )
        return HotmartClubReader(client, subdomain=SUBDOMAIN, product_ids=product_ids)

    def api_calls(self) -> list[httpx.Request]:
        return [c for c in self.calls if "oauth/token" not in c.url.path]


def _fake(
    club: httpx.Response | None = None, sales: httpx.Response | None = None
) -> FakeHotmart:
    return FakeHotmart(
        {
            CLUB_USERS_PATH: club or httpx.Response(200, json=CLUB),
            SALES_HISTORY_PATH: sales or httpx.Response(200, json=_approved_sales()),
        }
    )


# --- el flag ------------------------------------------------------------------


def test_flag_off_by_default_and_does_not_open_credentials(tmp_path: Path) -> None:
    assert club_read_enabled({}) is False
    assert club_read_enabled({CLUB_READ_ENV: "false"}) is False
    assert build_club_reader({}, credentials_path=tmp_path / "no-existe") is None
    assert Settings.__dataclass_fields__["hotmart_club_read_enabled"].default is False
    assert "hotmart_club_read_enabled" in app_module.PORTABLE_RUNTIME_BOOLEAN_CAPABILITIES


def test_flag_on_needs_subdomain_and_credentials(tmp_path: Path) -> None:
    creds = tmp_path / "hotmart"
    creds.write_text(
        f"HOTMART_CLIENT_ID=a\nHOTMART_CLIENT_SECRET={SECRET_VALUE}\nHOTMART_BASIC=c\n",
        encoding="utf-8",
    )
    on = {CLUB_READ_ENV: "true"}
    with pytest.raises(ValueError, match="subdomain_missing"):
        build_club_reader(on, credentials_path=creds)
    with pytest.raises(ValueError, match="subdomain_invalid"):
        build_club_reader({**on, CLUB_SUBDOMAIN_ENV: "no vale/"}, credentials_path=creds)
    with pytest.raises(ValueError, match="credentials_path_missing"):
        build_club_reader({**on, CLUB_SUBDOMAIN_ENV: SUBDOMAIN}, credentials_path=None)
    reader = build_club_reader({**on, CLUB_SUBDOMAIN_ENV: SUBDOMAIN}, credentials_path=creds)
    assert isinstance(reader, HotmartClubReader)
    assert SECRET_VALUE not in repr(reader)


# --- lo que dispara la lectura ------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "No puedo entrar al programa",
        "no me llegó el acceso",
        "Olvidé mi contraseña",
        "como ingreso??",
        "me aparece BLOQUEADO",
        "No logro entrar a la área de miembros",
        "Pagué y no tengo acceso",
        "¿Cómo accedo al curso?",
    ],
)
def test_access_messages_trigger_the_read(text: str) -> None:
    assert mentions_access(text)


@pytest.mark.parametrize(
    "text", ["¿Cuánto cuesta?", "¿Cuánto dura el acceso?", "Envíame el enlace", "", None]
)
def test_other_messages_do_not(text: object) -> None:
    assert not mentions_access(text)


# --- el Club (ejemplo de la doc) ------------------------------------------------


def test_the_club_example_reads_the_active_buyer_who_entered() -> None:
    student = parse_club_student(CLUB, BUYER_EMAIL)
    assert student is not None
    assert student.status == "ACTIVE"
    assert student.type == "BUYER"
    assert student.ever_entered is True
    # El ejemplo trae segundos (10 digitos): 1819975825 = 2027-09-03 12:50:25 UTC.
    assert student.last_access_at == datetime(2027, 9, 3, 12, 50, 25, tzinfo=UTC)


def test_the_email_filter_is_partial_so_only_the_exact_email_counts() -> None:
    # La doc: «The value can be the complete email or part of it».
    assert parse_club_student(CLUB, "user@hotmart.com") is None
    assert parse_club_student(CLUB, "two@hotmart.com") is None
    blocked = parse_club_student(CLUB, "user.three@hotmart.com")
    assert blocked is not None and blocked.status == "BLOCKED"


def test_a_student_without_first_access_never_entered() -> None:
    student = parse_club_student(_never_entered_club(), BUYER_EMAIL)
    assert student is not None
    assert student.ever_entered is False
    assert student.last_access_at is None


def test_dates_in_seconds_and_in_milliseconds() -> None:
    assert epoch_to_datetime(1622948400000) == epoch_to_datetime(1622948400)
    assert epoch_to_datetime(0) is None
    assert epoch_to_datetime(None) is None
    assert epoch_to_datetime(True) is None


# --- las ventas (ejemplo de la doc) -----------------------------------------------


def test_the_sales_example_under_analysis_is_not_an_approved_purchase() -> None:
    # El ejemplo de la doc trae UNDER_ANALISYS: no cuenta aunque el filtro diga
    # que solo vienen APPROVED y COMPLETE.
    assert parse_approved_purchase(SALES, SALES_EMAIL, ()) is False


def test_an_approved_purchase_counts_only_with_the_same_email_and_product() -> None:
    body = _approved_sales(SALES_EMAIL)
    assert parse_approved_purchase(body, SALES_EMAIL, ()) is True
    assert parse_approved_purchase(body, SALES_EMAIL, (SALES_PRODUCT,)) is True
    assert parse_approved_purchase(body, SALES_EMAIL, (5071808,)) is False
    assert parse_approved_purchase(body, "otro@teste.com", ()) is False
    complete = copy.deepcopy(body)
    complete["items"][0]["purchase"]["status"] = "COMPLETE"
    assert parse_approved_purchase(complete, SALES_EMAIL, ()) is True


# --- el lector, punta a punta contra el Hotmart de mentira --------------------------


def test_the_reader_asks_the_two_endpoints_with_the_contact_email() -> None:
    fake = _fake()
    reading = asyncio.run(fake.reader((SALES_PRODUCT,)).read("User.Two@Hotmart.com "))

    club_call, sales_call = fake.api_calls()
    assert club_call.url.path == CLUB_USERS_PATH
    assert dict(club_call.url.params) == {"subdomain": SUBDOMAIN, "email": BUYER_EMAIL}
    assert sales_call.url.path == SALES_HISTORY_PATH
    assert dict(sales_call.url.params) == {"buyer_email": BUYER_EMAIL}
    assert reading.club_user is True
    assert reading.student is not None and reading.student.status == "ACTIVE"
    assert reading.approved_purchase is True


def test_one_failed_read_does_not_hide_the_other() -> None:
    fake = _fake(club=httpx.Response(403, json={"error": "unauthorized_client"}))
    reading = asyncio.run(fake.reader().read(BUYER_EMAIL))
    assert reading.club_user is None
    assert reading.club_error == "hotmart_club_users_http_403"
    assert reading.approved_purchase is True

    fake = _fake(sales=httpx.Response(500, json={"error": "internal_server_error"}))
    reading = asyncio.run(fake.reader().read(BUYER_EMAIL))
    assert reading.club_user is True
    assert reading.approved_purchase is None
    assert reading.sales_error == "hotmart_sales_history_http_500"


def test_a_404_is_not_read_as_no_student() -> None:
    fake = _fake(club=httpx.Response(404, json={}))
    reading = asyncio.run(fake.reader().read(BUYER_EMAIL))
    assert reading.club_user is None
    assert reading.club_error == "hotmart_club_users_http_404"


# --- lo que ve el agente y lo que ve el equipo ----------------------------------------


def _reading(**kwargs: Any) -> AccessReading:
    base: dict[str, Any] = {
        "email": BUYER_EMAIL,
        "student": parse_club_student(_never_entered_club(), BUYER_EMAIL),
        "club_read": True,
        "club_error": None,
        "approved_purchase": True,
        "sales_error": None,
    }
    base.update(kwargs)
    return AccessReading(**base)


def test_the_agent_sees_the_state_and_only_the_masked_email() -> None:
    entry = access_context_entry(_reading())
    assert entry == {
        "club_user": True,
        "club_status": "ACTIVE",
        "ever_entered": False,
        "approved_purchase": True,
        "purchase_email": "us***@hotmart.com",
    }
    assert BUYER_EMAIL not in json.dumps(entry)
    assert mask_email("ab@x.com") == "ab***@x.com"


def test_what_could_not_be_read_does_not_reach_the_agent() -> None:
    entry = access_context_entry(
        _reading(student=None, club_read=False, club_error="hotmart_club_users_http_403")
    )
    assert entry == {"approved_purchase": True, "purchase_email": "us***@hotmart.com"}
    assert access_context_entry(
        _reading(student=None, club_read=False, approved_purchase=None)
    ) is None


def test_the_note_tells_the_team_what_hotmart_says() -> None:
    body = access_note_body(_reading())
    assert f"Correo del contacto: {BUYER_EMAIL}" in body
    assert "Club: tiene usuario · estado ACTIVE · entró: nunca." in body
    assert "Compra aprobada con este correo: sí." in body

    entered = ClubStudent("BLOCKED", "BUYER", None, datetime(2026, 12, 1, tzinfo=UTC), 3)
    body = access_note_body(_reading(student=entered, approved_purchase=None, sales_error="x_http_500"))
    assert "estado BLOCKED · entró: sí, última vez 2026-12-01" in body
    assert "Compra aprobada con este correo: no se pudo leer (x_http_500)." in body

    assert "no se pudo buscar en Hotmart" in access_note_body(None, no_email=True)
    assert len(access_note_body(_reading())) < 1800
    assert access_note_marker(HANDOFF_REQUEST_ID).startswith("[supportmagician-derivacion-acceso:")
    with pytest.raises(ValueError):
        access_note_marker("no-es-un-uuid")


# --- el cableado en el bridge -----------------------------------------------------------

ACCESS_HANDOFF = {
    "decision": "handoff",
    "qualification_status": "needs_human",
    "reason_code": "policy_requires_human",
    "reply": "Lo revisa el equipo.",
}
REPLY = {
    "decision": "ask_question",
    "qualification_status": "in_progress",
    "reason_code": "commercial_response",
    "reply": "Te paso el paso a paso.",
}


class _ContactSupabase(_NoteSupabase):
    """La base con el contacto: la forma de PostgREST de contacts (no es un
    payload externo)."""

    def __init__(self, *, email: str | None, lookup_error: bool = False) -> None:
        super().__init__(link=None, identities=(FORM_ID,))
        self.email = email
        self.contact_lookup_error = lookup_error
        self.contact_lookups: list[tuple[str, ...]] = []

    async def find_contact_by_phones(self, phones: tuple[str, ...]) -> ContactMatch | None:
        self.contact_lookups.append(tuple(phones))
        if self.contact_lookup_error:
            raise SupabaseError("find_contact_by_phones_failed: HTTP 503")
        return ContactMatch(
            contact_id="contact-form",
            full_name=None,
            email=self.email,
            phone=FORM_ID,
            contact_permission="allowed",
            lifecycle_status="customer",
            matched_by="phone",
        )


def _settings(tmp_path: Path, *, enabled: bool = True) -> Settings:
    return replace(
        _manifest_settings(tmp_path),
        hotmart_club_read_enabled=enabled,
        hotmart_club_subdomain=SUBDOMAIN,
        # No se abre: el lector va inyectado.
        hotmart_api_credentials_file=tmp_path / "hotmart-no-se-abre",
    )


def _turn(
    tmp_path: Path,
    *,
    text: str,
    proposal: dict[str, object],
    supabase: _ContactSupabase,
    fake: FakeHotmart,
    enabled: bool = True,
) -> tuple[_NoteChatwoot, StubShadowProcessor]:
    webhook, history = _text_webhook(text)
    chatwoot = _NoteChatwoot(messages=list(history))
    shadow = StubShadowProcessor(proposal)
    app = create_app(
        _settings(tmp_path, enabled=enabled),
        chatwoot_client=chatwoot,
        shadow_processor=shadow,
        supabase_client=supabase,  # type: ignore[arg-type]
        hotmart_club_reader=fake.reader(),
    )
    raw_body = json.dumps(webhook, separators=(",", ":")).encode("utf-8")
    response = _post(app, raw_body, _signed_headers(raw_body, secret=SECRET, delivery="g110b"))
    assert response.status_code == 202
    asyncio.run(app.state.chatwoot_worker.run_once())
    return chatwoot, shadow


def test_an_access_question_reaches_the_agent_with_what_hotmart_says(tmp_path: Path) -> None:
    supabase = _ContactSupabase(email=BUYER_EMAIL)
    fake = FakeHotmart(
        {
            CLUB_USERS_PATH: httpx.Response(200, json=_never_entered_club()),
            SALES_HISTORY_PATH: httpx.Response(200, json=_approved_sales()),
        }
    )
    chatwoot, shadow = _turn(
        tmp_path, text="No puedo entrar al programa", proposal=REPLY, supabase=supabase, fake=fake
    )

    [(_, context)] = shadow.calls
    assert context[HOTMART_ACCESS_CONTEXT_KEY] == {
        "club_user": True,
        "club_status": "ACTIVE",
        "ever_entered": False,
        "approved_purchase": True,
        "purchase_email": "us***@hotmart.com",
    }
    # El correo salio del contacto de la base, por el telefono del WhatsApp.
    assert supabase.contact_lookups and FORM_ID in supabase.contact_lookups[0]
    assert chatwoot.notes == []  # sin derivacion, sin nota


def test_a_handoff_after_the_read_leaves_the_note_for_the_team(tmp_path: Path) -> None:
    supabase = _ContactSupabase(email=BUYER_EMAIL)
    chatwoot, _ = _turn(
        tmp_path,
        text="Ya probé el paso a paso y no puedo entrar",
        proposal=ACCESS_HANDOFF,
        supabase=supabase,
        fake=_fake(),
    )

    assert len(supabase.handoff_calls) == 1
    [note] = chatwoot.notes
    assert note["idempotency_marker"] == access_note_marker(HANDOFF_REQUEST_ID)
    assert f"Correo del contacto: {BUYER_EMAIL}" in str(note["note_body"])
    assert "Compra aprobada con este correo: sí." in str(note["note_body"])
    assert chatwoot.events == ["label:automation_paused", "note"]
    assert chatwoot.reply_calls == []


def test_without_email_the_agent_gets_nothing_and_the_team_is_told(tmp_path: Path) -> None:
    supabase = _ContactSupabase(email=None)
    fake = _fake()
    chatwoot, shadow = _turn(
        tmp_path, text="No me llegó el acceso", proposal=ACCESS_HANDOFF, supabase=supabase, fake=fake
    )
    [(_, context)] = shadow.calls
    assert HOTMART_ACCESS_CONTEXT_KEY not in context
    assert fake.api_calls() == []
    [note] = chatwoot.notes
    assert "no se pudo buscar en Hotmart" in str(note["note_body"])


def test_a_message_that_is_not_about_access_reads_nothing(tmp_path: Path) -> None:
    supabase = _ContactSupabase(email=BUYER_EMAIL)
    fake = _fake()
    chatwoot, shadow = _turn(
        tmp_path, text="Quiero que me devuelvan el dinero", proposal=ACCESS_HANDOFF,
        supabase=supabase, fake=fake,
    )
    [(_, context)] = shadow.calls
    assert HOTMART_ACCESS_CONTEXT_KEY not in context
    assert supabase.contact_lookups == []
    assert fake.api_calls() == []
    assert chatwoot.notes == []


def test_a_failed_contact_lookup_leaves_the_agent_as_today(tmp_path: Path) -> None:
    supabase = _ContactSupabase(email=BUYER_EMAIL, lookup_error=True)
    fake = _fake()
    chatwoot, shadow = _turn(
        tmp_path, text="No puedo entrar", proposal=ACCESS_HANDOFF, supabase=supabase, fake=fake
    )
    [(_, context)] = shadow.calls
    assert HOTMART_ACCESS_CONTEXT_KEY not in context
    assert len(supabase.handoff_calls) == 1
    assert chatwoot.notes == []


def test_without_the_flag_nothing_is_read(tmp_path: Path) -> None:
    supabase = _ContactSupabase(email=BUYER_EMAIL)
    fake = _fake()
    chatwoot, shadow = _turn(
        tmp_path, text="No puedo entrar", proposal=ACCESS_HANDOFF, supabase=supabase,
        fake=fake, enabled=False,
    )
    [(_, context)] = shadow.calls
    assert HOTMART_ACCESS_CONTEXT_KEY not in context
    assert supabase.contact_lookups == []
    assert fake.api_calls() == []
    assert chatwoot.notes == []


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"hotmart_club_subdomain": None}, "requires HOTMART_CLUB_SUBDOMAIN"),
        ({"hotmart_api_credentials_file": None}, "requires HOTMART_API_CREDENTIALS_FILE"),
    ],
)
def test_the_flag_without_its_pieces_does_not_start(
    tmp_path: Path, change: dict[str, object], message: str
) -> None:
    settings = replace(_settings(tmp_path), **change)
    with pytest.raises(ValueError, match=message):
        create_app(
            settings,
            chatwoot_client=_NoteChatwoot(messages=[]),
            shadow_processor=StubShadowProcessor(REPLY),
            supabase_client=_ContactSupabase(email=None),  # type: ignore[arg-type]
        )


def test_the_flag_without_a_manifest_does_not_start(tmp_path: Path) -> None:
    settings = Settings(
        webhook_secret=SECRET,
        allowed_jid="5210000000200@s.whatsapp.net",
        capture_dir=tmp_path / "captures",
        max_age_seconds=300,
        hotmart_club_read_enabled=True,
    )
    with pytest.raises(ValueError, match="HOTMART_CLUB_READ_ENABLED requires"):
        create_app(settings, chatwoot_client=StubChatwootClient())
