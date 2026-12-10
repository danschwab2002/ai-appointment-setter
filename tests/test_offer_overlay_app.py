"""El cableado de la capa de ofertas sumadas en ``create_app`` (G1-06 E3).

Con ``AGENT_OFFER_ADDITIONS_ENABLED`` el arranque lee el binding con la v2 y deja
las sumadas en la capa que suman las configs de cada producto; sin el flag no
hay capa y nadie llama a la v2.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_agent_offer_routes import Db, _store
from test_agent_product_routes import CHANGE
from test_flow_approval_page import ATT1, ORIGIN, FakeChatwoot, _settings
from test_hotmart_offers_read import FakeHotmart
from test_offer_overlay import CON, PRUEBA, _prueba

from bridge.app import create_app
from bridge.commercial_ally import CommercialAllyConfig
from bridge.hotmart_catalog import CATALOG_READ_ENV
from bridge.instance_manifest import InstanceManifest


class _Supabase:
    """Solo las dos lecturas del binding: la v2 contesta la fila de la base con si2c5i2i sumada."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.declared = InstanceManifest.from_toml_file(CON).to_commercial_ally_config()

    async def resolve_commercial_ally_runtime_binding(self, config: CommercialAllyConfig) -> CommercialAllyConfig:
        self.calls.append("v1")
        return config

    async def resolve_commercial_ally_runtime_binding_v2(self, config: CommercialAllyConfig) -> tuple[Any, ...]:
        self.calls.append("v2")
        return self.declared, (_prueba(self.declared),)

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"unexpected supabase call: {name}")


def _app(enabled: bool) -> tuple[Any, _Supabase]:
    supabase = _Supabase()
    settings = _settings(**CHANGE, agent_offer_additions_enabled=enabled)
    app = create_app(settings, supabase_client=supabase,  # type: ignore[arg-type]
                     chatwoot_client=FakeChatwoot(), agent_offer_store=_store(Db()),  # type: ignore[arg-type]
                     agent_offer_reader=FakeHotmart().reader())
    return app, supabase


def test_with_the_flag_the_start_fills_the_layer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    credentials = tmp_path / "hotmart"
    credentials.write_text("HOTMART_CLIENT_ID=a\nHOTMART_CLIENT_SECRET=b\nHOTMART_BASIC=c\n", encoding="utf-8")
    monkeypatch.setenv("HOTMART_API_CREDENTIALS_FILE", str(credentials))
    monkeypatch.setenv(CATALOG_READ_ENV, "true")
    monkeypatch.setenv("INSTANCE_MANIFEST_PATH", str(ATT1 / "instancia.toml"))
    app, supabase = _app(True)
    refresher = app.state.offer_overlay_refresher
    assert refresher is not None
    (config,) = refresher._configs()
    assert PRUEBA not in config.accepted_offer_codes
    with TestClient(app, base_url=ORIGIN) as client:
        assert supabase.calls[:1] == ["v2"] and "v1" not in supabase.calls
        assert refresher.overlay.codes("att1") == (PRUEBA,)
        assert config.accepted_offer_codes == (*replace(config, overlay=None).accepted_offer_codes, PRUEBA)
        assert config.offer_landing("metodoraizana", "prueba-lanzamiento") is None
        assert refresher.count() == 1
        ready = client.get("/ready")
        assert ready.status_code == 200 and ready.json()["offer_additions"] == "sumadas:1"
        assert supabase.calls == ["v2", "v2"]


def test_without_the_flag_there_is_no_layer() -> None:
    app, supabase = _app(False)
    assert app.state.offer_overlay_refresher is None
    with TestClient(app, base_url=ORIGIN) as client:
        ready = client.get("/ready")
    assert ready.status_code == 200 and "offer_additions" not in ready.json()
    assert supabase.calls == ["v1"]
    assert replace(_settings()).commercial_ally_config.overlay is None
