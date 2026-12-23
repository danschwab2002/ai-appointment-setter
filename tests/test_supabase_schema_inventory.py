from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INVENTORY = ROOT / "scripts" / "supabase_schema_inventory.sql"
ACL_INVENTORY = ROOT / "scripts" / "supabase_acl_inventory.sql"
MIGRATIONS = ROOT / "supabase" / "migrations"


def _without_comments_and_literals(sql: str) -> str:
    sql = re.sub(r"--[^\n]*", "", sql)
    return re.sub(r"'(?:''|[^'])*'", "''", sql)


def test_supabase_inventories_are_catalog_only() -> None:
    forbidden = {
        "alter",
        "call",
        "create",
        "delete",
        "do",
        "drop",
        "grant",
        "insert",
        "revoke",
        "truncate",
        "update",
    }
    for path in (INVENTORY, ACL_INVENTORY):
        executable = _without_comments_and_literals(path.read_text(encoding="utf-8"))
        observed = {
            token.lower() for token in re.findall(r"\b[A-Za-z_]+\b", executable)
        }

        assert forbidden.isdisjoint(observed), path
        assert executable.strip().lower().startswith("with"), path
        assert executable.count(";") == 1, path


def test_supabase_schema_inventory_covers_every_canonical_migration() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    documented = re.findall(r"'(\d{14}_[a-z0-9_]+\.sql)'", sql)
    canonical = [path.name for path in sorted(MIGRATIONS.glob("*.sql"))]

    assert documented == canonical
    assert len(documented) == len(set(documented))


def test_supabase_schema_inventory_reports_non_authoritative_fingerprints() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")

    assert "fingerprint_present" in sql
    assert "fingerprint_absent" in sql
    assert "fingerprint_partial" in sql
    assert "migration_applied" not in sql
    assert "select\n    version" in sql.lower()


