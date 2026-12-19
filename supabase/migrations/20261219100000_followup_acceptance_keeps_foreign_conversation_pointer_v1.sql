-- followup-acceptance-keeps-foreign-conversation-pointer-v1: la aceptacion de
-- un toque no le roba el puntero de conversacion a otra identidad; si otra lo
-- tiene, el toque se acepta igual y el puntero se queda donde esta.
--
-- Por que. El mismo movil queda guardado en dos formas (Mexico 52 + 10 contra
-- 521 + 10; Argentina 54 contra 549). Medido en Vanessa (19/12, lectura): una
-- prueba de entrada por WhatsApp creo la identidad 8d799cc4 con 521... y le
-- puso external_conversation_id = '4'. Despues un carrito de Hotmart trajo
-- 52...; el arranque nativo busco la identidad solo por numero exacto y creo
-- otra (29c74cba), sin conversacion. El envio resolvio el contacto de Chatwoot
-- por las dos formas (bridge.messaging.resolve_first_touch_recipient) y entro
-- en la conversacion 4. record_and_finalize_followup_acceptance le puso '4' a
-- la identidad nueva y choco con channel_identities_conversation_unique_idx
-- (23505 -> HTTP 409 -> acceptance_finalization_failed en el worker): el
-- primer mensaje salio, el intento quedo delivery_unknown, el caso sin
-- seguimientos y todo carrito nuevo de esa persona contesta ya_en_curso. Le
-- pasa a toda persona que escribio antes al WhatsApp y despues abandona el
-- carrito o le rechazan el pago, por cualquier planificador que cree una
-- identidad aparte (el arranque nativo lo arregla 20261219200000; esta es la
-- red para el resto).
--
-- Por que no se le saca el puntero a la otra identidad. ADR-0008 dice que el
-- puntero no es autoridad del motor de seguimiento, y para el motor es cierto:
-- el contexto, la reevaluacion y esta misma aceptacion leen la conversacion del
-- caso. Pero la emision del enlace de pago del entrante si lo lee como
-- autoridad: reserve_portable_checkout_issuance_v2, ..._for_funnel_v1,
-- ..._for_offer_v1, reserve_chatwoot_checkout_issuance_v2,
-- authorize_chatwoot_checkout_issuance_v2 y get_chatwoot_payment_link_candidate
-- exigen que la identidad del caso comercial tenga external_conversation_id =
-- la conversacion de Chatwoot, y si no devuelven blocked_identity. El caso
-- comercial de la conversacion 4 es el de la identidad que escribio (la
-- admision entrante ya existe y no se rehace), asi que sacarle el puntero
-- dejaba al agente sin poder mandar el enlace justo cuando la persona contesta
-- el mensaje de recuperacion. La admision entrante tampoco roba el puntero
-- (inbound_external_conversation_owned_by_another_identity): esta migracion
-- hace lo mismo del lado de la aceptacion.
--
-- Que cambia. Un reemplazo contado sobre la definicion VIGENTE de
-- record_and_finalize_followup_acceptance (20260805000300; 20260809000100 y
-- 20260812000100 solo le cambian atributos y permisos), en el bloque que
-- estampa el puntero en la identidad del caso: el update va en una
-- subtransaccion; si choca con uno de los dos indices unicos del puntero
-- (channel_identities_conversation_unique_idx o
-- channel_identities_external_conversation_unique_idx), el puntero se queda en
-- la identidad que lo tiene y se deja un conversation_events
-- channel_identity_conversation_pointer_kept en el caso, con la conversacion de
-- Chatwoot, la identidad del caso y la que conserva el puntero. Despues sigue
-- igual que hoy: busca o crea la conversacion del caso bajo su propia identidad
-- (conversations_chatwoot_external_id_idx es por identidad, asi que entra) y
-- la ata al caso y a la secuencia.
--
-- Lo que no cambia. Sin conflicto, el puntero avanza como hoy (ultima
-- escritura, ADR-0008). Cualquier otro error del update se levanta igual. Los
-- guards case_conversation_mismatch, sequence_conversation_mismatch y
-- canonical_message_mismatch quedan. No toca la conversacion ni el caso
-- comercial de la otra identidad, ni la admision entrante, ni la emision del
-- enlace.
--
-- Lo que no hace: no crea funciones ni roles, no cambia permisos ni atributos
-- (create or replace conserva el ACL, el security definer y el search_path),
-- no toca filas. Correrla dos veces aborta con 55000 sin cambiar nada.

begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

