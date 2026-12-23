-- Read-only Supabase schema fingerprint for the canonical migration stack.
-- This query inspects catalogs only. It does not prove that a migration was run,
-- nor does it read application rows or migration payloads.

with
functions as (
    select
        p.oid,
        p.proname,
        p.prosecdef,
        p.provolatile,
        p.proconfig,
        p.proacl,
        p.proowner,
        pg_get_functiondef(p.oid) as definition
    from pg_proc p
    join pg_namespace n on n.oid = p.pronamespace
    where n.nspname = 'public'
),
triggers as (
    select t.tgname, pg_get_triggerdef(t.oid) as definition
    from pg_trigger t
    join pg_class c on c.oid = t.tgrelid
    join pg_namespace n on n.oid = c.relnamespace
    where n.nspname = 'public'
      and not t.tgisinternal
      and t.tgenabled <> 'D'
),
indexes as (
    select indexname, indexdef
    from pg_indexes
    where schemaname = 'public'
),
fingerprints(version, filename, present_markers, total_markers, classification) as (
    select
        '20260803000100',
        '20260803000100_followup_engine_v1.sql',
        (to_regclass('public.followup_policy_versions') is not null)::int
        + (to_regclass('public.contact_authorizations') is not null)::int
        + (to_regclass('public.recovery_case_events') is not null)::int
        + (to_regclass('public.followup_delivery_attempts') is not null)::int
        + exists(select 1 from functions where proname = 'claim_due_followup_actions')::int
        + exists(select 1 from triggers where tgname = 'scheduled_actions_protect_identity')::int
        + exists(select 1 from indexes where indexname = 'followup_delivery_attempts_in_flight_idx')::int,
        7,
        'catalog_objects'
    union all
    select
        '20260804000100',
        '20260804000100_followup_engine_permissions_hotfix.sql',
        coalesce((
            select (
                not has_function_privilege('anon', oid, 'execute')
                and not has_function_privilege('authenticated', oid, 'execute')
                and not has_function_privilege('service_role', oid, 'execute')
            )::int
            from functions
            where proname = '_finalize_followup_delivery_attempt'
        ), 0),
        1,
        'effective_acl'
    union all
    select
        '20260804000200',
        '20260804000200_followup_identity_binding.sql',
        exists(select 1 from functions where proname = 'plan_cart_recovery_with_identity')::int,
        1,
        'descendant_function_present'
    union all
    select
        '20260805000100',
        '20260805000100_followup_identity_audit.sql',
        exists(select 1 from functions where proname = 'record_resolved_identity_attempt')::int
        + exists(select 1 from triggers where tgname = 'recovery_cases_record_resolved_identity_attempt')::int,
        2,
        'catalog_objects'
    union all
    select
        '20260805000200',
        '20260805000200_followup_contact_authorization_grant.sql',
        exists(
            select 1 from functions
            where proname = 'plan_cart_recovery_with_identity'
              and position('contact_authorizations' in definition) > 0
              and position('hotmart' in definition) > 0
        )::int,
        1,
        'function_body_marker'
    union all
    select
        '20260805000300',
        '20260805000300_per_case_conversation_anchor.sql',
        exists(
            select 1 from functions
            where proname = 'get_followup_chatwoot_context'
              and position('case_conv' in definition) > 0
              and position('chatwoot_conversation_id' in definition) > 0
        )::int
        + exists(
            select 1 from functions
            where proname = 'record_and_finalize_followup_acceptance'
              and position('case_conversation_mismatch' in definition) > 0
        )::int,
        2,
        'function_body_markers'
    union all
    select
        '20260808000100',
        '20260808000100_hotmart_purchase_approved.sql',
        exists(select 1 from functions where proname = 'apply_hotmart_purchase_approved')::int
        + exists(select 1 from indexes where indexname = 'webhook_events_hotmart_purchase_transaction_unique_idx')::int,
        2,
        'catalog_objects'
    union all
    select
        '20260808000200',
        '20260808000200_hotmart_purchase_ordering_guard.sql',
        exists(select 1 from functions where proname = 'stop_cart_recovery_for_known_purchase')::int
        + exists(select 1 from triggers where tgname = 'scheduled_actions_stop_for_known_purchase')::int,
        2,
        'catalog_objects'
    union all
    select
        '20260808000300',
        '20260808000300_hotmart_purchase_ordering_guard_privileges.sql',
        coalesce((
            select (
                not has_function_privilege('anon', oid, 'execute')
                and not has_function_privilege('authenticated', oid, 'execute')
                and not has_function_privilege('service_role', oid, 'execute')
            )::int
            from functions
            where proname = 'stop_cart_recovery_for_known_purchase'
        ), 0),
        1,
        'effective_acl'
    union all
    select
        '20260808000400',
        '20260808000400_hotmart_purchase_safety_fences.sql',
        exists(select 1 from functions where proname = 'finalize_purchase_stopped_delivery_attempts')::int
        + exists(select 1 from functions where proname = 'fail_closed_ambiguous_known_purchase')::int
        + exists(select 1 from triggers where tgname = 'scheduled_actions_finalize_purchase_attempts')::int
        + exists(select 1 from triggers where tgname = 'scheduled_actions_fail_closed_known_purchase_ambiguity')::int,
        4,
        'catalog_objects'
    union all
    select
        '20260808000500',
        '20260808000500_hotmart_purchase_semantic_conflicts.sql',
        (to_regclass('public.hotmart_purchase_semantic_conflicts') is not null)::int
        + exists(select 1 from functions where proname = 'admit_hotmart_purchase_approved')::int
        + exists(select 1 from triggers where tgname = 'followup_attempts_guard_purchase_semantic_conflict')::int,
        3,
        'catalog_objects'
    union all
    select
        '20260809000100',
        '20260809000100_inbound_opt_out_durable.sql',
        (to_regclass('public.contact_opt_out_events') is not null)::int
        + exists(select 1 from functions where proname = 'apply_chatwoot_inbound_opt_out')::int
        + exists(select 1 from triggers where tgname = 'contacts_protect_authoritative_opt_out')::int,
        3,
        'catalog_objects'
    union all
    select
        '20260810000100',
        '20260810000100_lancemos_pilot_boundary.sql',
        (to_regclass('public.pilot_scope_versions') is not null)::int
        + (to_regclass('public.pilot_runtime_controls') is not null)::int
        + (to_regclass('public.pilot_outbound_request_authorizations') is not null)::int
        + exists(select 1 from functions where proname = 'authorize_lancemos_pilot_request_start')::int
        + exists(select 1 from triggers where tgname = 'pilot_outbound_authorizations_append_only')::int,
        5,
        'catalog_objects'
    union all
    select
        '20260810000200',
        '20260810000200_hotmart_cart_abandonment_authoritative.sql',
        (to_regclass('public.hotmart_cart_abandonment_semantic_conflicts') is not null)::int
        + exists(select 1 from functions where proname = 'admit_hotmart_cart_abandonment')::int
        + exists(select 1 from triggers where tgname = 'recovery_case_events_validate_hotmart_abandonment')::int,
        3,
        'catalog_objects'
    union all
    select
        '20260810000300',
        '20260810000300_lancemos_pilot_boundary_runtime.sql',
        (to_regclass('public.pilot_recovery_case_bindings') is not null)::int
        + exists(select 1 from functions where proname = 'get_lancemos_pilot_runtime_status')::int
        + exists(select 1 from functions where proname = 'plan_lancemos_pilot_cart_recovery')::int
        + exists(select 1 from triggers where tgname = 'pilot_recovery_case_bindings_append_only')::int,
        4,
        'catalog_objects'
    union all
    select
        '20260810000400',
        '20260810000400_executable_human_handoff.sql',
        (to_regclass('public.human_handoff_requests') is not null)::int
        + (to_regclass('public.human_handoff_request_evidence') is not null)::int
        + (to_regclass('public.human_handoff_projection_effects') is not null)::int
        + exists(select 1 from functions where proname = 'request_human_handoff')::int
        + exists(select 1 from functions where proname = 'claim_human_handoff_projection_effects')::int
        + exists(select 1 from triggers where tgname = 'human_handoff_projection_effects_protect_identity')::int,
        6,
        'catalog_objects'
    union all
    select
        '20260812000100',
        '20260812000100_supabase_function_acl_hardening.sql',
        (
            select (
                count(*) filter (
                    where has_function_privilege('anon', oid, 'execute')
                       or has_function_privilege('authenticated', oid, 'execute')
                ) = 0
                and count(*) filter (
                    where prorettype = 'trigger'::regtype
                      and has_function_privilege('service_role', oid, 'execute')
                ) = 0
            )::int
            from pg_proc
            where pronamespace = 'public'::regnamespace
        ),
        1,
        'effective_acl'
    union all
    select
        '20260813000100',
        '20260813000100_absolute_followup_deadlines.sql',
        (
            position(
                'min(attempt.accepted_at)'
                in pg_get_functiondef(
                    'public._finalize_followup_delivery_attempt(uuid,uuid,text,bigint,text,text,uuid,text,timestamp with time zone,timestamp with time zone,timestamp with time zone)'::regprocedure
                )
            ) > 0
        )::int
        + (
            position(
                'v_next_due_at := v_sequence_started_at + v_next_delay'
                in pg_get_functiondef(
                    'public._finalize_followup_delivery_attempt(uuid,uuid,text,bigint,text,text,uuid,text,timestamp with time zone,timestamp with time zone,timestamp with time zone)'::regprocedure
                )
            ) > 0
        )::int
        + (
            position(
                'v_next_due_at := p_now + v_next_delay'
                in pg_get_functiondef(
                    'public._finalize_followup_delivery_attempt(uuid,uuid,text,bigint,text,text,uuid,text,timestamp with time zone,timestamp with time zone,timestamp with time zone)'::regprocedure
                )
            ) = 0
        )::int
        + exists(
            select 1
            from pg_trigger
            where tgrelid = 'public.followup_policy_versions'::regclass
              and tgname = 'followup_policy_step_offsets_validate'
              and not tgisinternal
        )::int
        + (
            not has_function_privilege(
                'service_role',
                'public._finalize_followup_delivery_attempt(uuid,uuid,text,bigint,text,text,uuid,text,timestamp with time zone,timestamp with time zone,timestamp with time zone)',
                'execute'
            )
        )::int,
        5,
        'function_body_trigger_and_acl'
    union all
    select
        '20260814000100',
        '20260814000100_hotmart_purchase_worker_table_acl.sql',
        (
            select p.prosecdef::int
            from pg_proc p
            where p.oid = 'public.apply_hotmart_purchase_approved(
                uuid,text,text,text,text,text,timestamp with time zone
            )'::regprocedure
        )
        + (not has_table_privilege(
              'service_role',
              'public.followup_delivery_attempts',
              'update'
          ))::int,
        2,
        'security_definer_and_no_direct_update'
    union all
    select
        '20260814000150',
        '20260814000150_hotmart_purchase_worker_search_path.sql',
        coalesce((
            select (
                p.prosecdef
                and array_to_string(p.proconfig, ',') =
                    'search_path=pg_catalog, public, pg_temp'
            )::int
            from pg_proc p
            where p.oid = 'public.apply_hotmart_purchase_approved(
                uuid,text,text,text,text,text,timestamp with time zone
            )'::regprocedure
        ), 0),
        1,
        'explicit_definer_search_path'
    union all
    select
        '20260814000200',
        '20260814000200_precheckout_purchase_intents.sql',
        (to_regclass('public.precheckout_submissions') is not null)::int
        + (to_regclass('public.purchase_intents') is not null)::int
        + (to_regclass('public.purchase_intent_submissions') is not null)::int
        + (to_regclass('public.precheckout_submission_conflicts') is not null)::int
        + exists(
            select 1
            from functions
            where proname = 'admit_precheckout_form_submission'
        )::int
        + coalesce((
            select (
                has_function_privilege('service_role', oid, 'execute')
                and not has_function_privilege('anon', oid, 'execute')
                and not has_function_privilege('authenticated', oid, 'execute')
            )::int
            from functions
            where proname = 'admit_precheckout_form_submission'
        ), 0)
        + coalesce((
            select (
                array_to_string(p.proconfig, ',') =
                    'search_path=pg_catalog, public, pg_temp'
            )::int
            from pg_proc p
            where p.oid = 'public.admit_precheckout_form_submission(
                text,jsonb,jsonb
            )'::regprocedure
        ), 0)
        + (
            not has_table_privilege('service_role', 'public.precheckout_submissions', 'insert')
            and not has_table_privilege('service_role', 'public.purchase_intents', 'insert')
            and not has_table_privilege('service_role', 'public.purchase_intent_submissions', 'insert')
            and not has_table_privilege('service_role', 'public.precheckout_submission_conflicts', 'insert')
        )::int,
        8,
        'catalog_objects_and_effective_acl'
    union all
    select
        '20260816000100',
        '20260816000100_commercial_case_root.sql',
        (to_regclass('public.commercial_cases') is not null)::int
        + exists(
            select 1
            from information_schema.columns c
            where c.table_schema = 'public'
              and c.table_name = 'recovery_cases'
              and c.column_name = 'commercial_case_id'
              and c.is_nullable = 'NO'
        )::int
        + (
            select (count(*) = 4)::int
            from pg_trigger t
            join pg_class relation on relation.oid = t.tgrelid
            join pg_namespace namespace on namespace.oid = relation.relnamespace
            where namespace.nspname = 'public'
              and t.tgname in (
                  'recovery_cases_bind_commercial_case_id',
                  'recovery_cases_sync_commercial_case',
                  'commercial_cases_protect_shadow',
                  'recovery_cases_validate_commercial_case_shadow'
              )
              and not t.tgisinternal
        )
        + (
            select (count(*) = 4)::int
            from functions
            where proname in (
                'bind_recovery_commercial_case_id',
                'sync_recovery_commercial_case',
                'protect_commercial_case_shadow',
                'validate_recovery_commercial_case_shadow'
            )
        )
        + (
            select (count(*) = 2)::int
            from functions
            where proname in (
                'sync_recovery_commercial_case',
                'validate_recovery_commercial_case_shadow'
            )
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
        )
        + coalesce((
            select relation.relrowsecurity::int
            from pg_class relation
            join pg_namespace namespace on namespace.oid = relation.relnamespace
            where namespace.nspname = 'public'
              and relation.relname = 'commercial_cases'
        ), 0)
        + (
            not has_table_privilege('anon', 'public.commercial_cases', 'select')
            and not has_table_privilege('anon', 'public.commercial_cases', 'insert')
            and not has_table_privilege('anon', 'public.commercial_cases', 'update')
            and not has_table_privilege('anon', 'public.commercial_cases', 'delete')
            and not has_table_privilege('authenticated', 'public.commercial_cases', 'select')
            and not has_table_privilege('authenticated', 'public.commercial_cases', 'insert')
            and not has_table_privilege('authenticated', 'public.commercial_cases', 'update')
            and not has_table_privilege('authenticated', 'public.commercial_cases', 'delete')
            and not has_table_privilege('service_role', 'public.commercial_cases', 'select')
            and not has_table_privilege('service_role', 'public.commercial_cases', 'insert')
            and not has_table_privilege('service_role', 'public.commercial_cases', 'update')
            and not has_table_privilege('service_role', 'public.commercial_cases', 'delete')
            and not has_function_privilege(
                'anon', 'public.bind_recovery_commercial_case_id()', 'execute'
            )
            and not has_function_privilege(
                'anon', 'public.sync_recovery_commercial_case()', 'execute'
            )
            and not has_function_privilege(
                'anon', 'public.protect_commercial_case_shadow()', 'execute'
            )
            and not has_function_privilege(
                'anon', 'public.validate_recovery_commercial_case_shadow()', 'execute'
            )
            and not has_function_privilege(
                'authenticated', 'public.bind_recovery_commercial_case_id()', 'execute'
            )
            and not has_function_privilege(
                'authenticated', 'public.sync_recovery_commercial_case()', 'execute'
            )
            and not has_function_privilege(
                'authenticated', 'public.protect_commercial_case_shadow()', 'execute'
            )
            and not has_function_privilege(
                'authenticated', 'public.validate_recovery_commercial_case_shadow()', 'execute'
            )
            and not has_function_privilege(
                'service_role', 'public.bind_recovery_commercial_case_id()', 'execute'
            )
            and not has_function_privilege(
                'service_role', 'public.sync_recovery_commercial_case()', 'execute'
            )
            and not has_function_privilege(
                'service_role', 'public.protect_commercial_case_shadow()', 'execute'
            )
            and not has_function_privilege(
                'service_role', 'public.validate_recovery_commercial_case_shadow()', 'execute'
            )
        )::int,
        7,
        'shadow_root_and_closed_acl'
    union all
    select
        '20260816000200',
        '20260816000200_inbound_commercial_case_draft_only.sql',
        (to_regclass('public.inbound_commercial_scope_versions') is not null)::int
        + (to_regclass('public.inbound_commercial_case_admissions') is not null)::int
        + (to_regclass('public.inbound_commercial_case_conflicts') is not null)::int
        + (to_regclass('public.commercial_case_intent_correlations') is not null)::int
        + exists(
            select 1 from indexes
            where indexname = 'commercial_cases_live_inbound_conversation_scope_idx'
              and indexdef like '%conversation_id, inbound_scope_key, inbound_scope_version, product_ref%'
        )::int
        + (
            select (count(*) = 3)::int
            from information_schema.columns
            where table_schema = 'public'
              and table_name = 'commercial_cases'
              and column_name in (
                  'inbound_scope_key', 'inbound_scope_version', 'tenant_ref'
              )
        )
        + coalesce((
            select (
                p.prosecdef
                and array_to_string(p.proconfig, ',') =
                    'search_path=pg_catalog, public, pg_temp'
                and has_function_privilege('service_role', p.oid, 'execute')
                and not has_function_privilege('anon', p.oid, 'execute')
                and not has_function_privilege('authenticated', p.oid, 'execute')
            )::int
            from pg_proc p
            where p.oid = 'public.admit_inbound_commercial_case(
                text,integer,bigint,text
            )'::regprocedure
        ), 0)
        + (
            not has_table_privilege('service_role', 'public.inbound_commercial_case_admissions', 'insert')
            and not has_table_privilege('service_role', 'public.inbound_commercial_case_admissions', 'update')
            and not has_table_privilege('service_role', 'public.inbound_commercial_case_admissions', 'delete')
            and not has_table_privilege('anon', 'public.inbound_commercial_case_admissions', 'select')
            and not has_table_privilege('authenticated', 'public.inbound_commercial_case_admissions', 'select')
        )::int,
        8,
        'draft_only_canonical_admission_scoped_root_conflicts_correlation_and_acl'
    union all
    select
        '20260818000100',
        '20260818000100_precheckout_test_first_touch.sql',
        (to_regclass('public.precheckout_test_first_touch_commands') is not null)::int
        + (
            select (count(*) = 2)::int
            from functions
            where proname in (
                'begin_precheckout_test_first_touch',
                'finish_precheckout_test_first_touch'
            )
        )
        + (
            select (count(*) = 2)::int
            from functions
            where proname in (
                'begin_precheckout_test_first_touch',
                'finish_precheckout_test_first_touch'
            )
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
        )
        + (
            has_function_privilege(
                'service_role',
                'public.begin_precheckout_test_first_touch(text,uuid,text,bigint,bigint)',
                'execute'
            )
            and has_function_privilege(
                'service_role',
                'public.finish_precheckout_test_first_touch(uuid,text,bigint,bigint,text)',
                'execute'
            )
            and not has_function_privilege(
                'anon',
                'public.begin_precheckout_test_first_touch(text,uuid,text,bigint,bigint)',
                'execute'
            )
            and not has_function_privilege(
                'authenticated',
                'public.finish_precheckout_test_first_touch(uuid,text,bigint,bigint,text)',
                'execute'
            )
        )::int
        + (
            not has_table_privilege(
                'service_role',
                'public.precheckout_test_first_touch_commands',
                'select'
            )
            and not has_table_privilege(
                'service_role',
                'public.precheckout_test_first_touch_commands',
                'insert'
            )
            and not has_table_privilege(
                'anon',
                'public.precheckout_test_first_touch_commands',
                'select'
            )
            and not has_table_privilege(
                'authenticated',
                'public.precheckout_test_first_touch_commands',
                'select'
            )
        )::int,
        5,
        'one_shot_test_only_at_most_once_and_closed_acl'
    union all
    select
        '20260818000200',
        '20260818000200_observed_lead_precheckout.sql',
        (
            select (count(*) = 1)::int
            from functions
            where proname = 'admit_observed_lead_precheckout'
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
        )
        + (
            has_function_privilege(
                'service_role',
                'public.admit_observed_lead_precheckout(text,jsonb,jsonb)',
                'execute'
            )
            and not has_function_privilege(
                'anon',
                'public.admit_observed_lead_precheckout(text,jsonb,jsonb)',
                'execute'
            )
            and not has_function_privilege(
                'authenticated',
                'public.admit_observed_lead_precheckout(text,jsonb,jsonb)',
                'execute'
            )
        )::int
        + (
            select (is_nullable = 'YES')::int
            from information_schema.columns
            where table_schema = 'public'
              and table_name = 'purchase_intents'
              and column_name = 'normalized_phone'
        )
        + (to_regclass('public.purchase_intents_one_observed_email_idx') is not null)::int,
        4,
        'observed_intent_only_nullable_phone_and_closed_rpc_acl'
    union all
    select
        '20260820000100',
        '20260820000100_hotmart_purchase_intent_correlation.sql',
        (to_regclass('public.hotmart_purchase_intent_scopes') is not null)::int
        + (to_regclass('public.hotmart_purchase_intent_event_identities') is not null)::int
        + (to_regclass('public.hotmart_purchase_intent_correlations') is not null)::int
        + (to_regclass('public.hotmart_purchase_intent_correlation_candidates') is not null)::int
        + exists(
            select 1 from functions
            where proname in (
                'correlate_hotmart_purchase_intent',
                'admit_and_correlate_hotmart_purchase_approved',
                'admit_and_correlate_hotmart_cart_abandonment'
            )
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
            having count(*) = 3
        )::int,
        5,
        'atomic_canonical_hotmart_intent_correlation_without_effects'
    union all
    select
        '20260820000200',
        '20260820000200_hotmart_intent_base_search_path.sql',
        exists(
            select 1 from functions
            where oid in (
                to_regprocedure(
                    'public._admit_hotmart_purchase_approved_base(text,jsonb)'
                ),
                to_regprocedure(
                    'public._admit_hotmart_cart_abandonment_base(text,jsonb)'
                )
            )
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
            having count(*) = 2
        )::int,
        1,
        'owner_only_hotmart_admission_bases_catalog_first_search_path'
    union all
    select
        '20260820000300',
        '20260820000300_hotmart_confirmed_abandonment.sql',
        exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.correlate_hotmart_purchase_intent(uuid)'
            )
              and position('confirmed_abandonment' in definition) > 0
              and position('abandonment_candidate' in definition) = 0
        )::int
        + exists(
            select 1 from pg_constraint constraint_row
            where constraint_row.conrelid = 'public.purchase_intents'::regclass
              and constraint_row.contype = 'c'
              and position(
                  'current_classification' in
                  pg_get_constraintdef(constraint_row.oid)
              ) > 0
              and position(
                  'confirmed_abandonment' in
                  pg_get_constraintdef(constraint_row.oid)
              ) > 0
              and position(
                  'abandonment_candidate' in
                  pg_get_constraintdef(constraint_row.oid)
              ) = 0
        )::int,
        2,
        'authoritative_confirmed_abandonment_classification'
    union all
    select
        '20260820000400',
        '20260820000400_hotmart_intent_correlation_contract.sql',
        (
            not has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.admit_hotmart_purchase_approved(text,jsonb)'
                ),
                'execute'
            )
            and not has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.admit_hotmart_cart_abandonment(text,jsonb)'
                ),
                'execute'
            )
        )::int
        + (
            has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.admit_and_correlate_hotmart_purchase_approved(text,jsonb,text,text)'
                ),
                'execute'
            )
            and not has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.admit_and_correlate_hotmart_cart_abandonment(text,jsonb,text,text)'
                ),
                'execute'
            )
            and has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.admit_johanna_hotmart_cart_abandonment(text,jsonb,text,text)'
                ),
                'execute'
            )
        )::int,
        2,
        'legacy_hotmart_shims_revoked_scope_fixed_wrappers_preserved'
    union all
    select
        '20260821000100',
        '20260821000100_hotmart_abandonment_timer.sql',
        (to_regclass('public.hotmart_abandonment_timer_policy_bindings') is not null)::int
        + (to_regclass('public.hotmart_abandonment_timer_policy_binding_events') is not null)::int
        + (to_regclass('public.hotmart_abandonment_reevaluations') is not null)::int
        + (to_regclass('public.hotmart_abandonment_reevaluation_events') is not null)::int
        + exists(
            select 1 from triggers
            where tgname = 'hotmart_abandonment_reevaluation_events_append_only'
        )::int
        + exists(
            select 1 from functions
            where oid in (
                to_regprocedure(
                    'public.schedule_hotmart_abandonment_reevaluation(uuid)'
                ),
                to_regprocedure(
                    'public.list_due_hotmart_abandonment_reevaluations(timestamp with time zone,integer)'
                ),
                to_regprocedure(
                    'public.reevaluate_hotmart_abandonment_timer(uuid,timestamp with time zone)'
                )
            )
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
            having count(*) = 3
        )::int
        + (
            has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.list_due_hotmart_abandonment_reevaluations(timestamp with time zone,integer)'
                ),
                'execute'
            )
            and has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.reevaluate_hotmart_abandonment_timer(uuid,timestamp with time zone)'
                ),
                'execute'
            )
            and not has_function_privilege(
                'anon',
                to_regprocedure(
                    'public.list_due_hotmart_abandonment_reevaluations(timestamp with time zone,integer)'
                ),
                'execute'
            )
            and not has_function_privilege(
                'authenticated',
                to_regprocedure(
                    'public.reevaluate_hotmart_abandonment_timer(uuid,timestamp with time zone)'
                ),
                'execute'
            )
        )::int,
        7,
        'versioned_producer_delay_snapshot_and_db_only_reevaluation'
    union all
    select
        '20260821000200',
        '20260821000200_lead_whatsapp_consent_authorization.sql',
        exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.admit_observed_lead_precheckout(text,jsonb,jsonb)'
            )
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
              and position('1.1.0' in definition) > 0
              and position(
                  'johanna-precheckout-whatsapp-disclosure-v1' in definition
              ) > 0
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.correlate_hotmart_purchase_intent(uuid)'
            )
              and position(
                  'set current_classification = ''confirmed_abandonment'', updated_at = clock_timestamp()'
                  in regexp_replace(definition, '[[:space:]]+', ' ', 'g')
              ) > 0
        )::int
        + coalesce((
            select (
                has_function_privilege('service_role', oid, 'execute')
                and not has_function_privilege('anon', oid, 'execute')
                and not has_function_privilege('authenticated', oid, 'execute')
            )::int
            from functions
            where oid = to_regprocedure(
                'public.admit_observed_lead_precheckout(text,jsonb,jsonb)'
            )
        ), 0),
        3,
        'versioned_landing_consent_preserved_for_internal_reevaluation'
    union all
    select
        '20260823000100',
        '20260823000100_inbound_durable_handoff.sql',
        exists(
            select 1 from functions
            -- La firma vigente la fija 20260924000100, que agrego el motivo
            -- fino: el inventario describe el esquema resultante del stack
            -- completo, no el de cada migracion aislada.
            where oid = to_regprocedure(
                'public.request_inbound_human_handoff(uuid,text,text,text,integer,timestamp with time zone,text)'
            )
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
        )::int
        + exists(
            select 1 from triggers
            where tgname = 'human_handoff_requests_bind_commercial_case'
        )::int
        + exists(
            select 1 from indexes
            where indexname =
                'human_handoff_requests_one_live_per_commercial_case_idx'
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.claim_human_handoff_projection_effects(text,integer,integer,timestamp with time zone)'
            )
              and position('inbound_commercial_case_admissions' in definition) > 0
        )::int,
        4,
        'commercial_case_root_inbound_handoff_and_projection'
    union all
    select
        '20260824000100',
        '20260824000100_operator_correlation_review_read.sql',
        (
            select count(*)::int
            from functions
            where oid in (
                to_regprocedure(
                    'public.list_operator_unresolved_correlations(text,text,integer,uuid)'
                ),
                to_regprocedure(
                    'public.get_operator_unresolved_correlation(text,text,uuid)'
                )
            )
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
        )
        + (
            has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.list_operator_unresolved_correlations(text,text,integer,uuid)'
                ),
                'execute'
            )
            and has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.get_operator_unresolved_correlation(text,text,uuid)'
                ),
                'execute'
            )
            and not has_function_privilege(
                'anon',
                to_regprocedure(
                    'public.list_operator_unresolved_correlations(text,text,integer,uuid)'
                ),
                'execute'
            )
            and not has_function_privilege(
                'authenticated',
                to_regprocedure(
                    'public.get_operator_unresolved_correlation(text,text,uuid)'
                ),
                'execute'
            )
        )::int
        + (
            not has_table_privilege(
                'service_role', 'public.purchase_intents', 'select'
            )
            and not has_table_privilege(
                'service_role',
                'public.hotmart_purchase_intent_correlations',
                'select'
            )
        )::int,
        4,
        'scoped_masked_operator_read_without_direct_table_access'
    union all
    select
        '20260824000200',
        '20260824000200_operator_correlation_manual_resolution.sql',
        (to_regclass('public.operator_correlation_resolution_commands') is not null)::int
        + (to_regclass('public.operator_correlation_resolutions') is not null)::int
        + (
            select count(*)::int
            from functions
            where oid in (
                to_regprocedure(
                    'public.prepare_operator_correlation_resolution(text,text,text,uuid,text,uuid,text,uuid)'
                ),
                to_regprocedure(
                    'public.confirm_operator_correlation_resolution(text,text,text,uuid,text,uuid)'
                )
            )
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
        )
        + (
            has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.prepare_operator_correlation_resolution(text,text,text,uuid,text,uuid,text,uuid)'
                ),
                'execute'
            )
            and has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.confirm_operator_correlation_resolution(text,text,text,uuid,text,uuid)'
                ),
                'execute'
            )
            and not has_function_privilege(
                'anon',
                to_regprocedure(
                    'public.prepare_operator_correlation_resolution(text,text,text,uuid,text,uuid,text,uuid)'
                ),
                'execute'
            )
            and not has_function_privilege(
                'authenticated',
                to_regprocedure(
                    'public.confirm_operator_correlation_resolution(text,text,text,uuid,text,uuid)'
                ),
                'execute'
            )
        )::int
        + (
            not has_table_privilege(
                'service_role',
                'public.operator_correlation_resolution_commands',
                'select,insert,update,delete'
            )
            and not has_table_privilege(
                'service_role',
                'public.operator_correlation_resolutions',
                'select,insert,update,delete'
            )
        )::int
        + coalesce((
            select (
                not command_guard.prosecdef
                and array_to_string(command_guard.proconfig, ',') =
                    'search_path=pg_catalog, public, pg_temp'
                and not has_function_privilege(
                    'anon', command_guard.oid, 'execute'
                )
                and not has_function_privilege(
                    'authenticated', command_guard.oid, 'execute'
                )
                and not has_function_privilege(
                    'service_role', command_guard.oid, 'execute'
                )
                and exists (
                    select 1
                    from triggers
                    where tgname =
                        'validate_operator_correlation_command_before_insert'
                )
            )::int
            from functions command_guard
            where command_guard.oid = to_regprocedure(
                'public.validate_operator_correlation_resolution_command_insert()'
            )
        ), 0),
        7,
        'supervised_manual_resolution_overlay_without_direct_table_access'
    union all
    select
        '20260825000100',
        '20260825000100_proactive_lead_identity_bootstrap.sql',
        (to_regclass('public.proactive_lead_bootstrap_targets') is not null)::int
        + (to_regclass('public.proactive_lead_identity_bootstrap_commands') is not null)::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.bootstrap_proactive_lead_identity(text,uuid,text,integer,bigint,text,text)'
            )
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
        )::int
        + coalesce((
            select (
                has_function_privilege('service_role', oid, 'execute')
                and not has_function_privilege('anon', oid, 'execute')
                and not has_function_privilege('authenticated', oid, 'execute')
            )::int
            from functions
            where oid = to_regprocedure(
                'public.bootstrap_proactive_lead_identity(text,uuid,text,integer,bigint,text,text)'
            )
        ), 0),
        4,
        'effect_free_proactive_identity_bootstrap'
    union all
    select
        '20260825000200',
        '20260825000200_johanna_abandonment_one_shot.sql',
        (to_regclass('public.johanna_abandonment_one_shot_commands') is not null)::int
        + (
            select (count(*) = 2)::int
            from functions
            where oid in (
                to_regprocedure(
                    'public.begin_johanna_abandonment_one_shot(text,uuid,text,bigint,bigint,text,integer,bigint)'
                ),
                to_regprocedure(
                    'public.finish_johanna_abandonment_one_shot(uuid,text,bigint,bigint,text)'
                )
            )
        )
        + (
            select (count(*) = 2)::int
            from functions
            where oid in (
                to_regprocedure(
                    'public.begin_johanna_abandonment_one_shot(text,uuid,text,bigint,bigint,text,integer,bigint)'
                ),
                to_regprocedure(
                    'public.finish_johanna_abandonment_one_shot(uuid,text,bigint,bigint,text)'
                )
            )
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
        )
        + (
            has_function_privilege(
                'service_role',
                'public.begin_johanna_abandonment_one_shot(text,uuid,text,bigint,bigint,text,integer,bigint)',
                'execute'
            )
            and has_function_privilege(
                'service_role',
                'public.finish_johanna_abandonment_one_shot(uuid,text,bigint,bigint,text)',
                'execute'
            )
            and not has_function_privilege(
                'anon',
                'public.begin_johanna_abandonment_one_shot(text,uuid,text,bigint,bigint,text,integer,bigint)',
                'execute'
            )
            and not has_function_privilege(
                'authenticated',
                'public.finish_johanna_abandonment_one_shot(uuid,text,bigint,bigint,text)',
                'execute'
            )
        )::int
        + (
            not has_table_privilege(
                'service_role',
                'public.johanna_abandonment_one_shot_commands',
                'select'
            )
            and not has_table_privilege(
                'anon',
                'public.johanna_abandonment_one_shot_commands',
                'select'
            )
            and not has_table_privilege(
                'authenticated',
                'public.johanna_abandonment_one_shot_commands',
                'select'
            )
        )::int,
        5,
        'johanna_v1_1_single_budget_template_command_closed_acl'
    union all
    select
        '20260825000300',
        '20260825000300_reconcile_johanna_abandonment_one_shot.sql',
        (to_regprocedure(
            'public.reconcile_johanna_abandonment_one_shot(text,bigint,bigint)'
        ) is not null)::int
        + coalesce((
            select (
                prosecdef
                and array_to_string(proconfig, ',') =
                    'search_path=pg_catalog, public, pg_temp'
            )::int
            from functions
            where oid = to_regprocedure(
                'public.reconcile_johanna_abandonment_one_shot(text,bigint,bigint)'
            )
        ), 0)
        + (
            has_function_privilege(
                'service_role',
                'public.reconcile_johanna_abandonment_one_shot(text,bigint,bigint)',
                'execute'
            )
            and not has_function_privilege(
                'anon',
                'public.reconcile_johanna_abandonment_one_shot(text,bigint,bigint)',
                'execute'
            )
            and not has_function_privilege(
                'authenticated',
                'public.reconcile_johanna_abandonment_one_shot(text,bigint,bigint)',
                'execute'
            )
        )::int,
        3,
        'reconcile_observed_one_shot_without_resend'
    union all
    select
        '20260825000400',
        '20260825000400_johanna_waba_single_touch_policy.sql',
        exists (
            select 1
            from public.followup_policy_versions
            where policy_key = 'johanna-abandonment-single-touch-e2e'
              and version = 2
              and status = 'published'
              and purpose = 'cart_recovery'
              and max_automatic_messages = 1
              and steps =
                  '[{"step_key":"first_contact","mode":"approved_template"}]'::jsonb
        )::int
        + exists (
            select 1
            from public.pilot_scope_versions
            where scope_key = 'johanna-abandonment-template-e2e'
              and version = 2
              and status = 'published'
              and policy_key = 'johanna-abandonment-single-touch-e2e'
              and policy_version = 2
              and channel_provider = 'waba'
              and chatwoot_account_id = 1
              and chatwoot_inbox_id = 9
              and source_event_type = 'PURCHASE_OUT_OF_SHOPPING_CART'
              and external_product_id = '8104005'
              and offer_code = 'bxjge6zq'
              and max_cohort_contacts = 1
              and max_outbound_request_starts_total = 1
              and max_outbound_request_starts_per_day = 1
        )::int
        + exists (
            select 1
            from public.pilot_runtime_controls
            where scope_key = 'johanna-abandonment-template-e2e'
              and scope_version = 2
              and runtime_state = 'inactive'
              and generation = 1
        )::int
        + (to_regprocedure(
            'public.begin_johanna_abandonment_hotmart_auto(text,uuid,uuid,text,bigint,bigint,text,integer,bigint)'
        ) is not null)::int
        + coalesce((
            select (
                prosecdef
                and proconfig @> array[
                    'search_path=pg_catalog, public, pg_temp'
                ]
            )::int
            from functions
            where oid = to_regprocedure(
                'public.begin_johanna_abandonment_hotmart_auto(text,uuid,uuid,text,bigint,bigint,text,integer,bigint)'
            )
        ), 0)
        + (
            has_function_privilege(
                'service_role',
                'public.begin_johanna_abandonment_hotmart_auto(text,uuid,uuid,text,bigint,bigint,text,integer,bigint)',
                'execute'
            )
            and not has_function_privilege(
                'anon',
                'public.begin_johanna_abandonment_hotmart_auto(text,uuid,uuid,text,bigint,bigint,text,integer,bigint)',
                'execute'
            )
            and not has_function_privilege(
                'authenticated',
                'public.begin_johanna_abandonment_hotmart_auto(text,uuid,uuid,text,bigint,bigint,text,integer,bigint)',
                'execute'
            )
        )::int,
        6,
        'johanna_waba_policy_scope_runtime_and_hotmart_auto_v2'
    union all
    select
        '20260825000500',
        '20260825000500_johanna_mvp_full_activation.sql',
        (to_regclass('public.johanna_payment_failure_cases') is not null)::int
        + (to_regprocedure(
            'public.admit_johanna_payment_failure(text,jsonb,text,text)'
        ) is not null)::int
        + coalesce((
            select (
                prosecdef
                and proconfig @> array[
                    'search_path=pg_catalog, public, pg_temp'
                ]
            )::int
            from functions
            where oid = to_regprocedure(
                'public.admit_johanna_payment_failure(text,jsonb,text,text)'
            )
        ), 0)
        + (
            has_function_privilege(
                'service_role',
                'public.admit_johanna_payment_failure(text,jsonb,text,text)',
                'execute'
            )
            and not has_function_privilege(
                'anon',
                'public.admit_johanna_payment_failure(text,jsonb,text,text)',
                'execute'
            )
            and not has_function_privilege(
                'authenticated',
                'public.admit_johanna_payment_failure(text,jsonb,text,text)',
                'execute'
            )
        )::int
        + (
            pg_get_function_result(to_regprocedure(
                'public.claim_human_handoff_projection_effects(text,integer,integer,timestamp with time zone)'
            )) like '%external_user_id text%'
        )::int,
        5,
        'payment_failure_review_and_scoped_handoff_identity'
    union all
    select
        '20260826000100',
        '20260826000100_johanna_dynamic_recipients.sql',
        (to_regprocedure(
            'public.begin_johanna_abandonment_hotmart_auto_v2(text,uuid,uuid,bigint,bigint,text,integer,bigint)'
        ) is not null)::int
        + coalesce((
            select (
                prosecdef
                and proconfig @> array[
                    'search_path=pg_catalog, public, pg_temp'
                ]
                and position('intent.normalized_phone' in definition) > 0
            )::int
            from functions
            where oid = to_regprocedure(
                'public.begin_johanna_abandonment_hotmart_auto_v2(text,uuid,uuid,bigint,bigint,text,integer,bigint)'
            )
        ), 0)
        + (
            has_function_privilege(
                'service_role',
                'public.begin_johanna_abandonment_hotmart_auto_v2(text,uuid,uuid,bigint,bigint,text,integer,bigint)',
                'execute'
            )
            and not has_function_privilege(
                'anon',
                'public.begin_johanna_abandonment_hotmart_auto_v2(text,uuid,uuid,bigint,bigint,text,integer,bigint)',
                'execute'
            )
            and not has_function_privilege(
                'authenticated',
                'public.begin_johanna_abandonment_hotmart_auto_v2(text,uuid,uuid,bigint,bigint,text,integer,bigint)',
                'execute'
            )
        )::int,
        3,
        'durable_dynamic_johanna_recipient'
    union all
    select
        '20260826000200',
        '20260826000200_inbound_paused_replay_guard.sql',
        (to_regprocedure(
            'public.admit_inbound_commercial_case_v2(text,integer,bigint,text)'
        ) is not null)::int
        + coalesce((
            select (
                prosecdef
                and proconfig @> array[
                    'search_path=pg_catalog, public, pg_temp'
                ]
                and position('outcome := ''blocked''' in definition) > 0
                and position('not v_conversation.human_takeover' in definition) > 0
            )::int
            from functions
            where oid = to_regprocedure(
                'public.admit_inbound_commercial_case_v2(text,integer,bigint,text)'
            )
        ), 0)
        + (
            has_function_privilege(
                'service_role',
                'public.admit_inbound_commercial_case_v2(text,integer,bigint,text)',
                'execute'
            )
            and not has_function_privilege(
                'anon',
                'public.admit_inbound_commercial_case_v2(text,integer,bigint,text)',
                'execute'
            )
            and not has_function_privilege(
                'authenticated',
                'public.admit_inbound_commercial_case_v2(text,integer,bigint,text)',
                'execute'
            )
        )::int
        + (
            not has_function_privilege(
                'service_role',
                'public.admit_inbound_commercial_case_base(text,integer,bigint,text)',
                'execute'
            )
        )::int,
        4,
        'inbound_replay_revalidates_durable_stop'
    union all
    select
        '20260827000100',
        '20260827000100_hotmart_canceled_any_reason.sql',
        exists(
            select 1
            from information_schema.columns
            where table_schema = 'public'
              and table_name = 'johanna_payment_failure_cases'
              and column_name = 'refusal_reason'
              and is_nullable = 'YES'
        )::int
        + coalesce((
            select (
                prosecdef
                and proconfig @> array[
                    'search_path=pg_catalog, public, pg_temp'
                ]
                and position(
                    'purchase,status}'' is distinct from ''CANCELED'''
                    in definition
                ) > 0
                and position('NO_FUNDS' in definition) = 0
            )::int
            from functions
            where oid = to_regprocedure(
                'public.admit_johanna_payment_failure(text,jsonb,text,text)'
            )
        ), 0)
        + coalesce((
            select (
                prosecdef
                and proconfig @> array[
                    'search_path=pg_catalog, public, pg_temp'
                ]
                and position(
                    'failure_case.purchase_status <> ''CANCELED'''
                    in definition
                ) > 0
                and position('failure_case.refusal_reason <>' in definition) = 0
            )::int
            from functions
            where oid = to_regprocedure(
                'public.begin_johanna_payment_failure_hotmart_auto(text,uuid,bigint,bigint)'
            )
        ), 0)
        + (
            has_function_privilege(
                'service_role',
                'public.admit_johanna_payment_failure(text,jsonb,text,text)',
                'execute'
            )
            and not has_function_privilege(
                'anon',
                'public.admit_johanna_payment_failure(text,jsonb,text,text)',
                'execute'
            )
            and not has_function_privilege(
                'authenticated',
                'public.admit_johanna_payment_failure(text,jsonb,text,text)',
                'execute'
            )
        )::int,
        4,
        'hotmart_canceled_status_with_optional_refusal_reason'
    union all
    select
        '20260827000200',
        '20260827000200_chatwoot_invalid_contact_retry.sql',
        exists(
            select 1
            from information_schema.columns
            where table_schema = 'public'
              and table_name = 'johanna_abandonment_one_shot_commands'
              and column_name = 'invalid_contact_retry_count'
              and is_nullable = 'NO'
        )::int
        + coalesce((
            select (
                prosecdef
                and proconfig @> array[
                    'search_path=pg_catalog, public, pg_temp'
                ]
                and position('invalid_contact_id' in definition) > 0
                and position('invalid_contact_retry_count <> 0' in definition) > 0
                and position('''retry_started''::text' in definition) > 0
            )::int
            from functions
            where oid = to_regprocedure(
                'public.prepare_johanna_payment_failure_invalid_contact_retry(text,uuid,bigint,bigint)'
            )
        ), 0)
        + (
            has_function_privilege(
                'service_role',
                'public.prepare_johanna_payment_failure_invalid_contact_retry(text,uuid,bigint,bigint)',
                'execute'
            )
            and not has_function_privilege(
                'anon',
                'public.prepare_johanna_payment_failure_invalid_contact_retry(text,uuid,bigint,bigint)',
                'execute'
            )
            and not has_function_privilege(
                'authenticated',
                'public.prepare_johanna_payment_failure_invalid_contact_retry(text,uuid,bigint,bigint)',
                'execute'
            )
        )::int,
        3,
        'single_bounded_invalid_contact_retry'
    union all
    select
        '20260828000100',
        '20260828000100_operator_correlation_product_casefold.sql',
        coalesce((
            select (
                count(*) = 4
                and sum(
                    (
                        length(definition)
                        - length(replace(
                            definition,
                            'lower(intent.product_ref) = lower(',
                            ''
                        ))
                    ) / length('lower(intent.product_ref) = lower(')
                ) = 6
            )::int
            from functions
            where oid in (
                to_regprocedure(
                    'public.validate_operator_correlation_resolution_command_insert()'
                ),
                to_regprocedure(
                    'public.prepare_operator_correlation_resolution(text,text,text,uuid,text,uuid,text,uuid)'
                ),
                to_regprocedure(
                    'public.confirm_operator_correlation_resolution(text,text,text,uuid,text,uuid)'
                ),
                to_regprocedure(
                    'public.list_operator_unresolved_correlations(text,text,integer,uuid)'
                )
            )
        ), 0)
        + (
            exists(
                select 1 from functions
                where oid = to_regprocedure(
                    'public.validate_operator_correlation_resolution_command_insert()'
                )
                  and not prosecdef
                  and proconfig @> array[
                      'search_path=pg_catalog, public, pg_temp'
                  ]
            )
            and (
                select count(*) = 3
                from functions
                where oid in (
                    to_regprocedure(
                        'public.prepare_operator_correlation_resolution(text,text,text,uuid,text,uuid,text,uuid)'
                    ),
                    to_regprocedure(
                        'public.confirm_operator_correlation_resolution(text,text,text,uuid,text,uuid)'
                    ),
                    to_regprocedure(
                        'public.list_operator_unresolved_correlations(text,text,integer,uuid)'
                    )
                )
                  and prosecdef
                  and proconfig @> array[
                      'search_path=pg_catalog, public, pg_temp'
                  ]
            )
        )::int,
        2,
        'operator_correlation_product_scope_casefolded'
    union all
    select
        '20260829000100',
        '20260829000100_johanna_operator_resolution_one_shot.sql',
        (
            exists(
                select 1 from functions
                where oid = to_regprocedure(
                    'public.begin_johanna_abandonment_hotmart_auto(text,uuid,uuid,text,bigint,bigint,text,integer,bigint)'
                )
                  and prosecdef
                  and proconfig @> array[
                      'search_path=pg_catalog, public, pg_temp'
                  ]
            )
        )::int
        + coalesce((
            select (
                (
                    length(definition)
                    - length(replace(
                        definition,
                        'operator_resolution_authorized',
                        ''
                    ))
                ) / length('operator_resolution_authorized') = 5
                and position(
                    'resolution.resolution_outcome = ''linked_candidate'''
                    in definition
                ) > 0
                and position(
                    'correlation.reason_code = ''email_phone_conflict'''
                    in definition
                ) > 0
                and position(
                    'intent.current_classification = ''identity_conflict'''
                    in definition
                ) > 0
                and position(
                    'not intent.whatsapp_contact_authorized'
                    in definition
                ) > 0
                and position(
                    'from public.contact_opt_out_events stop'
                    in definition
                ) > 0
            )::int
            from functions
            where oid = to_regprocedure(
                'public.begin_johanna_abandonment_hotmart_auto(text,uuid,uuid,text,bigint,bigint,text,integer,bigint)'
            )
        ), 0),
        2,
        'operator_resolution_authorizes_exact_one_shot_candidate'
    union all
    select
        '20260829000200',
        '20260829000200_precheckout_delayed_first_touch_timer.sql',
        (
            exists(
                select 1 from functions
                where oid = to_regprocedure(
                    'public.schedule_precheckout_first_touch_reevaluation(uuid,uuid)'
                )
                  and prosecdef
                  and proconfig @> array[
                      'search_path=pg_catalog, public, pg_temp'
                  ]
                  and position(
                      'precheckout_first_touch_enabled'
                      in definition
                  ) > 0
                  and position(
                      'v_delay_seconds <> 3600'
                      in definition
                  ) > 0
            )
        )::int
        + (
            exists(
                select 1
                from pg_attribute attribute
                where attribute.attrelid =
                    'public.hotmart_abandonment_reevaluations'::regclass
                  and attribute.attname = 'source_kind'
                  and not attribute.attisdropped
            )
            and exists(
                select 1
                from pg_attribute attribute
                where attribute.attrelid =
                    'public.hotmart_abandonment_reevaluations'::regclass
                  and attribute.attname = 'source_submission_id'
                  and not attribute.attisdropped
            )
        )::int
        + (
            exists(
                select 1 from functions
                where oid = to_regprocedure(
                    'public.admit_observed_lead_precheckout(text,jsonb,jsonb)'
                )
                  and position(
                      'schedule_precheckout_first_touch_reevaluation'
                      in definition
                  ) > 0
            )
            and exists(
                select 1 from functions
                where oid = to_regprocedure(
                    'public.list_due_hotmart_abandonment_reevaluations(timestamptz,integer)'
                )
                  and position(
                      'reevaluation.source_kind = ''hotmart_event'''
                      in definition
                  ) > 0
            )
        )::int,
        3,
        'precheckout_delayed_timer_durable_default_off'
    union all
    select
        '20260829000300',
        '20260829000300_precheckout_delayed_one_shot_reservation.sql',
        (
            exists(
                select 1 from functions
                where oid = to_regprocedure(
                    'public._reevaluate_precheckout_delayed_first_touch(uuid,timestamptz)'
                )
                  and prosecdef
                  and proconfig @> array[
                      'search_path=pg_catalog, public, pg_temp'
                  ]
                  and position(
                      'insert into public.johanna_abandonment_one_shot_commands'
                      in definition
                  ) > 0
                  and position(
                      'johanna-abandonment-template-e2e-v2'
                      in definition
                  ) > 0
                  and position(
                      'johanna-recovery-budget:'
                      in definition
                  ) > 0
            )
        )::int
        + (
            exists(
                select 1
                from pg_attribute attribute
                where attribute.attrelid =
                    'public.johanna_abandonment_one_shot_commands'::regclass
                  and attribute.attname = 'source_reevaluation_id'
                  and not attribute.attisdropped
            )
        )::int
        + (
            exists(
                select 1 from functions
                where oid = to_regprocedure(
                    'public.reevaluate_hotmart_abandonment_timer(uuid,timestamptz)'
                )
                  and position(
                      '_reevaluate_precheckout_delayed_first_touch'
                      in definition
                  ) > 0
            )
        )::int
        + (
            exists(
                select 1
                from pg_indexes index_row
                where index_row.schemaname = 'public'
                  and index_row.indexname =
                      'johanna_abandonment_one_shot_commands_target_phone_idx'
                  and index_row.indexdef like '%UNIQUE%target_phone%'
            )
        )::int,
        4,
        'precheckout_delayed_reserves_shared_one_shot_budget'
    union all
    select
        '20260829000400',
        '20260829000400_precheckout_delayed_worker_sender.sql',
        (
            exists(
                select 1 from functions
                where oid = to_regprocedure(
                    'public.list_due_hotmart_abandonment_reevaluations_v2(timestamptz,integer,boolean)'
                )
                  and prosecdef
                  and proconfig @> array[
                      'search_path=pg_catalog, public, pg_temp'
                  ]
                  and position('p_include_precheckout' in definition) > 0
                  and position('precheckout_intent' in definition) > 0
            )
        )::int
        + (
            exists(
                select 1 from functions
                where oid = to_regprocedure(
                    'public.get_precheckout_delayed_one_shot_command(uuid)'
                )
                  and prosecdef
                  and proconfig @> array[
                      'search_path=pg_catalog, public, pg_temp'
                  ]
                  and position('source_reevaluation_id' in definition) > 0
                  and position('intent_submission.purchase_intent_id' in definition) > 0
                  and position('submitted_at' in definition) > 0
                  and position('send_authorized' in definition) > 0
                  and position('cancelled_purchased' in definition) > 0
                  and position(
                      'johanna_interes_precheckout_01' in definition
                  ) > 0
            )
        )::int
        + (
            not has_function_privilege(
                'public',
                'public.list_due_hotmart_abandonment_reevaluations_v2(timestamptz,integer,boolean)',
                'EXECUTE'
            )
            and not has_function_privilege(
                'public',
                'public.get_precheckout_delayed_one_shot_command(uuid)',
                'EXECUTE'
            )
        )::int,
        3,
        'precheckout_delayed_worker_sender_default_off'
    union all
    select
        '20260829000500',
        '20260829000500_precheckout_production_readiness.sql',
        (
            exists(
                select 1 from functions
                where oid = to_regprocedure(
                    'public.get_precheckout_delayed_first_touch_readiness()'
                )
                  and prosecdef
                  and proconfig @> array[
                      'search_path=pg_catalog, public, pg_temp'
                  ]
                  and position('migration_tracking_incomplete' in definition) > 0
                  and position('precheckout_first_touch_ready' in definition) > 0
            )
        )::int
        + (
            exists(
                select 1 from public.pilot_scope_versions scope
                where scope.scope_key =
                        'johanna-precheckout-delayed-first-touch'
                  and scope.version = 1
                  and scope.status = 'published'
                  and scope.max_cohort_contacts = 1
                  and scope.max_outbound_request_starts_total = 1
                  and scope.max_outbound_request_starts_per_day = 1
            )
        )::int
        + (
            exists(
                select 1 from public.pilot_runtime_controls runtime
                where runtime.scope_key =
                        'johanna-precheckout-delayed-first-touch'
                  and runtime.scope_version = 1
                  and runtime.runtime_state = 'inactive'
                  and runtime.generation = 0
            )
        )::int
        + (
            exists(
                select 1
                from public.hotmart_abandonment_timer_policy_bindings binding
                join public.followup_policy_versions policy
                  on policy.policy_key = binding.policy_key
                 and policy.version = binding.policy_version
                where binding.tenant_ref = 'lancemos'
                  and binding.funnel_ref = 'psicologajohanna'
                  and lower(binding.product_ref) = lower('F106691755G')
                  and binding.offer_ref = 'bxjge6zq'
                  and binding.enabled
                  and (
                      not binding.precheckout_first_touch_enabled
                      or (
                          to_regclass(
                              'public.johanna_precheckout_landing_offers'
                          ) is not null
                          and binding.precheckout_first_touch_enabled
                      )
                  )
                  and binding.policy_key =
                        'johanna-precheckout-delayed-first-touch-timer'
                  and binding.policy_version = 1
                  and policy.status = 'published'
                  and policy.grace_period = interval '60 minutes'
            )
        )::int
        + (
            exists(
                select 1 from public.followup_policy_versions policy
                where policy.policy_key =
                        'johanna-precheckout-delayed-first-touch-timer'
                  and policy.version = 1
                  and policy.status = 'published'
                  and policy.grace_period = interval '60 minutes'
            )
        )::int
        + (
            not has_function_privilege(
                'public',
                'public.get_precheckout_delayed_first_touch_readiness()',
                'EXECUTE'
            )
            and has_function_privilege(
                'service_role',
                'public.get_precheckout_delayed_first_touch_readiness()',
                'EXECUTE'
            )
        )::int,
        6,
        'precheckout_production_readiness_default_off'
    union all
    select
        '20260831000100',
        '20260831000100_johanna_funnel_dashboard_read.sql',
        (
            exists(
                select 1 from functions
                where oid = to_regprocedure(
                    'public.read_johanna_funnel_dashboard_v1(timestamptz,integer)'
                )
                  and prosecdef
                  and provolatile = 's'
                  and proconfig @> array[
                      'search_path=pg_catalog, public, pg_temp'
                  ]
            )
        )::int
        + (
            not has_function_privilege(
                'anon',
                'public.read_johanna_funnel_dashboard_v1(timestamptz,integer)',
                'EXECUTE'
            )
            and not has_function_privilege(
                'authenticated',
                'public.read_johanna_funnel_dashboard_v1(timestamptz,integer)',
                'EXECUTE'
            )
            and not has_function_privilege(
                'public',
                'public.read_johanna_funnel_dashboard_v1(timestamptz,integer)',
                'EXECUTE'
            )
        )::int,
        2,
        'sanitary_dashboard_projection'
    union all
    select
        '20260831000200',
        '20260831000200_disable_johanna_funnel_dashboard_read.sql',
        (
            not has_function_privilege(
                'service_role',
                'public.read_johanna_funnel_dashboard_v1(timestamptz,integer)',
                'EXECUTE'
            )
            and not has_function_privilege(
                'anon',
                'public.read_johanna_funnel_dashboard_v1(timestamptz,integer)',
                'EXECUTE'
            )
            and not has_function_privilege(
                'authenticated',
                'public.read_johanna_funnel_dashboard_v1(timestamptz,integer)',
                'EXECUTE'
            )
            and not has_function_privilege(
                'public',
                'public.read_johanna_funnel_dashboard_v1(timestamptz,integer)',
                'EXECUTE'
            )
        )::int,
        1,
        'dashboard_projection_contained'
    union all
    select
        '20260831000300',
        '20260831000300_johanna_six_landing_precheckout.sql',
        (to_regclass('public.johanna_precheckout_landing_offers') is not null)::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                    'public.is_johanna_precheckout_pair(text,text)'
                )
              and prosecdef
              and provolatile = 's'
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
              and not has_function_privilege('public', oid, 'execute')
              and not has_function_privilege('anon', oid, 'execute')
              and not has_function_privilege('authenticated', oid, 'execute')
              and not has_function_privilege('service_role', oid, 'execute')
        )::int
        + (
            exists(
                select 1 from functions
                where oid = to_regprocedure(
                        'public.published_johanna_precheckout_pair_is_immutable()'
                    )
                  and not prosecdef
                  and proconfig @> array['search_path=pg_catalog, public, pg_temp']
                  and not has_function_privilege('service_role', oid, 'execute')
            )
            and exists(
                select 1 from triggers
                where tgname = 'johanna_precheckout_landing_offers_immutable'
            )
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                    'public.admit_observed_lead_precheckout(text,jsonb,jsonb)'
                )
              and position('is_johanna_precheckout_pair' in definition) > 0
        )::int
        + (
            exists(
                select 1 from functions
                where oid = to_regprocedure(
                        'public.schedule_precheckout_first_touch_reevaluation(uuid,uuid)'
                    )
                  and position('is_johanna_precheckout_pair' in definition) > 0
            )
            and exists(
                select 1 from functions
                where oid = to_regprocedure(
                        'public._reevaluate_precheckout_delayed_first_touch(uuid,timestamptz)'
                    )
                  and position('is_johanna_precheckout_pair' in definition) > 0
            )
            and exists(
                select 1 from functions
                where oid = to_regprocedure(
                        'public.get_precheckout_delayed_one_shot_command(uuid)'
                    )
                  and position('is_johanna_precheckout_pair' in definition) > 0
            )
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                    'public.get_precheckout_delayed_first_touch_readiness()'
                )
              and position(
                    'johanna-precheckout-delayed-first-touch-production'
                    in definition
                  ) > 0
              and position('20260831000300' in definition) > 0
        )::int,
        6,
        'johanna_six_pair_production_authority'
    union all
    select
        '20260901000100',
        '20260901000100_commercial_ally_portability.sql',
        (to_regclass('public.commercial_ally_runtime_bindings') is not null)::int
        + exists(
            select 1 from indexes
            where indexname = 'commercial_ally_runtime_bindings_one_active'
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                    'public.resolve_commercial_ally_runtime_binding(text,text,integer)'
                )
              and not prosecdef
              and proconfig @> array['search_path=""']
        )::int
        + (
            to_regprocedure(
                'public.resolve_commercial_ally_runtime_binding(text,text,integer)'
            ) is not null
            and not has_function_privilege(
                'public',
                to_regprocedure(
                    'public.resolve_commercial_ally_runtime_binding(text,text,integer)'
                ),
                'EXECUTE'
            )
            and has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.resolve_commercial_ally_runtime_binding(text,text,integer)'
                ),
                'EXECUTE'
            )
        )::int
        + (
            to_regclass('public.commercial_ally_runtime_bindings') is not null
            and has_table_privilege(
                'service_role',
                to_regclass('public.commercial_ally_runtime_bindings'),
                'select'
            )
            and not has_table_privilege(
                'service_role',
                to_regclass('public.commercial_ally_runtime_bindings'),
                'insert'
            )
            and not has_table_privilege(
                'service_role',
                to_regclass('public.commercial_ally_runtime_bindings'),
                'update'
            )
            and not has_table_privilege(
                'service_role',
                to_regclass('public.commercial_ally_runtime_bindings'),
                'delete'
            )
            and not has_table_privilege(
                'service_role',
                to_regclass('public.commercial_ally_runtime_bindings'),
                'truncate'
            )
            and not has_table_privilege(
                'service_role',
                to_regclass('public.commercial_ally_runtime_bindings'),
                'references'
            )
            and not has_table_privilege(
                'service_role',
                to_regclass('public.commercial_ally_runtime_bindings'),
                'trigger'
            )
        )::int,
        5,
        'commercial_ally_binding_default_off'
    union all
    select
        '20260901000200',
        '20260901000200_commercial_ally_portable_precheckout.sql',
        exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.admit_portable_observed_lead_precheckout(text,text,integer,text,jsonb,jsonb)'
            )
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.admit_portable_observed_lead_precheckout(text,text,integer,text,jsonb,jsonb)'
            )
              and position('commercial_ally_runtime_bindings' in definition) > 0
              and position('b.status = ''active''' in definition) > 0
              and position('for update' in lower(definition)) > 0
        )::int
        + (
            to_regprocedure(
                'public.admit_portable_observed_lead_precheckout(text,text,integer,text,jsonb,jsonb)'
            ) is not null
            and not exists(
                select 1
                from functions function_row
                cross join lateral aclexplode(coalesce(
                    function_row.proacl,
                    acldefault('f', function_row.proowner)
                )) acl
                where function_row.oid = to_regprocedure(
                    'public.admit_portable_observed_lead_precheckout(text,text,integer,text,jsonb,jsonb)'
                )
                  and acl.grantee = 0
                  and acl.privilege_type = 'EXECUTE'
            )
            and has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.admit_portable_observed_lead_precheckout(text,text,integer,text,jsonb,jsonb)'
                ),
                'EXECUTE'
            )
        )::int,
        3,
        'portable_precheckout_binding_fenced_admission'
    union all
    select
        '20260901000300',
        '20260901000300_commercial_ally_portable_purchase_stop.sql',
        (to_regclass(
            'public.commercial_ally_hotmart_purchase_policies'
        ) is not null)::int
        + (to_regclass(
            'public.portable_hotmart_purchase_correlations'
        ) is not null)::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.admit_portable_hotmart_purchase_approved(text,text,integer,text,jsonb,text,text)'
            )
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
              and position('commercial_ally_runtime_bindings' in definition) > 0
              and position('for update' in lower(definition)) > 0
        )::int
        + (
            to_regprocedure(
                'public.admit_portable_hotmart_purchase_approved(text,text,integer,text,jsonb,text,text)'
            ) is not null
            and not exists(
                select 1
                from functions function_row
                cross join lateral aclexplode(coalesce(
                    function_row.proacl,
                    acldefault('f', function_row.proowner)
                )) acl
                where function_row.oid = to_regprocedure(
                    'public.admit_portable_hotmart_purchase_approved(text,text,integer,text,jsonb,text,text)'
                )
                  and acl.grantee = 0
                  and acl.privilege_type = 'EXECUTE'
            )
            and has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.admit_portable_hotmart_purchase_approved(text,text,integer,text,jsonb,text,text)'
                ),
                'EXECUTE'
            )
        )::int,
        4,
        'portable_purchase_stop_binding_fenced_default_off'
    union all
    select
        '20260901000400',
        '20260901000400_commercial_ally_discount_policies.sql',
        (to_regclass(
            'public.commercial_ally_discount_policy_versions'
        ) is not null)::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.resolve_commercial_ally_discount_policy(text,text,integer,text)'
            )
              and prosecdef
              and proconfig @> array['search_path=""']
              and position('commercial_ally_runtime_bindings' in definition) > 0
              and position('statement_timestamp()' in definition) > 0
        )::int
        + exists(
            select 1
            from pg_trigger
            where tgrelid = to_regclass(
                'public.commercial_ally_discount_policy_versions'
            )
              and tgname = 'commercial_ally_discount_policy_guard'
              and not tgisinternal
        )::int
        + (
            to_regprocedure(
                'public.resolve_commercial_ally_discount_policy(text,text,integer,text)'
            ) is not null
            and not has_function_privilege(
                'public',
                to_regprocedure(
                    'public.resolve_commercial_ally_discount_policy(text,text,integer,text)'
                ),
                'EXECUTE'
            )
            and has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.resolve_commercial_ally_discount_policy(text,text,integer,text)'
                ),
                'EXECUTE'
            )
        )::int,
        4,
        'versioned_discount_policy_default_off'
    union all
    select
        '20260903000100',
        '20260903000100_commercial_ally_portable_recovery.sql',
        (to_regclass(
            'public.commercial_ally_hotmart_event_bindings'
        ) is not null)::int
        + (to_regprocedure(
            'public.admit_portable_hotmart_cart_abandonment(text,text,integer,text,jsonb,text,text)'
        ) is not null)::int
        + exists(
            select 1 from pg_constraint
            where conrelid = to_regclass(
                'public.commercial_ally_hotmart_event_bindings'
            )
              and conname = 'commercial_ally_hotmart_event_bindings_scope_fk'
              and contype = 'f'
              and confrelid = to_regclass(
                  'public.hotmart_purchase_intent_scopes'
              )
              and confdeltype = 'r'
        )::int
        + exists(
            select 1 from pg_trigger
            where tgrelid = to_regclass(
                'public.commercial_ally_hotmart_event_bindings'
            )
              and tgname = 'commercial_ally_hotmart_event_bindings_append_only'
              and not tgisinternal
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.protect_commercial_ally_hotmart_event_binding()'
            )
              and prosecdef
              and not has_function_privilege('public', oid, 'EXECUTE')
              and not has_function_privilege('service_role', oid, 'EXECUTE')
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.admit_portable_hotmart_cart_abandonment(text,text,integer,text,jsonb,text,text)'
            )
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
              and position('commercial_ally_runtime_bindings' in definition) > 0
              and position('hotmart_purchase_intent_scopes' in definition) > 0
              and position('commercial_ally_hotmart_event_bindings' in definition) > 0
              and position('portable_hotmart_cart_replay_binding_mismatch' in definition) > 0
        )::int
        + (
            not has_function_privilege(
                'public',
                to_regprocedure(
                    'public.admit_portable_hotmart_cart_abandonment(text,text,integer,text,jsonb,text,text)'
                ),
                'EXECUTE'
            )
            and has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.admit_portable_hotmart_cart_abandonment(text,text,integer,text,jsonb,text,text)'
                ),
                'EXECUTE'
            )
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.admit_johanna_hotmart_cart_abandonment(text,jsonb,text,text)'
            )
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
              and position('johanna_hotmart_cart_scope_mismatch' in definition) > 0
              and position('8104005' in definition) > 0
              and position('bxjge6zq' in definition) > 0
        )::int
        + (
            has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.admit_johanna_hotmart_cart_abandonment(text,jsonb,text,text)'
                ),
                'EXECUTE'
            )
            and not has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.admit_and_correlate_hotmart_cart_abandonment(text,jsonb,text,text)'
                ),
                'EXECUTE'
            )
        )::int,
        9,
        'portable_cart_recovery_binding_fenced'
    union all
    select
        '20260903000200',
        '20260903000200_commercial_ally_indefinite_discount.sql',
        (
            select count(*)::int
            from information_schema.columns
            where table_schema = 'public'
              and table_name = 'commercial_ally_discount_policy_versions'
              and column_name in (
                  'offer_expiration_mode',
                  'requires_inbound_reply_after_initial_template',
                  'coupon_delivery_mode',
                  'release_requires_exact_trigger_set'
              )
        )
        + exists(
            select 1 from pg_trigger
            where tgrelid = to_regclass(
                'public.commercial_ally_discount_policy_versions'
            )
              and tgname = 'commercial_ally_discount_release_complete'
              and tgdeferrable
              and tginitdeferred
              and not tgisinternal
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.resolve_commercial_ally_discount_policy(text,text,integer,text)'
            )
              and prosecdef
              and position('offer_valid_for_seconds' in definition) > 0
              and position('coupon_delivery_mode' in definition) > 0
        )::int
        + (
            not has_function_privilege(
                'public',
                to_regprocedure(
                    'public.resolve_commercial_ally_discount_policy(text,text,integer,text)'
                ),
                'EXECUTE'
            )
            and has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.resolve_commercial_ally_discount_policy(text,text,integer,text)'
                ),
                'EXECUTE'
            )
        )::int,
        7,
        'indefinite_atomic_discount_release'
    union all
    select
        '20260903000300',
        '20260903000300_commercial_ally_payment_failure_recovery.sql',
        (to_regclass('public.commercial_ally_payment_failure_details') is not null)::int
        + (to_regclass('public.commercial_ally_payment_failure_conflicts') is not null)::int
        + (to_regprocedure(
            'public.admit_portable_hotmart_payment_failure(text,text,integer,text,jsonb,text,text)'
        ) is not null)::int
        + (to_regprocedure(
            'public.plan_portable_payment_failure_recovery(uuid,uuid,text,text,text,text,integer,timestamptz,bigint,bigint,text,text,integer)'
        ) is not null)::int
        + (to_regprocedure(
            'public.mark_portable_payment_failure_request_started(uuid,uuid,text,bigint,timestamptz)'
        ) is not null)::int
        + exists(
            select 1 from pg_constraint
            where conrelid = to_regclass('public.recovery_case_events')
              and conname = 'recovery_case_events_event_role_check'
              and position('payment_failure' in pg_get_constraintdef(oid)) > 0
        )::int
        + (
            not has_function_privilege(
                'public',
                to_regprocedure(
                    'public.admit_portable_hotmart_payment_failure(text,text,integer,text,jsonb,text,text)'
                ),
                'EXECUTE'
            )
            and has_function_privilege(
                'service_role',
                to_regprocedure(
                    'public.admit_portable_hotmart_payment_failure(text,text,integer,text,jsonb,text,text)'
                ),
                'EXECUTE'
            )
        )::int,
        7,
        'portable_payment_failure_recovery_fenced'
    union all
    select
        '20260904000100',
        '20260904000100_att1_payment_failure_single_initial_contact.sql',
        exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.plan_payment_failure_recovery(uuid,uuid,text,text,text,text,integer,timestamptz)'
            )
              and position(
                  'sa.step_key = ''payment_failure_first_contact'''
                  in definition
              ) > 0
              and position('order by sa.created_at asc' in definition) > 0
              and position('for update of fs, sa' in definition) > 0
        )::int,
        1,
        'payment_failure_single_initial_contact_per_case'
    union all
    select
        '20260905000100',
        '20260905000100_commercial_ally_post_inbound_discount.sql',
        (
            (to_regclass(
                'public.commercial_ally_post_inbound_discount_bindings'
            ) is not null)::int
            + exists(
                select 1 from functions
                where oid = to_regprocedure(
                    'public.plan_commercial_ally_post_inbound_discount(text,text,integer,text,integer,bigint,bigint,bigint,bigint,text,timestamptz)'
                )
            )::int
            + exists(
                select 1
                from pg_constraint con
                join pg_class rel on rel.oid = con.conrelid
                join pg_namespace ns on ns.oid = rel.relnamespace
                where ns.nspname = 'public'
                  and rel.relname = 'scheduled_actions'
                  and con.conname = 'scheduled_actions_action_type_check'
                  and position(
                      'inbound_reply_offer' in pg_get_constraintdef(con.oid)
                  ) > 0
            )::int
            + (
                to_regprocedure(
                    'public.plan_commercial_ally_post_inbound_discount(text,text,integer,text,integer,bigint,bigint,bigint,bigint,text,timestamptz)'
                ) is not null
                and has_function_privilege(
                    'service_role',
                    to_regprocedure(
                        'public.plan_commercial_ally_post_inbound_discount(text,text,integer,text,integer,bigint,bigint,bigint,bigint,text,timestamptz)'
                    ),
                    'EXECUTE'
                )
            )::int
        )::int,
        4,
        'commercial_ally_post_inbound_discount_default_off'
    union all
    select
        '20260907000200',
        '20260907000200_johanna_funnel_observability_v1.sql',
        (to_regclass('public.johanna_funnel_events') is not null)::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.admit_johanna_funnel_event_v1(text,text,text,timestamptz,text,text,text,text,text,text,text,text)'
            )
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.read_johanna_funnel_dashboard_v2(integer)'
            )
              and prosecdef
              and provolatile = 's'
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
        )::int
        + exists(
            select 1 from triggers
            where tgname = 'johanna_funnel_events_append_only'
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.admit_johanna_funnel_event_v1(text,text,text,timestamptz,text,text,text,text,text,text,text,text)'
            )
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and has_function_privilege(
                  'service_role',
                  to_regprocedure(
                      'public.read_johanna_funnel_dashboard_v2(integer)'
                  ),
                  'EXECUTE'
              )
              and not coalesce(has_table_privilege(
                  'service_role', to_regclass('public.johanna_funnel_events'), 'SELECT'
              ), false)
              and not coalesce(has_table_privilege(
                  'service_role', to_regclass('public.johanna_funnel_events'), 'INSERT'
              ), false)
              and not coalesce(has_table_privilege(
                  'service_role', to_regclass('public.johanna_funnel_events'), 'UPDATE'
              ), false)
              and not coalesce(has_table_privilege(
                  'service_role', to_regclass('public.johanna_funnel_events'), 'DELETE'
              ), false)
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.read_johanna_funnel_dashboard_v2(integer)'
            )
              and not has_function_privilege(
                  'service_role',
                  'public.read_johanna_funnel_dashboard_v1(timestamptz,integer)',
                  'EXECUTE'
              )
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        6,
        'sanitary_funnel_events_and_dashboard_v2'
    union all
    select
        '20260908000100',
        '20260908000100_slack_correlation_notification_projection.sql',
        (to_regclass('public.slack_correlation_notification_projection') is not null)::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.claim_slack_correlation_notifications(text,text,text,integer,integer,integer)'
            )
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.complete_slack_correlation_notification(uuid,uuid,bigint,uuid)'
            )
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.release_slack_correlation_notification(uuid,uuid,bigint,text)'
            )
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
        )::int
        + coalesce((
            has_function_privilege(
                'service_role',
                to_regprocedure('public.claim_slack_correlation_notifications(text,text,text,integer,integer,integer)'),
                'EXECUTE'
            )
            and has_function_privilege(
                'service_role',
                to_regprocedure('public.complete_slack_correlation_notification(uuid,uuid,bigint,uuid)'),
                'EXECUTE'
            )
            and has_function_privilege(
                'service_role',
                to_regprocedure('public.release_slack_correlation_notification(uuid,uuid,bigint,text)'),
                'EXECUTE'
            )
        ), false)::int
        + (
            to_regclass('public.slack_correlation_notification_projection') is not null
            and not coalesce(has_table_privilege(
                'service_role',
                to_regclass('public.slack_correlation_notification_projection'),
                'SELECT'
            ), false)
            and not coalesce(has_table_privilege(
                'service_role',
                to_regclass('public.slack_correlation_notification_projection'),
                'INSERT'
            ), false)
            and not coalesce(has_table_privilege(
                'service_role',
                to_regclass('public.slack_correlation_notification_projection'),
                'UPDATE'
            ), false)
            and not coalesce(has_table_privilege(
                'service_role',
                to_regclass('public.slack_correlation_notification_projection'),
                'DELETE'
            ), false)
        )::int,
        6,
        'scoped_durable_slack_correlation_projection'
    union all
    select
        '20260910000100',
        '20260910000100_daily_feedback_production_v1.sql',
        (to_regclass('public.daily_feedback_batches') is not null)::int
        + (to_regclass('public.daily_feedback_items') is not null)::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.claim_daily_feedback_collection_v1(uuid,text,text,text,text,timestamptz,boolean,integer)'
            )
              and prosecdef
              and proconfig @> array['search_path=""']
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.record_daily_feedback_decision_v1(uuid,text,text,uuid,uuid,text,text)'
            )
              and prosecdef
              and proconfig @> array['search_path=""']
        )::int
        + (
            select count(*) = 13
            from functions
            where oid in (
                to_regprocedure('public.configure_daily_feedback_scope_v2(uuid,text,text,text,text,text,jsonb,text,bigint,bigint,bigint,text,time,integer,text,text,text,boolean)'),
                to_regprocedure('public.claim_daily_feedback_collection_v1(uuid,text,text,text,text,timestamptz,boolean,integer)'),
                to_regprocedure('public.commit_daily_feedback_batch_v1(uuid,text,text,uuid,bigint,text,text,jsonb)'),
                to_regprocedure('public.fail_daily_feedback_collection_v1(uuid,text,text,uuid,bigint,text,integer)'),
                to_regprocedure('public.claim_daily_feedback_notification_v1(uuid,text,text,text,text,timestamptz,integer)'),
                to_regprocedure('public.mark_daily_feedback_notification_started_v1(uuid,text,text,uuid,bigint)'),
                to_regprocedure('public.complete_daily_feedback_notification_v1(uuid,text,text,uuid,bigint)'),
                to_regprocedure('public.retry_daily_feedback_notification_v1(uuid,text,text,uuid,bigint,text,integer)'),
                to_regprocedure('public.begin_daily_feedback_oidc_v1(text,uuid,text,timestamptz)'),
                to_regprocedure('public.complete_daily_feedback_oidc_v1(text,text,text,text,text,text,timestamptz)'),
                to_regprocedure('public.get_daily_feedback_review_page_v1(text,uuid)'),
                to_regprocedure('public.record_daily_feedback_decision_v1(uuid,text,text,uuid,uuid,text,text)'),
                to_regprocedure('public.purge_expired_daily_feedback_v2(timestamptz,text,text,text,integer)')
            )
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        + (
            to_regclass('public.daily_feedback_batches') is not null
            and not coalesce(has_table_privilege(
                'service_role', to_regclass('public.daily_feedback_batches'), 'SELECT'
            ), false)
            and not coalesce(has_table_privilege(
                'service_role', to_regclass('public.daily_feedback_batches'), 'INSERT'
            ), false)
            and not coalesce(has_table_privilege(
                'service_role', to_regclass('public.daily_feedback_batches'), 'UPDATE'
            ), false)
            and not coalesce(has_table_privilege(
                'service_role', to_regclass('public.daily_feedback_batches'), 'DELETE'
            ), false)
        )::int,
        6,
        'daily_feedback_durable_rpc_only_authority'
    union all
    select
        '20260911000100',
        '20260911000100_daily_feedback_notification_fencing_v1.sql',
        exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.claim_daily_feedback_notification_v1(uuid,text,text,text,text,timestamptz,integer)'
            )
              and position(
                  '''retention_expires_at'',v_batch.retention_expires_at'
                  in definition
              ) > 0
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.retry_daily_feedback_notification_v1(uuid,text,text,uuid,bigint,text,integer)'
            )
              and position(
                  'notification_lease_expires_at>clock_timestamp()'
                  in definition
              ) > 0
              and position('invalid_notification_retry' in definition) > 0
              and position('p_retry_seconds is null' in definition) > 0
              and position('p_retry_seconds not between 1 and 900' in definition) > 0
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.complete_daily_feedback_oidc_v1(text,text,text,text,text,text,timestamptz)'
            )
              and position(
                  'p_session_expires_at>v_batch.retention_expires_at'
                  in definition
              ) > 0
        )::int,
        3,
        'daily_feedback_notification_envelope_lease_and_oidc_retention_fencing'
    union all
    select
        '20260911000200',
        '20260911000200_daily_feedback_multi_reviewer_ownership_v1.sql',
        coalesce((
            select (
                relation.relrowsecurity
                and not has_table_privilege('anon',relation.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                and not has_table_privilege('authenticated',relation.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                and not has_table_privilege('service_role',relation.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
            )::int
            from pg_class relation
            join pg_namespace namespace on namespace.oid=relation.relnamespace
            where namespace.nspname='public'
              and relation.relname='daily_feedback_batch_reviewer_bindings'
        ),0)
        + exists(
            select 1 from information_schema.columns
            where table_schema='public' and table_name='daily_feedback_schedules'
              and column_name='reviewer_set_hash' and is_nullable='NO'
        )::int
        + exists(
            select 1 from functions
            where oid=to_regprocedure(
                'public.configure_daily_feedback_scope_v2(uuid,text,text,text,text,text,jsonb,text,bigint,bigint,bigint,text,time,integer,text,text,text,boolean)'
            )
              and prosecdef and proconfig @> array['search_path=""']
              and has_function_privilege('service_role',oid,'EXECUTE')
              and position('reviewer_set_must_have_four' in definition)>0
              and position('all_reviewers_must_be_deletion_accountable' in definition)>0
        )::int
        + exists(
            select 1 from functions
            where oid=to_regprocedure(
                'public.claim_daily_feedback_collection_v1(uuid,text,text,text,text,timestamptz,boolean,integer)'
            )
              and position('(s.enabled or p_force)' in definition)>0
              and position('and 4 = (' in definition)>0
        )::int
        + exists(
            select 1 from functions
            where oid=to_regprocedure(
                'public.commit_daily_feedback_batch_v1(uuid,text,text,uuid,bigint,text,text,jsonb)'
            )
              and position('insert into public.daily_feedback_batch_reviewer_bindings' in definition)>0
              and position('oidc_issuer,oidc_subject,slack_team_id,slack_user_id' in definition)>0
        )::int
        + exists(
            select 1 from functions
            where oid=to_regprocedure(
                'public.complete_daily_feedback_oidc_v1(text,text,text,text,text,text,timestamptz)'
            )
              and position('join public.daily_feedback_batch_reviewer_bindings' in definition)>0
              and position('p_session_expires_at>v_batch.retention_expires_at' in definition)>0
              and position('reviewer_set_incomplete' in definition)>0
              and position('brb.oidc_subject=rb.oidc_subject' in definition)>0
              and position('brb.slack_user_id=p_slack_user_id' in definition)>0
        )::int
        + exists(
            select 1 from functions
            where oid=to_regprocedure('public.get_daily_feedback_review_page_v1(text,uuid)')
              and position('join public.daily_feedback_batch_reviewer_bindings' in definition)>0
              and position('reviewer_set_incomplete' in definition)>0
        )::int
        + exists(
            select 1 from functions
            where oid=to_regprocedure(
                'public.claim_daily_feedback_notification_v1(uuid,text,text,text,text,timestamptz,integer)'
            )
              and position('notification_state in (''pending'',''retry'',''claimed'')' in definition)>0
              and position('daily_feedback_batch_reviewer_bindings' in definition)>0
        )::int
        + exists(
            select 1 from functions
            where oid=to_regprocedure('public.get_daily_feedback_readiness_v1(text,text,timestamptz)')
              and position('notification_state=''delivery_unknown''' in definition)>0
              and has_function_privilege('service_role',oid,'EXECUTE')
        )::int
        + exists(
            select 1 from functions
            where oid=to_regprocedure(
                'public.purge_expired_daily_feedback_v2(timestamptz,text,text,text,integer)'
            )
              and position('accountable_reviewer_refs' in definition)>0
              and position('accountable_reviewers' in definition)>0
              and position('purge_actor_ref' in definition)>0
              and position('p_limit is null' in definition)>0
              and position('v_authoritative_now:=clock_timestamp()' in definition)>0
              and position('retention_expires_at<=v_authoritative_now' in definition)>0
              and has_function_privilege('service_role',oid,'EXECUTE')
        )::int
        + exists(
            select 1 from triggers
            where tgname='daily_feedback_purge_tombstones_immutable'
              and position('daily_feedback_tombstone_immutable_guard' in definition)>0
        )::int
        + (
            not has_function_privilege('anon',to_regprocedure(
                'public.configure_daily_feedback_scope_v1(uuid,text,text,text,text,text,text,text,text,bigint,bigint,bigint,text,time,integer,text,text,text,boolean)'
            ),'EXECUTE')
            and not has_function_privilege('authenticated',to_regprocedure(
                'public.configure_daily_feedback_scope_v1(uuid,text,text,text,text,text,text,text,text,bigint,bigint,bigint,text,time,integer,text,text,text,boolean)'
            ),'EXECUTE')
            and not has_function_privilege('service_role',to_regprocedure(
                'public.configure_daily_feedback_scope_v1(uuid,text,text,text,text,text,text,text,text,bigint,bigint,bigint,text,time,integer,text,text,text,boolean)'
            ),'EXECUTE')
        )::int,
        12,
        'daily_feedback_batch_scoped_multi_reviewer_and_deletion_accountability'
    union all
    select
        '20260911000400',
        '20260911000400_payment_link_attribution.sql',
        (to_regclass('public.payment_link_bindings') is not null)::int
        + (to_regclass('public.payment_link_send_commands') is not null)::int
        + (
            select count(*) = 3
            from functions
            where oid in (
                to_regprocedure('public.get_chatwoot_payment_link_candidate(uuid,text,bigint,bigint,bigint,integer,timestamptz)'),
                to_regprocedure('public.prepare_chatwoot_payment_link_send(uuid,text,bigint,bigint,bigint,text,integer,uuid,uuid,text,text,text,text,text,timestamptz)'),
                to_regprocedure('public.finalize_chatwoot_payment_link_send(uuid,text,bigint,text,timestamptz)')
            )
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        + exists(
            select 1 from triggers
            where tgname = 'payment_link_bindings_immutable'
        )::int
        + exists(
            select 1 from triggers
            where tgname = 'payment_link_send_commands_immutable'
        )::int,
        5,
        'payment_link_exact_binding_rpc_only_authority'
    union all
    select
        '20260912000100',
        '20260912000100_operator_correlation_private_identity.sql',
        exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.get_operator_unresolved_correlation(text,text,uuid)'
            )
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.get_operator_unresolved_correlation(text,text,uuid)'
            )
              and position('''normalized_email'', identity.normalized_email' in definition) > 0
              and position('''normalized_phone'', identity.normalized_phone' in definition) > 0
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.get_operator_unresolved_correlation(text,text,uuid)'
            )
              and position('intent.tenant_ref = scope.tenant_ref' in definition) > 0
              and position('intent.funnel_ref = scope.funnel_ref' in definition) > 0
              and position(
                  'lower(intent.product_ref) = lower(scope.purchase_intent_product_ref)'
                  in definition
              ) > 0
              and position('intent.offer_ref = scope.offer_ref' in definition) > 0
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.get_operator_unresolved_correlation(text,text,uuid)'
            )
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        4,
        'operator_correlation_exact_private_identity_service_role_only'
    union all
    select
        '20260913000100',
        '20260913000100_johanna_one_shot_operator_disposition.sql',
        (to_regclass('public.johanna_one_shot_operator_dispositions') is not null)::int
        + exists(
            select 1 from triggers
            where tgname = 'protect_johanna_one_shot_operator_disposition'
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.resolve_johanna_one_shot_unverifiable_contact_deleted(uuid,text)'
            )
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
              and position('johanna_one_shot_operator_disposition_ineligible' in definition) > 0
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.protect_johanna_abandonment_one_shot_command()'
            )
              and position('johanna_abandonment_one_shot_disposed_immutable' in definition) > 0
              and position('johanna_one_shot_operator_dispositions' in definition) > 0
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.get_precheckout_delayed_first_touch_readiness()'
            )
              and position('johanna_one_shot_operator_dispositions' in definition) > 0
              and position('disposition.command_id = command.id' in definition) > 0
        )::int,
        5,
        'append_only_operator_disposition_preserves_ambiguous_delivery_truth'
    union all
    select
        '20260913000200',
        '20260913000200_slack_correlation_event_context.sql',
        exists(
            select 1
            from pg_attribute
            where attrelid = to_regclass('public.slack_correlation_notification_projection')
              and attname = 'notification_contract_version'
              and not attisdropped
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.claim_slack_correlation_notifications(text,text,text,integer,integer,integer)'
            )
              and position('notification_contract_version' in definition) > 0
              and position('projection.notification_contract_version, 1' in definition) > 0
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.claim_slack_correlation_notifications_v2(text,text,text,integer,integer,integer)'
            )
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.claim_slack_correlation_notifications_v2(text,text,text,integer,integer,integer)'
            )
              and position('event.event_type' in definition) > 0
              and position('projection.source_event_id' in definition) > 0
        )::int
        + exists(
            select 1 from functions
            where oid = to_regprocedure(
                'public.claim_slack_correlation_notifications_v2(text,text,text,integer,integer,integer)'
            )
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        5,
        'slack_correlation_event_context_service_role_only'
    union all
    select
        '20260914000100',
        '20260914000100_johanna_checkout_issuance_v2.sql',
        (to_regclass('public.checkout_offer_catalog') is not null)::int
        + (to_regclass('public.checkout_link_issuances') is not null)::int
        + (
            select count(*) = 5
            from functions
            where oid in (
                to_regprocedure('public.reserve_chatwoot_checkout_issuance_v2(uuid,text,bigint,bigint,bigint,text,text,timestamptz)'),
                to_regprocedure('public.authorize_chatwoot_checkout_issuance_v2(uuid,text,bigint,bigint,bigint,text,timestamptz)'),
                to_regprocedure('public.finalize_chatwoot_checkout_issuance_v2(uuid,text,bigint,text,timestamptz)'),
                to_regprocedure('public.correlate_hotmart_checkout_issuance_v2(uuid,text,timestamptz)'),
                to_regprocedure('public.admit_and_correlate_hotmart_checkout_issuance_v2(text,jsonb,text,timestamptz)')
            )
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
              and case
                    when oid = to_regprocedure(
                        'public.correlate_hotmart_checkout_issuance_v2(uuid,text,timestamptz)'
                    ) then not has_function_privilege('service_role', oid, 'EXECUTE')
                    else has_function_privilege('service_role', oid, 'EXECUTE')
                  end
        )::int
        + exists(
            select 1 from triggers
            where tgname = 'checkout_offer_catalog_immutable'
        )::int
        + exists(
            select 1 from triggers
            where tgname = 'checkout_link_issuance_immutable'
        )::int,
        5,
        'johanna_durable_checkout_issuance_opaque_sck_service_role_only'
    union all
    select
        '20260916000100',
        '20260916000100_operator_correlation_ai_preresolution.sql',
        (to_regclass('public.operator_correlation_preresolutions') is not null)::int
        + exists(
            select 1 from triggers
            where tgname = 'slack_correlation_preresolution_gate'
        )::int
        + (
            select count(*) = 5
            from functions
            where oid in (
                to_regprocedure('public.claim_operator_correlation_preresolutions(text,text,text,integer,integer)'),
                to_regprocedure('public.get_operator_correlation_preresolution_evidence(text,text,uuid,uuid,bigint)'),
                to_regprocedure('public.complete_operator_correlation_preresolution(uuid,uuid,bigint,text,uuid,jsonb,text,text)'),
                to_regprocedure('public.release_operator_correlation_preresolution(uuid,uuid,bigint,text)'),
                to_regprocedure('public.claim_slack_correlation_notifications_v3(text,text,text,integer,integer,integer)')
            )
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        3,
        'slack_correlation_ai_preresolution_service_role_only'
    union all
    select
        '20260917000100',
        '20260917000100_operator_correlation_abstention_reason.sql',
        exists(
            select 1
            from pg_catalog.pg_attribute
            where attrelid = to_regclass('public.operator_correlation_preresolutions')
              and attname = 'decision_reason_code'
              and not attisdropped
        )::int
        + (to_regprocedure('public.complete_operator_correlation_preresolution(uuid,uuid,bigint,text,uuid,jsonb,text,text,text)') is not null)::int
        + (to_regprocedure('public.complete_operator_correlation_preresolution(uuid,uuid,bigint,text,uuid,jsonb,text,text)') is not null)::int
        + exists(
            select 1
            from pg_catalog.pg_constraint
            where conrelid = to_regclass('public.operator_correlation_preresolutions')
              and conname = 'operator_correlation_preresolutions_decision_reason_check'
              and position(
                    'decision_reason_code is not null'
                    in lower(pg_get_constraintdef(oid))
                  ) > 0
              and position(
                    'legacy_unclassified'
                    in lower(pg_get_constraintdef(oid))
                  ) > 0
        )::int,
        4,
        'slack_correlation_abstention_reason_service_role_only'
    union all
    select
        '20260918000100',
        '20260918000100_operator_correlation_prepared_at.sql',
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure(
                    'public.prepare_operator_correlation_resolution(text,text,text,uuid,text,uuid,text,uuid)'
                  )
              and position('v_prepared_at := clock_timestamp()' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure(
                    'public.prepare_operator_correlation_resolution(text,text,text,uuid,text,uuid,text,uuid)'
                  )
              and position(
                    'v_prepared_at + interval ''10 minutes'''
                    in definition
                  ) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure(
                    'public.prepare_operator_correlation_resolution(text,text,text,uuid,text,uuid,text,uuid)'
                  )
              and position(
                    'clock_timestamp() + interval ''10 minutes'''
                    in definition
                  ) = 0
        )::int,
        3,
        'operator_correlation_prepared_at_single_clock'
    union all
    select
        '20260922000100',
        '20260922000100_johanna_checkout_offer_by_lead_intent_v1.sql',
        exists(
            select 1
            from pg_catalog.pg_attribute
            where attrelid = to_regclass('public.checkout_link_issuances')
              and attname = 'offer_resolution'
              and not attisdropped
        )::int
        + exists(
            select 1
            from pg_catalog.pg_attribute
            where attrelid = to_regclass('public.checkout_link_issuances')
              and attname = 'lead_offer_code'
              and not attisdropped
        )::int
        + exists(
            select 1
            from pg_catalog.pg_constraint
            where conrelid = to_regclass('public.checkout_link_issuances')
              and conname = 'checkout_link_issuances_offer_resolution_check'
              and position('lead_intent' in lower(pg_get_constraintdef(oid))) > 0
              and position(
                    'default_offer_not_in_catalog'
                    in lower(pg_get_constraintdef(oid))
                  ) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.reserve_chatwoot_checkout_issuance_v2(uuid,text,bigint,bigint,bigint,text,text,timestamptz)')
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
              and position('v_lead_intent' in definition) > 0
              and position('default_offer_not_in_catalog' in definition) > 0
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.protect_checkout_link_issuance()')
              and position(
                    'old.offer_resolution is distinct from new.offer_resolution'
                    in definition
                  ) > 0
              and position(
                    'old.lead_offer_code is distinct from new.lead_offer_code'
                    in definition
                  ) > 0
        )::int,
        5,
        'johanna_checkout_offer_by_lead_intent_service_role_only'
    union all
    select
        '20260922000200',
        '20260922000200_johanna_checkout_link_full_attribution_v1.sql',
        exists(
            select 1
            from pg_catalog.pg_attribute
            where attrelid = to_regclass('public.checkout_link_issuances')
              and attname = 'attribution_resolution'
              and not attisdropped
        )::int
        + exists(
            select 1
            from pg_catalog.pg_attribute
            where attrelid = to_regclass('public.checkout_link_issuances')
              and attname = 'dropped_unsafe_fields'
              and not attisdropped
        )::int
        + exists(
            select 1
            from pg_catalog.pg_constraint
            where conrelid = to_regclass('public.checkout_link_issuances')
              and conname = 'checkout_link_issuances_url_shape'
              and position('fbclid' in lower(pg_get_constraintdef(oid))) > 0
        )::int
        + exists(
            select 1
            from pg_catalog.pg_constraint
            where conrelid = to_regclass('public.checkout_link_issuances')
              and conname = 'checkout_link_issuances_sck_value_shape'
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.reserve_chatwoot_checkout_issuance_v2(uuid,text,bigint,bigint,bigint,text,text,timestamptz)')
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
              and position('v_lead_fbclid' in definition) > 0
              and position('v_attribution_resolution' in definition) > 0
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.protect_checkout_link_issuance()')
              and position(
                    'old.attribution_resolution is distinct from new.attribution_resolution'
                    in definition
                  ) > 0
              and position(
                    'old.dropped_unsafe_fields is distinct from new.dropped_unsafe_fields'
                    in definition
                  ) > 0
        )::int,
        6,
        'johanna_checkout_link_full_attribution_service_role_only'
    union all
    select
        '20260923000100',
        '20260923000100_resume_paused_conversation_v1.sql',
        (to_regclass('public.conversation_resume_events') is not null)::int
        + exists(
            select 1 from indexes
            where indexname = 'conversation_resume_events_command_key_idx'
              and position('unique' in lower(indexdef)) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.resume_paused_conversation(bigint,text,text,integer,integer,timestamptz)')
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
              and position('blocked_contact' in definition) > 0
              and position('blocked_pending_handoff' in definition) > 0
              and position('blocked_resume_limit' in definition) > 0
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.protect_inbound_commercial_case()')
              and position('old.status = ''paused''' in definition) > 0
              and position('new.status = ''active''' in definition) > 0
        )::int,
        4,
        'resume_paused_conversation_service_role_only'
    union all
    select
        '20260923000200',
        '20260923000200_conversation_reactivation_v1.sql',
        (to_regclass('public.conversation_reactivation_events') is not null)::int
        + exists(
            select 1 from indexes
            where indexname = 'conversation_reactivation_events_command_key_idx'
              and position('unique' in lower(indexdef)) > 0
              and position('failed' in lower(indexdef)) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.claim_conversation_reactivation(bigint,text,text,text,text,bigint,integer,integer,integer,timestamptz)')
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
              and position('blocked_contact' in definition) > 0
              and position('blocked_reactivation_limit' in definition) > 0
              and position('outside_service_window' in definition) > 0
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.settle_conversation_reactivation(text,text,bigint,text,timestamptz)')
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        4,
        'conversation_reactivation_service_role_only'
    union all
    select
        '20260924000100',
        '20260924000100_inbound_handoff_detail_reason_v1.sql',
        (
            select count(*) = 1 from pg_attribute
            where attrelid = to_regclass('public.human_handoff_requests')
              and attname = 'detail_reason_code'
              and not attisdropped
        )::int
        + exists(
            select 1 from pg_constraint
            where conname = 'human_handoff_requests_detail_reason_code_check'
              and conrelid = to_regclass('public.human_handoff_requests')
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.request_inbound_human_handoff(uuid,text,text,text,integer,timestamptz,text)')
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
              and position('detail_reason_code' in definition) > 0
              and position('inbound_handoff_reason_sentence' in definition) > 0
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.inbound_handoff_reason_sentence(text)')
              and provolatile = 'i'
              and position('payment_link_purchase_already_approved' in definition) > 0
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        4,
        'inbound_handoff_detail_reason_no_execute'
    union all
    select
        '20260924000200',
        '20260924000200_inbound_handoff_agent_reason_sentences_v1.sql',
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.inbound_handoff_reason_sentence(text)')
              and provolatile = 'i'
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.inbound_handoff_reason_sentence(text)')
              and position('explicit_human_request' in definition) > 0
              and position('commercial_exception' in definition) > 0
              and position('policy_requires_human' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.inbound_handoff_reason_sentence(text)')
              and position('direct_medication_guidance' in definition) > 0
              and position('payment_link_purchase_already_approved' in definition) > 0
        )::int,
        3,
        'inbound_handoff_agent_reason_sentences'
    union all
    select
        '20260925000100',
        '20260925000100_sck_alphabet_accepts_tilde_v1.sql',
        exists(
            select 1
            from pg_catalog.pg_constraint
            where conrelid = to_regclass('public.checkout_link_issuances')
              and conname = 'checkout_link_issuances_url_shape'
              and position('[A-Za-z0-9._%~-]+%7C' in pg_get_constraintdef(oid)) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.reserve_chatwoot_checkout_issuance_v2(uuid,text,bigint,bigint,bigint,text,text,timestamptz)')
              and prosecdef
              and position('v_original_sck ~ ''^[A-Za-z0-9._|~-]+$''' in definition) > 0
              and position('v_original_sck ~ ''^[A-Za-z0-9._|-]+$''' in definition) = 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.correlate_hotmart_checkout_issuance_v2(uuid,text,timestamptz)')
              and prosecdef
              and position('([A-Za-z0-9._|~-]+[|])?hermes[|]v1[|]' in definition) > 0
              and position('([A-Za-z0-9._|-]+[|])?hermes[|]v1[|]' in definition) = 0
        )::int,
        3,
        'sck_alphabet_accepts_tilde_reader'
    union all
    select
        '20260925000200',
        '20260925000200_slack_handoff_notification_projection_v1.sql',
        exists(
            select 1
            from pg_catalog.pg_constraint
            where conrelid = to_regclass('public.slack_handoff_notification_projection')
              and conname = 'slack_handoff_notification_projection_pkey'
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.claim_slack_handoff_notifications(text,integer,integer)')
              and prosecdef
              and position('slack_handoff_notification_projection_pkey' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.release_slack_handoff_notification(uuid,uuid,bigint,text)')
              and prosecdef
              and position('connector_admission_unknown' in definition) > 0
        )::int,
        3,
        'slack_handoff_notification_projection'
    union all
    select
        '20260927000100',
        '20260927000100_daily_feedback_review_context_v2.sql',
        (
            select count(*) = 1 from pg_attribute
            where attrelid = to_regclass('public.daily_feedback_items')
              and attname = 'context'
              and not attisdropped
        )::int
        + exists(
            select 1 from pg_constraint
            where conname = 'daily_feedback_items_context_valid'
              and conrelid = to_regclass('public.daily_feedback_items')
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.daily_feedback_messages_valid(jsonb)')
              and position('''team''' in definition) > 0
              and position('''system''' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_daily_feedback_conversation_context_v1(text,text,bigint,bigint,bigint[])')
              and prosecdef
              and proconfig @> array['search_path=""']
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_daily_feedback_review_page_v1(text,uuid)')
              and position('''context'',v_item.context' in definition) > 0
        )::int,
        5,
        'daily_feedback_identified_review_context'
    union all
    select
        '20260927000200',
        '20260927000200_sck_length_accepts_255_v1.sql',
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.reserve_chatwoot_checkout_issuance_v2(uuid,text,bigint,bigint,bigint,text,text,timestamptz)')
              and prosecdef
              and position('length(v_original_sck) <= 255' in definition) > 0
              and position('length(v_original_sck) <= 200' in definition) = 0
        )::int,
        1,
        'sck_length_accepts_255_reader'
    union all
    select
        '20260927000300',
        '20260927000300_handoff_attendance_v1.sql',
        (
            select count(*) = 1
            from pg_attribute
            where attrelid = to_regclass('public.human_handoff_requests')
              and attname = 'attended_at' and attnum > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.mark_human_handoff_attended(bigint,timestamptz,timestamptz)')
              and prosecdef
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.claim_conversation_reactivation(bigint,text,text,text,text,bigint,integer,integer,integer,timestamptz)')
              and position('blocked_pending_handoff' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.resume_paused_conversation(bigint,text,text,integer,integer,timestamptz)')
              and position('request.attended_at is null' in definition) > 0
        )::int,
        4,
        'handoff_attendance_gates_automation'
    union all
    select
        '20260928000100',
        '20260928000100_agent_prompt_provenance_v1.sql',
        (
            select count(*) = 1
            from pg_class
            where oid = to_regclass('public.agent_prompt_releases')
        )::int
        + (
            select count(*) = 1
            from pg_class
            where oid = to_regclass('public.agent_turn_provenance')
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.register_agent_prompt_release_v1(text,text,text,text,jsonb,timestamptz,text,timestamptz,text)')
              and prosecdef
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.record_agent_turn_provenance_v1(text,text,bigint,text,timestamptz,text,text,text,text,text,text,jsonb)')
              and prosecdef
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.agent_turn_release_confidence_v1(text,text,integer,timestamptz)')
              and position('misattributed' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.daily_feedback_item_context_valid(jsonb)')
              and position('agent_release' in definition) > 0
        )::int,
        6,
        'agent_prompt_provenance_per_turn'
    union all
    select
        '20260928000200',
        '20260928000200_commercial_ally_additional_offers.sql',
        (
            select count(*) = 1
            from pg_attribute
            where attrelid = to_regclass('public.commercial_ally_runtime_bindings')
              and attname = 'additional_offer_codes'
              and not attisdropped
        )::int
        + (
            select count(*) = 1
            from pg_constraint
            where conname = 'commercial_ally_runtime_bindings_additional_offer_codes_shape'
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_hotmart_cart_abandonment(text,text,integer,text,jsonb,text,text)')
              and position('additional_offer_codes' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_hotmart_payment_failure(text,text,integer,text,jsonb,text,text)')
              and position('additional_offer_codes' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_hotmart_purchase_approved(text,text,integer,text,jsonb,text,text)')
              and position('v_binding.offer_code' in definition) = 0
        )::int,
        5,
        'commercial_ally_additional_offers'
    union all
    select
        '20260928000300',
        '20260928000300_lead_first_name_inferences.sql',
        (
            select count(*) = 1
            from pg_class
            where oid = to_regclass('public.lead_first_name_inferences')
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.record_lead_first_name_inference_v1(text,text,text,text,text)')
              and prosecdef
              and position('lead_first_name_inferences_pkey' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_lead_first_name_inference_v1(text)')
              and prosecdef
        )::int,
        3,
        'lead_first_name_inferences'
    union all
    select
        '20260928000400',
        '20260928000400_conversation_followup_discount_v1.sql',
        (
            select count(*) = 1
            from pg_class
            where oid = to_regclass('public.conversation_followup_events')
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.claim_conversation_followup_v1(bigint,bigint,bigint,text,text,text,text,text,text,text,bigint,bigint,integer,text,timestamptz)')
              and prosecdef
              and position('reserve_chatwoot_checkout_issuance_v2' in definition) > 0
              and position('attended_at is null' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.settle_conversation_followup_v1(text,text,bigint,text,timestamptz)')
              and prosecdef
        )::int,
        3,
        'conversation_followup_discount'
    union all
    select
        '20260929000100',
        '20260929000100_pilot_scope_additional_offers.sql',
        (
            select count(*) = 1
            from pg_attribute
            where attrelid = to_regclass('public.pilot_scope_versions')
              and attname = 'additional_offer_codes'
              and not attisdropped
        )::int
        + (
            select count(*) = 1
            from pg_constraint
            where conname = 'pilot_scope_versions_additional_offer_codes_shape'
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.evaluate_lancemos_pilot_scope(text,integer,text,bigint,bigint,text,text,text,text,text,text,uuid)')
              and prosecdef
              and position('all(v_scope.additional_offer_codes)' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.authorize_lancemos_pilot_request_start(text,integer,text,bigint,bigint,text,text,text,text,text,text,uuid,uuid,uuid,timestamptz)')
              and prosecdef
              and position('all(v_scope.additional_offer_codes)' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.plan_portable_payment_failure_recovery(uuid,uuid,text,text,text,text,integer,timestamptz,bigint,bigint,text,text,integer)')
              and prosecdef
              and position('all(v_runtime_binding.additional_offer_codes)' in definition) > 0
        )::int,
        5,
        'pilot_scope_additional_offers'
    union all
    select
        '20260929000200',
        '20260929000200_pilot_scope_additional_source_events.sql',
        (
            select count(*) = 1
            from pg_attribute
            where attrelid = to_regclass('public.pilot_scope_versions')
              and attname = 'additional_source_event_types'
              and not attisdropped
        )::int
        + (
            select count(*) = 1
            from pg_constraint
            where conname = 'pilot_scope_versions_additional_source_event_types_shape'
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.evaluate_lancemos_pilot_scope(text,integer,text,bigint,bigint,text,text,text,text,text,text,uuid)')
              and prosecdef
              and position('all(v_scope.additional_source_event_types)' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.authorize_lancemos_pilot_request_start(text,integer,text,bigint,bigint,text,text,text,text,text,text,uuid,uuid,uuid,timestamptz)')
              and prosecdef
              and position('all(v_scope.additional_source_event_types)' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_lancemos_pilot_runtime_status(text,integer,text,text,text)')
              and prosecdef
              and position('all(v_scope.additional_source_event_types)' in definition) > 0
        )::int,
        5,
        'pilot_scope_additional_source_events'
    union all
    select
        '20260930000100',
        '20260930000100_payment_failure_consented_intent_authorization.sql',
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._portable_consented_intent_reason(uuid,uuid,text)')
              and not prosecdef
              and provolatile = 's'
              and position('consented_intent_submission_missing' in definition) > 0
        )::int
        + coalesce(
            not has_function_privilege(
                'service_role',
                to_regprocedure('public._portable_consented_intent_reason(uuid,uuid,text)'),
                'EXECUTE'
            ),
            false
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.plan_portable_payment_failure_recovery(uuid,uuid,text,text,text,text,integer,timestamptz,bigint,bigint,text,text,integer)')
              and prosecdef
              and position('_portable_consented_intent_reason' in definition) > 0
              and position('precheckout_whatsapp_consent' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.plan_portable_payment_failure_recovery(uuid,uuid,text,text,text,text,integer,timestamptz,bigint,bigint,text,text,integer)')
              and position('point.source in (''hotmart'', ''system'')' in definition) > 0
        )::int,
        4,
        'payment_failure_consented_intent_authorization'
    union all
    select
        '20260930000200',
        '20260930000200_portable_precheckout_offer_landings.sql',
        (
            select count(*) = 1
            from pg_attribute
            where attrelid = to_regclass('public.commercial_ally_runtime_bindings')
              and attname = 'additional_offer_landings'
              and atttypid = 'jsonb'::regtype
              and attnotnull
              and not attisdropped
        )::int
        + (
            select count(*) = 1
            from pg_constraint
            where conrelid = to_regclass('public.commercial_ally_runtime_bindings')
              and conname = 'commercial_ally_runtime_bindings_offer_landings_shape'
              and position('commercial_ally_offer_landings_are_valid' in pg_get_constraintdef(oid)) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.commercial_ally_offer_landings_are_valid(jsonb,text[],text,text)')
              and not prosecdef
              and provolatile = 'i'
        )::int
        + coalesce(
            not has_function_privilege(
                'service_role',
                to_regprocedure('public.commercial_ally_offer_landings_are_valid(jsonb,text[],text,text)'),
                'EXECUTE'
            ),
            false
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_observed_lead_precheckout(text,text,integer,text,jsonb,jsonb)')
              and prosecdef
              and position('v_binding.additional_offer_landings' in definition) > 0
              and position('is distinct from v_offer_site' in definition) > 0
              and position('pi.offer_ref = v_offer_code' in definition) > 0
        )::int,
        5,
        'portable_precheckout_offer_landings'
    union all
    select
        '20260930000300',
        '20260930000300_pilot_scope_audience_mode.sql',
        (
            select count(*) = 1
            from pg_attribute
            where attrelid = to_regclass('public.pilot_scope_versions')
              and attname = 'audience_mode'
              and atttypid = 'text'::regtype
              and attnotnull
              and not attisdropped
        )::int
        + (
            select count(*) = 1
            from pg_constraint
            where conrelid = to_regclass('public.pilot_scope_versions')
              and conname = 'pilot_scope_versions_audience_mode_check'
        )::int
        + (
            select count(*) = 3
            from pg_attribute
            where attrelid = to_regclass('public.pilot_recovery_case_bindings')
              and attname in (
                  'audience_mode',
                  'audience_purchase_intent_id',
                  'audience_precheckout_submission_id'
              )
              and not attisdropped
        )::int
        + (
            select count(*) = 1
            from pg_constraint
            where conrelid = to_regclass('public.pilot_recovery_case_bindings')
              and conname = 'pilot_recovery_case_bindings_audience_shape'
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._lancemos_pilot_audience_intent(text,integer,uuid,text,uuid,text)')
              and not prosecdef
              and provolatile = 's'
              and position('_portable_consented_intent_reason' in definition) > 0
        )::int
        + coalesce(
            not has_function_privilege(
                'service_role',
                to_regprocedure('public._lancemos_pilot_audience_intent(text,integer,uuid,text,uuid,text)'),
                'EXECUTE'
            ),
            false
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.evaluate_lancemos_pilot_scope(text,integer,text,bigint,bigint,text,text,text,text,text,text,uuid)')
              and prosecdef
              and position('v_scope.audience_mode = ''consented_intent''' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.authorize_lancemos_pilot_request_start(text,integer,text,bigint,bigint,text,text,text,text,text,text,uuid,uuid,uuid,timestamptz)')
              and prosecdef
              and position('_lancemos_pilot_audience_intent' in definition) > 0
              and position('audience_purchase_intent_id' in definition) > 0
              and position('audience_precheckout_submission_id' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.plan_lancemos_pilot_cart_recovery(uuid,uuid,text,text,text,text,integer,timestamptz,bigint,bigint,text,text,integer)')
              and prosecdef
              and position('_lancemos_pilot_audience_intent' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.plan_portable_payment_failure_recovery(uuid,uuid,text,text,text,text,integer,timestamptz,bigint,bigint,text,text,integer)')
              and prosecdef
              and position('_lancemos_pilot_audience_intent' in definition) > 0
              and position('_portable_consented_intent_reason' in definition) > 0
        )::int,
        10,
        'pilot_scope_audience_mode'
    union all
    select
        '20261001000100',
        '20261001000100_whatsapp_phone_equivalence.sql',
        (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public._whatsapp_phone_canonical(text)'),
                to_regprocedure('public._whatsapp_phone_variants(text)')
            )
              and not prosecdef
              and provolatile = 'i'
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._correlate_portable_hotmart_purchase_intent(uuid)')
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
              and position('_whatsapp_phone_variants(v_phone)' in definition) > 0
              and position('intent.normalized_phone = v_phone' in definition) = 0
        )::int
        + coalesce(
            not has_function_privilege(
                'service_role',
                to_regprocedure('public._whatsapp_phone_canonical(text)'),
                'EXECUTE'
            )
            and not has_function_privilege(
                'service_role',
                to_regprocedure('public._whatsapp_phone_variants(text)'),
                'EXECUTE'
            )
            and not has_function_privilege(
                'service_role',
                to_regprocedure('public._correlate_portable_hotmart_purchase_intent(uuid)'),
                'EXECUTE'
            ),
            false
        )::int
        + (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public.admit_portable_hotmart_cart_abandonment(text,text,integer,text,jsonb,text,text)'),
                to_regprocedure('public.admit_portable_hotmart_payment_failure(text,text,integer,text,jsonb,text,text)')
            )
              and prosecdef
              and position('public._correlate_portable_hotmart_purchase_intent(' in definition) > 0
              and position('public.correlate_hotmart_purchase_intent(' in definition) = 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_hotmart_purchase_approved(text,text,integer,text,jsonb,text,text)')
              and prosecdef
              and position('_whatsapp_phone_variants(v_phone)' in definition) > 0
              and position('intent.normalized_phone = v_phone' in definition) = 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._portable_consented_intent_reason(uuid,uuid,text)')
              and not prosecdef
              and provolatile = 's'
              and position('_whatsapp_phone_canonical(p_destination_phone)' in definition) > 0
              and position('consented_intent_contact_phone_mismatch' in definition) > 0
              and position('consented_intent_prior_opt_out' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.plan_portable_payment_failure_recovery(uuid,uuid,text,text,text,text,integer,timestamptz,bigint,bigint,text,text,integer)')
              and prosecdef
              and position('_whatsapp_phone_canonical(p_external_user_id)' in definition) > 0
              and position('whatsapp_equivalent' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._portable_chatwoot_opt_out_stop(bigint,uuid,text)')
              and not prosecdef
              and provolatile = 'v'
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and position('chatwoot-opt-out-user' in definition) > 0
        )::int
        + (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public.mark_lancemos_pilot_request_started(uuid,uuid,text,bigint,timestamptz)'),
                to_regprocedure('public.mark_portable_payment_failure_request_started(uuid,uuid,text,bigint,timestamptz)')
            )
              and prosecdef
              and position('_portable_chatwoot_opt_out_stop(' in definition) > 0
              and position('pilot_chatwoot_opt_out_stop' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.reserve_portable_checkout_issuance_v2(uuid,text,bigint,bigint,bigint,text,text,timestamptz)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
              and position('intent.normalized_phone = any(public._whatsapp_phone_variants(p_external_user_id))' in definition) > 0
              and position('intent.normalized_phone = p_external_user_id' in definition) = 0
              and position('as opt_out_form(user_id)' in definition) > 0
        )::int,
        10,
        'whatsapp_phone_equivalence_portable_runtime'
    union all
    select
        '20261001000200',
        '20261001000200_portable_precheckout_first_contact.sql',
        (
            select count(*) = 1
            from pg_class
            where oid = to_regclass('public.portable_precheckout_first_contact_plans')
              and relrowsecurity
              and not has_table_privilege('service_role', oid, 'SELECT')
              and not has_table_privilege('service_role', oid, 'INSERT')
        )::int
        + (
            select count(*) = 3
            from pg_constraint
            where (
                    conrelid = to_regclass('public.recovery_cases')
                and conname = 'recovery_cases_source_check'
                and position('landing' in pg_get_constraintdef(oid)) > 0
            ) or (
                    conrelid = to_regclass('public.recovery_case_events')
                and conname = 'recovery_case_events_event_role_check'
                and position('precheckout_intent' in pg_get_constraintdef(oid)) > 0
            ) or (
                    conrelid = to_regclass('public.followup_sequences')
                and conname = 'followup_sequences_reason_check'
                and position('precheckout_intent' in pg_get_constraintdef(oid)) > 0
            )
        )::int
        + (
            select count(*) = 4
            from functions
            where oid in (
                to_regprocedure('public._portable_precheckout_stop_reason(uuid,uuid)'),
                to_regprocedure('public._find_portable_precheckout_contact(uuid)'),
                to_regprocedure('public._ensure_portable_precheckout_contact(uuid,uuid)'),
                to_regprocedure('public._plan_portable_precheckout_first_contact(uuid,uuid,uuid,text,integer)')
            )
              and not has_function_privilege('service_role', oid, 'EXECUTE')
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._plan_portable_precheckout_first_contact(uuid,uuid,uuid,text,integer)')
              and prosecdef
              and position('evaluate_lancemos_pilot_scope(' in definition) > 0
              and position('_lancemos_pilot_audience_intent(' in definition) > 0
              and position('_portable_precheckout_stop_reason(' in definition) > 0
              and position('precheckout_contact_already_planned' in definition) > 0
              and position('precheckout-submission:' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_and_plan_portable_lead_precheckout(text,text,integer,text,jsonb,jsonb,text,integer)')
              and prosecdef
              and position('public.admit_portable_observed_lead_precheckout(' in definition) > 0
              and position('set constraints all immediate' in definition) > 0
              and position('plan_failed' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.reevaluate_portable_precheckout_action(uuid,text,bigint,timestamptz,boolean,text,text,timestamptz,text,boolean,boolean,boolean,boolean,boolean)')
              and prosecdef
              and position('public.reevaluate_followup_action(' in definition) > 0
              and position('_portable_precheckout_stop_reason(' in definition) > 0
              and position('precheckout_authorization_lost' in definition) > 0
        )::int
        + (
            select count(*) = 2
            from functions
            where (
                    oid = to_regprocedure('public.mark_portable_precheckout_request_started(uuid,uuid,text,bigint,timestamptz)')
                and prosecdef
                and position('_portable_precheckout_stop_reason(' in definition) > 0
                and position('chatwoot-opt-out-user' in definition) > 0
                and position('public.mark_followup_request_started(' in definition) > 0
                and position('PRECHECKOUT_FORM_SUBMITTED' in definition) > 0
            ) or (
                    oid = to_regprocedure('public.get_portable_precheckout_pilot_runtime_status(text,integer,text,text,text)')
                and prosecdef
                and provolatile = 's'
                and position('PRECHECKOUT_FORM_SUBMITTED' in definition) > 0
                and position('manual_cohort' in definition) > 0
            )
        )::int,
        7,
        'portable_precheckout_first_contact'
    union all
    select
        '20261001000300',
        '20261001000300_pilot_scope_audience_mode_read.sql',
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_lancemos_pilot_scope_audience_mode(text,integer)')
              and prosecdef
              and provolatile = 's'
              and position('scope.audience_mode' in definition) > 0
              and position('scope.status = ''published''' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_lancemos_pilot_scope_audience_mode(text,integer)')
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        2,
        'pilot_scope_audience_mode_read'
    union all
    select
        '20261001000400',
        '20261001000400_portable_inbound_adopts_template_conversation.sql',
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_inbound_commercial_case_v1(text,integer,bigint,text)')
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
              and position('public.admit_inbound_commercial_case_v2(' in definition) > 0
              and position('human_handoff' in definition) = 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_inbound_commercial_case_v1(text,integer,bigint,text)')
              and position('inbound_adopted_template_conversation' in definition) > 0
              and position('public.pilot_recovery_case_bindings' in definition) > 0
              and position('''delivery_unknown''' in definition) > 0
              and position('''do_not_contact''' in definition) > 0
              and position('public.contact_opt_out_events' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_inbound_commercial_case_v1(text,integer,bigint,text)')
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        3,
        'portable_inbound_template_adoption'
    union all
    select
        '20261001000500',
        '20261001000500_commercial_case_lookups_by_inbound_kind.sql',
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.mark_human_handoff_attended(bigint,timestamptz,timestamptz)')
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
              and position('inbound_adopted_template_conversation' in definition) > 0
              and position('''inbound_sales'' or not v_inbound_only' in definition) > 0
              and position('mark_human_handoff_attended_ambiguous_case' in definition) > 0
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.claim_conversation_reactivation(bigint,text,text,text,text,bigint,integer,integer,integer,timestamptz)')
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
              and position('inbound_adopted_template_conversation' in definition) > 0
              and position('''inbound_sales'' or not v_inbound_only' in definition) > 0
              and position('claim_conversation_reactivation_ambiguous_case' in definition) > 0
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.resume_paused_conversation(bigint,text,text,integer,integer,timestamptz)')
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
              and position('inbound_adopted_template_conversation' in definition) > 0
              and position('''inbound_sales'' or not v_inbound_only' in definition) > 0
              and position('resume_paused_conversation_ambiguous_case' in definition) > 0
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.claim_conversation_followup_v1(bigint,bigint,bigint,text,text,text,text,text,text,text,bigint,bigint,integer,text,timestamptz)')
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
              and position('inbound_adopted_template_conversation' in definition) > 0
              and position('''inbound_sales'' or not v_inbound_only' in definition) > 0
              and position('claim_conversation_followup_ambiguous_case' in definition) > 0
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        4,
        'commercial_case_lookups_by_inbound_kind'
    union all
    select
        '20261005000100',
        '20261005000100_sck_marker_uses_tilde_v1.sql',
        exists(
            select 1
            from pg_catalog.pg_constraint
            where conrelid = to_regclass('public.checkout_link_issuances')
              and conname = 'checkout_link_issuances_sck_value_shape'
              and position('~hermes~v1~' in pg_get_constraintdef(oid)) > 0
              and position('|hermes|v1|' in pg_get_constraintdef(oid)) > 0
        )::int
        + exists(
            select 1
            from pg_catalog.pg_constraint
            where conrelid = to_regclass('public.checkout_link_issuances')
              and conname = 'checkout_link_issuances_url_shape'
              and position('([A-Za-z0-9._%~-]+~)?hermes~v1~' in pg_get_constraintdef(oid)) > 0
              and position('hermes%7Cv1%7C' in pg_get_constraintdef(oid)) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.reserve_chatwoot_checkout_issuance_v2(uuid,text,bigint,bigint,bigint,text,text,timestamptz)')
              and prosecdef
              and position('''~hermes~v1~''' in definition) > 0
              and position('''|hermes|v1|''' in definition) = 0
        )::int
        + (
            -- La portable existe solo donde corrio 20261001000100 (ATT1, no
            -- Johanna). Ausente cuenta como presente solo si la compartida ya
            -- escribe ~: antes de aplicar, Johanna tiene que dar absent, no
            -- partial.
            select count(*) = 1
            from (
                select to_regprocedure('public.reserve_portable_checkout_issuance_v2(uuid,text,bigint,bigint,bigint,text,text,timestamptz)') as oid
            ) portable
            where (
                    portable.oid is null
                    and exists (
                        select 1
                        from functions
                        where functions.oid = to_regprocedure('public.reserve_chatwoot_checkout_issuance_v2(uuid,text,bigint,bigint,bigint,text,text,timestamptz)')
                          and position('''~hermes~v1~''' in functions.definition) > 0
                    )
               )
               or exists (
                    select 1
                    from functions
                    where functions.oid = portable.oid
                      and position('''~hermes~v1~''' in functions.definition) > 0
                      and position('''|hermes|v1|''' in functions.definition) = 0
               )
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.correlate_hotmart_checkout_issuance_v2(uuid,text,timestamptz)')
              and prosecdef
              and position('([A-Za-z0-9._|~-]+~)?hermes~v1~' in definition) > 0
              and position('([A-Za-z0-9._|~-]+[|])?hermes[|]v1[|]' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_and_correlate_hotmart_checkout_issuance_v2(text,jsonb,text,timestamptz)')
              and prosecdef
              and position('([A-Za-z0-9._|~-]+~)?hermes~v1~' in definition) > 0
              and position('''^hermes[|]v1[|][0-7]' in definition) = 0
        )::int,
        6,
        'sck_marker_uses_tilde'
    union all
    select
        '20261007000100',
        '20261007000100_pilot_proactive_contact_cap.sql',
        coalesce((
            select relation.relrowsecurity::int
            from pg_class relation
            join pg_namespace namespace on namespace.oid = relation.relnamespace
            where namespace.nspname = 'public'
              and relation.relname = 'pilot_proactive_contact_caps'
        ), 0)
        + case
            when to_regclass('public.pilot_proactive_contact_caps') is null then 0
            else (
                not has_table_privilege('anon', 'public.pilot_proactive_contact_caps', 'select,insert,update,delete')
                and not has_table_privilege('authenticated', 'public.pilot_proactive_contact_caps', 'select,insert,update,delete')
                and not has_table_privilege('service_role', 'public.pilot_proactive_contact_caps', 'select,insert,update,delete')
            )::int
          end
        + exists(
            select 1 from indexes
            where indexname = 'pilot_outbound_authorizations_contact_time_idx'
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.authorize_lancemos_pilot_request_start(text,integer,text,bigint,bigint,text,text,text,text,text,text,uuid,uuid,uuid,timestamptz)')
              and prosecdef
              and position('pilot_proactive_contact_cap: begin' in definition) > 0
              and position('pilot_contact_proactive_cap_reached' in definition) > 0
              and position('pg_advisory_xact_lock' in definition) > 0
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        4,
        'pilot_proactive_contact_cap'
    union all
    select
        '20261009000200',
        '20261009000200_portable_inbound_adoption_ignores_stopped_first_contact.sql',
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_inbound_commercial_case_v1(text,integer,bigint,text)')
              and prosecdef
              and position('portable_adoption_stopped_first_contact: begin' in definition) > 0
              and position('portable_adoption_stopped_first_contact: end' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_inbound_commercial_case_v1(text,integer,bigint,text)')
              and position('public._portable_precheckout_stop_reason(' in definition) > 0
              and position('''payment_failure_supported''' in definition) > 0
              and position('''purchase_by_identity''' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_inbound_commercial_case_v1(text,integer,bigint,text)')
              and position('portable_adoption_stopped_first_contact: begin' in definition) > 0
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        3,
        'portable_inbound_adoption_ignores_stopped_first_contact'
    union all
    select
        '20261010000100',
        '20261010000100_portable_conversation_followup_claim.sql',
        -- La reserva portable del seguimiento con cupon: definer, con el
        -- search_path fijo y el link emitido por la reserva portable.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.claim_portable_conversation_followup_v1(bigint,bigint,bigint,text,text,text,text,text,text,text,bigint,bigint,integer,text,timestamptz)')
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
              and position('from public.reserve_portable_checkout_issuance_v2(' in definition) > 0
              and position('reserve_chatwoot_checkout_issuance_v2' in definition) = 0
        )::int
        -- La barrera: solo una conversacion adoptada (respuesta a una
        -- plantilla nuestra) llega a la reserva.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.claim_portable_conversation_followup_v1(bigint,bigint,bigint,text,text,text,text,text,text,text,bigint,bigint,integer,text,timestamptz)')
              and position('portable_followup_template_reply: begin' in definition) > 0
              and position('portable_followup_template_reply: end' in definition) > 0
              and position('if not v_inbound_only then' in definition) > 0
              and position('''blocked_not_template_reply''' in definition) > 0
              and position('inbound_adopted_template_conversation' in definition) > 0
        )::int
        -- Es un entrypoint del bridge: solo service_role.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.claim_portable_conversation_followup_v1(bigint,bigint,bigint,text,text,text,text,text,text,text,bigint,bigint,integer,text,timestamptz)')
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- La compartida queda como estaba. Cuenta solo donde existe la
        -- portable: en la base de Johanna, sin 20261001000100, la migracion
        -- no crea nada y la huella tiene que dar absent, no partial.
        + (
            select count(*) = 1
            from functions shared
            where shared.oid = to_regprocedure('public.claim_conversation_followup_v1(bigint,bigint,bigint,text,text,text,text,text,text,text,bigint,bigint,integer,text,timestamptz)')
              and to_regprocedure('public.claim_portable_conversation_followup_v1(bigint,bigint,bigint,text,text,text,text,text,text,text,bigint,bigint,integer,text,timestamptz)') is not null
              and position('from public.reserve_chatwoot_checkout_issuance_v2(' in shared.definition) > 0
              and position('reserve_portable_checkout_issuance_v2' in shared.definition) = 0
              and position('blocked_not_template_reply' in shared.definition) = 0
        )::int,
        4,
        'portable_conversation_followup_claim'
    union all
    select
        '20261012000100',
        '20261012000100_portable_payment_failure_context_and_slip_events.sql',
        -- El ultimo pago rechazado para la entrada del agente: definer, con el
        -- search_path fijo, las dos formas del movil y sin quien compro despues.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_portable_recent_payment_failure_v1(text,text,text)')
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
              and position('recent_payment_failure: begin' in definition) > 0
              and position('public._whatsapp_phone_variants(p_whatsapp_phone)' in definition) > 0
              and position('''PURCHASE_APPROVED''' in definition) > 0
        )::int
        -- Los eventos de la ficha: definer, solo de la oferta del binding.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_hotmart_payment_slip_event_v1(text,text,integer,text,jsonb)')
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
              and position('payment_slip_binding: begin' in definition) > 0
              and position('''PURCHASE_BILLET_PRINTED''' in definition) > 0
              and position('''PURCHASE_EXPIRED''' in definition) > 0
        )::int
        -- Las dos son entrypoints del bridge: solo service_role.
        + (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public.get_portable_recent_payment_failure_v1(text,text,text)'),
                to_regprocedure('public.admit_portable_hotmart_payment_slip_event_v1(text,text,integer,text,jsonb)')
            )
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        3,
        'portable_payment_failure_context_and_slip_events'
    union all
    select
        '20261015000100',
        '20261015000100_daily_feedback_review_filters_v1.sql',
        -- El cierre del lote: tabla propia, con RLS y sin permisos de la API.
        (
            select count(*) = 1
            from pg_class
            where oid = to_regclass('public.daily_feedback_batch_closures')
              and relrowsecurity
              and not has_table_privilege('service_role', oid, 'SELECT')
              and not has_table_privilege('anon', oid, 'SELECT')
        )::int
        -- La pagina v1 da por completo un lote cerrado.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_daily_feedback_review_page_v1(text,uuid)')
              and position('''closed_unreviewed_count''' in definition) > 0
              and position('''context'',v_item.context' in definition) > 0
        )::int
        -- La pagina v2 filtra por las etiquetas del colector.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_daily_feedback_review_page_v2(text,uuid,text[])')
              and prosecdef
              and proconfig @> array['search_path=""']
              and position('review_facets' in definition) > 0
              and position('''filtered_out''' in definition) > 0
        )::int
        -- La decision acepta cualquier conversacion pendiente del lote.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.record_daily_feedback_decision_v1(uuid,text,text,uuid,uuid,text,text)')
              and prosecdef
              and position('where d.item_id=v_item.id) then' in definition) > 0
        )::int
        -- El cierre exige la frase exacta.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.close_daily_feedback_batch_v1(uuid,text,text,uuid,text)')
              and prosecdef
              and proconfig @> array['search_path=""']
              and position('review_closure_not_acknowledged' in definition) > 0
        )::int
        -- Las dos funciones nuevas son entrypoints del servicio: solo service_role.
        + (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public.get_daily_feedback_review_page_v2(text,uuid,text[])'),
                to_regprocedure('public.close_daily_feedback_batch_v1(uuid,text,text,uuid,text)')
            )
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        6,
        'daily_feedback_review_filters_and_batch_closure'
    union all
    select
        '20261015000200',
        '20261015000200_automation_expert_read_v1.sql',
        -- Las tres lecturas del Automation Expert: STABLE, security definer y
        -- con search_path fijo.
        (
            select count(*) = 3
            from functions
            where oid in (
                to_regprocedure('public.read_automation_expert_flows_v1(jsonb)'),
                to_regprocedure('public.find_automation_expert_lead_v1(jsonb,bigint,text,text)'),
                to_regprocedure('public.read_automation_expert_lead_history_v1(jsonb,uuid)')
            )
              and prosecdef
              and provolatile = 's'
              and array_to_string(proconfig, ',') = 'search_path=pg_catalog, public, pg_temp'
        )::int
        -- La historia ata los eventos de Hotmart sin caso por identidad y
        -- saca los codigos de texto libre por la forma de los motivos.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.read_automation_expert_lead_history_v1(jsonb,uuid)')
              and position('contacts_matched' in definition) > 0
              and position('reason_code_rejected' in definition) > 0
        )::int
        -- Solo service_role las ejecuta.
        + (
            select count(*) = 3
            from functions
            where oid in (
                to_regprocedure('public.read_automation_expert_flows_v1(jsonb)'),
                to_regprocedure('public.find_automation_expert_lead_v1(jsonb,bigint,text,text)'),
                to_regprocedure('public.read_automation_expert_lead_history_v1(jsonb,uuid)')
            )
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        3,
        'automation_expert_read'
    union all
    select
        '20261016000100',
        '20261016000100_flow_change_store_v1.sql',
        -- Las cuatro tablas del almacen, con RLS y sin permisos para anon ni
        -- authenticated. Todos los marcadores son de presencia: antes de
        -- aplicar, la fila da fingerprint_absent.
        (
            select count(*) = 4
            from pg_class
            where oid in (
                to_regclass('public.flow_controls'),
                to_regclass('public.flow_definitions'),
                to_regclass('public.flow_change_proposals'),
                to_regclass('public.flow_change_events')
            )
              and relrowsecurity
              and not has_table_privilege('anon', oid, 'SELECT')
              and not has_table_privilege('authenticated', oid, 'SELECT')
        )::int
        -- La inmutabilidad y el registro: los disparadores por nombre.
        + (
            select count(*) = 6
            from triggers
            where tgname in (
                'flow_definitions_immutable', 'flow_definitions_no_truncate',
                'flow_change_events_append_only', 'flow_change_events_no_truncate',
                'flow_controls_record_change', 'flow_change_proposals_validate'
            )
        )::int
        -- Los cuatro invariantes del almacen, en la funcion del disparador. Es
        -- el unico cuerpo que se lee: el de publicar lo reescribe el motor.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.validate_flow_definition_insert()')
              and position('flow_definition_identity_mismatch' in definition) > 0
              and position('flow_definition_version_not_next' in definition) > 0
              and position('flow_definition_unresolved_value' in definition) > 0
              and position('flow_definition_zone_must_remain_constant' in definition) > 0
        )::int
        -- Las siete del operador: existen con su firma, security invoker y
        -- search_path fijo (con @>: las que esperan locks llevan ademas
        -- lock_timeout).
        + (
            select count(*) = 7
            from functions
            where oid in (
                to_regprocedure('public.operator_register_flow_v1(jsonb,text,text,text,text)'),
                to_regprocedure('public.operator_save_flow_change_draft_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)'),
                to_regprocedure('public.operator_record_flow_change_validation_v1(jsonb,uuid,integer,jsonb,jsonb,jsonb,jsonb,text)'),
                to_regprocedure('public.operator_approve_flow_change_v1(jsonb,uuid,text,text)'),
                to_regprocedure('public.operator_publish_flow_change_v1(jsonb,uuid,text,jsonb)'),
                to_regprocedure('public.operator_pause_flow_v1(jsonb,text,text,bigint,text,text)'),
                to_regprocedure('public.operator_discard_flow_change_v1(jsonb,uuid,text,text)')
            )
              and not prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
        )::int
        -- Ninguna de las siete la ejecuta un rol de la API.
        + (
            select count(*) = 7
            from functions
            where oid in (
                to_regprocedure('public.operator_register_flow_v1(jsonb,text,text,text,text)'),
                to_regprocedure('public.operator_save_flow_change_draft_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)'),
                to_regprocedure('public.operator_record_flow_change_validation_v1(jsonb,uuid,integer,jsonb,jsonb,jsonb,jsonb,text)'),
                to_regprocedure('public.operator_approve_flow_change_v1(jsonb,uuid,text,text)'),
                to_regprocedure('public.operator_publish_flow_change_v1(jsonb,uuid,text,jsonb)'),
                to_regprocedure('public.operator_pause_flow_v1(jsonb,text,text,bigint,text,text)'),
                to_regprocedure('public.operator_discard_flow_change_v1(jsonb,uuid,text,text)')
            )
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
              and not has_function_privilege('service_role', oid, 'EXECUTE')
        )::int,
        5,
        'flow_change_store'
    union all
    select
        '20261016000200',
        '20261016000200_portable_person_activity_v1.sql',
        -- Lo que hizo la persona, para la entrada del agente: definer, con el
        -- search_path fijo, las dos formas del movil y las fichas.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_portable_person_activity_v1(text,text,text)')
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
              and position('person_activity: begin' in definition) > 0
              and position('public._whatsapp_phone_variants(p_whatsapp_phone)' in definition) > 0
              and position('''PURCHASE_EXPIRED''' in definition) > 0
        )::int
        -- Es un entrypoint del bridge: solo service_role.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_portable_person_activity_v1(text,text,text)')
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        2,
        'portable_person_activity'
    union all
    select
        '20261016000300',
        '20261016000300_portable_person_activity_link_purchase_v1.sql',
        -- Lo que hizo la persona cuenta la compra con nuestro link: la rama de
        -- las emisiones purchase_matched, sin contar dos veces la portable.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_portable_person_activity_v1(text,text,text)')
              and prosecdef
              and position('person_activity: link purchase' in definition) > 0
              and position('public.checkout_link_issuances' in definition) > 0
              and position('purchase_matched' in definition) > 0
        )::int,
        1,
        'portable_person_activity_link_purchase'
    union all
    select
        '20261016000400',
        '20261016000400_portable_checkout_issuance_for_funnel_v1.sql',
        -- El link del producto que nombra el agente: la reserva portable con el
        -- funnel, que exige el binding del funnel en el inbox y elige la oferta
        -- por funnel. Definer, con el search_path fijo.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure(
                'public.reserve_portable_checkout_issuance_for_funnel_v1(uuid,text,bigint,bigint,bigint,text,text,text,timestamptz)'
            )
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
              and position('for_funnel: el funnel del producto pedido' in definition) > 0
              and position('public.commercial_ally_runtime_bindings' in definition) > 0
              and position('''blocked_funnel''' in definition) > 0
              and position('offer.funnel_ref = p_funnel_ref' in definition) > 0
              and position('replay_offer.funnel_ref = p_funnel_ref' in definition) > 0
        )::int
        -- Es un entrypoint del bridge: solo service_role.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure(
                'public.reserve_portable_checkout_issuance_for_funnel_v1(uuid,text,bigint,bigint,bigint,text,text,text,timestamptz)'
            )
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        2,
        'portable_checkout_issuance_for_funnel'
    union all
    select
        '20261018000100',
        '20261018000100_recovery_coupons_v1.sql',
        -- El cupon personal del carrito: la tabla con RLS y sin privilegios
        -- para los roles de la API, y su trigger de inmutabilidad.
        (
            select count(*) = 1
            from pg_class c
            where c.oid = to_regclass('public.recovery_coupons')
              and c.relrowsecurity
              and not has_table_privilege('anon', c.oid, 'SELECT')
              and not has_table_privilege('authenticated', c.oid, 'SELECT')
              and not has_table_privilege('service_role', c.oid, 'SELECT')
        )::int
        + (
            select count(*) = 1
            from triggers
            where tgname = 'recovery_coupon_immutable'
        )::int
        -- Las tres RPC: definer, con el search_path fijo y sus anclas.
        + (
            select count(*) = 3
            from functions
            where oid in (
                to_regprocedure('public.claim_due_recovery_coupons_v1(timestamptz,text,integer,text,interval,interval,numeric,integer)'),
                to_regprocedure('public.settle_recovery_coupon_v1(uuid,text,text,bigint,bigint,bigint,text,timestamptz,timestamptz)'),
                to_regprocedure('public.get_recovery_coupon_for_case_v1(uuid,smallint)')
            )
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
              and position('recovery_coupons:' in definition) > 0
        )::int
        -- Son entrypoints del worker: solo service_role.
        + (
            select count(*) = 3
            from functions
            where oid in (
                to_regprocedure('public.claim_due_recovery_coupons_v1(timestamptz,text,integer,text,interval,interval,numeric,integer)'),
                to_regprocedure('public.settle_recovery_coupon_v1(uuid,text,text,bigint,bigint,bigint,text,timestamptz,timestamptz)'),
                to_regprocedure('public.get_recovery_coupon_for_case_v1(uuid,smallint)')
            )
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        4,
        'recovery_coupons'
    union all
    select
        '20261018000200',
        '20261018000200_recovery_checkout_issuance_v1.sql',
        -- La emision del carrito: las dos columnas nuevas, la forma del origen
        -- y el tipo recovery_first_touch, con la conversacion nullable.
        (
            select count(*) = 2
            from pg_catalog.pg_attribute
            where attrelid = to_regclass('public.checkout_link_issuances')
              and attname in ('recovery_case_id', 'delivery_attempt_id')
              and not attisdropped
        )::int
        + exists(
            select 1
            from pg_catalog.pg_attribute
            where attrelid = to_regclass('public.checkout_link_issuances')
              and attname = 'chatwoot_conversation_id'
              and not attisdropped
              and not attnotnull
        )::int
        + exists(
            select 1
            from pg_catalog.pg_constraint
            where conrelid = to_regclass('public.checkout_link_issuances')
              and conname = 'checkout_link_issuances_origin_shape'
              and position('recovery_first_touch' in pg_get_constraintdef(oid)) > 0
              and position('delivery_attempt_id' in pg_get_constraintdef(oid)) > 0
        )::int
        + exists(
            select 1
            from indexes
            where indexname = 'checkout_link_issuances_delivery_attempt_idx'
              and position('UNIQUE' in indexdef) > 0
        )::int
        -- El trigger de inmutabilidad cubre las columnas nuevas.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.protect_checkout_link_issuance()')
              and position(
                    'old.delivery_attempt_id is distinct from new.delivery_attempt_id'
                    in definition
                  ) > 0
        )::int
        -- Las dos RPC: definer, con el search_path fijo, solo service_role.
        + (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public.reserve_recovery_checkout_issuance_v1(uuid,text,bigint,uuid,text,timestamptz)'),
                to_regprocedure('public.authorize_recovery_checkout_issuance_v1(uuid,uuid,text,bigint,timestamptz)')
            )
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
              and position('recovery_checkout_issuance:' in definition) > 0
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- La compra: el correlador llama al helper privado, que nadie ejecuta.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.correlate_hotmart_checkout_issuance_v2(uuid,text,timestamptz)')
              and position('_close_recovery_case_for_checkout_purchase_v1' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._close_recovery_case_for_checkout_purchase_v1(uuid,uuid,timestamptz)')
              and not prosecdef
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- La autorizacion del entrante ya no acepta la fila sin conversacion.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.authorize_chatwoot_checkout_issuance_v2(uuid,text,bigint,bigint,bigint,text,timestamptz)')
              and position(
                    'chatwoot_conversation_id is distinct from p_chatwoot_conversation_id'
                    in definition
                  ) > 0
        )::int,
        9,
        'recovery_checkout_issuance'
    union all
    select
        '20261019000100',
        '20261019000100_portable_payment_slip_first_contact_v1.sql',
        -- La ficha de pago (C1): la tabla de los hechos crudos, con RLS, sin
        -- privilegios para los roles de la API y con su trigger de solo
        -- agregar.
        (
            select count(*) = 1
            from pg_class c
            where c.oid = to_regclass('public.commercial_ally_payment_slip_details')
              and c.relrowsecurity
              and not has_table_privilege('anon', c.oid, 'SELECT')
              and not has_table_privilege('authenticated', c.oid, 'SELECT')
              and not has_table_privilege('service_role', c.oid, 'SELECT')
        )::int
        + (
            select count(*) = 1
            from triggers
            where tgname = 'commercial_ally_payment_slip_details_append_only'
        )::int
        -- El scope de la ficha y el rol del evento en el caso.
        + exists(
            select 1
            from pg_catalog.pg_constraint
            where conrelid = to_regclass('public.pilot_scope_versions')
              and conname = 'pilot_scope_versions_source_event_type_check'
              and position('PURCHASE_BILLET_PRINTED' in pg_get_constraintdef(oid)) > 0
        )::int
        + exists(
            select 1
            from pg_catalog.pg_constraint
            where conrelid = to_regclass('public.recovery_case_events')
              and conname = 'recovery_case_events_event_role_check'
              and position('payment_slip' in pg_get_constraintdef(oid)) > 0
        )::int
        -- Las cinco entradas del bridge: definer, solo service_role.
        + (
            select count(*) = 5
            from functions
            where oid in (
                to_regprocedure('public.admit_portable_hotmart_payment_slip_v2(text,text,integer,text,jsonb,text,text)'),
                to_regprocedure('public.plan_portable_payment_slip_recovery(uuid,uuid,text,text,text,text,integer,timestamptz,bigint,bigint,text,text,integer)'),
                to_regprocedure('public.mark_portable_payment_slip_request_started(uuid,uuid,text,bigint,timestamptz)'),
                to_regprocedure('public.get_portable_payment_slip_pilot_runtime_status(text,integer,text,text,text)'),
                to_regprocedure('public.get_portable_payment_slip_send_context(uuid,text,bigint,timestamptz)')
            )
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- Los dos planes internos, la forma procesable y el trigger: nadie de
        -- la API los ejecuta.
        + (
            select count(*) = 4
            from functions
            where oid in (
                to_regprocedure('public.plan_payment_slip_recovery(uuid,uuid,text,text,text,text,integer,timestamptz)'),
                to_regprocedure('public.plan_payment_slip_recovery_with_identity(uuid,uuid,text,text,text,text,integer,timestamptz,bigint,bigint,text)'),
                to_regprocedure('public.hotmart_payment_slip_payload_is_processable(text,jsonb)'),
                to_regprocedure('public.protect_commercial_ally_payment_slip_evidence()')
            )
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- La rama de la ficha en el correlador portable.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._correlate_portable_hotmart_purchase_intent(uuid)')
              and position('payment_slip_first_contact: begin' in definition) > 0
        )::int
        -- El arranque de la ficha autoriza con su tipo de evento.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.mark_portable_payment_slip_request_started(uuid,uuid,text,bigint,timestamptz)')
              and position('PURCHASE_BILLET_PRINTED' in definition) > 0
              and position('payment_failure' in definition) = 0
        )::int,
        8,
        'portable_payment_slip_first_contact'
    union all
    select
        '20261019000200',
        '20261019000200_portable_payment_failure_variants_v1.sql',
        -- B1 del pago rechazado: las dos entradas del bridge, definer y solo
        -- service_role.
        (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public.get_portable_payment_failure_pilot_runtime_status(text,integer,text,text,text)'),
                to_regprocedure('public.get_portable_payment_failure_send_context_v1(uuid,text,bigint,timestamptz)')
            )
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- Las dos reglas: nadie de la API las ejecuta.
        + (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public.payment_failure_refusal_kind(text,text)'),
                to_regprocedure('public.payment_failure_wants_first_coupon(uuid)')
            )
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- Un caso por persona y producto durante 72 h, y el contador.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.plan_payment_failure_recovery(uuid,uuid,text,text,text,text,integer,timestamptz)')
              and position('payment_failure_count' in definition) > 0
              and position('72 hours' in definition) > 0
              and position('least(due_at, now())' in definition) = 0
        )::int
        -- Un cancelado que no es un rechazo no se planifica.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.plan_portable_payment_failure_recovery(uuid,uuid,text,text,text,text,integer,timestamptz,bigint,bigint,text,text,integer)')
              and position('payment_failure_not_a_refusal' in definition) > 0
        )::int
        -- El cupon y el link del primer toque del pago rechazado.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.claim_due_recovery_coupons_v1(timestamptz,text,integer,text,interval,interval,numeric,integer)')
              and position('payment_failure_wants_first_coupon' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.reserve_recovery_checkout_issuance_v1(uuid,text,bigint,uuid,text,timestamptz)')
              and position('payment_failure_variants' in definition) > 0
        )::int,
        6,
        'portable_payment_failure_variants'
    union all
    select
        '20261019000300',
        '20261019000300_portable_purchase_stops_any_offer_v1.sql',
        -- El freno por la compra de cualquier oferta: definer y solo
        -- service_role (lo llama la reevaluacion, security invoker).
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._portable_case_purchase_stop_reason(uuid)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- La rama de la reevaluacion que cancela el caso, sin ganarlo.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.reevaluate_followup_action(uuid,text,bigint,timestamptz,boolean,text,text,timestamptz,text,boolean,boolean,boolean,boolean,boolean)')
              and position('portable_purchase_stops_any_offer' in definition) > 0
              and position('public._portable_case_purchase_stop_reason(v_case.id)' in definition) > 0
              and position('''purchase_detected_any_offer''' in definition) > 0
        )::int,
        2,
        'portable_purchase_stops_any_offer'
    union all
    select
        '20261019000400',
        '20261019000400_portable_payment_slip_reminders_v1.sql',
        -- Los recordatorios de la ficha (C2 y C3): las dos RPC de la ficha
        -- aceptan un no_reply_review de una secuencia de ficha.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.mark_portable_payment_slip_request_started(uuid,uuid,text,bigint,timestamptz)')
              and position('slip_sequence.reason = ''payment_slip''' in definition) > 0
              and position('action.action_type = ''no_reply_review''' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_portable_payment_slip_send_context(uuid,text,bigint,timestamptz)')
              and position('slip_sequence.reason = ''payment_slip''' in definition) > 0
              and position('v_action.action_type = ''no_reply_review''' in definition) > 0
        )::int
        -- La reevaluacion no pausa un recordatorio por la ventana ni por una
        -- conversacion resuelta, y la adopcion no lo cuenta como pendiente.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.reevaluate_followup_action(uuid,text,bigint,timestamptz,boolean,text,text,timestamptz,text,boolean,boolean,boolean,boolean,boolean)')
              and position('portable_payment_slip_reminders (20261019000400)' in definition) > 0
              and position('slip_sequence.reason = ''payment_slip''' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_inbound_commercial_case_v1(text,integer,bigint,text)')
              and position('portable_payment_slip_reminders: begin' in definition) > 0
              and position('slip_sequence.reason = ''payment_slip''' in definition) > 0
        )::int,
        4,
        'portable_payment_slip_reminders'
    union all
    select
        '20261019000500',
        '20261019000500_payment_failure_other_coupon_delivered_v1.sql',
        -- La regla de si un cupon le llego a la persona: definer y de nadie de
        -- la API (la llaman las dos funciones security definer de B1).
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.recovery_coupon_was_delivered(uuid)')
              and prosecdef
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- Las dos funciones de B1 que buscan el cupon de otro caso la usan.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.payment_failure_wants_first_coupon(uuid)')
              and position('public.recovery_coupon_was_delivered(coupon.id)' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_portable_payment_failure_send_context_v1(uuid,text,bigint,timestamptz)')
              and position('public.recovery_coupon_was_delivered(coupon.id)' in definition) > 0
        )::int,
        3,
        'payment_failure_other_coupon_delivered'
    union all
    select
        '20261019000600',
        '20261019000600_recovery_followup_steps_v1.sql',
        -- Las tres funciones nuevas: definer y solo service_role.
        (
            select count(*) = 3
            from functions
            where oid in (
                to_regprocedure('public._recovery_followup_step(uuid)'),
                to_regprocedure('public._recovery_renewal_requested(uuid)'),
                to_regprocedure('public.request_recovery_renewal_v1(bigint,bigint,bigint,bigint,text,timestamptz)')
            )
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- La reevaluacion: el paso con plantilla no se pausa por la ventana,
        -- y el adelantado por la persona no se cancela por su respuesta.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.reevaluate_followup_action(uuid,text,bigint,timestamptz,boolean,text,text,timestamptz,text,boolean,boolean,boolean,boolean,boolean)')
              and position('public._recovery_renewal_requested(v_action.id)' in definition) > 0
              and position('v_step ->> ''approved_template''' in definition) > 0
        )::int
        -- La adopcion de la respuesta no cuenta el paso que espera.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_inbound_commercial_case_v1(text,integer,bigint,text)')
              and position('recovery_followup_steps: begin' in definition) > 0
        )::int
        -- El cupon y el link del paso que los declara.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.claim_due_recovery_coupons_v1(timestamptz,text,integer,text,interval,interval,numeric,integer)')
              and position('recovery_followup_steps (20261019000600)' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.reserve_recovery_checkout_issuance_v1(uuid,text,bigint,uuid,text,timestamptz)')
              and position('recovery_followup_steps (20261019000600)' in definition) > 0
        )::int
        -- Un carrito nuevo no adelanta el paso con plantilla.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.plan_cart_recovery(uuid,uuid,text,text,text,text,integer,timestamptz)')
              and position('public._recovery_followup_step(scheduled_actions.id)' in definition) > 0
        )::int,
        6,
        'recovery_followup_steps'
    union all
    select
        '20261019000700',
        '20261019000700_payment_failure_followup_v1.sql',
        -- Las dos entradas nuevas del bridge: definer y solo service_role.
        (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public.record_payment_failure_first_touch_v1(uuid,uuid,text,bigint,text,text,timestamptz)'),
                to_regprocedure('public.get_payment_failure_followup_context_v1(uuid,text,bigint,timestamptz)')
            )
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- El registro de la variante de B1, inmutable.
        + exists(
            select 1 from triggers
            where tgname = 'payment_failure_first_touch_record_immutable'
        )::int
        -- El arranque del pago rechazado acepta el seguimiento.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.mark_portable_payment_failure_request_started(uuid,uuid,text,bigint,timestamptz)')
              and position('payment_failure_followup (20261019000700)' in definition) > 0
              and position('refusal_sequence.reason = ''payment_failure''' in definition) > 0
        )::int
        -- Un rechazo nuevo corre la version del seguimiento que espera.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.plan_payment_failure_recovery(uuid,uuid,text,text,text,text,integer,timestamptz)')
              and position('payment_failure_followup (20261019000700)' in definition) > 0
              and position('waiting.action_type = ''no_reply_review''' in definition) > 0
        )::int,
        4,
        'payment_failure_followup'
    union all
    select
        '20261019000800',
        '20261019000800_portable_payment_slip_reminder_survives_reply_v1.sql',
        -- La respuesta de la persona no cancela el recordatorio de la ficha.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.reevaluate_followup_action(uuid,text,bigint,timestamptz,boolean,text,text,timestamptz,text,boolean,boolean,boolean,boolean,boolean)')
              and position('portable_payment_slip_reminder_survives_reply (20261019000800)' in definition) > 0
              and position('reply_slip_sequence.reason = ''payment_slip''' in definition) > 0
        )::int,
        1,
        'portable_payment_slip_reminder_survives_reply'
    union all
    select
        '20261020000100',
        '20261020000100_recovery_checkout_authorize_started_attempt_v1.sql',
        -- La autorizacion del link acepta el intento ya arrancado.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.authorize_recovery_checkout_issuance_v1(uuid,uuid,text,bigint,timestamptz)')
              and position('recovery_checkout_authorize_started_attempt (20261020000100)' in definition) > 0
              and position('v_attempt.phase not in (''reserved'', ''request_started'')' in definition) > 0
        )::int,
        1,
        'recovery_checkout_authorize_started_attempt'
    union all
    select
        '20261021000100',
        '20261021000100_automation_expert_change_v1.sql',
        -- El rol del Automation Expert existe, sin login, sin heredar y sin
        -- atributos. Nunca se nombra el rol como texto donde podria no existir:
        -- el inventario corre tambien antes de aplicar (to_regrole da null).
        (
            select count(*) = 1
            from pg_roles r
            where r.oid = to_regrole('automation_expert_change')
              and not r.rolcanlogin and not r.rolinherit and not r.rolsuper
              and not r.rolbypassrls and not r.rolcreaterole
        )::int
        -- Sus cuatro funciones: security definer y search_path fijo.
        + (
            select count(*) = 4
            from functions
            where oid in (
                to_regprocedure('public.read_flow_store_v1(jsonb)'),
                to_regprocedure('public.save_flow_change_draft_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)'),
                to_regprocedure('public.record_flow_change_validation_v1(jsonb,uuid,integer,jsonb,jsonb,jsonb,jsonb,text)'),
                to_regprocedure('public.get_flow_change_proposal_v1(jsonb,uuid)')
            )
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
        )::int
        -- Las dos lecturas son STABLE.
        + (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public.read_flow_store_v1(jsonb)'),
                to_regprocedure('public.get_flow_change_proposal_v1(jsonb,uuid)')
            )
              and provolatile = 's'
        )::int
        -- Solo las ejecuta el rol: ni anon, ni authenticated, ni service_role.
        + (
            select count(*) = 4
            from functions
            where oid in (
                to_regprocedure('public.read_flow_store_v1(jsonb)'),
                to_regprocedure('public.save_flow_change_draft_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)'),
                to_regprocedure('public.record_flow_change_validation_v1(jsonb,uuid,integer,jsonb,jsonb,jsonb,jsonb,text)'),
                to_regprocedure('public.get_flow_change_proposal_v1(jsonb,uuid)')
            )
              and coalesce(has_function_privilege(to_regrole('automation_expert_change'), oid, 'EXECUTE'), false)
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
              and not has_function_privilege('service_role', oid, 'EXECUTE')
        )::int
        -- Aprobar registra la simulacion congelada en la vista previa.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_change_approve(text,text,uuid,text,text,text)')
              and position('automation_expert_change_approve_simulation(20261021000100)' in definition) > 0
              and position('{preview,simulacion}' in definition) > 0
        )::int,
        5,
        'automation_expert_change'
    union all
    select
        '20261021000200',
        '20261021000200_flow_engine_routes_v1.sql',
        -- Las cinco tablas del motor, con RLS.
        (
            select count(*) = 5
            from pg_class c
            where c.oid in (
                to_regclass('public.flow_engine_routes'),
                to_regclass('public.flow_engine_runs'),
                to_regclass('public.flow_engine_request_authorizations'),
                to_regclass('public.flow_engine_start_rejections'),
                to_regclass('public.flow_engine_divergences')
            )
              and c.relrowsecurity
        )::int
        -- Las dos lecturas: security definer, STABLE y solo para service_role
        -- (y el rol de la T4, que se nombra por to_regrole) de la API.
        + (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public.read_flow_engine_v1(jsonb,text)'),
                to_regprocedure('public.read_flow_engine_history_v1(jsonb,text,timestamptz)')
            )
              and prosecdef
              and provolatile = 's'
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
              and (to_regrole('automation_expert_change') is null
                   or has_function_privilege(to_regrole('automation_expert_change'), oid, 'EXECUTE'))
        )::int
        -- Las dos escrituras del operador: de nadie de la API.
        + (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public.operator_create_flow_route_v1(jsonb,text,text,text,text,text,text)'),
                to_regprocedure('public.operator_route_flow_v1(jsonb,text,text,text,bigint,text,text,jsonb)')
            )
              and not prosecdef
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- La guarda del almacen en los tres planificadores y los tres arranques.
        + (
            select count(*) = 6
            from functions
            where oid in (
                to_regprocedure('public.plan_lancemos_pilot_cart_recovery(uuid,uuid,text,text,text,text,integer,timestamptz,bigint,bigint,text,text,integer)'),
                to_regprocedure('public.plan_portable_payment_failure_recovery(uuid,uuid,text,text,text,text,integer,timestamptz,bigint,bigint,text,text,integer)'),
                to_regprocedure('public.plan_portable_payment_slip_recovery(uuid,uuid,text,text,text,text,integer,timestamptz,bigint,bigint,text,text,integer)'),
                to_regprocedure('public.mark_lancemos_pilot_request_started(uuid,uuid,text,bigint,timestamptz)'),
                to_regprocedure('public.mark_portable_payment_failure_request_started(uuid,uuid,text,bigint,timestamptz)'),
                to_regprocedure('public.mark_portable_payment_slip_request_started(uuid,uuid,text,bigint,timestamptz)')
            )
              and position('flow_engine_legacy_guard: begin' in definition) > 0
        )::int
        -- La bolsa contada por los dos caminos.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.authorize_lancemos_pilot_request_start(text,integer,text,bigint,bigint,text,text,text,text,text,text,uuid,uuid,uuid,timestamptz)')
              and position('flow_engine_shared_pool: begin' in definition) > 0
              and position('engine_row.pool = p_scope_key' in definition) > 0
        )::int
        -- Los eventos de la ruta en el almacen.
        + (
            select count(*) = 1
            from pg_constraint con
            where con.conrelid = to_regclass('public.flow_change_events')
              and con.conname = 'flow_change_events_event_type_check'
              and position('flow_route_moved' in pg_get_constraintdef(con.oid)) > 0
        )::int,
        6,
        'flow_engine_routes'
    union all
    select
        '20261021000300',
        '20261021000300_flow_engine_history_cap_v1.sql',
        -- El tope de la historia en 4.000.000 bytes, con los permisos de la
        -- T2.3a intactos.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.read_flow_engine_history_v1(jsonb,text,timestamptz)')
              and position('c_max_bytes constant integer := 4000000' in definition) > 0
              and position('flow_engine_history_cap_v1' in definition) > 0
              and position('c_max_bytes constant integer := 1000000' in definition) = 0
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        1,
        'flow_engine_history_cap'
    union all
    select
        '20261021000400',
        '20261021000400_automation_expert_flows_speed_v1.sql',
        -- La lectura de /flows lee las reevaluaciones una sola vez, con la
        -- forma y los permisos de 20261015000200 intactos.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.read_automation_expert_flows_v1(jsonb)')
              and position('reevaluated as materialized' in definition) > 0
              and prosecdef
              and provolatile = 's'
              and array_to_string(proconfig, ',') = 'search_path=pg_catalog, public, pg_temp'
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        1,
        'automation_expert_flows_speed'
    union all
    select
        '20261022000100',
        '20261022000100_flow_engine_motor_carrito_v1.sql',
        -- Las cuatro de service_role del camino del motor: security definer y
        -- de nadie mas de la API.
        (
            select count(*) = 4
            from functions
            where oid in (
                to_regprocedure('public.admit_flow_engine_hotmart_v1(uuid,uuid,text,text,text,timestamptz,bigint,bigint,text,text,integer,text,integer,boolean)'),
                to_regprocedure('public.mark_flow_engine_request_started_v1(uuid,uuid,text,bigint,timestamptz)'),
                to_regprocedure('public.flow_engine_execution_context_v1(uuid)'),
                to_regprocedure('public._flow_engine_run_turned_off(uuid)')
            )
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- El camino del motor y la autorizacion: de nadie de la API.
        + (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public._flow_engine_admit_cart_motor(uuid,uuid,text,text,text,timestamptz,bigint,bigint,text,text)'),
                to_regprocedure('public._flow_engine_authorize_start(uuid,uuid,timestamptz,boolean)')
            )
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- Los seis bloques sobre las definiciones vigentes.
        + (
            select count(*) = 6
            from functions
            where (oid = to_regprocedure('public.plan_lancemos_pilot_cart_recovery(uuid,uuid,text,text,text,text,integer,timestamptz,bigint,bigint,text,text,integer)')
                   and position('flow_engine_motor_delegation: begin' in definition) > 0)
               or (oid = to_regprocedure('public.mark_lancemos_pilot_request_started(uuid,uuid,text,bigint,timestamptz)')
                   and position('flow_engine_motor_delegation: begin' in definition) > 0)
               or (oid = to_regprocedure('public.mark_followup_request_started(uuid,uuid,text,bigint,timestamptz)')
                   and position('flow_engine_motor_authorization: begin' in definition) > 0)
               or (oid = to_regprocedure('public.reevaluate_followup_action(uuid,text,bigint,timestamptz,boolean,text,text,timestamptz,text,boolean,boolean,boolean,boolean,boolean)')
                   and position('flow_engine_turned_off: begin' in definition) > 0
                   and position('flow_engine_turned_off_close: begin' in definition) > 0)
               or (oid = to_regprocedure('public.operator_create_flow_route_v1(jsonb,text,text,text,text,text,text)')
                   and position('flow_engine_route_flow_on: begin' in definition) > 0)
               or (oid = to_regprocedure('public._flow_engine_legacy_guard(text,text)')
                   and position('flow_engine_motor_guard: begin' in definition) > 0)
        )::int
        -- La capacidad del motor: el carrito.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_route_kinds()')
              and position('array[''carrito'']' in definition) > 0
        )::int
        -- El tope por persona no se carga con una ruta en motor.
        + (
            select count(*) = 1
            from triggers
            where tgname = 'pilot_proactive_contact_caps_no_engine_route'
              and position('reject_proactive_contact_cap_with_engine_route' in definition) > 0
        )::int,
        5,
        'flow_engine_motor_carrito'
    union all
    select
        '20261022000200',
        '20261022000200_flow_engine_bridge_reads_v1.sql',
        -- Las tres del bridge de la T2.4: security definer, con search_path
        -- fijo y solo de service_role.
        (
            select count(*) = 3
            from functions
            where oid in (
                to_regprocedure('public.read_flow_engine_routes_v1(jsonb)'),
                to_regprocedure('public.read_flow_engine_divergences_v1(jsonb,boolean,integer)'),
                to_regprocedure('public.mark_flow_engine_divergence_notified_v1(uuid,timestamptz)')
            )
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- La marca pone notified_at solo si estaba en null.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.mark_flow_engine_divergence_notified_v1(uuid,timestamptz)')
              and position('notified_at is null' in definition) > 0
        )::int,
        2,
        'flow_engine_bridge_reads'
    union all
    select
        '20261022000300',
        '20261022000300_flow_engine_reads_see_motor_v1.sql',
        -- Las tres lecturas que cuentan tambien lo que autoriza el motor: la
        -- historia de la simulacion y las dos del AE, con la marca y la tabla
        -- del motor, y todavia solo de service_role.
        (
            select count(*) = 3
            from functions
            where oid in (
                to_regprocedure('public.read_flow_engine_history_v1(jsonb,text,timestamptz)'),
                to_regprocedure('public.read_automation_expert_flows_v1(jsonb)'),
                to_regprocedure('public.read_automation_expert_lead_history_v1(jsonb,uuid)')
            )
              and position('flow_engine_reads_see_motor_v1' in definition) > 0
              and position('public.flow_engine_request_authorizations' in definition) > 0
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- El momento autorizado por el motor en la historia del lead.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.read_automation_expert_lead_history_v1(jsonb,uuid)')
              and position('flow_engine_request_start_authorized' in definition) > 0
        )::int,
        2,
        'flow_engine_reads_see_motor'
    union all
    select
        '20261024000100',
        '20261024000100_portable_hotmart_listen_only_capture.sql',
        -- El modo «solo guardar» de Hotmart: security definer, con search_path
        -- fijo y solo de service_role.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_hotmart_listen_only_capture_v1(text,text,integer,text,jsonb,text,text)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- Deja el evento nuevo en ignored / listen_only_capture.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_hotmart_listen_only_capture_v1(text,text,integer,text,jsonb,text,text)')
              and position('listen_only_capture' in definition) > 0
              and position('processing_status = ''ignored''' in definition) > 0
        )::int,
        2,
        'portable_hotmart_listen_only_capture'
    union all
    select
        '20261024000200',
        '20261024000200_flow_engine_native_v1.sql',
        -- Las tres tablas del motor nativo, con RLS.
        (
            select count(*) = 3
            from pg_class c
            where c.oid in (
                to_regclass('public.flow_engine_pools'),
                to_regclass('public.flow_cohort_members'),
                to_regclass('public.flow_engine_native_runs')
            )
              and c.relrowsecurity
        )::int
        -- La admision nativa: security definer y solo de service_role.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_flow_engine_event_v1(jsonb,jsonb)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- Las lecturas de la v1 excluyen lo nativo.
        + (
            select count(*) = 3
            from functions
            where oid in (
                to_regprocedure('public.read_flow_engine_v1(jsonb,text)'),
                to_regprocedure('public.read_flow_engine_routes_v1(jsonb)'),
                to_regprocedure('public.read_flow_engine_history_v1(jsonb,text,timestamptz)')
            )
              and position('flow_engine_native_excluded' in definition) > 0
        )::int,
        3,
        'flow_engine_native'
    union all
    select
        '20261024000400',
        '20261024000400_opted_out_reply_checkout_issuance.sql',
        -- El helper de F-036, interno: ningun rol de la API lo ejecuta.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure(
                'public._chatwoot_reply_follows_opt_out_v1(uuid,bigint,bigint,bigint,text,text)'
            )
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- Las tres reservas del link del agente y su autorizacion lo consultan.
        + (
            select count(*) = 4
            from functions
            where oid in (
                to_regprocedure('public.reserve_chatwoot_checkout_issuance_v2(uuid,text,bigint,bigint,bigint,text,text,timestamptz)'),
                to_regprocedure('public.reserve_portable_checkout_issuance_v2(uuid,text,bigint,bigint,bigint,text,text,timestamptz)'),
                to_regprocedure('public.reserve_portable_checkout_issuance_for_funnel_v1(uuid,text,bigint,bigint,bigint,text,text,text,timestamptz)'),
                to_regprocedure('public.authorize_chatwoot_checkout_issuance_v2(uuid,text,bigint,bigint,bigint,text,timestamptz)')
            )
              and position('_chatwoot_reply_follows_opt_out_v1(' in definition) > 0
        )::int,
        2,
        'opted_out_reply_checkout_issuance'
    union all
    select
        '20261024000500',
        '20261024000500_flow_engine_native_bridge_v1.sql',
        -- La cola de la compra nativa y lo avisado de MOT-002, con RLS.
        (
            select count(*) = 2
            from pg_class c
            where c.oid in (
                to_regclass('public.flow_engine_native_event_queue'),
                to_regclass('public.flow_engine_rejection_notices')
            )
              and c.relrowsecurity
        )::int
        -- Las siete funciones del bridge del motor nativo: solo de service_role.
        + (
            select count(*) = 7
            from functions
            where oid in (
                to_regprocedure('public.read_flow_engine_native_flows_v1(jsonb)'),
                to_regprocedure('public.enqueue_flow_engine_native_event_v1(jsonb,uuid)'),
                to_regprocedure('public.read_flow_engine_native_event_queue_v1(jsonb,integer)'),
                to_regprocedure('public.finish_flow_engine_native_event_v1(uuid,boolean,timestamptz)'),
                to_regprocedure('public.read_flow_engine_start_rejections_v1(jsonb,boolean,integer)'),
                to_regprocedure('public.mark_flow_engine_start_rejection_notified_v1(uuid,text,text,integer,timestamptz)'),
                to_regprocedure('public.flow_engine_native_step_tail_v1(uuid)')
            )
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- La adopcion de la respuesta a una plantilla nativa.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_inbound_commercial_case_v1(text,integer,bigint,text)')
              and position('flow_engine_native_adoption' in definition) > 0
        )::int,
        3,
        'flow_engine_native_bridge'
    union all
    select
        '20261024000600',
        '20261024000600_flow_change_new_flow_v1.sql',
        -- La lectura de la simulacion de un flujo nuevo: de service_role y del
        -- rol del agente, nunca de la API.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.read_flow_engine_native_trigger_counts_v1(jsonb,text,text,timestamptz)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- La cohorte del operador y los dos helpers del item nuevo: de nadie de la API.
        + (
            select count(*) = 3
            from functions
            where oid in (
                to_regprocedure('public.operator_flow_cohort_v1(jsonb,text,text,text,text,text,text)'),
                to_regprocedure('public._flow_change_new_flow_zone(jsonb)'),
                to_regprocedure('public._flow_change_new_flow_blocker(text,text,jsonb)')
            )
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- El item nuevo en publicar.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_change_publish(text,text,uuid,text,jsonb)')
              and position('flow_change_new_flow: begin (registrar y abrir)' in definition) > 0
        )::int,
        3,
        'flow_change_new_flow'
    union all
    select
        '20261025000100',
        '20261025000100_automation_expert_native_reads_v1.sql',
        -- Las tres lecturas del motor nativo del AE: solo de service_role.
        (
            select count(*) = 3
            from functions
            where oid in (
                to_regprocedure('public.read_automation_expert_native_flows_v1(jsonb)'),
                to_regprocedure('public.read_automation_expert_native_history_v1(jsonb,uuid)'),
                to_regprocedure('public.read_flow_sales_v1(jsonb,timestamptz)')
            )
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- El anclaje de una persona con un recorrido nativo, en la historia y la busqueda.
        + (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public.read_automation_expert_lead_history_v1(jsonb,uuid)'),
                to_regprocedure('public.find_automation_expert_lead_v1(jsonb,bigint,text,text)')
            )
              and position('automation_expert_native_anchor_v1' in definition) > 0
        )::int
        -- prender con a: cohorte, en los items y en publicar.
        + (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public._flow_change_items_are_valid(jsonb)'),
                to_regprocedure('public._flow_change_publish(text,text,uuid,text,jsonb)')
            )
              and position('flow_change_prender_a_cohorte_v1' in definition) > 0
        )::int,
        3,
        'automation_expert_native_reads'
    union all
    select
        '20261025000200',
        '20261025000200_payment_failure_product_name_btrim.sql',
        -- El pago rechazado portable compara el nombre del producto con btrim
        -- de los dos lados (E-087).
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_hotmart_payment_failure(text,text,integer,text,jsonb,text,text)')
              and position('btrim(v_binding.product_name)' in definition) > 0
        )::int
        -- Sigue siendo de service_role y de nadie mas de la API.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_portable_hotmart_payment_failure(text,text,integer,text,jsonb,text,text)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        2,
        'payment_failure_product_name_btrim'
    union all
    select
        '20261025000300',
        '20261025000300_handoff_link_note_v1.sql',
        -- La lectura del link para la nota privada al derivar (F-034, D8).
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.read_handoff_note_checkout_link_v1(uuid,bigint,bigint,timestamptz)')
              and position('accepted_by_chatwoot' in definition) > 0
        )::int
        -- Solo service_role la ejecuta.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.read_handoff_note_checkout_link_v1(uuid,bigint,bigint,timestamptz)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        2,
        'handoff_link_note'
    union all
    select
        '20261025000400',
        '20261025000400_purchase_agent_pause_v1.sql',
        -- Las conversaciones del comprador para pausar al agente al comprar (E-100).
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.read_purchase_agent_pause_conversations_v1(bigint,bigint,text,text,text)')
              and position('ambiguous' in definition) > 0
        )::int
        -- Solo service_role la ejecuta.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.read_purchase_agent_pause_conversations_v1(bigint,bigint,text,text,text)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        2,
        'purchase_agent_pause'
    union all
    select
        '20261026000100',
        '20261026000100_flow_engine_native_template_shape_v1.sql',
        -- El paso de un flujo nativo manda las variables que declara, de entre
        -- nombre y producto (E-115): la forma nativa con variables_de ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_steps(text)')
              and position('variables_de' in definition) > 0
        )::int
        -- ... y el compilador que la lee.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_compile_policy_core(jsonb,text,integer,text,text)')
              and position('flow_engine_native_variables: end' in definition) > 0
        )::int,
        2,
        'flow_engine_native_template_shape'
    union all
    select
        '20261026000200',
        '20261026000200_flow_engine_native_offer_in_context_v1.sql',
        -- El caso nativo lleva la oferta de su evento al despacho (E-122): la
        -- admision nativa la guarda en el context ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamptz,bigint,bigint,text)')
              and position('flow_engine_native_offer_in_context' in definition) > 0
        )::int
        -- ... y el contexto del despachador la devuelve para un caso flujo:.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_followup_execution_context(uuid,text,bigint,timestamptz)')
              and position('flow_engine_native_offer_in_context' in definition) > 0
        )::int,
        2,
        'flow_engine_native_offer_in_context'
    union all
    select
        '20261028000100',
        '20261028000100_flow_change_slack_approver_v1.sql',
        -- El rol de la pagina de aprobacion existe, sin login, sin heredar y sin
        -- atributos. Como con el del Automation Expert, el rol solo se nombra
        -- adentro de to_regrole: el inventario corre tambien antes de aplicar.
        (
            select count(*) = 1
            from pg_roles r
            where r.oid = to_regrole('flow_change_approver')
              and not r.rolcanlogin and not r.rolinherit and not r.rolsuper
              and not r.rolbypassrls and not r.rolcreaterole
        )::int
        -- Las dos tablas de la sesion, con RLS.
        + (
            select count(*) = 2
            from pg_class c
            where c.oid in (to_regclass('public.flow_approval_oidc_states'),
                            to_regclass('public.flow_approval_sessions'))
              and c.relrowsecurity
        )::int
        -- Sus trece funciones: security definer y search_path fijo ...
        + (
            select count(*) = 13
            from functions
            where oid in (
                to_regprocedure('public.begin_flow_approval_oidc_v1(jsonb,text,text,text,timestamptz)'),
                to_regprocedure('public.consume_flow_approval_oidc_v1(jsonb,text)'),
                to_regprocedure('public.create_flow_approval_session_v1(jsonb,text,text,text,text,timestamptz)'),
                to_regprocedure('public.validate_flow_approval_session_v1(jsonb,text)'),
                to_regprocedure('public.revoke_flow_approval_session_v1(jsonb,text)'),
                to_regprocedure('public.approver_get_flow_change_proposal_v1(jsonb,text,uuid)'),
                to_regprocedure('public.approver_read_flow_store_v1(jsonb,text)'),
                to_regprocedure('public.approver_read_open_flow_changes_v1(jsonb,text,uuid)'),
                to_regprocedure('public.approver_approve_flow_change_v1(jsonb,text,uuid,text)'),
                to_regprocedure('public.approver_publish_flow_change_v1(jsonb,text,uuid,text,jsonb)'),
                to_regprocedure('public.approver_pause_flow_v1(jsonb,text,text,text,bigint,text)'),
                to_regprocedure('public.approver_discard_flow_change_v1(jsonb,text,uuid,text)'),
                to_regprocedure('public.approver_flow_cohort_v1(jsonb,text,text,text,text,text)')
            )
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
        )::int
        -- ... que solo ejecuta el rol: ni anon, ni authenticated, ni service_role.
        + (
            select count(*) = 13
            from functions
            where oid in (
                to_regprocedure('public.begin_flow_approval_oidc_v1(jsonb,text,text,text,timestamptz)'),
                to_regprocedure('public.consume_flow_approval_oidc_v1(jsonb,text)'),
                to_regprocedure('public.create_flow_approval_session_v1(jsonb,text,text,text,text,timestamptz)'),
                to_regprocedure('public.validate_flow_approval_session_v1(jsonb,text)'),
                to_regprocedure('public.revoke_flow_approval_session_v1(jsonb,text)'),
                to_regprocedure('public.approver_get_flow_change_proposal_v1(jsonb,text,uuid)'),
                to_regprocedure('public.approver_read_flow_store_v1(jsonb,text)'),
                to_regprocedure('public.approver_read_open_flow_changes_v1(jsonb,text,uuid)'),
                to_regprocedure('public.approver_approve_flow_change_v1(jsonb,text,uuid,text)'),
                to_regprocedure('public.approver_publish_flow_change_v1(jsonb,text,uuid,text,jsonb)'),
                to_regprocedure('public.approver_pause_flow_v1(jsonb,text,text,text,bigint,text)'),
                to_regprocedure('public.approver_discard_flow_change_v1(jsonb,text,uuid,text)'),
                to_regprocedure('public.approver_flow_cohort_v1(jsonb,text,text,text,text,text)')
            )
              and coalesce(has_function_privilege(to_regrole('flow_change_approver'), oid, 'EXECUTE'), false)
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
              and not has_function_privilege('service_role', oid, 'EXECUTE')
        )::int
        -- La cohorte del operador pasa por la misma funcion que la pagina ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.operator_flow_cohort_v1(jsonb,text,text,text,text,text,text)')
              and position('flow_change_slack_approver(20261028000100)' in definition) > 0
        )::int
        -- ... y el evento de la ruta nativa dice slack cuando la firma un ID de Slack.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.record_flow_engine_route_change()')
              and position('flow_change_slack_approver: la clase del actor' in definition) > 0
        )::int,
        6,
        'flow_change_slack_approver'
    union all
    select
        '20261028000200',
        '20261028000200_flow_engine_native_cart_v1.sql',
        -- El carrito nativo (E-161): las dos funciones del permiso del carrito,
        -- de nadie de la API ...
        (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public._flow_engine_native_cart_reason(uuid,uuid,text)'),
                to_regprocedure('public._flow_engine_native_cart_audience(uuid,uuid,text,text,text)')
            )
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... la admision y el arranque nativos con el permiso del carrito ...
        + (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamptz,bigint,bigint,text)'),
                to_regprocedure('public._flow_engine_authorize_native_tail(uuid,uuid,public.flow_engine_runs,public.recovery_cases,public.flow_controls,timestamptz)')
            )
              and position('flow_engine_native_cart' in definition) > 0
        )::int
        -- ... y el contexto del paso con el permiso, solo de service_role.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.flow_engine_execution_context_v1(uuid)')
              and position('entry_permission' in definition) > 0
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        3,
        'flow_engine_native_cart'
    union all
    select
        '20261028000300',
        '20261028000300_pilot_scope_offer_append_v1.sql',
        -- Sumar ofertas a un scope del piloto publicado (E-163): el trigger de
        -- pilot_scope_versions con la excepcion pedida por la transaccion.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.validate_pilot_scope_version()')
              and position('pilot_scope_offer_append' in definition) > 0
              and position('pilot_scope.offer_append' in definition) > 0
              and position('published_pilot_scope_is_immutable' in definition) > 0
        )::int,
        1,
        'pilot_scope_offer_append'
    union all
    select
        '20261028000400',
        '20261028000400_purchase_by_our_link_counts_v1.sql',
        -- La compra con nuestro link cuenta siempre (E-169): el helper gana el
        -- caso del link abierto o cerrado ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._close_recovery_case_for_checkout_purchase_v1(uuid,uuid,timestamptz)')
              and position('purchase_by_our_link_counts' in definition) > 0
              and position('won_after_close' in definition) > 0
              and not prosecdef
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... y el correlador marca la emision aunque la intencion ya no espere.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.correlate_hotmart_checkout_issuance_v2(uuid,text,timestamptz)')
              and position('purchase_by_our_link_counts' in definition) > 0
              and position('_close_recovery_case_for_checkout_purchase_v1' in definition) > 0
        )::int,
        2,
        'purchase_by_our_link_counts'
    union all
    select
        '20261030000100',
        '20261030000100_flow_engine_native_legacy_double_case_v1.sql',
        -- El doble caso del carrito (E-204): la admision nativa no abre caso
        -- sobre un caso del legado abierto ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamptz,bigint,bigint,text)')
              and position('flow_engine_native_legacy_double_case' in definition) > 0
              and position('caso_del_legado_en_curso' in definition) > 0
        )::int
        -- ... y el planificador del legado ve el caso de un carrito nativo.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.plan_cart_recovery(uuid,uuid,text,text,text,text,integer,timestamptz)')
              and position('flow_engine_native_legacy_double_case' in definition) > 0
              and position('flujo_nativo_en_curso' in definition) > 0
              and not prosecdef
        )::int,
        2,
        'flow_engine_native_legacy_double_case'
    union all
    select
        '20261030000200',
        '20261030000200_flow_engine_native_payment_failure_v1.sql',
        -- El pago rechazado nativo (E-207): el permiso con la intencion del
        -- rechazo, de nadie de la API ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_payment_failure_audience(uuid,uuid,text,text,text)')
              and position('payment_failure_refusal_kind' in definition) > 0
              and not prosecdef
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... la admision nativa con el doble caso y el ultimo rechazo ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamptz,bigint,bigint,text)')
              and position('flow_engine_native_payment_failure_double_case' in definition) > 0
              and position('flow_engine_native_payment_failure_last_refusal' in definition) > 0
        )::int
        -- ... y el planificador del pago rechazado del legado ve el caso nativo.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.plan_payment_failure_recovery(uuid,uuid,text,text,text,text,integer,timestamptz)')
              and position('flow_engine_native_payment_failure_legacy' in definition) > 0
              and position('flujo_nativo_en_curso' in definition) > 0
              and not prosecdef
        )::int
        -- ... y un item nuevo no publica con la clave de un flujo del legado (D1).
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_change_new_flow_blocker(text,text,jsonb)')
              and position('flow_key_reserved_for_legacy' in definition) > 0
        )::int,
        4,
        'flow_engine_native_payment_failure'
    union all
    select
        '20261030000300',
        '20261030000300_flow_change_list_v1.sql',
        -- La lista de las propuestas del AE (E-208): una lectura security
        -- definer y stable, ni de la API ni de service_role ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.list_flow_changes_v1(jsonb,boolean,integer)')
              and prosecdef
              and provolatile = 's'
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... que tambien ejecuta el rol del agente.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.list_flow_changes_v1(jsonb,boolean,integer)')
              and coalesce(proacl::text, '') like '%automation_expert_change=X%'
        )::int,
        2,
        'flow_change_list'
    union all
    select
        '20261030000400',
        '20261030000400_portable_purchase_stops_see_our_link_v1.sql',
        -- Los frenos de la compra ven nuestro link (E-215): la tercera fuente,
        -- stable, security invoker, de nadie de la API ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._portable_checkout_link_purchase_exists(text,text,uuid,text,text)')
              and position('purchase_matched' in definition) > 0
              and not prosecdef
              and provolatile = 's'
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... el freno del primer contacto la mira ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._portable_precheckout_stop_reason(uuid,uuid)')
              and position('portable_checkout_link_purchase_stop' in definition) > 0
              and position('_portable_checkout_link_purchase_exists' in definition) > 0
        )::int
        -- ... y el freno del caso tambien.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._portable_case_purchase_stop_reason(uuid)')
              and position('portable_checkout_link_purchase_stop' in definition) > 0
              and position('_portable_checkout_link_purchase_exists' in definition) > 0
              and prosecdef
        )::int,
        3,
        'portable_purchase_stops_see_our_link'
    union all
    select
        '20261101000100',
        '20261101000100_flow_engine_native_intent_v1.sql',
        -- El primer contacto nativo (E-247): la entrada del formulario, security
        -- definer, solo de service_role ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_and_route_portable_lead_precheckout_v1(text,text,integer,text,jsonb,jsonb,text,integer)')
              and position('admit_and_plan_portable_lead_precheckout' in definition) > 0
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... el freno de la reevaluacion, security definer, solo de service_role ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_intent_stop_reason(uuid)')
              and position('_portable_precheckout_stop_reason' in definition) > 0
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
        )::int
        -- ... el permiso del formulario, de nadie de la API ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_intent_audience(uuid,uuid,uuid,text,text,text)')
              and position('_portable_consented_intent_reason' in definition) > 0
              and not prosecdef
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
        )::int
        -- ... la admision nativa, el arranque y la reevaluacion con intencion ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamptz,bigint,bigint,text)')
              and position('flow_engine_native_intent_double_case' in definition) > 0
              and position('flow_engine_native_intent_repeat' in definition) > 0
              and position('flow_engine_native_intent_context' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_authorize_native_tail(uuid,uuid,public.flow_engine_runs,public.recovery_cases,public.flow_controls,timestamptz)')
              and position('flow_engine_native_intent_recheck' in definition) > 0
              and position('chatwoot-opt-out-user' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.reevaluate_followup_action(uuid,text,bigint,timestamptz,boolean,text,text,timestamptz,text,boolean,boolean,boolean,boolean,boolean)')
              and position('flow_engine_native_intent_reevaluation' in definition) > 0
              and position('flow_engine_native_intent_close' in definition) > 0
              and not prosecdef
        )::int
        -- ... y la tabla del resultado por envio, con RLS.
        + (
            select count(*) = 1
            from pg_class c
            where c.oid = to_regclass('public.flow_engine_native_intent_admissions')
              and c.relrowsecurity
        )::int,
        7,
        'flow_engine_native_intent'
    union all
    select
        '20261101000200',
        '20261101000200_flow_engine_native_silence_v1.sql',
        -- El seguimiento a 24 h nativo (E-251, P22-2): la reserva nativa,
        -- security definer, solo de service_role, derivada de la portable ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.claim_flow_engine_silence_v1(uuid,integer,text,bigint,bigint,bigint,text,text,text,text,text,text,text,bigint,bigint,integer,text,timestamptz)')
              and position('reserve_portable_checkout_issuance_v2' in definition) > 0
              and position('flow_engine_native_silence_gate: end' in definition) > 0
              and position('flow_engine_native_silence_authorization' in definition) > 0
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... la barrera del legado en la portable ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.claim_portable_conversation_followup_v1(bigint,bigint,bigint,text,text,text,text,text,text,text,bigint,bigint,integer,text,timestamptz)')
              and position('flow_engine_native_silence_barrier: end' in definition) > 0
              and position('flow_engine_native_silence_legacy_replay' in definition) > 0
        )::int
        -- ... el disparador y lo que ejecuta el motor nativo ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_unsupported(jsonb)')
              and position('flow_engine_native_silence_shape' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_trigger(jsonb)')
              and position('flow_engine_native_silence_trigger' in definition) > 0
        )::int
        -- ... la simulacion y las ventas ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.read_flow_engine_native_trigger_counts_v1(jsonb,text,text,timestamptz)')
              and position('flow_engine_native_silence_counts: end' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.read_flow_sales_v1(jsonb,timestamptz)')
              and position('flow_engine_native_silence_sales_link: end' in definition) > 0
        )::int
        -- ... y la corrida en la fila del seguimiento.
        + (
            select count(*) = 1
            from pg_attribute a
            where a.attrelid = to_regclass('public.conversation_followup_events')
              and a.attname = 'flow_id'
              and not a.attisdropped
        )::int,
        7,
        'flow_engine_native_silence'
    union all
    select
        '20261101000300',
        '20261101000300_followup_stops_after_last_touch_and_pending_payment_v1.sql',
        -- Los frenos del seguimiento con cupon despues de Z y con una ficha
        -- vigente (E-263, F-149 y F-150): el mismo bloque en la portable ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.claim_portable_conversation_followup_v1(bigint,bigint,bigint,text,text,text,text,text,text,text,bigint,bigint,integer,text,timestamptz)')
              and position('followup_stops_after_last_touch_and_pending_payment: end' in definition) > 0
              and position('blocked_after_last_touch' in definition) > 0
              and position('blocked_pending_payment' in definition) > 0
        )::int
        -- ... y en la nativa.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.claim_flow_engine_silence_v1(uuid,integer,text,bigint,bigint,bigint,text,text,text,text,text,text,text,bigint,bigint,integer,text,timestamptz)')
              and position('followup_stops_after_last_touch_and_pending_payment: end' in definition) > 0
              and position('blocked_after_last_touch' in definition) > 0
              and position('blocked_pending_payment' in definition) > 0
        )::int,
        2,
        'followup_stops_after_last_touch_and_pending_payment'
    union all
    select
        '20261102000100',
        '20261102000100_recovery_coupon_by_reply_v1.sql',
        -- La respuesta escrita a A2 reactiva el cupon como el boton, y el
        -- agente lee el cupon vigente (E-267): las dos funciones nuevas,
        -- definer y solo de service_role ...
        (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public.request_recovery_renewal_by_reply_v1(bigint,bigint,bigint,bigint,text,timestamptz)'),
                to_regprocedure('public.get_recovery_coupon_for_conversation_v1(bigint,bigint,bigint,text)')
            )
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... la renovacion delega en la del boton ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.request_recovery_renewal_by_reply_v1(bigint,bigint,bigint,bigint,text,timestamptz)')
              and position('public.request_recovery_renewal_v1(' in definition) > 0
              and position('reply_before_last_touch' in definition) > 0
        )::int
        -- ... y la lectura cuenta solo un cupon que salio en un mensaje nuestro.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_recovery_coupon_for_conversation_v1(bigint,bigint,bigint,text)')
              and position('public.recovery_coupon_was_delivered(coupon.id)' in definition) > 0
              and position('renewal_in_progress' in definition) > 0
        )::int,
        3,
        'recovery_coupon_by_reply'
    union all
    select
        '20261102000200',
        '20261102000200_meta_template_requests_v1.sql',
        -- Las solicitudes de plantilla de Meta (E-268, F-146 partes 1 y 2): las
        -- dos tablas, con RLS ...
        (
            select count(*) = 2
            from pg_class c
            where c.oid in (to_regclass('public.meta_template_requests'),
                            to_regclass('public.meta_template_request_events'))
              and c.relrowsecurity
        )::int
        -- ... un nombre con su idioma una sola vez y el recorrido de estados ...
        + exists(select 1 from indexes where indexname = 'meta_template_requests_name_once')::int
        + exists(select 1 from triggers where tgname = 'meta_template_requests_validate')::int
        -- ... las cuatro del agente: security definer, search_path fijo y solo
        -- su rol (los roles solo se nombran adentro de to_regrole) ...
        + (
            select count(*) = 4
            from functions
            where oid in (
                to_regprocedure('public.save_meta_template_request_draft_v1(jsonb,uuid,integer,jsonb,text,uuid,text,text)'),
                to_regprocedure('public.record_meta_template_request_validation_v1(jsonb,uuid,integer,jsonb,jsonb,jsonb,jsonb,text)'),
                to_regprocedure('public.get_meta_template_request_v1(jsonb,uuid)'),
                to_regprocedure('public.list_meta_template_requests_v1(jsonb,boolean,integer)')
            )
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
              and coalesce(has_function_privilege(to_regrole('automation_expert_change'), oid, 'EXECUTE'), false)
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
              and not has_function_privilege('service_role', oid, 'EXECUTE')
        )::int
        -- ... las cinco de la pagina, solo para su rol ...
        + (
            select count(*) = 5
            from functions
            where oid in (
                to_regprocedure('public.approver_get_meta_template_request_v1(jsonb,text,uuid)'),
                to_regprocedure('public.approver_approve_meta_template_request_v1(jsonb,text,uuid,text)'),
                to_regprocedure('public.approver_discard_meta_template_request_v1(jsonb,text,uuid,text)'),
                to_regprocedure('public.approver_begin_meta_template_send_v1(jsonb,text,uuid,text,integer)'),
                to_regprocedure('public.approver_record_meta_template_sent_v1(jsonb,text,uuid,text,text,text,text)')
            )
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
              and coalesce(has_function_privilege(to_regrole('flow_change_approver'), oid, 'EXECUTE'), false)
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
              and not has_function_privilege('service_role', oid, 'EXECUTE')
        )::int
        -- ... y la del sondeo, solo para service_role.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.record_meta_template_status_v1(jsonb,uuid,text,text,text,text,boolean)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        6,
        'meta_template_requests'
    union all
    select
        '20261102000300',
        '20261102000300_flow_engine_native_silence_sweep_v1.sql',
        -- Lo que lee el barrido del seguimiento a 24 h nativo (E-269): los
        -- silencios del agente que corren, con su definicion y su cohorte.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.read_flow_engine_native_silences_v1(jsonb)')
              and prosecdef
              and position('flow_engine_native_silence_sweep_trigger_guard' in definition) > 0
        )::int,
        1,
        'flow_engine_native_silence_sweep'
    union all
    select
        '20261102000400',
        '20261102000400_identity_recycle_v1.sql',
        -- El reciclado de un telefono de prueba (E-270, F-147 PR 1): las tres
        -- tablas, con RLS ...
        (
            select count(*) = 3
            from pg_class c
            where c.oid in (to_regclass('public.identity_recycles'),
                            to_regclass('public.identity_recycle_rows'),
                            to_regclass('public.identity_recycle_activity'))
              and c.relrowsecurity
        )::int
        -- ... la excepcion con nombre en las dos funciones de inmutabilidad ...
        + (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public.protect_hotmart_purchase_intent_correlation()'),
                to_regprocedure('public.protect_hotmart_cart_source_event()')
            )
              and position('identity_recycle_v1: begin' in definition) > 0
              and position('public._identity_recycle_allows(' in definition) > 0
        )::int
        -- ... las cuatro de la pagina, solo para su rol (nunca el del agente) ...
        + (
            select count(*) = 4
            from functions
            where oid in (
                to_regprocedure('public.approver_identity_recycle_preview_v1(jsonb,text,text,text,boolean)'),
                to_regprocedure('public.approver_identity_recycle_apply_v1(jsonb,text,text,text,boolean,text)'),
                to_regprocedure('public.approver_get_identity_recycle_v1(jsonb,text,uuid)'),
                to_regprocedure('public.approver_identity_recycle_undo_v1(jsonb,text,uuid)')
            )
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
              and coalesce(has_function_privilege(to_regrole('flow_change_approver'), oid, 'EXECUTE'), false)
              and not coalesce(has_function_privilege(to_regrole('automation_expert_change'), oid, 'EXECUTE'), false)
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
              and not has_function_privilege('service_role', oid, 'EXECUTE')
        )::int
        -- ... la purga, solo para service_role ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.purge_identity_recycles_v1()')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... y las ids de prueba, para nadie de la API.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.test_activity_ids_v1()')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
              and not has_function_privilege('service_role', oid, 'EXECUTE')
        )::int,
        5,
        'identity_recycle'
    union all
    select
        '20261103000500',
        '20261103000500_meta_delivery_rejections_v1.sql',
        -- Los rechazos de Meta y el unico reintento del 131049 (E-284): la
        -- tabla, con RLS y sin lectura para la API ...
        (
            select count(*) = 1
            from pg_class c
            where c.oid = to_regclass('public.meta_delivery_rejections')
              and c.relrowsecurity
              and not has_table_privilege('anon', c.oid, 'SELECT')
              and not has_table_privilege('authenticated', c.oid, 'SELECT')
        )::int
        -- ... las seis funciones, solo para service_role ...
        + (
            select count(*) = 6
            from functions
            where oid in (
                to_regprocedure('public.record_meta_delivery_rejection_v1(bigint,bigint,bigint,bigint,text,text,text,timestamptz,bigint,boolean,timestamptz)'),
                to_regprocedure('public.list_due_meta_first_touch_retries_v1(bigint,integer,integer,timestamptz)'),
                to_regprocedure('public.claim_meta_first_touch_retry_v1(bigint,bigint,text,text,integer,timestamptz)'),
                to_regprocedure('public.settle_meta_first_touch_retry_v1(uuid,text,bigint,text,timestamptz)'),
                to_regprocedure('public.mark_meta_delivery_rejection_notified_v1(uuid,timestamptz)'),
                to_regprocedure('public.block_meta_first_touch_retry_v1(uuid,text,timestamptz)')
            )
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... el cierre del 131026 adentro del registro ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.record_meta_delivery_rejection_v1(bigint,bigint,bigint,bigint,text,text,text,timestamptz,bigint,boolean,timestamptz)')
              and position('meta_131026_unreachable' in definition) > 0
        )::int
        -- ... y la vista para contar por plantilla.
        + (to_regclass('public.meta_delivery_rejection_counts_v1') is not null)::int,
        4,
        'meta_delivery_rejections'
    union all
    select
        '20261103000600',
        '20261103000600_flow_approval_history_v1.sql',
        -- El historial de la pagina de aprobacion (E-295): las dos lecturas,
        -- solo para flow_change_approver ...
        (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public.approver_list_flow_changes_v1(jsonb,text,uuid,integer)'),
                to_regprocedure('public.approver_read_flow_change_record_v1(jsonb,text,uuid)')
            )
              and prosecdef
              and coalesce(has_function_privilege(to_regrole('flow_change_approver'), oid, 'EXECUTE'), false)
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... la lista por cursor, sin el para que ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.approver_list_flow_changes_v1(jsonb,text,uuid,integer)')
              and position('flow_approval_history_parameters_invalid' in definition) > 0
              and position('p.purpose' in definition) = 0
        )::int
        -- ... y la interna de las versiones, para nadie de la API.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_approval_published_versions(uuid)')
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        3,
        'flow_approval_history'
    union all
    select
        '20261103000700',
        '20261103000700_customer_status_v1.sql',
        -- Si la persona ya es cliente (E-297): la lectura, solo para
        -- service_role ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_customer_status_v1(text,text[],bigint,bigint,bigint,text)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... con sus tres fuentes y los reembolsos por la transaccion.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_customer_status_v1(text,text[],bigint,bigint,bigint,text)')
              and position('invalid_customer_status_input' in definition) > 0
              and position('this_conversation_links' in definition) > 0
              and position('person_emails' in definition) > 0
              and position('PURCHASE_CHARGEBACK' in definition) > 0
        )::int,
        2,
        'customer_status'
    union all
    select
        '20261103000900',
        '20261103000900_flow_engine_native_payment_failure_branches_v1.sql',
        -- Las ramas del pago rechazado nativo (E-306): los datos y el registro,
        -- solo para service_role ...
        (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public.get_flow_engine_native_payment_failure_context_v1(uuid,text,bigint,timestamptz)'),
                to_regprocedure('public.record_flow_engine_native_branch_v1(uuid,uuid,text,bigint,integer,timestamptz)')
            )
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... el contexto del paso con sus ramas ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.flow_engine_execution_context_v1(uuid)')
              and position('flow_engine_native_payment_failure_branches' in definition) > 0
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
        )::int
        -- ... y la forma, el compilador y la reserva del link, con su marca.
        + (
            select count(*) = 3
            from functions
            where oid in (
                to_regprocedure('public._flow_engine_native_unsupported(jsonb)'),
                to_regprocedure('public._flow_engine_compile_policy_core(jsonb,text,integer,text,text)'),
                to_regprocedure('public.reserve_recovery_checkout_issuance_v1(uuid,text,bigint,uuid,text,timestamptz)')
            )
              and position('flow_engine_native_payment_failure' in definition) > 0
        )::int,
        3,
        'flow_engine_native_payment_failure_branches'
    union all
    select
        '20261103001000',
        '20261103001000_handoff_wait_alerts_v1.sql',
        -- El aviso de derivaciones sin atender (E-309): una lectura, solo para
        -- service_role ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.list_unattended_human_handoffs_v1(bigint,bigint,timestamptz,integer)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... que mira solo las derivaciones sin atender.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.list_unattended_human_handoffs_v1(bigint,bigint,timestamptz,integer)')
              and position('handoff_wait_alerts' in definition) > 0
              and position('attended_at is null' in definition) > 0
        )::int,
        2,
        'handoff_wait_alerts'
    union all
    select
        '20261103001300',
        '20261103001300_flow_engine_native_segment_label_v1.sql',
        -- La etiqueta de un segmento en un flujo nativo (E-316): la forma nativa
        -- con su marca, sin perder la de las ramas del pago rechazado.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_unsupported(jsonb)')
              and position('flow_engine_native_segment_label' in definition) > 0
              and position('flow_engine_native_payment_failure_branches' in definition) > 0
        )::int,
        1,
        'flow_engine_native_segment_label'
    union all
    select
        '20261103001500',
        '20261103001500_segment_entry_answers_v1.sql',
        -- Lo que contesto cada conversacion a la pregunta de entrada de una
        -- campana (E-317): la tabla, con RLS y sin lectura para la API ...
        (
            select count(*) = 1
            from pg_class c
            where c.oid = to_regclass('public.segment_entry_answers')
              and c.relrowsecurity
              and not has_table_privilege('anon', c.oid, 'SELECT')
              and not has_table_privilege('authenticated', c.oid, 'SELECT')
        )::int
        -- ... y las dos funciones, solo para service_role.
        + (
            select count(*) = 2
            from functions
            where oid in (
                to_regprocedure('public.record_segment_entry_answer_v1(bigint,bigint,bigint,text,text,timestamptz)'),
                to_regprocedure('public.get_segment_entry_answers_v1(bigint,bigint,bigint)')
            )
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        2,
        'segment_entry_answers'
    union all
    select
        '20261103001700',
        '20261103001700_flow_engine_native_campaign_origin_v1.sql',
        -- El origen de un recorrido nativo para la campana por landing (E-321):
        -- una lectura, solo para service_role ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.flow_engine_native_campaign_origin_v1(uuid)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... que solo da la landing de una intencion real.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.flow_engine_native_campaign_origin_v1(uuid)')
              and position('flow_engine_native_campaign_origin' in definition) > 0
              and position('provider_observed' in definition) > 0
        )::int,
        2,
        'flow_engine_native_campaign_origin'
    union all
    select
        '20261106000100',
        '20261106000100_recovery_case_segment_coupon_close_v1.sql',
        -- El cierre del caso por el cupon de una campana (E-339): una RPC, solo
        -- para service_role ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.close_recovery_case_segment_coupon_v1(uuid,uuid,text,bigint,timestamptz)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... que cancela el caso con su motivo, por la finalizacion de hoy.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.close_recovery_case_segment_coupon_v1(uuid,uuid,text,bigint,timestamptz)')
              and position('recovery_case_segment_coupon_close' in definition) > 0
              and position('_finalize_followup_delivery_attempt' in definition) > 0
        )::int,
        2,
        'recovery_case_segment_coupon_close'
    union all
    select
        '20261107000100',
        '20261107000100_meta_account_hold_retry_v1.sql',
        -- El rechazo de la cuenta espera a que la cuenta vuelva (E-348, P-33):
        -- la tabla, con RLS y sin lectura para la API ...
        (
            select count(*) = 1
            from pg_class c
            where c.oid = to_regclass('public.meta_account_holds')
              and c.relrowsecurity
              and not has_table_privilege('anon', c.oid, 'SELECT')
              and not has_table_privilege('authenticated', c.oid, 'SELECT')
        )::int
        -- ... la marca de prendido, tambien sin lectura para la API ...
        + (
            select count(*) = 1
            from pg_class c
            where c.oid = to_regclass('public.meta_account_hold_activations')
              and c.relrowsecurity
              and not has_table_privilege('anon', c.oid, 'SELECT')
              and not has_table_privilege('authenticated', c.oid, 'SELECT')
        )::int
        -- ... las ocho funciones, solo para service_role ...
        + (
            select count(*) = 8
            from functions
            where oid in (
                to_regprocedure('public.mark_meta_account_hold_enabled_v1(bigint,timestamptz,timestamptz,integer)'),
                to_regprocedure('public.hold_meta_account_rejection_v1(uuid,integer,timestamptz)'),
                to_regprocedure('public.release_meta_account_holds_v1(bigint,text[],timestamptz,timestamptz)'),
                to_regprocedure('public.list_due_meta_account_hold_retries_v1(bigint,integer,timestamptz)'),
                to_regprocedure('public.claim_meta_account_hold_retry_v1(bigint,bigint,text,text,text[],timestamptz)'),
                to_regprocedure('public.settle_meta_account_hold_retry_v1(uuid,text,bigint,text,timestamptz)'),
                to_regprocedure('public.block_meta_account_hold_retry_v1(uuid,text,timestamptz)'),
                to_regprocedure('public.requeue_meta_account_hold_v1(bigint,bigint,bigint,timestamptz)')
            )
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... y la reserva con las barreras del reintento del 131049.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.claim_meta_account_hold_retry_v1(bigint,bigint,text,text,text[],timestamptz)')
              and position('purchase_already_approved' in definition) > 0
              and position('blocked_pending_handoff' in definition) > 0
              and position('contact_opt_out_events' in definition) > 0
        )::int,
        4,
        'meta_account_hold_retry'
    union all
    select
        '20261108000100',
        '20261108000100_flow_store_route_executor_v1.sql',
        -- El almacen dice quien ejecuta cada flujo (E-353): una clave mas en la lectura.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.read_flow_store_v1(jsonb)')
              and position('flow_store_route_executor' in definition) > 0
        )::int,
        1,
        'flow_store_route_executor'
    union all
    select
        '20261108004100',
        '20261108004100_flow_change_publish_native_version_guard_v1.sql',
        -- La base no publica una version nativa que el motor no ejecuta (E-357): el chequeo de _flow_change_publish.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_change_publish(text,text,uuid,text,jsonb)')
              and position('flow_change_publish_native_version_guard' in definition) > 0
        )::int,
        1,
        'flow_change_publish_native_version_guard'
    union all
    select
        '20261108005000',
        '20261108005000_agent_campaigns_v1.sql',
        -- Las campanas del Automation Expert como dato (E-355, agent-campaigns-v1):
        -- las dos tablas, con RLS y sin lectura para la API ...
        (
            select count(*) = 2
            from pg_class c
            where c.oid in (to_regclass('public.agent_campaigns'), to_regclass('public.agent_campaign_events'))
              and c.relrowsecurity
              and not has_table_privilege('anon', c.oid, 'SELECT')
              and not has_table_privilege('authenticated', c.oid, 'SELECT')
        )::int
        -- ... una sola viva por instancia ...
        + (
            select count(*) = 1
            from pg_indexes
            where schemaname = 'public'
              and indexname = 'agent_campaigns_one_live'
              and indexdef like '%status = ''publicada''%'
        )::int
        -- ... y publicar solo desde la pagina, con su rol.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.approver_publish_agent_campaign_v1(jsonb,text,uuid,text,text)')
              and prosecdef
              and case when to_regrole('flow_change_approver') is null then false
                       else has_function_privilege('flow_change_approver', oid, 'EXECUTE') end
              and case when to_regrole('automation_expert_change') is null then true
                       else not has_function_privilege('automation_expert_change', oid, 'EXECUTE') end
              and not has_function_privilege('anon', oid, 'EXECUTE')
        )::int,
        3,
        'agent_campaigns'
    union all
    select
        '20261109000100',
        '20261109000100_meta_template_request_notices_v1.sql',
        -- El sondeo de Meta y el aviso en el hilo (E-361, F-146 parte 4):
        -- la tabla de avisos, con RLS y sin lectura para la API ...
        (
            select count(*) = 1
            from pg_class c
            where c.oid = to_regclass('public.meta_template_request_notices')
              and c.relrowsecurity
              and not has_table_privilege('anon', c.oid, 'SELECT')
              and not has_table_privilege('authenticated', c.oid, 'SELECT')
        )::int
        -- ... el hilo en la solicitud ...
        + (
            select count(*) = 2
            from information_schema.columns
            where table_schema = 'public'
              and table_name = 'meta_template_requests'
              and column_name in ('notify_slack_channel', 'notify_slack_thread_ts')
        )::int
        -- ... y reclamar avisos, solo para service_role.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.claim_meta_template_notices_v1(jsonb,integer)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
        )::int,
        3,
        'meta_template_request_notices'
    union all
    select
        '20261110000500',
        '20261110000500_campaign_offer_checkout_issuance_v1.sql',
        -- La oferta de la campana en el link del agente (E-410): la reserva por
        -- oferta, definer con el search_path fijo, que elige la oferta pedida
        -- y la deja como 'campaign' ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure(
                'public.reserve_portable_checkout_issuance_for_offer_v1(uuid,text,bigint,bigint,bigint,text,text,text,text,text,timestamptz)'
            )
              and prosecdef
              and array_to_string(proconfig, ',') =
                  'search_path=pg_catalog, public, pg_temp'
              and position('for_offer: la oferta es la de la campana' in definition) > 0
              and position('offer.offer_code = p_offer_code' in definition) > 0
              and position('''blocked_campaign_offer''' in definition) > 0
              and position('v_offer_resolution := ''campaign''' in definition) > 0
              and position('replay_offer.offer_code = p_offer_code' in definition) > 0
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... la columna con la clave de la campana y su regla ...
        + (
            select count(*) = 2
            from pg_catalog.pg_constraint
            where conrelid = to_regclass('public.checkout_link_issuances')
              and conname in (
                  'checkout_link_issuances_campaign_ref_shape',
                  'checkout_link_issuances_campaign_ref_iff_campaign'
              )
        )::int
        -- ... y la columna entre las inmutables.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.protect_checkout_link_issuance()')
              and position('old.campaign_ref is distinct from new.campaign_ref' in definition) > 0
        )::int,
        3,
        'campaign_offer_checkout_issuance'
    union all
    select
        '20261111000100',
        '20261111000100_close_recovery_case_without_pending_touch_v1.sql',
        -- El caso se cierra cuando su ultimo toque termina sin salir (E-423):
        -- el cierre, privado, sin ejecucion para ningun rol de la API ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._close_recovery_case_without_pending_touch_v1(uuid,text,timestamptz)')
              and not prosecdef
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... y el envoltorio publico que lo llama, todavia de service_role.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.finalize_followup_delivery_attempt(uuid,uuid,text,bigint,text,text,uuid,text,timestamptz,timestamptz,timestamptz)')
              and prosecdef
              and position('_close_recovery_case_without_pending_touch_v1' in definition) > 0
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
        )::int,
        2,
        'close_recovery_case_without_pending_touch'
    union all
    select
        '20261111000200',
        '20261111000200_pending_cancel_keeps_first_contact_v1.sql',
        -- Un pago pendiente que se cancela no clasifica la intencion (E-423):
        -- la rama del correlador portable, que sigue siendo security definer.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._correlate_portable_hotmart_purchase_intent(uuid)')
              and prosecdef
              and position('pending_cancel_keeps_first_contact' in definition) > 0
              and position('payment_failure_refusal_kind' in definition) > 0
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        1,
        'pending_cancel_keeps_first_contact'
    union all
    select
        '20261112200000',
        '20261112200000_read_results_v1.sql',
        -- Los numeros del tablero (E-507): una lectura de solo service_role.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.read_results_v1(timestamptz,timestamptz,text,text[],integer,integer)')
              and prosecdef
              and position('venta_recuperada_v1' in definition) > 0
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        1,
        'read_results'
    union all
    select
        '20261112210000',
        '20261112210000_e483_native_multitouch_v1.sql',
        -- El motor nativo manda hasta tres toques (E-483): la forma del carrito
        -- con sus tres ranuras ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_steps(text)')
              and position('native_touch_3' in definition) > 0
        )::int
        -- ... y lo que abre la base, con la marca.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_unsupported(jsonb)')
              and position('e483_native_multitouch: end' in definition) > 0
        )::int,
        2,
        'e483_native_multitouch'
    union all
    select
        '20261112210100',
        '20261112210100_e483_native_cancel_in_flight_v1.sql',
        -- en_curso: cancelar en un flujo nativo (E-483, C8): la funcion que
        -- cancela lo que espera ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_change_cancel_in_flight_v1(uuid,integer,uuid,timestamptz)')
              and position('cambio_de_version' in definition) > 0
        )::int
        -- ... la forma que acepta cancelar ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_change_items_are_valid(jsonb)')
              and position('e483_native_cancel_in_flight' in definition) > 0
        )::int
        -- ... y la publicacion que la llama solo en un nativo.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_change_publish(text,text,uuid,text,jsonb)')
              and position('e483_native_cancel_in_flight: end (los chequeos)' in definition) > 0
        )::int,
        3,
        'e483_native_cancel_in_flight'
    union all
    select
        '20261112210200',
        '20261112210200_e483_native_priority_wins_v1.sql',
        -- prioridad.le_gana_a en un flujo nativo (E-483, C7): la funcion que
        -- corta los recorridos a los que el que arranca le gana ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_priority_wins_v1(uuid,uuid,timestamptz)')
              and position('le_gana_otro_flujo' in definition) > 0
        )::int
        -- ... y la admision que la llama solo si el bridge lo pide.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_flow_engine_event_v1(jsonb,jsonb)')
              and position('e483_native_priority_wins: end' in definition) > 0
        )::int,
        2,
        'e483_native_priority_wins'
    union all
    select
        '20261112210300',
        '20261112210300_e483_native_condition_after_send_v1.sql',
        -- el pago rechazado completo en el nativo (E-483, C3): el camino de
        -- cada rama y sus caminos ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_payment_failure_path_shape(jsonb)')
              and position('e483_native_condition_after_send' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_payment_failure_paths(jsonb)')
        )::int
        -- ... las ramas, el compilador ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_payment_failure_branches(jsonb)')
              and position('e483_native_condition_after_send' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_compile_policy_core(jsonb,text,integer,text,text)')
              and position('e483_native_condition_after_send' in definition) > 0
        )::int
        -- ... y el contexto del toque siguiente, de la rama elegida.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.flow_engine_execution_context_v1(uuid)')
              and position('e483_native_condition_after_send: end' in definition) > 0
        )::int,
        5,
        'e483_native_condition_after_send'
    union all
    select
        '20261112210400',
        '20261112210400_e483_payment_failure_by_phone_v1.sql',
        -- el pago rechazado sin formulario de una oferta de campana (E-483,
        -- pieza PF): el permiso del telefono de Hotmart ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_payment_failure_phone_audience(uuid,uuid,text,text,text)')
              and position('e483_payment_failure_by_phone' in definition) > 0
        )::int
        -- ... la lista de ofertas que manda el bridge ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_flow_engine_event_v1(jsonb,jsonb)')
              and position('e483_payment_failure_by_phone_offers_reset' in definition) > 0
        )::int
        -- ... la admision que la usa ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamptz,bigint,bigint,text)')
              and position('e483_payment_failure_by_phone_permission: end' in definition) > 0
        )::int
        -- ... y la puerta que mira la baja antes de cada envio.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_authorize_native_tail(uuid,uuid,public.flow_engine_runs,public.recovery_cases,public.flow_controls,timestamptz)')
              and position('e483_payment_failure_by_phone_recheck: end' in definition) > 0
        )::int,
        4,
        'e483_payment_failure_by_phone'
    union all
    select
        '20261112210500',
        '20261112210500_e483_native_personal_coupon_v1.sql',
        -- el cupon propio por persona en el nativo (E-483, C2): el ordinal del
        -- primer envio nativo y la lectura del bridge ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_first_coupon_ordinal(uuid)')
              and position('e483_native_personal_coupon' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_flow_engine_native_step_coupon_v1(uuid)')
              and position('e483_native_personal_coupon' in definition) > 0
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
        )::int
        -- ... las ranuras con cupon y el compilador ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_steps(text)')
              and position('e483_native_personal_coupon' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_compile_policy_core(jsonb,text,integer,text,text)')
              and position('e483_native_personal_coupon: end' in definition) > 0
        )::int
        -- ... lo que abre la base, la siembra del cupon y el link.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_unsupported(jsonb)')
              and position('e483_native_personal_coupon: end' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.claim_due_recovery_coupons_v1(timestamptz,text,integer,text,interval,interval,numeric,integer)')
              and position('e483_native_personal_coupon: end' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.reserve_recovery_checkout_issuance_v1(uuid,text,bigint,uuid,text,timestamptz)')
              and position('e483_native_personal_coupon' in definition) > 0
        )::int,
        7,
        'e483_native_personal_coupon'
    union all
    select
        '20261112210600',
        '20261112210600_e483_native_audience_source_v1.sql',
        -- el evento de un disparo por audiencia en el nativo (E-483, para
        -- E-484): la admision de una persona de la lista, atada a su flujo ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_admit_native_audience_v1(jsonb,jsonb)')
              and position('e483_native_audience_admission' in definition) > 0
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
        )::int
        -- ... la entrada que la llama solo con la clave del bridge ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_flow_engine_event_v1(jsonb,jsonb)')
              and position('e483_native_audience_admit: end' in definition) > 0
        )::int
        -- ... el disparador, la forma y lo que abre la base ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_trigger(jsonb)')
              and position('e483_native_audience_trigger' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_steps(text)')
              and position('e483_native_audience_steps' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_unsupported(jsonb)')
              and position('e483_native_audience_multitouch' in definition) > 0
        )::int
        -- ... el permiso de la audiencia en la admision ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamptz,bigint,bigint,text)')
              and position('e483_native_audience_permission: end' in definition) > 0
        )::int
        -- ... y la compra como salida en la reevaluacion.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._portable_case_purchase_stop_reason(uuid)')
              and position('e483_native_audience_case' in definition) > 0
        )::int,
        7,
        'e483_native_audience_source'
    union all
    select
        '20261112220000',
        '20261112220000_flow_audience_triggers_v1.sql',
        -- El disparo por audiencia y su lista congelada (E-484): las dos tablas
        -- cerradas, con RLS ...
        (
            select count(*) = 2
            from pg_catalog.pg_class c
            where c.oid in (to_regclass('public.flow_audience_occurrences'), to_regclass('public.flow_audience_members'))
              and c.relrowsecurity
              and not has_table_privilege('anon', c.oid, 'SELECT')
        )::int
        -- ... y las siete del bridge, solo de service_role y security definer.
        + (
            select count(*) = 7
            from functions
            where oid in (
                to_regprocedure('public.read_flow_audience_flows_v1(jsonb)'),
                to_regprocedure('public.read_flow_audience_candidates_v1(jsonb,uuid,integer,integer)'),
                to_regprocedure('public.materialize_flow_audience_occurrence_v1(jsonb,uuid,integer,jsonb,jsonb)'),
                to_regprocedure('public.brake_flow_audience_occurrence_v1(uuid,text)'),
                to_regprocedure('public.release_flow_audience_members_v1(uuid,timestamptz,integer)'),
                to_regprocedure('public.settle_flow_audience_member_v1(uuid,uuid,text)'),
                to_regprocedure('public.read_flow_audience_occurrences_v1(jsonb,integer)')
            )
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        2,
        'flow_audience_triggers'
    union all
    select
        '20261112230000',
        '20261112230000_e483_native_person_cap_v1.sql',
        -- El tope por persona del nativo (E-483, C6): el bloque en la autorizacion
        -- nativa ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_authorize_native_tail(uuid,uuid,public.flow_engine_runs,public.recovery_cases,public.flow_controls,timestamptz)')
              and position('e483_native_person_cap: end' in definition) > 0
        )::int
        -- ... el cierre de terminado con el motivo de la autorizacion ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.mark_flow_engine_request_started_v1(uuid,uuid,text,bigint,timestamptz)')
              and position('e483_native_person_cap' in definition) > 0
        )::int
        -- ... y la v2 del arranque, solo de service_role y security definer.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.mark_flow_engine_request_started_v2(uuid,uuid,text,bigint,timestamptz,jsonb)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        3,
        'e483_native_person_cap'
    union all
    select
        '20261113200000',
        '20261113200000_e528_native_payment_slip_v1.sql',
        -- La ficha de OXXO nativa (E-528, C4): el disparador ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_trigger(jsonb)')
              and position('e528_native_payment_slip_trigger' in definition) > 0
        )::int
        -- ... la secuencia de una ficha en la admision ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamptz,bigint,bigint,text)')
              and position('e528_native_payment_slip_sequence' in definition) > 0
        )::int
        -- ... la espera anclada en el compilador ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_compile_policy_core(jsonb,text,integer,text,text)')
              and position('e528_native_payment_slip_wait' in definition) > 0
        )::int
        -- ... y la lectura de la ficha, solo de service_role y security definer.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_flow_engine_native_payment_slip_context_v1(uuid,text,bigint,timestamptz)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        4,
        'e528_native_payment_slip'
    union all
    select
        '20261114000100',
        '20261114000100_identity_link_decider_v1.sql',
        -- El correlador que decide solo (E-536, bloque A): la decision append-only ...
        (
            select count(*) = 1
            from pg_class
            where oid = to_regclass('public.identity_link_decisions')
              and relrowsecurity
        )::int
        -- ... la intencion del carrito en el planificador del legado ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.plan_lancemos_pilot_cart_recovery(uuid,uuid,text,text,text,text,integer,timestamptz,bigint,bigint,text,text,integer)')
              and position('identity_link_decider' in definition) > 0
        )::int
        -- ... el permiso con la atadura vigente ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._portable_consented_intent_reason(uuid,uuid,text)')
              and position('identity_link_decider' in definition) > 0
        )::int
        -- ... y la decision, solo de service_role y security definer.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.complete_identity_link_decision_v1(uuid,uuid,bigint,text,text,text,text,text,text,text[],text,text)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        4,
        'identity_link_decider'
    union all
    select
        '20261114000150',
        '20261114000150_identity_link_question_v1.sql',
        -- La pregunta del correlador (E-536, bloque B): la cola de la pregunta ...
        (
            select count(*) = 1
            from pg_class
            where oid = to_regclass('public.identity_link_questions')
              and relrowsecurity
        )::int
        -- ... y la respuesta, solo de service_role y security definer.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.record_identity_link_answer_v1(text,text,bigint,text,bigint)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        2,
        'identity_link_question'
    union all
    select
        '20261114000300',
        '20261114000300_hotmart_unknown_offers_v1.sql',
        -- Las ofertas huerfanas de Hotmart (E-565): el registro con RLS ...
        (
            select count(*) = 1
            from pg_class
            where oid = to_regclass('public.hotmart_unknown_offers')
              and relrowsecurity
        )::int
        -- ... el conteo idempotente con RLS ...
        + (
            select count(*) = 1
            from pg_class
            where oid = to_regclass('public.hotmart_unknown_offer_refs')
              and relrowsecurity
        )::int
        -- ... y el registro, solo de service_role y security definer.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.record_hotmart_unknown_offer_v1(text,bigint,text,text,text,text,text,uuid)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        3,
        'hotmart_unknown_offers'
    union all
    select
        '20261115000100',
        '20261115000100_agent_products_v1.sql',
        -- El producto que suma el Automation Expert como dato (E-569, product-card-v1):
        -- las dos tablas, con RLS y sin lectura para la API ...
        (
            select count(*) = 2
            from pg_class c
            where c.oid in (to_regclass('public.agent_products'), to_regclass('public.agent_product_events'))
              and c.relrowsecurity
              and not has_table_privilege('anon', c.oid, 'SELECT')
              and not has_table_privilege('authenticated', c.oid, 'SELECT')
        )::int
        -- ... una sola version publicada por producto ...
        + (
            select count(*) = 1
            from pg_indexes
            where schemaname = 'public'
              and indexname = 'agent_products_one_live_per_key'
              and indexdef like '%status = ''publicada''%'
        )::int
        -- ... y proponer solo con el rol del agente, nunca con service_role.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.save_agent_product_draft_v1(jsonb,uuid,integer,jsonb,text,jsonb,text,text)')
              and prosecdef
              and case when to_regrole('automation_expert_change') is null then true
                       else has_function_privilege('automation_expert_change', oid, 'EXECUTE') end
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
        )::int,
        3,
        'agent_products'
    union all
    select
        '20261115000200',
        '20261115000200_agent_products_publish_v1.sql',
        -- Publicar con siembra, pausar y cerrar el producto del AE; una campana viva por producto (E-575,
        -- product-card-v1 §7): publicar solo desde la pagina, con su rol ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.approver_publish_agent_product_v1(jsonb,text,uuid,text,text)')
              and prosecdef
              and case when to_regrole('flow_change_approver') is null then false
                       else has_function_privilege('flow_change_approver', oid, 'EXECUTE') end
              and case when to_regrole('automation_expert_change') is null then true
                       else not has_function_privilege('automation_expert_change', oid, 'EXECUTE') end
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
        )::int
        -- ... la lectura en vivo, solo para service_role ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_live_agent_products_v1(jsonb)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... y una sola campana viva por lugar (la instancia o un producto del AE).
        + (
            select count(*) = 1
            from pg_indexes
            where schemaname = 'public'
              and indexname = 'agent_campaigns_one_live'
              and indexdef like '%live_scope%'
              and indexdef like '%status = ''publicada''%'
        )::int,
        3,
        'agent_products_publish'
    union all
    select
        '20261116000100',
        '20261116000100_flow_audience_reach_v1.sql',
        -- La audiencia de hoy de un flujo de audiencia, contada (E-622): solo el rol del agente la corre ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.read_flow_audience_reach_v1(jsonb,uuid,integer)')
              and prosecdef
              and case when to_regrole('automation_expert_change') is null then true
                       else has_function_privilege('automation_expert_change', oid, 'EXECUTE') end
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... y se apoya en la lista del bridge, que sigue siendo solo de service_role.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.read_flow_audience_candidates_v1(jsonb,uuid,integer,integer)')
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and case when to_regrole('automation_expert_change') is null then true
                       else not has_function_privilege('automation_expert_change', oid, 'EXECUTE') end
        )::int,
        2,
        'flow_audience_reach'
    union all
    select
        '20261116000200',
        '20261116000200_permission_registry_v1.sql',
        -- El registro de permiso de WhatsApp (E-627, permission-registry-v1): las dos tablas con RLS ...
        (
            select count(*) = 2
            from pg_class
            where oid in (to_regclass('public.permission_notices'), to_regclass('public.permission_grants'))
              and relrowsecurity
        )::int
        -- ... las cuatro RPC solo de service_role ...
        + (
            select count(*) = 4
            from functions
            where oid in (
                to_regprocedure('public.register_permission_notice_v1(jsonb)'),
                to_regprocedure('public.close_permission_notice_v1(text,text,timestamptz)'),
                to_regprocedure('public.record_permission_grant_v1(jsonb)'),
                to_regprocedure('public.revoke_permission_grant_v1(uuid,text)'))
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int
        -- ... y la segunda rama del permiso en la admision nativa, con el permiso en la fila del recorrido.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamptz,bigint,bigint,text)')
              and definition like '%permission_registry_cart: begin%'
              and definition like '%permission_registry_payment_failure: begin%'
        )::int
        + (
            select count(*) = 1
            from information_schema.columns
            where table_schema = 'public' and table_name = 'flow_engine_native_runs'
              and column_name = 'audience_permission_grant_id'
        )::int,
        4,
        'permission_registry'
    union all
    select
        '20261117000500',
        '20261117000500_flow_engine_native_audience_recipient_v1.sql',
        -- El destinatario de un flujo nativo de audiencia (E-661): el contexto del despachador devuelve el
        -- producto del evento de un caso de audiencia ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_followup_execution_context(uuid,text,bigint,timestamptz)')
              and position('flow_engine_native_audience_recipient' in definition) > 0
              and pg_get_function_result(oid) like '%flow_engine_audience_product_ref text)'
        )::int
        -- ... y sigue siendo solo de service_role (drop y create, mismos permisos).
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_followup_execution_context(uuid,text,bigint,timestamptz)')
              and not prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        2,
        'flow_engine_native_audience_recipient'
    union all
    select
        '20261117000600',
        '20261117000600_flow_audience_repeat_counts_started_v1.sql',
        -- La repeticion de un flujo de audiencia cuenta solo a quien arranco (E-665): el armado de la lista
        -- mira open_outcome ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.materialize_flow_audience_occurrence_v1(jsonb,uuid,integer,jsonb,jsonb)')
              and position('flow_audience_repeat_counts_started' in definition) > 0
              and position('m.open_outcome is null or m.open_outcome = ''arranco''' in definition) > 0
        )::int
        -- ... y sigue siendo security definer, solo de service_role (create or replace, mismos permisos).
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.materialize_flow_audience_occurrence_v1(jsonb,uuid,integer,jsonb,jsonb)')
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        2,
        'flow_audience_repeat_counts_started'
    union all
    select
        '20261117000700',
        '20261117000700_flow_audience_start_reasons_v1.sql',
        -- Los motivos de quien no arranco en un envio a una audiencia (E-666): la lectura privada de las
        -- ocurrencias trae los conteos por resultado y not_started_by_reason ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_audience_occurrence_rows(text,text,integer)')
              and position('flow_audience_start_reasons' in definition) > 0
              and position('not_started_by_reason' in definition) > 0
        )::int
        -- ... y sigue sin permisos fuera del dueno (create or replace, security invoker).
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_audience_occurrence_rows(text,text,integer)')
              and not prosecdef
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        2,
        'flow_audience_start_reasons'
    union all
    select
        '20261118000300',
        '20261118000300_identity_link_conversation_number_account_v1.sql',
        -- El numero de conversacion de los avisos del correlador acepta la cuenta
        -- 'chatwoot:<n>' que escribe el producto, ademas de '<n>' (E-656) ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._identity_link_conversation_number(text,bigint)')
              and position('''chatwoot:'' || p_account_id::text, p_account_id::text' in definition) > 0
        )::int
        -- ... y sigue sin execute para la API.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._identity_link_conversation_number(text,bigint)')
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        2,
        'identity_link_conversation_number_account'
    union all
    select
        '20261125000100',
        '20261125000100_flow_engine_admission_identity_mismatch_v1.sql',
        -- La admision de un evento guarda el choque de identidad con nombre ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_flow_engine_event_v1(jsonb,jsonb)')
              and position('sqlerrm = ''channel_identity_contact_mismatch''' in definition) > 0
              and position('''no_entra:identidad_de_otro_contacto''' in definition) > 0
        )::int
        -- ... y todo otro error sigue siendo error_interno:<sqlstate>.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_flow_engine_event_v1(jsonb,jsonb)')
              and position('''error_interno:'' || lower(v_sqlstate)' in definition) > 0
        )::int,
        2,
        'flow_engine_admission_identity_mismatch'
    union all
    select
        '20261125000200',
        '20261125000200_bulk_send_store_v1.sql',
        -- El almacen del masivo: las cuatro tablas, con RLS ...
        (
            select count(*) = 4
            from pg_class c
            where c.oid in (to_regclass('public.bulk_sends'), to_regclass('public.bulk_lists'),
                            to_regclass('public.bulk_list_members'), to_regclass('public.bulk_send_recipients'))
              and c.relrowsecurity
        )::int
        -- ... el registro idempotente por persona y envio, solo de service_role ...
        + coalesce((
            select has_function_privilege('service_role', oid, 'EXECUTE')::int
            from functions
            where oid = to_regprocedure('public.reserve_bulk_send_recipient_v1(uuid,integer,boolean)')
        ), 0)
        -- ... y la confirmacion de la pagina, sin execute para la API ni para service_role.
        + coalesce((
            select (prosecdef
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE')
                    and not has_function_privilege('service_role', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure(
                'public.approver_confirm_bulk_send_v1(jsonb,text,uuid,integer,boolean,text,boolean)')
        ), 0),
        3,
        'bulk_send_store'
    union all
    select
        '20261125000300',
        '20261125000300_bulk_send_prepared_and_base_vetoes_v1.sql',
        -- Lo preparado por persona y envio, con RLS ...
        (
            select count(*) = 1
            from pg_class c
            where c.oid = to_regclass('public.bulk_send_prepared') and c.relrowsecurity
        )::int
        -- ... el producto del envio en el borrador ...
        + (
            select count(*) = 1
            from pg_attribute a
            where a.attrelid = to_regclass('public.bulk_sends') and a.attname = 'product_refs'
              and not a.attisdropped
        )::int
        -- ... los vetos de la base, solo de service_role ...
        + coalesce((
            select (prosecdef
                    and has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure('public.read_bulk_list_base_vetoes_v1(jsonb,uuid,text[])')
        ), 0)
        -- ... y la purga que borra lo preparado.
        + coalesce((
            select (position('delete from public.bulk_send_prepared' in definition) > 0)::int
            from functions
            where oid = to_regprocedure('public.purge_bulk_list_phones_v1(timestamptz)')
        ), 0),
        4,
        'bulk_send_prepared_and_base_vetoes'
    union all
    select
        '20261125000400',
        '20261125000400_bulk_send_recipients_read_v1.sql',
        -- El registro por persona del envio para el reporte, solo de service_role ...
        coalesce((
            select (prosecdef
                    and has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure('public.read_bulk_send_recipients_v1(uuid,integer,integer)')
        ), 0)
        -- ... y la hora de las compras, una auxiliar de nadie.
        + coalesce((
            select (not has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure('public._bulk_send_purchase_times(text)')
        ), 0),
        2,
        'bulk_send_recipients_read'
    union all
    select
        '20261126100000',
        '20261126100000_agent_global_pause_v1.sql',
        -- La pausa del agente (5.4): las dos tablas con RLS ...
        coalesce((
            select count(*)::int
            from pg_class c
            where c.oid in (to_regclass('public.agent_global_pauses'), to_regclass('public.agent_global_pause_holds'))
              and c.relrowsecurity
        ), 0)
        -- ... la lectura del turno y lo retenido, solo de service_role ...
        + coalesce((
            select count(*)::int
            from functions
            where oid in (to_regprocedure('public.get_live_agent_global_pauses_v1(jsonb)'),
                          to_regprocedure('public.record_agent_global_pause_hold_v1(jsonb,uuid,bigint)'))
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        ), 0)
        -- ... y poner, sacar y listar, que service_role no ejecuta.
        + coalesce((
            select count(*)::int
            from functions
            where oid in (
                to_regprocedure('public.pause_agent_globally_v1(jsonb,text,text,text,timestamptz,text,text)'),
                to_regprocedure('public.resume_agent_globally_v1(jsonb,uuid,text,text)'),
                to_regprocedure('public.list_agent_global_pauses_v1(jsonb,integer)'))
              and prosecdef
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        ), 0),
        7,
        'agent_global_pause'
    union all
    select
        '20261126200000',
        '20261126200000_agent_temporary_instructions_v1.sql',
        -- La instruccion temporal para todas las conversaciones (5.3 de Z1, agent-temporary-instruction-v1):
        -- las dos tablas, con RLS y sin lectura para la API ...
        (
            select count(*) = 2
            from pg_class c
            where c.oid in (to_regclass('public.agent_temporary_instructions'),
                            to_regclass('public.agent_temporary_instruction_events'))
              and c.relrowsecurity
              and not has_table_privilege('anon', c.oid, 'SELECT')
              and not has_table_privilege('authenticated', c.oid, 'SELECT')
        )::int
        -- ... una sola viva por instancia ...
        + (
            select count(*) = 1
            from pg_indexes
            where schemaname = 'public'
              and indexname = 'agent_temporary_instructions_one_live'
              and indexdef like '%status = ''publicada''%'
        )::int
        -- ... publicar solo desde la pagina, con su rol ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.approver_publish_agent_temporary_instruction_v1(jsonb,text,uuid,text)')
              and prosecdef
              and case when to_regrole('flow_change_approver') is null then false
                       else has_function_privilege('flow_change_approver', oid, 'EXECUTE') end
              and case when to_regrole('automation_expert_change') is null then true
                       else not has_function_privilege('automation_expert_change', oid, 'EXECUTE') end
              and not has_function_privilege('anon', oid, 'EXECUTE')
        )::int
        -- ... y la lectura de la viva, solo de service_role.
        + coalesce((
            select (prosecdef
                    and has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure('public.get_live_agent_temporary_instruction_v1(jsonb)')
        ), 0),
        4,
        'agent_temporary_instructions'
    union all
    select
        '20261126300000',
        '20261126300000_contact_export_v1.sql',
        -- El pedido de exportacion de contactos, con RLS ...
        (
            select count(*) = 1
            from pg_class c
            where c.oid = to_regclass('public.contact_exports') and c.relrowsecurity
        )::int
        -- ... las personas para el conteo, solo de service_role ...
        + coalesce((
            select (prosecdef
                    and has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure('public.read_contact_export_people_v1(jsonb,text,integer)')
        ), 0)
        -- ... y marcar bajado desde la pagina, sin execute para la API ni para service_role.
        + coalesce((
            select (prosecdef
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE')
                    and not has_function_privilege('service_role', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure(
                'public.approver_mark_contact_export_downloaded_v1(jsonb,text,uuid,integer)')
        ), 0),
        3,
        'contact_export'
    union all
    select
        '20261126400000',
        '20261126400000_keyword_rules_v1.sql',
        -- Las reglas de palabra clave, con RLS ...
        (
            select count(*) = 1
            from pg_class c
            where c.oid = to_regclass('public.keyword_rules') and c.relrowsecurity
        )::int
        -- ... la lectura de las vivas, solo de service_role ...
        + coalesce((
            select (prosecdef
                    and has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure('public.get_live_keyword_rules_v1(jsonb)')
        ), 0)
        -- ... y publicar, de nadie de la API (solo la pagina, con su rol).
        + coalesce((
            select (prosecdef
                    and not has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure('public.approver_publish_keyword_rule_v1(jsonb,text,uuid,text)')
        ), 0),
        3,
        'keyword_rules'
    union all
    select
        '20261126500000',
        '20261126500000_agent_campaign_judge_runs_v1.sql',
        -- Las corridas del juez de una campana que pide el AE (4.9, F-163): la tabla con RLS y sin
        -- lectura para la API ...
        (
            select count(*) = 1
            from pg_class c
            where c.oid = to_regclass('public.agent_campaign_judge_runs')
              and c.relrowsecurity
              and not has_table_privilege('anon', c.oid, 'SELECT')
              and not has_table_privilege('authenticated', c.oid, 'SELECT')
              and not has_table_privilege('service_role', c.oid, 'SELECT')
        )::int
        -- ... una sola corriendo por instancia ...
        + (
            select count(*) = 1
            from pg_indexes
            where schemaname = 'public'
              and indexname = 'agent_campaign_judge_runs_one_running'
        )::int
        -- ... y las tres funciones, solo de service_role y security definer.
        + (
            select count(*) = 3
            from functions
            where oid in (
                to_regprocedure('public.start_agent_campaign_judge_run_v1(jsonb,uuid,text,timestamptz,integer)'),
                to_regprocedure('public.finish_agent_campaign_judge_run_v1(jsonb,uuid,text,jsonb,text)'),
                to_regprocedure('public.get_agent_campaign_judge_run_v1(jsonb,uuid,timestamptz)')
            )
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        3,
        'agent_campaign_judge_runs'
    union all
    select
        '20261126600000',
        '20261126600000_agent_live_knowledge_v1.sql',
        -- El conocimiento vivo del AE: las dos tablas, con RLS ...
        (
            select count(*) = 2
            from pg_class c
            where c.oid in (to_regclass('public.agent_knowledge_versions'),
                            to_regclass('public.agent_knowledge_events'))
              and c.relrowsecurity
        )::int
        -- ... la lectura de la publicada, solo de service_role ...
        + coalesce((
            select (prosecdef
                    and has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure('public.get_live_agent_knowledge_v1(jsonb)')
        ), 0)
        -- ... y publicar desde la pagina, sin execute para la API ni para service_role.
        + coalesce((
            select (prosecdef
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE')
                    and not has_function_privilege('service_role', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure('public.approver_publish_agent_knowledge_v1(jsonb,text,uuid,text,text)')
        ), 0),
        3,
        'agent_live_knowledge'
    union all
    select
        '20261126700000',
        '20261126700000_flow_audience_country_and_event_hour_v1.sql',
        -- hora_evento en los tres toques de la audiencia (4.4) ...
        coalesce((
            select (position('flow_audience_event_hour_steps' in definition) > 0
                    and position('"variables_de": ["nombre", "producto", "hora_evento"]' in definition) > 0)::int
            from functions
            where oid = to_regprocedure('public._flow_engine_native_steps(text)')
        ), 0)
        -- ... y la lista por prefijo de la pagina (4.5), solo para flow_change_approver.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.approver_read_flow_audience_countries_v1(jsonb,text)')
              and prosecdef
              and proconfig @> array['search_path=pg_catalog, public, pg_temp']
              and coalesce(has_function_privilege(to_regrole('flow_change_approver'), oid, 'EXECUTE'), false)
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
              and not has_function_privilege('service_role', oid, 'EXECUTE')
        )::int,
        2,
        'flow_audience_country_and_event_hour'
    union all
    select
        '20261126800000',
        '20261126800000_agent_campaign_phases_v1.sql',
        -- Las campanas en reposo con bloque minimo, solo de service_role ...
        coalesce((
            select (prosecdef
                    and has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure('public.get_agent_campaign_rests_v1(jsonb)')
        ), 0)
        -- ... y la forma del borrador que acepta fases y bloque minimo.
        + coalesce((
            select (definition like '%bloque_minimo%')::int
            from functions
            where oid = to_regprocedure('public._agent_campaign_draft_is_valid(jsonb)')
        ), 0),
        2,
        'agent_campaign_phases'
    union all
    select
        '20261127100000',
        '20261127100000_meta_enforcement_brakes_v1.sql',
        -- Los frenos ante Meta: las siete tablas, con RLS ...
        (
            select count(*) = 7
            from pg_class c
            where c.oid in (to_regclass('public.meta_template_category_seen'),
                            to_regclass('public.meta_template_category_events'),
                            to_regclass('public.meta_template_retirements'),
                            to_regclass('public.meta_account_events'),
                            to_regclass('public.meta_account_freezes'),
                            to_regclass('public.meta_recategorization_streak_releases'),
                            to_regclass('public.meta_enforcement_notices'))
              and c.relrowsecurity
        )::int
        -- ... y las siete RPC, solo de service_role.
        + (
            select count(*) = 7
            from functions
            where oid in (to_regprocedure('public.record_meta_template_categories_v1(jsonb,text,jsonb,timestamptz)'),
                          to_regprocedure('public.record_meta_template_category_webhook_v1(jsonb,text,jsonb)'),
                          to_regprocedure('public.record_meta_account_event_v1(jsonb,text,jsonb)'),
                          to_regprocedure('public.get_meta_enforcement_state_v1(jsonb,text)'),
                          to_regprocedure('public.act_on_meta_enforcement_v1(jsonb,text,text,jsonb,text,text)'),
                          to_regprocedure('public.claim_meta_enforcement_notices_v1(jsonb,integer)'),
                          to_regprocedure('public.finish_meta_enforcement_notice_v1(jsonb,uuid,text,text)'))
              and prosecdef
              and has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
              and not has_function_privilege('authenticated', oid, 'EXECUTE')
        )::int,
        2,
        'meta_enforcement_brakes'
    union all
    select
        '20261127300000',
        '20261127300000_flow_engine_literal_variables_v1.sql',
        -- El texto fijo en los toques nativos, menos la ficha (F4) ...
        coalesce((
            select (position('flow_literal_variables_steps' in definition) > 0
                    and position('"texto_fijo": true' in definition) > 0)::int
            from functions
            where oid = to_regprocedure('public._flow_engine_native_steps(text)')
        ), 0)
        -- ... y el compilador que lo acepta.
        + coalesce((
            select (position('flow_literal_variables: el texto fijo' in definition) > 0)::int
            from functions
            where oid = to_regprocedure('public._flow_engine_compile_policy_core(jsonb,text,integer,text,text)')
        ), 0),
        2,
        'flow_engine_literal_variables'
    union all
    select
        '20261127400000',
        '20261127400000_flow_engine_keyword_trigger_v1.sql',
        -- El flujo de la palabra clave de una regla (Z2 3.9): la admision de la
        -- conversacion, privada ...
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_admit_native_keyword_v1(jsonb,jsonb)')
              and position('flow_engine_keyword_trigger_admission' in definition) > 0
              and not has_function_privilege('service_role', oid, 'EXECUTE')
              and not has_function_privilege('anon', oid, 'EXECUTE')
        )::int
        -- ... la entrada que la llama solo con la clave del bridge ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.admit_flow_engine_event_v1(jsonb,jsonb)')
              and position('flow_engine_keyword_trigger_admit: end' in definition) > 0
        )::int
        -- ... el disparador, la forma y lo que abre la base ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_trigger(jsonb)')
              and position('flow_engine_keyword_trigger_kind' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_steps(text)')
              and position('flow_engine_keyword_trigger_steps' in definition) > 0
        )::int
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_native_unsupported(jsonb)')
              and position('flow_engine_keyword_trigger_multitouch' in definition) > 0
        )::int
        -- ... el permiso en la admision ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamptz,bigint,bigint,text)')
              and position('flow_engine_keyword_trigger_permission: end' in definition) > 0
        )::int
        -- ... el despacho ...
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public.get_followup_execution_context(uuid,text,bigint,timestamptz)')
              and position('flow_engine_keyword_trigger_product' in definition) > 0
        )::int
        -- ... y la compra como salida en la reevaluacion.
        + (
            select count(*) = 1
            from functions
            where oid = to_regprocedure('public._portable_case_purchase_stop_reason(uuid)')
              and position('flow_engine_keyword_trigger_case' in definition) > 0
        )::int,
        8,
        'flow_engine_keyword_trigger'
    union all
    select
        '20261127500000',
        '20261127500000_own_forms_registration_confirmation_v1.sql',
        -- La entrada del registro, solo de service_role ...
        coalesce((
            select (prosecdef
                    and has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure(
                'public.admit_and_route_registration_lead_precheckout_v1(text,text,integer,text,jsonb,jsonb,text,text)')
        ), 0)
        -- ... y el disparador que reconoce la forma con registro.
        + coalesce((
            select (position('own_forms_registration_trigger' in definition) > 0)::int
            from functions
            where oid = to_regprocedure('public._flow_engine_native_trigger(jsonb)')
        ), 0),
        2,
        'own_forms_registration_confirmation'
    union all
    select
        '20261128100000',
        '20261128100000_flow_engine_native_silence_literal_v1.sql',
        -- El texto fijo tercero del seguimiento por silencio (U4), en la forma que abre la base.
        coalesce((
            select (position('flow_silence_literal: el texto fijo' in definition) > 0)::int
            from functions
            where oid = to_regprocedure('public._flow_engine_native_unsupported(jsonb)')
        ), 0),
        1,
        'flow_engine_native_silence_literal'
    union all
    select
        '20261128200000',
        '20261128200000_operator_resume_attends_handoff_v1.sql',
        -- La reanudacion por la decision vista de una persona (E-577, parte 1 de E-539): security
        -- definer, search_path fijo, solo service_role, con la marca de la atencion y el deshacer.
        coalesce((
            select (prosecdef
                    and array_to_string(proconfig, ',') = 'search_path=pg_catalog, public, pg_temp'
                    and position('operator_resume_attends_handoff' in definition) > 0
                    and position('E5770' in definition) > 0
                    and has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure(
                'public.resume_paused_conversation_by_operator_v1(bigint,text,integer,timestamptz)')
        ), 0),
        1,
        'operator_resume_attends_handoff'
    union all
    select
        '20261128300000',
        '20261128300000_close_resolved_conversation_v1.sql',
        -- El cierre de la conversacion que Chatwoot resolvio (parte 3 de E-539): security definer,
        -- search_path fijo, solo service_role, con el evento del cierre.
        coalesce((
            select (prosecdef
                    and array_to_string(proconfig, ',') = 'search_path=pg_catalog, public, pg_temp'
                    and position('close_resolved_conversation_invalid_input' in definition) > 0
                    and position('chatwoot_resolved_conversation_closed' in definition) > 0
                    and has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure(
                'public.close_resolved_conversation_v1(bigint,text,timestamptz)')
        ), 0),
        1,
        'close_resolved_conversation'
    union all
    select
        '20261128400000',
        '20261128400000_own_forms_registration_reminder_v1.sql',
        -- El recordatorio antes del evento de un registro (T6): el freno por salud security definer,
        -- search_path fijo, solo service_role; la forma privada de nadie de la API; la marca del momento en
        -- la reevaluacion y el check de reason con registration_reminder.
        coalesce((
            select (prosecdef
                    and array_to_string(proconfig, ',') = 'search_path=pg_catalog, public, pg_temp'
                    and position('registration_reminder_health_invalid_input' in definition) > 0
                    and has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure(
                'public.defer_registration_reminder_for_meta_health_v1(uuid,text,bigint,timestamptz,text)')
        ), 0)
        * coalesce((
            select (not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE')
                    and not has_function_privilege('service_role', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure('public._flow_engine_native_registration_reminder(jsonb)')
        ), 0)
        * coalesce((
            select (position('own_forms_registration_reminder_timing' in definition) > 0)::int
            from functions
            where oid = to_regprocedure(
                'public.reevaluate_followup_action(uuid,text,bigint,timestamptz,boolean,text,text,timestamptz,text,boolean,boolean,boolean,boolean,boolean)')
        ), 0)
        * (
            select count(*)::int
            from pg_constraint
            where conrelid = to_regclass('public.followup_sequences')
              and conname = 'followup_sequences_reason_check'
              and position('registration_reminder' in pg_get_constraintdef(oid)) > 0
        ),
        1,
        'own_forms_registration_reminder'
    union all
    select
        '20261201000100',
        '20261201000100_bulk_send_audience_v1.sql',
        -- A quien va el masivo (bulk-send-audience-v1): la columna con su check de dos valores, el borrador que
        -- la acepta solo de service_role y la vista que la muestra.
        (
            select count(*)::int
            from pg_constraint
            where conrelid = to_regclass('public.bulk_sends')
              and conname = 'bulk_sends_audience_check'
              and position('compradoras' in pg_get_constraintdef(oid)) > 0
        )
        * coalesce((
            select (prosecdef
                    and position('''audience''' in definition) > 0
                    and has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure('public.create_bulk_send_v1(jsonb,jsonb)')
        ), 0)
        * coalesce((
            select (position('''audience''' in definition) > 0
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE')
                    and not has_function_privilege('service_role', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure('public._bulk_send_view(uuid)')
        ), 0),
        1,
        'bulk_send_audience'
    union all
    select
        '20261203100000',
        '20261203100000_contact_export_recover_lists_v1.sql',
        -- Las listas para ir a buscar de la exportacion (contact-export-v1.1): la restriccion de las columnas con
        -- el juego nuevo, el pedido que acepta `lista` solo de service_role, los eventos de la ventana solo de
        -- service_role y la lectura de la pagina sin execute para la API ni para service_role.
        (
            select count(*)::int
            from pg_constraint
            where conrelid = to_regclass('public.contact_exports')
              and conname = 'contact_exports_columns_check'
              and position('conversacion' in pg_get_constraintdef(oid)) > 0
        )
        * coalesce((
            select (prosecdef
                    and position('''lista''' in definition) > 0
                    and has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure('public.create_contact_export_v1(jsonb,jsonb)')
        ), 0)
        * coalesce((
            select (prosecdef
                    and has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure(
                'public.read_contact_export_recover_v1(jsonb,text,timestamptz,timestamptz,integer)')
        ), 0)
        * coalesce((
            select (prosecdef
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE')
                    and not has_function_privilege('service_role', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure(
                'public.approver_read_contact_export_recover_v1(jsonb,text,uuid,timestamptz,timestamptz,integer)')
        ), 0),
        1,
        'contact_export_recover_lists'
    union all
    select
        '20261210100000',
        '20261210100000_instance_offer_additions_v1.sql',
        -- La oferta que suma el AE (instance-offer-additions-v1): las dos tablas con RLS, las cuatro del AE
        -- security definer sin execute para la API ni para service_role, y la lectura v2 del binding solo de
        -- service_role.
        (
            select count(*)::int
            from pg_class
            where oid in (to_regclass('public.instance_offer_additions'),
                          to_regclass('public.instance_offer_addition_events'))
              and relrowsecurity
        ) / 2
        * coalesce((
            select bool_and(prosecdef
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE')
                    and not has_function_privilege('service_role', oid, 'EXECUTE'))::int
            from functions
            where oid in (
                to_regprocedure('public.save_instance_offer_addition_draft_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)'),
                to_regprocedure(
                    'public.record_instance_offer_addition_validation_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)'),
                to_regprocedure('public.get_instance_offer_addition_v1(jsonb,uuid)'),
                to_regprocedure('public.list_instance_offer_additions_v1(jsonb,boolean,integer)'))
            having count(*) = 4
        ), 0)
        * coalesce((
            select (prosecdef
                    and has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure('public.resolve_commercial_ally_runtime_binding_v2(text,text,integer)')
        ), 0),
        1,
        'instance_offer_additions'
    union all
    select
        '20261210200000',
        '20261210200000_instance_offer_publish_v1.sql',
        -- Aprobar la oferta desde la pagina (instance-offer-additions-v1 1.2.0): la escritura del script como
        -- funcion interna sin execute para nadie de la API, y las cuatro de la pagina security definer sin execute
        -- para la API ni para service_role.
        coalesce((
            select (not prosecdef
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE')
                    and not has_function_privilege('service_role', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure('public._append_instance_offers(jsonb,text)')
        ), 0)
        * coalesce((
            select bool_and(prosecdef
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE')
                    and not has_function_privilege('service_role', oid, 'EXECUTE'))::int
            from functions
            where oid in (
                to_regprocedure('public.approver_get_instance_offer_v1(jsonb,text,uuid)'),
                to_regprocedure('public.approver_publish_instance_offer_v1(jsonb,text,uuid,text,jsonb)'),
                to_regprocedure('public.approver_discard_instance_offer_v1(jsonb,text,uuid,text)'),
                to_regprocedure('public.approver_retire_instance_offer_v1(jsonb,text,uuid,text,jsonb)'))
            having count(*) = 4
        ), 0),
        1,
        'instance_offer_publish'
    union all
    select
        '20261211100000',
        '20261211100000_person_cap_bulk_and_registration_v1.sql',
        -- El tope por persona cuenta el masivo y no frena el registro (G1-16): la autorizacion nativa con la marca,
        -- las dos auxiliares de nadie y la lectura del masivo security definer solo de service_role.
        coalesce((
            select (position('person_cap_bulk_and_registration' in pg_get_functiondef(oid)) > 0)::int
            from functions
            where oid = to_regprocedure('public._flow_engine_authorize_native_tail(uuid,uuid,public.flow_engine_runs,public.recovery_cases,public.flow_controls,timestamptz)')
        ), 0)
        * coalesce((
            select bool_and(not prosecdef
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE')
                    and not has_function_privilege('service_role', oid, 'EXECUTE'))::int
            from functions
            where oid in (
                to_regprocedure('public._person_cap_phone_fingerprints(text)'),
                to_regprocedure('public._person_cap_recent_v1(text,uuid,text,text,timestamptz,uuid)'))
            having count(*) = 2
        ), 0)
        * coalesce((
            select (prosecdef
                    and has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure('public.read_bulk_send_person_cap_v1(jsonb,uuid,integer[],jsonb,timestamptz)')
        ), 0),
        1,
        'person_cap_bulk_and_registration'
    union all
    select
        '20261211200000',
        '20261211200000_template_header_media_v1.sql',
        -- El medio del encabezado de una plantilla (template-header-media-v1, G1-17 E3): las dos tablas con RLS,
        -- las cuatro del AE y las cuatro de la pagina security definer sin execute para la API ni para
        -- service_role, y la resolucion y el recheo solo de service_role.
        (
            select count(*)::int
            from pg_class
            where oid in (to_regclass('public.template_header_media'),
                          to_regclass('public.template_header_media_events'))
              and relrowsecurity
        ) / 2
        * coalesce((
            select bool_and(prosecdef
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE')
                    and not has_function_privilege('service_role', oid, 'EXECUTE'))::int
            from functions
            where oid in (
                to_regprocedure('public.save_template_header_media_draft_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)'),
                to_regprocedure(
                    'public.record_template_header_media_validation_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)'),
                to_regprocedure('public.get_template_header_media_v1(jsonb,uuid)'),
                to_regprocedure('public.list_template_header_media_v1(jsonb,boolean,integer)'),
                to_regprocedure('public.approver_get_template_header_media_v1(jsonb,text,uuid)'),
                to_regprocedure('public.approver_publish_template_header_media_v1(jsonb,text,uuid,text,text)'),
                to_regprocedure('public.approver_discard_template_header_media_v1(jsonb,text,uuid,text)'),
                to_regprocedure('public.approver_retire_template_header_media_v1(jsonb,text,uuid,text)'))
            having count(*) = 8
        ), 0)
        * coalesce((
            select bool_and(prosecdef
                    and has_function_privilege('service_role', oid, 'EXECUTE')
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid in (
                to_regprocedure('public.resolve_template_header_media_v1(jsonb,integer)'),
                to_regprocedure('public.record_template_header_media_check_v1(jsonb,uuid,text,text)'))
            having count(*) = 2
        ), 0),
        1,
        'template_header_media'
    union all
    select
        '20261211300000',
        '20261211300000_meta_template_request_media_header_v1.sql',
        -- El borrador de una solicitud de plantilla acepta encabezado_medio (template-header-media-v1 §10,
        -- G1-17 E5): el reemplazo de la funcion interna que usa el CHECK, sin execute para nadie de la API.
        coalesce((
            select (not prosecdef
                    and position('encabezado_medio' in pg_get_functiondef(oid)) > 0
                    and not has_function_privilege('anon', oid, 'EXECUTE')
                    and not has_function_privilege('authenticated', oid, 'EXECUTE'))::int
            from functions
            where oid = to_regprocedure('public._meta_template_draft_is_valid(jsonb)')
        ), 0),
        1,
        'meta_template_request_media_header'
    union all
    select
        '20261219100000',
        '20261219100000_followup_acceptance_keeps_foreign_conversation_pointer_v1.sql',
        -- La aceptacion de un toque no le roba el puntero de conversacion a otra identidad (1.54.3): el reemplazo
        -- contado en record_and_finalize_followup_acceptance, con su marca y el evento del puntero conservado.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure(
                'public.record_and_finalize_followup_acceptance(uuid,uuid,text,bigint,text,text,text,timestamp with time zone)')
              and position('followup_acceptance_keeps_foreign_conversation_pointer' in definition) > 0
              and position('''channel_identity_conversation_pointer_kept''' in definition) > 0
        )::int,
        1,
        'followup_acceptance_keeps_foreign_conversation_pointer'
    union all
    select
        '20261219200000',
        '20261219200000_flow_engine_native_identity_by_phone_variants_v1.sql',
        -- El arranque nativo busca la identidad por las dos formas del movil (1.54.3): el reemplazo contado en
        -- _flow_engine_admit_native_flow, con _whatsapp_phone_variants en la busqueda.
        (
            select count(*) = 1
            from functions
            where oid = to_regprocedure(
                'public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamp with time zone,bigint,bigint,text)')
              and position('flow_engine_native_identity_by_phone_variants' in definition) > 0
              and position('public._whatsapp_phone_variants(p_destination)' in definition) > 0
        )::int,
        1,
        'flow_engine_native_identity_by_phone_variants'
    union all
    select
        '20261222100000',
        '20261222100000_flow_chosen_labels_v1.sql',
        -- La cola del paso con todas las etiquetas del camino, y el borrador de campana que se entra por etiqueta.
        (
            select count(*)
            from functions
            where oid in (
                to_regprocedure('public.flow_engine_native_step_tail_v1(uuid)'),
                to_regprocedure('public._agent_campaign_draft_is_valid(jsonb)')
            )
              and position('flow_chosen_labels' in definition) > 0
        )::int,
        2,
        'flow_chosen_labels'
    union all
    select
        '20261223200000',
        '20261223200000_carts_left_without_message_v1.sql',
        -- Los carritos que quedaban sin mensaje (DAN-265): los cuatro reemplazos contados, con su marca.
        (
            select count(*)
            from functions
            where (
                oid = to_regprocedure('public._correlate_portable_hotmart_purchase_intent(uuid)')
                and position('public._purchase_intent_submitted_between(' in definition) > 0
                and position('carts_left_without_message' in definition) > 0
            ) or (
                oid = to_regprocedure('public.admit_portable_hotmart_purchase_approved(text,text,integer,text,jsonb,text,text)')
                and position('public._purchase_intent_submitted_between(' in definition) > 0
            ) or (
                oid = to_regprocedure('public.admit_portable_observed_lead_precheckout(text,text,integer,text,jsonb,jsonb)')
                and position('carts_left_without_message' in definition) > 0
            ) or (
                oid = to_regprocedure(
                    'public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamp with time zone,bigint,bigint,text)')
                and position('public._flow_engine_case_may_have_sent(rc.id)' in definition) > 0
            )
        )::int,
        4,
        'carts_left_without_message'
)
select
    version,
    filename,
    classification,
    present_markers,
    total_markers,
    case
        when present_markers = total_markers then 'fingerprint_present'
        when present_markers = 0 then 'fingerprint_absent'
        else 'fingerprint_partial'
    end as fingerprint_status
from fingerprints
order by version;
