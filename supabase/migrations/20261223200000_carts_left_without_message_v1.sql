-- carts-left-without-message-v1: cuatro motivos por los que un carrito con el
-- formulario bien cargado se quedaba sin mensaje.
--
-- 1. Formulario repetido. La intencion conserva el submitted_at de su primer
--    envio y la ventana de la correlacion miraba solo ese. Ahora alcanza con
--    que alguno de sus formularios caiga en la ventana. Vale para el
--    correlador portable (carrito, pago rechazado y ficha) y para la compra
--    aprobada. La ventana no cambia.
-- 2. Permiso apagado. Un evento de Hotmart con otro dato apagaba
--    activation_authorized y el carrito bueno no lo volvia a prender. Ahora lo
--    prende el carrito que coincide en mail y telefono, si el permiso de
--    WhatsApp de la intencion sigue en verdadero. El conflicto entre
--    formularios apaga los dos permisos, asi que sigue frenando.
-- 3. Mismo telefono con otro mail en el formulario, con permiso en los dos:
--    deja de ser conflicto y queda el ultimo mail. Sigue siendo conflicto si
--    el mail ya es de otra intencion viva o si cambia el telefono. Un
--    formulario con permiso limpia el conflicto que dejo un evento de Hotmart
--    si la intencion conserva el permiso de WhatsApp. El conflicto entre
--    formularios lo apaga, asi que no se limpia.
-- 4. La repeticion del flujo nativo de carrito cuenta un recorrido terminado
--    solo si su mensaje salio o pudo salir: aceptado, resultado desconocido o
--    pedido en vuelo. Un recorrido en curso sigue frenando. Los demas
--    disparadores no cambian.
--
-- Metodo: la definicion vigente con pg_get_functiondef + replace, con la
-- cantidad exacta de ocurrencias. Si otra migracion cambio alguno de esos
-- textos, aborta con 55000 y no deja nada. No toca filas: no reenvia nada
-- vencido ni reescribe intenciones que ya estaban en conflicto.
--
-- Johanna no cambia: correlate_hotmart_purchase_intent y
-- admit_observed_lead_precheckout quedan como estaban.

begin;

set local lock_timeout = '5s';
set local statement_timeout = '30s';

create function public._purchase_intent_submitted_between(
    p_purchase_intent_id uuid,
    p_first_submitted_at timestamptz,
    p_from timestamptz,
    p_to timestamptz
)
returns boolean
language sql
stable
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
    select p_first_submitted_at between p_from and p_to
        or exists (
            select 1
            from public.purchase_intent_submissions link
            join public.precheckout_submissions submission
              on submission.id = link.submission_id
            where link.purchase_intent_id = p_purchase_intent_id
              and (submission.canonical_payload ->> 'submitted_at')::timestamptz
                  between p_from and p_to
        )
$function$;

create function public._flow_engine_case_may_have_sent(p_recovery_case_id uuid)
returns boolean
language sql
stable
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
    select exists (
        select 1
        from public.scheduled_actions action_row
        left join public.followup_delivery_attempts attempt
          on attempt.action_id = action_row.id
        where action_row.recovery_case_id = p_recovery_case_id
          and (
              action_row.status in ('accepted_by_chatwoot', 'delivery_unknown')
              or attempt.phase = 'request_started'
              or attempt.outcome = 'accepted_by_chatwoot'
              or attempt.reconciliation_resolution = 'accepted_by_chatwoot'
              or (attempt.outcome = 'delivery_unknown'
                  and attempt.reconciliation_resolution is distinct from 'not_applied')
          )
    )
$function$;

-- Ninguna de las dos es un punto de entrada: las usan las funciones de abajo.
revoke all on function public._purchase_intent_submitted_between(uuid, timestamptz, timestamptz, timestamptz) from public;
revoke all on function public._flow_engine_case_may_have_sent(uuid) from public;
do $roles$
declare
    v_role text;
begin
    foreach v_role in array array['anon', 'authenticated', 'service_role'] loop
        if to_regrole(v_role) is not null then
            execute format('revoke all on function public._purchase_intent_submitted_between(uuid,timestamptz,timestamptz,timestamptz) from %I', v_role);
            execute format('revoke all on function public._flow_engine_case_may_have_sent(uuid) from %I', v_role);
        end if;
    end loop;
end;
$roles$;

