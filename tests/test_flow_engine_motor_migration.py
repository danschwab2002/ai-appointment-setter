"""El camino del motor para el carrito (20261022000100, la T2.3b del motor de flujos).

Lo que se prueba aca sin base: que sea una transaccion y la ultima migracion,
que las funciones parchadas se toquen solo por ancla (nunca con create or
replace), que cada ancla venga de la definicion vigente y aparezca con su
marca, que los permisos sean solo las cuatro de service_role, y que la
admision verifique la audiencia con el mismo helper que el envoltorio. El
comportamiento lo prueban validate_flow_engine_motor_v1.mjs y
validate_flow_engine_motor_parity.mjs (PGlite) y real_postgres_flow_engine.py.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "supabase" / "migrations"
MIGRATION = MIGRATIONS / "20261022000100_flow_engine_motor_carrito_v1.sql"

PATCHED = {
    # funcion: (marcas, la migracion que trae el texto del ancla)
    "_flow_engine_legacy_guard": (("flow_engine_motor_guard",), "20261021000200"),
    "operator_create_flow_route_v1": (("flow_engine_route_flow_on",), "20261021000200"),
    "plan_lancemos_pilot_cart_recovery": (("flow_engine_motor_delegation",), "20261021000200"),
    "mark_lancemos_pilot_request_started": (("flow_engine_motor_delegation",), "20261021000200"),
    "mark_followup_request_started": (("flow_engine_motor_authorization",), "20260810000300"),
    "reevaluate_followup_action": (("flow_engine_turned_off", "flow_engine_turned_off_close"), "20261019000300"),
}
SERVICE_ROLE = (
    "public._flow_engine_run_turned_off(uuid)",
    "public.admit_flow_engine_hotmart_v1(",
    "public.mark_flow_engine_request_started_v1(uuid, uuid, text, bigint, timestamptz)",
    "public.flow_engine_execution_context_v1(uuid)",
)


def _sql() -> str:
    return MIGRATION.read_text(encoding="utf-8")


def _code() -> str:
    return re.sub(r"--[^\n]*", "", _sql())


def test_it_is_one_transaction_and_comes_before_the_bridge_reads() -> None:
    sql = _sql()
    assert "\nbegin;\n" in sql and sql.rstrip().endswith("commit;")
    names = sorted(path.name for path in MIGRATIONS.glob("*.sql"))
    position = names.index(MIGRATION.name)
    # Va despues de las rutas de la T2.3a, del tope de la historia y de la
    # lectura de /flows mas rapida.
    assert names[position - 1] == "20261021000400_automation_expert_flows_speed_v1.sql"
    assert names[position - 2] == "20261021000300_flow_engine_history_cap_v1.sql"
    assert names[position - 3] == "20261021000200_flow_engine_routes_v1.sql"
    # Despues va lo que el bridge del motor lee y marca (la T2.4), que solo
    # crea tres funciones nuevas y no redefine ninguna de esta. Y las lecturas
    # que cuentan lo del motor (20261022000300), que parchan tres lecturas por
    # ancla y no redefinen ninguna funcion de esta.
    assert names[position + 1:] == [
        "20261022000200_flow_engine_bridge_reads_v1.sql",
        "20261022000300_flow_engine_reads_see_motor_v1.sql",
        # El modo «solo guardar» de Hotmart (20261024000100) solo crea una
        # funcion nueva y no redefine ninguna.
        "20261024000100_portable_hotmart_listen_only_capture.sql",
        # El motor nativo (20261024000200) suma funciones y tablas y parcha por
        # ancla, sobre la definicion vigente, las lecturas y guardas del motor.
        "20261024000200_flow_engine_native_v1.sql",
        # F-036 (20261024000400) parcha por ancla la reserva y la autorizacion
        # del link; no toca el motor.
        "20261024000400_opted_out_reply_checkout_issuance.sql",
        # El bridge del motor nativo (20261024000500) suma lecturas y parcha la
        # adopcion de la respuesta; no redefine el motor del carrito.
        "20261024000500_flow_engine_native_bridge_v1.sql",
        # El AE que crea flujos (20261024000600) parcha el ciclo del almacen (el item
        # nuevo) y read_flow_store_v1; no redefine el motor del carrito.
        "20261024000600_flow_change_new_flow_v1.sql",
        # Las lecturas nativas del AE (20261025000100) suman lecturas y parchan el anclaje del AE y prender.
        "20261025000100_automation_expert_native_reads_v1.sql",
        # El btrim del nombre del producto en el pago rechazado (20261025000200, E-087) solo parcha
        # admit_portable_hotmart_payment_failure.
        "20261025000200_payment_failure_product_name_btrim.sql",
        # La lectura del link para la nota privada al derivar (20261025000300, F-034 D8):
        # una funcion nueva, no toca ninguna existente.
        "20261025000300_handoff_link_note_v1.sql",
        # Las conversaciones del comprador para pausar al agente (20261025000400,
        # E-100): una funcion nueva, no toca ninguna existente.
        "20261025000400_purchase_agent_pause_v1.sql",
        # La forma nativa con las variables del paso (20261026000100, E-115): parcha la
        # forma nativa y el compilador, y no toca las funciones de esta.
        "20261026000100_flow_engine_native_template_shape_v1.sql",
        # La oferta del evento en el caso nativo (20261026000200, E-122): parcha la
        # admision nativa y get_followup_execution_context; no redefine el motor del carrito.
        "20261026000200_flow_engine_native_offer_in_context_v1.sql",
        # La pagina de aprobacion (20261028000100, A′ PR 2): suma su rol, sus
        # sesiones y sus envoltorios, y no toca las funciones de esta.
        "20261028000100_flow_change_slack_approver_v1.sql",
        # El carrito nativo (20261028000200, E-161): parcha la admision y el arranque nativos,
        # la simulacion y la historia del AE, y vuelve a crear flow_engine_execution_context_v1.
        "20261028000200_flow_engine_native_cart_v1.sql",
        # Sumar ofertas a un scope publicado (20261028000300, E-163): solo el
        # trigger de pilot_scope_versions.
        "20261028000300_pilot_scope_offer_append_v1.sql",
        # La compra con nuestro link cuenta siempre (20261028000400, E-169):
        # el helper del cierre por el link y el correlador.
        "20261028000400_purchase_by_our_link_counts_v1.sql",
        # El doble caso del carrito (20261030000100, E-204): la admision nativa y el planificador
        # del carrito.
        "20261030000100_flow_engine_native_legacy_double_case_v1.sql",
        # El pago rechazado nativo (20261030000200, E-207): el disparador pago_fallido del motor nativo.
        "20261030000200_flow_engine_native_payment_failure_v1.sql",
        # La lista de las propuestas del AE (20261030000300, E-208): una lectura nueva.
        "20261030000300_flow_change_list_v1.sql",
        # Los frenos de la compra ven nuestro link (20261030000400, E-215): la tercera fuente.
        "20261030000400_portable_purchase_stops_see_our_link_v1.sql",
        # El primer contacto nativo (20261101000100, E-247): el disparador intencion del motor nativo.
        "20261101000100_flow_engine_native_intent_v1.sql",
        # El seguimiento a 24 h nativo (20261101000200, E-251): la base del silencio.
        "20261101000200_flow_engine_native_silence_v1.sql",
        # Los frenos del seguimiento despues de Z y con una ficha vigente (20261101000300, E-263).
        "20261101000300_followup_stops_after_last_touch_and_pending_payment_v1.sql",
        # La renovacion por respuesta y el cupon del turno (20261102000100, E-267).
        "20261102000100_recovery_coupon_by_reply_v1.sql",
        # Las solicitudes de plantilla de Meta (20261102000200, E-268, F-146 partes 1 y 2).
        "20261102000200_meta_template_requests_v1.sql",
        # El barrido del seguimiento a 24 h nativo (20261102000300, E-269).
        "20261102000300_flow_engine_native_silence_sweep_v1.sql",
        # El reciclado de un telefono de prueba (20261102000400, E-270, F-147 PR 1).
        "20261102000400_identity_recycle_v1.sql",
        # Los rechazos de Meta (20261103000500, E-284).
        "20261103000500_meta_delivery_rejections_v1.sql",
        # El historial de la pagina de aprobacion (20261103000600, E-295).
        "20261103000600_flow_approval_history_v1.sql",
        # Si la persona ya es cliente (20261103000700, E-297).
        "20261103000700_customer_status_v1.sql",
        # Las cuatro ramas del pago rechazado nativo (20261103000900, E-306).
        "20261103000900_flow_engine_native_payment_failure_branches_v1.sql",
        # El aviso de derivaciones sin atender (20261103001000, E-309).
        "20261103001000_handoff_wait_alerts_v1.sql",
        # La etiqueta de un segmento en un flujo nativo (20261103001300, E-316): un reemplazo contado en la forma nativa.
        "20261103001300_flow_engine_native_segment_label_v1.sql",
        # La entrada a una campana: lo que contesto cada conversacion a la pregunta (20261103001500, E-317).
        "20261103001500_segment_entry_answers_v1.sql",
        # El origen de un recorrido nativo para la campana por landing (20261103001700, E-321): una lectura de service_role.
        "20261103001700_flow_engine_native_campaign_origin_v1.sql",
        # El cierre del caso por el cupon de una campana (20261106000100, E-339): una RPC de service_role.
        "20261106000100_recovery_case_segment_coupon_close_v1.sql",
        # El rechazo de la cuenta espera a que la cuenta vuelva (20261107000100, E-348): dos tablas y ocho RPC de service_role.
        "20261107000100_meta_account_hold_retry_v1.sql",
        # El almacen dice quien ejecuta cada flujo (20261108000100, E-353): una clave mas en read_flow_store_v1.
        "20261108000100_flow_store_route_executor_v1.sql",
        # La base no publica una version nativa que el motor no ejecuta (20261108004100, E-357).
        "20261108004100_flow_change_publish_native_version_guard_v1.sql",
        # Las campanas del Automation Expert como dato (20261108005000, E-355).
        "20261108005000_agent_campaigns_v1.sql",
        # El sondeo de Meta y el aviso en el hilo (20261109000100, E-361).
        "20261109000100_meta_template_request_notices_v1.sql",
        # La oferta de la campana en el link del agente (20261110000500, E-410).
        "20261110000500_campaign_offer_checkout_issuance_v1.sql",
        "20261111000100_close_recovery_case_without_pending_touch_v1.sql",
        "20261111000200_pending_cancel_keeps_first_contact_v1.sql",
        # Los numeros del tablero (20261112200000, E-507): una lectura nueva.
        "20261112200000_read_results_v1.sql",
        # El motor nativo de varios toques (20261112210000, E-483).
        "20261112210000_e483_native_multitouch_v1.sql",
        # en_curso: cancelar en el nativo (20261112210100, E-483, C8).
        "20261112210100_e483_native_cancel_in_flight_v1.sql",
        # prioridad.le_gana_a en el nativo (20261112210200, E-483, C7).
        "20261112210200_e483_native_priority_wins_v1.sql",
        # El pago rechazado completo en el nativo: B1 por motivo y B2 o Z (20261112210300, E-483, C3).
        "20261112210300_e483_native_condition_after_send_v1.sql",
        # El pago rechazado sin formulario de una oferta de campana (20261112210400, E-483, pieza PF).
        "20261112210400_e483_payment_failure_by_phone_v1.sql",
        # El cupon propio por persona en el nativo (20261112210500, E-483, C2).
        "20261112210500_e483_native_personal_coupon_v1.sql",
        # El evento de un disparo por audiencia en el nativo (20261112210600, E-483, para E-484).
        "20261112210600_e483_native_audience_source_v1.sql",
        "20261112220000_flow_audience_triggers_v1.sql",
        "20261112230000_e483_native_person_cap_v1.sql",
        # La ficha de OXXO nativa (20261113200000, E-528, C4).
        "20261113200000_e528_native_payment_slip_v1.sql",
        # El correlador que decide solo y su pregunta (20261114000100 y 20261114000150, E-536).
        "20261114000100_identity_link_decider_v1.sql",
        "20261114000150_identity_link_question_v1.sql",
        # Las ofertas huerfanas de Hotmart (20261114000300, E-565).
        "20261114000300_hotmart_unknown_offers_v1.sql",
        # El producto que suma el AE (20261115000100, E-569).
        "20261115000100_agent_products_v1.sql",
        # Publicar con siembra el producto del AE (20261115000200, E-575).
        "20261115000200_agent_products_publish_v1.sql",
        # La audiencia de hoy de un flujo de audiencia para el rol del agente (20261116000100, E-622).
        "20261116000100_flow_audience_reach_v1.sql",
        # El registro de permiso de WhatsApp (20261116000200, E-627).
        "20261116000200_permission_registry_v1.sql",
        # El destinatario de un flujo nativo de audiencia (20261117000500, E-661).
        "20261117000500_flow_engine_native_audience_recipient_v1.sql",
        # La repeticion de un flujo de audiencia cuenta solo a quien arranco (20261117000600, E-665).
        "20261117000600_flow_audience_repeat_counts_started_v1.sql",
        # Los motivos de quien no arranco en un envio a una audiencia (20261117000700, E-666).
        "20261117000700_flow_audience_start_reasons_v1.sql",
        # El numero de conversacion de los avisos del correlador (20261118000300, E-656).
        "20261118000300_identity_link_conversation_number_account_v1.sql",
        # El choque de identidad en la admision es un rechazo con nombre (20261125000100).
        "20261125000100_flow_engine_admission_identity_mismatch_v1.sql",
        # El almacen del masivo (20261125000200).
        "20261125000200_bulk_send_store_v1.sql",
        # Preparar y los vetos de la base del masivo (20261125000300).
        "20261125000300_bulk_send_prepared_and_base_vetoes_v1.sql",
        # El registro por persona del masivo (20261125000400).
        "20261125000400_bulk_send_recipients_read_v1.sql",
        # La pausa del agente (20261126100000, 5.4).
        "20261126100000_agent_global_pause_v1.sql",
        # La instruccion temporal para todas las conversaciones (20261126200000, 5.3 de Z1).
        "20261126200000_agent_temporary_instructions_v1.sql",
        # Exportar contactos (20261126300000).
        "20261126300000_contact_export_v1.sql",
        # Las reglas de palabra clave (20261126400000, Z1 3.9).
        "20261126400000_keyword_rules_v1.sql",
        # Las corridas del juez (20261126500000, 4.9).
        "20261126500000_agent_campaign_judge_runs_v1.sql",
        # El conocimiento vivo del AE (20261126600000, pieza 5.5).
        "20261126600000_agent_live_knowledge_v1.sql",
        # El pais y la hora del evento de la audiencia (20261126700000, piezas 4.4 y 4.5).
        "20261126700000_flow_audience_country_and_event_hour_v1.sql",
        # Las fases del lanzamiento (20261126800000).
        "20261126800000_agent_campaign_phases_v1.sql",
        # Los frenos ante Meta (20261127100000, F1).
        "20261127100000_meta_enforcement_brakes_v1.sql",
        # El texto fijo en las variables de un paso nativo (20261127300000, F4).
        "20261127300000_flow_engine_literal_variables_v1.sql",
        # El flujo de la palabra clave (20261127400000, Z2 3.9).
        "20261127400000_flow_engine_keyword_trigger_v1.sql",
        # La confirmacion de registro (20261127500000, 4.3).
        "20261127500000_own_forms_registration_confirmation_v1.sql",
        # El texto fijo tercero del seguimiento por silencio (20261128100000, U4).
        "20261128100000_flow_engine_native_silence_literal_v1.sql",
        # La reanudacion por la decision vista de una persona (20261128200000, E-577).
        "20261128200000_operator_resume_attends_handoff_v1.sql",
        # El cierre de la conversacion que Chatwoot resolvio (20261128300000, parte 3 de E-539).
        "20261128300000_close_resolved_conversation_v1.sql",
        # El recordatorio antes del evento de un registro (20261128400000, T6).
        "20261128400000_own_forms_registration_reminder_v1.sql",
        # A quien va un masivo (20261201000100, bulk-send-audience-v1).
        "20261201000100_bulk_send_audience_v1.sql",
        # Las listas para ir a buscar de la exportacion (20261203100000, contact-export-v1.1).
        "20261203100000_contact_export_recover_lists_v1.sql",
        # La oferta que suma el AE (20261210100000, instance-offer-additions-v1).
        "20261210100000_instance_offer_additions_v1.sql",
        "20261210200000_instance_offer_publish_v1.sql",
        # El tope por persona cuenta el masivo y no frena el registro (20261211100000, G1-16).
        "20261211100000_person_cap_bulk_and_registration_v1.sql",
        "20261211200000_template_header_media_v1.sql",
        "20261211300000_meta_template_request_media_header_v1.sql",
        # El mismo movil en dos formas (20261219100000 y 20261219200000, 1.54.3).
        "20261219100000_followup_acceptance_keeps_foreign_conversation_pointer_v1.sql",
        "20261219200000_flow_engine_native_identity_by_phone_variants_v1.sql",
        # El flujo pone la etiqueta que se elija (20261222100000, flow-chosen-labels-v1).
        "20261222100000_flow_chosen_labels_v1.sql",
        # Los carritos que quedaban sin mensaje (20261223200000, DAN-265).
        "20261223200000_carts_left_without_message_v1.sql",
    ]
    later = (MIGRATIONS / names[position + 1]).read_text(encoding="utf-8")
    assert "create or replace" not in later.lower()
    reads = re.sub(r"--[^\n]*", "", (MIGRATIONS / names[position + 2]).read_text(encoding="utf-8")).lower()
    assert "create or replace" not in reads and "create function" not in reads
    # Correrla dos veces aborta.
    assert "flow_engine_motor_already_applied" in sql


def test_the_patched_functions_are_only_touched_by_anchor() -> None:
    code = _code().lower()
    for name in PATCHED:
        assert f"create or replace function public.{name}(" not in code, name
        assert f"create function public.{name}(" not in code, name
        assert f"'public.{name}(" in code, name
    # El unico reemplazo entero es la capacidad del motor.
    replaced = re.findall(r"create or replace function public\.([a-z_0-9]+)\(", code)
    assert replaced == ["_flow_engine_route_kinds"]
    assert "select array['carrito']::text[]" in code
    # El metodo de 20261007000100: la definicion vigente, el ancla una sola
    # vez, la marca ausente, el duenio, y la marca presente despues.
    assert code.count("pg_get_functiondef(") >= 8
    assert "unexpected_flow_engine_motor_definition" in code
    assert "flow_engine_motor_owner_mismatch" in code
    assert "flow_engine_motor_definition_not_replaced" in code


def test_every_marker_has_its_begin_and_end_and_its_anchor_comes_from_the_live_definition() -> None:
    sql = _sql()
    for name, (markers, origin) in PATCHED.items():
        for marker in markers:
            uses = sum(marker in other for other, _ in PATCHED.values())
            assert sql.count(f"-- {marker}: begin") == uses, marker
            assert sql.count(f"-- {marker}: end") == uses, marker
        origin_sql = next(MIGRATIONS.glob(f"{origin}_*.sql")).read_text(encoding="utf-8")
        assert name in origin_sql, (name, origin)
    anchors = {
        "    if v_route.executor = 'motor' then\n": "20261021000200",
        "    insert into public.flow_engine_routes (flow_id, executor, legacy_kind, legacy_scope_key, generation,\n":
            "20261021000200",
        "    -- flow_engine_legacy_guard: begin\n": "20261021000200",
        "        from public.pilot_outbound_request_authorizations authrow\n"
        "        where authrow.action_id = p_action_id\n"
        "          and authrow.attempt_id = p_attempt_id\n": "20260810000300",
        "    if v_decision = 'defer' then\n": "20260805000300",
        "            'purchase_detected_any_offer'\n        ) then\n": "20261019000300",
    }
    for anchor, origin in anchors.items():
        origin_sql = next(MIGRATIONS.glob(f"{origin}_*.sql")).read_text(encoding="utf-8")
        # En la migracion de origen, el texto esta tal cual (el cuerpo de la
        # funcion) o como literal E'' (un ancla de un parche anterior).
        lines = [line for line in anchor.split("\n") if line.strip()]
        assert anchor in origin_sql or all(line.replace("'", "''") in origin_sql for line in lines), (anchor, origin)
        # En esta migracion, el ancla va como literal E'', por partes.
        assert all(line.replace("'", "''") in sql for line in anchor.split("\n") if line.strip()), anchor


def test_only_the_four_of_service_role_are_granted() -> None:
    code = _code()
    grants = re.findall(r"grant execute on function (public\.[a-z_0-9]+\()", code)
    assert sorted(grants) == sorted({signature.split("(")[0] + "(" for signature in SERVICE_ROLE})
    assert len(re.findall(r"\bgrant\b", code)) == 4
    assert code.count("if to_regrole('service_role') is not null then") == 4
    # Toda funcion nueva se revoca a public y a cada rol de la API.
    created = set(re.findall(r"create function public\.([a-z_0-9]+)\(", code))
    acl = "".join(code.split("do $acl_")[1:])
    revoked = set(re.findall(r"public\.([a-z_0-9]+)\(", acl))
    assert created <= revoked, created - revoked
    assert len(created) == 15
    assert "anon" in acl and "authenticated" in acl


def test_the_admission_binds_the_audience_with_the_wrapper_helper() -> None:
    code = _code()
    helper = code.split("create function public._portable_cart_audience_checks(", 1)[1].split("$function$;", 1)[0]
    assert "public._lancemos_pilot_audience_intent(" in helper
    assert "correlation.outcome = 'resolved'" in helper
    # La admision no llama a la evaluacion del scope: la regla de la audiencia
    # (validate_pilot_scope_audience_mode.mjs) queda como esta.
    assert "evaluate_lancemos_pilot_scope(" not in code
    # Y no redefine la historia (el tope de 20261021000300 queda).
    assert "read_flow_engine_history_v1" not in code


def test_the_reasons_for_the_bridge_of_today_have_no_colon_nor_digits() -> None:
    code = _code()
    # El plan: el bridge de hoy descarta un motivo con dos puntos o digitos.
    assert "translate(v_flow_engine_admission.engine_reason, '':0123456789'', ''_'')" in code
    # El arranque: sin dos puntos.
    assert "translate(v_flow_engine_auth.engine_reason, '':'', ''_'')" in code
    # La admision y el arranque del motor nunca devuelven otra forma de motivo
    # que la de las tablas del motor.
    assert "'^[a-z0-9_:]{1,80}$'" in code


def test_the_turned_off_run_closes_the_attempt_as_failed_before_request() -> None:
    code = _code()
    block = code.split("elsif v_outcome = 'terminado' then", 1)[1].split("end if;\n\n    return query", 1)[0]
    # El intento reservado no tiene request_started_at: el CHECK de
    # followup_delivery_attempts solo deja failed_before_request.
    assert "outcome = 'failed_before_request'" in block
    assert "reason_code = 'flujo_apagado'" in block
    assert "for update of contact_row" in block
    assert "current_action_lease_not_found" in block
