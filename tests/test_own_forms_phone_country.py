"""El pais del telefono en los formularios propios (DAN-263).

En Vanessa, 25 de 317 envios quedaron sin registro entre el 18 y el 24/12/2026. El log del
bridge da `reason=telefono phone_region=CO` en personas de Estados Unidos y Reino Unido: el
selector arrancaba en Colombia y `normalizarTelefono` le ponia +57 a todo, tambien a un numero
escrito con su «+44». Telefonos de ejemplo de phonenumbers, de nadie.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import phonenumbers
import pytest

from bridge.ghl_precheckout_adapter import GhlAdapterRejection
from bridge.ghl_precheckout_adapter import _phone as parse_phone
from bridge.own_forms import COUNTRY_NAMES, COUNTRY_TIME_ZONES, render_embed_js
from test_own_forms import att1_with_forms
from test_own_forms_embed import run

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node no esta instalado")
SOURCE = (Path(__file__).parents[1] / "src/bridge/own_forms_assets/embed.js").read_text(encoding="utf-8")
PAISES = ["CO", "MX", "US", "AR", "PE", "CL", "EC", "VE", "GT", "ES", "DO", "CR", "PA", "UY", "BO", "PY",
          "HN", "SV", "NI", "PR", "CA", "GB", "IT", "FR", "DE", "CH"]
OK = {"tipo": "responde", "status": 200, "body": {"status": "received"}}


def vanessa():
    return att1_with_forms([{
        "clave": "att1-org-b",
        "landing_id": "alimenta-tu-tiroides",
        "origenes": ["https://site.metodoraizana.com.mx"],
        "pais": "CO",
        "paises": PAISES,
    }]).own_forms[0]


def mobile(iso: str) -> phonenumbers.PhoneNumber:
    return phonenumbers.example_number_for_type(iso, phonenumbers.PhoneNumberType.MOBILE)


def sent(tmp_path: Path, zone: str, typed: str) -> str:
    out = run(tmp_path, form=vanessa(), telefono=typed, fetch=OK, zone=zone)
    return out["fetches"][0]["cuerpo"]["telefono"]


@pytest.mark.parametrize("iso", ["US", "GB", "CH", "FR", "IT", "ES", "EC", "PA", "MX", "CO", "PE"])
def test_a_national_number_leaves_with_the_country_of_the_device(tmp_path, iso) -> None:
    number = mobile(iso)
    out = sent(tmp_path, COUNTRY_TIME_ZONES[iso][0], str(number.national_number))
    assert parse_phone(out)[1] == str(number.country_code)


@pytest.mark.parametrize("iso", ["GB", "US", "CH", "NL"])
@pytest.mark.parametrize("plus", ["+", "00", " +", "(+", "\u202a+"])
def test_a_number_typed_with_its_country_code_ignores_the_selector(tmp_path, iso, plus) -> None:
    number = mobile(iso)
    out = sent(tmp_path, "America/Bogota", f"{plus}{number.country_code} {number.national_number}")
    assert out == f"+{number.country_code}{number.national_number}"
    parse_phone(out)


@pytest.mark.parametrize("zone", ["UTC", "Asia/Tokyo"])
def test_an_unknown_time_zone_keeps_the_declared_country(tmp_path, zone) -> None:
    out = sent(tmp_path, zone, str(mobile("CO").national_number))
    assert parse_phone(out)[3] == "CO"


def test_the_country_code_without_plus_still_works(tmp_path) -> None:
    number = mobile("CO")
    assert sent(tmp_path, "America/Bogota", f"57{number.national_number}") == f"+57{number.national_number}"


def test_the_bug_a_us_number_under_plus_57_is_refused() -> None:
    with pytest.raises(GhlAdapterRejection):
        parse_phone(f"+57{mobile('US').national_number}")


def test_only_zones_of_offered_countries_travel_and_none_repeats() -> None:
    zones = [z for group in COUNTRY_TIME_ZONES.values() for z in group]
    assert len(zones) == len(set(zones))
    assert set(COUNTRY_TIME_ZONES) == set(COUNTRY_NAMES)
    script = render_embed_js(vanessa(), submit_url="https://bridge.example/f/att1-org-b/enviar")
    config = json.loads(re.search(r"var CONFIG = (\{.*?\});\n", script, re.S).group(1))
    assert set(config["zonas"].values()) == set(PAISES)


def test_the_checkout_of_the_browser_does_not_mix_another_country_code(tmp_path: Path) -> None:
    number = mobile("GB")
    out = run(tmp_path, form=vanessa(), telefono=f"+44 {number.national_number}", zone="America/Bogota",
              fetch={"tipo": "red"})
    assert f"phonenumber=44{number.national_number}" in out["href"]
    assert "phoneac" not in out["href"]
