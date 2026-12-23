from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "prepare_supabase_release_bundle.py"
SPEC = importlib.util.spec_from_file_location("release_bundle", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_bundle_covers_exact_pending_tail_and_is_deterministic(tmp_path: Path) -> None:
    first = MODULE.build(ROOT, tmp_path / "first", allow_dirty=True)
    second = MODULE.build(ROOT, tmp_path / "second", allow_dirty=True)

    expected = [
        path.name
        for path in sorted((ROOT / "supabase" / "migrations").glob("*.sql"))
        if path.name.split("_", 1)[0] > MODULE.PREFIX_LAST
    ]
    observed = [row["filename"] for row in first["pending_tail"]]
    assert observed == expected
    assert observed[0] == "20260808000400_hotmart_purchase_safety_fences.sql"
    assert "20260812000100_supabase_function_acl_hardening.sql" in observed
    assert "20260831000100_johanna_funnel_dashboard_read.sql" in observed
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
    assert observed[-61] == "20261107000100_meta_account_hold_retry_v1.sql"
    # El almacen dice quien ejecuta cada flujo (20261108000100, E-353): una clave mas en read_flow_store_v1.
    # Las campanas del Automation Expert como dato (20261108005000, E-355): dos tablas y doce RPC.
    # El sondeo de Meta y el aviso en el hilo (20261109000100, E-361): dos columnas, una tabla y cuatro RPC.
    # La oferta de la campana en el link del agente (20261110000500, E-410): una reserva, una columna y el trigger.
    # El caso se cierra cuando su ultimo toque termina sin salir (20261111000100, E-423): una funcion privada y el envoltorio.
    # Un pago pendiente que se cancela no clasifica la intencion (20261111000200, E-423): una rama del correlador portable.
    # Los numeros del tablero (20261112200000, E-507): una lectura de service_role.
    assert observed[-53] == "20261112200000_read_results_v1.sql"
    assert observed[-54] == "20261111000200_pending_cancel_keeps_first_contact_v1.sql"
    assert observed[-55] == "20261111000100_close_recovery_case_without_pending_touch_v1.sql"
    assert observed[-56] == "20261110000500_campaign_offer_checkout_issuance_v1.sql"
    assert observed[-57] == "20261109000100_meta_template_request_notices_v1.sql"
    assert observed[-58] == "20261108005000_agent_campaigns_v1.sql"
    # El motor nativo de varios toques (20261112210000, E-483): las dos funciones de la forma nativa.
    # en_curso: cancelar en el nativo (20261112210100, E-483, C8).
    # prioridad.le_gana_a en el nativo (20261112210200, E-483, C7).
    # El pago rechazado completo en el nativo: B1 por motivo y B2 o Z (20261112210300, E-483, C3).
    # El pago rechazado sin formulario de una oferta de campana (20261112210400, E-483, pieza PF).
    # El cupon propio por persona en el nativo (20261112210500, E-483, C2).
    # El evento de un disparo por audiencia en el nativo (20261112210600, E-483, para E-484).
    # El disparo por audiencia y su lista congelada (20261112220000, E-484): dos tablas y diez funciones.
    # El tope por persona del nativo (20261112230000, E-483, C6): la v2 del arranque y dos reemplazos contados.
    assert observed[-43] == "20261113200000_e528_native_payment_slip_v1.sql"
    # El correlador que decide solo y su pregunta (20261114000100 y 20261114000150, E-536).
    assert observed[-42] == "20261114000100_identity_link_decider_v1.sql"
    assert observed[-41] == "20261114000150_identity_link_question_v1.sql"
    # Las ofertas huerfanas de Hotmart (20261114000300, E-565): dos tablas y dos RPC de service_role.
    assert observed[-40] == "20261114000300_hotmart_unknown_offers_v1.sql"
    # El producto que suma el AE (20261115000100, E-569): dos tablas y cuatro RPC del AE, ninguna de service_role.
    assert observed[-39] == "20261115000100_agent_products_v1.sql"
    # Publicar con siembra el producto del AE (20261115000200, E-575): siete funciones de la pagina y el AE,
    # una lectura de service_role, dos reemplazos de campanas y una columna.
    assert observed[-38] == "20261115000200_agent_products_publish_v1.sql"
    # La audiencia de hoy de un flujo de audiencia (20261116000100, E-622): una lectura del rol del agente.
    assert observed[-37] == "20261116000100_flow_audience_reach_v1.sql"
    # El registro de permiso de WhatsApp (20261116000200, E-627): dos tablas, cuatro RPC de service_role y la
    # segunda rama del permiso del carrito y del pago rechazado nativos.
    assert observed[-36] == "20261116000200_permission_registry_v1.sql"
    # El destinatario de un flujo nativo de audiencia (20261117000500, E-661): una columna mas en
    # get_followup_execution_context (drop y create, mismos permisos).
    assert observed[-35] == "20261117000500_flow_engine_native_audience_recipient_v1.sql"
    # La repeticion de un flujo de audiencia cuenta solo a quien arranco (20261117000600, E-665): un reemplazo
    # contado en materialize_flow_audience_occurrence_v1 (create or replace, mismos permisos).
    assert observed[-34] == "20261117000600_flow_audience_repeat_counts_started_v1.sql"
    # Los motivos de quien no arranco en un envio a una audiencia (20261117000700, E-666): un
    # create or replace de la lectura privada de las ocurrencias.
    assert observed[-33] == "20261117000700_flow_audience_start_reasons_v1.sql"
    # El numero de conversacion de los avisos del correlador (20261118000300, E-656): un reemplazo contado en
    # _identity_link_conversation_number.
    assert observed[-32] == "20261118000300_identity_link_conversation_number_account_v1.sql"
    # El choque de identidad en la admision es un rechazo con nombre (20261125000100).
    assert observed[-31] == "20261125000100_flow_engine_admission_identity_mismatch_v1.sql"
    # El almacen del masivo (20261125000200): cuatro tablas, diez RPC de service_role y cuatro de la pagina.
    assert observed[-30] == "20261125000200_bulk_send_store_v1.sql"
    # Lo que le falta al masivo para preparar y para los vetos de la base (20261125000300): una tabla, una
    # columna, cuatro RPC de service_role y tres reemplazos (create or replace, mismos permisos).
    assert observed[-29] == "20261125000300_bulk_send_prepared_and_base_vetoes_v1.sql"
    # El registro por persona del masivo, para el reporte (20261125000400): una lectura de service_role.
    assert observed[-28] == "20261125000400_bulk_send_recipients_read_v1.sql"
    # La pausa del agente (20261126100000, 5.4): dos tablas, tres RPC del AE y dos de service_role.
    assert observed[-27] == "20261126100000_agent_global_pause_v1.sql"
    # La instruccion temporal (20261126200000, 5.3 de Z1): dos tablas, cuatro RPC del AE, tres de la pagina
    # y la lectura de la viva solo de service_role.
    assert observed[-26] == "20261126200000_agent_temporary_instructions_v1.sql"
    # Exportar contactos (20261126300000): una tabla, tres RPC de service_role y tres de la pagina.
    assert observed[-25] == "20261126300000_contact_export_v1.sql"
    # Las reglas de palabra clave (20261126400000, Z1 3.9): dos tablas, tres RPC del AE, cinco de la pagina
    # y una lectura de service_role.
    assert observed[-24] == "20261126400000_keyword_rules_v1.sql"
    # Las corridas del juez de una campana que pide el AE (20261126500000, 4.9): una tabla y tres RPC de
    # service_role.
    assert observed[-23] == "20261126500000_agent_campaign_judge_runs_v1.sql"
    # El conocimiento vivo editado por el AE (20261126600000, pieza 5.5): dos tablas, tres RPC del agente,
    # cuatro de la pagina y una lectura de service_role.
    assert observed[-22] == "20261126600000_agent_live_knowledge_v1.sql"
    # El pais y la hora del evento de la audiencia (20261126700000, 4.5 y 4.4): un reemplazo contado en
    # _flow_engine_native_steps y una lectura de la pagina (flow_change_approver).
    assert observed[-21] == "20261126700000_flow_audience_country_and_event_hour_v1.sql"
    # Las fases del lanzamiento (20261126800000, 4.8): una columna y un reemplazo en agent_campaigns,
    # la validacion reescrita y una lectura de service_role.
    assert observed[-20] == "20261126800000_agent_campaign_phases_v1.sql"
    # Los frenos ante Meta (20261127100000, F1): siete tablas y siete RPC de service_role.
    assert observed[-19] == "20261127100000_meta_enforcement_brakes_v1.sql"
    # El texto fijo en las variables de un paso nativo (20261127300000, F4): reemplazos contados en
    # _flow_engine_native_steps y en el compilador de la politica.
    assert observed[-18] == "20261127300000_flow_engine_literal_variables_v1.sql"
    # El flujo de la palabra clave de una regla (20261127400000, Z2 3.9): la admision nativa de la
    # conversacion, tres funciones privadas y reemplazos contados; ninguna RPC nueva.
    assert observed[-17] == "20261127400000_flow_engine_keyword_trigger_v1.sql"
    # La confirmacion de registro a un evento (20261127500000, 4.3 parte 2): reemplazos contados en el
    # disparador, la forma, la entrada del formulario y la admision nativa, y una RPC de service_role.
    assert observed[-16] == "20261127500000_own_forms_registration_confirmation_v1.sql"
    # El texto fijo tercero del seguimiento por silencio nativo (20261128100000, U4): un reemplazo contado
    # en _flow_engine_native_unsupported; ninguna tabla, RPC ni permiso.
    assert observed[-15] == "20261128100000_flow_engine_native_silence_literal_v1.sql"
    # La reanudacion por la decision vista de una persona (20261128200000, E-577, parte 1 de E-539):
    # una RPC de service_role que delega en resume_paused_conversation; ningun reemplazo.
    assert observed[-14] == "20261128200000_operator_resume_attends_handoff_v1.sql"
    # El cierre de la conversacion que Chatwoot resolvio y el recordatorio de un registro (T6).
    assert observed[-13] == "20261128300000_close_resolved_conversation_v1.sql"
    assert observed[-12] == "20261128400000_own_forms_registration_reminder_v1.sql"
    # A quien va el masivo (20261201000100, bulk-send-audience-v1): una columna y dos reemplazos
    # (create_bulk_send_v1 y _bulk_send_view, create or replace, mismos permisos repetidos).
    assert observed[-11] == "20261201000100_bulk_send_audience_v1.sql"
    # Las listas para ir a buscar de la exportacion (20261203100000, contact-export-v1.1): una restriccion de la
    # tabla reemplazada, create_contact_export_v1 reescrita (create or replace, mismos permisos), una RPC de
    # service_role, una de la pagina y dos internas de nadie.
    # La oferta que suma el AE (20261210100000, instance-offer-additions-v1): dos tablas nuevas, cuatro RPC del AE,
    # la lectura v2 del binding para service_role y sus internas de nadie.
    assert observed[-9] == "20261210100000_instance_offer_additions_v1.sql"
    # Aprobar la oferta desde la pagina (20261210200000, instance-offer-additions-v1 1.2.0): la escritura del
    # script como funcion interna de nadie y cuatro RPC de flow_change_approver.
    assert observed[-8] == "20261210200000_instance_offer_publish_v1.sql"
    # El tope por persona cuenta el masivo y no frena el registro (20261211100000, G1-16): un reemplazo contado
    # en la autorizacion nativa, dos internas de nadie, una RPC de service_role y dos indices.
    assert observed[-7] == "20261211100000_person_cap_bulk_and_registration_v1.sql"
    # El medio del encabezado de una plantilla (20261211200000, template-header-media-v1, G1-17 E3): dos tablas
    # nuevas, cuatro RPC del AE, cuatro de flow_change_approver, dos de service_role y sus internas de nadie.
    assert observed[-6] == "20261211200000_template_header_media_v1.sql"
    # El borrador de una solicitud de plantilla acepta encabezado_medio (20261211300000, template-header-media-v1
    # §10, G1-17 E5): el reemplazo de la funcion interna del CHECK, sin tablas ni permisos nuevos.
    assert observed[-5] == "20261211300000_meta_template_request_media_header_v1.sql"
    # El mismo movil en dos formas (1.54.3): la aceptacion no le roba el puntero de conversacion a otra identidad
    # (20261219100000) y el arranque nativo busca la identidad por las dos formas (20261219200000); dos reemplazos
    # contados, sin tablas ni permisos nuevos.
    assert observed[-4] == "20261219100000_followup_acceptance_keeps_foreign_conversation_pointer_v1.sql"
    assert observed[-3] == "20261219200000_flow_engine_native_identity_by_phone_variants_v1.sql"
    # El flujo pone la etiqueta que se elija (20261222100000): dos reemplazos contados.
    assert observed[-2] == "20261222100000_flow_chosen_labels_v1.sql"
    # El recordatorio despues del mensaje de la compra (20261223100000, DAN-272): tres reemplazos y una funcion.
    assert observed[-1] == "20261223100000_flow_engine_purchase_reminder_v1.sql"
    assert observed[-10] == "20261203100000_contact_export_recover_lists_v1.sql"
    assert observed[-44] == "20261112230000_e483_native_person_cap_v1.sql"
    assert observed[-45] == "20261112220000_flow_audience_triggers_v1.sql"
    assert observed[-46] == "20261112210600_e483_native_audience_source_v1.sql"
    assert observed[-47] == "20261112210500_e483_native_personal_coupon_v1.sql"
    assert observed[-48] == "20261112210400_e483_payment_failure_by_phone_v1.sql"
    assert observed[-49] == "20261112210300_e483_native_condition_after_send_v1.sql"
    assert observed[-50] == "20261112210200_e483_native_priority_wins_v1.sql"
    assert observed[-51] == "20261112210100_e483_native_cancel_in_flight_v1.sql"
    assert observed[-52] == "20261112210000_e483_native_multitouch_v1.sql"
    # La base no publica una version nativa que el motor no ejecuta (20261108004100, E-357).
    assert observed[-59] == "20261108004100_flow_change_publish_native_version_guard_v1.sql"
    assert observed[-60] == "20261108000100_flow_store_route_executor_v1.sql"
    # El cierre del caso por el cupon de una campana (20261106000100, E-339): una RPC de service_role.
    assert observed[-62] == "20261106000100_recovery_case_segment_coupon_close_v1.sql"
    # El origen de un recorrido nativo para la campana por landing (20261103001700, E-321): una lectura de service_role.
    assert observed[-63] == "20261103001700_flow_engine_native_campaign_origin_v1.sql"
    # La entrada a una campana: lo que contesto cada conversacion a la pregunta (20261103001500, E-317).
    assert observed[-64] == "20261103001500_segment_entry_answers_v1.sql"
    assert observed[-65] == "20261103001300_flow_engine_native_segment_label_v1.sql"
    assert observed[-66] == "20261103001000_handoff_wait_alerts_v1.sql"
    assert observed[-67] == "20261103000900_flow_engine_native_payment_failure_branches_v1.sql"
    assert observed[-68] == "20261103000700_customer_status_v1.sql"
    assert observed[-69] == "20261103000600_flow_approval_history_v1.sql"
    assert observed[-70] == "20261103000500_meta_delivery_rejections_v1.sql"
    assert observed[-71] == "20261102000400_identity_recycle_v1.sql"
    assert observed[-72] == "20261102000300_flow_engine_native_silence_sweep_v1.sql"
    assert observed[-73] == "20261102000200_meta_template_requests_v1.sql"
    assert observed[-74] == "20261102000100_recovery_coupon_by_reply_v1.sql"
    assert observed[-75] == "20261101000300_followup_stops_after_last_touch_and_pending_payment_v1.sql"
    # Antes, el seguimiento a 24 h nativo (20261101000200, E-251).
    assert observed[-76] == "20261101000200_flow_engine_native_silence_v1.sql"
    # Antes, el primer contacto nativo (20261101000100, E-247): el disparador intencion.
    assert observed[-77] == "20261101000100_flow_engine_native_intent_v1.sql"
    assert observed[-78] == "20261030000400_portable_purchase_stops_see_our_link_v1.sql"
    assert observed[-79] == "20261030000300_flow_change_list_v1.sql"
    assert observed[-80] == "20261030000200_flow_engine_native_payment_failure_v1.sql"
    assert observed[-81] == "20261030000100_flow_engine_native_legacy_double_case_v1.sql"
    assert observed[-82] == "20261028000400_purchase_by_our_link_counts_v1.sql"
    assert observed[-83] == "20261028000300_pilot_scope_offer_append_v1.sql"
    assert observed[-84] == "20261028000200_flow_engine_native_cart_v1.sql"
    assert observed[-85] == "20261028000100_flow_change_slack_approver_v1.sql"
    assert observed[-86] == "20261026000200_flow_engine_native_offer_in_context_v1.sql"
    assert observed[-87] == "20261026000100_flow_engine_native_template_shape_v1.sql"
    assert observed[-88] == "20261025000400_purchase_agent_pause_v1.sql"
    assert observed[-89] == "20261025000300_handoff_link_note_v1.sql"
    assert observed[-90] == "20261025000200_payment_failure_product_name_btrim.sql"
    assert observed[-91] == "20261025000100_automation_expert_native_reads_v1.sql"
    assert observed[-92] == "20261024000600_flow_change_new_flow_v1.sql"
    assert observed[-93] == "20261024000500_flow_engine_native_bridge_v1.sql"
    assert observed[-94] == "20261024000400_opted_out_reply_checkout_issuance.sql"
    assert observed[-95] == "20261024000200_flow_engine_native_v1.sql"
    assert observed[-96] == "20261024000100_portable_hotmart_listen_only_capture.sql"
    assert observed[-97] == "20261022000300_flow_engine_reads_see_motor_v1.sql"
    assert observed[-98] == "20261022000200_flow_engine_bridge_reads_v1.sql"
    assert observed[-99] == "20261022000100_flow_engine_motor_carrito_v1.sql"
    assert observed[-100] == "20261021000400_automation_expert_flows_speed_v1.sql"
    assert observed[-101] == "20261021000300_flow_engine_history_cap_v1.sql"
    assert observed[-102] == "20261021000200_flow_engine_routes_v1.sql"
    assert observed[-103] == "20261021000100_automation_expert_change_v1.sql"
    assert observed[-104] == "20261020000100_recovery_checkout_authorize_started_attempt_v1.sql"
    assert observed[-105] == "20261019000800_portable_payment_slip_reminder_survives_reply_v1.sql"
    assert observed[-106] == "20261019000700_payment_failure_followup_v1.sql"
    assert observed[-107] == "20261019000600_recovery_followup_steps_v1.sql"
    assert observed[-108] == "20261019000500_payment_failure_other_coupon_delivered_v1.sql"
    assert observed[-109] == "20261019000400_portable_payment_slip_reminders_v1.sql"
    assert observed[-110] == "20261019000300_portable_purchase_stops_any_offer_v1.sql"
    assert observed[-111] == "20261019000200_portable_payment_failure_variants_v1.sql"
    assert observed[-112] == "20261019000100_portable_payment_slip_first_contact_v1.sql"
    assert observed[-113] == "20261018000200_recovery_checkout_issuance_v1.sql"
    assert observed[-114] == "20261018000100_recovery_coupons_v1.sql"
    assert observed[-115] == "20261016000400_portable_checkout_issuance_for_funnel_v1.sql"
    assert first["bundle"]["sha256"] == second["bundle"]["sha256"]
    assert first["postflight"]["sha256"] == second["postflight"]["sha256"]
    assert first["production_authorized"] is False


def test_bundle_hashes_match_written_artifacts(tmp_path: Path) -> None:
    output = tmp_path / "bundle"
    manifest = MODULE.build(ROOT, output, allow_dirty=True)
    persisted = json.loads((output / "manifest.json").read_text(encoding="utf-8"))

    assert persisted == manifest
    assert MODULE.sha256(output / "pending-tail.sql") == manifest["bundle"]["sha256"]
    assert MODULE.sha256(output / "postflight.sql") == manifest["postflight"]["sha256"]


def test_bundle_rejects_preexisting_output_without_modifying_it(tmp_path: Path) -> None:
    output = tmp_path / "existing"
    output.mkdir()
    sentinel = output / "manifest.json"
    sentinel.write_text("old-manifest\n")

    with pytest.raises(ValueError, match="output path already exists"):
        MODULE.build(ROOT, output, allow_dirty=True)

    assert sentinel.read_text() == "old-manifest\n"
    assert sorted(path.name for path in output.iterdir()) == ["manifest.json"]


def test_late_failure_leaves_no_output_or_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "bundle"
    real_sha256 = MODULE.sha256

    def fail_on_postflight(path: Path) -> str:
        if path.name == "postflight.sql":
            raise OSError("injected late hash failure")
        return real_sha256(path)

    monkeypatch.setattr(MODULE, "sha256", fail_on_postflight)
    with pytest.raises(OSError, match="injected late hash failure"):
        MODULE.build(ROOT, output, allow_dirty=True)

    assert not output.exists()
    assert list(tmp_path.glob(".bundle.*")) == []


def test_bundle_rejects_duplicate_versions(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    migrations = repo / "supabase" / "migrations"
    migrations.mkdir(parents=True)
    (migrations / "20260808000300_one.sql").write_text("select 1;\n")
    (migrations / "20260808000300_two.sql").write_text("select 2;\n")

    with pytest.raises(ValueError, match="duplicate migration version"):
        MODULE.migration_records(repo)


def test_cli_blocks_dirty_source_without_override(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    migrations = repo / "supabase" / "migrations"
    scripts = repo / "scripts"
    migrations.mkdir(parents=True)
    scripts.mkdir()
    (migrations / "20260808000300_prefix.sql").write_text("select 1;\n")
    (migrations / "20260808000400_tail.sql").write_text("select 2;\n")
    for relative in MODULE.REQUIRED_POSTFLIGHT:
        path = repo / relative
        path.write_text("select 1;\n")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        [
            "git", "-c", "user.name=Test", "-c", "user.email=test@example.test",
            "commit", "-qm", "fixture",
        ],
        cwd=repo,
        check=True,
    )
    (repo / "dirty.txt").write_text("dirty\n")

    with pytest.raises(ValueError, match="repository is dirty"):
        MODULE.build(repo, tmp_path / "blocked")
