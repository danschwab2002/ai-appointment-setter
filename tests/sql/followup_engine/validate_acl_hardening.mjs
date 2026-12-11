import { PGlite } from '@electric-sql/pglite';
import { readFileSync, readdirSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../..');
const db = new PGlite();
await db.waitReady;
await db.exec(`
  create role anon nologin;
  create role authenticated nologin;
  create role service_role nologin;
  alter default privileges in schema public grant execute on functions to anon, authenticated;
  alter default privileges in schema public grant all on functions to service_role;
  alter default privileges in schema public grant all on tables to service_role;
`);

const baseline = join(root, 'supabase/baseline/20260803_public_schema.sql');
const migrations = readdirSync(join(root, 'supabase/migrations'))
  .filter((name) => name.endsWith('.sql'))
  .sort()
  .map((name) => join(root, 'supabase/migrations', name));
const hardeningIndex = migrations.findIndex(
  (file) => file.endsWith('20260812000100_supabase_function_acl_hardening.sql'),
);
if (hardeningIndex < 0) {
  throw new Error('ACL hardening migration is missing from the canonical stack');
}
const hardening = migrations[hardeningIndex];
const beforeHardening = [baseline, ...migrations.slice(0, hardeningIndex)];
const afterHardening = migrations.slice(hardeningIndex + 1);
for (const file of beforeHardening) {
  await db.exec(readFileSync(file, 'utf8').replace(
    /create extension if not exists pgcrypto;/gi,
    '-- pgcrypto is built into PGlite',
  ));
}
const before = await db.query(`
  select count(*)::integer leaks
  from pg_proc p
  where p.pronamespace = 'public'::regnamespace
    and (
      has_function_privilege('anon', p.oid, 'execute')
      or has_function_privilege('authenticated', p.oid, 'execute')
      or (p.prorettype = 'trigger'::regtype
          and has_function_privilege('service_role', p.oid, 'execute'))
    )
`);
if (before.rows[0]?.leaks <= 0) {
  throw new Error('positive control failed: Supabase-style defaults produced no leaks');
}
await db.exec(readFileSync(hardening, 'utf8'));
const portabilityIndex = afterHardening.findIndex(
  (file) => file.endsWith('20260901000100_commercial_ally_portability.sql'),
);
if (portabilityIndex < 0) {
  throw new Error('commercial ally portability migration is missing');
}
for (const file of afterHardening.slice(0, portabilityIndex)) {
  await db.exec(readFileSync(file, 'utf8'));
}
const prePortabilityInventory = await db.query(readFileSync(
  join(root, 'scripts/supabase_schema_inventory.sql'),
  'utf8',
));
const absentPortabilityFingerprint = prePortabilityInventory.rows.find(
  (row) => row.filename === '20260901000100_commercial_ally_portability.sql',
);
if (absentPortabilityFingerprint?.fingerprint_status !== 'fingerprint_absent') {
  throw new Error(
    `pre-portability schema fingerprint failed: ${JSON.stringify(absentPortabilityFingerprint)}`,
  );
}
for (const file of afterHardening.slice(portabilityIndex)) {
  await db.exec(readFileSync(file, 'utf8'));
}

const rows = await db.query(`
  with expected(signature) as (
    values
      ('activate_lancemos_pilot_scope_version(text,integer,bigint,text,text)'),
      ('admit_johanna_hotmart_cart_abandonment(text,jsonb,text,text)'),
      ('admit_and_correlate_hotmart_purchase_approved(text,jsonb,text,text)'),
      ('admit_johanna_payment_failure(text,jsonb,text,text)'),
      ('admit_johanna_funnel_event_v1(text,text,text,timestamp with time zone,text,text,text,text,text,text,text,text)'),
      ('admit_observed_lead_precheckout(text,jsonb,jsonb)'),
      ('admit_portable_observed_lead_precheckout(text,text,integer,text,jsonb,jsonb)'),
      ('admit_portable_hotmart_cart_abandonment(text,text,integer,text,jsonb,text,text)'),
      ('admit_portable_hotmart_payment_failure(text,text,integer,text,jsonb,text,text)'),
      ('admit_portable_hotmart_listen_only_capture_v1(text,text,integer,text,jsonb,text,text)'),
      ('admit_portable_hotmart_purchase_approved(text,text,integer,text,jsonb,text,text)'),
      ('admit_precheckout_form_submission(text,jsonb,jsonb)'),
      ('begin_johanna_abandonment_one_shot(text,uuid,text,bigint,bigint,text,integer,bigint)'),
      ('begin_precheckout_test_first_touch(text,uuid,text,bigint,bigint)'),
      ('admit_inbound_commercial_case(text,integer,bigint,text)'),
      ('admit_inbound_commercial_case_v2(text,integer,bigint,text)'),
      ('admit_portable_inbound_commercial_case_v1(text,integer,bigint,text)'),
      ('resume_paused_conversation(bigint,text,text,integer,integer,timestamp with time zone)'),
      ('claim_conversation_reactivation(bigint,text,text,text,text,bigint,integer,integer,integer,timestamp with time zone)'),
      ('mark_human_handoff_attended(bigint,timestamp with time zone,timestamp with time zone)'),
      ('get_agent_turn_provenance_v1(text,text,bigint[],timestamp with time zone,timestamp with time zone)'),
      ('record_agent_turn_provenance_v1(text,text,bigint,text,timestamp with time zone,text,text,text,text,text,text,jsonb)'),
      ('register_agent_prompt_release_v1(text,text,text,text,jsonb,timestamp with time zone,text,timestamp with time zone,text)'),
      ('record_lead_first_name_inference_v1(text,text,text,text,text)'),
      ('get_lead_first_name_inference_v1(text)'),
      ('claim_conversation_followup_v1(bigint,bigint,bigint,text,text,text,text,text,text,text,bigint,bigint,integer,text,timestamp with time zone)'),
      ('claim_portable_conversation_followup_v1(bigint,bigint,bigint,text,text,text,text,text,text,text,bigint,bigint,integer,text,timestamp with time zone)'),
      ('get_portable_recent_payment_failure_v1(text,text,text)'),
      ('admit_portable_hotmart_payment_slip_event_v1(text,text,integer,text,jsonb)'),
      ('get_portable_person_activity_v1(text,text,text)'),
      ('settle_conversation_followup_v1(text,text,bigint,text,timestamp with time zone)'),
      ('settle_conversation_reactivation(text,text,bigint,text,timestamp with time zone)'),
      ('apply_chatwoot_inbound_opt_out(bigint,bigint,bigint,bigint,text,timestamp with time zone,text)'),
      ('apply_hotmart_purchase_approved(uuid,text,text,text,text,text,timestamp with time zone)'),
      ('bootstrap_proactive_lead_identity(text,uuid,text,integer,bigint,text,text)'),
      ('claim_chatwoot_opt_out_projections(text,timestamp with time zone,interval,integer)'),
      ('claim_due_followup_actions(text,timestamp with time zone,interval,integer)'),
      ('claim_human_handoff_projection_effects(text,integer,integer,timestamp with time zone)'),
      ('claim_slack_correlation_notifications(text,text,text,integer,integer,integer)'),
      ('claim_slack_correlation_notifications_v2(text,text,text,integer,integer,integer)'),
      ('claim_slack_correlation_notifications_v3(text,text,text,integer,integer,integer)'),
      ('claim_operator_correlation_preresolutions(text,text,text,integer,integer)'),
      ('get_operator_correlation_preresolution_evidence(text,text,uuid,uuid,bigint)'),
      ('complete_operator_correlation_preresolution(uuid,uuid,bigint,text,uuid,jsonb,text,text,text)'),
      ('complete_operator_correlation_preresolution(uuid,uuid,bigint,text,uuid,jsonb,text,text)'),
      ('release_operator_correlation_preresolution(uuid,uuid,bigint,text)'),
      ('complete_slack_correlation_notification(uuid,uuid,bigint,uuid)'),
      ('claim_slack_handoff_notifications(text,integer,integer)'),
      ('complete_slack_handoff_notification(uuid,uuid,bigint,uuid)'),
      ('release_slack_handoff_notification(uuid,uuid,bigint,text)'),
      ('confirm_operator_correlation_resolution(text,text,text,uuid,text,uuid)'),
      ('correlate_hotmart_purchase_intent(uuid)'),
      ('evaluate_lancemos_pilot_scope(text,integer,text,bigint,bigint,text,text,text,text,text,text,uuid)'),
      ('finish_johanna_abandonment_one_shot(uuid,text,bigint,bigint,text)'),
      ('reconcile_johanna_abandonment_one_shot(text,bigint,bigint)'),
      ('resolve_johanna_one_shot_unverifiable_contact_deleted(uuid,text)'),
      ('begin_johanna_abandonment_hotmart_auto(text,uuid,uuid,text,bigint,bigint,text,integer,bigint)'),
      ('begin_johanna_abandonment_hotmart_auto_v2(text,uuid,uuid,bigint,bigint,text,integer,bigint)'),
      ('begin_johanna_payment_failure_hotmart_auto(text,uuid,bigint,bigint)'),
      ('prepare_johanna_payment_failure_invalid_contact_retry(text,uuid,bigint,bigint)'),
      ('finish_precheckout_test_first_touch(uuid,text,bigint,bigint,text)'),
      ('finalize_chatwoot_opt_out_projection(uuid,text,bigint,boolean,text,integer,timestamp with time zone)'),
      ('finalize_followup_delivery_attempt(uuid,uuid,text,bigint,text,text,uuid,text,timestamp with time zone,timestamp with time zone,timestamp with time zone)'),
      ('finalize_human_handoff_projection_effect(uuid,text,bigint,text,text,timestamp with time zone,timestamp with time zone)'),
      ('get_followup_chatwoot_context(uuid,text,bigint,timestamp with time zone)'),
      ('get_followup_execution_context(uuid,text,bigint,timestamp with time zone)'),
      ('get_human_handoff_projection_status()'),
      ('get_precheckout_delayed_first_touch_readiness()'),
      ('get_lancemos_pilot_runtime_status(text,integer,text,text,text)'),
      ('get_lancemos_pilot_scope_audience_mode(text,integer)'),
      ('get_operator_unresolved_correlation(text,text,uuid)'),
      ('has_chatwoot_opt_out_stop(bigint,bigint,bigint,text)'),
      ('list_due_hotmart_abandonment_reevaluations(timestamp with time zone,integer)'),
      ('list_operator_unresolved_correlations(text,text,integer,uuid)'),
      ('mark_lancemos_pilot_request_started(uuid,uuid,text,bigint,timestamp with time zone)'),
      ('mark_portable_payment_failure_request_started(uuid,uuid,text,bigint,timestamp with time zone)'),
      ('admit_and_plan_portable_lead_precheckout(text,text,integer,text,jsonb,jsonb,text,integer)'),
      ('reevaluate_portable_precheckout_action(uuid,text,bigint,timestamp with time zone,boolean,text,text,timestamp with time zone,text,boolean,boolean,boolean,boolean,boolean)'),
      ('mark_portable_precheckout_request_started(uuid,uuid,text,bigint,timestamp with time zone)'),
      ('get_portable_precheckout_pilot_runtime_status(text,integer,text,text,text)'),
      ('plan_lancemos_pilot_cart_recovery(uuid,uuid,text,text,text,text,integer,timestamp with time zone,bigint,bigint,text,text,integer)'),
      ('plan_commercial_ally_post_inbound_discount(text,text,integer,text,integer,bigint,bigint,bigint,bigint,text,timestamp with time zone)'),
      ('plan_portable_payment_failure_recovery(uuid,uuid,text,text,text,text,integer,timestamp with time zone,bigint,bigint,text,text,integer)'),
      ('prepare_operator_correlation_resolution(text,text,text,uuid,text,uuid,text,uuid)'),
      ('reconcile_chatwoot_opt_out_stop(bigint,bigint,bigint,text)'),
      ('reconcile_followup_delivery_attempt(uuid,uuid,bigint,text,text,uuid,timestamp with time zone,text,timestamp with time zone)'),
      ('record_and_finalize_followup_acceptance(uuid,uuid,text,bigint,text,text,text,timestamp with time zone)'),
      ('release_slack_correlation_notification(uuid,uuid,bigint,text)'),
      ('read_johanna_funnel_dashboard_v2(integer)'),
      ('get_precheckout_delayed_one_shot_command(uuid)'),
      ('get_chatwoot_payment_link_candidate(uuid,text,bigint,bigint,bigint,integer,timestamp with time zone)'),
      ('prepare_chatwoot_payment_link_send(uuid,text,bigint,bigint,bigint,text,integer,uuid,uuid,text,text,text,text,text,timestamp with time zone)'),
      ('finalize_chatwoot_payment_link_send(uuid,text,bigint,text,timestamp with time zone)'),
      ('reserve_chatwoot_checkout_issuance_v2(uuid,text,bigint,bigint,bigint,text,text,timestamp with time zone)'),
      ('reserve_portable_checkout_issuance_v2(uuid,text,bigint,bigint,bigint,text,text,timestamp with time zone)'),
      ('reserve_portable_checkout_issuance_for_funnel_v1(uuid,text,bigint,bigint,bigint,text,text,text,timestamp with time zone)'),
      ('authorize_chatwoot_checkout_issuance_v2(uuid,text,bigint,bigint,bigint,text,timestamp with time zone)'),
      ('finalize_chatwoot_checkout_issuance_v2(uuid,text,bigint,text,timestamp with time zone)'),
      ('admit_and_correlate_hotmart_checkout_issuance_v2(text,jsonb,text,timestamp with time zone)'),

      ('list_due_hotmart_abandonment_reevaluations_v2(timestamp with time zone,integer,boolean)'),
      ('reevaluate_hotmart_abandonment_timer(uuid,timestamp with time zone)'),
      ('reevaluate_followup_action(uuid,text,bigint,timestamp with time zone,boolean,text,text,timestamp with time zone,text,boolean,boolean,boolean,boolean,boolean)'),
      ('request_inbound_human_handoff(uuid,text,text,text,integer,timestamp with time zone,text)'),
      ('request_human_handoff(uuid,text,text,text,text,integer,uuid,uuid,text,bigint,timestamp with time zone)'),
      ('reserve_followup_delivery_attempt(uuid,text,bigint,bigint,bigint,text,text,timestamp with time zone)'),
      ('resolve_commercial_ally_runtime_binding(text,text,integer)'),
      ('resolve_commercial_ally_discount_policy(text,text,integer,text)'),
      ('schedule_precheckout_first_touch_reevaluation(uuid,uuid)'),
      ('set_lancemos_pilot_cohort_member(text,integer,uuid,bigint,text,text,text)'),
      ('set_lancemos_pilot_runtime_state(text,integer,bigint,text,text,text)'),
      ('configure_daily_feedback_scope_v2(uuid,text,text,text,text,text,jsonb,text,bigint,bigint,bigint,text,time without time zone,integer,text,text,text,boolean)'),
      ('claim_daily_feedback_collection_v1(uuid,text,text,text,text,timestamp with time zone,boolean,integer)'),
      ('commit_daily_feedback_batch_v1(uuid,text,text,uuid,bigint,text,text,jsonb)'),
      ('fail_daily_feedback_collection_v1(uuid,text,text,uuid,bigint,text,integer)'),
      ('claim_daily_feedback_notification_v1(uuid,text,text,text,text,timestamp with time zone,integer)'),
      ('mark_daily_feedback_notification_started_v1(uuid,text,text,uuid,bigint)'),
      ('complete_daily_feedback_notification_v1(uuid,text,text,uuid,bigint)'),
      ('retry_daily_feedback_notification_v1(uuid,text,text,uuid,bigint,text,integer)'),
      ('begin_daily_feedback_oidc_v1(text,uuid,text,timestamp with time zone)'),
      ('complete_daily_feedback_oidc_v1(text,text,text,text,text,text,timestamp with time zone)'),
      ('get_daily_feedback_review_page_v1(text,uuid)'),
      ('record_daily_feedback_decision_v1(uuid,text,text,uuid,uuid,text,text)'),
      ('get_daily_feedback_readiness_v1(text,text,timestamp with time zone)'),
      ('purge_expired_daily_feedback_v2(timestamp with time zone,text,text,text,integer)'),
      ('get_daily_feedback_conversation_context_v1(text,text,bigint,bigint,bigint[])'),
      ('get_daily_feedback_review_page_v2(text,uuid,text[])'),
      ('close_daily_feedback_batch_v1(uuid,text,text,uuid,text)'),
      ('read_automation_expert_flows_v1(jsonb)'),
      ('find_automation_expert_lead_v1(jsonb,bigint,text,text)'),
      ('read_automation_expert_lead_history_v1(jsonb,uuid)'),
      ('claim_due_recovery_coupons_v1(timestamp with time zone,text,integer,text,interval,interval,numeric,integer)'),
      ('settle_recovery_coupon_v1(uuid,text,text,bigint,bigint,bigint,text,timestamp with time zone,timestamp with time zone)'),
      ('get_recovery_coupon_for_case_v1(uuid,smallint)'),
      ('reserve_recovery_checkout_issuance_v1(uuid,text,bigint,uuid,text,timestamp with time zone)'),
      ('authorize_recovery_checkout_issuance_v1(uuid,uuid,text,bigint,timestamp with time zone)'),
      ('admit_portable_hotmart_payment_slip_v2(text,text,integer,text,jsonb,text,text)'),
      ('plan_portable_payment_slip_recovery(uuid,uuid,text,text,text,text,integer,timestamp with time zone,bigint,bigint,text,text,integer)'),
      ('mark_portable_payment_slip_request_started(uuid,uuid,text,bigint,timestamp with time zone)'),
      ('get_portable_payment_slip_pilot_runtime_status(text,integer,text,text,text)'),
      ('get_portable_payment_slip_send_context(uuid,text,bigint,timestamp with time zone)'),
      ('get_portable_payment_failure_pilot_runtime_status(text,integer,text,text,text)'),
      ('get_portable_payment_failure_send_context_v1(uuid,text,bigint,timestamp with time zone)'),
      ('_portable_case_purchase_stop_reason(uuid)'),
      ('_recovery_followup_step(uuid)'),
      ('_recovery_renewal_requested(uuid)'),
      ('request_recovery_renewal_v1(bigint,bigint,bigint,bigint,text,timestamp with time zone)'),
      ('request_recovery_renewal_by_reply_v1(bigint,bigint,bigint,bigint,text,timestamp with time zone)'),
      ('get_recovery_coupon_for_conversation_v1(bigint,bigint,bigint,text)'),
      ('record_payment_failure_first_touch_v1(uuid,uuid,text,bigint,text,text,timestamp with time zone)'),
      ('get_payment_failure_followup_context_v1(uuid,text,bigint,timestamp with time zone)'),
      ('read_flow_engine_v1(jsonb,text)'),
      ('read_flow_engine_history_v1(jsonb,text,timestamp with time zone)'),
      ('_flow_engine_run_turned_off(uuid)'),
      ('admit_flow_engine_hotmart_v1(uuid,uuid,text,text,text,timestamp with time zone,bigint,bigint,text,text,integer,text,integer,boolean)'),
      ('admit_flow_engine_event_v1(jsonb,jsonb)'),
      ('mark_flow_engine_request_started_v1(uuid,uuid,text,bigint,timestamp with time zone)'),
      ('flow_engine_execution_context_v1(uuid)'),
      ('read_flow_engine_routes_v1(jsonb)'),
      ('read_flow_engine_divergences_v1(jsonb,boolean,integer)'),
      ('mark_flow_engine_divergence_notified_v1(uuid,timestamp with time zone)'),
      ('read_flow_engine_native_flows_v1(jsonb)'),
      ('enqueue_flow_engine_native_event_v1(jsonb,uuid)'),
      ('read_flow_engine_native_event_queue_v1(jsonb,integer)'),
      ('finish_flow_engine_native_event_v1(uuid,boolean,timestamp with time zone)'),
      ('read_flow_engine_start_rejections_v1(jsonb,boolean,integer)'),
      ('mark_flow_engine_start_rejection_notified_v1(uuid,text,text,integer,timestamp with time zone)'),
      ('flow_engine_native_step_tail_v1(uuid)'),
      ('read_flow_engine_native_trigger_counts_v1(jsonb,text,text,timestamp with time zone)'),
      ('admit_and_route_portable_lead_precheckout_v1(text,text,integer,text,jsonb,jsonb,text,integer)'),
      ('_flow_engine_native_intent_stop_reason(uuid)'),
      ('claim_flow_engine_silence_v1(uuid,integer,text,bigint,bigint,bigint,text,text,text,text,text,text,text,bigint,bigint,integer,text,timestamp with time zone)'),
      ('read_flow_engine_native_silences_v1(jsonb)'),
      ('read_automation_expert_native_flows_v1(jsonb)'),
      ('read_automation_expert_native_history_v1(jsonb,uuid)'),
      ('read_flow_sales_v1(jsonb,timestamp with time zone)'),
      ('read_handoff_note_checkout_link_v1(uuid,bigint,bigint,timestamp with time zone)'),
      ('read_purchase_agent_pause_conversations_v1(bigint,bigint,text,text,text)'),
      ('purge_identity_recycles_v1()'),
      ('record_meta_template_status_v1(jsonb,uuid,text,text,text,text,boolean)'),
      ('record_meta_delivery_rejection_v1(bigint,bigint,bigint,bigint,text,text,text,timestamp with time zone,bigint,boolean,timestamp with time zone)'),
      ('list_due_meta_first_touch_retries_v1(bigint,integer,integer,timestamp with time zone)'),
      ('claim_meta_first_touch_retry_v1(bigint,bigint,text,text,integer,timestamp with time zone)'),
      ('settle_meta_first_touch_retry_v1(uuid,text,bigint,text,timestamp with time zone)'),
      ('mark_meta_delivery_rejection_notified_v1(uuid,timestamp with time zone)'),
      ('block_meta_first_touch_retry_v1(uuid,text,timestamp with time zone)'),
      -- 20261103000700: si la persona ya es cliente (E-297).
      ('get_customer_status_v1(text,text[],bigint,bigint,bigint,text)'),
      -- 20261103000900: los datos y el registro de la rama del pago rechazado nativo (E-306).
      ('get_flow_engine_native_payment_failure_context_v1(uuid,text,bigint,timestamp with time zone)'),
      ('record_flow_engine_native_branch_v1(uuid,uuid,text,bigint,integer,timestamp with time zone)'),
      -- 20261103001000: las derivaciones sin atender, para el aviso por Slack (E-309).
      ('list_unattended_human_handoffs_v1(bigint,bigint,timestamp with time zone,integer)'),
      -- 20261103001500: las respuestas a la pregunta de entrada de una campana (E-317).
      ('record_segment_entry_answer_v1(bigint,bigint,bigint,text,text,timestamp with time zone)'),
      ('get_segment_entry_answers_v1(bigint,bigint,bigint)'),
      -- 20261103001700: la landing y la oferta de un recorrido nativo, para la campana por landing (E-321).
      ('flow_engine_native_campaign_origin_v1(uuid)'),
      -- 20261106000100: el cierre del caso por el cupon de una campana (E-339).
      ('close_recovery_case_segment_coupon_v1(uuid,uuid,text,bigint,timestamp with time zone)'),
      -- 20261107000100: el rechazo de la cuenta espera a que la cuenta vuelva (E-348).
      ('mark_meta_account_hold_enabled_v1(bigint,timestamp with time zone,timestamp with time zone,integer)'),
      ('hold_meta_account_rejection_v1(uuid,integer,timestamp with time zone)'),
      ('release_meta_account_holds_v1(bigint,text[],timestamp with time zone,timestamp with time zone)'),
      ('list_due_meta_account_hold_retries_v1(bigint,integer,timestamp with time zone)'),
      ('claim_meta_account_hold_retry_v1(bigint,bigint,text,text,text[],timestamp with time zone)'),
      ('settle_meta_account_hold_retry_v1(uuid,text,bigint,text,timestamp with time zone)'),
      ('block_meta_account_hold_retry_v1(uuid,text,timestamp with time zone)'),
      ('requeue_meta_account_hold_v1(bigint,bigint,bigint,timestamp with time zone)'),
      -- 20261108005000: las campanas del Automation Expert (E-355): el catalogo vivo y el comando del juez.
      ('get_live_agent_campaigns_v1(jsonb)'),
      ('operator_get_agent_campaign_v1(jsonb,uuid)'),
      ('record_agent_campaign_check_v1(jsonb,uuid,text,jsonb,text)'),
      -- 20261109000100: el sondeo de Meta y los avisos en el hilo (E-361).
      ('list_meta_template_requests_to_poll_v1(jsonb,integer)'),
      ('claim_meta_template_notices_v1(jsonb,integer)'),
      ('finish_meta_template_notice_v1(jsonb,uuid,text,text,text)'),
      -- 20261110000500: la oferta de la campana en el link del agente (E-410).
      ('reserve_portable_checkout_issuance_for_offer_v1(uuid,text,bigint,bigint,bigint,text,text,text,text,text,timestamp with time zone)'),
      -- 20261112200000: los numeros del tablero (E-507).
      ('read_results_v1(timestamp with time zone,timestamp with time zone,text,text[],integer,integer)'),
      -- 20261112210500: el cupon propio de un paso nativo, la lectura del bridge (E-483, C2).
      ('get_flow_engine_native_step_coupon_v1(uuid)'),
      -- 20261112220000: el disparo por audiencia y su lista congelada (E-484).
      ('read_flow_audience_flows_v1(jsonb)'),
      ('read_flow_audience_candidates_v1(jsonb,uuid,integer,integer)'),
      ('materialize_flow_audience_occurrence_v1(jsonb,uuid,integer,jsonb,jsonb)'),
      ('brake_flow_audience_occurrence_v1(uuid,text)'),
      ('release_flow_audience_members_v1(uuid,timestamp with time zone,integer)'),
      ('settle_flow_audience_member_v1(uuid,uuid,text)'),
      ('read_flow_audience_occurrences_v1(jsonb,integer)'),
      -- 20261112230000: el arranque nativo con el tope por persona (E-483, C6).
      ('mark_flow_engine_request_started_v2(uuid,uuid,text,bigint,timestamp with time zone,jsonb)'),
      -- 20261113200000: la lectura de la ficha nativa (E-528, C4).
      ('get_flow_engine_native_payment_slip_context_v1(uuid,text,bigint,timestamp with time zone)'),
      -- 20261114000100: el correlador que decide solo (E-536, bloque A).
      ('claim_identity_link_cases_v1(text,text,text,integer)'),
      ('release_identity_link_case_v1(uuid,uuid,bigint,text)'),
      ('complete_identity_link_decision_v1(uuid,uuid,bigint,text,text,text,text,text,text,text[],text,text)'),
      ('requeue_identity_linked_events_v1(text,text)'),
      ('get_identity_link_destination_v1(uuid)'),
      ('bind_identity_link_contact_v1(uuid,uuid)'),
      ('read_identity_link_notices_v1(text,text,integer)'),
      ('mark_identity_link_notice_v1(text,text,text)'),
      -- 20261114000150: la pregunta del correlador (E-536, bloque B).
      ('expire_identity_link_questions_v1(text,text)'),
      ('claim_identity_link_question_v1(text,text,text,integer)'),
      ('start_identity_link_question_v1(uuid,uuid,bigint)'),
      ('finish_identity_link_question_v1(uuid,uuid,bigint,text,bigint,bigint,text)'),
      ('record_identity_link_answer_v1(text,text,bigint,text,bigint)'),
      -- 20261114000300: las ofertas huerfanas de Hotmart (E-565).
      ('record_hotmart_unknown_offer_v1(text,bigint,text,text,text,text,text,uuid)'),
      ('list_hotmart_unknown_offers_v1(text,boolean)'),
      -- 20261115000200: la lectura en vivo de los productos del AE (E-575, MP-08).
      ('get_live_agent_products_v1(jsonb)'),
      -- 20261116000200: el registro de permiso de WhatsApp (E-627).
      ('register_permission_notice_v1(jsonb)'),
      ('close_permission_notice_v1(text,text,timestamp with time zone)'),
      ('record_permission_grant_v1(jsonb)'),
      ('revoke_permission_grant_v1(uuid,text)'),
      -- 20261125000200: el almacen del masivo manejado por el AE (encargo 3).
      ('create_bulk_send_v1(jsonb,jsonb)'),
      ('apply_bulk_list_vetoes_v1(jsonb,uuid,jsonb)'),
      ('transition_bulk_send_v1(jsonb,uuid,text,text)'),
      ('reserve_bulk_send_recipient_v1(uuid,integer,boolean)'),
      ('close_bulk_send_recipient_v1(uuid,integer,jsonb)'),
      ('expire_bulk_send_reservations_v1(uuid,integer)'),
      ('read_bulk_send_batch_v1(uuid,integer)'),
      ('read_bulk_send_v1(jsonb,uuid)'),
      ('read_bulk_sends_v1(jsonb,integer)'),
      ('purge_bulk_list_phones_v1(timestamp with time zone)'),
      -- 20261125000300: preparar y los vetos de la base del masivo (encargo 3b).
      ('record_bulk_send_prepared_v1(uuid,integer,jsonb)'),
      ('read_bulk_send_prepared_v1(uuid,integer[])'),
      ('read_bulk_send_members_v1(uuid,integer,integer)'),
      ('read_bulk_list_base_vetoes_v1(jsonb,uuid,text[])'),
      -- 20261125000400: el registro por persona del masivo, para el reporte (D10 del #511).
      ('read_bulk_send_recipients_v1(uuid,integer,integer)'),
      -- 20261126100000: la pausa del agente (5.4), la lectura del turno y lo retenido.
      ('get_live_agent_global_pauses_v1(jsonb)'),
      ('record_agent_global_pause_hold_v1(jsonb,uuid,bigint)'),
      -- 20261126200000: la instruccion temporal publicada y vigente, para el turno (5.3 de Z1).
      ('get_live_agent_temporary_instruction_v1(jsonb)'),
      -- 20261126300000: exportar contactos (1.3); las de la pagina son de flow_change_approver.
      ('create_contact_export_v1(jsonb,jsonb)'),
      ('read_contact_export_v1(jsonb,uuid)'),
      ('read_contact_export_people_v1(jsonb,text,integer)'),
      -- 20261126400000: las reglas de palabra clave vivas, para el bridge (Z1 3.9).
      ('get_live_keyword_rules_v1(jsonb)'),
      -- 20261126500000: las corridas del juez de una campana que pide el AE (4.9, F-163).
      ('start_agent_campaign_judge_run_v1(jsonb,uuid,text,timestamp with time zone,integer)'),
      ('finish_agent_campaign_judge_run_v1(jsonb,uuid,text,jsonb,text)'),
      ('get_agent_campaign_judge_run_v1(jsonb,uuid,timestamp with time zone)'),
      -- 20261126600000: la version publicada del conocimiento vivo del AE (pieza 5.5).
      ('get_live_agent_knowledge_v1(jsonb)'),
      -- 20261126800000: las campanas en reposo con bloque minimo (4.8, agent-campaign-phases-v1).
      ('get_agent_campaign_rests_v1(jsonb)'),
      -- 20261127100000: los frenos ante Meta (F1, meta-enforcement-brakes-v1).
      ('record_meta_template_categories_v1(jsonb,text,jsonb,timestamp with time zone)'),
      ('record_meta_template_category_webhook_v1(jsonb,text,jsonb)'),
      ('record_meta_account_event_v1(jsonb,text,jsonb)'),
      ('get_meta_enforcement_state_v1(jsonb,text)'),
      ('act_on_meta_enforcement_v1(jsonb,text,text,jsonb,text,text)'),
      ('claim_meta_enforcement_notices_v1(jsonb,integer)'),
      ('finish_meta_enforcement_notice_v1(jsonb,uuid,text,text)'),
      -- 20261127500000: la entrada del registro a un evento (4.3, own-forms-v1).
      ('admit_and_route_registration_lead_precheckout_v1(text,text,integer,text,jsonb,jsonb,text,text)'),
      -- 20261128200000: la reanudacion por la decision vista de una persona (E-577).
      ('resume_paused_conversation_by_operator_v1(bigint,text,integer,timestamp with time zone)'),
      -- 20261128300000: el cierre de la conversacion que Chatwoot resolvio (parte 3 de E-539).
      ('close_resolved_conversation_v1(bigint,text,timestamp with time zone)'),
      -- 20261128400000: el freno por salud del recordatorio de un registro (T6).
      ('defer_registration_reminder_for_meta_health_v1(uuid,text,bigint,timestamp with time zone,text)'),
      -- 20261203100000: las listas para ir a buscar de la exportacion (contact-export-v1.1); la de la pagina es
      -- de flow_change_approver.
      ('read_contact_export_recover_v1(jsonb,text,timestamp with time zone,timestamp with time zone,integer)'),
      -- 20261210100000: la lectura v2 del binding con las ofertas sumadas por el AE (instance-offer-additions-v1);
      -- las cuatro del AE son de automation_expert_change.
      ('resolve_commercial_ally_runtime_binding_v2(text,text,integer)'),
      -- 20261211100000: las personas de un masivo que ya estan en el tope por persona (G1-16).
      ('read_bulk_send_person_cap_v1(jsonb,uuid,integer[],jsonb,timestamp with time zone)'),
      -- 20261211200000: el medio del encabezado de una plantilla (template-header-media-v1, G1-17 E3); las cuatro
      -- del AE son de automation_expert_change y las cuatro de la pagina, de flow_change_approver.
      ('resolve_template_header_media_v1(jsonb,integer)'),
      ('record_template_header_media_check_v1(jsonb,uuid,text,text)')
  ), functions as (
    select p.oid, p.prorettype::regtype::text result_type,
           p.oid::regprocedure::text signature,
           has_function_privilege('anon', p.oid, 'execute') anon_x,
           has_function_privilege('authenticated', p.oid, 'execute') auth_x,
           has_function_privilege('service_role', p.oid, 'execute') service_x
    from pg_proc p
    where p.pronamespace = 'public'::regnamespace
  )
  select
    count(*)::integer total,
    count(*) filter (where anon_x or auth_x)::integer api_leaks,
    count(*) filter (where result_type = 'trigger' and service_x)::integer trigger_leaks,
    count(*) filter (where service_x is distinct from (expected.signature is not null))::integer allowlist_mismatches,
    count(*) filter (where expected.signature is not null)::integer expected_count
  from functions
  left join expected using (signature)
`);
const result = rows.rows[0];
// 20261103000700 (si la persona ya es cliente, E-297) suma su lectura: 186.
// 20261103000900 (las ramas del pago rechazado nativo, E-306) suma los datos y el registro: 188.
// 20261103001000 (el aviso de derivaciones sin atender, E-309) suma su lectura: 189.
// 20261103001500 (las respuestas a la pregunta de entrada de una campana, E-317) suma registrar y leer: 191.
// 20261103001700 (el origen de un recorrido nativo para la campana por landing, E-321) suma su lectura: 192.
// 20261106000100 (el cierre del caso por el cupon de una campana, E-339) suma su RPC: 193.
// 20261107000100 (el rechazo de la cuenta, E-348) suma sus ocho: 201.
// 20261108005000 (las campanas del AE, E-355) suma sus tres de service_role: 204.
// 20261109000100 (el sondeo de Meta, E-361) suma sus tres de service_role: 207.
// 20261110000500 (la oferta de la campana en el link, E-410) suma su reserva: 208.
// 20261112200000 (los numeros del tablero, E-507) suma su lectura: 209.
// 20261112210500 (el cupon propio de un paso nativo, E-483 C2) suma su lectura: 210.
// 20261112220000 (el disparo por audiencia, E-484) suma sus siete de service_role: 217.
// 20261112230000 (el tope por persona del nativo, E-483 C6) suma su arranque: 218.
// 20261113200000 (la ficha nativa, E-528 C4) suma la lectura de la ficha: 219.
// 20261114000100 y 20261114000150 (el correlador que decide solo y su pregunta, E-536) suman trece: 232.
// 20261114000300 (las ofertas huerfanas de Hotmart, E-565) suma sus dos: 234.
// 20261115000200 (publicar el producto del AE, E-575) suma la lectura en vivo: 235.
// 20261116000200 (el registro de permiso de WhatsApp, E-627) suma sus cuatro: 239.
// 20261125000200 (el almacen del masivo, encargo 3) suma sus diez: 249.
// 20261125000300 (preparar y los vetos de la base del masivo, encargo 3b) suma sus cuatro: 253.
// 20261125000400 (el registro por persona del masivo, D10 del #511) suma la suya: 254.
// 20261126100000 (la pausa del agente, 5.4) suma sus dos: 256.
// 20261126200000 (la instruccion temporal, 5.3 de Z1) suma la lectura de la viva: 257.
// 20261126300000 (exportar contactos, 1.3) suma sus tres del bridge: 260.
// 20261126400000 (las reglas de palabra clave, Z1 3.9) suma la lectura de las vivas: 261.
// 20261126500000 (las corridas del juez de una campana que pide el AE, 4.9) suma sus tres: 264.
// 20261126600000 (el conocimiento vivo del AE, pieza 5.5) suma la lectura de la publicada: 265.
// 20261126800000 (las fases del lanzamiento, 4.8) suma la lectura del reposo: 255.
// 20261127100000 (los frenos ante Meta, F1) suma sus siete: 273.
// 20261127500000 (la confirmacion de registro, 4.3) suma su entrada: 274.
// 20261128200000 (la reanudacion por la decision vista, E-577) suma la suya: 275.
// 20261128300000 (el cierre al resolver, parte 3 de E-539) suma el suyo: 276.
// 20261128400000 (el recordatorio antes del evento, T6) suma su freno por salud: 277.
// 20261203100000 (las listas para ir a buscar, contact-export-v1.1) suma la lectura de los eventos: 278.
// 20261210100000 (la oferta que suma el AE, instance-offer-additions-v1) suma la lectura v2 del binding: 279.
// 20261211100000 (el tope que cuenta el masivo, G1-16) suma la lectura del masivo: 280.
// 20261211200000 (el medio del encabezado de una plantilla, G1-17 E3) suma las dos del bridge: 282.
// Historical baseline guard was `result.expected_count !== 63`; the current
// baseline is 68 RPCs, daily feedback adds fourteen, payment links add three,
// the one-shot operator disposition adds one, and correlation event context
// adds one, Johanna checkout issuance V2 adds four, and AI-assisted correlation
// pre-resolution adds five, and the rolling-safe reason-code contract retains
// one legacy completion overload, and resuming a paused conversation adds one,
// and the Slack alert for every human handoff (HND-001) adds three, and the
// lead first-name inference adds two, and the discount follow-up adds two, and
// the portable first contact after the form (20261001000200) adds four, and
// the read of the pilot scope audience mode (20261001000300) adds one, and the
// portable reserve of the inbound payment link (20261001000100) adds one, and
// the portable inbound admission that adopts the conversation of a pilot
// template (20261001000400) adds one, and the portable claim of the discount
// follow-up (20261010000100) adds one, and the last payment failure for the
// agent input plus the payment slip events (20261012000100) add two, and the
// filtered review page and the batch closure of the daily feedback
// (20261015000100) add two, and the three reads of the Automation Expert
// (20261015000200) add three, and what the person did for the agent input
// (20261016000200) adds one, and the reserve of the link of the product the
// agent names (20261016000400) adds one, and the personal coupon of the cart
// (20261018000100) adds three, and the reserve and the authorization of the
// link of the first cart message (20261018000200) add two, and the first
// contact after a payment slip (20261019000100) adds five: the admission v2,
// the plan, the request start, the runtime status and the send context, and
// B1 of the payment failure (20261019000200) adds two, and the purchase of
// any offer of the product (20261019000300) adds the stop reason that
// reevaluate_followup_action (security invoker, run by service_role) calls:
// it reads tables service_role cannot read, and the steps with an approved
// template and a coupon (20261019000600) add three, and the follow-up of the
// payment failure (20261019000700) adds two: the record of the variant of B1
// and the context of the follow-up, and the two reads of the flow engine
// (20261021000200) add two, and the engine path of the cart (20261022000100)
// adds four: the admission, the request start, the execution context and the
// turned-off check that reevaluate_followup_action calls as service_role,
// and the bridge of the engine (20261022000200) adds three: the routes, the
// divergences and the mark of a notified divergence, the listen-only
// capture of Hotmart (20261024000100) adds one, and the native engine
// (20261024000200) adds its admission, the bridge of the native engine
// (20261024000500) adds its seven entrypoints, and the agent that creates
// flows (20261024000600) adds the read of the new flow simulation, and its
// native reads (20261025000100) add three: the native flows, the native
// history of a lead and the sales by flow, the native first contact after
// the form (20261101000100) adds two: the form entrypoint and the stop reason
// that reevaluate_followup_action calls as service_role, and the native
// followup after the agent's silence (20261101000200) adds its claim.
// The Meta template requests (20261102000200) add the status the poller records.
// The recycle of a test phone (20261102000400) adds the purge of its journal.
// The Meta rejections (20261103000500, E-284) add six: record, list due,
// claim, settle and block the retry, and mark the 131026 notice.
// The personal coupon of a native step (20261112210500, E-483, C2) adds the read of the bridge.
if (result.api_leaks !== 0 || result.trigger_leaks !== 0
    || result.allowlist_mismatches !== 0 || result.expected_count !== 282) {
  throw new Error(`ACL hardening failed: ${JSON.stringify(result)}`);
}
// 20260930000100: el criterio de intencion con consentimiento es un helper
// privado. Lo llaman las RPC security definer; ningun rol de la API, ni
// service_role, lo ejecuta directo. Con los privilegios por defecto de
// Supabase de arriba, un revoke faltante lo dejaria ejecutable.
const consentHelper = (await db.query(`
  select
    p.prosecdef security_definer,
    p.provolatile volatility,
    has_function_privilege('anon', p.oid, 'execute') anon_x,
    has_function_privilege('authenticated', p.oid, 'execute') auth_x,
    has_function_privilege('service_role', p.oid, 'execute') service_x
  from pg_proc p
  where p.oid = to_regprocedure('public._portable_consented_intent_reason(uuid,uuid,text)')
`)).rows;
if (consentHelper.length !== 1
    || consentHelper[0].security_definer !== false
    || consentHelper[0].volatility !== 's'
    || consentHelper[0].anon_x !== false
    || consentHelper[0].auth_x !== false
    || consentHelper[0].service_x !== false) {
  throw new Error(`consented intent helper ACL failed: ${JSON.stringify(consentHelper)}`);
}
// 20260930000200: el check de forma de additional_offer_landings es un helper
// inmutable que solo usa el constraint. Solo el owner escribe bindings, asi que
// ningun rol de la API, ni service_role, lo ejecuta.
const offerLandingsHelper = (await db.query(`
  select
    p.prosecdef security_definer,
    p.provolatile volatility,
    has_function_privilege('anon', p.oid, 'execute') anon_x,
    has_function_privilege('authenticated', p.oid, 'execute') auth_x,
    has_function_privilege('service_role', p.oid, 'execute') service_x
  from pg_proc p
  where p.oid = to_regprocedure('public.commercial_ally_offer_landings_are_valid(jsonb,text[],text,text)')
`)).rows;
if (offerLandingsHelper.length !== 1
    || offerLandingsHelper[0].security_definer !== false
    || offerLandingsHelper[0].volatility !== 'i'
    || offerLandingsHelper[0].anon_x !== false
    || offerLandingsHelper[0].auth_x !== false
    || offerLandingsHelper[0].service_x !== false) {
  throw new Error(`offer landings helper ACL failed: ${JSON.stringify(offerLandingsHelper)}`);
}
// 20260930000300: la evidencia de audiencia del scope del piloto es un helper
// privado. Lo llaman los dos planificadores y la autorizacion del envio (las
// tres security definer); ningun rol de la API, ni service_role, lo ejecuta.
const audienceHelper = (await db.query(`
  select
    p.prosecdef security_definer,
    p.provolatile volatility,
    has_function_privilege('anon', p.oid, 'execute') anon_x,
    has_function_privilege('authenticated', p.oid, 'execute') auth_x,
    has_function_privilege('service_role', p.oid, 'execute') service_x
  from pg_proc p
  where p.oid = to_regprocedure('public._lancemos_pilot_audience_intent(text,integer,uuid,text,uuid,text)')
`)).rows;
if (audienceHelper.length !== 1
    || audienceHelper[0].security_definer !== false
    || audienceHelper[0].volatility !== 's'
    || audienceHelper[0].anon_x !== false
    || audienceHelper[0].auth_x !== false
    || audienceHelper[0].service_x !== false) {
  throw new Error(`pilot audience helper ACL failed: ${JSON.stringify(audienceHelper)}`);
}
// 20261001000100: la forma canonica del telefono, sus variantes, el correlador
// portable y el freno de opt-out de los arranques del piloto son privados. Los
// llaman las RPC security definer del runtime portable; ningun rol de la API,
// ni service_role, los ejecuta directo. El correlador se crea con execute
// dinamico desde la definicion del compartido (que si es un entrypoint de
// service_role): sin el revoke heredaria los privilegios por defecto. El freno
// toma locks: volatil, aunque no escribe.
const phoneHelpers = (await db.query(`
  select
    p.oid::regprocedure::text signature,
    p.prosecdef security_definer,
    p.provolatile volatility,
    has_function_privilege('anon', p.oid, 'execute') anon_x,
    has_function_privilege('authenticated', p.oid, 'execute') auth_x,
    has_function_privilege('service_role', p.oid, 'execute') service_x
  from pg_proc p
  where p.oid in (
    to_regprocedure('public._whatsapp_phone_canonical(text)'),
    to_regprocedure('public._whatsapp_phone_variants(text)'),
    to_regprocedure('public._correlate_portable_hotmart_purchase_intent(uuid)'),
    to_regprocedure('public._portable_chatwoot_opt_out_stop(bigint,uuid,text)')
  )
  order by 1
`)).rows;
const expectedPhoneHelpers = {
  '_correlate_portable_hotmart_purchase_intent(uuid)': { security_definer: true, volatility: 'v' },
  '_portable_chatwoot_opt_out_stop(bigint,uuid,text)': { security_definer: false, volatility: 'v' },
  '_whatsapp_phone_canonical(text)': { security_definer: false, volatility: 'i' },
  '_whatsapp_phone_variants(text)': { security_definer: false, volatility: 'i' },
};
if (phoneHelpers.length !== 4
    || phoneHelpers.some((helper) => {
      const expected = expectedPhoneHelpers[helper.signature];
      return expected === undefined
        || helper.security_definer !== expected.security_definer
        || helper.volatility !== expected.volatility
        || helper.anon_x !== false
        || helper.auth_x !== false
        || helper.service_x !== false;
    })) {
  throw new Error(`whatsapp phone helpers ACL failed: ${JSON.stringify(phoneHelpers)}`);
}
// 20261001000200: el primer contacto tras el formulario. Sus cuatro helpers
// son privados (los llaman los cuatro entrypoints security definer) y la tabla
// del resultado de cada plan no la lee ni la escribe ningun rol de la API. Con
// los privilegios por defecto de Supabase de arriba (execute en funciones y
// todo en tablas para service_role), un revoke faltante los dejaria abiertos.
const firstContactHelpers = (await db.query(`
  select
    p.oid::regprocedure::text signature,
    p.prosecdef security_definer,
    p.provolatile volatility,
    has_function_privilege('anon', p.oid, 'execute') anon_x,
    has_function_privilege('authenticated', p.oid, 'execute') auth_x,
    has_function_privilege('service_role', p.oid, 'execute') service_x
  from pg_proc p
  where p.oid in (
    to_regprocedure('public._portable_precheckout_stop_reason(uuid,uuid)'),
    to_regprocedure('public._find_portable_precheckout_contact(uuid)'),
    to_regprocedure('public._ensure_portable_precheckout_contact(uuid,uuid)'),
    to_regprocedure('public._plan_portable_precheckout_first_contact(uuid,uuid,uuid,text,integer)')
  )
  order by 1
`)).rows;
const expectedFirstContactHelpers = {
  '_portable_precheckout_stop_reason(uuid,uuid)': { security_definer: false, volatility: 's' },
  '_find_portable_precheckout_contact(uuid)': { security_definer: false, volatility: 's' },
  '_ensure_portable_precheckout_contact(uuid,uuid)': { security_definer: true, volatility: 'v' },
  '_plan_portable_precheckout_first_contact(uuid,uuid,uuid,text,integer)': { security_definer: true, volatility: 'v' },
};
if (firstContactHelpers.length !== 4
    || firstContactHelpers.some((helper) => {
      const expected = expectedFirstContactHelpers[helper.signature];
      return expected === undefined
        || helper.security_definer !== expected.security_definer
        || helper.volatility !== expected.volatility
        || helper.anon_x !== false
        || helper.auth_x !== false
        || helper.service_x !== false;
    })) {
  throw new Error(`first contact helpers ACL failed: ${JSON.stringify(firstContactHelpers)}`);
}
const firstContactPlans = (await db.query(`
  select
    c.relrowsecurity rls,
    exists (
      select 1
      from unnest(array['anon', 'authenticated', 'service_role']) role_name
      cross join unnest(array[
        'select', 'insert', 'update', 'delete', 'truncate', 'references', 'trigger'
      ]) privilege_name
      where has_table_privilege(role_name, c.oid, privilege_name)
    ) api_privilege
  from pg_class c
  where c.oid = to_regclass('public.portable_precheckout_first_contact_plans')
`)).rows;
if (firstContactPlans.length !== 1
    || firstContactPlans[0].rls !== true
    || firstContactPlans[0].api_privilege !== false) {
  throw new Error(`first contact plans table ACL failed: ${JSON.stringify(firstContactPlans)}`);
}
const bindingAcl = await db.query(`
  select
    has_table_privilege(
      'service_role', 'public.commercial_ally_runtime_bindings', 'select'
    ) select_allowed,
    has_table_privilege(
      'service_role', 'public.commercial_ally_runtime_bindings', 'insert'
    ) insert_allowed,
    has_table_privilege(
      'service_role', 'public.commercial_ally_runtime_bindings', 'update'
    ) update_allowed,
    has_table_privilege(
      'service_role', 'public.commercial_ally_runtime_bindings', 'delete'
    ) delete_allowed,
    has_table_privilege(
      'service_role', 'public.commercial_ally_runtime_bindings', 'truncate'
    ) truncate_allowed,
    has_table_privilege(
      'service_role', 'public.commercial_ally_runtime_bindings', 'references'
    ) references_allowed,
    has_table_privilege(
      'service_role', 'public.commercial_ally_runtime_bindings', 'trigger'
    ) trigger_allowed
`);
const bindingPrivileges = bindingAcl.rows[0];
if (bindingPrivileges?.select_allowed !== true
    || bindingPrivileges.insert_allowed !== false
    || bindingPrivileges.update_allowed !== false
    || bindingPrivileges.delete_allowed !== false
    || bindingPrivileges.truncate_allowed !== false
    || bindingPrivileges.references_allowed !== false
    || bindingPrivileges.trigger_allowed !== false) {
  throw new Error(`commercial ally binding ACL failed: ${JSON.stringify(bindingPrivileges)}`);
}
const inventory = await db.query(readFileSync(
  join(root, 'scripts/supabase_acl_inventory.sql'),
  'utf8',
));
const inventoryExpected = inventory.rows.filter(
  (row) => row.expected_service_role_execute === true,
).length;
if (inventory.rows.length !== result.total
    || inventoryExpected !== result.expected_count
    || inventory.rows.some((row) => row.acl_status !== 'ok')) {
  throw new Error('checked-in ACL inventory disagrees with clean-stack probe');
}
const schemaInventory = await db.query(readFileSync(
  join(root, 'scripts/supabase_schema_inventory.sql'),
  'utf8',
));
const migrationNames = migrations.map((file) => file.split('/').at(-1));
const missingFingerprints = migrationNames.filter(
  (filename) => !schemaInventory.rows.some((row) => row.filename === filename),
);
const partialFingerprints = schemaInventory.rows.filter(
  (row) => migrationNames.includes(row.filename)
    && row.fingerprint_status !== 'fingerprint_present',
);
if (missingFingerprints.length !== 0 || partialFingerprints.length !== 0) {
  throw new Error(`schema fingerprint inventory incomplete: ${JSON.stringify({
    missingFingerprints,
    partialFingerprints,
  })}`);
}
const portabilityFingerprint = schemaInventory.rows.find(
  (row) => row.filename === '20260901000100_commercial_ally_portability.sql',
);
if (portabilityFingerprint?.fingerprint_status !== 'fingerprint_present') {
  throw new Error(
    `commercial ally schema fingerprint failed: ${JSON.stringify(portabilityFingerprint)}`,
  );
}
for (const filename of [
  '20260820000400_hotmart_intent_correlation_contract.sql',
  '20260903000100_commercial_ally_portable_recovery.sql',
  '20260903000200_commercial_ally_indefinite_discount.sql',
]) {
  const fingerprint = schemaInventory.rows.find((row) => row.filename === filename);
  if (fingerprint?.fingerprint_status !== 'fingerprint_present') {
    throw new Error(`ATT1 schema fingerprint failed: ${JSON.stringify(fingerprint)}`);
  }
}

const purchaseWorkerAclRepair = migrations.find(
  (file) => file.endsWith('20260814000100_hotmart_purchase_worker_table_acl.sql'),
);
if (purchaseWorkerAclRepair === undefined) {
  throw new Error('purchase worker table ACL repair migration is missing');
}
const purchaseWorkerAclSql = readFileSync(purchaseWorkerAclRepair, 'utf8');
if (!/alter\s+function\s+public\.apply_hotmart_purchase_approved[\s\S]*security\s+definer/iu.test(
  purchaseWorkerAclSql,
) || !/revoke[\s\S]*update[\s\S]*on\s+(table\s+)?public\.followup_delivery_attempts[\s\S]*from\s+service_role/iu.test(
  purchaseWorkerAclSql,
) || /grant\s+(all|update)/iu.test(purchaseWorkerAclSql)) {
  throw new Error('purchase worker ACL repair must use a definer RPC without direct UPDATE');
}
const purchaseWorkerSearchPathRepair = migrations.find(
  (file) => file.endsWith('20260814000150_hotmart_purchase_worker_search_path.sql'),
);
if (purchaseWorkerSearchPathRepair === undefined) {
  throw new Error('purchase worker search_path repair migration is missing');
}
const purchaseWorkerSearchPathSql = readFileSync(purchaseWorkerSearchPathRepair, 'utf8');
if (!/alter\s+function\s+public\.apply_hotmart_purchase_approved[\s\S]*set\s+search_path\s*=\s*pg_catalog\s*,\s*public\s*,\s*pg_temp/iu.test(
  purchaseWorkerSearchPathSql,
)) {
  throw new Error('purchase worker search_path repair must pin pg_catalog, public, pg_temp');
}
const purchaseWorkerBoundary = await db.query(`
  select
    has_table_privilege(
      'service_role',
      'public.followup_delivery_attempts',
      'update'
    ) direct_update,
    has_function_privilege(
      'service_role',
      'public.apply_hotmart_purchase_approved(
        uuid,text,text,text,text,text,timestamp with time zone
      )',
      'execute'
    ) rpc_execute,
    p.prosecdef security_definer,
    array_to_string(p.proconfig, ',') function_config
  from pg_proc p
  where p.oid = 'public.apply_hotmart_purchase_approved(
    uuid,text,text,text,text,text,timestamp with time zone
  )'::regprocedure
`);
const purchaseBoundary = purchaseWorkerBoundary.rows[0];
if (purchaseBoundary?.direct_update !== false
    || purchaseBoundary?.rpc_execute !== true
    || purchaseBoundary?.security_definer !== true
    || purchaseBoundary?.function_config !== 'search_path=pg_catalog, public, pg_temp') {
  throw new Error(`purchase worker ACL boundary is unsafe: ${JSON.stringify(purchaseBoundary)}`);
}
let directUpdateBlocked = false;
try {
  await db.exec(`
    set role service_role;
    update public.followup_delivery_attempts set updated_at = updated_at where false;
    reset role;
  `);
} catch (error) {
  directUpdateBlocked = String(error).includes('permission denied');
  await db.exec('reset role');
}
if (!directUpdateBlocked) throw new Error('service_role direct UPDATE was not blocked');
console.log(`acl_hardening=OK positive_control_leaks=${before.rows[0].leaks} public_functions=${result.total} service_entrypoints=${result.expected_count}`);
await db.close();
