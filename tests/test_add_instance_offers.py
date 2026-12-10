"""scripts/add_instance_offers.py and migration 20261028000300, without a database (E-163).

The end to end run, on a real PostgreSQL, is
tests/sql/followup_engine/real_postgres_add_instance_offers.py; the chain with a
case in flight, a stored event and a new cart, on PGlite, is
tests/sql/followup_engine/validate_pilot_scope_offer_append.mjs. Here: what the
script reads from the manifest, what it refuses before touching the base, and
that its prediction of ``/ready`` is the comparison of the bridge.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import io
import json
import re
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from bridge.commercial_ally import CommercialAllyConfig
from bridge.instance_manifest import InstanceManifest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("add_instance_offers", ROOT / "scripts/add_instance_offers.py")
assert SPEC and SPEC.loader
script = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = script
SPEC.loader.exec_module(script)

MANIFEST = (ROOT / "tests/fixtures/instances/maribel/instancia.toml").read_text(encoding="utf-8")
MIGRATION = ROOT / "supabase/migrations/20261028000300_pilot_scope_offer_append_v1.sql"
ORG = ('[[hotmart.ofertas]]\ncodigo = "mmliigg5"\nsite = "elprotocolo"\nlanding_id = "epma-vsl-org-a"\n'
       'url = "https://www.elprotocolo.net/epma/evg/vsl/org-a"\norigen = "organico"\n\n')


def manifest(tmp_path: Path, extra: str = ORG, text: str = MANIFEST) -> Path:
    path = tmp_path / "instancia.toml"
    path.write_text(text.replace("\n[chatwoot]\n", "\n" + extra + "[chatwoot]\n", 1), encoding="utf-8")
    return path


def row_of(config: CommercialAllyConfig) -> dict[str, object]:
    """The row as resolve_commercial_ally_runtime_binding returns it through to_jsonb."""
    row: dict[str, object] = dataclasses.asdict(config)
    row["additional_offer_codes"] = list(config.additional_offer_codes)
    row["additional_offer_landings"] = [dataclasses.asdict(item) for item in config.additional_offer_landings]
    row["product_price"] = float(config.product_price)
    row.update(status="active", created_at="2026-10-26T00:00:00Z", updated_at="2026-10-26T00:00:00Z")
    return row


def test_the_manifest_gives_the_binding_with_the_offer_and_its_landing(tmp_path: Path) -> None:
    targets = script.load_targets(manifest(tmp_path), ["mmliigg5"])
    assert len(targets) == 1
    config, mine = targets[0]
    assert mine == ["mmliigg5"]
    assert config.offer_code == "u8ikyx78" and config.binding_version == 2
    assert config.additional_offer_codes == ("mmliigg5",)
    assert config.additional_offer_landings[0].page_path == "/epma/evg/vsl/org-a"
    plan = script.build_plan(targets)
    assert plan[0]["offers"] == [{"offer_code": "mmliigg5", "landing_id": "epma-vsl-org-a"}]


@pytest.mark.parametrize(("offers", "reason"), [
    (["zzzz9999"], "no esta en el manifiesto"),
    (["u8ikyx78"], "oferta por defecto"),
])
def test_it_refuses_what_is_not_an_additional_offer_of_the_manifest(tmp_path: Path, offers, reason) -> None:
    with pytest.raises(script.Refused, match=reason):
        script.load_targets(manifest(tmp_path), offers)


def test_it_refuses_a_manifest_that_does_not_validate(tmp_path: Path) -> None:
    broken = ORG.replace('landing_id = "epma-vsl-org-a"', 'landing_id = "epma-vsl-ads-a"')
    with pytest.raises(script.Refused, match="el manifiesto no valida"):
        script.load_targets(manifest(tmp_path, broken), ["mmliigg5"])


def test_the_base_has_to_be_the_new_manifest_without_the_offers(tmp_path: Path) -> None:
    targets = script.load_targets(manifest(tmp_path), ["mmliigg5"])
    config = targets[0][0]
    before = script._without(config, ["mmliigg5"])
    current = {"bindings": [{"funnel_ref": "maribel", "row": row_of(before)}]}
    plan = script.build_plan(targets)
    script.check_current(targets, current, plan)
    assert plan[0]["old_codes"] == [] and plan[0]["old_landings"] == []
    # Ya aplicado: tampoco frena (no hay nada que sumar).
    plan = script.build_plan(targets)
    script.check_current(targets, {"bindings": [{"funnel_ref": "maribel", "row": row_of(config)}]}, plan)
    assert plan[0]["old_codes"] == ["mmliigg5"]
    # Otro precio en la base: no es una oferta nueva.
    drifted = dataclasses.replace(before, product_price=Decimal("1497"))
    with pytest.raises(script.Refused, match="difiere en product_price"):
        script.check_current(targets, {"bindings": [{"funnel_ref": "maribel", "row": row_of(drifted)}]},
                             script.build_plan(targets))
    with pytest.raises(script.Refused, match="no esta activo"):
        script.check_current(targets, {"bindings": [{"funnel_ref": "maribel", "row": None, "status": "retired"}]},
                             script.build_plan(targets))


def test_an_offer_removed_or_reordered_in_the_manifest_is_refused(tmp_path: Path) -> None:
    second = ORG.replace("mmliigg5", "s4y32uzp").replace("epma-vsl-org-a", "epma-ret-ads-a1").replace(
        "vsl/org-a", "ret/ads-a1")
    # El manifiesto pone s4y32uzp ANTES de mmliigg5, que la base ya tiene: lo nuevo no va al final.
    targets = script.load_targets(manifest(tmp_path, second + ORG), ["s4y32uzp"])
    assert script._without(targets[0][0], ["s4y32uzp"]).additional_offer_codes == ("mmliigg5",)
    # La base con otra oferta que el manifiesto ya no declara: no es sumar.
    other = script.load_targets(manifest(tmp_path, ORG.replace("mmliigg5", "o11h7tn3")), ["o11h7tn3"])[0][0]
    with pytest.raises(script.Refused, match="difiere en additional_offer_codes"):
        script.check_current(targets, {"bindings": [{"funnel_ref": "maribel", "row": row_of(other)}]},
                             script.build_plan(targets))


def test_the_prediction_is_the_comparison_of_the_bridge(tmp_path: Path) -> None:
    config = script.load_targets(manifest(tmp_path), ["mmliigg5"])[0][0]
    assert script.predicted_ready([(config, ["mmliigg5"])], [{"funnel_ref": "maribel", "row": row_of(config)}]) == []
    before = script._without(config, ["mmliigg5"])
    failures = script.predicted_ready([(config, ["mmliigg5"])], [{"funnel_ref": "maribel", "row": row_of(before)}])
    assert failures and "additional_offer_codes" in failures[0]
    # El bridge lee la fila con la misma funcion (SupabaseClient.resolve_commercial_ally_runtime_binding).
    supabase = (ROOT / "src/bridge/supabase.py").read_text(encoding="utf-8")
    assert "CommercialAllyConfig.from_binding_row(row)" in supabase
    assert CommercialAllyConfig.from_binding_row(row_of(config)) == config
    with pytest.raises(ValueError):
        CommercialAllyConfig.from_binding_row({key: value for key, value in row_of(config).items()
                                               if key != "inbound_scope_version"})


class FakeOps:
    def __init__(self) -> None:
        self.out = io.StringIO()


def test_usage_errors_do_not_touch_the_base(tmp_path: Path) -> None:
    ops = FakeOps()
    code = script.main(["--manifiesto", str(manifest(tmp_path)), "--ofertas", "mmliigg5"], ops=ops)  # type: ignore[arg-type]
    assert code == script.EXIT_USAGE and "--quien" in ops.out.getvalue()
    with pytest.raises(SystemExit):
        script.main(["--manifiesto", str(manifest(tmp_path)), "--ofertas", "bad code", "--quien", "dan"])
    with pytest.raises(script.Refused, match="CONTENEDOR_DB"):
        script.Config.from_env({})


def test_the_sql_carries_no_value_in_its_text() -> None:
    for sql in (script.SQL_READ, script.SQL_APPLY):
        assert "pg_temp._args" in sql
        for literal in ("lancemos", "maribel", "mmliigg5", "u8ikyx78"):
            assert literal not in sql
    # La escritura vive en la base, una sola copia (20261210200000): el script solo la llama.
    assert "select public._append_instance_offers(" in script.SQL_APPLY
    assert "add_offer_function_missing" in script.SQL_APPLY
    body = (ROOT / "supabase/migrations/20261210200000_instance_offer_publish_v1.sql").read_text(
        encoding="utf-8").split("create function public._append_instance_offers(", 1)[1].split("\n$function$;", 1)[0]
    # Cada scope del piloto se edita en su version, pedido para esa fila, y ningun control se toca.
    assert "set_config('pilot_scope.offer_append', v_s.scope_key || '/' || v_s.version, true)" in body
    for literal in ("lancemos", "maribel", "mmliigg5", "u8ikyx78"):
        assert literal not in body
    assert "pilot_runtime_controls set" not in body
    assert "set_lancemos_pilot_runtime_state" not in body
    assert "activate_lancemos_pilot_scope_version" not in body
    assert "insert into public.commercial_ally_runtime_bindings" not in body
    assert "insert into public.pilot_scope_versions" not in body


def test_the_migration_only_opens_the_append_and_is_one_transaction() -> None:
    sql = MIGRATION.read_text(encoding="utf-8")
    code = re.sub(r"--[^\n]*", "", sql)
    assert "\nbegin;\n" in sql and sql.rstrip().endswith("commit;")
    assert code.count("create or replace function") == 1
    assert "create or replace function public.validate_pilot_scope_version()" in code
    assert "current_setting('pilot_scope.offer_append', true)" in code
    assert "(to_jsonb(new) - 'additional_offer_codes' - 'updated_at')" in code
    # Las demas ramas del trigger son las de 20260810000100, sin cambios.
    original = (ROOT / "supabase/migrations/20260810000100_lancemos_pilot_boundary.sql").read_text(encoding="utf-8")
    body = original.split("create or replace function public.validate_pilot_scope_version()", 1)[1].split(
        "$function$;", 1)[0]
    mine = code.split("create or replace function public.validate_pilot_scope_version()", 1)[1].split(
        "$function$;", 1)[0]
    without_append = re.sub(r"\n\s*if coalesce\(current_setting.*?end if;\n", "\n", mine, flags=re.S)
    assert re.sub(r"\s+", " ", without_append) == re.sub(r"\s+", " ", body)
    names = sorted(path.name for path in MIGRATION.parent.glob("*.sql"))
    # Despues va la compra con nuestro link (20261028000400, E-169).
    assert names[-76] == MIGRATION.name
    # El doble caso del carrito (20261030000100, E-204): la admision nativa y el planificador del carrito.
    # El pago rechazado nativo (20261030000200, E-207): el disparador pago_fallido del motor nativo.
    # La lista de las propuestas del AE (20261030000300, E-208): una lectura nueva.
    # Los frenos de la compra ven nuestro link (20261030000400, E-215): la tercera fuente.
    # El seguimiento a 24 h nativo (20261101000200, E-251): la base del silencio.
    # Los frenos del seguimiento despues de Z y con una ficha vigente (20261101000300, E-263).
    # La renovacion por respuesta y el cupon del turno (20261102000100, E-267).
    # Las solicitudes de plantilla de Meta (20261102000200, E-268, F-146 partes 1 y 2).
    # El barrido del seguimiento a 24 h nativo (20261102000300, E-269).
    # El reciclado de un telefono de prueba (20261102000400, E-270, F-147 PR 1).
    # Los rechazos de Meta y el unico reintento del 131049 (20261103000500, E-284).
    # El historial de la pagina de aprobacion (20261103000600, E-295).
    # Si la persona ya es cliente (20261103000700, E-297).
    # Las cuatro ramas del pago rechazado nativo (20261103000900, E-306).
    # El aviso de derivaciones sin atender (20261103001000, E-309).
    # La etiqueta de un segmento en un flujo nativo (20261103001300, E-316): un reemplazo contado en la forma nativa.
    # El rechazo de la cuenta espera a que la cuenta vuelva (20261107000100, E-348): dos tablas y ocho RPC de service_role.
    assert names[-54] == "20261107000100_meta_account_hold_retry_v1.sql"
    # El almacen dice quien ejecuta cada flujo (20261108000100, E-353): una clave mas en read_flow_store_v1.
    # Las campanas del Automation Expert como dato (20261108005000, E-355): dos tablas y doce RPC.
    # El sondeo de Meta y el aviso en el hilo (20261109000100, E-361): dos columnas, una tabla y cuatro RPC.
    # La oferta de la campana en el link del agente (20261110000500, E-410): una reserva, una columna y el trigger.
    # El caso se cierra cuando su ultimo toque termina sin salir (20261111000100, E-423): una funcion privada y el envoltorio.
    # Un pago pendiente que se cancela no clasifica la intencion (20261111000200, E-423): una rama del correlador portable.
    assert names[-47] == "20261111000200_pending_cancel_keeps_first_contact_v1.sql"
    # Los numeros del tablero (20261112200000, E-507): una lectura nueva.
    assert names[-46] == "20261112200000_read_results_v1.sql"
    assert names[-48] == "20261111000100_close_recovery_case_without_pending_touch_v1.sql"
    assert names[-49] == "20261110000500_campaign_offer_checkout_issuance_v1.sql"
    assert names[-50] == "20261109000100_meta_template_request_notices_v1.sql"
    assert names[-51] == "20261108005000_agent_campaigns_v1.sql"
    # El motor nativo de varios toques (20261112210000, E-483): las dos funciones de la forma nativa.
    # en_curso: cancelar en el nativo (20261112210100, E-483, C8).
    # prioridad.le_gana_a en el nativo (20261112210200, E-483, C7).
    # El pago rechazado completo en el nativo: B1 por motivo y B2 o Z (20261112210300, E-483, C3).
    # El pago rechazado sin formulario de una oferta de campana (20261112210400, E-483, pieza PF).
    # El evento de un disparo por audiencia en el nativo (20261112210600, E-483, para E-484).
    assert names[-36] == "20261113200000_e528_native_payment_slip_v1.sql"
    assert names[-37] == "20261112230000_e483_native_person_cap_v1.sql"
    assert names[-38] == "20261112220000_flow_audience_triggers_v1.sql"
    assert names[-39] == "20261112210600_e483_native_audience_source_v1.sql"
    assert names[-40] == "20261112210500_e483_native_personal_coupon_v1.sql"
    assert names[-41] == "20261112210400_e483_payment_failure_by_phone_v1.sql"
    assert names[-42] == "20261112210300_e483_native_condition_after_send_v1.sql"
    assert names[-43] == "20261112210200_e483_native_priority_wins_v1.sql"
    assert names[-44] == "20261112210100_e483_native_cancel_in_flight_v1.sql"
    assert names[-45] == "20261112210000_e483_native_multitouch_v1.sql"
    # La base no publica una version nativa que el motor no ejecuta (20261108004100, E-357).
    assert names[-52] == "20261108004100_flow_change_publish_native_version_guard_v1.sql"
    assert names[-53] == "20261108000100_flow_store_route_executor_v1.sql"
    # El cierre del caso por el cupon de una campana (20261106000100, E-339): una RPC de service_role.
    assert names[-55] == "20261106000100_recovery_case_segment_coupon_close_v1.sql"
    # El origen de un recorrido nativo para la campana por landing (20261103001700, E-321): una lectura de service_role.
    assert names[-56] == "20261103001700_flow_engine_native_campaign_origin_v1.sql"
    # La entrada a una campana: lo que contesto cada conversacion a la pregunta (20261103001500, E-317).
    assert names[-57] == "20261103001500_segment_entry_answers_v1.sql"
    assert names[-58] == "20261103001300_flow_engine_native_segment_label_v1.sql"
    assert names[-59] == "20261103001000_handoff_wait_alerts_v1.sql"
    assert names[-60] == "20261103000900_flow_engine_native_payment_failure_branches_v1.sql"
    assert names[-61] == "20261103000700_customer_status_v1.sql"
    assert names[-62] == "20261103000600_flow_approval_history_v1.sql"
    assert names[-63] == "20261103000500_meta_delivery_rejections_v1.sql"
    assert names[-64] == "20261102000400_identity_recycle_v1.sql"
    assert names[-65] == "20261102000300_flow_engine_native_silence_sweep_v1.sql"
    assert names[-66] == "20261102000200_meta_template_requests_v1.sql"
    assert names[-67] == "20261102000100_recovery_coupon_by_reply_v1.sql"
    assert names[-68] == "20261101000300_followup_stops_after_last_touch_and_pending_payment_v1.sql"
    assert names[-69] == "20261101000200_flow_engine_native_silence_v1.sql"
    # Antes, el primer contacto nativo (20261101000100, E-247): el disparador intencion.
    assert names[-70] == "20261101000100_flow_engine_native_intent_v1.sql"
    assert names[-71] == "20261030000400_portable_purchase_stops_see_our_link_v1.sql"
    assert names[-72] == "20261030000300_flow_change_list_v1.sql"
    assert names[-73] == "20261030000200_flow_engine_native_payment_failure_v1.sql"
    assert names[-74] == "20261030000100_flow_engine_native_legacy_double_case_v1.sql"
    assert names[-75] == "20261028000400_purchase_by_our_link_counts_v1.sql"


def test_the_read_sql_reads_and_never_writes() -> None:
    lowered = script.SQL_READ.lower()
    for verb in ("insert ", "update ", "delete ", "set_config"):
        assert verb not in lowered
    assert json.dumps(script.REASONS)  # every reason is printable


# ------------------------------------------------------------------ las ofertas sumadas desde la pagina (G1-06 E5)
#
# El manifiesto real de ATT1 antes (att1-85a2d1f-20261203, sin si2c5i2i) y con si2c5i2i declarada al
# final (att1-523da17-20261210, el del kit 4). La base: el binding de antes con si2c5i2i sumada desde
# la pagina, al final, como la deja approver_publish_instance_offer_v1.

ATT1_SIN = ROOT / "tests/fixtures/instances/att1-85a2d1f-20261203/instancia.toml"
ATT1_CON = ROOT / "tests/fixtures/instances/att1-523da17-20261210/instancia.toml"
SI2 = {"codigo": "si2c5i2i", "site": "metodoraizana", "landing_id": "prueba-lanzamiento",
       "page_host": "www.metodoraizana.com", "page_path": "/att1/prueba/lanzamiento",
       "addition_id": "5b0c3d4e-3333-4b9f-8d2e-000000000001", "approved_at": "2026-12-10T03:00:00Z"}
OTRA = ('[[hotmart.ofertas]]\ncodigo = "zzzz9999"\nsite = "metodoraizana"\nlanding_id = "prueba-otra"\n'
        'url = "https://www.metodoraizana.com/att1/prueba/otra"\norigen = "otro"\n\n')


def att1_manifest(tmp_path: Path, text: str, name: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def with_sumada(config: CommercialAllyConfig) -> dict[str, object]:
    """La fila del binding con si2c5i2i sumada al final, y la lectura de las sumadas."""
    expected, _ = script.expected_with_additions(config, script.parse_additions([SI2]))
    return {"funnel_ref": "att1", "binding_version": 1, "row": row_of(expected), "status": "active",
            "sumadas": [SI2], "offers": [], "pilot_scopes": []}


def test_the_script_counts_the_offers_added_from_the_page_as_part_of_the_base(tmp_path: Path) -> None:
    sin_text = ATT1_SIN.read_text(encoding="utf-8")
    nueva = att1_manifest(tmp_path, sin_text.replace("\n[chatwoot]\n", "\n" + OTRA + "[chatwoot]\n", 1), "nueva.toml")
    targets = script.load_targets(nueva, ["zzzz9999"])
    before = InstanceManifest.from_toml_file(ATT1_SIN).to_commercial_ally_config()
    current = {"bindings": [with_sumada(before)]}
    plan = script.build_plan(targets)
    additions = script.check_current(targets, current, plan)
    assert [item.offer_code for item in additions["att1"]] == ["si2c5i2i"]
    # Las de antes son las de la base (con la sumada); las nuevas, el manifiesto nuevo y la sumada al final.
    assert plan[0]["old_codes"] == [*before.additional_offer_codes, "si2c5i2i"]
    assert plan[0]["new_codes"] == [*before.additional_offer_codes, "zzzz9999", "si2c5i2i"]
    assert [item["offer_code"] for item in plan[0]["new_landings"]] == plan[0]["new_codes"]
    assert plan[0]["offers"] == [{"offer_code": "zzzz9999", "landing_id": "prueba-otra"}]
    # La prediccion del /ready es la del bridge con la capa: con la sumada al final, active.
    config = targets[0][0]
    after, _ = script.expected_with_additions(config, additions["att1"])
    assert script.predicted_ready(targets, [{"funnel_ref": "att1", "row": row_of(after)}], additions) == []
    failures = script.predicted_ready(targets, [{"funnel_ref": "att1", "row": row_of(config)}], additions)
    assert failures and "additional_offer_codes" in failures[0]
    # Sin contar la sumada, la base no seria el manifiesto sin la oferta (lo de antes de E5).
    with pytest.raises(script.Refused, match="difiere en additional_offer_codes"):
        script.check_current(targets, {"bindings": [{**with_sumada(before), "sumadas": []}]}, script.build_plan(targets))


def _verify(tmp_path: Path, manifest_path: Path, current: dict) -> tuple[int, str]:
    class Reads:
        def __init__(self) -> None:
            self.config = script.Config.from_env({"CONTENEDOR_DB": "att1-db"})
            self.out = io.StringIO()

        def say(self, line: str = "") -> None:
            self.out.write(line + "\n")

        def read(self, plan):
            return current

    ops = Reads()
    code = script.main(["--manifiesto", str(manifest_path), "--ofertas", "wmkq4ba9", "--verificar"],
                       ops=ops)  # type: ignore[arg-type]
    return code, ops.out.getvalue()


def test_verify_says_absorbed_when_the_manifest_declares_the_added_offer_the_same_way(tmp_path: Path) -> None:
    before = InstanceManifest.from_toml_file(ATT1_SIN).to_commercial_ally_config()
    current = {"bindings": [with_sumada(before)]}
    # El PR que la declara al final, igual (el manifiesto real del kit 4): absorbida, y el /ready cierra.
    code, out = _verify(tmp_path, ATT1_CON, current)
    assert "oferta sumada desde la pagina si2c5i2i: absorbida" in out, out
    assert code == 0 and out.rstrip().endswith("VERIFICADO"), out
    # El manifiesto de antes, sin declararla: la cuenta la capa del bridge.
    code, out = _verify(tmp_path, ATT1_SIN, current)
    assert "oferta sumada desde la pagina si2c5i2i: de la pagina" in out and code == 0, out


def test_verify_says_it_clashes_when_the_manifest_declares_it_another_way(tmp_path: Path) -> None:
    before = InstanceManifest.from_toml_file(ATT1_SIN).to_commercial_ally_config()
    current = {"bindings": [with_sumada(before)]}
    con = ATT1_CON.read_text(encoding="utf-8")
    # Otra landing.
    other = att1_manifest(tmp_path, con.replace('landing_id = "prueba-lanzamiento"', 'landing_id = "prueba-otra"')
                          .replace("/att1/prueba/lanzamiento", "/att1/prueba/otra"), "otra-landing.toml")
    code, out = _verify(tmp_path, other, current)
    assert "si2c5i2i: choca: el manifiesto la declara con otra landing" in out and code == 1, out
    assert out.rstrip().endswith("NO VERIFICADO")
    # En otro lugar: antes de wmkq4ba9.
    block = con[con.index('[[hotmart.ofertas]]\ncodigo = "si2c5i2i"'):con.index("\n[chatwoot]\n") + 1]
    moved_text = con.replace(block, "").replace('[[hotmart.ofertas]]\ncodigo = "wmkq4ba9"',
                                                block + '[[hotmart.ofertas]]\ncodigo = "wmkq4ba9"', 1)
    moved = att1_manifest(tmp_path, moved_text, "otro-lugar.toml")
    config = InstanceManifest.from_toml_file(moved).to_commercial_ally_config()
    assert config.additional_offer_codes.index("si2c5i2i") < config.additional_offer_codes.index("wmkq4ba9")
    code, out = _verify(tmp_path, moved, current)
    assert "si2c5i2i: choca: el manifiesto la declara en otro lugar de la lista" in out and code == 1, out


def test_a_new_manifest_that_clashes_with_an_added_offer_is_refused_before_writing(tmp_path: Path) -> None:
    before = InstanceManifest.from_toml_file(ATT1_SIN).to_commercial_ally_config()
    con = ATT1_CON.read_text(encoding="utf-8")
    other = att1_manifest(tmp_path, con.replace('landing_id = "prueba-lanzamiento"', 'landing_id = "prueba-otra"')
                          .replace("/att1/prueba/lanzamiento", "/att1/prueba/otra")
                          .replace("\n[chatwoot]\n", "\n" + OTRA.replace("prueba-otra", "prueba-tercera")
                                   .replace("/att1/prueba/otra", "/att1/prueba/tercera") + "[chatwoot]\n", 1),
                          "choca.toml")
    targets = script.load_targets(other, ["zzzz9999"])
    with pytest.raises(script.Refused, match="choca con ofertas sumadas desde la pagina: si2c5i2i"):
        script.check_current(targets, {"bindings": [with_sumada(before)]}, script.build_plan(targets))


def test_the_read_of_the_added_offers_survives_a_base_without_the_table() -> None:
    sql = script.SQL_READ_ADDITIONS
    lines = sql.splitlines()
    assert lines[0].startswith("select to_regprocedure('public.resolve_commercial_ally_runtime_binding_v2(")
    assert lines[0].endswith("\\gset") and lines[1] == "\\if :offer_additions"
    with_v2, without = sql.split("\n\\else\n")
    assert "public.resolve_commercial_ally_runtime_binding_v2(\n" in with_v2
    assert "resolve_commercial_ally_runtime_binding_v2(\n" not in without and "'sumadas', '[]'::jsonb" in without
    for literal in ("lancemos", "att1", "si2c5i2i"):
        assert literal not in sql
