"""El motor nativo en la base (migracion 20261024000200, el PR 2 del hito 4).

Lo que se puede leer en el texto de la migracion. El comportamiento lo prueba
tests/sql/followup_engine/validate_flow_engine_native.mjs contra la cadena
completa (PGlite), con un rojo a proposito por pieza.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "supabase" / "migrations"
MIGRATION = MIGRATIONS / "20261024000200_flow_engine_native_v1.sql"
PACKAGE = ROOT / "tests" / "sql" / "followup_engine" / "package.json"

# Las funciones vigentes que la migracion parcha por ancla, y su marca.
PATCHED = {
    "public.validate_flow_engine_route_insert()": "flow_engine_native_route: begin",
    "public.validate_flow_engine_route_update()": "flow_engine_native_route: begin",
    "public.operator_route_flow_v1(jsonb,text,text,text,bigint,text,text,jsonb)": "flow_engine_native_route: begin",
    "public.validate_flow_control_change()": "flow_engine_native_cohort: begin",
    "public._flow_engine_compile_policy_core(jsonb,text,integer,text,text)": "flow_engine_native_shape",
    "public._flow_engine_authorize_start(uuid,uuid,timestamptz,boolean)": "flow_engine_native_start: begin",
    "public.flow_engine_execution_context_v1(uuid)": "flow_engine_native_steps",
    "public.read_flow_engine_v1(jsonb,text)": "flow_engine_native_excluded",
    "public.read_flow_engine_routes_v1(jsonb)": "flow_engine_native_excluded",
    "public.read_flow_engine_history_v1(jsonb,text,timestamptz)": "flow_engine_native_excluded",
}


def _sql() -> str:
    return MIGRATION.read_text(encoding="utf-8")


def _code() -> str:
    return re.sub(r"--[^\n]*", "", _sql())


def test_it_is_one_transaction_and_the_last() -> None:
    sql = _sql()
    assert "\nbegin;\n" in sql and sql.rstrip().endswith("commit;")
    names = sorted(path.name for path in MIGRATIONS.glob("*.sql"))
    # Despues van F-036 (20261024000400), que parcha el link del agente, el
    # bridge del motor nativo (20261024000500) y el AE que crea flujos
    # (20261024000600), que llama a la apertura de esta sin redefinirla.
    # Despues va la del btrim del nombre del producto en el pago rechazado (20261025000200, E-087).
    # Despues va la lectura del link para la nota al derivar (20261025000300, F-034 D8).
    # Y despues, las conversaciones del comprador para pausar al agente (20261025000400, E-100).
    # Y despues, la forma nativa con las variables del paso (20261026000100, E-115).
    # Y despues, la oferta del evento en el caso nativo (20261026000200, E-122).
    # Y despues, la pagina de aprobacion (20261028000100, A′ PR 2).
    # Y despues, el carrito nativo (20261028000200, E-161).
    # Despues, sumar ofertas a un scope publicado (20261028000300, E-163).
    # Despues, la compra con nuestro link cuenta siempre (20261028000400, E-169).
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
    assert names[-61] == "20261107000100_meta_account_hold_retry_v1.sql"
    # El almacen dice quien ejecuta cada flujo (20261108000100, E-353): una clave mas en read_flow_store_v1.
    # Las campanas del Automation Expert como dato (20261108005000, E-355): dos tablas y doce RPC.
    # El sondeo de Meta y el aviso en el hilo (20261109000100, E-361): dos columnas, una tabla y cuatro RPC.
    # La oferta de la campana en el link del agente (20261110000500, E-410): una reserva, una columna y el trigger.
    # El caso se cierra cuando su ultimo toque termina sin salir (20261111000100, E-423): una funcion privada y el envoltorio.
    # Un pago pendiente que se cancela no clasifica la intencion (20261111000200, E-423): una rama del correlador portable.
    assert names[-54] == "20261111000200_pending_cancel_keeps_first_contact_v1.sql"
    # Los numeros del tablero (20261112200000, E-507): una lectura nueva.
    assert names[-53] == "20261112200000_read_results_v1.sql"
    assert names[-55] == "20261111000100_close_recovery_case_without_pending_touch_v1.sql"
    assert names[-56] == "20261110000500_campaign_offer_checkout_issuance_v1.sql"
    assert names[-57] == "20261109000100_meta_template_request_notices_v1.sql"
    assert names[-58] == "20261108005000_agent_campaigns_v1.sql"
    # El motor nativo de varios toques (20261112210000, E-483): las dos funciones de la forma nativa.
    # en_curso: cancelar en el nativo (20261112210100, E-483, C8).
    # prioridad.le_gana_a en el nativo (20261112210200, E-483, C7).
    # El pago rechazado completo en el nativo: B1 por motivo y B2 o Z (20261112210300, E-483, C3).
    # El pago rechazado sin formulario de una oferta de campana (20261112210400, E-483, pieza PF).
    # El evento de un disparo por audiencia en el nativo (20261112210600, E-483, para E-484).
    assert names[-43] == "20261113200000_e528_native_payment_slip_v1.sql"
    assert names[-44] == "20261112230000_e483_native_person_cap_v1.sql"
    assert names[-45] == "20261112220000_flow_audience_triggers_v1.sql"
    assert names[-46] == "20261112210600_e483_native_audience_source_v1.sql"
    assert names[-47] == "20261112210500_e483_native_personal_coupon_v1.sql"
    assert names[-48] == "20261112210400_e483_payment_failure_by_phone_v1.sql"
    assert names[-49] == "20261112210300_e483_native_condition_after_send_v1.sql"
    assert names[-50] == "20261112210200_e483_native_priority_wins_v1.sql"
    assert names[-51] == "20261112210100_e483_native_cancel_in_flight_v1.sql"
    assert names[-52] == "20261112210000_e483_native_multitouch_v1.sql"
    # La base no publica una version nativa que el motor no ejecuta (20261108004100, E-357).
    assert names[-59] == "20261108004100_flow_change_publish_native_version_guard_v1.sql"
    assert names[-60] == "20261108000100_flow_store_route_executor_v1.sql"
    # El cierre del caso por el cupon de una campana (20261106000100, E-339): una RPC de service_role.
    assert names[-62] == "20261106000100_recovery_case_segment_coupon_close_v1.sql"
    # El origen de un recorrido nativo para la campana por landing (20261103001700, E-321): una lectura de service_role.
    assert names[-63] == "20261103001700_flow_engine_native_campaign_origin_v1.sql"
    # La entrada a una campana: lo que contesto cada conversacion a la pregunta (20261103001500, E-317).
    assert names[-64] == "20261103001500_segment_entry_answers_v1.sql"
    assert names[-65] == "20261103001300_flow_engine_native_segment_label_v1.sql"
    assert names[-66] == "20261103001000_handoff_wait_alerts_v1.sql"
    assert names[-67] == "20261103000900_flow_engine_native_payment_failure_branches_v1.sql"
    assert names[-68] == "20261103000700_customer_status_v1.sql"
    assert names[-69] == "20261103000600_flow_approval_history_v1.sql"
    assert names[-70] == "20261103000500_meta_delivery_rejections_v1.sql"
    assert names[-71] == "20261102000400_identity_recycle_v1.sql"
    assert names[-72] == "20261102000300_flow_engine_native_silence_sweep_v1.sql"
    assert names[-73] == "20261102000200_meta_template_requests_v1.sql"
    assert names[-74] == "20261102000100_recovery_coupon_by_reply_v1.sql"
    assert names[-75] == "20261101000300_followup_stops_after_last_touch_and_pending_payment_v1.sql"
    assert names[-76] == "20261101000200_flow_engine_native_silence_v1.sql"
    # Antes, el primer contacto nativo (20261101000100, E-247): el disparador intencion.
    assert names[-77] == "20261101000100_flow_engine_native_intent_v1.sql"
    assert names[-78] == "20261030000400_portable_purchase_stops_see_our_link_v1.sql"
    assert names[-79] == "20261030000300_flow_change_list_v1.sql"
    assert names[-80] == "20261030000200_flow_engine_native_payment_failure_v1.sql"
    assert names[-81] == "20261030000100_flow_engine_native_legacy_double_case_v1.sql"
    assert names[-82] == "20261028000400_purchase_by_our_link_counts_v1.sql"
    assert names[-83] == "20261028000300_pilot_scope_offer_append_v1.sql"
    assert names[-84] == "20261028000200_flow_engine_native_cart_v1.sql"
    assert names[-85] == "20261028000100_flow_change_slack_approver_v1.sql"
    assert names[-86] == "20261026000200_flow_engine_native_offer_in_context_v1.sql"
    assert names[-87] == "20261026000100_flow_engine_native_template_shape_v1.sql"
    assert names[-88] == "20261025000400_purchase_agent_pause_v1.sql"
    assert names[-89] == "20261025000300_handoff_link_note_v1.sql"
    assert names[-90] == "20261025000200_payment_failure_product_name_btrim.sql"
    assert names[-95] == MIGRATION.name
    assert names[-94] == "20261024000400_opted_out_reply_checkout_issuance.sql"
    assert names[-93] == "20261024000500_flow_engine_native_bridge_v1.sql"
    assert names[-92] == "20261024000600_flow_change_new_flow_v1.sql"
    assert names[-91] == "20261025000100_automation_expert_native_reads_v1.sql"
    assert names[-96] == "20261024000100_portable_hotmart_listen_only_capture.sql"
    # Correrla dos veces aborta, y necesita el camino del motor del carrito.
    assert "flow_engine_native_already_applied" in sql
    assert "flow_engine_motor_missing" in sql


def test_the_patches_go_by_anchor_on_the_current_definition() -> None:
    code = _code()
    # Ninguna funcion vigente se reescribe a mano: los reemplazos son por
    # ancla sobre pg_get_functiondef, con el duenio verificado.
    assert "create or replace function" not in code.lower()
    assert "pg_get_functiondef" in code
    for reason in ("flow_engine_native_owner_mismatch", "unexpected_flow_engine_native_definition",
                   "flow_engine_native_definition_not_replaced", "flow_engine_native_function_missing"):
        assert reason in code
    for signature, marker in PATCHED.items():
        assert f"'{signature}'" in code, signature
        assert marker in code, marker
    # La compra que dispara un flujo nativo no se frena sin tocar el freno: lo
    # mide el validador de PGlite.
    assert "_portable_case_purchase_stop_reason(uuid)'" not in code


def test_only_the_admission_is_granted_and_the_tables_are_closed() -> None:
    code = _code()
    grants = re.findall(r"grant execute on function ([^\s]+\([^)]*\)) to (\w+)", code)
    assert grants == [("public.admit_flow_engine_event_v1(jsonb, jsonb)", "service_role")]
    for table in ("flow_engine_pools", "flow_cohort_members", "flow_engine_native_runs"):
        assert f"create table public.{table}" in code
        assert f"alter table public.{table} enable row level security" in code
        assert f"public.{table}" in code.split("revoke all on table", 1)[1]


def test_the_native_route_and_the_pool_rule_are_in_the_base() -> None:
    code = _code()
    assert "flow_engine_routes_native_shape" in code
    assert "alter column legacy_kind drop not null" in code
    assert "'apagado', 'prendido', 'pausado', 'cohorte'" in code
    # Una bolsa nativa no se llama como un scope, y un scope no se llama como
    # una bolsa: los dos lados.
    assert "flow_engine_pool_is_legacy_scope" in code
    assert "pilot_scope_is_native_pool" in code
    assert "before insert on public.pilot_scope_versions" in code
    # La ruta nativa no se mueve.
    assert code.count("flow_route_native_cannot_move") >= 2


def test_the_native_shape_is_one_send_and_the_legacy_shape_is_untouched() -> None:
    code = _code()
    shape = re.search(r"when 'nativo:compra' then\s*'(\[.*?\])'::jsonb", code, re.S)
    assert shape is not None
    steps = json.loads(shape.group(1))
    assert [step["step_key"] for step in steps] == ["first_contact"]
    assert steps[0]["variables"] == ["nombre", "producto"]
    # La forma del legado (_flow_engine_legacy_steps) no se redefine: la del
    # nativo va con un coalesce y da null para todo legacy_kind.
    assert "_flow_engine_legacy_steps(text)'" not in code
    assert "coalesce(public._flow_engine_legacy_steps(p_legacy_kind)" in code


def test_the_validator_is_in_the_npm_chain() -> None:
    chain = json.loads(PACKAGE.read_text(encoding="utf-8"))["scripts"]["test"]
    assert chain.rstrip().endswith(
        "node validate_flow_engine_native.mjs"
        " && node validate_opted_out_reply_issuance.mjs"
        " && node validate_flow_engine_native_bridge.mjs --emit-bridge-fixtures --check"
        " && node validate_flow_change_new_flow.mjs"
        " && node validate_automation_expert_native_reads.mjs"
        " && node validate_payment_failure_product_name_btrim.mjs"
        " && node validate_handoff_link_note.mjs && node validate_purchase_agent_pause.mjs"
        " && node validate_flow_engine_native_template_shape.mjs"
        " && node validate_flow_engine_native_offer_in_context.mjs --check"
        " && node validate_flow_change_slack_approver.mjs"
        " && node validate_flow_engine_native_cart.mjs --check"
        " && node validate_pilot_scope_offer_append.mjs"
        " && node validate_purchase_by_our_link_counts.mjs"
        " && node validate_flow_engine_native_legacy_double_case.mjs --check"
        " && node validate_flow_engine_native_payment_failure.mjs --check"
        " && node validate_flow_change_list.mjs --check"
        " && node validate_flow_engine_native_intent.mjs"
        " && node validate_flow_engine_native_silence.mjs"
        " && node validate_followup_stops.mjs && node validate_recovery_coupon_by_reply.mjs"
        " && node validate_meta_template_requests.mjs --check && node validate_flow_engine_native_silence_sweep.mjs"
        " && node validate_identity_recycle.mjs && node validate_meta_delivery_rejections.mjs && node validate_flow_approval_history.mjs && node validate_customer_status.mjs && node validate_flow_engine_native_payment_failure_branches.mjs --check && node validate_handoff_wait_alerts.mjs && node validate_flow_engine_native_segment_label.mjs && node validate_segment_entry_answers.mjs && node validate_flow_engine_native_campaign_origin.mjs --check && node validate_recovery_case_segment_coupon_close.mjs && node validate_meta_account_hold_retry.mjs && node validate_flow_store_route_executor.mjs --check && node validate_flow_change_publish_native_version_guard.mjs && node validate_agent_campaigns.mjs && node validate_meta_template_request_notices.mjs && node validate_recovery_case_no_touch_left_close.mjs && node validate_e483_native_multitouch.mjs && node validate_e483_native_cancel_in_flight.mjs && node validate_e483_native_priority_wins.mjs && node validate_e483_native_condition_after_send.mjs --check && node validate_e483_payment_failure_by_phone.mjs && node validate_e483_native_personal_coupon.mjs --check"
        " && node validate_e483_native_audience_source.mjs && node validate_flow_audience_triggers.mjs && node validate_flow_audience_native_e2e.mjs"
        " && node validate_e483_native_legacy_double_case_touches.mjs --check && node validate_e483_native_person_cap.mjs"
        " && node validate_e528_native_payment_slip.mjs"
        " && node validate_identity_link_decider.mjs && node validate_hotmart_unknown_offers.mjs && node validate_agent_products.mjs && node validate_agent_products_publish.mjs && node validate_flow_audience_reach.mjs && node validate_permission_registry.mjs"
        " && node validate_flow_engine_native_audience_recipient.mjs --check && node validate_flow_audience_repeat_started.mjs && node validate_flow_audience_start_reasons.mjs --check && node validate_flow_engine_admission_identity_mismatch.mjs && node validate_bulk_send_store.mjs && node validate_flow_engine_literal_variables.mjs && node validate_flow_engine_native_silence_literal.mjs && node validate_flow_engine_purchase_reminder.mjs"
    )
