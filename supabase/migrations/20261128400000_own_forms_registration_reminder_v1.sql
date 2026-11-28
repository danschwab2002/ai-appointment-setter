-- own-forms-registration-reminder-v1: el recordatorio antes del evento de un
-- formulario de registro (4.3 parte 3, T6 de la corrida del 28/11; la pieza
-- que #532 dejo afuera, D-43.7).
--
-- Por que. Desde 20261127500000 un registro a un evento recibe una sola
-- confirmacion por el motor nativo. El recordatorio antes del evento (la clase
-- de Maribel del 22/11 fueron 1.704 recordatorios) no tenia donde vivir. El mapa
-- de T6 (opcion C) lo pone en el mismo flujo de la confirmacion:
--
--   evento: {el: "AAAA-MM-DDTHH:MM", zona: <IANA>}
--   pasos: [plantilla (confirmacion),
--           {esperar: {evento: {antes: "24h"}}},
--           plantilla (recordatorio)]
--
-- Un caso, un permiso (el envio consentido), una repeticion por persona y
-- evento; el que se registra tarde entra igual. La fecha vive en el flujo.
--
-- Que cambia, por bloques:
--
-- 1. followup_sequences.reason admite 'registration_reminder': la secuencia de
--    un flujo de registro con recordatorio. Es lo que la ficha de OXXO hace con
--    'payment_slip' (20261019000400, 20261019000800, E-528).
-- 2. _flow_engine_native_registration_reminder (nueva, stable): el evento (en
--    UTC) y los minutos de antelacion de un flujo de registro con la forma
--    exacta de arriba; null con cualquier otra forma. antes de 15m a 72h
--    (D-REC.1), sin boton en ningun envio y sin la salida contesta (D-REC.7).
-- 3. _flow_engine_native_unsupported: un flujo de registro con evento o con una
--    espera anclada al evento se abre solo con esa forma (motor_nativo:forma si
--    no). Un flujo de registro sin evento sigue igual: una sola confirmacion.
-- 4. _flow_engine_compile_policy_core: la espera anclada compila a un minuto
--    (como la de la ficha) y el paso del recordatorio lleva el evento y la
--    antelacion (registration_event_at, registration_reminder_before_minutes).
-- 5. _flow_engine_admit_native_flow: la secuencia de un flujo con recordatorio
--    es 'registration_reminder'.
-- 6. reevaluate_followup_action, para el paso que lleva registration_event_at:
--    - el momento: antes de evento - antes se difiere hasta ahi (defer, sin
--      gastar reintentos, como el horario; D-T6.2);
--    - el registro tarde (D-REC.4): si evento - antes ya habia pasado cuando
--      salio la confirmacion, no sale (..._late);
--    - la ventana minima (D-REC.3): si faltaban menos de 2 h desde la
--      confirmacion, no sale (..._too_close);
--    - el vencimiento (D-REC.10): si evento - antes cae despues de termina.vence,
--      no sale (..._after_expiry);
--    - el horario (D-REC.5): fuera de horario se difiere como siempre, pero si
--      el proximo horario cae despues del evento, no sale (..._late);
--    - con el evento pasado, no sale (flow_engine_native_event_passed).
--    Los que no salen cierran el caso (cancelled).
--    Y R1: contestar no cancela el recordatorio (la exencion de la ficha, con
--    el reason propio). La ventana de 24 h cerrada y la conversacion resuelta
--    ya no lo frenan: el paso es approved_template (20261019000600).
-- 7. (sin cambio) R1, la adopcion: mientras el recordatorio espera, el agente
--    toma la respuesta de la persona sin tocar admit_portable_inbound_
--    commercial_case_v1: un toque nativo siguiente es approved_template y la
--    exencion recovery_followup_steps (20261019000600) ya no lo cuenta como
--    pendiente. La prueba lo fija.
-- 8. _flow_engine_native_intent_stop_reason y _flow_engine_authorize_native_tail
--    (R3, decision de Dan del 28/11): en un caso con recordatorio, un carrito
--    abandonado o un caso hotmart abierto (superseded_by_provider_event) no lo
--    cancelan. Lo cortan la baja y la compra (y el resto de los frenos de
--    siempre: la conversacion derivada, la intencion que ya no vive, el permiso).
--    Como _portable_precheckout_stop_reason sale en el carrito sin mirar la baja
--    de Chatwoot ni la derivacion, _flow_engine_native_registration_reminder_
--    late_stops (nueva, privada) las vuelve a mirar en ese caso.
-- 9. defer_registration_reminder_for_meta_health_v1 (nueva, service_role, R2):
--    el bridge la llama cuando la salud de Meta frena un recordatorio que la
--    reevaluacion dejo salir, ANTES de reservar el intento: difiere una hora sin
--    gastar reintentos (D-T6.2) o, si esa hora cae despues del evento o del
--    vencimiento, lo cierra (..._late). Cualquier otra accion: no la toca.
--
-- Lo que no cambia. Ningun flujo publicado tiene evento con dispara.registro ni
-- una espera {evento: ...}: la regla 1 del esquema y la regla 14 del validador
-- no lo dejaban publicar, y el validador lo sigue frenando sin
-- OWN_FORMS_REGISTRATION_REMINDER_ENABLED. Toda rama nueva pregunta por la
-- forma del recordatorio, por registration_event_at en el paso de la politica o
-- por la secuencia 'registration_reminder', que hoy no existen: ATT1 y Maribel
-- no cambian al aplicarla (lo prueba validate_own_forms_registration_reminder).
--
-- Como: reemplazos contados sobre la definicion VIGENTE (despues de
-- 20261128300000), cada uno con su marca, que no puede estar. Correrla dos
-- veces aborta con 55000. El bloque 1 toma ACCESS EXCLUSIVE sobre
-- followup_sequences hasta el commit de la migracion (lock_timeout de 5 s para
-- tomarlo; el resto de la migracion son definiciones de funciones).
--
-- Errores: 22023 entrada invalida; 55000 un estado que no lo permite; P0002 sin
-- la lease vigente.

begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

do $already$
begin
    if to_regprocedure('public.admit_and_route_registration_lead_precheckout_v1(text,text,integer,text,jsonb,jsonb,text,text)') is null
       or to_regprocedure('public.reevaluate_followup_action(uuid,text,bigint,timestamptz,boolean,text,text,timestamptz,text,boolean,boolean,boolean,boolean,boolean)') is null
       or to_regprocedure('public._flow_engine_native_intent_stop_reason(uuid)') is null
       or to_regprocedure('public._flow_engine_duration_minutes(jsonb)') is null then
        raise exception using errcode = '55000', message = 'own_forms_registration_reminder_missing';
    end if;
    if to_regprocedure('public._flow_engine_native_registration_reminder(jsonb)') is not null
       or to_regprocedure('public.defer_registration_reminder_for_meta_health_v1(uuid,text,bigint,timestamptz,text)') is not null then
        raise exception using errcode = '55000', message = 'own_forms_registration_reminder_already_applied';
    end if;
end;
$already$;

-- ===========================================================================
-- Bloque 1. La secuencia del registro con recordatorio.
-- ===========================================================================

alter table public.followup_sequences
    drop constraint followup_sequences_reason_check;
alter table public.followup_sequences
    add constraint followup_sequences_reason_check
    check (reason = any (array[
        'cart_abandonment', 'payment_failure', 'precheckout_intent',
        'payment_slip', 'no_reply', 'contact_requested', 'prospect_commitment',
        'agent_commitment', 'proposal_pending', 'booking_pending',
        'payment_pending', 'nurture', 'manual', 'recovery',
        -- 20261128400000: la secuencia de un registro con recordatorio.
        'registration_reminder'
    ])) not valid;
alter table public.followup_sequences
    validate constraint followup_sequences_reason_check;

-- ===========================================================================
-- Bloque 2. La forma del recordatorio.
-- ===========================================================================

create function public._flow_engine_native_registration_reminder(p_definition jsonb)
returns jsonb
language plpgsql
stable
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_minutes integer;
    v_event timestamptz;
begin
    -- El recordatorio de un registro (20261128400000): {event_at (UTC, ISO),
    -- before_minutes} con la forma exacta del mapa de T6, o null.
    if jsonb_typeof(p_definition) is distinct from 'object'
       or public._flow_engine_native_trigger(p_definition) is distinct from 'intencion'
       or not coalesce(p_definition -> 'dispara' ? 'registro', false)
       or jsonb_typeof(p_definition -> 'evento') is distinct from 'object'
       or (select array_agg(k order by k) from jsonb_object_keys(p_definition -> 'evento') k)
          is distinct from array['el', 'zona']
       or jsonb_typeof(p_definition #> '{evento,el}') is distinct from 'string'
       or not coalesce(p_definition #>> '{evento,el}'
                       ~ '^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])T([01][0-9]|2[0-3]):[0-5][0-9]$', false)
       or jsonb_typeof(p_definition #> '{evento,zona}') is distinct from 'string'
       or not exists (select 1 from pg_timezone_names tz where tz.name = p_definition #>> '{evento,zona}')
       or jsonb_typeof(p_definition -> 'pasos') is distinct from 'array'
       or jsonb_array_length(p_definition -> 'pasos') <> 3 then
        return null;
    end if;
    -- Los dos envios: una plantilla (texto) sin boton, con idioma y variables y nada mas (ni etiquetar).
    if jsonb_typeof(p_definition #> '{pasos,0}') is distinct from 'object'
       or jsonb_typeof(p_definition #> '{pasos,0,plantilla}') is distinct from 'string'
       or (p_definition #> '{pasos,0}') - array['plantilla', 'idioma', 'variables'] <> '{}'::jsonb
       or jsonb_typeof(p_definition #> '{pasos,2}') is distinct from 'object'
       or jsonb_typeof(p_definition #> '{pasos,2,plantilla}') is distinct from 'string'
       or (p_definition #> '{pasos,2}') - array['plantilla', 'idioma', 'variables'] <> '{}'::jsonb then
        return null;
    end if;
    -- En el medio, exactamente {esperar: {evento: {antes: <duracion>}}}.
    if jsonb_typeof(p_definition #> '{pasos,1}') is distinct from 'object'
       or (p_definition #> '{pasos,1}') - 'esperar' <> '{}'::jsonb
       or jsonb_typeof(p_definition #> '{pasos,1,esperar}') is distinct from 'object'
       or (p_definition #> '{pasos,1,esperar}') - 'evento' <> '{}'::jsonb
       or jsonb_typeof(p_definition #> '{pasos,1,esperar,evento}') is distinct from 'object'
       or (p_definition #> '{pasos,1,esperar,evento}') - 'antes' <> '{}'::jsonb then
        return null;
    end if;
    v_minutes := public._flow_engine_duration_minutes(p_definition #> '{pasos,1,esperar,evento,antes}');
    if v_minutes is null or v_minutes not between 15 and 4320 then
        return null;
    end if;
    -- Solo la compra corta (D-REC.7): contestar no.
    if jsonb_typeof(p_definition #> '{termina,si}') = 'array'
       and p_definition #> '{termina,si}' @> '["contesta"]'::jsonb then
        return null;
    end if;
    begin
        v_event := (p_definition #>> '{evento,el}')::timestamp at time zone (p_definition #>> '{evento,zona}');
    exception when others then
        return null;
    end;
    return jsonb_build_object(
        'event_at', to_char(v_event at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
        'before_minutes', v_minutes);
end;
$function$;

comment on function public._flow_engine_native_registration_reminder(jsonb) is
    'own-forms-v1 «Recordatorio antes del evento» (20261128400000): el evento en UTC y los minutos de '
    'antelacion de un flujo de registro con la forma confirmacion, {esperar: {evento: {antes}}}, recordatorio; '
    'null con cualquier otra forma. Privada.';

create function public._flow_engine_native_registration_reminder_late_stops(
    p_purchase_intent_id uuid, p_contact_id uuid)
returns text
language plpgsql
stable
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_intent public.purchase_intents%rowtype;
    v_binding public.commercial_ally_runtime_bindings%rowtype;
begin
    -- R3 (20261128400000): en un registro con recordatorio, el carrito o un caso hotmart abierto
    -- (superseded_by_provider_event) no lo cortan. _portable_precheckout_stop_reason sale en ese freno sin
    -- mirar los dos que vienen despues; esta funcion los mira, con el mismo criterio: la baja de Chatwoot en
    -- cualquiera de las dos formas del telefono y la conversacion del contacto en manos del equipo, pausada,
    -- cerrada o bloqueada. Null si ninguno frena. Privada.
    select intent.* into v_intent from public.purchase_intents intent where intent.id = p_purchase_intent_id;
    if not found then
        return 'precheckout_intent_not_live';
    end if;
    select binding.* into v_binding
      from public.commercial_ally_runtime_bindings binding
     where binding.tenant_ref = v_intent.tenant_ref
       and binding.funnel_ref = v_intent.funnel_ref
       and binding.status = 'active';
    if not found then
        return 'precheckout_binding_unavailable';
    end if;
    if exists (
        select 1
          from public.contact_opt_out_events optout
         where optout.source = 'chatwoot'
           and optout.channel = 'whatsapp'
           and optout.canonical_account_id = v_binding.chatwoot_account_id
           and optout.external_user_id = any(public._whatsapp_phone_variants(v_intent.normalized_phone))
           and optout.correlation_status in ('applied', 'unmatched', 'ambiguous', 'evidence_conflict')
    ) then
        return 'precheckout_prior_opt_out';
    end if;
    if p_contact_id is not null and exists (
        select 1
          from public.conversations conversation
         where conversation.contact_id = p_contact_id
           and (conversation.human_takeover
                or conversation.status in ('paused_human', 'closed', 'blocked')
                or conversation.automation_status in ('paused', 'disabled', 'restricted', 'error'))
    ) then
        return 'precheckout_conversation_handoff';
    end if;
    return null;
end;
$function$;

comment on function public._flow_engine_native_registration_reminder_late_stops(uuid, uuid) is
    'own-forms-v1 «Recordatorio antes del evento» (20261128400000, R3): la baja y la derivacion que '
    '_portable_precheckout_stop_reason no mira cuando sale por superseded_by_provider_event. Privada.';

-- Los reemplazos por ancla, con la misma verificacion para todos: la funcion
-- existe, es del dueno que corre la migracion, el ancla aparece una sola vez y
-- el marcador todavia no esta.
create function pg_temp.registration_reminder_patch(
    p_signature text, p_anchor text, p_replacement text, p_marker text)
returns void
language plpgsql
as $function$
declare
    v_definition text;
begin
    if to_regprocedure(p_signature) is null then
        raise exception using errcode = '55000', message = 'registration_reminder_function_missing',
            detail = p_signature;
    end if;
    if (select p.proowner from pg_proc p where p.oid = p_signature::regprocedure)
       is distinct from (select r.oid from pg_roles r where r.rolname = current_user) then
        raise exception using errcode = '55000', message = 'registration_reminder_owner_mismatch',
            detail = p_signature;
    end if;
    v_definition := pg_get_functiondef(p_signature::regprocedure);
    if length(v_definition) - length(replace(v_definition, p_anchor, '')) <> length(p_anchor)
       or position(p_marker in v_definition) > 0 then
        raise exception using errcode = '55000', message = 'unexpected_registration_reminder_definition',
            detail = p_signature || ' ' || p_marker;
    end if;
    execute replace(v_definition, p_anchor, p_replacement);
    if position(p_marker in pg_get_functiondef(p_signature::regprocedure)) = 0 then
        raise exception using errcode = '55000', message = 'registration_reminder_definition_not_replaced',
            detail = p_signature;
    end if;
end;
$function$;

-- ===========================================================================
-- Bloques 3 a 6 y 8. Los reemplazos sobre la definicion vigente.
-- ===========================================================================

do $patch$
declare
    c_unsupported constant text := 'public._flow_engine_native_unsupported(jsonb)';
    c_compile constant text := 'public._flow_engine_compile_policy_core(jsonb,text,integer,text,text)';
    c_admit constant text :=
        'public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamptz,bigint,bigint,text)';
    c_reevaluate constant text :=
        'public.reevaluate_followup_action(uuid,text,bigint,timestamptz,boolean,text,text,timestamptz,text,boolean,boolean,boolean,boolean,boolean)';
    c_stop constant text := 'public._flow_engine_native_intent_stop_reason(uuid)';
    c_tail constant text :=
        'public._flow_engine_authorize_native_tail(uuid,uuid,public.flow_engine_runs,public.recovery_cases,public.flow_controls,timestamptz)';
begin
    -- 3. La forma: un registro con evento o con la espera anclada, solo la del recordatorio.
    perform pg_temp.registration_reminder_patch(c_unsupported,
        E'        -- e528_native_payment_slip_shape: end\n',
        E'        -- e528_native_payment_slip_shape: end\n'
        || E'        -- own_forms_registration_reminder_shape: un registro con evento o con una espera\n'
        || E'        -- anclada al evento es la confirmacion y su recordatorio, y nada mas (20261128400000).\n'
        || E'        when public._flow_engine_native_trigger(p_definition) = ''intencion''\n'
        || E'             and p_definition -> ''dispara'' ? ''registro''\n'
        || E'             and (p_definition ? ''evento''\n'
        || E'                  or exists (select 1 from jsonb_array_elements(case when jsonb_typeof(p_definition -> ''pasos'') = ''array''\n'
        || E'                                                                     then p_definition -> ''pasos'' else ''[]''::jsonb end) step(value)\n'
        || E'                              where jsonb_typeof(step.value) = ''object''\n'
        || E'                                and jsonb_typeof(step.value -> ''esperar'') = ''object''\n'
        || E'                                and step.value -> ''esperar'' ? ''evento''))\n'
        || E'            then case when public._flow_engine_native_registration_reminder(p_definition) is null\n'
        || E'                      then ''motor_nativo:forma'' end\n',
        'own_forms_registration_reminder_shape');

    -- 4a. La espera anclada al evento compila a un minuto; el momento lo pone la reevaluacion.
    perform pg_temp.registration_reminder_patch(c_compile,
        E'            if v_minutes is null then\n'
        || E'                raise exception using errcode = ''22023'', message = ''compile_policy_wait_invalid'';\n',
        E'            -- own_forms_registration_reminder_wait: la espera anclada al evento despues de la\n'
        || E'            -- confirmacion es un minuto; el momento lo decide la reevaluacion (20261128400000).\n'
        || E'            if v_minutes is null and p_legacy_kind = ''nativo:intencion'' and v_sends = 1\n'
        || E'               and jsonb_typeof(v_step -> ''esperar'') = ''object'' and v_step -> ''esperar'' ? ''evento''\n'
        || E'               and public._flow_engine_native_registration_reminder(p_definition) is not null then\n'
        || E'                v_minutes := 1;\n'
        || E'            end if;\n'
        || E'            if v_minutes is null then\n'
        || E'                raise exception using errcode = ''22023'', message = ''compile_policy_wait_invalid'';\n',
        'own_forms_registration_reminder_wait');
    -- 4b. El paso del recordatorio lleva el evento y la antelacion.
    perform pg_temp.registration_reminder_patch(c_compile,
        E'                ''approved_template'', true);\n',
        E'                ''approved_template'', true);\n'
        || E'            -- own_forms_registration_reminder_step: el recordatorio lleva el evento (UTC) y\n'
        || E'            -- los minutos de antelacion, que lee la reevaluacion (20261128400000).\n'
        || E'            if i = 2 and p_legacy_kind = ''nativo:intencion''\n'
        || E'               and public._flow_engine_native_registration_reminder(p_definition) is not null then\n'
        || E'                v_compiled := v_compiled || jsonb_build_object(\n'
        || E'                    ''registration_event_at'',\n'
        || E'                    public._flow_engine_native_registration_reminder(p_definition) ->> ''event_at'',\n'
        || E'                    ''registration_reminder_before_minutes'',\n'
        || E'                    public._flow_engine_native_registration_reminder(p_definition) -> ''before_minutes'');\n'
        || E'            end if;\n',
        'own_forms_registration_reminder_step');

    -- 5. La secuencia de un registro con recordatorio.
    perform pg_temp.registration_reminder_patch(c_admit,
        E'                 then ''payment_slip'' else ''recovery'' end,\n',
        E'                 then ''payment_slip''\n'
        || E'                 -- own_forms_registration_reminder_sequence: la de un registro con su\n'
        || E'                 -- recordatorio (20261128400000).\n'
        || E'                 when public._flow_engine_native_registration_reminder(v_definition.definition) is not null\n'
        || E'                 then ''registration_reminder''\n'
        || E'                 else ''recovery'' end,\n',
        'own_forms_registration_reminder_sequence');

    -- 6a. Las variables del momento del recordatorio.
    perform pg_temp.registration_reminder_patch(c_reevaluate,
        E'    v_native_intent_stop text;\nbegin\n',
        E'    v_native_intent_stop text;\n'
        || E'    -- own_forms_registration_reminder_vars (20261128400000)\n'
        || E'    v_reminder_event_at timestamptz;\n'
        || E'    v_reminder_at timestamptz;\n'
        || E'    v_reminder_stop text;\n'
        || E'begin\n',
        'own_forms_registration_reminder_vars');
    -- 6b. El momento: cuando sale, si sale.
    perform pg_temp.registration_reminder_patch(c_reevaluate,
        E'        v_native_intent_stop := public._flow_engine_native_intent_stop_reason(v_case.id);\n'
        || E'    end if;\n',
        E'        v_native_intent_stop := public._flow_engine_native_intent_stop_reason(v_case.id);\n'
        || E'    end if;\n'
        || E'    -- own_forms_registration_reminder_timing: el paso que lleva el evento (20261128400000).\n'
        || E'    -- Antes de evento - antes, se difiere hasta ahi; tarde, demasiado cerca de la\n'
        || E'    -- confirmacion, despues del vencimiento o con el evento pasado, no sale.\n'
        || E'    if v_action.action_type = ''no_reply_review''\n'
        || E'       and jsonb_typeof(v_step -> ''registration_event_at'') = ''string''\n'
        || E'       and jsonb_typeof(v_step -> ''registration_reminder_before_minutes'') = ''number'' then\n'
        || E'        v_reminder_event_at := (v_step ->> ''registration_event_at'')::timestamptz;\n'
        || E'        v_reminder_at := v_reminder_event_at\n'
        || E'            - (v_step ->> ''registration_reminder_before_minutes'')::integer * interval ''1 minute'';\n'
        || E'        v_reminder_stop := case\n'
        || E'            when p_now >= v_reminder_event_at then ''flow_engine_native_event_passed''\n'
        || E'            when v_reminder_at < v_action.anchor_observed_at\n'
        || E'                then ''flow_engine_native_registration_reminder_late''\n'
        || E'            when v_reminder_at - v_action.anchor_observed_at < interval ''2 hours''\n'
        || E'                then ''flow_engine_native_registration_reminder_too_close''\n'
        || E'            when v_reminder_at >= v_action.expires_at\n'
        || E'                then ''flow_engine_native_registration_reminder_after_expiry''\n'
        || E'            when p_now < v_reminder_at then ''registration_reminder_not_due''\n'
        || E'            when not v_business_window_open\n'
        || E'                 and (v_next_business_at is null\n'
        || E'                      or v_next_business_at >= least(v_reminder_event_at, v_action.expires_at))\n'
        || E'                then ''flow_engine_native_registration_reminder_late''\n'
        || E'        end;\n'
        || E'    end if;\n',
        'own_forms_registration_reminder_timing');
    -- 6c. La decision, despues de la baja, la compra y los frenos del formulario.
    perform pg_temp.registration_reminder_patch(c_reevaluate,
        E'    -- flow_engine_native_intent_reevaluation: end\n',
        E'    -- flow_engine_native_intent_reevaluation: end\n'
        || E'    -- own_forms_registration_reminder_decision: begin (20261128400000)\n'
        || E'    elsif v_case.status in (''grace_period'', ''active'')\n'
        || E'       and v_reminder_stop = ''registration_reminder_not_due'' then\n'
        || E'        v_decision := ''defer'';\n'
        || E'        v_reason := ''registration_reminder_not_due'';\n'
        || E'    elsif v_case.status in (''grace_period'', ''active'')\n'
        || E'       and v_reminder_stop is not null then\n'
        || E'        v_decision := ''cancel'';\n'
        || E'        v_reason := v_reminder_stop;\n'
        || E'    -- own_forms_registration_reminder_decision: end\n',
        'own_forms_registration_reminder_decision');
    -- 6d. Diferir hasta el momento del recordatorio, sin gastar reintentos.
    perform pg_temp.registration_reminder_patch(c_reevaluate,
        E'        set status = ''deferred'',\n'
        || E'            due_at = v_next_business_at,\n',
        E'        set status = ''deferred'',\n'
        || E'            -- own_forms_registration_reminder_defer: hasta evento - antes (20261128400000).\n'
        || E'            due_at = case when v_reason = ''registration_reminder_not_due''\n'
        || E'                          then v_reminder_at else v_next_business_at end,\n',
        'own_forms_registration_reminder_defer');
    -- 6e. El que no sale cierra el caso.
    perform pg_temp.registration_reminder_patch(c_reevaluate,
        E'            ''flujo_apagado''\n'
        || E'            -- flow_engine_turned_off_close: end\n',
        E'            ''flujo_apagado'',\n'
        || E'            -- own_forms_registration_reminder_close: el recordatorio que no sale (20261128400000).\n'
        || E'            ''flow_engine_native_event_passed'', ''flow_engine_native_registration_reminder_late'',\n'
        || E'            ''flow_engine_native_registration_reminder_too_close'',\n'
        || E'            ''flow_engine_native_registration_reminder_after_expiry''\n'
        || E'            -- flow_engine_turned_off_close: end\n',
        'own_forms_registration_reminder_close');
    -- 6f. R1: contestar no cancela el recordatorio.
    perform pg_temp.registration_reminder_patch(c_reevaluate,
        E'                 and reply_slip_sequence.reason = ''payment_slip''\n',
        E'                 and (reply_slip_sequence.reason = ''payment_slip''\n'
        || E'                      -- own_forms_registration_reminder_survives_reply: tampoco el recordatorio\n'
        || E'                      -- de un registro (20261128400000).\n'
        || E'                      or reply_slip_sequence.reason = ''registration_reminder'')\n',
        'own_forms_registration_reminder_survives_reply');

    -- 8a. R3: el carrito o un caso hotmart no cancelan el recordatorio (la reevaluacion).
    perform pg_temp.registration_reminder_patch(c_stop,
        E'    v_reason := public._portable_precheckout_stop_reason(v_native.audience_purchase_intent_id, v_case.contact_id);\n',
        E'    v_reason := public._portable_precheckout_stop_reason(v_native.audience_purchase_intent_id, v_case.contact_id);\n'
        || E'    -- own_forms_registration_reminder_supersede: en un registro con recordatorio, el\n'
        || E'    -- carrito o un caso hotmart abierto no lo cortan; la baja y la compra si (20261128400000).\n'
        || E'    if v_reason = ''superseded_by_provider_event'' and exists (\n'
        || E'        select 1 from public.followup_sequences reminder_sequence\n'
        || E'         where reminder_sequence.recovery_case_id = p_case_id\n'
        || E'           and reminder_sequence.reason = ''registration_reminder'') then\n'
        || E'        v_reason := public._flow_engine_native_registration_reminder_late_stops(\n'
        || E'            v_native.audience_purchase_intent_id, v_case.contact_id);\n'
        || E'    end if;\n',
        'own_forms_registration_reminder_supersede');
    -- 8b. R3: lo mismo al arrancar el envio.
    perform pg_temp.registration_reminder_patch(c_tail,
        E'        v_intent_stop := public._portable_precheckout_stop_reason(\n'
        || E'            v_native.audience_purchase_intent_id, p_case.contact_id);\n',
        E'        v_intent_stop := public._portable_precheckout_stop_reason(\n'
        || E'            v_native.audience_purchase_intent_id, p_case.contact_id);\n'
        || E'        -- own_forms_registration_reminder_supersede_start: lo mismo al arrancar (20261128400000).\n'
        || E'        if v_intent_stop = ''superseded_by_provider_event'' and exists (\n'
        || E'            select 1 from public.followup_sequences reminder_sequence\n'
        || E'             where reminder_sequence.recovery_case_id = p_case.id\n'
        || E'               and reminder_sequence.reason = ''registration_reminder'') then\n'
        || E'            v_intent_stop := public._flow_engine_native_registration_reminder_late_stops(\n'
        || E'                v_native.audience_purchase_intent_id, p_case.contact_id);\n'
        || E'        end if;\n',
        'own_forms_registration_reminder_supersede_start');
end;
$patch$;

-- ===========================================================================
-- Bloque 9. R2: el freno por salud de Meta difiere sin gastar reintentos.
-- ===========================================================================

create function public.defer_registration_reminder_for_meta_health_v1(
    p_action_id uuid,
    p_worker_id text,
    p_lease_generation bigint,
    p_now timestamptz,
    p_brake text)
returns table(outcome text, due_at timestamptz)
language plpgsql
security definer
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_action public.scheduled_actions%rowtype;
    v_case public.recovery_cases%rowtype;
    v_sequence public.followup_sequences%rowtype;
    v_step jsonb;
    v_event_at timestamptz;
    v_until timestamptz;
begin
    if p_action_id is null
       or p_worker_id is null or btrim(p_worker_id) = ''
       or p_lease_generation is null or p_lease_generation < 1
       or p_now is null
       or p_brake is null or p_brake !~ '^meta_salud:[a-z_]{1,40}$' then
        raise exception using errcode = '22023', message = 'registration_reminder_health_invalid_input';
    end if;

    select sa.* into v_action from public.scheduled_actions sa where sa.id = p_action_id;
    if not found then
        raise exception using errcode = 'P0002', message = 'current_action_lease_not_found';
    end if;
    -- El orden global de este agregado: contacto -> caso -> secuencia -> accion.
    perform 1 from public.contacts c
      join public.recovery_cases rc on rc.contact_id = c.id
     where rc.id = v_action.recovery_case_id
       for update of c;
    select rc.* into strict v_case from public.recovery_cases rc
     where rc.id = v_action.recovery_case_id for update;
    select fs.* into strict v_sequence from public.followup_sequences fs
     where fs.id = v_action.followup_sequence_id for update;
    select sa.* into strict v_action from public.scheduled_actions sa where sa.id = p_action_id for update;

    -- Sin lease (null) tampoco: coalesce, para que un null no deje pasar.
    if not coalesce(
        v_action.lease_owner = p_worker_id
        and v_action.lease_generation = p_lease_generation
        and v_action.lease_expires_at > p_now
        and v_action.status in ('pending', 'deferred', 'retryable_failed'), false
    ) then
        raise exception using errcode = 'P0002', message = 'current_action_lease_not_found';
    end if;

    select policy_step into v_step
      from public.followup_policy_versions fpv
      cross join lateral jsonb_array_elements(fpv.steps) as policy_step
     where fpv.policy_key = v_action.policy_key
       and fpv.version = v_action.policy_version
       and policy_step ->> 'step_key' = v_action.step_key
     limit 1;
    if v_action.action_type <> 'no_reply_review'
       or v_sequence.reason <> 'registration_reminder'
       or jsonb_typeof(v_step -> 'registration_event_at') is distinct from 'string' then
        -- No es un recordatorio: no se toca.
        return query select 'no_es_recordatorio'::text, null::timestamptz;
        return;
    end if;

    v_event_at := (v_step ->> 'registration_event_at')::timestamptz;
    v_until := p_now + interval '1 hour';
    if v_until >= v_event_at or v_until >= v_action.expires_at then
        -- La hora siguiente ya no sirve (D-REC.9): no sale, y el caso cierra.
        update public.scheduled_actions
           set status = 'cancelled', terminal_reason = 'flow_engine_native_registration_reminder_late',
               lease_owner = null, lease_expires_at = null
         where id = p_action_id;
        update public.followup_sequences
           set status = 'completed', completion_reason = 'flow_engine_native_registration_reminder_late',
               completed_at = p_now, revision = revision + 1
         where id = v_sequence.id and status = 'active';
        update public.recovery_cases
           set status = 'cancelled', closed_at = p_now, version = version + 1
         where id = v_case.id and status in ('grace_period', 'active');
        insert into public.conversation_events (
            recovery_case_id, event_type, actor_type, related_action_id, data)
        values (v_case.id, 'followup_action_reevaluated', 'system', p_action_id,
            jsonb_build_object('decision', 'cancel',
                               'reason_code', 'flow_engine_native_registration_reminder_late',
                               'brake', p_brake, 'worker_id', p_worker_id,
                               'lease_generation', p_lease_generation,
                               'registration_reminder_health', true));
        return query select 'tarde'::text, null::timestamptz;
        return;
    end if;

    update public.scheduled_actions
       set status = 'deferred', due_at = v_until, next_attempt_at = null, terminal_reason = null,
           lease_owner = null, lease_expires_at = null
     where id = p_action_id;
    insert into public.conversation_events (
        recovery_case_id, event_type, actor_type, related_action_id, data)
    values (v_case.id, 'followup_action_reevaluated', 'system', p_action_id,
        jsonb_build_object('decision', 'defer', 'reason_code', 'registration_reminder_meta_health',
                           'brake', p_brake, 'worker_id', p_worker_id,
                           'lease_generation', p_lease_generation, 'due_at', v_until,
                           'registration_reminder_health', true));
    return query select 'diferido'::text, v_until;
end;
$function$;

comment on function public.defer_registration_reminder_for_meta_health_v1(uuid,text,bigint,timestamptz,text) is
    'own-forms-v1 «Recordatorio antes del evento» (20261128400000, R2): con la salud de Meta frenando, difiere '
    'el recordatorio de un registro una hora sin reservar intento, o lo cierra si esa hora cae despues del '
    'evento. Cualquier otra accion: no_es_recordatorio, sin tocarla. Solo service_role.';

do $roles$
declare
    v_role text;
    c_function constant text :=
        'public.defer_registration_reminder_for_meta_health_v1(uuid,text,bigint,timestamptz,text)';
    c_private constant text := 'public._flow_engine_native_registration_reminder(jsonb)';
    c_stops constant text := 'public._flow_engine_native_registration_reminder_late_stops(uuid,uuid)';
begin
    execute format('revoke all on function %s from public', c_function);
    execute format('revoke all on function %s from public', c_private);
    execute format('revoke all on function %s from public', c_stops);
    foreach v_role in array array['anon', 'authenticated', 'service_role'] loop
        if to_regrole(v_role) is not null then
            execute format('revoke all on function %s from %I', c_function, v_role);
            execute format('revoke all on function %s from %I', c_private, v_role);
            execute format('revoke all on function %s from %I', c_stops, v_role);
        end if;
    end loop;
    if to_regrole('service_role') is not null then
        execute format('grant execute on function %s to service_role', c_function);
    end if;
end;
$roles$;

commit;
