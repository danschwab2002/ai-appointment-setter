"""La migracion de las rutas del motor de flujos (20261021000200, la T2.3a).

Lo que se prueba aca sin base: que la consulta de la historia sea la v3
generada (no una copia a mano), que la forma de los pasos de la gemela de SQL
sea la de Python, que los permisos sean solo las dos lecturas, y que el JSON
Schema de read_flow_engine_v1 sea el que usa la prueba de PGlite. El
comportamiento lo prueba validate_flow_engine_v1.mjs (PGlite) y la carrera,
real_postgres_flow_engine.py.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from typing import Any

import pytest

from bridge.flow_policy import STEPS_BY_LEGACY_KIND

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "supabase" / "migrations" / "20261021000200_flow_engine_routes_v1.sql"
SCHEMA = ROOT / "tests" / "fixtures" / "flow_engine" / "read_flow_engine_v1.schema.json"
GENERATOR_SPEC = importlib.util.spec_from_file_location(
    "flow_engine_history_sql", ROOT / "scripts" / "flow_engine_history_sql.py")
assert GENERATOR_SPEC and GENERATOR_SPEC.loader
GENERATOR = importlib.util.module_from_spec(GENERATOR_SPEC)
GENERATOR_SPEC.loader.exec_module(GENERATOR)


def _sql() -> str:
    return MIGRATION.read_text(encoding="utf-8")


def _code() -> str:
    return re.sub(r"--[^\n]*", "", _sql())


def test_it_is_one_transaction_and_comes_right_after_the_t4b() -> None:
    sql = _sql()
    assert "\nbegin;\n" in sql and sql.rstrip().endswith("commit;")
    names = sorted(path.name for path in (ROOT / "supabase" / "migrations").glob("*.sql"))
    position = names.index(MIGRATION.name)
    # Va despues de la T4b, que crea el rol al que concede las lecturas.
    assert names[position - 1] == "20261021000100_automation_expert_change_v1.sql"
    # Y antes del tope de la historia, que solo cambia una constante de
    # read_flow_engine_history_v1.
    assert names[position + 1] == "20261021000300_flow_engine_history_cap_v1.sql"
    # Y despues, la lectura de /flows mas rapida (que no toca nada de esta) y
    # el camino del motor para el carrito (la T2.3b), que reemplaza la
    # capacidad, la guarda y crear la ruta sobre sus definiciones vigentes.
    assert names[position + 2:] == [
        "20261021000400_automation_expert_flows_speed_v1.sql",
        "20261022000100_flow_engine_motor_carrito_v1.sql",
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
        # admision nativa y get_followup_execution_context, y no toca las funciones de esta.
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


def test_the_history_query_is_the_v3_generated_not_a_copy() -> None:
    query = GENERATOR.QUERY.read_text(encoding="utf-8")
    generated = GENERATOR.generate(query)
    assert GENERATOR.embedded(_sql()) == generated
    assert GENERATOR.main(["--check"]) == 0
    # La cabecera de la v3 (la activacion de la v7) no queda: la ventana es p_since.
    assert "pilot_scope_version_activated:" not in generated
    assert "p_since + interval '1 day' as desde" in generated
    assert "gen_random_uuid()::text as sal" in generated


def test_a_lost_anchor_of_the_v3_fails_loudly() -> None:
    query = GENERATOR.QUERY.read_text(encoding="utf-8")
    broken = query.replace("     where rc.source = 'hotmart'\n", "     where rc.source in ('hotmart')\n")
    with pytest.raises(GENERATOR.HistoryQueryError, match="casos_del_producto"):
        GENERATOR.generate(broken)


def test_the_legacy_steps_of_the_sql_twin_are_the_python_ones() -> None:
    literal = re.search(r"\$steps\$(.*?)\$steps\$", _sql(), re.S)
    assert literal
    in_sql = json.loads(literal.group(1))
    in_python = {
        kind: [{"step_key": step.step_key, "coupon_ordinal": step.coupon_ordinal,
                "variables": list(step.variables) if step.variables is not None else None,
                "coupon_variables": list(step.coupon_variables) if step.coupon_variables is not None else None}
               for step in steps]
        for kind, steps in STEPS_BY_LEGACY_KIND.items()
    }
    assert in_sql == in_python


def test_only_the_two_reads_are_granted_and_the_agent_role_behind_to_regrole() -> None:
    code = _code()
    grants = re.findall(r"grant\s+(.+?)\s+to\s+([a-z_]+)", code)
    assert grants == [("execute on function %s", "service_role"),
                      ("execute on function %s", "automation_expert_change")]
    block = code.split("foreach v_function in array array[", 2)[2]
    listed = re.findall(r"'public\.([a-z_0-9]+\([^']*\))'", block.split("]::regprocedure[]", 1)[0])
    assert listed == ["read_flow_engine_v1(jsonb,text)", "read_flow_engine_history_v1(jsonb,text,timestamptz)"]
    assert "if to_regrole('automation_expert_change') is not null then" in code
    assert "if to_regrole('service_role') is not null then" in code
    # Toda funcion nueva se revoca a public y a cada rol de la API.
    created = re.findall(r"create function public\.([a-z_0-9]+)\(", code)
    revoked = re.findall(r"'public\.([a-z_0-9]+)\(", code.split("do $acl$", 1)[1])
    assert sorted(set(created)) == sorted(set(revoked))
    assert len(created) == 23


def test_the_guard_goes_on_the_live_definition_of_seven_functions() -> None:
    sql = _sql()
    for name, migration in (
        ("plan_lancemos_pilot_cart_recovery", "20260930000300"),
        ("plan_portable_payment_failure_recovery", "20261019000200"),
        ("plan_portable_payment_slip_recovery", "20261019000100"),
        ("mark_lancemos_pilot_request_started", "20261001000100"),
        ("mark_portable_payment_failure_request_started", "20261019000700"),
        ("mark_portable_payment_slip_request_started", "20261019000400"),
        ("authorize_lancemos_pilot_request_start", "20261007000100"),
    ):
        assert re.search(rf"--\s+{name}\s\.*\s{migration}\n", sql), name
        assert f"'public.{name}(" in sql, name
    code = _code()
    # El metodo de 20261007000100: el ancla una sola vez y la marca ausente.
    assert "pg_get_functiondef(v_signature::regprocedure)" in code
    assert "unexpected_flow_engine_guard_definition" in code
    assert "create or replace function public.plan_" not in code.lower()
    assert "create or replace function public.mark_" not in code.lower()


# Un validador de JSON Schema con las palabras que usa el archivo, como el de
# la prueba de PGlite: type, const, enum, pattern, minimum, maxItems,
# required, properties, additionalProperties false, items y $ref a $defs.
SCHEMA_KEYWORDS = {"$schema", "$id", "title", "description", "$defs", "$ref", "type", "const", "enum",
                   "pattern", "minimum", "maxItems", "required", "properties", "additionalProperties", "items"}


def _errors(value: Any, schema: dict[str, Any], root: dict[str, Any], path: str = "$") -> list[str]:
    if "$ref" in schema:
        return _errors(value, root["$defs"][schema["$ref"].removeprefix("#/$defs/")], root, path)
    out: list[str] = []
    kinds = schema.get("type")
    kinds = [kinds] if isinstance(kinds, str) else kinds
    actual = ("null" if value is None else "boolean" if isinstance(value, bool) else "integer"
              if isinstance(value, int) else "number" if isinstance(value, float) else "string"
              if isinstance(value, str) else "array" if isinstance(value, list) else "object")
    if kinds and actual not in kinds and not (actual == "integer" and "number" in kinds):
        return [f"{path}: tipo {actual}"]
    if "const" in schema and value != schema["const"]:
        out.append(f"{path}: const")
    if "enum" in schema and value not in schema["enum"]:
        out.append(f"{path}: enum")
    if "pattern" in schema and isinstance(value, str) and not re.search(schema["pattern"], value):
        out.append(f"{path}: pattern")
    if "minimum" in schema and actual in ("integer", "number") and value < schema["minimum"]:
        out.append(f"{path}: minimum")
    if "maxItems" in schema and isinstance(value, list) and len(value) > schema["maxItems"]:
        out.append(f"{path}: maxItems")
    if isinstance(value, dict):
        out += [f"{path}.{key}: falta" for key in schema.get("required", ()) if key not in value]
        for key, child in value.items():
            if key in schema.get("properties", {}):
                out += _errors(child, schema["properties"][key], root, f"{path}.{key}")
            elif schema.get("additionalProperties") is False:
                out.append(f"{path}.{key}: de mas")
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            out += _errors(item, schema["items"], root, f"{path}[{index}]")
    return out


def _keywords(node: Any) -> set[str]:
    if isinstance(node, dict):
        found = set()
        for key, child in node.items():
            if key in ("properties", "$defs"):
                for sub in child.values():
                    found |= _keywords(sub)
            else:
                found.add(key)
                found |= _keywords(child) if key in ("items",) else set()
        return found
    return set()


def _example() -> dict[str, Any]:
    """La respuesta de la seccion 1 del contrato, con valores."""
    return {
        "contract": "flow-engine-v1",
        "contract_version": "1.0.0",
        "database_at": "2026-10-21T18:00:00.000000Z",
        "engine": {"capabilities": "v1", "rules_version": 2},
        "flows": [{
            "flow_id": "1b000001-0000-4000-8000-00000000c001",
            "product_ref": "att1",
            "flow_key": "carrito",
            "state": "prendido",
            "active_version": 1,
            "generation": 3,
            "route": {"executor": "legado", "legacy_kind": "carrito", "legacy_scope_key": "att1-recuperacion",
                      "generation": 0, "changed_at": "2026-10-21T18:00:00.000000Z"},
            "versions": [{"version": 1, "definition": {"esquema": "setter-flujo/v1"},
                          "definition_sha256": "a" * 64, "published_at": "2026-10-21T18:00:00.000000Z",
                          "pool": "att1-recuperacion", "in_flight": 12}],
        }, {
            "flow_id": "1b000001-0000-4000-8000-00000000c003",
            "product_ref": "att1",
            "flow_key": "precheckout",
            "state": "apagado",
            "active_version": None,
            "generation": 0,
            "route": None,
            "versions": [],
        }],
        "next": None,
    }


def test_the_schema_only_uses_the_keywords_both_validators_know() -> None:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    assert _keywords(schema) <= SCHEMA_KEYWORDS
    for definition in schema["$defs"].values():
        assert _keywords(definition) <= SCHEMA_KEYWORDS


def test_the_contract_example_passes_and_personal_data_does_not() -> None:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    assert _errors(_example(), schema, schema) == []
    with_phone = _example()
    with_phone["flows"][0]["telefono"] = "5215512345678"
    assert _errors(with_phone, schema, schema) == ["$.flows[0].telefono: de mas"]
    with_contact = _example()
    with_contact["flows"][0]["versions"][0]["contact_id"] = "x"
    assert _errors(with_contact, schema, schema) == ["$.flows[0].versions[0].contact_id: de mas"]
    local_time = _example()
    local_time["database_at"] = "2026-10-21T15:00:00.000000-03:00"
    assert _errors(local_time, schema, schema) == ["$.database_at: pattern"]
    bad_executor = _example()
    bad_executor["flows"][0]["route"]["executor"] = "otro"
    assert _errors(bad_executor, schema, schema) == ["$.flows[0].route.executor: enum"]
