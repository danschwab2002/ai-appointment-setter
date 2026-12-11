-- Exhaustive read-only ACL inventory for every public function.
-- Any acl_status other than "ok" is a deployment blocker.

with
expected_service_role(signature) as (
    values
        ('public.activate_lancemos_pilot_scope_version(text, integer, bigint, text, text)'),
        ('public.admit_johanna_hotmart_cart_abandonment(text, jsonb, text, text)'),
        ('public.admit_and_correlate_hotmart_purchase_approved(text, jsonb, text, text)'),
        ('public.admit_precheckout_form_submission(text, jsonb, jsonb)'),
        ('public.admit_observed_lead_precheckout(text, jsonb, jsonb)'),
        ('public.admit_portable_observed_lead_precheckout(text, text, integer, text, jsonb, jsonb)'),
        ('public.admit_portable_hotmart_cart_abandonment(text, text, integer, text, jsonb, text, text)'),
        ('public.admit_portable_hotmart_payment_failure(text, text, integer, text, jsonb, text, text)'),
        ('public.admit_portable_hotmart_purchase_approved(text, text, integer, text, jsonb, text, text)'),
        ('public.begin_precheckout_test_first_touch(text, uuid, text, bigint, bigint)'),
        ('public.begin_johanna_abandonment_one_shot(text, uuid, text, bigint, bigint, text, integer, bigint)'),
        ('public.admit_johanna_payment_failure(text, jsonb, text, text)'),
        ('public.admit_johanna_funnel_event_v1(text, text, text, timestamp with time zone, text, text, text, text, text, text, text, text)'),
        ('public.begin_johanna_payment_failure_hotmart_auto(text, uuid, bigint, bigint)'),
        ('public.prepare_johanna_payment_failure_invalid_contact_retry(text, uuid, bigint, bigint)'),
        ('public.admit_inbound_commercial_case(text, integer, bigint, text)'),
        ('public.admit_inbound_commercial_case_v2(text, integer, bigint, text)'),
        ('public.admit_portable_inbound_commercial_case_v1(text, integer, bigint, text)'),
        ('public.resume_paused_conversation(bigint, text, text, integer, integer, timestamp with time zone)'),
        ('public.claim_conversation_reactivation(bigint, text, text, text, text, bigint, integer, integer, integer, timestamp with time zone)'),
        ('public.mark_human_handoff_attended(bigint, timestamp with time zone, timestamp with time zone)'),
        ('public.get_agent_turn_provenance_v1(text, text, bigint[], timestamp with time zone, timestamp with time zone)'),
        ('public.record_agent_turn_provenance_v1(text, text, bigint, text, timestamp with time zone, text, text, text, text, text, text, jsonb)'),
        ('public.register_agent_prompt_release_v1(text, text, text, text, jsonb, timestamp with time zone, text, timestamp with time zone, text)'),
        ('public.record_lead_first_name_inference_v1(text, text, text, text, text)'),
        ('public.get_lead_first_name_inference_v1(text)'),
        ('public.claim_conversation_followup_v1(bigint, bigint, bigint, text, text, text, text, text, text, text, bigint, bigint, integer, text, timestamp with time zone)'),
        ('public.claim_portable_conversation_followup_v1(bigint, bigint, bigint, text, text, text, text, text, text, text, bigint, bigint, integer, text, timestamp with time zone)'),
        ('public.get_portable_recent_payment_failure_v1(text, text, text)'),
        ('public.admit_portable_hotmart_payment_slip_event_v1(text, text, integer, text, jsonb)'),
        ('public.get_portable_person_activity_v1(text, text, text)'),
        ('public.settle_conversation_followup_v1(text, text, bigint, text, timestamp with time zone)'),
        ('public.settle_conversation_reactivation(text, text, bigint, text, timestamp with time zone)'),
        ('public.apply_chatwoot_inbound_opt_out(bigint, bigint, bigint, bigint, text, timestamp with time zone, text)'),
        ('public.apply_hotmart_purchase_approved(uuid, text, text, text, text, text, timestamp with time zone)'),
        ('public.bootstrap_proactive_lead_identity(text, uuid, text, integer, bigint, text, text)'),
        ('public.claim_chatwoot_opt_out_projections(text, timestamp with time zone, interval, integer)'),
        ('public.claim_due_followup_actions(text, timestamp with time zone, interval, integer)'),
        ('public.claim_human_handoff_projection_effects(text, integer, integer, timestamp with time zone)'),
        ('public.claim_slack_correlation_notifications(text, text, text, integer, integer, integer)'),
        ('public.claim_slack_correlation_notifications_v2(text, text, text, integer, integer, integer)'),
        ('public.claim_slack_correlation_notifications_v3(text, text, text, integer, integer, integer)'),
        ('public.claim_operator_correlation_preresolutions(text, text, text, integer, integer)'),
        ('public.get_operator_correlation_preresolution_evidence(text, text, uuid, uuid, bigint)'),
        ('public.complete_operator_correlation_preresolution(uuid, uuid, bigint, text, uuid, jsonb, text, text, text)'),
        ('public.complete_operator_correlation_preresolution(uuid, uuid, bigint, text, uuid, jsonb, text, text)'),
        ('public.release_operator_correlation_preresolution(uuid, uuid, bigint, text)'),
        ('public.complete_slack_correlation_notification(uuid, uuid, bigint, uuid)'),
        ('public.claim_slack_handoff_notifications(text, integer, integer)'),
        ('public.complete_slack_handoff_notification(uuid, uuid, bigint, uuid)'),
        ('public.release_slack_handoff_notification(uuid, uuid, bigint, text)'),
        ('public.confirm_operator_correlation_resolution(text, text, text, uuid, text, uuid)'),
        ('public.correlate_hotmart_purchase_intent(uuid)'),
        ('public.evaluate_lancemos_pilot_scope(text, integer, text, bigint, bigint, text, text, text, text, text, text, uuid)'),
        ('public.finish_precheckout_test_first_touch(uuid, text, bigint, bigint, text)'),
        ('public.finish_johanna_abandonment_one_shot(uuid, text, bigint, bigint, text)'),
        ('public.reconcile_johanna_abandonment_one_shot(text, bigint, bigint)'),
        ('public.resolve_johanna_one_shot_unverifiable_contact_deleted(uuid, text)'),
        ('public.begin_johanna_abandonment_hotmart_auto(text, uuid, uuid, text, bigint, bigint, text, integer, bigint)'),
        ('public.begin_johanna_abandonment_hotmart_auto_v2(text, uuid, uuid, bigint, bigint, text, integer, bigint)'),
        ('public.finalize_chatwoot_opt_out_projection(uuid, text, bigint, boolean, text, integer, timestamp with time zone)'),
        ('public.finalize_followup_delivery_attempt(uuid, uuid, text, bigint, text, text, uuid, text, timestamp with time zone, timestamp with time zone, timestamp with time zone)'),
        ('public.finalize_human_handoff_projection_effect(uuid, text, bigint, text, text, timestamp with time zone, timestamp with time zone)'),
        ('public.get_followup_chatwoot_context(uuid, text, bigint, timestamp with time zone)'),
        ('public.get_followup_execution_context(uuid, text, bigint, timestamp with time zone)'),
        ('public.get_human_handoff_projection_status()'),
        ('public.get_precheckout_delayed_first_touch_readiness()'),
        ('public.get_lancemos_pilot_runtime_status(text, integer, text, text, text)'),
        ('public.get_lancemos_pilot_scope_audience_mode(text, integer)'),
        ('public.get_operator_unresolved_correlation(text, text, uuid)'),
        ('public.has_chatwoot_opt_out_stop(bigint, bigint, bigint, text)'),
        ('public.list_due_hotmart_abandonment_reevaluations(timestamp with time zone, integer)'),
        ('public.list_operator_unresolved_correlations(text, text, integer, uuid)'),
        ('public.mark_lancemos_pilot_request_started(uuid, uuid, text, bigint, timestamp with time zone)'),
        ('public.mark_portable_payment_failure_request_started(uuid, uuid, text, bigint, timestamp with time zone)'),
        ('public.admit_and_plan_portable_lead_precheckout(text, text, integer, text, jsonb, jsonb, text, integer)'),
        ('public.reevaluate_portable_precheckout_action(uuid, text, bigint, timestamp with time zone, boolean, text, text, timestamp with time zone, text, boolean, boolean, boolean, boolean, boolean)'),
        ('public.mark_portable_precheckout_request_started(uuid, uuid, text, bigint, timestamp with time zone)'),
        ('public.get_portable_precheckout_pilot_runtime_status(text, integer, text, text, text)'),
        ('public.plan_lancemos_pilot_cart_recovery(uuid, uuid, text, text, text, text, integer, timestamp with time zone, bigint, bigint, text, text, integer)'),
        ('public.plan_commercial_ally_post_inbound_discount(text, text, integer, text, integer, bigint, bigint, bigint, bigint, text, timestamp with time zone)'),
        ('public.plan_portable_payment_failure_recovery(uuid, uuid, text, text, text, text, integer, timestamp with time zone, bigint, bigint, text, text, integer)'),
        ('public.prepare_operator_correlation_resolution(text, text, text, uuid, text, uuid, text, uuid)'),
        ('public.reconcile_chatwoot_opt_out_stop(bigint, bigint, bigint, text)'),
        ('public.reconcile_followup_delivery_attempt(uuid, uuid, bigint, text, text, uuid, timestamp with time zone, text, timestamp with time zone)'),
        ('public.read_johanna_funnel_dashboard_v2(integer)'),
        ('public.get_chatwoot_payment_link_candidate(uuid, text, bigint, bigint, bigint, integer, timestamp with time zone)'),
        ('public.prepare_chatwoot_payment_link_send(uuid, text, bigint, bigint, bigint, text, integer, uuid, uuid, text, text, text, text, text, timestamp with time zone)'),
        ('public.finalize_chatwoot_payment_link_send(uuid, text, bigint, text, timestamp with time zone)'),
        ('public.reserve_chatwoot_checkout_issuance_v2(uuid, text, bigint, bigint, bigint, text, text, timestamp with time zone)'),
        ('public.reserve_portable_checkout_issuance_v2(uuid, text, bigint, bigint, bigint, text, text, timestamp with time zone)'),
        ('public.reserve_portable_checkout_issuance_for_funnel_v1(uuid, text, bigint, bigint, bigint, text, text, text, timestamp with time zone)'),
        ('public.authorize_chatwoot_checkout_issuance_v2(uuid, text, bigint, bigint, bigint, text, timestamp with time zone)'),
        ('public.finalize_chatwoot_checkout_issuance_v2(uuid, text, bigint, text, timestamp with time zone)'),
        ('public.admit_and_correlate_hotmart_checkout_issuance_v2(text, jsonb, text, timestamp with time zone)'),
        ('public.record_and_finalize_followup_acceptance(uuid, uuid, text, bigint, text, text, text, timestamp with time zone)'),
        ('public.release_slack_correlation_notification(uuid, uuid, bigint, text)'),
        ('public.get_precheckout_delayed_one_shot_command(uuid)'),

        ('public.list_due_hotmart_abandonment_reevaluations_v2(timestamp with time zone, integer, boolean)'),
        ('public.reevaluate_hotmart_abandonment_timer(uuid, timestamp with time zone)'),
        ('public.reevaluate_followup_action(uuid, text, bigint, timestamp with time zone, boolean, text, text, timestamp with time zone, text, boolean, boolean, boolean, boolean, boolean)'),
        ('public.reserve_followup_delivery_attempt(uuid, text, bigint, bigint, bigint, text, text, timestamp with time zone)'),
        ('public.request_inbound_human_handoff(uuid, text, text, text, integer, timestamp with time zone, text)'),
        ('public.request_human_handoff(uuid, text, text, text, text, integer, uuid, uuid, text, bigint, timestamp with time zone)'),
        ('public.resolve_commercial_ally_runtime_binding(text, text, integer)'),
        ('public.resolve_commercial_ally_discount_policy(text, text, integer, text)'),
        ('public.schedule_precheckout_first_touch_reevaluation(uuid, uuid)'),
        ('public.set_lancemos_pilot_cohort_member(text, integer, uuid, bigint, text, text, text)'),
        ('public.set_lancemos_pilot_runtime_state(text, integer, bigint, text, text, text)'),
        ('public.configure_daily_feedback_scope_v2(uuid, text, text, text, text, text, jsonb, text, bigint, bigint, bigint, text, time without time zone, integer, text, text, text, boolean)'),
        ('public.claim_daily_feedback_collection_v1(uuid, text, text, text, text, timestamp with time zone, boolean, integer)'),
        ('public.commit_daily_feedback_batch_v1(uuid, text, text, uuid, bigint, text, text, jsonb)'),
        ('public.fail_daily_feedback_collection_v1(uuid, text, text, uuid, bigint, text, integer)'),
        ('public.claim_daily_feedback_notification_v1(uuid, text, text, text, text, timestamp with time zone, integer)'),
        ('public.mark_daily_feedback_notification_started_v1(uuid, text, text, uuid, bigint)'),
        ('public.complete_daily_feedback_notification_v1(uuid, text, text, uuid, bigint)'),
        ('public.retry_daily_feedback_notification_v1(uuid, text, text, uuid, bigint, text, integer)'),
        ('public.begin_daily_feedback_oidc_v1(text, uuid, text, timestamp with time zone)'),
        ('public.complete_daily_feedback_oidc_v1(text, text, text, text, text, text, timestamp with time zone)'),
        ('public.get_daily_feedback_review_page_v1(text, uuid)'),
        ('public.record_daily_feedback_decision_v1(uuid, text, text, uuid, uuid, text, text)'),
        ('public.get_daily_feedback_readiness_v1(text, text, timestamp with time zone)'),
        ('public.purge_expired_daily_feedback_v2(timestamp with time zone, text, text, text, integer)'),
        ('public.get_daily_feedback_conversation_context_v1(text, text, bigint, bigint, bigint[])'),
        ('public.get_daily_feedback_review_page_v2(text, uuid, text[])'),
        ('public.close_daily_feedback_batch_v1(uuid, text, text, uuid, text)'),
        ('public.read_automation_expert_flows_v1(jsonb)'),
        ('public.find_automation_expert_lead_v1(jsonb, bigint, text, text)'),
        ('public.read_automation_expert_lead_history_v1(jsonb, uuid)'),
        ('public.claim_due_recovery_coupons_v1(timestamp with time zone, text, integer, text, interval, interval, numeric, integer)'),
        ('public.settle_recovery_coupon_v1(uuid, text, text, bigint, bigint, bigint, text, timestamp with time zone, timestamp with time zone)'),
        ('public.get_recovery_coupon_for_case_v1(uuid, smallint)'),
        ('public.reserve_recovery_checkout_issuance_v1(uuid, text, bigint, uuid, text, timestamp with time zone)'),
        ('public.authorize_recovery_checkout_issuance_v1(uuid, uuid, text, bigint, timestamp with time zone)'),
        ('public.admit_portable_hotmart_payment_slip_v2(text, text, integer, text, jsonb, text, text)'),
        ('public.plan_portable_payment_slip_recovery(uuid, uuid, text, text, text, text, integer, timestamp with time zone, bigint, bigint, text, text, integer)'),
        ('public.mark_portable_payment_slip_request_started(uuid, uuid, text, bigint, timestamp with time zone)'),
        ('public.get_portable_payment_slip_pilot_runtime_status(text, integer, text, text, text)'),
        ('public.get_portable_payment_slip_send_context(uuid, text, bigint, timestamp with time zone)'),
        ('public.get_portable_payment_failure_pilot_runtime_status(text, integer, text, text, text)'),
        ('public.get_portable_payment_failure_send_context_v1(uuid, text, bigint, timestamp with time zone)'),
        ('public._portable_case_purchase_stop_reason(uuid)'),
        ('public._recovery_followup_step(uuid)'),
        ('public._recovery_renewal_requested(uuid)'),
        ('public.request_recovery_renewal_v1(bigint, bigint, bigint, bigint, text, timestamp with time zone)'),
        ('public.request_recovery_renewal_by_reply_v1(bigint, bigint, bigint, bigint, text, timestamp with time zone)'),
        ('public.get_recovery_coupon_for_conversation_v1(bigint, bigint, bigint, text)'),
        ('public.record_payment_failure_first_touch_v1(uuid, uuid, text, bigint, text, text, timestamp with time zone)'),
        ('public.get_payment_failure_followup_context_v1(uuid, text, bigint, timestamp with time zone)'),
        ('public.read_flow_engine_v1(jsonb, text)'),
        ('public.read_flow_engine_history_v1(jsonb, text, timestamp with time zone)'),
        ('public._flow_engine_run_turned_off(uuid)'),
        ('public.admit_flow_engine_hotmart_v1(uuid, uuid, text, text, text, timestamp with time zone, bigint, bigint, text, text, integer, text, integer, boolean)'),
        ('public.mark_flow_engine_request_started_v1(uuid, uuid, text, bigint, timestamp with time zone)'),
        ('public.flow_engine_execution_context_v1(uuid)'),
        ('public.read_flow_engine_routes_v1(jsonb)'),
        ('public.read_flow_engine_divergences_v1(jsonb, boolean, integer)'),
        ('public.mark_flow_engine_divergence_notified_v1(uuid, timestamp with time zone)'),
        ('public.admit_portable_hotmart_listen_only_capture_v1(text, text, integer, text, jsonb, text, text)'),
        ('public.admit_flow_engine_event_v1(jsonb, jsonb)'),
        ('public.read_flow_engine_native_flows_v1(jsonb)'),
        ('public.enqueue_flow_engine_native_event_v1(jsonb, uuid)'),
        ('public.read_flow_engine_native_event_queue_v1(jsonb, integer)'),
        ('public.finish_flow_engine_native_event_v1(uuid, boolean, timestamp with time zone)'),
        ('public.read_flow_engine_start_rejections_v1(jsonb, boolean, integer)'),
        ('public.mark_flow_engine_start_rejection_notified_v1(uuid, text, text, integer, timestamp with time zone)'),
        ('public.flow_engine_native_step_tail_v1(uuid)'),
        ('public.read_flow_engine_native_trigger_counts_v1(jsonb, text, text, timestamp with time zone)'),
        -- 20261101000100: la entrada del formulario y el freno del primer contacto nativo.
        ('public.admit_and_route_portable_lead_precheckout_v1(text, text, integer, text, jsonb, jsonb, text, integer)'),
        ('public._flow_engine_native_intent_stop_reason(uuid)'),
        -- 20261101000200: la reserva del seguimiento a 24 h nativo.
        ('public.claim_flow_engine_silence_v1(uuid, integer, text, bigint, bigint, bigint, text, text, text, text, text, text, text, bigint, bigint, integer, text, timestamp with time zone)'),
        -- 20261102000300: lo que lee el barrido nativo del seguimiento (E-269).
        ('public.read_flow_engine_native_silences_v1(jsonb)'),
        -- 20261025000100: las lecturas del motor nativo del AE y las ventas por flujo.
        ('public.read_automation_expert_native_flows_v1(jsonb)'),
        ('public.read_automation_expert_native_history_v1(jsonb, uuid)'),
        ('public.read_flow_sales_v1(jsonb, timestamp with time zone)'),
        -- 20261025000300: el link de la persona para la nota privada al derivar (F-034, D8).
        ('public.read_handoff_note_checkout_link_v1(uuid, bigint, bigint, timestamp with time zone)'),
        -- 20261025000400: las conversaciones del comprador para pausar al agente (E-100).
        ('public.read_purchase_agent_pause_conversations_v1(bigint, bigint, text, text, text)'),
        -- 20261102000200: el estado que leyo el sondeo de las solicitudes de plantilla (F-146).
        -- 20261102000400: la purga del diario de los reciclados de telefonos de prueba (F-147).
        ('public.purge_identity_recycles_v1()'),
        ('public.record_meta_template_status_v1(jsonb, uuid, text, text, text, text, boolean)'),
        -- 20261103000500: los rechazos de Meta y el unico reintento del 131049 (E-284).
        ('public.record_meta_delivery_rejection_v1(bigint, bigint, bigint, bigint, text, text, text, timestamp with time zone, bigint, boolean, timestamp with time zone)'),
        ('public.list_due_meta_first_touch_retries_v1(bigint, integer, integer, timestamp with time zone)'),
        ('public.claim_meta_first_touch_retry_v1(bigint, bigint, text, text, integer, timestamp with time zone)'),
        ('public.settle_meta_first_touch_retry_v1(uuid, text, bigint, text, timestamp with time zone)'),
        ('public.mark_meta_delivery_rejection_notified_v1(uuid, timestamp with time zone)'),
        ('public.block_meta_first_touch_retry_v1(uuid, text, timestamp with time zone)'),
        -- 20261103000700: si la persona ya es cliente (E-297).
        ('public.get_customer_status_v1(text, text[], bigint, bigint, bigint, text)'),
        -- 20261103000900: los datos y el registro de la rama del pago rechazado nativo (E-306).
        ('public.get_flow_engine_native_payment_failure_context_v1(uuid, text, bigint, timestamp with time zone)'),
        ('public.record_flow_engine_native_branch_v1(uuid, uuid, text, bigint, integer, timestamp with time zone)'),
        -- 20261103001000: las derivaciones sin atender, para el aviso por Slack (E-309).
        ('public.list_unattended_human_handoffs_v1(bigint, bigint, timestamp with time zone, integer)'),
        -- 20261103001500: las respuestas a la pregunta de entrada de una campana (E-317).
        ('public.record_segment_entry_answer_v1(bigint, bigint, bigint, text, text, timestamp with time zone)'),
        ('public.get_segment_entry_answers_v1(bigint, bigint, bigint)'),
        -- 20261103001700: la landing y la oferta de un recorrido nativo, para la campana por landing (E-321).
        ('public.flow_engine_native_campaign_origin_v1(uuid)'),
        -- 20261106000100: el cierre del caso por el cupon de una campana (E-339).
        ('public.close_recovery_case_segment_coupon_v1(uuid, uuid, text, bigint, timestamp with time zone)'),
        -- 20261107000100: el rechazo de la cuenta espera a que la cuenta vuelva (E-348).
        ('public.mark_meta_account_hold_enabled_v1(bigint, timestamp with time zone, timestamp with time zone, integer)'),
        ('public.hold_meta_account_rejection_v1(uuid, integer, timestamp with time zone)'),
        ('public.release_meta_account_holds_v1(bigint, text[], timestamp with time zone, timestamp with time zone)'),
        ('public.list_due_meta_account_hold_retries_v1(bigint, integer, timestamp with time zone)'),
        ('public.claim_meta_account_hold_retry_v1(bigint, bigint, text, text, text[], timestamp with time zone)'),
        ('public.settle_meta_account_hold_retry_v1(uuid, text, bigint, text, timestamp with time zone)'),
        ('public.block_meta_account_hold_retry_v1(uuid, text, timestamp with time zone)'),
        ('public.requeue_meta_account_hold_v1(bigint, bigint, bigint, timestamp with time zone)'),
        -- 20261108005000: las campanas del Automation Expert (E-355), el catalogo vivo y el comando del juez.
        ('public.get_live_agent_campaigns_v1(jsonb)'),
        ('public.operator_get_agent_campaign_v1(jsonb, uuid)'),
        ('public.record_agent_campaign_check_v1(jsonb, uuid, text, jsonb, text)'),
        -- 20261109000100: el sondeo de Meta y los avisos en el hilo (E-361).
        ('public.list_meta_template_requests_to_poll_v1(jsonb, integer)'),
        ('public.claim_meta_template_notices_v1(jsonb, integer)'),
        ('public.finish_meta_template_notice_v1(jsonb, uuid, text, text, text)'),
        -- 20261110000500: la oferta de la campana en el link del agente (E-410).
        ('public.reserve_portable_checkout_issuance_for_offer_v1(uuid, text, bigint, bigint, bigint, text, text, text, text, text, timestamp with time zone)'),
        -- 20261112200000: los numeros del tablero (E-507).
        ('public.read_results_v1(timestamp with time zone, timestamp with time zone, text, text[], integer, integer)'),
        -- 20261112210500: el cupon propio de un paso nativo, la lectura del bridge (E-483, C2).
        ('public.get_flow_engine_native_step_coupon_v1(uuid)'),
        -- 20261112220000: el disparo por audiencia y su lista congelada (E-484).
        -- (las tres de la pagina son de flow_change_approver, no de service_role).
        ('public.read_flow_audience_flows_v1(jsonb)'),
        ('public.read_flow_audience_candidates_v1(jsonb, uuid, integer, integer)'),
        ('public.materialize_flow_audience_occurrence_v1(jsonb, uuid, integer, jsonb, jsonb)'),
        ('public.brake_flow_audience_occurrence_v1(uuid, text)'),
        ('public.release_flow_audience_members_v1(uuid, timestamp with time zone, integer)'),
        ('public.settle_flow_audience_member_v1(uuid, uuid, text)'),
        ('public.read_flow_audience_occurrences_v1(jsonb, integer)'),
        -- 20261112230000: el arranque nativo con el tope por persona (E-483, C6).
        ('public.mark_flow_engine_request_started_v2(uuid, uuid, text, bigint, timestamp with time zone, jsonb)'),
        -- 20261113200000: la lectura de la ficha nativa (E-528, C4).
        ('public.get_flow_engine_native_payment_slip_context_v1(uuid, text, bigint, timestamp with time zone)'),
        -- 20261114000100: el correlador que decide solo (E-536, bloque A).
        ('public.claim_identity_link_cases_v1(text, text, text, integer)'),
        ('public.release_identity_link_case_v1(uuid, uuid, bigint, text)'),
        ('public.complete_identity_link_decision_v1(uuid, uuid, bigint, text, text, text, text, text, text, text[], text, text)'),
        ('public.requeue_identity_linked_events_v1(text, text)'),
        ('public.get_identity_link_destination_v1(uuid)'),
        ('public.bind_identity_link_contact_v1(uuid, uuid)'),
        ('public.read_identity_link_notices_v1(text, text, integer)'),
        ('public.mark_identity_link_notice_v1(text, text, text)'),
        -- 20261114000150: la pregunta del correlador (E-536, bloque B).
        ('public.expire_identity_link_questions_v1(text, text)'),
        ('public.claim_identity_link_question_v1(text, text, text, integer)'),
        ('public.start_identity_link_question_v1(uuid, uuid, bigint)'),
        ('public.finish_identity_link_question_v1(uuid, uuid, bigint, text, bigint, bigint, text)'),
        ('public.record_identity_link_answer_v1(text, text, bigint, text, bigint)'),
        -- 20261114000300: las ofertas huerfanas de Hotmart (E-565).
        ('public.record_hotmart_unknown_offer_v1(text, bigint, text, text, text, text, text, uuid)'),
        ('public.list_hotmart_unknown_offers_v1(text, boolean)'),
        -- 20261115000200: la lectura en vivo de los productos del AE (E-575, MP-08).
        ('public.get_live_agent_products_v1(jsonb)'),
        -- 20261116000200: el registro de permiso de WhatsApp (E-627).
        ('public.register_permission_notice_v1(jsonb)'),
        ('public.close_permission_notice_v1(text, text, timestamp with time zone)'),
        ('public.record_permission_grant_v1(jsonb)'),
        ('public.revoke_permission_grant_v1(uuid, text)'),
        -- 20261125000200: el almacen del masivo manejado por el AE (encargo 3).
        ('public.create_bulk_send_v1(jsonb, jsonb)'),
        ('public.apply_bulk_list_vetoes_v1(jsonb, uuid, jsonb)'),
        ('public.transition_bulk_send_v1(jsonb, uuid, text, text)'),
        ('public.reserve_bulk_send_recipient_v1(uuid, integer, boolean)'),
        ('public.close_bulk_send_recipient_v1(uuid, integer, jsonb)'),
        ('public.expire_bulk_send_reservations_v1(uuid, integer)'),
        ('public.read_bulk_send_batch_v1(uuid, integer)'),
        ('public.read_bulk_send_v1(jsonb, uuid)'),
        ('public.read_bulk_sends_v1(jsonb, integer)'),
        ('public.purge_bulk_list_phones_v1(timestamp with time zone)'),
        -- 20261125000300: preparar y los vetos de la base del masivo (encargo 3b).
        ('public.record_bulk_send_prepared_v1(uuid, integer, jsonb)'),
        ('public.read_bulk_send_prepared_v1(uuid, integer[])'),
        ('public.read_bulk_send_members_v1(uuid, integer, integer)'),
        ('public.read_bulk_list_base_vetoes_v1(jsonb, uuid, text[])'),
        -- 20261125000400: el registro por persona del masivo, para el reporte (D10 del #511).
        ('public.read_bulk_send_recipients_v1(uuid, integer, integer)'),
        -- 20261126100000: la pausa del agente (5.4), la lectura del turno y lo retenido.
        ('public.get_live_agent_global_pauses_v1(jsonb)'),
        ('public.record_agent_global_pause_hold_v1(jsonb, uuid, bigint)'),
        -- 20261126200000: la instruccion temporal publicada y vigente, para el turno (5.3 de Z1).
        ('public.get_live_agent_temporary_instruction_v1(jsonb)'),
        -- 20261126300000: exportar contactos (1.3); las de la pagina son de flow_change_approver.
        ('public.create_contact_export_v1(jsonb, jsonb)'),
        ('public.read_contact_export_v1(jsonb, uuid)'),
        ('public.read_contact_export_people_v1(jsonb, text, integer)'),
        -- 20261126400000: las reglas de palabra clave vivas, para el bridge (Z1 3.9).
        ('public.get_live_keyword_rules_v1(jsonb)'),
        -- 20261126500000: las corridas del juez de una campana que pide el AE (4.9, F-163).
        ('public.start_agent_campaign_judge_run_v1(jsonb, uuid, text, timestamp with time zone, integer)'),
        ('public.finish_agent_campaign_judge_run_v1(jsonb, uuid, text, jsonb, text)'),
        ('public.get_agent_campaign_judge_run_v1(jsonb, uuid, timestamp with time zone)'),
        -- 20261126600000: la version publicada del conocimiento vivo del AE (pieza 5.5).
        ('public.get_live_agent_knowledge_v1(jsonb)'),
        -- 20261126800000: las campanas en reposo con bloque minimo (4.8, agent-campaign-phases-v1).
        ('public.get_agent_campaign_rests_v1(jsonb)'),
        -- 20261127100000: los frenos ante Meta (F1, meta-enforcement-brakes-v1).
        ('public.record_meta_template_categories_v1(jsonb, text, jsonb, timestamp with time zone)'),
        ('public.record_meta_template_category_webhook_v1(jsonb, text, jsonb)'),
        ('public.record_meta_account_event_v1(jsonb, text, jsonb)'),
        ('public.get_meta_enforcement_state_v1(jsonb, text)'),
        ('public.act_on_meta_enforcement_v1(jsonb, text, text, jsonb, text, text)'),
        ('public.claim_meta_enforcement_notices_v1(jsonb, integer)'),
        ('public.finish_meta_enforcement_notice_v1(jsonb, uuid, text, text)'),
        -- 20261127500000: la entrada del registro a un evento (4.3, own-forms-v1).
        ('public.admit_and_route_registration_lead_precheckout_v1(text, text, integer, text, jsonb, jsonb, text, text)'),
        -- 20261128200000: la reanudacion por la decision vista de una persona (E-577).
        ('public.resume_paused_conversation_by_operator_v1(bigint, text, integer, timestamp with time zone)'),
        -- 20261128300000: el cierre de la conversacion que Chatwoot resolvio (parte 3 de E-539).
        ('public.close_resolved_conversation_v1(bigint, text, timestamp with time zone)'),
        -- 20261128400000: el freno por salud del recordatorio de un registro (T6).
        ('public.defer_registration_reminder_for_meta_health_v1(uuid, text, bigint, timestamp with time zone, text)'),
        -- 20261203100000: las listas para ir a buscar de la exportacion (contact-export-v1.1); la de la pagina es
        -- de flow_change_approver.
        ('public.read_contact_export_recover_v1(jsonb, text, timestamp with time zone, timestamp with time zone, integer)'),
        -- 20261210100000: la lectura v2 del binding con las ofertas sumadas por el AE (instance-offer-additions-v1).
        ('public.resolve_commercial_ally_runtime_binding_v2(text, text, integer)'),
        -- 20261211100000: las personas de un masivo que ya estan en el tope por persona (G1-16).
        ('public.read_bulk_send_person_cap_v1(jsonb, uuid, integer[], jsonb, timestamp with time zone)'),
        -- 20261211200000: el medio del encabezado de una plantilla (template-header-media-v1, G1-17 E3): las
        -- publicadas de la bandeja y el recheo diario; las del AE y las de la pagina son de sus roles.
        ('public.resolve_template_header_media_v1(jsonb, integer)'),
        ('public.record_template_header_media_check_v1(jsonb, uuid, text, text)')
),
functions as (
    select
        p.oid,
        format(
            'public.%I(%s)',
            p.proname,
            oidvectortypes(p.proargtypes)
        ) as signature,
        p.prorettype::regtype::text as result_type,
        p.prosecdef as security_definer,
        coalesce(array_to_string(p.proconfig, ','), '') as function_config,
        has_function_privilege('anon', p.oid, 'execute') as anon_execute,
        has_function_privilege('authenticated', p.oid, 'execute') as authenticated_execute,
        has_function_privilege('service_role', p.oid, 'execute') as service_role_execute
    from pg_proc p
    join pg_namespace n on n.oid = p.pronamespace
    where n.nspname = 'public'
)
select
    f.signature,
    f.result_type,
    f.security_definer,
    f.function_config,
    (e.signature is not null) as expected_service_role_execute,
    f.anon_execute,
    f.authenticated_execute,
    f.service_role_execute,
    case
        when f.anon_execute or f.authenticated_execute then 'api_role_execute_leak'
        when f.result_type = 'trigger' and f.service_role_execute then 'trigger_service_execute_leak'
        when f.service_role_execute is distinct from (e.signature is not null) then 'service_role_allowlist_mismatch'
        when f.security_definer and position('search_path=' in f.function_config) = 0 then 'security_definer_search_path_missing'
        else 'ok'
    end as acl_status
from functions f
left join expected_service_role e using (signature)
order by f.signature;