-- Reemplaza en la definicion vigente exactamente p_count veces, o aborta.
create function pg_temp.replace_exactly(
    p_definition text,
    p_old text,
    p_new text,
    p_count integer
)
returns text
language plpgsql
as $function$
begin
    if p_definition is null
       or length(p_definition) - length(replace(p_definition, p_old, ''))
          <> p_count * length(p_old) then
        raise exception using errcode = '55000',
            message = 'carts_left_without_message_unexpected_definition',
            detail = p_old;
    end if;
    return replace(p_definition, p_old, p_new);
end;
$function$;

do $patch$
declare
    v_definition text;
begin
    -- Puntos 1 y 2: el correlador portable.
    v_definition := pg_get_functiondef(
        'public._correlate_portable_hotmart_purchase_intent(uuid)'::regprocedure);
    v_definition := pg_temp.replace_exactly(v_definition,
        $old$and intent.submitted_at >= v_observed_at - v_scope.max_lookback
          and intent.submitted_at <= v_observed_at$old$,
        $new$and public._purchase_intent_submitted_between(
              intent.id, intent.submitted_at,
              v_observed_at - v_scope.max_lookback, v_observed_at)$new$,
        3);
    v_definition := pg_temp.replace_exactly(v_definition,
        $old$set current_classification = 'confirmed_abandonment',$old$,
        $new$set current_classification = 'confirmed_abandonment',
                -- carts_left_without_message: el carrito exacto vuelve a prender el permiso.
                activation_authorized = activation_authorized or (
                    v_event_type = 'PURCHASE_OUT_OF_SHOPPING_CART'
                    and v_matched_by = 'email_and_phone'
                    and whatsapp_contact_authorized),$new$,
        1);
    execute v_definition;

    -- Punto 1: la compra aprobada.
    v_definition := pg_get_functiondef(
        'public.admit_portable_hotmart_purchase_approved(text,text,integer,text,jsonb,text,text)'::regprocedure);
    v_definition := pg_temp.replace_exactly(v_definition,
        $old$and intent.submitted_at >= v_approved_at - v_policy.max_lookback
      and intent.submitted_at <= v_approved_at$old$,
        $new$and public._purchase_intent_submitted_between( -- carts_left_without_message
          intent.id, intent.submitted_at,
          v_approved_at - v_policy.max_lookback, v_approved_at)$new$,
        3);
    execute v_definition;

    -- Punto 3: el formulario.
    v_definition := pg_get_functiondef(
        'public.admit_portable_observed_lead_precheckout(text,text,integer,text,jsonb,jsonb)'::regprocedure);
    v_definition := pg_temp.replace_exactly(v_definition,
        $old$    if v_purchase_intent_id is null then
        insert into public.purchase_intents ($old$,
        $new$    -- carts_left_without_message: un formulario con permiso limpia el conflicto
    -- que dejo un evento de Hotmart, si la intencion conserva el permiso.
    if v_contact_authorized then
        update public.purchase_intents
        set current_classification = null
        where id = v_purchase_intent_id
          and current_classification = 'identity_conflict'
          and whatsapp_contact_authorized;
    end if;

    -- carts_left_without_message: mismo telefono y otro mail, con permiso en
    -- los dos formularios, queda el ultimo mail.
    if v_email_intent_id is null
       and v_phone_intent_id is not null
       and v_contact_authorized then
        update public.purchase_intents
        set normalized_email = v_email
        where id = v_phone_intent_id
          and whatsapp_contact_authorized
          and current_classification is distinct from 'identity_conflict';
    end if;

    if v_purchase_intent_id is null then
        insert into public.purchase_intents ($new$,
        1);
    execute v_definition;

    -- Punto 4: la repeticion del carrito en el motor nativo.
    v_definition := pg_get_functiondef(
        'public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamp with time zone,bigint,bigint,text)'::regprocedure);
    v_definition := pg_temp.replace_exactly(v_definition,
        $old$                or v_after is null
                or run.started_at > p_moment - v_after * interval '1 minute')$old$,
        $new$                or ((v_after is null
                     or run.started_at > p_moment - v_after * interval '1 minute')
                    -- carts_left_without_message: un carrito sin mensaje no frena.
                    and (public._flow_engine_native_trigger(v_definition.definition) is distinct from 'carrito'
                         or public._flow_engine_case_may_have_sent(rc.id))))$new$,
        1);
    execute v_definition;
end;
$patch$;

drop function pg_temp.replace_exactly(text, text, text, integer);

commit;
