"""ASGI application for the Chatwoot webhook bridge."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import math
import os
import re
import socket
import tempfile
import time
import tomllib
import unicodedata
import uuid
from contextlib import asynccontextmanager, nullcontext
from dataclasses import asdict as dataclass_asdict, dataclass, fields as dataclass_fields
from dataclasses import replace as dataclass_replace
from datetime import UTC, datetime, timedelta
from datetime import time as dt_time
from pathlib import Path
from types import MappingProxyType
from typing import Any, AsyncGenerator, Awaitable, Callable, Iterable, Mapping, Protocol
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx
from fastapi import (
    BackgroundTasks,
    FastAPI,
    Header,
    HTTPException,
    Request,
    Response,
    status,
)

from bridge.audio_transcription import (
    DEFAULT_TRANSCRIPTION_MODELS,
    AudioTranscriber,
    AudioTranscriptionError,
    needs_audio_transcription,
)
from bridge.inbound_attachments import (
    ATTACHMENT_WITHOUT_TEXT_REPEATED_REASON,
    attachment_without_text_kinds,
    attachment_without_text_note,
    attachment_without_text_refs,
    describe_attachments_without_text,
    is_repeated_attachment_without_text,
)
from bridge.business_auto_reply import (
    batch_is_business_auto_reply,
    has_business_auto_reply_shape,
    is_button_reply,
)
from bridge.chatwoot import (
    DEFAULT_CONVERSATION_SCAN_PAGES,
    MAX_CONVERSATION_SCAN_PAGES,
    ChatwootClient,
    ChatwootHistoryScanLimitError,
    ChatwootProtocolError,
    ChatwootReplyDeliveryUnknownError,
    StalledChatwootConversation,
    TeamMessageTimestampError,
    seconds_since_last_team_message,
)
from bridge.chatwoot_inbox import (
    BoundedChatwootWorkError,
    ChatwootStalledConversationMonitor,
    ChatwootWorker,
    DurableChatwootInbox,
    RetryableChatwootWorkError,
)
from bridge.followup_discount import (
    COUPON_CODE_RE,
    DEFAULT_MIN_INBOUND_AGE_SECONDS,
    ConversationFollowupSweeper,
)
from bridge.reactivation import ConversationReactivationSweeper
from bridge.commercial_ally import CommercialAllyConfig, JOHANNA_COMMERCIAL_ALLY, OfferOverlay
from bridge import offer_overlay as offer_overlay_module
from bridge.commercial_knowledge import CommercialKnowledge
from bridge.segment_knowledge import (
    SEGMENT_CONTEXT_KEY,
    SegmentCatalog,
    TurnSegment,
    knowledge_product_names,
    load_segment_catalog,
)
from bridge.instance_manifest import (
    GHL_RISK_GATED_FLOWS,
    INTENT_PERMISSION_FLOWS,
    InstanceManifest,
)
from bridge.purchase_agent_pause import (
    PurchaseAgentPause,
    purchase_pause_note_present,
)
from bridge.product_label import ProductLabeler
from bridge.product_routes import HotmartUnrouted, ProductRoute, ProductRoutes, followup_product_labels
from bridge.checkout_delivery import CheckoutDeliveryError, deliver_checkout_issuance_v2
from bridge.payment_link_coupon import coupon_applied_in_context, fixed_coupon_fits_product, mark_payment_link_coupon, mark_segment_link_coupon, segment_cart_discount_brake, segment_coupon_fits_product, segment_coupon_for_labels, segment_link_coupon, segment_link_offer, SegmentOfferLink, validate_payment_link_coupon_code  # noqa: E501 - una sola linea: las citas por linea de app.py (flow_parity.py) no se corren
from bridge.filtering import ConversationResolved, EventDecision, LabelRemoval, classify_chatwoot_conversation_resolved, classify_chatwoot_event, classify_chatwoot_label_removal  # noqa: E501
from bridge.agent_provenance import AgentTurn, CONTEXT_BUILDER_VERSION
from bridge.hermes import AGENT_TURN_FAILED_REASON_CODE, EXCLUSIVE_PHASE_OTHER_PRODUCT, HermesShadowProcessor, agent_turn_failure_to_hand_off, payment_link_product  # noqa: E501 - una sola linea: las citas por linea de app.py (flow_parity.py) no se corren
from bridge.hotmart import (
    EVENT_CART_ABANDONMENT,
    EVENT_PURCHASE_APPROVED,
    EVENT_PURCHASE_BILLET_PRINTED,
    EVENT_PURCHASE_CANCELED,
    PAYMENT_SLIP_EVENT_TYPES,
    classify_hotmart_event,
    hotmart_event_freshness,
    parse_hotmart_purchase_payload,
    parse_hotmart_payment_failure_payload,
    parse_hotmart_payment_slip_payload,
    parse_hotmart_payload,
    verify_hotmart_token,
)
from bridge.handoff_link_note import (
    handoff_link_note_body,
    handoff_link_note_marker,
)
from bridge import price_guard as price_guard_module
from bridge import hotmart_unknown_offers as unknown_offers_module
from bridge import permission_connectors as permission_connectors_module
from bridge import handoff_notice
from bridge.handoff_notice import (
    HANDOFF_NOTICE_DECISION,
    handoff_notice_already_sent,
    handoff_notice_text,
)
from bridge.safety_handoff import (
    SAFETY_REPLY_DECISION,
    is_safety_handoff,
    safety_reply_text,
    validate_safety_help_line,
)
from bridge.inbound_handoff import request_handoff_for_inbound_proposal
from bridge.ghl_precheckout_adapter import (
    FORM_LANDING_ACTIVE,
    GhlAdapterRejection,
    ghl_body_token,
    parse_ghl_body,
    translate_ghl_form_submission,
)
from bridge.lead_precheckout import LeadPrecheckoutSubmission, parse_lead_precheckout
from bridge.own_forms import (
    GHL_CONTACT_TIMEOUT_SECONDS,
    GHL_CONTACTS_UPSERT_URL,
    OWN_FORM_ADMISSION_REGISTRATION,
    OWN_FORM_BODY_LIMIT_BYTES,
    OwnFormRejection,
    OwnFormSubmission,
    SlidingWindowLimiter,
    fallback_checkout_url,
    free_registration_target,
    render_embed_js,
    own_form_admission,
    registration_flow_missing,
    registration_health_brake,
    render_page_html,
    translate_own_form_submission,
    webhook_copy,
    ghl_contact_upsert_body,
    ghl_contact_upsert_headers,
    ghl_contact_upsert_result,
    read_ghl_contact_token,
)
from bridge.handoff_wait_alerts import (
    DEFAULT_RETURN_AFTER_HOURS,
    RETURN_AFTER_HOURS_RANGE,
    HandoffReturnToAgent,
    HandoffWaitAlertSweeper,
)
from bridge.meta_delivery import (
    DEFAULT_RETRY_MAX_AGE_SECONDS as META_RETRY_MAX_AGE_SECONDS,
    DEFAULT_ACCOUNT_HOLD_CODES as META_ACCOUNT_HOLD_DEFAULT_CODES,
    DEFAULT_ACCOUNT_HOLD_MAX_AGE_SECONDS as META_ACCOUNT_HOLD_DEFAULT_MAX_AGE_SECONDS,
    MAX_RETRY_MAX_AGE_SECONDS as META_RETRY_MAX_MAX_AGE_SECONDS,
    MIN_ACCOUNT_HOLD_MAX_AGE_SECONDS as META_ACCOUNT_HOLD_MIN_MAX_AGE_SECONDS,
    NEVER_ACCOUNT_HOLD_CODES as META_NEVER_ACCOUNT_HOLD_CODES,
    AccountHoldConfig as MetaAccountHoldConfig,
    MetaDeliveryRejectionSweeper,
    RetryConfig as MetaFirstTouchRetryConfig,
    parse_account_hold_codes as parse_meta_account_hold_codes,
    parse_retry_templates as parse_meta_retry_templates,
)
from bridge.approved_templates import TEMPLATE_VIDEO_HEADER_ENV
from bridge.messaging import (
    ChatwootMessageSender,
    FinalMetaEffectGate,
    MessageSender,
    PaymentSlipStepTemplate,
    WhatsAppTemplateConfig,
    allowed_phone_from_jid,
)
from bridge.payment_slip_reminders import PAYMENT_SLIP_STEPS
from bridge.opt_out import detect_explicit_opt_out
from bridge.opt_out_confirmation import (
    OPT_OUT_CONFIRMATION_DECISION,
    OPT_OUT_CONFIRMATION_DEFAULT_TEXT,
    OPT_OUT_CONFIRMATION_OUTCOMES,
    opt_out_confirmation_already_sent,
    validate_opt_out_confirmation_text,
)
from bridge import automation_expert_chatwoot, flow_approval, flow_change_api
from bridge import template_approval, template_chat_submit, template_request, template_request_api
from bridge import agent_campaign_api, agent_campaigns, campaign_approval, campaign_judge_api
from bridge import campaign_conversation
from bridge import agent_global_pause
from bridge import meta_enforcement
from bridge import temporary_instruction, temporary_instruction_api, temporary_instruction_page
from bridge import knowledge_approval, live_knowledge, live_knowledge_api
from bridge import knowledge_harness
from bridge import agent_offer_api, offer_approval
from bridge import template_media_api, template_media_approval, template_media_recheck
from bridge import header_media_layer
from bridge import header_media_probe
from bridge import agent_product_api
from bridge import contact_export
from bridge.flow_audience_store import ChatwootLabelIndex
from bridge import keyword_flow_trigger, keyword_rule_api, keyword_rule_approval, keyword_rules
from bridge import flow_audience_page
from bridge.flow_audience_sweeper import (
    HEALTH_KEY_VARIABLE as FLOW_AUDIENCE_HEALTH_KEY_VARIABLE,
)
from bridge.flow_audience_sweeper import (
    HEALTH_PATH_VARIABLE as FLOW_AUDIENCE_HEALTH_PATH_VARIABLE,
)
from bridge.flow_audience_sweeper import file_health_reader
from bridge.flow_audience_wiring import FlowAudience, build_flow_audience
from bridge.bulk_send_wiring import BulkSend, build_bulk_send
from bridge.meta_templates import MetaTemplatesClient
from bridge.template_status import CATALOG_WAITS as TEMPLATE_CATALOG_WAITS
from bridge.template_status import MetaTemplateStatusWorker, TemplateStatusStore, slack_token_problem
from slack_correlation.client import SlackClient
from bridge.automation_expert_read import (
    CHATWOOT_MAX_MESSAGES_PER_CONVERSATION,
    CHATWOOT_READ_TIMEOUT_SECONDS,
    MAX_FLOWS_BODY_BYTES,
    MAX_HISTORY_BODY_BYTES,
    ChatwootRead,
    InstanceMark,
    InvalidReadEvidence,
    LookupRejected,
    ResponseTooLarge,
    ScopeRef,
    apply_executors,
    attach_sales,
    build_flows,
    build_history,
    build_native_flows,
    build_lookup,
    checked_size,
    decode_cursor,
    envelope as automation_expert_envelope,
    gap as automation_expert_gap,
    instance_products as automation_expert_instance_products,
    flow_settings_from,
    parse_flow_key,
    parse_lead_ref,
    parse_limit,
    parse_lookup,
)
from bridge.phones import equivalent_whatsapp_phones, whatsapp_phone_region
from bridge.operator_correlations import (
    InvalidCorrelationEvidence,
    build_unresolved_correlation,
)
from bridge.operator_correlation_resolutions import (
    InvalidCorrelationResolution,
    build_resolution_command,
    build_resolution_result,
    resolve_actor_ref,
    validate_actor_prefix,
    validate_confirm_resolution,
    validate_prepare_resolution,
)
from bridge.payment_link import (
    PaymentLinkConfig,
    PaymentLinkUnavailable,
    build_payment_link,
    render_payment_link_reply,
)
from bridge.precheckout import PrecheckoutScope, parse_emulated_precheckout_submission
from bridge.recovery_agent import RecoveryAgentClient
from bridge.reply_splitter import (
    HermesReplySplitter,
    ReplySplitManifestConflictError,
    ReplySplitManifestStorageError,
    validate_reply_parts,
)
from bridge.lead_first_name import (
    FirstNameInferenceClient,
    infer_and_record_first_name,
    resolve_greeting_name,
)
from bridge.identity_link import (
    IdentityLinkClient,
    IdentityLinkNotifier,
    IdentityLinkWorker,
    IdentityQuestionRound,
    IdentityQuestionTemplate,
    record_reply_if_answer,
)
from bridge.identity_link_store import IdentityLinkSupabaseStore
from bridge.correlation_preresolution import (
    CorrelationPreresolutionClient,
    CorrelationPreresolutionWorker,
)
from bridge.security import verify_chatwoot_signature
from bridge.slack_handoff_projection import SlackHandoffProjectionWorker
from bridge.slack_projection import SlackCorrelationProjectionWorker
from bridge.slack_runtime import SlackBridgeRuntime, create_slack_bridge_runtime
from bridge.native_flows import native_intent_admission
from bridge.native_silence import NativeSilenceSpec, NativeSilenceSweepers
from bridge.supabase import (
    NATIVE_FLOW_ROW_INVALID,
    AutomationExpertResponseTooLarge as SupabaseResponseTooLarge,
    PILOT_SCOPE_CONSENTED_AUDIENCE_MODES,
    InboundCommercialCaseAdmissionResult,
    OperatorCorrelationResolutionError,
    PilotBoundaryConfig,
    CustomerStatus,
    PersonActivity,
    PrecheckoutAdmissionResult,
    RecentPaymentFailure,
    SupabaseClient,
    SupabaseError,
    SupabasePermanentError,
    SupabaseRpcMissing,
    sck_carries_hermes_issuance,
)
from bridge.hotmart_api import HotmartApiClient, load_hotmart_api_credentials
from bridge.hotmart_club import (
    CLUB_READ_ENV as HOTMART_CLUB_READ_ENV,
    CLUB_SUBDOMAIN_ENV as HOTMART_CLUB_SUBDOMAIN_ENV,
    HOTMART_ACCESS_CONTEXT_KEY,
    AccessReading,
    HotmartClubReader,
    access_context_entry,
    access_note_body,
    access_note_marker,
    mentions_access,
    normalize_email as normalize_hotmart_email,
)
from bridge.cart_discount import format_price
from bridge.payment_slip_first_touch import (
    PaymentSlipFirstTouchConfig,
    PaymentSlipPlanningConfig,
)
from bridge.cart_first_touch import CartDiscountConfig
from bridge.cart_followups import CartFollowupConfig, is_cart_renewal_request
from bridge.payment_failure_followups import PaymentFailureFollowupConfig
from bridge.payment_failure_variant import (
    VARIANT_COUPON,
    VARIANT_DECLINED,
    VARIANT_INSUFFICIENT_FUNDS,
    VARIANT_TWO_REFUSALS,
    PaymentFailurePlanningConfig,
    PaymentFailureVariantsConfig,
)
from bridge.recovery_coupon_reply import (
    RECOVERY_COUPON_CONTEXT_KEY,
    recovery_coupon_context,
    reply_may_renew,
)
from bridge.recovery_coupons import RecoveryCouponWorker
from bridge.native_personal_coupon import NativePersonalCouponConfig
from bridge.supabase import NativePersonCap
from bridge.campaign_inbound_entry import campaign_inbound_entry_setup as _campaign_inbound_entry_setup
from bridge.segment_labels import (
    automation_expert_segments,
    segment_labels_setup as _segment_labels_setup,
)
from bridge.campaign_entry import CampaignEntryLabels as _CampaignEntryLabels
from bridge.campaign_entry import campaign_entry_labels as _campaign_entry_labels
from bridge.customer_status import (
    CUSTOMER_LINK_REQUEST_REASON,
    CUSTOMER_STATUS_CONTEXT_KEY,
    conversation_labels,
    customer_entry_for,
    customer_status_entries,
    is_customer_of_anything,
)
from bridge.event_log import configure_bridge_event_log, hotmart_log_fields
from bridge.flow_definition import InstanceRuntime
from bridge.flow_validator import NativeRuntime
from bridge.flow_engine_runtime import (
    DivergenceNotifier,
    FlowEngineRuntime,
    StartRejectionNotifier,
)
from bridge.worker import (
    DurableDispatcher,
    HotmartAbandonmentTimerWorker,
    HumanHandoffProjectionWorker,
    OptOutProjectionWorker,
    ResolutionWorker,
)

logger = logging.getLogger(__name__)
CHATWOOT_WEBHOOK_BODY_LIMIT_BYTES = 1024 * 1024
HOTMART_WEBHOOK_BODY_LIMIT_BYTES = 1024 * 1024
PRECHECKOUT_WEBHOOK_BODY_LIMIT_BYTES = 64 * 1024
JOHANNA_FUNNEL_EVENT_BODY_LIMIT_BYTES = 8 * 1024
JOHANNA_FUNNEL_EVENT_MAX_AGE = timedelta(days=31)
JOHANNA_FUNNEL_EVENT_FUTURE_TOLERANCE = timedelta(minutes=5)
CHATWOOT_CONVERSATION_RESET_COMMAND = "/nuevo"
CHATWOOT_CONVERSATION_RESET_CONFIRMATION = "Memoria eliminada."
PRECHECKOUT_FIRST_TOUCH_TEMPLATE_NAME = "libre_ansiedad_test_first_touch_v1"
PRECHECKOUT_FIRST_TOUCH_COPY_VERSION = "libre-ansiedad-precheckout-first-touch-v1"
JOHANNA_ABANDONMENT_TEMPLATE_NAME = "johanna_carrito_abandonado_01"
JOHANNA_ABANDONMENT_COPY_VERSION = "johanna-abandonment-one-shot-v1"
JOHANNA_PAYMENT_FAILURE_TEMPLATE_NAME = "johanna_compra_fallida_01"
JOHANNA_PAYMENT_FAILURE_COPY_VERSION = "johanna-payment-failure-one-shot-v1"
JOHANNA_ABANDONMENT_BODY_LIMIT_BYTES = 8 * 1024
# Tope de FIRST_TOUCH_ACTIVE_CONVERSATION_GUARD_SECONDS: un dia. La ventana es
# para no pisar una conversacion viva, no para callar a quien escribio ayer.
FIRST_TOUCH_ACTIVE_CONVERSATION_GUARD_MAX_SECONDS = 86_400
# G1-10b: cuanto vale la lectura de Hotmart de una conversacion, y cuantas se
# guardan a la vez (la mas vieja sale primero).
HOTMART_ACCESS_CACHE_SECONDS = 6 * 3600
HOTMART_ACCESS_CACHE_MAX = 500
PORTABLE_RUNTIME_BOOLEAN_CAPABILITIES = frozenset({
    # own-forms-v1: los formularios propios (pagina /f/<clave> y embed.js). Lo
    # de cada aliada son sus [[formularios_propios]]; por instancia, solo
    # prenderlo. Apagado, las rutas no existen (404).
    "own_forms_enabled",
    # 4.3 (D-43.3): un formulario propio de registro a un evento no recibe el
    # primer contacto comercial. Lo especifico (que formulario es de registro)
    # es de [[formularios_propios]]; por instancia, solo prenderlo.
    "own_forms_registration_flow_enabled",
    # T6 (4.3 parte 3): el recordatorio antes del evento en el flujo de la confirmacion. Lo especifico (la fecha
    # del evento, la antelacion, la plantilla) vive en el flujo; por instancia, solo prenderlo.
    "own_forms_registration_reminder_enabled",
    # own-forms-ghl-contact-v1: el contacto en una subcuenta de GHL por su API. Lo de cada
    # aliada es el ``ghl_contacto`` de [[formularios_propios]] y el archivo del token; por
    # instancia, solo prenderlo.
    "own_forms_ghl_contact_upsert_enabled",
    "chatwoot_human_pause_enabled",
    # Levantar la pausa no depende del aliado: lo unico especifico es el id del
    # macro de Chatwoot, que ya es configuracion por runtime.
    "conversation_resume_enabled",
    # E-571: la misma reanudacion, disparada por el conversation_updated que
    # saca la etiqueta; no depende del aliado.
    "chatwoot_label_removal_resume_enabled",
    # Parte 3 de E-539: cerrar la conversacion del setter que el equipo
    # resolvio en Chatwoot; no depende del aliado.
    "chatwoot_resolved_close_enabled",
    # Reactivar tampoco depende del aliado: lo especifico es el nombre de la
    # plantilla aprobada, que ya es configuracion por runtime.
    "conversation_reactivation_enabled",
    # El seguimiento con cupon: con manifiesto, el barredor reserva con
    # claim_portable_conversation_followup_v1 (el link sale de la reserva
    # portable, y solo en una conversacion adoptada) y resuelve la identidad
    # como el entrante (52/521). La plantilla y el producto tienen que ser los
    # de [plantillas].descuento y [hotmart] del manifiesto. Con el binding v1
    # (COMMERCIAL_ALLY_CONFIG_PATH) no arranca: _validate_conversation_followup.
    "conversation_followup_enabled",
    # E-284: los rechazos de Meta (registrar), el unico reintento del 131049 del
    # primer contacto y el cierre con aviso del 131026. Las reglas son del
    # producto; por instancia, prenderlas y la lista de plantillas que se
    # reintentan (META_FIRST_TOUCH_RETRY_TEMPLATES).
    "meta_delivery_rejections_enabled",
    "meta_first_touch_retry_enabled",
    "meta_unreachable_close_enabled",
    # E-348 (P-33): el rechazo de la cuenta (131042) no gasta el toque. Por
    # instancia, prenderlo; los codigos y el vencimiento tienen default.
    "meta_account_hold_retry_enabled",
    # E-309: el aviso por Slack de las derivaciones sin atender. Por instancia,
    # prenderlo y el umbral en horas corridas (sin corte por horario, E-309b).
    "handoff_wait_alerts_enabled",
    # E-681 (handoff-return-to-agent-v1): la vuelta al agente de una derivacion
    # que nadie atiende. Por instancia, prenderlo; el umbral tiene default.
    "handoff_return_to_agent_enabled",
    "hermes_shadow_enabled",
    "automated_replies_enabled",
    "reply_splitter_enabled",
    "portable_hotmart_recovery_enabled",
    "portable_hotmart_payment_failure_enabled",
    # La ficha de pago (C1): la tabla por medio y pais, el evento, el flujo y
    # la plantilla salen del manifiesto; el scope y la politica, de
    # LANCEMOS_PILOT_PAYMENT_SLIP_SCOPE_* y PAYMENT_SLIP_FOLLOWUP_POLICY_*.
    "portable_hotmart_payment_slip_enabled",
    # E-528 (C4, D-P25-6): PORTABLE_HOTMART_PAYMENT_SLIP_LEGACY_ENABLED=false,
    # la ficha solo nativa (por defecto False: ATT1 no cambia).
    "portable_hotmart_payment_slip_native_only",
    # B1 del pago rechazado (cuatro variantes con el link y, cuando
    # corresponde, el cupon): las plantillas son del runtime, y el scope y la
    # politica propios de LANCEMOS_PILOT_PAYMENT_FAILURE_SCOPE_* y
    # PAYMENT_FAILURE_FOLLOWUP_POLICY_*.
    "payment_failure_variants_enabled",
    # El pago rechazado con su scope y su politica propios, sin las variantes
    # (E-157): la plantilla de hoy (WABA_PAYMENT_FAILURE_TEMPLATE_NAME), con la
    # gracia de su politica y los topes de su scope. El carrito no cambia.
    "payment_failure_own_policy_enabled",
    # G3 de Maribel (E-177): el primer toque manda en la conversacion abierta
    # del contacto en vez de abrir otra. No lleva nada del manifiesto.
    "first_touch_reuse_open_conversation_enabled",
    # B2 o Z del pago rechazado, 24 h despues de B1 (contrato
    # portable-payment-failure-followup-v1); las plantillas son del runtime y
    # el paso, de la politica del pago rechazado de la instancia.
    "payment_failure_followup_enabled",
    "portable_hotmart_purchase_stop_enabled",
    # El modo «solo guardar» (E-057): guarda el carrito y el pago rechazado con
    # las admisiones portables y los deja ignored / listen_only_capture
    # (migracion 20261024000100). No manda nada y no esta atado a ningun flujo
    # del manifiesto: exige solo el freno por compra.
    "portable_hotmart_capture_enabled",
    # El cupon personal del carrito (A1): crea y verifica el cupon en la API
    # de Hotmart; lo especifico (prefijo, credenciales) es del runtime.
    "recovery_coupon_worker_enabled",
    # A1 del carrito con ese cupon y el link de recuperacion (decision de
    # Dan del 18/10); la plantilla y el precio son del runtime.
    "recovery_discount_first_touch_enabled",
    # A2 y Z del carrito, despues de A1 (contrato portable-cart-followups-v1);
    # las plantillas son del runtime y los pasos, de la politica de la instancia.
    "recovery_cart_followups_enabled",
    # E-267: la respuesta escrita a A2 reactiva el cupon como el boton, y el
    # agente recibe el cupon vigente de la persona. La regla es del producto;
    # por instancia, solo prenderlo (con el conocimiento que usa el dato).
    "recovery_coupon_by_reply_enabled",
    # E-297: si la persona ya es cliente, en la entrada del agente, y el freno
    # del link y del cupon de lo que ya compro. La regla es del producto; por
    # instancia, solo prenderlo.
    "agent_customer_status_enabled",
    # E-311: los segmentos por etiqueta (conocimiento extra mientras la
    # conversacion tiene la etiqueta y el segmento esta vigente). La regla es
    # del producto; lo de cada aliada son sus [[agente.segmentos]].
    "agent_segments_enabled",
    # E-355 (agent-campaigns-v1): la campana que arma el Automation Expert y que
    # aprueba un duenio en la pagina, sin subir nada al servidor. Portable: por
    # instancia, solo prenderlo.
    "agent_campaigns_enabled",
    # E-410: el link del agente sale con la oferta de la campana vigente
    # ([oferta].codigo_oferta). La regla es del producto; por instancia, solo
    # prenderlo (con la oferta declarada y sembrada en el catalogo).
    "agent_campaign_offer_link_enabled",
    # E-411: la herencia, el etiquetar del flujo y la entrada por landing u
    # oferta leen tambien las campanas del AE. Exige AGENT_CAMPAIGNS_ENABLED;
    # cada camino sigue detras de su flag. Por instancia, solo prenderlo.
    "agent_campaign_label_paths_enabled",
    # flow-chosen-labels-v1: un flujo pone la etiqueta que se elija y una campana
    # del AE se puede entrar solo por su etiqueta. Por instancia, solo prenderlo.
    "flow_chosen_labels_enabled",
    # 5.3 de Z1 (agent-temporary-instruction-v1): la instruccion temporal para
    # todas las conversaciones, redactada por el AE y aprobada en la pagina.
    # Portable: por instancia, solo prenderlo; apagado no existen las rutas, no
    # se lee la base y el pedido a Hermes es el de siempre.
    "agent_temporary_instruction_enabled",
    # 4.8 (agent-campaign-phases-v1): las fases fechadas de una campana del AE y
    # su bloque minimo. Exige AGENT_CAMPAIGNS_ENABLED. Por instancia, solo
    # prenderlo; apagado una campana con fases no se guarda ni se sirve.
    "agent_campaign_phases_enabled",
    # E-569 (product-card-v1, MP-07): el producto que suma el Automation
    # Expert, como dato (proponer, validar, listar). Portable: por instancia,
    # solo prenderlo; apagado no existen las rutas ni se llama a la base.
    "agent_products_enabled",
    # E-684 (instance-offer-additions-v1, G1-06 E2): el AE propone y valida una
    # oferta nueva de un producto que la instancia ya tiene. Portable: por
    # instancia, solo prenderlo; apagado no existen las rutas ni se llama a la base.
    "agent_offer_additions_enabled",
    # G1-17 E3 (template-header-media-v1): el medio del encabezado de una
    # plantilla, propuesto por el AE y aprobado en la pagina. Portable: por
    # instancia, solo prenderlo; apagado no existen las rutas ni se llama a la base.
    "template_media_layer_enabled",
    # G1-17 E5 (template-header-media-v1 §10): el AE pide a Meta una plantilla
    # con imagen o video. Portable: por instancia, prenderlo con META_APP_ID;
    # apagado, un borrador con encabezado_medio se bloquea al validarlo.
    "meta_templates_media_enabled",
    # DAN-269 (template-request-v1 1.4.0): el AE manda la plantilla validada a
    # pedido de un aprobador. Portable: por instancia, solo prenderlo.
    "meta_templates_chat_submit_enabled",
    # 4.9 (agent-campaign-judge-v1): el AE pide el juez de una campana y el
    # bridge lo corre. Portable: por instancia, prenderlo con el SOUL comun.
    "automation_expert_judge_enabled",
    # 4.9 parte 2 (D-49.9): probar una campana conversando. Portable: por
    # instancia, prenderlo junto con el juez.
    "automation_expert_campaign_conversation_enabled",
    # live-knowledge-v1 (5.5): el conocimiento base editado por el AE, aprobado
    # en la pagina y servido en vivo. Portable: por instancia, solo prenderlo;
    # apagado no existen las rutas ni se lee la base para esto.
    "agent_live_knowledge_enabled",
    # 5.5 parte 2: el arnes F-055 sobre un borrador del conocimiento. Portable:
    # por instancia, prenderlo con el SOUL comun y los casos de la instancia.
    "agent_live_knowledge_harness_enabled",
    # Encargo 6 del masivo manejado por el AE: el borrador, el estado y la
    # lista de masivos. Portable: por instancia, solo prenderlo; apagado no
    # existen las rutas ni se llama a la base.
    "bulk_send_enabled",
    # G1-17 E2: el masivo con encabezado de video. Portable: por instancia,
    # solo prenderlo; apagado, un VIDEO se rechaza al proponerlo, como hasta hoy.
    "template_video_header_enabled",
    # 5.4 (agent-global-pause-v1): pausar al agente para todas, por etiqueta o
    # por producto, desde el AE. Portable: por instancia, solo prenderlo;
    # apagado no se lee la base y las rutas no existen.
    "agent_global_pause_enabled",
    # F1 (meta-enforcement-brakes-v1): los frenos ante Meta (recategorizacion,
    # contador y congelamiento). Portable: por instancia, solo prenderlo con el
    # token de plantillas y el WABA; apagado no existen las rutas, no se lee la
    # base y ningun envio cambia.
    "meta_enforcement_brakes_enabled",
    # 1.3 (contact-export-v1): exportar contactos en CSV desde el AE y la
    # pagina. Portable: por instancia, solo prenderlo; apagado no existen las
    # rutas ni se llama a la base.
    "contact_export_enabled",
    "hotmart_purchase_worker_enabled",
    "lead_precheckout_enabled",
    # El adaptador de GHL traduce el formulario a lead.precheckout y lo manda
    # a la misma admision portable que /webhooks/lead; lo especifico (que
    # formularios) sale de [adaptadores.ghl] del manifiesto.
    "ghl_precheckout_adapter_enabled",
    # El primer contacto tras el formulario solo existe con manifiesto: el
    # flujo, el evento y la plantilla salen de la instancia, y el scope del
    # piloto de LANCEMOS_PILOT_PRECHECKOUT_SCOPE_*.
    "portable_precheckout_first_contact_enabled",
    "worker_enabled",
    "dispatcher_enabled",
    "dispatcher_outbound_enabled",
    # El dispatcher manda la plantilla aprobada del catalogo sin pedirle
    # borrador a Hermes; lo especifico (nombre, idioma, variables) sale de
    # [plantillas] del manifiesto.
    "dispatcher_approved_template_direct_enabled",
    "meta_final_effect_enabled",
    "chatwoot_durable_opt_out_enabled",
    # E-107: la baja se confirma con una linea. El texto tiene un default del
    # producto y cada instancia puede cambiarlo (OPT_OUT_CONFIRMATION_TEXT).
    "opt_out_confirmation_enabled",
    # M8.m1 (E-184): el entrante que es la respuesta automatica de un negocio
    # a nuestra plantilla no le llega al agente. La regla es del producto; por
    # instancia, solo prenderlo.
    "chatwoot_business_auto_reply_guard_enabled",
    "human_handoff_projection_enabled",
    "human_handoff_admission_enabled",
    # F-034: el aviso corto al derivar. El texto es fijo y del producto; lo
    # unico por instancia es prenderlo (apagado por defecto: Johanna igual).
    "handoff_notice_enabled",
    # E-304 (P-11, D12): el mismo aviso, solo cuando deriva a una clienta. Lo
    # unico por instancia es prenderlo.
    "customer_handoff_notice_enabled",
    # E-328: al derivar por riesgo para la persona (safety_risk), le llega el
    # reply del agente. Lo unico por instancia es prenderlo (y la linea de
    # ayuda de su pais, SAFETY_HANDOFF_HELP_LINE).
    "safety_handoff_reply_enabled",
    # F-034, D8: al derivar, una nota privada con el ultimo link que recibio
    # la persona. El texto es del producto; por instancia, solo prenderlo.
    "handoff_link_note_enabled",
    # G1-10b (bridge/hotmart_club.py): ante una pregunta de acceso, lo que dice
    # Hotmart (Club y ventas) del mail del contacto, en la entrada del agente y
    # en una nota al derivar. Lo de cada aliada es HOTMART_CLUB_SUBDOMAIN y el
    # archivo de credenciales; por instancia, solo prenderlo.
    "hotmart_club_read_enabled",
    # E-100: al comprar, el agente deja de atender y la persona pasa al team
    # de derivacion del manifiesto. El comportamiento es del producto; por
    # instancia, solo prenderlo.
    "purchase_agent_pause_enabled",
    # E-190: la misma pausa, despues de la bienvenida nativa.
    "purchase_agent_pause_after_native_welcome_enabled",
    "pilot_boundary_enabled",
    "chatwoot_cut_b_admission_enabled",
    "chatwoot_cut_b_agent_enabled",
    "payment_link_enabled", "payment_link_coupon_recovery_only",  # E-183: es del link, no del aliado
    "chatwoot_post_inbound_discount_planning_enabled",
    "chatwoot_scoped_inbound_senders_enabled",
    "chatwoot_stalled_monitor_enabled",
    "operator_correlation_read_enabled",
    "operator_correlation_write_enabled",
    # Las lecturas del Automation Expert (automation-expert-read-v1) solo
    # existen con manifiesto: la marca de instancia sale de el y nunca del
    # pedido.
    "automation_expert_read_enabled",
    # Las rutas de cambio del Automation Expert (flow-change-cycle-v1), con la
    # misma marca de instancia.
    "automation_expert_change_enabled",
    # La herramienta acotada de Chatwoot del Automation Expert
    # (automation-expert-chatwoot-v1, F-143): la cuenta y la bandeja salen del
    # manifiesto.
    "automation_expert_chatwoot_enabled",
    # La pagina de aprobacion (flow-change-cycle-v1 1.9.0, A′ PR 3a): la
    # instancia sale del manifiesto, y la lista de aprobadores, de la
    # configuracion de la instancia.
    "flow_approval_enabled",
    # F-146 (template-request-v1): las solicitudes de plantilla del Automation
    # Expert. El idioma, el producto y los destinos de los botones salen del
    # manifiesto.
    "meta_templates_enabled",
    # El bridge del motor de flujos (flow-engine-v1, seccion 8): la instancia
    # sale del manifiesto, y lo que ejecuta cada flujo, de su ruta en la base.
    "flow_engine_enabled",
    # flow-engine-v2 §25 (E-252): el formulario entra por la RPC que lo rutea al
    # motor nativo o al legado. Lo especifico (los flujos de intencion) es de la
    # base; por instancia, solo prenderlo.
    "flow_engine_native_intent_enabled",
    # E-483: los toques siguientes de un flujo nativo de varios toques
    # (20261112210000). Lo especifico (que flujos) es de la base.
    "flow_engine_native_multitouch_enabled",
    # DAN-272 (20261223100000): el recordatorio despues del mensaje de la compra. Lo especifico (la plantilla y
    # la espera) vive en el flujo; por instancia, solo prenderlo.
    "flow_engine_purchase_reminder_enabled",
    # E-483 (pieza PF, 20261112210400): el pago rechazado sin formulario de una
    # oferta de campana entra con el telefono de Hotmart. Lo especifico (que
    # ofertas) sale de las campanas vigentes; por instancia, solo prenderlo.
    "flow_engine_native_payment_failure_by_phone_enabled",
    # E-483 (C2, 20261112210500): el toque nativo con el cupon propio. Lo
    # especifico (que toques) es de la base; por instancia, solo prenderlo.
    "flow_engine_native_personal_coupon_enabled",
    # E-483 (C6, 20261112230000): el tope por persona del nativo. Los numeros
    # (FLOW_ENGINE_NATIVE_PERSON_CAP_MAX_SENDS y _WINDOW_HOURS) son de la instancia.
    "flow_engine_native_person_cap_enabled",
    # E-528 (C4, 20261113200000): la ficha de OXXO nativa (ficha_impresa). Lo
    # especifico (que flujo, que plantillas) es de la base; por instancia, solo
    # prenderlo.
    "flow_engine_native_payment_slip_enabled",
    # F4 (20261127300000): el texto fijo de un marcador ({"texto": …} en las
    # variables de un paso nativo). Lo especifico (que texto) es de la
    # definicion que aprueba Dan; por instancia, solo prenderlo.
    "flow_literal_variables_enabled",
    # E-316 (segment-labels-v1): la etiqueta de un segmento antes del primer
    # turno del agente, la que pone el motor nativo antes del primer envio y la
    # que se hereda de otra conversacion del contacto. Lo especifico (que
    # segmentos, con que macro) es de [[agente.segmentos]]; por instancia, solo
    # prenderlo.
    "flow_engine_segment_labels_enabled",
    "segment_label_inheritance_enabled",
    # E-317 (campaign-inbound-entry-v1): la palabra clave del primer mensaje y la
    # pregunta de entrada de una campana. Lo especifico (frases, pregunta) es de
    # [[agente.segmentos]]; por instancia, solo prenderlo.
    "campaign_inbound_entry_enabled",
    # Z1 3.9 (keyword-rules-v1): la regla «palabra clave del primer mensaje ->
    # etiqueta» que redacta el AE y aprueba una persona en la pagina. Lo
    # especifico (palabras, etiquetas) es de la base; por instancia, solo prenderlo.
    "keyword_rules_enabled",
    # Z2 3.9 (keyword-rules-v1 §5): el flujo nativo de una regla, con
    # KEYWORD_RULES_ENABLED y FLOW_ENGINE_ENABLED. Lo especifico (que regla, que
    # flujo) es de la base; por instancia, solo prenderlo con la salud y el candado.
    "keyword_flow_trigger_enabled",
    # E-321 (campaign-entry-v1): la etiqueta de una campana por la landing que
    # vio la persona. Lo especifico (que landings, que ofertas) es de
    # [[campanas]]; por instancia, solo prenderlo.
    "flow_engine_campaign_entry_enabled",
    "slack_connector_projection_enabled",
    "correlation_preresolution_enabled",
    # E-536 (identity-link-decider-v1): el correlador que decide solo. El modo
    # (IDENTITY_LINK_MODE) es texto; la segunda llave es de la base
    # (identity_link_controls). Por instancia, solo prenderlo.
    "identity_link_model_only",
    "identity_link_country_code_fix_enabled",
    "identity_link_ask_enabled",
    # E-565 (hotmart-unknown-offers-v1): el registro de las ofertas huerfanas de
    # Hotmart. No depende del aliado: el catalogo es el del manifiesto. Por
    # instancia, solo prenderlo.
    "hotmart_unknown_offers_enabled",
    # E-628 (permission-registry-v1 §8): los conectores del aviso de permiso. Lo
    # especifico (que avisos, que ofertas) es de [[permisos.avisos]]; por
    # instancia, solo prenderlo.
    "permission_notice_connector_enabled",
    # Transcribir un audio no depende del aliado: la key y el host de Chatwoot
    # ya son configuracion por runtime.
    "chatwoot_audio_transcription_enabled",
    # E-315: el adjunto sin texto (imagen, sticker, video, documento). La regla
    # (preguntar, y derivar al segundo) es del producto; por instancia, solo
    # prenderla.
    "inbound_attachment_without_text_enabled",
    # Saludar por el primer nombre no depende del aliado: la regla
    # deterministica y las inferencias guardadas son del producto. En un
    # runtime portable solo lo usa el dispatcher en modo plantilla directa.
    "lead_first_name_greeting_enabled",
    # Inferir el primer nombre tampoco depende del aliado: el modelo es el
    # profile de HERMES_MODEL_NAME (o LEAD_FIRST_NAME_MODEL_NAME) por el API
    # server de Hermes de la instancia, y las filas van a
    # lead_first_name_inferences de su propia base. Corre despues de admitir un
    # formulario nuevo de /webhooks/lead o del adaptador de GHL
    # (_lead_admission_response), y la lee el saludo del dispatcher directo.
    "lead_first_name_inference_enabled",
})

DEFAULT_SENSITIVE_SUBJECTS = (
    "medicacion", "medicamento", "farmaco", "pastilla", "antidepresiv", "ansiolitic",
)
DEFAULT_SENSITIVE_ACTIONS = (
    "dejar", "suspender", "interrumpir", "cambiar", "reducir", "aumentar",
    "tomar", "dosis", "dosificacion",
)


def _fold(text: str) -> str:
    return "".join(
        character
        for character in unicodedata.normalize("NFKD", text.casefold())
        if not unicodedata.combining(character)
    )


def _stem_pattern(stems: tuple[str, ...]) -> re.Pattern[str]:
    return re.compile(
        r"\b(?:" + "|".join(re.escape(_fold(stem)) for stem in stems) + r")\w*\b"
    )


_MEDICATION_GUIDANCE_SUBJECT_RE = _stem_pattern(DEFAULT_SENSITIVE_SUBJECTS)
_MEDICATION_GUIDANCE_ACTION_RE = _stem_pattern(DEFAULT_SENSITIVE_ACTIONS)


def _requires_medication_guidance_handoff(
    content: object,
    *,
    subject_re: re.Pattern[str] = _MEDICATION_GUIDANCE_SUBJECT_RE,
    action_re: re.Pattern[str] = _MEDICATION_GUIDANCE_ACTION_RE,
) -> bool:
    if not isinstance(content, str):
        return False
    normalized = _fold(content)
    return bool(subject_re.search(normalized) and action_re.search(normalized))


class CanonicalHistoryIncompleteError(BoundedChatwootWorkError):
    """Raised when Chatwoot has not exposed the triggering message yet."""


# E-380: the detail of the handoff of a work that used up its attempts.
CHATWOOT_WORK_EXHAUSTED_REASON = "chatwoot_work_exhausted"


@dataclass(frozen=True)
class CanonicalWorkResult:
    proposal: dict[str, object] | None
    stopped: bool = False
    # The stop came from an opt-out recorded before this message: the person
    # had opted out and wrote again (LAN-132).
    prior_opt_out: bool = False


class ChatwootInboundAdmissionRejectedError(RuntimeError):
    """The inbound admission rejected the conversation for good.

    Not a ``RetryableChatwootWorkError`` on purpose: replaying the same
    message cannot change the answer, so the work ends as failed after the
    bounded attempts instead of being retried without limit.
    """


class ChatwootControl(Protocol):
    async def list_stalled_conversations(
        self,
        *,
        expected_inbox_id: int,
        stale_after_seconds: float = 120,
        max_age_seconds: float = 86_400,
        max_pages: int = 5,
        allow_any_scoped_sender: bool = False,
        now_epoch: float | None = None,
    ) -> list[StalledChatwootConversation]: ...

    async def validate_conversation_authority(
        self,
        *,
        conversation_id: int,
        expected_inbox_id: int,
        expected_jid: str | None = None,
    ) -> None: ...

    async def get_conversation_messages(
        self,
        *,
        conversation_id: int,
        limit: int = 20,
        required_message_ids: tuple[int, ...] = (),
        require_history_boundary: bool = False,
    ) -> list[dict[str, object]]: ...

    async def ensure_conversation_label(
        self,
        *,
        conversation_id: int,
        label: str,
        expected_inbox_id: int | None = None,
        expected_jid: str | None = None,
    ) -> bool: ...

    async def apply_opt_out_macro(
        self,
        *,
        conversation_id: int,
        expected_account_id: int,
        expected_inbox_id: int,
        expected_jid: str,
    ) -> None: ...

    async def send_agent_bot_reply(
        self,
        *,
        conversation_id: int,
        trigger_message_id: int,
        delivery_id: str,
        content: str,
        part_index: int = 1,
        part_count: int = 1,
        prior_parts: tuple[str, ...] = (),
        expected_inbox_id: int | None = None,
        expected_jid: str | None = None,
        pre_send_authorizer: Callable[[], Awaitable[bool]] | None = None,
        agent_decision: str | None = None,
        agent_reason_code: str | None = None,
    ) -> dict[str, object]: ...


_AGENT_MARKER_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")


def _agent_marker(value: object) -> str | None:
    """Decision o reason code de la propuesta, solo si tiene la forma cerrada.

    Se estampa en el mensaje de Chatwoot para la revision diaria; un valor con
    otra forma se omite en vez de romper el envio.
    """
    if isinstance(value, str) and _AGENT_MARKER_RE.fullmatch(value):
        return value
    return None


class ShadowProcessor(Protocol):
    async def run(
        self, *, delivery_id: str, context: dict[str, object]
    ) -> None: ...

    def record_failure(self, *, delivery_id: str, reason: str) -> None: ...

    def has_result(self, *, delivery_id: str) -> bool: ...

    def get_completed_proposal(
        self, *, delivery_id: str
    ) -> dict[str, object] | None: ...


class ReplySplitter(Protocol):
    async def split(
        self,
        *,
        conversation_id: int,
        trigger_message_id: int,
        reply: str,
    ) -> tuple[str, ...]: ...


# CONVERSATION_FOLLOWUP_SEND_HOURS: dos horas enteras de dos digitos, HH-HH.
_FOLLOWUP_SEND_HOURS_RE = re.compile(r"([0-9]{2})-([0-9]{2})")
# Un CONVERSATION_FOLLOWUP_SEND_HOURS que no se puede usar, por la forma o por
# el rango: el mensaje nombra la variable y lo que espera, para que un bridge
# que no arranca no obligue a adivinar cual de las variables del seguimiento
# esta mal.
_FOLLOWUP_SEND_HOURS_ERROR = (
    "CONVERSATION_FOLLOWUP_SEND_HOURS must be HH-HH with 00 <= start < end <= 24 "
    "in the time zone of the instance manifest, for example 09-21, or 00-24 to "
    "send at any hour"
)
# CONVERSATION_FOLLOWUP_ONLY_PHONE: E.164, el + y de 7 a 15 digitos sin 0
# adelante (la forma que exige el barredor), solo con digitos ASCII.
_FOLLOWUP_ONLY_PHONE_RE = re.compile(r"\+[1-9][0-9]{6,14}")


def _parse_followup_send_hours(raw: str) -> tuple[int, int] | None:
    """``CONVERSATION_FOLLOWUP_SEND_HOURS`` (``HH-HH``) como ``(inicio, fin)``.

    Vacio es ``None``: sin horario. Otra forma, o un rango fuera de
    0 <= inicio < fin <= 24 (``21-09``, ``09-25``, ``00-00``), no arranca al
    leer. ``create_app`` vuelve a mirar el rango, porque tambien recibe
    ``Settings`` armados sin pasar por aca.
    """
    text = raw.strip()
    if not text:
        return None
    match = _FOLLOWUP_SEND_HOURS_RE.fullmatch(text)
    if match is None:
        raise ValueError(_FOLLOWUP_SEND_HOURS_ERROR)
    send_hours = (int(match.group(1)), int(match.group(2)))
    if not _followup_send_hours_in_range(send_hours):
        raise ValueError(_FOLLOWUP_SEND_HOURS_ERROR)
    return send_hours


def _followup_send_hours_in_range(send_hours: object) -> bool:
    """``(inicio, fin)`` en horas enteras, con 0 <= inicio < fin <= 24.

    La misma regla que el constructor del barredor: aca corre al leer la
    variable y en el arranque, con el flag prendido o apagado, para que un
    valor imposible no espere a que alguien prenda el seguimiento para frenar.
    """
    if not isinstance(send_hours, tuple) or len(send_hours) != 2:
        return False
    if not all(
        isinstance(hour, int) and not isinstance(hour, bool) for hour in send_hours
    ):
        return False
    start, end = send_hours
    return 0 <= start < end <= 24


def _followup_send_hours_text(send_hours: tuple[int, int]) -> str:
    """El horario como se escribe en la variable: ``(9, 21)`` es ``09-21``."""
    start, end = send_hours
    return f"{start:02d}-{end:02d}"


def _identity_link_ask_window(value: str) -> tuple[dt_time, dt_time]:
    """``IDENTITY_LINK_ASK_WINDOW`` (HH:MM-HH:MM): la franja de la pregunta."""
    match = re.fullmatch(r"([01][0-9]|2[0-3]):([0-5][0-9])-([01][0-9]|2[0-3]):([0-5][0-9])", value)
    if match is None:
        raise ValueError("IDENTITY_LINK_ASK_WINDOW must be HH:MM-HH:MM")
    start = dt_time(int(match.group(1)), int(match.group(2)))
    end = dt_time(int(match.group(3)), int(match.group(4)))
    if end <= start:
        raise ValueError("IDENTITY_LINK_ASK_WINDOW must end after it starts")
    return start, end


@dataclass(frozen=True)
class Settings:
    webhook_secret: str
    allowed_jid: str | None
    capture_dir: Path
    max_age_seconds: int
    commercial_ally_config: CommercialAllyConfig = JOHANNA_COMMERCIAL_ALLY
    commercial_ally_manifest_path: Path | None = None
    # Manifiesto de instancia v2 (INSTANCE_MANIFEST_PATH). Cuando esta, el binding
    # sale de el y sus flujos declarados son el techo de los flags del runtime.
    instance_manifest: InstanceManifest | None = None
    # Conocimiento comercial aprobado de la instancia, que viaja como `system`.
    commercial_knowledge: CommercialKnowledge | None = None
    agent_bot_id: int | None = None
    chatwoot_base_url: str | None = None
    chatwoot_account_id: int | None = None
    chatwoot_control_api_access_token: str | None = None
    chatwoot_agent_bot_access_token: str | None = None
    chatwoot_pause_macro_id: int | None = None
    chatwoot_human_pause_enabled: bool = False
    # M8.m1 (E-184): con el flag, un entrante que llega a un minuto de nuestra
    # plantilla con la forma de una respuesta automatica (business_auto_reply)
    # no le llega al agente. Apagado, todo igual que antes.
    chatwoot_business_auto_reply_guard_enabled: bool = False
    chatwoot_opt_out_macro_id: int | None = None
    chatwoot_resume_macro_id: int | None = None
    # flow-engine-v2 (E-065): el macro que solo suma la etiqueta cliente, para
    # el paso etiquetar de un flujo nativo. Sin el, el paso deja solo la nota.
    chatwoot_client_label_macro_id: int | None = None
    conversation_resume_enabled: bool = False
    # E-571 (parte 2 de E-539): el conversation_updated que saca la etiqueta
    # automation_paused (a mano o con el macro de reanudacion) reanuda en el
    # momento, con las reglas de la reanudacion. Exige ademas
    # conversation_resume_enabled y la admision durable (cut B).
    chatwoot_label_removal_resume_enabled: bool = False
    # Parte 3 de E-539: el conversation_updated que resuelve la conversacion en
    # Chatwoot cierra la del setter si la tomo el equipo
    # (close_resolved_conversation_v1, migracion 20261128300000). Exige ademas
    # la admision durable (cut B). Apagado, el evento sigue ignorado como hoy.
    chatwoot_resolved_close_enabled: bool = False
    conversation_resume_quiet_seconds: int = 28800
    conversation_resume_max: int = 3
    conversation_reactivation_enabled: bool = False
    conversation_reactivation_template_name: str | None = None
    conversation_reactivation_template_language: str | None = None
    conversation_reactivation_interval_seconds: float = 900.0
    conversation_reactivation_min_age_seconds: int = 86_400
    conversation_reactivation_max_age_seconds: int = 2_592_000
    conversation_reactivation_max: int = 1
    conversation_reactivation_max_sends_per_scan: int = 10
    conversation_reactivation_max_pages: int = MAX_CONVERSATION_SCAN_PAGES
    conversation_followup_enabled: bool = False
    conversation_followup_template_name: str | None = None
    conversation_followup_template_language: str | None = None
    conversation_followup_coupon_code: str | None = None
    conversation_followup_product_name: str | None = None
    conversation_followup_interval_seconds: float = 300.0
    conversation_followup_min_age_seconds: int = 86_400
    conversation_followup_max_age_seconds: int = 259_200
    conversation_followup_max_sends_per_scan: int = 10
    conversation_followup_max_pages: int = DEFAULT_CONVERSATION_SCAN_PAGES
    # El modo de prueba del seguimiento (CONVERSATION_FOLLOWUP_ONLY_PHONE, en
    # E.164): solo ese telefono lo recibe y el resto de las candidatas se
    # cuenta como held_only_phone. None = el alcance del entrante: todo el
    # inbox con los remitentes por scope, solo ALLOWED_WHATSAPP_JID sin el.
    conversation_followup_only_phone: str | None = None
    # (inicio, fin) en horas enteras de la zona del manifiesto, de
    # CONVERSATION_FOLLOWUP_SEND_HOURS=HH-HH. Solo con manifiesto, y con el
    # flag prendido es obligatorio: (0, 24) es a cualquier hora, escrito a
    # proposito. None = sin horario (Johanna).
    conversation_followup_send_hours: tuple[int, int] | None = None
    # E-284 (meta-delivery-rejections-v1): el barrido que registra lo que Meta
    # rechazo (META_DELIVERY_REJECTIONS_ENABLED), el unico reintento del 131049
    # del primer contacto (META_FIRST_TOUCH_RETRY_ENABLED, solo las plantillas de
    # META_FIRST_TOUCH_RETRY_TEMPLATES, en META_FIRST_TOUCH_RETRY_SEND_HOURS o,
    # sin ella, CONVERSATION_FOLLOWUP_SEND_HOURS) y el cierre con aviso del
    # 131026 (META_UNREACHABLE_CLOSE_ENABLED). Todo apagado por defecto.
    meta_delivery_rejections_enabled: bool = False
    meta_first_touch_retry_enabled: bool = False
    meta_unreachable_close_enabled: bool = False
    meta_first_touch_retry_templates: frozenset[str] = frozenset()
    meta_first_touch_retry_send_hours: tuple[int, int] | None = None
    meta_delivery_scan_interval_seconds: float = 600.0
    # META_DELIVERY_MAX_PAGES: paginas del listado por estado (25 cada una).
    # Tras un envio masivo hay miles de conversaciones en la ventana.
    meta_delivery_max_pages: int = DEFAULT_CONVERSATION_SCAN_PAGES
    # E-348 (P-33, decisiones de Dan del 2026-11-07): un primer contacto que
    # Meta rechazo por la cuenta (META_ACCOUNT_HOLD_CODES, default 131042)
    # espera a que la cuenta vuelva a entregar una plantilla y sale otra vez,
    # con las plantillas, el horario y el gate del reintento del 131049, antes
    # de META_ACCOUNT_HOLD_MAX_AGE_SECONDS (72 h). Apagado por defecto.
    meta_account_hold_retry_enabled: bool = False
    meta_account_hold_codes: frozenset[str] = META_ACCOUNT_HOLD_DEFAULT_CODES
    meta_account_hold_max_age_seconds: int = META_ACCOUNT_HOLD_DEFAULT_MAX_AGE_SECONDS
    # E-309 (handoff-wait-alerts-v1): el aviso por Slack de una derivacion que
    # lleva N horas corridas sin respuesta (HANDOFF_WAIT_ALERT_AFTER_HOURS, sin
    # corte por horario desde E-309b), de la ventana de 24 h que se cierra en
    # 2 h y de la conversacion pausada donde la persona volvio a escribir
    # (HANDOFF_WAIT_ALERTS_ENABLED, apagado por defecto).
    handoff_wait_alerts_enabled: bool = False
    handoff_wait_alert_after_hours: int = 2
    handoff_wait_alert_max_age_hours: int = 168
    # E-486: cuantas horas antes de que cierre la ventana de 24 h sale el
    # recordatorio (HND-005). 2 = lo de siempre.
    handoff_wait_alert_window_warning_hours: int = 2
    handoff_wait_alert_interval_seconds: float = 600.0
    # E-681 (handoff-return-to-agent-v1, G1-21): una derivacion que lleva
    # HANDOFF_RETURN_TO_AGENT_AFTER_HOURS (12) sin respuesta del equipo, con un
    # mensaje de la persona sin contestar dentro de la ventana de 24 h, vuelve
    # al agente (HANDOFF_RETURN_TO_AGENT_ENABLED, apagado por defecto).
    handoff_return_to_agent_enabled: bool = False
    handoff_return_to_agent_after_hours: int = DEFAULT_RETURN_AFTER_HOURS
    hermes_shadow_enabled: bool = False
    hermes_api_base_url: str | None = None
    hermes_api_key: str | None = None
    hermes_model_name: str = "agente-comercial"
    # De que despliegue del bridge salio cada turno. Viene del entorno del
    # contenedor, que ya lo tiene cargado; sin el, "unknown" es honesto.
    bridge_release: str = "unknown"
    # Con que tenant y scope se anota la procedencia. Los defaults son los
    # reales del inbox de Johanna --- los mismos con los que la revision
    # diaria indexa sus lotes --- para que el registro arranque con el
    # redeploy y no dependa de que alguien cargue una variable.
    agent_provenance_tenant_ref: str = "lancemos"
    agent_provenance_scope_ref: str = "psicologajohanna-agent-bot-19"
    shadow_dir: Path = Path("./data/shadow")
    automated_replies_enabled: bool = False
    reply_dir: Path = Path("./data/replies")
    reply_splitter_enabled: bool = False
    reply_splitter_provider: str | None = None
    reply_splitter_model_name: str | None = None
    reply_part_delay_seconds: float = 2.0
    chatwoot_inbound_debounce_seconds: float = 0.0
    chatwoot_stalled_monitor_enabled: bool = False
    chatwoot_stalled_monitor_interval_seconds: float = 60.0
    chatwoot_stalled_after_seconds: float = 120.0
    chatwoot_stalled_max_age_seconds: float = 86_400.0
    chatwoot_stalled_max_pages: int = 200
    chatwoot_stalled_recovery_cooldown_seconds: float = 300.0
    chatwoot_stalled_max_recovery_admissions: int = 3
    # G3 de Maribel (E-177), en los remitentes del despachador (el primer
    # contacto, el carrito y el pago rechazado). 0 = apagado: si la persona
    # escribio en alguna conversacion del inbox dentro de esta ventana, el
    # primer toque no sale (contact_active_conversation).
    first_touch_active_conversation_guard_seconds: int = 0
    # La plantilla sale en la conversacion abierta del contacto en vez de abrir
    # otra; si alguna abierta la tiene el equipo, no sale
    # (contact_conversation_with_team).
    first_touch_reuse_open_conversation_enabled: bool = False
    hotmart_hottok: str | None = None
    # El hottok de una segunda cuenta de Hotmart: un producto de [[productos]] que
    # se vende en otra cuenta. Hotmart emite uno por cuenta.
    hotmart_secondary_hottok: str | None = None
    hotmart_max_age_seconds: int = 300
    portable_hotmart_recovery_enabled: bool = False
    portable_hotmart_payment_failure_enabled: bool = False
    # El modo «solo guardar» (E-057, migracion 20261024000100). Prendido, el
    # carrito y el pago rechazado de un flujo apagado se guardan con la
    # admision portable de su tipo y quedan ignored / listen_only_capture en la
    # misma transaccion: el worker de resolucion no los toma nunca. Con el flag
    # del flujo prendido, manda el flujo. Exige el manifiesto y el freno por
    # compra; no se ata a ningun [flujos].
    portable_hotmart_capture_enabled: bool = False
    # La ficha de pago (migracion 20261019000100, C1). Apagado, la ficha se
    # descarta como hasta la 1.10: se guarda solo con el pago fallido portable
    # y el worker la deja failed. Prendido, la admision v2 la cruza con la
    # intencion, el worker la filtra por [[ficha.medios]] y la planifica
    # contra su scope y su politica, y el dispatcher manda C1.
    portable_hotmart_payment_slip_enabled: bool = False
    # E-528 (C4, D-P25-6): la ficha del legado (su scope, su politica y la
    # plantilla del manifiesto). Prendida por defecto: ATT1 no cambia. Con
    # false, PORTABLE_HOTMART_PAYMENT_SLIP_ENABLED prende solo la admision v2,
    # el filtro de [[ficha.medios]] y la ficha nativa
    # (FLOW_ENGINE_NATIVE_PAYMENT_SLIP_ENABLED, obligatorio): nunca las dos.
    # Se guarda al reves (solo nativa, por defecto False) porque todo booleano
    # en True de un runtime portable tiene que ser una capacidad declarada; la
    # lectura es portable_hotmart_payment_slip_legacy_enabled.
    portable_hotmart_payment_slip_native_only: bool = False
    pilot_payment_slip_scope_key: str | None = None
    pilot_payment_slip_scope_version: int | None = None
    payment_slip_followup_policy_key: str | None = None
    payment_slip_followup_policy_version: int | None = None
    waba_payment_slip_template_name: str | None = None
    waba_payment_slip_template_category: str | None = None
    # Los recordatorios del vencimiento de la ficha (C2 y C3,
    # payment_slip_reminders): la plantilla y la categoria de cada uno, que
    # tienen que ser las de [plantillas].ficha_vence_manana y ficha_vence_hoy.
    # Sin ellas, el paso de la politica no sale y la ficha queda en C1.
    waba_payment_slip_due_eve_template_name: str | None = None
    waba_payment_slip_due_eve_template_category: str | None = None
    waba_payment_slip_due_day_template_name: str | None = None
    waba_payment_slip_due_day_template_category: str | None = None
    # El pago rechazado con su propio scope y su politica (migracion
    # 20261019000200): los cuatro, y solo con PAYMENT_FAILURE_VARIANTS_ENABLED
    # o PAYMENT_FAILURE_OWN_POLICY_ENABLED. Con los dos apagados no se leen y el
    # pago fallido se planifica con los del carrito, como hasta la 1.11.
    pilot_payment_failure_scope_key: str | None = None
    pilot_payment_failure_scope_version: int | None = None
    payment_failure_followup_policy_key: str | None = None
    payment_failure_followup_policy_version: int | None = None
    # B1 en cuatro variantes (decision de Dan del 18/10). Apagado, sale la
    # plantilla de hoy (WABA_PAYMENT_FAILURE_TEMPLATE_NAME).
    payment_failure_variants_enabled: bool = False
    # El scope y la politica propios sin las variantes (E-157): sale la
    # plantilla de hoy, con la gracia de la politica propia. No exige el modo
    # directo, el worker del cupon ni las cuatro plantillas de B1.
    payment_failure_own_policy_enabled: bool = False
    waba_payment_failure_template_coupon: str | None = None
    waba_payment_failure_template_two_refusals: str | None = None
    waba_payment_failure_template_insufficient_funds: str | None = None
    waba_payment_failure_template_declined: str | None = None
    # El seguimiento del pago rechazado (payment_failure_followups): B2 si B1
    # salio sin cupon, Z si salio con cupon. Apagado, el paso cierra como
    # cualquier paso siguiente del modo directo.
    payment_failure_followup_enabled: bool = False
    waba_payment_failure_template_second_touch: str | None = None
    waba_payment_failure_template_last_touch: str | None = None
    portable_hotmart_purchase_stop_enabled: bool = False
    hotmart_purchase_worker_enabled: bool = False
    hotmart_abandonment_timer_worker_enabled: bool = False
    hotmart_abandonment_timer_poll_interval_seconds: float = 5.0
    hotmart_abandonment_timer_batch_size: int = 10
    # El cupon personal del carrito (migracion 20261018000100). Apagado no
    # cambia nada: ni se lee el archivo de credenciales.
    recovery_coupon_worker_enabled: bool = False
    recovery_coupon_code_prefix: str = "ATT1"
    hotmart_api_credentials_file: Path | None = None
    # A1 con el cupon personal (cart_first_touch). Apagado, A1 sale como hoy.
    recovery_discount_first_touch_enabled: bool = False
    recovery_discount_template_name: str | None = None
    recovery_discount_price: str | None = None
    recovery_discount_currency: str = "USD"
    # A2 y Z del carrito (cart_followups). Apagado, los dos pasos cierran como
    # cualquier paso siguiente del modo directo, y «Quiero mi 10 %» va al
    # agente como cualquier mensaje.
    recovery_cart_followups_enabled: bool = False
    recovery_cart_second_touch_template_name: str | None = None
    recovery_cart_last_touch_template_name: str | None = None
    # E-267 (bridge/recovery_coupon_reply.py, migracion 20261102000100): una
    # respuesta escrita despues de A2 pide la misma renovacion que «Quiero mi
    # 10 %», y la entrada del agente trae ``recovery_coupon``. Apagado, todo
    # como antes: ni se llama a la base.
    recovery_coupon_by_reply_enabled: bool = False
    # E-297 (bridge/customer_status.py, migracion 20261103000700): la entrada
    # del agente trae ``customer_status`` (los productos que la persona ya
    # compro) y el bridge no le manda el link ni el cupon de lo que ya tiene.
    # Apagado, todo como antes: ni se llama a la base.
    agent_customer_status_enabled: bool = False
    # E-311 (bridge/segment_knowledge.py, contrato segment-knowledge-v1): con la
    # etiqueta de un segmento vigente, el agente recibe su conocimiento como un
    # `system` aparte despues del base. Apagado, el pedido a Hermes es el de
    # siempre, byte a byte.
    agent_segments_enabled: bool = False
    # E-564 (price-guard-v1): AGENT_PRICE_GUARD_MODE, `off` o `bloquea`. En
    # `off` (el default, y lo que queda sin la variable) el bridge no extrae
    # ningun monto y todo es byte a byte como antes.
    agent_price_guard_mode: str = price_guard_module.MODE_OFF
    # E-565 (hotmart-unknown-offers-v1): HOTMART_UNKNOWN_OFFERS_ENABLED. Apagado
    # (el default) el bridge no llama a ninguna RPC nueva, /ready no cambia y
    # todo es byte a byte como antes.
    hotmart_unknown_offers_enabled: bool = False
    # E-628 (permission-registry-v1 §8): PERMISSION_NOTICE_CONNECTOR_ENABLED.
    # Apagado (el default) no se carga ningun aviso, no se escribe ningun
    # permiso y /ready no cambia.
    permission_notice_connector_enabled: bool = False
    # Los segmentos aprobados de [[agente.segmentos]], cargados al arrancar con
    # el flag prendido. None con el flag apagado.
    agent_segment_catalog: SegmentCatalog | None = None
    # E-355 (bridge/agent_campaigns.py, contrato agent-campaigns-v1): con el flag,
    # el catalogo de segmentos suma la campana publicada desde la base.
    agent_campaigns_enabled: bool = False
    # 5.4 (bridge/agent_global_pause.py, contrato agent-global-pause-v1): con el
    # flag, el turno lee las pausas vivas del agente de la base (cache corta) y
    # el AE las pone y las saca. Apagado, nada cambia.
    agent_global_pause_enabled: bool = False
    # F1 (bridge/meta_enforcement.py, contrato meta-enforcement-brakes-v1): con
    # el flag, el sondeo de categorias, la ruta /webhooks/meta (solo con su
    # token de verificacion y el secreto de la app), los frenos en los envios
    # que inicia el bridge y las acciones a mano. Apagado, nada cambia.
    meta_enforcement_brakes_enabled: bool = False
    meta_webhook_verify_token: str | None = None
    meta_app_secret: str | None = None
    # E-410 (contrato segment-knowledge-v1, «La oferta de la campana en el
    # link»): con el flag, un segmento vigente con [oferta].codigo_oferta hace
    # que el link del agente se reserve con esa oferta. Apagado, la reserva y su
    # pedido son los de siempre, byte a byte.
    agent_campaign_offer_link_enabled: bool = False
    # E-411 (contratos segment-labels-v1 y campaign-entry-v1): con el flag, los
    # tres caminos de la etiqueta leen la fuente viva (manifiesto mas campanas
    # del AE). Apagado, las fuentes fijas de hoy.
    agent_campaign_label_paths_enabled: bool = False
    # flow-chosen-labels-v1: FLOW_CHOSEN_LABELS_ENABLED. Pide los dos flags de la
    # etiqueta (el del motor y el de las campanas del AE). Apagado, lo de siempre.
    flow_chosen_labels_enabled: bool = False
    # 5.3 de Z1 (bridge/temporary_instruction.py, contrato
    # agent-temporary-instruction-v1): AGENT_TEMPORARY_INSTRUCTION_ENABLED. Con
    # el flag, la instruccion publicada va como `system` en todos los turnos,
    # despues del conocimiento base y antes de los segmentos. Apagado (el
    # default) no existen las rutas ni la pagina, no se lee la base y el pedido
    # a Hermes es byte a byte el de siempre.
    agent_temporary_instruction_enabled: bool = False
    # 4.8 (bridge/agent_campaigns.py, contrato agent-campaign-phases-v1):
    # AGENT_CAMPAIGN_PHASES_ENABLED. Con el flag una campana del AE puede traer
    # fases fechadas y un bloque minimo, y el catalogo lee tambien las campanas en
    # reposo (get_agent_campaign_rests_v1). Apagado (el default), todo como hoy.
    agent_campaign_phases_enabled: bool = False
    # E-569 (bridge/agent_product_api.py, contrato product-card-v1, MP-07):
    # AGENT_PRODUCTS_ENABLED. Con el flag existen las rutas del AE para
    # proponer, validar, obtener y listar productos. Apagado (el default) no
    # existen y el bridge no llama a ninguna RPC de productos.
    agent_products_enabled: bool = False
    # E-684 (bridge/agent_offer_api.py, contrato instance-offer-additions-v1,
    # G1-06 E2): AGENT_OFFER_ADDITIONS_ENABLED. Con el flag existen las rutas del
    # AE para proponer, validar, obtener y listar ofertas sumadas. Apagado (el
    # default) no existen, no se arma el lector de Hotmart y el bridge no llama a
    # ninguna RPC de ofertas. Exige HOTMART_CATALOG_READ_ENABLED, la pagina y el
    # manifiesto.
    agent_offer_additions_enabled: bool = False
    # G1-17 E3 (bridge/template_media_api.py, contrato template-header-media-v1):
    # TEMPLATE_MEDIA_LAYER_ENABLED. Con el flag existen las rutas del AE para
    # proponer, validar, obtener y listar el medio del encabezado de una
    # plantilla, la pagina /flow-approval/m/ y la revision diaria del link.
    # Apagado (el default) no existen y el bridge no llama a ninguna RPC de
    # medios. Nada de lo que manda lee la capa todavia (eso es E4).
    template_media_layer_enabled: bool = False
    # 4.9 (F-163, contrato agent-campaign-judge-v1): AUTOMATION_EXPERT_JUDGE_ENABLED.
    # Con el flag el AE pide el juez de una campana validada y el bridge lo
    # corre en segundo plano (3 por campana por dia, de 09:00 a 21:00 de la
    # instancia). Apagado (el default) las rutas no existen y nada llama al
    # modelo. El SOUL comun del agente, como archivo (la imagen no lo trae).
    automation_expert_judge_enabled: bool = False
    automation_expert_judge_soul_path: Path | None = None
    # 4.9 parte 2 (bridge/campaign_conversation.py, D-49.9):
    # AUTOMATION_EXPERT_CAMPAIGN_CONVERSATION_ENABLED. Con el flag (y el del juez)
    # el AE juega una conversacion de ensayo contra el agente con la campana
    # servida, sin mandar nada a nadie, con la misma franja y el mismo tope del
    # juez. Apagado (el default) la ruta no existe y la del juez no cambia.
    automation_expert_campaign_conversation_enabled: bool = False
    # live-knowledge-v1 (bridge/live_knowledge.py, pieza 5.5):
    # AGENT_LIVE_KNOWLEDGE_ENABLED. Con el flag, el AE propone una version del
    # conocimiento, un aprobador la publica en la pagina y el turno la recibe en
    # vivo (o el archivo, como hoy). Apagado no existen las rutas, no se lee la
    # base y el pedido a Hermes es byte a byte el de siempre.
    agent_live_knowledge_enabled: bool = False
    # 5.5 parte 2 (bridge/knowledge_harness.py): AGENT_LIVE_KNOWLEDGE_HARNESS_ENABLED.
    # Con el flag el bridge corre el arnes F-055 sobre cada version guardada y no
    # deja aprobarla hasta que de verde. Apagado (el default) nada llama al
    # modelo y la pagina es la de antes. El SOUL comun como archivo; los casos,
    # por defecto los de conocimiento/prueba/casos.json de la instancia.
    agent_live_knowledge_harness_enabled: bool = False
    agent_live_knowledge_harness_soul_path: Path | None = None
    agent_live_knowledge_harness_cases_path: Path | None = None
    agent_live_knowledge_harness_dir: Path | None = None
    # El archivo de conocimiento que cargo COMMERCIAL_KNOWLEDGE_ENABLED. Lo usa
    # solo el conocimiento vivo, para tener sus secciones como datos.
    commercial_knowledge_path: Path | None = None
    # Encargo 6 del masivo (bridge/flow_change_api.py, register_bulk_send_routes):
    # BULK_SEND_ENABLED. Con el flag existen las rutas del AE para armar el
    # borrador de un masivo y leer su estado. Apagado (el default) no existen y
    # el bridge no llama a ninguna funcion del masivo.
    bulk_send_enabled: bool = False
    # G1-17 E2 (TEMPLATE_VIDEO_HEADER_ENABLED): el masivo acepta una plantilla
    # con encabezado de video y el motor manda el link como video. Apagado (el
    # default), un VIDEO da bulk_send_template_header_unsupported como hasta hoy.
    template_video_header_enabled: bool = False
    # 1.3 (bridge/contact_export.py, contrato contact-export-v1):
    # CONTACT_EXPORT_ENABLED. Con el flag existen las rutas del AE para pedir
    # una exportacion y la pagina que baja el CSV. Apagado (el default) no
    # existen y el bridge no llama a ninguna funcion de la exportacion.
    contact_export_enabled: bool = False
    precheckout_form_enabled: bool = False
    precheckout_form_token: str | None = None
    precheckout_max_age_seconds: int = 300
    precheckout_test_mode_enabled: bool = False
    precheckout_test_phone_e164: str | None = None
    precheckout_tenant_ref: str = "joana"
    precheckout_funnel_ref: str = "libre-de-ansiedad"
    precheckout_landing_ref: str = "bcl-main"
    precheckout_product_ref: str = "F106691755G"
    precheckout_offer_ref: str = "bxjge6zq"
    precheckout_consent_copy_version: str = "form-screenshot-2026-08-14"
    lead_precheckout_enabled: bool = False
    lead_precheckout_secret: str | None = None
    lead_precheckout_max_age_seconds: int = 300
    lead_precheckout_site: str = "psicologajohanna"
    lead_precheckout_landing_id: str = "ads-a"
    lead_precheckout_offer_code: str = "bxjge6zq"
    ghl_precheckout_adapter_enabled: bool = False
    ghl_precheckout_adapter_token: str | None = None
    # own-forms-v1: OWN_FORMS_ENABLED. Con el flag existen /f/<clave> (la
    # pagina), /f/<clave>/embed.js y /f/<clave>/enviar para cada formulario de
    # [[formularios_propios]]. Apagado (el default), 404.
    own_forms_enabled: bool = False
    # El origen publico del bridge (https://dominio): las rutas de la pagina y
    # del script se arman con el. Sin el, FLOW_APPROVAL_BASE_URL.
    own_forms_public_base_url: str | None = None
    # 4.3 (D-43.3): OWN_FORMS_REGISTRATION_FLOW_ENABLED. Junto con OWN_FORMS_ENABLED,
    # FLOW_ENGINE_ENABLED y FLOW_ENGINE_NATIVE_INTENT_ENABLED, un formulario propio
    # con tipo = "registro" se admite sin planificar el primer contacto comercial.
    # Con cualquiera apagado (el default), el formulario de registro va como hoy.
    own_forms_registration_flow_enabled: bool = False
    # 4.3 segunda parte (D-43.9): la salud de Meta que frena la confirmacion de un registro. Es la misma
    # lectura que frena el disparo por audiencia (E-484): FLOW_AUDIENCE_META_HEALTH_PATH (el estado.json de
    # meta_salud.py) y FLOW_AUDIENCE_META_HEALTH_KEY (la instancia en ese archivo). Sin el archivo, con el
    # registro activo, la confirmacion no sale (fail-closed).
    own_forms_registration_meta_health_path: str | None = None
    own_forms_registration_meta_health_key: str | None = None
    # T6 (4.3 parte 3, 20261128400000): el recordatorio antes del evento de un registro, en el mismo flujo de
    # la confirmacion. Activo solo con los cuatro flags del registro y FLOW_ENGINE_NATIVE_MULTITOUCH_ENABLED (es
    # un toque nativo siguiente); con alguno apagado, inerte. Apagado (el default), nada cambia.
    own_forms_registration_reminder_enabled: bool = False
    # own-forms-ghl-contact-v1: OWN_FORMS_GHL_CONTACT_UPSERT_ENABLED. Con el flag, cada envio
    # admitido de un formulario propio que declara ``ghl_contacto`` crea o actualiza el contacto en
    # esa subcuenta de GHL (POST /contacts/upsert), un intento despues de responder. El token de la
    # integracion privada se lee de OWN_FORMS_GHL_CONTACT_TOKEN_FILE (un archivo montado) en cada
    # envio. Apagado (el default), nada cambia y el archivo no se lee.
    own_forms_ghl_contact_upsert_enabled: bool = False
    own_forms_ghl_contact_token_file: Path | None = None
    precheckout_first_touch_enabled: bool = False
    precheckout_first_touch_token: str | None = None
    precheckout_delayed_first_touch_enabled: bool = False
    precheckout_delayed_outbound_enabled: bool = False
    johanna_abandonment_one_shot_enabled: bool = False
    johanna_abandonment_one_shot_token: str | None = None
    johanna_abandonment_hotmart_auto_enabled: bool = False
    johanna_payment_failure_hotmart_enabled: bool = False
    johanna_payment_failure_outbound_enabled: bool = False
    supabase_base_url: str | None = None
    supabase_service_role_key: str | None = None
    worker_poll_interval_seconds: float = 5.0
    worker_batch_size: int = 10
    worker_enabled: bool = False
    chatwoot_inbox_id: int | None = None
    messaging_channel: str = "evolution"
    followup_policy_key: str | None = None
    followup_policy_version: int | None = None
    dispatcher_enabled: bool = False
    dispatcher_worker_id: str | None = None
    dispatcher_poll_interval_seconds: float = 5.0
    dispatcher_batch_size: int = 10
    dispatcher_outbound_enabled: bool = False
    # The dispatcher sends the approved template of the Chatwoot catalog without
    # a Hermes draft (docs/contracts/approved-template-direct-dispatch-v1.md).
    dispatcher_approved_template_direct_enabled: bool = False
    meta_final_effect_enabled: bool = False
    meta_final_effect_evidence_dir: Path = Path("./data/meta-final-effect-gate")
    chatwoot_durable_opt_out_enabled: bool = False
    opt_out_projection_worker_id: str | None = None
    # E-107 (Dan, 26/10): una baja nueva se confirma con una sola linea, sin
    # vender. Apagado, la baja se registra y no se contesta, como hasta ahora.
    opt_out_confirmation_enabled: bool = False
    opt_out_confirmation_text: str = OPT_OUT_CONFIRMATION_DEFAULT_TEXT
    human_handoff_projection_enabled: bool = False
    human_handoff_admission_enabled: bool = False
    # F-034 (decision D5 de Dan, 24/10): al derivar, la persona recibe un
    # aviso corto antes de la pausa. Apagado, la derivacion calla como hasta
    # ahora (F-033, 15/10).
    handoff_notice_enabled: bool = False
    # E-304 (P-11, D12 de Dan, 02/11): el mismo aviso, pero solo cuando la
    # persona que se deriva es clienta (la entrada trae ``customer_status``).
    # Con HANDOFF_NOTICE_ENABLED prendido este no agrega nada: ya avisa a
    # todas. Apagado, todo como antes.
    customer_handoff_notice_enabled: bool = False
    # E-328: con una derivacion por riesgo para la persona
    # (reason_code="safety_risk"), el reply del agente sale antes de la pausa
    # (o un texto fijo si no sirve), con la linea de ayuda de la instancia al
    # final si la tiene. Apagado, esa derivacion calla como las demas.
    safety_handoff_reply_enabled: bool = False
    safety_handoff_help_line: str = ""
    # F-034, D8 (Dan, 24/10): al derivar, la conversacion recibe una nota
    # privada con el ultimo link que le mandamos a la persona (y su cupon, si
    # vino del carrito). Apagado, la derivacion queda como hasta ahora.
    handoff_link_note_enabled: bool = False
    # G1-10b (bridge/hotmart_club.py, contrato hotmart-club-read-v1): cuando
    # el mensaje habla del acceso, el bridge lee en Hotmart, con el mail que el
    # contacto ya tiene en la base, si es alumna del Club, si entro alguna vez y
    # si tiene una compra aprobada; lo deja en la entrada del agente
    # (``hotmart_access``) y, si deriva, en una nota privada. Apagado, ni se
    # abre el archivo de credenciales.
    hotmart_club_read_enabled: bool = False
    hotmart_club_subdomain: str | None = None
    # E-100 (Dan, 25/10): la replica de «Ventas maribel» de GHL. Con la compra
    # aprobada, la conversacion del comprador queda pausada para el agente,
    # asignada al team y con una nota privada. Apagado, la compra hace lo de
    # hoy (corta los toques) y el agente le sigue contestando.
    purchase_agent_pause_enabled: bool = False
    # E-190: con un flujo nativo de la compra, el worker no pausa a quien el flujo
    # tomo (la bienvenida va a la misma conversacion). Con este flag, el
    # despachador lo pausa apenas Chatwoot acepta la bienvenida. Apagado, quien
    # recibe la bienvenida sigue atendido por el agente (E-165).
    purchase_agent_pause_after_native_welcome_enabled: bool = False
    handoff_projection_policy_key: str | None = None
    handoff_projection_policy_version: int | None = None
    human_handoff_projection_worker_id: str | None = None
    human_handoff_projection_poll_interval_seconds: float = 5.0
    human_handoff_projection_batch_size: int = 10
    human_handoff_projection_lease_seconds: int = 60
    human_handoff_projection_max_attempts: int = 8
    pilot_boundary_enabled: bool = False
    pilot_scope_key: str | None = None
    pilot_scope_version: int | None = None
    pilot_tenant_key: str | None = None
    pilot_channel_provider: str | None = None
    pilot_channel_account_ref: str | None = None
    # Primer contacto portable tras el formulario de la landing (migracion
    # 20261001000200). Apagado, el formulario solo deja la intencion, como
    # hasta ahora. Prendido, la admision tambien planifica el primer contacto
    # contra este scope (fuente landing), que es otro que el de recuperacion, y
    # el dispatcher lo manda con la plantilla de [plantillas.precheckout].
    portable_precheckout_first_contact_enabled: bool = False
    pilot_precheckout_scope_key: str | None = None
    pilot_precheckout_scope_version: int | None = None
    waba_first_touch_template_name: str | None = None
    waba_payment_failure_template_name: str | None = None
    waba_precheckout_template_name: str | None = None
    waba_followup_template_name: str | None = None
    waba_template_language: str | None = None
    waba_template_category: str | None = None
    waba_payment_failure_template_category: str | None = None
    chatwoot_cut_b_admission_enabled: bool = False
    chatwoot_cut_b_scope_key: str | None = None
    chatwoot_cut_b_scope_version: int | None = None
    chatwoot_cut_b_agent_enabled: bool = False
    payment_link_enabled: bool = False
    payment_link_tracking_fields: tuple[str, ...] = ("src", "xcod")
    payment_link_tracking_prefix: str = "hermes-"
    payment_link_max_age_seconds: int = 604800
    # La plantilla de WhatsApp que lleva el link en su boton
    # (docs/contracts/johanna-payment-link-v2.md). Sin nombre, el link sale
    # escrito en el mensaje, como siempre.
    payment_link_template_name: str | None = None
    payment_link_template_language: str | None = None
    # El cupon fijo del link del agente (E-148; vacio, sin cupon) y, con el flag, solo tras
    payment_link_coupon_code: str | None = None  # un toque de recuperacion (E-183): payment_link_coupon.py
    payment_link_coupon_recovery_only: bool = False
    chatwoot_post_inbound_discount_planning_enabled: bool = False
    commercial_ally_discount_policy_key: str | None = None
    commercial_ally_discount_policy_version: int | None = None
    chatwoot_scoped_inbound_senders_enabled: bool = False
    operator_correlation_read_enabled: bool = False
    operator_correlation_read_token: str | None = None
    operator_correlation_tenant_ref: str | None = None
    operator_correlation_funnel_ref: str | None = None
    operator_correlation_write_enabled: bool = False
    operator_correlation_write_token: str | None = None
    operator_correlation_actor_ref: str | None = None
    operator_correlation_actor_prefix: str | None = None
    automation_expert_read_enabled: bool = False
    automation_expert_read_token: str | None = None
    # flow-change-cycle-v1: las rutas de cambio del Automation Expert. La clave
    # del plugin y el JWT del rol de base son distintos de todo otro secreto.
    automation_expert_change_enabled: bool = False
    automation_expert_change_token: str | None = None
    automation_expert_change_db_key: str | None = None
    # automation-expert-chatwoot-v1 (F-143): leer y crear etiquetas, sumarle una a
    # una conversacion y leer los macros, con una lista cerrada de rutas de
    # Chatwoot y sin DELETE. Apagado, las rutas no existen.
    automation_expert_chatwoot_enabled: bool = False
    # flow-change-cycle-v1 1.9.0: la pagina de aprobacion con «Sign in with
    # Slack» (A′ PR 3a, solo muestra). Apagada, las rutas /flow-approval/ no
    # existen. Los tres secretos son distintos de todo otro valor.
    flow_approval_enabled: bool = False
    flow_approval_base_url: str | None = None
    flow_approval_slack_team_id: str | None = None
    flow_approval_slack_approvers: str | None = None
    flow_approval_slack_client_id: str | None = None
    flow_approval_slack_client_secret: str | None = None
    flow_approval_session_secret: str | None = None
    flow_change_approver_db_key: str | None = None
    # F-146 (template-request-v1, partes 1 y 2): el agente redacta y valida
    # solicitudes de plantilla. Apagado, las rutas no existen. Nada llama a Meta.
    meta_templates_enabled: bool = False
    # F-146 parte 3: el envio a Meta. Un token solo para plantillas
    # (whatsapp_business_management), distinto del del inbox de Chatwoot, para
    # revocarlo sin cortar WhatsApp. El WABA, la version de la Graph API y el
    # tope de envios por dia y por instancia (D8).
    meta_templates_access_token: str | None = None
    meta_waba_id: str | None = None
    meta_graph_api_version: str = "v23.0"
    meta_templates_daily_cap: int = 5
    # G1-17 E5 (META_TEMPLATES_MEDIA_ENABLED): una solicitud de plantilla puede
    # llevar encabezado de imagen o video (encabezado_medio, un medio de la
    # capa). Al mandarla, el archivo se sube a Meta por la Resumable Upload API
    # de la app META_APP_ID. Apagado (el default), todo como hasta hoy.
    meta_templates_media_enabled: bool = False
    meta_app_id: str | None = None
    # DAN-269 (META_TEMPLATES_CHAT_SUBMIT_ENABLED): un aprobador confirma el texto
    # en el chat y el AE la manda a Meta. Apagado, la manda solo la pagina.
    meta_templates_chat_submit_enabled: bool = False
    # F-146 parte 4: el SLACK_BOT_TOKEN de la app del Automation Expert, el unico
    # que puede escribir en su DM. Sin el, el sondeo corre y los avisos esperan.
    meta_templates_slack_bot_token: str | None = None
    # flow-engine-v1, seccion 8: el bridge del motor de flujos (la T2.4).
    # Apagado, el bridge no lee nada del motor y hace exactamente lo de hoy.
    flow_engine_enabled: bool = False
    # flow-engine-v2 §25 (E-252, P20b de M16): el formulario del producto
    # principal entra por admit_and_route_portable_lead_precheckout_v1, que
    # decide en la base si es del motor nativo (un flujo de intencion) o del
    # legado. Apagado (ATT1), el formulario sigue por el codigo de hoy.
    flow_engine_native_intent_enabled: bool = False
    # E-483 (20261112210000): los toques siguientes de un flujo nativo de varios
    # toques. Apagado, el toque siguiente cierra sin salir
    # (flow_engine_native_multitouch_disabled) y lo de hoy no cambia.
    flow_engine_native_multitouch_enabled: bool = False
    # DAN-272: FLOW_ENGINE_PURCHASE_REMINDER_ENABLED. Apagado por defecto: despues de la compra sale un solo
    # mensaje (regla 17). Prenderlo cambia esa regla para la instancia y lo decide Dan.
    flow_engine_purchase_reminder_enabled: bool = False
    # E-483 (pieza PF, 20261112210400): el pago rechazado de una oferta de una
    # campana vigente (las de FLOW_ENGINE_CAMPAIGN_ENTRY_ENABLED: [[campanas]] y,
    # con AGENT_CAMPAIGN_LABEL_PATHS_ENABLED, las del AE con codigo_oferta) abre
    # el recorrido nativo aunque la persona no haya llenado el formulario, con el
    # telefono del evento de Hotmart. Apagado, el permiso es el formulario, como hoy.
    flow_engine_native_payment_failure_by_phone_enabled: bool = False
    # E-483 (C2, 20261112210500): el toque nativo con boton {link: checkout,
    # cupon: personal} sale con el cupon propio de la persona, el que crea el
    # trabajador del cupon (RECOVERY_COUPON_WORKER_ENABLED). Apagado, ese toque
    # cierra sin salir (flow_engine_native_personal_coupon_disabled) y lo de hoy
    # no cambia: ningun flujo publicado lo lleva.
    flow_engine_native_personal_coupon_enabled: bool = False
    # E-483 (C6, 20261112230000; D5: 4 cada 5 dias): el tope de mensajes
    # proactivos por persona del motor nativo. Prendido, cada toque del motor
    # arranca por mark_flow_engine_request_started_v2 con estos numeros, y el
    # toque nativo que pasaria el tope cierra sin salir (tope_por_persona).
    # Apagado, el arranque es el de hoy (la v1) y el tope no existe. No toca el
    # legado.
    flow_engine_native_person_cap_enabled: bool = False
    flow_engine_native_person_cap_max_sends: int = 4
    flow_engine_native_person_cap_window_hours: int = 120
    # E-528 (C4, 20261113200000): la ficha impresa sin pagar va a la admision
    # nativa y el validador deja publicar un flujo ficha_impresa. Apagado, un
    # flujo nativo de la ficha es motor_nativo:disparador y lo de hoy no cambia:
    # ningun flujo publicado lo lleva.
    flow_engine_native_payment_slip_enabled: bool = False
    # F4 (20261127300000, flow-engine-v2 §36): FLOW_LITERAL_VARIABLES_ENABLED. Con
    # el flag, el validador acepta {"texto": …} en las variables de un paso
    # plantilla y el envio nativo lo pone en su marcador. Apagado (el default),
    # el validador lo rechaza (invalid_value) y un paso que lo traiga cierra sin
    # salir (flow_engine_step_unsupported), como antes.
    flow_literal_variables_enabled: bool = False
    # E-316 (segment-labels-v1, PR-C de los segmentos): el paso etiquetar de un
    # flujo nativo acepta la etiqueta de cada [[agente.segmentos]] con macro, con
    # cualquier disparador, y el motor la pone antes del primer envio. Apagado, el
    # validador acepta solo cliente y el worker no lee nada nuevo.
    flow_engine_segment_labels_enabled: bool = False
    # E-316: en el primer turno que el bridge ve de una conversacion sin etiqueta
    # de segmento, le hereda la de otra conversacion del mismo contacto (una
    # lectura de Chatwoot por conversacion, nunca por turno). Apagado, nada.
    segment_label_inheritance_enabled: bool = False
    # E-317 (campaign-inbound-entry-v1): la etiqueta de la campana por la palabra clave
    # del primer mensaje, y el aviso con la pregunta de entrada a quien escribe
    # por su cuenta sin ella. Apagado, el pedido a Hermes es el de siempre.
    campaign_inbound_entry_enabled: bool = False
    # Z1 3.9 (keyword-rules-v1): la etiqueta de una regla de palabra clave por el
    # primer mensaje y la nota del turno de que es el texto de un link. Apagado,
    # no existen las rutas ni la pagina y el pedido a Hermes es el de siempre.
    keyword_rules_enabled: bool = False
    # Z2 3.9 (keyword-rules-v1 §5): el flujo nativo con dispara.palabra_clave de la
    # regla que se aplico arranca por la admision nativa. Necesita tambien
    # KEYWORD_RULES_ENABLED y FLOW_ENGINE_ENABLED; apagado, la regla sigue como hoy.
    keyword_flow_trigger_enabled: bool = False
    # E-321 (campaign-entry-v1): un recorrido nativo que nace de una intencion de
    # una landing (o de una oferta) de una [[campanas]] vigente lleva la etiqueta
    # de su segmento antes del primer envio. Apagado, el despacho no lee nada nuevo.
    flow_engine_campaign_entry_enabled: bool = False
    slack_connector_projection_enabled: bool = False
    slack_connector_base_url: str | None = None
    slack_connector_bearer_token: str | None = None
    slack_connector_worker_id: str | None = None
    slack_connector_poll_interval_seconds: float = 5.0
    slack_connector_batch_size: int = 1
    slack_connector_lease_seconds: int = 60
    correlation_preresolution_enabled: bool = False
    correlation_preresolution_model_name: str | None = None
    correlation_preresolution_prompt_version: str = "correlation-preresolution-v3"
    correlation_preresolution_worker_id: str | None = None
    correlation_preresolution_poll_interval_seconds: float = 5.0
    # E-536 (identity-link-decider-v1): el correlador que decide solo. off: no
    # lee ni decide; sombra: decide y registra, no ata; vivo: todo.
    identity_link_mode: str = "off"
    # D1: con IDENTITY_LINK_RULES_FIRST=false, R1 y R2 tambien pasan por el modelo.
    identity_link_model_only: bool = False
    identity_link_country_code_fix_enabled: bool = False
    identity_link_ask_enabled: bool = False
    identity_link_poll_interval_seconds: float = 15.0
    identity_link_worker_id: str | None = None
    # La franja de la pregunta (bloque B), en la zona de la instancia.
    identity_link_ask_window: str = "09:00-21:00"
    # La categoria con que Meta aprobo la plantilla de la pregunta.
    identity_link_ask_template_category: str = "MARKETING"
    # La cadena de tres niveles del saludo (ver bridge.lead_first_name). Sola,
    # ya saluda por el primer nombre deterministico; con la inferencia prendida,
    # usa ademas lo que el modelo guardo al llegar el formulario.
    lead_first_name_greeting_enabled: bool = False
    lead_first_name_inference_enabled: bool = False
    lead_first_name_model_name: str | None = None
    # Los audios entrantes se transcriben por OpenRouter antes de pasarle el
    # mensaje al agente (ver bridge.audio_transcription). Apagado, un audio
    # sigue sin respuesta, pero ahora deja una linea en el log.
    chatwoot_audio_transcription_enabled: bool = False
    openrouter_api_key: str | None = None
    audio_transcription_models: tuple[str, ...] = DEFAULT_TRANSCRIPTION_MODELS
    audio_transcription_cache_dir: Path = Path("./data/audio-transcriptions")
    # E-315 (ver bridge.inbound_attachments): un adjunto sin texto le llega al
    # agente como un texto de sistema y, si es el segundo seguido, se deriva.
    # Apagado, sigue sin respuesta, con su linea en el log.
    inbound_attachment_without_text_enabled: bool = False


    @property
    def portable_hotmart_payment_slip_legacy_enabled(self) -> bool:
        """E-528 (C4, D-P25-6): la ficha del legado; False solo con PORTABLE_HOTMART_PAYMENT_SLIP_LEGACY_ENABLED=false."""
        return not self.portable_hotmart_payment_slip_native_only

    @classmethod
    def from_env(cls) -> Settings:
        commercial_ally_config_path = os.getenv(
            "COMMERCIAL_ALLY_CONFIG_PATH", ""
        ).strip()
        instance_manifest_path = os.getenv("INSTANCE_MANIFEST_PATH", "").strip()
        if instance_manifest_path and commercial_ally_config_path:
            raise ValueError(
                "INSTANCE_MANIFEST_PATH and COMMERCIAL_ALLY_CONFIG_PATH are "
                "mutually exclusive"
            )
        instance_manifest = (
            InstanceManifest.from_toml_file(Path(instance_manifest_path))
            if instance_manifest_path
            else None
        )
        if instance_manifest is not None:
            commercial_ally_config = instance_manifest.to_commercial_ally_config()
        else:
            commercial_ally_config = (
                CommercialAllyConfig.from_json_file(Path(commercial_ally_config_path))
                if commercial_ally_config_path
                else JOHANNA_COMMERCIAL_ALLY
            )
        commercial_knowledge: CommercialKnowledge | None = None
        commercial_knowledge_path: Path | None = None
        if os.getenv("COMMERCIAL_KNOWLEDGE_ENABLED", "false").lower() == "true":
            if instance_manifest is None:
                raise ValueError(
                    "COMMERCIAL_KNOWLEDGE_ENABLED requires INSTANCE_MANIFEST_PATH"
                )
            commercial_knowledge_path = (
                Path(instance_manifest_path).parent
                / instance_manifest.agent_knowledge_path
            )
            commercial_knowledge = CommercialKnowledge.from_toml_file(
                commercial_knowledge_path
            )
        shadow_enabled = os.getenv("HERMES_SHADOW_ENABLED", "false").lower() == "true"
        automated_replies_enabled = (
            os.getenv("CHATWOOT_AUTOMATED_REPLIES_ENABLED", "false").lower()
            == "true"
        )
        chatwoot_human_pause_enabled = (
            os.getenv("CHATWOOT_HUMAN_PAUSE_ENABLED", "false").lower() == "true"
        )
        chatwoot_business_auto_reply_guard_enabled = (
            os.getenv(
                "CHATWOOT_BUSINESS_AUTO_REPLY_GUARD_ENABLED", "false"
            ).lower()
            == "true"
        )
        reply_splitter_enabled = (
            os.getenv("CHATWOOT_REPLY_SPLITTER_ENABLED", "false").lower()
            == "true"
        )
        reply_part_delay_seconds = float(
            os.getenv("CHATWOOT_REPLY_PART_DELAY_SECONDS", "2")
        )
        if (
            not math.isfinite(reply_part_delay_seconds)
            or reply_part_delay_seconds < 0
        ):
            raise ValueError(
                "CHATWOOT_REPLY_PART_DELAY_SECONDS must be finite and not negative"
            )
        chatwoot_inbound_debounce_seconds = float(
            os.getenv("CHATWOOT_INBOUND_DEBOUNCE_SECONDS", "30")
        )
        if (
            not math.isfinite(chatwoot_inbound_debounce_seconds)
            or chatwoot_inbound_debounce_seconds < 0
        ):
            raise ValueError(
                "CHATWOOT_INBOUND_DEBOUNCE_SECONDS must be finite and not negative"
            )
        chatwoot_stalled_monitor_enabled = (
            os.getenv("CHATWOOT_STALLED_MONITOR_ENABLED", "false").lower()
            == "true"
        )
        chatwoot_stalled_monitor_interval_seconds = float(
            os.getenv("CHATWOOT_STALLED_MONITOR_INTERVAL_SECONDS", "60")
        )
        chatwoot_stalled_after_seconds = float(
            os.getenv("CHATWOOT_STALLED_AFTER_SECONDS", "120")
        )
        chatwoot_stalled_max_age_seconds = float(
            os.getenv("CHATWOOT_STALLED_MAX_AGE_SECONDS", "86400")
        )
        chatwoot_stalled_max_pages = int(
            os.getenv("CHATWOOT_STALLED_MAX_PAGES", "200")
        )
        chatwoot_stalled_recovery_cooldown_seconds = float(
            os.getenv("CHATWOOT_STALLED_RECOVERY_COOLDOWN_SECONDS", "300")
        )
        chatwoot_stalled_max_recovery_admissions = int(
            os.getenv("CHATWOOT_STALLED_MAX_RECOVERY_ADMISSIONS", "3")
        )
        first_touch_active_conversation_guard_seconds = int(
            os.getenv("FIRST_TOUCH_ACTIVE_CONVERSATION_GUARD_SECONDS", "0").strip()
            or "0"
        )
        if not (
            0
            <= first_touch_active_conversation_guard_seconds
            <= FIRST_TOUCH_ACTIVE_CONVERSATION_GUARD_MAX_SECONDS
        ):
            raise ValueError(
                "FIRST_TOUCH_ACTIVE_CONVERSATION_GUARD_SECONDS must be between 0 "
                f"and {FIRST_TOUCH_ACTIVE_CONVERSATION_GUARD_MAX_SECONDS}"
            )
        agent_bot_access_token = (
            os.getenv("CHATWOOT_AGENT_BOT_ACCESS_TOKEN", "").strip() or None
        )
        if automated_replies_enabled and not shadow_enabled:
            raise ValueError(
                "CHATWOOT_AUTOMATED_REPLIES_ENABLED requires HERMES_SHADOW_ENABLED"
            )
        if automated_replies_enabled and agent_bot_access_token is None:
            raise ValueError(
                "CHATWOOT_AGENT_BOT_ACCESS_TOKEN is required for automated replies"
            )
        reply_splitter_provider = (
            os.getenv("HERMES_REPLY_SPLITTER_PROVIDER", "").strip() or None
        )
        reply_splitter_model_name = (
            os.getenv("HERMES_REPLY_SPLITTER_MODEL_NAME", "").strip() or None
        )
        if reply_splitter_enabled and not automated_replies_enabled:
            raise ValueError(
                "CHATWOOT_REPLY_SPLITTER_ENABLED requires "
                "CHATWOOT_AUTOMATED_REPLIES_ENABLED"
            )
        if reply_splitter_enabled and reply_splitter_provider is None:
            raise ValueError("HERMES_REPLY_SPLITTER_PROVIDER is required")
        if reply_splitter_enabled and reply_splitter_model_name is None:
            raise ValueError("HERMES_REPLY_SPLITTER_MODEL_NAME is required")
        bridge_release = (
            os.getenv("GIT_SHA") or os.getenv("BRIDGE_RELEASE") or "unknown"
        ).strip()[:128] or "unknown"
        agent_provenance_tenant_ref = (
            os.getenv("AGENT_PROVENANCE_TENANT_REF") or "lancemos"
        )
        agent_provenance_scope_ref = (
            os.getenv("AGENT_PROVENANCE_SCOPE_REF")
            or "psicologajohanna-agent-bot-19"
        )
        hermes_model_name = os.getenv(
            "HERMES_MODEL_NAME", "agente-comercial"
        ).strip()
        if shadow_enabled:
            hermes_api_base_url = os.environ["HERMES_API_BASE_URL"].strip()
            hermes_api_key = os.environ["HERMES_API_KEY"].strip()
            if not hermes_api_base_url:
                raise ValueError("HERMES_API_BASE_URL must not be blank")
            if not hermes_api_key:
                raise ValueError("HERMES_API_KEY must not be blank")
            if not hermes_model_name:
                raise ValueError("HERMES_MODEL_NAME must not be blank")
            parsed_hermes_url = urlparse(hermes_api_base_url)
            if parsed_hermes_url.hostname is None:
                raise ValueError(
                    "HERMES_API_BASE_URL must include a valid hostname"
                )
            if (
                parsed_hermes_url.username is not None
                or parsed_hermes_url.password is not None
            ):
                raise ValueError(
                    "HERMES_API_BASE_URL must not contain credentials"
                )
            if parsed_hermes_url.query or parsed_hermes_url.fragment:
                raise ValueError(
                    "HERMES_API_BASE_URL must not contain query or fragment"
                )
            try:
                parsed_hermes_url.port
            except ValueError as exc:
                raise ValueError(
                    "HERMES_API_BASE_URL must include a valid port"
                ) from exc
            trusted_http_hosts = {"hermes", "localhost", "127.0.0.1", "::1"}
            if parsed_hermes_url.scheme != "https" and not (
                parsed_hermes_url.scheme == "http"
                and parsed_hermes_url.hostname in trusted_http_hosts
            ):
                raise ValueError(
                    "HERMES_API_BASE_URL must use HTTPS or trusted internal HTTP"
                )
        else:
            hermes_api_base_url = os.getenv("HERMES_API_BASE_URL") or None
            hermes_api_key = os.getenv("HERMES_API_KEY") or None

        hotmart_hottok = os.getenv("HOTMART_HOTTOK", "").strip() or None
        hotmart_secondary_hottok = (
            os.getenv("HOTMART_SECONDARY_HOTTOK", "").strip() or None
        )
        if hotmart_secondary_hottok is not None:
            if hotmart_hottok is None:
                raise ValueError("HOTMART_SECONDARY_HOTTOK requires HOTMART_HOTTOK")
            if hotmart_secondary_hottok == hotmart_hottok:
                raise ValueError(
                    "HOTMART_SECONDARY_HOTTOK must differ from HOTMART_HOTTOK"
                )
        portable_hotmart_purchase_stop_enabled = (
            os.getenv("PORTABLE_HOTMART_PURCHASE_STOP_ENABLED", "false").lower()
            == "true"
        )
        portable_hotmart_recovery_enabled = (
            os.getenv("PORTABLE_HOTMART_RECOVERY_ENABLED", "false").lower()
            == "true"
        )
        portable_hotmart_payment_failure_enabled = (
            os.getenv(
                "PORTABLE_HOTMART_PAYMENT_FAILURE_ENABLED", "false"
            ).lower()
            == "true"
        )
        portable_hotmart_capture_enabled = (
            os.getenv("PORTABLE_HOTMART_CAPTURE_ENABLED", "false").lower()
            == "true"
        )
        portable_precheckout_first_contact_enabled = (
            os.getenv(
                "PORTABLE_PRECHECKOUT_FIRST_CONTACT_ENABLED", "false"
            ).lower()
            == "true"
        )
        portable_hotmart_payment_slip_enabled = (
            os.getenv("PORTABLE_HOTMART_PAYMENT_SLIP_ENABLED", "false").lower()
            == "true"
        )
        # E-528 (C4, D-P25-6): la ficha del legado, por defecto prendida. Solo
        # "false" la apaga: cualquier otro valor deja la de hoy.
        portable_hotmart_payment_slip_native_only = not (
            os.getenv("PORTABLE_HOTMART_PAYMENT_SLIP_LEGACY_ENABLED", "true")
            .strip()
            .lower()
            != "false"
        )
        pilot_payment_slip_scope_version_raw = os.getenv(
            "LANCEMOS_PILOT_PAYMENT_SLIP_SCOPE_VERSION", ""
        ).strip()
        payment_slip_followup_policy_version_raw = os.getenv(
            "PAYMENT_SLIP_FOLLOWUP_POLICY_VERSION", ""
        ).strip()
        pilot_payment_failure_scope_version_raw = os.getenv(
            "LANCEMOS_PILOT_PAYMENT_FAILURE_SCOPE_VERSION", ""
        ).strip()
        payment_failure_followup_policy_version_raw = os.getenv(
            "PAYMENT_FAILURE_FOLLOWUP_POLICY_VERSION", ""
        ).strip()
        hotmart_max_age_seconds = int(
            os.getenv("HOTMART_MAX_AGE_SECONDS", "300")
        )
        precheckout_form_enabled = (
            os.getenv("PRECHECKOUT_FORM_ENABLED", "false").lower() == "true"
        )
        precheckout_form_token = (
            os.getenv("PRECHECKOUT_FORM_TOKEN", "").strip() or None
        )
        precheckout_test_mode_enabled = (
            os.getenv("PRECHECKOUT_TEST_MODE_ENABLED", "false").lower() == "true"
        )
        precheckout_test_phone_e164 = (
            os.getenv("PRECHECKOUT_TEST_PHONE_E164", "").strip() or None
        )
        precheckout_first_touch_enabled = (
            os.getenv("PRECHECKOUT_FIRST_TOUCH_ENABLED", "false").lower() == "true"
        )
        precheckout_first_touch_token = (
            os.getenv("PRECHECKOUT_FIRST_TOUCH_TOKEN", "").strip() or None
        )
        precheckout_delayed_first_touch_enabled = (
            os.getenv(
                "PRECHECKOUT_DELAYED_FIRST_TOUCH_ENABLED", "false"
            ).lower()
            == "true"
        )
        precheckout_delayed_outbound_value = os.getenv(
            "PRECHECKOUT_DELAYED_OUTBOUND_ENABLED", "false"
        ).strip().lower()
        if precheckout_delayed_outbound_value not in {"true", "false"}:
            raise ValueError(
                "PRECHECKOUT_DELAYED_OUTBOUND_ENABLED must be true or false"
            )
        precheckout_delayed_outbound_enabled = (
            precheckout_delayed_outbound_value == "true"
        )
        johanna_abandonment_one_shot_enabled = (
            os.getenv("JOHANNA_ABANDONMENT_ONE_SHOT_ENABLED", "false").lower()
            == "true"
        )
        johanna_abandonment_one_shot_token = (
            os.getenv("JOHANNA_ABANDONMENT_ONE_SHOT_TOKEN", "").strip() or None
        )
        johanna_abandonment_hotmart_auto_enabled = (
            os.getenv(
                "JOHANNA_ABANDONMENT_HOTMART_AUTO_ENABLED",
                "false",
            ).lower()
            == "true"
        )
        johanna_payment_failure_hotmart_enabled = (
            os.getenv(
                "JOHANNA_PAYMENT_FAILURE_HOTMART_ENABLED",
                "false",
            ).lower()
            == "true"
        )
        johanna_payment_failure_outbound_enabled = (
            os.getenv(
                "JOHANNA_PAYMENT_FAILURE_OUTBOUND_ENABLED",
                "false",
            ).lower()
            == "true"
        )
        lead_precheckout_enabled = (
            os.getenv("LEAD_PRECHECKOUT_ENABLED", "false").lower() == "true"
        )
        lead_precheckout_secret = (
            os.getenv("LEAD_PRECHECKOUT_SECRET", "").strip() or None
        )
        lead_precheckout_max_age_seconds = int(
            os.getenv("LEAD_PRECHECKOUT_MAX_AGE_SECONDS", "300")
        )
        lead_precheckout_site = os.getenv(
            "LEAD_PRECHECKOUT_SITE", commercial_ally_config.lead_site
        ).strip()
        lead_precheckout_landing_id = os.getenv(
            "LEAD_PRECHECKOUT_LANDING_ID", commercial_ally_config.lead_landing_id
        ).strip()
        lead_precheckout_offer_code = os.getenv(
            "LEAD_PRECHECKOUT_OFFER_CODE", commercial_ally_config.offer_code
        ).strip()
        ghl_precheckout_adapter_enabled = (
            os.getenv("GHL_PRECHECKOUT_ADAPTER_ENABLED", "false").lower() == "true"
        )
        ghl_precheckout_adapter_token = (
            os.getenv("GHL_PRECHECKOUT_ADAPTER_TOKEN", "").strip() or None
        )
        own_forms_enabled = os.getenv("OWN_FORMS_ENABLED", "false").lower() == "true"
        own_forms_registration_flow_enabled = (
            os.getenv("OWN_FORMS_REGISTRATION_FLOW_ENABLED", "false").lower() == "true"
        )
        own_forms_registration_meta_health_path = (
            os.getenv(FLOW_AUDIENCE_HEALTH_PATH_VARIABLE, "").strip() or None
        )
        own_forms_registration_reminder_enabled = (
            os.getenv("OWN_FORMS_REGISTRATION_REMINDER_ENABLED", "false").lower() == "true"
        )
        own_forms_registration_meta_health_key = (
            os.getenv(FLOW_AUDIENCE_HEALTH_KEY_VARIABLE, "").strip() or None
        )
        own_forms_ghl_contact_upsert_enabled = (
            os.getenv("OWN_FORMS_GHL_CONTACT_UPSERT_ENABLED", "false").lower() == "true"
        )
        own_forms_ghl_contact_token_file_value = os.getenv(
            "OWN_FORMS_GHL_CONTACT_TOKEN_FILE", ""
        ).strip()
        own_forms_ghl_contact_token_file = (
            Path(own_forms_ghl_contact_token_file_value)
            if own_forms_ghl_contact_token_file_value
            else None
        )
        own_forms_public_base_url = (
            os.getenv("OWN_FORMS_PUBLIC_BASE_URL", "").strip().rstrip("/")
            or os.getenv("FLOW_APPROVAL_BASE_URL", "").strip().rstrip("/")
            or None
        )
        allowed_jid = os.getenv("ALLOWED_WHATSAPP_JID", "").strip() or None
        allowed_phone = (
            allowed_jid.removesuffix("@s.whatsapp.net")
            if allowed_jid is not None
            else None
        )
        if precheckout_form_enabled and not precheckout_test_mode_enabled:
            raise ValueError(
                "pre-checkout provisional contract cannot be enabled from deployment env"
            )
        if precheckout_test_mode_enabled and not precheckout_form_enabled:
            raise ValueError("PRECHECKOUT_TEST_MODE_ENABLED requires PRECHECKOUT_FORM_ENABLED")
        if precheckout_form_enabled and precheckout_form_token is None:
            raise ValueError("PRECHECKOUT_FORM_TOKEN is required")
        if precheckout_first_touch_enabled and (
            not precheckout_form_enabled
            or not precheckout_test_mode_enabled
            or precheckout_first_touch_token is None
        ):
            raise ValueError(
                "PRECHECKOUT_FIRST_TOUCH_ENABLED requires test-only receiver and token"
            )
        if johanna_abandonment_one_shot_enabled and (
            johanna_abandonment_one_shot_token is None
            or len(johanna_abandonment_one_shot_token) < 32
        ):
            raise ValueError(
                "JOHANNA_ABANDONMENT_ONE_SHOT_TOKEN must contain at least 32 characters"
            )
        if precheckout_test_mode_enabled and (
            precheckout_test_phone_e164 is None
            or re.fullmatch(r"\+[1-9][0-9]{7,14}", precheckout_test_phone_e164)
            is None
        ):
            raise ValueError("PRECHECKOUT_TEST_PHONE_E164 must be canonical E.164")
        if precheckout_test_mode_enabled and (
            precheckout_test_phone_e164 != f"+{allowed_phone}"
        ):
            raise ValueError(
                "PRECHECKOUT_TEST_PHONE_E164 must match ALLOWED_WHATSAPP_JID"
            )
        precheckout_max_age_seconds = int(
            os.getenv("PRECHECKOUT_MAX_AGE_SECONDS", "300")
        )
        if precheckout_max_age_seconds < 1:
            raise ValueError("PRECHECKOUT_MAX_AGE_SECONDS must be positive")
        if lead_precheckout_enabled and lead_precheckout_secret is None:
            raise ValueError("LEAD_PRECHECKOUT_SECRET is required")
        if lead_precheckout_max_age_seconds < 1:
            raise ValueError("LEAD_PRECHECKOUT_MAX_AGE_SECONDS must be positive")
        if lead_precheckout_enabled and any(
            not value
            for value in (
                lead_precheckout_site,
                lead_precheckout_landing_id,
                lead_precheckout_offer_code,
            )
        ):
            raise ValueError("lead precheckout scope must be complete")
        if ghl_precheckout_adapter_enabled and (
            ghl_precheckout_adapter_token is None
            or len(ghl_precheckout_adapter_token) < 32
        ):
            raise ValueError(
                "GHL_PRECHECKOUT_ADAPTER_TOKEN must contain at least 32 characters"
            )
        supabase_base_url = os.getenv("SUPABASE_BASE_URL", "").strip() or None
        supabase_service_role_key = (
            os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip() or None
        )
        worker_enabled = (
            os.getenv("RESOLUTION_WORKER_ENABLED", "false").lower() == "true"
        )
        hotmart_purchase_worker_enabled = (
            os.getenv("HOTMART_PURCHASE_WORKER_ENABLED", "false").lower()
            == "true"
        )
        hotmart_abandonment_timer_worker_enabled = (
            os.getenv(
                "HOTMART_ABANDONMENT_TIMER_WORKER_ENABLED", "false"
            ).lower()
            == "true"
        )
        hotmart_abandonment_timer_poll_interval_seconds = float(
            os.getenv("HOTMART_ABANDONMENT_TIMER_POLL_INTERVAL", "5.0")
        )
        hotmart_abandonment_timer_batch_size = int(
            os.getenv("HOTMART_ABANDONMENT_TIMER_BATCH_SIZE", "10")
        )
        recovery_coupon_worker_enabled = (
            os.getenv("RECOVERY_COUPON_WORKER_ENABLED", "false").lower()
            == "true"
        )
        recovery_coupon_code_prefix = (
            os.getenv("RECOVERY_COUPON_CODE_PREFIX", "ATT1").strip()
        )
        recovery_discount_first_touch_enabled = (
            os.getenv("RECOVERY_DISCOUNT_FIRST_TOUCH_ENABLED", "false").lower()
            == "true"
        )
        recovery_discount_template_name = (
            os.getenv("RECOVERY_DISCOUNT_TEMPLATE_NAME", "").strip() or None
        )
        recovery_discount_price = (
            os.getenv("RECOVERY_DISCOUNT_PRICE", "").strip() or None
        )
        recovery_discount_currency = (
            os.getenv("RECOVERY_DISCOUNT_CURRENCY", "USD").strip()
        )
        recovery_cart_followups_enabled = (
            os.getenv("RECOVERY_CART_FOLLOWUPS_ENABLED", "false").lower() == "true"
        )
        recovery_cart_second_touch_template_name = (
            os.getenv("RECOVERY_CART_SECOND_TOUCH_TEMPLATE_NAME", "").strip() or None
        )
        recovery_cart_last_touch_template_name = (
            os.getenv("RECOVERY_CART_LAST_TOUCH_TEMPLATE_NAME", "").strip() or None
        )
        recovery_coupon_by_reply_enabled = (
            os.getenv("RECOVERY_COUPON_BY_REPLY_ENABLED", "false").strip().lower()
            == "true"
        )
        agent_customer_status_enabled = (
            os.getenv("AGENT_CUSTOMER_STATUS_ENABLED", "false").strip().lower()
            == "true"
        )
        agent_segments_enabled = (
            os.getenv("AGENT_SEGMENTS_ENABLED", "false").strip().lower() == "true"
        )
        agent_segment_catalog: SegmentCatalog | None = None
        # E-564: otro valor que off o bloquea no arranca
        # (price_guard_configuration_invalid).
        agent_price_guard_mode = price_guard_module.parse_mode(
            os.getenv(price_guard_module.PRICE_GUARD_MODE_ENV)
        )
        if agent_segments_enabled:
            # Los segmentos van despues del conocimiento base y se miden contra
            # el: sin manifiesto o sin conocimiento no hay donde apilarlos.
            if instance_manifest is None or commercial_knowledge is None:
                raise ValueError(
                    "AGENT_SEGMENTS_ENABLED requires INSTANCE_MANIFEST_PATH and "
                    "COMMERCIAL_KNOWLEDGE_ENABLED"
                )
        agent_campaign_offer_link_enabled = (
            os.getenv("AGENT_CAMPAIGN_OFFER_LINK_ENABLED", "false").strip().lower()
            == "true"
        )
        if agent_segments_enabled:
            assert instance_manifest is not None and commercial_knowledge is not None
            agent_segment_catalog = load_segment_catalog(
                instance_manifest,
                Path(str(instance_manifest_path)).parent,
                commercial_knowledge,
                # E-410: sin el flag, una campana con codigo_oferta no carga.
                offer_link_enabled=agent_campaign_offer_link_enabled,
            )
        if agent_campaign_offer_link_enabled and not agent_segments_enabled:
            # La oferta sale del segmento vigente del turno: sin segmentos no hay
            # de donde. Falla al arrancar, como los demas flags de segmentos.
            raise ValueError("AGENT_CAMPAIGN_OFFER_LINK_ENABLED requires AGENT_SEGMENTS_ENABLED")
        hotmart_api_credentials_file_value = (
            os.getenv("HOTMART_API_CREDENTIALS_FILE", "").strip()
        )
        hotmart_api_credentials_file = (
            Path(hotmart_api_credentials_file_value)
            if hotmart_api_credentials_file_value
            else None
        )
        if hotmart_purchase_worker_enabled and not worker_enabled:
            raise ValueError(
                "HOTMART_PURCHASE_WORKER_ENABLED requires "
                "RESOLUTION_WORKER_ENABLED"
            )
        worker_poll_interval = float(
            os.getenv("RESOLUTION_WORKER_POLL_INTERVAL", "5.0")
        )
        worker_batch_size = int(
            os.getenv("RESOLUTION_WORKER_BATCH_SIZE", "10")
        )
        chatwoot_account_id = int(os.environ["CHATWOOT_ACCOUNT_ID"])
        chatwoot_inbox_id_raw = os.getenv("CHATWOOT_INBOX_ID", "").strip()
        chatwoot_inbox_id = int(chatwoot_inbox_id_raw) if chatwoot_inbox_id_raw else None
        configured_chatwoot_scope = (chatwoot_account_id, chatwoot_inbox_id)
        expected_chatwoot_scope = (
            commercial_ally_config.chatwoot_account_id,
            commercial_ally_config.chatwoot_inbox_id,
        )
        if commercial_ally_config_path or instance_manifest_path:
            if configured_chatwoot_scope != expected_chatwoot_scope:
                raise ValueError(
                    "Chatwoot account and inbox must match commercial ally config"
                )
        elif chatwoot_account_id != 1 or chatwoot_inbox_id not in {None, 9}:
            raise ValueError(
                "COMMERCIAL_ALLY_CONFIG_PATH is required for non-legacy Chatwoot scope"
            )
        messaging_channel = os.getenv("MESSAGING_CHANNEL", "evolution").strip().lower()
        followup_policy_key = os.getenv("FOLLOWUP_POLICY_KEY", "").strip() or None
        followup_policy_version_raw = os.getenv(
            "FOLLOWUP_POLICY_VERSION", ""
        ).strip()
        followup_policy_version = (
            int(followup_policy_version_raw)
            if followup_policy_version_raw
            else None
        )
        dispatcher_enabled = (
            os.getenv("DURABLE_DISPATCHER_ENABLED", "false").lower() == "true"
        )
        dispatcher_worker_id = (
            os.getenv("DURABLE_DISPATCHER_WORKER_ID", "").strip() or None
        )
        dispatcher_poll_interval_seconds = float(
            os.getenv("DURABLE_DISPATCHER_POLL_INTERVAL", "5.0")
        )
        dispatcher_batch_size = int(
            os.getenv("DURABLE_DISPATCHER_BATCH_SIZE", "10")
        )
        dispatcher_outbound_enabled = (
            os.getenv("DURABLE_OUTBOUND_ENABLED", "false").lower() == "true"
        )
        dispatcher_approved_template_direct_enabled = (
            os.getenv("DURABLE_APPROVED_TEMPLATE_DIRECT_ENABLED", "false").lower()
            == "true"
        )
        meta_final_effect_value = os.getenv(
            "META_FINAL_EFFECT_ENABLED", "false"
        ).strip().lower()
        if meta_final_effect_value not in {"true", "false"}:
            raise ValueError("META_FINAL_EFFECT_ENABLED must be true or false")
        meta_final_effect_enabled = meta_final_effect_value == "true"
        meta_final_effect_evidence_dir = Path(
            os.getenv(
                "META_FINAL_EFFECT_EVIDENCE_DIR",
                "./data/meta-final-effect-gate",
            )
        )
        chatwoot_durable_opt_out_enabled = (
            os.getenv("CHATWOOT_DURABLE_OPT_OUT_ENABLED", "false").lower()
            == "true"
        )
        opt_out_macro_id_raw = os.getenv("CHATWOOT_OPT_OUT_MACRO_ID", "").strip()
        chatwoot_opt_out_macro_id = (
            int(opt_out_macro_id_raw) if opt_out_macro_id_raw else None
        )
        resume_macro_id_raw = os.environ.get(
            "CHATWOOT_RESUME_MACRO_ID", ""
        ).strip()
        chatwoot_resume_macro_id = (
            int(resume_macro_id_raw) if resume_macro_id_raw else None
        )
        client_label_macro_id_raw = os.environ.get(
            "CHATWOOT_CLIENT_LABEL_MACRO_ID", ""
        ).strip()
        chatwoot_client_label_macro_id = (
            int(client_label_macro_id_raw) if client_label_macro_id_raw else None
        )
        conversation_resume_enabled = (
            os.environ.get("CONVERSATION_RESUME_ENABLED", "false").lower()
            == "true"
        )
        chatwoot_label_removal_resume_enabled = (
            os.environ.get("CHATWOOT_LABEL_REMOVAL_RESUME_ENABLED", "false")
            .strip()
            .lower()
            == "true"
        )
        chatwoot_resolved_close_enabled = (
            os.environ.get("CHATWOOT_RESOLVED_CLOSE_ENABLED", "false")
            .strip()
            .lower()
            == "true"
        )
        conversation_resume_quiet_seconds = int(
            os.environ.get("CONVERSATION_RESUME_QUIET_SECONDS", "28800")
        )
        conversation_resume_max = int(
            os.environ.get("CONVERSATION_RESUME_MAX", "3")
        )
        conversation_reactivation_enabled = (
            os.environ.get("CONVERSATION_REACTIVATION_ENABLED", "false").lower()
            == "true"
        )
        conversation_reactivation_template_name = (
            os.environ.get("WABA_REACTIVATION_TEMPLATE_NAME", "").strip() or None
        )
        conversation_reactivation_template_language = (
            os.environ.get("WABA_REACTIVATION_TEMPLATE_LANGUAGE", "").strip()
            or None
        )
        conversation_reactivation_interval_seconds = float(
            os.environ.get("CONVERSATION_REACTIVATION_INTERVAL_SECONDS", "900")
        )
        conversation_reactivation_min_age_seconds = int(
            os.environ.get("CONVERSATION_REACTIVATION_MIN_AGE_SECONDS", "86400")
        )
        conversation_reactivation_max_age_seconds = int(
            os.environ.get(
                "CONVERSATION_REACTIVATION_MAX_AGE_SECONDS", "2592000"
            )
        )
        conversation_reactivation_max = int(
            os.environ.get("CONVERSATION_REACTIVATION_MAX", "1")
        )
        conversation_reactivation_max_sends_per_scan = int(
            os.environ.get(
                "CONVERSATION_REACTIVATION_MAX_SENDS_PER_SCAN", "10"
            )
        )
        conversation_reactivation_max_pages = int(
            os.environ.get(
                "CONVERSATION_REACTIVATION_MAX_PAGES",
                str(MAX_CONVERSATION_SCAN_PAGES),
            )
        )
        conversation_followup_enabled = (
            os.environ.get("CONVERSATION_FOLLOWUP_ENABLED", "false").lower()
            == "true"
        )
        conversation_followup_template_name = (
            os.environ.get("CONVERSATION_FOLLOWUP_TEMPLATE_NAME", "").strip()
            or None
        )
        conversation_followup_template_language = (
            os.environ.get("CONVERSATION_FOLLOWUP_TEMPLATE_LANGUAGE", "").strip()
            or None
        )
        conversation_followup_coupon_code = (
            os.environ.get("CONVERSATION_FOLLOWUP_COUPON_CODE", "").strip() or None
        )
        conversation_followup_product_name = (
            os.environ.get("CONVERSATION_FOLLOWUP_PRODUCT_NAME", "").strip()
            or None
        )
        conversation_followup_interval_seconds = float(
            os.environ.get("CONVERSATION_FOLLOWUP_INTERVAL_SECONDS", "300")
        )
        conversation_followup_min_age_seconds = int(
            os.environ.get("CONVERSATION_FOLLOWUP_MIN_AGE_SECONDS", "86400")
        )
        conversation_followup_max_age_seconds = int(
            os.environ.get("CONVERSATION_FOLLOWUP_MAX_AGE_SECONDS", "259200")
        )
        conversation_followup_max_sends_per_scan = int(
            os.environ.get("CONVERSATION_FOLLOWUP_MAX_SENDS_PER_SCAN", "10")
        )
        conversation_followup_max_pages = int(
            os.environ.get(
                "CONVERSATION_FOLLOWUP_MAX_PAGES",
                str(DEFAULT_CONVERSATION_SCAN_PAGES),
            )
        )
        conversation_followup_only_phone = (
            os.environ.get("CONVERSATION_FOLLOWUP_ONLY_PHONE", "").strip() or None
        )
        conversation_followup_send_hours = _parse_followup_send_hours(
            os.environ.get("CONVERSATION_FOLLOWUP_SEND_HOURS", "")
        )
        meta_delivery_flags: dict[str, bool] = {}
        for meta_flag in (
            "META_DELIVERY_REJECTIONS_ENABLED",
            "META_FIRST_TOUCH_RETRY_ENABLED",
            "META_UNREACHABLE_CLOSE_ENABLED",
            "META_ACCOUNT_HOLD_RETRY_ENABLED",
        ):
            meta_flag_value = os.environ.get(meta_flag, "false").strip().lower()
            if meta_flag_value not in {"true", "false"}:
                raise ValueError(f"{meta_flag} must be true or false")
            meta_delivery_flags[meta_flag] = meta_flag_value == "true"
        meta_retry_templates_raw = os.environ.get(
            "META_FIRST_TOUCH_RETRY_TEMPLATES", ""
        ).strip()
        meta_first_touch_retry_templates = (
            parse_meta_retry_templates(meta_retry_templates_raw)
            if meta_retry_templates_raw
            else frozenset()
        )
        meta_first_touch_retry_send_hours = _parse_followup_send_hours(
            os.environ.get("META_FIRST_TOUCH_RETRY_SEND_HOURS", "")
        )
        meta_delivery_scan_interval_seconds = float(
            os.environ.get("META_DELIVERY_SCAN_INTERVAL_SECONDS", "600")
        )
        meta_delivery_max_pages = int(
            os.environ.get(
                "META_DELIVERY_MAX_PAGES", str(DEFAULT_CONVERSATION_SCAN_PAGES)
            )
        )
        meta_account_hold_codes = parse_meta_account_hold_codes(
            os.environ.get("META_ACCOUNT_HOLD_CODES", "")
        )
        meta_account_hold_max_age_seconds = _parse_positive_int_env(
            "META_ACCOUNT_HOLD_MAX_AGE_SECONDS",
            META_ACCOUNT_HOLD_DEFAULT_MAX_AGE_SECONDS,
        )
        handoff_wait_alerts_raw = (
            os.environ.get("HANDOFF_WAIT_ALERTS_ENABLED", "false").strip().lower()
        )
        if handoff_wait_alerts_raw not in {"true", "false"}:
            raise ValueError("HANDOFF_WAIT_ALERTS_ENABLED must be true or false")
        handoff_wait_alert_after_hours = _parse_positive_int_env(
            "HANDOFF_WAIT_ALERT_AFTER_HOURS", 2
        )
        handoff_wait_alert_max_age_hours = _parse_positive_int_env(
            "HANDOFF_WAIT_ALERT_MAX_AGE_HOURS", 168
        )
        handoff_wait_alert_window_warning_hours = _parse_positive_int_env(
            "HANDOFF_WAIT_ALERT_WINDOW_WARNING_HOURS", 2
        )
        handoff_wait_alert_interval_seconds = float(
            os.environ.get("HANDOFF_WAIT_ALERT_INTERVAL_SECONDS", "600")
        )
        handoff_return_to_agent_raw = (
            os.environ.get("HANDOFF_RETURN_TO_AGENT_ENABLED", "false").strip().lower()
        )
        if handoff_return_to_agent_raw not in {"true", "false"}:
            raise ValueError("HANDOFF_RETURN_TO_AGENT_ENABLED must be true or false")
        handoff_return_to_agent_after_hours = _parse_positive_int_env(
            "HANDOFF_RETURN_TO_AGENT_AFTER_HOURS", DEFAULT_RETURN_AFTER_HOURS
        )
        opt_out_projection_worker_id = (
            os.getenv("CHATWOOT_OPT_OUT_PROJECTION_WORKER_ID", "").strip() or None
        )
        human_handoff_projection_enabled = (
            os.getenv("HUMAN_HANDOFF_PROJECTION_ENABLED", "false").lower()
            == "true"
        )
        human_handoff_admission_enabled = (
            os.getenv("HUMAN_HANDOFF_ADMISSION_ENABLED", "false").lower()
            == "true"
        )
        handoff_notice_enabled = (
            os.getenv("HANDOFF_NOTICE_ENABLED", "false").lower() == "true"
        )
        customer_handoff_notice_enabled = (
            os.getenv("CUSTOMER_HANDOFF_NOTICE_ENABLED", "false").strip().lower()
            == "true"
        )
        safety_handoff_reply_enabled = (
            os.getenv("SAFETY_HANDOFF_REPLY_ENABLED", "false").strip().lower()
            == "true"
        )
        safety_handoff_help_line = validate_safety_help_line(
            os.getenv("SAFETY_HANDOFF_HELP_LINE", "")
        )
        opt_out_confirmation_enabled = (
            os.getenv("OPT_OUT_CONFIRMATION_ENABLED", "false").lower() == "true"
        )
        opt_out_confirmation_text = validate_opt_out_confirmation_text(
            os.getenv("OPT_OUT_CONFIRMATION_TEXT", "").strip()
            or OPT_OUT_CONFIRMATION_DEFAULT_TEXT
        )
        handoff_link_note_enabled = (
            os.getenv("HANDOFF_LINK_NOTE_ENABLED", "false").lower() == "true"
        )
        hotmart_club_read_enabled = (
            os.getenv(HOTMART_CLUB_READ_ENV, "false").strip().lower() == "true"
        )
        hotmart_club_subdomain = (
            os.getenv(HOTMART_CLUB_SUBDOMAIN_ENV, "").strip() or None
        )
        purchase_agent_pause_enabled = (
            os.getenv("PURCHASE_AGENT_PAUSE_ENABLED", "false").lower() == "true"
        )
        purchase_agent_pause_after_native_welcome_enabled = (
            os.getenv(
                "PURCHASE_AGENT_PAUSE_AFTER_NATIVE_WELCOME_ENABLED", "false"
            ).lower()
            == "true"
        )
        handoff_projection_policy_key = (
            os.getenv("HANDOFF_PROJECTION_POLICY_KEY", "").strip() or None
        )
        raw_handoff_policy_version = os.getenv(
            "HANDOFF_PROJECTION_POLICY_VERSION", ""
        ).strip()
        handoff_projection_policy_version = (
            int(raw_handoff_policy_version) if raw_handoff_policy_version else None
        )
        human_handoff_projection_worker_id = (
            os.getenv("HUMAN_HANDOFF_PROJECTION_WORKER_ID", "").strip() or None
        )
        pilot_boundary_enabled = (
            os.getenv("LANCEMOS_PILOT_BOUNDARY_ENABLED", "false").lower()
            == "true"
        )
        pilot_scope_version_raw = os.getenv(
            "LANCEMOS_PILOT_SCOPE_VERSION", ""
        ).strip()
        pilot_precheckout_scope_version_raw = os.getenv(
            "LANCEMOS_PILOT_PRECHECKOUT_SCOPE_VERSION", ""
        ).strip()
        chatwoot_cut_b_scope_version_raw = os.getenv(
            "CHATWOOT_CUT_B_SCOPE_VERSION", ""
        ).strip()
        commercial_ally_discount_policy_version_raw = os.getenv(
            "COMMERCIAL_ALLY_DISCOUNT_POLICY_VERSION", ""
        ).strip()
        slack_connector_projection_enabled = (
            os.getenv("SLACK_CONNECTOR_PROJECTION_ENABLED", "false").lower()
            == "true"
        )
        correlation_preresolution_enabled = (
            os.getenv("CORRELATION_PRERESOLUTION_ENABLED", "false").lower()
            == "true"
        )
        correlation_preresolution_model_name = (
            os.getenv("CORRELATION_PRERESOLUTION_MODEL_NAME", "").strip()
            or hermes_model_name
        )
        correlation_preresolution_prompt_version = os.getenv(
            "CORRELATION_PRERESOLUTION_PROMPT_VERSION",
            "correlation-preresolution-v3",
        ).strip()
        correlation_preresolution_worker_id = (
            os.getenv("CORRELATION_PRERESOLUTION_WORKER_ID", "").strip() or None
        )
        correlation_preresolution_poll_interval_seconds = float(
            os.getenv("CORRELATION_PRERESOLUTION_POLL_INTERVAL", "5.0")
        )
        identity_link_mode = os.getenv("IDENTITY_LINK_MODE", "off").strip().lower() or "off"
        if identity_link_mode not in {"off", "sombra", "vivo"}:
            raise ValueError("IDENTITY_LINK_MODE must be off, sombra or vivo")
        identity_link_model_only = not (
            os.getenv("IDENTITY_LINK_RULES_FIRST", "true").lower() == "true"
        )
        identity_link_country_code_fix_enabled = (
            os.getenv("IDENTITY_LINK_COUNTRY_CODE_FIX_ENABLED", "false").lower() == "true"
        )
        identity_link_ask_enabled = (
            os.getenv("IDENTITY_LINK_ASK_ENABLED", "false").lower() == "true"
        )
        identity_link_poll_interval_seconds = float(
            os.getenv("IDENTITY_LINK_POLL_INTERVAL", "15")
        )
        identity_link_worker_id = (
            os.getenv("IDENTITY_LINK_WORKER_ID", "").strip()
            or socket.gethostname()
            or None
        )
        identity_link_ask_window = os.getenv(
            "IDENTITY_LINK_ASK_WINDOW", "09:00-21:00"
        ).strip()
        _identity_link_ask_window(identity_link_ask_window)
        identity_link_ask_template_category = os.getenv(
            "IDENTITY_LINK_ASK_TEMPLATE_CATEGORY", "MARKETING"
        ).strip().upper()
        if identity_link_ask_template_category not in {"MARKETING", "UTILITY"}:
            raise ValueError("IDENTITY_LINK_ASK_TEMPLATE_CATEGORY must be MARKETING or UTILITY")
        if identity_link_mode != "off" and (
            hermes_api_base_url is None
            or hermes_api_key is None
            or not correlation_preresolution_model_name
            or identity_link_worker_id is None
            or supabase_base_url is None
            or supabase_service_role_key is None
        ):
            # El modelo del pre-resolutor (la misma conexion) y Supabase.
            raise ValueError("identity_link_configuration_incomplete")
        if identity_link_ask_enabled and identity_link_mode != "vivo":
            raise ValueError("IDENTITY_LINK_ASK_ENABLED requires IDENTITY_LINK_MODE=vivo")
        if (
            not math.isfinite(identity_link_poll_interval_seconds)
            or identity_link_poll_interval_seconds <= 0
        ):
            raise ValueError("invalid_identity_link_poll_interval")
        if correlation_preresolution_enabled and (
            hermes_api_base_url is None
            or hermes_api_key is None
            or not correlation_preresolution_model_name
            or not correlation_preresolution_prompt_version
            or correlation_preresolution_worker_id is None
            or supabase_base_url is None
            or supabase_service_role_key is None
        ):
            raise ValueError("correlation_preresolution_configuration_incomplete")
        lead_first_name_greeting_enabled = (
            os.getenv("LEAD_FIRST_NAME_GREETING_ENABLED", "false").lower()
            == "true"
        )
        lead_first_name_inference_enabled = (
            os.getenv("LEAD_FIRST_NAME_INFERENCE_ENABLED", "false").lower()
            == "true"
        )
        lead_first_name_model_name = (
            os.getenv("LEAD_FIRST_NAME_MODEL_NAME", "").strip()
            or hermes_model_name
        )
        if lead_first_name_inference_enabled and (
            not lead_first_name_greeting_enabled
            or hermes_api_base_url is None
            or hermes_api_key is None
            or not lead_first_name_model_name
            or supabase_base_url is None
            or supabase_service_role_key is None
        ):
            raise ValueError("lead_first_name_configuration_incomplete")
        chatwoot_audio_transcription_enabled = (
            os.getenv("CHATWOOT_AUDIO_TRANSCRIPTION_ENABLED", "false").lower()
            == "true"
        )
        openrouter_api_key = os.getenv("OPENROUTER_API_KEY", "").strip() or None
        audio_transcription_models = tuple(
            model.strip()
            for model in os.getenv(
                "AUDIO_TRANSCRIPTION_MODELS",
                ",".join(DEFAULT_TRANSCRIPTION_MODELS),
            ).split(",")
            if model.strip()
        )
        if chatwoot_audio_transcription_enabled and (
            openrouter_api_key is None or not audio_transcription_models
        ):
            raise ValueError("audio_transcription_configuration_incomplete")
        inbound_attachment_without_text_enabled = (
            os.getenv("INBOUND_ATTACHMENT_WITHOUT_TEXT_ENABLED", "false").lower()
            == "true"
        )
        if (
            not math.isfinite(correlation_preresolution_poll_interval_seconds)
            or correlation_preresolution_poll_interval_seconds <= 0
        ):
            raise ValueError("invalid_correlation_preresolution_poll_interval")
        if slack_connector_projection_enabled and not correlation_preresolution_enabled:
            raise ValueError(
                "SLACK_CONNECTOR_PROJECTION_ENABLED requires "
                "CORRELATION_PRERESOLUTION_ENABLED"
            )

        return cls(
            webhook_secret=os.environ["CHATWOOT_WEBHOOK_SECRET"],
            allowed_jid=allowed_jid,
            capture_dir=Path(os.getenv("CAPTURE_DIR", "./data/captures")),
            max_age_seconds=int(os.getenv("WEBHOOK_MAX_AGE_SECONDS", "300")),
            commercial_ally_config=commercial_ally_config,
            commercial_ally_manifest_path=(
                Path(instance_manifest_path or commercial_ally_config_path)
                if instance_manifest_path or commercial_ally_config_path
                else None
            ),
            instance_manifest=instance_manifest,
            commercial_knowledge=commercial_knowledge,
            agent_bot_id=int(os.environ["CHATWOOT_AGENT_BOT_ID"]),
            chatwoot_base_url=os.environ["CHATWOOT_BASE_URL"],
            chatwoot_account_id=chatwoot_account_id,
            chatwoot_control_api_access_token=os.environ[
                "CHATWOOT_CONTROL_API_ACCESS_TOKEN"
            ],
            chatwoot_agent_bot_access_token=agent_bot_access_token,
            chatwoot_pause_macro_id=int(os.environ["CHATWOOT_PAUSE_MACRO_ID"]),
            chatwoot_human_pause_enabled=chatwoot_human_pause_enabled,
            chatwoot_business_auto_reply_guard_enabled=(
                chatwoot_business_auto_reply_guard_enabled
            ),
            chatwoot_opt_out_macro_id=chatwoot_opt_out_macro_id,
            chatwoot_resume_macro_id=chatwoot_resume_macro_id,
            chatwoot_client_label_macro_id=chatwoot_client_label_macro_id,
            conversation_resume_enabled=conversation_resume_enabled,
            chatwoot_label_removal_resume_enabled=(
                chatwoot_label_removal_resume_enabled
            ),
            chatwoot_resolved_close_enabled=chatwoot_resolved_close_enabled,
            conversation_resume_quiet_seconds=conversation_resume_quiet_seconds,
            conversation_resume_max=conversation_resume_max,
            conversation_reactivation_enabled=conversation_reactivation_enabled,
            conversation_reactivation_template_name=(
                conversation_reactivation_template_name
            ),
            conversation_reactivation_template_language=(
                conversation_reactivation_template_language
            ),
            conversation_reactivation_interval_seconds=(
                conversation_reactivation_interval_seconds
            ),
            conversation_reactivation_min_age_seconds=(
                conversation_reactivation_min_age_seconds
            ),
            conversation_reactivation_max_age_seconds=(
                conversation_reactivation_max_age_seconds
            ),
            conversation_reactivation_max=conversation_reactivation_max,
            conversation_reactivation_max_sends_per_scan=(
                conversation_reactivation_max_sends_per_scan
            ),
            conversation_reactivation_max_pages=(
                conversation_reactivation_max_pages
            ),
            conversation_followup_enabled=conversation_followup_enabled,
            conversation_followup_template_name=(
                conversation_followup_template_name
            ),
            conversation_followup_template_language=(
                conversation_followup_template_language
            ),
            conversation_followup_coupon_code=conversation_followup_coupon_code,
            conversation_followup_product_name=(
                conversation_followup_product_name
            ),
            conversation_followup_interval_seconds=(
                conversation_followup_interval_seconds
            ),
            conversation_followup_min_age_seconds=(
                conversation_followup_min_age_seconds
            ),
            conversation_followup_max_age_seconds=(
                conversation_followup_max_age_seconds
            ),
            conversation_followup_max_sends_per_scan=(
                conversation_followup_max_sends_per_scan
            ),
            conversation_followup_max_pages=conversation_followup_max_pages,
            conversation_followup_only_phone=conversation_followup_only_phone,
            conversation_followup_send_hours=conversation_followup_send_hours,
            meta_delivery_rejections_enabled=meta_delivery_flags[
                "META_DELIVERY_REJECTIONS_ENABLED"
            ],
            meta_first_touch_retry_enabled=meta_delivery_flags[
                "META_FIRST_TOUCH_RETRY_ENABLED"
            ],
            meta_unreachable_close_enabled=meta_delivery_flags[
                "META_UNREACHABLE_CLOSE_ENABLED"
            ],
            meta_first_touch_retry_templates=meta_first_touch_retry_templates,
            meta_first_touch_retry_send_hours=meta_first_touch_retry_send_hours,
            meta_delivery_scan_interval_seconds=meta_delivery_scan_interval_seconds,
            meta_delivery_max_pages=meta_delivery_max_pages,
            meta_account_hold_retry_enabled=meta_delivery_flags[
                "META_ACCOUNT_HOLD_RETRY_ENABLED"
            ],
            meta_account_hold_codes=meta_account_hold_codes,
            meta_account_hold_max_age_seconds=meta_account_hold_max_age_seconds,
            handoff_wait_alerts_enabled=handoff_wait_alerts_raw == "true",
            handoff_wait_alert_after_hours=handoff_wait_alert_after_hours,
            handoff_wait_alert_max_age_hours=handoff_wait_alert_max_age_hours,
            handoff_wait_alert_window_warning_hours=handoff_wait_alert_window_warning_hours,
            handoff_wait_alert_interval_seconds=handoff_wait_alert_interval_seconds,
            handoff_return_to_agent_enabled=handoff_return_to_agent_raw == "true",
            handoff_return_to_agent_after_hours=handoff_return_to_agent_after_hours,
            hermes_shadow_enabled=shadow_enabled,
            hermes_api_base_url=hermes_api_base_url,
            hermes_api_key=hermes_api_key,
            hermes_model_name=hermes_model_name,
            bridge_release=bridge_release,
            agent_provenance_tenant_ref=agent_provenance_tenant_ref,
            agent_provenance_scope_ref=agent_provenance_scope_ref,
            shadow_dir=Path(os.getenv("SHADOW_DIR", "./data/shadow")),
            automated_replies_enabled=automated_replies_enabled,
            reply_dir=Path(os.getenv("REPLY_DIR", "./data/replies")),
            reply_splitter_enabled=reply_splitter_enabled,
            reply_splitter_provider=reply_splitter_provider,
            reply_splitter_model_name=reply_splitter_model_name,
            reply_part_delay_seconds=reply_part_delay_seconds,
            chatwoot_inbound_debounce_seconds=(
                chatwoot_inbound_debounce_seconds
            ),
            chatwoot_stalled_monitor_enabled=chatwoot_stalled_monitor_enabled,
            chatwoot_stalled_monitor_interval_seconds=(
                chatwoot_stalled_monitor_interval_seconds
            ),
            chatwoot_stalled_after_seconds=chatwoot_stalled_after_seconds,
            chatwoot_stalled_max_age_seconds=chatwoot_stalled_max_age_seconds,
            chatwoot_stalled_max_pages=chatwoot_stalled_max_pages,
            chatwoot_stalled_recovery_cooldown_seconds=(
                chatwoot_stalled_recovery_cooldown_seconds
            ),
            first_touch_active_conversation_guard_seconds=(
                first_touch_active_conversation_guard_seconds
            ),
            first_touch_reuse_open_conversation_enabled=(
                os.getenv(
                    "FIRST_TOUCH_REUSE_OPEN_CONVERSATION_ENABLED", "false"
                ).lower()
                == "true"
            ),
            chatwoot_stalled_max_recovery_admissions=(
                chatwoot_stalled_max_recovery_admissions
            ),
            hotmart_hottok=hotmart_hottok,
            hotmart_secondary_hottok=hotmart_secondary_hottok,
            hotmart_max_age_seconds=hotmart_max_age_seconds,
            portable_hotmart_purchase_stop_enabled=(
                portable_hotmart_purchase_stop_enabled
            ),
            portable_hotmart_recovery_enabled=portable_hotmart_recovery_enabled,
            portable_hotmart_payment_failure_enabled=(
                portable_hotmart_payment_failure_enabled
            ),
            portable_hotmart_capture_enabled=portable_hotmart_capture_enabled,
            portable_precheckout_first_contact_enabled=(
                portable_precheckout_first_contact_enabled
            ),
            portable_hotmart_payment_slip_enabled=(
                portable_hotmart_payment_slip_enabled
            ),
            portable_hotmart_payment_slip_native_only=(
                portable_hotmart_payment_slip_native_only
            ),
            pilot_payment_slip_scope_key=(
                os.getenv("LANCEMOS_PILOT_PAYMENT_SLIP_SCOPE_KEY", "").strip()
                or None
            ),
            pilot_payment_slip_scope_version=(
                int(pilot_payment_slip_scope_version_raw)
                if pilot_payment_slip_scope_version_raw
                else None
            ),
            payment_slip_followup_policy_key=(
                os.getenv("PAYMENT_SLIP_FOLLOWUP_POLICY_KEY", "").strip() or None
            ),
            payment_slip_followup_policy_version=(
                int(payment_slip_followup_policy_version_raw)
                if payment_slip_followup_policy_version_raw
                else None
            ),
            waba_payment_slip_template_name=(
                os.getenv("WABA_PAYMENT_SLIP_TEMPLATE_NAME", "").strip() or None
            ),
            pilot_payment_failure_scope_key=(
                os.getenv("LANCEMOS_PILOT_PAYMENT_FAILURE_SCOPE_KEY", "").strip()
                or None
            ),
            pilot_payment_failure_scope_version=(
                int(pilot_payment_failure_scope_version_raw)
                if pilot_payment_failure_scope_version_raw
                else None
            ),
            payment_failure_followup_policy_key=(
                os.getenv("PAYMENT_FAILURE_FOLLOWUP_POLICY_KEY", "").strip() or None
            ),
            payment_failure_followup_policy_version=(
                int(payment_failure_followup_policy_version_raw)
                if payment_failure_followup_policy_version_raw
                else None
            ),
            payment_failure_variants_enabled=(
                os.getenv("PAYMENT_FAILURE_VARIANTS_ENABLED", "false").lower()
                == "true"
            ),
            payment_failure_own_policy_enabled=(
                os.getenv("PAYMENT_FAILURE_OWN_POLICY_ENABLED", "false").lower()
                == "true"
            ),
            waba_payment_failure_template_coupon=(
                os.getenv("WABA_PAYMENT_FAILURE_TEMPLATE_COUPON", "").strip() or None
            ),
            waba_payment_failure_template_two_refusals=(
                os.getenv("WABA_PAYMENT_FAILURE_TEMPLATE_TWO_REFUSALS", "").strip()
                or None
            ),
            waba_payment_failure_template_insufficient_funds=(
                os.getenv("WABA_PAYMENT_FAILURE_TEMPLATE_INSUFFICIENT_FUNDS", "").strip()
                or None
            ),
            waba_payment_failure_template_declined=(
                os.getenv("WABA_PAYMENT_FAILURE_TEMPLATE_DECLINED", "").strip() or None
            ),
            payment_failure_followup_enabled=(
                os.getenv("PAYMENT_FAILURE_FOLLOWUP_ENABLED", "false").lower()
                == "true"
            ),
            waba_payment_failure_template_second_touch=(
                os.getenv("WABA_PAYMENT_FAILURE_TEMPLATE_SECOND_TOUCH", "").strip()
                or None
            ),
            waba_payment_failure_template_last_touch=(
                os.getenv("WABA_PAYMENT_FAILURE_TEMPLATE_LAST_TOUCH", "").strip()
                or None
            ),
            waba_payment_slip_template_category=(
                os.getenv("WABA_PAYMENT_SLIP_TEMPLATE_CATEGORY", "")
                .strip()
                .upper()
                or None
            ),
            waba_payment_slip_due_eve_template_name=(
                os.getenv("WABA_PAYMENT_SLIP_DUE_EVE_TEMPLATE_NAME", "").strip()
                or None
            ),
            waba_payment_slip_due_eve_template_category=(
                os.getenv("WABA_PAYMENT_SLIP_DUE_EVE_TEMPLATE_CATEGORY", "")
                .strip()
                .upper()
                or None
            ),
            waba_payment_slip_due_day_template_name=(
                os.getenv("WABA_PAYMENT_SLIP_DUE_DAY_TEMPLATE_NAME", "").strip()
                or None
            ),
            waba_payment_slip_due_day_template_category=(
                os.getenv("WABA_PAYMENT_SLIP_DUE_DAY_TEMPLATE_CATEGORY", "")
                .strip()
                .upper()
                or None
            ),
            hotmart_purchase_worker_enabled=hotmart_purchase_worker_enabled,
            hotmart_abandonment_timer_worker_enabled=(
                hotmart_abandonment_timer_worker_enabled
            ),
            hotmart_abandonment_timer_poll_interval_seconds=(
                hotmart_abandonment_timer_poll_interval_seconds
            ),
            hotmart_abandonment_timer_batch_size=(
                hotmart_abandonment_timer_batch_size
            ),
            recovery_coupon_worker_enabled=recovery_coupon_worker_enabled,
            recovery_coupon_code_prefix=recovery_coupon_code_prefix,
            hotmart_api_credentials_file=hotmart_api_credentials_file,
            recovery_discount_first_touch_enabled=(
                recovery_discount_first_touch_enabled
            ),
            recovery_discount_template_name=recovery_discount_template_name,
            recovery_discount_price=recovery_discount_price,
            recovery_discount_currency=recovery_discount_currency,
            recovery_cart_followups_enabled=recovery_cart_followups_enabled,
            recovery_cart_second_touch_template_name=(
                recovery_cart_second_touch_template_name
            ),
            recovery_cart_last_touch_template_name=(
                recovery_cart_last_touch_template_name
            ),
            recovery_coupon_by_reply_enabled=recovery_coupon_by_reply_enabled,
            agent_customer_status_enabled=agent_customer_status_enabled,
            agent_segments_enabled=agent_segments_enabled,
            agent_price_guard_mode=agent_price_guard_mode,
            hotmart_unknown_offers_enabled=(
                os.getenv(unknown_offers_module.UNKNOWN_OFFERS_ENV, "false")
                .strip()
                .lower()
                == "true"
            ),
            permission_notice_connector_enabled=(
                os.getenv(
                    permission_connectors_module.PERMISSION_NOTICE_CONNECTOR_ENV, "false"
                )
                .strip()
                .lower()
                == "true"
            ),
            agent_segment_catalog=agent_segment_catalog,
            agent_campaigns_enabled=(
                os.getenv("AGENT_CAMPAIGNS_ENABLED", "false").strip().lower() == "true"
            ),
            agent_global_pause_enabled=(
                os.getenv(agent_global_pause.ENV, "false").strip().lower() == "true"
            ),
            meta_enforcement_brakes_enabled=(
                os.getenv(meta_enforcement.ENV, "false").strip().lower() == "true"
            ),
            meta_webhook_verify_token=(
                os.getenv(meta_enforcement.VERIFY_TOKEN_ENV, "").strip() or None
            ),
            meta_app_secret=(os.getenv(meta_enforcement.APP_SECRET_ENV, "").strip() or None),
            agent_campaign_offer_link_enabled=agent_campaign_offer_link_enabled,
            flow_chosen_labels_enabled=(
                os.getenv("FLOW_CHOSEN_LABELS_ENABLED", "false").strip().lower() == "true"
            ),
            agent_campaign_label_paths_enabled=(
                os.getenv("AGENT_CAMPAIGN_LABEL_PATHS_ENABLED", "false").strip().lower()
                == "true"
            ),
            agent_temporary_instruction_enabled=(
                os.getenv(temporary_instruction.FLAG_ENV, "false").strip().lower() == "true"
            ),
            agent_campaign_phases_enabled=(
                os.getenv(agent_campaign_api.PHASES_ENV, "false").strip().lower() == "true"
            ),
            agent_products_enabled=(
                os.getenv(agent_product_api.AGENT_PRODUCTS_ENV, "false").strip().lower()
                == "true"
            ),
            agent_offer_additions_enabled=(
                os.getenv(agent_offer_api.AGENT_OFFER_ADDITIONS_ENV, "false").strip().lower()
                == "true"
            ),
            template_media_layer_enabled=(
                os.getenv(template_media_api.TEMPLATE_MEDIA_LAYER_ENV, "false").strip().lower()
                == "true"
            ),
            automation_expert_judge_enabled=(
                os.getenv(campaign_judge_api.FLAG, "false").strip().lower() == "true"
            ),
            automation_expert_judge_soul_path=(
                Path(os.getenv(campaign_judge_api.SOUL_ENV, "").strip())
                if os.getenv(campaign_judge_api.SOUL_ENV, "").strip()
                else None
            ),
            automation_expert_campaign_conversation_enabled=(
                os.getenv(campaign_conversation.FLAG, "false").strip().lower() == "true"
            ),
            agent_live_knowledge_enabled=(
                os.getenv(live_knowledge.FLAG_ENV, "false").strip().lower() == "true"
            ),
            agent_live_knowledge_harness_enabled=(
                os.getenv(knowledge_harness.FLAG_ENV, "false").strip().lower() == "true"
            ),
            agent_live_knowledge_harness_soul_path=_optional_path_env(knowledge_harness.SOUL_ENV),
            agent_live_knowledge_harness_cases_path=_optional_path_env(knowledge_harness.CASES_ENV),
            agent_live_knowledge_harness_dir=_optional_path_env(knowledge_harness.DIR_ENV),
            commercial_knowledge_path=commercial_knowledge_path,
            bulk_send_enabled=(
                os.getenv(flow_change_api.BULK_SEND_ENV, "false").strip().lower()
                == "true"
            ),
            template_video_header_enabled=(
                os.getenv(TEMPLATE_VIDEO_HEADER_ENV, "false").strip().lower()
                == "true"
            ),
            contact_export_enabled=(
                os.getenv(contact_export.CONTACT_EXPORT_ENV, "false").strip().lower()
                == "true"
            ),
            precheckout_form_enabled=precheckout_form_enabled,
            precheckout_form_token=precheckout_form_token,
            precheckout_max_age_seconds=precheckout_max_age_seconds,
            precheckout_test_mode_enabled=precheckout_test_mode_enabled,
            precheckout_test_phone_e164=precheckout_test_phone_e164,
            lead_precheckout_enabled=lead_precheckout_enabled,
            lead_precheckout_secret=lead_precheckout_secret,
            lead_precheckout_max_age_seconds=lead_precheckout_max_age_seconds,
            lead_precheckout_site=lead_precheckout_site,
            lead_precheckout_landing_id=lead_precheckout_landing_id,
            lead_precheckout_offer_code=lead_precheckout_offer_code,
            ghl_precheckout_adapter_enabled=ghl_precheckout_adapter_enabled,
            ghl_precheckout_adapter_token=ghl_precheckout_adapter_token,
            own_forms_enabled=own_forms_enabled,
            own_forms_public_base_url=own_forms_public_base_url,
            own_forms_registration_flow_enabled=own_forms_registration_flow_enabled,
            own_forms_registration_meta_health_path=own_forms_registration_meta_health_path,
            own_forms_registration_meta_health_key=own_forms_registration_meta_health_key,
            own_forms_registration_reminder_enabled=own_forms_registration_reminder_enabled,
            own_forms_ghl_contact_upsert_enabled=own_forms_ghl_contact_upsert_enabled,
            own_forms_ghl_contact_token_file=own_forms_ghl_contact_token_file,
            precheckout_first_touch_enabled=precheckout_first_touch_enabled,
            precheckout_first_touch_token=precheckout_first_touch_token,
            precheckout_delayed_first_touch_enabled=(
                precheckout_delayed_first_touch_enabled
            ),
            precheckout_delayed_outbound_enabled=(
                precheckout_delayed_outbound_enabled
            ),
            johanna_abandonment_one_shot_enabled=(
                johanna_abandonment_one_shot_enabled
            ),
            johanna_abandonment_one_shot_token=(
                johanna_abandonment_one_shot_token
            ),
            johanna_abandonment_hotmart_auto_enabled=(
                johanna_abandonment_hotmart_auto_enabled
            ),
            johanna_payment_failure_hotmart_enabled=(
                johanna_payment_failure_hotmart_enabled
            ),
            johanna_payment_failure_outbound_enabled=(
                johanna_payment_failure_outbound_enabled
            ),
            supabase_base_url=supabase_base_url,
            supabase_service_role_key=supabase_service_role_key,
            worker_poll_interval_seconds=worker_poll_interval,
            worker_batch_size=worker_batch_size,
            worker_enabled=worker_enabled,
            chatwoot_inbox_id=chatwoot_inbox_id,
            messaging_channel=messaging_channel,
            followup_policy_key=followup_policy_key,
            followup_policy_version=followup_policy_version,
            dispatcher_enabled=dispatcher_enabled,
            dispatcher_worker_id=dispatcher_worker_id,
            dispatcher_poll_interval_seconds=dispatcher_poll_interval_seconds,
            dispatcher_batch_size=dispatcher_batch_size,
            dispatcher_outbound_enabled=dispatcher_outbound_enabled,
            dispatcher_approved_template_direct_enabled=(
                dispatcher_approved_template_direct_enabled
            ),
            meta_final_effect_enabled=meta_final_effect_enabled,
            meta_final_effect_evidence_dir=meta_final_effect_evidence_dir,
            chatwoot_durable_opt_out_enabled=chatwoot_durable_opt_out_enabled,
            opt_out_projection_worker_id=opt_out_projection_worker_id,
            opt_out_confirmation_enabled=opt_out_confirmation_enabled,
            opt_out_confirmation_text=opt_out_confirmation_text,
            human_handoff_projection_enabled=human_handoff_projection_enabled,
            human_handoff_admission_enabled=human_handoff_admission_enabled,
            handoff_notice_enabled=handoff_notice_enabled,
            customer_handoff_notice_enabled=customer_handoff_notice_enabled,
            safety_handoff_reply_enabled=safety_handoff_reply_enabled,
            safety_handoff_help_line=safety_handoff_help_line,
            handoff_link_note_enabled=handoff_link_note_enabled,
            hotmart_club_read_enabled=hotmart_club_read_enabled,
            hotmart_club_subdomain=hotmart_club_subdomain,
            purchase_agent_pause_enabled=purchase_agent_pause_enabled,
            purchase_agent_pause_after_native_welcome_enabled=(
                purchase_agent_pause_after_native_welcome_enabled
            ),
            handoff_projection_policy_key=handoff_projection_policy_key,
            handoff_projection_policy_version=handoff_projection_policy_version,
            human_handoff_projection_worker_id=(
                human_handoff_projection_worker_id
            ),
            human_handoff_projection_poll_interval_seconds=float(
                os.getenv("HUMAN_HANDOFF_PROJECTION_POLL_INTERVAL", "5.0")
            ),
            human_handoff_projection_batch_size=int(
                os.getenv("HUMAN_HANDOFF_PROJECTION_BATCH_SIZE", "10")
            ),
            human_handoff_projection_lease_seconds=int(
                os.getenv("HUMAN_HANDOFF_PROJECTION_LEASE_SECONDS", "60")
            ),
            human_handoff_projection_max_attempts=int(
                os.getenv("HUMAN_HANDOFF_PROJECTION_MAX_ATTEMPTS", "8")
            ),
            pilot_boundary_enabled=pilot_boundary_enabled,
            pilot_scope_key=(
                os.getenv("LANCEMOS_PILOT_SCOPE_KEY", "").strip() or None
            ),
            pilot_scope_version=(
                int(pilot_scope_version_raw) if pilot_scope_version_raw else None
            ),
            pilot_precheckout_scope_key=(
                os.getenv("LANCEMOS_PILOT_PRECHECKOUT_SCOPE_KEY", "").strip()
                or None
            ),
            pilot_precheckout_scope_version=(
                int(pilot_precheckout_scope_version_raw)
                if pilot_precheckout_scope_version_raw
                else None
            ),
            pilot_tenant_key=(
                os.getenv("LANCEMOS_PILOT_TENANT_KEY", "").strip() or None
            ),
            pilot_channel_provider=(
                os.getenv("LANCEMOS_PILOT_CHANNEL_PROVIDER", "").strip() or None
            ),
            pilot_channel_account_ref=(
                os.getenv("LANCEMOS_PILOT_CHANNEL_ACCOUNT_REF", "").strip() or None
            ),
            waba_first_touch_template_name=(
                os.getenv("WABA_FIRST_TOUCH_TEMPLATE_NAME", "").strip() or None
            ),
            waba_payment_failure_template_name=(
                os.getenv("WABA_PAYMENT_FAILURE_TEMPLATE_NAME", "").strip() or None
            ),
            waba_precheckout_template_name=(
                os.getenv("WABA_PRECHECKOUT_TEMPLATE_NAME", "").strip() or None
            ),
            waba_followup_template_name=(
                os.getenv("WABA_FOLLOWUP_TEMPLATE_NAME", "").strip() or None
            ),
            waba_template_language=(
                os.getenv("WABA_TEMPLATE_LANGUAGE", "").strip() or None
            ),
            waba_template_category=(
                os.getenv("WABA_TEMPLATE_CATEGORY", "").strip().upper() or None
            ),
            waba_payment_failure_template_category=(
                os.getenv("WABA_PAYMENT_FAILURE_TEMPLATE_CATEGORY", "")
                .strip()
                .upper()
                or None
            ),
            chatwoot_cut_b_admission_enabled=(
                os.getenv("CHATWOOT_CUT_B_ADMISSION_ENABLED", "false").lower()
                == "true"
            ),
            chatwoot_cut_b_scope_key=(
                os.getenv("CHATWOOT_CUT_B_SCOPE_KEY", "").strip() or None
            ),
            chatwoot_cut_b_scope_version=(
                int(chatwoot_cut_b_scope_version_raw)
                if chatwoot_cut_b_scope_version_raw
                else None
            ),
            chatwoot_cut_b_agent_enabled=(
                os.getenv("CHATWOOT_CUT_B_AGENT_ENABLED", "false").lower()
                == "true"
            ),
            payment_link_enabled=(
                os.getenv("PAYMENT_LINK_ENABLED", "false").lower() == "true"
            ),
            payment_link_tracking_fields=tuple(
                field.strip()
                for field in os.getenv(
                    "PAYMENT_LINK_TRACKING_FIELDS", "src,xcod"
                ).split(",")
                if field.strip()
            ),
            payment_link_tracking_prefix=os.getenv(
                "PAYMENT_LINK_TRACKING_PREFIX", "hermes-"
            ).strip(),
            payment_link_max_age_seconds=int(
                os.getenv("PAYMENT_LINK_MAX_AGE_SECONDS", "604800")
            ),
            payment_link_template_name=(
                os.getenv("PAYMENT_LINK_TEMPLATE_NAME", "").strip() or None
            ),
            payment_link_template_language=(
                os.getenv("PAYMENT_LINK_TEMPLATE_LANGUAGE", "").strip() or None
            ),
            payment_link_coupon_code=os.getenv("PAYMENT_LINK_COUPON_CODE", "").strip() or None,
            payment_link_coupon_recovery_only=os.getenv(
                "PAYMENT_LINK_COUPON_RECOVERY_ONLY", "false").strip().lower() == "true",
            chatwoot_post_inbound_discount_planning_enabled=(
                os.getenv(
                    "CHATWOOT_POST_INBOUND_DISCOUNT_PLANNING_ENABLED", "false"
                ).lower()
                == "true"
            ),
            commercial_ally_discount_policy_key=(
                os.getenv("COMMERCIAL_ALLY_DISCOUNT_POLICY_KEY", "").strip()
                or None
            ),
            commercial_ally_discount_policy_version=(
                int(commercial_ally_discount_policy_version_raw)
                if commercial_ally_discount_policy_version_raw
                else None
            ),
            slack_connector_projection_enabled=slack_connector_projection_enabled,
            slack_connector_base_url=(
                os.getenv("SLACK_CONNECTOR_BASE_URL", "").strip() or None
            ),
            slack_connector_bearer_token=(
                os.getenv("SLACK_CONNECTOR_BEARER_TOKEN", "").strip() or None
            ),
            slack_connector_worker_id=(
                os.getenv("SLACK_CONNECTOR_WORKER_ID", "").strip() or None
            ),
            slack_connector_poll_interval_seconds=float(
                os.getenv("SLACK_CONNECTOR_POLL_INTERVAL_SECONDS", "5")
            ),
            slack_connector_batch_size=int(
                os.getenv("SLACK_CONNECTOR_BATCH_SIZE", "1")
            ),
            slack_connector_lease_seconds=int(
                os.getenv("SLACK_CONNECTOR_LEASE_SECONDS", "60")
            ),
            correlation_preresolution_enabled=correlation_preresolution_enabled,
            correlation_preresolution_model_name=(
                correlation_preresolution_model_name
            ),
            correlation_preresolution_prompt_version=(
                correlation_preresolution_prompt_version
            ),
            correlation_preresolution_worker_id=correlation_preresolution_worker_id,
            correlation_preresolution_poll_interval_seconds=(
                correlation_preresolution_poll_interval_seconds
            ),
            identity_link_mode=identity_link_mode,
            identity_link_model_only=identity_link_model_only,
            identity_link_country_code_fix_enabled=identity_link_country_code_fix_enabled,
            identity_link_ask_enabled=identity_link_ask_enabled,
            identity_link_poll_interval_seconds=identity_link_poll_interval_seconds,
            identity_link_worker_id=identity_link_worker_id,
            identity_link_ask_window=identity_link_ask_window,
            identity_link_ask_template_category=identity_link_ask_template_category,
            lead_first_name_greeting_enabled=lead_first_name_greeting_enabled,
            lead_first_name_inference_enabled=lead_first_name_inference_enabled,
            lead_first_name_model_name=lead_first_name_model_name,
            chatwoot_audio_transcription_enabled=(
                chatwoot_audio_transcription_enabled
            ),
            openrouter_api_key=openrouter_api_key,
            audio_transcription_models=audio_transcription_models,
            audio_transcription_cache_dir=Path(
                os.getenv(
                    "AUDIO_TRANSCRIPTION_CACHE_DIR", "./data/audio-transcriptions"
                )
            ),
            inbound_attachment_without_text_enabled=(
                inbound_attachment_without_text_enabled
            ),
            chatwoot_scoped_inbound_senders_enabled=(
                os.getenv(
                    "CHATWOOT_SCOPED_INBOUND_SENDERS_ENABLED", "false"
                ).lower()
                == "true"
            ),
            operator_correlation_read_enabled=(
                os.getenv("OPERATOR_CORRELATION_READ_ENABLED", "false").lower()
                == "true"
            ),
            operator_correlation_read_token=(
                os.getenv("OPERATOR_CORRELATION_READ_TOKEN", "").strip() or None
            ),
            operator_correlation_tenant_ref=(
                os.getenv("OPERATOR_CORRELATION_TENANT_REF", "").strip() or None
            ),
            operator_correlation_funnel_ref=(
                os.getenv("OPERATOR_CORRELATION_FUNNEL_REF", "").strip() or None
            ),
            operator_correlation_write_enabled=(
                os.getenv("OPERATOR_CORRELATION_WRITE_ENABLED", "false").lower()
                == "true"
            ),
            operator_correlation_write_token=(
                os.getenv("OPERATOR_CORRELATION_WRITE_TOKEN", "").strip() or None
            ),
            operator_correlation_actor_ref=(
                os.getenv("OPERATOR_CORRELATION_ACTOR_REF", "").strip() or None
            ),
            operator_correlation_actor_prefix=(
                os.getenv("OPERATOR_CORRELATION_ACTOR_PREFIX", "").strip() or None
            ),
            automation_expert_read_enabled=(
                os.getenv("AUTOMATION_EXPERT_READ_ENABLED", "false").lower()
                == "true"
            ),
            automation_expert_read_token=(
                os.getenv("AUTOMATION_EXPERT_READ_TOKEN", "").strip() or None
            ),
            automation_expert_change_enabled=(
                os.getenv("AUTOMATION_EXPERT_CHANGE_ENABLED", "false").lower()
                == "true"
            ),
            automation_expert_change_token=(
                os.getenv("AUTOMATION_EXPERT_CHANGE_TOKEN", "").strip() or None
            ),
            automation_expert_change_db_key=(
                os.getenv("AUTOMATION_EXPERT_CHANGE_DB_KEY", "").strip() or None
            ),
            automation_expert_chatwoot_enabled=(
                os.getenv("AUTOMATION_EXPERT_CHATWOOT_ENABLED", "false").lower()
                == "true"
            ),
            flow_approval_enabled=(
                os.getenv("FLOW_APPROVAL_ENABLED", "false").lower() == "true"
            ),
            flow_approval_base_url=(
                os.getenv("FLOW_APPROVAL_BASE_URL", "").strip() or None
            ),
            flow_approval_slack_team_id=(
                os.getenv("FLOW_APPROVAL_SLACK_TEAM_ID", "").strip() or None
            ),
            flow_approval_slack_approvers=(
                os.getenv("FLOW_APPROVAL_SLACK_APPROVERS", "").strip() or None
            ),
            flow_approval_slack_client_id=(
                os.getenv("FLOW_APPROVAL_SLACK_CLIENT_ID", "").strip() or None
            ),
            flow_approval_slack_client_secret=(
                os.getenv("FLOW_APPROVAL_SLACK_CLIENT_SECRET", "").strip() or None
            ),
            flow_approval_session_secret=(
                os.getenv("FLOW_APPROVAL_SESSION_SECRET", "").strip() or None
            ),
            flow_change_approver_db_key=(
                os.getenv("FLOW_CHANGE_APPROVER_DB_KEY", "").strip() or None
            ),
            meta_templates_enabled=(
                os.getenv("META_TEMPLATES_ENABLED", "false").lower() == "true"
            ),
            meta_templates_access_token=(
                os.getenv("META_TEMPLATES_ACCESS_TOKEN", "").strip() or None
            ),
            meta_templates_slack_bot_token=(
                os.getenv("META_TEMPLATES_SLACK_BOT_TOKEN", "").strip() or None
            ),
            meta_waba_id=(os.getenv("META_WABA_ID", "").strip() or None),
            meta_templates_media_enabled=(
                os.getenv(template_media_api.META_TEMPLATES_MEDIA_ENV, "false").strip().lower()
                == "true"
            ),
            meta_app_id=(os.getenv("META_APP_ID", "").strip() or None),
            meta_templates_chat_submit_enabled=(
                os.getenv("META_TEMPLATES_CHAT_SUBMIT_ENABLED", "false").strip().lower()
                == "true"
            ),
            meta_graph_api_version=(
                os.getenv("META_GRAPH_API_VERSION", "").strip() or "v23.0"
            ),
            # Con el flag apagado no se mira: un valor roto no puede frenar el
            # arranque de una funcion que no corre.
            meta_templates_daily_cap=(
                template_request_api.parse_daily_cap(
                    os.getenv("META_TEMPLATES_DAILY_CAP", "")
                )
                if os.getenv("META_TEMPLATES_ENABLED", "false").lower() == "true"
                else template_request_api.DAILY_CAP_DEFAULT
            ),
            flow_engine_enabled=(
                os.getenv("FLOW_ENGINE_ENABLED", "false").lower() == "true"
            ),
            flow_engine_native_intent_enabled=(
                os.getenv("FLOW_ENGINE_NATIVE_INTENT_ENABLED", "false").lower()
                == "true"
            ),
            flow_engine_native_multitouch_enabled=(
                os.getenv("FLOW_ENGINE_NATIVE_MULTITOUCH_ENABLED", "false").lower()
                == "true"
            ),
            flow_engine_purchase_reminder_enabled=(
                os.getenv("FLOW_ENGINE_PURCHASE_REMINDER_ENABLED", "false").strip().lower()
                == "true"
            ),
            flow_engine_native_payment_failure_by_phone_enabled=(
                os.getenv("FLOW_ENGINE_NATIVE_PAYMENT_FAILURE_BY_PHONE_ENABLED", "false")
                .strip()
                .lower()
                == "true"
            ),
            flow_engine_native_personal_coupon_enabled=(
                os.getenv("FLOW_ENGINE_NATIVE_PERSONAL_COUPON_ENABLED", "false")
                .strip()
                .lower()
                == "true"
            ),
            flow_engine_native_person_cap_enabled=(
                os.getenv("FLOW_ENGINE_NATIVE_PERSON_CAP_ENABLED", "false")
                .strip()
                .lower()
                == "true"
            ),
            flow_engine_native_person_cap_max_sends=_parse_positive_int_env(
                "FLOW_ENGINE_NATIVE_PERSON_CAP_MAX_SENDS", 4
            ),
            flow_engine_native_person_cap_window_hours=_parse_positive_int_env(
                "FLOW_ENGINE_NATIVE_PERSON_CAP_WINDOW_HOURS", 120
            ),
            flow_engine_native_payment_slip_enabled=(
                os.getenv("FLOW_ENGINE_NATIVE_PAYMENT_SLIP_ENABLED", "false")
                .strip()
                .lower()
                == "true"
            ),
            flow_literal_variables_enabled=(
                os.getenv("FLOW_LITERAL_VARIABLES_ENABLED", "false").strip().lower()
                == "true"
            ),
            flow_engine_segment_labels_enabled=(
                os.getenv("FLOW_ENGINE_SEGMENT_LABELS_ENABLED", "false").strip().lower()
                == "true"
            ),
            segment_label_inheritance_enabled=(
                os.getenv("SEGMENT_LABEL_INHERITANCE_ENABLED", "false").strip().lower()
                == "true"
            ),
            campaign_inbound_entry_enabled=(
                os.getenv("CAMPAIGN_INBOUND_ENTRY_ENABLED", "false").strip().lower()
                == "true"
            ),
            keyword_rules_enabled=(
                os.getenv(keyword_rules.FLAG, "false").strip().lower() == "true"
            ),
            keyword_flow_trigger_enabled=(
                os.getenv(keyword_flow_trigger.FLAG, "false").strip().lower() == "true"
            ),
            flow_engine_campaign_entry_enabled=(
                os.getenv("FLOW_ENGINE_CAMPAIGN_ENTRY_ENABLED", "false").strip().lower()
                == "true"
            ),
        )


def _is_conversation_label_change(
    payload: dict[str, object], *, inbox_id: int | None
) -> bool:
    """True para un ``conversation_updated`` del inbox configurado que cambia etiquetas.

    Chatwoot (v4.13.0, ``WebhookListener#conversation_updated``) manda el
    ``webhook_data`` de la conversacion (``id``, ``inbox_id``, ``labels``,
    ``meta``...) mas ``changed_attributes``: una lista de
    ``{atributo: {previous_value, current_value}}``, y ``label_list`` es uno de
    los atributos que disparan el evento. Los webhooks de las cuentas 1, 2 y 3
    suscriben ``message_created`` y ``conversation_updated`` (E-539, 13/11).
    Con ``CHATWOOT_LABEL_REMOVAL_RESUME_ENABLED`` el que saca
    ``automation_paused`` se procesa (``classify_chatwoot_label_removal``);
    el resto de los cambios de etiqueta, y todos con el flag apagado, solo se
    capturan en ``CAPTURE_DIR``.
    """
    if inbox_id is None or payload.get("event") != "conversation_updated":
        return False
    observed_inbox = payload.get("inbox_id")
    if (
        not isinstance(observed_inbox, int)
        or isinstance(observed_inbox, bool)
        or observed_inbox != inbox_id
    ):
        return False
    changes = payload.get("changed_attributes")
    if not isinstance(changes, list):
        return False
    return any(
        isinstance(change, dict) and "label_list" in change for change in changes
    )


def _capture_payload(
    *, capture_dir: Path, delivery_id: str, payload: dict[str, object]
) -> bool:
    capture_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    directory_fd = os.open(
        capture_dir,
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
    )
    os.fchmod(directory_fd, 0o700)
    digest = hashlib.sha256(delivery_id.encode("utf-8")).hexdigest()
    capture_path = capture_dir / f"{digest}.json"
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    temporary_fd, temporary_name = tempfile.mkstemp(
        prefix=f".{digest}.", suffix=".tmp", dir=capture_dir
    )
    try:
        os.fchmod(temporary_fd, 0o600)
        handle = os.fdopen(temporary_fd, "w", encoding="utf-8")
        temporary_fd = -1
        with handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary_name, capture_path)
        except FileExistsError:
            return False
        os.fsync(directory_fd)
        return True
    finally:
        if temporary_fd >= 0:
            os.close(temporary_fd)
        os.close(directory_fd)
        os.unlink(temporary_name)


def _whatsapp_digits(sender_jid: object) -> str | None:
    """El wa_id de un JID de WhatsApp, o None si no es un movil."""
    if not isinstance(sender_jid, str) or not sender_jid.endswith("@s.whatsapp.net"):
        return None
    digits = sender_jid.removesuffix("@s.whatsapp.net")
    return digits if digits.isdigit() else None


def recent_payment_failure_context(failure: RecentPaymentFailure) -> dict[str, object]:
    """Lo que recibe el agente del ultimo pago rechazado (SOUL comun, «Entrada»).

    Las claves sin valor no van: el agente lee la ausencia como «no se sabe».
    """
    failed_at = failure.failed_at.astimezone(UTC).replace(microsecond=0)
    context: dict[str, object] = {
        "failed_at": failed_at.isoformat().replace("+00:00", "Z"),
        "payment_method": failure.payment_type,
        "installments": failure.installments_number,
        "refusal_reason": failure.refusal_reason,
        "checkout_country": failure.checkout_country_iso,
    }
    return {key: value for key, value in context.items() if value is not None}


# Cuantas cosas de lo que hizo la persona recibe el agente: el mismo tope que
# pone la lectura de cada funnel (get_portable_person_activity_v1).
PERSON_ACTIVITY_CONTEXT_LIMIT = 20


def person_activity_context(
    activities: tuple[PersonActivity, ...], *, product: str
) -> list[dict[str, str]]:
    """Lo que hizo la persona, para la entrada del agente (SOUL comun, «Entrada»).

    El funnel es el producto: cada cosa lleva la clave del producto del funnel
    que se leyo. En orden, de la mas vieja a la mas nueva.
    """
    return products_activity_context((product, item) for item in activities)


def products_activity_context(
    items: Iterable[tuple[str, PersonActivity]],
) -> list[dict[str, str]]:
    """Lo que hizo la persona en el funnel de cada producto, todo junto (2c-3b).

    Cada cosa con la clave del producto de su funnel, de la mas vieja a la mas
    nueva, y solo las 20 mas nuevas: con varios productos, la suma de las
    lecturas puede pasar el tope de una.
    """
    ordered = sorted(items, key=lambda pair: pair[1].occurred_at)
    return [
        {
            "activity": item.activity,
            "product": product,
            "at": item.occurred_at.astimezone(UTC)
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z"),
        }
        for product, item in ordered[-PERSON_ACTIVITY_CONTEXT_LIMIT:]
    ]


def agent_products_context(settings: "Settings") -> list[dict[str, str]]:
    """Los productos de la aliada, para la entrada del agente (2b).

    La clave de [[productos]] del manifiesto y el nombre con el que el producto
    aparece en el conocimiento («# Producto: ...»). Vacio sin productos
    declarados: la entrada es la de siempre.

    E-563 (MP-05): con un conocimiento de una sola capa, el principal va con el
    nombre de su oferta; un producto sin seccion, con el ``product_name`` de su
    Hotmart. Sin esto la lista quedaba vacia y, con dos productos, el agente no
    tenia la clave para pedir ningun link (``link_without_product``).
    """
    manifest = settings.instance_manifest
    knowledge = settings.commercial_knowledge
    if manifest is None or not manifest.products or knowledge is None:
        return []
    names = knowledge_product_names(manifest, knowledge)
    return [
        {"key": product.key, "name": names[product.key]}
        for product in manifest.products
        if product.key in names
    ]


def _shadow_context(payload: dict[str, object]) -> dict[str, object] | None:
    conversation = payload.get("conversation")
    content = payload.get("content")
    if not isinstance(conversation, dict):
        return None
    conversation_id = conversation.get("id")
    if (
        not isinstance(conversation_id, int)
        or isinstance(conversation_id, bool)
        or conversation_id <= 0
    ):
        return None
    if not isinstance(content, str) or not content.strip():
        return None
    return {
        "conversation_ref": str(conversation_id),
        "human_handoff_confirmed": False,
        "known_fields": {
            "person_name": None,
            "location": None,
            "role": None,
            "company_name": None,
            "company_size": None,
            "business_model": None,
            "company_operational": None,
            "can_invest_in_education": None,
        },
        "messages": [
            {
                "actor": "prospect",
                "text": content.strip(),
            }
        ],
    }


async def _attachment_without_text_turn(
    *,
    payload: dict[str, object],
    control_client: object,
    batch_message_ids: tuple[int, ...],
) -> tuple[str | None, dict[str, object]]:
    """E-315: what to do with an inbound attachment that carries no text.

    Returns ``(handoff_reason, payload)``. The first attachment in a row gets
    the system text as its content and goes to the agent; the second one in a
    row (no text from the person in between) returns
    ``attachment_without_text_repeated`` and goes to a person. A message that
    is not an attachment without text comes back untouched, and the caller
    keeps ignoring it.
    """
    note = attachment_without_text_note(payload)
    if note is None:
        return None, payload
    conversation = payload.get("conversation")
    conversation_id = (
        conversation.get("id") if isinstance(conversation, dict) else None
    )
    repeated = False
    if (
        control_client is not None
        and isinstance(conversation_id, int)
        and not isinstance(conversation_id, bool)
    ):
        try:
            history = await control_client.get_conversation_messages(  # type: ignore[attr-defined]
                conversation_id=conversation_id,
                limit=max(200, len(set(batch_message_ids)) + 19),
                required_message_ids=batch_message_ids,
            )
        except ChatwootHistoryScanLimitError as exc:
            raise RuntimeError("chatwoot_history_scan_limit_exceeded") from exc
        except (httpx.HTTPError, ChatwootProtocolError) as exc:
            raise RetryableChatwootWorkError(
                "chatwoot_attachment_history_unavailable"
            ) from exc
        message_id = payload.get("id")
        repeated = is_repeated_attachment_without_text(
            history,
            batch_message_ids=batch_message_ids
            or ((message_id,) if isinstance(message_id, int) else ()),
        )
    logger.info(
        "chatwoot_inbound_attachment_without_text message=%s kinds=%s repeated=%s",
        payload.get("id"),
        ",".join(attachment_without_text_kinds(payload) or ()),
        "true" if repeated else "false",
    )
    if repeated:
        return ATTACHMENT_WITHOUT_TEXT_REPEATED_REASON, payload
    return None, {**payload, "content": note}


def _normalize_chatwoot_history(
    messages: list[dict[str, object]],
    *,
    agent_bot_id: int,
    include_team_messages: bool = False,
) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for message in messages:
        if message.get("private") is not False:
            continue
        content = message.get("content")
        sender = message.get("sender")
        if not isinstance(content, str) or not content.strip():
            continue
        if not isinstance(sender, dict):
            continue

        actor: str | None = None
        if message.get("message_type") == 0 and sender.get("type") == "contact":
            actor = "prospect"
        elif (
            message.get("message_type") == 1
            and sender.get("type") == "agent_bot"
            and sender.get("id") == agent_bot_id
        ):
            actor = "assistant"
        elif (
            include_team_messages
            and message.get("message_type") in (1, 3)
            and sender.get("type") == "user"
        ):
            # Lo que escribio una persona del equipo. Va con actor propio: si
            # entrara como "assistant", el agente sostendria como propias las
            # promesas de un humano.
            actor = "human_agent"
        if actor is not None:
            normalized_message = {"actor": actor, "text": content.strip()}
            if actor == "prospect" and content == CHATWOOT_CONVERSATION_RESET_COMMAND:
                normalized_message["_conversation_reset"] = "true"
            message_id = message.get("id")
            if isinstance(message_id, int) and not isinstance(message_id, bool):
                normalized_message["_message_ref"] = str(message_id)
            created_at = message.get("created_at")
            if (
                isinstance(created_at, int)
                and not isinstance(created_at, bool)
                and created_at > 0
            ):
                normalized_message["_created_at"] = str(created_at)
            normalized.append(normalized_message)
    return normalized


class LabelRemovalResumeTransientError(RuntimeError):
    """E-571: la reanudacion por etiqueta sacada no pudo leer o escribir.

    No es ``RetryableChatwootWorkError`` a proposito: el worker la reintenta
    con el tope de 8 intentos, no sin limite.
    """


async def _resume_paused_conversation(
    *,
    control_client: ChatwootClient,
    supabase: object,
    settings: "Settings",
    conversation_id: int,
    message_id: int | None = None,
    expected_jid: str | None = None,
    durable_pause_recorded: bool = False,
    command_key: str | None = None,
    label_removal_only: bool = False,
) -> bool:
    """Levanta la pausa de una conversacion que el equipo dejo de atender.

    Devuelve True solo cuando la conversacion quedo efectivamente admisible en
    las dos capas: la durable de Supabase (``human_takeover``) y la etiqueta de
    Chatwoot, que es la que gobierna el envio. Cualquier duda devuelve False y
    la conversacion se queda con las personas.

    ``expected_jid`` es el JID del remitente que trajo el webhook (el
    ``contact_inbox.source_id`` canonizado), y es la identidad contra la que el
    cliente verifica la conversacion. Sin el, el cliente compara contra
    ``ALLOWED_WHATSAPP_JID``, que en produccion es el numero de prueba: como el
    show de la API no trae ``contact_inbox`` ni ``meta.sender.identifier``, la
    verificacion cae al telefono y falla para todo lead real con
    ``conversation_identity_mismatch``. Asi estuvo desde el 23/09 hasta el
    25/09/2026: cero filas en ``conversation_resume_events`` mientras la
    conversacion 177 respondia a la plantilla de reactivacion y nadie la
    atendia (fixture
    ``chatwoot_paused_lead_reply_inbox_9_conv_177_20260925.json``).

    ``durable_pause_recorded`` dice si la capa durable sigue pausada (la
    admision devolvio ``blocked``). La etiqueta la saca el sistema al reanudar
    y nunca sola: si no esta pero la pausa durable sigue, una persona la saco
    a mano desde Chatwoot para que el agente vuelva a contestar, y esa
    decision se respeta sin medir el silencio del equipo y sin ejecutar el
    macro. Sin esto, la conversacion quedaba pausada en Supabase para siempre:
    hasta E-571 el bridge solo procesaba ``message_created``, asi que el
    cambio de etiqueta no le llegaba (2026-09-25 18:18 UTC, conversacion 173,
    fixture
    ``chatwoot_paused_lead_label_removed_by_human_inbox_9_conv_173_20260925.json``).

    ``label_removal_only`` es el camino del ``conversation_updated`` que saca
    la etiqueta (E-571): solo reanuda si la etiqueta sigue afuera al leer la
    conversacion, y nunca cae al camino del silencio del equipo (ese lo
    dispara solo un mensaje de la persona). Su ``command_key`` sale de la
    entrega de Chatwoot, porque no hay mensaje que la ancle. En ese modo una
    falla de red con Chatwoot o una falla de Supabase no se traga: levanta
    ``LabelRemovalResumeTransientError`` para que el worker reintente la
    entrega (acotado); la clave por entrega hace seguro el reintento.
    """
    if settings.chatwoot_inbox_id is None:
        return False
    if command_key is None:
        if message_id is None:
            return False
        command_key = f"resume:{conversation_id}:{message_id}"
    try:
        snapshot = await control_client.get_canonical_conversation_snapshot(
            conversation_id=conversation_id,
            expected_inbox_id=settings.chatwoot_inbox_id,
            anchor_message_id=None,
            expected_jid=expected_jid,
        )
    except httpx.HTTPError as exc:
        if label_removal_only:
            raise LabelRemovalResumeTransientError(
                "chatwoot_label_removal_resume_snapshot_failed"
            ) from exc
        return False
    except ChatwootProtocolError:
        return False
    if snapshot.status != "open" or not snapshot.can_reply:
        return False
    if snapshot.human_assignee_present:
        return False
    if "automation_opted_out" in snapshot.labels:
        return False
    label_removed_by_person = "automation_paused" not in snapshot.labels
    if label_removal_only and not label_removed_by_person:
        # La etiqueta volvio (o nunca salio): no hay decision de una persona
        # que respetar, y el silencio del equipo no se mide desde aca.
        return False
    if label_removed_by_person and not durable_pause_recorded:
        # Sin etiqueta y sin pausa durable no hay nada que levantar.
        return False
    quiet_seconds: int | None = None
    if label_removed_by_person:
        # La etiqueta la saca el sistema al reanudar, nunca sola. Si no esta y
        # la capa durable sigue pausada, una persona la saco a mano desde
        # Chatwoot para que el agente vuelva a contestar: se respeta sin
        # medir el silencio del equipo. `operator_request` es el motivo que
        # la RPC admite para una decision humana.
        reason_code = "operator_request"
    else:
        try:
            messages = await control_client.get_conversation_messages(
                conversation_id=conversation_id,
                limit=100,
            )
            quiet_seconds = seconds_since_last_team_message(
                messages, now_epoch=int(time.time())
            )
        except (
            TeamMessageTimestampError,
            ChatwootProtocolError,
            httpx.HTTPError,
        ):
            return False
        if purchase_pause_note_present(messages):
            # E-100: la persona compro y la conversacion es del equipo. El
            # silencio del equipo no la devuelve al agente; la devuelve una
            # persona sacando la etiqueta a mano.
            logger.info(
                "conversation_resume_skipped reason=purchase_pause conversation=%s",
                conversation_id,
            )
            return False
        if (
            quiet_seconds is not None
            and quiet_seconds < settings.conversation_resume_quiet_seconds
        ):
            logger.info(
                "conversation_resume_skipped reason=team_recently_active quiet=%s",
                quiet_seconds,
            )
            return False
        reason_code = "inbound_after_quiet_period"
    try:
        if label_removal_only:
            # E-577 (parte 1 de E-539 y D-2 del PR #468): la decision de la
            # persona se VIO (el conversation_updated que saca la etiqueta),
            # asi que va por la RPC que la respeta aun con una derivacion
            # 'projected' sin atender (la marca atendida) y que devuelve
            # 'not_paused' sin escribir si la conversacion no estaba pausada.
            # El camino del mensaje entrante no la usa: ahi la decision se
            # deduce por la ausencia de la etiqueta, y una etiqueta que nunca
            # se llego a poner se ve igual (conversacion 186).
            result = await supabase.resume_paused_conversation_by_operator(
                external_conversation_id=conversation_id,
                command_key=command_key,
                max_resumes=settings.conversation_resume_max,
            )
        else:
            result = await supabase.resume_paused_conversation(
                external_conversation_id=conversation_id,
                command_key=command_key,
                reason_code=reason_code,
                quiet_seconds=quiet_seconds,
                max_resumes=settings.conversation_resume_max,
            )
    except SupabaseError as exc:
        if label_removal_only:
            raise LabelRemovalResumeTransientError(
                "chatwoot_label_removal_resume_rpc_failed"
            ) from exc
        return False
    if not result.resumed:
        if label_removal_only and result.outcome != "not_paused":
            # Una persona saco la etiqueta y el setter sigue pausado (tope,
            # contacto, el proyector trabajando): que quede a la vista.
            # 'not_paused' es el eco de la remocion que hace el propio bridge
            # al reanudar, y va a info.
            logger.warning(
                "chatwoot_label_removal_not_resumed conversation=%s outcome=%s",
                conversation_id,
                result.outcome,
            )
        logger.info("conversation_resume_skipped outcome=%s", result.outcome)
        return False
    if not label_removed_by_person:
        try:
            await control_client.clear_conversation_label(
                conversation_id=conversation_id,
                label="automation_paused",
                expected_inbox_id=(
                    settings.chatwoot_inbox_id
                    if expected_jid is not None
                    else None
                ),
                expected_jid=expected_jid,
            )
        except (ChatwootProtocolError, httpx.HTTPError):
            # La capa durable ya quedo admisible, pero sin sacar la etiqueta
            # el envio se bloquea igual: no se reintenta la admision.
            logger.warning(
                "conversation_resume_label_not_cleared conversation=%s",
                conversation_id,
            )
            return False
    logger.info(
        "conversation_resumed conversation=%s outcome=%s reason=%s quiet_seconds=%s",
        conversation_id,
        result.outcome,
        reason_code,
        quiet_seconds,
    )
    return True


def _is_conversation_reset_message(payload: dict[str, object]) -> bool:
    return payload.get("content") == CHATWOOT_CONVERSATION_RESET_COMMAND


def _history_after_latest_reset(
    messages: list[dict[str, str]],
) -> list[dict[str, str]]:
    reset_index = next(
        (
            index
            for index in range(len(messages) - 1, -1, -1)
            if messages[index].get("actor") == "prospect"
            and messages[index].get("_conversation_reset") == "true"
        ),
        None,
    )
    if reset_index is None:
        return messages
    reset_history = messages[reset_index + 1 :]
    if (
        reset_history
        and reset_history[0].get("actor") == "assistant"
        and reset_history[0].get("text")
        == CHATWOOT_CONVERSATION_RESET_CONFIRMATION
    ):
        return reset_history[1:]
    return reset_history


def _sent_at(message: dict[str, str]) -> dict[str, str]:
    """Fecha de envio del mensaje, para que el agente sepa cuando paso cada cosa.

    Sin esto el historial le llega como un bloque sin tiempo y un pedido de
    hace tres dias pesa igual que el "Hola" de recien (conversacion 173,
    2026-09-24 al 26: tres derivaciones seguidas por un mensaje viejo). El
    `created_at` ya viene de Chatwoot en `_created_at`; solo se deja pasar.
    """
    raw = message.get("_created_at")
    if raw is None:
        return {}
    stamp = datetime.fromtimestamp(int(raw), tz=UTC)
    return {"sent_at": stamp.strftime("%Y-%m-%dT%H:%M:%SZ")}


# Que flujo declarado del manifiesto habilita cada flag del runtime. Un flag
# prendido con su flujo en false no arranca: el manifiesto de la instancia es el
# techo de lo que el runtime puede hacer (docs/referencia-manifiesto.md).
_FLAG_REQUIRED_FLOW = MappingProxyType({
    "automated_replies_enabled": "inbound",
    "chatwoot_cut_b_agent_enabled": "inbound",
    "payment_link_enabled": "inbound",
    "portable_hotmart_recovery_enabled": "carrito",
    "portable_hotmart_payment_failure_enabled": "pago_fallido",
    "portable_hotmart_payment_slip_enabled": "ficha",
    "portable_precheckout_first_contact_enabled": "precheckout",
    "conversation_reactivation_enabled": "reactivacion",
    "chatwoot_post_inbound_discount_planning_enabled": "descuento",
    # El seguimiento con cupon comparte el lugar del flujo viejo de descuento
    # posterior a la respuesta (nacio con el binding v1 y no corre junto al
    # agente de Corte B): su plantilla es la de [plantillas].descuento
    # (_validate_conversation_followup). validate no distingue cual de los dos
    # usa el flujo (docs/decisions/0023-el-cupon-con-manifiesto-reusa-descuento.md).
    "conversation_followup_enabled": "descuento",
})
_OUTBOUND_FLOWS = (
    "precheckout", "carrito", "pago_fallido", "reactivacion", "descuento", "ficha",
)


# Los rechazos del adaptador de GHL que dependen del producto con que se
# tradujo: con otro producto, la misma URL puede ser de una landing suya.
_GHL_LANDING_REJECTIONS = frozenset({"landing_unknown", "landing_ambiguous"})


def _reactivation_stops_on_lead_decline(settings: Settings) -> bool:
    """E-486 (item 5): con manifiesto (ATT1, Maribel) un no claro del lead
    corta la reactivacion; sin manifiesto (Johanna) queda como hoy."""

    return settings.instance_manifest is not None


def _validate_instance_manifest_gates(settings: Settings) -> None:
    manifest = settings.instance_manifest
    assert manifest is not None
    if settings.hermes_model_name != manifest.agent_model_name:
        raise ValueError(
            "HERMES_MODEL_NAME must match the instance manifest agent model"
        )
    knowledge = settings.commercial_knowledge
    if knowledge is not None and knowledge.ally_ref != manifest.ally_ref:
        raise ValueError("commercial knowledge belongs to another ally")
    if knowledge is not None:
        # [[productos]] y las secciones del conocimiento se atan por la clave: con
        # productos en el manifiesto, el conocimiento separa los mismos.
        products_error = manifest.knowledge_products_error(
            tuple(product.key for product in knowledge.products)
        )
        if products_error is not None:
            raise ValueError(f"instance products: {products_error}")
        # E-563: un producto sin seccion arranca; el agente sabe de el solo lo que
        # le diga una campana vigente que lo nombre.
        without_knowledge = manifest.products_without_knowledge(
            tuple(product.key for product in knowledge.products)
        )
        if without_knowledge:
            logger.warning(
                "instance_products_without_knowledge products=%s",
                ",".join(without_knowledge),
            )
    blocked = sorted(
        f"{flag}->{flow}"
        for flag, flow in _FLAG_REQUIRED_FLOW.items()
        if getattr(settings, flag) is True and not manifest.flow_enabled(flow)
        # E-528 (C4, D-P25-6): flujos.ficha es la ficha del legado; sin el
        # legado, la ficha es solo nativa y el manifiesto puede no tenerla.
        and not (
            flag == "portable_hotmart_payment_slip_enabled"
            and not settings.portable_hotmart_payment_slip_legacy_enabled
        )
    )
    if settings.lead_precheckout_enabled and "intencion" not in manifest.events:
        blocked.append("lead_precheckout_enabled->intencion")
    if settings.ghl_precheckout_adapter_enabled:
        # Lo que el adaptador produce es el evento intencion, y solo traduce
        # los formularios que la instancia lista (docs/contracts/
        # ghl-precheckout-adapter-v1.md).
        if "intencion" not in manifest.events:
            blocked.append("ghl_precheckout_adapter_enabled->intencion")
        if not manifest.ghl_form_ids:
            blocked.append("ghl_precheckout_adapter_enabled->adaptadores.ghl")
    if settings.own_forms_enabled:
        # Lo que el formulario produce es el evento intencion, y solo existen
        # los formularios que la instancia declara (own-forms-v1).
        if "intencion" not in manifest.events:
            blocked.append("own_forms_enabled->intencion")
        if not manifest.own_forms:
            blocked.append("own_forms_enabled->formularios_propios")
        if not settings.own_forms_public_base_url:
            blocked.append("own_forms_enabled->OWN_FORMS_PUBLIC_BASE_URL")
    if settings.meta_final_effect_enabled and not any(
        manifest.flow_enabled(flow) for flow in _OUTBOUND_FLOWS
    ):
        blocked.append("meta_final_effect_enabled->outbound")
    if blocked:
        raise ValueError(
            "runtime flags exceed the instance manifest flows: " + ", ".join(blocked)
        )
    if manifest.ghl_form_ids and manifest.ghl_risk_acceptance is None:
        # El token del adaptador es la unica barrera y lo lee cualquier usuario de
        # la subcuenta de GHL, y una intencion que entro por el adaptador no se
        # distingue en la base de la de una landing. Los dos flujos que usan la
        # intencion como permiso de contacto (el primer contacto del formulario y
        # el pago fallido, que concede el permiso en cualquier audience_mode) no
        # arrancan hasta que alguien acepte ese riesgo por escrito en el
        # manifiesto, o exista una verificacion fuera de banda de cada envio
        # (docs/contracts/ghl-precheckout-adapter-v1.md, Riesgos). Cuelga de la
        # seccion y no del flag: apagar GHL_PRECHECKOUT_ADAPTER_ENABLED no saca
        # de la base las intenciones que el adaptador ya admitio.
        # La ficha usa la intencion como permiso igual que el pago fallido
        # del que se deriva su planificador.
        gated = [
            flow for flow in INTENT_PERMISSION_FLOWS if manifest.flow_enabled(flow)
        ]
        if gated:
            raise ValueError(
                "[adaptadores.ghl] cannot run with flujos."
                + ", flujos.".join(gated)
                + " on without the written risk acceptance: the adapter token is "
                "the only barrier and an adapter intent is not told apart from a "
                "landing one. It needs an out-of-band check of each submission or "
                "riesgo_aceptado_por, riesgo_aceptado_el and riesgo_contrato in "
                "[adaptadores.ghl]"
            )
    if settings.automated_replies_enabled and knowledge is None:
        raise ValueError(
            "automated replies with an instance manifest require "
            "COMMERCIAL_KNOWLEDGE_ENABLED"
        )


def _manifest_template_parameters(
    settings: Settings,
) -> tuple[
    tuple[str, ...] | None, tuple[str, ...] | None, tuple[str, ...] | None
]:
    """The body variables of the carrito, pago_fallido and precheckout templates.

    Only for a flow the manifest declares on: its ``[plantillas]`` entry is the
    template that flow sends, so ``WABA_*_TEMPLATE_NAME`` and
    ``WABA_TEMPLATE_LANGUAGE`` must name the same template or the bridge does
    not start. All share the one ``WABA_TEMPLATE_LANGUAGE``, so two flows
    with templates in different languages cannot start either. A flow that is
    off keeps ``None``, the behavior of today.
    """
    manifest = settings.instance_manifest
    if manifest is None:
        return None, None, None
    slots = (
        ("carrito", settings.waba_first_touch_template_name, "WABA_FIRST_TOUCH_TEMPLATE_NAME"),
        (
            "pago_fallido",
            settings.waba_payment_failure_template_name,
            "WABA_PAYMENT_FAILURE_TEMPLATE_NAME",
        ),
        (
            "precheckout",
            settings.waba_precheckout_template_name,
            "WABA_PRECHECKOUT_TEMPLATE_NAME",
        ),
    )
    parameters: dict[str, tuple[str, ...] | None] = {
        "carrito": None,
        "pago_fallido": None,
        "precheckout": None,
    }
    for slot, configured_name, variable in slots:
        if not manifest.flows[slot]:
            continue
        template = manifest.templates[slot]
        if not configured_name:
            # Sin plantilla propia el pago fallido sale con la del carrito; el
            # arranque ya exige la variable cuando el flag del flujo esta
            # prendido. El primer contacto del formulario no tiene ese
            # prestamo: sin su plantilla no sale nada.
            continue
        if configured_name != template.name:
            raise ValueError(
                f"{variable} must match plantillas.{slot}.nombre of the instance manifest"
            )
        if settings.waba_template_language != template.language:
            raise ValueError(
                f"WABA_TEMPLATE_LANGUAGE must match plantillas.{slot}.idioma "
                "of the instance manifest"
            )
        parameters[slot] = template.parameters
    return parameters["carrito"], parameters["pago_fallido"], parameters["precheckout"]


def _validate_precheckout_first_contact(settings: Settings) -> None:
    """Startup gates of the portable first contact after the landing form.

    The flag makes the form admission also plan a first contact, and the
    dispatcher send it. It only starts when everything that flow needs to go
    out, and everything that has to be able to stop it, is on:

    * an instance manifest (through it, ``flujos.precheckout``, the
      ``intencion`` event and ``[plantillas.precheckout]``) and an entry that
      admits the form;
    * the pilot boundary, the dispatcher and the direct mode (the approved
      template without Hermes), with the scope of this flow, which is another
      one than the recovery scope: a published scope has a single source;
    * its own approved template: there is no fallback to the cart one;
    * what stops it: the purchase from Hotmart (the stop flag and the hottok
      its webhook needs) and the scoped inbound, which carries the durable
      opt-out and the handoff.
    """
    if not settings.portable_precheckout_first_contact_enabled:
        return
    flag = "PORTABLE_PRECHECKOUT_FIRST_CONTACT_ENABLED"
    if settings.instance_manifest is None:
        raise ValueError(f"{flag} requires an instance manifest")
    if not (
        settings.lead_precheckout_enabled or settings.ghl_precheckout_adapter_enabled
    ):
        raise ValueError(
            f"{flag} requires LEAD_PRECHECKOUT_ENABLED or "
            "GHL_PRECHECKOUT_ADAPTER_ENABLED"
        )
    if not settings.pilot_boundary_enabled:
        raise ValueError(f"{flag} requires LANCEMOS_PILOT_BOUNDARY_ENABLED")
    if not settings.dispatcher_enabled:
        raise ValueError(f"{flag} requires DURABLE_DISPATCHER_ENABLED")
    if not settings.dispatcher_approved_template_direct_enabled:
        raise ValueError(
            f"{flag} requires DURABLE_APPROVED_TEMPLATE_DIRECT_ENABLED"
        )
    if not settings.pilot_precheckout_scope_key:
        raise ValueError(f"LANCEMOS_PILOT_PRECHECKOUT_SCOPE_KEY is required for {flag}")
    if (
        settings.pilot_precheckout_scope_version is None
        or settings.pilot_precheckout_scope_version < 1
    ):
        raise ValueError("LANCEMOS_PILOT_PRECHECKOUT_SCOPE_VERSION must be positive")
    if settings.pilot_precheckout_scope_key == settings.pilot_scope_key:
        raise ValueError(
            "LANCEMOS_PILOT_PRECHECKOUT_SCOPE_KEY must differ from "
            "LANCEMOS_PILOT_SCOPE_KEY"
        )
    if not settings.waba_precheckout_template_name:
        raise ValueError(f"WABA_PRECHECKOUT_TEMPLATE_NAME is required for {flag}")
    if not settings.portable_hotmart_purchase_stop_enabled:
        raise ValueError(f"{flag} requires PORTABLE_HOTMART_PURCHASE_STOP_ENABLED")
    if settings.hotmart_hottok is None:
        # Sin el hottok el webhook de Hotmart responde 503 y ninguna compra
        # llega a frenar el primer contacto.
        raise ValueError(f"{flag} requires HOTMART_HOTTOK")
    if not settings.chatwoot_scoped_inbound_senders_enabled:
        raise ValueError(
            f"{flag} requires CHATWOOT_SCOPED_INBOUND_SENDERS_ENABLED"
        )


def _validate_hotmart_capture(settings: Settings) -> None:
    """El modo «solo guardar» (E-057): solo con manifiesto y freno por compra.

    Las admisiones que usa son las portables, que piden el binding del
    manifiesto. Sin el freno por compra no hay hottok portable, y sin el hottok
    el webhook contesta 503 antes de guardar nada.
    """
    if not settings.portable_hotmart_capture_enabled:
        return
    flag = "PORTABLE_HOTMART_CAPTURE_ENABLED"
    if settings.commercial_ally_manifest_path is None:
        raise ValueError(f"{flag} requires an instance manifest")
    if not settings.portable_hotmart_purchase_stop_enabled:
        raise ValueError(f"{flag} requires PORTABLE_HOTMART_PURCHASE_STOP_ENABLED")
    if settings.hotmart_hottok is None:
        raise ValueError(f"{flag} requires HOTMART_HOTTOK")


def _hotmart_capture_applies(settings: Settings, event_type: str | None) -> bool:
    """Si este evento va por el modo «solo guardar» y no por su flujo.

    Con el flag de su flujo prendido, manda el flujo: capturar no le saca
    eventos al worker.
    """
    if not settings.portable_hotmart_capture_enabled:
        return False
    if event_type == EVENT_CART_ABANDONMENT:
        return not settings.portable_hotmart_recovery_enabled
    if event_type == EVENT_PURCHASE_CANCELED:
        return not settings.portable_hotmart_payment_failure_enabled
    return False


FLOW_ENGINE_REQUIRED_FLAGS = (
    ("pilot_boundary_enabled", "LANCEMOS_PILOT_BOUNDARY_ENABLED"),
    ("worker_enabled", "RESOLUTION_WORKER_ENABLED"),
    ("dispatcher_enabled", "DURABLE_DISPATCHER_ENABLED"),
    (
        "dispatcher_approved_template_direct_enabled",
        "DURABLE_APPROVED_TEMPLATE_DIRECT_ENABLED",
    ),
)
# Lo que necesita una ruta del carrito del legado en ``motor`` (E-165): A1 con cupon y A2/Z.
# Ya no frena el arranque del motor: una instancia con el carrito de un toque (Maribel) prende
# el motor por sus flujos nativos sin cambiar su carrito. Sin ellos, el carrito de una ruta en
# ``motor`` va forzado al legado (``FlowEngineRuntime.cart_touches_enabled``).
FLOW_ENGINE_CART_ROUTE_FLAGS = (
    ("recovery_discount_first_touch_enabled", "RECOVERY_DISCOUNT_FIRST_TOUCH_ENABLED"),
    ("recovery_cart_followups_enabled", "RECOVERY_CART_FOLLOWUPS_ENABLED"),
)


def flow_engine_cart_touches_enabled(settings: Settings) -> bool:
    """Si el bridge corre A1 con cupon y A2/Z: lo que pide una ruta del carrito en ``motor``."""
    return all(
        getattr(settings, field_name) is True
        for field_name, _ in FLOW_ENGINE_CART_ROUTE_FLAGS
    )


def _served_keyword_rule_keys(
    live: keyword_rules.KeywordRules | None,
) -> Callable[[], frozenset[str]] | None:
    """Z2 3.9: las claves de las reglas que el bridge sirve ahora, o None sin KEYWORD_RULES_ENABLED."""
    if live is None:
        return None
    return lambda: frozenset(rule.key for rule in live.rules)


def instance_runtime_from(
    settings: Settings, *, native_silence_sweeper: bool
) -> InstanceRuntime | None:
    """Lo que este bridge ejecuta de verdad (E-353), para que el AE no publique sin efecto."""
    if settings.instance_manifest is None:
        return None
    return NativeRuntime(
        engine_enabled=settings.flow_engine_enabled,
        native_intent_enabled=settings.flow_engine_native_intent_enabled,
        native_silence_sweeper=native_silence_sweeper,
        cart_touches=flow_engine_cart_touches_enabled(settings),
        main_product=settings.instance_manifest.funnel_ref,
        native_multitouch=settings.flow_engine_native_multitouch_enabled,
        native_purchase_reminder=settings.flow_engine_purchase_reminder_enabled,
        native_personal_coupon=settings.flow_engine_native_personal_coupon_enabled,
        native_payment_slip=settings.flow_engine_native_payment_slip_enabled,
        # Z2 3.9: el flujo de una regla de palabra clave, con los tres flags.
        native_keyword=(
            settings.keyword_flow_trigger_enabled
            and settings.keyword_rules_enabled
            and settings.flow_engine_enabled
        ),
        # 4.3 (D-43.10): la confirmacion de un registro, solo con los cuatro flags del registro.
        native_registration=not _own_forms_registration_missing(settings),
        # T6: el recordatorio antes del evento, con su flag, los del registro y los toques siguientes.
        native_registration_reminder=(
            settings.own_forms_registration_reminder_enabled
            and not _own_forms_registration_reminder_missing(settings)
        ),
    )


def _validate_flow_engine(settings: Settings) -> None:
    """Startup gates of the flow engine bridge (flow-engine-v1, section 8).

    The bridge needs the instance manifest (the instance mark of every read),
    the pilot boundary (the legacy scope of the admission), the resolution
    worker (the batch that admits the cart and the purchase) and the dispatcher
    in direct template mode (without it the step does not use the template of
    the pinned version). Off, nothing is read.

    Since E-165, A1 with its coupon and A2/Z (``FLOW_ENGINE_CART_ROUTE_FLAGS``)
    no longer stop the start: they are what a legacy cart route in ``motor``
    needs (without them an engine A2 would close as unsupported), not what the
    native flows need. A bridge without them sends the cart of a route in
    ``motor`` to the legacy (``p_force_legacy``) and ``/ready`` says
    ``flow_engine_cart_touches: disabled``.
    """
    if not settings.flow_engine_enabled:
        return
    flag = "FLOW_ENGINE_ENABLED"
    if settings.instance_manifest is None:
        raise ValueError(f"{flag} requires an instance manifest")
    for field_name, env_name in FLOW_ENGINE_REQUIRED_FLAGS:
        if getattr(settings, field_name) is not True:
            raise ValueError(f"{flag} requires {env_name}")


def _validate_flow_engine_native_personal_coupon(settings: Settings) -> None:
    """Startup gates of the native step with the personal coupon (E-483, C2).

    The code comes from the coupon worker (it creates it in Hotmart), the step
    is a native one (the engine) sent by the direct template (its checkout
    button). The price, when the instance has one, has to be sayable. Off,
    nothing is read.
    """
    if not settings.flow_engine_native_personal_coupon_enabled:
        return
    flag = "FLOW_ENGINE_NATIVE_PERSONAL_COUPON_ENABLED"
    if not settings.flow_engine_enabled:
        raise ValueError(f"{flag} requires FLOW_ENGINE_ENABLED")
    if not settings.recovery_coupon_worker_enabled:
        raise ValueError(f"{flag} requires RECOVERY_COUPON_WORKER_ENABLED")
    if not settings.dispatcher_approved_template_direct_enabled:
        raise ValueError(f"{flag} requires DURABLE_APPROVED_TEMPLATE_DIRECT_ENABLED")
    if settings.recovery_discount_price is not None:
        format_price(settings.recovery_discount_price, settings.recovery_discount_currency)


def _own_forms_registration_missing(settings: Settings) -> tuple[str, ...]:
    """Los flags que faltan para el registro de 4.3 (D-43.4); vacio = activo."""
    return registration_flow_missing(
        registration_enabled=settings.own_forms_registration_flow_enabled,
        own_forms_enabled=settings.own_forms_enabled,
        flow_engine_enabled=settings.flow_engine_enabled,
        native_intent_enabled=settings.flow_engine_native_intent_enabled,
    )


def _own_forms_ghl_contact_missing(settings: Settings) -> tuple[str, ...]:
    """Lo que falta para que un envio cree el contacto en GHL (own-forms-ghl-contact-v1).

    Vacio = activo. Solo mira si el archivo del token existe y no esta vacio: no lo lee.
    """

    missing: list[str] = []
    if not settings.own_forms_enabled:
        missing.append("OWN_FORMS_ENABLED")
    path = settings.own_forms_ghl_contact_token_file
    try:
        token_ok = path is not None and path.is_file() and path.stat().st_size > 0
    except OSError:
        token_ok = False
    if not token_ok:
        missing.append("OWN_FORMS_GHL_CONTACT_TOKEN_FILE")
    manifest = settings.instance_manifest
    if manifest is None or not any(form.ghl_contact for form in manifest.own_forms):
        missing.append("ghl_contacto")
    return tuple(missing)


def _own_forms_registration_reminder_missing(settings: Settings) -> tuple[str, ...]:
    """Los flags que faltan para el recordatorio de T6 (ademas del suyo); vacio = activo.

    Los cuatro del registro y FLOW_ENGINE_NATIVE_MULTITOUCH_ENABLED: el recordatorio es un toque nativo
    siguiente, y sin los toques siguientes el bridge lo cierra sin mandar.
    """
    missing = _own_forms_registration_missing(settings)
    if not settings.flow_engine_native_multitouch_enabled:
        missing = (*missing, "FLOW_ENGINE_NATIVE_MULTITOUCH_ENABLED")
    return missing


def _validate_flow_engine_native_intent(settings: Settings) -> None:
    """Startup gates of the native first contact after the form (flow-engine-v2 §25, E-252).

    The flow is born at runtime (the Automation Expert creates it), so the
    start cannot know whether one exists. What it can require is what the
    native first contact needs to receive the form and what has to be able to
    stop it, the same as the legacy one (``_validate_precheckout_first_contact``):

    * the engine (``FLOW_ENGINE_ENABLED``, with the manifest, the pilot
      boundary, the worker, the dispatcher and the direct template) and an
      entry that admits the form;
    * the purchase from Hotmart (the stop flag and its hottok) and the scoped
      inbound (the durable opt-out and the handoff): the brake of the base
      reads what they write.

    Nothing is tied to ``PORTABLE_PRECHECKOUT_FIRST_CONTACT_ENABLED``: with it
    off, what no native flow claims is only admitted, as today.
    """
    if not settings.flow_engine_native_intent_enabled:
        return
    flag = "FLOW_ENGINE_NATIVE_INTENT_ENABLED"
    if settings.instance_manifest is None:
        raise ValueError(f"{flag} requires an instance manifest")
    if not settings.flow_engine_enabled:
        raise ValueError(f"{flag} requires FLOW_ENGINE_ENABLED")
    if not (
        settings.lead_precheckout_enabled or settings.ghl_precheckout_adapter_enabled
    ):
        raise ValueError(
            f"{flag} requires LEAD_PRECHECKOUT_ENABLED or "
            "GHL_PRECHECKOUT_ADAPTER_ENABLED"
        )
    if not settings.pilot_boundary_enabled:
        raise ValueError(f"{flag} requires LANCEMOS_PILOT_BOUNDARY_ENABLED")
    if not settings.dispatcher_enabled:
        raise ValueError(f"{flag} requires DURABLE_DISPATCHER_ENABLED")
    if not settings.dispatcher_approved_template_direct_enabled:
        raise ValueError(
            f"{flag} requires DURABLE_APPROVED_TEMPLATE_DIRECT_ENABLED"
        )
    if not settings.portable_hotmart_purchase_stop_enabled:
        raise ValueError(f"{flag} requires PORTABLE_HOTMART_PURCHASE_STOP_ENABLED")
    if settings.hotmart_hottok is None:
        raise ValueError(f"{flag} requires HOTMART_HOTTOK")
    if not settings.chatwoot_scoped_inbound_senders_enabled:
        raise ValueError(
            f"{flag} requires CHATWOOT_SCOPED_INBOUND_SENDERS_ENABLED"
        )


def _validate_payment_failure_own_scope(settings: Settings) -> None:
    """El pago rechazado con su scope y su politica propios, con o sin B1.

    Como la ficha, todo cuelga de un flag: con los dos apagados, el bridge
    arranca igual con las constantes cargadas y no las lee (el pago fallido se
    planifica con el scope y la politica del carrito, como hasta la 1.11).
    Cualquiera de los dos exige los cuatro valores del scope y la politica (a
    medias, el planificador rechazaria cada rechazo con pilot_policy_mismatch).

    - PAYMENT_FAILURE_VARIANTS_ENABLED (B1 entero) exige ademas el modo
      directo, el worker del cupon (B1-saldo lleva su cupon) y las cuatro
      plantillas.
    - PAYMENT_FAILURE_OWN_POLICY_ENABLED (E-157), sin las variantes, sale con
      la plantilla de hoy: exige WABA_PAYMENT_FAILURE_TEMPLATE_NAME y nada de
      B1. Lo que cambia es la gracia y los topes, los del scope propio.
    """
    if not (
        settings.payment_failure_variants_enabled
        or settings.payment_failure_own_policy_enabled
    ):
        return
    flag = (
        "PAYMENT_FAILURE_VARIANTS_ENABLED"
        if settings.payment_failure_variants_enabled
        else "PAYMENT_FAILURE_OWN_POLICY_ENABLED"
    )
    own = (
        settings.pilot_payment_failure_scope_key,
        settings.pilot_payment_failure_scope_version,
        settings.payment_failure_followup_policy_key,
        settings.payment_failure_followup_policy_version,
    )
    if all(value is None for value in own):
        raise ValueError(
            f"{flag} requires LANCEMOS_PILOT_PAYMENT_FAILURE_SCOPE_* and "
            "PAYMENT_FAILURE_FOLLOWUP_POLICY_*"
        )
    if not all(value is not None for value in own):
        raise ValueError(
            "LANCEMOS_PILOT_PAYMENT_FAILURE_SCOPE_KEY, "
            "LANCEMOS_PILOT_PAYMENT_FAILURE_SCOPE_VERSION, "
            "PAYMENT_FAILURE_FOLLOWUP_POLICY_KEY and "
            "PAYMENT_FAILURE_FOLLOWUP_POLICY_VERSION go together"
        )
    if not settings.portable_hotmart_payment_failure_enabled:
        raise ValueError(
            "LANCEMOS_PILOT_PAYMENT_FAILURE_SCOPE_KEY requires "
            "PORTABLE_HOTMART_PAYMENT_FAILURE_ENABLED"
        )
    if not settings.pilot_boundary_enabled:
        raise ValueError(
            "LANCEMOS_PILOT_PAYMENT_FAILURE_SCOPE_KEY requires "
            "LANCEMOS_PILOT_BOUNDARY_ENABLED"
        )
    if (
        settings.pilot_payment_failure_scope_version < 1  # type: ignore[operator]
        or settings.payment_failure_followup_policy_version < 1  # type: ignore[operator]
    ):
        raise ValueError(
            "LANCEMOS_PILOT_PAYMENT_FAILURE_SCOPE_VERSION and "
            "PAYMENT_FAILURE_FOLLOWUP_POLICY_VERSION must be positive"
        )
    if settings.pilot_payment_failure_scope_key in {
        settings.pilot_scope_key,
        settings.pilot_precheckout_scope_key,
        settings.pilot_payment_slip_scope_key,
    }:
        raise ValueError(
            "LANCEMOS_PILOT_PAYMENT_FAILURE_SCOPE_KEY must differ from the "
            "other pilot scope keys"
        )
    if settings.payment_failure_followup_policy_key in {
        settings.followup_policy_key,
        settings.payment_slip_followup_policy_key,
    }:
        raise ValueError(
            "PAYMENT_FAILURE_FOLLOWUP_POLICY_KEY must differ from "
            "FOLLOWUP_POLICY_KEY and PAYMENT_SLIP_FOLLOWUP_POLICY_KEY"
        )
    if not settings.payment_failure_variants_enabled:
        # Sin las variantes sale la plantilla de hoy: sin ella no hay que
        # mandar, y cada rechazo planificado venceria sin mensaje.
        if not settings.waba_payment_failure_template_name:
            raise ValueError(f"{flag} requires WABA_PAYMENT_FAILURE_TEMPLATE_NAME")
        return
    if not settings.dispatcher_approved_template_direct_enabled:
        raise ValueError(f"{flag} requires DURABLE_APPROVED_TEMPLATE_DIRECT_ENABLED")
    if not settings.recovery_coupon_worker_enabled:
        raise ValueError(f"{flag} requires RECOVERY_COUPON_WORKER_ENABLED")
    if any(
        name is None
        for name in (
            settings.waba_payment_failure_template_coupon,
            settings.waba_payment_failure_template_two_refusals,
            settings.waba_payment_failure_template_insufficient_funds,
            settings.waba_payment_failure_template_declined,
        )
    ):
        raise ValueError(
            f"{flag} requires WABA_PAYMENT_FAILURE_TEMPLATE_COUPON, "
            "_TWO_REFUSALS, _INSUFFICIENT_FUNDS and _DECLINED"
        )


def _validate_recovery_coupon_by_reply(settings: Settings) -> None:
    """E-267: la renovacion por respuesta y el cupon en la entrada del agente.

    Solo encima de Z del carrito (lo que la respuesta adelanta) y con
    manifiesto (la identidad del entrante resuelta como la del formulario, y
    las RPC por cuenta e inbox de Chatwoot). Apagado no se lee nada.
    """
    if not settings.recovery_coupon_by_reply_enabled:
        return
    flag = "RECOVERY_COUPON_BY_REPLY_ENABLED"
    if not settings.recovery_cart_followups_enabled:
        raise ValueError(f"{flag} requires RECOVERY_CART_FOLLOWUPS_ENABLED")
    if settings.recovery_cart_last_touch_template_name is None:
        raise ValueError(f"{flag} requires RECOVERY_CART_LAST_TOUCH_TEMPLATE_NAME")
    # Z misma exige el worker del cupon (_cart_followup_config); aca no se
    # repite: sin Z pendiente la base no adelanta nada.
    if settings.instance_manifest is None:
        raise ValueError(f"{flag} requires an instance manifest")
    if settings.chatwoot_account_id is None or settings.chatwoot_inbox_id is None:
        raise ValueError(f"{flag} requires CHATWOOT_ACCOUNT_ID and CHATWOOT_INBOX_ID")


def _validate_agent_customer_status(settings: Settings) -> None:
    """E-297: si la persona ya es cliente, solo con manifiesto.

    La lectura va por cuenta, inbox y conversacion de Chatwoot y por los funnels
    de la instancia. Johanna (sin manifiesto) no la tiene. Apagado no se lee
    nada.
    """
    if not settings.agent_customer_status_enabled:
        return
    flag = "AGENT_CUSTOMER_STATUS_ENABLED"
    if settings.instance_manifest is None:
        raise ValueError(f"{flag} requires an instance manifest")
    if settings.chatwoot_account_id is None or settings.chatwoot_inbox_id is None:
        raise ValueError(f"{flag} requires CHATWOOT_ACCOUNT_ID and CHATWOOT_INBOX_ID")


def _contact_export_labels(chatwoot: object, inbox_id: int) -> ChatwootLabelIndex | None:
    """Las etiquetas de la exportacion (1.3): el listado del cliente de control, como la audiencia."""
    if not callable(getattr(chatwoot, "list_recent_conversations_with_messages", None)):
        return None
    return ChatwootLabelIndex(chatwoot=chatwoot, inbox_id=inbox_id)


def _optional_path_env(name: str) -> Path | None:
    value = os.getenv(name, "").strip()
    return Path(value) if value else None


def _live_knowledge_setup(
    settings: Settings,
    supabase: Any,
    processor: Any,
    segments: Any,
) -> live_knowledge.LiveKnowledgeSource | None:
    """La fuente del conocimiento vivo (live-knowledge-v1). None con el flag apagado.

    D-55.4: ``segments`` es el catalogo de segmentos del turno (el del manifiesto o
    el vivo con las campanas del AE). Mientras alguno este vigente o por empezar, la
    fuente sirve el archivo, contra el que se firmo su ``chequeo_sha``.
    """
    if not settings.agent_live_knowledge_enabled:
        return None
    live_knowledge_api.check_settings(settings)
    if supabase is None:
        raise ValueError(f"{live_knowledge.FLAG_ENV} requires Supabase")
    if not hasattr(processor, "bind_knowledge_source"):
        raise ValueError(f"{live_knowledge.FLAG_ENV} requires an agent processor that reads the live knowledge")
    manifest = settings.instance_manifest
    knowledge = settings.commercial_knowledge
    path = settings.commercial_knowledge_path
    assert manifest is not None and knowledge is not None and path is not None
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    file = live_knowledge.file_knowledge(knowledge, raw)
    instance = {"tenant_ref": manifest.tenant_ref, "ally_ref": manifest.ally_ref}

    async def fetch() -> Mapping[str, object]:
        return await supabase.get_live_agent_knowledge(instance)

    def in_force() -> tuple[str, ...]:
        if segments is None:
            return ()
        now = datetime.now(UTC)
        return tuple(
            str(segment.key)
            for segment in segments.segments
            if getattr(getattr(segment, "knowledge", None), "valid_until", now) > now
        )

    source = live_knowledge.LiveKnowledgeSource(
        context=live_knowledge.KnowledgeContext.build(manifest, file),
        fetch=fetch,
        segments_in_force=in_force,
    )
    processor.bind_knowledge_source(source)
    return source


def _join_extra_routes(
    *registers: Callable[[FastAPI, flow_approval.PageTools], None] | None,
) -> Callable[[FastAPI, flow_approval.PageTools], None] | None:
    """Las secciones extra de la pagina de aprobacion, las que esten prendidas."""
    present = [register for register in registers if register is not None]
    if not present:
        return None

    def register_all(app: FastAPI, tools: flow_approval.PageTools) -> None:
        for register in present:
            register(app, tools)

    return register_all


def _segment_context(
    catalog: SegmentCatalog,
    *,
    payload: dict[str, object],
    conversation_id: object,
    now: datetime | None = None,
) -> list[dict[str, object]]:
    """La entrada ``segments`` del turno (E-311) y sus logs.

    Las etiquetas salen de ``conversation.labels`` del webhook, como la de
    ``cliente`` (``customer_status.conversation_labels``): vienen en cada
    mensaje, sin importar quien las puso. Un segmento etiquetado que no va
    (vencido, por empezar, por el tope del turno) deja su log y no se manda.
    """
    selection = catalog.select(
        labels=conversation_labels(payload), now=now or datetime.now(UTC)
    )
    for key, version, reason in selection.skipped:
        if reason in ("not_started", "expired"):
            logger.info(
                "segment_inactive key=%s version=%s reason=%s conversation=%s",
                key,
                version,
                reason,
                conversation_id,
            )
        else:
            logger.warning(
                "segment_dropped_%s key=%s version=%s conversation=%s",
                reason,
                key,
                version,
                conversation_id,
            )
    for segment in selection.active:
        logger.info(
            "segment_context key=%s version=%s sha256=%s conversation=%s",
            segment.key,
            segment.version,
            segment.sha256[:12],
            conversation_id,
        )
    return selection.context_entries()


def _validate_agent_segments(settings: Settings) -> None:
    """E-311: los segmentos, solo con manifiesto y conocimiento base.

    Con el flag, el catalogo tiene que estar cargado contra el mismo
    conocimiento que viaja como `system` (los topes del turno se miden contra
    el). Sin el flag no puede haber catalogo: no se carga nada a medias.
    """
    flag = "AGENT_SEGMENTS_ENABLED"
    catalog = settings.agent_segment_catalog
    if not settings.agent_segments_enabled:
        if catalog is not None:
            raise ValueError(f"the segment catalog requires {flag}")
        return
    if settings.instance_manifest is None:
        raise ValueError(f"{flag} requires an instance manifest")
    knowledge = settings.commercial_knowledge
    if knowledge is None:
        raise ValueError(f"{flag} requires COMMERCIAL_KNOWLEDGE_ENABLED")
    if catalog is None:
        raise ValueError(f"{flag} requires the segment catalog of the instance")
    if catalog.base_bytes != len(knowledge.render().encode("utf-8")):
        raise ValueError("the segment catalog was measured against another knowledge")
    declared = sorted(segment.key for segment in settings.instance_manifest.agent_segments)
    if sorted(segment.key for segment in catalog.segments) != declared:
        raise ValueError("the segment catalog is not the one the manifest declares")


def _validate_payment_failure_followup(settings: Settings) -> None:
    """B2 o Z del pago rechazado: solo encima de B1 en variantes.

    Cual sale depende de la variante que B1 registro, y los dos llevan el
    cupon 2 del caso: sin las variantes, sin el worker del cupon o sin las dos
    plantillas no arranca, en vez de mandar un toque que promete un descuento
    que no existe. Apagado no se lee nada.
    """
    if not settings.payment_failure_followup_enabled:
        return
    flag = "PAYMENT_FAILURE_FOLLOWUP_ENABLED"
    if not settings.payment_failure_variants_enabled:
        raise ValueError(f"{flag} requires PAYMENT_FAILURE_VARIANTS_ENABLED")
    if not settings.recovery_coupon_worker_enabled:
        raise ValueError(f"{flag} requires RECOVERY_COUPON_WORKER_ENABLED")
    second = settings.waba_payment_failure_template_second_touch
    last = settings.waba_payment_failure_template_last_touch
    if second is None or last is None:
        raise ValueError(
            f"{flag} requires WABA_PAYMENT_FAILURE_TEMPLATE_SECOND_TOUCH and "
            "WABA_PAYMENT_FAILURE_TEMPLATE_LAST_TOUCH"
        )
    if second == last:
        raise ValueError(
            "WABA_PAYMENT_FAILURE_TEMPLATE_SECOND_TOUCH and "
            "WABA_PAYMENT_FAILURE_TEMPLATE_LAST_TOUCH must differ"
        )


def _validate_payment_slip_first_contact(settings: Settings) -> None:
    """Startup gates of the first contact after a payment slip (C1).

    The flag makes the Hotmart webhook admit the slip with its correlation
    (admit_portable_hotmart_payment_slip_v2), the resolution worker plan it
    against its own scope and policy, and the dispatcher send C1. It only
    starts with everything that flow needs, and with what has to be able to
    stop it:

    * an instance manifest with ``flujos.ficha``, the ``ficha_impresa`` event,
      ``[plantillas.ficha]`` and an enabled row of ``[[ficha.medios]]``;
    * the webhook (``HOTMART_HOTTOK``), the resolution worker, the pilot
      boundary, the dispatcher and the direct mode;
    * its own scope, other than the recovery one and the form one (a published
      scope has a single main event type), and its own policy, other than the
      shared one (the slip waits one hour and expires in a day);
    * its own approved template, the one of the manifest, with its Meta
      category written down;
    * the purchase stop and the scoped inbound, which carries the opt-out.
    """
    if settings.flow_engine_native_payment_slip_enabled and (
        not settings.flow_engine_enabled
        or not settings.portable_hotmart_payment_slip_enabled
    ):
        # E-528 (C4): la ficha nativa lee la ficha que guarda la admision v2.
        raise ValueError(
            "FLOW_ENGINE_NATIVE_PAYMENT_SLIP_ENABLED requires FLOW_ENGINE_ENABLED "
            "and PORTABLE_HOTMART_PAYMENT_SLIP_ENABLED"
        )
    if not settings.portable_hotmart_payment_slip_enabled:
        return
    flag = "PORTABLE_HOTMART_PAYMENT_SLIP_ENABLED"
    legacy = settings.portable_hotmart_payment_slip_legacy_enabled
    manifest = settings.instance_manifest
    if manifest is None:
        raise ValueError(f"{flag} requires an instance manifest")
    if legacy and not manifest.flow_enabled("ficha"):
        raise ValueError(f"{flag} requires flujos.ficha in the instance manifest")
    if not any(method.habilitada for method in manifest.payment_slip_methods):
        raise ValueError(f"{flag} requires an enabled row in [[ficha.medios]]")
    if settings.hotmart_hottok is None:
        raise ValueError(f"{flag} requires HOTMART_HOTTOK")
    if not settings.worker_enabled:
        raise ValueError(f"{flag} requires RESOLUTION_WORKER_ENABLED")
    if not settings.pilot_boundary_enabled:
        raise ValueError(f"{flag} requires LANCEMOS_PILOT_BOUNDARY_ENABLED")
    if not settings.dispatcher_enabled:
        raise ValueError(f"{flag} requires DURABLE_DISPATCHER_ENABLED")
    if not settings.dispatcher_approved_template_direct_enabled:
        raise ValueError(
            f"{flag} requires DURABLE_APPROVED_TEMPLATE_DIRECT_ENABLED"
        )
    if not legacy:
        # E-528 (C4, D-P25-6): sin el legado, la ficha es solo nativa: no pide
        # el scope, la politica ni la plantilla del legado, y si el flag nativo.
        if not settings.flow_engine_native_payment_slip_enabled:
            raise ValueError(
                "PORTABLE_HOTMART_PAYMENT_SLIP_LEGACY_ENABLED=false requires "
                "FLOW_ENGINE_NATIVE_PAYMENT_SLIP_ENABLED"
            )
        if not settings.portable_hotmart_purchase_stop_enabled:
            raise ValueError(f"{flag} requires PORTABLE_HOTMART_PURCHASE_STOP_ENABLED")
        if not settings.chatwoot_scoped_inbound_senders_enabled:
            raise ValueError(
                f"{flag} requires CHATWOOT_SCOPED_INBOUND_SENDERS_ENABLED"
            )
        return
    if not settings.pilot_payment_slip_scope_key:
        raise ValueError(
            f"LANCEMOS_PILOT_PAYMENT_SLIP_SCOPE_KEY is required for {flag}"
        )
    if (
        settings.pilot_payment_slip_scope_version is None
        or settings.pilot_payment_slip_scope_version < 1
    ):
        raise ValueError("LANCEMOS_PILOT_PAYMENT_SLIP_SCOPE_VERSION must be positive")
    if settings.pilot_payment_slip_scope_key in {
        settings.pilot_scope_key,
        settings.pilot_precheckout_scope_key,
    }:
        raise ValueError(
            "LANCEMOS_PILOT_PAYMENT_SLIP_SCOPE_KEY must differ from "
            "LANCEMOS_PILOT_SCOPE_KEY and LANCEMOS_PILOT_PRECHECKOUT_SCOPE_KEY"
        )
    if not settings.payment_slip_followup_policy_key:
        raise ValueError(f"PAYMENT_SLIP_FOLLOWUP_POLICY_KEY is required for {flag}")
    if (
        settings.payment_slip_followup_policy_version is None
        or settings.payment_slip_followup_policy_version < 1
    ):
        raise ValueError("PAYMENT_SLIP_FOLLOWUP_POLICY_VERSION must be positive")
    if settings.payment_slip_followup_policy_key == settings.followup_policy_key:
        raise ValueError(
            "PAYMENT_SLIP_FOLLOWUP_POLICY_KEY must differ from FOLLOWUP_POLICY_KEY"
        )
    template = manifest.templates.get("ficha")
    if (
        template is None
        or settings.waba_payment_slip_template_name != template.name
    ):
        raise ValueError(
            "WABA_PAYMENT_SLIP_TEMPLATE_NAME must match plantillas.ficha.nombre "
            "of the instance manifest"
        )
    if settings.waba_template_language != template.language:
        raise ValueError(
            "WABA_TEMPLATE_LANGUAGE must match plantillas.ficha.idioma "
            "of the instance manifest"
        )
    if settings.waba_payment_slip_template_category not in {"MARKETING", "UTILITY"}:
        raise ValueError(
            "WABA_PAYMENT_SLIP_TEMPLATE_CATEGORY must be MARKETING or UTILITY "
            f"for {flag}"
        )
    if not settings.portable_hotmart_purchase_stop_enabled:
        raise ValueError(f"{flag} requires PORTABLE_HOTMART_PURCHASE_STOP_ENABLED")
    if not settings.chatwoot_scoped_inbound_senders_enabled:
        raise ValueError(
            f"{flag} requires CHATWOOT_SCOPED_INBOUND_SENDERS_ENABLED"
        )
    # The reminders (C2, C3) are optional: declared in the manifest, each one
    # needs its name and category; not declared, neither.
    for env, slot, name, category in _payment_slip_reminder_settings(settings):
        declared = manifest.templates.get(slot)
        if declared is None and name is None and category is None:
            continue
        if declared is None or name != declared.name:
            raise ValueError(
                f"{env}_TEMPLATE_NAME must match plantillas.{slot}.nombre "
                "of the instance manifest"
            )
        if declared.language != template.language:
            raise ValueError(
                f"plantillas.{slot}.idioma must match plantillas.ficha.idioma"
            )
        if category not in {"MARKETING", "UTILITY"}:
            raise ValueError(
                f"{env}_TEMPLATE_CATEGORY must be MARKETING or UTILITY for {flag}"
            )


def _webhook_created_at(value: object) -> str | None:
    """The moment of a Chatwoot webhook message, in ISO with its zone, or ``None``.

    The ``message_created`` webhook carries it as ISO text
    (``2026-09-28T18:39:45.415Z`` in the capture of conversation 200); a
    message of the conversation history carries it as epoch seconds. Both are
    accepted.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if not math.isfinite(value) or value <= 0:
            return None
        return datetime.fromtimestamp(value, tz=UTC).isoformat()
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return None
        return parsed.astimezone(UTC).isoformat()
    return None


def _cart_followup_config(
    settings: Settings,
    *,
    cart_discount: CartDiscountConfig | None,
    waba_template: WhatsAppTemplateConfig | None,
) -> CartFollowupConfig | None:
    """A2 y Z del carrito, o ``None`` con el flag apagado.

    Siguen a A1 con cupon: A2 dice que el 10 % ya vencio y Z manda el cupon 2.
    Sin A1 con cupon, sin plantillas o sin el worker del cupon (Z), no arranca
    en vez de mandar un toque que promete algo que no existe.
    """
    if not settings.recovery_cart_followups_enabled:
        return None
    flag = "RECOVERY_CART_FOLLOWUPS_ENABLED=true"
    if cart_discount is None or waba_template is None:
        raise ValueError(f"{flag} requires RECOVERY_DISCOUNT_FIRST_TOUCH_ENABLED=true")
    second = settings.recovery_cart_second_touch_template_name
    last = settings.recovery_cart_last_touch_template_name
    if second is None and last is None:
        raise ValueError(
            f"{flag} requires RECOVERY_CART_SECOND_TOUCH_TEMPLATE_NAME or "
            "RECOVERY_CART_LAST_TOUCH_TEMPLATE_NAME"
        )
    if last is not None and not settings.recovery_coupon_worker_enabled:
        raise ValueError(
            "RECOVERY_CART_LAST_TOUCH_TEMPLATE_NAME requires "
            "RECOVERY_COUPON_WORKER_ENABLED=true"
        )
    return CartFollowupConfig(
        language=waba_template.language,
        second_touch_template=second,
        last_touch_template=last,
    )


def _payment_slip_reminder_settings(
    settings: Settings,
) -> tuple[tuple[str, str, str | None, str | None], ...]:
    """Each slip reminder: its environment prefix, its slot, its name and category."""
    return (
        (
            "WABA_PAYMENT_SLIP_DUE_EVE",
            "ficha_vence_manana",
            settings.waba_payment_slip_due_eve_template_name,
            settings.waba_payment_slip_due_eve_template_category,
        ),
        (
            "WABA_PAYMENT_SLIP_DUE_DAY",
            "ficha_vence_hoy",
            settings.waba_payment_slip_due_day_template_name,
            settings.waba_payment_slip_due_day_template_category,
        ),
    )


def _payment_slip_step_templates(
    settings: Settings,
) -> tuple[PaymentSlipStepTemplate, ...]:
    """The reminder templates validated against the manifest, by step key."""
    manifest = settings.instance_manifest
    if manifest is None:
        return ()
    by_slot = {step.slot: step.step_key for step in PAYMENT_SLIP_STEPS.values()}
    steps = []
    for _env, slot, name, category in _payment_slip_reminder_settings(settings):
        declared = manifest.templates.get(slot)
        if declared is None or name is None or category is None:
            continue
        steps.append(
            PaymentSlipStepTemplate(
                step_key=by_slot[slot],
                name=name,
                category=category,
                body_parameters=declared.parameters,
            )
        )
    return tuple(steps)


def _meta_first_touch_retry_send_hours(settings: Settings) -> tuple[int, int] | None:
    """El horario del reintento: el suyo o, sin el, el del seguimiento con cupon."""
    return (
        settings.meta_first_touch_retry_send_hours
        or settings.conversation_followup_send_hours
    )


def _parse_positive_int_env(name: str, default: int) -> int:
    """Una variable de entero positivo; vacia o ausente es el default."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    if not raw.isdigit() or int(raw) <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return int(raw)


def native_person_cap(settings: Settings) -> NativePersonCap | None:
    """El tope por persona del nativo para el despachador, o None sin el flag (E-483, C6)."""
    if not settings.flow_engine_native_person_cap_enabled:
        return None
    return NativePersonCap(
        max_sends=settings.flow_engine_native_person_cap_max_sends,
        window_hours=settings.flow_engine_native_person_cap_window_hours,
    )


def _validate_purchase_reminder(settings: Settings) -> None:
    """DAN-272: el recordatorio de la compra necesita el motor y el despachador, y no convive con la pausa al
    comprar que corre despues de la bienvenida (pausaria la conversacion y el recordatorio no saldria nunca)."""
    if not settings.flow_engine_purchase_reminder_enabled:
        return
    if not (settings.flow_engine_enabled and settings.dispatcher_enabled):
        raise ValueError(
            "FLOW_ENGINE_PURCHASE_REMINDER_ENABLED requires FLOW_ENGINE_ENABLED and DURABLE_DISPATCHER_ENABLED"
        )
    if settings.purchase_agent_pause_after_native_welcome_enabled:
        raise ValueError(
            "FLOW_ENGINE_PURCHASE_REMINDER_ENABLED is incompatible with "
            "PURCHASE_AGENT_PAUSE_AFTER_NATIVE_WELCOME_ENABLED"
        )


def _validate_native_person_cap(settings: Settings) -> None:
    """Los rangos del tope por persona del nativo (los de la base: 1-20 y 1-720).

    Se miran con el flag prendido o apagado, para que un valor imposible no
    espere a que alguien lo prenda.
    """
    if not (
        isinstance(settings.flow_engine_native_person_cap_max_sends, int)
        and 1 <= settings.flow_engine_native_person_cap_max_sends <= 20
    ):
        raise ValueError("FLOW_ENGINE_NATIVE_PERSON_CAP_MAX_SENDS must be 1-20")
    if not (
        isinstance(settings.flow_engine_native_person_cap_window_hours, int)
        and 1 <= settings.flow_engine_native_person_cap_window_hours <= 720
    ):
        raise ValueError("FLOW_ENGINE_NATIVE_PERSON_CAP_WINDOW_HOURS must be 1-720")


def _validate_handoff_wait_alerts(settings: Settings) -> None:
    """Las guardas de arranque del aviso de derivaciones sin atender (E-309).

    Los rangos se miran con el flag prendido o apagado, para que un valor
    imposible no espere a que alguien lo prenda. Prendido, exige el manifiesto
    (es una capacidad de las aliadas portables); el conector de Slack (que
    arma SLACK_CONNECTOR_PROJECTION_ENABLED) lo exige create_app al armar el
    barredor: sin canal no hay a quien avisar.
    """
    if not (
        isinstance(settings.handoff_wait_alert_after_hours, int)
        and 1 <= settings.handoff_wait_alert_after_hours <= 72
    ):
        raise ValueError("HANDOFF_WAIT_ALERT_AFTER_HOURS must be 1-72")
    if not (
        isinstance(settings.handoff_wait_alert_max_age_hours, int)
        and 24 <= settings.handoff_wait_alert_max_age_hours <= 720
    ):
        raise ValueError("HANDOFF_WAIT_ALERT_MAX_AGE_HOURS must be 24-720")
    if not (
        isinstance(settings.handoff_wait_alert_window_warning_hours, int)
        and 1 <= settings.handoff_wait_alert_window_warning_hours <= 20
    ):
        raise ValueError("HANDOFF_WAIT_ALERT_WINDOW_WARNING_HOURS must be 1-20")
    if not (
        math.isfinite(settings.handoff_wait_alert_interval_seconds)
        and 60 <= settings.handoff_wait_alert_interval_seconds <= 3600
    ):
        raise ValueError("HANDOFF_WAIT_ALERT_INTERVAL_SECONDS must be 60-3600")
    low, high = RETURN_AFTER_HOURS_RANGE
    if not (
        isinstance(settings.handoff_return_to_agent_after_hours, int)
        and low <= settings.handoff_return_to_agent_after_hours <= high
    ):
        raise ValueError(f"HANDOFF_RETURN_TO_AGENT_AFTER_HOURS must be {low}-{high}")
    if settings.handoff_return_to_agent_enabled:
        # E-681: la vuelta al agente vive adentro del barrido de los avisos, sale
        # despues del HND-006 y usa la reanudacion y su macro.
        if not settings.handoff_wait_alerts_enabled:
            raise ValueError(
                "HANDOFF_RETURN_TO_AGENT_ENABLED requires HANDOFF_WAIT_ALERTS_ENABLED"
            )
        if (
            settings.handoff_return_to_agent_after_hours
            <= settings.handoff_wait_alert_after_hours
        ):
            raise ValueError(
                "HANDOFF_RETURN_TO_AGENT_AFTER_HOURS must be greater than "
                "HANDOFF_WAIT_ALERT_AFTER_HOURS"
            )
        if (
            not settings.conversation_resume_enabled
            or settings.chatwoot_resume_macro_id is None
        ):
            raise ValueError(
                "HANDOFF_RETURN_TO_AGENT_ENABLED requires CONVERSATION_RESUME_ENABLED "
                "and CHATWOOT_RESUME_MACRO_ID"
            )
    if not settings.handoff_wait_alerts_enabled:
        return
    if settings.instance_manifest is None:
        raise ValueError("HANDOFF_WAIT_ALERTS_ENABLED requires an instance manifest")


def _validate_meta_delivery(settings: Settings) -> None:
    """Las guardas de arranque de los rechazos de Meta (E-284).

    El reintento y el cierre del 131026 viven adentro del barrido que registra:
    sin el no corren. El reintento es un efecto externo (una plantilla de
    marketing otra vez): exige el manifiesto (la zona del horario), el efecto
    final de Meta abierto, la lista de plantillas y un horario.
    """
    if (
        settings.meta_first_touch_retry_enabled
        or settings.meta_unreachable_close_enabled
    ) and not settings.meta_delivery_rejections_enabled:
        raise ValueError(
            "META_FIRST_TOUCH_RETRY_ENABLED and META_UNREACHABLE_CLOSE_ENABLED "
            "require META_DELIVERY_REJECTIONS_ENABLED"
        )
    if not (
        math.isfinite(settings.meta_delivery_scan_interval_seconds)
        and 60 <= settings.meta_delivery_scan_interval_seconds <= 3600
    ):
        raise ValueError("META_DELIVERY_SCAN_INTERVAL_SECONDS must be 60-3600")
    if not 1 <= settings.meta_delivery_max_pages <= MAX_CONVERSATION_SCAN_PAGES:
        raise ValueError(
            f"META_DELIVERY_MAX_PAGES must be 1-{MAX_CONVERSATION_SCAN_PAGES}"
        )
    if settings.meta_first_touch_retry_send_hours is not None and not (
        _followup_send_hours_in_range(settings.meta_first_touch_retry_send_hours)
    ):
        raise ValueError(_FOLLOWUP_SEND_HOURS_ERROR)
    _validate_meta_account_hold(settings)
    if not settings.meta_first_touch_retry_enabled:
        return
    if settings.instance_manifest is None:
        raise ValueError(
            "META_FIRST_TOUCH_RETRY_ENABLED requires an instance manifest"
        )
    if not settings.meta_final_effect_enabled:
        raise ValueError(
            "META_FIRST_TOUCH_RETRY_ENABLED requires META_FINAL_EFFECT_ENABLED"
        )
    if not settings.meta_first_touch_retry_templates:
        raise ValueError(
            "META_FIRST_TOUCH_RETRY_ENABLED requires "
            "META_FIRST_TOUCH_RETRY_TEMPLATES"
        )
    if _meta_first_touch_retry_send_hours(settings) is None:
        raise ValueError(
            "META_FIRST_TOUCH_RETRY_ENABLED requires "
            "META_FIRST_TOUCH_RETRY_SEND_HOURS or CONVERSATION_FOLLOWUP_SEND_HOURS"
        )


def _validate_meta_account_hold(settings: Settings) -> None:
    """Las guardas de arranque del rechazo de la cuenta (E-348, P-33).

    Los rangos se miran con el flag prendido o apagado. Prendido, vive adentro
    del barrido que registra y reusa lo del reintento del 131049 (D3 de Dan: la
    misma lista de plantillas de un mensaje, el mismo horario y el efecto
    final de Meta), pero no exige que el reintento del 131049 este prendido.
    """
    codes = settings.meta_account_hold_codes
    if (
        not isinstance(codes, frozenset)
        or not 1 <= len(codes) <= 10
        or any(
            not isinstance(code, str)
            or not code.isdigit()
            or not 3 <= len(code) <= 6
            or code in META_NEVER_ACCOUNT_HOLD_CODES
            for code in codes
        )
    ):
        raise ValueError(
            "META_ACCOUNT_HOLD_CODES must be up to 10 Meta codes, never 131049 or 131026"
        )
    if not (
        isinstance(settings.meta_account_hold_max_age_seconds, int)
        and META_ACCOUNT_HOLD_MIN_MAX_AGE_SECONDS
        <= settings.meta_account_hold_max_age_seconds
        <= META_RETRY_MAX_MAX_AGE_SECONDS
    ):
        raise ValueError("META_ACCOUNT_HOLD_MAX_AGE_SECONDS must be 3600-604800")
    if not settings.meta_account_hold_retry_enabled:
        return
    if not settings.meta_delivery_rejections_enabled:
        raise ValueError(
            "META_ACCOUNT_HOLD_RETRY_ENABLED requires META_DELIVERY_REJECTIONS_ENABLED"
        )
    if settings.instance_manifest is None:
        raise ValueError("META_ACCOUNT_HOLD_RETRY_ENABLED requires an instance manifest")
    if not settings.meta_final_effect_enabled:
        raise ValueError(
            "META_ACCOUNT_HOLD_RETRY_ENABLED requires META_FINAL_EFFECT_ENABLED"
        )
    if not settings.meta_first_touch_retry_templates:
        raise ValueError(
            "META_ACCOUNT_HOLD_RETRY_ENABLED requires META_FIRST_TOUCH_RETRY_TEMPLATES"
        )
    if _meta_first_touch_retry_send_hours(settings) is None:
        raise ValueError(
            "META_ACCOUNT_HOLD_RETRY_ENABLED requires "
            "META_FIRST_TOUCH_RETRY_SEND_HOURS or CONVERSATION_FOLLOWUP_SEND_HOURS"
        )


def _validate_conversation_followup(
    settings: Settings, *, explicit_manifest_runtime: bool
) -> None:
    """Las guardas de arranque del seguimiento con cupon que dependen del runtime.

    Sin manifiesto (Johanna) el seguimiento es el de siempre: el telefono de
    prueba es opcional y no hay horario, porque no hay zona en la que leerlo.

    Con el binding v1 (COMMERCIAL_ALLY_CONFIG_PATH sin INSTANCE_MANIFEST_PATH)
    no arranca: sin manifiesto no hay resolvedor ni reserva portable, asi que
    el barredor reservaria por la RPC compartida con el wa_id textual
    (521...), que la base exige identico al del caso (si el caso es del
    formulario, 52..., el cupon no sale nunca), y sin la barrera de la
    conversacion adoptada.

    Con manifiesto, el manifiesto es el techo, como en los otros flujos: la
    plantilla es la de [plantillas].descuento (nombre e idioma), el producto
    el de hotmart.product_name, y el horario tiene que estar escrito (00-24
    tambien es una eleccion). El flujo declarado lo exige
    _validate_instance_manifest_gates (conversation_followup_enabled->
    descuento). Y menos de 24 h de silencio (MIN_AGE) es solo para la prueba:
    sin el telefono de prueba no arranca.

    El telefono de prueba con otra forma, el horario fuera de rango y el
    horario sin manifiesto no arrancan aunque el flag este apagado: un valor
    que no puede tener efecto no espera a que alguien prenda el seguimiento
    para frenar.
    """
    only_phone = settings.conversation_followup_only_phone
    if only_phone is not None and (
        not isinstance(only_phone, str)
        or _FOLLOWUP_ONLY_PHONE_RE.fullmatch(only_phone) is None
    ):
        raise ValueError("CONVERSATION_FOLLOWUP_ONLY_PHONE must be an E.164 phone")
    send_hours = settings.conversation_followup_send_hours
    if send_hours is not None and not _followup_send_hours_in_range(send_hours):
        # Los Settings leidos del entorno ya frenaron al leer; estos son los
        # armados a mano, con el mismo mensaje.
        raise ValueError(_FOLLOWUP_SEND_HOURS_ERROR)
    manifest = settings.instance_manifest
    if send_hours is not None and manifest is None:
        raise ValueError(
            "CONVERSATION_FOLLOWUP_SEND_HOURS requires an instance manifest: the "
            "hours are read in its time zone (instancia.zona_horaria)"
        )
    if not settings.conversation_followup_enabled:
        return
    if manifest is None:
        if explicit_manifest_runtime:
            raise ValueError(
                "CONVERSATION_FOLLOWUP_ENABLED in a portable runtime requires "
                "INSTANCE_MANIFEST_PATH"
            )
        return
    template = manifest.templates.get("descuento")
    if (
        template is None
        or settings.conversation_followup_template_name != template.name
    ):
        raise ValueError(
            "CONVERSATION_FOLLOWUP_TEMPLATE_NAME must match "
            "plantillas.descuento.nombre of the instance manifest"
        )
    if (
        settings.conversation_followup_template_language is None
        or settings.conversation_followup_template_language != template.language
    ):
        raise ValueError(
            "CONVERSATION_FOLLOWUP_TEMPLATE_LANGUAGE must match "
            "plantillas.descuento.idioma of the instance manifest"
        )
    if settings.conversation_followup_product_name != manifest.product_name:
        raise ValueError(
            "CONVERSATION_FOLLOWUP_PRODUCT_NAME must match hotmart.product_name "
            "of the instance manifest"
        )
    if send_hours is None:
        raise ValueError(
            "CONVERSATION_FOLLOWUP_SEND_HOURS is required with an instance "
            "manifest: HH-HH in instancia.zona_horaria, for example 09-21, or "
            "00-24 to send at any hour"
        )
    if (
        settings.conversation_followup_min_age_seconds
        < DEFAULT_MIN_INBOUND_AGE_SECONDS
        and only_phone is None
    ):
        # La prueba corre con MIN_AGE=900 y el telefono de prueba. Abrir es
        # sacar los dos: si queda solo el MIN_AGE, el cupon le llegaria a todo
        # el inbox a los 15 minutos, dentro de la ventana de 24 h y contra la
        # regla de 24 h de silencio (decision de Dan del 2026-09-28). Son
        # envios irreversibles, y /ready diria inbox igual.
        raise ValueError(
            "CONVERSATION_FOLLOWUP_MIN_AGE_SECONDS below "
            f"{DEFAULT_MIN_INBOUND_AGE_SECONDS} requires "
            "CONVERSATION_FOLLOWUP_ONLY_PHONE with an instance manifest: less "
            "than 24 h of silence is only for the test phone"
        )


def _waba_template_config(settings: Settings) -> WhatsAppTemplateConfig | None:
    if (
        settings.waba_precheckout_template_name is not None
        and settings.instance_manifest is None
    ):
        # Solo con manifiesto, igual que la categoria del pago fallido: sin
        # manifiesto no hay flujo que la mande.
        raise ValueError(
            "WABA_PRECHECKOUT_TEMPLATE_NAME requires an instance manifest"
        )
    payment_failure_category = settings.waba_payment_failure_template_category
    if payment_failure_category is not None:
        # Solo con manifiesto: Johanna comparte esta configuracion con sus
        # one-shots y no la declara, asi que su categoria no cambia.
        if settings.instance_manifest is None:
            raise ValueError(
                "WABA_PAYMENT_FAILURE_TEMPLATE_CATEGORY requires an instance manifest"
            )
        if payment_failure_category not in {"MARKETING", "UTILITY"}:
            raise ValueError(
                "WABA_PAYMENT_FAILURE_TEMPLATE_CATEGORY must be MARKETING or UTILITY"
            )
        if not settings.waba_payment_failure_template_name:
            raise ValueError(
                "WABA_PAYMENT_FAILURE_TEMPLATE_CATEGORY requires "
                "WABA_PAYMENT_FAILURE_TEMPLATE_NAME"
            )
    if not (
        settings.dispatcher_outbound_enabled
        or settings.johanna_abandonment_one_shot_enabled
        or settings.johanna_abandonment_hotmart_auto_enabled
    ) or settings.pilot_channel_provider != "waba":
        return None
    template_fields = (
        (settings.waba_first_touch_template_name, "WABA_FIRST_TOUCH_TEMPLATE_NAME"),
        (settings.waba_template_language, "WABA_TEMPLATE_LANGUAGE"),
        (settings.waba_template_category, "WABA_TEMPLATE_CATEGORY"),
    )
    for value, name in template_fields:
        if value is None or not value.strip():
            raise ValueError(f"{name} is required for WABA outbound")
    if (
        settings.portable_hotmart_payment_failure_enabled
        and not settings.waba_payment_failure_template_name
    ):
        raise ValueError(
            "WABA_PAYMENT_FAILURE_TEMPLATE_NAME is required for portable "
            "payment failure"
        )
    if settings.waba_template_category not in {"MARKETING", "UTILITY"}:
        raise ValueError("WABA_TEMPLATE_CATEGORY must be MARKETING or UTILITY")
    (
        first_touch_parameters,
        payment_failure_parameters,
        precheckout_parameters,
    ) = _manifest_template_parameters(settings)
    # La plantilla del primer contacto del formulario entra solo con su flag.
    # Apagado, una accion precheckout_intent que hubiera quedado planificada
    # no encuentra plantilla y cierra sin mandar nada: nunca usa la del carrito.
    precheckout_name = (
        settings.waba_precheckout_template_name
        if settings.portable_precheckout_first_contact_enabled
        else None
    )
    # La plantilla de la ficha entra solo con su flag (validada en
    # _validate_payment_slip_first_contact contra [plantillas.ficha]). Apagado,
    # una accion payment_slip no encuentra plantilla y cierra sin mandar nada.
    payment_slip_name: str | None = None
    payment_slip_parameters: tuple[str, ...] | None = None
    payment_slip_category: str | None = None
    if (
        settings.portable_hotmart_payment_slip_enabled
        # E-528 (C4): la plantilla del manifiesto es la del legado.
        and settings.portable_hotmart_payment_slip_legacy_enabled
        and settings.instance_manifest is not None
        and "ficha" in settings.instance_manifest.templates
    ):
        payment_slip_name = settings.waba_payment_slip_template_name
        payment_slip_parameters = settings.instance_manifest.templates["ficha"].parameters
        payment_slip_category = settings.waba_payment_slip_template_category
    return WhatsAppTemplateConfig(
        first_touch_name=settings.waba_first_touch_template_name,  # type: ignore[arg-type]
        followup_name=settings.waba_followup_template_name,  # type: ignore[arg-type]
        language=settings.waba_template_language,  # type: ignore[arg-type]
        category=settings.waba_template_category,  # type: ignore[arg-type]
        first_touch_parameter="buyer_name_and_product",
        payment_failure_name=settings.waba_payment_failure_template_name,
        first_touch_body_parameters=first_touch_parameters,
        payment_failure_body_parameters=payment_failure_parameters,
        payment_failure_category=payment_failure_category,
        precheckout_name=precheckout_name,
        precheckout_body_parameters=(
            precheckout_parameters if precheckout_name is not None else None
        ),
        payment_slip_name=payment_slip_name,
        payment_slip_body_parameters=(
            payment_slip_parameters if payment_slip_name is not None else None
        ),
        payment_slip_category=(
            payment_slip_category if payment_slip_name is not None else None
        ),
        # The reminders (C2, C3) only with the template of C1: they follow it.
        payment_slip_steps=(
            _payment_slip_step_templates(settings)
            if payment_slip_name is not None
            else ()
        ),
        # E-370: la imagen fija de cada plantilla, por nombre. Vacio: nada cambia.
        header_media=(
            settings.instance_manifest.template_images
            if settings.instance_manifest is not None
            else ()
        ),
    )


def _validate_approved_template_direct(
    settings: Settings,
    *,
    waba_template: WhatsAppTemplateConfig | None,
    portable_dynamic_recipient: bool,
    portable_runtime: bool,
) -> None:
    """Startup gates of the direct mode and of the final Meta effect with a manifest.

    The direct mode only exists for an instance manifest with the durable WABA
    outbound and a portable recovery flow. With a manifest, the final Meta
    effect of the durable outbound requires it: in the Hermes mode the draft
    never reaches Meta and the shared SOUL forbids the agent from writing
    first, so there is nothing valid to send
    (docs/contracts/approved-template-direct-dispatch-v1.md).

    In a portable runtime the first-name greeting only reaches the direct
    dispatcher (Johanna's one-shots, its other consumer, are not portable), so
    without the direct mode the flag would be accepted and do nothing. It is
    refused instead, the same way the dispatcher constructor refuses it. The
    first-name inference only runs after admitting a new form, from
    /webhooks/lead or from the GHL adapter: without either entry it is refused
    for the same reason.
    """
    if (
        portable_runtime
        and settings.lead_first_name_greeting_enabled
        and not settings.dispatcher_approved_template_direct_enabled
    ):
        raise ValueError(
            "LEAD_FIRST_NAME_GREETING_ENABLED in a portable runtime requires "
            "DURABLE_APPROVED_TEMPLATE_DIRECT_ENABLED"
        )
    if (
        portable_runtime
        and settings.lead_first_name_inference_enabled
        and not (
            settings.lead_precheckout_enabled
            or settings.ghl_precheckout_adapter_enabled
        )
    ):
        raise ValueError(
            "LEAD_FIRST_NAME_INFERENCE_ENABLED in a portable runtime requires "
            "LEAD_PRECHECKOUT_ENABLED or GHL_PRECHECKOUT_ADAPTER_ENABLED"
        )
    if settings.dispatcher_approved_template_direct_enabled:
        if settings.instance_manifest is None:
            raise ValueError(
                "DURABLE_APPROVED_TEMPLATE_DIRECT_ENABLED requires an instance manifest"
            )
        if not settings.dispatcher_outbound_enabled:
            raise ValueError(
                "DURABLE_APPROVED_TEMPLATE_DIRECT_ENABLED requires "
                "DURABLE_OUTBOUND_ENABLED"
            )
        if settings.pilot_channel_provider != "waba" or waba_template is None:
            raise ValueError(
                "DURABLE_APPROVED_TEMPLATE_DIRECT_ENABLED requires the waba "
                "provider and its approved templates"
            )
        if not portable_dynamic_recipient:
            raise ValueError(
                "DURABLE_APPROVED_TEMPLATE_DIRECT_ENABLED requires a portable "
                "recovery flow"
            )
    if (
        settings.instance_manifest is not None
        and settings.meta_final_effect_enabled
        and settings.dispatcher_outbound_enabled
        and not settings.dispatcher_approved_template_direct_enabled
    ):
        raise ValueError(
            "META_FINAL_EFFECT_ENABLED with DURABLE_OUTBOUND_ENABLED and an "
            "instance manifest requires DURABLE_APPROVED_TEMPLATE_DIRECT_ENABLED"
        )


class _PhoneEquivalentCheckoutIssuance:
    """El cliente que recibe deliver_checkout_issuance_v2 con manifiesto.

    La reserva va a reserve_portable_checkout_issuance_v2, que busca la
    intencion del movil y el opt-out por las dos formas del telefono: quien
    dejo el formulario con 52... (54...) y escribe desde su wa_id 521...
    (549...) recibe el enlace con la oferta, el sck y la intencion del
    formulario, y quien ya compro no recibe otro. Autorizar y finalizar
    trabajan por issuance_id y no cambian. Sin manifiesto (Johanna) el
    bridge le pasa el cliente tal cual y la reserva sigue siendo la
    compartida.

    Con ``funnel_ref`` (varios productos, 2c-3a) la reserva es la del funnel del
    producto que nombro el agente: su oferta, su hotlink y su intencion. Con un
    solo producto no se pasa y la reserva es la de siempre.

    Con ``offer_code`` (E-410, la oferta de la campana del turno con
    AGENT_CAMPAIGN_OFFER_LINK_ENABLED) la reserva es la por oferta, con el funnel
    del producto del link (con un solo producto, el del principal) y la clave de
    la campana. Sin ``offer_code``, lo de arriba sin cambios.
    """

    def __init__(
        self,
        client: object,
        funnel_ref: str | None = None,
        *,
        offer_code: str | None = None,
        campaign_ref: str | None = None,
    ) -> None:
        if (offer_code is None) != (campaign_ref is None) or (
            offer_code is not None and funnel_ref is None
        ):
            raise ValueError("an offer reserve needs the offer, the campaign and the funnel")
        self._client = client
        self._funnel_ref = funnel_ref
        self._offer_code = offer_code
        self._campaign_ref = campaign_ref

    async def reserve_chatwoot_checkout_issuance_v2(self, **kwargs: object) -> object:
        if self._funnel_ref is not None:
            kwargs["funnel_ref"] = self._funnel_ref
        if self._offer_code is not None:
            kwargs["offer_code"] = self._offer_code
            kwargs["campaign_ref"] = self._campaign_ref
        return await self._client.reserve_chatwoot_checkout_issuance_v2(  # type: ignore[attr-defined]
            phone_equivalence=True, **kwargs
        )

    async def authorize_chatwoot_checkout_issuance_v2(self, **kwargs: object) -> object:
        return await self._client.authorize_chatwoot_checkout_issuance_v2(  # type: ignore[attr-defined]
            **kwargs
        )

    async def finalize_chatwoot_checkout_issuance_v2(self, **kwargs: object) -> object:
        return await self._client.finalize_chatwoot_checkout_issuance_v2(  # type: ignore[attr-defined]
            **kwargs
        )


GHL_PRECHECKOUT_ADAPTER_PATH = "/webhooks/adapters/ghl/lead-precheckout"
_GHL_LOGGABLE_FORM_ID = re.compile(r"[A-Za-z0-9]{20}")


@dataclass
class _GhlAdapterTrace:
    """The one log line of a GHL adapter request.

    docs/contracts/ghl-precheckout-adapter-v1.md, "Logs": outcome, reason, form
    id, landing, offer, delivery id, phone region, whether UTM or fbclid came
    and what the form's declared landing did. Never the name, email, phone, IP,
    userAgent, contact_id, fbclid, fbEventId, the URL query, the token or the
    body.
    """

    form: str = "-"
    landing: str = "-"
    offer: str = "-"
    delivery_id: str = "-"
    phone_region: str = "-"
    has_utm: str = "-"
    has_fbclid: str = "-"
    # landing_por_formulario: "-", "same", "would_fix:<landing_id>",
    # "fixed:<landing_id>" or "form_landing_missing:<landing_id>".
    form_landing: str = "-"
    # Por que no se leyo el cuerpo de un pedido sin header, que se responde 401.
    unauthenticated_reason: str | None = None

    def note_form(self, body: dict[str, object]) -> None:
        # The form id is public (it is in the widget URL). Anything that does
        # not have its shape is not logged: the value comes from the body.
        submission = body.get("attributionSource")
        form_id = submission.get("mediumId") if isinstance(submission, dict) else None
        if isinstance(form_id, str) and _GHL_LOGGABLE_FORM_ID.fullmatch(form_id):
            self.form = form_id

    def emit(self, *, outcome: str, status_code: int, reason: str) -> None:
        # Un envio que no quedo admitido sale como warning: el bridge no
        # configura logging y bajo uvicorn solo los warnings llegan a la salida
        # del contenedor. El adaptador apagado es configuracion, no un envio
        # perdido.
        not_admitted = (
            status_code != 200 and reason != "ghl_precheckout_adapter_not_enabled"
        )
        # Un envio cuya landing cambia (o cambiaria, en sombra) por el
        # formulario tambien sale como warning: es lo que se cuenta para decidir
        # si se activa, y despues, cuantas veces corrige.
        landing_from_form = self.form_landing not in ("-", "same")
        if self.unauthenticated_reason is not None:
            reason = f"{reason}/{self.unauthenticated_reason}"
        logger.log(
            logging.WARNING if not_admitted or landing_from_form else logging.INFO,
            "ghl_precheckout_adapter outcome=%s status=%s reason=%s form=%s "
            "landing=%s offer=%s delivery_id=%s phone_region=%s has_utm=%s "
            "has_fbclid=%s form_landing=%s",
            outcome,
            status_code,
            reason,
            self.form,
            self.landing,
            self.offer,
            self.delivery_id,
            self.phone_region,
            self.has_utm,
            self.has_fbclid,
            self.form_landing,
        )


def _ghl_adapter_risk_readiness(manifest: InstanceManifest) -> str | None:
    """The ``ghl_adapter_risk`` value of /ready, or None when it does not apply.

    Never the name of who accepted: /ready carries no personal data. The name
    goes to the startup log only.
    """
    state = manifest.ghl_adapter_risk
    acceptance = manifest.ghl_risk_acceptance
    if state == "accepted" and acceptance is not None:
        return f"accepted:{acceptance.accepted_on.isoformat()}:{acceptance.contract}"
    return state


def _log_ghl_adapter_risk(manifest: InstanceManifest) -> None:
    # Un warning y no un info: el bridge no configura logging y bajo uvicorn
    # solo los warnings llegan a la salida del contenedor. Una vez por arranque.
    state = manifest.ghl_adapter_risk
    acceptance = manifest.ghl_risk_acceptance
    if state == "accepted" and acceptance is not None:
        logger.warning(
            "ghl_adapter_risk acceptance=accepted by=%s on=%s contract=%s",
            acceptance.accepted_by,
            acceptance.accepted_on.isoformat(),
            acceptance.contract,
        )
    elif state == "not_accepted":
        logger.warning(
            "ghl_adapter_risk acceptance=absent gated=%s,consented_audience",
            ",".join(GHL_RISK_GATED_FLOWS),
        )
    elif state == "no_adapter_section":
        # Sin la seccion no hay guarda: si la instancia uso el adaptador, sus
        # intenciones siguen en la base y estos flujos las tratan como las de
        # una landing.
        logger.warning(
            "ghl_adapter_risk acceptance=no_adapter_section flows=%s "
            "detail=intents_admitted_by_a_removed_adapter_are_not_gated",
            ",".join(flow for flow in GHL_RISK_GATED_FLOWS if manifest.flows[flow]),
        )


async def _ghl_adapter_audience_block(
    supabase: SupabaseClient | None, pilot_boundary: PilotBoundaryConfig
) -> str | None:
    """Why this pilot scope cannot run with ``[adaptadores.ghl]`` unaccepted.

    Only asked when the manifest has the adapter section, no written risk
    acceptance and the pilot boundary on. An audience with consent
    (``consented_intent`` or ``consented_intent_in_cohort``) uses the intent of
    the form as the audience, and the base cannot tell an adapter intent from a
    landing one. Fails closed: a read that fails, a scope that is not
    published or an unknown mode block too. ``None`` only for
    ``manual_cohort``.
    """
    if supabase is None:
        return "ghl_adapter_risk_audience_unavailable"
    try:
        mode = await supabase.get_pilot_scope_audience_mode(
            pilot_boundary=pilot_boundary
        )
    except Exception as exc:
        logger.warning(
            "ghl_adapter_risk_audience_check_failed error_type=%s",
            type(exc).__name__,
        )
        return "ghl_adapter_risk_audience_unavailable"
    if mode in PILOT_SCOPE_CONSENTED_AUDIENCE_MODES:
        return "ghl_adapter_risk_not_accepted"
    if mode != "manual_cohort":
        return "ghl_adapter_risk_audience_unavailable"
    return None


def create_app(
    settings: Settings,
    *,
    chatwoot_client: ChatwootControl | None = None,
    shadow_processor: ShadowProcessor | None = None,
    reply_splitter: ReplySplitter | None = None,
    reply_part_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    supabase_client: SupabaseClient | None = None,
    recovery_agent_client: RecoveryAgentClient | None = None,
    message_sender: MessageSender | None = None,
    slack_runtime: SlackBridgeRuntime | None = None,
    lead_first_name_client: FirstNameInferenceClient | None = None,
    audio_transcriber: AudioTranscriber | None = None,
    flow_change_store: flow_change_api.FlowChangeStore | None = None,
    flow_change_runtime: InstanceRuntime | None = None,
    automation_expert_chatwoot_client: automation_expert_chatwoot.ScopedChatwoot | None = None,
    template_request_store: template_request_api.TemplateRequestStore | None = None,
    agent_campaign_store: agent_campaign_api.CampaignStore | None = None,
    temporary_instruction_store: temporary_instruction_api.TemporaryInstructionStore | None = None,
    keyword_rule_store: keyword_rule_api.KeywordRuleStore | None = None,
    campaign_judge_store: campaign_judge_api.JudgeRunStore | None = None,
    campaign_judge_runner: Callable[[str], tuple[str, dict[str, object] | None, str | None]] | None = None,
    campaign_conversation_runner: Callable[..., tuple[str, dict[str, object] | None, str | None]] | None = None,
    agent_product_store: agent_product_api.ProductStore | None = None,
    agent_offer_store: agent_offer_api.OfferAdditionStore | None = None,
    agent_offer_reader: agent_offer_api.HotmartCatalogReader | None = None,
    template_media_store: template_media_api.TemplateMediaStore | None = None,
    template_media_probe: template_media_api.MediaProbe | None = None,
    template_media_fetch: Callable[[str, str], Awaitable[tuple[Any, bytes | None]]] | None = None,
    template_media_recheck_store: flow_change_api.FlowChangeStore | None = None,
    live_knowledge_store: live_knowledge_api.KnowledgeStore | None = None,
    knowledge_harness_runner: knowledge_harness.HarnessRunner | None = None,
    bulk_send_store: flow_change_api.BulkSendStore | None = None,
    agent_pause_store: agent_global_pause.PauseStore | None = None,
    contact_export_store: contact_export.ContactExportStore | None = None,
    flow_approval_store: flow_approval.ApprovalStore | None = None,
    flow_approval_oidc: flow_approval.SlackIdTokenClient | None = None,
    meta_templates_client: MetaTemplatesClient | None = None,
    meta_template_status_store: TemplateStatusStore | None = None,
    meta_enforcement_transport: httpx.AsyncBaseTransport | None = None,
    hotmart_club_reader: HotmartClubReader | None = None,
) -> FastAPI:
    configure_bridge_event_log()  # los info revisados, al log (E-084)
    # G1-06 E3 (instance-offer-additions-v1): con AGENT_OFFER_ADDITIONS_ENABLED,
    # la capa de ofertas sumadas va colgada del binding principal (y de cada
    # producto, ProductRoutes.build) antes de que nada lea la config. Apagado,
    # la config es la de siempre (overlay=None) y nada lee la capa.
    offer_overlay: OfferOverlay | None = None
    if settings.agent_offer_additions_enabled:
        offer_overlay = OfferOverlay()
        settings = dataclass_replace(
            settings,
            commercial_ally_config=dataclass_replace(
                settings.commercial_ally_config, overlay=offer_overlay
            ),
        )
    boolean_fields = [
        field
        for field in dataclass_fields(settings)
        if field.type in (bool, "bool")
    ]
    invalid_boolean_fields = sorted(
        field.name
        for field in boolean_fields
        if type(getattr(settings, field.name)) is not bool
    )
    if invalid_boolean_fields:
        raise ValueError(
            "Settings boolean fields must be bool: "
            + ", ".join(invalid_boolean_fields)
        )
    payment_link_config = PaymentLinkConfig(
        tracking_fields=settings.payment_link_tracking_fields,
        tracking_prefix=settings.payment_link_tracking_prefix,
        max_age_seconds=settings.payment_link_max_age_seconds,
    )
    if settings.payment_link_enabled and not all((
        settings.chatwoot_cut_b_admission_enabled,
        settings.chatwoot_cut_b_agent_enabled,
        settings.automated_replies_enabled,
        settings.chatwoot_scoped_inbound_senders_enabled,
    )):
        raise ValueError(
            "PAYMENT_LINK_ENABLED requires scoped Cut B admission, agent and replies"
        )
    explicit_manifest_runtime = settings.commercial_ally_manifest_path is not None
    if settings.instance_manifest is not None:
        _validate_instance_manifest_gates(settings)
    elif settings.commercial_knowledge is not None:
        raise ValueError("commercial knowledge requires an instance manifest")
    medication_subject_re = _MEDICATION_GUIDANCE_SUBJECT_RE
    medication_action_re = _MEDICATION_GUIDANCE_ACTION_RE
    instance_readiness: dict[str, str] = {}
    if settings.instance_manifest is not None:
        medication_subject_re = _stem_pattern(
            settings.instance_manifest.sensitive_subjects
        )
        medication_action_re = _stem_pattern(
            settings.instance_manifest.sensitive_actions
        )
        instance_readiness = {
            "instance_ally": settings.instance_manifest.ally_ref,
            "instance_product_version": settings.instance_manifest.product_version,
        }
        if settings.ghl_precheckout_adapter_enabled:
            # Cuantos formularios admite, sin exponer sus ids. Solo con el
            # flag prendido: apagado, el payload de /ready no cambia.
            instance_readiness["ghl_precheckout_adapter"] = (
                f"enabled:{len(settings.instance_manifest.ghl_form_ids)}-forms"
            )
            # landing_por_formulario: el modo y cuantos formularios declara.
            # Sin la clave, el payload de /ready no cambia.
            form_landings = settings.instance_manifest.ghl_form_landings
            if form_landings is not None:
                instance_readiness["ghl_form_landings"] = (
                    f"{form_landings.mode}:{len(form_landings.landing_by_form)}"
                )
        # El riesgo del adaptador cuelga de [adaptadores.ghl] y no del flag
        # (las intenciones que admitio siguen en la base con el flag apagado).
        # La clave aparece solo cuando aplica: sin la seccion y sin un flujo
        # que use intenciones, el payload de /ready no cambia.
        if settings.automation_expert_read_enabled:
            # La activacion se verifica por presencia, sin token y sin datos.
            instance_readiness["automation_expert_read"] = "enabled"
        if settings.automation_expert_change_enabled:
            instance_readiness["automation_expert_change"] = "enabled"
        if settings.automation_expert_chatwoot_enabled:
            instance_readiness["automation_expert_chatwoot"] = "enabled"
        if settings.flow_approval_enabled:
            instance_readiness["flow_approval"] = "enabled"
        if settings.meta_templates_enabled:
            instance_readiness["meta_templates"] = "enabled"
        if settings.meta_templates_chat_submit_enabled:
            instance_readiness["meta_templates_chat_submit"] = "enabled"
        if settings.bulk_send_enabled:
            # El masivo por el AE (encargo 6): solo con el flag; apagado, el
            # payload de /ready no cambia.
            instance_readiness["bulk_send"] = "enabled"
        if settings.contact_export_enabled:
            # 1.3: solo con el flag; apagado, el payload de /ready no cambia.
            instance_readiness["contact_export"] = "enabled"
        if settings.own_forms_enabled:
            # own-forms-v1: solo con el flag; apagado, el payload no cambia.
            instance_readiness["own_forms"] = (
                f"enabled:{len(settings.instance_manifest.own_forms)}"
            )
        if settings.own_forms_registration_flow_enabled:
            # 4.3 (D-43.4): solo con el flag; apagado, el payload no cambia.
            # Con un flag del motor apagado, inerte (el registro va como hoy).
            # 4.3 segunda parte (D-43.11): con los cuatro, confirma por el motor nativo; sin el archivo
            # de la salud de Meta, ninguna confirmacion sale (sin_salud).
            missing = _own_forms_registration_missing(settings)
            instance_readiness["own_forms_registration"] = (
                "inerte:" + ",".join(missing)
                if missing
                else "confirma:"
                + str(sum(form.is_registration for form in settings.instance_manifest.own_forms))
                + (
                    ""
                    if settings.own_forms_registration_meta_health_path
                    else ":sin_salud"
                )
            )
        if settings.own_forms_registration_reminder_enabled:
            # T6: solo con el flag; apagado, el payload no cambia. Sin el archivo de la salud de Meta, todo
            # recordatorio se difiere hasta que no sirve (fail-closed): sin_salud.
            reminder_missing = _own_forms_registration_reminder_missing(settings)
            instance_readiness["own_forms_registration_reminder"] = (
                "inerte:" + ",".join(reminder_missing)
                if reminder_missing
                else "recuerda"
                + (
                    ""
                    if settings.own_forms_registration_meta_health_path
                    else ":sin_salud"
                )
            )
        if settings.own_forms_ghl_contact_upsert_enabled:
            # own-forms-ghl-contact-v1: solo con el flag; apagado, el payload no cambia.
            # ``enabled:<formularios con ghl_contacto>`` o ``inerte:<lo que falta>``. Nunca el token.
            ghl_contact_missing = _own_forms_ghl_contact_missing(settings)
            instance_readiness["own_forms_ghl_contact"] = (
                "inerte:" + ",".join(ghl_contact_missing)
                if ghl_contact_missing
                else "enabled:"
                + str(
                    sum(
                        form.ghl_contact is not None
                        for form in settings.instance_manifest.own_forms
                    )
                )
            )
        ghl_adapter_risk = _ghl_adapter_risk_readiness(settings.instance_manifest)
        if ghl_adapter_risk is not None:
            instance_readiness["ghl_adapter_risk"] = ghl_adapter_risk
        _log_ghl_adapter_risk(settings.instance_manifest)
    if settings.commercial_knowledge is not None:
        instance_readiness["commercial_knowledge"] = (
            f"v{settings.commercial_knowledge.version}:"
            f"{settings.commercial_knowledge.rendered_sha256}"
        )
    portable_dynamic_recipient = (
        explicit_manifest_runtime
        and (
            settings.portable_hotmart_recovery_enabled
            or settings.portable_hotmart_payment_failure_enabled
            # El primer contacto del formulario tambien le escribe a quien
            # dice la base y no a un JID fijo: sin esto el dispatcher directo
            # no recibe el binding ni arranca.
            or settings.portable_precheckout_first_contact_enabled
            # El primer contacto nativo (E-252), igual: sin esto, apagar el
            # flag del legado dejaria al nativo sin destinatario.
            or settings.flow_engine_native_intent_enabled
            # La ficha le escribe a quien la genero, como el pago fallido.
            or settings.portable_hotmart_payment_slip_enabled
        )
    )
    portable_runtime = (
        explicit_manifest_runtime
        or settings.commercial_ally_config != JOHANNA_COMMERCIAL_ALLY
    )
    # Los segmentos por etiqueta (E-311): None con el flag apagado, y entonces
    # ni se leen las etiquetas para esto.
    segment_catalog = (
        settings.agent_segment_catalog if settings.agent_segments_enabled else None
    )
    # E-355 (agent-campaigns-v1): con el flag, el catalogo que usan el turno, el
    # link y los frenos del cupon suma la campana publicada de la base, con cache
    # corta. Apagado no se crea nada. La fila se lee recien en el arranque.
    agent_campaigns_context: agent_campaigns.CampaignContext | None = None
    agent_campaign_live: agent_campaigns.LiveSegmentCatalog | None = None
    if settings.agent_campaigns_enabled:
        agent_campaign_api.check_settings(settings)
        assert settings.instance_manifest is not None
        assert settings.commercial_knowledge is not None
        assert settings.agent_segment_catalog is not None
        campaign_manifest = settings.instance_manifest
        agent_campaigns_context = agent_campaigns.CampaignContext(
            manifest=campaign_manifest,
            base=settings.commercial_knowledge,
            manifest_catalog=settings.agent_segment_catalog,
            offer_link_enabled=settings.agent_campaign_offer_link_enabled,
            phases_enabled=settings.agent_campaign_phases_enabled,
            label_entry_enabled=settings.flow_chosen_labels_enabled,
            offer_overlay=offer_overlay,
            reserved_macros=frozenset(
                macro
                for macro in (
                    settings.chatwoot_pause_macro_id,
                    settings.chatwoot_resume_macro_id,
                    settings.chatwoot_opt_out_macro_id,
                    settings.chatwoot_client_label_macro_id,
                )
                if macro is not None
            ),
        )

        async def _fetch_live_campaigns() -> dict[str, object]:
            assert shared_supabase is not None
            return await shared_supabase.get_live_agent_campaigns(
                {
                    "tenant_ref": campaign_manifest.tenant_ref,
                    "ally_ref": campaign_manifest.ally_ref,
                }
            )

        async def _fetch_campaign_rests() -> dict[str, object]:
            # 4.8: las pausadas y las terminadas con bloque minimo. Solo con el flag de fases.
            assert shared_supabase is not None
            return await shared_supabase.get_agent_campaign_rests(
                {
                    "tenant_ref": campaign_manifest.tenant_ref,
                    "ally_ref": campaign_manifest.ally_ref,
                }
            )

        async def _announce_campaign_not_served(key: str, reason: str) -> None:
            # Una sola vez por campana y motivo. Sin conector de Slack queda el
            # warning del log, /ready y la pagina.
            if slack_runtime is None:
                return
            await slack_runtime.producer.admit(
                flow_approval.approval_notice(
                    event_code=flow_approval.NOTICE_PAUSED,
                    what=f"campana_no_servida_{reason}"[:60],
                    flow_key=key,
                    user_id="sistema",
                    key=f"{key}:{reason}",
                    occurred_at=datetime.now(UTC),
                )
            )

        agent_campaign_live = agent_campaigns.LiveSegmentCatalog(
            context=agent_campaigns_context,
            fetch=_fetch_live_campaigns,
            notify=_announce_campaign_not_served,
            fetch_rests=(
                _fetch_campaign_rests if settings.agent_campaign_phases_enabled else None
            ),
        )
        segment_catalog = agent_campaign_live
    # 5.4 (agent-global-pause-v1): con el flag, las pausas vivas del agente,
    # leidas de la base con cache corta y lo ultimo bueno si no contesta.
    # Apagado no se crea nada y el turno es el de siempre.
    agent_pause_live: agent_global_pause.LivePauses | None = None
    agent_pause_instance: dict[str, str] = {}
    if settings.agent_global_pause_enabled:
        agent_global_pause.check_settings(settings)
        assert settings.instance_manifest is not None
        agent_pause_instance = {
            "tenant_ref": settings.instance_manifest.tenant_ref,
            "ally_ref": settings.instance_manifest.ally_ref,
        }

        async def _fetch_live_pauses() -> dict[str, object]:
            assert shared_supabase is not None
            return await shared_supabase.get_live_agent_global_pauses(
                agent_pause_instance
            )

        agent_pause_live = agent_global_pause.LivePauses(fetch=_fetch_live_pauses)
    # F1 (meta-enforcement-brakes-v1): con el flag, el estado de los frenos ante
    # Meta, leido de la base con lo ultimo bueno si no contesta. Apagado no se
    # crea nada y ningun envio cambia.
    meta_enforcement_live: meta_enforcement.LiveEnforcement | None = None
    meta_enforcement_store: meta_enforcement.EnforcementStore | None = None
    meta_enforcement_instance: dict[str, str] = {}
    if settings.meta_enforcement_brakes_enabled:
        meta_enforcement.check_settings(settings)
        assert settings.instance_manifest is not None
        assert settings.meta_waba_id is not None
        meta_enforcement_instance = {
            "tenant_ref": settings.instance_manifest.tenant_ref,
            "ally_ref": settings.instance_manifest.ally_ref,
        }
        meta_enforcement_store = meta_enforcement.EnforcementStore(
            base_url=settings.supabase_base_url or "",
            db_key=settings.supabase_service_role_key or "",
            transport=meta_enforcement_transport,
        )
        enforcement_waba = settings.meta_waba_id

        async def _fetch_meta_enforcement() -> dict[str, object]:
            assert meta_enforcement_store is not None
            return await meta_enforcement_store.get_state(
                meta_enforcement_instance, waba_id=enforcement_waba
            )

        meta_enforcement_live = meta_enforcement.LiveEnforcement(fetch=_fetch_meta_enforcement)
    # 5.3 de Z1 (agent-temporary-instruction-v1): con el flag, la instruccion
    # publicada de la base, con cache corta. Apagado no se crea nada y ningun
    # turno cambia. La fila se lee recien en el arranque.
    temporary_instruction_live: temporary_instruction.LiveTemporaryInstruction | None = None
    if settings.agent_temporary_instruction_enabled:
        temporary_instruction_api.check_settings(settings)
        assert settings.instance_manifest is not None
        instruction_manifest = settings.instance_manifest

        async def _fetch_live_temporary_instruction() -> dict[str, object]:
            assert shared_supabase is not None
            return await shared_supabase.get_live_agent_temporary_instruction(
                {
                    "tenant_ref": instruction_manifest.tenant_ref,
                    "ally_ref": instruction_manifest.ally_ref,
                }
            )

        temporary_instruction_live = temporary_instruction.LiveTemporaryInstruction(
            fetch=_fetch_live_temporary_instruction,
            time_zone=instruction_manifest.time_zone,
        )
    # Un binding por producto (paso 2c): el principal es el que ya carga el
    # bridge; con un solo producto es la unica ruta.
    commercial_ally_routes = ProductRoutes.build(
        settings.commercial_ally_config, settings.instance_manifest
    )
    # Candado del binding v1 de ATT1 (COMMERCIAL_ALLY_CONFIG_PATH con
    # tenant_ref "att1", 2026-09-04). Con el manifiesto v2 no dispara: ahi
    # tenant_ref es "lancemos" y ally_ref "att1". Para ATT1 v2 el efecto final
    # de Meta lo cortan META_FINAL_EFFECT_ENABLED (que con manifiesto exige el
    # modo directo, _validate_approved_template_direct) y, en la base, el
    # estado del piloto, la cohorte y los topes. No se pasa a ally_ref a
    # proposito: dejaria a ATT1 v2 sin poder abrir nunca el efecto final
    # (docs/contracts/approved-template-direct-dispatch-v1.md).
    if (
        settings.commercial_ally_config.tenant_ref == "att1"
        and settings.meta_final_effect_enabled
    ):
        raise ValueError("ATT1 final Meta effect must remain disabled")
    if portable_runtime:
        enabled_unported = sorted(
            field.name
            for field in boolean_fields
            if getattr(settings, field.name) is True
            and (
                not explicit_manifest_runtime
                or field.name not in PORTABLE_RUNTIME_BOOLEAN_CAPABILITIES
            )
        )
        if settings.hotmart_hottok is not None and not (
            explicit_manifest_runtime
            and settings.portable_hotmart_purchase_stop_enabled
        ):
            enabled_unported.append("hotmart_hottok")
        if enabled_unported:
            raise ValueError(
                "ATT1 runtime capabilities are not portable: "
                + ", ".join(enabled_unported)
            )
    if settings.chatwoot_scoped_inbound_senders_enabled and (
        settings.chatwoot_account_id
        != settings.commercial_ally_config.chatwoot_account_id
        or settings.chatwoot_inbox_id
        != settings.commercial_ally_config.chatwoot_inbox_id
        or settings.chatwoot_cut_b_scope_key
        != settings.commercial_ally_config.inbound_scope_key
        or settings.chatwoot_cut_b_scope_version
        != settings.commercial_ally_config.inbound_scope_version
    ):
        raise ValueError(
            "CHATWOOT_SCOPED_INBOUND_SENDERS_ENABLED must match commercial ally "
            "inbound scope"
        )
    if settings.chatwoot_scoped_inbound_senders_enabled and not all((
        settings.chatwoot_cut_b_admission_enabled,
        settings.chatwoot_cut_b_agent_enabled,
        settings.automated_replies_enabled,
        settings.chatwoot_durable_opt_out_enabled,
        settings.chatwoot_human_pause_enabled,
        settings.human_handoff_admission_enabled,
        settings.human_handoff_projection_enabled,
    )):
        raise ValueError(
            "CHATWOOT_SCOPED_INBOUND_SENDERS_ENABLED requires all stop and "
            "handoff gates"
        )
    if settings.chatwoot_post_inbound_discount_planning_enabled:
        if settings.chatwoot_cut_b_agent_enabled:
            raise ValueError(
                "post-inbound discount planning cannot enable the Cut B agent"
            )
        if not explicit_manifest_runtime:
            raise ValueError(
                "post-inbound discount planning requires an explicit commercial "
                "ally manifest"
            )
        if (
            settings.instance_manifest is None
            and settings.commercial_ally_config.tenant_ref != "att1"
        ):
            raise ValueError(
                "post-inbound discount planning is restricted to ATT1"
            )
        if not all((
            settings.chatwoot_cut_b_admission_enabled,
            settings.supabase_base_url,
            settings.supabase_service_role_key,
            settings.commercial_ally_discount_policy_key,
            settings.commercial_ally_discount_policy_version,
        )):
            raise ValueError(
                "post-inbound discount planning requires Cut B, Supabase, and an "
                "exact discount policy"
            )
        if settings.commercial_ally_discount_policy_version is None or (
            settings.commercial_ally_discount_policy_version < 1
        ):
            raise ValueError(
                "COMMERCIAL_ALLY_DISCOUNT_POLICY_VERSION must be positive"
            )
        if (
            settings.chatwoot_account_id,
            settings.chatwoot_inbox_id,
            settings.chatwoot_cut_b_scope_key,
            settings.chatwoot_cut_b_scope_version,
        ) != (
            settings.commercial_ally_config.chatwoot_account_id,
            settings.commercial_ally_config.chatwoot_inbox_id,
            settings.commercial_ally_config.inbound_scope_key,
            settings.commercial_ally_config.inbound_scope_version,
        ):
            raise ValueError(
                "post-inbound discount planning must match commercial ally scope"
            )
    if (
        settings.johanna_abandonment_one_shot_enabled
        and settings.johanna_abandonment_hotmart_auto_enabled
    ):
        raise ValueError(
            "Johanna manual one-shot and Hotmart auto-trigger are mutually exclusive"
        )
    if settings.johanna_abandonment_one_shot_enabled and (
        settings.johanna_abandonment_one_shot_token is None
        or len(settings.johanna_abandonment_one_shot_token) < 32
    ):
        raise ValueError(
            "JOHANNA_ABANDONMENT_ONE_SHOT_TOKEN must contain at least 32 characters"
        )
    if settings.operator_correlation_read_enabled and (
        settings.operator_correlation_read_token is None
        or len(settings.operator_correlation_read_token) < 32
    ):
        raise ValueError(
            "OPERATOR_CORRELATION_READ_TOKEN must contain at least 32 characters"
        )
    if settings.operator_correlation_read_enabled and (
        settings.operator_correlation_tenant_ref is None
        or settings.operator_correlation_funnel_ref is None
    ):
        raise ValueError(
            "operator correlation tenant and funnel scope must be configured"
        )
    if settings.operator_correlation_write_enabled and (
        not settings.operator_correlation_read_enabled
        or settings.operator_correlation_write_token is None
        or len(settings.operator_correlation_write_token) < 32
        or settings.operator_correlation_actor_ref is None
        or re.fullmatch(
            r"[a-z0-9][a-z0-9._-]{1,63}",
            settings.operator_correlation_actor_ref,
        )
        is None
    ):
        raise ValueError(
            "operator correlation writes require reads, a write token, and actor ref"
        )
    try:
        validate_actor_prefix(settings.operator_correlation_actor_prefix)
    except InvalidCorrelationResolution as exc:
        raise ValueError(
            "OPERATOR_CORRELATION_ACTOR_PREFIX must be a valid actor ref"
        ) from exc
    if settings.operator_correlation_write_enabled and hmac.compare_digest(
        settings.operator_correlation_write_token or "",
        settings.operator_correlation_read_token or "",
    ):
        raise ValueError("operator correlation read and write tokens must differ")
    if settings.lead_precheckout_enabled and settings.lead_precheckout_secret is None:
        raise ValueError("LEAD_PRECHECKOUT_SECRET is required")
    if settings.lead_precheckout_max_age_seconds < 1:
        raise ValueError("LEAD_PRECHECKOUT_MAX_AGE_SECONDS must be positive")
    if settings.lead_precheckout_enabled and any(
        not value
        for value in (
            settings.lead_precheckout_site,
            settings.lead_precheckout_landing_id,
            settings.lead_precheckout_offer_code,
        )
    ):
        raise ValueError("lead precheckout scope must be complete")
    if settings.lead_precheckout_enabled and (
        settings.lead_precheckout_site,
        settings.lead_precheckout_landing_id,
        settings.lead_precheckout_offer_code,
    ) != (
        settings.commercial_ally_config.lead_site,
        settings.commercial_ally_config.lead_landing_id,
        settings.commercial_ally_config.offer_code,
    ):
        raise ValueError("lead precheckout scope must match commercial ally config")
    if settings.ghl_precheckout_adapter_enabled:
        # Todo condicionado al flag: apagado (Johanna, y ATT1 hasta prenderlo)
        # no se evalua nada, ni siquiera un token ausente contra otro secreto
        # ausente.
        if settings.instance_manifest is None:
            raise ValueError(
                "GHL_PRECHECKOUT_ADAPTER_ENABLED requires an instance manifest"
            )
        adapter_token = settings.ghl_precheckout_adapter_token
        if adapter_token is None or len(adapter_token) < 32:
            raise ValueError(
                "GHL_PRECHECKOUT_ADAPTER_TOKEN must contain at least 32 characters"
            )
        # Cualquier usuario de la subcuenta de GHL lee este token en el workflow:
        # igual a otro valor de la configuracion, le daria esa otra autoridad (el
        # token del primer contacto manda mensajes). Se compara contra todos los
        # textos de Settings, no contra una lista de nombres que envejece.
        clashing = sorted(
            field.name
            for field in dataclass_fields(settings)
            if field.name != "ghl_precheckout_adapter_token"
            and isinstance(value := getattr(settings, field.name), str)
            and hmac.compare_digest(
                adapter_token.encode("utf-8", "surrogatepass"),
                value.encode("utf-8", "surrogatepass"),
            )
        )
        if clashing:
            raise ValueError(
                "GHL_PRECHECKOUT_ADAPTER_TOKEN must differ from every other secret "
                "and value of the bridge configuration; it equals "
                + ", ".join(clashing)
            )
    if settings.automation_expert_read_enabled:
        # automation-expert-read-v1, «Clave propia» y «El flag»: la marca de
        # instancia sale del manifiesto, y el token es distinto de todo otro
        # valor de la configuracion. Igual a otro secreto, quien tiene ese
        # secreto (Hotmart, por ejemplo) leeria la historia de cualquier lead.
        if settings.instance_manifest is None:
            raise ValueError(
                "AUTOMATION_EXPERT_READ_ENABLED requires an instance manifest"
            )
        expert_token = settings.automation_expert_read_token
        if expert_token is None or len(expert_token) < 32:
            raise ValueError(
                "AUTOMATION_EXPERT_READ_TOKEN must contain at least 32 characters"
            )
        expert_clashing = sorted(
            field.name
            for field in dataclass_fields(settings)
            if field.name != "automation_expert_read_token"
            and isinstance(value := getattr(settings, field.name), str)
            and hmac.compare_digest(
                expert_token.encode("utf-8", "surrogatepass"),
                value.encode("utf-8", "surrogatepass"),
            )
        )
        if expert_clashing:
            raise ValueError(
                "AUTOMATION_EXPERT_READ_TOKEN must differ from every other secret "
                "and value of the bridge configuration; it equals "
                + ", ".join(expert_clashing)
            )
        if not re.fullmatch(
            r"[a-z0-9][a-z0-9-]{0,127}", settings.agent_provenance_scope_ref
        ):
            raise ValueError(
                "AGENT_PROVENANCE_SCOPE_REF must be a slug for the automation "
                "expert read"
            )
    # flow-change-cycle-v1: manifiesto, Supabase, la lectura prendida, la clave
    # del plugin distinta de todo y el JWT del rol (nunca la key de service_role).
    flow_change_api.check_settings(settings)
    # automation-expert-chatwoot-v1: las rutas de cambio prendidas, la clave de
    # control y la cuenta de Chatwoot igual a la del manifiesto.
    automation_expert_chatwoot.check_settings(settings)
    # flow-change-cycle-v1 1.9.0: la pagina de aprobacion exige su app de
    # Slack, la lista, el secreto de la sesion y el JWT de su rol.
    flow_approval.check_settings(settings)
    # F-146: las solicitudes de plantilla exigen las rutas del agente y la pagina.
    template_request_api.check_settings(settings)
    template_chat_submit.check_settings(settings)
    # E-355: las campanas exigen las rutas del agente, la pagina y la entrada.
    agent_campaign_api.check_settings(settings)
    # 5.3 de Z1: la instruccion temporal exige las rutas del agente y la pagina.
    temporary_instruction_api.check_settings(settings)
    # 4.8: las fases exigen las campanas.
    agent_campaign_api.check_phases_settings(settings)
    # E-569: los productos del AE exigen sus rutas y el manifiesto.
    agent_product_api.check_settings(settings)
    # E-684: las ofertas sumadas por el AE exigen la lectura de Hotmart, sus rutas, la pagina y el manifiesto.
    agent_offer_api.check_settings(settings)
    # G1-17 E3: el medio por plantilla exige las rutas del agente, la pagina y el manifiesto.
    template_media_api.check_settings(settings)
    template_media_api.check_media_settings(settings)

    # G1-17 E5 (META_TEMPLATES_MEDIA_ENABLED): el medio del encabezado de una
    # plantilla nueva. El AE lo lee con su clave (la vista del medio, para la
    # burbuja y el pedido); al mandar, la pagina lo baja de nuevo con
    # _template_media_fetch. Apagados, nadie los llama.
    async def _template_request_header_media(
        instance: Mapping[str, str], media_id: str,
    ) -> Mapping[str, Any]:
        store = template_media_store or template_media_api.TemplateMediaStore(
            base_url=settings.supabase_base_url or "",
            db_key=settings.automation_expert_change_db_key or "",
        )
        return await store.get_media(instance, media_id)

    async def _template_media_fetch(url: str, media_type: str) -> tuple[Any, bytes | None]:
        if template_media_fetch is not None:
            return await template_media_fetch(url, media_type)
        return await header_media_probe.fetch_media(url, media_type)
    # 4.9: el juez por el AE exige las campanas, la base, el SOUL y la clave del modelo.
    campaign_judge_api.check_settings(settings)
    # 4.9 parte 2: probarla conversando exige el juez y el modelo del agente.
    campaign_conversation.check_settings(settings)
    # 5.5 parte 2: el arnes F-055 exige el conocimiento vivo, el SOUL, los casos y el modelo.
    knowledge_harness.check_settings(settings)
    # Encargo 6 del masivo: las rutas del agente, la pagina (el link de la
    # lista) y la base con service_role.
    flow_change_api.check_bulk_send_settings(settings)
    # 1.3: exportar contactos exige lo mismo que el masivo.
    contact_export.check_settings(settings)
    pilot_fields = (
        (settings.pilot_scope_key, "LANCEMOS_PILOT_SCOPE_KEY"),
        (settings.pilot_scope_version, "LANCEMOS_PILOT_SCOPE_VERSION"),
        (settings.pilot_tenant_key, "LANCEMOS_PILOT_TENANT_KEY"),
        (settings.pilot_channel_provider, "LANCEMOS_PILOT_CHANNEL_PROVIDER"),
        (settings.pilot_channel_account_ref, "LANCEMOS_PILOT_CHANNEL_ACCOUNT_REF"),
    )
    if settings.pilot_boundary_enabled:
        for value, name in pilot_fields:
            if value is None or value == "":
                raise ValueError(f"{name} is required when pilot boundary is enabled")
        if settings.pilot_scope_version is None or settings.pilot_scope_version < 1:
            raise ValueError("LANCEMOS_PILOT_SCOPE_VERSION must be positive")
    if settings.dispatcher_outbound_enabled and not settings.pilot_boundary_enabled:
        raise ValueError(
            "DURABLE_OUTBOUND_ENABLED requires LANCEMOS_PILOT_BOUNDARY_ENABLED"
        )
    _validate_hotmart_capture(settings)
    validate_payment_link_coupon_code(settings.payment_link_coupon_code)
    _validate_precheckout_first_contact(settings)
    _validate_payment_slip_first_contact(settings)
    _validate_payment_failure_own_scope(settings)
    _validate_payment_failure_followup(settings)
    _validate_recovery_coupon_by_reply(settings)
    _validate_agent_customer_status(settings)
    _validate_agent_segments(settings)
    _validate_flow_engine(settings)
    _validate_flow_engine_native_intent(settings)
    _validate_flow_engine_native_personal_coupon(settings)
    waba_template = _waba_template_config(settings)
    _validate_approved_template_direct(
        settings,
        waba_template=waba_template,
        portable_dynamic_recipient=portable_dynamic_recipient,
        portable_runtime=portable_runtime,
    )
    # G1-17 E4 (template-header-media-v1): la capa viva de medios por plantilla.
    # Los medios publicados de la bandeja, con la clave de service_role, quedan en
    # memoria y los lee header_media_for despues del manifiesto (que manda). Un
    # video cuenta solo con TEMPLATE_VIDEO_HEADER_ENABLED. Apagado, None: el
    # WhatsAppTemplateConfig es el de siempre y nadie llama a la base.
    header_media_refresher: header_media_layer.HeaderMediaLayerRefresher | None = None
    if (settings.template_media_layer_enabled and settings.instance_manifest is not None
            and settings.supabase_base_url and settings.supabase_service_role_key):
        layer_manifest = settings.instance_manifest
        layer_store = template_media_recheck_store or flow_change_api.FlowChangeStore(
            base_url=settings.supabase_base_url,
            db_key=settings.supabase_service_role_key,
        )

        async def _resolve_template_media() -> object:
            return await layer_store._rpc("resolve_template_header_media_v1", {
                "p_instance": {"tenant_ref": layer_manifest.tenant_ref, "ally_ref": layer_manifest.ally_ref},
                "p_inbox_id": layer_manifest.chatwoot_inbox_id,
            })

        header_media_refresher = header_media_layer.HeaderMediaLayerRefresher(
            layer=header_media_layer.HeaderMediaLayer(),
            resolve=_resolve_template_media,
            allow_video=settings.template_video_header_enabled,
        )
        if waba_template is not None:
            waba_template = dataclass_replace(waba_template, media_layer=header_media_refresher.layer)
    template_media_formats: frozenset[str] = (
        frozenset({"IMAGE", *(("VIDEO",) if settings.template_video_header_enabled else ())})
        if header_media_refresher is not None else frozenset()
    )

    def _template_media_names() -> tuple[frozenset[str], frozenset[str]]:
        manifest_images = (settings.instance_manifest.template_image_names
                           if settings.instance_manifest is not None else frozenset())
        return header_media_layer.names_by_format(
            header_media_refresher.layer if header_media_refresher is not None else None, manifest_images)
    pilot_boundary = (
        PilotBoundaryConfig(
            scope_key=settings.pilot_scope_key,  # type: ignore[arg-type]
            scope_version=settings.pilot_scope_version,  # type: ignore[arg-type]
            tenant_key=settings.pilot_tenant_key,  # type: ignore[arg-type]
            channel_provider=settings.pilot_channel_provider,  # type: ignore[arg-type]
            channel_account_ref=settings.pilot_channel_account_ref,  # type: ignore[arg-type]
        )
        if settings.pilot_boundary_enabled
        else None
    )
    # Con [adaptadores.ghl] y sin la aceptacion escrita del riesgo, el scope
    # del piloto no puede tener una audiencia con consentimiento: se lee de la
    # base en el arranque (lifespan, antes de cualquier worker) y en /ready.
    # Con la aceptacion, o sin la seccion, no se lee nada.
    ghl_adapter_audience_gate = (
        pilot_boundary is not None
        and settings.instance_manifest is not None
        and bool(settings.instance_manifest.ghl_form_ids)
        and settings.instance_manifest.ghl_risk_acceptance is None
    )
    # El scope del primer contacto del formulario: otra clave y otra version,
    # el mismo tenant y el mismo canal que el de recuperacion. Solo lo lee
    # /ready; el envio resuelve el scope por el binding del caso.
    precheckout_pilot_boundary = (
        PilotBoundaryConfig(
            scope_key=settings.pilot_precheckout_scope_key,  # type: ignore[arg-type]
            scope_version=settings.pilot_precheckout_scope_version,  # type: ignore[arg-type]
            tenant_key=settings.pilot_tenant_key,  # type: ignore[arg-type]
            channel_provider=settings.pilot_channel_provider,  # type: ignore[arg-type]
            channel_account_ref=settings.pilot_channel_account_ref,  # type: ignore[arg-type]
        )
        if settings.portable_precheckout_first_contact_enabled
        else None
    )
    # El scope de la ficha (C1): otra clave y otra version, el mismo tenant y
    # el mismo canal. Lo leen el worker (planifica contra el) y /ready; el
    # envio lo autoriza contra el scope del caso.
    payment_slip_pilot_boundary = (
        PilotBoundaryConfig(
            scope_key=settings.pilot_payment_slip_scope_key,  # type: ignore[arg-type]
            scope_version=settings.pilot_payment_slip_scope_version,  # type: ignore[arg-type]
            tenant_key=settings.pilot_tenant_key,  # type: ignore[arg-type]
            channel_provider=settings.pilot_channel_provider,  # type: ignore[arg-type]
            channel_account_ref=settings.pilot_channel_account_ref,  # type: ignore[arg-type]
        )
        if settings.portable_hotmart_payment_slip_enabled
        # E-528 (C4): el scope de la ficha es del legado.
        and settings.portable_hotmart_payment_slip_legacy_enabled
        else None
    )
    # El scope propio del pago rechazado (B1, o sin las variantes con
    # PAYMENT_FAILURE_OWN_POLICY_ENABLED): otra clave y otra version, el mismo
    # tenant y el mismo canal. Lo leen el worker (planifica contra el) y
    # /ready; el envio lo autoriza contra el scope del caso.
    payment_failure_pilot_boundary = (
        PilotBoundaryConfig(
            scope_key=settings.pilot_payment_failure_scope_key,  # type: ignore[arg-type]
            scope_version=settings.pilot_payment_failure_scope_version,  # type: ignore[arg-type]
            tenant_key=settings.pilot_tenant_key,  # type: ignore[arg-type]
            channel_provider=settings.pilot_channel_provider,  # type: ignore[arg-type]
            channel_account_ref=settings.pilot_channel_account_ref,  # type: ignore[arg-type]
        )
        if (
            settings.payment_failure_variants_enabled
            or settings.payment_failure_own_policy_enabled
        )
        and settings.pilot_payment_failure_scope_key is not None
        else None
    )
    if settings.hotmart_purchase_worker_enabled and not settings.worker_enabled:
        raise ValueError(
            "HOTMART_PURCHASE_WORKER_ENABLED requires "
            "RESOLUTION_WORKER_ENABLED"
        )
    if (
        not math.isfinite(settings.chatwoot_inbound_debounce_seconds)
        or settings.chatwoot_inbound_debounce_seconds < 0
    ):
        raise ValueError(
            "CHATWOOT_INBOUND_DEBOUNCE_SECONDS must be finite and not negative"
        )
    stalled_numeric_values = (
        settings.chatwoot_stalled_monitor_interval_seconds,
        settings.chatwoot_stalled_after_seconds,
        settings.chatwoot_stalled_max_age_seconds,
        settings.chatwoot_stalled_recovery_cooldown_seconds,
    )
    if (
        not all(math.isfinite(value) for value in stalled_numeric_values)
        or settings.chatwoot_stalled_monitor_interval_seconds <= 0
        or settings.chatwoot_stalled_after_seconds < 0
        or settings.chatwoot_stalled_max_age_seconds
        < settings.chatwoot_stalled_after_seconds
        or settings.chatwoot_stalled_recovery_cooldown_seconds <= 0
        or not 1 <= settings.chatwoot_stalled_max_pages <= MAX_CONVERSATION_SCAN_PAGES
        or settings.chatwoot_stalled_max_recovery_admissions < 1
    ):
        raise ValueError("invalid stalled conversation monitor configuration")
    if (
        not math.isfinite(settings.conversation_reactivation_interval_seconds)
        or settings.conversation_reactivation_interval_seconds <= 0
        or settings.conversation_reactivation_min_age_seconds < 0
        or settings.conversation_reactivation_max_age_seconds
        < settings.conversation_reactivation_min_age_seconds
        or settings.conversation_reactivation_max < 1
        or settings.conversation_reactivation_max_sends_per_scan < 1
        or not 1
        <= settings.conversation_reactivation_max_pages
        <= MAX_CONVERSATION_SCAN_PAGES
    ):
        raise ValueError("invalid conversation reactivation configuration")
    # Mandar una plantilla de marketing es un efecto externo irreversible:
    # sin plantilla declarada, sin inbox canonico y sin el AgentBot que la
    # emite, el barredor no arranca en vez de arrancar a medias.
    if settings.conversation_reactivation_enabled and (
        settings.conversation_reactivation_template_name is None
        or settings.chatwoot_account_id is None
        or settings.chatwoot_account_id < 1
        or settings.chatwoot_inbox_id is None
        or settings.chatwoot_inbox_id < 1
        or settings.chatwoot_agent_bot_access_token is None
        or settings.agent_bot_id is None
        or (
            settings.allowed_jid is None
            and not settings.chatwoot_scoped_inbound_senders_enabled
        )
    ):
        raise ValueError(
            "CONVERSATION_REACTIVATION_ENABLED requires WABA_REACTIVATION_"
            "TEMPLATE_NAME, canonical Chatwoot ids, the agent bot and a "
            "bounded sender scope"
        )
    if (
        not math.isfinite(settings.conversation_followup_interval_seconds)
        or settings.conversation_followup_interval_seconds <= 0
        or settings.conversation_followup_min_age_seconds < 0
        or settings.conversation_followup_max_age_seconds
        < settings.conversation_followup_min_age_seconds
        or settings.conversation_followup_max_sends_per_scan < 1
        or not 1
        <= settings.conversation_followup_max_pages
        <= MAX_CONVERSATION_SCAN_PAGES
    ):
        raise ValueError("invalid conversation followup configuration")
    # El horario tiene su propio mensaje, que nombra la variable.
    _validate_conversation_followup(
        settings, explicit_manifest_runtime=explicit_manifest_runtime
    )
    _validate_meta_delivery(settings)
    _validate_handoff_wait_alerts(settings)
    _validate_native_person_cap(settings)
    _validate_purchase_reminder(settings)
    # Mandar un cupon es un efecto externo irreversible: sin plantilla, sin
    # cupon, sin producto, sin el AgentBot que la emite y sin la admision de
    # Corte B (el link sale del caso comercial que abre esa admision), el
    # barredor no arranca en vez de arrancar a medias.
    if settings.conversation_followup_enabled and (
        settings.conversation_followup_template_name is None
        or settings.conversation_followup_coupon_code is None
        or not COUPON_CODE_RE.fullmatch(settings.conversation_followup_coupon_code)
        or settings.conversation_followup_product_name is None
        or settings.chatwoot_account_id is None
        or settings.chatwoot_account_id < 1
        or settings.chatwoot_inbox_id is None
        or settings.chatwoot_inbox_id < 1
        or settings.chatwoot_agent_bot_access_token is None
        or settings.agent_bot_id is None
        or not settings.chatwoot_cut_b_admission_enabled
        or settings.supabase_base_url is None
        or settings.supabase_service_role_key is None
        or (
            settings.allowed_jid is None
            and not settings.chatwoot_scoped_inbound_senders_enabled
        )
    ):
        raise ValueError(
            "CONVERSATION_FOLLOWUP_ENABLED requires CONVERSATION_FOLLOWUP_"
            "TEMPLATE_NAME, a valid CONVERSATION_FOLLOWUP_COUPON_CODE, "
            "CONVERSATION_FOLLOWUP_PRODUCT_NAME, canonical Chatwoot ids, the "
            "agent bot, Cut B admission, Supabase and a bounded sender scope"
        )
    if settings.chatwoot_stalled_monitor_enabled and (
        not settings.chatwoot_cut_b_admission_enabled
        or not settings.chatwoot_cut_b_agent_enabled
        or not settings.automated_replies_enabled
        or settings.chatwoot_account_id is None
        or settings.chatwoot_account_id < 1
        or settings.chatwoot_inbox_id is None
        or settings.chatwoot_inbox_id < 1
        or (
            settings.allowed_jid is None
            and not settings.chatwoot_scoped_inbound_senders_enabled
        )
    ):
        raise ValueError(
            "CHATWOOT_STALLED_MONITOR_ENABLED requires active scoped Chatwoot replies"
        )
    if (
        not math.isfinite(settings.reply_part_delay_seconds)
        or settings.reply_part_delay_seconds < 0
    ):
        raise ValueError(
            "CHATWOOT_REPLY_PART_DELAY_SECONDS must be finite and not negative"
        )
    if settings.chatwoot_durable_opt_out_enabled and (
        settings.chatwoot_account_id is None
        or settings.chatwoot_account_id < 1
        or settings.chatwoot_inbox_id is None
        or settings.chatwoot_inbox_id < 1
        or settings.agent_bot_id is None
        or settings.agent_bot_id < 1
        or settings.chatwoot_opt_out_macro_id is None
        or settings.chatwoot_opt_out_macro_id < 1
        or settings.opt_out_projection_worker_id is None
    ):
        raise ValueError(
            "CHATWOOT_DURABLE_OPT_OUT_ENABLED requires canonical Chatwoot IDs"
        )
    if settings.chatwoot_cut_b_admission_enabled and (
        settings.chatwoot_account_id is None
        or settings.chatwoot_account_id < 1
        or settings.chatwoot_inbox_id is None
        or settings.chatwoot_inbox_id < 1
        or settings.chatwoot_cut_b_scope_key is None
        or re.fullmatch(
            r"[a-z0-9_-]{1,100}",
            settings.chatwoot_cut_b_scope_key,
        )
        is None
        or settings.chatwoot_cut_b_scope_version is None
        or settings.chatwoot_cut_b_scope_version < 1
        or (
            not settings.chatwoot_scoped_inbound_senders_enabled
            and re.fullmatch(
                r"[1-9][0-9]{6,14}@s\.whatsapp\.net",
                settings.allowed_jid or "",
            )
            is None
        )
        ):
        raise ValueError(
            "CHATWOOT_CUT_B_ADMISSION_ENABLED requires canonical Chatwoot IDs "
            "and scope"
        )
    if settings.chatwoot_cut_b_agent_enabled and (
        not settings.chatwoot_cut_b_admission_enabled
        or not settings.automated_replies_enabled
    ):
        raise ValueError(
            "CHATWOOT_CUT_B_AGENT_ENABLED requires Cut B admission and "
            "automated replies"
        )

    control_client = chatwoot_client
    if (
        control_client is None
        and settings.chatwoot_base_url is not None
        and settings.chatwoot_account_id is not None
        and settings.chatwoot_control_api_access_token is not None
        and settings.chatwoot_pause_macro_id is not None
    ):
        control_client = ChatwootClient(
            base_url=settings.chatwoot_base_url,
            account_id=settings.chatwoot_account_id,
            access_token=settings.chatwoot_control_api_access_token,
            allowed_jid=settings.allowed_jid,
            agent_bot_access_token=settings.chatwoot_agent_bot_access_token,
            agent_bot_id=settings.agent_bot_id,
            reply_dir=settings.reply_dir,
            pause_macro_id=settings.chatwoot_pause_macro_id,
            resume_macro_id=settings.chatwoot_resume_macro_id,
            opt_out_macro_id=settings.chatwoot_opt_out_macro_id,
            accept_attachment_without_text=(
                settings.inbound_attachment_without_text_enabled
            ),
        )
    # F1 (meta-enforcement-brakes-v1): los envios que inicia el bridge leen el
    # catalogo con las plantillas retiradas (y, congelada la instancia, todas)
    # marcadas, y no mandan una plantilla frenada. El link del agente, dentro de
    # una conversacion abierta, solo ve las retiradas. Apagado, el mismo cliente.
    initiated_control_client = control_client
    link_control_client = control_client
    if meta_enforcement_live is not None and isinstance(control_client, ChatwootClient):
        initiated_control_client = control_client.with_catalog_filter(
            meta_enforcement_live.braked_catalog,
            template_brake=meta_enforcement_live.initiated_brake,
        )
        link_control_client = control_client.with_catalog_filter(
            meta_enforcement_live.retired_catalog
        )
    # La etiqueta de producto (varios productos por aliada, pasos 2a y 2c-3b): un
    # etiquetador por producto de [[productos]] que la declare. Sin ninguno no se
    # crea nada y nada cambia.
    product_labelers: dict[str, ProductLabeler] = {}
    several_products = len(commercial_ally_routes) > 1
    for labeled_product in (
        settings.instance_manifest.products
        if settings.instance_manifest is not None
        else ()
    ):
        if labeled_product.chatwoot_label is None:
            continue
        assert labeled_product.chatwoot_label_macro_id is not None
        if control_client is None:
            raise ValueError("the product label requires Chatwoot control")
        if labeled_product.chatwoot_label_macro_id in {
            settings.chatwoot_pause_macro_id,
            settings.chatwoot_resume_macro_id,
            settings.chatwoot_opt_out_macro_id,
        }:
            # Ejecutado sobre cada conversacion, el macro de pausa pausaria el
            # inbox entero.
            raise ValueError(
                "the product label macro cannot be a pause, resume or opt-out macro"
            )
        product_labelers[labeled_product.key] = ProductLabeler(
            client=control_client,
            label=labeled_product.chatwoot_label,
            macro_id=labeled_product.chatwoot_label_macro_id,
        )

    # flow-engine-v2 (E-065): la etiqueta cliente del paso etiquetar, con el
    # mismo patron (un macro que solo suma la etiqueta, verificado antes de
    # usarlo). Solo con el motor de flujos.
    native_client_labeler: ProductLabeler | None = None
    if settings.flow_engine_enabled and settings.chatwoot_client_label_macro_id is not None:
        if control_client is None:
            raise ValueError("the client label requires Chatwoot control")
        if settings.chatwoot_client_label_macro_id in {
            settings.chatwoot_pause_macro_id,
            settings.chatwoot_resume_macro_id,
            settings.chatwoot_opt_out_macro_id,
        }:
            raise ValueError(
                "the client label macro cannot be a pause, resume or opt-out macro"
            )
        native_client_labeler = ProductLabeler(
            client=control_client,
            label="cliente",
            macro_id=settings.chatwoot_client_label_macro_id,
        )

    # E-316 (segment-labels-v1): las etiquetas de segmento, con el macro de cada
    # [[agente.segmentos]] (macro_etiqueta). Sin los dos flags, nada.
    # E-411: con AGENT_CAMPAIGN_LABEL_PATHS_ENABLED, los tres caminos leen el
    # catalogo vivo de las campanas del AE (falla cerrado sin AGENT_CAMPAIGNS_ENABLED).
    label_paths_live = None
    if settings.agent_campaign_label_paths_enabled:
        if agent_campaign_live is None:
            raise ValueError(
                "AGENT_CAMPAIGN_LABEL_PATHS_ENABLED requires AGENT_CAMPAIGNS_ENABLED"
            )
        label_paths_live = agent_campaign_live
    # Sin el flag, la llamada de siempre (sin ``live``): lo de hoy, igual.
    segment_labels_setup = (
        _segment_labels_setup(settings, control_client)
        if label_paths_live is None
        else _segment_labels_setup(settings, control_client, live=label_paths_live)
    )
    native_segment_labels = segment_labels_setup.native
    # E-321 (campaign-entry-v1): con el flag, el mismo plan suma la etiqueta de la
    # campana de la landing (o la oferta) del recorrido. Sin el flag, el de E-316.
    native_segment_labels = (
        _campaign_entry_labels(settings, control_client, native_segment_labels)
        if label_paths_live is None
        else _campaign_entry_labels(
            settings, control_client, native_segment_labels, live=label_paths_live
        )
    )
    segment_label_inheritance = segment_labels_setup.inheritance
    # E-483 (pieza PF): las ofertas de las campanas vigentes salen del mismo plan
    # de etiquetas (campaign-entry-v1 §4b) que despues etiqueta el recorrido.
    # Falla cerrado: sin la entrada por campana no hay lista ni etiqueta.
    payment_failure_by_phone_offers: Callable[[], Iterable[str]] | None = None
    if settings.flow_engine_native_payment_failure_by_phone_enabled:
        if not settings.flow_engine_enabled or not isinstance(
            native_segment_labels, _CampaignEntryLabels
        ):
            raise ValueError(
                "FLOW_ENGINE_NATIVE_PAYMENT_FAILURE_BY_PHONE_ENABLED requires "
                "FLOW_ENGINE_ENABLED and FLOW_ENGINE_CAMPAIGN_ENTRY_ENABLED"
            )
        payment_failure_by_phone_offers = native_segment_labels.campaign_offers

    async def label_products(
        conversation_id: int, keys: Iterable[str | None], *, source: str
    ) -> None:
        """Suma la etiqueta de cada producto que la declara. Nunca lanza."""
        for product_key in dict.fromkeys(keys):
            labeler = product_labelers.get(product_key) if product_key is not None else None
            if labeler is not None:
                await labeler.ensure(conversation_id, source=source)

    async def label_opened_conversation(conversation_id: int) -> None:
        # Con un solo producto, la plantilla lleva la etiqueta del principal.
        await label_products(
            conversation_id, (commercial_ally_routes.principal.key,), source="plantilla"
        )

    async def label_product_opened_conversation(
        conversation_id: int, product_name: str | None
    ) -> None:
        # Con varios productos, la del producto de la plantilla (E-350): los
        # flujos nativos de cada producto salen por el mismo sender. Lo que no
        # se puede atribuir (un nombre compartido, un envio sin nombre) va al
        # principal, como con uno solo.
        route = commercial_ally_routes.by_product_name(product_name) or commercial_ally_routes.principal
        await label_products(conversation_id, (route.key,), source="plantilla")

    # E-350: el barredor del seguimiento (legado y nativo) es del principal.
    followup_other_labels, followup_own_label = followup_product_labels(settings.instance_manifest)
    conversation_opened_hook = (
        label_opened_conversation
        if commercial_ally_routes.principal.key in product_labelers
        and len(commercial_ally_routes) == 1
        else None
    )
    product_conversation_opened_hook = (
        label_product_opened_conversation
        if product_labelers and len(commercial_ally_routes) > 1
        else None
    )
    # Lo que ve el agente de los productos (paso 2b): la lista de productos y lo
    # que hizo la persona, solo con [[productos]]. Sin eso la entrada no cambia.
    agent_products = agent_products_context(settings)
    agent_product_keys = (
        tuple(product.key for product in settings.instance_manifest.products)
        if settings.instance_manifest is not None
        else ()
    )
    configured_reply_splitter = reply_splitter
    reply_manifest_reader = HermesReplySplitter(
        base_url="",
        api_key="",
        provider="",
        model_name="",
        result_dir=settings.reply_dir / ".splits",
    )
    if settings.reply_splitter_enabled and configured_reply_splitter is None:
        if (
            settings.hermes_api_base_url is None
            or settings.hermes_api_key is None
            or settings.reply_splitter_provider is None
            or settings.reply_splitter_model_name is None
        ):
            raise ValueError("reply splitter Hermes settings are required")
        configured_reply_splitter = HermesReplySplitter(
            base_url=settings.hermes_api_base_url,
            api_key=settings.hermes_api_key,
            provider=settings.reply_splitter_provider,
            model_name=settings.reply_splitter_model_name,
            result_dir=settings.reply_dir / ".splits",
        )
    chatwoot_inbox = (
        DurableChatwootInbox(Path(settings.capture_dir) / ".work")
        if (
            shadow_processor is not None
            or control_client is not None
            or settings.chatwoot_cut_b_admission_enabled
        )
        else None
    )

    # Shared Supabase client (injected or constructed from settings).
    shared_supabase = supabase_client
    if (
        shared_supabase is None
        and settings.supabase_base_url is not None
        and settings.supabase_service_role_key is not None
    ):
        shared_supabase = SupabaseClient(
            base_url=settings.supabase_base_url,
            service_role_key=settings.supabase_service_role_key,
        )
    # G1-06 E3: con la capa, el binding se lee con la v2 (binding + sumadas en
    # una lectura) en el arranque, en /ready, cada 60 s y cuando la pagina de
    # aprobacion lo pida (app.state.offer_overlay_refresher.refresh()).
    offer_overlay_refresher: offer_overlay_module.OfferOverlayRefresher | None = None
    if offer_overlay is not None and portable_runtime and shared_supabase is not None:
        overlay_supabase = shared_supabase
        offer_overlay_refresher = offer_overlay_module.OfferOverlayRefresher(
            overlay=offer_overlay,
            configs=lambda: tuple(route.config for route in commercial_ally_routes),
            resolve=overlay_supabase.resolve_commercial_ally_runtime_binding_v2,
        )
    # G1-17 E3 (template-header-media-v1, D-g): la revision diaria del link de
    # cada medio aprobado, con la clave de service_role. Avisa al canal solo
    # cuando el estado del recheo cambia. Apagado, None: nada baja ni se llama.
    template_media_rechecker: template_media_recheck.TemplateMediaRechecker | None = None
    if (settings.template_media_layer_enabled and settings.instance_manifest is not None
            and settings.supabase_base_url and settings.supabase_service_role_key):
        recheck_manifest = settings.instance_manifest

        async def _announce_template_media(event_code: str, what: str, key_ref: str, key: str) -> None:
            if slack_runtime is None:
                return
            await slack_runtime.producer.admit(
                flow_approval.approval_notice(
                    event_code=event_code,
                    what=what,
                    flow_key=key_ref,
                    user_id="sistema",
                    key=key,
                    occurred_at=datetime.now(UTC),
                )
            )

        template_media_rechecker = template_media_recheck.TemplateMediaRechecker(
            store=template_media_recheck_store or flow_change_api.FlowChangeStore(
                base_url=settings.supabase_base_url,
                db_key=settings.supabase_service_role_key,
            ),
            instance={
                "tenant_ref": recheck_manifest.tenant_ref,
                "ally_ref": recheck_manifest.ally_ref,
            },
            inbox_id=recheck_manifest.chatwoot_inbox_id,
            probe=template_media_probe,
            notify=_announce_template_media,
        )
    # E-565 (hotmart-unknown-offers-v1): el registro de las ofertas huerfanas de
    # Hotmart, desde los tres puntos de entrada (contrato §2). Apagado, None:
    # ningun punto llama a la base y /ready no cambia.
    unknown_offer_recorder = (
        unknown_offers_module.HotmartUnknownOfferRecorder(
            shared_supabase, tenant_ref=settings.commercial_ally_config.tenant_ref
        )
        if settings.hotmart_unknown_offers_enabled and shared_supabase is not None
        else None
    )
    # E-628 (permission-registry-v1 §8): los avisos de [[permisos.avisos]] y los
    # dos conectores que escriben el permiso antes de la admision nativa.
    # Apagado, None: nada se carga ni se escribe y /ready no cambia.
    permission_connectors: permission_connectors_module.PermissionNoticeConnectors | None = None
    if settings.permission_notice_connector_enabled:
        if settings.instance_manifest is None or shared_supabase is None:
            raise ValueError(
                "PERMISSION_NOTICE_CONNECTOR_ENABLED requires INSTANCE_MANIFEST_PATH "
                "and Supabase"
            )
        permission_connectors = permission_connectors_module.PermissionNoticeConnectors(
            shared_supabase,
            tenant_ref=settings.instance_manifest.tenant_ref,
            notices=settings.instance_manifest.permission_notices,
        )
    # E-317 (campaign-inbound-entry-v1): la palabra clave y la pregunta de entrada de
    # las campanas. Sin el flag, None y el turno no lee nada nuevo.
    campaign_inbound = _campaign_inbound_entry_setup(
        settings,
        control_client,
        shared_supabase,
        reset_command=CHATWOOT_CONVERSATION_RESET_COMMAND,
        reset_confirmation=CHATWOOT_CONVERSATION_RESET_CONFIRMATION,
        campaigns_live=agent_campaign_live is not None,
    )
    if agent_campaign_live is not None and campaign_inbound is not None:
        # E-355: la campana de la base entra con su palabra clave y su pregunta,
        # con el mismo patron de etiqueta que un segmento del manifiesto.
        agent_campaign_live.bind_entry(
            campaign_inbound,
            make_labeler=lambda label, macro_id: ProductLabeler(
                client=control_client, label=label, macro_id=macro_id
            ),
        )
    # Z1 3.9 (keyword-rules-v1): las reglas de palabra clave de la base. Sin el
    # flag, None: nada se lee y el turno no cambia.
    keyword_rule_live = keyword_rules.keyword_rules_setup(
        settings,
        control_client,
        shared_supabase,
        campaign_entry=campaign_inbound,
        reset_command=CHATWOOT_CONVERSATION_RESET_COMMAND,
        reset_confirmation=CHATWOOT_CONVERSATION_RESET_CONFIRMATION,
    )
    # Z2 3.9: las claves servidas, una sola fuente para la ruta del AE, la
    # pagina y /ready (1.54.2, lo que lee el operador). None sin el flag.
    served_keyword_rule_keys = _served_keyword_rule_keys(keyword_rule_live)
    if (
        campaign_inbound is not None
        and (campaign_inbound.has_question or agent_campaign_live is not None)
        and not getattr(shadow_processor, "accepts_campaign_answers", False)
    ):
        raise ValueError(
            "CAMPAIGN_INBOUND_ENTRY_ENABLED: pregunta_entrada requires an agent "
            "processor that reads campana_respuesta"
        )
    # live-knowledge-v1 (5.5): con el flag, el conocimiento de cada turno sale
    # de la fuente viva (la version aprobada en la pagina o el archivo). Apagado,
    # None: no se lee la base y el pedido a Hermes es el de siempre.
    live_knowledge_source = _live_knowledge_setup(
        settings, shared_supabase, shadow_processor, segment_catalog
    )
    # 5.5 parte 2: el arnes F-055 sobre las versiones del conocimiento. Apagado, None.
    live_knowledge_harness = (
        (knowledge_harness_runner or knowledge_harness.default_runner(settings))
        if live_knowledge_source is not None and settings.agent_live_knowledge_harness_enabled
        else None
    )
    # La procedencia del prompt se anota si hay con que: el turno del agente
    # no depende de esto, pero sin esto el feedback no se puede atribuir a
    # una version del agente.
    if shared_supabase is not None and hasattr(
        shadow_processor, "bind_provenance_recorder"
    ):
        shadow_processor.bind_provenance_recorder(
            SupabaseTurnProvenanceRecorder(
                client=shared_supabase,
                tenant_ref=settings.agent_provenance_tenant_ref,
                scope_ref=settings.agent_provenance_scope_ref,
                bridge_release=settings.bridge_release,
            )
        )
    if (
        settings.operator_correlation_read_enabled
        or settings.operator_correlation_write_enabled
    ) and shared_supabase is None:
        raise ValueError("operator correlation access requires Supabase")
    if settings.automation_expert_read_enabled and shared_supabase is None:
        raise ValueError("automation expert read requires Supabase")
    if not settings.chatwoot_audio_transcription_enabled:
        audio_transcriber = None
    elif audio_transcriber is None:
        # El audio se baja del mismo host que la API de Chatwoot: data_url es
        # una URL firmada de Active Storage en ese host (medido el 2026-09-28).
        media_host = (
            urlparse(settings.chatwoot_base_url).hostname
            if settings.chatwoot_base_url
            else None
        )
        if settings.openrouter_api_key is None or not media_host:
            raise ValueError("audio_transcription_configuration_incomplete")
        audio_transcriber = AudioTranscriber(
            api_key=settings.openrouter_api_key,
            models=settings.audio_transcription_models,
            media_host=media_host,
            cache_dir=settings.audio_transcription_cache_dir,
        )
    if not settings.lead_first_name_inference_enabled:
        lead_first_name_client = None
    elif lead_first_name_client is None:
        if (
            shared_supabase is None
            or settings.hermes_api_base_url is None
            or settings.hermes_api_key is None
            or settings.lead_first_name_model_name is None
        ):
            raise ValueError("lead_first_name_configuration_incomplete")
        lead_first_name_client = FirstNameInferenceClient(
            base_url=settings.hermes_api_base_url,
            api_key=settings.hermes_api_key,
            model_name=settings.lead_first_name_model_name,
        )
    correlation_preresolution_worker: CorrelationPreresolutionWorker | None = None
    if settings.correlation_preresolution_enabled:
        if (
            shared_supabase is None
            or settings.hermes_api_base_url is None
            or settings.hermes_api_key is None
            or settings.correlation_preresolution_model_name is None
            or settings.correlation_preresolution_worker_id is None
        ):
            raise ValueError("correlation_preresolution_configuration_incomplete")
        correlation_preresolution_worker = CorrelationPreresolutionWorker(
            store=shared_supabase,
            model=CorrelationPreresolutionClient(
                base_url=settings.hermes_api_base_url,
                api_key=settings.hermes_api_key,
                model_name=settings.correlation_preresolution_model_name,
                prompt_version=settings.correlation_preresolution_prompt_version,
            ),
            tenant_ref=settings.commercial_ally_config.tenant_ref,
            funnel_ref=settings.commercial_ally_config.funnel_ref,
            worker_id=settings.correlation_preresolution_worker_id,
            poll_interval_seconds=(
                settings.correlation_preresolution_poll_interval_seconds
            ),
        )
    if (
        settings.slack_connector_projection_enabled
        and correlation_preresolution_worker is None
    ):
        raise ValueError(
            "Slack projection requires correlation pre-resolution"
        )
    slack_runtime_owned = False
    connector_url_configured = settings.slack_connector_base_url is not None
    connector_token_configured = settings.slack_connector_bearer_token is not None
    if connector_url_configured != connector_token_configured:
        raise ValueError("slack_connector_configuration_incomplete")
    if settings.slack_connector_projection_enabled:
        if shared_supabase is None:
            raise ValueError("Slack projection requires Supabase")
        if settings.slack_connector_worker_id is None:
            raise ValueError("SLACK_CONNECTOR_WORKER_ID is required")
        if slack_runtime is None:
            slack_runtime = create_slack_bridge_runtime(
                base_url=settings.slack_connector_base_url,
                bearer_token=settings.slack_connector_bearer_token,
                expected_tenant_ref=settings.commercial_ally_config.ally_ref,
            )
            if slack_runtime is None:
                raise ValueError("Slack projection requires connector configuration")
            slack_runtime_owned = True
    slack_projection_worker: SlackCorrelationProjectionWorker | None = None
    if settings.slack_connector_projection_enabled:
        assert shared_supabase is not None
        assert slack_runtime is not None
        assert settings.slack_connector_worker_id is not None
        slack_projection_worker = SlackCorrelationProjectionWorker(
            store=shared_supabase,
            producer=slack_runtime.producer,
            tenant_ref=settings.commercial_ally_config.tenant_ref,
            funnel_ref=settings.commercial_ally_config.funnel_ref,
            worker_id=settings.slack_connector_worker_id,
            poll_interval_seconds=settings.slack_connector_poll_interval_seconds,
            batch_size=settings.slack_connector_batch_size,
            lease_seconds=settings.slack_connector_lease_seconds,
            binding_version=(
                settings.commercial_ally_config.binding_version
                if portable_runtime
                else None
            ),
        )
    # El aviso de cada derivacion a humano (HND-001) comparte el productor del
    # conector con las correlaciones y vive detras de dos flags que ya estan en
    # true en produccion: el del conector (crea el productor) y el de la
    # proyeccion del handoff (sin el no hay derivaciones que avisar). A
    # proposito no entra en /ready: ver la nota en SlackHandoffProjectionWorker.
    slack_handoff_projection_worker: SlackHandoffProjectionWorker | None = None
    if (
        settings.slack_connector_projection_enabled
        and settings.human_handoff_projection_enabled
    ):
        assert shared_supabase is not None
        assert slack_runtime is not None
        assert settings.slack_connector_worker_id is not None
        slack_handoff_projection_worker = SlackHandoffProjectionWorker(
            store=shared_supabase,
            producer=slack_runtime.producer,
            worker_id=f"{settings.slack_connector_worker_id}:handoff",
            poll_interval_seconds=settings.slack_connector_poll_interval_seconds,
            batch_size=settings.slack_connector_batch_size,
            lease_seconds=settings.slack_connector_lease_seconds,
        )
    first_touch_sender = message_sender
    if settings.precheckout_first_touch_enabled:
        canonical_phone = allowed_phone_from_jid(settings.allowed_jid)
        if (
            shared_supabase is None
            or settings.precheckout_first_touch_token is None
            or not settings.precheckout_form_enabled
            or not settings.precheckout_test_mode_enabled
            or settings.precheckout_test_phone_e164 != (
                f"+{canonical_phone}" if canonical_phone is not None else None
            )
            or settings.pilot_channel_provider != "waba"
            or settings.chatwoot_account_id is None
            or settings.chatwoot_inbox_id is None
            or canonical_phone is None
        ):
            raise ValueError(
                "precheckout first touch requires Supabase, WABA, inbox, token, and canonical JID"
            )
        if first_touch_sender is None:
            if not isinstance(control_client, ChatwootClient):
                raise ValueError("precheckout first touch requires Chatwoot control")
            assert settings.allowed_jid is not None
            first_touch_sender = ChatwootMessageSender(
                chatwoot=initiated_control_client,
                inbox_id=settings.chatwoot_inbox_id,
                allowed_jid=settings.allowed_jid,
                template=WhatsAppTemplateConfig(
                    first_touch_name=PRECHECKOUT_FIRST_TOUCH_TEMPLATE_NAME,
                    followup_name=PRECHECKOUT_FIRST_TOUCH_TEMPLATE_NAME,
                    language="es_AR",
                    category="MARKETING",
                    first_touch_parameter="buyer_name",
                ),
            )
    delayed_precheckout_sender = message_sender
    delayed_precheckout_sender_factory = None
    if settings.precheckout_delayed_first_touch_enabled:
        if not settings.hotmart_abandonment_timer_worker_enabled:
            raise ValueError(
                "PRECHECKOUT_DELAYED_FIRST_TOUCH_ENABLED requires "
                "HOTMART_ABANDONMENT_TIMER_WORKER_ENABLED"
            )
        if (
            shared_supabase is None
            or settings.pilot_channel_provider != "waba"
            or settings.chatwoot_account_id != 1
            or settings.chatwoot_inbox_id != 9
        ):
            raise ValueError(
                "delayed precheckout first touch requires exact Supabase, "
                "WABA, account, and inbox"
            )
        if delayed_precheckout_sender is None:
            if not isinstance(control_client, ChatwootClient):
                raise ValueError(
                    "delayed precheckout first touch requires Chatwoot control"
                )
            delayed_control_client = initiated_control_client
            delayed_inbox_id = settings.chatwoot_inbox_id

            def build_delayed_precheckout_sender(
                target_phone: str,
            ) -> ChatwootMessageSender:
                return ChatwootMessageSender(
                    chatwoot=delayed_control_client,
                    inbox_id=delayed_inbox_id,
                    allowed_jid=f"{target_phone}@s.whatsapp.net",
                    template=WhatsAppTemplateConfig(
                        first_touch_name="johanna_interes_precheckout_01",
                        followup_name=None,
                        language="es_EC",
                        category="MARKETING",
                        first_touch_parameter="buyer_name_and_product",
                    ),
                )

            delayed_precheckout_sender_factory = build_delayed_precheckout_sender
    johanna_abandonment_sender = message_sender
    if (
        settings.johanna_abandonment_one_shot_enabled
        or settings.johanna_abandonment_hotmart_auto_enabled
    ):
        canonical_phone = allowed_phone_from_jid(settings.allowed_jid)
        expected_scope_version = (
            2 if settings.johanna_abandonment_hotmart_auto_enabled else 1
        )
        johanna_boundary = (
            settings.lead_precheckout_enabled,
            settings.pilot_scope_key,
            settings.pilot_scope_version,
            settings.pilot_tenant_key,
            settings.pilot_channel_provider,
            settings.pilot_channel_account_ref,
            settings.chatwoot_account_id,
            settings.chatwoot_inbox_id,
            settings.waba_first_touch_template_name,
            settings.waba_followup_template_name,
            settings.waba_template_language,
            settings.waba_template_category,
        )
        if (
            shared_supabase is None
            or (
                settings.johanna_abandonment_one_shot_enabled
                and settings.johanna_abandonment_one_shot_token is None
            )
            or (
                settings.johanna_abandonment_hotmart_auto_enabled
                and settings.hotmart_hottok is None
            )
            or (
                settings.johanna_abandonment_one_shot_enabled
                and canonical_phone is None
            )
            or johanna_boundary
            != (
                True,
                "johanna-abandonment-template-e2e",
                expected_scope_version,
                "psicologajohanna",
                "waba",
                "chatwoot-inbox:9",
                1,
                9,
                JOHANNA_ABANDONMENT_TEMPLATE_NAME,
                None,
                "es_EC",
                "MARKETING",
            )
            or waba_template is None
        ):
            raise ValueError(
                "Johanna abandonment one-shot requires exact V1.1 scope and template"
            )
        if (
            settings.johanna_abandonment_one_shot_enabled
            and johanna_abandonment_sender is None
        ):
            if not isinstance(control_client, ChatwootClient):
                raise ValueError(
                    "Johanna abandonment one-shot requires Chatwoot control"
                )
            assert settings.chatwoot_inbox_id is not None
            assert settings.allowed_jid is not None
            johanna_abandonment_sender = ChatwootMessageSender(
                chatwoot=initiated_control_client,
                inbox_id=settings.chatwoot_inbox_id,
                allowed_jid=settings.allowed_jid,
                template=waba_template,
            )
    if settings.johanna_payment_failure_outbound_enabled:
        if (
            not settings.johanna_payment_failure_hotmart_enabled
            or shared_supabase is None
            or (message_sender is None and control_client is None)
            or settings.chatwoot_account_id != 1
            or settings.chatwoot_inbox_id != 9
            or settings.pilot_channel_provider != "waba"
            or settings.pilot_channel_account_ref != "chatwoot-inbox:9"
        ):
            raise ValueError(
                "Johanna payment-failure outbound requires exact WABA scope and admission"
            )
    if settings.chatwoot_durable_opt_out_enabled and (
        shared_supabase is None or control_client is None
    ):
        raise ValueError(
            "CHATWOOT_DURABLE_OPT_OUT_ENABLED requires Supabase and Chatwoot control"
        )
    if settings.chatwoot_cut_b_admission_enabled and shared_supabase is None:
        raise ValueError("CHATWOOT_CUT_B_ADMISSION_ENABLED requires Supabase")
    if settings.chatwoot_cut_b_agent_enabled and (
        shadow_processor is None
        or control_client is None
        or settings.agent_bot_id is None
        or settings.agent_bot_id < 1
    ):
        raise ValueError(
            "CHATWOOT_CUT_B_AGENT_ENABLED requires Hermes and Chatwoot control"
        )
    if settings.opt_out_confirmation_enabled:
        # La confirmacion vive dentro de la baja durable del entrante y sale
        # como respuesta del AgentBot: sin las dos, el flag no haria nada.
        if not (
            settings.chatwoot_durable_opt_out_enabled
            and settings.automated_replies_enabled
        ):
            raise ValueError(
                "OPT_OUT_CONFIRMATION_ENABLED requires "
                "CHATWOOT_DURABLE_OPT_OUT_ENABLED and "
                "CHATWOOT_AUTOMATED_REPLIES_ENABLED"
            )
        validate_opt_out_confirmation_text(settings.opt_out_confirmation_text)
    if settings.handoff_notice_enabled and not settings.human_handoff_admission_enabled:
        # El aviso vive dentro de la derivacion del entrante: sin ella no sale
        # nunca, y un flag prendido que no hace nada no se nota.
        raise ValueError(
            "HANDOFF_NOTICE_ENABLED requires HUMAN_HANDOFF_ADMISSION_ENABLED"
        )
    if (
        settings.safety_handoff_reply_enabled
        and not settings.human_handoff_admission_enabled
    ):
        # E-328: el mensaje vive dentro de la derivacion del entrante, como el
        # aviso de F-034: sin ella no sale nunca.
        raise ValueError(
            "SAFETY_HANDOFF_REPLY_ENABLED requires HUMAN_HANDOFF_ADMISSION_ENABLED"
        )
    validate_safety_help_line(settings.safety_handoff_help_line)
    if settings.customer_handoff_notice_enabled:
        # E-304: el aviso vive en la derivacion del entrante y sabe que es
        # clienta por customer_status. Sin alguna de las dos no sale nunca, y
        # un flag prendido que no hace nada no se nota.
        if not settings.human_handoff_admission_enabled:
            raise ValueError(
                "CUSTOMER_HANDOFF_NOTICE_ENABLED requires "
                "HUMAN_HANDOFF_ADMISSION_ENABLED"
            )
        if not settings.agent_customer_status_enabled:
            raise ValueError(
                "CUSTOMER_HANDOFF_NOTICE_ENABLED requires "
                "AGENT_CUSTOMER_STATUS_ENABLED"
            )
    if (
        settings.handoff_link_note_enabled
        and not settings.human_handoff_admission_enabled
    ):
        # La nota vive dentro de la derivacion del entrante, como el aviso.
        raise ValueError(
            "HANDOFF_LINK_NOTE_ENABLED requires HUMAN_HANDOFF_ADMISSION_ENABLED"
        )
    if settings.hotmart_club_read_enabled:
        # G1-10b: el mail sale del contacto de la base y el subdominio es del
        # Club de la aliada. Sin alguno de los dos el flag no haria nada, y un
        # flag prendido que no hace nada no se nota.
        if settings.instance_manifest is None:
            raise ValueError(
                "HOTMART_CLUB_READ_ENABLED requires INSTANCE_MANIFEST_PATH"
            )
        if not settings.hotmart_club_subdomain:
            raise ValueError(
                "HOTMART_CLUB_READ_ENABLED requires HOTMART_CLUB_SUBDOMAIN"
            )
        if settings.hotmart_api_credentials_file is None:
            raise ValueError(
                "HOTMART_CLUB_READ_ENABLED requires HOTMART_API_CREDENTIALS_FILE"
            )
    if settings.purchase_agent_pause_enabled and (
        settings.instance_manifest is None
        or not settings.worker_enabled
        or not settings.hotmart_purchase_worker_enabled
    ):
        # La pausa vive despues de aplicar la compra, en el worker, y busca la
        # conversacion con el inbox y el scope del manifiesto.
        raise ValueError(
            "PURCHASE_AGENT_PAUSE_ENABLED requires the instance manifest, "
            "RESOLUTION_WORKER_ENABLED and HOTMART_PURCHASE_WORKER_ENABLED"
        )
    if settings.purchase_agent_pause_after_native_welcome_enabled and not (
        settings.purchase_agent_pause_enabled
        and settings.flow_engine_enabled
        and settings.dispatcher_enabled
    ):
        # E-190: es la pausa al comprar, corrida por el despachador despues
        # del envio nativo: sin la pausa, el motor o el despachador no hay
        # nada que mover.
        raise ValueError(
            "PURCHASE_AGENT_PAUSE_AFTER_NATIVE_WELCOME_ENABLED requires "
            "PURCHASE_AGENT_PAUSE_ENABLED, FLOW_ENGINE_ENABLED and "
            "DURABLE_DISPATCHER_ENABLED"
        )
    if settings.human_handoff_admission_enabled:
        inbound_handoff_enabled = (
            settings.chatwoot_cut_b_admission_enabled
            and settings.chatwoot_cut_b_agent_enabled
        )
        # In the direct mode the dispatcher never asks Hermes, so it never
        # receives a handoff suggestion and does not consume the admission.
        dispatcher_handoff_enabled = (
            settings.dispatcher_enabled
            and settings.dispatcher_outbound_enabled
            and settings.pilot_boundary_enabled
            and not settings.dispatcher_approved_template_direct_enabled
        )
        if not settings.human_handoff_projection_enabled or not (
            inbound_handoff_enabled or dispatcher_handoff_enabled
        ):
            raise ValueError(
                "HUMAN_HANDOFF_ADMISSION_ENABLED requires Cut B agent or outbound "
                "dispatcher, plus handoff projection"
            )
        if (
            not settings.handoff_projection_policy_key
            or settings.handoff_projection_policy_version is None
            or settings.handoff_projection_policy_version < 1
        ):
            raise ValueError(
                "HANDOFF_PROJECTION_POLICY_KEY and "
                "HANDOFF_PROJECTION_POLICY_VERSION are required"
            )
    if settings.human_handoff_projection_enabled:
        if shared_supabase is None or control_client is None:
            raise ValueError(
                "HUMAN_HANDOFF_PROJECTION_ENABLED requires Supabase and "
                "Chatwoot control"
            )
        if not settings.human_handoff_projection_worker_id:
            raise ValueError("HUMAN_HANDOFF_PROJECTION_WORKER_ID is required")
        if (
            settings.chatwoot_account_id is None
            or settings.chatwoot_account_id < 1
            or settings.chatwoot_inbox_id is None
            or settings.chatwoot_inbox_id < 1
        ):
            raise ValueError(
                "HUMAN_HANDOFF_PROJECTION_ENABLED requires canonical Chatwoot IDs"
            )
        if (
            not math.isfinite(
                settings.human_handoff_projection_poll_interval_seconds
            )
            or settings.human_handoff_projection_poll_interval_seconds <= 0
        ):
            raise ValueError(
                "HUMAN_HANDOFF_PROJECTION_POLL_INTERVAL must be positive"
            )
        if not 1 <= settings.human_handoff_projection_batch_size <= 100:
            raise ValueError(
                "HUMAN_HANDOFF_PROJECTION_BATCH_SIZE must be between 1 and 100"
            )
        if not 5 <= settings.human_handoff_projection_lease_seconds <= 900:
            raise ValueError(
                "HUMAN_HANDOFF_PROJECTION_LEASE_SECONDS must be between 5 and 900"
            )
        if not 1 <= settings.human_handoff_projection_max_attempts <= 100:
            raise ValueError(
                "HUMAN_HANDOFF_PROJECTION_MAX_ATTEMPTS must be between 1 and 100"
            )

    # Build background workers only when explicitly enabled.
    resolution_worker: ResolutionWorker | None = None
    hotmart_abandonment_timer_worker: HotmartAbandonmentTimerWorker | None = None
    durable_dispatcher: DurableDispatcher | None = None
    # flow-engine-v1, seccion 8: lo que el bridge guarda del motor. Solo con el
    # flag; apagado es None y ningun worker lo recibe.
    flow_engine_runtime: FlowEngineRuntime | None = None
    if settings.flow_engine_enabled:
        if shared_supabase is None or settings.instance_manifest is None:
            raise ValueError(
                "FLOW_ENGINE_ENABLED requires Supabase and an instance manifest"
            )
        flow_engine_runtime = FlowEngineRuntime(
            supabase=shared_supabase,
            instance={
                "tenant_ref": settings.instance_manifest.tenant_ref,
                "ally_ref": settings.instance_manifest.ally_ref,
            },
            cart_touches_enabled=flow_engine_cart_touches_enabled(settings),
            native_intent_enabled=settings.flow_engine_native_intent_enabled,
            # E-483 (C7): le_gana_a en el nativo va con los toques siguientes.
            native_priority_wins=settings.flow_engine_native_multitouch_enabled,
            # E-483 (AUD) para E-484: la persona de una lista de audiencia, con el mismo flag.
            native_audience=settings.flow_engine_native_multitouch_enabled,
            payment_failure_by_phone_offers=payment_failure_by_phone_offers,
        )
    # Z2 3.9 (keyword-rules-v1 §5): el flujo de una regla de palabra clave. Sin
    # los tres flags, None y la regla sigue como hoy (etiqueta y nota).
    keyword_flow_live = keyword_flow_trigger.keyword_flow_trigger_setup(
        settings,
        keyword_rules=keyword_rule_live,
        flow_engine_runtime=flow_engine_runtime,
        supabase=shared_supabase,
    )
    # MOT-001 (flow-engine-v1, seccion 8): comparte el productor del conector
    # de Slack; sin conector, no avisa y /ready dice sin_slack.
    flow_engine_divergence_notifier: DivergenceNotifier | None = None
    if flow_engine_runtime is not None:
        assert shared_supabase is not None
        flow_engine_divergence_notifier = DivergenceNotifier(
            supabase=shared_supabase,
            runtime=flow_engine_runtime,
            producer=slack_runtime.producer if slack_runtime is not None else None,
        )
    # MOT-002 (flow-engine-v2, seccion 8): el mismo productor y el mismo bucle
    # de 60 s; avisa tambien los rechazos del motor del carrito.
    flow_engine_rejection_notifier: StartRejectionNotifier | None = None
    if flow_engine_runtime is not None:
        assert shared_supabase is not None
        flow_engine_rejection_notifier = StartRejectionNotifier(
            supabase=shared_supabase,
            runtime=flow_engine_runtime,
            producer=slack_runtime.producer if slack_runtime is not None else None,
        )
    # E-536 (identity-link-decider-v1): el correlador que decide solo, la
    # pregunta (bloque B) y los avisos de cada decision y cada envio al canal de
    # la aliada (el mismo productor del conector de Slack que MOT-001/MOT-002).
    identity_link_worker: IdentityLinkWorker | None = None
    identity_link_notifier: IdentityLinkNotifier | None = None
    identity_link_store: IdentityLinkSupabaseStore | None = None
    if settings.identity_link_mode != "off":
        if (
            shared_supabase is None
            or not portable_runtime
            or settings.hermes_api_base_url is None
            or settings.hermes_api_key is None
            or not settings.correlation_preresolution_model_name
            or settings.identity_link_worker_id is None
        ):
            raise ValueError("identity_link_configuration_incomplete")
        identity_link_store = IdentityLinkSupabaseStore(shared_supabase)
        identity_question_round: IdentityQuestionRound | None = None
        if settings.identity_link_ask_enabled:
            identity_template = (
                settings.instance_manifest.templates.get("identidad")
                if settings.instance_manifest is not None
                else None
            )
            if (
                identity_template is None
                or not settings.dispatcher_approved_template_direct_enabled
                or not isinstance(control_client, ChatwootClient)
                or settings.chatwoot_inbox_id is None
                or settings.instance_manifest is None
            ):
                raise ValueError(
                    "IDENTITY_LINK_ASK_ENABLED requires [plantillas].identidad, the direct "
                    "dispatcher and the Chatwoot control API"
                )
            ask_start, ask_end = _identity_link_ask_window(settings.identity_link_ask_window)
            identity_question_round = IdentityQuestionRound(
                store=identity_link_store,
                sender=message_sender
                or ChatwootMessageSender(
                    chatwoot=initiated_control_client,
                    inbox_id=settings.chatwoot_inbox_id,
                    allowed_jid=settings.allowed_jid,
                    dynamic_recipient_enabled=True,
                    template=None,
                    whatsapp_equivalence_enabled=True,
                ),
                template=IdentityQuestionTemplate(
                    name=identity_template.name,
                    language=identity_template.language,
                    category=settings.identity_link_ask_template_category,
                    parameters=identity_template.parameters,
                ),
                tenant_ref=settings.commercial_ally_config.tenant_ref,
                funnel_ref=settings.commercial_ally_config.funnel_ref,
                worker_id=settings.identity_link_worker_id,
                brand=settings.instance_manifest.brand,
                time_zone=settings.instance_manifest.time_zone,
                window=(ask_start, ask_end),
            )
        identity_link_worker = IdentityLinkWorker(
            store=identity_link_store,
            model=IdentityLinkClient(
                base_url=settings.hermes_api_base_url,
                api_key=settings.hermes_api_key,
                model_name=settings.correlation_preresolution_model_name,
            ),
            tenant_ref=settings.commercial_ally_config.tenant_ref,
            funnel_ref=settings.commercial_ally_config.funnel_ref,
            worker_id=settings.identity_link_worker_id,
            mode=settings.identity_link_mode,
            rules_first=not settings.identity_link_model_only,
            country_code_fix_enabled=settings.identity_link_country_code_fix_enabled,
            ask_enabled=settings.identity_link_ask_enabled,
            poll_interval_seconds=settings.identity_link_poll_interval_seconds,
            extra_round=identity_question_round,
        )
        identity_link_notifier = IdentityLinkNotifier(
            store=identity_link_store,
            producer=slack_runtime.producer if slack_runtime is not None else None,
            tenant_ref=settings.commercial_ally_config.tenant_ref,
            funnel_ref=settings.commercial_ally_config.funnel_ref,
            poll_interval_seconds=settings.identity_link_poll_interval_seconds,
        )
    if settings.hotmart_abandonment_timer_worker_enabled:
        if shared_supabase is None:
            raise ValueError(
                "Supabase is required when "
                "HOTMART_ABANDONMENT_TIMER_WORKER_ENABLED=true"
            )
        if (
            not math.isfinite(
                settings.hotmart_abandonment_timer_poll_interval_seconds
            )
            or settings.hotmart_abandonment_timer_poll_interval_seconds <= 0
        ):
            raise ValueError(
                "HOTMART_ABANDONMENT_TIMER_POLL_INTERVAL must be positive"
            )
        if not 1 <= settings.hotmart_abandonment_timer_batch_size <= 100:
            raise ValueError(
                "HOTMART_ABANDONMENT_TIMER_BATCH_SIZE must be between 1 and 100"
            )
        hotmart_abandonment_timer_worker = HotmartAbandonmentTimerWorker(
            supabase=shared_supabase,
            poll_interval_seconds=(
                settings.hotmart_abandonment_timer_poll_interval_seconds
            ),
            batch_size=settings.hotmart_abandonment_timer_batch_size,
            message_sender=delayed_precheckout_sender,
            precheckout_sender_factory=delayed_precheckout_sender_factory,
            precheckout_first_touch_enabled=(
                settings.precheckout_delayed_first_touch_enabled
            ),
            precheckout_outbound_enabled=(
                settings.precheckout_delayed_outbound_enabled
            ),
            lead_first_name_greeting_enabled=(
                settings.lead_first_name_greeting_enabled
            ),
        )
    recovery_coupon_worker: RecoveryCouponWorker | None = None
    if settings.recovery_coupon_worker_enabled:
        # Solo con el flag prendido se valida y se lee el archivo.
        if shared_supabase is None:
            raise ValueError(
                "Supabase is required when RECOVERY_COUPON_WORKER_ENABLED=true"
            )
        if not re.fullmatch(
            r"[A-Z0-9]{2,8}", settings.recovery_coupon_code_prefix or ""
        ):
            raise ValueError(
                "RECOVERY_COUPON_CODE_PREFIX must match ^[A-Z0-9]{2,8}$"
            )
        if settings.hotmart_api_credentials_file is None:
            raise ValueError(
                "HOTMART_API_CREDENTIALS_FILE is required when "
                "RECOVERY_COUPON_WORKER_ENABLED=true"
            )
        # El error nombra las claves que faltan, nunca los valores.
        hotmart_api_credentials = load_hotmart_api_credentials(
            settings.hotmart_api_credentials_file
        )
        recovery_coupon_worker = RecoveryCouponWorker(
            supabase=shared_supabase,
            hotmart=HotmartApiClient(credentials=hotmart_api_credentials),
            code_prefix=settings.recovery_coupon_code_prefix,
        )
    # G1-10b (bridge/hotmart_club.py): el lector del Club y de las ventas. Las
    # validaciones de arranque ya exigieron el subdominio y las credenciales;
    # un subdominio con otra forma no arranca (hotmart_club_subdomain_invalid).
    # Un lector inyectado (las pruebas) solo cuenta con el flag prendido.
    if not settings.hotmart_club_read_enabled:
        hotmart_club_reader = None
    elif hotmart_club_reader is None:
        assert settings.hotmart_club_subdomain is not None
        assert settings.hotmart_api_credentials_file is not None
        hotmart_club_reader = HotmartClubReader(
            HotmartApiClient(
                credentials=load_hotmart_api_credentials(
                    settings.hotmart_api_credentials_file
                )
            ),
            subdomain=settings.hotmart_club_subdomain,
            product_ids=tuple(
                route.config.hotmart_product_id for route in commercial_ally_routes
            ),
        )
    # Lo leido por conversacion: (hora, lectura). Una lectura ``None`` es «el
    # contacto no tiene correo en la base». Vale HOTMART_ACCESS_CACHE_SECONDS:
    # cubre el tramo de la conversacion sobre el acceso (el segundo mensaje,
    # «ya probe y nada», no repite la palabra) y la nota si se deriva despues.
    # Vive en memoria: un reinicio la vacia y el proximo mensaje sobre el
    # acceso lee de nuevo.
    hotmart_access_readings: dict[int, tuple[float, AccessReading | None]] = {}
    if settings.worker_enabled and shared_supabase is None:
        raise ValueError("Supabase is required when RESOLUTION_WORKER_ENABLED=true")
    if (
        settings.worker_enabled
        and shared_supabase is not None
    ):
        if (
            settings.followup_policy_key is None
            or settings.followup_policy_version is None
        ):
            raise ValueError(
                "FOLLOWUP_POLICY_KEY and FOLLOWUP_POLICY_VERSION are required "
                "when RESOLUTION_WORKER_ENABLED=true"
            )
        if portable_dynamic_recipient and (
            settings.pilot_tenant_key
            != settings.commercial_ally_config.tenant_ref
            or settings.pilot_channel_provider != "waba"
            or settings.chatwoot_account_id
            != settings.commercial_ally_config.chatwoot_account_id
            or settings.chatwoot_inbox_id
            != settings.commercial_ally_config.chatwoot_inbox_id
            or settings.pilot_channel_account_ref
            != f"chatwoot-inbox:{settings.commercial_ally_config.chatwoot_inbox_id}"
        ):
            raise ValueError(
                "portable resolution worker requires exact ally pilot and Chatwoot scope"
            )
        if settings.allowed_jid is None and not portable_dynamic_recipient:
            raise ValueError(
                "ALLOWED_WHATSAPP_JID is required when "
                "RESOLUTION_WORKER_ENABLED=true"
            )
        if settings.chatwoot_account_id is None:
            raise ValueError(
                "CHATWOOT_ACCOUNT_ID is required when "
                "RESOLUTION_WORKER_ENABLED=true"
            )
        if settings.chatwoot_inbox_id is None:
            raise ValueError(
                "CHATWOOT_INBOX_ID is required when "
                "RESOLUTION_WORKER_ENABLED=true"
            )
        if not settings.pilot_boundary_enabled:
            raise ValueError(
                "RESOLUTION_WORKER_ENABLED requires "
                "LANCEMOS_PILOT_BOUNDARY_ENABLED"
            )
        recovery_agent = recovery_agent_client
        if (
            recovery_agent is None
            and settings.hermes_api_base_url is not None
            and settings.hermes_api_key is not None
        ):
            recovery_agent = RecoveryAgentClient(
                base_url=settings.hermes_api_base_url,
                api_key=settings.hermes_api_key,
                model_name=settings.hermes_model_name,
                proposals_dir=Path(
                    os.getenv("RECOVERY_PROPOSALS_DIR", "./data/recovery")
                ),
            )
        sender = message_sender
        if (
            sender is None
            and settings.pilot_channel_provider in {"evolution", "waba"}
            and settings.chatwoot_inbox_id is not None
            and control_client is not None
            and isinstance(control_client, ChatwootClient)
        ):
            sender = ChatwootMessageSender(
                chatwoot=initiated_control_client,
                inbox_id=settings.chatwoot_inbox_id,
                allowed_jid=settings.allowed_jid,
                dynamic_recipient_enabled=portable_dynamic_recipient,
                template=waba_template,
                whatsapp_equivalence_enabled=portable_dynamic_recipient,
                on_conversation_opened=conversation_opened_hook,
                on_product_conversation_opened=product_conversation_opened_hook,
                active_conversation_guard_seconds=(
                    settings.first_touch_active_conversation_guard_seconds
                ),
                reuse_open_conversation=(
                    settings.first_touch_reuse_open_conversation_enabled
                ),
            )
        purchase_agent_pause: PurchaseAgentPause | None = None
        if settings.purchase_agent_pause_enabled:
            if not isinstance(control_client, ChatwootClient):
                raise ValueError(
                    "PURCHASE_AGENT_PAUSE_ENABLED requires the Chatwoot control "
                    "API and CHATWOOT_PAUSE_MACRO_ID"
                )
            assert settings.instance_manifest is not None
            purchase_agent_pause = PurchaseAgentPause(
                supabase=shared_supabase,
                chatwoot=control_client,
                chatwoot_account_id=settings.instance_manifest.chatwoot_account_id,
                chatwoot_inbox_id=settings.instance_manifest.chatwoot_inbox_id,
                inbound_scope_key=settings.instance_manifest.inbound_scope_key,
                team_id=settings.instance_manifest.handoff_team_id,
                time_zone=settings.instance_manifest.time_zone,
                agent_labels=(
                    segment_labels_setup.agent_labels
                    if settings.flow_chosen_labels_enabled
                    else None
                ),
            )
        resolution_worker = ResolutionWorker(
            supabase=shared_supabase,
            poll_interval_seconds=settings.worker_poll_interval_seconds,
            batch_size=settings.worker_batch_size,
            recovery_agent=recovery_agent,
            message_sender=sender,
            allowed_jid=settings.allowed_jid,
            chatwoot_account_id=settings.chatwoot_account_id,
            chatwoot_inbox_id=settings.chatwoot_inbox_id,
            policy_key=settings.followup_policy_key,
            policy_version=settings.followup_policy_version,
            purchase_worker_enabled=settings.hotmart_purchase_worker_enabled,
            payment_failure_enabled=(
                settings.portable_hotmart_payment_failure_enabled
            ),
            pilot_boundary=pilot_boundary,
            product_routes=commercial_ally_routes,
            flow_engine=flow_engine_runtime,
            purchase_agent_pause=purchase_agent_pause,
            identity_link_bind=settings.identity_link_mode == "vivo",
            permission_connectors=permission_connectors,
            commercial_ally_config=(
                settings.commercial_ally_config
                if portable_dynamic_recipient
                else None
            ),
            payment_slip=(
                PaymentSlipPlanningConfig(
                    methods=settings.instance_manifest.payment_slip_methods,
                    policy_key=settings.payment_slip_followup_policy_key,  # type: ignore[arg-type]
                    policy_version=settings.payment_slip_followup_policy_version,  # type: ignore[arg-type]
                    pilot_boundary=payment_slip_pilot_boundary,
                )
                if payment_slip_pilot_boundary is not None
                and settings.instance_manifest is not None
                else None
            ),
            payment_failure_planning=(
                PaymentFailurePlanningConfig(
                    policy_key=settings.payment_failure_followup_policy_key,  # type: ignore[arg-type]
                    policy_version=settings.payment_failure_followup_policy_version,  # type: ignore[arg-type]
                    pilot_boundary=payment_failure_pilot_boundary,
                )
                if payment_failure_pilot_boundary is not None
                else None
            ),
            # E-528 (C4): la ficha va primero a la admision nativa, con un flujo nativo de la ficha; sin el
            # legado, solo a ella, con el filtro de [[ficha.medios]].
            native_payment_slip_enabled=settings.flow_engine_native_payment_slip_enabled,
            native_payment_slip_methods=(
                settings.instance_manifest.payment_slip_methods
                if settings.flow_engine_native_payment_slip_enabled
                and settings.portable_hotmart_payment_slip_enabled
                and not settings.portable_hotmart_payment_slip_legacy_enabled
                and settings.instance_manifest is not None
                else None
            ),
        )

    if settings.dispatcher_enabled:
        if shared_supabase is None:
            raise ValueError(
                "Supabase is required when DURABLE_DISPATCHER_ENABLED=true"
            )
        if settings.dispatcher_worker_id is None:
            raise ValueError(
                "DURABLE_DISPATCHER_WORKER_ID is required when "
                "DURABLE_DISPATCHER_ENABLED=true"
            )
        if not isinstance(control_client, ChatwootClient):
            raise ValueError(
                "Chatwoot control API is required when "
                "DURABLE_DISPATCHER_ENABLED=true"
            )
        if settings.chatwoot_account_id is None:
            raise ValueError(
                "CHATWOOT_ACCOUNT_ID is required when "
                "DURABLE_DISPATCHER_ENABLED=true"
            )
        if settings.dispatcher_poll_interval_seconds <= 0:
            raise ValueError("DURABLE_DISPATCHER_POLL_INTERVAL must be positive")
        if not 1 <= settings.dispatcher_batch_size <= 100:
            raise ValueError("DURABLE_DISPATCHER_BATCH_SIZE must be between 1 and 100")
        outbound_agent: RecoveryAgentClient | None = None
        outbound_sender: MessageSender | None = None
        approved_template_direct = settings.dispatcher_approved_template_direct_enabled
        if settings.dispatcher_outbound_enabled:
            # In the direct mode the dispatcher sends the approved template and
            # never asks Hermes for a draft, so Hermes is not a dependency.
            outbound_agent = None if approved_template_direct else recovery_agent_client
            if (
                not approved_template_direct
                and outbound_agent is None
                and settings.hermes_api_base_url is not None
                and settings.hermes_api_key is not None
            ):
                outbound_agent = RecoveryAgentClient(
                    base_url=settings.hermes_api_base_url,
                    api_key=settings.hermes_api_key,
                    model_name=settings.hermes_model_name,
                    proposals_dir=Path(
                        os.getenv("RECOVERY_PROPOSALS_DIR", "./data/recovery")
                    ),
                )
            outbound_sender = message_sender
            if (
                outbound_sender is None
                and settings.pilot_channel_provider in {"evolution", "waba"}
                and settings.chatwoot_inbox_id is not None
                and (
                    settings.allowed_jid is not None
                    or portable_dynamic_recipient
                )
                and isinstance(control_client, ChatwootClient)
            ):
                outbound_sender = ChatwootMessageSender(
                    chatwoot=initiated_control_client,
                    inbox_id=settings.chatwoot_inbox_id,
                    allowed_jid=settings.allowed_jid,
                    dynamic_recipient_enabled=portable_dynamic_recipient,
                    template=waba_template,
                    whatsapp_equivalence_enabled=portable_dynamic_recipient,
                    on_conversation_opened=conversation_opened_hook,
                    on_product_conversation_opened=product_conversation_opened_hook,
                    active_conversation_guard_seconds=(
                        settings.first_touch_active_conversation_guard_seconds
                    ),
                    reuse_open_conversation=(
                        settings.first_touch_reuse_open_conversation_enabled
                    ),
                )
            if outbound_sender is None or (
                outbound_agent is None and not approved_template_direct
            ):
                raise ValueError(
                    "durable outbound requires Hermes and sender dependencies"
                )
        cart_discount: CartDiscountConfig | None = None
        # flow-parity: a1_cupon_por_flag
        if settings.recovery_discount_first_touch_enabled:
            # flow-parity-fin: a1_cupon_por_flag
            # A1 lee el cupon que crea el worker del cupon y sale como
            # plantilla aprobada con la compuerta final: sin los dos, no
            # arranca en vez de mandar A1 sin descuento para siempre.
            if not settings.recovery_coupon_worker_enabled:
                raise ValueError(
                    "RECOVERY_DISCOUNT_FIRST_TOUCH_ENABLED=true requires "
                    "RECOVERY_COUPON_WORKER_ENABLED=true"
                )
            if not approved_template_direct or waba_template is None:
                raise ValueError(
                    "RECOVERY_DISCOUNT_FIRST_TOUCH_ENABLED=true requires "
                    "the approved template direct mode"
                )
            if (
                settings.recovery_discount_template_name is None
                or settings.recovery_discount_price is None
            ):
                raise ValueError(
                    "RECOVERY_DISCOUNT_TEMPLATE_NAME and RECOVERY_DISCOUNT_PRICE "
                    "are required when RECOVERY_DISCOUNT_FIRST_TOUCH_ENABLED=true"
                )
            cart_discount = CartDiscountConfig(
                template_name=settings.recovery_discount_template_name,
                language=waba_template.language,
                price=settings.recovery_discount_price,
                currency=settings.recovery_discount_currency,
            )
            # Un precio que no se puede decir corta el arranque, no el envio.
            format_price(cart_discount.price, cart_discount.currency)
        cart_followups = _cart_followup_config(
            settings,
            cart_discount=cart_discount,
            waba_template=waba_template,
        )
        durable_dispatcher = DurableDispatcher(
            flow_engine_enabled=settings.flow_engine_enabled,
            native_multitouch_enabled=settings.flow_engine_native_multitouch_enabled,
            native_purchase_reminder_enabled=settings.flow_engine_purchase_reminder_enabled,
            # F4: el texto fijo de un marcador en un paso nativo.
            native_literal_variables_enabled=settings.flow_literal_variables_enabled,
            native_person_cap=native_person_cap(settings),
            # E-528 (C4): C1 y C3 de la ficha nativa, con las filas de [[ficha.medios]] del manifiesto.
            native_payment_slip=(
                PaymentSlipFirstTouchConfig(methods=settings.instance_manifest.payment_slip_methods)
                if settings.flow_engine_native_payment_slip_enabled
                and settings.instance_manifest is not None
                and any(method.habilitada for method in settings.instance_manifest.payment_slip_methods)
                else None
            ),
            native_personal_coupon=(
                NativePersonalCouponConfig(
                    price=settings.recovery_discount_price,
                    currency=settings.recovery_discount_currency,
                )
                if settings.flow_engine_native_personal_coupon_enabled
                else None
            ),
            native_client_labeler=native_client_labeler,
            native_segment_labels=native_segment_labels,
            segment_catalog=segment_catalog,
            purchase_pause_after_native_welcome=(
                purchase_agent_pause
                if settings.purchase_agent_pause_after_native_welcome_enabled
                else None
            ),
            supabase=shared_supabase,
            worker_id=settings.dispatcher_worker_id,
            poll_interval_seconds=settings.dispatcher_poll_interval_seconds,
            batch_size=settings.dispatcher_batch_size,
            chatwoot=initiated_control_client,
            chatwoot_account_id=settings.chatwoot_account_id,
            recovery_agent=outbound_agent,
            sender=outbound_sender,
            allowed_jid=(
                settings.allowed_jid
                if settings.dispatcher_outbound_enabled
                else None
            ),
            commercial_ally_config=(
                settings.commercial_ally_config
                if portable_dynamic_recipient
                else None
            ),
            product_routes=commercial_ally_routes,
            portable_recipient_enabled=portable_dynamic_recipient,
            # E-565: la oferta que frena E-432 deja su fila (solo con el flag).
            unknown_offer_recorder=unknown_offer_recorder,
            pilot_boundary=pilot_boundary,
            chatwoot_inbox_id=settings.chatwoot_inbox_id,
            human_handoff_admission_enabled=(
                settings.human_handoff_admission_enabled
                and not approved_template_direct
            ),
            handoff_projection_policy_key=settings.handoff_projection_policy_key,
            handoff_projection_policy_version=(
                settings.handoff_projection_policy_version
            ),
            final_meta_effect_gate=(
                FinalMetaEffectGate(
                    enabled=settings.meta_final_effect_enabled,
                    evidence_dir=settings.meta_final_effect_evidence_dir,
                )
                if settings.dispatcher_outbound_enabled
                and settings.pilot_channel_provider == "waba"
                else None
            ),
            waba_template=waba_template,
            approved_template_direct=approved_template_direct,
            lead_first_name_greeting_enabled=(
                settings.lead_first_name_greeting_enabled
                and approved_template_direct
            ),
            # Solo el runtime portable trata 52/521 y 54/549 como el mismo
            # telefono, y solo con un sender que sabe resolver el destinatario
            # en Chatwoot antes del gate final (el que el bridge arma arriba).
            # Con cualquier otro sender el dispatcher sigue mandando al
            # telefono exacto del contacto.
            whatsapp_equivalence_enabled=(
                portable_dynamic_recipient
                and isinstance(outbound_sender, ChatwootMessageSender)
                and outbound_sender.whatsapp_equivalence_enabled
            ),
            cart_discount=cart_discount,
            cart_followups=cart_followups,
            payment_slip=(
                PaymentSlipFirstTouchConfig(
                    methods=settings.instance_manifest.payment_slip_methods
                )
                if settings.portable_hotmart_payment_slip_enabled
                # E-528 (C4): C1 y C3 del legado, solo con la ficha del legado.
                and settings.portable_hotmart_payment_slip_legacy_enabled
                and settings.instance_manifest is not None
                else None
            ),
            payment_failure_variants=(
                PaymentFailureVariantsConfig(
                    templates={
                        VARIANT_COUPON: settings.waba_payment_failure_template_coupon,
                        VARIANT_TWO_REFUSALS: (
                            settings.waba_payment_failure_template_two_refusals
                        ),
                        VARIANT_INSUFFICIENT_FUNDS: (
                            settings.waba_payment_failure_template_insufficient_funds
                        ),
                        VARIANT_DECLINED: settings.waba_payment_failure_template_declined,
                    },
                    language=waba_template.language,
                )
                if settings.payment_failure_variants_enabled
                and waba_template is not None
                else None
            ),
            payment_failure_followup=(
                PaymentFailureFollowupConfig(
                    language=waba_template.language,
                    second_touch_template=(
                        settings.waba_payment_failure_template_second_touch  # type: ignore[arg-type]
                    ),
                    last_touch_template=(
                        settings.waba_payment_failure_template_last_touch  # type: ignore[arg-type]
                    ),
                )
                if settings.payment_failure_followup_enabled
                and settings.payment_failure_variants_enabled
                and waba_template is not None
                else None
            ),
        )

    opt_out_projection_worker: OptOutProjectionWorker | None = None
    human_handoff_projection_worker: HumanHandoffProjectionWorker | None = None
    opt_out_enforcement_enabled = (
        shared_supabase is not None
        and control_client is not None
        and settings.agent_bot_id is not None
        and settings.chatwoot_account_id is not None
        and settings.chatwoot_account_id > 0
        and settings.chatwoot_inbox_id is not None
        and settings.chatwoot_inbox_id > 0
    )
    opt_out_projection_configured = (
        opt_out_enforcement_enabled
        and settings.chatwoot_opt_out_macro_id is not None
        and settings.chatwoot_opt_out_macro_id > 0
        and bool(settings.opt_out_projection_worker_id)
    )
    # E-107: la macro de la baja pone automation_paused, y esa etiqueta
    # bloquea todo envio del AgentBot. El worker la proyecta cada 5 s: sin el
    # candado, la confirmacion competia con el y a veces llegaba tarde. Con el
    # flag, el entrante registra la baja y manda la confirmacion con el
    # candado tomado, y el worker espera a que la suelte.
    opt_out_projection_lock: asyncio.Lock | None = (
        asyncio.Lock() if settings.opt_out_confirmation_enabled else None
    )
    if opt_out_projection_configured:
        assert shared_supabase is not None
        assert control_client is not None
        assert settings.opt_out_projection_worker_id is not None
        opt_out_projection_worker = OptOutProjectionWorker(
            supabase=shared_supabase,
            chatwoot=control_client,  # type: ignore[arg-type]
            worker_id=settings.opt_out_projection_worker_id,
            # Con manifiesto, el opt-out queda guardado con la identidad que la
            # base ya tenia (52…) y la conversacion de Chatwoot es del wa_id
            # (521…): la proyeccion acepta la otra forma del mismo movil.
            whatsapp_equivalence_enabled=settings.instance_manifest is not None,
            run_lock=opt_out_projection_lock,
        )
    if settings.human_handoff_projection_enabled:
        assert shared_supabase is not None
        assert control_client is not None
        assert settings.human_handoff_projection_worker_id is not None
        human_handoff_projection_worker = HumanHandoffProjectionWorker(
            supabase=shared_supabase,
            chatwoot=control_client,  # type: ignore[arg-type]
            worker_id=settings.human_handoff_projection_worker_id,
            poll_interval_seconds=(
                settings.human_handoff_projection_poll_interval_seconds
            ),
            batch_size=settings.human_handoff_projection_batch_size,
            lease_seconds=settings.human_handoff_projection_lease_seconds,
            max_attempts=settings.human_handoff_projection_max_attempts,
            whatsapp_equivalence_enabled=settings.instance_manifest is not None,
        )

    chatwoot_worker: ChatwootWorker | None = None
    chatwoot_stalled_monitor: ChatwootStalledConversationMonitor | None = None
    conversation_reactivation_sweeper: ConversationReactivationSweeper | None = (
        None
    )
    conversation_followup_sweeper: ConversationFollowupSweeper | None = None
    meta_delivery_sweeper: MetaDeliveryRejectionSweeper | None = None
    handoff_wait_alert_sweeper: HandoffWaitAlertSweeper | None = None
    meta_template_status_worker: MetaTemplateStatusWorker | None = None
    # F1 (meta-enforcement-brakes-v1): el sondeo de categorias y los avisos.
    meta_enforcement_worker: meta_enforcement.MetaEnforcementWorker | None = None
    # El barrido nativo del seguimiento a 24 h (P22-3 de M16, E-269): lo arma
    # el motor (FLOW_ENGINE_ENABLED) con Chatwoot; sin un silencio nativo
    # publicado no arma ningun barredor.
    native_silence_sweepers: NativeSilenceSweepers | None = None
    # E-484 (flow-audience-trigger-v1): fecha, cada y manual. Sin
    # FLOW_AUDIENCE_TRIGGERS_ENABLED no existe.
    flow_audience: FlowAudience | None = None
    # El masivo manejado por el AE (bulk_send_wiring): la pagina, el motor y la
    # purga. Sin BULK_SEND_ENABLED no existe.
    bulk_send: BulkSend | None = None

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
        if ghl_adapter_audience_gate:
            # Antes de arrancar cualquier worker: los workers corren aunque
            # /ready responda 503. Falla cerrado, tambien si la base no
            # responde.
            assert pilot_boundary is not None
            audience_block = await _ghl_adapter_audience_block(
                shared_supabase, pilot_boundary
            )
            if audience_block is not None:
                raise RuntimeError(
                    f"{audience_block}: [adaptadores.ghl] without the written risk "
                    "acceptance cannot run with a consented pilot audience "
                    "(consented_intent, consented_intent_in_cohort), and the "
                    "audience mode of the pilot scope must be readable"
                )
        try:
            if agent_campaign_live is not None:
                # La primera lectura, antes de los workers. Si la base no
                # contesta sigue con los segmentos del manifiesto y reintenta.
                await agent_campaign_live.start()
            if agent_pause_live is not None:
                # Lo mismo con las pausas del agente: sin lectura, ninguna.
                await agent_pause_live.start()
            if offer_overlay_refresher is not None:
                # G1-06 E3: la primera lectura de la capa, antes de los workers.
                # Si la base no contesta, la capa queda vacia (lo del manifiesto)
                # y reintenta a los 60 s.
                await offer_overlay_refresher.start()
            if template_media_rechecker is not None:
                # G1-17 E3: la revision diaria del link; la primera vuelta corre
                # en el lazo, sin frenar el arranque.
                await template_media_rechecker.start()
            if header_media_refresher is not None:
                # G1-17 E4: la primera lectura de la capa antes de los workers que
                # mandan. Si la base no contesta, queda vacia (solo el manifiesto)
                # y reintenta a los 60 s.
                await header_media_refresher.start()
            if meta_enforcement_live is not None:
                # F1: la primera lectura de los frenos, antes de los workers que
                # mandan. Sin lectura no hay freno conocido (D-F1.6).
                await meta_enforcement_live.start()
            if temporary_instruction_live is not None:
                # 5.3 de Z1: la primera lectura, antes de los workers. Si la
                # base no contesta no va ninguna instruccion y reintenta.
                await temporary_instruction_live.start()
            if keyword_rule_live is not None:
                # Z1 3.9: lo mismo con las reglas de palabra clave.
                await keyword_rule_live.start()
            if live_knowledge_source is not None:
                # live-knowledge-v1: la primera lectura antes de los turnos. Si
                # la base no contesta sirve el archivo y reintenta.
                await live_knowledge_source.start()
            if permission_connectors is not None:
                # E-628: los avisos a la base antes del primer evento. Si la base
                # no contesta, se reintenta antes de cada evento con aviso.
                await permission_connectors.register_notices()
            if resolution_worker is not None:
                await resolution_worker.start()
            if hotmart_abandonment_timer_worker is not None:
                await hotmart_abandonment_timer_worker.start()
            if recovery_coupon_worker is not None:
                await recovery_coupon_worker.start()
            if durable_dispatcher is not None:
                await durable_dispatcher.start()
            if opt_out_projection_worker is not None:
                await opt_out_projection_worker.start()
            if human_handoff_projection_worker is not None:
                await human_handoff_projection_worker.start()
            if correlation_preresolution_worker is not None:
                await correlation_preresolution_worker.start()
            if identity_link_worker is not None:
                await identity_link_worker.start()
            if identity_link_notifier is not None:
                await identity_link_notifier.start()
            if slack_projection_worker is not None:
                if portable_runtime:
                    assert shared_supabase is not None
                    if offer_overlay_refresher is not None:
                        await offer_overlay_refresher.check()
                    else:
                        for route in commercial_ally_routes:
                            await shared_supabase.resolve_commercial_ally_runtime_binding(
                                route.config
                            )
                await slack_projection_worker.start()
            if slack_handoff_projection_worker is not None:
                await slack_handoff_projection_worker.start()
            if chatwoot_worker is not None:
                await chatwoot_worker.start()
            if chatwoot_stalled_monitor is not None:
                await chatwoot_stalled_monitor.start()
            if conversation_reactivation_sweeper is not None:
                await conversation_reactivation_sweeper.start()
            if conversation_followup_sweeper is not None:
                await conversation_followup_sweeper.start()
            if meta_delivery_sweeper is not None:
                await meta_delivery_sweeper.start()
            if handoff_wait_alert_sweeper is not None:
                await handoff_wait_alert_sweeper.start()
            if native_silence_sweepers is not None:
                await native_silence_sweepers.start()
            if flow_audience is not None:
                await flow_audience.start()
            if bulk_send is not None:
                await bulk_send.start()
            if flow_engine_divergence_notifier is not None:
                await flow_engine_divergence_notifier.start()
            if flow_engine_rejection_notifier is not None:
                await flow_engine_rejection_notifier.start()
            if meta_template_status_worker is not None:
                await meta_template_status_worker.start()
            if meta_enforcement_worker is not None:
                await meta_enforcement_worker.start()
            yield
        finally:
            for worker_name, worker in (
                ("meta_template_status", meta_template_status_worker),
                ("meta_enforcement", meta_enforcement_worker),
                ("meta_enforcement_live", meta_enforcement_live),
                (
                    "flow_engine_rejection_notifier",
                    flow_engine_rejection_notifier,
                ),
                (
                    "flow_engine_divergence_notifier",
                    flow_engine_divergence_notifier,
                ),
                (
                    "native_silence_sweepers",
                    native_silence_sweepers,
                ),
                ("handoff_wait_alert_sweeper", handoff_wait_alert_sweeper),
                ("meta_delivery_sweeper", meta_delivery_sweeper),
                (
                    "conversation_followup_sweeper",
                    conversation_followup_sweeper,
                ),
                (
                    "conversation_reactivation_sweeper",
                    conversation_reactivation_sweeper,
                ),
                ("chatwoot_stalled_monitor", chatwoot_stalled_monitor),
                ("chatwoot", chatwoot_worker),
                ("opt_out_projection", opt_out_projection_worker),
                ("human_handoff_projection", human_handoff_projection_worker),
                ("slack_projection", slack_projection_worker),
                ("slack_handoff_projection", slack_handoff_projection_worker),
                ("correlation_preresolution", correlation_preresolution_worker),
                ("identity_link", identity_link_worker),
                ("identity_link_notifier", identity_link_notifier),
                ("dispatcher", durable_dispatcher),
                ("recovery_coupon", recovery_coupon_worker),
                ("hotmart_abandonment_timer", hotmart_abandonment_timer_worker),
                ("resolution", resolution_worker),
                ("agent_campaigns", agent_campaign_live),
                ("agent_global_pause", agent_pause_live),
                ("offer_overlay", offer_overlay_refresher),
                ("template_media_recheck", template_media_rechecker),
                ("header_media_layer", header_media_refresher),
                ("temporary_instruction", temporary_instruction_live),
                ("keyword_rules", keyword_rule_live),
                ("live_knowledge", live_knowledge_source),
                ("flow_audience", flow_audience),
                ("bulk_send", bulk_send),
            ):
                if worker is None:
                    continue
                try:
                    await worker.stop()
                except Exception as exc:
                    logger.warning(
                        "worker_stop_failed worker=%s error_type=%s",
                        worker_name,
                        type(exc).__name__,
                    )
            if slack_runtime_owned and slack_runtime is not None:
                try:
                    await slack_runtime.aclose()
                except Exception as exc:
                    logger.warning(
                        "slack_runtime_close_failed error_type=%s",
                        type(exc).__name__,
                    )

    app = FastAPI(title="AI Appointment Setter Bridge", lifespan=lifespan)
    app.state.resolution_worker = resolution_worker
    app.state.flow_engine = flow_engine_runtime
    # Z1 3.9: las reglas de palabra clave (None sin KEYWORD_RULES_ENABLED).
    app.state.keyword_rules = keyword_rule_live
    # G1-06 E3: el refresco inmediato de la capa (lo llama la pagina de E4 al
    # publicar o retirar). None con el flag apagado.
    app.state.offer_overlay_refresher = offer_overlay_refresher
    app.state.template_media_rechecker = template_media_rechecker
    app.state.header_media_refresher = header_media_refresher
    app.state.flow_engine_divergence_notifier = flow_engine_divergence_notifier
    app.state.flow_engine_rejection_notifier = flow_engine_rejection_notifier
    app.state.hotmart_abandonment_timer_worker = hotmart_abandonment_timer_worker
    app.state.recovery_coupon_worker = recovery_coupon_worker
    app.state.durable_dispatcher = durable_dispatcher
    app.state.opt_out_projection_worker = opt_out_projection_worker
    app.state.human_handoff_projection_worker = human_handoff_projection_worker
    app.state.correlation_preresolution_worker = correlation_preresolution_worker
    app.state.identity_link_worker = identity_link_worker
    app.state.identity_link_notifier = identity_link_notifier
    app.state.slack_projection_worker = slack_projection_worker
    app.state.slack_handoff_projection_worker = slack_handoff_projection_worker
    app.state.chatwoot_inbox = chatwoot_inbox
    app.state.chatwoot_worker = chatwoot_worker
    app.state.chatwoot_stalled_monitor = chatwoot_stalled_monitor
    app.state.conversation_reactivation_sweeper = (
        conversation_reactivation_sweeper
    )
    app.state.conversation_followup_sweeper = conversation_followup_sweeper
    app.state.meta_delivery_sweeper = meta_delivery_sweeper
    app.state.handoff_wait_alert_sweeper = handoff_wait_alert_sweeper
    app.state.native_silence_sweepers = native_silence_sweepers

    # Con manifiesto, el mismo movil puede estar guardado con la otra forma
    # (52 + 10 del formulario, 521 + 10 del wa_id; 54 y 549 en Argentina). Sin
    # manifiesto (Johanna) nada de esto corre: el wa_id se usa textual.
    whatsapp_inbound_equivalence = settings.instance_manifest is not None

    async def admit_inbound_commercial_case(
        *,
        scope_key: str,
        scope_version: int,
        external_conversation_id: int,
        external_user_id: str,
    ) -> InboundCommercialCaseAdmissionResult:
        """La admision entrante que corresponde a este runtime.

        Con manifiesto (ATT1) va por admit_portable_inbound_commercial_case_v1:
        quien responde a una plantilla del piloto escribe en la conversacion
        que la aceptacion del envio dejo en ``enabled``, y la v2 sola la
        rechaza (22000 ``inbound_canonical_conversation_conflict``). La
        portable adopta esa conversacion y despues delega en la v2. Sin
        manifiesto (Johanna), la v2 de siempre con los mismos argumentos.
        Las tres llamadas (admision, reautorizacion y readmision tras
        reanudar) pasan por aca, asi un runtime habla con una sola RPC.
        """
        assert shared_supabase is not None
        if whatsapp_inbound_equivalence:
            return await shared_supabase.admit_portable_inbound_commercial_case(
                scope_key=scope_key,
                scope_version=scope_version,
                external_conversation_id=external_conversation_id,
                external_user_id=external_user_id,
            )
        return await shared_supabase.admit_inbound_commercial_case(
            scope_key=scope_key,
            scope_version=scope_version,
            external_conversation_id=external_conversation_id,
            external_user_id=external_user_id,
        )

    async def request_cart_renewal(
        *,
        payload: dict[str, object],
        conversation_id: int,
        external_user_id: str,
    ) -> bool:
        """«Quiero mi 10 %»: ask the base to bring the pending Z forward.

        Returns whether the message is handled (``advanced`` or
        ``already_requested``). Without a pending Z, or without the message id
        and time to record it, the message follows the usual path: the
        admission and the agent.

        E-339: with a campaign coupon in force, the same usual path: Z does not
        go out to that person (D6 of E-338), so bringing it forward would leave
        the button without an answer.
        """
        assert shared_supabase is not None
        campaign = segment_coupon_for_labels(
            segment_catalog, conversation_labels(payload), now=datetime.now(UTC)
        )
        if campaign is not None:
            logger.info(
                "segment_recovery_coupon_skipped key=%s conversation=%s",
                campaign.key,
                conversation_id,
            )
            return False
        message_id = payload.get("id")
        occurred_at = _webhook_created_at(payload.get("created_at"))
        if (
            settings.chatwoot_account_id is None
            or settings.chatwoot_inbox_id is None
            or not isinstance(message_id, int)
            or isinstance(message_id, bool)
            or message_id < 1
            or occurred_at is None
        ):
            logger.warning(
                "cart_renewal_evidence_incomplete conversation=%s", conversation_id
            )
            return False
        try:
            outcome = await shared_supabase.request_cart_renewal(
                chatwoot_account_id=settings.chatwoot_account_id,
                chatwoot_inbox_id=settings.chatwoot_inbox_id,
                chatwoot_conversation_id=conversation_id,
                chatwoot_message_id=message_id,
                external_user_id=external_user_id,
                occurred_at=occurred_at,
            )
        except SupabaseError as exc:
            raise RetryableChatwootWorkError("cart_renewal_request_failed") from exc
        logger.info(
            "cart_renewal_requested outcome=%s conversation=%s",
            outcome,
            conversation_id,
        )
        return outcome in {"advanced", "already_requested"}

    async def recovery_coupon_turn(
        *,
        context: dict[str, object],
        history: object,
        conversation_id: int,
        external_user_id: str,
        phone: str,
        current_message: dict[str, object] | None,
        prior_opt_out: bool,
    ) -> None:
        """E-267: la respuesta escrita a A2 y el cupon en la entrada del agente.

        Primero, si lo que escribio la persona desde nuestra ultima plantilla
        no es una baja ni un «no» claro (``reply_may_renew``), pide la misma
        renovacion que «Quiero mi 10 %»: la base adelanta Z solo si hay uno
        pendiente y el mensaje es posterior a A2. Despues lee el cupon que el
        agente puede nombrar y lo deja en ``recovery_coupon``. Las dos fallan
        abiertas: sin la base el agente contesta como antes (y Z, sin el
        pedido, se cancela por la respuesta como hasta hoy).
        """
        assert shared_supabase is not None
        assert settings.chatwoot_account_id is not None
        assert settings.chatwoot_inbox_id is not None
        if is_customer_of_anything(context):
            # E-297: a quien ya compro no se le renueva el cupon por respuesta
            # ni se le dice que tiene uno (D4, D5).
            logger.info(
                "customer_status_coupon_skipped conversation=%s", conversation_id
            )
            return
        campaign = segment_cart_discount_brake(
            segment_catalog, context.get(SEGMENT_CONTEXT_KEY)
        )
        if campaign is not None:
            # E-410 C8: tambien una campana sin cupon con
            # [oferta].frenar_descuento_carrito (sin el campo, la de siempre).
            # PR-A2 (E-338, diseno E-310 §2.6): con una campana con cupon
            # vigente no se renueva el cupon del carrito por respuesta ni se le
            # dice al agente que hay uno. Los dos no se suman.
            logger.info(
                "segment_recovery_coupon_skipped key=%s conversation=%s",
                campaign.key,
                conversation_id,
            )
            return
        message_ref = (
            current_message.get("_message_ref") if current_message is not None else None
        )
        created_at = (
            current_message.get("_created_at") if current_message is not None else None
        )
        if (
            not prior_opt_out
            and isinstance(message_ref, str)
            and message_ref.isdigit()
            # La normalizacion guarda el created_at de Chatwoot como texto.
            and isinstance(created_at, str)
            and created_at.isdigit()
            and int(created_at) > 0
            and isinstance(history, list)
            and reply_may_renew(history)
        ):
            try:
                renewal = await shared_supabase.request_cart_renewal_by_reply(
                    chatwoot_account_id=settings.chatwoot_account_id,
                    chatwoot_inbox_id=settings.chatwoot_inbox_id,
                    chatwoot_conversation_id=conversation_id,
                    chatwoot_message_id=int(message_ref),
                    external_user_id=external_user_id,
                    occurred_at=datetime.fromtimestamp(int(created_at), tz=UTC).isoformat(),
                )
            except SupabaseError as exc:
                logger.warning(
                    "cart_renewal_by_reply_failed error=%s conversation=%s",
                    type(exc).__name__,
                    conversation_id,
                )
            else:
                logger.info(
                    "cart_renewal_by_reply outcome=%s conversation=%s",
                    renewal,
                    conversation_id,
                )
        try:
            coupon = await shared_supabase.get_recovery_coupon_for_conversation(
                chatwoot_account_id=settings.chatwoot_account_id,
                chatwoot_inbox_id=settings.chatwoot_inbox_id,
                chatwoot_conversation_id=conversation_id,
                external_user_id=external_user_id,
            )
        except SupabaseError as exc:
            logger.warning(
                "recovery_coupon_lookup_failed error=%s conversation=%s",
                type(exc).__name__,
                conversation_id,
            )
            return
        turn = recovery_coupon_context(coupon, now=datetime.now(UTC), phone=phone)
        if turn is None:
            return
        context[RECOVERY_COUPON_CONTEXT_KEY] = turn
        # El estado y la conversacion, nunca el codigo.
        logger.info(
            "recovery_coupon_context state=%s conversation=%s",
            turn["state"],
            conversation_id,
        )

    async def batch_has_explicit_opt_out(
        *,
        payload: dict[str, object],
        conversation_id: int,
        batch_message_ids: tuple[int, ...],
    ) -> bool:
        """Whether any message of the batch, not only its leader, is an opt-out.

        LAN-128 (ATT1, 28/10): «No más mensajes» and, 12 s later, «Quiero mi
        10 %» were batched by the debounce. The leader is the last one, so the
        renewal shortcut saw only «Quiero mi 10 %», brought Z forward and
        returned before the canonical scan, and the opt-out was never recorded.
        An opt-out is final and the 10 % is not: with one anywhere in the batch,
        the shortcut does not run and the work takes the usual path, which
        records it. A batch of one is decided by its own text, without reading
        the history (the same as before).
        """
        if detect_explicit_opt_out([payload.get("content")]) is not None:
            return True
        leader_id = payload.get("id")
        if not set(batch_message_ids) - {leader_id}:
            return False
        if control_client is None or settings.agent_bot_id is None:
            # Without the history the batch cannot be read: the usual path
            # decides (and without the history it does not reply either).
            return True
        try:
            history = await control_client.get_conversation_messages(
                conversation_id=conversation_id,
                limit=max(200, len(set(batch_message_ids)) + 19),
                required_message_ids=batch_message_ids,
            )
        except ChatwootHistoryScanLimitError as exc:
            raise RuntimeError("chatwoot_history_scan_limit_exceeded") from exc
        except (httpx.HTTPError, ChatwootProtocolError) as exc:
            raise RetryableChatwootWorkError(
                "chatwoot_batch_opt_out_scan_unavailable"
            ) from exc
        expected_refs = {str(message_id) for message_id in batch_message_ids}
        texts = [
            message["text"]
            for message in _normalize_chatwoot_history(
                history,
                agent_bot_id=settings.agent_bot_id,
                include_team_messages=settings.conversation_resume_enabled,
            )
            if message.get("_message_ref") in expected_refs
            and message.get("actor") == "prospect"
        ]
        return detect_explicit_opt_out(texts) is not None

    async def batch_is_a_business_auto_reply(
        *,
        payload: dict[str, object],
        conversation_id: int,
        batch_message_ids: tuple[int, ...],
    ) -> bool:
        """Whether the batch is a business's automatic reply to our template.

        M8.m1 (Maribel, conversation 4, 27/10): 7 s after the first touch came
        «Gracias por comunicarte con …», the person's WhatsApp Business auto
        reply, and the agent answered it with three messages. The rule lives in
        business_auto_reply: not a button, within a minute of our last template
        and with the shape of an auto reply, for every message of the batch.

        The leader's own text is the cheap gate: without the shape, or as a
        button, the history is not read and nothing changes. With it, the
        history is read once (it has the template and each message's time).
        """
        if is_button_reply(payload) or not has_business_auto_reply_shape(
            payload.get("content")
        ):
            return False
        if control_client is None:
            # Without the history there is no template to measure against: the
            # usual path decides.
            return False
        wanted_ids = set(batch_message_ids)
        leader_id = payload.get("id")
        if isinstance(leader_id, int) and not isinstance(leader_id, bool):
            wanted_ids.add(leader_id)
        required_ids = tuple(sorted(wanted_ids))
        try:
            history = await control_client.get_conversation_messages(
                conversation_id=conversation_id,
                limit=max(20, len(required_ids) + 19),
                required_message_ids=required_ids,
            )
        except ChatwootHistoryScanLimitError as exc:
            raise RuntimeError("chatwoot_history_scan_limit_exceeded") from exc
        except (httpx.HTTPError, ChatwootProtocolError) as exc:
            raise RetryableChatwootWorkError(
                "chatwoot_business_auto_reply_scan_unavailable"
            ) from exc
        return batch_is_business_auto_reply(history, required_ids)

    async def _recent_payment_failure_context(
        wa_id: str | None,
    ) -> dict[str, object] | None:
        """El ultimo pago rechazado de este movil, para la entrada del agente.

        Solo con el pago fallido portable, que es lo que guarda los rechazos con
        su aliada. Si la lectura falla el agente contesta igual, sin el dato: no
        tenerlo es lo mismo que hasta la 1.5.0.
        """
        if shared_supabase is None or not wa_id:
            return None
        # Con varios productos, una lectura por funnel y el mas reciente de
        # todos, con la clave de su producto (2c-3b). Con uno, como siempre.
        lookups: list[tuple[str | None, CommercialAllyConfig]] = (
            [(route.key, route.config) for route in commercial_ally_routes]
            if several_products
            else [(None, settings.commercial_ally_config)]
        )
        failures: list[tuple[str | None, RecentPaymentFailure]] = []
        for failure_product, failure_config in lookups:
            try:
                failure = await shared_supabase.get_portable_recent_payment_failure(
                    config=failure_config,
                    whatsapp_phone=wa_id,
                )
            except SupabaseError as exc:
                if failure_product is None:
                    logger.warning(
                        "recent_payment_failure_lookup_failed error=%s",
                        type(exc).__name__,
                    )
                else:
                    logger.warning(
                        "recent_payment_failure_lookup_failed error=%s product=%s",
                        type(exc).__name__,
                        failure_product,
                    )
                continue
            if failure is not None:
                failures.append((failure_product, failure))
        if not failures:
            return None
        failure_product, failure = max(failures, key=lambda pair: pair[1].failed_at)
        logger.info(
            "recent_payment_failure_context method=%s country=%s",
            failure.payment_type,
            failure.checkout_country_iso,
        )
        context = recent_payment_failure_context(failure)
        if failure_product is not None:
            context["product"] = failure_product
        return context

    def _cached_hotmart_access(
        conversation_id: int,
    ) -> tuple[bool, AccessReading | None]:
        """(hay lectura vigente, la lectura). La vencida se borra."""
        cached = hotmart_access_readings.get(conversation_id)
        if cached is None:
            return False, None
        read_at, reading = cached
        if time.monotonic() - read_at > HOTMART_ACCESS_CACHE_SECONDS:
            hotmart_access_readings.pop(conversation_id, None)
            return False, None
        return True, reading

    async def _hotmart_access_context(
        *,
        conversation_id: int,
        wa_id: str | None,
        text: object,
    ) -> dict[str, object] | None:
        """G1-10b: lo que dice Hotmart del acceso, para la entrada del agente.

        Lee solo si el mensaje habla del acceso (``mentions_access``) o si la
        conversacion ya tiene una lectura vigente. El correo es el del contacto
        en la base, por el telefono del WhatsApp: el agente nunca lo pide (D7).
        Toda falla deja al agente como hoy, sin la entrada.
        """
        if hotmart_club_reader is None:
            return None
        cached, reading = _cached_hotmart_access(conversation_id)
        if cached:
            return access_context_entry(reading) if reading is not None else None
        if not mentions_access(text) or shared_supabase is None or not wa_id:
            return None
        forms = tuple(dict.fromkeys((wa_id, *equivalent_whatsapp_phones(wa_id))))
        try:
            contact = await shared_supabase.find_contact_by_phones(forms)
        except SupabaseError as exc:
            logger.warning(
                "hotmart_access_contact_lookup_failed error=%s conversation=%s",
                type(exc).__name__,
                conversation_id,
            )
            return None
        email = normalize_hotmart_email(contact.email if contact else None)
        if email is None:
            hotmart_access_readings[conversation_id] = (time.monotonic(), None)
            logger.info(
                "hotmart_access_read outcome=no_email conversation=%s",
                conversation_id,
            )
            return None
        try:
            reading = await hotmart_club_reader.read(email)
        except Exception as exc:  # noqa: BLE001 - el agente contesta como hoy
            logger.warning(
                "hotmart_access_read_failed error=%s conversation=%s",
                type(exc).__name__,
                conversation_id,
            )
            return None
        if len(hotmart_access_readings) >= HOTMART_ACCESS_CACHE_MAX:
            hotmart_access_readings.pop(next(iter(hotmart_access_readings)))
        hotmart_access_readings[conversation_id] = (time.monotonic(), reading)
        # El estado, nunca el correo.
        logger.info(
            "hotmart_access_read outcome=read club=%s status=%s entered=%s "
            "approved=%s club_error=%s sales_error=%s conversation=%s",
            "-" if reading.club_user is None else str(reading.club_user).lower(),
            reading.student.status if reading.student else "-",
            str(reading.student.ever_entered).lower() if reading.student else "-",
            "-"
            if reading.approved_purchase is None
            else str(reading.approved_purchase).lower(),
            reading.club_error or "-",
            reading.sales_error or "-",
            conversation_id,
        )
        return access_context_entry(reading)

    async def _customer_status_context(
        *,
        conversation_id: int,
        wa_id: str | None,
        payload: dict[str, object],
    ) -> list[dict[str, str]] | None:
        """E-297: los productos que la persona ya compro, para la entrada del agente.

        La base ve el link de esta conversacion, el telefono y el mail del
        contacto; la etiqueta ``cliente`` de la conversacion la suma
        ``customer_status_entries``. Si la lectura falla (o la migracion no esta
        aplicada) el agente contesta igual, con lo que diga la etiqueta.
        """
        labels = conversation_labels(payload)
        statuses: tuple[CustomerStatus, ...] = ()
        if (
            shared_supabase is not None
            and wa_id
            and settings.chatwoot_account_id is not None
            and settings.chatwoot_inbox_id is not None
        ):
            try:
                statuses = await shared_supabase.get_customer_status(
                    tenant_ref=settings.commercial_ally_config.tenant_ref,
                    funnel_refs=tuple(
                        route.config.funnel_ref for route in commercial_ally_routes
                    ),
                    chatwoot_account_id=settings.chatwoot_account_id,
                    chatwoot_inbox_id=settings.chatwoot_inbox_id,
                    chatwoot_conversation_id=conversation_id,
                    whatsapp_phone=wa_id,
                )
            except SupabaseError as exc:
                logger.warning(
                    "customer_status_lookup_failed error=%s conversation=%s",
                    type(exc).__name__,
                    conversation_id,
                )
        entries = customer_status_entries(
            statuses, routes=commercial_ally_routes, labels=labels
        )
        # El estado y la fuente de cada producto, nunca el telefono ni el mail.
        logger.info(
            "customer_status_context items=%s statuses=%s sources=%s conversation=%s",
            len(entries),
            ",".join(entry["status"] for entry in entries) or "-",
            ",".join(entry["source"] for entry in entries) or "-",
            conversation_id,
        )
        return entries or None

    async def _read_person_activity(
        wa_id: str | None,
    ) -> tuple[tuple[str, PersonActivity], ...] | None:
        """Lo que hizo este movil en el funnel de cada producto (2b y 2c-3b).

        Con un producto, el funnel del binding; con varios, una lectura por
        funnel. Cada cosa va con la clave de su producto. None sin productos o
        sin movil, o si falla la unica lectura. Con varios, el funnel que falla
        queda afuera y el resto sigue: el agente contesta igual.
        """
        if shared_supabase is None or not wa_id:
            return None
        if several_products:
            lookups = [
                (route.key, route.config)
                for route in commercial_ally_routes
                if route.key is not None
            ]
        elif len(agent_product_keys) == 1 and settings.commercial_ally_config is not None:
            lookups = [(agent_product_keys[0], settings.commercial_ally_config)]
        else:
            return None
        items: list[tuple[str, PersonActivity]] = []
        for activity_product, activity_config in lookups:
            try:
                activities = await shared_supabase.get_portable_person_activity(
                    config=activity_config,
                    whatsapp_phone=wa_id,
                )
            except SupabaseError as exc:
                if not several_products:
                    logger.warning(
                        "person_activity_lookup_failed error=%s",
                        type(exc).__name__,
                    )
                    return None
                logger.warning(
                    "person_activity_lookup_failed error=%s product=%s",
                    type(exc).__name__,
                    activity_product,
                )
                continue
            items.extend((activity_product, activity) for activity in activities)
        logger.info("person_activity_context items=%s", len(items))
        return tuple(items)

    async def _person_activity_context(
        wa_id: str | None,
        *,
        already_read: tuple[tuple[str, PersonActivity], ...] | None = None,
    ) -> list[dict[str, str]] | None:
        """Lo que hizo la persona, para la entrada del agente (2b y 2c-3b).

        Con varios productos se lee al entrar el mensaje, para las etiquetas, y
        se reusa aca. Si la lectura falla, el agente contesta igual, sin el dato.
        """
        items = (
            already_read
            if already_read is not None
            else await _read_person_activity(wa_id)
        )
        if not items:
            return None
        return products_activity_context(items)

    async def resolve_inbound_external_user_id(
        wa_id: str,
        *,
        conversation_id: object,
    ) -> str:
        """El external_user_id con que la base ya conoce a quien escribe.

        Si entre las formas equivalentes del wa_id hay exactamente una
        identidad activa del inbox y no es la textual, se usa la guardada: asi
        el opt-out, la admision y el enlace caen en el contacto que ya existe
        en vez de abrir otro. Con mas de una se usa la textual y queda un
        warning con ids de Chatwoot y region, nunca el numero. Sin ninguna, la
        textual.
        """
        if (
            not whatsapp_inbound_equivalence
            or shared_supabase is None
            or settings.chatwoot_account_id is None
            or settings.chatwoot_inbox_id is None
        ):
            return wa_id
        forms = equivalent_whatsapp_phones(wa_id)
        if len(forms) < 2:
            return wa_id
        try:
            identities = await shared_supabase.find_active_whatsapp_identities(
                chatwoot_account_id=settings.chatwoot_account_id,
                chatwoot_inbox_id=settings.chatwoot_inbox_id,
                external_user_ids=forms,
            )
        except SupabaseError as exc:
            raise RetryableChatwootWorkError(
                "chatwoot_inbound_identity_lookup_failed"
            ) from exc
        stored = sorted({identity.external_user_id for identity in identities})
        if len(stored) == 1 and stored[0] != wa_id:
            logger.info(
                "chatwoot_inbound_identity_equivalent conversation=%s region=%s",
                conversation_id,
                whatsapp_phone_region(wa_id),
            )
            return stored[0]
        if len(stored) > 1:
            logger.warning(
                "chatwoot_inbound_identity_duplicated account=%s inbox=%s "
                "conversation=%s region=%s identities=%s",
                settings.chatwoot_account_id,
                settings.chatwoot_inbox_id,
                conversation_id,
                whatsapp_phone_region(wa_id),
                len(stored),
            )
        return wa_id

    def inbound_opt_out_stop_user_ids(
        wa_id: str,
        external_user_id: str,
    ) -> tuple[str, ...]:
        """Los ids cuyo opt-out frena a quien escribe.

        Sin manifiesto, el de siempre. Con manifiesto, el resuelto y despues
        cada forma del wa_id: un opt-out guardado bajo 521… frena igual a
        quien hoy la base conoce como 52….
        """
        if not whatsapp_inbound_equivalence:
            return (external_user_id,)
        return tuple(
            dict.fromkeys(
                (external_user_id, wa_id, *equivalent_whatsapp_phones(wa_id))
            )
        )

    def agent_link_campaign_offer(
        context: dict[str, object] | None, *, link_product: str | None = None
    ) -> SegmentOfferLink | None:
        """La oferta de la campana del turno para el link del agente (E-410), o None.

        Solo la llama la rama del link con AGENT_CAMPAIGN_OFFER_LINK_ENABLED. La
        oferta es de su producto (``[oferta].producto``, o el principal): un link
        de otro producto sale como siempre (la misma regla que el cupon, D10 de
        E-338). Los logs dicen la clave de la campana, nunca el codigo.
        """
        campaign = segment_link_offer(
            segment_catalog,
            context.get(SEGMENT_CONTEXT_KEY) if isinstance(context, dict) else None,
        )
        if campaign is None:
            return None
        conversation_ref = (
            context.get("conversation_ref") if isinstance(context, dict) else None
        )
        if not segment_coupon_fits_product(
            campaign,  # type: ignore[arg-type]
            link_product=link_product,
            principal_product=commercial_ally_routes.principal.key,
        ):
            logger.info(
                "segment_link_offer_other_product key=%s product=%s conversation=%s",
                campaign.key,
                link_product,
                conversation_ref,
            )
            return None
        logger.info(
            "segment_link_offer key=%s conversation=%s", campaign.key, conversation_ref
        )
        return campaign

    def agent_link_coupon_code(
        context: dict[str, object] | None, *, link_product: str | None = None
    ) -> str | None:
        """El cupon que lleva el link del agente (E-148 y, con el flag, E-183).

        Con ``PAYMENT_LINK_COUPON_RECOVERY_ONLY`` el cupon va solo si la
        conversacion tuvo un toque de recuperacion: lo que el turno ya le dijo
        al agente (``coupon_applied``, que marca el barrido del historial
        canonico). Si el turno no lo decidio, el link sale sin cupon: el
        agente no pudo prometer un 10 % que no sabia.

        Con un segmento vigente que trae cupon (PR-A2, E-338), manda el de la
        campana: reemplaza al fijo y no depende del toque de recuperacion (D1 y
        D2). Sin segmentos, todo como antes. El cupon de la campana es de su
        producto (``[oferta].producto``, o el principal): un link de otro
        producto sale como siempre (D10).
        """
        campaign = segment_link_coupon(
            segment_catalog,
            context.get(SEGMENT_CONTEXT_KEY) if isinstance(context, dict) else None,
        )
        if campaign is not None:
            conversation_ref = (
                context.get("conversation_ref") if isinstance(context, dict) else None
            )
            if segment_coupon_fits_product(
                campaign,
                link_product=link_product,
                principal_product=commercial_ally_routes.principal.key,
            ):
                logger.info(
                    "segment_link_coupon key=%s conversation=%s",
                    campaign.key,
                    conversation_ref,
                )
                return campaign.code
            logger.info(
                "segment_link_coupon_other_product key=%s product=%s conversation=%s",
                campaign.key,
                link_product,
                conversation_ref,
            )
        code = settings.payment_link_coupon_code
        if code is not None and not fixed_coupon_fits_product(
            link_product=link_product,
            principal_product=commercial_ally_routes.principal.key,
        ):
            # E-616: el cupon fijo es del principal; el link de otro producto
            # sale sin cupon y sin ``coupon_applied`` adelantado.
            logger.info(
                "payment_link_coupon_other_product product=%s conversation=%s",
                link_product,
                context.get("conversation_ref") if isinstance(context, dict) else None,
            )
            return None
        if code is None or not settings.payment_link_coupon_recovery_only:
            return code
        applied = coupon_applied_in_context(context)
        logger.info(
            "payment_link_coupon recovery_touch=%s",
            {True: "yes", False: "no", None: "undecided"}[applied],
        )
        return code if applied else None

    async def settle_campaign_answer(
        conversation_id: int, entry_turn: object, delivery_id: str
    ) -> None:
        # E-317: lo que contesto la persona a la pregunta de entrada, si el turno
        # la llevaba. Nunca rompe el turno.
        if campaign_inbound is None or entry_turn is None:
            return
        read = getattr(shadow_processor, "get_campaign_answer", None)
        answer = read(delivery_id=delivery_id) if read is not None else None
        await campaign_inbound.settle(
            conversation_id=conversation_id,
            turn=entry_turn,  # type: ignore[arg-type]
            answer=answer,
        )

    async def run_shadow_with_canonical_history(
        *,
        delivery_id: str,
        current_message_id: int | None,
        batch_message_ids: tuple[int, ...],
        context: dict[str, object],
        expected_jid: str | None = None,
        opt_out_only: bool = False,
        answer_opted_out_contact: bool = False,
        confirm_new_opt_out: Callable[..., Awaitable[None]] | None = None,
        conversation_labels_now: tuple[str, ...] = (),
    ) -> CanonicalWorkResult:
        if control_client is None or settings.agent_bot_id is None:
            if opt_out_only:
                return CanonicalWorkResult(proposal=None)
            if shadow_processor is not None:
                shadow_processor.record_failure(
                    delivery_id=delivery_id,
                    reason="chatwoot_history_not_configured",
                )
            return CanonicalWorkResult(proposal=None)
        conversation_id = int(str(context["conversation_ref"]))
        try:
            if opt_out_enforcement_enabled:
                assert settings.chatwoot_inbox_id is not None
                await control_client.validate_conversation_authority(
                    conversation_id=conversation_id,
                    expected_inbox_id=settings.chatwoot_inbox_id,
                    **(
                        {"expected_jid": expected_jid}
                        if expected_jid is not None
                        else {}
                    ),
                )
            history = await control_client.get_conversation_messages(
                conversation_id=conversation_id,
                limit=max(200, len(set(batch_message_ids)) + 19),
                required_message_ids=batch_message_ids,
            )
        except ChatwootHistoryScanLimitError as exc:
            raise RuntimeError("chatwoot_history_scan_limit_exceeded") from exc
        except (httpx.HTTPError, ChatwootProtocolError) as exc:
            raise RetryableChatwootWorkError(
                "chatwoot_canonical_history_unavailable"
            ) from exc
        if audio_transcriber is not None:
            # Sin esto, la normalizacion saltea todo mensaje sin texto: un audio
            # desaparece del historial y el agente nunca sabe que existio.
            history = await audio_transcriber.enrich_history(history)
        if settings.inbound_attachment_without_text_enabled:
            # E-315: lo mismo con una imagen, un sticker o un documento sin
            # texto, que si no desaparecen del historial.
            history = describe_attachments_without_text(history)
        # E-183: con el flag, el agente sabe si el link que saldria trae el 10 %.
        mark_payment_link_coupon(
            context,
            history,
            coupon_code=settings.payment_link_coupon_code,
            recovery_only=settings.payment_link_coupon_recovery_only,
            several_products=several_products,
        )
        normalized = _normalize_chatwoot_history(
            history,
            agent_bot_id=settings.agent_bot_id,
            include_team_messages=settings.conversation_resume_enabled,
        )
        current_index = next(
            (
                index
                for index, message in enumerate(normalized)
                if current_message_id is not None
                and message.get("_message_ref") == str(current_message_id)
            ),
            None,
        )
        if current_index is None:
            raise CanonicalHistoryIncompleteError(
                "current_message_not_in_canonical_history"
            )
        normalized = normalized[: current_index + 1]
        message_indexes = {
            message.get("_message_ref"): index
            for index, message in enumerate(normalized)
        }
        expected_refs = {str(message_id) for message_id in batch_message_ids}
        # E-380: sin INBOUND_ATTACHMENT_WITHOUT_TEXT_ENABLED una foto sin texto
        # no tiene lugar en el historial normalizado. Agrupada con un texto, no
        # puede frenar el turno: se atiende el texto y la foto queda como queda
        # una foto sola, en Chatwoot y sin pasar por el agente.
        skipped_attachment_refs = (
            attachment_without_text_refs(history) & expected_refs
        )
        if skipped_attachment_refs:
            logger.warning(
                "chatwoot_batch_attachment_without_text_skipped "
                "conversation=%s messages=%s",
                conversation_id,
                ",".join(sorted(skipped_attachment_refs)),
            )
            expected_refs -= skipped_attachment_refs
        if not expected_refs.issubset(message_indexes):
            raise CanonicalHistoryIncompleteError(
                "batched_messages_not_in_canonical_history"
            )
        sender_jid = expected_jid or settings.allowed_jid
        external_user_id = sender_jid.split("@", 1)[0] if sender_jid else ""
        if not external_user_id.isdigit():
            raise CanonicalHistoryIncompleteError(
                "canonical_external_user_id_invalid"
            )
        inbound_wa_id = external_user_id
        external_user_id = await resolve_inbound_external_user_id(
            inbound_wa_id,
            conversation_id=conversation_id,
        )
        prior_opt_out = False
        if opt_out_enforcement_enabled:
            assert shared_supabase is not None
            assert settings.chatwoot_account_id is not None
            assert settings.chatwoot_inbox_id is not None
            stopped_user_id: str | None = None
            for stop_user_id in inbound_opt_out_stop_user_ids(
                inbound_wa_id, external_user_id
            ):
                try:
                    stopped = await shared_supabase.has_chatwoot_opt_out_stop(
                        chatwoot_account_id=settings.chatwoot_account_id,
                        chatwoot_inbox_id=settings.chatwoot_inbox_id,
                        chatwoot_conversation_id=conversation_id,
                        external_user_id=stop_user_id,
                    )
                except SupabaseError as exc:
                    raise RetryableChatwootWorkError(
                        "chatwoot_opt_out_stop_check_failed"
                    ) from exc
                if stopped:
                    stopped_user_id = stop_user_id
                    break
            if stopped_user_id is not None:
                try:
                    reconciliation = (
                        await shared_supabase.reconcile_chatwoot_opt_out_stop(
                            chatwoot_account_id=settings.chatwoot_account_id,
                            chatwoot_inbox_id=settings.chatwoot_inbox_id,
                            chatwoot_conversation_id=conversation_id,
                            external_user_id=stopped_user_id,
                        )
                    )
                except SupabaseError as exc:
                    raise RetryableChatwootWorkError(
                        "chatwoot_opt_out_reconciliation_failed"
                    ) from exc
                logger.info(
                    "chatwoot_opt_out_reconciled outcome=%s event_id=%s",
                    reconciliation.outcome,
                    reconciliation.opt_out_event_id,
                )
                if opt_out_only or not answer_opted_out_contact:
                    return CanonicalWorkResult(
                        proposal=None, stopped=True, prior_opt_out=True
                    )
                # F-036 (D9, 2026-10-24): quien se dio de baja y escribe por su
                # cuenta recibe respuesta del agente. La baja sigue para todo lo
                # que sale de nosotros: la reconciliacion de arriba la vuelve a
                # aplicar, y una baja nueva en este mismo mensaje se registra
                # abajo y corta igual que siempre.
                prior_opt_out = True

        if settings.chatwoot_durable_opt_out_enabled:
            assert shared_supabase is not None
            assert settings.chatwoot_account_id is not None
            assert settings.chatwoot_inbox_id is not None
            batch_messages = [
                message
                for message in normalized
                if message.get("_message_ref") in expected_refs
                and message.get("actor") == "prospect"
            ]
            opt_out_match = detect_explicit_opt_out(
                [message["text"] for message in batch_messages]
            )
            if opt_out_match is not None:
                matched_message = batch_messages[opt_out_match.message_index]
                message_ref = matched_message.get("_message_ref")
                created_at = matched_message.get("_created_at")
                if (
                    message_ref is None
                    or created_at is None
                    or not external_user_id.isdigit()
                ):
                    raise CanonicalHistoryIncompleteError(
                        "canonical_opt_out_evidence_incomplete"
                    )
                occurred_at = datetime.fromtimestamp(
                    int(created_at), tz=UTC
                ).isoformat()
                # E-107: con el flag, una baja nueva se confirma con una linea.
                # Una baja de quien ya estaba dado de baja (prior_opt_out) no
                # repite la confirmacion.
                confirming = (
                    settings.opt_out_confirmation_enabled
                    and confirm_new_opt_out is not None
                )
                async with (
                    opt_out_projection_lock
                    if confirming and opt_out_projection_lock is not None
                    else nullcontext()
                ):
                    try:
                        result = (
                            await shared_supabase.apply_chatwoot_inbound_opt_out(
                                chatwoot_account_id=settings.chatwoot_account_id,
                                chatwoot_inbox_id=settings.chatwoot_inbox_id,
                                chatwoot_conversation_id=conversation_id,
                                chatwoot_message_id=int(message_ref),
                                external_user_id=external_user_id,
                                occurred_at=occurred_at,
                                rule_key=opt_out_match.rule_key,
                            )
                        )
                    except SupabaseError as exc:
                        raise RetryableChatwootWorkError(
                            "chatwoot_opt_out_apply_failed"
                        ) from exc
                    logger.info(
                        "chatwoot_opt_out_stopped outcome=%s event_id=%s",
                        result.outcome,
                        result.opt_out_event_id,
                    )
                    if confirming:
                        assert confirm_new_opt_out is not None
                        if prior_opt_out:
                            logger.info(
                                "opt_out_confirmation_skipped reason=prior_opt_out "
                                "conversation=%s",
                                conversation_id,
                            )
                        elif result.outcome not in OPT_OUT_CONFIRMATION_OUTCOMES:
                            logger.info(
                                "opt_out_confirmation_skipped reason=%s "
                                "conversation=%s",
                                result.outcome,
                                conversation_id,
                            )
                        else:
                            await confirm_new_opt_out(
                                conversation_id=conversation_id,
                                trigger_message_id=(
                                    current_message_id
                                    if current_message_id is not None
                                    else int(message_ref)
                                ),
                            )
                # Sin prior_opt_out a proposito: es una baja nueva, no la
                # derivacion de la v1.10.2 (que con manifiesto ya no corre).
                return CanonicalWorkResult(proposal=None, stopped=True)
        if opt_out_only:
            # Only the stop and the opt-out were asked for: the agent does
            # not run.
            return CanonicalWorkResult(proposal=None)
        first_batch_index = min(
            (message_indexes[message_ref] for message_ref in expected_refs),
            default=current_index,
        )
        # E-311: cuantas respuestas del agente hubo antes de este turno (desde el
        # ultimo /nuevo). Solo se usa si va un segmento: dice si llego tarde.
        agent_replies_before = sum(
            1
            for message in _history_after_latest_reset(normalized[:first_batch_index])
            if message["actor"] == "assistant"
        )
        entry_turn = None
        if prior_opt_out:
            # E-355: quien se dio de baja no recibe la oferta ni el cupon de una
            # campana aunque ya tuviera la etiqueta: se le contesta normal (el
            # SOUL comun, D10). Vale para toda entrada `segments`, de la base o
            # del manifiesto; lo que lee la entrada del agente, el cupon del
            # carrito y el link del agente sale de este mismo contexto.
            dropped_segments = context.pop(SEGMENT_CONTEXT_KEY, None)
            if isinstance(dropped_segments, list):
                for entry in dropped_segments:
                    logger.info(
                        "segment_opted_out_skipped key=%s conversation=%s",
                        entry.get("key") if isinstance(entry, dict) else None,
                        conversation_id,
                    )
        if campaign_inbound is not None and not prior_opt_out:
            # E-317: la palabra clave del primer mensaje pone la etiqueta de la
            # campana antes de armar el pedido, y a quien escribio por su cuenta
            # sin ella le va el aviso con la pregunta de entrada. A quien se dio
            # de baja no: se le contesta normal (el SOUL comun, D10), sin la
            # pregunta, sin etiqueta y sin cupon.
            entry_turn = await campaign_inbound.turn(
                conversation_id=conversation_id,
                history=history,
                history_complete=len(history)
                < max(200, len(set(batch_message_ids)) + 19),
                messages=_history_after_latest_reset(normalized),
                batch_refs=expected_refs,
                labels=conversation_labels_now,
                agent_replies_before=agent_replies_before,
            )
            if entry_turn.labels and segment_catalog is not None:
                entry_entries = _segment_context(
                    segment_catalog,
                    payload={
                        "conversation": {
                            "labels": [*conversation_labels_now, *entry_turn.labels]
                        }
                    },
                    conversation_id=conversation_id,
                )
                if entry_entries:
                    context[SEGMENT_CONTEXT_KEY] = entry_entries
        keyword_turn = None
        if keyword_rule_live is not None and not prior_opt_out:
            # Z1 3.9: despues de la entrada a la campana (la campana gana, D-39.3).
            # A quien se dio de baja no se le pone la etiqueta ni la nota.
            keyword_turn = await keyword_rule_live.turn(
                conversation_id=conversation_id,
                history=history,
                history_complete=len(history)
                < max(200, len(set(batch_message_ids)) + 19),
                messages=_history_after_latest_reset(normalized),
                batch_refs=expected_refs,
                agent_replies_before=agent_replies_before,
            )
            if (
                keyword_flow_live is not None
                and keyword_turn.rule is not None
                and keyword_turn.message_ref is not None
            ):
                # Z2 3.9: el flujo de la regla, si lo hay. La conversacion y el
                # contacto de la bandeja (quien escribio); la base resuelve el
                # contacto y aplica los frenos. Nunca frena el turno (D-Z2.8).
                await keyword_flow_live.start(
                    rule=keyword_turn.rule,
                    conversation_id=conversation_id,
                    message_ref=keyword_turn.message_ref,
                    destination=external_user_id,
                )
        if (
            settings.recovery_coupon_by_reply_enabled
            and whatsapp_inbound_equivalence
            and shared_supabase is not None
        ):
            # E-267: antes del agente, para que su entrada ya sepa del cupon.
            # Despues de la palabra clave (E-338, D9): asi el freno del cupon
            # del carrito ve tambien el segmento que puso la palabra clave.
            await recovery_coupon_turn(
                context=context,
                history=history,
                conversation_id=conversation_id,
                external_user_id=external_user_id,
                phone=inbound_wa_id,
                current_message=normalized[-1] if normalized else None,
                prior_opt_out=prior_opt_out,
            )
        turn_coupon = segment_link_coupon(
            segment_catalog, context.get(SEGMENT_CONTEXT_KEY)
        )
        if (
            turn_coupon is not None
            and len(commercial_ally_routes) == 1
            and segment_coupon_fits_product(
                turn_coupon,
                link_product=commercial_ally_routes.principal.key,
                principal_product=commercial_ally_routes.principal.key,
            )
        ):
            # PR-A2 (D2): el link va con el cupon de la campana, haya habido o
            # no un toque de recuperacion. Solo con un producto: con varios, el
            # producto del link lo elige el agente despues (D11).
            mark_segment_link_coupon(context)
        normalized = normalized[max(0, first_batch_index - 19) :]
        normalized = _history_after_latest_reset(normalized)
        public_messages = [
            {
                "actor": message["actor"],
                "text": message["text"],
                **_sent_at(message),
            }
            for message in normalized
        ]
        enriched_context = {**context, "messages": public_messages}
        if prior_opt_out:
            # El SOUL comun: contestar normal, sin ofrecer seguimiento ni pedir
            # permiso para escribirle, y el link solo si lo pide (D10).
            enriched_context["opted_out_contact"] = True
        if shadow_processor is None:
            return CanonicalWorkResult(proposal=None, prior_opt_out=prior_opt_out)
        if shadow_processor.has_result(delivery_id=delivery_id):
            await settle_campaign_answer(conversation_id, entry_turn, delivery_id)
            return CanonicalWorkResult(
                proposal=shadow_processor.get_completed_proposal(
                    delivery_id=delivery_id
                ),
                prior_opt_out=prior_opt_out,
            )
        # Los segmentos del turno (E-311): los que nombra la entrada, como
        # `system` aparte despues del base. Sin ninguno, la llamada es la de
        # siempre (un procesador sin `extra_system` sigue sirviendo).
        segment_blocks = (
            tuple(
                TurnSegment(segment=block, agent_replies_before=agent_replies_before)
                for block in segment_catalog.blocks_for(
                    enriched_context.get(SEGMENT_CONTEXT_KEY)
                )
            )
            if segment_catalog is not None
            else ()
        )
        for block in segment_blocks:
            if block.activated_late:
                # La etiqueta tiene que estar antes del primer turno del agente
                # (Dan, 03/11): un turno con el segmento y respuestas del agente
                # antes se ve en el log, y en la procedencia se mide si fue el
                # primero de la conversacion con el segmento.
                logger.warning(
                    "segment_after_agent_replies key=%s version=%s "
                    "agent_replies_before=%s conversation=%s",
                    block.key,
                    block.version,
                    block.agent_replies_before,
                    conversation_id,
                )
        turn_blocks = (
            (*segment_blocks, entry_turn.notice)
            if entry_turn is not None and entry_turn.notice is not None
            else segment_blocks
        )
        # 5.3 de Z1 (agent-temporary-instruction-v1): la instruccion temporal
        # va en todos los turnos, despues del conocimiento base y antes de los
        # segmentos (D11). Vencida o sin instruccion, el pedido es el de
        # siempre. Sin el flag no existe.
        instruction_block = (
            temporary_instruction_live.block(datetime.now(UTC))
            if temporary_instruction_live is not None
            else None
        )
        if instruction_block is not None:
            turn_blocks = (instruction_block, *turn_blocks)
            logger.info(
                "temporary_instruction_context id=%s version=%s sha256=%s conversation=%s",
                instruction_block.key,
                instruction_block.version,
                instruction_block.sha256,
                conversation_id,
            )
        if keyword_turn is not None and keyword_turn.note is not None:
            # D13: la nota de la palabra clave, ultima. Sin regla, el pedido de siempre.
            turn_blocks = (*turn_blocks, keyword_turn.note)
        # E-681 (handoff-return-to-agent-v1): la conversacion volvio al agente
        # porque nadie del equipo contesto la derivacion. La instruccion va al
        # final, en los turnos de la hora siguiente. Sin el flag no existe.
        handoff_returner_now = (
            handoff_wait_alert_sweeper.returner
            if handoff_wait_alert_sweeper is not None
            else None
        )
        return_note = (
            handoff_returner_now.note_for(conversation_id)
            if handoff_returner_now is not None
            else None
        )
        if return_note is not None:
            turn_blocks = (*turn_blocks, return_note)
            logger.info("handoff_wait_return_note conversation=%s", conversation_id)
        await shadow_processor.run(
            delivery_id=delivery_id,
            context=enriched_context,
            **({"extra_system": turn_blocks} if turn_blocks else {}),
        )
        await settle_campaign_answer(conversation_id, entry_turn, delivery_id)
        return CanonicalWorkResult(
            proposal=shadow_processor.get_completed_proposal(delivery_id=delivery_id),
            prior_opt_out=prior_opt_out,
        )

    def classify_scoped_chatwoot_event(
        payload: dict[str, object],
    ) -> EventDecision:
        if (
            settings.chatwoot_account_id is None
            and settings.chatwoot_inbox_id is None
        ):
            return classify_chatwoot_event(
                payload,
                allowed_jid=settings.allowed_jid,
                agent_bot_id=settings.agent_bot_id,
            )
        return classify_chatwoot_event(
            payload,
            allowed_jid=settings.allowed_jid,
            agent_bot_id=settings.agent_bot_id,
            expected_account_id=settings.chatwoot_account_id,
            expected_inbox_id=settings.chatwoot_inbox_id,
            allow_any_scoped_sender=(
                settings.chatwoot_scoped_inbound_senders_enabled
            ),
        )

    def label_removal_to_resume(payload: dict[str, object]) -> LabelRemoval | None:
        """E-571: el ``conversation_updated`` que saca la pausa y se procesa.

        Con el flag apagado (default) devuelve None siempre y el evento sigue
        el camino de hoy (solo captura). Prendido, exige lo mismo que la
        reanudacion por mensaje entrante: CONVERSATION_RESUME_ENABLED, la
        admision durable (cut B), el cliente de control y Supabase.
        """
        if not (
            settings.chatwoot_label_removal_resume_enabled
            and settings.conversation_resume_enabled
            and settings.chatwoot_cut_b_admission_enabled
            and isinstance(control_client, ChatwootClient)
            and shared_supabase is not None
            and chatwoot_inbox is not None
        ):
            return None
        return classify_chatwoot_label_removal(
            payload,
            label="automation_paused",
            expected_inbox_id=settings.chatwoot_inbox_id,
            expected_account_id=settings.chatwoot_account_id,
            allowed_jid=settings.allowed_jid,
            allow_any_scoped_sender=(
                settings.chatwoot_scoped_inbound_senders_enabled
            ),
        )

    async def resume_after_label_removal(
        delivery_id: str, removal: LabelRemoval
    ) -> None:
        # La clave de idempotencia sale de la entrega: un reintento de la
        # misma entrega da 'replayed' y no reanuda dos veces. Hex de sha256
        # para cumplir el formato de la RPC (^[a-z0-9:_-]{1,200}$).
        delivery_digest = hashlib.sha256(delivery_id.encode("utf-8")).hexdigest()
        if settings.conversation_resume_enabled and isinstance(
            control_client, ChatwootClient
        ):
            # D-2 del PR #468, cerrado por E-577: la base decide si habia
            # pausa (resume_paused_conversation_by_operator_v1, migracion
            # 20261128200000): sin pausa da 'not_paused' sin escribir nada;
            # pausada, marca atendida una derivacion 'projected' que nadie
            # contesto (parte 1 de E-539) y reanuda con operator_request.
            resumed = await _resume_paused_conversation(
                control_client=control_client,
                supabase=shared_supabase,
                settings=settings,
                conversation_id=removal.conversation_id,
                expected_jid=removal.sender_jid,
                durable_pause_recorded=True,
                command_key=(
                    f"resume:{removal.conversation_id}:label:"
                    f"{delivery_digest[:32]}"
                ),
                label_removal_only=True,
            )
            logger.info(
                "chatwoot_label_removal_resume conversation=%s resumed=%s",
                removal.conversation_id,
                resumed,
            )

    def resolution_to_close(
        payload: dict[str, object],
    ) -> ConversationResolved | None:
        """Parte 3 de E-539: el ``conversation_updated`` que resuelve la conversacion.

        Con el flag apagado (default) devuelve None siempre y el evento sigue
        el camino de hoy (``unsupported_event``, 200 ignorado, sin captura).
        Prendido, exige la admision durable (cut B), el cliente de control y
        Supabase.
        """
        if not (
            settings.chatwoot_resolved_close_enabled
            and settings.chatwoot_cut_b_admission_enabled
            and isinstance(control_client, ChatwootClient)
            and shared_supabase is not None
            and chatwoot_inbox is not None
        ):
            return None
        return classify_chatwoot_conversation_resolved(
            payload,
            expected_inbox_id=settings.chatwoot_inbox_id,
            expected_account_id=settings.chatwoot_account_id,
            allowed_jid=settings.allowed_jid,
            allow_any_scoped_sender=(
                settings.chatwoot_scoped_inbound_senders_enabled
            ),
        )

    async def close_after_resolution(
        delivery_id: str, resolved: ConversationResolved
    ) -> None:
        """Cierra la conversacion del setter que el equipo resolvio (parte 3 de E-539).

        Antes relee la conversacion: si ya no esta resuelta (la reabrieron
        entre el evento y el trabajo) no se cierra nada. La identidad se
        verifica como en la reanudacion. Una falla de red con Chatwoot, una de
        Supabase o el proyector de notas trabajando se reintentan (tope de 8);
        la clave por entrega hace seguro el reintento.
        """
        if not isinstance(control_client, ChatwootClient) or shared_supabase is None:
            return
        if settings.chatwoot_inbox_id is None:
            return
        try:
            snapshot = await control_client.get_canonical_conversation_snapshot(
                conversation_id=resolved.conversation_id,
                expected_inbox_id=settings.chatwoot_inbox_id,
                anchor_message_id=None,
                expected_jid=resolved.sender_jid,
            )
        except httpx.HTTPError as exc:
            raise LabelRemovalResumeTransientError(
                "chatwoot_resolved_close_snapshot_failed"
            ) from exc
        except ChatwootProtocolError as exc:
            logger.info(
                "chatwoot_resolved_close_skipped conversation=%s reason=%s",
                resolved.conversation_id,
                exc,
            )
            return
        if snapshot.status != "resolved":
            logger.info(
                "chatwoot_resolved_close_skipped conversation=%s reason=status_%s",
                resolved.conversation_id,
                snapshot.status,
            )
            return
        # P-1 (Dan, 28/11): solo en una bandeja sin lock_to_single_conversation.
        # Con lock, Chatwoot reabre la misma conversacion cuando la persona
        # vuelve a escribir, y la admision base no acepta una conversacion
        # cerrada (evidence_conflict): ese mensaje quedaria sin respuesta. Si
        # el valor no es exactamente False (con lock, ausente o de otra
        # forma), no se cierra.
        try:
            inbox = await control_client.get_inbox(inbox_id=settings.chatwoot_inbox_id)
        except httpx.HTTPError as exc:
            raise LabelRemovalResumeTransientError(
                "chatwoot_resolved_close_inbox_failed"
            ) from exc
        except ChatwootProtocolError as exc:
            logger.info(
                "chatwoot_resolved_close_skipped conversation=%s reason=inbox_%s",
                resolved.conversation_id,
                exc,
            )
            return
        lock = inbox.get("lock_to_single_conversation", "missing")
        if lock is not False:
            logger.info(
                "chatwoot_resolved_close_skipped conversation=%s reason=inbox_lock_%s",
                resolved.conversation_id,
                str(lock).lower(),
            )
            return
        delivery_digest = hashlib.sha256(delivery_id.encode("utf-8")).hexdigest()
        try:
            result = await shared_supabase.close_resolved_conversation(
                external_conversation_id=resolved.conversation_id,
                command_key=(
                    f"close:{resolved.conversation_id}:resolved:"
                    f"{delivery_digest[:32]}"
                ),
            )
        except SupabaseError as exc:
            raise LabelRemovalResumeTransientError(
                "chatwoot_resolved_close_rpc_failed"
            ) from exc
        if result.outcome == "blocked_pending_projection":
            # El proyector de notas todavia trabaja: se reintenta (tope de 8)
            # en vez de dejar la 'paused_human' muerta para siempre.
            raise LabelRemovalResumeTransientError(
                "chatwoot_resolved_close_pending_projection"
            )
        logger.info(
            "chatwoot_resolved_close conversation=%s outcome=%s",
            resolved.conversation_id,
            result.outcome,
        )

    async def process_chatwoot_work(
        delivery_id: str,
        payload: dict[str, object],
        batch_message_ids: tuple[int, ...],
        *,
        exhausted_handoff_reason: str | None = None,
    ) -> None:
        decision = classify_scoped_chatwoot_event(payload)
        if decision.action == "pause_automation":
            if not settings.chatwoot_human_pause_enabled:
                return
            conversation = payload.get("conversation")
            conversation_id = (
                conversation.get("id") if isinstance(conversation, dict) else None
            )
            if (
                control_client is None
                or not isinstance(conversation_id, int)
                or isinstance(conversation_id, bool)
            ):
                raise RuntimeError("chatwoot_pause_not_configured")
            await control_client.ensure_conversation_label(
                conversation_id=conversation_id,
                label="automation_paused",
                expected_inbox_id=(
                    settings.chatwoot_inbox_id
                    if settings.chatwoot_scoped_inbound_senders_enabled
                    else None
                ),
                expected_jid=(
                    decision.sender_jid
                    if settings.chatwoot_scoped_inbound_senders_enabled
                    else None
                ),
            )
            # Una persona del equipo acaba de escribir: eso es exactamente
            # atender la derivacion que estaba esperando. Mientras ninguna
            # quede atendida, la reactivacion no manda plantillas y la
            # respuesta del lead no devuelve la conversacion al agente.
            #
            # El momento se toma del reloj del bridge, no del payload: el
            # unico fixture capturado de message_created es de un entrante
            # (chatwoot_paused_lead_reply_inbox_9_conv_177_20260925.json), y
            # un payload saliente de una persona todavia no se capturo. La
            # diferencia es de segundos y la RPC recorta cualquier fecha
            # futura.
            #
            # Falla blanda a proposito: la pausa ya quedo puesta, que es lo
            # que protege al lead. Si la marca no sale, la derivacion sigue
            # contando como pendiente y lo unico que pasa es que nadie
            # reactiva esa conversacion.
            if shared_supabase is not None:
                try:
                    await shared_supabase.mark_human_handoff_attended(
                        external_conversation_id=conversation_id,
                        attended_at=datetime.now(UTC).isoformat(),
                    )
                except Exception:
                    logger.warning(
                        "human_handoff_attendance_failed conversation=%s",
                        conversation_id,
                    )
            return
        if decision.reason == "unsupported_event":
            removal = label_removal_to_resume(payload)
            if removal is not None:
                await resume_after_label_removal(delivery_id, removal)
            # Parte 3 de E-539: un mismo evento puede resolver y sacar la
            # etiqueta; la reanudacion ya no aplica a una resuelta (no esta
            # 'open').
            resolution = resolution_to_close(payload)
            if resolution is not None:
                await close_after_resolution(delivery_id, resolution)
            return
        if decision.reason == "invalid_message_id":
            raise RuntimeError("chatwoot_invalid_message_id")
        if not decision.accepted:
            return
        # Con varios productos, lo que hizo la persona se lee una vez, aca: da las
        # etiquetas y lo reusa la entrada del agente.
        inbound_person_activity: tuple[tuple[str, PersonActivity], ...] | None = None
        # 5.4: los productos de esta conversacion en este turno, para la pausa
        # por producto (la etiqueta sale por un macro y el webhook trae las de
        # antes).
        turn_product_keys: tuple[str, ...] = ()
        if product_labelers:
            # Antes de la admision y de la pausa, a proposito: la etiqueta dice de
            # que producto es la conversacion, la atienda el agente o una persona.
            # Es de falla blanda: ensure no lanza.
            labeled_conversation = payload.get("conversation")
            labeled_conversation_id = (
                labeled_conversation.get("id")
                if isinstance(labeled_conversation, dict)
                else None
            )
            if isinstance(labeled_conversation_id, int):
                if several_products:
                    # La de cada producto que aparece en lo que hizo la persona.
                    # Sin nada, ninguna: no se adivina el producto.
                    inbound_person_activity = await _read_person_activity(
                        _whatsapp_digits(decision.sender_jid)
                    )
                    turn_product_keys = tuple(
                        activity_product
                        for activity_product, _ in inbound_person_activity or ()
                    )
                    await label_products(
                        labeled_conversation_id,
                        turn_product_keys,
                        source="entrante",
                    )
                else:
                    turn_product_keys = tuple(product_labelers)
                    await label_products(
                        labeled_conversation_id, product_labelers, source="entrante"
                    )
        scoped_expected_jid = (
            decision.sender_jid
            if settings.chatwoot_scoped_inbound_senders_enabled
            else None
        )
        durable_reply_authorizer: Callable[[], Awaitable[bool]] | None = None
        external_user_id = ""

        async def send_scoped_agent_bot_reply(
            *,
            conversation_id: int,
            trigger_message_id: int,
            content: str,
            part_index: int = 1,
            part_count: int = 1,
            prior_parts: tuple[str, ...] = (),
            agent_decision: str | None = None,
            agent_reason_code: str | None = None,
        ) -> dict[str, object]:
            if control_client is None:
                raise RuntimeError("chatwoot_reply_not_configured")
            if (
                durable_reply_authorizer is not None
                and not await durable_reply_authorizer()
            ):
                return {"status": "blocked", "reason": "durable_automation_stop"}
            send_args: dict[str, object] = {
                "conversation_id": conversation_id,
                "trigger_message_id": trigger_message_id,
                "delivery_id": delivery_id,
                "content": content,
                "part_index": part_index,
                "part_count": part_count,
                "prior_parts": prior_parts,
                "expected_inbox_id": settings.chatwoot_inbox_id,
            }
            if agent_decision is not None:
                send_args["agent_decision"] = agent_decision
            if agent_reason_code is not None:
                send_args["agent_reason_code"] = agent_reason_code
            if scoped_expected_jid is None:
                return await control_client.send_agent_bot_reply(**send_args)
            return await control_client.send_agent_bot_reply(
                **send_args,
                expected_jid=scoped_expected_jid,
            )

        async def confirm_new_opt_out(
            *, conversation_id: int, trigger_message_id: int
        ) -> None:
            # E-107 (Dan, 26/10): la baja se confirma con una sola linea, sin
            # vender. Sale una vez por conversacion (la marca del mensaje), por
            # el canal de la conversacion y dentro de la ventana, porque la
            # persona acaba de escribir. No pasa por la reautorizacion durable:
            # la baja acaba de dejar la conversacion en 'blocked', y esta es la
            # unica respuesta que la baja permite. Las guardas de Chatwoot
            # siguen: si el equipo tiene la conversacion (asignada, pausada o
            # con un mensaje despues del de la persona), no sale. Una
            # confirmacion que no sale nunca frena la baja: va al log.
            if control_client is None:
                logger.warning("opt_out_confirmation_skipped reason=not_configured")
                return
            try:
                history = await control_client.get_conversation_messages(
                    conversation_id=conversation_id, limit=2000
                )
                if opt_out_confirmation_already_sent(history):
                    logger.info(
                        "opt_out_confirmation_skipped reason=already_sent "
                        "conversation=%s",
                        conversation_id,
                    )
                    return
                confirmation_args: dict[str, object] = {
                    "conversation_id": conversation_id,
                    "trigger_message_id": trigger_message_id,
                    "delivery_id": delivery_id,
                    "content": settings.opt_out_confirmation_text,
                    "expected_inbox_id": settings.chatwoot_inbox_id,
                    "agent_decision": OPT_OUT_CONFIRMATION_DECISION,
                }
                if scoped_expected_jid is not None:
                    confirmation_args["expected_jid"] = scoped_expected_jid
                result = await control_client.send_agent_bot_reply(
                    **confirmation_args  # type: ignore[arg-type]
                )
            except (
                ChatwootReplyDeliveryUnknownError,
                ChatwootProtocolError,
                httpx.HTTPError,
            ) as exc:
                logger.warning(
                    "opt_out_confirmation_not_sent conversation=%s error_type=%s",
                    conversation_id,
                    type(exc).__name__,
                )
                return
            status = result.get("status")
            if status in {"sent", "duplicate"}:
                logger.info(
                    "opt_out_confirmation_sent conversation=%s status=%s",
                    conversation_id,
                    status,
                )
            else:
                logger.info(
                    "opt_out_confirmation_skipped reason=%s conversation=%s",
                    result.get("reason", status),
                    conversation_id,
                )

        if _is_conversation_reset_message(payload):
            if not settings.automated_replies_enabled:
                return
            message_id = payload.get("id")
            conversation = payload.get("conversation")
            conversation_id = (
                conversation.get("id") if isinstance(conversation, dict) else None
            )
            if (
                control_client is None
                or not isinstance(message_id, int)
                or isinstance(message_id, bool)
                or not isinstance(conversation_id, int)
                or isinstance(conversation_id, bool)
            ):
                raise RuntimeError("chatwoot_reset_reply_not_configured")
            if opt_out_enforcement_enabled:
                assert shared_supabase is not None
                assert settings.chatwoot_account_id is not None
                assert settings.chatwoot_inbox_id is not None
                reset_expected_jid = scoped_expected_jid or settings.allowed_jid
                if reset_expected_jid is None:
                    raise RuntimeError("chatwoot_reset_external_user_id_invalid")
                external_user_id = reset_expected_jid.removesuffix(
                    "@s.whatsapp.net"
                )
                if not external_user_id.isdigit():
                    raise RuntimeError("chatwoot_reset_external_user_id_invalid")
                reset_wa_id = external_user_id
                external_user_id = await resolve_inbound_external_user_id(
                    reset_wa_id,
                    conversation_id=conversation_id,
                )
                reset_stopped_user_id: str | None = None
                for stop_user_id in inbound_opt_out_stop_user_ids(
                    reset_wa_id, external_user_id
                ):
                    try:
                        stopped = await shared_supabase.has_chatwoot_opt_out_stop(
                            chatwoot_account_id=settings.chatwoot_account_id,
                            chatwoot_inbox_id=settings.chatwoot_inbox_id,
                            chatwoot_conversation_id=conversation_id,
                            external_user_id=stop_user_id,
                        )
                    except SupabaseError as exc:
                        raise RetryableChatwootWorkError(
                            "chatwoot_reset_opt_out_stop_check_failed"
                        ) from exc
                    if stopped:
                        reset_stopped_user_id = stop_user_id
                        break
                if reset_stopped_user_id is not None:
                    try:
                        reconciliation = (
                            await shared_supabase.reconcile_chatwoot_opt_out_stop(
                                chatwoot_account_id=settings.chatwoot_account_id,
                                chatwoot_inbox_id=settings.chatwoot_inbox_id,
                                chatwoot_conversation_id=conversation_id,
                                external_user_id=reset_stopped_user_id,
                            )
                        )
                    except SupabaseError as exc:
                        raise RetryableChatwootWorkError(
                            "chatwoot_reset_opt_out_reconciliation_failed"
                        ) from exc
                    logger.info(
                        "chatwoot_reset_opt_out_reconciled outcome=%s event_id=%s",
                        reconciliation.outcome,
                        reconciliation.opt_out_event_id,
                    )
                    return
            try:
                reply_result = await send_scoped_agent_bot_reply(
                    conversation_id=conversation_id,
                    trigger_message_id=message_id,
                    content=CHATWOOT_CONVERSATION_RESET_CONFIRMATION,
                )
            except ChatwootReplyDeliveryUnknownError as exc:
                raise RetryableChatwootWorkError(
                    "reset_reply_delivery_unknown"
                ) from exc
            reply_status = reply_result.get("status")
            if reply_status == "blocked":
                return
            if reply_status not in {"sent", "duplicate"}:
                raise RuntimeError("invalid_chatwoot_reset_reply_result")
            return
        if settings.chatwoot_business_auto_reply_guard_enabled:
            # M8.m1: the business's automatic reply to our template is not the
            # person. Before the admission, the shortcuts and the agent, so the
            # message changes nothing; the person's next message goes as usual.
            auto_reply_conversation = payload.get("conversation")
            auto_reply_conversation_id = (
                auto_reply_conversation.get("id")
                if isinstance(auto_reply_conversation, dict)
                else None
            )
            if (
                isinstance(auto_reply_conversation_id, int)
                and not isinstance(auto_reply_conversation_id, bool)
                and await batch_is_a_business_auto_reply(
                    payload=payload,
                    conversation_id=auto_reply_conversation_id,
                    batch_message_ids=batch_message_ids,
                )
            ):
                logger.info(
                    "chatwoot_inbound_business_auto_reply_ignored conversation=%s",
                    auto_reply_conversation_id,
                )
                return
        if identity_link_store is not None and settings.identity_link_ask_enabled:
            # E-536 (bloque B): «Sí, fui yo» o «No más mensajes» a la pregunta del
            # correlador. Falla blanda, y la conversacion sigue su camino de
            # siempre: el agente con la «Sí», la baja de siempre con la otra.
            answer_conversation = payload.get("conversation")
            answer_conversation_id = (
                answer_conversation.get("id")
                if isinstance(answer_conversation, dict)
                else None
            )
            if isinstance(answer_conversation_id, int) and not isinstance(
                answer_conversation_id, bool
            ):
                await record_reply_if_answer(
                    identity_link_store,
                    tenant_ref=settings.commercial_ally_config.tenant_ref,
                    funnel_ref=settings.commercial_ally_config.funnel_ref,
                    conversation_id=answer_conversation_id,
                    content=payload.get("content"),
                    message_id=payload.get("id"),
                )
        admission = None
        if settings.chatwoot_cut_b_admission_enabled:
            assert shared_supabase is not None
            assert settings.chatwoot_cut_b_scope_key is not None
            assert settings.chatwoot_cut_b_scope_version is not None
            conversation = payload.get("conversation")
            conversation_id = (
                conversation.get("id") if isinstance(conversation, dict) else None
            )
            sender_jid = decision.sender_jid
            external_user_id = (
                sender_jid.removesuffix("@s.whatsapp.net")
                if isinstance(sender_jid, str)
                and sender_jid.endswith("@s.whatsapp.net")
                else ""
            )
            if (
                not isinstance(conversation_id, int)
                or isinstance(conversation_id, bool)
                or conversation_id < 1
                or not external_user_id.isdigit()
            ):
                raise RuntimeError("chatwoot_cut_b_canonical_identity_invalid")
            # Toda llamada a la base de aca en adelante usa la identidad que ya
            # existe para este movil. Lo que se valida contra Chatwoot
            # (scoped_expected_jid) sigue siendo el wa_id textual del webhook.
            external_user_id = await resolve_inbound_external_user_id(
                external_user_id,
                conversation_id=conversation_id,
            )
            if (
                settings.recovery_cart_followups_enabled
                and whatsapp_inbound_equivalence
                and is_cart_renewal_request(payload.get("content"))
                and not await batch_has_explicit_opt_out(
                    payload=payload,
                    conversation_id=conversation_id,
                    batch_message_ids=batch_message_ids,
                )
                and await request_cart_renewal(
                    payload=payload,
                    conversation_id=conversation_id,
                    external_user_id=external_user_id,
                )
            ):
                # «Quiero mi 10 %» on A2 brought Z forward: Z is the answer,
                # the agent does not run for this message.
                return
            if settings.chatwoot_post_inbound_discount_planning_enabled:
                assert settings.commercial_ally_discount_policy_key is not None
                assert settings.commercial_ally_discount_policy_version is not None
                assert settings.chatwoot_account_id is not None
                assert settings.chatwoot_inbox_id is not None
                message_id = payload.get("id")
                created_at = payload.get("created_at")
                if (
                    not isinstance(message_id, int)
                    or isinstance(message_id, bool)
                    or message_id < 1
                    or not isinstance(created_at, (int, float))
                    or isinstance(created_at, bool)
                    or not math.isfinite(created_at)
                    or created_at <= 0
                ):
                    raise RuntimeError(
                        "chatwoot_post_inbound_discount_evidence_invalid"
                    )
                try:
                    inbound_received_at = datetime.fromtimestamp(
                        created_at, tz=UTC
                    ).isoformat()
                    discount_plan = (
                        await shared_supabase.plan_commercial_ally_post_inbound_discount(
                            tenant_ref=settings.commercial_ally_config.tenant_ref,
                            funnel_ref=settings.commercial_ally_config.funnel_ref,
                            binding_version=(
                                settings.commercial_ally_config.binding_version
                            ),
                            discount_policy_key=(
                                settings.commercial_ally_discount_policy_key
                            ),
                            discount_policy_version=(
                                settings.commercial_ally_discount_policy_version
                            ),
                            chatwoot_account_id=settings.chatwoot_account_id,
                            chatwoot_inbox_id=settings.chatwoot_inbox_id,
                            chatwoot_conversation_id=conversation_id,
                            chatwoot_message_id=message_id,
                            external_user_id=external_user_id,
                            inbound_received_at=inbound_received_at,
                        )
                    )
                except (OverflowError, OSError, ValueError) as exc:
                    raise RuntimeError(
                        "chatwoot_post_inbound_discount_evidence_invalid"
                    ) from exc
                except SupabaseError as exc:
                    raise RetryableChatwootWorkError(
                        "chatwoot_post_inbound_discount_planning_failed"
                    ) from exc
                logger.info(
                    "chatwoot_post_inbound_discount_planned outcome=%s",
                    discount_plan.outcome,
                )
                return

            async def record_opt_out_without_admission(*, confirm: bool = True) -> bool:
                """Only the stop and the opt-out, without the agent.

                With a manifest, a "No mas mensajes" does not depend on the
                admission. Returns whether the person is stopped. With
                ``confirm=False`` (the global pause, 5.4) the one-line
                confirmation does not go out: pausing sends nothing.
                """
                stop_context = _shadow_context(payload)
                stop_message_id = payload.get("id")
                if (
                    stop_context is None
                    or not isinstance(stop_message_id, int)
                    or isinstance(stop_message_id, bool)
                ):
                    return False
                stop_result = await run_shadow_with_canonical_history(
                    delivery_id=delivery_id,
                    current_message_id=stop_message_id,
                    batch_message_ids=batch_message_ids,
                    context=stop_context,
                    expected_jid=scoped_expected_jid,
                    opt_out_only=True,
                    confirm_new_opt_out=confirm_new_opt_out if confirm else None,
                )
                return stop_result.stopped

            try:
                admission = await admit_inbound_commercial_case(
                    scope_key=settings.chatwoot_cut_b_scope_key,
                    scope_version=settings.chatwoot_cut_b_scope_version,
                    external_conversation_id=conversation_id,
                    external_user_id=external_user_id,
                )
            except SupabaseError as exc:
                if whatsapp_inbound_equivalence:
                    # The conversation a recovery template opened is not a
                    # draft-only inbound one, so the admission rejects every
                    # reply to that template: without this the opt-out of the
                    # person who pressed the button was never recorded and
                    # the message was retried without limit.
                    if await record_opt_out_without_admission():
                        return
                    if isinstance(exc, SupabasePermanentError):
                        # Replaying the message cannot change the answer: the
                        # reason goes to the log and the work ends as failed
                        # after the bounded attempts. Nobody answers this
                        # message from here; a person takes it in Chatwoot.
                        logger.warning(
                            "chatwoot_cut_b_admission_rejected "
                            "conversation=%s reason=%s",
                            conversation_id,
                            exc.reason,
                        )
                        raise ChatwootInboundAdmissionRejectedError(
                            "chatwoot_cut_b_admission_rejected"
                        ) from exc
                raise RetryableChatwootWorkError(
                    "chatwoot_cut_b_admission_failed"
                ) from exc

            async def reauthorize_durable_reply() -> bool:
                try:
                    authorization = (
                        await admit_inbound_commercial_case(
                            scope_key=settings.chatwoot_cut_b_scope_key,
                            scope_version=settings.chatwoot_cut_b_scope_version,
                            external_conversation_id=conversation_id,
                            external_user_id=external_user_id,
                        )
                    )
                except SupabaseError as exc:
                    raise RetryableChatwootWorkError(
                        "chatwoot_cut_b_reauthorization_failed"
                    ) from exc
                return authorization.outcome in {"created", "already_exists"}

            durable_reply_authorizer = reauthorize_durable_reply
            if settings.conversation_resume_enabled and isinstance(
                control_client, ChatwootClient
            ):
                # La pausa no es terminal: si el equipo dejo de atender esta
                # conversacion, se levanta.
                #
                # No se condiciona a que la admision haya dado 'blocked'. La
                # pausa tiene dos capas que se escriben por caminos distintos:
                # la etiqueta de Chatwoot la pone cualquier saliente de un
                # `user`, y human_takeover solo lo pone una derivacion. Medido
                # el 2026-09-23 sobre el inbox 9: de 27 conversaciones con la
                # etiqueta, 8 no tenian human_takeover (3 de ellas abiertas:
                # 114, 126 y 133). Para esas ocho la admision pasa, el agente
                # corre, y recien despues la guarda de pre-envio lo frena por
                # la etiqueta. Mirar solo la admision las dejaba afuera.
                #
                # `message_id` se toma del payload ACA, no se hereda: en este
                # camino ninguna rama anterior lo asigna (las que lo hacen,
                # el reset y la planificacion de descuento, terminan en
                # return), y como la funcion lo asigna mas abajo Python lo
                # trata como local. Leerlo sin asignar fue el
                # UnboundLocalError que el 2026-09-23 dejo sin respuesta a
                # los cinco mensajes entrantes de la noche (conv 126, 143,
                # 158 y 63). Es la clave de idempotencia de la reanudacion
                # (`resume:<conversation_id>:<message_id>`).
                resume_message_id = payload.get("id")
                if (
                    not isinstance(resume_message_id, int)
                    or isinstance(resume_message_id, bool)
                    or resume_message_id < 1
                ):
                    raise RuntimeError("chatwoot_resume_trigger_message_id_invalid")
                # La identidad contra la que se verifica la conversacion es la
                # del remitente de ESTE webhook, no ALLOWED_WHATSAPP_JID: en
                # modo scoped ese valor es el numero de prueba y ningun lead
                # real lo tiene (25/09/2026, conv 177).
                resumed = await _resume_paused_conversation(
                    control_client=control_client,
                    supabase=shared_supabase,
                    settings=settings,
                    conversation_id=conversation_id,
                    message_id=resume_message_id,
                    expected_jid=scoped_expected_jid,
                    # Con la admision bloqueada y sin etiqueta, la etiqueta la
                    # saco una persona: la pausa se levanta igual (conv 173,
                    # 25/09/2026).
                    durable_pause_recorded=admission.outcome == "blocked",
                )
                # Re-pedir la admision solo tiene sentido si estaba bloqueada.
                # Cuando ya pasaba, lo que faltaba era sacar la etiqueta, y eso
                # ya ocurrio adentro de _resume_paused_conversation.
                if resumed and admission.outcome == "blocked":
                    try:
                        admission = (
                            await admit_inbound_commercial_case(
                                scope_key=settings.chatwoot_cut_b_scope_key,
                                scope_version=(
                                    settings.chatwoot_cut_b_scope_version
                                ),
                                external_conversation_id=conversation_id,
                                external_user_id=external_user_id,
                            )
                        )
                    except SupabaseError as exc:
                        raise RetryableChatwootWorkError(
                            "chatwoot_cut_b_admission_failed"
                        ) from exc
            logger.info(
                "chatwoot_cut_b_admitted outcome=%s",
                admission.outcome,
            )
            if (
                not settings.chatwoot_cut_b_agent_enabled
                or admission.outcome in {"evidence_conflict", "blocked"}
            ):
                if whatsapp_inbound_equivalence and admission.outcome in {
                    "evidence_conflict",
                    "blocked",
                }:
                    # A derived or paused conversation gives 'blocked' and the
                    # agent does not run, but the opt-out still counts. Before
                    # this, the scan below never ran for it: conversation 50 of
                    # ATT1 pressed "No mas mensajes" on 2026-10-12 while
                    # derived, the opt-out was never recorded and the person
                    # stayed open to every following flow.
                    await record_opt_out_without_admission()
                return
        if agent_pause_live is not None:
            # 5.4 (agent-global-pause-v1, D10): con una pausa viva que alcanza
            # a esta conversacion, el agente no corre, como con la etiqueta
            # automation_paused, y no sale nada: ni respuesta, ni aviso de
            # derivacion, ni la confirmacion de una baja (la baja si se anota).
            # La conversacion queda en Chatwoot sin contestar, para el equipo,
            # y la base anota que se retuvo. Al sacar la pausa se contesta el
            # proximo mensaje; este no.
            # D-54.4: tambien la que estaba puesta cuando la persona lo
            # escribio, aunque ya se haya levantado (el monitor de trabadas
            # vuelve a admitir el mensaje y, sin la etiqueta, se contestaria).
            holding_pause = agent_pause_live.holding(
                labels=conversation_labels(payload),
                product_keys=turn_product_keys,
                message_at=agent_global_pause.message_at(payload),
            )
            if holding_pause is not None:
                held_conversation = payload.get("conversation")
                held_conversation_id = (
                    held_conversation.get("id")
                    if isinstance(held_conversation, dict)
                    else None
                )
                logger.info(
                    "agent_global_pause_held pause=%s scope=%s conversation=%s",
                    holding_pause.pause_id,
                    holding_pause.scope,
                    held_conversation_id,
                )
                if admission is not None and whatsapp_inbound_equivalence:
                    await record_opt_out_without_admission(confirm=False)
                if (
                    shared_supabase is not None
                    and isinstance(held_conversation_id, int)
                    and not isinstance(held_conversation_id, bool)
                    and held_conversation_id > 0
                ):
                    try:
                        await shared_supabase.record_agent_global_pause_hold(
                            agent_pause_instance,
                            pause_id=holding_pause.pause_id,
                            conversation_id=held_conversation_id,
                        )
                    except Exception as exc:  # noqa: BLE001 - la pausa ya freno al agente
                        logger.warning(
                            "agent_global_pause_hold_not_recorded pause=%s "
                            "conversation=%s error_type=%s",
                            holding_pause.pause_id,
                            held_conversation_id,
                            type(exc).__name__,
                        )
                return
        audio_handoff_reason: str | None = None
        if audio_transcriber is not None and needs_audio_transcription(payload):
            try:
                transcript = await audio_transcriber.transcribe_message(payload)
            except AudioTranscriptionError as exc:
                logger.warning(
                    "chatwoot_audio_transcription_failed message=%s reason=%s",
                    payload.get("id"),
                    exc.reason,
                )
                audio_handoff_reason = "audio_transcription_failed"
            else:
                payload = {**payload, "content": transcript}
        context = _shadow_context(payload)
        attachment_handoff_reason: str | None = None
        if (
            context is None
            and audio_handoff_reason is None
            and settings.inbound_attachment_without_text_enabled
        ):
            # E-315: el primer adjunto sin texto le llega al agente como un
            # texto de sistema; el segundo seguido lo toma una persona.
            attachment_handoff_reason, payload = (
                await _attachment_without_text_turn(
                    payload=payload,
                    control_client=control_client,
                    batch_message_ids=batch_message_ids,
                )
            )
            if attachment_handoff_reason is None:
                context = _shadow_context(payload)
        synthetic_handoff_reason = (
            exhausted_handoff_reason
            or audio_handoff_reason
            or attachment_handoff_reason
        )
        if context is None and synthetic_handoff_reason is None:
            # Un entrante sin texto (audio con la transcripcion apagada, imagen,
            # sticker) no llega al agente. Antes salia de aca sin dejar rastro:
            # asi se perdieron cinco audios entre el 22 y el 28/09/2026.
            logger.warning(
                "chatwoot_inbound_without_text_ignored message=%s",
                payload.get("id"),
            )
            return
        if synthetic_handoff_reason is not None:
            # Fallaron todos los modelos: el audio no se entiende y el agente no
            # puede contestar algo que no leyo. Lo toma una persona. Lo mismo
            # con el segundo adjunto sin texto seguido (E-315) y con el trabajo
            # que agoto sus intentos (E-380).
            if not settings.human_handoff_admission_enabled or admission is None:
                logger.warning(
                    "chatwoot_%s_handoff_unavailable message=%s",
                    "exhausted"
                    if exhausted_handoff_reason is not None
                    else "audio"
                    if audio_handoff_reason is not None
                    else "attachment",
                    payload.get("id"),
                )
                return
            completed_proposal: dict[str, object] | None = {
                "decision": "handoff",
                "reply": "",
                "qualification_status": "needs_human",
                "reason_code": synthetic_handoff_reason,
            }
            must_scan_canonical_history = False
        else:
            assert context is not None
            if settings.payment_link_enabled:
                context["payment_link_action"] = {
                    "enabled": True,
                    "decision": "send_payment_link",
                    "bridge_injects_exact_url": True,
                    "agent_must_not_include_url": True,
                }
            person_wa_id = (
                external_user_id
                if external_user_id.isdigit()
                else _whatsapp_digits(decision.sender_jid)
            )
            if settings.portable_hotmart_payment_failure_enabled:
                recent_failure = await _recent_payment_failure_context(
                    person_wa_id
                )
                if recent_failure is not None:
                    context["recent_payment_failure"] = recent_failure
            if segment_label_inheritance is not None:
                # E-316: la etiqueta de segmento de otra conversacion del
                # contacto, antes de que se lean las etiquetas del turno.
                payload = await segment_label_inheritance.apply(
                    payload, conversation_id=conversation_id
                )
            if agent_products:
                context["products"] = agent_products
                person_activity = await _person_activity_context(
                    person_wa_id, already_read=inbound_person_activity
                )
                if person_activity is not None:
                    context["person_activity"] = person_activity
            if settings.agent_customer_status_enabled:
                customer_status = await _customer_status_context(
                    conversation_id=conversation_id,
                    wa_id=person_wa_id,
                    payload=payload,
                )
                if customer_status is not None:
                    context[CUSTOMER_STATUS_CONTEXT_KEY] = customer_status
            if hotmart_club_reader is not None:
                hotmart_access = await _hotmart_access_context(
                    conversation_id=conversation_id,
                    wa_id=person_wa_id,
                    text=payload.get("content"),
                )
                if hotmart_access is not None:
                    context[HOTMART_ACCESS_CONTEXT_KEY] = hotmart_access
            if segment_catalog is not None:
                segment_entries = _segment_context(
                    segment_catalog,
                    payload=payload,
                    conversation_id=conversation_id,
                )
                if segment_entries:
                    context[SEGMENT_CONTEXT_KEY] = segment_entries
            completed_proposal = (
                shadow_processor.get_completed_proposal(delivery_id=delivery_id)
                if shadow_processor is not None
                else None
            )
            must_scan_canonical_history = opt_out_enforcement_enabled or (
                shadow_processor is not None
                and not shadow_processor.has_result(delivery_id=delivery_id)
            )
        async def send_handoff_notice(proposal: dict[str, object]) -> str:
            # F-034: el aviso sale antes de pedir la derivacion y antes de la
            # etiqueta automation_paused, que bloquea todo envio del agente; y
            # antes de que el worker de la proyeccion asigne la conversacion,
            # porque una persona asignada tambien lo bloquea. Si la
            # conversacion ya la tiene el equipo (asignada, pausada o con un
            # mensaje del equipo despues del de la persona), la guarda de envio
            # lo bloquea y no sale. Un aviso que no sale nunca frena la
            # derivacion: se registra y la derivacion sigue.
            if (
                control_client is None
                or not isinstance(message_id, int)
                or isinstance(message_id, bool)
                or not isinstance(conversation_id, int)
                or isinstance(conversation_id, bool)
            ):
                logger.warning("handoff_notice_skipped reason=not_configured")
                return "not_configured"
            try:
                history = await control_client.get_conversation_messages(
                    conversation_id=conversation_id, limit=2000
                )
                if handoff_notice_already_sent(history):
                    logger.info(
                        "handoff_notice_skipped reason=already_sent conversation=%s",
                        conversation_id,
                    )
                    return "already_sent"
                # E-486 (D1): fuera del horario del equipo, el aviso suma
                # cuando atiende; sin manifiesto, solo la frase fija.
                manifest_for_notice = settings.instance_manifest
                result = await send_scoped_agent_bot_reply(
                    conversation_id=conversation_id,
                    trigger_message_id=message_id,
                    content=handoff_notice_text(
                        manifest_for_notice.service_hours
                        if manifest_for_notice is not None
                        else None,
                        handoff_notice.current_time(),
                    ),
                    agent_decision=HANDOFF_NOTICE_DECISION,
                    agent_reason_code=_agent_marker(proposal.get("reason_code")),
                )
            except (
                ChatwootReplyDeliveryUnknownError,
                ChatwootProtocolError,
                httpx.HTTPError,
            ) as exc:
                logger.warning(
                    "handoff_notice_not_sent conversation=%s error_type=%s",
                    conversation_id,
                    type(exc).__name__,
                )
                return "not_sent"
            status = result.get("status")
            if status in {"sent", "duplicate"}:
                logger.info(
                    "handoff_notice_sent conversation=%s status=%s",
                    conversation_id,
                    status,
                )
                return str(status)
            logger.info(
                "handoff_notice_skipped reason=%s conversation=%s",
                result.get("reason", status),
                conversation_id,
            )
            return "blocked"

        async def send_safety_reply(proposal: dict[str, object]) -> str:
            # E-328: con riesgo para la persona, el reply del agente (la
            # indicacion de pedir ayuda) sale antes de la derivacion y de la
            # pausa, por el mismo camino y con las mismas guardas que el aviso
            # de F-034. No se mira si ya salio antes: cada vez que la persona
            # dice algo asi, lo recibe. Un mensaje que no sale nunca frena la
            # derivacion: va al log y la derivacion sigue.
            if (
                control_client is None
                or not isinstance(message_id, int)
                or isinstance(message_id, bool)
                or not isinstance(conversation_id, int)
                or isinstance(conversation_id, bool)
            ):
                logger.warning("safety_handoff_reply outcome=not_configured")
                return "not_configured"
            try:
                result = await send_scoped_agent_bot_reply(
                    conversation_id=conversation_id,
                    trigger_message_id=message_id,
                    content=safety_reply_text(
                        proposal, help_line=settings.safety_handoff_help_line
                    ),
                    agent_decision=SAFETY_REPLY_DECISION,
                    agent_reason_code=_agent_marker(proposal.get("reason_code")),
                )
            except (
                ChatwootReplyDeliveryUnknownError,
                ChatwootProtocolError,
                httpx.HTTPError,
            ) as exc:
                logger.warning(
                    "safety_handoff_reply outcome=not_sent conversation=%s "
                    "error_type=%s",
                    conversation_id,
                    type(exc).__name__,
                )
                return "not_sent"
            status = result.get("status")
            outcome = str(status) if status in {"sent", "duplicate"} else "blocked"
            logger.info(
                "safety_handoff_reply outcome=%s conversation=%s",
                outcome,
                conversation_id,
            )
            return outcome

        async def write_handoff_link_note(handoff: object) -> None:
            # F-034, D8: despues de la derivacion durable y de la pausa, una
            # nota privada con el ultimo link que le mandamos a la persona. El
            # marcador lleva el handoff_request_id: un reintento del webhook no
            # escribe otra. Nunca frena la derivacion: todo error va al log.
            # D-091-1 (default, lo revisa Dan): sin link, no hay nota.
            handoff_request_id = getattr(handoff, "handoff_request_id", None)
            if (
                control_client is None
                or shared_supabase is None
                or admission is None
                or settings.chatwoot_account_id is None
                or settings.chatwoot_inbox_id is None
                or not isinstance(conversation_id, int)
                or isinstance(conversation_id, bool)
                or not isinstance(handoff_request_id, str)
            ):
                logger.warning("handoff_link_note_skipped reason=not_configured")
                return
            try:
                link = await shared_supabase.read_handoff_note_checkout_link(
                    commercial_case_id=admission.commercial_case_id,
                    chatwoot_account_id=settings.chatwoot_account_id,
                    chatwoot_inbox_id=settings.chatwoot_inbox_id,
                    now=datetime.now(UTC).isoformat(),
                )
            except Exception as exc:  # noqa: BLE001 - la derivacion sigue
                logger.warning(
                    "handoff_link_note_not_sent conversation=%s error_type=%s",
                    conversation_id,
                    type(exc).__name__,
                )
                return
            if link is None:
                logger.info(
                    "handoff_link_note_skipped reason=no_link conversation=%s",
                    conversation_id,
                )
                return
            try:
                await control_client.ensure_marked_private_note(
                    conversation_id=conversation_id,
                    expected_inbox_id=settings.chatwoot_inbox_id,
                    note_body=handoff_link_note_body(link),
                    idempotency_marker=handoff_link_note_marker(handoff_request_id),
                )
            except Exception as exc:  # noqa: BLE001 - la derivacion sigue
                logger.warning(
                    "handoff_link_note_not_sent conversation=%s error_type=%s",
                    conversation_id,
                    type(exc).__name__,
                )
                return
            logger.info(
                "handoff_link_note_sent conversation=%s source_kind=%s coupon=%s",
                conversation_id,
                link.source_kind,
                "yes" if link.coupon_code is not None else "no",
            )

        async def write_hotmart_access_note(handoff: object) -> None:
            # G1-10b: si esta conversacion tiene una lectura de Hotmart vigente
            # (hablo del acceso), el equipo recibe lo leido en una nota privada,
            # una por derivacion. Nunca frena la derivacion: todo error va al
            # log. Sin lectura (la derivacion no es del acceso), no hay nota.
            handoff_request_id = getattr(handoff, "handoff_request_id", None)
            if (
                control_client is None
                or settings.chatwoot_inbox_id is None
                or not isinstance(conversation_id, int)
                or isinstance(conversation_id, bool)
                or not isinstance(handoff_request_id, str)
            ):
                logger.warning("hotmart_access_note_skipped reason=not_configured")
                return
            cached, reading = _cached_hotmart_access(conversation_id)
            if not cached:
                return
            try:
                await control_client.ensure_marked_private_note(
                    conversation_id=conversation_id,
                    expected_inbox_id=settings.chatwoot_inbox_id,
                    note_body=access_note_body(reading, no_email=reading is None),
                    idempotency_marker=access_note_marker(handoff_request_id),
                )
            except Exception as exc:  # noqa: BLE001 - la derivacion sigue
                logger.warning(
                    "hotmart_access_note_not_sent conversation=%s error_type=%s",
                    conversation_id,
                    type(exc).__name__,
                )
                return
            logger.info(
                "hotmart_access_note_sent conversation=%s email=%s",
                conversation_id,
                "no" if reading is None else "yes",
            )

        # E-564 (price-guard-v1 §4): la nota para el equipo cuando el agente
        # pedia el link y la guarda no dejo salir la respuesta. Solo se arma
        # con AGENT_PRICE_GUARD_MODE=bloquea; None, no hay nota.
        price_guard_link_note_body: str | None = None

        async def write_price_guard_link_note(handoff: object) -> None:
            # Como la nota del link (F-034): privada, una por derivacion, y
            # nunca frena la derivacion: todo error va al log.
            handoff_request_id = getattr(handoff, "handoff_request_id", None)
            if (
                control_client is None
                or price_guard_link_note_body is None
                or settings.chatwoot_inbox_id is None
                or not isinstance(conversation_id, int)
                or isinstance(conversation_id, bool)
                or not isinstance(handoff_request_id, str)
            ):
                logger.warning("price_guard_link_note_skipped reason=not_configured")
                return
            try:
                await control_client.ensure_marked_private_note(
                    conversation_id=conversation_id,
                    expected_inbox_id=settings.chatwoot_inbox_id,
                    note_body=price_guard_link_note_body,
                    idempotency_marker=price_guard_module.link_note_marker(
                        handoff_request_id
                    ),
                )
            except Exception as exc:  # noqa: BLE001 - la derivacion sigue
                logger.warning(
                    "price_guard_link_note_not_sent conversation=%s error_type=%s",
                    conversation_id,
                    type(exc).__name__,
                )
                return
            logger.info("price_guard_link_note_sent conversation=%s", conversation_id)

        async def request_current_inbound_handoff(
            proposal: dict[str, object],
        ) -> None:
            if not settings.human_handoff_admission_enabled:
                raise RuntimeError("chatwoot_inbound_handoff_not_configured")
            assert shared_supabase is not None
            assert admission is not None
            assert settings.handoff_projection_policy_key is not None
            assert settings.handoff_projection_policy_version is not None
            if settings.safety_handoff_reply_enabled and is_safety_handoff(
                proposal
            ):
                # E-328: el mensaje de seguridad va en lugar del aviso generico
                # (que dice que el equipo responde, sin la indicacion de pedir
                # ayuda). Uno solo.
                await send_safety_reply(proposal)
            elif settings.handoff_notice_enabled:
                await send_handoff_notice(proposal)
            elif (
                settings.customer_handoff_notice_enabled
                and context is not None
                and is_customer_of_anything(context)
            ):
                # E-304 (P-11, D12 de Dan, 02/11): a una clienta que se deriva
                # le llega el mismo aviso fijo (el bridge descarta el reply del
                # modelo al derivar, F-033), por el mismo camino: una vez por
                # conversacion, antes de la pausa, con las guardas de envio, y
                # como respuesta al mensaje que ella acaba de mandar. A quien
                # no es clienta no le llega nada, como hoy. Con
                # HANDOFF_NOTICE_ENABLED ya salio arriba: no se repite.
                notice_outcome = await send_handoff_notice(proposal)
                logger.info(
                    "customer_status_handoff_notice outcome=%s reason_code=%s "
                    "conversation=%s",
                    notice_outcome,
                    _agent_marker(proposal.get("reason_code")) or "-",
                    conversation_id,
                )
            try:
                handoff = await request_handoff_for_inbound_proposal(
                    proposal=proposal,
                    admission=admission,
                    external_conversation_id=conversation_id,
                    trigger_message_id=message_id,
                    projection_policy_key=settings.handoff_projection_policy_key,
                    projection_policy_version=(
                        settings.handoff_projection_policy_version
                    ),
                    supabase=shared_supabase,
                    now=datetime.now(UTC).isoformat(),
                )
            except SupabaseError as exc:
                raise RetryableChatwootWorkError(
                    "chatwoot_inbound_handoff_failed"
                ) from exc
            if handoff is None:
                raise RuntimeError("chatwoot_inbound_handoff_not_requested")
            logger.info(
                "chatwoot_inbound_handoff_requested outcome=%s request_id=%s",
                getattr(handoff, "outcome", "unknown"),
                getattr(handoff, "handoff_request_id", "unknown"),
            )
            try:
                await control_client.ensure_conversation_label(
                    conversation_id=conversation_id,
                    label="automation_paused",
                    expected_inbox_id=(
                        settings.chatwoot_inbox_id
                        if scoped_expected_jid is not None
                        else None
                    ),
                    expected_jid=scoped_expected_jid,
                )
            except (httpx.HTTPError, ChatwootProtocolError) as exc:
                raise RetryableChatwootWorkError(
                    "handoff_automation_pause_not_confirmed"
                ) from exc
            if settings.handoff_link_note_enabled:
                await write_handoff_link_note(handoff)
            if price_guard_link_note_body is not None:
                await write_price_guard_link_note(handoff)
            if hotmart_club_reader is not None:
                await write_hotmart_access_note(handoff)

        if must_scan_canonical_history:
            assert context is not None
            message_id = payload.get("id")
            canonical_result = await run_shadow_with_canonical_history(
                delivery_id=delivery_id,
                current_message_id=(
                    message_id
                    if isinstance(message_id, int) and not isinstance(message_id, bool)
                    else None
                ),
                batch_message_ids=batch_message_ids,
                context=context,
                expected_jid=scoped_expected_jid,
                # F-036: con manifiesto (ATT1, Maribel y toda instancia nueva,
                # que cargan el SOUL comun con la regla de opted_out_contact)
                # el agente le contesta a quien se dio de baja y escribe por su
                # cuenta. Sin manifiesto (Johanna) sigue la derivacion de la
                # v1.10.2: su SOUL no tiene la regla.
                answer_opted_out_contact=whatsapp_inbound_equivalence,
                confirm_new_opt_out=confirm_new_opt_out,
                **(
                    {"conversation_labels_now": tuple(conversation_labels(payload))}
                    if campaign_inbound is not None
                    else {}
                ),
            )
            if canonical_result.prior_opt_out and not canonical_result.stopped:
                # El log se queda, para medir cuantas bajas vuelven a escribir.
                logger.info(
                    "chatwoot_opted_out_contact_wrote_again message=%s answered=true",
                    message_id,
                )
            if canonical_result.stopped:
                if (
                    canonical_result.prior_opt_out
                    and settings.human_handoff_admission_enabled
                    and admission is not None
                    and isinstance(message_id, int)
                    and not isinstance(message_id, bool)
                    and detect_explicit_opt_out([payload.get("content")]) is None
                ):
                    # LAN-132 (ATT1, 17/10): la persona de la conversacion 103 se
                    # dio de baja y despues escribio «Envíame el enlace» en la 257.
                    # El bridge callo y nadie del equipo la vio. La derivacion
                    # asigna la conversacion y deja una nota privada: a la persona
                    # no le llega nada. Un nuevo pedido de baja no se deriva.
                    logger.info(
                        "chatwoot_opted_out_contact_wrote_again message=%s",
                        message_id,
                    )
                    await request_current_inbound_handoff(
                        {
                            "decision": "handoff",
                            "reply": "",
                            "qualification_status": "needs_human",
                            "reason_code": "opted_out_contact_wrote_again",
                        }
                    )
                return
            completed_proposal = canonical_result.proposal
        if not settings.automated_replies_enabled:
            return
        if completed_proposal is None:
            # E-175 (G1 de Maribel, 28/10): un turno del agente que fallo
            # (invalid_agent_output o hermes_unavailable) salia de aca sin
            # contestar, sin derivar y sin log. La conversacion 9 quedo horas
            # sin respuesta. Ahora la toma una persona, como un audio que no
            # se pudo transcribir. Otro motivo (la historia de Chatwoot sin
            # configurar, o sin resultado) sigue saliendo como antes.
            failure_reason = agent_turn_failure_to_hand_off(
                shadow_processor, delivery_id=delivery_id
            )
            if failure_reason is None:
                return
            failed_conversation = payload.get("conversation")
            logger.warning(
                "chatwoot_inbound_agent_turn_failed reason=%s conversation=%s",
                failure_reason,
                failed_conversation.get("id")
                if isinstance(failed_conversation, dict)
                else None,
            )
            if not settings.human_handoff_admission_enabled or admission is None:
                logger.warning(
                    "chatwoot_agent_turn_failed_handoff_unavailable message=%s",
                    payload.get("id"),
                )
                return
            completed_proposal = {
                "decision": "handoff",
                "reply": "",
                "qualification_status": "needs_human",
                # E-564 (price-guard-v1 §4): la guarda bloqueo los dos
                # intentos y deriva con su propio motivo.
                # R1: en una fase exclusiva, el link de otro producto pedido
                # dos veces tambien deriva con su propio motivo.
                "reason_code": (
                    failure_reason
                    if failure_reason
                    in (
                        price_guard_module.PRICE_NOT_IN_CATALOG,
                        EXCLUSIVE_PHASE_OTHER_PRODUCT,
                    )
                    else AGENT_TURN_FAILED_REASON_CODE
                ),
            }
            if failure_reason == price_guard_module.PRICE_NOT_IN_CATALOG:
                link_reader = getattr(
                    shadow_processor, "get_price_guard_link_request", None
                )
                link_request = (
                    link_reader(delivery_id=delivery_id)
                    if link_reader is not None
                    else None
                )
                if link_request is not None:
                    price_guard_link_note_body = price_guard_module.link_note_body(
                        price_guard_link_product_name(
                            settings, link_request.get("product")
                        )
                    )

        message_id = payload.get("id")
        conversation = payload.get("conversation")
        conversation_id = (
            conversation.get("id") if isinstance(conversation, dict) else None
        )
        if (
            settings.human_handoff_admission_enabled
            and completed_proposal.get("decision") != "handoff"
            and _requires_medication_guidance_handoff(
                payload.get("content"),
                subject_re=medication_subject_re,
                action_re=medication_action_re,
            )
        ):
            # El motivo tambien se reescribe: si solo cambiara la decision, la
            # fila y la nota se quedarian con el reason_code que el agente habia
            # elegido para otra cosa (por ejemplo payment_link_requested).
            completed_proposal = {
                **completed_proposal,
                "decision": "handoff",
                "reason_code": "direct_medication_guidance",
            }
            logger.info(
                "chatwoot_inbound_handoff_forced "
                "reason=direct_medication_guidance"
            )
        reply = completed_proposal.get("reply")
        if (
            control_client is None
            or not isinstance(message_id, int)
            or isinstance(message_id, bool)
            or not isinstance(conversation_id, int)
            or isinstance(conversation_id, bool)
            or not isinstance(reply, str)
        ):
            raise RuntimeError("chatwoot_reply_not_configured")
        if settings.human_handoff_admission_enabled and (
            completed_proposal.get("decision") == "handoff"
        ):
            await request_current_inbound_handoff(completed_proposal)
            return
        if completed_proposal.get("decision") == "send_payment_link":
            if not settings.payment_link_enabled:
                await request_current_inbound_handoff({
                    **completed_proposal,
                    "decision": "handoff",
                    "qualification_status": "needs_human",
                    "reason_code": "payment_link_disabled",
                })
                return
            link_product = payment_link_product(
                completed_proposal, agent_product_keys
            )
            if link_product is not None:
                # Con un solo producto el link es el de siempre; con mas de uno,
                # el producto elige la ficha (2c-3a).
                logger.info(
                    "payment_link_product product=%s source=%s",
                    link_product,
                    "agent"
                    if isinstance(completed_proposal.get("product"), str)
                    else "single_product",
                )
            # Con mas de un producto, la reserva va por el funnel del producto
            # que nombro el agente. Con uno solo, la de siempre.
            link_funnel_ref: str | None = None
            if len(commercial_ally_routes) > 1:
                link_route = (
                    commercial_ally_routes.by_key(link_product)
                    if link_product is not None
                    else None
                )
                if link_route is None:
                    logger.info("payment_link_handoff reason=product_unrouted")
                    await request_current_inbound_handoff({
                        **completed_proposal,
                        "decision": "handoff",
                        "qualification_status": "needs_human",
                        "reason_code": "payment_link_product_unrouted",
                    })
                    return
                link_funnel_ref = link_route.config.funnel_ref
            customer_route = (
                commercial_ally_routes.by_key(link_product)
                if len(commercial_ally_routes) > 1 and link_product is not None
                else commercial_ally_routes.principal
            )
            customer_entry = (
                customer_entry_for(context, route=customer_route)
                if settings.agent_customer_status_enabled
                and context is not None
                and customer_route is not None
                else None
            )
            if customer_entry is not None:
                # E-297, D6: la persona ya compro este producto (o lo
                # reembolso, o hubo un contracargo). El link no sale, aunque el
                # modelo lo pida: el turno lo atiende una persona.
                logger.info(
                    "customer_status_link_blocked status=%s source=%s conversation=%s",
                    customer_entry.get("status"),
                    customer_entry.get("source"),
                    conversation_id,
                )
                await request_current_inbound_handoff({
                    **completed_proposal,
                    "decision": "handoff",
                    "qualification_status": "needs_human",
                    "reason_code": CUSTOMER_LINK_REQUEST_REASON,
                })
                return
            assert shared_supabase is not None
            assert admission is not None
            assert settings.chatwoot_account_id is not None
            assert settings.chatwoot_inbox_id is not None
            assert control_client is not None
            link_coupon_code = agent_link_coupon_code(context, link_product=link_product)
            link_offer = (
                agent_link_campaign_offer(context, link_product=link_product)
                if settings.agent_campaign_offer_link_enabled
                and whatsapp_inbound_equivalence
                else None
            )
            if link_offer is not None and link_funnel_ref is None:
                # Con un solo producto, el funnel del principal (D10 de E-408).
                link_funnel_ref = commercial_ally_routes.principal.config.funnel_ref
            link_conversation_id = conversation_id
            link_trigger_id = message_id

            async def split_link_text(text: str) -> tuple[str, ...]:
                return await resolve_reply_parts(
                    conversation_id=link_conversation_id,
                    trigger_message_id=link_trigger_id,
                    reply=text,
                )

            async def contact_wrote_after_link_trigger() -> bool:
                # Ante cualquier duda (Chatwoot no responde), lo de siempre:
                # se deriva.
                try:
                    history = await control_client.get_conversation_messages(
                        conversation_id=link_conversation_id,
                        limit=200,
                        required_message_ids=(link_trigger_id,),
                    )
                except (ChatwootProtocolError, httpx.HTTPError, ValueError):
                    return False
                return _contact_wrote_after(history, link_trigger_id)

            try:
                delivery = await deliver_checkout_issuance_v2(
                    # Con manifiesto, la reserva busca la intencion por las
                    # dos formas del movil. Sin manifiesto, como siempre.
                    supabase=(
                        _PhoneEquivalentCheckoutIssuance(
                            shared_supabase,
                            funnel_ref=link_funnel_ref,
                            offer_code=(
                                link_offer.offer_code if link_offer is not None else None
                            ),
                            campaign_ref=link_offer.key if link_offer is not None else None,
                        )
                        if whatsapp_inbound_equivalence
                        else shared_supabase
                    ),
                    control_client=link_control_client,
                    commercial_case_id=admission.commercial_case_id,
                    external_user_id=external_user_id,
                    chatwoot_account_id=settings.chatwoot_account_id,
                    chatwoot_inbox_id=settings.chatwoot_inbox_id,
                    chatwoot_conversation_id=conversation_id,
                    trigger_message_id=message_id,
                    delivery_id=delivery_id,
                    preamble=reply,
                    expected_jid=scoped_expected_jid,
                    # Con plantilla, el link viaja en su boton: primero los
                    # globos del texto del agente y, tras la pausa entre
                    # partes, la plantilla. Si no se puede usar, la URL sola.
                    link_template_name=settings.payment_link_template_name,
                    link_template_language=settings.payment_link_template_language,
                    link_coupon_code=link_coupon_code,
                    part_delay_seconds=settings.reply_part_delay_seconds,
                    part_sleep=reply_part_sleep,
                    # E-292: con plantilla, el texto pasa por el divisor como
                    # cualquier turno y el link va en el ultimo mensaje, solo.
                    # Sin plantilla la entrega no lo llama.
                    preamble_splitter=split_link_text,
                )
            except CheckoutDeliveryError as exc:
                raise RetryableChatwootWorkError(exc.code) from exc
            if delivery.outcome == "blocked":
                reason = delivery.reason or "blocked"
                if (
                    reason == "conversation_advanced"
                    and await contact_wrote_after_link_trigger()
                ):
                    # E-292: la persona escribio despues del mensaje que pidio
                    # el link. Como en un turno normal (la respuesta vieja no
                    # sale y el mensaje nuevo tiene su propio turno), no se
                    # deriva ni se pausa: el agente contesta lo nuevo en el
                    # turno siguiente, que ve que el link no salio. La emision
                    # de este turno queda reservada sin salir.
                    logger.info(
                        "payment_link_superseded reason=contact_wrote_after_trigger"
                        " issuance_id=%s",
                        delivery.issuance_id,
                    )
                    return
                logger.info("payment_link_handoff reason=%s", reason)
                await request_current_inbound_handoff({
                    **completed_proposal,
                    "decision": "handoff",
                    "qualification_status": "needs_human",
                    # E-410, D2: la oferta de la campana no se pudo emitir (fuera
                    # del catalogo o retirada). Se deriva; nunca la por defecto.
                    "reason_code": (
                        "payment_link_campaign_offer_unavailable"
                        if reason == "blocked_campaign_offer"
                        else f"payment_link_{reason}"
                    ),
                })
                return
            logger.info(
                "payment_link_delivery outcome=%s issuance_id=%s",
                delivery.outcome,
                delivery.issuance_id,
            )
            if several_products:
                # Con varios productos, la conversacion lleva la etiqueta del
                # producto del link que salio. Con uno ya la tiene.
                await label_products(conversation_id, (link_product,), source="link")
            return
        # V1 remains as rollback-only code during the V2 rolling transition.
        if False and completed_proposal.get("decision") == "send_payment_link":
            if not settings.payment_link_enabled:
                await request_current_inbound_handoff({
                    **completed_proposal,
                    "decision": "handoff",
                    "qualification_status": "needs_human",
                    "reason_code": "payment_link_disabled",
                })
                return
            assert shared_supabase is not None
            assert admission is not None
            assert settings.chatwoot_account_id is not None
            assert settings.chatwoot_inbox_id is not None
            assert control_client is not None
            now = datetime.now(UTC)
            try:
                candidate = await shared_supabase.get_chatwoot_payment_link_candidate(
                    commercial_case_id=admission.commercial_case_id,
                    external_user_id=external_user_id,
                    chatwoot_account_id=settings.chatwoot_account_id,
                    chatwoot_inbox_id=settings.chatwoot_inbox_id,
                    chatwoot_conversation_id=conversation_id,
                    max_age_seconds=payment_link_config.max_age_seconds,
                    now=now.isoformat(),
                )
            except SupabaseError as exc:
                raise RetryableChatwootWorkError(
                    "payment_link_candidate_lookup_failed"
                ) from exc
            if candidate.outcome != "available":
                logger.info("payment_link_handoff reason=%s", candidate.outcome)
                await request_current_inbound_handoff({
                    **completed_proposal,
                    "decision": "handoff",
                    "qualification_status": "needs_human",
                    "reason_code": f"payment_link_{candidate.outcome}",
                })
                return
            assert candidate.source_reevaluation_id is not None
            assert candidate.source_submission_id is not None
            assert candidate.sequence_origin_event_ulid is not None
            assert candidate.canonical_checkout_url is not None
            assert candidate.submitted_at is not None
            try:
                payment_link = build_payment_link(
                    checkout_url=candidate.canonical_checkout_url,
                    sequence_origin_event_id=candidate.sequence_origin_event_ulid,
                    submitted_at=datetime.fromisoformat(candidate.submitted_at),
                    now=now,
                    config=payment_link_config,
                )
            except (PaymentLinkUnavailable, ValueError):
                logger.info("payment_link_handoff reason=deterministic_builder_rejected")
                await request_current_inbound_handoff({
                    **completed_proposal,
                    "decision": "handoff",
                    "qualification_status": "needs_human",
                    "reason_code": "payment_link_builder_rejected",
                })
                return
            reservation = None

            async def authorize_payment_link_send() -> bool:
                nonlocal reservation
                try:
                    reservation = await shared_supabase.prepare_chatwoot_payment_link_send(
                        commercial_case_id=admission.commercial_case_id,
                        external_user_id=external_user_id,
                        chatwoot_account_id=settings.chatwoot_account_id,
                        chatwoot_inbox_id=settings.chatwoot_inbox_id,
                        chatwoot_conversation_id=conversation_id,
                        trigger_external_message_id=str(message_id),
                        max_age_seconds=payment_link_config.max_age_seconds,
                        source_reevaluation_id=candidate.source_reevaluation_id,
                        source_submission_id=candidate.source_submission_id,
                        checkout_url_original=candidate.canonical_checkout_url,
                        checkout_url_final=payment_link.final_url,
                        tracking_field=payment_link.tracking_field,
                        tracking_value=payment_link.tracking_value,
                        tracking_prefix=payment_link_config.tracking_prefix,
                        now=datetime.now(UTC).isoformat(),
                    )
                except SupabaseError as exc:
                    raise RetryableChatwootWorkError(
                        "payment_link_send_prepare_failed"
                    ) from exc
                if reservation.outcome != "request_started":
                    return False
                if (
                    reservation.checkout_url_final != payment_link.final_url
                    or reservation.tracking_field != payment_link.tracking_field
                    or reservation.tracking_value != payment_link.tracking_value
                ):
                    if reservation.send_command_id is None:
                        raise RetryableChatwootWorkError(
                            "payment_link_send_reservation_mismatch"
                        )
                    try:
                        await shared_supabase.finalize_chatwoot_payment_link_send(
                            send_command_id=reservation.send_command_id,
                            status="delivery_unknown",
                            chatwoot_message_id=None,
                            failure_code="payment_link_reservation_mismatch",
                            now=datetime.now(UTC).isoformat(),
                        )
                    except SupabaseError as finalize_exc:
                        raise RetryableChatwootWorkError(
                            "payment_link_delivery_unknown_finalize_failed"
                        ) from finalize_exc
                    raise RetryableChatwootWorkError(
                        "payment_link_send_reservation_mismatch"
                    )
                return True

            try:
                payment_reply = render_payment_link_reply(
                    preamble=reply,
                    final_url=payment_link.final_url,
                )
            except PaymentLinkUnavailable:
                logger.info("payment_link_handoff reason=agent_reply_rejected")
                await request_current_inbound_handoff({
                    **completed_proposal,
                    "decision": "handoff",
                    "qualification_status": "needs_human",
                    "reason_code": "payment_link_reply_rejected",
                })
                return
            send_args = {
                "conversation_id": conversation_id,
                "trigger_message_id": message_id,
                "delivery_id": delivery_id,
                "content": payment_reply,
                "pre_send_authorizer": authorize_payment_link_send,
                "expected_inbox_id": settings.chatwoot_inbox_id,
                "agent_decision": "send_payment_link",
            }
            payment_reason_marker = _agent_marker(
                completed_proposal.get("reason_code")
            )
            if payment_reason_marker is not None:
                send_args["agent_reason_code"] = payment_reason_marker
            if scoped_expected_jid is not None:
                send_args["expected_jid"] = scoped_expected_jid
            try:
                payment_result = await control_client.send_agent_bot_reply(**send_args)
            except ChatwootReplyDeliveryUnknownError as exc:
                if reservation is None or reservation.send_command_id is None:
                    raise RetryableChatwootWorkError(
                        "payment_link_delivery_unknown_before_reservation"
                    ) from exc
                try:
                    await shared_supabase.finalize_chatwoot_payment_link_send(
                        send_command_id=reservation.send_command_id,
                        status="delivery_unknown",
                        chatwoot_message_id=None,
                        failure_code="chatwoot_delivery_unknown",
                        now=datetime.now(UTC).isoformat(),
                    )
                except SupabaseError as finalize_exc:
                    raise RetryableChatwootWorkError(
                        "payment_link_delivery_unknown_finalize_failed"
                    ) from finalize_exc
                raise RetryableChatwootWorkError(
                    "payment_link_delivery_unknown"
                ) from exc
            except (ChatwootProtocolError, httpx.HTTPError) as exc:
                if reservation is not None and reservation.send_command_id is not None:
                    try:
                        await shared_supabase.finalize_chatwoot_payment_link_send(
                            send_command_id=reservation.send_command_id,
                            status="delivery_unknown",
                            chatwoot_message_id=None,
                            failure_code="chatwoot_send_unconfirmed",
                            now=datetime.now(UTC).isoformat(),
                        )
                    except SupabaseError as finalize_exc:
                        raise RetryableChatwootWorkError(
                            "payment_link_delivery_unknown_finalize_failed"
                        ) from finalize_exc
                raise RetryableChatwootWorkError(
                    "payment_link_send_unconfirmed"
                ) from exc
            payment_status = payment_result.get("status")
            payment_message_id = payment_result.get("message_id")
            payment_result_confirmed = (
                payment_status in {"sent", "duplicate"}
                and isinstance(payment_message_id, int)
                and not isinstance(payment_message_id, bool)
                and payment_message_id > 0
            )
            if (
                reservation is None
                and payment_status == "duplicate"
                and payment_result_confirmed
            ):
                await authorize_payment_link_send()
            if reservation is None:
                logger.info(
                    "payment_link_send_blocked_before_final_authorization status=%s",
                    payment_status,
                )
                return
            if reservation.outcome == "already_accepted":
                logger.info("payment_link_send_replayed outcome=%s", reservation.outcome)
                return
            if (
                reservation.outcome == "delivery_unknown"
                and payment_status != "duplicate"
            ):
                logger.info("payment_link_send_replayed outcome=%s", reservation.outcome)
                return
            if reservation.outcome not in {"request_started", "delivery_unknown"}:
                logger.info("payment_link_handoff reason=%s", reservation.outcome)
                await request_current_inbound_handoff({
                    **completed_proposal,
                    "decision": "handoff",
                    "qualification_status": "needs_human",
                    "reason_code": f"payment_link_{reservation.outcome}",
                })
                return
            assert reservation.send_command_id is not None
            if not payment_result_confirmed:
                raise RuntimeError("invalid_payment_link_reply_result")
            try:
                await shared_supabase.finalize_chatwoot_payment_link_send(
                    send_command_id=reservation.send_command_id,
                    status="accepted_by_chatwoot",
                    chatwoot_message_id=payment_message_id,
                    failure_code=None,
                    now=datetime.now(UTC).isoformat(),
                )
            except SupabaseError as exc:
                raise RetryableChatwootWorkError(
                    "payment_link_acceptance_finalize_failed"
                ) from exc
            logger.info(
                "payment_link_send_finalized command_id=%s status=%s",
                reservation.send_command_id,
                payment_status,
            )
            return
        if (
            durable_reply_authorizer is not None
            and not await durable_reply_authorizer()
        ):
            return
        parts = await resolve_reply_parts(
            conversation_id=conversation_id,
            trigger_message_id=message_id,
            reply=reply,
        )

        reply_decision_marker = _agent_marker(completed_proposal.get("decision"))
        reply_reason_marker = _agent_marker(completed_proposal.get("reason_code"))
        try:
            for offset, part in enumerate(parts):
                if offset > 0:
                    await reply_part_sleep(settings.reply_part_delay_seconds)
                if len(parts) == 1:
                    reply_result = await send_scoped_agent_bot_reply(
                        conversation_id=conversation_id,
                        trigger_message_id=message_id,
                        content=part,
                        agent_decision=reply_decision_marker,
                        agent_reason_code=reply_reason_marker,
                    )
                else:
                    reply_result = await send_scoped_agent_bot_reply(
                        conversation_id=conversation_id,
                        trigger_message_id=message_id,
                        content=part,
                        part_index=offset + 1,
                        part_count=len(parts),
                        prior_parts=parts[:offset],
                        agent_decision=reply_decision_marker,
                        agent_reason_code=reply_reason_marker,
                    )
                reply_status = reply_result.get("status")
                if reply_status == "blocked":
                    return
                if reply_status not in {"sent", "duplicate"}:
                    raise RuntimeError("invalid_chatwoot_reply_result")
        except ChatwootReplyDeliveryUnknownError as exc:
            raise RetryableChatwootWorkError("reply_delivery_unknown") from exc
    async def resolve_reply_parts(
        *,
        conversation_id: int,
        trigger_message_id: int,
        reply: str,
    ) -> tuple[str, ...]:
        """Los globos de una respuesta: el manifiesto, el divisor o uno solo.

        Lo usan el turno normal y el texto que acompana al link de pago
        (E-292), con el mismo manifiesto por conversacion y mensaje, asi que un
        reintento reusa las mismas partes.
        """
        try:
            persisted_parts = await reply_manifest_reader.load_existing(
                conversation_id=conversation_id,
                trigger_message_id=trigger_message_id,
                reply=reply,
            )
        except ReplySplitManifestConflictError as exc:
            raise RuntimeError("reply_split_manifest_conflict") from exc
        except ReplySplitManifestStorageError as exc:
            raise RuntimeError("reply_split_manifest_storage_error") from exc
        if persisted_parts is not None:
            return persisted_parts
        if not settings.reply_splitter_enabled:
            return (reply,)
        if configured_reply_splitter is None:
            raise RuntimeError("reply_splitter_not_configured")
        split_failure: str | None = None
        try:
            candidate_parts = await configured_reply_splitter.split(
                conversation_id=conversation_id,
                trigger_message_id=trigger_message_id,
                reply=reply,
            )
        except ReplySplitManifestConflictError as exc:
            raise RuntimeError("reply_split_manifest_conflict") from exc
        except ReplySplitManifestStorageError as exc:
            raise RuntimeError("reply_split_manifest_storage_error") from exc
        except Exception:
            candidate_parts = (reply,)
            split_failure = "splitter_error"
        validated_parts = validate_reply_parts(reply, candidate_parts)
        if validated_parts is None:
            validated_parts = (reply,)
            split_failure = "invalid_parts"
        try:
            return await reply_manifest_reader.persist_parts(
                conversation_id=conversation_id,
                trigger_message_id=trigger_message_id,
                reply=reply,
                parts=validated_parts,
                failure=split_failure,
            )
        except ReplySplitManifestConflictError as exc:
            raise RuntimeError("reply_split_manifest_conflict") from exc
        except ReplySplitManifestStorageError as exc:
            raise RuntimeError("reply_split_manifest_storage_error") from exc

    if chatwoot_inbox is not None:
        def inbound_debounce_key(payload: dict[str, object]) -> str | None:
            decision = classify_scoped_chatwoot_event(payload)
            if not decision.accepted:
                return None
            if _is_conversation_reset_message(payload):
                return None
            conversation = payload.get("conversation")
            conversation_id = (
                conversation.get("id") if isinstance(conversation, dict) else None
            )
            if not isinstance(conversation_id, int) or isinstance(
                conversation_id, bool
            ):
                return None
            return str(conversation_id)

        async def hand_off_exhausted_work(
            delivery_id: str,
            payload: dict[str, object],
            batch_message_ids: tuple[int, ...],
        ) -> None:
            await process_chatwoot_work(
                delivery_id,
                payload,
                batch_message_ids,
                exhausted_handoff_reason=CHATWOOT_WORK_EXHAUSTED_REASON,
            )

        chatwoot_worker = ChatwootWorker(
            inbox=chatwoot_inbox,
            handler=process_chatwoot_work,
            debounce_key=inbound_debounce_key,
            debounce_seconds=settings.chatwoot_inbound_debounce_seconds,
            # E-380: sin el flag, la foto sin texto no contesta nada: si llego
            # despues de un texto, el lote lo lidera el texto.
            can_lead=(
                None
                if settings.inbound_attachment_without_text_enabled
                else lambda message: attachment_without_text_kinds(message) is None
            ),
            on_exhausted=hand_off_exhausted_work,
        )
        app.state.chatwoot_worker = chatwoot_worker
        if settings.chatwoot_stalled_monitor_enabled:
            if control_client is None or settings.chatwoot_inbox_id is None:
                raise ValueError("stalled monitor requires Chatwoot control client")
            monitor_inbox_id = settings.chatwoot_inbox_id

            async def scan_stalled() -> list[object]:
                return list(
                    await control_client.list_stalled_conversations(
                        expected_inbox_id=monitor_inbox_id,
                        stale_after_seconds=settings.chatwoot_stalled_after_seconds,
                        max_age_seconds=settings.chatwoot_stalled_max_age_seconds,
                        max_pages=settings.chatwoot_stalled_max_pages,
                        allow_any_scoped_sender=(
                            settings.chatwoot_scoped_inbound_senders_enabled
                        ),
                    )
                )

            chatwoot_stalled_monitor = ChatwootStalledConversationMonitor(
                inbox=chatwoot_inbox,
                scanner=scan_stalled,
                scan_interval_seconds=(
                    settings.chatwoot_stalled_monitor_interval_seconds
                ),
                recovery_cooldown_seconds=(
                    settings.chatwoot_stalled_recovery_cooldown_seconds
                ),
                recovery_max_admissions=(
                    settings.chatwoot_stalled_max_recovery_admissions
                ),
            )
            app.state.chatwoot_stalled_monitor = chatwoot_stalled_monitor
        if settings.conversation_reactivation_enabled:
            if (
                not isinstance(control_client, ChatwootClient)
                or settings.chatwoot_inbox_id is None
                or shared_supabase is None
                or settings.conversation_reactivation_template_name is None
            ):
                raise ValueError(
                    "conversation reactivation requires the Chatwoot control "
                    "client, a canonical inbox and Supabase"
                )
            conversation_reactivation_sweeper = ConversationReactivationSweeper(
                chatwoot=initiated_control_client,
                supabase=shared_supabase,
                inbox_id=settings.chatwoot_inbox_id,
                template_name=(
                    settings.conversation_reactivation_template_name
                ),
                expected_template_language=(
                    settings.conversation_reactivation_template_language
                ),
                scan_interval_seconds=(
                    settings.conversation_reactivation_interval_seconds
                ),
                min_inbound_age_seconds=(
                    settings.conversation_reactivation_min_age_seconds
                ),
                max_inbound_age_seconds=(
                    settings.conversation_reactivation_max_age_seconds
                ),
                quiet_seconds_threshold=(
                    settings.conversation_resume_quiet_seconds
                ),
                max_reactivations=settings.conversation_reactivation_max,
                max_sends_per_scan=(
                    settings.conversation_reactivation_max_sends_per_scan
                ),
                max_pages=settings.conversation_reactivation_max_pages,
                # Mismo criterio que el monitor de conversaciones estancadas
                # (`allow_any_scoped_sender`): con los remitentes acotados por
                # scope, el limite no es un JID unico sino las barreras de
                # opt-out, pausa y handoff. Restringir igual al JID deja afuera
                # a todo el inbox, porque ALLOWED_WHATSAPP_JID es un numero de
                # prueba. Medido el 2026-09-23 22:40 UTC: las 25 conversaciones
                # abiertas del inbox 9 se saltearon con `target_not_allowed`.
                allowed_phone=(
                    None
                    if settings.chatwoot_scoped_inbound_senders_enabled
                    else allowed_phone_from_jid(settings.allowed_jid)
                ),
                # E-486 (item 5): con manifiesto (ATT1, Maribel) un no claro
                # del lead corta la reactivacion; Johanna queda como hoy.
                stop_on_lead_decline=_reactivation_stops_on_lead_decline(settings),
            )
            app.state.conversation_reactivation_sweeper = (
                conversation_reactivation_sweeper
            )
        if settings.conversation_followup_enabled:
            if (
                not isinstance(control_client, ChatwootClient)
                or settings.chatwoot_account_id is None
                or settings.chatwoot_inbox_id is None
                or shared_supabase is None
                or settings.conversation_followup_template_name is None
                or settings.conversation_followup_coupon_code is None
                or settings.conversation_followup_product_name is None
            ):
                raise ValueError(
                    "conversation followup requires the Chatwoot control "
                    "client, canonical ids and Supabase"
                )
            conversation_followup_sweeper = ConversationFollowupSweeper(
                segment_catalog=segment_catalog,
                chatwoot=initiated_control_client,
                supabase=shared_supabase,
                account_id=settings.chatwoot_account_id,
                inbox_id=settings.chatwoot_inbox_id,
                template_name=settings.conversation_followup_template_name,
                coupon_code=settings.conversation_followup_coupon_code,
                product_name=settings.conversation_followup_product_name,
                expected_template_language=(
                    settings.conversation_followup_template_language
                ),
                scan_interval_seconds=(
                    settings.conversation_followup_interval_seconds
                ),
                min_inbound_age_seconds=(
                    settings.conversation_followup_min_age_seconds
                ),
                max_inbound_age_seconds=(
                    settings.conversation_followup_max_age_seconds
                ),
                max_sends_per_scan=(
                    settings.conversation_followup_max_sends_per_scan
                ),
                max_pages=settings.conversation_followup_max_pages,
                # Mismo criterio que la reactivacion: con los remitentes
                # acotados por scope, ALLOWED_WHATSAPP_JID es un numero de
                # prueba y restringir a el dejaria afuera a todo el inbox.
                allowed_phone=(
                    None
                    if settings.chatwoot_scoped_inbound_senders_enabled
                    else allowed_phone_from_jid(settings.allowed_jid)
                ),
                # El modo de prueba y el horario, ya validados en el arranque
                # (_validate_conversation_followup). El horario se lee en la
                # zona del manifiesto; sin manifiesto no hay horario.
                only_phone=settings.conversation_followup_only_phone,
                send_hours=settings.conversation_followup_send_hours,
                time_zone=(
                    ZoneInfo(settings.instance_manifest.time_zone)
                    if settings.instance_manifest is not None
                    else None
                ),
                # Con manifiesto, lo mismo que el entrante: la identidad que la
                # base ya tiene para ese movil (52... del formulario o 521...
                # del wa_id) va a la reserva y a la autorizacion, la reserva es
                # la portable (solo conversaciones adoptadas) y un nombre que
                # no pasa el filtro de las plantillas no sale. Sin manifiesto
                # (Johanna) quedan los defaults: el barredor de siempre.
                refuse_unsafe_greeting=whatsapp_inbound_equivalence,
                phone_equivalence=whatsapp_inbound_equivalence,
                external_user_id_resolver=(
                    resolve_inbound_external_user_id
                    if whatsapp_inbound_equivalence
                    else None
                ),
                other_product_labels=followup_other_labels,
                own_product_label=followup_own_label,
            )
            app.state.conversation_followup_sweeper = (
                conversation_followup_sweeper
            )
        if settings.meta_delivery_rejections_enabled:
            # E-284: lo que Meta rechazo despues de que Chatwoot lo acepto. Lee
            # Chatwoot con el cliente de control y escribe solo en la base; el
            # reintento manda con el AgentBot del mismo cliente.
            if (
                not isinstance(control_client, ChatwootClient)
                or settings.chatwoot_account_id is None
                or settings.chatwoot_inbox_id is None
                or shared_supabase is None
            ):
                raise ValueError(
                    "META_DELIVERY_REJECTIONS_ENABLED requires the Chatwoot "
                    "control client, canonical ids and Supabase"
                )
            meta_retry_config: MetaFirstTouchRetryConfig | None = None
            if settings.meta_first_touch_retry_enabled:
                meta_retry_hours = _meta_first_touch_retry_send_hours(settings)
                assert meta_retry_hours is not None
                assert settings.instance_manifest is not None
                meta_retry_config = MetaFirstTouchRetryConfig(
                    allowed_templates=settings.meta_first_touch_retry_templates,
                    send_hours=meta_retry_hours,
                    time_zone=ZoneInfo(settings.instance_manifest.time_zone),
                    gate=FinalMetaEffectGate(
                        enabled=settings.meta_final_effect_enabled,
                        evidence_dir=settings.meta_final_effect_evidence_dir,
                    ),
                    max_age_seconds=META_RETRY_MAX_AGE_SECONDS,
                )
            meta_account_hold_config: MetaAccountHoldConfig | None = None
            if settings.meta_account_hold_retry_enabled:
                # E-348: el rechazo de la cuenta espera a que la cuenta vuelva.
                meta_hold_hours = _meta_first_touch_retry_send_hours(settings)
                assert meta_hold_hours is not None
                assert settings.instance_manifest is not None
                meta_account_hold_config = MetaAccountHoldConfig(
                    codes=settings.meta_account_hold_codes,
                    allowed_templates=settings.meta_first_touch_retry_templates,
                    send_hours=meta_hold_hours,
                    time_zone=ZoneInfo(settings.instance_manifest.time_zone),
                    gate=FinalMetaEffectGate(
                        enabled=settings.meta_final_effect_enabled,
                        evidence_dir=settings.meta_final_effect_evidence_dir,
                    ),
                    max_age_seconds=settings.meta_account_hold_max_age_seconds,
                )
            meta_delivery_sweeper = MetaDeliveryRejectionSweeper(
                chatwoot=initiated_control_client,
                supabase=shared_supabase,
                account_id=settings.chatwoot_account_id,
                inbox_id=settings.chatwoot_inbox_id,
                close_unreachable=settings.meta_unreachable_close_enabled,
                # El aviso del 131026 sale por el conector de Slack de la
                # aliada, el mismo productor que MOT-002. Sin conector, se
                # registra y /ready lo cuenta (notice_without_slack).
                producer=(
                    slack_runtime.producer if slack_runtime is not None else None
                ),
                retry=meta_retry_config,
                account_hold=meta_account_hold_config,
                scan_interval_seconds=settings.meta_delivery_scan_interval_seconds,
                max_pages=settings.meta_delivery_max_pages,
                # F1: el reintento no manda una plantilla retirada ni con la
                # instancia congelada. Apagado, None.
                meta_brake=(
                    meta_enforcement_live.initiated_brake
                    if meta_enforcement_live is not None
                    else None
                ),
            )
            app.state.meta_delivery_sweeper = meta_delivery_sweeper
        if settings.handoff_wait_alerts_enabled:
            # E-309: las derivaciones sin atender, la ventana de 24 h que se
            # cierra y la conversacion pausada donde la persona volvio a
            # escribir. Lee la base y Chatwoot con el cliente de control y solo
            # escribe en el conector de Slack de la aliada.
            if (
                not isinstance(control_client, ChatwootClient)
                or settings.chatwoot_account_id is None
                or settings.chatwoot_inbox_id is None
                or shared_supabase is None
                or slack_runtime is None
                or settings.instance_manifest is None
            ):
                raise ValueError(
                    "HANDOFF_WAIT_ALERTS_ENABLED requires the Chatwoot control "
                    "client, canonical ids, Supabase and the Slack connector "
                    "(SLACK_CONNECTOR_PROJECTION_ENABLED)"
                )
            handoff_returner: HandoffReturnToAgent | None = None
            if settings.handoff_return_to_agent_enabled:
                # E-681 (handoff-return-to-agent-v1): la vuelta al agente. El
                # turno pendiente entra a la bandeja durable como lo haria el
                # monitor de trabadas (misma identidad, mismo enfriamiento y
                # mismo tope), y lo procesa el worker de siempre.
                if chatwoot_inbox is None or chatwoot_worker is None:
                    raise ValueError(
                        "HANDOFF_RETURN_TO_AGENT_ENABLED requires the Chatwoot "
                        "worker (the durable inbox)"
                    )
                returner_inbox = chatwoot_inbox

                def admit_returned_turn(
                    delivery_id: str, payload: dict[str, object]
                ) -> bool:
                    return returner_inbox.admit_recovery(
                        delivery_id=delivery_id,
                        payload=payload,
                        cooldown_seconds=(
                            settings.chatwoot_stalled_recovery_cooldown_seconds
                        ),
                        max_admissions=(
                            settings.chatwoot_stalled_max_recovery_admissions
                        ),
                    )

                handoff_returner = HandoffReturnToAgent(
                    chatwoot=control_client,
                    supabase=shared_supabase,
                    admit_turn=admit_returned_turn,
                    inbox_id=settings.chatwoot_inbox_id,
                    after_hours=settings.handoff_return_to_agent_after_hours,
                    max_resumes=settings.conversation_resume_max,
                    allow_any_scoped_sender=(
                        settings.chatwoot_scoped_inbound_senders_enabled
                    ),
                )
            handoff_wait_alert_sweeper = HandoffWaitAlertSweeper(
                chatwoot=control_client,
                supabase=shared_supabase,
                producer=slack_runtime.producer,
                account_id=settings.chatwoot_account_id,
                inbox_id=settings.chatwoot_inbox_id,
                after_hours=settings.handoff_wait_alert_after_hours,
                max_age_hours=settings.handoff_wait_alert_max_age_hours,
                window_warning_hours=settings.handoff_wait_alert_window_warning_hours,
                scan_interval_seconds=settings.handoff_wait_alert_interval_seconds,
                returner=handoff_returner,
            )
            app.state.handoff_wait_alert_sweeper = handoff_wait_alert_sweeper
        if (
            flow_engine_runtime is not None
            and isinstance(control_client, ChatwootClient)
            and settings.chatwoot_account_id is not None
            and settings.chatwoot_inbox_id is not None
            and shared_supabase is not None
            and settings.instance_manifest is not None
        ):
            # El barrido nativo del seguimiento a 24 h (P22-3 de M16, E-269):
            # las mismas variables de ritmo y alcance que el legado (el
            # intervalo, las paginas y el maximo por barrido de
            # CONVERSATION_FOLLOWUP_*, y ALLOWED_WHATSAPP_JID), el producto del
            # manifiesto y todo lo demas de la definicion publicada. Con
            # manifiesto siempre: la identidad resuelta, la reserva portable
            # (la nativa deriva de ella) y el filtro del nombre.
            native_manifest = settings.instance_manifest
            native_chatwoot = initiated_control_client
            native_supabase = shared_supabase
            native_account_id = settings.chatwoot_account_id
            native_inbox_id = settings.chatwoot_inbox_id
            native_allowed_phone = (
                None
                if settings.chatwoot_scoped_inbound_senders_enabled
                else allowed_phone_from_jid(settings.allowed_jid)
            )

            def build_native_silence_sweeper(
                spec: NativeSilenceSpec,
            ) -> ConversationFollowupSweeper:
                return ConversationFollowupSweeper(
                    chatwoot=native_chatwoot,
                    supabase=native_supabase,
                    account_id=native_account_id,
                    inbox_id=native_inbox_id,
                    template_name=spec.template_name,
                    coupon_code=spec.coupon_code,
                    product_name=native_manifest.product_name,
                    expected_template_language=spec.template_language,
                    scan_interval_seconds=(
                        settings.conversation_followup_interval_seconds
                    ),
                    min_inbound_age_seconds=spec.min_age_seconds,
                    max_inbound_age_seconds=spec.max_age_seconds,
                    max_sends_per_scan=(
                        settings.conversation_followup_max_sends_per_scan
                    ),
                    max_pages=settings.conversation_followup_max_pages,
                    allowed_phone=native_allowed_phone,
                    refuse_unsafe_greeting=True,
                    phone_equivalence=True,
                    external_user_id_resolver=resolve_inbound_external_user_id,
                    native_run=spec.run,
                    send_window=spec.window,
                    conversation_statuses=spec.conversation_statuses,
                    only_conversation_ids=spec.cohort_conversation_ids,
                    log_prefix="flow_engine_silence",
                    # U4 (flow-engine-v2 §37): el texto fijo del {{3}}, o None.
                    template_text=spec.template_text,
                    segment_catalog=segment_catalog,
                    other_product_labels=followup_other_labels,
                    own_product_label=followup_own_label,
                )

            native_silence_sweepers = NativeSilenceSweepers(
                supabase=shared_supabase,
                instance={
                    "tenant_ref": native_manifest.tenant_ref,
                    "ally_ref": native_manifest.ally_ref,
                },
                product_ref=native_manifest.funnel_ref,
                build=build_native_silence_sweeper,
                # U4: sin el flag, un silencio con texto fijo no arma barredor.
                literal_variables=settings.flow_literal_variables_enabled,
            )
            app.state.native_silence_sweepers = native_silence_sweepers

    # E-484: el disparo por audiencia (fecha, cada, manual) y su pagina. Todo
    # el armado vive en flow_audience_wiring; aca solo se crea.
    flow_audience = build_flow_audience(
        environ=None,
        supabase_base_url=settings.supabase_base_url,
        supabase_service_role_key=settings.supabase_service_role_key,
        tenant_ref=settings.instance_manifest.tenant_ref if settings.instance_manifest else None,
        ally_ref=settings.instance_manifest.ally_ref if settings.instance_manifest else None,
        chatwoot_account_id=settings.chatwoot_account_id or (
            settings.instance_manifest.chatwoot_account_id if settings.instance_manifest else None),
        chatwoot_inbox_id=settings.chatwoot_inbox_id or (
            settings.instance_manifest.chatwoot_inbox_id if settings.instance_manifest else None),
        chatwoot=control_client,
        flow_engine_runtime=flow_engine_runtime,
        supabase=shared_supabase,
        producer=slack_runtime.producer if slack_runtime is not None else None,
    )
    app.state.flow_audience = flow_audience
    if flow_audience is not None and durable_dispatcher is not None:
        # 4.4 (flow-audience-trigger-v1): la hora del evento de un paso con hora_evento sale de la definicion de
        # la version del flujo de audiencia. Sin el disparo por audiencia, ese paso cierra sin salir.
        durable_dispatcher.set_audience_event_reader(flow_audience.store.read_flow_definition)
    if (
        durable_dispatcher is not None
        and settings.own_forms_registration_reminder_enabled
        and not _own_forms_registration_reminder_missing(settings)
    ):
        # T6 (R2): el freno por salud del recordatorio. Sin el archivo, la lectura es None y frena (fail-closed).
        durable_dispatcher.set_registration_reminder_health(
            file_health_reader(
                Path(settings.own_forms_registration_meta_health_path),
                instance_key=settings.own_forms_registration_meta_health_key,
            )
            if settings.own_forms_registration_meta_health_path
            else (lambda: None)
        )

    # El masivo manejado por el AE: la base, la pagina y el motor. Todo el armado
    # vive en bulk_send_wiring; aca solo se crea. Apagado devuelve None.
    bulk_send = build_bulk_send(
        enabled=settings.bulk_send_enabled,
        environ=None,
        supabase_base_url=settings.supabase_base_url,
        supabase_service_role_key=settings.supabase_service_role_key,
        tenant_ref=settings.instance_manifest.tenant_ref if settings.instance_manifest else None,
        ally_ref=settings.instance_manifest.ally_ref if settings.instance_manifest else None,
        time_zone=settings.instance_manifest.time_zone if settings.instance_manifest else None,
        chatwoot_base_url=settings.chatwoot_base_url,
        chatwoot_account_id=settings.chatwoot_account_id or (
            settings.instance_manifest.chatwoot_account_id if settings.instance_manifest else None),
        chatwoot_inbox_id=settings.chatwoot_inbox_id or (
            settings.instance_manifest.chatwoot_inbox_id if settings.instance_manifest else None),
        chatwoot_control_token=settings.chatwoot_control_api_access_token,
        agent_bot_ready=(
            settings.chatwoot_agent_bot_access_token is not None
            and settings.agent_bot_id is not None
        ),
        control_client=control_client,
        meta_access_token=settings.meta_templates_access_token,
        meta_waba_id=settings.meta_waba_id,
        meta_graph_version=settings.meta_graph_api_version,
        producer=slack_runtime.producer if slack_runtime is not None else None,
        campaigns=(
            (lambda: segment_catalog.segments)
            if segment_catalog is not None
            else None
        ),
        meta_client=meta_templates_client,
        # F1: la plantilla retirada o la instancia congelada frenan el masivo.
        meta_brake=(
            meta_enforcement_live.initiated_brake
            if meta_enforcement_live is not None
            else None
        ),
        # G1-16: el masivo cuenta para el tope por persona del nativo y lo respeta (solo con su flag).
        person_cap=native_person_cap(settings),
    )
    app.state.bulk_send = bulk_send

    if settings.operator_correlation_read_enabled:
        operator_token = settings.operator_correlation_read_token
        operator_tenant = settings.operator_correlation_tenant_ref
        operator_funnel = settings.operator_correlation_funnel_ref
        assert operator_token is not None
        assert operator_tenant is not None
        assert operator_funnel is not None
        assert shared_supabase is not None

        def require_operator_token(authorization: str | None) -> None:
            expected = f"Bearer {operator_token}"
            if authorization is None or not hmac.compare_digest(
                authorization.encode("utf-8"), expected.encode("utf-8")
            ):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="operator_authentication_required",
                    headers={"WWW-Authenticate": "Bearer"},
                )

        @app.get("/internal/operator/correlations/unresolved")
        async def list_unresolved_correlations(
            limit: int = 20,
            case_id: str | None = None,
            authorization: str | None = Header(default=None, alias="Authorization"),
        ) -> dict[str, object]:
            require_operator_token(authorization)
            if limit < 1 or limit > 50:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="limit_out_of_range",
                )
            normalized_case_id: str | None = None
            if case_id is not None:
                try:
                    normalized_case_id = str(uuid.UUID(case_id))
                except ValueError as exc:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail="invalid_case_id",
                    ) from exc
            try:
                raw_rows = (
                    await shared_supabase.list_unresolved_purchase_intent_correlations(
                        tenant_ref=operator_tenant,
                        funnel_ref=operator_funnel,
                        limit=limit,
                        webhook_event_id=normalized_case_id,
                    )
                )
                cases = [
                    build_unresolved_correlation(row, include_candidates=False)
                    for row in raw_rows
                ]
            except (SupabaseError, InvalidCorrelationEvidence) as exc:
                logger.warning(
                    "operator_correlation_list_failed error_type=%s",
                    type(exc).__name__,
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="operator_correlation_read_unavailable",
                ) from exc
            return {"count": len(cases), "cases": cases}

        @app.get("/internal/operator/correlations/unresolved/{case_id}")
        async def get_masked_unresolved_correlation(
            case_id: str,
            authorization: str | None = Header(default=None, alias="Authorization"),
        ) -> dict[str, object]:
            require_operator_token(authorization)
            try:
                normalized_case_id = str(uuid.UUID(case_id))
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="invalid_case_id",
                ) from exc
            try:
                raw_rows = await shared_supabase.list_unresolved_purchase_intent_correlations(
                    tenant_ref=operator_tenant,
                    funnel_ref=operator_funnel,
                    limit=1,
                    webhook_event_id=normalized_case_id,
                )
                if len(raw_rows) != 1:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="unresolved_correlation_not_found",
                    )
                case = build_unresolved_correlation(
                    raw_rows[0], include_candidates=False
                )
            except HTTPException:
                raise
            except (SupabaseError, InvalidCorrelationEvidence) as exc:
                logger.warning(
                    "operator_correlation_masked_get_failed error_type=%s",
                    type(exc).__name__,
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="operator_correlation_read_unavailable",
                ) from exc
            return {"case": case}

        @app.get(
            "/internal/operator/correlations/unresolved/{case_id}/private-review"
        )
        async def get_private_unresolved_correlation(
            case_id: str,
            authorization: str | None = Header(default=None, alias="Authorization"),
        ) -> dict[str, object]:
            require_operator_token(authorization)
            try:
                normalized_case_id = str(uuid.UUID(case_id))
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="invalid_case_id",
                ) from exc
            try:
                raw = await shared_supabase.get_unresolved_purchase_intent_correlation(
                    tenant_ref=operator_tenant,
                    funnel_ref=operator_funnel,
                    webhook_event_id=normalized_case_id,
                )
                if raw is None:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="unresolved_correlation_not_found",
                    )
                raw_identity = raw.get("identity")
                has_private_identity = isinstance(raw_identity, dict) and (
                    "normalized_email" in raw_identity
                    or "normalized_phone" in raw_identity
                )
                case = build_unresolved_correlation(
                    raw,
                    include_candidates=True,
                    include_private_identity=has_private_identity,
                )
            except HTTPException:
                raise
            except (SupabaseError, InvalidCorrelationEvidence) as exc:
                logger.warning(
                    "operator_correlation_private_get_failed error_type=%s",
                    type(exc).__name__,
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="operator_correlation_read_unavailable",
                ) from exc
            return {"case": case}

    if settings.operator_correlation_write_enabled:
        operator_write_token = settings.operator_correlation_write_token
        operator_tenant = settings.operator_correlation_tenant_ref
        operator_funnel = settings.operator_correlation_funnel_ref
        operator_actor = settings.operator_correlation_actor_ref
        operator_actor_prefix = settings.operator_correlation_actor_prefix
        assert operator_write_token is not None
        assert operator_tenant is not None
        assert operator_funnel is not None
        assert operator_actor is not None
        assert shared_supabase is not None

        def require_operator_write_token(authorization: str | None) -> None:
            expected = f"Bearer {operator_write_token}"
            if authorization is None or not hmac.compare_digest(
                authorization.encode("utf-8"), expected.encode("utf-8")
            ):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="operator_write_authentication_required",
                    headers={"WWW-Authenticate": "Bearer"},
                )

        def operator_resolution_domain_error(
            exc: OperatorCorrelationResolutionError,
        ) -> HTTPException:
            status_by_reason = {
                "invalid_operator_correlation_resolution": (
                    status.HTTP_422_UNPROCESSABLE_CONTENT
                ),
                "operator_correlation_case_not_found": status.HTTP_404_NOT_FOUND,
                "operator_correlation_stale_evidence": status.HTTP_409_CONFLICT,
                "operator_correlation_command_expired": status.HTTP_409_CONFLICT,
                "operator_correlation_already_resolved": status.HTTP_409_CONFLICT,
                "operator_correlation_idempotency_conflict": status.HTTP_409_CONFLICT,
            }
            return HTTPException(
                status_code=status_by_reason[exc.reason],
                detail=exc.reason,
            )

        @app.post("/internal/operator/correlations/resolutions/prepare")
        async def prepare_operator_correlation_resolution(
            payload: dict[str, object],
            authorization: str | None = Header(default=None, alias="Authorization"),
        ) -> dict[str, object]:
            require_operator_write_token(authorization)
            try:
                prepared = validate_prepare_resolution(payload)
                effective_actor = resolve_actor_ref(
                    prepared["actor_ref"],
                    fallback_actor_ref=operator_actor,
                    actor_prefix=operator_actor_prefix,
                )
                raw = await shared_supabase.prepare_operator_correlation_resolution(
                    tenant_ref=operator_tenant,
                    funnel_ref=operator_funnel,
                    actor_ref=effective_actor,
                    idempotency_key=prepared["idempotency_key"],
                    webhook_event_id=prepared["case_id"],
                    action=prepared["action"],
                    selected_purchase_intent_id=prepared["candidate_id"],
                    verification_basis=prepared["verification_basis"],
                )
                command = build_resolution_command(raw)
            except InvalidCorrelationResolution as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="invalid_operator_correlation_resolution",
                ) from exc
            except OperatorCorrelationResolutionError as exc:
                raise operator_resolution_domain_error(exc) from exc
            except SupabaseError as exc:
                logger.warning(
                    "operator_correlation_prepare_failed error_type=%s",
                    type(exc).__name__,
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="operator_correlation_write_unavailable",
                ) from exc
            return {"command": command}

        @app.post("/internal/operator/correlations/resolutions/confirm")
        async def confirm_operator_correlation_resolution(
            payload: dict[str, object],
            authorization: str | None = Header(default=None, alias="Authorization"),
        ) -> dict[str, object]:
            require_operator_write_token(authorization)
            try:
                confirmation = validate_confirm_resolution(payload)
                effective_actor = resolve_actor_ref(
                    confirmation["actor_ref"],
                    fallback_actor_ref=operator_actor,
                    actor_prefix=operator_actor_prefix,
                )
                raw = await shared_supabase.confirm_operator_correlation_resolution(
                    tenant_ref=operator_tenant,
                    funnel_ref=operator_funnel,
                    actor_ref=effective_actor,
                    command_id=confirmation["command_id"],
                    expected_action=confirmation["expected_action"],
                    expected_purchase_intent_id=confirmation[
                        "expected_candidate_id"
                    ],
                )
                resolution = build_resolution_result(raw)
            except InvalidCorrelationResolution as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="invalid_operator_correlation_resolution",
                ) from exc
            except OperatorCorrelationResolutionError as exc:
                raise operator_resolution_domain_error(exc) from exc
            except SupabaseError as exc:
                logger.warning(
                    "operator_correlation_confirm_failed error_type=%s",
                    type(exc).__name__,
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="operator_correlation_write_unavailable",
                ) from exc
            return {"resolution": resolution}

    instance_runtime = flow_change_runtime or instance_runtime_from(
        settings, native_silence_sweeper=native_silence_sweepers is not None
    )
    if settings.automation_expert_change_enabled:
        # flow-change-cycle-v1: el agente propone y valida; nunca aprueba ni
        # publica. Con el flag apagado las rutas no existen y dan 404.
        assert settings.instance_manifest is not None
        assert settings.automation_expert_change_token is not None
        if control_client is None:
            raise ValueError("automation expert change requires the Chatwoot control client")
        change_manifest = settings.instance_manifest
        flow_change_api.register_flow_change_routes(
            app,
            token=settings.automation_expert_change_token,
            store=flow_change_store or flow_change_api.FlowChangeStore(
                base_url=settings.supabase_base_url or "",
                db_key=settings.automation_expert_change_db_key or "",
            ),
            chatwoot=control_client,
            tenant_ref=change_manifest.tenant_ref,
            ally_ref=change_manifest.ally_ref,
            time_zone=change_manifest.time_zone,
            inbox_id=change_manifest.chatwoot_inbox_id,
            segment_labels=lambda: segment_labels_setup.validator_labels(datetime.now(UTC)),
            refresh_labels=segment_labels_setup.refresh,
            template_images=change_manifest.template_image_names,
            # G1-17 E4: con la capa, las imagenes y los videos de ahora en cada validacion.
            template_media=_template_media_names if header_media_refresher is not None else None,
            template_media_formats=template_media_formats,
            # E-353: lo que este bridge corre de verdad, para que el AE no publique sin efecto.
            runtime=instance_runtime,
            # F4: el texto fijo en las variables de un paso.
            literal_variables=settings.flow_literal_variables_enabled,
            # Z2 3.9: las reglas de palabra clave servidas, para dispara.palabra_clave.
            keyword_rules=served_keyword_rule_keys,
        )
        if settings.meta_templates_enabled:
            # F-146 (template-request-v1): el agente redacta y valida una
            # solicitud de plantilla; nunca la aprueba ni la manda. Con el flag
            # apagado las rutas no existen y dan 404.
            template_request_api.register_template_request_routes(
                app,
                token=settings.automation_expert_change_token,
                store=template_request_store or template_request_api.TemplateRequestStore(
                    base_url=settings.supabase_base_url or "",
                    db_key=settings.automation_expert_change_db_key or "",
                ),
                chatwoot=control_client,
                tenant_ref=change_manifest.tenant_ref,
                ally_ref=change_manifest.ally_ref,
                inbox_id=change_manifest.chatwoot_inbox_id,
                template_context=template_request.context_from_manifest(change_manifest),
                # D-57.1: sin hilo, el aviso de Meta sale en la raiz del canal de la aliada.
                ally_slack_channel=change_manifest.slack_channel,
                # G1-17 E5 (META_TEMPLATES_MEDIA_ENABLED): el medio del encabezado
                # de una plantilla nueva, leido de la capa. Apagado, None.
                header_media=(
                    _template_request_header_media
                    if settings.meta_templates_media_enabled else None
                ),
                # F1 (D4): desde la segunda recategorizacion seguida, el pedido
                # nuevo de utilidad se frena. Apagado, None.
                utility_brake=(
                    meta_enforcement_live.utility_request_brake
                    if meta_enforcement_live is not None
                    else None
                ),
                # El sondeo (abajo) pide la clave de servicio, y el aviso, el token del bot.
                notices_ready=(
                    settings.supabase_service_role_key is not None
                    and slack_token_problem(settings.meta_templates_slack_bot_token) is None
                ),
                chat_submitters=(
                    flow_approval.parse_approvers(settings.flow_approval_slack_approvers or "")
                    if settings.meta_templates_chat_submit_enabled
                    else None
                ),
            )
            # F-146 parte 4 (template-request-v1 1.3.0): el sondeo y el aviso en
            # el hilo. Con el flag apagado este worker no existe.
            if settings.supabase_service_role_key is not None:
                slack_problem = slack_token_problem(settings.meta_templates_slack_bot_token)
                meta_template_status_worker = MetaTemplateStatusWorker(
                    store=meta_template_status_store or TemplateStatusStore(
                        base_url=settings.supabase_base_url or "",
                        db_key=settings.supabase_service_role_key,
                    ),
                    meta=meta_templates_client or MetaTemplatesClient(
                        access_token=settings.meta_templates_access_token or "",
                        waba_id=settings.meta_waba_id or "",
                        graph_version=settings.meta_graph_api_version,
                    ),
                    chatwoot=control_client,
                    inbox_id=change_manifest.chatwoot_inbox_id,
                    instance={"tenant_ref": change_manifest.tenant_ref, "ally_ref": change_manifest.ally_ref},
                    slack=(
                        SlackClient(bot_token=settings.meta_templates_slack_bot_token or "")
                        if slack_problem is None
                        else None
                    ),
                    slack_problem=slack_problem or "sin_token",
                    catalog_waits=TEMPLATE_CATALOG_WAITS,
                )
                app.state.meta_template_status_worker = meta_template_status_worker
        if settings.agent_campaigns_enabled:
            # E-355 (agent-campaigns-v1): el agente arma y valida; nunca publica.
            assert agent_campaigns_context is not None
            agent_campaign_api.register_agent_campaign_routes(
                app,
                token=settings.automation_expert_change_token,
                store=agent_campaign_store or agent_campaign_api.CampaignStore(
                    base_url=settings.supabase_base_url or "",
                    db_key=settings.automation_expert_change_db_key or "",
                ),
                chatwoot=control_client,
                context=agent_campaigns_context,
                approval_origin=settings.flow_approval_base_url or "",
            )
        if settings.agent_temporary_instruction_enabled:
            # 5.3 de Z1 (agent-temporary-instruction-v1): el agente la redacta
            # y la propone; nunca la publica ni la retira.
            temporary_instruction_api.register_temporary_instruction_routes(
                app,
                token=settings.automation_expert_change_token,
                store=temporary_instruction_store or temporary_instruction_api.TemporaryInstructionStore(
                    base_url=settings.supabase_base_url or "",
                    db_key=settings.automation_expert_change_db_key or "",
                ),
                instance={"tenant_ref": change_manifest.tenant_ref, "ally_ref": change_manifest.ally_ref},
                time_zone=change_manifest.time_zone,
                approval_origin=settings.flow_approval_base_url or "",
            )
        if keyword_rule_live is not None:
            # Z1 3.9 (keyword-rules-v1): el agente redacta la regla; nunca la publica.
            keyword_rule_api.register_keyword_rule_routes(
                app,
                token=settings.automation_expert_change_token,
                store=keyword_rule_store or keyword_rule_api.KeywordRuleStore(
                    base_url=settings.supabase_base_url or "",
                    db_key=settings.automation_expert_change_db_key or "",
                ),
                chatwoot=control_client,
                live=keyword_rule_live,
                tenant_ref=change_manifest.tenant_ref,
                ally_ref=change_manifest.ally_ref,
                inbox_id=change_manifest.chatwoot_inbox_id,
                approval_origin=settings.flow_approval_base_url or "",
            )
        if settings.automation_expert_judge_enabled:
            # 4.9 (agent-campaign-judge-v1): el AE pide el juez; corre en segundo
            # plano con la misma funcion que el comando. Apagado no existen.
            campaign_judge_api.register_campaign_judge_routes(
                app,
                token=settings.automation_expert_change_token,
                store=campaign_judge_store or campaign_judge_api.JudgeRunStore(
                    base_url=settings.supabase_base_url or "",
                    db_key=settings.supabase_service_role_key or "",
                ),
                manifest=change_manifest,
                run=campaign_judge_runner or campaign_judge_api.default_runner(settings),
                show_kind=settings.automation_expert_campaign_conversation_enabled,
            )
            if settings.automation_expert_campaign_conversation_enabled:
                # 4.9 parte 2 (D-49.9): probarla conversando. Misma corrida y mismo
                # tope que el juez; nadie recibe nada. Apagado no existe.
                assert agent_campaigns_context is not None
                campaign_conversation.register_campaign_conversation_routes(
                    app,
                    token=settings.automation_expert_change_token,
                    store=campaign_judge_store or campaign_judge_api.JudgeRunStore(
                        base_url=settings.supabase_base_url or "",
                        db_key=settings.supabase_service_role_key or "",
                    ),
                    manifest=change_manifest,
                    run=campaign_conversation_runner
                    or campaign_conversation.default_runner(settings, agent_campaigns_context),
                )
        if live_knowledge_source is not None:
            # live-knowledge-v1 (5.5): el agente lee, propone y guarda; nunca
            # publica ni vuelve al archivo (eso es de la pagina).
            live_knowledge_api.register_live_knowledge_routes(
                app,
                token=settings.automation_expert_change_token,
                store=live_knowledge_store or live_knowledge_api.KnowledgeStore(
                    base_url=settings.supabase_base_url or "",
                    db_key=settings.automation_expert_change_db_key or "",
                ),
                source=live_knowledge_source,
                approval_origin=settings.flow_approval_base_url or "",
                harness=live_knowledge_harness,
            )
        if settings.agent_products_enabled:
            # E-569 (product-card-v1, MP-07): el agente propone y valida un
            # producto; nunca lo publica (MP-08).
            agent_product_api.register_agent_product_routes(
                app,
                token=settings.automation_expert_change_token,
                store=agent_product_store or agent_product_api.ProductStore(
                    base_url=settings.supabase_base_url or "",
                    db_key=settings.automation_expert_change_db_key or "",
                ),
                manifest=change_manifest,
            )
        if settings.agent_offer_additions_enabled:
            # E-684 (instance-offer-additions-v1, G1-06 E2): el agente propone y
            # valida una oferta nueva; nunca la publica (la pagina /flow-approval/o/
            # es de E4). Precio y moneda salen de Hotmart, nunca del modelo.
            offer_reader = agent_offer_reader
            if offer_reader is None:
                offer_reader = agent_offer_api.build_reader(os.environ)
                assert offer_reader is not None  # check_settings exige HOTMART_CATALOG_READ_ENABLED
            agent_offer_api.register_agent_offer_routes(
                app,
                token=settings.automation_expert_change_token,
                store=agent_offer_store or agent_offer_api.OfferAdditionStore(
                    base_url=settings.supabase_base_url or "",
                    db_key=settings.automation_expert_change_db_key or "",
                ),
                manifest=change_manifest,
                reader=offer_reader,
                approval_origin=settings.flow_approval_base_url or "",
            )
        if settings.template_media_layer_enabled:
            # G1-17 E3 (template-header-media-v1): el agente propone y valida el
            # medio del encabezado de una plantilla; nunca lo publica (eso es de la
            # pagina /flow-approval/m/). Tipo, peso y sha256 salen de lo que baja
            # el bridge, nunca del modelo.
            template_media_api.register_template_media_routes(
                app,
                token=settings.automation_expert_change_token,
                store=template_media_store or template_media_api.TemplateMediaStore(
                    base_url=settings.supabase_base_url or "",
                    db_key=settings.automation_expert_change_db_key or "",
                ),
                chatwoot=control_client,
                tenant_ref=change_manifest.tenant_ref,
                ally_ref=change_manifest.ally_ref,
                inbox_id=change_manifest.chatwoot_inbox_id,
                manifest_images=change_manifest.template_image_names,
                approval_origin=settings.flow_approval_base_url or "",
                probe=template_media_probe,
                # G1-17 E5: el medio de una plantilla a pedir a Meta (para_crear).
                new_templates=settings.meta_templates_media_enabled,
            )
        if settings.bulk_send_enabled:
            # Encargo 6 del masivo manejado por el AE: el agente arma el
            # borrador y lee el estado; nunca confirma, arranca ni frena. Con
            # el flag apagado las rutas no existen y dan 404.
            flow_change_api.register_bulk_send_routes(
                app,
                token=settings.automation_expert_change_token,
                store=bulk_send_store or flow_change_api.BulkSendStore(
                    base_url=settings.supabase_base_url or "",
                    db_key=settings.supabase_service_role_key or "",
                ),
                chatwoot=control_client,
                tenant_ref=change_manifest.tenant_ref,
                ally_ref=change_manifest.ally_ref,
                inbox_id=change_manifest.chatwoot_inbox_id,
                product_refs=frozenset(
                    config.funnel_ref
                    for config in change_manifest.to_commercial_ally_configs()
                ),
                approval_origin=settings.flow_approval_base_url or "",
                # F2 (BULK_SEND_WARMUP_ENABLED): el calentamiento del numero en cada
                # masivo. Apagado, None y las respuestas no cambian.
                warmup=(
                    bulk_send.warmup.view_for
                    if bulk_send is not None and bulk_send.warmup is not None
                    else None
                ),
                # G1-16 (FLOW_ENGINE_NATIVE_PERSON_CAP_ENABLED): cuantas de las que
                # van ya estan en el tope, como en la pagina. Apagado, None.
                person_cap=(
                    bulk_send.person_cap_view if bulk_send is not None else None
                ),
                # G1-17 E2 (TEMPLATE_VIDEO_HEADER_ENABLED): una plantilla con
                # video entra al masivo. Apagado, como hasta hoy.
                video_header=settings.template_video_header_enabled,
                # G1-17 E4: sin link del AE, el medio aprobado en la capa.
                layer_media=(header_media_refresher.layer.entry
                             if header_media_refresher is not None else None),
            )
        if settings.contact_export_enabled:
            # 1.3 (contact-export-v1): el agente pide la exportacion y recibe el
            # conteo y el link; el CSV lo baja un aprobador en la pagina. Con el
            # flag apagado las rutas no existen y dan 404.
            contact_export.register_contact_export_routes(
                app,
                token=settings.automation_expert_change_token,
                store=contact_export_store or contact_export.ContactExportStore(
                    base_url=settings.supabase_base_url or "",
                    db_key=settings.supabase_service_role_key or "",
                ),
                tenant_ref=change_manifest.tenant_ref,
                ally_ref=change_manifest.ally_ref,
                product_refs=frozenset(
                    config.funnel_ref
                    for config in change_manifest.to_commercial_ally_configs()
                ),
                time_zone=change_manifest.time_zone,
                labels=_contact_export_labels(control_client, change_manifest.chatwoot_inbox_id),
                approval_origin=settings.flow_approval_base_url or "",
            )

    if settings.automation_expert_chatwoot_enabled:
        # automation-expert-chatwoot-v1 (F-143): su propio cliente, con la lista
        # cerrada y la cuenta y la bandeja del manifiesto fijas. Con el flag
        # apagado las rutas no existen y dan 404.
        assert settings.instance_manifest is not None
        assert settings.automation_expert_change_token is not None
        scoped_manifest = settings.instance_manifest
        automation_expert_chatwoot.register_automation_expert_chatwoot_routes(
            app,
            token=settings.automation_expert_change_token,
            chatwoot=automation_expert_chatwoot_client
            or automation_expert_chatwoot.ScopedChatwoot(
                base_url=settings.chatwoot_base_url or "",
                account_id=scoped_manifest.chatwoot_account_id,
                access_token=settings.chatwoot_control_api_access_token or "",
                inbox_id=scoped_manifest.chatwoot_inbox_id,
                # E-355: crear un macro es de las campanas; sin el flag, ni la ruta ni el permiso.
                create_macros=settings.agent_campaigns_enabled
                or settings.keyword_rules_enabled,
            ),
            tenant_ref=scoped_manifest.tenant_ref,
            ally_ref=scoped_manifest.ally_ref,
            create_macros=settings.agent_campaigns_enabled
            or settings.keyword_rules_enabled,
        )

    approval_config = flow_approval.check_settings(settings)
    if meta_enforcement_live is not None:
        # F1 (meta-enforcement-brakes-v1): el sondeo cada 15 minutos y los
        # avisos en el canal de la aliada con el bot del AE (D-F1.11); la ruta
        # /webhooks/meta solo con su token y el secreto de la app (D-F1.10); las
        # acciones a mano con el token del AE y la lista de aprobadores
        # (D-F1.9). Apagado no existe nada de esto.
        assert meta_enforcement_store is not None
        assert settings.instance_manifest is not None
        assert settings.meta_waba_id is not None
        enforcement_manifest = settings.instance_manifest
        enforcement_slack_problem = slack_token_problem(settings.meta_templates_slack_bot_token)
        meta_enforcement_worker = meta_enforcement.MetaEnforcementWorker(
            store=meta_enforcement_store,
            meta=meta_templates_client or MetaTemplatesClient(
                access_token=settings.meta_templates_access_token or "",
                waba_id=settings.meta_waba_id,
                graph_version=settings.meta_graph_api_version,
            ),
            live=meta_enforcement_live,
            instance=meta_enforcement_instance,
            waba_id=settings.meta_waba_id,
            slack=(
                SlackClient(bot_token=settings.meta_templates_slack_bot_token or "")
                if enforcement_slack_problem is None
                else None
            ),
            channel=enforcement_manifest.slack_channel,
            slack_problem=enforcement_slack_problem or "sin_token",
        )
        app.state.meta_enforcement_worker = meta_enforcement_worker
        app.state.meta_enforcement = meta_enforcement_live
        manual_ready = (
            approval_config is not None
            and settings.automation_expert_change_enabled
            and settings.automation_expert_change_token is not None
        )
        meta_enforcement.register_meta_enforcement_routes(
            app,
            store=meta_enforcement_store,
            live=meta_enforcement_live,
            tenant_ref=enforcement_manifest.tenant_ref,
            ally_ref=enforcement_manifest.ally_ref,
            waba_id=settings.meta_waba_id,
            verify_token=settings.meta_webhook_verify_token,
            app_secret=settings.meta_app_secret,
            ae_token=settings.automation_expert_change_token if manual_ready else None,
            approvers=approval_config.approvers if manual_ready and approval_config is not None else None,
        )
    if agent_pause_live is not None:
        # 5.4 (agent-global-pause-v1, D4): el AE pone y saca la pausa a pedido de
        # una persona de la lista de aprobadores de la pagina. Con el flag
        # apagado las rutas no existen y dan 404.
        assert approval_config is not None
        assert settings.instance_manifest is not None
        assert settings.automation_expert_change_token is not None
        pause_manifest = settings.instance_manifest
        app.state.agent_global_pause = agent_pause_live
        pause_known_labels: Callable[[], Awaitable[list[str]]] | None = None
        if settings.automation_expert_chatwoot_enabled:
            pause_chatwoot = automation_expert_chatwoot_client or (
                automation_expert_chatwoot.ScopedChatwoot(
                    base_url=settings.chatwoot_base_url or "",
                    account_id=pause_manifest.chatwoot_account_id,
                    access_token=settings.chatwoot_control_api_access_token or "",
                    inbox_id=pause_manifest.chatwoot_inbox_id,
                    create_macros=False,
                )
            )

            async def pause_known_labels() -> list[str]:
                return [
                    str(label["title"]) for label in await pause_chatwoot.list_labels()
                ]

        agent_global_pause.register_agent_pause_routes(
            app,
            token=settings.automation_expert_change_token,
            store=agent_pause_store or agent_global_pause.PauseStore(
                base_url=settings.supabase_base_url or "",
                db_key=settings.automation_expert_change_db_key or "",
            ),
            approvers=approval_config.approvers,
            tenant_ref=pause_manifest.tenant_ref,
            ally_ref=pause_manifest.ally_ref,
            product_labels={
                product.key: product.chatwoot_label for product in pause_manifest.products
            },
            live=agent_pause_live,
            known_labels=pause_known_labels,
        )
    if approval_config is not None:
        # flow-change-cycle-v1 1.9.0 (A′ PR 3a y 3b): la pagina de aprobacion,
        # que muestra y, desde el 3b, aprueba y publica, descarta, pausa y carga
        # la cohorte. Con el flag apagado las rutas no existen y dan 404.
        # Tiene su propio cliente de la base, con el JWT de su rol: nunca el
        # de service_role ni el del Automation Expert. Publicar revalida con el
        # catalogo de la bandeja (el cliente de control de Chatwoot) y avisa
        # por el productor del conector de Slack, si la instancia lo tiene.
        if control_client is None:
            raise ValueError("FLOW_APPROVAL_ENABLED requires the Chatwoot control client")
        assert settings.instance_manifest is not None
        flow_approval.register_flow_approval_routes(
            app,
            config=approval_config,
            store=flow_approval_store or flow_approval.ApprovalStore(
                base_url=settings.supabase_base_url or "",
                db_key=approval_config.db_key,
            ),
            oidc=flow_approval_oidc or flow_approval.SlackIdTokenClient(
                client_id=approval_config.client_id,
                client_secret=approval_config.client_secret,
            ),
            chatwoot=control_client,
            inbox_id=settings.instance_manifest.chatwoot_inbox_id,
            time_zone=settings.instance_manifest.time_zone,
            producer=slack_runtime.producer if slack_runtime is not None else None,
            segment_labels=lambda: segment_labels_setup.validator_labels(datetime.now(UTC)),
            refresh_labels=segment_labels_setup.refresh,
            template_images=settings.instance_manifest.template_image_names,
            # G1-17 E4: con la capa, las imagenes y los videos de ahora al revalidar.
            template_media=_template_media_names if header_media_refresher is not None else None,
            template_media_formats=template_media_formats,
            runtime=instance_runtime,
            # F4: el texto fijo en las variables de un paso, para revalidar al publicar.
            literal_variables=settings.flow_literal_variables_enabled,
            # Z2 3.9: las reglas de palabra clave servidas, al revalidar para publicar.
            keyword_rules=served_keyword_rule_keys,
            # F-146 parte 3: la pagina de una solicitud de plantilla y el envio
            # a Meta. Con el flag apagado las rutas no existen, y el cliente de
            # Meta ni se crea.
            extra_routes=_join_extra_routes(
                template_approval.routes(
                    meta=meta_templates_client or MetaTemplatesClient(
                        access_token=settings.meta_templates_access_token or "",
                        waba_id=settings.meta_waba_id or "",
                        graph_version=settings.meta_graph_api_version,
                        # G1-17 E5: la app de la subida del medio (solo con el flag).
                        app_id=(settings.meta_app_id
                                if settings.meta_templates_media_enabled else None),
                    ),
                    daily_cap=settings.meta_templates_daily_cap,
                    product_name=settings.instance_manifest.product_name,
                    # G1-17 E5 (META_TEMPLATES_MEDIA_ENABLED): mandar una
                    # plantilla con imagen o video publica el medio y lo sube.
                    with_media=settings.meta_templates_media_enabled,
                    media_fetch=_template_media_fetch,
                    # Publicar el medio al mandar se nota en la capa en el acto (E4).
                    refresh_media=(header_media_refresher.refresh
                                   if header_media_refresher is not None else None),
                    # DAN-269: el mismo envio, pedido por un aprobador en el chat.
                    chat=(
                        template_chat_submit.ChatSubmit(
                            token=settings.automation_expert_change_token or "",
                            chatwoot=control_client,
                            inbox_id=settings.instance_manifest.chatwoot_inbox_id,
                            notices_ready=(
                                meta_template_status_worker is not None
                                and slack_token_problem(settings.meta_templates_slack_bot_token) is None
                            ),
                            git_sha=os.getenv("GIT_SHA", "") or "unknown",
                        )
                        if settings.meta_templates_chat_submit_enabled else None
                    ),
                )
                if settings.meta_templates_enabled else None,
                # E-355: la pagina de una campana y su boton de publicar.
                campaign_approval.routes(live=agent_campaign_live)
                if agent_campaign_live is not None else None,
                # 5.3 de Z1: la pagina de una instruccion temporal: publicar y retirar.
                temporary_instruction_page.routes(live=temporary_instruction_live)
                if temporary_instruction_live is not None else None,
                # Z1 3.9: la pagina de una regla de palabra clave.
                keyword_rule_approval.routes(
                    live=keyword_rule_live,
                    chatwoot=control_client,
                    inbox_id=settings.instance_manifest.chatwoot_inbox_id,
                    # Z2 3.9: con el flujo de la regla, la pagina dice que flujo arranca.
                    flows=keyword_flow_live is not None,
                )
                if keyword_rule_live is not None else None,
                # live-knowledge-v1: la pagina de una version del conocimiento.
                knowledge_approval.routes(source=live_knowledge_source, harness=live_knowledge_harness)
                if live_knowledge_source is not None else None,
                # G1-06 E4 (instance-offer-additions-v1 1.2.0): la pagina de una oferta
                # sumada por el AE: aprobar y sumar (relee Hotmart y el binding con la
                # v2) o descartar. Sin la capa del bridge (E3) no existe: 404.
                offer_approval.routes(
                    reader=agent_offer_reader or agent_offer_api.build_reader(os.environ),
                    configs=lambda: tuple(route.config for route in commercial_ally_routes),
                    resolve=shared_supabase.resolve_commercial_ally_runtime_binding_v2,
                    refresh=offer_overlay_refresher.refresh,
                )
                if (settings.agent_offer_additions_enabled and offer_overlay_refresher is not None
                    and shared_supabase is not None) else None,
                # G1-17 E3 (template-header-media-v1): la pagina del medio de una
                # plantilla: aprobar (vuelve a bajar el archivo), descartar o retirar.
                template_media_approval.routes(
                    probe=template_media_probe,
                    # G1-17 E4: publicar o retirar se nota en el envio en el acto.
                    refresh=(header_media_refresher.refresh
                             if header_media_refresher is not None else None),
                )
                if settings.template_media_layer_enabled else None,
                # E-484: ver cuantos van a salir y confirmar un envio manual.
                flow_audience_page.routes(sweeper=flow_audience.sweeper)
                if flow_audience is not None else None,
                # El masivo: subir la lista, ver, confirmar y frenar.
                bulk_send.page if bulk_send is not None else None,
                # 1.3: ver el pedido de exportacion y bajar el CSV una vez.
                contact_export.page_routes(
                    labels=_contact_export_labels(
                        control_client, settings.instance_manifest.chatwoot_inbox_id
                    )
                )
                if settings.contact_export_enabled else None,
            ),
        )

    if settings.automation_expert_read_enabled:
        # automation-expert-read-v1: las lecturas del Automation Expert. Solo
        # leen. Con el flag apagado las rutas no existen y dan 404. Van bajo un
        # prefijo que ningun router de Traefik publica: adentro del servidor,
        # el token es la unica barrera.
        assert settings.automation_expert_read_token is not None
        assert settings.instance_manifest is not None
        assert shared_supabase is not None
        expert_token = settings.automation_expert_read_token
        expert_manifest = settings.instance_manifest
        expert_reader = shared_supabase
        expert_chatwoot = control_client
        expert_instance = InstanceMark(
            tenant_ref=expert_manifest.tenant_ref,
            ally_ref=expert_manifest.ally_ref,
            funnel_ref=expert_manifest.funnel_ref,
            chatwoot_account_id=expert_manifest.chatwoot_account_id,
            chatwoot_inbox_id=expert_manifest.chatwoot_inbox_id,
            hotmart_product_id=str(expert_manifest.hotmart_product_id),
            inbound_scope_key=expert_manifest.inbound_scope_key,
            agent_scope_ref=settings.agent_provenance_scope_ref,
            time_zone=expert_manifest.time_zone,
            product_version=expert_manifest.product_version,
            recovery_scope=(
                ScopeRef(settings.pilot_scope_key, settings.pilot_scope_version)
                if settings.pilot_scope_key and settings.pilot_scope_version
                else None
            ),
            precheckout_scope=(
                ScopeRef(
                    settings.pilot_precheckout_scope_key,
                    settings.pilot_precheckout_scope_version,
                )
                if settings.pilot_precheckout_scope_key
                and settings.pilot_precheckout_scope_version
                else None
            ),
        )
        expert_flow_settings = flow_settings_from(
            manifest_flows=expert_manifest.flows,
            templates=expert_manifest.templates,
            time_zone=expert_manifest.time_zone,
            settings=settings,
        )
        # Hasta dos pedidos a la vez: un token filtrado no puede ocupar las
        # conexiones de PostgREST que comparte todo el bridge.
        expert_slots = asyncio.Semaphore(2)

        def require_automation_expert_token(authorization: str | None) -> None:
            expected = f"Bearer {expert_token}"
            if authorization is None or not hmac.compare_digest(
                authorization.encode("utf-8"), expected.encode("utf-8")
            ):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="automation_expert_authentication_required",
                    headers={"WWW-Authenticate": "Bearer"},
                )

        def automation_expert_failure(exc: Exception) -> HTTPException:
            if isinstance(exc, LookupRejected):
                return HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=exc.code
                )
            if isinstance(exc, (ResponseTooLarge, SupabaseResponseTooLarge)):
                return HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="automation_expert_response_too_large",
                )
            return HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="automation_expert_read_unavailable",
            )

        def automation_expert_busy() -> None:
            if expert_slots.locked():
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="automation_expert_busy",
                )

        async def automation_expert_scope_read(
            boundary: PilotBoundaryConfig | None, method: str
        ) -> object:
            """El estado del scope propio de un flujo del legado, None sin scope, o "not_read"."""
            if boundary is None:
                return None
            try:
                status_row = await getattr(expert_reader, method)(pilot_boundary=boundary)
            except Exception as exc:  # noqa: BLE001 - el log lleva solo el tipo
                logger.warning(
                    "automation_expert_native_read_failed route=scope error_type=%s",
                    type(exc).__name__,
                )
                return "not_read"
            return dataclass_asdict(status_row)

        async def automation_expert_engine_v1_read() -> dict[str, object] | None:
            """Las rutas, divergencias y rechazos del motor v1, o None si no contestan."""
            instance = expert_instance.to_rpc()
            try:
                routes = await expert_reader.read_flow_engine_routes(instance)
                divergences = await expert_reader.read_flow_engine_divergences(
                    instance, only_unnotified=False, limit=50
                )
                rejections = await expert_reader.read_flow_engine_start_rejections(
                    instance, only_unnotified=False, limit=50
                )
            except Exception as exc:  # noqa: BLE001 - el log lleva solo el tipo
                logger.warning(
                    "automation_expert_native_read_failed route=engine_v1 error_type=%s",
                    type(exc).__name__,
                )
                return None
            return {
                "routes": [dataclass_asdict(row) for row in routes],
                "divergences": [dataclass_asdict(row) for row in divergences.divergences],
                "rejections": [dataclass_asdict(row) for row in rejections.rejections],
            }

        async def automation_expert_flows_body(
            flow_key: str | None,
        ) -> dict[str, object]:
            raw = await expert_reader.read_automation_expert_flows_v1(
                instance=expert_instance.to_rpc()
            )
            data, gaps = build_flows(
                raw, instance=expert_instance, settings=expert_flow_settings
            )
            # 1.2.0: los flujos nativos y las ventas por flujo. Si la lectura
            # no contesta (una base sin la migracion 20261025000100), la
            # respuesta sale con los flujos de siempre y su hueco.
            native_flows: list[dict[str, object]] = []
            try:
                native_flows = build_native_flows(
                    await expert_reader.read_automation_expert_native_flows_v1(
                        instance=expert_instance.to_rpc()
                    )
                )
            except Exception as exc:  # noqa: BLE001 - el log lleva solo el tipo
                logger.warning(
                    "automation_expert_native_read_failed route=flows error_type=%s",
                    type(exc).__name__,
                )
                gaps = [*gaps, automation_expert_gap("native_flows_not_read", "instance")]
            data = {**data, "flows": [*data["flows"], *native_flows]}  # type: ignore[misc]
            # 1.3.0 (M16 P5 y P8): quien ejecuta cada flujo de negocio. La
            # ficha y el pago rechazado con scope propio se leen de su scope;
            # las rutas, divergencias y rechazos del motor v1, de sus tres
            # lecturas. Lo que no contesta queda como hueco.
            data, executor_gaps = apply_executors(
                data,
                settings=expert_flow_settings,
                scope_reads={
                    "ficha": await automation_expert_scope_read(
                        payment_slip_pilot_boundary,
                        "get_portable_payment_slip_pilot_runtime_status",
                    ),
                    "pago_fallido": await automation_expert_scope_read(
                        payment_failure_pilot_boundary,
                        "get_portable_payment_failure_pilot_runtime_status",
                    ),
                },
                engine=await automation_expert_engine_v1_read(),
            )
            gaps = [*gaps, *executor_gaps]
            try:
                gaps = [*gaps, *attach_sales(
                    data["flows"],  # type: ignore[arg-type]
                    await expert_reader.read_flow_sales_v1(
                        instance=expert_instance.to_rpc(),
                        since=datetime.now(UTC) - timedelta(days=7),
                    ),
                )]
            except Exception as exc:  # noqa: BLE001 - el log lleva solo el tipo
                logger.warning(
                    "automation_expert_native_read_failed route=sales error_type=%s",
                    type(exc).__name__,
                )
                gaps = [*gaps, automation_expert_gap("flow_sales_not_read", "instance")]
            if flow_key is not None:
                flows = [
                    flow for flow in data["flows"] if flow["flow_key"] == flow_key  # type: ignore[index]
                ]
                if not flows:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND, detail="flow_not_found"
                    )
                data = {
                    **data,
                    "flows": flows,
                    "business_flows": [
                        entry for entry in data.get("business_flows") or []  # type: ignore[union-attr]
                        if (entry.get("legacy") or {}).get("flow_key") == flow_key
                        or any(native.get("flow_key") == flow_key for native in entry.get("native") or [])
                    ],
                }
                gaps = [
                    gap for gap in gaps
                    if gap["scope"] in ("instance", f"flow:{flow_key}")
                ]
            # 1.4.0 (F-151): el permiso de WhatsApp declarado en el manifiesto
            # ([consentimiento].ok_del_cliente), con la forma exacta del
            # ok_del_cliente de un item para que el agente lo copie. null = no
            # esta declarado.
            data = {
                **data,
                "client_ok": (
                    dict(expert_manifest.client_ok)
                    if expert_manifest.client_ok is not None
                    else None
                ),
                # 1.6.0 (DAN-268): sin el ID de Hotmart, el agente preguntaba
                # cinco veces si el producto era el mismo.
                "products": automation_expert_instance_products(expert_manifest),
            }
            # 1.5.0 (E-316, segment-labels-v1): los segmentos de la instancia y
            # las etiquetas que puede poner etiquetar. Solo con
            # FLOW_ENGINE_SEGMENT_LABELS_ENABLED; apagado, la respuesta es la
            # de siempre.
            if segment_labels_setup.validator_enabled:
                await segment_labels_setup.refresh()
                data = {
                    **data,
                    **automation_expert_segments(
                        segment_labels_setup.current_segments(),
                        data.get("flows") or [],  # type: ignore[arg-type]
                        now=datetime.now(UTC),
                        chosen=segment_labels_setup.chosen_labels(),
                    ),
                }
            body = automation_expert_envelope(
                expert_instance,
                data=data,
                gaps=gaps,
                generated_at=datetime.now(UTC),
                database_at=raw.get("database_at"),
                bridge_git_sha=settings.bridge_release,
                source="mixed" if any(
                    flow.get("native") for flow in data["flows"]  # type: ignore[union-attr]
                ) else "projection",
            )
            return checked_size(body, limit=MAX_FLOWS_BODY_BYTES)

        async def read_automation_expert_conversations(
            numbers: list[int],
        ) -> list[ChatwootRead]:
            if expert_chatwoot is None:
                return [
                    ChatwootRead(number, None, "el bridge no tiene cliente de Chatwoot")
                    for number in numbers
                ]
            chatwoot = expert_chatwoot

            async def one(number: int) -> ChatwootRead:
                try:
                    messages = await chatwoot.get_conversation_messages(
                        conversation_id=number,
                        limit=CHATWOOT_MAX_MESSAGES_PER_CONVERSATION,
                        require_history_boundary=True,
                    )
                except ChatwootHistoryScanLimitError:
                    return ChatwootRead(number, None, "la conversación pasa el tope de páginas")
                except (httpx.HTTPError, ChatwootProtocolError):
                    return ChatwootRead(number, None, "Chatwoot contestó con error")
                return ChatwootRead(number, messages)

            try:
                return list(await asyncio.wait_for(
                    asyncio.gather(*(one(number) for number in numbers)),
                    timeout=CHATWOOT_READ_TIMEOUT_SECONDS,
                ))
            except TimeoutError:
                return [
                    ChatwootRead(number, None, "Chatwoot tardó más que el tope")
                    for number in numbers
                ]

        # resultados/v1 (E-507): los numeros del tablero, en su modulo y detras
        # de AUTOMATION_EXPERT_RESULTS_ENABLED (apagado: 404).
        from bridge import results_read

        results_read.register(
            app,
            supabase=expert_reader,
            instance_ref=expert_manifest.tenant_ref,
            time_zone=expert_manifest.time_zone,
            require_token=require_automation_expert_token,
            busy=automation_expert_busy,
            slots=expert_slots,
            failure=automation_expert_failure,
            meta_access_token=settings.meta_templates_access_token,
            meta_waba_id=settings.meta_waba_id,
            graph_version=settings.meta_graph_api_version,
        )

        @app.get("/internal/automation-expert/v1/flows")
        async def automation_expert_flows(
            authorization: str | None = Header(default=None, alias="Authorization"),
        ) -> dict[str, object]:
            require_automation_expert_token(authorization)
            automation_expert_busy()
            async with expert_slots:
                try:
                    body = await automation_expert_flows_body(None)
                except HTTPException:
                    raise
                except Exception as exc:  # noqa: BLE001 - el log lleva solo el tipo
                    logger.warning(
                        "automation_expert_read_failed route=flows error_type=%s",
                        type(exc).__name__,
                    )
                    raise automation_expert_failure(exc) from None
            logger.info("automation_expert_access route=flows status=200")
            return body

        @app.get("/internal/automation-expert/v1/flows/{flow_key}")
        async def automation_expert_flow(
            flow_key: str,
            authorization: str | None = Header(default=None, alias="Authorization"),
        ) -> dict[str, object]:
            require_automation_expert_token(authorization)
            try:
                checked_key = parse_flow_key(flow_key)
            except LookupRejected as exc:
                raise automation_expert_failure(exc) from exc
            automation_expert_busy()
            async with expert_slots:
                try:
                    body = await automation_expert_flows_body(checked_key)
                except HTTPException:
                    raise
                except Exception as exc:  # noqa: BLE001 - el log lleva solo el tipo
                    logger.warning(
                        "automation_expert_read_failed route=flow error_type=%s",
                        type(exc).__name__,
                    )
                    raise automation_expert_failure(exc) from None
            logger.info("automation_expert_access route=flow status=200")
            return body

        @app.post("/internal/automation-expert/v1/leads/lookup")
        async def automation_expert_lookup(
            request: Request,
            authorization: str | None = Header(default=None, alias="Authorization"),
        ) -> dict[str, object]:
            require_automation_expert_token(authorization)
            declared = request.headers.get("content-length")
            if declared is not None and (not declared.isdigit() or int(declared) > 4096):
                raise automation_expert_failure(LookupRejected("invalid_lookup"))
            raw_body = b""
            async for chunk in request.stream():
                raw_body += chunk
                if len(raw_body) > 4096:
                    raise automation_expert_failure(LookupRejected("invalid_lookup"))
            try:
                payload = json.loads(raw_body or b"null")
            except ValueError:
                raise automation_expert_failure(LookupRejected("invalid_lookup")) from None
            try:
                lookup = parse_lookup(payload)
            except LookupRejected as exc:
                raise automation_expert_failure(exc) from exc
            automation_expert_busy()
            async with expert_slots:
                try:
                    raw = await expert_reader.find_automation_expert_lead_v1(
                        instance=expert_instance.to_rpc(),
                        conversation=lookup.conversation,
                        issuance_ulid=lookup.issuance,
                        name=lookup.name,
                    )
                    data = build_lookup(
                        raw,
                        chatwoot_public_url=settings.chatwoot_base_url,
                        account_id=expert_instance.chatwoot_account_id,
                    )
                except Exception as exc:  # noqa: BLE001 - el log lleva solo el tipo
                    logger.warning(
                        "automation_expert_read_failed route=lookup error_type=%s",
                        type(exc).__name__,
                    )
                    raise automation_expert_failure(exc) from None
            if data is None:
                logger.info("automation_expert_access route=lookup status=404")
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail="lead_not_found"
                )
            logger.info(
                "automation_expert_access route=lookup lead_ref=%s candidates=%s status=200",
                data["lead_ref"],
                len(data["candidates"]),  # type: ignore[arg-type]
            )
            return automation_expert_envelope(
                expert_instance,
                data=data,
                gaps=[],
                generated_at=datetime.now(UTC),
                database_at=None,
                bridge_git_sha=settings.bridge_release,
            )

        @app.get("/internal/automation-expert/v1/leads/{lead_ref}/history")
        async def automation_expert_history(
            lead_ref: str,
            request: Request,
            authorization: str | None = Header(default=None, alias="Authorization"),
        ) -> dict[str, object]:
            require_automation_expert_token(authorization)
            try:
                checked_ref = parse_lead_ref(lead_ref)
                limit = parse_limit(request.query_params.get("limit"))
                cursor = decode_cursor(request.query_params.get("cursor"))
            except LookupRejected as exc:
                raise automation_expert_failure(exc) from exc
            automation_expert_busy()
            async with expert_slots:
                try:
                    raw = await expert_reader.read_automation_expert_lead_history_v1(
                        instance=expert_instance.to_rpc(), lead_ref=checked_ref
                    )
                    if raw is None:
                        logger.info(
                            "automation_expert_access route=history lead_ref=%s status=404",
                            checked_ref,
                        )
                        raise HTTPException(
                            status_code=status.HTTP_404_NOT_FOUND, detail="lead_not_found"
                        )
                    lead = raw.get("lead")
                    numbers = (
                        lead.get("conversations") if isinstance(lead, dict) else None
                    )
                    if not isinstance(numbers, list) or not all(
                        isinstance(number, int) and not isinstance(number, bool)
                        for number in numbers
                    ):
                        raise InvalidReadEvidence("invalid_conversations")
                    ordered = sorted(set(numbers))
                    native_history: object = None
                    native_failed = False
                    try:
                        native_history = (
                            await expert_reader.read_automation_expert_native_history_v1(
                                instance=expert_instance.to_rpc(), lead_ref=checked_ref
                            )
                        )
                    except Exception as exc:  # noqa: BLE001 - el log lleva solo el tipo
                        logger.warning(
                            "automation_expert_native_read_failed route=history error_type=%s",
                            type(exc).__name__,
                        )
                        native_failed = True
                    reads = await read_automation_expert_conversations(ordered[-5:])
                    reads += [
                        ChatwootRead(
                            number, None, "solo se leen las cinco conversaciones más recientes"
                        )
                        for number in ordered[:-5]
                    ]
                    data, gaps, next_cursor = build_history(
                        raw,
                        reads=reads,
                        instance=expert_instance,
                        settings=expert_flow_settings,
                        agent_bot_id=settings.agent_bot_id or 0,
                        chatwoot_public_url=settings.chatwoot_base_url,
                        now=datetime.now(UTC),
                        limit=limit,
                        cursor=cursor,
                        native=native_history,
                        native_failed=native_failed,
                    )
                    body = checked_size(
                        automation_expert_envelope(
                            expert_instance,
                            data=data,
                            gaps=gaps,
                            generated_at=datetime.now(UTC),
                            database_at=raw.get("database_at"),
                            bridge_git_sha=settings.bridge_release,
                            page={"limit": limit, "next_cursor": next_cursor},
                        ),
                        limit=MAX_HISTORY_BODY_BYTES,
                    )
                except HTTPException:
                    raise
                except Exception as exc:  # noqa: BLE001 - el log lleva solo el tipo
                    logger.warning(
                        "automation_expert_read_failed route=history error_type=%s",
                        type(exc).__name__,
                    )
                    raise automation_expert_failure(exc) from None
            logger.info(
                "automation_expert_access route=history lead_ref=%s moments=%s status=200",
                checked_ref,
                len(data["past"]),  # type: ignore[arg-type]
            )
            return body

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready")
    async def readiness() -> dict[str, str]:
        stalled_monitor_readiness = {
            "chatwoot_stalled_monitor": "disabled",
        }
        if chatwoot_stalled_monitor is not None:
            # E-342: el 503 queda para un monitor que no corre. Un barrido
            # largo (cientos de abiertas tras un envio masivo) o uno que
            # fallo no tumban el bridge: se publican. El estado sale de lo
            # que ya esta en memoria; ningun numero ni nombre.
            if not chatwoot_stalled_monitor.ready:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=(
                        "chatwoot_stalled_monitor_"
                        f"{chatwoot_stalled_monitor.last_scan_state}"
                    ),
                )
            stalled_monitor_readiness = {
                **stalled_monitor_readiness,
                "chatwoot_stalled_monitor": (
                    chatwoot_stalled_monitor.readiness_state
                ),
            }
            last_scan_duration = (
                chatwoot_stalled_monitor.last_scan_duration_seconds
            )
            if last_scan_duration is not None:
                stalled_monitor_readiness = {
                    **stalled_monitor_readiness,
                    "chatwoot_stalled_monitor_last_scan_seconds": (
                        f"{last_scan_duration:.1f}"
                    ),
                }
        if conversation_reactivation_sweeper is not None:
            # Un barredor caido no responde 503: no atiende a nadie en vivo, y
            # tumbar el bridge entero por eso dejaria de contestarle a los leads
            # que si estan escribiendo. Se publica el estado y se ve. La clave
            # solo aparece cuando el barredor existe, para no cambiarle el
            # payload de readiness a los despliegues que no lo usan.
            stalled_monitor_readiness = {
                **stalled_monitor_readiness,
                "conversation_reactivation": (
                    conversation_reactivation_sweeper.last_scan_state
                ),
                # El estado solo dice si el barrido fallo. Saltear a las 25
                # conversaciones del inbox no es una falla, asi que sin este
                # resumen un barredor mal configurado y uno sin trabajo
                # publican lo mismo.
                "conversation_reactivation_last_scan": (
                    conversation_reactivation_sweeper.last_scan_summary
                ),
            }
        if conversation_followup_sweeper is not None:
            # Igual que la reactivacion: un barredor caido no tumba el bridge,
            # se publica. El resumen distingue 'sin candidatos' de 'salteo a
            # todos por un motivo'.
            stalled_monitor_readiness = {
                **stalled_monitor_readiness,
                "conversation_followup": (
                    conversation_followup_sweeper.last_scan_state
                ),
                "conversation_followup_last_scan": (
                    conversation_followup_sweeper.last_scan_summary
                ),
            }
            if settings.instance_manifest is not None:
                # Solo con manifiesto, asi el payload de Johanna no cambia. Se
                # lee del barredor que corre y ningun numero sale:
                # - a quien le puede escribir: only_phone (el modo de prueba),
                #   allowed_jid (remitentes por ALLOWED_WHATSAPP_JID, sin
                #   scope: solo ese numero, como el resto del entrante) o
                #   inbox (todo el inbox);
                # - cuanto tiene que llevar callado el lead: abrir despues de
                #   la prueba se verifica por presencia con 86400, no por la
                #   ausencia del modo de prueba;
                # - el horario, en la zona del manifiesto.
                if conversation_followup_sweeper.only_phone is not None:
                    followup_audience = "only_phone"
                elif conversation_followup_sweeper.allowed_phone is not None:
                    followup_audience = "allowed_jid"
                else:
                    followup_audience = "inbox"
                stalled_monitor_readiness = {
                    **stalled_monitor_readiness,
                    "conversation_followup_audience": followup_audience,
                    "conversation_followup_min_age_seconds": str(
                        conversation_followup_sweeper.min_inbound_age_seconds
                    ),
                }
                followup_send_hours = conversation_followup_sweeper.send_hours
                if followup_send_hours is not None:
                    stalled_monitor_readiness = {
                        **stalled_monitor_readiness,
                        "conversation_followup_send_hours": (
                            _followup_send_hours_text(followup_send_hours)
                        ),
                    }
        if meta_delivery_sweeper is not None:
            # E-284: el barrido de los rechazos de Meta. Un barrido caido no
            # tumba el bridge: se publica. Sin numeros ni nombres.
            stalled_monitor_readiness = {
                **stalled_monitor_readiness,
                "meta_delivery_rejections": meta_delivery_sweeper.last_scan_state,
                "meta_delivery_rejections_last_scan": (
                    meta_delivery_sweeper.last_scan_summary
                ),
                "meta_first_touch_retry": (
                    "enabled" if meta_delivery_sweeper.retry_enabled else "disabled"
                ),
                "meta_unreachable_close": (
                    "enabled" if meta_delivery_sweeper.close_unreachable else "disabled"
                ),
                # N5 (E-348): degraded tras 3 barridos seguidos con un error
                # de la espera; el ultimo error, solo el paso y el tipo.
                "meta_account_hold_retry": meta_delivery_sweeper.account_hold_state,
                "meta_account_hold_last_error": (
                    meta_delivery_sweeper.account_hold_last_error
                ),
            }
        if handoff_wait_alert_sweeper is not None:
            # E-309: el aviso de derivaciones sin atender. Un barrido caido no
            # tumba el bridge: se publica. Sin numeros de persona.
            stalled_monitor_readiness = {
                **stalled_monitor_readiness,
                "handoff_wait_alerts": handoff_wait_alert_sweeper.last_scan_state,
                "handoff_wait_alerts_last_scan": (
                    handoff_wait_alert_sweeper.last_scan_summary
                ),
                "handoff_wait_alerts_after": (
                    f"{handoff_wait_alert_sweeper.after_hours}h"
                ),
                # E-681: la vuelta al agente, "off" o las horas tras las que
                # vuelve. Lo que hizo cada barrido va en el resumen de arriba.
                "handoff_return_to_agent": (
                    f"{handoff_wait_alert_sweeper.returner.after_hours}h"
                    if handoff_wait_alert_sweeper.returner is not None
                    else "off"
                ),
            }
        # F1 (meta-enforcement-brakes-v1): «disabled» sin el flag; si no, si
        # esta congelada, cuantas retiradas, el contador y el ultimo sondeo.
        # Nunca 503: un freno no es una falla.
        stalled_monitor_readiness = {
            **stalled_monitor_readiness,
            "meta_enforcement": (
                meta_enforcement_live.readiness()
                if meta_enforcement_live is not None
                else "disabled"
            ),
        }
        if meta_enforcement_worker is not None:
            stalled_monitor_readiness = {
                **stalled_monitor_readiness,
                "meta_enforcement_worker": meta_enforcement_worker.state,
                "meta_enforcement_last_error": meta_enforcement_worker.last_error or "none",
                "meta_enforcement_last_poll": meta_enforcement_worker.last_summary,
                "meta_enforcement_notices": meta_enforcement_worker.notices_state,
            }
        if meta_template_status_worker is not None:
            # F-146 parte 4: el sondeo de Meta y los avisos en el hilo. Un sondeo
            # caido no tumba el bridge: se publica. Sin nombres ni hilos.
            stalled_monitor_readiness = {
                **stalled_monitor_readiness,
                "meta_template_status": meta_template_status_worker.state,
                "meta_template_status_last_error": (
                    meta_template_status_worker.last_error or "none"
                ),
                "meta_template_status_last_poll": (
                    meta_template_status_worker.last_summary
                ),
                "meta_template_status_last_run_at": (
                    meta_template_status_worker.last_run_at or "never"
                ),
                "meta_template_notices": meta_template_status_worker.notices_state,
            }
        elif settings.meta_templates_enabled:
            stalled_monitor_readiness = {
                **stalled_monitor_readiness,
                "meta_template_status": "sin_service_role",
            }
        if flow_audience is not None:
            # E-484: de lo que ya esta en memoria; ninguna clave da 503.
            stalled_monitor_readiness = {
                **stalled_monitor_readiness,
                **flow_audience.readiness(),
            }
        if bulk_send is not None:
            # El masivo: de lo que ya esta en memoria; ninguna clave da 503.
            stalled_monitor_readiness = {
                **stalled_monitor_readiness,
                **bulk_send.readiness(),
            }
        if native_silence_sweepers is not None:
            # El barrido nativo del seguimiento (E-269): de lo que ya esta en
            # memoria, sin numeros ni nombres. Ninguna clave da 503.
            stalled_monitor_readiness = {
                **stalled_monitor_readiness,
                **native_silence_sweepers.readiness(),
            }
        elif flow_engine_runtime is not None:
            # Con el motor y sin el barrido (sin el cliente de control de Chatwoot
            # o sin las ids): un silencio nativo publicado le saca la conversacion
            # al legado y nadie la manda. Se publica, no se calla.
            stalled_monitor_readiness = {
                **stalled_monitor_readiness,
                "flow_engine_native_silence_read": "sin_barredor",
            }
        if (
            correlation_preresolution_worker is not None
            and not correlation_preresolution_worker.healthy
        ):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="correlation_preresolution_unhealthy",
            )
        if identity_link_worker is not None and not identity_link_worker.healthy:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="identity_link_unhealthy",
            )
        if slack_projection_worker is not None and slack_projection_worker.halted:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="slack_projection_halted",
            )
        if slack_projection_worker is not None and not slack_projection_worker.healthy:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="slack_projection_unhealthy",
            )
        commercial_ally_readiness: dict[str, str] = {}
        if portable_runtime:
            if shared_supabase is None:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="commercial_ally_binding_unavailable",
                )
            for route in commercial_ally_routes:
                try:
                    if offer_overlay_refresher is not None:
                        _, added = (
                            await shared_supabase.resolve_commercial_ally_runtime_binding_v2(
                                route.config
                            )
                        )
                        offer_overlay_refresher.overlay.replace(
                            route.config.funnel_ref, added
                        )
                    else:
                        await shared_supabase.resolve_commercial_ally_runtime_binding(
                            route.config
                        )
                except Exception as exc:
                    logger.warning(
                        "commercial_ally_binding_check_failed error_type=%s funnel_ref=%s",
                        type(exc).__name__,
                        route.config.funnel_ref,
                    )
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="commercial_ally_binding_unavailable",
                    ) from exc
            commercial_ally_readiness = {
                "commercial_ally_binding": "active",
            }
            if offer_overlay_refresher is not None:
                # G1-06 E3, solo con el flag: cuantas sumadas suma la capa.
                commercial_ally_readiness["offer_additions"] = (
                    f"sumadas:{offer_overlay_refresher.count()}"
                )
            if len(commercial_ally_routes) > 1:
                # Solo con varios productos: con uno, /ready no cambia.
                commercial_ally_readiness["commercial_ally_bindings"] = str(
                    len(commercial_ally_routes)
                )
        commercial_ally_readiness = {
            **commercial_ally_readiness,
            **instance_readiness,
        }
        if header_media_refresher is not None:
            # G1-17 E4: lo que dejo la ultima lectura del lazo (cada 60 s); /ready
            # no relee la base ni da 503: un medio no tumba al bridge. Solo con el flag.
            commercial_ally_readiness = {
                **commercial_ally_readiness,
                "template_header_media": (
                    f"publicados:{len(header_media_refresher.layer)}"
                    if header_media_refresher.failures == 0 else "sin_lectura"
                ),
            }
        if identity_link_worker is not None:
            # E-536: el modo del correlador que decide solo, si pregunta y si
            # avisa al canal. Apagado, /ready no cambia.
            commercial_ally_readiness = {
                **commercial_ally_readiness,
                "identity_link": identity_link_worker.mode,
                "identity_link_ask": (
                    "enabled" if settings.identity_link_ask_enabled else "disabled"
                ),
                "identity_link_alerts": (
                    identity_link_notifier.alerts
                    if identity_link_notifier is not None
                    else "sin_slack"
                ),
            }
        if unknown_offer_recorder is not None:
            # E-565 (hotmart-unknown-offers-v1 §5): cuantas ofertas huerfanas
            # siguen abiertas, como "abiertas:<n>". No responde 503: el registro
            # no atiende a nadie; si la lectura falla se publica "no_disponible".
            # Apagado, /ready no cambia.
            try:
                unknown_open = await unknown_offer_recorder.open_count()
            except Exception as exc:  # noqa: BLE001 - /ready publica, no cae
                logger.warning(
                    "hotmart_unknown_offers_ready_failed error_type=%s",
                    type(exc).__name__,
                )
                unknown_offers_state = "no_disponible"
            else:
                unknown_offers_state = f"abiertas:{unknown_open}"
            commercial_ally_readiness = {
                **commercial_ally_readiness,
                "hotmart_unknown_offers": unknown_offers_state,
            }
        if permission_connectors is not None:
            # E-628 (permission-registry-v1 §8): cuantos avisos estan vigentes,
            # como "<n>-activos", o "sin_cargar" si la base no los acepto. No
            # responde 503: sin avisos la admision es la de antes. Apagado,
            # /ready no cambia.
            commercial_ally_readiness = {
                **commercial_ally_readiness,
                "permission_notices": permission_connectors.readiness(datetime.now(UTC)),
            }
        if segment_catalog is not None:
            # Cada segmento como clave:vN:sha:estado (por_empezar, vigente,
            # vencido), calculado ahora. Solo con el flag: apagado, /ready no
            # cambia.
            commercial_ally_readiness = {
                **commercial_ally_readiness,
                "agent_segments": segment_catalog.readiness(datetime.now(UTC)),
            }
        if agent_campaign_live is not None:
            commercial_ally_readiness = {
                **commercial_ally_readiness,
                "agent_campaigns": agent_campaign_live.status_line(),
                # 4.8: «disabled» sin AGENT_CAMPAIGN_PHASES_ENABLED.
                "agent_campaign_phases": agent_campaign_live.phases_status_line(),
            }
        if agent_pause_live is not None:
            # 5.4: si hay una pausa viva del agente, de que alcance, y como
            # viene la lectura. No responde 503: pausar no es una falla.
            # Apagado, /ready no cambia.
            commercial_ally_readiness = {
                **commercial_ally_readiness,
                "agent_global_pause": agent_pause_live.status_line(),
            }
        if temporary_instruction_live is not None:
            # 5.3 de Z1: que se sirve y si la lectura viene andando. Apagado,
            # /ready no cambia (D3).
            commercial_ally_readiness = {
                **commercial_ally_readiness,
                "agent_temporary_instruction": temporary_instruction_live.status_line(
                    datetime.now(UTC)
                ),
            }
        if keyword_rule_live is not None:
            commercial_ally_readiness = {
                **commercial_ally_readiness,
                "keyword_rules": keyword_rule_live.status_line(),
                # Z2 3.9: el flujo de la regla; sin su flag (o sin el motor), disabled.
                "keyword_flow_trigger": (
                    keyword_flow_live.status_line()
                    if keyword_flow_live is not None
                    else "disabled"
                ),
            }
        if settings.automation_expert_judge_enabled:
            # 4.9: solo con el flag; apagado, /ready no cambia.
            commercial_ally_readiness = {
                **commercial_ally_readiness,
                "automation_expert_judge": "enabled",
            }
        if settings.automation_expert_campaign_conversation_enabled:
            # 4.9 parte 2: solo con el flag; apagado, /ready no cambia.
            commercial_ally_readiness = {
                **commercial_ally_readiness,
                "automation_expert_campaign_conversation": "enabled",
            }
        if live_knowledge_source is not None:
            # live-knowledge-v1: que conocimiento sirve y si la lectura viene
            # andando. Solo con el flag: apagado, /ready no cambia.
            commercial_ally_readiness = {
                **commercial_ally_readiness,
                "live_knowledge": live_knowledge_source.status_line(),
            }
        if live_knowledge_harness is not None:
            # 5.5 parte 2: solo con el flag; apagado, /ready no cambia.
            commercial_ally_readiness = {
                **commercial_ally_readiness,
                "knowledge_harness": "enabled",
            }
        if product_labelers:
            # La etiqueta de producto no responde 503: no atiende a nadie, y un
            # macro que no sirve apaga solo el etiquetado. Se publica y se ve:
            # con un producto, product_label; con varios, una por producto.
            commercial_ally_readiness = {
                **commercial_ally_readiness,
                **(
                    {
                        f"product_label_{label_product}": labeler.state
                        for label_product, labeler in product_labelers.items()
                    }
                    if several_products
                    else {"product_label": next(iter(product_labelers.values())).state}
                ),
            }
        precheckout_readiness: dict[str, str] = {
            "precheckout_delayed_first_touch": "disabled",
        }
        if settings.precheckout_delayed_first_touch_enabled:
            if shared_supabase is None:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="precheckout_delayed_readiness_unavailable",
                )
            try:
                precheckout_status = await (
                    shared_supabase.get_precheckout_delayed_first_touch_readiness()
                )
            except Exception as exc:
                logger.warning(
                    "precheckout_delayed_readiness_check_failed error_type=%s",
                    type(exc).__name__,
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="precheckout_delayed_readiness_unavailable",
                ) from exc
            if precheckout_status.reason_code != "precheckout_first_touch_ready":
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=precheckout_status.reason_code,
                )
            if (
                not precheckout_status.migration_tracking_complete
                or not precheckout_status.scope_configured
                or precheckout_status.runtime_state != "inactive"
                or precheckout_status.runtime_generation != 0
                or not precheckout_status.timer_binding_enabled
                or not precheckout_status.first_touch_binding_enabled
            ):
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="precheckout_delayed_state_mismatch",
                )
            precheckout_readiness = {
                "precheckout_delayed_first_touch": "enabled",
                "precheckout_delayed_database": precheckout_status.reason_code,
                "precheckout_delayed_due": str(precheckout_status.due_count),
                "precheckout_delayed_reserved": str(
                    precheckout_status.reserved_count
                ),
                "precheckout_delayed_request_started": str(
                    precheckout_status.request_started_count
                ),
                "precheckout_delayed_delivery_unknown": str(
                    precheckout_status.delivery_unknown_count
                ),
            }
        handoff_readiness: dict[str, str] = {}
        if settings.human_handoff_projection_enabled:
            if shared_supabase is None:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="human_handoff_readiness_unavailable",
                )
            try:
                handoff_status = (
                    await shared_supabase.get_human_handoff_projection_status()
                )
            except Exception as exc:
                logger.warning(
                    "human_handoff_readiness_check_failed error_type=%s",
                    type(exc).__name__,
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="human_handoff_readiness_unavailable",
                ) from exc
            handoff_readiness = {
                "human_handoff_projection": "configured",
                "human_handoff_pending": str(handoff_status.pending_count),
                "human_handoff_retryable": str(handoff_status.retryable_count),
                "human_handoff_delivery_unknown": str(
                    handoff_status.delivery_unknown_count
                ),
                "human_handoff_conflicts": str(handoff_status.conflict_count),
                "human_handoff_dead_letters": str(
                    handoff_status.dead_letter_count
                ),
            }
        # El primer contacto del formulario tiene su propio scope del piloto:
        # se publica su estado (inactive, armed, paused, closed). La clave solo
        # aparece con el flag, para no cambiarle el payload a quien no lo usa.
        first_contact_readiness: dict[str, str] = {}
        if precheckout_pilot_boundary is not None:
            if shared_supabase is None:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="portable_precheckout_readiness_unavailable",
                )
            try:
                first_contact_status = await (
                    shared_supabase.get_portable_precheckout_pilot_runtime_status(
                        pilot_boundary=precheckout_pilot_boundary
                    )
                )
            except Exception as exc:
                logger.warning(
                    "portable_precheckout_readiness_check_failed error_type=%s",
                    type(exc).__name__,
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="portable_precheckout_readiness_unavailable",
                ) from exc
            if (
                not first_contact_status.configured
                or first_contact_status.runtime_state is None
            ):
                # Scope sin publicar, de otra fuente, manual_cohort o con otra
                # version activa: el flujo no puede planificar ni mandar.
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=(
                        "portable_precheckout_"
                        f"{first_contact_status.reason_code}"
                    ),
                )
            first_contact_readiness = {
                "portable_precheckout_first_contact": (
                    first_contact_status.runtime_state
                ),
            }
        # La ficha (C1) tiene su propio scope del piloto: se publica su estado.
        # La clave solo aparece con el flag.
        payment_slip_readiness: dict[str, str] = {}
        if payment_slip_pilot_boundary is not None:
            if shared_supabase is None:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="portable_payment_slip_readiness_unavailable",
                )
            try:
                payment_slip_status = await (
                    shared_supabase.get_portable_payment_slip_pilot_runtime_status(
                        pilot_boundary=payment_slip_pilot_boundary
                    )
                )
            except Exception as exc:
                logger.warning(
                    "portable_payment_slip_readiness_check_failed error_type=%s",
                    type(exc).__name__,
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="portable_payment_slip_readiness_unavailable",
                ) from exc
            if (
                not payment_slip_status.configured
                or payment_slip_status.runtime_state is None
            ):
                # Scope sin publicar, de otro tipo de evento o con otra
                # version activa: la ficha no puede planificar ni mandar.
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"portable_payment_slip_{payment_slip_status.reason_code}",
                )
            payment_slip_readiness = {
                "portable_payment_slip_first_contact": (
                    payment_slip_status.runtime_state
                ),
            }
        # El pago rechazado con su propio scope (B1 o sin las variantes): igual
        # que la ficha, la clave solo aparece cuando el scope esta configurado.
        if payment_failure_pilot_boundary is not None:
            if shared_supabase is None:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="portable_payment_failure_readiness_unavailable",
                )
            try:
                payment_failure_status = await (
                    shared_supabase.get_portable_payment_failure_pilot_runtime_status(
                        pilot_boundary=payment_failure_pilot_boundary
                    )
                )
            except Exception as exc:
                logger.warning(
                    "portable_payment_failure_readiness_check_failed error_type=%s",
                    type(exc).__name__,
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="portable_payment_failure_readiness_unavailable",
                ) from exc
            if (
                not payment_failure_status.configured
                or payment_failure_status.runtime_state is None
            ):
                # Scope sin publicar, sin PURCHASE_CANCELED o con otra version
                # activa: el pago rechazado no puede planificar.
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=f"portable_payment_failure_{payment_failure_status.reason_code}",
                )
            payment_slip_readiness = {
                **payment_slip_readiness,
                "portable_payment_failure_own_scope": (
                    payment_failure_status.runtime_state
                ),
            }
        if pilot_boundary is None:
            return {
                "status": "ready",
                "pilot_boundary": "disabled",
                "automation_state": "default_off",
                "reason_code": "pilot_boundary_disabled",
                **commercial_ally_readiness,
                **precheckout_readiness,
                **first_contact_readiness,
                **payment_slip_readiness,
                **handoff_readiness,
                **stalled_monitor_readiness,
            }
        if shared_supabase is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="pilot_readiness_unavailable",
            )
        try:
            pilot_status = await shared_supabase.get_pilot_runtime_status(
                pilot_boundary=pilot_boundary
            )
        except Exception as exc:
            logger.warning(
                "pilot_readiness_check_failed error_type=%s",
                type(exc).__name__,
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="pilot_readiness_unavailable",
            ) from exc
        if not pilot_status.configured or pilot_status.runtime_state is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=pilot_status.reason_code,
            )
        if ghl_adapter_audience_gate:
            # La misma lectura del arranque (que ya corta antes de los
            # workers): aca el motivo queda visible para quien consulta /ready.
            audience_block = await _ghl_adapter_audience_block(
                shared_supabase, pilot_boundary
            )
            if audience_block is not None:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=audience_block,
                )
        # flow-engine-v1, seccion 8: solo con el flag (que exige la frontera
        # del piloto), de lo que ya esta en memoria, y nunca 503.
        flow_engine_readiness = (
            flow_engine_runtime.readiness() if flow_engine_runtime is not None else {}
        )
        if instance_runtime is not None:
            # E-668: lo que este bridge ejecuta, con el que valida el AE y la
            # pagina. El comando del operador lo lee de aca (CONTENEDOR_BRIDGE)
            # para validar con las mismas capacidades del motor. Solo flags y el
            # producto principal: ningun secreto ni dato de nadie.
            flow_engine_readiness = {
                **flow_engine_readiness,
                "flow_change_runtime": json.dumps(
                    instance_runtime.to_json(),
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                # F4 (1.54.1): el texto fijo en las variables de un paso, para
                # que el operador valide como la ruta del AE y la pagina. Solo
                # prendido: con el flag apagado, /ready no cambia.
                **(
                    {"flow_change_literal_variables": "true"}
                    if settings.flow_literal_variables_enabled
                    else {}
                ),
                # 1.54.2: las claves de las reglas de palabra clave que sirve
                # este bridge (las mismas de la ruta del AE y la pagina), para
                # que el operador mire keyword_rule_unknown igual. Solo con
                # KEYWORD_RULES_ENABLED: apagado, /ready no cambia. Son claves
                # (minusculas, digitos y guiones), sin el texto de la regla.
                **(
                    {
                        "flow_change_keyword_rules": json.dumps(
                            sorted(served_keyword_rule_keys()),
                            separators=(",", ":"),
                        )
                    }
                    if served_keyword_rule_keys is not None
                    else {}
                ),
            }
        return {
            "status": "ready",
            "pilot_boundary": "configured",
            "automation_state": pilot_status.runtime_state,
            "reason_code": pilot_status.reason_code,
            **commercial_ally_readiness,
            **precheckout_readiness,
            **first_contact_readiness,
            **payment_slip_readiness,
            **handoff_readiness,
            **stalled_monitor_readiness,
            **flow_engine_readiness,
        }

    @app.post("/webhooks/chatwoot", status_code=status.HTTP_202_ACCEPTED)
    async def receive_chatwoot_webhook(
        request: Request,
        response: Response,
        x_chatwoot_signature: str = Header(),
        x_chatwoot_timestamp: str = Header(),
        x_chatwoot_delivery: str = Header(),
    ) -> dict[str, object]:
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > CHATWOOT_WEBHOOK_BODY_LIMIT_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail="chatwoot_webhook_body_too_large",
                )
            body.extend(chunk)
        raw_body = bytes(body)
        if not verify_chatwoot_signature(
            raw_body=raw_body,
            timestamp=x_chatwoot_timestamp,
            received_signature=x_chatwoot_signature,
            secret=settings.webhook_secret,
        ):
            raise HTTPException(status_code=401, detail="invalid_signature")
        try:
            webhook_age = abs(time.time() - int(x_chatwoot_timestamp))
        except ValueError as exc:
            raise HTTPException(status_code=401, detail="invalid_timestamp") from exc
        if webhook_age > settings.max_age_seconds:
            raise HTTPException(status_code=401, detail="stale_webhook")

        try:
            payload = json.loads(raw_body)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="invalid_json") from exc

        decision = classify_scoped_chatwoot_event(payload)
        if decision.action == "pause_automation":
            if not settings.chatwoot_human_pause_enabled:
                logger.warning(
                    "chatwoot_webhook_ignored reason=human_pause_disabled"
                )
                response.status_code = status.HTTP_200_OK
                return {
                    "status": "ignored",
                    "reason": "human_pause_disabled",
                }
            conversation = payload.get("conversation") or {}
            conversation_id = conversation.get("id")
            if not isinstance(conversation_id, int) or isinstance(
                conversation_id, bool
            ):
                raise HTTPException(
                    status_code=422,
                    detail="invalid_conversation_id",
                )
            if control_client is None:
                raise HTTPException(
                    status_code=503,
                    detail="chatwoot_control_unavailable",
                )
            assert chatwoot_inbox is not None
            _capture_payload(
                capture_dir=settings.capture_dir,
                delivery_id=x_chatwoot_delivery,
                payload=payload,
            )
            admitted = chatwoot_inbox.admit(
                delivery_id=x_chatwoot_delivery,
                payload=payload,
            )
            if admitted:
                return {
                    "status": "accepted",
                    "delivery_id": x_chatwoot_delivery,
                }
            response.status_code = status.HTTP_200_OK
            return {
                "status": "duplicate",
                "delivery_id": x_chatwoot_delivery,
            }
        if (
            decision.reason == "unsupported_event"
            and label_removal_to_resume(payload) is not None
        ):
            # E-571: una persona saco automation_paused (a mano o con el
            # macro). Va al trabajo durable con la entrega como clave, para
            # reanudar en el momento sin esperar el proximo mensaje.
            assert chatwoot_inbox is not None
            _capture_payload(
                capture_dir=settings.capture_dir,
                delivery_id=x_chatwoot_delivery,
                payload=payload,
            )
            if chatwoot_inbox.admit(
                delivery_id=x_chatwoot_delivery,
                payload=payload,
            ):
                return {
                    "status": "accepted",
                    "reason": "conversation_label_removal",
                    "delivery_id": x_chatwoot_delivery,
                }
            response.status_code = status.HTTP_200_OK
            return {
                "status": "duplicate",
                "delivery_id": x_chatwoot_delivery,
            }
        if (
            decision.reason == "unsupported_event"
            and resolution_to_close(payload) is not None
        ):
            # Parte 3 de E-539: el equipo resolvio la conversacion en Chatwoot.
            # Va al trabajo durable con la entrega como clave, para cerrar la
            # del setter si la tomo el equipo (la 'paused_human' muerta).
            assert chatwoot_inbox is not None
            _capture_payload(
                capture_dir=settings.capture_dir,
                delivery_id=x_chatwoot_delivery,
                payload=payload,
            )
            if chatwoot_inbox.admit(
                delivery_id=x_chatwoot_delivery,
                payload=payload,
            ):
                return {
                    "status": "accepted",
                    "reason": "conversation_resolved",
                    "delivery_id": x_chatwoot_delivery,
                }
            response.status_code = status.HTTP_200_OK
            return {
                "status": "duplicate",
                "delivery_id": x_chatwoot_delivery,
            }
        if not decision.accepted and _is_conversation_label_change(
            payload, inbox_id=settings.chatwoot_inbox_id
        ):
            # Sin trabajo durable: solo la captura, para tener el payload real
            # antes de sincronizar la etiqueta con la capa durable.
            if not _capture_payload(
                capture_dir=settings.capture_dir,
                delivery_id=x_chatwoot_delivery,
                payload=payload,
            ):
                response.status_code = status.HTTP_200_OK
                return {
                    "status": "duplicate",
                    "delivery_id": x_chatwoot_delivery,
                }
            logger.warning(
                "chatwoot_conversation_label_change_captured delivery=%s",
                x_chatwoot_delivery,
            )
            return {
                "status": "captured",
                "reason": "conversation_label_change",
                "delivery_id": x_chatwoot_delivery,
            }
        if not decision.accepted:
            logger.warning("chatwoot_webhook_ignored reason=%s", decision.reason)
            response.status_code = status.HTTP_200_OK
            return {
                "status": "ignored",
                "reason": decision.reason,
            }

        captured = _capture_payload(
            capture_dir=settings.capture_dir,
            delivery_id=x_chatwoot_delivery,
            payload=payload,
        )
        context = _shadow_context(payload)
        if (
            chatwoot_inbox is not None
            and (
                shadow_processor is not None
                or opt_out_enforcement_enabled
                or settings.chatwoot_durable_opt_out_enabled
                or settings.chatwoot_cut_b_admission_enabled
            )
            and (
                context is not None
                or settings.chatwoot_cut_b_admission_enabled
                or (
                    audio_transcriber is not None
                    and needs_audio_transcription(payload)
                )
                or (
                    settings.inbound_attachment_without_text_enabled
                    and attachment_without_text_note(payload) is not None
                )
            )
        ):
            admitted = chatwoot_inbox.admit(
                delivery_id=x_chatwoot_delivery,
                payload=payload,
            )
            if admitted:
                return {
                    "status": "accepted",
                    "delivery_id": x_chatwoot_delivery,
                }
            response.status_code = status.HTTP_200_OK
            return {
                "status": "duplicate",
                "delivery_id": x_chatwoot_delivery,
            }
        if not captured:
            response.status_code = status.HTTP_200_OK
            return {
                "status": "duplicate",
                "delivery_id": x_chatwoot_delivery,
            }
        return {
            "status": "captured",
            "delivery_id": x_chatwoot_delivery,
        }

    @app.post(
        "/webhooks/johanna-funnel-events",
        status_code=status.HTTP_202_ACCEPTED,
    )
    async def receive_johanna_funnel_event(
        request: Request,
        response: Response,
        content_type: str = Header(default=""),
        x_lancemos_signature: str = Header(default=""),
    ) -> dict[str, object]:
        if settings.lead_precheckout_secret is None:
            raise HTTPException(status_code=503, detail="johanna_funnel_not_enabled")
        secret = settings.lead_precheckout_secret
        if secret is None or shared_supabase is None:
            raise HTTPException(status_code=503, detail="johanna_funnel_not_configured")
        normalized_content_type = ";".join(
            part.strip().lower() for part in content_type.split(";")
        )
        if normalized_content_type != "application/json;charset=utf-8":
            raise HTTPException(status_code=400, detail="invalid_johanna_funnel_transport")

        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > JOHANNA_FUNNEL_EVENT_BODY_LIMIT_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail="johanna_funnel_event_too_large",
                )
            body.extend(chunk)
        raw_body = bytes(body)
        expected_signature = "sha256=" + hmac.new(
            secret.encode("utf-8"), raw_body, hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(x_lancemos_signature, expected_signature):
            raise HTTPException(
                status_code=401, detail="invalid_johanna_funnel_signature"
            )
        try:
            payload = json.loads(raw_body)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=400, detail="invalid_json") from exc

        top_fields = {
            "version", "event_id", "event_type", "occurred_at",
            "anonymous_session_id", "landing_ref", "offer_ref", "utm",
        }
        utm_fields = {"source", "medium", "campaign", "content", "term"}
        pairs = {
            ("ads-a", "bxjge6zq"), ("ads-b", "mgbgpp19"),
            ("ads-c", "s1qfxm7m"), ("org-a", "jtt6fcsm"),
            ("org-b", "ecyu87q0"), ("org-c", "ulhzpw9a"),
        }
        ulid_pattern = r"[0-9A-HJKMNP-TV-Z]{26}"
        valid = isinstance(payload, dict) and set(payload) == top_fields
        utm = payload.get("utm") if isinstance(payload, dict) else None
        valid = valid and isinstance(utm, dict) and set(utm) == utm_fields
        if valid:
            assert isinstance(payload, dict) and isinstance(utm, dict)
            valid = (
                payload.get("version") == "1.0.0"
                and payload.get("event_type") in {
                    "page_view", "preform_opened", "preform_submitted",
                    "checkout_redirected",
                }
                and isinstance(payload.get("event_id"), str)
                and re.fullmatch(ulid_pattern, payload["event_id"]) is not None
                and isinstance(payload.get("anonymous_session_id"), str)
                and re.fullmatch(ulid_pattern, payload["anonymous_session_id"])
                is not None
                and (payload.get("landing_ref"), payload.get("offer_ref")) in pairs
                and all(
                    value is None
                    or (isinstance(value, str) and len(value) <= 128)
                    for value in utm.values()
                )
            )
            try:
                occurred_at = datetime.fromisoformat(
                    str(payload.get("occurred_at", "")).replace("Z", "+00:00")
                )
                server_now = datetime.now(UTC)
                valid = (
                    valid
                    and occurred_at.tzinfo is not None
                    and server_now - JOHANNA_FUNNEL_EVENT_MAX_AGE
                    <= occurred_at.astimezone(UTC)
                    <= server_now + JOHANNA_FUNNEL_EVENT_FUTURE_TOLERANCE
                )
            except ValueError:
                valid = False
        if not valid:
            raise HTTPException(status_code=400, detail="invalid_johanna_funnel_event")

        assert isinstance(payload, dict) and isinstance(utm, dict)
        try:
            admission = await shared_supabase.admit_johanna_funnel_event(
                version=payload["version"],
                event_id=payload["event_id"],
                event_type=payload["event_type"],
                occurred_at=payload["occurred_at"],
                anonymous_session_id=payload["anonymous_session_id"],
                landing_ref=payload["landing_ref"],
                offer_ref=payload["offer_ref"],
                utm_source=utm["source"],
                utm_medium=utm["medium"],
                utm_campaign=utm["campaign"],
                utm_content=utm["content"],
                utm_term=utm["term"],
            )
        except SupabaseError as exc:
            raise HTTPException(
                status_code=503, detail="johanna_funnel_persist_unavailable"
            ) from exc
        if admission.outcome == "duplicate":
            response.status_code = status.HTTP_200_OK
            return {"status": "duplicate", "event_id": admission.event_id}
        if admission.outcome == "semantic_conflict":
            response.status_code = status.HTTP_409_CONFLICT
            return {"status": "conflict", "event_id": admission.event_id}
        return {"status": "received", "event_id": admission.event_id}

    def _lead_admission_response(
        submission: LeadPrecheckoutSubmission,
        admission: PrecheckoutAdmissionResult,
        background_tasks: BackgroundTasks,
    ) -> dict[str, object]:
        # La respuesta de una admision de lead.precheckout, la misma para
        # /webhooks/lead y para el adaptador de GHL.
        response_status = {
            "inserted": "received",
            "duplicate": "duplicate",
            "semantic_conflict": "conflict",
        }[admission.outcome]
        if (
            admission.outcome == "inserted"
            and lead_first_name_client is not None
            and shared_supabase is not None
        ):
            # Despues de responder: el formulario ya quedo admitido y el modelo
            # nunca demora ni rompe esa respuesta.
            background_tasks.add_task(
                infer_and_record_first_name,
                full_name=submission.buyer_name,
                client=lead_first_name_client,
                store=shared_supabase,
            )
        return {
            "status": response_status,
            "delivery_id": submission.external_submission_id,
            "purchase_intent_id": admission.purchase_intent_id,
            "activation_authorized": False,
            "contact_authorized": False,
        }

    async def _admit_portable_lead(
        submission: LeadPrecheckoutSubmission,
        raw_payload: dict[str, object],
        route: ProductRoute,
    ) -> PrecheckoutAdmissionResult:
        # La admision portable de lead.precheckout, la misma para /webhooks/lead
        # con manifiesto y para el adaptador de GHL. Apagado el primer contacto,
        # es la RPC de siempre. Prendido, la base admite el envio y planifica
        # el primer contacto en la misma transaccion: la admision no se pierde
        # si el plan no procede, y la respuesta HTTP es la misma en los dos
        # casos.
        assert shared_supabase is not None
        if not route.principal and settings.flow_engine_native_intent_enabled:
            # E-350: con el motor nativo del formulario, los productos que no son
            # el principal tambien entran a sus flujos nativos. Decide la base; lo
            # que ningun flujo reclama queda solo admitido (el legado es del
            # principal: _admit_and_route_portable_lead no le pasa su scope).
            return await _admit_and_route_portable_lead(submission, raw_payload, route)
        if not route.principal:
            # Sin el motor nativo del formulario, un producto que no es el
            # principal no tiene primer contacto (paso 2c-2): el envio se admite
            # en su funnel, que es lo que lee la historia de la persona, y no se
            # planifica nada.
            admission = await shared_supabase.admit_portable_observed_lead_precheckout(
                config=route.config,
                external_submission_id=submission.external_submission_id,
                raw_payload=raw_payload,
                canonical_payload=submission.as_canonical_payload(),
            )
            logger.info(
                "portable_precheckout_admitted_without_flows product=%s admission=%s "
                "submission_id=%s",
                route.key,
                admission.outcome,
                admission.submission_id,
            )
            return admission
        if settings.flow_engine_native_intent_enabled:
            # flow-engine-v2 §25 (E-252): la base admite el envio y decide en la
            # misma transaccion si es del motor nativo (un flujo de intencion
            # del producto) o del legado, que planifica como hoy si su flag esta
            # prendido. Decide la base y no el cache de flujos nativos del
            # worker (arranca vacio): asi un arranque nunca manda el formulario
            # al legado por no haber leido todavia. La respuesta HTTP es la de
            # siempre.
            return await _admit_and_route_portable_lead(
                submission, raw_payload, route
            )
        if not settings.portable_precheckout_first_contact_enabled:
            return await shared_supabase.admit_portable_observed_lead_precheckout(
                config=route.config,
                external_submission_id=submission.external_submission_id,
                raw_payload=raw_payload,
                canonical_payload=submission.as_canonical_payload(),
            )
        # create_app ya no arranca sin el scope con el flag prendido.
        assert settings.pilot_precheckout_scope_key is not None
        assert settings.pilot_precheckout_scope_version is not None
        admission = await shared_supabase.admit_and_plan_portable_lead_precheckout(
            config=route.config,
            external_submission_id=submission.external_submission_id,
            raw_payload=raw_payload,
            canonical_payload=submission.as_canonical_payload(),
            scope_key=settings.pilot_precheckout_scope_key,
            scope_version=settings.pilot_precheckout_scope_version,
        )
        # Solo ids y codigos: nunca el nombre, el email ni el telefono. Un plan
        # que fallo sale como warning (bajo uvicorn solo los warnings llegan a
        # la salida del contenedor); el motivo de cada envio queda ademas en
        # portable_precheckout_first_contact_plans.
        logger.log(
            logging.WARNING
            if admission.plan_outcome == "plan_failed"
            else logging.INFO,
            "portable_precheckout_first_contact admission=%s plan=%s reason=%s "
            "submission_id=%s",
            admission.outcome,
            admission.plan_outcome or "-",
            admission.plan_reason or "-",
            admission.submission_id,
        )
        return admission

    async def _admit_and_route_portable_lead(
        submission: LeadPrecheckoutSubmission,
        raw_payload: dict[str, object],
        route: ProductRoute,
    ) -> PrecheckoutAdmissionResult:
        # El formulario de cualquier producto con FLOW_ENGINE_NATIVE_INTENT_ENABLED.
        # Un error de la base es SupabaseError (503: GHL reintenta, y la RPC es
        # idempotente por el id del envio).
        assert shared_supabase is not None
        # El legado del formulario es el del scope del principal (E-350).
        legacy = route.principal and settings.portable_precheckout_first_contact_enabled
        if legacy:
            # create_app ya no arranca sin el scope con el flag prendido.
            assert settings.pilot_precheckout_scope_key is not None
            assert settings.pilot_precheckout_scope_version is not None
        try:
            admission = await shared_supabase.admit_and_route_portable_lead_precheckout(
                config=route.config,
                external_submission_id=submission.external_submission_id,
                raw_payload=raw_payload,
                canonical_payload=submission.as_canonical_payload(),
                legacy_scope_key=settings.pilot_precheckout_scope_key if legacy else None,
                legacy_scope_version=(
                    settings.pilot_precheckout_scope_version if legacy else None
                ),
            )
        except SupabaseRpcMissing:
            # El flag prendido sobre una base sin 20261101000100: un 503 por
            # cada envio perderia los formularios cuando GHL deje de
            # reintentar. Va el camino de hoy, con un warning por envio.
            logger.warning(
                "flow_engine_native_intent_rpc_missing fallback=%s delivery_id=%s",
                "legacy_plan" if legacy else "admission",
                submission.external_submission_id,
            )
            if legacy:
                assert settings.pilot_precheckout_scope_key is not None
                assert settings.pilot_precheckout_scope_version is not None
                return await shared_supabase.admit_and_plan_portable_lead_precheckout(
                    config=route.config,
                    external_submission_id=submission.external_submission_id,
                    raw_payload=raw_payload,
                    canonical_payload=submission.as_canonical_payload(),
                    scope_key=settings.pilot_precheckout_scope_key,
                    scope_version=settings.pilot_precheckout_scope_version,
                )
            return await shared_supabase.admit_portable_observed_lead_precheckout(
                config=route.config,
                external_submission_id=submission.external_submission_id,
                raw_payload=raw_payload,
                canonical_payload=submission.as_canonical_payload(),
            )
        native = native_intent_admission(admission.route, admission.native_flows)
        # Solo ids y codigos. Un plan del legado que fallo, una falla del motor
        # (que el corte manda al legado) o una fila rara salen como warning.
        flows = ",".join(
            f"{row.flow_id}:{row.outcome}:{row.reason or '-'}"
            for row in admission.native_flows
        )
        failed = admission.plan_outcome == "plan_failed" or any(
            row.outcome == NATIVE_FLOW_ROW_INVALID
            or (row.reason or "").startswith(
                ("error_interno:", "motor_nativo:", "politica_compilada:")
            )
            for row in admission.native_flows
        )
        logger.log(
            logging.WARNING if failed else logging.INFO,
            "flow_engine_native_intent_admission admission=%s route=%s native=%s "
            "plan=%s reason=%s flows=%s submission_id=%s",
            admission.outcome,
            admission.route,
            native.outcome,
            admission.plan_outcome or "-",
            admission.plan_reason or "-",
            flows or "-",
            admission.submission_id,
        )
        return admission

    registration_health = (
        file_health_reader(
            Path(settings.own_forms_registration_meta_health_path),
            instance_key=settings.own_forms_registration_meta_health_key,
        )
        if settings.own_forms_registration_meta_health_path
        else None
    )

    async def _admit_registration_lead(
        submission: LeadPrecheckoutSubmission,
        raw_payload: dict[str, object],
        route: ProductRoute,
        form: object,
        event: str,
    ) -> PrecheckoutAdmissionResult:
        # 4.3 (D-43.3): un formulario propio de registro con el registro activo. Nunca el primer
        # contacto comercial (ni el del legado ni un flujo nativo de intencion). Desde la segunda parte
        # (20261127500000) la base lo admite y lo prueba solo en los flujos con dispara.registro igual a
        # su evento: la confirmacion. La clave del evento la manda el bridge (el envio no la trae). El
        # freno por salud de Meta (D-43.9) lo decide el bridge con la lectura de la audiencia y la base
        # no abre ningun caso. ``event`` es el ``evento`` del formulario o, con ``evento = "libre"`` (P7),
        # el que mando la landing, ya validado.
        assert shared_supabase is not None
        assert isinstance(event, str)
        brake = registration_health_brake(
            registration_health() if registration_health is not None else None,
            now=datetime.now(UTC),
        )
        try:
            admission = await shared_supabase.admit_and_route_registration_lead_precheckout(
                config=route.config,
                external_submission_id=submission.external_submission_id,
                raw_payload=raw_payload,
                canonical_payload=submission.as_canonical_payload(),
                registration_event=event,
                health_brake=brake,
            )
        except SupabaseRpcMissing:
            # El registro prendido sobre una base sin 20261127500000: lo de la primera parte (solo la
            # admision, ningun mensaje), con un warning por envio.
            logger.warning(
                "own_form_registration_rpc_missing fallback=admission delivery_id=%s",
                submission.external_submission_id,
            )
            admission = await shared_supabase.admit_portable_observed_lead_precheckout(
                config=route.config,
                external_submission_id=submission.external_submission_id,
                raw_payload=raw_payload,
                canonical_payload=submission.as_canonical_payload(),
            )
        # La admision de la primera parte (sin la entrada) no trae ruta ni flujos.
        native_flows = tuple(getattr(admission, "native_flows", ()) or ())
        admission_route = getattr(admission, "route", None)
        native = native_intent_admission(admission_route, native_flows)
        flows = ",".join(
            f"{row.flow_id}:{row.outcome}:{row.reason or '-'}"
            for row in native_flows
        )
        failed = any(
            row.outcome == NATIVE_FLOW_ROW_INVALID
            or (row.reason or "").startswith(
                ("error_interno:", "motor_nativo:", "politica_compilada:")
            )
            for row in native_flows
        )
        # Solo ids y codigos: nunca el nombre, el email ni el telefono.
        logger.log(
            logging.WARNING if failed or brake is not None else logging.INFO,
            "own_form_registration_admitted form=%s evento=%s product=%s admission=%s "
            "route=%s native=%s brake=%s flows=%s submission_id=%s",
            getattr(form, "key", "-"),
            event,
            route.key,
            admission.outcome,
            admission_route or "sin_ruteo_de_la_base",
            native.outcome,
            brake or "-",
            flows or "-",
            admission.submission_id,
        )
        return admission

    @app.post("/webhooks/lead", status_code=status.HTTP_200_OK)
    async def receive_lead_precheckout_webhook(
        request: Request,
        background_tasks: BackgroundTasks,
        content_type: str = Header(default=""),
        user_agent: str = Header(default=""),
        x_lancemos_event: str = Header(default=""),
        x_lancemos_delivery: str = Header(default=""),
        x_lancemos_signature: str = Header(default=""),
    ) -> dict[str, object]:
        if not settings.lead_precheckout_enabled:
            raise HTTPException(status_code=503, detail="lead_precheckout_not_enabled")
        if settings.lead_precheckout_secret is None:
            raise HTTPException(status_code=503, detail="lead_precheckout_not_configured")
        normalized_content_type = ";".join(
            part.strip().lower() for part in content_type.split(";")
        )
        if (
            normalized_content_type != "application/json;charset=utf-8"
            or user_agent != "lancemos-lead-relay/1.0"
        ):
            raise HTTPException(
                status_code=400,
                detail="invalid_lead_transport_headers",
            )

        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > PRECHECKOUT_WEBHOOK_BODY_LIMIT_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail="lead_precheckout_body_too_large",
                )
            body.extend(chunk)
        raw_body = bytes(body)
        expected_signature = "sha256=" + hmac.new(
            settings.lead_precheckout_secret.encode("utf-8"),
            raw_body,
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(x_lancemos_signature, expected_signature):
            raise HTTPException(status_code=401, detail="invalid_lead_signature")
        try:
            payload = json.loads(raw_body)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=400, detail="invalid_json") from exc
        # El producto del envio, por su landing (paso 2c-2). Con un solo
        # producto, o una landing que no es de ninguno, el principal, y el
        # parser rechaza como antes.
        lead_route = commercial_ally_routes.principal
        source = payload.get("source") if isinstance(payload, dict) else None
        if len(commercial_ally_routes) > 1 and isinstance(source, dict):
            lead_route = (
                commercial_ally_routes.for_landing(source.get("site"), source.get("landing_id"))
                or lead_route
            )
        submission = parse_lead_precheckout(
            payload,
            config=lead_route.config,
        )
        if submission is None:
            raise HTTPException(status_code=400, detail="invalid_lead_precheckout_payload")
        if (
            x_lancemos_event != "lead.precheckout"
            or x_lancemos_event != payload.get("event")
            or x_lancemos_delivery != submission.external_submission_id
        ):
            raise HTTPException(status_code=400, detail="lead_header_payload_mismatch")
        if (
            explicit_manifest_runtime
            or settings.commercial_ally_config is not JOHANNA_COMMERCIAL_ALLY
        ):
            # Runtime con binding propio: se admite la terna (sitio, landing,
            # oferta) de cualquier landing declarada en el binding. La por
            # defecto es la de LEAD_PRECHECKOUT_* (create_app exige que
            # coincidan); las demas salen de additional_offer_landings.
            offer_landing = lead_route.config.offer_landing(
                submission.site, submission.landing_id
            )
            outside_scope = (
                offer_landing is None
                or offer_landing.offer_code != submission.offer_code
            )
        else:
            outside_scope = submission.site != settings.lead_precheckout_site
        if outside_scope:
            raise HTTPException(status_code=403, detail="lead_precheckout_outside_scope")
        age_seconds = (datetime.now(UTC) - submission.submitted_at).total_seconds()
        if age_seconds < -60 or age_seconds > settings.lead_precheckout_max_age_seconds:
            raise HTTPException(status_code=401, detail="stale_lead_precheckout")
        if shared_supabase is None:
            raise HTTPException(status_code=503, detail="supabase_not_configured")
        assert isinstance(payload, dict)
        try:
            admission = (
                await _admit_portable_lead(submission, payload, lead_route)
                if explicit_manifest_runtime
                else await shared_supabase.admit_observed_lead_precheckout(
                    external_submission_id=submission.external_submission_id,
                    raw_payload=payload,
                    canonical_payload=submission.as_canonical_payload(),
                )
            )
        except SupabaseError as exc:
            raise HTTPException(
                status_code=503, detail="lead_precheckout_persist_unavailable"
            ) from exc
        return _lead_admission_response(submission, admission, background_tasks)

    async def _read_ghl_body(request: Request, content_type: str) -> dict[str, object]:
        # Solo el tipo de medio: GHL manda application/json sin charset, y el
        # User-Agent (axios) es un detalle suyo que no se valida.
        if content_type.split(";", 1)[0].strip().lower() != "application/json":
            raise HTTPException(status_code=400, detail="invalid_ghl_transport")
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > PRECHECKOUT_WEBHOOK_BODY_LIMIT_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail="ghl_adapter_body_too_large",
                )
            raw.extend(chunk)
        try:
            return parse_ghl_body(bytes(raw))
        except GhlAdapterRejection as exc:
            raise HTTPException(
                status_code=exc.status_code, detail=f"ghl_{exc.reason}"
            ) from None

    def _ghl_candidate_routes(
        body: dict[str, object], form_landings: object
    ) -> tuple[ProductRoute, ...]:
        # En que orden se prueba cada producto para un envio de GHL (paso
        # 2c-2). En modo activo, el formulario con landing declarada va al
        # producto de esa landing; si no, la URL, probando cada producto con el
        # principal primero. Con un solo producto, solo el principal.
        routes = tuple(commercial_ally_routes)
        if (
            len(routes) == 1
            or form_landings is None
            or getattr(form_landings, "mode", None) != FORM_LANDING_ACTIVE
        ):
            return routes
        source = body.get("attributionSource")
        form_id = source.get("mediumId") if isinstance(source, dict) else None
        declared = (
            form_landings.landing_by_form.get(form_id)  # type: ignore[attr-defined]
            if isinstance(form_id, str)
            else None
        )
        owner = (
            commercial_ally_routes.owner_of_landing_id(declared)
            if declared is not None
            else None
        )
        return (owner,) if owner is not None else routes

    def _landing_by_form_of(
        route: ProductRoute, landing_by_form: Mapping[str, str] | None
    ) -> Mapping[str, str] | None:
        # landing_por_formulario de toda la instancia, reducido a las landings
        # de un producto. Con uno solo, entero, como antes.
        if landing_by_form is None or len(commercial_ally_routes) == 1:
            return landing_by_form
        own = {landing.landing_id for landing in route.config.offer_landings}
        return {form: landing for form, landing in landing_by_form.items() if landing in own}

    async def _admit_ghl_form_submission(
        request: Request,
        background_tasks: BackgroundTasks,
        content_type: str,
        header_token: str,
        trace: _GhlAdapterTrace,
    ) -> dict[str, object]:
        manifest = settings.instance_manifest
        token = settings.ghl_precheckout_adapter_token
        # create_app ya no arranca sin esto con el flag prendido: se repite
        # como defensa.
        if not settings.ghl_precheckout_adapter_enabled or manifest is None or not token:
            raise HTTPException(
                status_code=503, detail="ghl_precheckout_adapter_not_enabled"
            )
        expected_token = token.encode("utf-8")

        def token_matches(candidate: str) -> bool:
            return hmac.compare_digest(
                candidate.encode("utf-8", "surrogatepass"), expected_token
            )

        # Un header distinto corta antes de leer el cuerpo.
        if header_token and not token_matches(header_token):
            raise HTTPException(status_code=401, detail="invalid_adapter_token")
        try:
            body = await _read_ghl_body(request, content_type)
        except HTTPException as exc:
            if header_token:
                raise
            # Sin header el pedido todavia no esta autenticado (el token de la
            # accion Webhook viaja en el cuerpo): quien no lo tiene recibe solo
            # 401, sin saber por que no se leyo el cuerpo. La linea de log
            # conserva el motivo real.
            trace.unauthenticated_reason = str(exc.detail)
            raise HTTPException(
                status_code=401, detail="invalid_adapter_token"
            ) from None

        # La accion Webhook estandar de GHL manda el token en Custom Data. Si
        # viene en los dos lugares, los dos tienen que coincidir.
        body_token = ghl_body_token(body)
        if body_token is None and not header_token:
            raise HTTPException(status_code=401, detail="invalid_adapter_token")
        if body_token is not None and not token_matches(body_token):
            raise HTTPException(status_code=401, detail="invalid_adapter_token")

        trace.note_form(body)
        form_landings = manifest.ghl_form_landings
        landing_by_form = form_landings.landing_by_form if form_landings is not None else None
        translation = None
        ghl_route = commercial_ally_routes.principal
        rejection: GhlAdapterRejection | None = None
        for candidate in _ghl_candidate_routes(body, form_landings):
            try:
                translation = translate_ghl_form_submission(
                    body,
                    config=candidate.config,
                    allowed_forms=frozenset(manifest.ghl_form_ids),
                    now=datetime.now(UTC),
                    landing_by_form=_landing_by_form_of(candidate, landing_by_form),
                    form_landing_mode=(
                        form_landings.mode if form_landings is not None else None
                    ),
                )
            except GhlAdapterRejection as exc:
                if exc.reason not in _GHL_LANDING_REJECTIONS:
                    # No es la landing: es igual para cualquier producto.
                    rejection = exc
                    break
                # La landing no es de este producto: se prueba el siguiente, y
                # si no es de ninguno queda el rechazo del primero.
                rejection = rejection or exc
                continue
            ghl_route = candidate
            break
        if translation is None:
            assert rejection is not None
            exc = rejection
            if exc.phone_region is not None:
                trace.phone_region = exc.phone_region
            if exc.form_landing is not None:
                trace.form_landing = exc.form_landing
            raise HTTPException(
                status_code=exc.status_code, detail=f"ghl_{exc.reason}"
            ) from None
        trace.form = translation.form_id
        trace.form_landing = translation.form_landing
        trace.landing = f"{translation.site}/{translation.landing_id}"
        trace.offer = translation.offer_code
        trace.phone_region = translation.phone_region
        trace.has_utm = str(translation.has_utm).lower()
        trace.has_fbclid = str(translation.has_fbclid).lower()

        submission = parse_lead_precheckout(
            translation.event, config=ghl_route.config
        )
        if submission is None:
            # Un error del traductor: reintentar no lo arregla, asi que no es
            # 5xx. La linea del pedido sale como warning.
            raise HTTPException(status_code=422, detail="ghl_translation_rejected")
        # C del 30/11: la base distingue este envio del de un formulario propio.
        submission = dataclass_replace(
            submission, ingress=f"ghl_adapter:{translation.form_id}"
        )
        trace.delivery_id = submission.external_submission_id
        if not submission.phone_valid:
            # La admision portable 1.1.0 lo rechazaria con 22023, que llega como
            # 503 y GHL reintentaria para siempre.
            raise HTTPException(status_code=422, detail="ghl_phone_unusable")
        if shared_supabase is None:
            raise HTTPException(status_code=503, detail="supabase_not_configured")
        try:
            # Siempre la admision portable, con el evento traducido: el cuerpo
            # de GHL no se guarda.
            admission = await _admit_portable_lead(submission, translation.event, ghl_route)
        except SupabaseError as exc:
            raise HTTPException(
                status_code=503, detail="ghl_precheckout_persist_unavailable"
            ) from exc
        return _lead_admission_response(submission, admission, background_tasks)

    @app.post(GHL_PRECHECKOUT_ADAPTER_PATH, status_code=status.HTTP_200_OK)
    async def receive_ghl_precheckout_adapter_webhook(
        request: Request,
        background_tasks: BackgroundTasks,
        content_type: str = Header(default=""),
        x_setter_adapter_token: str = Header(default=""),
    ) -> dict[str, object]:
        # docs/contracts/ghl-precheckout-adapter-v1.md. Una linea de log por
        # pedido, con o sin rechazo.
        trace = _GhlAdapterTrace()
        try:
            result = await _admit_ghl_form_submission(
                request, background_tasks, content_type, x_setter_adapter_token, trace
            )
        except HTTPException as exc:
            trace.emit(
                outcome="rejected", status_code=exc.status_code, reason=str(exc.detail)
            )
            raise
        except Exception as exc:
            trace.emit(outcome="error", status_code=500, reason=type(exc).__name__)
            raise
        trace.emit(outcome=str(result["status"]), status_code=200, reason="-")
        return result

    # ------------------------------------------------------------ own-forms-v1
    # Los formularios propios (docs/contracts/own-forms-v1.md): la pagina, el
    # script embebible y el envio. Solo con OWN_FORMS_ENABLED y manifiesto.
    own_form_ip_limiter = SlidingWindowLimiter(limit=10, window_s=600)
    own_form_phone_limiter = SlidingWindowLimiter(limit=3, window_s=3600)

    def _own_form_or_404(form_key: str):
        manifest = settings.instance_manifest
        if not settings.own_forms_enabled or manifest is None or not explicit_manifest_runtime:
            raise HTTPException(status_code=404, detail="not_found")
        form = next((item for item in manifest.own_forms if item.key == form_key), None)
        if form is None:
            raise HTTPException(status_code=404, detail="not_found")
        route = commercial_ally_routes.owner_of_landing_id(form.landing_id)
        landing = (
            next(
                (
                    item
                    for item in route.config.offer_landings
                    if item.landing_id == form.landing_id
                ),
                None,
            )
            if route is not None
            else None
        )
        if route is None or landing is None:
            # El manifiesto lo valida al cargar: solo un binding armado de otra forma.
            raise HTTPException(status_code=404, detail="not_found")
        return form, route, landing

    def _own_form_allowed_origins(form) -> frozenset[str]:
        base = settings.own_forms_public_base_url or ""
        return frozenset((*form.origins, base)) - {""}

    def _own_form_cors_headers(origin: str, form) -> dict[str, str]:
        if origin not in _own_form_allowed_origins(form):
            return {}
        return {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type",
            "Access-Control-Max-Age": "600",
            "Vary": "Origin",
        }

    def _own_form_log(
        *, outcome: str, status: int, reason: str, form: str, **extra: object
    ) -> None:
        # Una linea por envio, siempre con el mismo arranque
        # (``own_form outcome=<o> status=<n> reason=<r> form=<clave>``), para
        # contarla con un grep. Sale como WARNING aunque el envio haya entrado:
        # el bridge no configura logging y bajo uvicorn solo los warnings llegan
        # a la salida del contenedor (C del 30/11; antes el ``received`` era INFO
        # y no se veia). Solo codigos e ids: nunca el nombre, el correo ni el
        # telefono.
        tail = "".join(f" {key}={value}" for key, value in extra.items())
        logger.warning(
            "own_form outcome=%s status=%s reason=%s form=%s%s",
            outcome,
            status,
            reason,
            form,
            tail,
        )

    async def _own_form_webhooks(urls: tuple[str, ...], payload: dict[str, object], form_key: str) -> None:
        # D9: un intento por webhook, despues de responder; una falla no toca el envio.
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=False) as client:
            for url in urls:
                try:
                    reply = await client.post(url, json=payload)
                    logger.info(
                        "own_form_webhook outcome=sent form=%s status=%s",
                        form_key,
                        reply.status_code,
                    )
                except httpx.HTTPError as exc:
                    logger.warning(
                        "own_form_webhook outcome=failed form=%s error=%s",
                        form_key,
                        type(exc).__name__,
                    )

    async def _own_form_ghl_contact(form_key: str, body: dict[str, object]) -> None:
        # own-forms-ghl-contact-v1: el mismo contrato que la copia a un webhook (D9). Un intento,
        # despues de responder; una falla, un timeout o un 4xx/5xx no tocan el envio ni el
        # checkout. La linea lleva el codigo, la latencia y el id del contacto si vino: nunca el
        # token, el nombre, el correo ni el telefono.
        token = read_ghl_contact_token(settings.own_forms_ghl_contact_token_file)
        if token is None:
            logger.warning(
                "own_form_ghl_contact outcome=skipped form=%s reason=token_unavailable", form_key
            )
            return
        started = time.monotonic()
        try:
            async with httpx.AsyncClient(
                timeout=GHL_CONTACT_TIMEOUT_SECONDS, follow_redirects=False
            ) as client:
                reply = await client.post(
                    GHL_CONTACTS_UPSERT_URL,
                    json=body,
                    headers=ghl_contact_upsert_headers(token),
                )
        except httpx.HTTPError as exc:
            logger.warning(
                "own_form_ghl_contact outcome=failed form=%s error=%s latency_ms=%d",
                form_key,
                type(exc).__name__,
                round((time.monotonic() - started) * 1000),
            )
            return
        latency_ms = round((time.monotonic() - started) * 1000)
        try:
            payload: object = reply.json()
        except ValueError:
            payload = None
        result = ghl_contact_upsert_result(reply.status_code, payload)
        logger.warning(
            "own_form_ghl_contact outcome=%s form=%s status=%s latency_ms=%d contact_id=%s new=%s",
            result.outcome,
            form_key,
            result.status,
            latency_ms,
            result.contact_id or "-",
            "-" if result.new is None else str(result.new).lower(),
        )

    @app.get("/f/{form_key}")
    async def own_form_page(form_key: str) -> Response:
        form, _route, _landing = _own_form_or_404(form_key)
        if form.free_event:
            # P7: la pagina propia no tiene landing que diga el evento; todo envio daria 422.
            raise HTTPException(status_code=404, detail="not_found")
        base = settings.own_forms_public_base_url
        html = render_page_html(form, embed_url=f"{base}/f/{form.key}/embed.js")
        return Response(
            content=html,
            media_type="text/html; charset=utf-8",
            headers={
                "Content-Security-Policy": (
                    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                    "connect-src 'self'; img-src 'self' data:; form-action 'none'; "
                    "frame-ancestors 'none'; base-uri 'none'"
                ),
                "Cache-Control": "no-store",
                "Referrer-Policy": "strict-origin-when-cross-origin",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.get("/f/{form_key}/embed.js")
    async def own_form_embed(form_key: str) -> Response:
        form, route, landing = _own_form_or_404(form_key)
        base = settings.own_forms_public_base_url
        script = render_embed_js(
            form,
            submit_url=f"{base}/f/{form.key}/enviar",
            fallback_checkout=fallback_checkout_url(route.config, landing),
        )
        return Response(
            content=script,
            media_type="application/javascript; charset=utf-8",
            headers={
                "Cache-Control": "public, max-age=300",
                "X-Content-Type-Options": "nosniff",
                "Access-Control-Allow-Origin": "*",
            },
        )

    @app.options("/f/{form_key}/enviar")
    async def own_form_preflight(form_key: str, origin: str = Header(default="")) -> Response:
        form, _route, _landing = _own_form_or_404(form_key)
        headers = _own_form_cors_headers(origin, form)
        return Response(status_code=204 if headers else 403, headers=headers)

    @app.post("/f/{form_key}/enviar")
    async def own_form_submit(
        form_key: str,
        request: Request,
        background_tasks: BackgroundTasks,
        content_type: str = Header(default=""),
        origin: str = Header(default=""),
    ) -> Response:
        form, route, landing = _own_form_or_404(form_key)
        cors = _own_form_cors_headers(origin, form)

        def reply(
            status_code: int,
            body: dict[str, object],
            *,
            outcome: str,
            reason: str = "-",
            **log: object,
        ) -> Response:
            _own_form_log(outcome=outcome, status=status_code, reason=reason, form=form.key, **log)
            return Response(
                content=json.dumps(body),
                status_code=status_code,
                media_type="application/json",
                headers={**cors, "Cache-Control": "no-store"},
            )

        def refused(
            status_code: int,
            code: str,
            *,
            outcome: str,
            reason: str,
            checkout_url: str | None = None,
            message: str | None = None,
            **log: object,
        ) -> Response:
            # A del 30/11: un rechazo no deja a la persona sin checkout. El
            # embed.js la lleva igual a Hotmart (o le pasa el contacto al core);
            # si el bridge ya pudo armar el link, va en ``checkout_url`` para que
            # lo use tal cual. La intencion no se guarda.
            detail: dict[str, object] = {"codigo": code}
            if message is not None:
                detail["mensaje"] = message
            body: dict[str, object] = {"detail": detail}
            if checkout_url is not None:
                body["checkout_url"] = checkout_url
            return reply(status_code, body, outcome=outcome, reason=reason, **log)

        if not cors:
            # D4: solo desde un origen declarado del formulario o la pagina propia.
            return refused(403, "origen", outcome="rejected", reason="origin")
        if content_type.split(";", 1)[0].strip().lower() != "application/json":
            return refused(415, "tipo", outcome="rejected", reason="content_type")
        client_ip = (
            request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            or (request.client.host if request.client else "-")
        )
        if not own_form_ip_limiter.allow(f"{form.key}:{client_ip}"):
            # A: pasarse del limite no crea la intencion, pero no frena la compra.
            return refused(429, "limite", outcome="rejected", reason="ip_limit")
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > OWN_FORM_BODY_LIMIT_BYTES:
                return refused(413, "largo", outcome="rejected", reason="too_large")
            raw.extend(chunk)
        try:
            body = json.loads(bytes(raw))
            submission = OwnFormSubmission.from_json(body)
        except (ValueError, RecursionError):
            return refused(400, "cuerpo_invalido", outcome="rejected", reason="invalid_json")
        if submission.honeypot:
            # Un bot: se le contesta como a un envio bueno y no se guarda nada.
            return reply(
                200,
                {"status": "received", "checkout_url": None, "gracias_url": form.thanks_url},
                outcome="honeypot",
            )
        # La clave del evento y la pagina de gracias. Un registro con evento fijo y todo formulario de
        # precheckout: las del manifiesto, como siempre (lo que mande el navegador no se lee). Un
        # registro con ``evento = "libre"`` (P7): las de la landing, validadas.
        registration_event = form.registration_event
        thanks_url = form.thanks_url
        free_event_log: dict[str, object] = {}
        if form.free_event:
            try:
                target = free_registration_target(form, submission)
            except OwnFormRejection as exc:
                # Sin clave valida no hay a que evento anotar a la persona: no se guarda nada y embed.js
                # muestra el error del formulario (no «listo»). Una linea propia para alertarlo: es un
                # error de la landing, no de la persona.
                logger.warning(
                    "own_form_free_event_rejected form=%s reason=%s",
                    form.key,
                    "evento_faltante" if not submission.event else "evento_invalido",
                )
                return refused(422, exc.code, outcome="rejected", reason=exc.code)
            registration_event, thanks_url = target.event, target.thanks_url
            if target.thanks_rejected is not None:
                # La pagina de gracias de la landing no sirve: el registro entra igual con la del
                # manifiesto. Solo el motivo y el host, nunca la URL (puede traer datos en la query).
                logger.warning(
                    "own_form_free_event_thanks_rejected form=%s evento=%s reason=%s host=%s",
                    form.key,
                    target.event,
                    target.thanks_rejected,
                    target.thanks_host or "-",
                )
            free_event_log = {"evento": registration_event}
        try:
            translation = translate_own_form_submission(
                submission, config=route.config, landing=landing, now=datetime.now(UTC)
            )
        except OwnFormRejection as exc:
            # A: el telefono que no valida se avisa en la pagina (``mensaje``) y
            # la persona sigue igual al checkout, como con GHL.
            return refused(
                422,
                exc.code,
                outcome="rejected",
                reason=exc.code,
                message=exc.user_message,
                phone_region=exc.phone_region or "-",
            )
        buyer = translation.event["data"]["buyer"]  # type: ignore[index]
        if not own_form_phone_limiter.allow(f"{form.key}:{buyer['phone']}"):  # type: ignore[index]
            return refused(
                429,
                "limite",
                outcome="rejected",
                reason="phone_limit",
                checkout_url=translation.checkout_url,
            )
        submission_event = parse_lead_precheckout(translation.event, config=route.config)
        if submission_event is None or not submission_event.phone_valid:
            return refused(
                422,
                "telefono",
                outcome="rejected",
                reason="translation_rejected",
                checkout_url=translation.checkout_url,
                message=OwnFormRejection("telefono").user_message,
            )
        # C del 30/11: la base distingue el envio de un formulario propio (y de
        # cual) del que trae el adaptador de GHL, sin tocar el evento crudo.
        submission_event = dataclass_replace(submission_event, ingress=f"own_form:{form.key}")
        if shared_supabase is None:
            return refused(
                503,
                "no_disponible",
                outcome="error",
                reason="supabase",
                checkout_url=translation.checkout_url,
            )
        admission_kind = own_form_admission(
            form, registration_active=not _own_forms_registration_missing(settings)
        )
        try:
            if admission_kind == OWN_FORM_ADMISSION_REGISTRATION:
                assert registration_event is not None
                admission = await _admit_registration_lead(
                    submission_event, translation.event, route, form, registration_event
                )
            else:
                admission = await _admit_portable_lead(
                    submission_event, translation.event, route
                )
        except SupabaseError:
            return refused(
                503,
                "no_disponible",
                outcome="error",
                reason="persist",
                checkout_url=translation.checkout_url,
            )
        result = _lead_admission_response(submission_event, admission, background_tasks)
        if form.webhooks:
            background_tasks.add_task(
                _own_form_webhooks,
                form.webhooks,
                webhook_copy(translation.event, form_key=form.key),
                form.key,
            )
        if settings.own_forms_ghl_contact_upsert_enabled and form.ghl_contact is not None:
            background_tasks.add_task(
                _own_form_ghl_contact,
                form.key,
                ghl_contact_upsert_body(translation.event, contact=form.ghl_contact),
            )
        return reply(
            200,
            {
                "status": result["status"],
                "checkout_url": translation.checkout_url,
                "gracias_url": thanks_url,
            },
            outcome=str(result["status"]),
            delivery_id=submission_event.external_submission_id,
            landing=f"{landing.site}/{landing.landing_id}",
            offer=landing.offer_code,
            phone_region=translation.phone_region,
            has_utm=str(translation.has_utm).lower(),
            has_fbclid=str(translation.has_fbclid).lower(),
            **free_event_log,
        )

    @app.post("/webhooks/precheckout", status_code=status.HTTP_202_ACCEPTED)
    async def receive_precheckout_webhook(
        request: Request,
        response: Response,
        x_precheckout_token: str = Header(default=""),
    ) -> dict[str, object]:
        if not settings.precheckout_form_enabled:
            raise HTTPException(status_code=503, detail="precheckout_not_enabled")
        if settings.precheckout_form_token is None:
            raise HTTPException(status_code=503, detail="precheckout_not_configured")
        if not hmac.compare_digest(
            x_precheckout_token.encode("utf-8"),
            settings.precheckout_form_token.encode("utf-8"),
        ):
            raise HTTPException(status_code=401, detail="invalid_token")

        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > PRECHECKOUT_WEBHOOK_BODY_LIMIT_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail="precheckout_webhook_body_too_large",
                )
            body.extend(chunk)
        try:
            payload = json.loads(bytes(body))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=400, detail="invalid_json") from exc

        submission = parse_emulated_precheckout_submission(
            payload,
            scope=PrecheckoutScope(
                tenant_ref=settings.precheckout_tenant_ref,
                funnel_ref=settings.precheckout_funnel_ref,
                landing_ref=settings.precheckout_landing_ref,
                product_ref=settings.precheckout_product_ref,
                offer_ref=settings.precheckout_offer_ref,
                consent_copy_version=settings.precheckout_consent_copy_version,
            ),
        )
        if submission is None:
            raise HTTPException(status_code=400, detail="invalid_precheckout_payload")
        if (
            not settings.precheckout_test_mode_enabled
            or settings.precheckout_test_phone_e164 is None
        ):
            raise HTTPException(status_code=503, detail="precheckout_test_mode_required")
        allowed_jid_match = re.fullmatch(
            r"([1-9][0-9]{7,14})@s\.whatsapp\.net",
            settings.allowed_jid or "",
        )
        allowed_jid_phone_e164 = (
            f"+{allowed_jid_match.group(1)}" if allowed_jid_match is not None else None
        )
        if (
            allowed_jid_phone_e164 is None
            or settings.precheckout_test_phone_e164 != allowed_jid_phone_e164
            or f"+{submission.normalized_phone}" != allowed_jid_phone_e164
        ):
            raise HTTPException(
                status_code=403,
                detail="precheckout_test_phone_not_allowed",
            )
        age_seconds = (datetime.now(UTC) - submission.submitted_at).total_seconds()
        if age_seconds < -60 or age_seconds > settings.precheckout_max_age_seconds:
            raise HTTPException(status_code=401, detail="stale_precheckout_submission")
        if shared_supabase is None:
            raise HTTPException(status_code=503, detail="supabase_not_configured")
        assert isinstance(payload, dict)
        try:
            admission = await shared_supabase.admit_precheckout_form_submission(
                external_submission_id=submission.external_submission_id,
                raw_payload=payload,
                canonical_payload=submission.as_canonical_payload(),
            )
        except SupabaseError as exc:
            raise HTTPException(
                status_code=503, detail="precheckout_persist_unavailable"
            ) from exc

        if admission.outcome == "semantic_conflict":
            response.status_code = status.HTTP_200_OK
            return {
                "status": "conflict",
                "submission_id": submission.external_submission_id,
                "purchase_intent_id": admission.purchase_intent_id,
                "activation_authorized": False,
                "test_only": True,
                "generalizable": False,
            }
        if admission.outcome == "duplicate":
            response.status_code = status.HTTP_200_OK
            return {
                "status": "duplicate",
                "submission_id": submission.external_submission_id,
                "purchase_intent_id": admission.purchase_intent_id,
                "activation_authorized": False,
                "test_only": True,
                "generalizable": False,
            }
        return {
            "status": "received",
            "submission_id": submission.external_submission_id,
            "purchase_intent_id": admission.purchase_intent_id,
            "activation_authorized": False,
            "test_only": True,
            "generalizable": False,
        }

    async def _greeting_kwargs(full_name: object) -> dict[str, str]:
        """The ``greeting_name`` for a first template, only with the flag on.

        With the flag off it returns nothing, so the sender keeps sending the
        full name exactly as before.
        """
        if (
            not settings.lead_first_name_greeting_enabled
            or not isinstance(full_name, str)
            or not full_name.strip()
        ):
            return {}
        greeting = await resolve_greeting_name(full_name, store=shared_supabase)
        logger.info("first_touch_greeting source=%s", greeting.source)
        return {"greeting_name": greeting.name}

    async def _execute_johanna_abandonment_delivery(
        *,
        command_key: str,
        purchase_intent_id: str,
        hotmart_webhook_event_id: str | None,
    ) -> tuple[int, dict[str, object]]:
        canonical_phone = allowed_phone_from_jid(settings.allowed_jid)
        expected_scope_version = 2 if hotmart_webhook_event_id is not None else 1
        expected_generation = 1 if hotmart_webhook_event_id is not None else 0
        if (
            shared_supabase is None
            or settings.chatwoot_account_id != 1
            or settings.chatwoot_inbox_id != 9
            or settings.pilot_scope_key != "johanna-abandonment-template-e2e"
            or settings.pilot_scope_version != expected_scope_version
            or (
                hotmart_webhook_event_id is None
                and (johanna_abandonment_sender is None or canonical_phone is None)
            )
            or (
                hotmart_webhook_event_id is not None
                and johanna_abandonment_sender is None
                and not isinstance(control_client, ChatwootClient)
            )
        ):
            raise HTTPException(
                status_code=503,
                detail="johanna_abandonment_one_shot_not_configured",
            )
        begin_args: dict[str, object] = {
            "command_key": command_key,
            "purchase_intent_id": purchase_intent_id,
            "chatwoot_account_id": settings.chatwoot_account_id,
            "chatwoot_inbox_id": settings.chatwoot_inbox_id,
            "scope_key": settings.pilot_scope_key,
            "scope_version": settings.pilot_scope_version,
            "expected_generation": expected_generation,
        }
        try:
            if hotmart_webhook_event_id is None:
                assert canonical_phone is not None
                started = await shared_supabase.begin_johanna_abandonment_one_shot(
                    allowed_external_user_id=canonical_phone,
                    **begin_args,  # type: ignore[arg-type]
                )
            else:
                started = (
                    await shared_supabase.begin_johanna_abandonment_hotmart_auto(
                        hotmart_webhook_event_id=hotmart_webhook_event_id,
                        **begin_args,  # type: ignore[arg-type]
                    )
                )
        except SupabaseError as exc:
            raise HTTPException(
                status_code=409,
                detail="johanna_abandonment_one_shot_not_authorized",
            ) from exc

        expected_metadata = (
            JOHANNA_ABANDONMENT_TEMPLATE_NAME,
            "es_EC",
            "MARKETING",
            JOHANNA_ABANDONMENT_COPY_VERSION,
        )
        actual_metadata = (
            started.template_name,
            started.template_language,
            started.template_category,
            started.copy_version,
        )
        target_phone_is_canonical = (
            isinstance(started.target_phone, str)
            and re.fullmatch(r"[1-9][0-9]{7,14}", started.target_phone) is not None
        )
        if (
            actual_metadata != expected_metadata
            or not target_phone_is_canonical
            or (
                hotmart_webhook_event_id is None
                and started.target_phone != canonical_phone
            )
        ):
            raise HTTPException(
                status_code=409,
                detail="johanna_abandonment_one_shot_metadata_mismatch",
            )
        if started.outcome == "budget_consumed":
            return 200, {
                "status": "ignored",
                "reason": "contact_budget_consumed",
                "message_count": 1,
                "followups_allowed": 0,
                "test_only": True,
                "generalizable": False,
            }
        if started.outcome == "replay":
            if started.command_status == "accepted_by_chatwoot":
                return 200, {
                    "status": "accepted_by_chatwoot",
                    "command_id": started.command_id,
                    "message_count": 1,
                    "followups_allowed": 0,
                    "test_only": True,
                    "generalizable": False,
                }
            raise HTTPException(
                status_code=409,
                detail="johanna_abandonment_one_shot_reconciliation_required",
            )

        delivery_sender = johanna_abandonment_sender
        if hotmart_webhook_event_id is not None and message_sender is None:
            if not isinstance(control_client, ChatwootClient) or waba_template is None:
                raise HTTPException(
                    status_code=503,
                    detail="johanna_abandonment_one_shot_not_configured",
                )
            delivery_sender = ChatwootMessageSender(
                chatwoot=initiated_control_client,
                inbox_id=9,
                allowed_jid=f"{started.target_phone}@s.whatsapp.net",
                template=waba_template,
            )
        if delivery_sender is None:
            raise HTTPException(
                status_code=503,
                detail="johanna_abandonment_one_shot_not_configured",
            )
        result = await delivery_sender.send_first_touch(
            phone=started.target_phone,
            buyer_name=started.buyer_name,
            buyer_email=started.buyer_email,
            product_name=started.product_name,
            content="Recuperación supervisada de carrito de Libre de Ansiedad.",
            delivery_id=started.command_id,
            **await _greeting_kwargs(started.buyer_name),
        )
        if (
            result.status == "sent"
            and result.conversation_id is not None
            and result.message_id is not None
        ):
            try:
                await shared_supabase.finish_johanna_abandonment_one_shot(
                    command_id=started.command_id,
                    outcome="accepted_by_chatwoot",
                    chatwoot_conversation_id=result.conversation_id,
                    chatwoot_message_id=result.message_id,
                    failure_code=None,
                )
            except SupabaseError as exc:
                raise HTTPException(
                    status_code=503,
                    detail="johanna_abandonment_one_shot_finalization_unknown",
                ) from exc
            return 202, {
                "status": "accepted_by_chatwoot",
                "command_id": started.command_id,
                "message_count": 1,
                "followups_allowed": 0,
                "test_only": True,
                "generalizable": False,
            }

        stable_failure = (
            result.reason
            if result.reason
            in {
                "chatwoot_http_error",
                "chatwoot_protocol_error",
                "invalid_phone",
                "target_not_allowed",
                "template_parameters_missing",
            }
            else "sender_failed"
        )
        try:
            await shared_supabase.finish_johanna_abandonment_one_shot(
                command_id=started.command_id,
                outcome="delivery_unknown",
                chatwoot_conversation_id=None,
                chatwoot_message_id=None,
                failure_code=stable_failure,
            )
        except SupabaseError as exc:
            raise HTTPException(
                status_code=503,
                detail="johanna_abandonment_one_shot_finalization_unknown",
            ) from exc
        raise HTTPException(
            status_code=502,
            detail="johanna_abandonment_one_shot_failed",
        )

    @app.post(
        "/internal/johanna/abandonment-one-shot",
        status_code=status.HTTP_202_ACCEPTED,
    )
    async def send_johanna_abandonment_one_shot(
        request: Request,
        response: Response,
        x_johanna_one_shot_token: str = Header(default=""),
    ) -> dict[str, object]:
        if not settings.johanna_abandonment_one_shot_enabled:
            raise HTTPException(
                status_code=503,
                detail="johanna_abandonment_one_shot_not_enabled",
            )
        if settings.johanna_abandonment_one_shot_token is None:
            raise HTTPException(
                status_code=503,
                detail="johanna_abandonment_one_shot_not_configured",
            )
        if not hmac.compare_digest(
            x_johanna_one_shot_token.encode(),
            settings.johanna_abandonment_one_shot_token.encode(),
        ):
            raise HTTPException(
                status_code=401,
                detail="invalid_johanna_abandonment_one_shot_token",
            )

        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > JOHANNA_ABANDONMENT_BODY_LIMIT_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="johanna_abandonment_one_shot_body_too_large",
                )
            raw.extend(chunk)
        try:
            payload = json.loads(bytes(raw))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise HTTPException(
                status_code=400,
                detail="invalid_johanna_abandonment_one_shot_payload",
            ) from exc
        if not isinstance(payload, dict) or set(payload) != {
            "command_key",
            "purchase_intent_id",
        }:
            raise HTTPException(
                status_code=400,
                detail="invalid_johanna_abandonment_one_shot_payload",
            )
        command_key = payload.get("command_key")
        purchase_intent_id = payload.get("purchase_intent_id")
        if (
            not isinstance(command_key, str)
            or re.fullmatch(r"[a-z0-9:_-]{1,200}", command_key) is None
            or not isinstance(purchase_intent_id, str)
        ):
            raise HTTPException(
                status_code=400,
                detail="invalid_johanna_abandonment_one_shot_payload",
            )
        try:
            uuid.UUID(purchase_intent_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail="invalid_johanna_abandonment_one_shot_payload",
            ) from exc

        result_status, result_body = await _execute_johanna_abandonment_delivery(
            command_key=command_key,
            purchase_intent_id=purchase_intent_id,
            hotmart_webhook_event_id=None,
        )
        response.status_code = result_status
        return result_body

    @app.post(
        "/internal/precheckout/test-first-touch",
        status_code=status.HTTP_202_ACCEPTED,
    )
    async def send_precheckout_test_first_touch(
        request: Request,
        response: Response,
        x_precheckout_first_touch_token: str = Header(default=""),
    ) -> dict[str, object]:
        if not settings.precheckout_first_touch_enabled:
            raise HTTPException(
                status_code=503, detail="precheckout_first_touch_not_enabled"
            )
        if settings.precheckout_first_touch_token is None:
            raise HTTPException(
                status_code=503, detail="precheckout_first_touch_not_configured"
            )
        if not hmac.compare_digest(
            x_precheckout_first_touch_token.encode(),
            settings.precheckout_first_touch_token.encode(),
        ):
            raise HTTPException(status_code=401, detail="invalid_token")
        body = await request.body()
        if len(body) > 4096:
            raise HTTPException(status_code=413, detail="first_touch_body_too_large")
        try:
            payload = json.loads(body)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=400, detail="invalid_json") from exc
        if not isinstance(payload, dict) or set(payload) != {
            "command_key",
            "purchase_intent_id",
        }:
            raise HTTPException(status_code=400, detail="invalid_first_touch_request")
        command_key = payload.get("command_key")
        purchase_intent_id = payload.get("purchase_intent_id")
        if (
            not isinstance(command_key, str)
            or re.fullmatch(r"[A-Za-z0-9._:-]{1,120}", command_key) is None
            or not isinstance(purchase_intent_id, str)
        ):
            raise HTTPException(status_code=400, detail="invalid_first_touch_request")
        try:
            if str(uuid.UUID(purchase_intent_id)) != purchase_intent_id:
                raise ValueError
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail="invalid_first_touch_request"
            ) from exc
        allowed_phone = allowed_phone_from_jid(settings.allowed_jid)
        if allowed_phone is None or shared_supabase is None or first_touch_sender is None:
            raise HTTPException(
                status_code=503, detail="precheckout_first_touch_not_configured"
            )
        try:
            started = await shared_supabase.begin_precheckout_test_first_touch(
                command_key=command_key,
                purchase_intent_id=purchase_intent_id,
                allowed_external_user_id=allowed_phone,
                chatwoot_account_id=settings.chatwoot_account_id,  # type: ignore[arg-type]
                chatwoot_inbox_id=settings.chatwoot_inbox_id,  # type: ignore[arg-type]
            )
        except SupabaseError as exc:
            raise HTTPException(
                status_code=409, detail="precheckout_first_touch_not_eligible"
            ) from exc
        if started.outcome == "replay":
            if started.command_status == "accepted_by_chatwoot":
                response.status_code = status.HTTP_200_OK
                return {
                    "status": "accepted_by_chatwoot",
                    "command_id": started.command_id,
                    "message_count": 1,
                    "followups_allowed": 0,
                    "test_only": True,
                    "generalizable": False,
                }
            raise HTTPException(
                status_code=409,
                detail="precheckout_first_touch_reconciliation_required",
            )
        metadata_valid = (
            started.command_status == "request_started"
            and started.target_phone == allowed_phone
            and started.template_name == PRECHECKOUT_FIRST_TOUCH_TEMPLATE_NAME
            and started.template_language == "es_AR"
            and started.template_category == "MARKETING"
            and started.copy_version == PRECHECKOUT_FIRST_TOUCH_COPY_VERSION
        )
        if not metadata_valid:
            await shared_supabase.finish_precheckout_test_first_touch(
                command_id=started.command_id,
                outcome="failed",
                chatwoot_conversation_id=None,
                chatwoot_message_id=None,
                failure_code="configuration_mismatch",
            )
            raise HTTPException(
                status_code=503, detail="precheckout_first_touch_not_configured"
            )
        buyer_name = started.buyer_name.strip()
        greeting_kwargs = await _greeting_kwargs(buyer_name)
        greeting_name = greeting_kwargs.get("greeting_name", buyer_name)
        content = (
            f"¡Hola, {greeting_name}! Te habla el equipo de Johanna. "
            "Vimos que completaste el formulario de Libre de Ansiedad. "
            "¿Te parece si avanzamos por acá?"
        )
        result = await first_touch_sender.send_first_touch_to_conversation(
            conversation_id=started.chatwoot_conversation_id,
            phone=started.target_phone,
            buyer_name=buyer_name,
            content=content,
            delivery_id=started.command_id,
            **greeting_kwargs,
        )
        if (
            result.status == "sent"
            and result.conversation_id is not None
            and result.message_id is not None
        ):
            try:
                await shared_supabase.finish_precheckout_test_first_touch(
                    command_id=started.command_id,
                    outcome="accepted_by_chatwoot",
                    chatwoot_conversation_id=result.conversation_id,
                    chatwoot_message_id=result.message_id,
                    failure_code=None,
                )
            except SupabaseError as exc:
                raise HTTPException(
                    status_code=503,
                    detail="precheckout_first_touch_reconciliation_required",
                ) from exc
            return {
                "status": "accepted_by_chatwoot",
                "command_id": started.command_id,
                "message_count": 1,
                "followups_allowed": 0,
                "test_only": True,
                "generalizable": False,
            }
        failure_code = (result.reason or "sender_failed")[:120]
        terminal_outcome = "failed" if result.status == "blocked" else "delivery_unknown"
        await shared_supabase.finish_precheckout_test_first_touch(
            command_id=started.command_id,
            outcome=terminal_outcome,
            chatwoot_conversation_id=None,
            chatwoot_message_id=None,
            failure_code=failure_code,
        )
        raise HTTPException(status_code=502, detail="precheckout_first_touch_failed")

    async def _execute_johanna_payment_failure_delivery(
        *,
        payment_failure_case_id: str,
        retry_invalid_contact: bool = False,
    ) -> tuple[int, dict[str, object]]:
        if (
            shared_supabase is None
            or settings.chatwoot_account_id != 1
            or settings.chatwoot_inbox_id != 9
        ):
            raise HTTPException(
                status_code=503,
                detail="johanna_payment_failure_outbound_not_configured",
            )
        try:
            command_key = (
                "johanna-payment-failure-auto:"
                f"{payment_failure_case_id}"
            )
            if retry_invalid_contact:
                started = (
                    await shared_supabase.prepare_johanna_payment_failure_invalid_contact_retry(
                        command_key=command_key,
                        payment_failure_case_id=payment_failure_case_id,
                        chatwoot_account_id=settings.chatwoot_account_id,
                        chatwoot_inbox_id=settings.chatwoot_inbox_id,
                    )
                )
            else:
                started = (
                    await shared_supabase.begin_johanna_payment_failure_hotmart_auto(
                        command_key=command_key,
                        payment_failure_case_id=payment_failure_case_id,
                        chatwoot_account_id=settings.chatwoot_account_id,
                        chatwoot_inbox_id=settings.chatwoot_inbox_id,
                    )
                )
        except SupabaseError as exc:
            raise HTTPException(
                status_code=409,
                detail="johanna_payment_failure_outbound_not_authorized",
            ) from exc

        if (
            started.template_name,
            started.template_language,
            started.template_category,
            started.copy_version,
        ) != (
            JOHANNA_PAYMENT_FAILURE_TEMPLATE_NAME,
            "es_EC",
            "MARKETING",
            JOHANNA_PAYMENT_FAILURE_COPY_VERSION,
        ):
            raise HTTPException(
                status_code=409,
                detail="johanna_payment_failure_outbound_metadata_mismatch",
            )
        if started.outcome == "budget_consumed":
            return 200, {
                "status": "ignored",
                "reason": "contact_budget_consumed",
                "message_count": 1,
                "followups_allowed": 0,
            }
        if started.outcome == "not_retryable":
            return 200, {
                "status": "delivery_unknown",
                "command_id": started.command_id,
                "message_count": 1,
                "followups_allowed": 0,
            }
        if started.outcome == "replay":
            if started.command_status == "accepted_by_chatwoot":
                return 200, {
                    "status": "accepted_by_chatwoot",
                    "command_id": started.command_id,
                    "message_count": 1,
                    "followups_allowed": 0,
                }
            if started.command_status == "delivery_unknown":
                return 200, {
                    "status": "delivery_unknown",
                    "command_id": started.command_id,
                    "message_count": 1,
                    "followups_allowed": 0,
                }
            raise HTTPException(
                status_code=409,
                detail="johanna_payment_failure_reconciliation_required",
            )

        payment_sender = message_sender
        if payment_sender is None:
            if not isinstance(control_client, ChatwootClient):
                raise HTTPException(
                    status_code=503,
                    detail="johanna_payment_failure_sender_not_configured",
                )
            payment_sender = ChatwootMessageSender(
                chatwoot=initiated_control_client,
                inbox_id=9,
                allowed_jid=f"{started.target_phone}@s.whatsapp.net",
                template=WhatsAppTemplateConfig(
                    first_touch_name=JOHANNA_PAYMENT_FAILURE_TEMPLATE_NAME,
                    followup_name=None,
                    language="es_EC",
                    category="MARKETING",
                    first_touch_parameter="buyer_name_and_product",
                ),
            )
        result = await payment_sender.send_first_touch(
            phone=started.target_phone,
            buyer_name=started.buyer_name,
            buyer_email=started.buyer_email,
            product_name=started.product_name,
            **await _greeting_kwargs(started.buyer_name),
            content="Recuperación de compra rechazada por falta de fondos.",
            delivery_id=started.command_id,
            require_existing_contact=retry_invalid_contact,
        )
        accepted = (
            result.status == "sent"
            and result.conversation_id is not None
            and result.message_id is not None
        )
        try:
            await shared_supabase.finish_johanna_abandonment_one_shot(
                command_id=started.command_id,
                outcome=(
                    "accepted_by_chatwoot" if accepted else "delivery_unknown"
                ),
                chatwoot_conversation_id=(
                    result.conversation_id if accepted else None
                ),
                chatwoot_message_id=result.message_id if accepted else None,
                failure_code=None if accepted else (result.reason or "sender_failed"),
            )
        except SupabaseError as exc:
            raise HTTPException(
                status_code=503,
                detail="johanna_payment_failure_finalization_unknown",
            ) from exc
        if not accepted:
            raise HTTPException(
                status_code=502,
                detail="johanna_payment_failure_outbound_failed",
            )
        return 202, {
            "status": "accepted_by_chatwoot",
            "command_id": started.command_id,
            "message_count": 1,
            "followups_allowed": 0,
        }

    @app.post("/webhooks/hotmart", status_code=status.HTTP_202_ACCEPTED)
    async def receive_hotmart_webhook(
        request: Request,
        response: Response,
        x_hotmart_hottok: str = Header(default=""),
    ) -> dict[str, object]:
        if settings.hotmart_hottok is None:
            raise HTTPException(
                status_code=503, detail="hotmart_not_configured"
            )
        if not verify_hotmart_token(
            received_token=x_hotmart_hottok,
            expected_token=settings.hotmart_hottok,
            secondary_token=settings.hotmart_secondary_hottok,
        ):
            raise HTTPException(status_code=401, detail="invalid_token")

        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > HOTMART_WEBHOOK_BODY_LIMIT_BYTES:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail="hotmart_webhook_body_too_large",
                )
            body.extend(chunk)
        raw_body = bytes(body)

        try:
            payload = json.loads(raw_body)
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=400, detail="invalid_json"
            ) from exc

        decision = classify_hotmart_event(
            payload,
            payment_slip_events=(
                settings.portable_hotmart_payment_failure_enabled
                or settings.portable_hotmart_payment_slip_enabled
            ),
        )
        if not decision.accepted:
            # Un tipo que el bridge no soporta (o sin id, o de otra version)
            # salia con 200 y sin rastro (E-084). El id y el tipo pasan solo si
            # tienen la forma de Hotmart: nunca texto libre del payload.
            logger.info(
                "hotmart_event_ignored event_id=%s event_type=%s reason=%s",
                *hotmart_log_fields(decision.event_id, decision.event_type),
                decision.reason,
            )
            response.status_code = status.HTTP_200_OK
            return {
                "status": "ignored",
                "reason": decision.reason,
            }

        if (
            settings.portable_hotmart_purchase_stop_enabled
            or settings.portable_hotmart_recovery_enabled
            or settings.portable_hotmart_payment_failure_enabled
            or settings.portable_hotmart_payment_slip_enabled
        ) and (
            decision.event_type != EVENT_PURCHASE_APPROVED
            and not (
                settings.portable_hotmart_recovery_enabled
                and decision.event_type == EVENT_CART_ABANDONMENT
            )
            and not (
                settings.portable_hotmart_payment_failure_enabled
                and (
                    decision.event_type == EVENT_PURCHASE_CANCELED
                    or decision.event_type in PAYMENT_SLIP_EVENT_TYPES
                )
            )
            and not (
                settings.portable_hotmart_payment_slip_enabled
                and decision.event_type == EVENT_PURCHASE_BILLET_PRINTED
            )
            and not _hotmart_capture_applies(settings, decision.event_type)
        ):
            # Antes salia con 200 y sin rastro (E-052): el tipo y el id del
            # evento, sin datos personales.
            logger.info(
                "hotmart_event_filtered event_id=%s event_type=%s "
                "reason=portable_purchase_stop_event_ignored",
                decision.event_id,
                decision.event_type,
            )
            response.status_code = status.HTTP_200_OK
            return {
                "status": "ignored",
                "reason": "portable_purchase_stop_event_ignored",
            }

        event_id = decision.event_id
        assert event_id is not None  # classify guarantees this when accepted
        event_type = decision.event_type
        assert event_type is not None

        event_obj = payload if isinstance(payload, dict) else {}
        freshness = hotmart_event_freshness(
            creation_date=event_obj.get("creation_date"),
            max_age_seconds=settings.hotmart_max_age_seconds,
        )
        if freshness is None:
            raise HTTPException(
                status_code=400, detail="invalid_creation_date"
            )
        if freshness.is_stale:
            # E-283: antes era 401, sin rastro, y Hotmart lo contaba como falla
            # del webhook (sumadas, lo desactiva). El hottok ya es valido: es un
            # descarte deliberado, con el id, el tipo y la edad en el log.
            logger.warning(
                "hotmart_event_stale event_id=%s event_type=%s age_seconds=%s",
                *hotmart_log_fields(event_id, event_type),
                freshness.age_seconds,
            )
            response.status_code = status.HTTP_200_OK
            return {
                "status": "ignored",
                "event_id": event_id,
                "reason": "stale_webhook",
            }
        if freshness.is_late:
            # E-283: el reintento de Hotmart (13, 15 y 30 min despues) o una
            # caida del bridge. Sigue el camino de siempre: la admision es
            # unica por id, asi que un replay sale duplicate.
            logger.info(
                "hotmart_event_late event_id=%s event_type=%s age_seconds=%s",
                *hotmart_log_fields(event_id, event_type),
                freshness.age_seconds,
            )

        if shared_supabase is None:
            raise HTTPException(
                status_code=503, detail="supabase_not_configured"
            )
        # El producto del evento, por producto y oferta (paso 2c-2). Con un solo
        # producto es siempre el principal y todo sigue como antes.
        hotmart_route = commercial_ally_routes.for_hotmart(payload)
        if isinstance(hotmart_route, HotmartUnrouted):
            # Un evento que no es de ningun producto de la instancia. Antes salia
            # con 200 y sin rastro; ahora deja la linea (sin datos personales).
            logger.info(
                "hotmart_event_unrouted event_id=%s event_type=%s product_id=%s "
                "offer=%s reason=%s",
                event_id,
                event_type,
                hotmart_route.product_id,
                hotmart_route.offer_code or "-",
                hotmart_route.reason,
            )
            if unknown_offer_recorder is not None:
                # E-565 (punto 1, sin_ruta): ademas de la linea, la fila.
                await unknown_offer_recorder.record(
                    unknown_offers_module.from_unrouted(
                        hotmart_route, event_id=event_id, event_type=event_type
                    )
                )
            response.status_code = status.HTTP_200_OK
            return {"status": "ignored", "reason": "hotmart_event_unrouted"}
        event_config = hotmart_route.config
        if _hotmart_capture_applies(settings, event_type):
            # El modo «solo guardar» (E-057): la admision portable de su tipo y
            # el evento queda ignored / listen_only_capture en la misma
            # transaccion (admit_portable_hotmart_listen_only_capture_v1). No
            # se planifica nada, ni ahora ni el dia que se prenda el flujo.
            if event_type == EVENT_CART_ABANDONMENT:
                captured_cart = parse_hotmart_payload(payload, config=event_config)
                capture_email = (
                    captured_cart.buyer_email if captured_cart is not None else None
                )
                capture_phone = (
                    captured_cart.buyer_phone if captured_cart is not None else None
                )
                capture_invalid = (
                    "invalid_cart_abandonment_payload"
                    if captured_cart is None
                    else None
                )
            else:
                captured_failure = parse_hotmart_payment_failure_payload(
                    payload, config=event_config
                )
                capture_email = (
                    captured_failure.buyer_email
                    if captured_failure is not None
                    else None
                )
                capture_phone = (
                    captured_failure.buyer_phone
                    if captured_failure is not None
                    else None
                )
                capture_invalid = (
                    "invalid_payment_failure_payload"
                    if captured_failure is None
                    else None
                )
            if capture_invalid is not None:
                logger.info(
                    "hotmart_listen_only_capture_skipped event_id=%s "
                    "event_type=%s reason=%s",
                    event_id,
                    event_type,
                    capture_invalid,
                )
                if (
                    unknown_offer_recorder is not None
                    and event_type == EVENT_CART_ABANDONMENT
                ):
                    # E-565 (punto 2, parser_descarta): el carrito de otro
                    # producto u oferta deja la fila; uno roto, no.
                    await unknown_offer_recorder.record(
                        unknown_offers_module.from_parser_rejection(
                            payload,
                            config=event_config,
                            event_id=event_id,
                            event_type=event_type,
                        )
                    )
                response.status_code = status.HTTP_200_OK
                return {"status": "ignored", "reason": capture_invalid}
            try:
                capture = (
                    await shared_supabase.admit_portable_hotmart_listen_only_capture(
                        config=event_config,
                        external_event_id=event_id,
                        payload=payload,
                        normalized_email=capture_email,
                        normalized_phone=capture_phone,
                    )
                )
            except SupabasePermanentError as exc:
                reason = exc.reason or "rejected_by_contract"
                logger.info(
                    "hotmart_event_rejected event_id=%s reason=%s",
                    event_id,
                    reason,
                )
                response.status_code = status.HTTP_200_OK
                return {"status": "ignored", "event_id": event_id, "reason": reason}
            except SupabaseError as exc:
                # Ni el evento ni la marca quedaron escritos (una sola
                # transaccion): Hotmart reintenta.
                raise HTTPException(
                    status_code=503, detail="listen_only_capture_unavailable"
                ) from exc
            logger.info(
                "hotmart_listen_only_captured event_id=%s event_type=%s outcome=%s",
                event_id,
                event_type,
                capture.outcome,
            )
            if capture.outcome == "inserted":
                return {"status": "captured", "event_id": event_id}
            if capture.outcome == "semantic_conflict":
                if event_type == EVENT_PURCHASE_CANCELED:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="payment_failure_semantic_conflict",
                    )
                response.status_code = status.HTTP_200_OK
                return {
                    "status": "conflict",
                    "event_id": event_id,
                    "reason": "cart_abandonment_semantic_conflict",
                }
            response.status_code = status.HTTP_200_OK
            return {"status": "duplicate", "event_id": event_id}
        parsed_slip = (
            parse_hotmart_payment_slip_payload(payload, config=event_config)
            if settings.portable_hotmart_payment_slip_enabled
            and event_type == EVENT_PURCHASE_BILLET_PRINTED
            else None
        )
        if parsed_slip is not None:
            # La ficha de C1: se guarda, se admite la identidad y se cruza con
            # la intencion (admit_portable_hotmart_payment_slip_v2). Toda ficha
            # del binding, sea del medio que sea: el filtro por medio y pais va
            # en el worker. Una ficha que este parser no lee (sin email ni
            # telefono, otra transaccion) sigue por la v1 de abajo: se guarda
            # tal cual, como hasta la 1.10, y nadie le escribe.
            try:
                slip = await shared_supabase.admit_portable_hotmart_payment_slip_v2(
                    config=event_config,
                    external_event_id=event_id,
                    payload=payload,
                    normalized_email=parsed_slip.buyer_email,
                    normalized_phone=parsed_slip.buyer_phone,
                )
            except SupabasePermanentError as exc:
                logger.warning(
                    "hotmart_payment_slip_rejected event_type=%s reason=%s",
                    event_type,
                    exc.reason,
                )
                response.status_code = status.HTTP_200_OK
                return {"status": "ignored", "reason": "invalid_payment_slip_payload"}
            except SupabaseError as exc:
                raise HTTPException(
                    status_code=503, detail="payment_slip_admission_failed"
                ) from exc
            logger.info(
                "hotmart_payment_slip_admitted event_type=%s outcome=%s admission=v2",
                event_type,
                slip.outcome,
            )
            if slip.outcome == "inserted":
                return {"status": "received", "event_id": event_id}
            # Otra oferta, un replay, un replay distinto o una ficha que la v1
            # guardo antes: nada que reintentar. Un 4xx lo contaria Hotmart
            # como falla del webhook entero.
            response.status_code = status.HTTP_200_OK
            if slip.outcome == "ignored_binding_mismatch":
                return {"status": "ignored", "reason": "payment_slip_binding_mismatch"}
            return {"status": slip.outcome, "event_id": event_id}
        if event_type in PAYMENT_SLIP_EVENT_TYPES:
            # La ficha se guarda tal cual llego y no dispara nada (1.6.0). Solo
            # llega aca con el pago fallido portable: sin el, la clasificacion
            # la deja como antes, unsupported_event_type.
            try:
                slip = await shared_supabase.admit_portable_hotmart_payment_slip_event(
                    config=event_config,
                    external_event_id=event_id,
                    payload=payload,
                )
            except SupabasePermanentError as exc:
                logger.warning(
                    "hotmart_payment_slip_rejected event_type=%s reason=%s",
                    event_type,
                    exc.reason,
                )
                response.status_code = status.HTTP_200_OK
                return {"status": "ignored", "reason": "invalid_payment_slip_payload"}
            except SupabaseError as exc:
                raise HTTPException(
                    status_code=503, detail="payment_slip_admission_failed"
                ) from exc
            logger.info(
                "hotmart_payment_slip_admitted event_type=%s outcome=%s",
                event_type,
                slip.outcome,
            )
            if slip.outcome == "inserted":
                return {"status": "received", "event_id": event_id}
            # Otra oferta, un replay o un replay distinto: nada que reintentar.
            # Un 4xx lo contaria Hotmart como falla del webhook entero.
            response.status_code = status.HTTP_200_OK
            if slip.outcome == "ignored_binding_mismatch":
                return {"status": "ignored", "reason": "payment_slip_binding_mismatch"}
            return {"status": slip.outcome, "event_id": event_id}
        try:
            if event_type == EVENT_PURCHASE_CANCELED:
                if not (
                    settings.johanna_payment_failure_hotmart_enabled
                    or settings.portable_hotmart_payment_failure_enabled
                ):
                    response.status_code = status.HTTP_200_OK
                    return {
                        "status": "ignored",
                        "reason": "payment_failure_disabled",
                    }
                parsed_failure = parse_hotmart_payment_failure_payload(
                    payload,
                    config=event_config,
                )
                if parsed_failure is None:
                    # Igual que el carrito y la compra: un evento que este runtime no
                    # procesa (otro producto, una oferta fuera del binding) no entra
                    # reenviandolo. Un 4xx lo cuenta Hotmart como falla del webhook y,
                    # sumadas, lo desactiva; el descarte explicito deja el motivo.
                    response.status_code = status.HTTP_200_OK
                    return {
                        "status": "ignored",
                        "reason": "invalid_payment_failure_payload",
                    }
                if settings.portable_hotmart_payment_failure_enabled:
                    portable_failure_admission = (
                        await shared_supabase.admit_portable_hotmart_payment_failure(
                            config=event_config,
                            external_event_id=event_id,
                            payload=payload,
                            normalized_email=parsed_failure.buyer_email,
                            normalized_phone=parsed_failure.buyer_phone,
                        )
                    )
                    if portable_failure_admission.outcome == "semantic_conflict":
                        raise HTTPException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail="payment_failure_semantic_conflict",
                        )
                    if portable_failure_admission.outcome == "duplicate":
                        response.status_code = status.HTTP_200_OK
                        return {"status": "duplicate", "event_id": event_id}
                    return {"status": "received", "event_id": event_id}
                failure_admission = await shared_supabase.admit_johanna_payment_failure(
                    external_event_id=event_id,
                    payload=payload,
                    normalized_email=parsed_failure.buyer_email,
                    normalized_phone=parsed_failure.buyer_phone,
                )
                if failure_admission.outcome == "semantic_conflict":
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="payment_failure_semantic_conflict",
                    )
                if failure_admission.outcome == "duplicate":
                    if failure_admission.case_status == "outbound_accepted":
                        response.status_code = status.HTTP_200_OK
                        return {
                            "status": failure_admission.case_status,
                            "event_id": event_id,
                            "case_status": failure_admission.case_status,
                            "correlation_outcome": (
                                failure_admission.correlation_outcome
                            ),
                        }
                    if (
                        failure_admission.case_status == "delivery_unknown"
                        and settings.johanna_payment_failure_outbound_enabled
                        and failure_admission.correlation_outcome == "resolved"
                    ):
                        result_status, result_body = (
                            await _execute_johanna_payment_failure_delivery(
                                payment_failure_case_id=(
                                    failure_admission.payment_failure_case_id
                                ),
                                retry_invalid_contact=True,
                            )
                        )
                        response.status_code = result_status
                        return result_body
                    if failure_admission.case_status == "delivery_unknown":
                        response.status_code = status.HTTP_200_OK
                        return {
                            "status": failure_admission.case_status,
                            "event_id": event_id,
                            "case_status": failure_admission.case_status,
                            "correlation_outcome": (
                                failure_admission.correlation_outcome
                            ),
                        }
                    if (
                        settings.johanna_payment_failure_outbound_enabled
                        and failure_admission.correlation_outcome == "resolved"
                    ):
                        result_status, result_body = (
                            await _execute_johanna_payment_failure_delivery(
                                payment_failure_case_id=(
                                    failure_admission.payment_failure_case_id
                                )
                            )
                        )
                        response.status_code = result_status
                        return result_body
                    response.status_code = status.HTTP_200_OK
                    return {
                        "status": "duplicate",
                        "event_id": event_id,
                        "case_status": failure_admission.case_status,
                        "correlation_outcome": (
                            failure_admission.correlation_outcome
                        ),
                    }
                if (
                    settings.johanna_payment_failure_outbound_enabled
                    and failure_admission.correlation_outcome == "resolved"
                ):
                    result_status, result_body = (
                        await _execute_johanna_payment_failure_delivery(
                            payment_failure_case_id=(
                                failure_admission.payment_failure_case_id
                            )
                        )
                    )
                    response.status_code = result_status
                    return result_body
                return {
                    "status": "received",
                    "event_id": event_id,
                    "case_status": failure_admission.case_status,
                    "correlation_outcome": failure_admission.correlation_outcome,
                }
            if event_type == EVENT_PURCHASE_APPROVED:
                parsed_purchase = parse_hotmart_purchase_payload(
                    payload,
                    config=(
                        event_config
                        if settings.portable_hotmart_purchase_stop_enabled
                        else None
                    ),
                )
                if parsed_purchase is None:
                    if (
                        unknown_offer_recorder is not None
                        and settings.portable_hotmart_purchase_stop_enabled
                    ):
                        # E-565 (punto 2, parser_descarta): solo el parser con
                        # el binding descarta por producto.
                        await unknown_offer_recorder.record(
                            unknown_offers_module.from_parser_rejection(
                                payload,
                                config=event_config,
                                event_id=event_id,
                                event_type=event_type,
                            )
                        )
                    response.status_code = status.HTTP_200_OK
                    return {
                        "status": "ignored",
                        "reason": "invalid_purchase_payload",
                    }
                if sck_carries_hermes_issuance(parsed_purchase.origin_sck):
                    checkout_admission = (
                        await shared_supabase.admit_and_correlate_hotmart_checkout_issuance_v2(
                            external_event_id=event_id,
                            payload=payload,
                            sck_value=parsed_purchase.origin_sck,
                            now=datetime.now(UTC).isoformat(),
                        )
                    )
                    if (
                        checkout_admission.admission_outcome == "semantic_conflict"
                        or checkout_admission.correlation_outcome
                        in {
                            "conflict",
                            "invalid_hermes_sck",
                            "not_found",
                            "invalid_purchase_event",
                            "purchase_already_approved",
                        }
                    ):
                        response.status_code = status.HTTP_200_OK
                        return {
                            "status": "conflict",
                            "event_id": event_id,
                            "reason": (
                                "checkout_issuance_"
                                f"{checkout_admission.correlation_outcome}"
                            ),
                        }
                    if checkout_admission.admission_outcome == "duplicate":
                        response.status_code = status.HTTP_200_OK
                        return {
                            "status": "duplicate",
                            "event_id": event_id,
                        }
                    return {
                        "status": "received",
                        "event_id": event_id,
                    }
                purchase_admission = (
                    await shared_supabase.admit_portable_hotmart_purchase_approved(
                        config=event_config,
                        external_event_id=event_id,
                        payload=payload,
                        normalized_email=parsed_purchase.buyer_email,
                        normalized_phone=parsed_purchase.buyer_phone,
                    )
                    if settings.portable_hotmart_purchase_stop_enabled
                    else await shared_supabase.admit_and_correlate_hotmart_purchase_approved(
                        external_event_id=event_id,
                        payload=payload,
                        normalized_email=parsed_purchase.buyer_email,
                        normalized_phone=parsed_purchase.buyer_phone,
                    )
                )
                if purchase_admission.outcome == "semantic_conflict":
                    return {
                        "status": "conflict",
                        "event_id": event_id,
                        "reason": "purchase_semantic_conflict",
                    }
                if purchase_admission.outcome == "duplicate":
                    response.status_code = status.HTTP_200_OK
                    return {
                        "status": "duplicate",
                        "event_id": event_id,
                    }
                return {
                    "status": "received",
                    "event_id": event_id,
                }
            parsed_abandonment = parse_hotmart_payload(
                payload,
                config=(
                    event_config
                    if settings.portable_hotmart_recovery_enabled
                    else None
                ),
            )
            if parsed_abandonment is None:
                if (
                    unknown_offer_recorder is not None
                    and settings.portable_hotmart_recovery_enabled
                ):
                    # E-565 (punto 2, parser_descarta): solo el parser con el
                    # binding descarta por producto u oferta.
                    await unknown_offer_recorder.record(
                        unknown_offers_module.from_parser_rejection(
                            payload,
                            config=event_config,
                            event_id=event_id,
                            event_type=event_type,
                        )
                    )
                response.status_code = status.HTTP_200_OK
                return {
                    "status": "ignored",
                    "reason": "invalid_cart_abandonment_payload",
                }
            abandonment_admission = (
                await shared_supabase.admit_portable_hotmart_cart_abandonment(
                    config=event_config,
                    external_event_id=event_id,
                    payload=payload,
                    normalized_email=parsed_abandonment.buyer_email,
                    normalized_phone=parsed_abandonment.buyer_phone,
                )
                if settings.portable_hotmart_recovery_enabled
                else await shared_supabase.admit_and_correlate_hotmart_cart_abandonment(
                    external_event_id=event_id,
                    payload=payload,
                    normalized_email=parsed_abandonment.buyer_email,
                    normalized_phone=parsed_abandonment.buyer_phone,
                )
            )
            if abandonment_admission.outcome == "semantic_conflict":
                response.status_code = status.HTTP_200_OK
                return {
                    "status": "conflict",
                    "event_id": event_id,
                    "reason": "cart_abandonment_semantic_conflict",
                }
            if settings.johanna_abandonment_hotmart_auto_enabled:
                correlation = await shared_supabase.correlate_hotmart_purchase_intent(
                    webhook_event_id=abandonment_admission.webhook_event_id,
                )
                if (
                    correlation.outcome == "resolved"
                    and correlation.purchase_intent_id is not None
                    and correlation.candidate_count == 1
                    and not correlation.manual_handoff_required
                ):
                    result_status, result_body = (
                        await _execute_johanna_abandonment_delivery(
                            command_key=(
                                "johanna-hotmart-auto:"
                                f"{abandonment_admission.webhook_event_id}"
                            ),
                            purchase_intent_id=correlation.purchase_intent_id,
                            hotmart_webhook_event_id=(
                                abandonment_admission.webhook_event_id
                            ),
                        )
                    )
                    response.status_code = result_status
                    return result_body
            if abandonment_admission.outcome == "duplicate":
                response.status_code = status.HTTP_200_OK
                return {
                    "status": "duplicate",
                    "event_id": event_id,
                }
        except SupabasePermanentError as exc:
            # El evento no es procesable para este sistema y reenviarlo sin
            # cambios nunca puede entrar. Un 503 le dice al emisor que el
            # servicio esta caido y que reintente, y Hotmart cuenta esas fallas
            # para desactivar la configuracion del webhook. Un descarte
            # explicito deja el motivo registrado sin consumir ese contador.
            reason = exc.reason or "rejected_by_contract"
            logger.info(
                "hotmart_event_rejected event_id=%s reason=%s",
                event_id,
                reason,
            )
            response.status_code = status.HTTP_200_OK
            return {
                "status": "ignored",
                "event_id": event_id,
                "reason": reason,
            }
        except SupabaseError as exc:
            raise HTTPException(
                status_code=503, detail="webhook_persist_unavailable"
            ) from exc

        return {
            "status": "received",
            "event_id": event_id,
        }

    return app


class SupabaseTurnProvenanceRecorder:
    """Anota en la capa durable con que prompt contesto el agente.

    Vive aca y no en `bridge.agent_provenance` porque ese modulo es puro y
    `bridge.supabase` ya lo importa: ponerlo alla cerraria el circulo.
    """

    def __init__(
        self,
        *,
        client: SupabaseClient,
        tenant_ref: str,
        scope_ref: str,
        bridge_release: str,
    ) -> None:
        self._client = client
        self._tenant_ref = tenant_ref
        self._scope_ref = scope_ref
        self._bridge_release = bridge_release

    async def record_agent_turn(self, *, turn: AgentTurn) -> None:
        result = await self._client.record_agent_turn_provenance(
            tenant_ref=self._tenant_ref,
            scope_ref=self._scope_ref,
            turn=turn,
            occurred_at=datetime.now(UTC).isoformat(),
            bridge_release=self._bridge_release,
            context_builder_version=CONTEXT_BUILDER_VERSION,
        )
        if not result.attributed:
            # No es una falla, pero tampoco puede pasar inadvertido: si el
            # registrador del perfil no corre, TODOS los turnos salen asi y
            # el feedback vuelve a quedar sin version del prompt.
            logger.warning(
                "agent_turn_provenance_without_release conversation=%s outcome=%s",
                turn.external_conversation_id,
                result.outcome,
            )


def build_app() -> FastAPI:
    """Uvicorn application factory using environment configuration."""
    settings = Settings.from_env()
    shadow_processor: ShadowProcessor | None = None
    if settings.hermes_shadow_enabled:
        if settings.hermes_api_base_url is None or settings.hermes_api_key is None:
            raise ValueError("Hermes shadow settings are incomplete")
        # Sin conocimiento de instancia el procesador se arma igual que siempre:
        # el pedido a Hermes de un runtime sin manifiesto no cambia.
        knowledge_kwargs = (
            {"system_prompt": settings.commercial_knowledge.render()}
            if settings.commercial_knowledge is not None
            else {}
        )
        # Con [[productos]], la propuesta acepta `product` de esos productos (2b).
        product_kwargs = (
            {
                "product_keys": tuple(
                    product.key for product in settings.instance_manifest.products
                )
            }
            if settings.instance_manifest is not None
            and settings.instance_manifest.products
            else {}
        )
        shadow_processor = HermesShadowProcessor(
            base_url=settings.hermes_api_base_url,
            api_key=settings.hermes_api_key,
            model_name=settings.hermes_model_name,
            shadow_dir=settings.shadow_dir,
            **knowledge_kwargs,
            **product_kwargs,
            # E-317: la salida puede traer campana_respuesta (apagado, como hoy).
            **(
                {"campaign_answers": True}
                if settings.campaign_inbound_entry_enabled
                else {}
            ),
            # E-564: la guarda de precio, solo en `bloquea`. En `off` el
            # procesador se arma como siempre.
            **price_guard_processor_kwargs(settings),
        )
    return create_app(settings, shadow_processor=shadow_processor)


def price_guard_processor_kwargs(settings: Settings) -> dict[str, object]:
    """La guarda de precio para el procesador (price-guard-v1), o nada en `off`.

    Los montos fijos salen del manifiesto (el precio del principal y de cada
    producto, y `[guarda_precio] montos_extra`). Sin manifiesto (Johanna) solo
    cuentan los textos del turno.
    """
    if settings.agent_price_guard_mode != price_guard_module.MODE_BLOCK:
        return {}
    if settings.instance_manifest is None:
        return {"price_guard": price_guard_module.PriceGuard()}
    return {
        "price_guard": price_guard_module.guard_from_manifest(
            settings.instance_manifest
        )
    }


def price_guard_link_product_name(
    settings: Settings, product_ref: str | None
) -> str | None:
    """El nombre del producto del link que no salio, para la nota del equipo."""
    manifest = settings.instance_manifest
    if manifest is None:
        return None
    if product_ref is None or (
        manifest.products and product_ref == manifest.products[0].key
    ):
        return manifest.product_name.strip() or None
    for product in manifest.products[1:]:
        if product.key == product_ref and product.commerce is not None:
            return product.commerce.product_name.strip() or None
    # Una clave que no es de ningun producto con Hotmart: mejor sin nombre que
    # con el del principal.
    return None


def _contact_wrote_after(
    messages: list[dict[str, object]], trigger_message_id: int
) -> bool:
    """Si la persona escribio un mensaje publico despues del que disparo el turno.

    El historial de Chatwoot viene en orden de llegada, como lo lee la
    autorizacion de cada parte (``ChatwootClient._current_authorization_result``).
    Un mensaje del bot, una nota privada o una actividad no cuentan.
    """
    seen_trigger = False
    for message in messages:
        if not seen_trigger:
            seen_trigger = message.get("id") == trigger_message_id
            continue
        sender = message.get("sender")
        if (
            message.get("private") is False
            and message.get("message_type") == 0
            and isinstance(sender, dict)
            and sender.get("type") == "contact"
        ):
            return True
    return False