def test_daily_feedback_fencing_fingerprint_covers_oidc_retention_boundary() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    fingerprint = sql.split("'20260911000100'", 1)[1].split(")\nselect", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", fingerprint)

    assert (
        "public.complete_daily_feedback_oidc_v1(text,text,text,text,text,text,timestamptz)"
        in compact_fingerprint
    )
    assert "p_session_expires_at>v_batch.retention_expires_at" in compact_fingerprint
    assert "invalid_notification_retry" in fingerprint
    assert "p_retry_secondsisnull" in compact_fingerprint
    assert "p_retry_secondsnotbetween1and900" in compact_fingerprint
    assert "daily_feedback_notification_envelope_lease_and_oidc_retention_fencing" in fingerprint


def test_daily_feedback_multi_reviewer_fingerprint_covers_batch_authority() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    fingerprint = sql.split("'20260911000200'", 1)[1].split(")\nselect", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", fingerprint)

    assert "daily_feedback_batch_reviewer_bindings" in fingerprint
    assert "configure_daily_feedback_scope_v2" in fingerprint
    assert "purge_expired_daily_feedback_v2" in fingerprint
    assert "accountable_reviewer_refs" in fingerprint
    assert "joinpublic.daily_feedback_batch_reviewer_bindings" in compact_fingerprint
    assert "reviewer_set_must_have_four" in fingerprint
    assert "all_reviewers_must_be_deletion_accountable" in fingerprint
    assert "(s.enabledorp_force)" in compact_fingerprint
    assert "reviewer_set_incomplete" in fingerprint
    assert "brb.oidc_subject=rb.oidc_subject" in fingerprint
    assert "relrowsecurity" in fingerprint
    assert "has_table_privilege" in fingerprint
    assert "daily_feedback_purge_tombstones_immutable" in fingerprint
    assert "daily_feedback_tombstone_immutable_guard" in fingerprint
    assert "v_authoritative_now:=clock_timestamp()" in compact_fingerprint
    assert "p_limitisnull" in compact_fingerprint
    assert "configure_daily_feedback_scope_v1" in fingerprint
    assert "brb.slack_user_id=p_slack_user_id" in fingerprint
    assert "get_daily_feedback_readiness_v1" in fingerprint
    assert "notification_state=''delivery_unknown''" in fingerprint


def test_operator_correlation_private_identity_fingerprint_covers_exact_rpc_acl() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    fingerprint = sql.split("'20260912000100'", 1)[1].split(")\nselect", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", fingerprint)

    signature = "public.get_operator_unresolved_correlation(text,text,uuid)"
    assert signature in compact_fingerprint
    assert "'''normalized_email'',identity.normalized_email" in compact_fingerprint
    assert "'''normalized_phone'',identity.normalized_phone" in compact_fingerprint
    assert "intent.tenant_ref=scope.tenant_ref" in compact_fingerprint
    assert "intent.funnel_ref=scope.funnel_ref" in compact_fingerprint
    assert "lower(intent.product_ref)=lower(scope.purchase_intent_product_ref)" in compact_fingerprint
    assert "intent.offer_ref=scope.offer_ref" in compact_fingerprint
    assert "has_function_privilege('service_role',oid,'EXECUTE')" in compact_fingerprint
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact_fingerprint
    assert "nothas_function_privilege('authenticated',oid,'EXECUTE')" in compact_fingerprint


def test_absolute_deadline_fingerprint_checks_semantics_and_rejects_chaining() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")

    assert "min(attempt.accepted_at)" in sql
    assert "v_next_due_at := v_sequence_started_at + v_next_delay" in sql
    assert "v_next_due_at := p_now + v_next_delay" in sql
    assert "followup_policy_step_offsets_validate" in sql


def test_hotmart_base_search_path_fingerprint_uses_exact_signatures() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    fingerprint = sql.split("'20260820000200'", 1)[1].split(")\nselect", 1)[0]

    assert re.search(
        r"to_regprocedure\(\s*'public\._admit_hotmart_purchase_approved_base\(text,jsonb\)'\s*\)",
        fingerprint,
    )
    assert re.search(
        r"to_regprocedure\(\s*'public\._admit_hotmart_cart_abandonment_base\(text,jsonb\)'\s*\)",
        fingerprint,
    )
    assert "proname in" not in fingerprint


def test_hotmart_contract_fingerprint_uses_exact_legacy_and_wrapper_signatures() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    fingerprint = sql.split("'20260820000400'", 1)[1].split(")\nselect", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", fingerprint)

    for signature in (
        "public.admit_hotmart_purchase_approved(text,jsonb)",
        "public.admit_hotmart_cart_abandonment(text,jsonb)",
        "public.admit_and_correlate_hotmart_purchase_approved(text,jsonb,text,text)",
        "public.admit_and_correlate_hotmart_cart_abandonment(text,jsonb,text,text)",
    ):
        assert f"to_regprocedure('{signature}')" in compact_fingerprint
    assert "proname" not in fingerprint


def test_precheckout_readiness_fingerprint_binds_timer_to_exact_policy() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    fingerprint = sql.split("'20260829000500'", 1)[1].split(")\nselect", 1)[0]
    compact_fingerprint = re.sub(r"\s+", " ", fingerprint)

    assert "join public.followup_policy_versions policy" in compact_fingerprint
    assert "policy.policy_key = binding.policy_key" in compact_fingerprint
    assert "policy.version = binding.policy_version" in compact_fingerprint
    assert (
        "binding.policy_key = 'johanna-precheckout-delayed-first-touch-timer'"
        in compact_fingerprint
    )
    assert "binding.policy_version = 1" in compact_fingerprint
    assert "policy.status = 'published'" in compact_fingerprint
    assert "policy.grace_period = interval '60 minutes'" in compact_fingerprint


def test_whatsapp_phone_equivalence_fingerprint_checks_the_portable_functions() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # Hasta la fila siguiente: las cuentas de abajo son de esta migracion sola.
    fingerprint = sql.split("'20261001000100'", 1)[1].split("'20261001000200'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", fingerprint)

    for signature in (
        "public._whatsapp_phone_canonical(text)",
        "public._whatsapp_phone_variants(text)",
        "public._correlate_portable_hotmart_purchase_intent(uuid)",
        "public.admit_portable_hotmart_cart_abandonment(text,text,integer,text,jsonb,text,text)",
        "public.admit_portable_hotmart_payment_failure(text,text,integer,text,jsonb,text,text)",
        "public.admit_portable_hotmart_purchase_approved(text,text,integer,text,jsonb,text,text)",
        "public._portable_consented_intent_reason(uuid,uuid,text)",
        "public.plan_portable_payment_failure_recovery(uuid,uuid,text,text,text,text,integer,"
        "timestamptz,bigint,bigint,text,text,integer)",
        "public._portable_chatwoot_opt_out_stop(bigint,uuid,text)",
        "public.mark_lancemos_pilot_request_started(uuid,uuid,text,bigint,timestamptz)",
        "public.mark_portable_payment_failure_request_started(uuid,uuid,text,bigint,timestamptz)",
        "public.reserve_portable_checkout_issuance_v2(uuid,text,bigint,bigint,bigint,text,text,"
        "timestamptz)",
    ):
        assert f"to_regprocedure('{signature}')" in compact_fingerprint, signature
    assert "proname" not in fingerprint
    # Los cuatro helpers nuevos no son entrypoints: ni service_role los ejecuta.
    assert compact_fingerprint.count("nothas_function_privilege('service_role',") == 4
    # Los dos arranques del piloto frenan con el opt-out en las dos formas.
    assert "position('_portable_chatwoot_opt_out_stop('indefinition)>0" in compact_fingerprint
    assert "pilot_chatwoot_opt_out_stop" in fingerprint
    # La comparacion exacta del telefono no puede quedar en el correlador
    # portable ni en la compra, y carrito y pago fallido no pueden volver al
    # correlador compartido.
    assert compact_fingerprint.count("position('intent.normalized_phone=v_phone'indefinition)=0") == 2
    assert "position('public.correlate_hotmart_purchase_intent('indefinition)=0" in compact_fingerprint
    assert "consented_intent_contact_phone_mismatch" in fingerprint
    assert "consented_intent_prior_opt_out" in fingerprint
    assert "whatsapp_equivalent" in fingerprint
    # La reserva portable del enlace: un entrypoint solo de service_role, con la
    # intencion buscada por las formas y el opt-out mirado en cada una.
    assert (
        "position('intent.normalized_phone=any(public._whatsapp_phone_variants(p_external_user_id))'"
        "indefinition)>0" in compact_fingerprint
    )
    assert (
        "position('intent.normalized_phone=p_external_user_id'indefinition)=0"
        in compact_fingerprint
    )
    assert "position('asopt_out_form(user_id)'indefinition)>0" in compact_fingerprint
    # Diez chequeos: la reserva portable es el decimo.
    assert ",10,'whatsapp_phone_equivalence_portable_runtime'" in compact_fingerprint
    assert "whatsapp_phone_equivalence_portable_runtime" in fingerprint


def test_portable_precheckout_first_contact_fingerprint_checks_table_checks_and_functions() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # Hasta la fila siguiente: las cuentas de abajo son de esta migracion sola.
    fingerprint = sql.split("'20261001000200'", 1)[1].split("'20261001000300'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", fingerprint)

    for signature in (
        "public._portable_precheckout_stop_reason(uuid,uuid)",
        "public._find_portable_precheckout_contact(uuid)",
        "public._ensure_portable_precheckout_contact(uuid,uuid)",
        "public._plan_portable_precheckout_first_contact(uuid,uuid,uuid,text,integer)",
        "public.admit_and_plan_portable_lead_precheckout(text,text,integer,text,jsonb,jsonb,text,integer)",
        "public.reevaluate_portable_precheckout_action(uuid,text,bigint,timestamptz,boolean,text,"
        "text,timestamptz,text,boolean,boolean,boolean,boolean,boolean)",
        "public.mark_portable_precheckout_request_started(uuid,uuid,text,bigint,timestamptz)",
        "public.get_portable_precheckout_pilot_runtime_status(text,integer,text,text,text)",
    ):
        assert f"to_regprocedure('{signature}')" in compact_fingerprint, signature
    assert "proname" not in fingerprint
    # La tabla del resultado de cada plan: con RLS y sin privilegios de
    # service_role. Los cuatro helpers, tampoco ejecutables por service_role.
    assert "to_regclass('public.portable_precheckout_first_contact_plans')" in compact_fingerprint
    assert "relrowsecurity" in fingerprint
    assert compact_fingerprint.count("nothas_table_privilege('service_role',oid,") == 2
    assert "nothas_function_privilege('service_role',oid,'EXECUTE')" in compact_fingerprint
    # Los tres checks con su valor nuevo.
    for constraint, value in (
        ("recovery_cases_source_check", "landing"),
        ("recovery_case_events_event_role_check", "precheckout_intent"),
        ("followup_sequences_reason_check", "precheckout_intent"),
    ):
        assert (
            f"conname='{constraint}'andposition('{value}'inpg_get_constraintdef(oid))>0"
            in compact_fingerprint
        ), constraint
    # El plan corre los triggers diferidos adentro del bloque, la reevaluacion
    # delega en la compartida y el arranque vuelve a mirar los frenos.
    assert "position('setconstraintsallimmediate'indefinition)>0" in compact_fingerprint
    assert "position('public.reevaluate_followup_action('indefinition)>0" in compact_fingerprint
    assert compact_fingerprint.count("position('_portable_precheckout_stop_reason('indefinition)>0") == 3
    assert "position('_lancemos_pilot_audience_intent('indefinition)>0" in compact_fingerprint
    assert "position('chatwoot-opt-out-user'indefinition)>0" in compact_fingerprint
    assert "portable_precheckout_first_contact" in fingerprint


def test_pilot_scope_audience_mode_read_fingerprint_checks_the_function_and_its_acl() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # Hasta la fila siguiente: las cuentas de abajo son de esta migracion sola.
    fingerprint = sql.split("'20261001000300'", 1)[1].split("'20261001000400'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", fingerprint)

    assert "'20261001000300_pilot_scope_audience_mode_read.sql'" in fingerprint
    assert (
        compact_fingerprint.count(
            "to_regprocedure('public.get_lancemos_pilot_scope_audience_mode(text,integer)')"
        )
        == 2
    )
    assert "proname" not in fingerprint
    # Lee el modo de una version publicada, como definer y sin escribir.
    assert "andprosecdef" in compact_fingerprint
    assert "provolatile='s'" in compact_fingerprint
    assert "position('scope.audience_mode'indefinition)>0" in compact_fingerprint
    assert "position('scope.status=''published'''indefinition)>0" in compact_fingerprint
    # Es un entrypoint del bridge: solo service_role.
    assert "has_function_privilege('service_role',oid,'EXECUTE')" in compact_fingerprint
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact_fingerprint
    assert "nothas_function_privilege('authenticated',oid,'EXECUTE')" in compact_fingerprint
    assert compact_fingerprint.endswith(",2,'pilot_scope_audience_mode_read'unionallselect")


def test_portable_inbound_template_adoption_fingerprint_checks_the_function_and_its_acl() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # Hasta la fila siguiente: las cuentas de abajo son de esta migracion sola.
    fingerprint = sql.split("'20261001000400'", 1)[1].split("'20261001000500'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", fingerprint)

    assert "'20261001000400_portable_inbound_adopts_template_conversation.sql'" in fingerprint
    assert (
        compact_fingerprint.count(
            "to_regprocedure('public.admit_portable_inbound_commercial_case_v1(text,integer,bigint,text)')"
        )
        == 3
    )
    assert "proname" not in fingerprint
    # Definer con search_path fijo, delega en la v2 y no toca derivaciones.
    assert "andprosecdef" in compact_fingerprint
    assert "array_to_string(proconfig,',')='search_path=pg_catalog,public,pg_temp'" in compact_fingerprint
    assert "position('public.admit_inbound_commercial_case_v2('indefinition)>0" in compact_fingerprint
    assert "position('human_handoff'indefinition)=0" in compact_fingerprint
    # La adopcion: el evento, el binding del piloto, los estados vivos, la baja
    # del contacto y las bajas de Chatwoot de ese movil.
    assert "position('inbound_adopted_template_conversation'indefinition)>0" in compact_fingerprint
    assert "position('public.pilot_recovery_case_bindings'indefinition)>0" in compact_fingerprint
    assert "position('''delivery_unknown'''indefinition)>0" in compact_fingerprint
    assert "position('''do_not_contact'''indefinition)>0" in compact_fingerprint
    assert "position('public.contact_opt_out_events'indefinition)>0" in compact_fingerprint
    # Es un entrypoint del bridge: solo service_role.
    assert "has_function_privilege('service_role',oid,'EXECUTE')" in compact_fingerprint
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact_fingerprint
    assert "nothas_function_privilege('authenticated',oid,'EXECUTE')" in compact_fingerprint
    assert compact_fingerprint.endswith(",3,'portable_inbound_template_adoption'unionallselect")


def test_commercial_case_lookups_by_inbound_kind_fingerprint_checks_the_four_rpcs() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # Hasta la fila siguiente: las cuentas de abajo son de esta migracion sola.
    fingerprint = sql.split("'20261001000500'", 1)[1].split("'20261005000100'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", fingerprint)

    assert "'20261001000500_commercial_case_lookups_by_inbound_kind.sql'" in fingerprint
    assert "proname" not in fingerprint
    # Un marcador por funcion, por su firma exacta, con su guarda de ambiguedad.
    for signature, ambiguous in (
        (
            "mark_human_handoff_attended(bigint,timestamptz,timestamptz)",
            "mark_human_handoff_attended_ambiguous_case",
        ),
        (
            "claim_conversation_reactivation(bigint,text,text,text,text,bigint,integer,"
            "integer,integer,timestamptz)",
            "claim_conversation_reactivation_ambiguous_case",
        ),
        (
            "resume_paused_conversation(bigint,text,text,integer,integer,timestamptz)",
            "resume_paused_conversation_ambiguous_case",
        ),
        (
            "claim_conversation_followup_v1(bigint,bigint,bigint,text,text,text,text,text,"
            "text,text,bigint,bigint,integer,text,timestamptz)",
            "claim_conversation_followup_ambiguous_case",
        ),
    ):
        assert compact_fingerprint.count(f"to_regprocedure('public.{signature}')") == 1, signature
        assert f"position('{ambiguous}'indefinition)>0" in compact_fingerprint, ambiguous
    # Definer con search_path fijo y el filtro condicionado al evento de
    # adopcion, en las cuatro.
    for marker in (
        "andprosecdef",
        "array_to_string(proconfig,',')='search_path=pg_catalog,public,pg_temp'",
        "position('inbound_adopted_template_conversation'indefinition)>0",
        "position('''inbound_sales''ornotv_inbound_only'indefinition)>0",
        # Entrypoints del bridge: solo service_role.
        "has_function_privilege('service_role',oid,'EXECUTE')",
        "nothas_function_privilege('anon',oid,'EXECUTE')",
        "nothas_function_privilege('authenticated',oid,'EXECUTE')",
    ):
        assert compact_fingerprint.count(marker) == 4, marker
    assert compact_fingerprint.endswith(",4,'commercial_case_lookups_by_inbound_kind'unionallselect")


def test_portable_conversation_followup_claim_fingerprint_checks_the_derivation_and_its_acl() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261010000100: hasta la fila siguiente.
    fingerprint = sql.split("'20261010000100'", 1)[1].split("'20261012000100'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", fingerprint)
    portable = (
        "public.claim_portable_conversation_followup_v1(bigint,bigint,bigint,text,text,text,"
        "text,text,text,text,bigint,bigint,integer,text,timestamptz)"
    )
    shared = (
        "public.claim_conversation_followup_v1(bigint,bigint,bigint,text,text,text,text,text,"
        "text,text,bigint,bigint,integer,text,timestamptz)"
    )

    assert "'20261010000100_portable_conversation_followup_claim.sql'" in fingerprint
    assert "proname" not in fingerprint
    # Los cuatro marcadores dependen de la portable, por su firma exacta: en la
    # base de Johanna (sin la reserva portable no se crea nada) da absent, no
    # partial.
    assert compact_fingerprint.count(f"to_regprocedure('{portable}')") == 4
    assert f"to_regprocedure('{portable}')isnotnull" in compact_fingerprint
    assert compact_fingerprint.count(f"to_regprocedure('{shared}')") == 1
    # Definer con search_path fijo, y el link sale de la reserva portable.
    assert "andprosecdef" in compact_fingerprint
    assert "array_to_string(proconfig,',')='search_path=pg_catalog,public,pg_temp'" in compact_fingerprint
    assert (
        "position('frompublic.reserve_portable_checkout_issuance_v2('indefinition)>0"
        in compact_fingerprint
    )
    assert "position('reserve_chatwoot_checkout_issuance_v2'indefinition)=0" in compact_fingerprint
    # La barrera de la conversacion adoptada, con el evento que escribe la 000400.
    for marker in (
        "position('portable_followup_template_reply:begin'indefinition)>0",
        "position('portable_followup_template_reply:end'indefinition)>0",
        "position('ifnotv_inbound_onlythen'indefinition)>0",
        "position('''blocked_not_template_reply'''indefinition)>0",
        "position('inbound_adopted_template_conversation'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker
    # Es un entrypoint del bridge: solo service_role.
    assert "has_function_privilege('service_role',oid,'EXECUTE')" in compact_fingerprint
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact_fingerprint
    assert "nothas_function_privilege('authenticated',oid,'EXECUTE')" in compact_fingerprint
    # La compartida queda como estaba: la reserva compartida y sin la barrera.
    for marker in (
        "position('frompublic.reserve_chatwoot_checkout_issuance_v2('inshared.definition)>0",
        "position('reserve_portable_checkout_issuance_v2'inshared.definition)=0",
        "position('blocked_not_template_reply'inshared.definition)=0",
    ):
        assert marker in compact_fingerprint, marker
    assert compact_fingerprint.endswith(",4,'portable_conversation_followup_claim'unionallselect")


def test_supabase_acl_inventory_is_exhaustive_and_allowlisted() -> None:
    sql = ACL_INVENTORY.read_text(encoding="utf-8")
    allowlisted = re.findall(r"\('public\.([a-z0-9_]+\([^']*\))'\)", sql)

    # 20261019000100 (la ficha de pago) suma sus cinco entradas del bridge y
    # 20261019000200 (B1 del pago rechazado), sus dos, y 20261019000300 el
    # freno por la compra de cualquier oferta, que llama la reevaluacion
    # (security invoker) como service_role. 20261019000700 (el seguimiento del
    # pago rechazado) suma el registro de B1 y el contexto del seguimiento.
    # 20261021000200 (las rutas del motor de flujos) suma sus dos lecturas, y
    # 20261022000100 (el camino del motor para el carrito) la admision, el
    # arranque, el contexto del paso y el apagado que llama la reevaluacion.
    # 20261022000200 (el bridge del motor) suma las rutas, las divergencias y
    # la marca de una divergencia avisada. 20261024000100 (el modo «solo
    # guardar» de Hotmart) suma su admision, y 20261024000200 (el motor
    # nativo) la suya. 20261024000500 (el bridge del motor nativo) suma sus
    # siete: los flujos nativos, la cola de la compra (anotar, leer, cerrar),
    # los rechazos de MOT-002 y su marca, y la cola del paso. 20261024000600
    # (el AE que crea flujos) suma la lectura de la simulacion de un flujo nuevo,
    # y 20261025000100 (sus lecturas nativas) las tres del AE. 20261025000300
    # (la nota privada al derivar, F-034 D8) suma la lectura del link, y
    # 20261025000400 (la pausa del agente al comprar, E-100) la de las
    # conversaciones del comprador. 20261101000100 (el primer contacto nativo, E-247)
    # suma la entrada del formulario y el freno que la reevaluacion llama como service_role,
    # y 20261101000200 (el seguimiento a 24 h nativo, E-251) suma su reserva nativa.
    # 20261102000200 (las solicitudes de plantilla, E-268) suma el estado que
    # registra el sondeo; las del agente y las de la pagina son de sus roles.
    # 20261102000300 (el barrido del seguimiento nativo, E-269) suma su lectura.
    # 20261102000400 (el reciclado de un telefono de prueba, E-270) suma la purga
    # de su diario; las de la pagina son de flow_change_approver.
    # 20261103000500 (los rechazos de Meta, E-284) suma sus seis: registrar,
    # listar, reservar, cerrar y frenar el reintento, y marcar el aviso.
    # 20261103000700 (si la persona ya es cliente, E-297) suma su lectura.
    # 20261103001000 (el aviso de derivaciones sin atender, E-309) suma su lectura.
    # 20261103001500 (las respuestas a la pregunta de entrada de una campana, E-317)
    # suma registrar y leer.
    # 20261103001700 (el origen de un recorrido nativo, E-321) suma su lectura.
    # 20261106000100 (el cierre del caso por el cupon de una campana, E-339) suma su RPC.
    # 20261107000100 (el rechazo de la cuenta, E-348) suma sus ocho: marcar el
    # prendido, esperar, liberar, listar, reservar, cerrar, frenar y volver a esperar.
    # 20261108005000 (las campanas del Automation Expert, E-355) suma sus tres: el
    # catalogo vivo y el comando del juez.
    # 20261109000100 (el sondeo de Meta y los avisos, E-361) suma sus tres.
    # 20261110000500 (la oferta de la campana en el link, E-410) suma su reserva.
    # 20261112200000 (los numeros del tablero, E-507) suma su lectura.
    # 20261112210500 (el cupon propio en el nativo, E-483, C2) suma la lectura del bridge.
    # 20261112220000 (el disparo por audiencia, E-484) suma sus siete.
    # 20261112230000 (el tope por persona del nativo, E-483, C6) suma su arranque.
    # 20261113200000 (la ficha nativa, E-528, C4) suma la lectura de la ficha.
    # 20261114000100 y 20261114000150 (el correlador que decide solo y su
    # pregunta, E-536) suman sus trece.
    # 20261114000300 (las ofertas huerfanas de Hotmart, E-565) suma sus dos.
    # 20261116000200 (el registro de permiso de WhatsApp, E-627) suma sus cuatro.
    # 20261125000200 (el almacen del masivo, encargo 3) suma sus diez.
    # 20261125000300 (preparar y los vetos de la base del masivo, encargo 3b) suma sus cuatro.
    # 20261125000400 (el registro por persona del masivo, D10 del #511) suma la suya.
    # 20261126100000 (la pausa del agente, 5.4) suma sus dos.
    # 20261126200000 (la instruccion temporal, 5.3 de Z1) suma la lectura de la viva.
    # 20261126300000 (exportar contactos, 1.3) suma sus tres del bridge (las de la pagina son de
    # flow_change_approver).
    # 20261126400000 (las reglas de palabra clave, Z1 3.9) suma la lectura de las vivas.
    # 20261126500000 (las corridas del juez de una campana que pide el AE, 4.9) suma sus tres.
    # 20261126600000 (el conocimiento vivo del AE, pieza 5.5) suma la lectura de la publicada.
    # 20261126800000 (las fases del lanzamiento, 4.8) suma la lectura del reposo.
    # 20261127100000 (los frenos ante Meta, F1) suma sus siete.
    # 20261127500000 (la confirmacion de registro, 4.3) suma su entrada.
    # 20261128200000 (la reanudacion por la decision vista de una persona, E-577) suma la suya.
    # 20261128300000 (el cierre de la conversacion que Chatwoot resolvio, parte 3 de E-539) suma el suyo.
    # 20261128400000 (el recordatorio antes del evento de un registro, T6) suma su freno por salud.
    # 20261203100000 (las listas para ir a buscar, contact-export-v1.1) suma la lectura de los eventos (la de la
    # pagina es de flow_change_approver).
    # 20261210100000 (la oferta que suma el AE, instance-offer-additions-v1) suma la lectura v2 del binding (las
    # cuatro del AE son de automation_expert_change).
    # 20261211200000 (el medio del encabezado de una plantilla, template-header-media-v1) suma la resolucion y el
    # recheo diario (las del AE y las de la pagina son de sus roles).
    assert len(allowlisted) == 282
    assert "resolve_template_header_media_v1(jsonb, integer)" in allowlisted
    assert "record_template_header_media_check_v1(jsonb, uuid, text, text)" in allowlisted
    assert "read_bulk_send_person_cap_v1(jsonb, uuid, integer[], jsonb, timestamp with time zone)" in allowlisted
    assert "resolve_commercial_ally_runtime_binding_v2(text, text, integer)" in allowlisted
    assert ("read_contact_export_recover_v1(jsonb, text, timestamp with time zone, timestamp with time zone, integer)"
            in allowlisted)
    assert "defer_registration_reminder_for_meta_health_v1(uuid, text, bigint, timestamp with time zone, text)" in allowlisted
    assert "close_resolved_conversation_v1(bigint, text, timestamp with time zone)" in allowlisted
    assert "resume_paused_conversation_by_operator_v1(bigint, text, integer, timestamp with time zone)" in allowlisted
    assert "admit_and_route_registration_lead_precheckout_v1(text, text, integer, text, jsonb, jsonb, text, text)" in allowlisted
    assert "act_on_meta_enforcement_v1(jsonb, text, text, jsonb, text, text)" in allowlisted
    assert "start_agent_campaign_judge_run_v1(jsonb, uuid, text, timestamp with time zone, integer)" in allowlisted
    assert "get_live_agent_knowledge_v1(jsonb)" in allowlisted
    assert "get_agent_campaign_rests_v1(jsonb)" in allowlisted
    assert "record_permission_grant_v1(jsonb)" in allowlisted
    assert "close_permission_notice_v1(text, text, timestamp with time zone)" in allowlisted
    assert "record_hotmart_unknown_offer_v1(text, bigint, text, text, text, text, text, uuid)" in allowlisted
    assert "list_hotmart_unknown_offers_v1(text, boolean)" in allowlisted
    assert "complete_identity_link_decision_v1(uuid, uuid, bigint, text, text, text, text, text, text, text[], text, text)" in allowlisted
    assert "record_identity_link_answer_v1(text, text, bigint, text, bigint)" in allowlisted
    assert "get_flow_engine_native_payment_slip_context_v1(uuid, text, bigint, timestamp with time zone)" in allowlisted
    assert "mark_flow_engine_request_started_v2(uuid, uuid, text, bigint, timestamp with time zone, jsonb)" in allowlisted
    assert "release_flow_audience_members_v1(uuid, timestamp with time zone, integer)" in allowlisted
    assert "get_flow_engine_native_step_coupon_v1(uuid)" in allowlisted
    assert "mark_meta_account_hold_enabled_v1(bigint, timestamp with time zone, timestamp with time zone, integer)" in allowlisted
    assert "requeue_meta_account_hold_v1(bigint, bigint, bigint, timestamp with time zone)" in allowlisted
    assert "close_recovery_case_segment_coupon_v1(uuid, uuid, text, bigint, timestamp with time zone)" in allowlisted
    assert "flow_engine_native_campaign_origin_v1(uuid)" in allowlisted
    assert (
        "list_unattended_human_handoffs_v1(bigint, bigint, timestamp with time zone, integer)"
        in allowlisted
    )
    assert "get_customer_status_v1(text, text[], bigint, bigint, bigint, text)" in allowlisted
    assert (
        "record_segment_entry_answer_v1(bigint, bigint, bigint, text, text, timestamp with time zone)"
        in allowlisted
    )
    assert "get_segment_entry_answers_v1(bigint, bigint, bigint)" in allowlisted
    # 20261103000900 (las ramas del pago rechazado nativo, E-306): los datos y el registro.
    assert ("get_flow_engine_native_payment_failure_context_v1(uuid, text, bigint, timestamp with time zone)"
            in allowlisted)
    assert ("record_flow_engine_native_branch_v1(uuid, uuid, text, bigint, integer, timestamp with time zone)"
            in allowlisted)
    assert "block_meta_first_touch_retry_v1(uuid, text, timestamp with time zone)" in allowlisted
    assert "purge_identity_recycles_v1()" in allowlisted
    assert "record_meta_template_status_v1(jsonb, uuid, text, text, text, text, boolean)" in allowlisted
    assert (
        "read_purchase_agent_pause_conversations_v1(bigint, bigint, text, text, text)"
        in allowlisted
    )
    assert (
        "read_handoff_note_checkout_link_v1(uuid, bigint, bigint, timestamp with time zone)"
        in allowlisted
    )
    assert "read_flow_sales_v1(jsonb, timestamp with time zone)" in allowlisted
    assert "read_flow_engine_native_trigger_counts_v1(jsonb, text, text, timestamp with time zone)" in allowlisted
    assert (
        "admit_portable_hotmart_listen_only_capture_v1"
        "(text, text, integer, text, jsonb, text, text)"
    ) in allowlisted
    assert "admit_flow_engine_event_v1(jsonb, jsonb)" in allowlisted
    for signature in (
        "read_flow_engine_routes_v1(jsonb)",
        "read_flow_engine_divergences_v1(jsonb, boolean, integer)",
        "mark_flow_engine_divergence_notified_v1(uuid, timestamp with time zone)",
        "read_flow_engine_v1(jsonb, text)",
        "read_flow_engine_history_v1(jsonb, text, timestamp with time zone)",
        "_flow_engine_run_turned_off(uuid)",
        "admit_flow_engine_hotmart_v1(uuid, uuid, text, text, text, timestamp with time zone, bigint, bigint, "
        "text, text, integer, text, integer, boolean)",
        "mark_flow_engine_request_started_v1(uuid, uuid, text, bigint, timestamp with time zone)",
        "flow_engine_execution_context_v1(uuid)",
    ):
        assert signature in allowlisted, signature
    for signature in (
        "record_payment_failure_first_touch_v1(uuid, uuid, text, bigint, text, text, "
        "timestamp with time zone)",
        "get_payment_failure_followup_context_v1(uuid, text, bigint, "
        "timestamp with time zone)",
    ):
        assert signature in allowlisted, signature
    # 20261019000600: el paso de la politica, el pedido de renovacion y su
    # lectura, que llaman funciones security invoker que corre service_role.
    assert "_recovery_followup_step(uuid)" in allowlisted
    assert "_portable_case_purchase_stop_reason(uuid)" in allowlisted
    for signature in (
        "get_portable_payment_failure_pilot_runtime_status(text, integer, text, text, text)",
        "get_portable_payment_failure_send_context_v1(uuid, text, bigint, "
        "timestamp with time zone)",
    ):
        assert signature in allowlisted, signature
    for signature in (
        "admit_portable_hotmart_payment_slip_v2(text, text, integer, text, jsonb, text, text)",
        "plan_portable_payment_slip_recovery(uuid, uuid, text, text, text, text, integer, "
        "timestamp with time zone, bigint, bigint, text, text, integer)",
        "mark_portable_payment_slip_request_started(uuid, uuid, text, bigint, "
        "timestamp with time zone)",
        "get_portable_payment_slip_pilot_runtime_status(text, integer, text, text, text)",
        "get_portable_payment_slip_send_context(uuid, text, bigint, timestamp with time zone)",
    ):
        assert signature in allowlisted, signature
    assert "get_daily_feedback_review_page_v2(text, uuid, text[])" in allowlisted
    assert "get_portable_person_activity_v1(text, text, text)" in allowlisted
    assert (
        "reserve_portable_checkout_issuance_for_funnel_v1(uuid, text, bigint, bigint, bigint, "
        "text, text, text, timestamp with time zone)"
    ) in allowlisted
    assert "close_daily_feedback_batch_v1(uuid, text, text, uuid, text)" in allowlisted
    assert "get_portable_recent_payment_failure_v1(text, text, text)" in allowlisted
    assert (
        "admit_portable_hotmart_payment_slip_event_v1(text, text, integer, text, jsonb)"
        in allowlisted
    )
    assert (
        "claim_conversation_followup_v1(bigint, bigint, bigint, text, text, text, text, text, "
        "text, text, bigint, bigint, integer, text, timestamp with time zone)"
        in allowlisted
    )
    assert (
        "claim_portable_conversation_followup_v1(bigint, bigint, bigint, text, text, text, "
        "text, text, text, text, bigint, bigint, integer, text, timestamp with time zone)"
        in allowlisted
    )
    assert (
        "settle_conversation_followup_v1(text, text, bigint, text, timestamp with time zone)"
        in allowlisted
    )
    assert "record_lead_first_name_inference_v1(text, text, text, text, text)" in allowlisted
    assert "get_lead_first_name_inference_v1(text)" in allowlisted
    assert len(allowlisted) == len(set(allowlisted))
    assert "claim_slack_handoff_notifications(text, integer, integer)" in allowlisted
    assert "complete_slack_handoff_notification(uuid, uuid, bigint, uuid)" in allowlisted
    assert "release_slack_handoff_notification(uuid, uuid, bigint, text)" in allowlisted
    assert "admit_precheckout_form_submission(text, jsonb, jsonb)" in allowlisted
    assert "get_daily_feedback_review_page_v1(text, uuid)" in allowlisted
    assert any(item.startswith("configure_daily_feedback_scope_v2(") for item in allowlisted)
    assert "purge_expired_daily_feedback_v2(timestamp with time zone, text, text, text, integer)" in allowlisted
    assert "get_daily_feedback_conversation_context_v1(text, text, bigint, bigint, bigint[])" in allowlisted
    assert not any(item.startswith("configure_daily_feedback_scope_v1(") for item in allowlisted)
    assert "admit_observed_lead_precheckout(text, jsonb, jsonb)" in allowlisted
    assert "get_lancemos_pilot_scope_audience_mode(text, integer)" in allowlisted
    assert "admit_portable_inbound_commercial_case_v1(text, integer, bigint, text)" in allowlisted
    assert (
        "admit_portable_observed_lead_precheckout"
        "(text, text, integer, text, jsonb, jsonb)" in allowlisted
    )
    assert "admit_inbound_commercial_case_v2(text, integer, bigint, text)" in allowlisted
    assert (
        "reserve_portable_checkout_issuance_v2"
        "(uuid, text, bigint, bigint, bigint, text, text, timestamp with time zone)"
        in allowlisted
    )
    assert (
        "admit_and_correlate_hotmart_checkout_issuance_v2"
        "(text, jsonb, text, timestamp with time zone)" in allowlisted
    )
    assert "admit_johanna_payment_failure(text, jsonb, text, text)" in allowlisted
    assert "read_johanna_funnel_dashboard_v1" not in "\n".join(allowlisted)
    assert (
        "admit_johanna_funnel_event_v1(text, text, text, timestamp with time zone, "
        "text, text, text, text, text, text, text, text)" in allowlisted
    )
    assert (
        "read_johanna_funnel_dashboard_v2(integer)"
        in allowlisted
    )
    assert (
        "resolve_commercial_ally_runtime_binding(text, text, integer)" in allowlisted
    )
    assert (
        "resolve_commercial_ally_discount_policy(text, text, integer, text)"
        in allowlisted
    )
    assert (
        "admit_portable_hotmart_purchase_approved"
        "(text, text, integer, text, jsonb, text, text)" in allowlisted
    )
    assert (
        "admit_portable_hotmart_payment_failure"
        "(text, text, integer, text, jsonb, text, text)" in allowlisted
    )
    assert (
        "plan_portable_payment_failure_recovery"
        "(uuid, uuid, text, text, text, text, integer, timestamp with time zone, "
        "bigint, bigint, text, text, integer)" in allowlisted
    )
    assert (
        "plan_commercial_ally_post_inbound_discount"
        "(text, text, integer, text, integer, bigint, bigint, bigint, bigint, "
        "text, timestamp with time zone)" in allowlisted
    )
    assert (
        "mark_portable_payment_failure_request_started"
        "(uuid, uuid, text, bigint, timestamp with time zone)" in allowlisted
    )
    assert (
        "prepare_johanna_payment_failure_invalid_contact_retry"
        "(text, uuid, bigint, bigint)" in allowlisted
    )
    assert "correlate_hotmart_purchase_intent(uuid)" in allowlisted
    assert (
        "begin_johanna_abandonment_one_shot(text, uuid, text, bigint, bigint, text, integer, bigint)"
        in allowlisted
    )
    assert (
        "finish_johanna_abandonment_one_shot(uuid, text, bigint, bigint, text)"
        in allowlisted
    )
    assert (
        "reconcile_johanna_abandonment_one_shot(text, bigint, bigint)"
        in allowlisted
    )
    assert (
        "begin_johanna_abandonment_hotmart_auto(text, uuid, uuid, text, bigint, bigint, text, integer, bigint)"
        in allowlisted
    )
    assert (
        "begin_johanna_abandonment_hotmart_auto_v2(text, uuid, uuid, bigint, bigint, text, integer, bigint)"
        in allowlisted
    )
    assert (
        "list_operator_unresolved_correlations(text, text, integer, uuid)"
        in allowlisted
    )
    assert (
        "get_operator_unresolved_correlation(text, text, uuid)" in allowlisted
    )
    assert (
        "prepare_operator_correlation_resolution(text, text, text, uuid, text, uuid, text, uuid)"
        in allowlisted
    )
    assert (
        "confirm_operator_correlation_resolution(text, text, text, uuid, text, uuid)"
        in allowlisted
    )
    assert (
        "list_due_hotmart_abandonment_reevaluations(timestamp with time zone, integer)"
        in allowlisted
    )
    assert (
        "reevaluate_hotmart_abandonment_timer(uuid, timestamp with time zone)"
        in allowlisted
    )
    assert (
        "list_due_hotmart_abandonment_reevaluations_v2(timestamp with time zone, integer, boolean)"
        in allowlisted
    )
    assert "get_precheckout_delayed_one_shot_command(uuid)" in allowlisted
    assert "admit_and_correlate_hotmart_purchase_approved(text, jsonb, text, text)" in allowlisted
    assert "admit_johanna_hotmart_cart_abandonment(text, jsonb, text, text)" in allowlisted
    assert (
        "admit_and_correlate_hotmart_cart_abandonment(text, jsonb, text, text)"
        not in allowlisted
    )
    assert "admit_hotmart_purchase_approved(text, jsonb)" not in allowlisted
    assert "admit_hotmart_cart_abandonment(text, jsonb)" not in allowlisted
    assert "begin_precheckout_test_first_touch(text, uuid, text, bigint, bigint)" in allowlisted
    assert "schedule_precheckout_first_touch_reevaluation(uuid, uuid)" in allowlisted
    assert "finish_precheckout_test_first_touch(uuid, text, bigint, bigint, text)" in allowlisted
    assert "has_function_privilege('anon'" in sql
    assert "has_function_privilege('authenticated'" in sql
    assert "has_function_privilege('service_role'" in sql
    assert "result_type = 'trigger'" in sql
    assert "service_role_allowlist_mismatch" in sql
    assert "security_definer_search_path_missing" in sql


def test_daily_feedback_review_filters_fingerprint_checks_the_closure_and_both_pages() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261015000100 va antes de la de 20261015000200.
    fingerprint = sql.split("'20261015000100'", 1)[1].split(
        "\n    union all\n    select\n        '20261015000200'", 1
    )[0]
    compact_fingerprint = re.sub(r"\s+", "", fingerprint)

    assert "'20261015000100_daily_feedback_review_filters_v1.sql'" in fingerprint
    for marker in (
        "to_regclass('public.daily_feedback_batch_closures')",
        "andrelrowsecurity",
        "position('''closed_unreviewed_count'''indefinition)>0",
        "position('''context'',v_item.context'indefinition)>0",
        "to_regprocedure('public.get_daily_feedback_review_page_v2(text,uuid,text[])')",
        "position('''filtered_out'''indefinition)>0",
        "position('whered.item_id=v_item.id)then'indefinition)>0",
        "position('review_closure_not_acknowledged'indefinition)>0",
        "selectcount(*)=2",
    ):
        assert marker in compact_fingerprint, marker
    assert compact_fingerprint.endswith(",6,'daily_feedback_review_filters_and_batch_closure'")


def test_automation_expert_read_fingerprint_checks_the_three_reads() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261015000200 va antes de la de 20261016000100.
    fingerprint = sql.split("'20261015000200'", 1)[1].split(
        "\n    union all\n    select\n        '20261016000100'", 1
    )[0]
    compact_fingerprint = re.sub(r"\s+", "", fingerprint)

    assert "'20261015000200_automation_expert_read_v1.sql'" in fingerprint
    for marker in (
        "to_regprocedure('public.read_automation_expert_flows_v1(jsonb)')",
        "to_regprocedure('public.find_automation_expert_lead_v1(jsonb,bigint,text,text)')",
        "to_regprocedure('public.read_automation_expert_lead_history_v1(jsonb,uuid)')",
        "andprovolatile='s'",
        "array_to_string(proconfig,',')='search_path=pg_catalog,public,pg_temp'",
        "position('contacts_matched'indefinition)>0",
        "position('reason_code_rejected'indefinition)>0",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
    ):
        assert marker in compact_fingerprint, marker
    assert compact_fingerprint.endswith(",3,'automation_expert_read'")


def test_flow_change_store_fingerprint_never_reads_the_publish_body() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261016000100 va justo antes de la de 20261016000200 (lo que
    # hizo la persona, 2b).
    fingerprint = sql.split("'20261016000100'", 1)[1].split("'20261016000200'", 1)[0]
    fingerprint = fingerprint.rsplit("union all", 1)[0]
    executable = re.sub(r"--[^\n]*", "", fingerprint)
    compact_fingerprint = re.sub(r"\s+", "", executable)

    assert "'20261016000100_flow_change_store_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",5,'flow_change_store'")
    # Sin rol propio en esta pieza: la fila no nombra el rol de las
    # herramientas del Automation Expert.
    assert "automation_expert_change" not in fingerprint
    for marker in (
        "to_regclass('public.flow_controls')",
        "to_regclass('public.flow_definitions')",
        "to_regclass('public.flow_change_proposals')",
        "to_regclass('public.flow_change_events')",
        "andrelrowsecurity",
        "andnothas_table_privilege('anon',oid,'SELECT')",
        "'flow_definitions_immutable','flow_definitions_no_truncate'",
        "'flow_change_events_append_only','flow_change_events_no_truncate'",
        "'flow_controls_record_change','flow_change_proposals_validate'",
        "andnotprosecdef",
        "proconfig@>array['search_path=pg_catalog,public,pg_temp']",
        "andnothas_function_privilege('service_role',oid,'EXECUTE')",
    ):
        assert marker in compact_fingerprint, marker
    # El motor va a reescribir publicar: ningun marcador lee su cuerpo. Su
    # firma aparece solo adentro de to_regprocedure, una vez por marcador de
    # las siete, y el unico marcador que lee un cuerpo es el de los
    # invariantes.
    publish = "operator_publish_flow_change_v1(jsonb,uuid,text,jsonb)"
    assert compact_fingerprint.count(publish) == 2
    assert compact_fingerprint.count("to_regprocedure('public." + publish + "')") == 2
    markers = [chunk for chunk in re.split(r"\)::int", executable) if "select" in chunk]
    assert len(markers) == 5
    for chunk in markers:
        reads_a_body = re.search(r"\bdefinition\b", chunk) is not None
        is_invariants = "to_regprocedure('public.validate_flow_definition_insert()')" in chunk
        assert reads_a_body == is_invariants, chunk
        if reads_a_body:
            assert "operator_publish_flow_change_v1" not in chunk
            for invariant in (
                "flow_definition_identity_mismatch",
                "flow_definition_version_not_next",
                "flow_definition_unresolved_value",
                "flow_definition_zone_must_remain_constant",
            ):
                assert f"position('{invariant}' in definition) > 0" in chunk, invariant


def test_person_activity_fingerprint_is_service_role_only() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261016000200 va justo antes de la de 20261016000300 (la
    # compra con nuestro link).
    fingerprint = sql.split("'20261016000200'", 1)[1].split("'20261016000300'", 1)[0]
    fingerprint = fingerprint.rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261016000200_portable_person_activity_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'portable_person_activity'")
    for marker in (
        "to_regprocedure('public.get_portable_person_activity_v1(text,text,text)')",
        "andprosecdef",
        "position('person_activity:begin'indefinition)>0",
        "position('public._whatsapp_phone_variants(p_whatsapp_phone)'indefinition)>0",
        "andhas_function_privilege('service_role',oid,'EXECUTE')",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
        "andnothas_function_privilege('authenticated',oid,'EXECUTE')",
    ):
        assert marker in compact_fingerprint, marker


def test_person_activity_link_purchase_fingerprint_reads_the_link_purchases() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261016000300 va justo antes de la de 20261016000400 (el link
    # del producto que nombra el agente).
    fingerprint = sql.split("'20261016000300'", 1)[1].split("'20261016000400'", 1)[0]
    fingerprint = fingerprint.rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261016000300_portable_person_activity_link_purchase_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",1,'portable_person_activity_link_purchase'")
    for marker in (
        "to_regprocedure('public.get_portable_person_activity_v1(text,text,text)')",
        "andprosecdef",
        "position('person_activity:linkpurchase'indefinition)>0",
        "position('public.checkout_link_issuances'indefinition)>0",
        "position('purchase_matched'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_checkout_issuance_for_funnel_fingerprint_is_service_role_only() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261016000400 va justo antes de la de 20261018000100 (el
    # cupon personal del carrito).
    fingerprint = sql.split("'20261016000400'", 1)[1].split("'20261018000100'", 1)[0]
    fingerprint = fingerprint.rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261016000400_portable_checkout_issuance_for_funnel_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'portable_checkout_issuance_for_funnel'")
    for marker in (
        "to_regprocedure('public.reserve_portable_checkout_issuance_for_funnel_v1("
        "uuid,text,bigint,bigint,bigint,text,text,text,timestamptz)')",
        "andprosecdef",
        "position('public.commercial_ally_runtime_bindings'indefinition)>0",
        "position('''blocked_funnel'''indefinition)>0",
        "position('offer.funnel_ref=p_funnel_ref'indefinition)>0",
        "position('replay_offer.funnel_ref=p_funnel_ref'indefinition)>0",
        "has_function_privilege('service_role',oid,'EXECUTE')",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
        "andnothas_function_privilege('authenticated',oid,'EXECUTE')",
    ):
        assert marker in compact_fingerprint, marker


def test_recovery_coupons_fingerprint_is_service_role_only() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261018000100 va justo antes de la de 20261018000200 (el
    # link del primer mensaje del carrito).
    fingerprint = sql.split("'20261018000100'", 1)[1].split("'20261018000200'", 1)[0]
    fingerprint = fingerprint.rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261018000100_recovery_coupons_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",4,'recovery_coupons'")
    for marker in (
        "to_regclass('public.recovery_coupons')",
        "andc.relrowsecurity",
        "andnothas_table_privilege('service_role',c.oid,'SELECT')",
        "tgname='recovery_coupon_immutable'",
        "to_regprocedure('public.claim_due_recovery_coupons_v1("
        "timestamptz,text,integer,text,interval,interval,numeric,integer)')",
        "to_regprocedure('public.settle_recovery_coupon_v1("
        "uuid,text,text,bigint,bigint,bigint,text,timestamptz,timestamptz)')",
        "to_regprocedure('public.get_recovery_coupon_for_case_v1(uuid,smallint)')",
        "andprosecdef",
        "has_function_privilege('service_role',oid,'EXECUTE')",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
    ):
        assert marker in compact_fingerprint, marker


def test_recovery_checkout_issuance_fingerprint_is_service_role_only() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261018000200 va justo antes de la de 20261019000100 (la
    # ficha de pago).
    fingerprint = sql.split("'20261018000200'", 1)[1].split("'20261019000100'", 1)[0]
    fingerprint = fingerprint.rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261018000200_recovery_checkout_issuance_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",9,'recovery_checkout_issuance'")
    for marker in (
        "attnamein('recovery_case_id','delivery_attempt_id')",
        "andnotattnotnull",
        "conname='checkout_link_issuances_origin_shape'",
        "indexname='checkout_link_issuances_delivery_attempt_idx'",
        "'old.delivery_attempt_idisdistinctfromnew.delivery_attempt_id'",
        "to_regprocedure('public.reserve_recovery_checkout_issuance_v1("
        "uuid,text,bigint,uuid,text,timestamptz)')",
        "to_regprocedure('public.authorize_recovery_checkout_issuance_v1("
        "uuid,uuid,text,bigint,timestamptz)')",
        "andprosecdef",
        "has_function_privilege('service_role',oid,'EXECUTE')",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
        "position('_close_recovery_case_for_checkout_purchase_v1'indefinition)>0",
        "andnotprosecdef",
        "andnothas_function_privilege('service_role',oid,'EXECUTE')",
        "'chatwoot_conversation_idisdistinctfromp_chatwoot_conversation_id'",
    ):
        assert marker in compact_fingerprint, marker


def test_payment_slip_first_contact_fingerprint_is_service_role_only() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261019000100 (C1, la ficha de pago) va justo antes de la de
    # 20261019000200 (B1 del pago rechazado).
    fingerprint = sql.split("'20261019000100'", 1)[1].split("'20261019000200'", 1)[0]
    fingerprint = fingerprint.rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261019000100_portable_payment_slip_first_contact_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",8,'portable_payment_slip_first_contact'")
    for marker in (
        "to_regclass('public.commercial_ally_payment_slip_details')",
        "andc.relrowsecurity",
        "andnothas_table_privilege('service_role',c.oid,'SELECT')",
        "tgname='commercial_ally_payment_slip_details_append_only'",
        "conname='pilot_scope_versions_source_event_type_check'",
        "conname='recovery_case_events_event_role_check'",
        "selectcount(*)=5",
        "to_regprocedure('public.admit_portable_hotmart_payment_slip_v2("
        "text,text,integer,text,jsonb,text,text)')",
        "to_regprocedure('public.get_portable_payment_slip_send_context("
        "uuid,text,bigint,timestamptz)')",
        "selectcount(*)=4",
        "andnothas_function_privilege('service_role',oid,'EXECUTE')",
        "position('payment_slip_first_contact:begin'indefinition)>0",
        "position('payment_failure'indefinition)=0",
    ):
        assert marker in compact_fingerprint, marker


def test_payment_failure_variants_fingerprint_is_service_role_only() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261019000200 (B1 del pago rechazado) va justo antes de la de
    # 20261019000300 (la compra de cualquier oferta).
    fingerprint = sql.split("'20261019000200'", 1)[1].split("'20261019000300'", 1)[0]
    fingerprint = fingerprint.rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261019000200_portable_payment_failure_variants_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",6,'portable_payment_failure_variants'")
    for marker in (
        "to_regprocedure('public.get_portable_payment_failure_pilot_runtime_status("
        "text,integer,text,text,text)')",
        "to_regprocedure('public.get_portable_payment_failure_send_context_v1("
        "uuid,text,bigint,timestamptz)')",
        "andprosecdef",
        "to_regprocedure('public.payment_failure_refusal_kind(text,text)')",
        "to_regprocedure('public.payment_failure_wants_first_coupon(uuid)')",
        "andnothas_function_privilege('service_role',oid,'EXECUTE')",
        "position('payment_failure_count'indefinition)>0",
        "position('72hours'indefinition)>0",
        "position('least(due_at,now())'indefinition)=0",
        "position('payment_failure_not_a_refusal'indefinition)>0",
        "position('payment_failure_wants_first_coupon'indefinition)>0",
        "position('payment_failure_variants'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_purchase_stops_any_offer_fingerprint_is_last_and_service_role_only() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261019000300 (la compra de cualquier oferta), seguida de
    # 20261019000400 (los recordatorios de la ficha).
    fingerprint = sql.split("'20261019000300'", 1)[1].split("'20261019000400'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261019000300_portable_purchase_stops_any_offer_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(
        ",2,'portable_purchase_stops_any_offer'unionallselect"
    )
    for marker in (
        "to_regprocedure('public._portable_case_purchase_stop_reason(uuid)')",
        "andprosecdef",
        "has_function_privilege('service_role',oid,'EXECUTE')",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
        "position('portable_purchase_stops_any_offer'indefinition)>0",
        "position('public._portable_case_purchase_stop_reason(v_case.id)'indefinition)>0",
        "position('''purchase_detected_any_offer'''indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_payment_slip_reminders_fingerprint_is_service_role_only() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261019000400 (los recordatorios de la ficha) va justo antes
    # de la de 20261019000500 (el cupon de otro caso que llego).
    fingerprint = sql.split("'20261019000400'", 1)[1].split("'20261019000500'", 1)[0]
    fingerprint = fingerprint.rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261019000400_portable_payment_slip_reminders_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",4,'portable_payment_slip_reminders'")
    for marker in (
        "to_regprocedure('public.mark_portable_payment_slip_request_started"
        "(uuid,uuid,text,bigint,timestamptz)')",
        "to_regprocedure('public.get_portable_payment_slip_send_context"
        "(uuid,text,bigint,timestamptz)')",
        "position('slip_sequence.reason=''payment_slip'''indefinition)>0",
        "position('action.action_type=''no_reply_review'''indefinition)>0",
        "position('v_action.action_type=''no_reply_review'''indefinition)>0",
        "to_regprocedure('public.reevaluate_followup_action(uuid,text,bigint,timestamptz,"
        "boolean,text,text,timestamptz,text,boolean,boolean,boolean,boolean,boolean)')",
        "position('portable_payment_slip_reminders(20261019000400)'indefinition)>0",
        "to_regprocedure('public.admit_portable_inbound_commercial_case_v1(text,integer,bigint,text)')",
        "position('portable_payment_slip_reminders:begin'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_payment_failure_other_coupon_delivered_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261019000500 (el cupon de otro caso que llego) va justo
    # antes de la de 20261019000600 (los pasos con plantilla y cupon).
    fingerprint = sql.split("'20261019000500'", 1)[1].split("'20261019000600'", 1)[0]
    fingerprint = fingerprint.rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261019000500_payment_failure_other_coupon_delivered_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",3,'payment_failure_other_coupon_delivered'")
    for marker in (
        "to_regprocedure('public.recovery_coupon_was_delivered(uuid)')",
        "andprosecdef",
        "andnothas_function_privilege('service_role',oid,'EXECUTE')",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
        "andnothas_function_privilege('authenticated',oid,'EXECUTE')",
        "to_regprocedure('public.payment_failure_wants_first_coupon(uuid)')",
        "to_regprocedure('public.get_portable_payment_failure_send_context_v1"
        "(uuid,text,bigint,timestamptz)')",
        "position('public.recovery_coupon_was_delivered(coupon.id)'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_recovery_followup_steps_fingerprint_is_service_role_only() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261019000600 (los pasos con plantilla y cupon) va justo
    # antes de la de 20261019000700 (el seguimiento del pago rechazado).
    fingerprint = sql.split("'20261019000600'", 1)[1].split("'20261019000700'", 1)[0]
    fingerprint = fingerprint.rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261019000600_recovery_followup_steps_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",6,'recovery_followup_steps'")
    for marker in (
        "to_regprocedure('public._recovery_followup_step(uuid)')",
        "to_regprocedure('public._recovery_renewal_requested(uuid)')",
        "to_regprocedure('public.request_recovery_renewal_v1(bigint,bigint,bigint,bigint,text,timestamptz)')",
        "andprosecdef",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
        "position('public._recovery_renewal_requested(v_action.id)'indefinition)>0",
        "position('recovery_followup_steps:begin'indefinition)>0",
        "position('public._recovery_followup_step(scheduled_actions.id)'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_payment_failure_followup_fingerprint_is_service_role_only() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261019000700 (el seguimiento del pago rechazado) va justo
    # antes de la de 20261019000800 (la ficha sobrevive a una respuesta).
    fingerprint = sql.split("'20261019000700'", 1)[1].split("'20261019000800'", 1)[0]
    fingerprint = fingerprint.rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261019000700_payment_failure_followup_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",4,'payment_failure_followup'")
    for marker in (
        "to_regprocedure('public.record_payment_failure_first_touch_v1"
        "(uuid,uuid,text,bigint,text,text,timestamptz)')",
        "to_regprocedure('public.get_payment_failure_followup_context_v1"
        "(uuid,text,bigint,timestamptz)')",
        "andprosecdef",
        "andhas_function_privilege('service_role',oid,'EXECUTE')",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
        "andnothas_function_privilege('authenticated',oid,'EXECUTE')",
        "tgname='payment_failure_first_touch_record_immutable'",
        "position('payment_failure_followup(20261019000700)'indefinition)>0",
        "position('refusal_sequence.reason=''payment_failure'''indefinition)>0",
        "position('waiting.action_type=''no_reply_review'''indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_payment_slip_reminder_survives_reply_fingerprint_is_service_role_only() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261019000800 (la respuesta no cancela el recordatorio de la
    # ficha) va justo antes de la de 20261020000100 (la autorizacion del link
    # acepta el intento arrancado).
    fingerprint = sql.split("'20261019000800'", 1)[1].split("'20261020000100'", 1)[0]
    fingerprint = fingerprint.rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261019000800_portable_payment_slip_reminder_survives_reply_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",1,'portable_payment_slip_reminder_survives_reply'")
    for marker in (
        "to_regprocedure('public.reevaluate_followup_action(uuid,text,bigint,timestamptz,"
        "boolean,text,text,timestamptz,text,boolean,boolean,boolean,boolean,boolean)')",
        "position('portable_payment_slip_reminder_survives_reply(20261019000800)'indefinition)>0",
        "position('reply_slip_sequence.reason=''payment_slip'''indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_recovery_checkout_authorize_started_attempt_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261020000100 (la autorizacion del link acepta el intento ya
    # arrancado) va justo antes de la del rol del Automation Expert.
    fingerprint = sql.split("'20261020000100'", 1)[1].split("'20261021000100'", 1)[0]
    fingerprint = fingerprint.rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261020000100_recovery_checkout_authorize_started_attempt_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",1,'recovery_checkout_authorize_started_attempt'")
    for marker in (
        "to_regprocedure('public.authorize_recovery_checkout_issuance_v1"
        "(uuid,uuid,text,bigint,timestamptz)')",
        "position('recovery_checkout_authorize_started_attempt(20261020000100)'indefinition)>0",
        "position('v_attempt.phasenotin(''reserved'',''request_started'')'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_automation_expert_change_fingerprint_names_the_role_only_through_to_regrole() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261021000100 (el rol del Automation Expert para proponer
    # cambios de flujo) va justo antes de la de las rutas del motor.
    fingerprint = sql.split("'20261021000100'", 1)[1].split("'20261021000200'", 1)[0]
    fingerprint = fingerprint.rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261021000100_automation_expert_change_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",5,'automation_expert_change'")
    for marker in (
        "to_regprocedure('public.read_flow_store_v1(jsonb)')",
        "to_regprocedure('public.save_flow_change_draft_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)')",
        "to_regprocedure('public.record_flow_change_validation_v1(jsonb,uuid,integer,jsonb,jsonb,jsonb,jsonb,text)')",
        "to_regprocedure('public.get_flow_change_proposal_v1(jsonb,uuid)')",
        "position('automation_expert_change_approve_simulation(20261021000100)'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker
    # El inventario corre antes de aplicar, cuando el rol no existe: el rol
    # solo aparece adentro de to_regrole, nunca como texto suelto de un
    # has_function_privilege, que fallaria.
    code = re.sub(r"--[^\n]*", "", fingerprint)
    assert code.count("'automation_expert_change'") == code.count("to_regrole('automation_expert_change')") + 1


def test_flow_engine_routes_fingerprint_reads_are_the_only_grants() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261021000200 (las rutas, las lecturas y la guarda del
    # almacen, la T2.3a del motor de flujos), hasta la del tope de la historia.
    fingerprint = sql.split("'20261021000200'", 1)[1].split("    union all\n    select\n        '20261021000300'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261021000200_flow_engine_routes_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",6,'flow_engine_routes'")
    for marker in (
        "to_regclass('public.flow_engine_routes')",
        "to_regclass('public.flow_engine_divergences')",
        "andc.relrowsecurity",
        "to_regprocedure('public.read_flow_engine_v1(jsonb,text)')",
        "to_regprocedure('public.read_flow_engine_history_v1(jsonb,text,timestamptz)')",
        "andhas_function_privilege('service_role',oid,'EXECUTE')",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
        "position('flow_engine_legacy_guard:begin'indefinition)>0",
        "position('flow_engine_shared_pool:begin'indefinition)>0",
        "position('flow_route_moved'inpg_get_constraintdef(con.oid))>0",
    ):
        assert marker in compact_fingerprint, marker
    # El rol de la T4 se nombra solo a traves de to_regrole: el inventario
    # corre tambien antes de aplicar.
    assert "'automation_expert_change'" not in fingerprint.replace("to_regrole('automation_expert_change')", "")


def test_flow_engine_history_cap_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261021000300 (el tope de read_flow_engine_history_v1 en
    # 4.000.000 bytes).
    fingerprint = sql.split("'20261021000300'", 1)[1].split("    union all\n    select\n        '20261021000400'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261021000300_flow_engine_history_cap_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",1,'flow_engine_history_cap'")
    for marker in (
        "to_regprocedure('public.read_flow_engine_history_v1(jsonb,text,timestamptz)')",
        "position('c_max_bytesconstantinteger:=4000000'indefinition)>0",
        "position('c_max_bytesconstantinteger:=1000000'indefinition)=0",
        "andhas_function_privilege('service_role',oid,'EXECUTE')",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
    ):
        assert marker in compact_fingerprint, marker


def test_automation_expert_flows_speed_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261021000400 (la lectura de /flows que lee las
    # reevaluaciones una sola vez) va justo antes de la del camino del motor.
    fingerprint = sql.split("'20261021000400'", 1)[1].split("    union all\n    select\n        '20261022000100'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261021000400_automation_expert_flows_speed_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",1,'automation_expert_flows_speed'")
    for marker in (
        "to_regprocedure('public.read_automation_expert_flows_v1(jsonb)')",
        "position('reevaluatedasmaterialized'indefinition)>0",
        "andprovolatile='s'",
        "andhas_function_privilege('service_role',oid,'EXECUTE')",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
        "andnothas_function_privilege('authenticated',oid,'EXECUTE')",
    ):
        assert marker in compact_fingerprint, marker


def test_flow_engine_motor_fingerprint_grants_four_to_service_role() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261022000100 (el camino del motor para el carrito, la T2.3b)
    # va justo antes de la del bridge del motor.
    fingerprint = sql.split("'20261022000100'", 1)[1].split("    union all\n    select\n        '20261022000200'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261022000100_flow_engine_motor_carrito_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",5,'flow_engine_motor_carrito'")
    for marker in (
        "to_regprocedure('public.admit_flow_engine_hotmart_v1(uuid,uuid,text,text,text,timestamptz,bigint,bigint,"
        "text,text,integer,text,integer,boolean)')",
        "to_regprocedure('public.mark_flow_engine_request_started_v1(uuid,uuid,text,bigint,timestamptz)')",
        "to_regprocedure('public.flow_engine_execution_context_v1(uuid)')",
        "to_regprocedure('public._flow_engine_run_turned_off(uuid)')",
        "position('flow_engine_motor_delegation:begin'indefinition)>0",
        "position('flow_engine_motor_authorization:begin'indefinition)>0",
        "position('flow_engine_turned_off:begin'indefinition)>0",
        "position('flow_engine_route_flow_on:begin'indefinition)>0",
        "position('flow_engine_motor_guard:begin'indefinition)>0",
        "tgname='pilot_proactive_contact_caps_no_engine_route'",
    ):
        assert marker in compact_fingerprint, marker


def test_flow_engine_bridge_reads_fingerprint_grants_three_to_service_role() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261022000200 (lo que el bridge del motor lee y marca, la
    # T2.4) va justo antes de la de las lecturas que ven el motor.
    fingerprint = sql.split("'20261022000200'", 1)[1].split(
        "    union all\n    select\n        '20261022000300'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261022000200_flow_engine_bridge_reads_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'flow_engine_bridge_reads'")
    for marker in (
        "to_regprocedure('public.read_flow_engine_routes_v1(jsonb)')",
        "to_regprocedure('public.read_flow_engine_divergences_v1(jsonb,boolean,integer)')",
        "to_regprocedure('public.mark_flow_engine_divergence_notified_v1(uuid,timestamptz)')",
        "andprosecdef",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
        "position('notified_atisnull'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_flow_engine_reads_see_motor_fingerprint_comes_before_the_capture() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261022000300 (las tres lecturas que cuentan lo que
    # autoriza el motor) va justo antes de la del modo «solo guardar».
    fingerprint = sql.split("'20261022000300'", 1)[1].split(
        "    union all\n    select\n        '20261024000100'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261022000300_flow_engine_reads_see_motor_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'flow_engine_reads_see_motor'")
    for marker in (
        "to_regprocedure('public.read_flow_engine_history_v1(jsonb,text,timestamptz)')",
        "to_regprocedure('public.read_automation_expert_flows_v1(jsonb)')",
        "to_regprocedure('public.read_automation_expert_lead_history_v1(jsonb,uuid)')",
        "position('flow_engine_reads_see_motor_v1'indefinition)>0",
        "position('public.flow_engine_request_authorizations'indefinition)>0",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
        "position('flow_engine_request_start_authorized'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_portable_hotmart_listen_only_capture_fingerprint_comes_before_the_native_engine() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261024000100 (el modo «solo guardar» de Hotmart, E-057) va
    # justo antes de la del motor nativo.
    fingerprint = sql.split("'20261024000100'", 1)[1].split(
        "    union all\n    select\n        '20261024000200'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261024000100_portable_hotmart_listen_only_capture.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'portable_hotmart_listen_only_capture'")
    for marker in (
        "to_regprocedure('public.admit_portable_hotmart_listen_only_capture_v1"
        "(text,text,integer,text,jsonb,text,text)')",
        "andprosecdef",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
        "andnothas_function_privilege('authenticated',oid,'EXECUTE')",
        "position('listen_only_capture'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_flow_engine_native_fingerprint_comes_before_the_opted_out_reply() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261024000200 (el motor nativo, E-060) va justo antes de la
    # de F-036.
    fingerprint = sql.split("'20261024000200'", 1)[1].split(
        "    union all\n    select\n        '20261024000400'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261024000200_flow_engine_native_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",3,'flow_engine_native'")
    for marker in (
        "to_regclass('public.flow_engine_pools')",
        "to_regclass('public.flow_cohort_members')",
        "to_regclass('public.flow_engine_native_runs')",
        "andc.relrowsecurity",
        "to_regprocedure('public.admit_flow_engine_event_v1(jsonb,jsonb)')",
        "andprosecdef",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
        "position('flow_engine_native_excluded'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_opted_out_reply_fingerprint_comes_before_the_native_bridge() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261024000400 (F-036, quien se dio de baja y escribe por su
    # cuenta recibe el link si lo pide) va justo antes de la del bridge nativo.
    fingerprint = sql.split("'20261024000400'", 1)[1].split(
        "    union all\n    select\n        '20261024000500'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261024000400_opted_out_reply_checkout_issuance.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'opted_out_reply_checkout_issuance'")
    for marker in (
        "'public._chatwoot_reply_follows_opt_out_v1(uuid,bigint,bigint,bigint,text,text)'",
        "andnothas_function_privilege('service_role',oid,'EXECUTE')",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
        "andnothas_function_privilege('authenticated',oid,'EXECUTE')",
        "count(*)=4",
        "position('_chatwoot_reply_follows_opt_out_v1('indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_flow_engine_native_bridge_fingerprint_is_before_the_new_flow() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261024000500 (el bridge del motor nativo, E-065) va justo antes de la del AE que crea flujos.
    fingerprint = sql.split("'20261024000500'", 1)[1].split(
        "    union all\n    select\n        '20261024000600'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261024000500_flow_engine_native_bridge_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",3,'flow_engine_native_bridge'")
    for marker in (
        "to_regclass('public.flow_engine_native_event_queue')",
        "to_regclass('public.flow_engine_rejection_notices')",
        "count(*)=7",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
        "position('flow_engine_native_adoption'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_flow_change_new_flow_fingerprint_is_before_the_native_reads() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261024000600 (el AE que crea flujos, E-070) va justo antes de la de sus lecturas nativas.
    fingerprint = sql.split("'20261024000600'", 1)[1].split(
        "    union all\n    select\n        '20261025000100'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261024000600_flow_change_new_flow_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",3,'flow_change_new_flow'")
    for marker in (
        "to_regprocedure('public.read_flow_engine_native_trigger_counts_v1(jsonb,text,text,timestamptz)')",
        "to_regprocedure('public.operator_flow_cohort_v1(jsonb,text,text,text,text,text,text)')",
        "count(*)=3",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
        "position('flow_change_new_flow:begin(registraryabrir)'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_automation_expert_native_reads_fingerprint_is_before_the_product_name_btrim() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261025000100 (las lecturas nativas del AE, E-080) va justo antes de la del btrim (E-087).
    fingerprint = sql.split("'20261025000100'", 1)[1].split(
        "    union all\n    select\n        '20261025000200'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261025000100_automation_expert_native_reads_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",3,'automation_expert_native_reads'")
    for marker in (
        "to_regprocedure('public.read_automation_expert_native_flows_v1(jsonb)')",
        "to_regprocedure('public.read_flow_sales_v1(jsonb,timestamptz)')",
        "position('automation_expert_native_anchor_v1'indefinition)>0",
        "position('flow_change_prender_a_cohorte_v1'indefinition)>0",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
    ):
        assert marker in compact_fingerprint, marker


def test_payment_failure_product_name_btrim_fingerprint_is_before_the_handoff_link_note() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261025000200 (el btrim del nombre del producto en el pago rechazado, E-087) va
    # justo antes de la de la nota privada al derivar (20261025000300).
    fingerprint = sql.split("'20261025000200'", 1)[1].split("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261025000200_payment_failure_product_name_btrim.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'payment_failure_product_name_btrim'")
    for marker in (
        "to_regprocedure('public.admit_portable_hotmart_payment_failure(text,text,integer,text,jsonb,text,text)')",
        "position('btrim(v_binding.product_name)'indefinition)>0",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
    ):
        assert marker in compact_fingerprint, marker


def test_handoff_link_note_fingerprint_is_before_the_purchase_agent_pause() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261025000300 (la lectura del link para la nota privada al derivar, F-034 D8) va
    # justo antes de la de la pausa del agente al comprar (20261025000400).
    fingerprint = sql.split("'20261025000300'", 1)[1].split("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261025000300_handoff_link_note_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'handoff_link_note'")
    for marker in (
        "to_regprocedure('public.read_handoff_note_checkout_link_v1(uuid,bigint,bigint,timestamptz)')",
        "position('accepted_by_chatwoot'indefinition)>0",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
    ):
        assert marker in compact_fingerprint, marker


def test_purchase_agent_pause_fingerprint_is_before_the_native_template_shape() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261025000400 (las conversaciones del comprador para pausar al agente, E-100) va
    # justo antes de la de la forma nativa con las variables del paso (20261026000100, E-115).
    fingerprint = sql.split("'20261025000400'", 1)[1].split(
        "    union all\n    select\n        '20261026000100'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261025000400_purchase_agent_pause_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'purchase_agent_pause'")
    for marker in (
        "to_regprocedure('public.read_purchase_agent_pause_conversations_v1(bigint,bigint,text,text,text)')",
        "position('ambiguous'indefinition)>0",
        "andnothas_function_privilege('anon',oid,'EXECUTE')",
    ):
        assert marker in compact_fingerprint, marker


def test_flow_engine_native_template_shape_fingerprint_is_before_the_offer_in_context() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261026000100 (la forma nativa con las variables del paso, E-115) va justo
    # antes de la de la oferta del evento en el caso nativo (20261026000200, E-122).
    fingerprint = sql.split("'20261026000100'", 1)[1].split(
        "    union all\n    select\n        '20261026000200'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261026000100_flow_engine_native_template_shape_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'flow_engine_native_template_shape'")
    for marker in (
        "to_regprocedure('public._flow_engine_native_steps(text)')",
        "position('variables_de'indefinition)>0",
        "to_regprocedure('public._flow_engine_compile_policy_core(jsonb,text,integer,text,text)')",
        "position('flow_engine_native_variables:end'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_flow_engine_native_offer_in_context_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261026000200 (la oferta del evento en el caso nativo, E-122) va justo antes de
    # la de la pagina de aprobacion.
    fingerprint = sql.split("'20261026000200'", 1)[1].split("'20261028000100'", 1)[0]
    fingerprint = fingerprint.rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261026000200_flow_engine_native_offer_in_context_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'flow_engine_native_offer_in_context'")
    for marker in (
        "to_regprocedure('public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,"
        "uuid,text,timestamptz,bigint,bigint,text)')",
        "to_regprocedure('public.get_followup_execution_context(uuid,text,bigint,timestamptz)')",
        "position('flow_engine_native_offer_in_context'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_flow_change_slack_approver_fingerprint_is_before_the_native_cart_and_names_the_role_only_through_to_regrole() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261028000100 (la pagina de aprobacion, A′ PR 2) va justo antes de la del
    # carrito nativo (20261028000200, E-161).
    fingerprint = sql.split("'20261028000100'", 1)[1].split(
        "    union all\n    select\n        '20261028000200'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261028000100_flow_change_slack_approver_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",6,'flow_change_slack_approver'")
    for marker in (
        "to_regclass('public.flow_approval_oidc_states')",
        "to_regclass('public.flow_approval_sessions')",
        "to_regprocedure('public.approver_approve_flow_change_v1(jsonb,text,uuid,text)')",
        "to_regprocedure('public.approver_flow_cohort_v1(jsonb,text,text,text,text,text)')",
        "position('flow_change_slack_approver(20261028000100)'indefinition)>0",
        "position('flow_change_slack_approver:laclasedelactor'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker
    # El inventario corre antes de aplicar, cuando el rol no existe: el rol solo aparece adentro
    # de to_regrole.
    code = re.sub(r"--[^\n]*", "", fingerprint)
    assert code.count("'flow_change_approver'") == code.count("to_regrole('flow_change_approver')")


def test_flow_engine_native_cart_fingerprint_is_before_the_offer_append() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261028000200 (el carrito nativo, E-161) va justo antes de la de sumar
    # ofertas a un scope publicado (20261028000300, E-163).
    fingerprint = sql.split("'20261028000200'", 1)[1].split(
        "    union all\n    select\n        '20261028000300'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261028000200_flow_engine_native_cart_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",3,'flow_engine_native_cart'")
    for marker in (
        "to_regprocedure('public._flow_engine_native_cart_reason(uuid,uuid,text)')",
        "to_regprocedure('public._flow_engine_native_cart_audience(uuid,uuid,text,text,text)')",
        "position('flow_engine_native_cart'indefinition)>0",
        "to_regprocedure('public.flow_engine_execution_context_v1(uuid)')",
        "position('entry_permission'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_pilot_scope_offer_append_fingerprint_is_before_the_link_purchase() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261028000300 (sumar ofertas a un scope publicado, E-163) va justo antes de
    # la de la compra con nuestro link (20261028000400, E-169).
    fingerprint = sql.split("'20261028000300'", 1)[1].split(
        "    union all\n    select\n        '20261028000400'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261028000300_pilot_scope_offer_append_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",1,'pilot_scope_offer_append'")
    for marker in (
        "to_regprocedure('public.validate_pilot_scope_version()')",
        "position('pilot_scope_offer_append'indefinition)>0",
        "position('pilot_scope.offer_append'indefinition)>0",
        "position('published_pilot_scope_is_immutable'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_purchase_by_our_link_counts_fingerprint_is_before_the_double_case() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261028000400 (la compra con nuestro link cuenta siempre, E-169) va justo antes
    # de la del doble caso del carrito (20261030000100, E-204).
    fingerprint = sql.split("'20261028000400'", 1)[1].split(
        "    union all\n    select\n        '20261030000100'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261028000400_purchase_by_our_link_counts_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'purchase_by_our_link_counts'")
    for marker in (
        "to_regprocedure('public._close_recovery_case_for_checkout_purchase_v1(uuid,uuid,timestamptz)')",
        "to_regprocedure('public.correlate_hotmart_checkout_issuance_v2(uuid,text,timestamptz)')",
        "position('purchase_by_our_link_counts'indefinition)>0",
        "position('won_after_close'indefinition)>0",
        "notprosecdef",
    ):
        assert marker in compact_fingerprint, marker


def test_flow_engine_native_legacy_double_case_fingerprint_is_before_the_payment_failure() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261030000100 (el doble caso del carrito, E-204) va justo antes de la del pago
    # rechazado nativo (20261030000200, E-207).
    fingerprint = sql.split("'20261030000100'", 1)[1].split(
        "    union all\n    select\n        '20261030000200'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261030000100_flow_engine_native_legacy_double_case_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'flow_engine_native_legacy_double_case'")
    for marker in (
        "to_regprocedure('public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,"
        "uuid,text,timestamptz,bigint,bigint,text)')",
        "to_regprocedure('public.plan_cart_recovery(uuid,uuid,text,text,text,text,integer,timestamptz)')",
        "position('flow_engine_native_legacy_double_case'indefinition)>0",
        "position('caso_del_legado_en_curso'indefinition)>0",
        "position('flujo_nativo_en_curso'indefinition)>0",
        "notprosecdef",
    ):
        assert marker in compact_fingerprint, marker


def test_flow_engine_native_payment_failure_fingerprint_is_before_the_list() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261030000200 (el pago rechazado nativo, E-207) es la ultima.
    fingerprint = sql.split("'20261030000200'", 1)[1].split(
        "    union all\n    select\n        '20261030000300'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261030000200_flow_engine_native_payment_failure_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",4,'flow_engine_native_payment_failure'")
    for marker in (
        "to_regprocedure('public._flow_engine_native_payment_failure_audience(uuid,uuid,text,text,text)')",
        "to_regprocedure('public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,"
        "uuid,text,timestamptz,bigint,bigint,text)')",
        "to_regprocedure('public.plan_payment_failure_recovery(uuid,uuid,text,text,text,text,integer,timestamptz)')",
        "position('flow_engine_native_payment_failure_double_case'indefinition)>0",
        "position('flow_engine_native_payment_failure_last_refusal'indefinition)>0",
        "position('flow_engine_native_payment_failure_legacy'indefinition)>0",
        "to_regprocedure('public._flow_change_new_flow_blocker(text,text,jsonb)')",
        "position('flow_key_reserved_for_legacy'indefinition)>0",
        "notprosecdef",
    ):
        assert marker in compact_fingerprint, marker


def test_flow_change_list_fingerprint_is_before_the_link_stops() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261030000300 (la lista de las propuestas del AE, E-208), antes de la de E-215.
    fingerprint = sql.split("'20261030000300'", 1)[1].split(
        "    union all\n    select\n        '20261030000400'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261030000300_flow_change_list_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'flow_change_list'")
    for marker in (
        "to_regprocedure('public.list_flow_changes_v1(jsonb,boolean,integer)')",
        "prosecdef",
        "provolatile='s'",
        "nothas_function_privilege('service_role',oid,'EXECUTE')",
        "like'%automation_expert_change=X%'",
    ):
        assert marker in compact_fingerprint, marker


def test_portable_purchase_stops_see_our_link_fingerprint_is_before_the_native_intent() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261030000400 (los frenos de la compra ven nuestro link, E-215), antes de la de E-247.
    fingerprint = sql.split("'20261030000400'", 1)[1].split(
        "    union all\n    select\n        '20261101000100'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261030000400_portable_purchase_stops_see_our_link_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",3,'portable_purchase_stops_see_our_link'")
    for marker in (
        "to_regprocedure('public._portable_checkout_link_purchase_exists(text,text,uuid,text,text)')",
        "to_regprocedure('public._portable_precheckout_stop_reason(uuid,uuid)')",
        "to_regprocedure('public._portable_case_purchase_stop_reason(uuid)')",
        "position('portable_checkout_link_purchase_stop'indefinition)>0",
        "position('purchase_matched'indefinition)>0",
        "notprosecdef",
        "provolatile='s'",
    ):
        assert marker in compact_fingerprint, marker


def test_flow_engine_native_intent_fingerprint_is_before_the_native_silence() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261101000100 (el primer contacto nativo, E-247), antes de la de E-251.
    fingerprint = sql.split("'20261101000100'", 1)[1].split(
        "    union all\n    select\n        '20261101000200'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261101000100_flow_engine_native_intent_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",7,'flow_engine_native_intent'")
    for marker in (
        "to_regprocedure('public.admit_and_route_portable_lead_precheckout_v1(text,text,integer,text,jsonb,jsonb,text,integer)')",
        "to_regprocedure('public._flow_engine_native_intent_stop_reason(uuid)')",
        "to_regprocedure('public._flow_engine_native_intent_audience(uuid,uuid,uuid,text,text,text)')",
        "position('flow_engine_native_intent_double_case'indefinition)>0",
        "position('flow_engine_native_intent_recheck'indefinition)>0",
        "position('flow_engine_native_intent_reevaluation'indefinition)>0",
        "to_regclass('public.flow_engine_native_intent_admissions')",
        "has_function_privilege('service_role',oid,'EXECUTE')",
    ):
        assert marker in compact_fingerprint, marker


def test_flow_engine_native_silence_fingerprint_is_last() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261101000200 (el seguimiento a 24 h nativo, E-251), antes de
    # la de 20261101000300 (los frenos del seguimiento, E-263).
    fingerprint = (
        sql.split("'20261101000200'", 1)[1]
        .split("select\n    version,", 1)[0]
        .split("    union all\n    select\n        '20261101000300'", 1)[0]
    )
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261101000200_flow_engine_native_silence_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",7,'flow_engine_native_silence'")
    for marker in (
        "to_regprocedure('public.claim_flow_engine_silence_v1(uuid,integer,text,bigint,bigint,bigint,text,text,"
        "text,text,text,text,text,bigint,bigint,integer,text,timestamptz)')",
        "position('flow_engine_native_silence_barrier:end'indefinition)>0",
        "position('flow_engine_native_silence_legacy_replay'indefinition)>0",
        "position('flow_engine_native_silence_shape'indefinition)>0",
        "position('flow_engine_native_silence_trigger'indefinition)>0",
        "position('flow_engine_native_silence_counts:end'indefinition)>0",
        "position('flow_engine_native_silence_sales_link:end'indefinition)>0",
        "nothas_function_privilege('anon',oid,'EXECUTE')",
        "a.attname='flow_id'",
    ):
        assert marker in compact_fingerprint, marker


def test_followup_stops_fingerprint_is_before_the_coupon_by_reply() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261101000300 (los frenos del seguimiento despues de Z y con
    # una ficha vigente, E-263), con las dos reservas, antes de la de
    # 20261102000100 (la renovacion por respuesta, E-267).
    fingerprint = (
        sql.split("'20261101000300'", 1)[1]
        .split("select\n    version,", 1)[0]
        .split("    union all\n    select\n        '20261102000100'", 1)[0]
    )
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert (
        "'20261101000300_followup_stops_after_last_touch_and_pending_payment_v1.sql'"
        in fingerprint
    )
    assert compact_fingerprint.endswith(
        ",2,'followup_stops_after_last_touch_and_pending_payment'"
    )
    for marker in (
        "to_regprocedure('public.claim_portable_conversation_followup_v1(",
        "to_regprocedure('public.claim_flow_engine_silence_v1(",
        "position('followup_stops_after_last_touch_and_pending_payment:end'indefinition)>0",
        "position('blocked_after_last_touch'indefinition)>0",
        "position('blocked_pending_payment'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_recovery_coupon_by_reply_fingerprint_is_before_the_template_requests() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261102000100 (la respuesta escrita a A2 reactiva el cupon y el
    # agente lo lee, E-267), con las dos funciones nuevas, antes de la de
    # 20261102000200 (las solicitudes de plantilla, E-268).
    fingerprint = (
        sql.split("'20261102000100'", 1)[1]
        .split("select\n    version,", 1)[0]
        .split("    union all\n    select\n        '20261102000200'", 1)[0]
    )
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261102000100_recovery_coupon_by_reply_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",3,'recovery_coupon_by_reply'")
    for marker in (
        "to_regprocedure('public.request_recovery_renewal_by_reply_v1(bigint,bigint,bigint,bigint,text,timestamptz)')",
        "to_regprocedure('public.get_recovery_coupon_for_conversation_v1(bigint,bigint,bigint,text)')",
        "andprosecdef",
        "position('public.request_recovery_renewal_v1('indefinition)>0",
        "position('public.recovery_coupon_was_delivered(coupon.id)'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_meta_template_requests_fingerprint_is_before_the_native_silence_sweep() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261102000200 (las solicitudes de plantilla de Meta, E-268,
    # F-146 partes 1 y 2), antes de la de 20261102000300 (el barrido del
    # seguimiento nativo, E-269): las tablas, el nombre una vez, el recorrido y
    # cada funcion solo para su rol.
    fingerprint = (
        sql.split("'20261102000200'", 1)[1]
        .split("select\n    version,", 1)[0]
        .split("    union all\n    select\n        '20261102000300'", 1)[0]
    )
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261102000200_meta_template_requests_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",6,'meta_template_requests'")
    for marker in (
        "to_regclass('public.meta_template_requests')",
        "to_regclass('public.meta_template_request_events')",
        "indexname='meta_template_requests_name_once'",
        "tgname='meta_template_requests_validate'",
        "to_regprocedure('public.save_meta_template_request_draft_v1(jsonb,uuid,integer,jsonb,text,uuid,text,text)')",
        "has_function_privilege(to_regrole('automation_expert_change'),oid,'EXECUTE')",
        "has_function_privilege(to_regrole('flow_change_approver'),oid,'EXECUTE')",
        "to_regprocedure('public.record_meta_template_status_v1(jsonb,uuid,text,text,text,text,boolean)')",
    ):
        assert marker in compact_fingerprint, marker


def test_flow_engine_native_silence_sweep_fingerprint_is_before_the_identity_recycle() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261102000300 (lo que lee el barrido del seguimiento nativo,
    # E-269), con su lectura. Despues va solo la de 20261102000400.
    fingerprint = (
        sql.split("'20261102000300'", 1)[1]
        .split("select\n    version,", 1)[0]
        .split("    union all\n    select\n        '20261102000400'", 1)[0]
    )
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261102000300_flow_engine_native_silence_sweep_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",1,'flow_engine_native_silence_sweep'")
    for marker in (
        "to_regprocedure('public.read_flow_engine_native_silences_v1(jsonb)')",
        "andprosecdef",
        "position('flow_engine_native_silence_sweep_trigger_guard'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_identity_recycle_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261102000400 (el reciclado de un telefono de prueba, E-270,
    # F-147 PR 1): las tablas con RLS, la excepcion en las dos funciones de
    # inmutabilidad, la pagina solo para su rol (nunca el del agente), la purga
    # solo para service_role y las ids de prueba para nadie. Desde E-284 la
    # sigue la de los rechazos de Meta.
    fingerprint = sql.split("'20261102000400'", 1)[1].split("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261102000400_identity_recycle_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",5,'identity_recycle'")
    for marker in (
        "to_regclass('public.identity_recycles')",
        "to_regclass('public.identity_recycle_rows')",
        "to_regclass('public.identity_recycle_activity')",
        "position('identity_recycle_v1:begin'indefinition)>0",
        "to_regprocedure('public.approver_identity_recycle_apply_v1(jsonb,text,text,text,boolean,text)')",
        "notcoalesce(has_function_privilege(to_regrole('automation_expert_change'),oid,'EXECUTE'),false)",
        "has_function_privilege(to_regrole('flow_change_approver'),oid,'EXECUTE')",
        "to_regprocedure('public.purge_identity_recycles_v1()')",
        "to_regprocedure('public.test_activity_ids_v1()')",
    ):
        assert marker in compact_fingerprint, marker


def test_meta_delivery_rejections_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261103000500 (los rechazos de Meta y el unico reintento del
    # 131049, E-284): la tabla con RLS y sin lectura para la API, las seis
    # funciones solo para service_role, el cierre del 131026 y la vista. Desde
    # E-295 la sigue la del historial de la pagina de aprobacion.
    fingerprint = sql.split("'20261103000500'", 1)[1].split("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261103000500_meta_delivery_rejections_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",4,'meta_delivery_rejections'")
    for marker in (
        "to_regclass('public.meta_delivery_rejections')",
        "selectcount(*)=6",
        "to_regprocedure('public.block_meta_first_touch_retry_v1(uuid,text,timestamptz)')",
        "position('meta_131026_unreachable'indefinition)>0",
        "to_regclass('public.meta_delivery_rejection_counts_v1')",
    ):
        assert marker in compact_fingerprint, marker


def test_flow_approval_history_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261103000600 (el historial de la pagina de aprobacion, E-295):
    # las dos lecturas solo para flow_change_approver, la lista sin el para que
    # y la interna de las versiones para nadie de la API. Desde E-297 la sigue
    # la de si la persona ya es cliente.
    fingerprint = sql.split("'20261103000600'", 1)[1].split("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261103000600_flow_approval_history_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",3,'flow_approval_history'")
    for marker in (
        "to_regprocedure('public.approver_list_flow_changes_v1(jsonb,text,uuid,integer)')",
        "to_regprocedure('public.approver_read_flow_change_record_v1(jsonb,text,uuid)')",
        "to_regprocedure('public._flow_approval_published_versions(uuid)')",
        "position('p.purpose'indefinition)=0",
    ):
        assert marker in compact_fingerprint, marker


def test_customer_status_fingerprint_is_last() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261103000700 (si la persona ya es cliente, E-297): la
    # lectura solo para service_role, con sus fuentes y los reembolsos por la
    # transaccion. Despues va solo la de 20261103000900 (E-306).
    fingerprint = sql.split("'20261103000700'", 1)[1].split("union all\n    select\n        '20261103000900'", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261103000700_customer_status_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'customer_status'")
    for marker in (
        "to_regprocedure('public.get_customer_status_v1(text,text[],bigint,bigint,bigint,text)')",
        "position('invalid_customer_status_input'indefinition)>0",
        "position('PURCHASE_CHARGEBACK'indefinition)>0",
    ):
        assert marker in compact_fingerprint, marker


def test_segment_entry_answers_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261103001500 (lo que contesto cada conversacion a la pregunta
    # de entrada de una campana, E-317) es la ultima: la tabla con RLS y sin
    # lectura para la API, y las dos funciones solo para service_role.
    fingerprint = sql.split("'20261103001500'", 1)[1].split("\n    union all\n", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261103001500_segment_entry_answers_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'segment_entry_answers'")
    assert "to_regclass('public.segment_entry_answers')" in compact_fingerprint
    assert "c.relrowsecurity" in compact_fingerprint
    assert (
        "to_regprocedure('public.record_segment_entry_answer_v1(bigint,bigint,bigint,text,text,timestamptz)')"
        in compact_fingerprint
    )
    assert "to_regprocedure('public.get_segment_entry_answers_v1(bigint,bigint,bigint)')" in compact_fingerprint
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact_fingerprint


def test_segment_label_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261103001300 (la etiqueta de un segmento en un flujo nativo,
    # E-316) fue la ultima hasta E-317: la forma nativa con su marca y la de las
    # ramas del pago rechazado, que el reemplazo contado conserva.
    fingerprint = sql.split("'20261103001300'", 1)[1].split("\n    union all\n", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261103001300_flow_engine_native_segment_label_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",1,'flow_engine_native_segment_label'")
    assert "to_regprocedure('public._flow_engine_native_unsupported(jsonb)')" in compact_fingerprint
    assert "position('flow_engine_native_segment_label'indefinition)>0" in compact_fingerprint
    assert "position('flow_engine_native_payment_failure_branches'indefinition)>0" in compact_fingerprint


def test_handoff_wait_alerts_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261103001000 (el aviso de derivaciones sin atender, E-309) fue
    # la ultima hasta E-316: la lectura solo para service_role y que mira solo
    # las derivaciones sin atender.
    fingerprint = sql.split("'20261103001000'", 1)[1].split("\n    union all\n", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261103001000_handoff_wait_alerts_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'handoff_wait_alerts'")
    assert (
        "to_regprocedure('public.list_unattended_human_handoffs_v1(bigint,bigint,timestamptz,integer)')"
        in compact_fingerprint
    )
    assert "position('attended_atisnull'indefinition)>0" in compact_fingerprint


def test_payment_failure_branches_fingerprint_is_last() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261103000900 (las ramas del pago rechazado nativo, E-306) fue
    # la ultima hasta E-309: los datos y el registro solo para service_role, el
    # contexto con sus ramas, y la forma, el compilador y la reserva del link con
    # su marca. Desde E-309 la sigue la del aviso de derivaciones sin atender.
    fingerprint = sql.split("'20261103000900'", 1)[1].split("\n    union all\n", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261103000900_flow_engine_native_payment_failure_branches_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",3,'flow_engine_native_payment_failure_branches'")
    for marker in (
        "to_regprocedure('public.record_flow_engine_native_branch_v1(uuid,uuid,text,bigint,integer,timestamptz)')",
        "position('flow_engine_native_payment_failure_branches'indefinition)>0",
        "to_regprocedure('public.reserve_recovery_checkout_issuance_v1(uuid,text,bigint,uuid,text,timestamptz)')",
    ):
        assert marker in compact_fingerprint, marker


def test_campaign_origin_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261103001700 (el origen de un recorrido nativo para la campana
    # por landing, E-321): la lectura solo para service_role y que solo da la
    # landing de una intencion real.
    fingerprint = sql.split("'20261103001700'", 1)[1].split("\n    union all\n", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261103001700_flow_engine_native_campaign_origin_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'flow_engine_native_campaign_origin'")
    assert "to_regprocedure('public.flow_engine_native_campaign_origin_v1(uuid)')" in compact_fingerprint
    assert "position('provider_observed'indefinition)>0" in compact_fingerprint
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact_fingerprint


def test_segment_coupon_close_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261106000100 (el cierre del caso por el cupon de una campana,
    # E-339): una RPC solo para service_role, por la finalizacion.
    fingerprint = sql.split("'20261106000100'", 1)[1].split("\n    union all\n", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261106000100_recovery_case_segment_coupon_close_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'recovery_case_segment_coupon_close'")
    assert "position('_finalize_followup_delivery_attempt'indefinition)>0" in compact_fingerprint
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact_fingerprint


def test_meta_template_request_notices_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    fingerprint = sql.split("'20261109000100'", 1)[1].split("'20261110000500'", 1)[0].rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261109000100_meta_template_request_notices_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",3,'meta_template_request_notices'")
    assert "to_regclass('public.meta_template_request_notices')" in compact_fingerprint
    assert "claim_meta_template_notices_v1(jsonb,integer)" in compact_fingerprint


def test_campaign_offer_checkout_issuance_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261110000500 (la oferta de la campana en el link, E-410):
    # la reserva por oferta, la columna y el trigger.
    fingerprint = sql.split("'20261110000500'", 1)[1].split("'20261111000100'", 1)[0].rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261110000500_campaign_offer_checkout_issuance_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",3,'campaign_offer_checkout_issuance'")
    assert "reserve_portable_checkout_issuance_for_offer_v1(" in compact_fingerprint
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact_fingerprint


def test_read_results_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261112200000 (E-507): los numeros del tablero, solo service_role.
    fingerprint = sql.split("'20261112200000'", 1)[1].split("'20261112210000'", 1)[0].rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261112200000_read_results_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",1,'read_results'")
    assert "read_results_v1(timestamptz,timestamptz,text,text[],integer,integer)" in compact_fingerprint
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact_fingerprint


def test_flow_audience_triggers_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261112220000 (E-484): las tablas cerradas y las siete funciones de service_role.
    fingerprint = sql.split("'20261112220000'", 1)[1].split("'20261112230000'", 1)[0].rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261112220000_flow_audience_triggers_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'flow_audience_triggers'")
    assert "release_flow_audience_members_v1(uuid,timestamptz,integer)" in compact_fingerprint


def test_e528_native_payment_slip_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261113200000 (E-528, C4): el disparador, la secuencia de una ficha, la espera anclada y la
    # lectura de la ficha, solo de service_role.
    fingerprint = sql.split("'20261113200000'", 1)[1].split("'20261114000100'", 1)[0].rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261113200000_e528_native_payment_slip_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",4,'e528_native_payment_slip'")
    assert "get_flow_engine_native_payment_slip_context_v1(uuid,text,bigint,timestamptz)" in compact_fingerprint


def test_e483_native_person_cap_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261112230000 (E-483, C6): el bloque en la autorizacion nativa, el cierre con el motivo y la v2.
    fingerprint = sql.split("'20261112230000'", 1)[1].split("'20261113200000'", 1)[0].rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261112230000_e483_native_person_cap_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",3,'e483_native_person_cap'")
    assert "mark_flow_engine_request_started_v2(uuid,uuid,text,bigint,timestamptz,jsonb)" in compact_fingerprint
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact_fingerprint


def test_e483_native_audience_source_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261112210600 (E-483, para E-484): el evento de un disparo por audiencia en el nativo.
    fingerprint = sql.split("'20261112210600'", 1)[1].split("'20261112220000'", 1)[0].rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261112210600_e483_native_audience_source_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",7,'e483_native_audience_source'")
    assert "_flow_engine_admit_native_audience_v1(jsonb,jsonb)" in compact_fingerprint
    assert "nothas_function_privilege('service_role',oid,'EXECUTE')" in compact_fingerprint
    assert "admit_flow_engine_event_v1(jsonb,jsonb)" in compact_fingerprint
    assert "_portable_case_purchase_stop_reason(uuid)" in compact_fingerprint


def test_e483_native_personal_coupon_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261112210500 (E-483, C2): el cupon propio por persona en el nativo.
    fingerprint = sql.split("'20261112210500'", 1)[1].split("'20261112210600'", 1)[0].rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261112210500_e483_native_personal_coupon_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",7,'e483_native_personal_coupon'")
    assert "_flow_engine_native_first_coupon_ordinal(uuid)" in compact_fingerprint
    assert "get_flow_engine_native_step_coupon_v1(uuid)" in compact_fingerprint
    assert "has_function_privilege('service_role',oid,'EXECUTE')" in compact_fingerprint
    assert "claim_due_recovery_coupons_v1(" in compact_fingerprint
    assert "reserve_recovery_checkout_issuance_v1(" in compact_fingerprint


def test_e483_payment_failure_by_phone_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261112210400 (E-483, pieza PF): el pago rechazado sin formulario de una oferta de campana.
    fingerprint = sql.split("'20261112210400'", 1)[1].split("'20261112210500'", 1)[0].rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261112210400_e483_payment_failure_by_phone_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",4,'e483_payment_failure_by_phone'")
    assert "_flow_engine_native_payment_failure_phone_audience(uuid,uuid,text,text,text)" in compact_fingerprint
    assert "admit_flow_engine_event_v1(jsonb,jsonb)" in compact_fingerprint
    assert "_flow_engine_authorize_native_tail(" in compact_fingerprint


def test_e483_native_condition_after_send_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261112210300 (E-483, C3): el pago rechazado completo en el nativo.
    fingerprint = sql.split("'20261112210300'", 1)[1].split("'20261112210400'", 1)[0].rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261112210300_e483_native_condition_after_send_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",5,'e483_native_condition_after_send'")
    assert "_flow_engine_native_payment_failure_path_shape(jsonb)" in compact_fingerprint
    assert "_flow_engine_native_payment_failure_paths(jsonb)" in compact_fingerprint
    assert "flow_engine_execution_context_v1(uuid)" in compact_fingerprint


def test_e483_native_priority_wins_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261112210200 (E-483, C7): le_gana_a en el nativo.
    fingerprint = sql.split("'20261112210200'", 1)[1].split("'20261112210300'", 1)[0].rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261112210200_e483_native_priority_wins_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'e483_native_priority_wins'")
    assert "_flow_engine_native_priority_wins_v1(uuid,uuid,timestamptz)" in compact_fingerprint
    assert "admit_flow_engine_event_v1(jsonb,jsonb)" in compact_fingerprint


def test_e483_native_cancel_in_flight_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261112210100 (E-483, C8): cancelar lo que espera en un nativo.
    fingerprint = sql.split("'20261112210100'", 1)[1].split("'20261112210200'", 1)[0].rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261112210100_e483_native_cancel_in_flight_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",3,'e483_native_cancel_in_flight'")
    assert "_flow_change_cancel_in_flight_v1(uuid,integer,uuid,timestamptz)" in compact_fingerprint
    assert "_flow_change_items_are_valid(jsonb)" in compact_fingerprint
    assert "_flow_change_publish(text,text,uuid,text,jsonb)" in compact_fingerprint


def test_e483_native_multitouch_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261112210000 (E-483): la forma nativa de tres toques y lo que abre la base.
    fingerprint = sql.split("'20261112210000'", 1)[1].split("'20261112210100'", 1)[0].rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261112210000_e483_native_multitouch_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'e483_native_multitouch'")
    assert "_flow_engine_native_steps(text)" in compact_fingerprint
    assert "_flow_engine_native_unsupported(jsonb)" in compact_fingerprint


def test_pending_cancel_keeps_first_contact_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261111000200 (E-423): la rama del correlador portable.
    fingerprint = sql.split("'20261111000200'", 1)[1].split("'20261112200000'", 1)[0].rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261111000200_pending_cancel_keeps_first_contact_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",1,'pending_cancel_keeps_first_contact'")
    assert "_correlate_portable_hotmart_purchase_intent(uuid)" in compact_fingerprint


def test_close_recovery_case_without_pending_touch_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261111000100 (E-423): el cierre privado y el envoltorio que lo llama.
    fingerprint = sql.split("'20261111000100'", 1)[1].split("'20261111000200'", 1)[0].rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261111000100_close_recovery_case_without_pending_touch_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",2,'close_recovery_case_without_pending_touch'")
    assert "_close_recovery_case_without_pending_touch_v1(uuid,text,timestamptz)" in compact_fingerprint
    assert "nothas_function_privilege('service_role',oid,'EXECUTE')" in compact_fingerprint


def test_agent_campaigns_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261108005000 (E-355): las tablas con RLS, la viva
    # unica y publicar solo desde la pagina.
    fingerprint = sql.split("'20261108005000'", 1)[1].split("'20261109000100'", 1)[0].rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261108005000_agent_campaigns_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",3,'agent_campaigns'")
    assert "to_regclass('public.agent_campaigns')" in compact_fingerprint
    assert "agent_campaigns_one_live" in compact_fingerprint


def test_meta_account_hold_fingerprint_is_last() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261107000100 (el rechazo de la cuenta espera a que la cuenta
    # vuelva, E-348) es la ultima: la tabla sin lectura para la API, las siete
    # RPC solo para service_role y la reserva con las barreras del 131049.
    fingerprint = sql.split("'20261107000100'", 1)[1].split("'20261108000100'", 1)[0].rsplit("union all", 1)[0]
    compact_fingerprint = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261107000100_meta_account_hold_retry_v1.sql'" in fingerprint
    assert compact_fingerprint.endswith(",4,'meta_account_hold_retry'")
    assert "to_regclass('public.meta_account_hold_activations')" in compact_fingerprint
    assert "to_regclass('public.meta_account_holds')" in compact_fingerprint
    assert "selectcount(*)=8" in compact_fingerprint
    assert "position('purchase_already_approved'indefinition)>0" in compact_fingerprint
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact_fingerprint


def test_schema_inventory_recognizes_the_route_executor_of_the_flow_store() -> None:
    sql = (ROOT / "scripts" / "supabase_schema_inventory.sql").read_text(encoding="utf-8")
    fingerprint = sql.split("'20261108000100'", 1)[1].split("'20261108004100'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261108000100_flow_store_route_executor_v1.sql'" in fingerprint
    assert compact.endswith(",1,'flow_store_route_executor'")
    assert "to_regprocedure('public.read_flow_store_v1(jsonb)')" in compact
    assert "position('flow_store_route_executor'indefinition)>0" in compact


def test_schema_inventory_recognizes_the_native_version_guard_of_publish() -> None:
    # La fila de 20261108004100 (E-357): el chequeo de _flow_change_publish.
    sql = (ROOT / "scripts" / "supabase_schema_inventory.sql").read_text(encoding="utf-8")
    fingerprint = sql.split("'20261108004100'", 1)[1].split("'20261108005000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", fingerprint))

    assert "'20261108004100_flow_change_publish_native_version_guard_v1.sql'" in fingerprint
    assert compact.endswith(",1,'flow_change_publish_native_version_guard'")
    assert "to_regprocedure('public._flow_change_publish(text,text,uuid,text,jsonb)')" in compact
    assert "position('flow_change_publish_native_version_guard'indefinition)>0" in compact


def test_identity_link_fingerprints_go_before_the_unknown_offers() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # Las filas de 20261114000100 y 20261114000150 (E-536): la decision con RLS, los dos reemplazos con su marca
    # y las RPC de service_role; la cola de la pregunta y la respuesta.
    decider = sql.split("'20261114000100'", 1)[1].split("'20261114000150'", 1)[0].rsplit("union all", 1)[0]
    question = (
        sql.split("'20261114000150'", 1)[1].split("'20261114000300'", 1)[0].rsplit("union all", 1)[0]
    )
    compact_decider = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", decider))
    compact_question = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", question))

    assert compact_decider.endswith(",4,'identity_link_decider'")
    assert "complete_identity_link_decision_v1(uuid,uuid,bigint,text,text,text,text,text,text,text[],text,text)" in compact_decider
    assert compact_question.endswith(",2,'identity_link_question'")
    assert "record_identity_link_answer_v1(text,text,bigint,text,bigint)" in compact_question


def test_hotmart_unknown_offers_fingerprint_goes_before_the_agent_products() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261114000300 (E-565): las dos tablas con RLS y el registro de service_role.
    unknown = sql.split("'20261114000300'", 1)[1].split("'20261115000100'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", unknown))

    assert compact.endswith(",3,'hotmart_unknown_offers'")
    assert "to_regclass('public.hotmart_unknown_offers')" in compact
    assert "to_regclass('public.hotmart_unknown_offer_refs')" in compact
    assert "record_hotmart_unknown_offer_v1(text,bigint,text,text,text,text,text,uuid)" in compact


def test_agent_products_fingerprint_goes_before_the_publish() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261115000100 (E-569): las dos tablas con RLS, la unica publicada por producto y proponer
    # solo con el rol del agente.
    products = sql.split("'20261115000100'", 1)[1].split("'20261115000200'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", products))

    assert compact.endswith(",3,'agent_products'")
    assert "to_regclass('public.agent_products')" in compact
    assert "to_regclass('public.agent_product_events')" in compact
    assert "indexname='agent_products_one_live_per_key'" in compact
    assert "save_agent_product_draft_v1(jsonb,uuid,integer,jsonb,text,jsonb,text,text)" in compact


def test_agent_products_publish_fingerprint_checks_the_page_and_the_live_read() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261115000200 (E-575): publicar solo desde la pagina, la lectura en vivo de service_role y una
    # campana viva por lugar.
    publish = sql.split("'20261115000200'", 1)[1].split("'20261116000100'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", publish))

    assert compact.endswith(",3,'agent_products_publish'")
    assert "approver_publish_agent_product_v1(jsonb,text,uuid,text,text)" in compact
    assert "get_live_agent_products_v1(jsonb)" in compact
    assert "indexname='agent_campaigns_one_live'" in compact
    assert "indexdeflike'%live_scope%'" in compact


def test_flow_audience_reach_fingerprint_counts_the_agent_read() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261116000100 (E-622): la audiencia contada, solo para el rol del agente, y la lista con telefonos
    # sigue siendo del bridge.
    reach = sql.split("'20261116000100'", 1)[1].split("'20261116000200'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", reach))

    assert compact.endswith(",2,'flow_audience_reach'")
    assert "read_flow_audience_reach_v1(jsonb,uuid,integer)" in compact
    assert "read_flow_audience_candidates_v1(jsonb,uuid,integer,integer)" in compact


def test_permission_registry_fingerprint_counts_the_registry() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261116000200 (E-627): las dos tablas con RLS, las cuatro RPC solo de service_role, la segunda rama
    # del permiso en la admision nativa y el permiso en la fila del recorrido.
    registry = sql.split("'20261116000200'", 1)[1].split("'20261117000500'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", registry))

    assert compact.endswith(",4,'permission_registry'")
    assert "to_regclass('public.permission_notices')" in compact
    assert "to_regclass('public.permission_grants')" in compact
    for rpc in (
        "register_permission_notice_v1(jsonb)",
        "close_permission_notice_v1(text,text,timestamptz)",
        "record_permission_grant_v1(jsonb)",
        "revoke_permission_grant_v1(uuid,text)",
    ):
        assert rpc in compact
    assert "permission_registry_cart:begin" in compact
    assert "column_name='audience_permission_grant_id'" in compact


def test_flow_engine_native_audience_recipient_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261117000500 (E-661): el contexto del despachador con el producto del evento de audiencia,
    # y solo de service_role despues del drop y create.
    row = sql.split("'20261117000500'", 1)[1].split("'20261117000600'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",2,'flow_engine_native_audience_recipient'")
    assert "to_regprocedure('public.get_followup_execution_context(uuid,text,bigint,timestamptz)')" in compact
    assert "position('flow_engine_native_audience_recipient'indefinition)>0" in compact
    assert "like'%flow_engine_audience_product_reftext)'" in compact
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact


def test_flow_audience_repeat_counts_started_fingerprint_counts_the_build() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261117000600 (E-665): el armado de la lista mira open_outcome en la repeticion, y sigue
    # security definer y solo de service_role despues del create or replace.
    row = sql.split("'20261117000600'", 1)[1].split("'20261117000700'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",2,'flow_audience_repeat_counts_started'")
    assert ("to_regprocedure('public.materialize_flow_audience_occurrence_v1(jsonb,uuid,integer,jsonb,jsonb)')"
            in compact)
    assert "position('flow_audience_repeat_counts_started'indefinition)>0" in compact
    assert "m.open_outcomeisnullorm.open_outcome=''arranco''" in compact
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact


def test_flow_audience_start_reasons_fingerprint_counts_the_rows() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261117000700 (E-666): la lectura privada de las ocurrencias con los motivos de quien no
    # arranco, sin permisos fuera del dueno.
    row = sql.split("'20261117000700'", 1)[1].split("'20261118000300'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",2,'flow_audience_start_reasons'")
    assert "to_regprocedure('public._flow_audience_occurrence_rows(text,text,integer)')" in compact
    assert "position('flow_audience_start_reasons'indefinition)>0" in compact
    assert "position('not_started_by_reason'indefinition)>0" in compact
    assert "nothas_function_privilege('service_role',oid,'EXECUTE')" in compact


def test_identity_link_conversation_number_account_fingerprint_counts_the_rows() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261118000300 (E-656): la funcion de los avisos del correlador compara la cuenta con
    # 'chatwoot:<n>' y con '<n>', y sigue sin execute para la API.
    row = sql.split("'20261118000300'", 1)[1].split("'20261125000100'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",2,'identity_link_conversation_number_account'")
    assert "_identity_link_conversation_number(text,bigint)" in compact
    assert "chatwoot:''||p_account_id::text,p_account_id::text" in compact
    assert "nothas_function_privilege('service_role',oid,'EXECUTE')" in compact


def test_flow_engine_admission_identity_mismatch_fingerprint_counts_the_rows() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261125000100: la admision de un evento guarda el choque de identidad como
    # no_entra:identidad_de_otro_contacto, y todo otro error sigue siendo error_interno:<sqlstate>.
    row = sql.split("'20261125000100'", 1)[1].split("'20261125000200'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",2,'flow_engine_admission_identity_mismatch'")
    assert "admit_flow_engine_event_v1(jsonb,jsonb)" in compact
    assert "no_entra:identidad_de_otro_contacto" in compact
    assert "'error_interno:''||lower(v_sqlstate)" in compact


def test_bulk_send_store_fingerprint_counts_the_rows() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261125000200: las cuatro tablas del masivo con RLS, el registro de service_role y la
    # confirmacion de la pagina sin execute para la API.
    row = sql.split("'20261125000200'", 1)[1].split("'20261125000300'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",3,'bulk_send_store'")
    assert "to_regclass('public.bulk_send_recipients')" in compact
    assert "c.relrowsecurity" in compact
    assert "reserve_bulk_send_recipient_v1(uuid,integer,boolean)" in compact
    assert "nothas_function_privilege('service_role',oid,'EXECUTE')" in compact


def test_bulk_send_prepared_and_base_vetoes_fingerprint_counts_the_rows() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261125000300: lo preparado con RLS, el producto del envio, los vetos de la base solo de
    # service_role y la purga que borra lo preparado.
    row = sql.split("'20261125000300'", 1)[1].split("'20261125000400'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",4,'bulk_send_prepared_and_base_vetoes'")
    assert "to_regclass('public.bulk_send_prepared')" in compact
    assert "a.attname='product_refs'" in compact
    assert "read_bulk_list_base_vetoes_v1(jsonb,uuid,text[])" in compact
    assert "deletefrompublic.bulk_send_prepared" in compact


def test_bulk_send_recipients_read_fingerprint_counts_the_rows() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261125000400: el registro por persona para el reporte, solo de service_role, y la hora de
    # las compras, de nadie.
    row = sql.split("'20261125000400'", 1)[1].split("'20261126100000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",2,'bulk_send_recipients_read'")
    assert "read_bulk_send_recipients_v1(uuid,integer,integer)" in compact
    assert "_bulk_send_purchase_times(text)" in compact
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact


def test_agent_global_pause_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261126100000: la pausa del agente (5.4), las dos tablas con RLS, la lectura del turno y lo
    # retenido solo de service_role, y las tres del agente que service_role no ejecuta.
    row = sql.split("'20261126100000'", 1)[1].split("'20261126200000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",7,'agent_global_pause'")
    assert "to_regclass('public.agent_global_pauses')" in compact
    assert "get_live_agent_global_pauses_v1(jsonb)" in compact
    assert "record_agent_global_pause_hold_v1(jsonb,uuid,bigint)" in compact
    assert "pause_agent_globally_v1(jsonb,text,text,text,timestamptz,text,text)" in compact
    assert "nothas_function_privilege('service_role',oid,'EXECUTE')" in compact


def test_agent_temporary_instructions_fingerprint_counts_the_rows() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261126200000 (5.3 de Z1): las dos tablas con RLS, una sola viva, publicar solo desde la
    # pagina y la lectura de la viva solo de service_role.
    row = sql.split("'20261126200000'", 1)[1].split("'20261126300000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",4,'agent_temporary_instructions'")
    assert "to_regclass('public.agent_temporary_instructions')" in compact
    assert "indexname='agent_temporary_instructions_one_live'" in compact
    assert "approver_publish_agent_temporary_instruction_v1(jsonb,text,uuid,text)" in compact
    assert "get_live_agent_temporary_instruction_v1(jsonb)" in compact


def test_contact_export_fingerprint_counts_the_rows() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261126300000: el pedido de exportacion con RLS, las personas solo de service_role y marcar
    # bajado solo de la pagina.
    row = sql.split("'20261126300000'", 1)[1].split("'20261126400000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",3,'contact_export'")
    assert "to_regclass('public.contact_exports')" in compact
    assert "read_contact_export_people_v1(jsonb,text,integer)" in compact
    assert "approver_mark_contact_export_downloaded_v1(jsonb,text,uuid,integer)" in compact


def test_keyword_rules_fingerprint_counts_the_rows() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261126400000 (Z1 3.9): las reglas con RLS, la lectura de las vivas solo de service_role y
    # publicar de nadie de la API.
    row = sql.split("'20261126400000'", 1)[1].split("'20261126500000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",3,'keyword_rules'")
    assert "to_regclass('public.keyword_rules')" in compact
    assert "get_live_keyword_rules_v1(jsonb)" in compact
    assert "approver_publish_keyword_rule_v1(jsonb,text,uuid,text)" in compact


def test_agent_campaign_judge_runs_fingerprint_counts_the_rows() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261126500000: la tabla de las corridas del juez con RLS, una sola corriendo por instancia y
    # las tres funciones, solo de service_role.
    row = sql.split("'20261126500000'", 1)[1].split("'20261126600000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",3,'agent_campaign_judge_runs'")
    assert "to_regclass('public.agent_campaign_judge_runs')" in compact
    assert "agent_campaign_judge_runs_one_running" in compact
    for function in ("start_agent_campaign_judge_run_v1(jsonb,uuid,text,timestamptz,integer)",
                     "finish_agent_campaign_judge_run_v1(jsonb,uuid,text,jsonb,text)",
                     "get_agent_campaign_judge_run_v1(jsonb,uuid,timestamptz)"):
        assert function in compact
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact


def test_agent_live_knowledge_fingerprint_counts_the_rows() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261126600000 (live-knowledge-v1, pieza 5.5): las dos tablas con RLS, la lectura de la
    # publicada solo de service_role y publicar desde la pagina sin execute para la API ni service_role.
    row = sql.split("'20261126600000'", 1)[1].split("'20261126700000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",3,'agent_live_knowledge'")
    assert "to_regclass('public.agent_knowledge_versions')" in compact
    assert "get_live_agent_knowledge_v1(jsonb)" in compact
    assert "approver_publish_agent_knowledge_v1(jsonb,text,uuid,text,text)" in compact


def test_flow_audience_country_and_event_hour_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261126700000 (4.5 y 4.4): hora_evento en los toques de la audiencia y la lista por prefijo
    # de la pagina, solo para flow_change_approver.
    row = sql.split("'20261126700000'", 1)[1].split("'20261126800000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",2,'flow_audience_country_and_event_hour'")
    assert "_flow_engine_native_steps(text)" in compact
    assert "flow_audience_event_hour_steps" in compact
    assert "approver_read_flow_audience_countries_v1(jsonb,text)" in compact
    assert "nothas_function_privilege('service_role',oid,'EXECUTE')" in compact


def test_agent_campaign_phases_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261126800000 (4.8): la lectura del reposo solo de service_role, y la forma del borrador que
    # acepta fases y bloque minimo.
    row = sql.split("'20261126800000'", 1)[1].split("'20261127100000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",2,'agent_campaign_phases'")
    assert "get_agent_campaign_rests_v1(jsonb)" in compact
    assert "_agent_campaign_draft_is_valid(jsonb)" in compact
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact


def test_meta_enforcement_brakes_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261127100000 (F1): las siete tablas con RLS y las siete RPC solo de service_role.
    row = sql.split("'20261127100000'", 1)[1].split("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",2,'meta_enforcement_brakes'")
    assert "to_regclass('public.meta_template_retirements')" in compact
    assert "act_on_meta_enforcement_v1(jsonb,text,text,jsonb,text,text)" in compact
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact



def test_flow_engine_literal_variables_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261127300000 (F4): la marca del texto fijo en las formas nativas y en el compilador.
    row = sql.split("'20261127300000'", 1)[1].split("'20261127400000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",2,'flow_engine_literal_variables'")
    assert "position('flow_literal_variables_steps'indefinition)>0" in compact
    assert "_flow_engine_compile_policy_core(jsonb,text,integer,text,text)" in compact


def test_flow_engine_keyword_trigger_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261127400000 (Z2 3.9): la admision de la palabra clave, privada, y sus siete marcas.
    row = sql.split("'20261127400000'", 1)[1].split("'20261127500000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",8,'flow_engine_keyword_trigger'")
    assert "_flow_engine_admit_native_keyword_v1(jsonb,jsonb)" in compact
    assert "flow_engine_keyword_trigger_admit:end" in compact
    assert "nothas_function_privilege('service_role',oid,'EXECUTE')" in compact


def test_own_forms_registration_confirmation_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261127500000 (4.3, segunda parte): la entrada del registro solo de service_role y el
    # disparador que reconoce dispara.registro.
    row = sql.split("'20261127500000'", 1)[1].split("'20261128100000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",2,'own_forms_registration_confirmation'")
    assert "admit_and_route_registration_lead_precheckout_v1(text,text,integer,text,jsonb,jsonb,text,text)" in compact
    assert "own_forms_registration_trigger" in compact
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact


def test_flow_engine_native_silence_literal_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261128100000 (U4): la marca del texto fijo tercero en la forma que abre la base.
    row = sql.split("'20261128100000'", 1)[1].split("'20261128200000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",1,'flow_engine_native_silence_literal'")
    assert "position('flow_silence_literal:eltextofijo'indefinition)>0" in compact
    assert "_flow_engine_native_unsupported(jsonb)" in compact


def test_operator_resume_attends_handoff_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261128200000 (E-577, parte 1 de E-539): la reanudacion por la decision vista de una
    # persona, solo de service_role, con la marca de la atencion y el deshacer.
    row = sql.split("'20261128200000'", 1)[1].split("'20261128300000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",1,'operator_resume_attends_handoff'")
    assert "resume_paused_conversation_by_operator_v1(bigint,text,integer,timestamptz)" in compact
    assert "position('operator_resume_attends_handoff'indefinition)>0" in compact
    assert "position('E5770'indefinition)>0" in compact
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact
    assert "nothas_function_privilege('authenticated',oid,'EXECUTE')" in compact


def test_close_resolved_conversation_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261128300000 (parte 3 de E-539): el cierre de la conversacion que Chatwoot
    # resolvio, solo de service_role, con el evento del cierre.
    row = sql.split("'20261128300000'", 1)[1].split("'20261128400000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",1,'close_resolved_conversation'")
    assert "close_resolved_conversation_v1(bigint,text,timestamptz)" in compact
    assert "position('close_resolved_conversation_invalid_input'indefinition)>0" in compact
    assert "position('chatwoot_resolved_conversation_closed'indefinition)>0" in compact
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact
    assert "nothas_function_privilege('authenticated',oid,'EXECUTE')" in compact


def test_registration_reminder_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261128400000 (T6): el recordatorio antes del evento, la forma privada y el freno por salud
    # solo de service_role, con la marca en la reevaluacion.
    row = sql.split("'20261128400000'", 1)[1].split("'20261201000100'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",1,'own_forms_registration_reminder'")
    assert "defer_registration_reminder_for_meta_health_v1(uuid,text,bigint,timestamptz,text)" in compact
    assert "position('registration_reminder_health_invalid_input'indefinition)>0" in compact
    assert "own_forms_registration_reminder_timing" in compact
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact
    assert "nothas_function_privilege('authenticated',oid,'EXECUTE')" in compact


def test_bulk_send_audience_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261201000100 (bulk-send-audience-v1): la columna con su check de dos valores, el borrador
    # que la acepta solo de service_role y la vista interna que la muestra, de nadie.
    row = sql.split("'20261201000100'", 1)[1].split("'20261203100000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",1,'bulk_send_audience'")
    assert "conname='bulk_sends_audience_check'" in compact
    assert "to_regprocedure('public.create_bulk_send_v1(jsonb,jsonb)')" in compact
    assert "to_regprocedure('public._bulk_send_view(uuid)')" in compact
    assert "has_function_privilege('service_role',oid,'EXECUTE')" in compact
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact
    assert "nothas_function_privilege('authenticated',oid,'EXECUTE')" in compact


def test_contact_export_recover_lists_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261203100000 (contact-export-v1.1): la restriccion con las columnas nuevas, el pedido que
    # acepta `lista` solo de service_role, los eventos de la ventana solo de service_role y la lectura de la
    # pagina sin execute para la API ni para service_role.
    row = sql.split("'20261203100000'", 1)[1].split("'20261210100000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",1,'contact_export_recover_lists'")
    assert "conname='contact_exports_columns_check'" in compact
    assert "to_regprocedure('public.create_contact_export_v1(jsonb,jsonb)')" in compact
    assert "read_contact_export_recover_v1(jsonb,text,timestamptz,timestamptz,integer)" in compact
    assert "approver_read_contact_export_recover_v1(jsonb,text,uuid,timestamptz,timestamptz,integer)" in compact
    assert "nothas_function_privilege('service_role',oid,'EXECUTE')" in compact
    assert "nothas_function_privilege('anon',oid,'EXECUTE')" in compact


def test_instance_offer_additions_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261210100000 (instance-offer-additions-v1): las dos tablas con RLS, las cuatro del AE sin
    # execute para la API ni para service_role, y la lectura v2 del binding solo de service_role.
    row = sql.split("'20261210100000'", 1)[1].split("'20261210200000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",1,'instance_offer_additions'")
    assert "to_regclass('public.instance_offer_additions')" in compact
    assert "to_regclass('public.instance_offer_addition_events')" in compact
    assert "save_instance_offer_addition_draft_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)" in compact
    assert "record_instance_offer_addition_validation_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)" in compact
    assert "resolve_commercial_ally_runtime_binding_v2(text,text,integer)" in compact
    assert "nothas_function_privilege('service_role',oid,'EXECUTE')" in compact


def test_instance_offer_publish_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261210200000 (instance-offer-additions-v1 1.2.0): la escritura del script como funcion interna
    # de nadie y las cuatro de la pagina sin execute para la API ni para service_role.
    row = sql.split("'20261210200000'", 1)[1].split("'20261211100000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",1,'instance_offer_publish'")
    assert "to_regprocedure('public._append_instance_offers(jsonb,text)')" in compact
    assert "approver_publish_instance_offer_v1(jsonb,text,uuid,text,jsonb)" in compact
    assert "approver_discard_instance_offer_v1(jsonb,text,uuid,text)" in compact
    assert "approver_retire_instance_offer_v1(jsonb,text,uuid,text,jsonb)" in compact
    assert "nothas_function_privilege('service_role',oid,'EXECUTE')" in compact


def test_person_cap_bulk_and_registration_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261211100000 (G1-16): la autorizacion nativa con la marca, las dos auxiliares de nadie y la
    # lectura del masivo solo de service_role.
    row = sql.split("'20261211100000'", 1)[1].split("'20261211200000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",1,'person_cap_bulk_and_registration'")
    assert "position('person_cap_bulk_and_registration'inpg_get_functiondef(oid))>0" in compact
    assert "_person_cap_phone_fingerprints(text)" in compact
    assert "_person_cap_recent_v1(text,uuid,text,text,timestamptz,uuid)" in compact
    assert "read_bulk_send_person_cap_v1(jsonb,uuid,integer[],jsonb,timestamptz)" in compact
    assert "has_function_privilege('service_role',oid,'EXECUTE')" in compact


def test_template_header_media_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261211200000 (template-header-media-v1, G1-17 E3): las dos tablas con RLS, las ocho del AE y de
    # la pagina sin execute para la API ni para service_role, y las dos de la revision solo de service_role.
    row = sql.split("'20261211200000'", 1)[1].split("'20261211300000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    # Ya no es la ultima: la sigue 20261211300000 (G1-17 E5).
    assert compact.endswith(",1,'template_header_media'")
    assert "to_regclass('public.template_header_media')" in compact
    assert "to_regclass('public.template_header_media_events')" in compact
    assert "save_template_header_media_draft_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)" in compact
    assert "approver_publish_template_header_media_v1(jsonb,text,uuid,text,text)" in compact
    assert "havingcount(*)=8" in compact
    assert "resolve_template_header_media_v1(jsonb,integer)" in compact
    assert "record_template_header_media_check_v1(jsonb,uuid,text,text)" in compact


def test_meta_template_request_media_header_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261211300000 (template-header-media-v1 §10, G1-17 E5): el reemplazo de la funcion interna del
    # CHECK del borrador, con encabezado_medio y sin execute para la API.
    row = sql.split("'20261211300000'", 1)[1].split("'20261219100000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    # Ya no es la ultima: la siguen las dos del mismo movil en dos formas (1.54.3).
    assert compact.endswith(",1,'meta_template_request_media_header'")
    assert "position('encabezado_medio'inpg_get_functiondef(oid))>0" in compact
    assert "to_regprocedure('public._meta_template_draft_is_valid(jsonb)')" in compact
    assert "notprosecdef" in compact


def test_followup_acceptance_keeps_foreign_conversation_pointer_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261219100000 (1.54.3): el reemplazo contado en record_and_finalize_followup_acceptance.
    row = sql.split("'20261219100000'", 1)[1].split("'20261219200000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",1,'followup_acceptance_keeps_foreign_conversation_pointer'")
    assert (
        "record_and_finalize_followup_acceptance(uuid,uuid,text,bigint,text,text,text,timestampwithtimezone)"
        in compact
    )
    assert "position('followup_acceptance_keeps_foreign_conversation_pointer'indefinition)>0" in compact
    assert "position('''channel_identity_conversation_pointer_kept'''indefinition)>0" in compact


def test_flow_engine_native_identity_by_phone_variants_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261219200000 (1.54.3): el reemplazo contado en _flow_engine_admit_native_flow, que busca la
    # identidad por las dos formas del movil.
    row = sql.split("'20261219200000'", 1)[1].split("'20261222100000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",1,'flow_engine_native_identity_by_phone_variants'")
    assert "_flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text," in compact
    assert "position('flow_engine_native_identity_by_phone_variants'indefinition)>0" in compact
    assert "position('public._whatsapp_phone_variants(p_destination)'indefinition)>0" in compact


def test_flow_chosen_labels_fingerprint() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261222100000: la cola con todas las etiquetas y el borrador que se entra por etiqueta.
    row = sql.split("'20261222100000'", 1)[1].split("'20261223200000'", 1)[0].rsplit("union all", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",2,'flow_chosen_labels'")
    assert "flow_engine_native_step_tail_v1(uuid)" in compact
    assert "_agent_campaign_draft_is_valid(jsonb)" in compact
    assert "position('flow_chosen_labels'indefinition)>0" in compact


def test_carts_left_without_message_fingerprint_is_last() -> None:
    sql = INVENTORY.read_text(encoding="utf-8")
    # La fila de 20261223200000 (DAN-265): los cuatro reemplazos contados.
    row = sql.split("'20261223200000'", 1)[1].split("select\n    version,", 1)[0]
    compact = re.sub(r"\s+", "", re.sub(r"--[^\n]*", "", row))

    assert compact.endswith(",4,'carts_left_without_message')")
    assert "public._correlate_portable_hotmart_purchase_intent(uuid)" in compact
    assert "position('public._flow_engine_case_may_have_sent(rc.id)'indefinition)>0" in compact