do $already$
begin
    if to_regprocedure('public.record_and_finalize_followup_acceptance(uuid,uuid,text,bigint,text,text,text,timestamp with time zone)') is null then
        raise exception using errcode = '55000', message = 'followup_acceptance_keeps_pointer_function_missing',
            detail = 'public.record_and_finalize_followup_acceptance(uuid,uuid,text,bigint,text,text,text,timestamp with time zone)';
    end if;
    if position('followup_acceptance_keeps_foreign_conversation_pointer'
                in pg_get_functiondef('public.record_and_finalize_followup_acceptance(uuid,uuid,text,bigint,text,text,text,timestamp with time zone)'::regprocedure)) > 0 then
        raise exception using errcode = '55000', message = 'followup_acceptance_keeps_pointer_already_applied',
            detail = 'public.record_and_finalize_followup_acceptance(uuid,uuid,text,bigint,text,text,text,timestamp with time zone)';
    end if;
end;
$already$;

create function pg_temp.followup_acceptance_keeps_pointer_patch(
    p_signature text, p_anchor text, p_replacement text, p_marker text)
returns void
language plpgsql
as $function$
declare
    v_definition text;
begin
    if to_regprocedure(p_signature) is null then
        raise exception using errcode = '55000', message = 'followup_acceptance_keeps_pointer_function_missing',
            detail = p_signature;
    end if;
    if (select p.proowner from pg_proc p where p.oid = p_signature::regprocedure)
       is distinct from (select r.oid from pg_roles r where r.rolname = current_user) then
        raise exception using errcode = '55000', message = 'followup_acceptance_keeps_pointer_owner_mismatch',
            detail = p_signature;
    end if;
    v_definition := pg_get_functiondef(p_signature::regprocedure);
    if position(p_marker in v_definition) > 0 then
        raise exception using errcode = '55000', message = 'followup_acceptance_keeps_pointer_already_applied',
            detail = p_signature;
    end if;
    if length(v_definition) - length(replace(v_definition, p_anchor, '')) <> length(p_anchor) then
        raise exception using errcode = '55000', message = 'unexpected_followup_acceptance_keeps_pointer_definition',
            detail = p_signature;
    end if;
    execute replace(v_definition, p_anchor, p_replacement);
    if position(p_marker in pg_get_functiondef(p_signature::regprocedure)) = 0 then
        raise exception using errcode = '55000', message = 'followup_acceptance_keeps_pointer_not_replaced',
            detail = p_signature;
    end if;
end;
$function$;

select pg_temp.followup_acceptance_keeps_pointer_patch(
    'public.record_and_finalize_followup_acceptance(uuid,uuid,text,bigint,text,text,text,timestamp with time zone)',
    $anchor$    if v_identity.external_conversation_id is distinct from p_external_conversation_id then
        update public.channel_identities
        set external_conversation_id = p_external_conversation_id,
            updated_at = p_now
        where id = v_identity.id
        returning * into strict v_identity;
    end if;
$anchor$,
    $replacement$    if v_identity.external_conversation_id is distinct from p_external_conversation_id then
        -- followup_acceptance_keeps_foreign_conversation_pointer: begin
        -- Si otra identidad de la misma cuenta ya tiene este puntero (el mismo
        -- movil guardado en la otra forma, 52/521 o 54/549), se queda ahi: la
        -- emision del enlace del entrante lo lee como autoridad. El toque se
        -- acepta igual sobre la conversacion del caso (20261219100000).
        declare
            v_pointer_constraint text;
            v_pointer_owner_id uuid;
        begin
            begin
                update public.channel_identities
                set external_conversation_id = p_external_conversation_id,
                    updated_at = p_now
                where id = v_identity.id
                returning * into strict v_identity;
            exception when unique_violation then
                get stacked diagnostics v_pointer_constraint = constraint_name;
                if v_pointer_constraint is null or v_pointer_constraint not in (
                    'channel_identities_conversation_unique_idx',
                    'channel_identities_external_conversation_unique_idx') then
                    raise;
                end if;
                select other_identity.id into v_pointer_owner_id
                from public.channel_identities other_identity
                where other_identity.channel = v_identity.channel
                  and other_identity.account_id = v_identity.account_id
                  and other_identity.external_conversation_id = p_external_conversation_id
                  and other_identity.id <> v_identity.id;
                insert into public.conversation_events (
                    recovery_case_id, event_type, actor_type, related_action_id, data
                ) values (
                    v_case.id, 'channel_identity_conversation_pointer_kept', 'system', p_action_id,
                    jsonb_build_object(
                        'chatwoot_conversation_id', p_external_conversation_id,
                        'case_channel_identity_id', v_identity.id,
                        'pointer_channel_identity_id', v_pointer_owner_id,
                        'attempt_id', p_attempt_id
                    )
                );
            end;
        end;
        -- followup_acceptance_keeps_foreign_conversation_pointer: end
    end if;
$replacement$,
    'followup_acceptance_keeps_foreign_conversation_pointer');

commit;
