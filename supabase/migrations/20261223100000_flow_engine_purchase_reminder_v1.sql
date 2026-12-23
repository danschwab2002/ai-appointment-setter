-- purchase-reminder-v1 (DAN-272): un recordatorio despues del mensaje de la compra.
--
-- Por que. Un flujo nativo de la compra mandaba un solo mensaje: la forma
-- (_flow_engine_native_steps) tenia una sola ranura y
-- _flow_engine_native_unsupported no abria mas. Con FLOW_ENGINE_PURCHASE_REMINDER_ENABLED
-- (apagado por defecto) el bridge deja publicar un segundo mensaje, y solo uno.
-- La regla 17 (decision de Dan del 2026-10-15: la compra da permiso para un solo
-- mensaje de utilidad) sigue entera sin el flag; prenderlo es decision de Dan.
--
-- Que cambia:
--   1. _flow_engine_native_steps: nativo:compra suma la ranura native_touch_2,
--      con nombre y producto. Un flujo de un mensaje compila igual que antes.
--   2. _flow_engine_native_unsupported: la compra abre hasta dos envios, con las
--      reglas de los varios toques (salida contesta escrita, espera entre los
--      dos, sin boton en el segundo ni espera al final). Tres no.
--   3. _portable_case_purchase_stop_reason: un recorrido de compra con dos
--      envios se corta si la transaccion tiene despues un reembolso, un
--      contracargo o una disputa (purchase_reversed). Con un envio, como antes.
--
-- Lo que no cambia: ningun flujo publicado de la compra tiene dos envios (la base
-- y el validador los rechazaban). El toque siguiente sale solo con el flag del
-- bridge; sin el, cierra sin mandarse.
--
-- Como: texto exacto sobre la definicion vigente, una sola vez; correrla dos
-- veces aborta con 55000.

begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

create function pg_temp.purchase_reminder_patch(p_signature text, p_old text, p_new text, p_mark text)
returns void
language plpgsql
as $patch$
declare
    v_text text := pg_get_functiondef(p_signature::regprocedure);
begin
    if position(p_mark in v_text) > 0 or length(v_text) - length(replace(v_text, p_old, '')) <> length(p_old) then
        raise exception using errcode = '55000', message = 'unexpected_purchase_reminder_definition',
            detail = p_signature;
    end if;
    execute replace(v_text, p_old, p_new);
end;
$patch$;

select pg_temp.purchase_reminder_patch(
    'public._flow_engine_native_steps(text)',
    E'        when \'nativo:compra\' then\n'
    || E'            \'[{"step_key": "first_contact", "coupon_ordinal": null, "variables": ["nombre", "producto"], "texto_fijo": true, "variables_de": ["nombre", "producto"], "coupon_variables": null}]\'::jsonb\n',
    E'        -- purchase_reminder_steps: el mensaje de la compra y su recordatorio.\n'
    || E'        when \'nativo:compra\' then\n'
    || E'            \'[{"step_key": "first_contact", "coupon_ordinal": null, "variables": ["nombre", "producto"], "texto_fijo": true, "variables_de": ["nombre", "producto"], "coupon_variables": null}, {"step_key": "native_touch_2", "coupon_ordinal": null, "variables": ["nombre", "producto"], "texto_fijo": true, "variables_de": ["nombre", "producto"], "coupon_variables": null}]\'::jsonb\n',
    'purchase_reminder_steps');

select pg_temp.purchase_reminder_patch(
    'public._flow_engine_native_unsupported(jsonb)',
    E'\'palabra_clave\' /* flow_engine_keyword_trigger_multitouch */)',
    E'\'palabra_clave\' /* flow_engine_keyword_trigger_multitouch */, \'compra\' /* purchase_reminder_multitouch */)',
    'purchase_reminder_multitouch');

select pg_temp.purchase_reminder_patch(
    'public._flow_engine_native_unsupported(jsonb)',
    E'        -- e483_native_multitouch: begin (20261112210000)\n',
    E'        -- purchase_reminder_limit: la compra, a lo sumo el mensaje y un recordatorio.\n'
    || E'        when public._flow_engine_native_trigger(p_definition) = \'compra\'\n'
    || E'             and (select count(*) from jsonb_array_elements(case when jsonb_typeof(p_definition -> \'pasos\') = \'array\'\n'
    || E'                                                                then p_definition -> \'pasos\' else \'[]\'::jsonb end) step(value)\n'
    || E'                   where jsonb_typeof(step.value) = \'object\' and step.value ? \'plantilla\') > 2 then \'motor_nativo:forma\'\n'
    || E'        -- e483_native_multitouch: begin (20261112210000)\n',
    'purchase_reminder_limit');

create function public._flow_engine_native_purchase_reminder_stop(p_case_id uuid)
returns text
language sql
stable
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
    select 'purchase_reversed'::text
      from public.recovery_cases rc
      join public.flow_engine_native_runs native
        on native.recovery_case_id = rc.id and native.trigger_event = 'compra'
      join public.flow_engine_runs run on run.recovery_case_id = rc.id
      join public.flow_definitions d on d.flow_id = run.flow_id and d.version = run.version
      join public.webhook_events purchase on purchase.id = rc.abandonment_event_id
      join public.webhook_events reversal
        on reversal.source = 'hotmart'
       and reversal.event_type in ('PURCHASE_REFUNDED', 'PURCHASE_CHARGEBACK', 'PURCHASE_PROTEST')
       and reversal.payload #>> '{data,purchase,transaction}' = purchase.payload #>> '{data,purchase,transaction}'
     where rc.id = p_case_id
       and nullif(purchase.payload #>> '{data,purchase,transaction}', '') is not null
       and (select count(*) from jsonb_array_elements(d.definition -> 'pasos') step(value)
             where step.value ? 'plantilla') > 1
     limit 1
$function$;

select pg_temp.purchase_reminder_patch(
    'public._portable_case_purchase_stop_reason(uuid)',
    E'    select binding.* into v_binding\n',
    E'    -- purchase_reminder_reversal: la compra reembolsada corta el recordatorio.\n'
    || E'    if public._flow_engine_native_purchase_reminder_stop(p_case_id) is not null then\n'
    || E'        return \'purchase_reversed\';\n'
    || E'    end if;\n\n'
    || E'    select binding.* into v_binding\n',
    'purchase_reminder_reversal');

revoke all on function public._flow_engine_native_purchase_reminder_stop(uuid) from public;
do $acl$
declare
    v_role text;
begin
    foreach v_role in array array['anon', 'authenticated', 'service_role'] loop
        if to_regrole(v_role) is not null then
            execute format('revoke all on function public._flow_engine_native_purchase_reminder_stop(uuid) from %I', v_role);
        end if;
    end loop;
end;
$acl$;

do $check$
begin
    if jsonb_array_length(public._flow_engine_native_steps('nativo:compra')) <> 2 then
        raise exception using errcode = '55000', message = 'purchase_reminder_not_applied';
    end if;
end;
$check$;

commit;
