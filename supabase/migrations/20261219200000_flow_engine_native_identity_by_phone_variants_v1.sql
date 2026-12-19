-- flow-engine-native-identity-by-phone-variants-v1: el arranque nativo busca
-- la identidad de WhatsApp de la persona por las dos formas del movil antes de
-- crear otra.
--
-- Por que. El mismo movil llega con dos formas: el wa_id de WhatsApp y Hotmart
-- traen 521 + 10 o 52 + 10 en Mexico, 549 + 10 o 54 + 10 en Argentina, segun
-- la fuente (20261001000100 lo documenta y suma _whatsapp_phone_variants). La
-- admision nativa (_flow_engine_admit_native_flow, 20261024000200) buscaba la
-- identidad solo por external_user_id = p_destination. Medido en Vanessa
-- (19/12, lectura): una prueba de entrada por WhatsApp creo la identidad
-- 8d799cc4 con 521... y la conversacion 4; el carrito de Hotmart trajo 52... y
-- el arranque creo otra identidad (29c74cba), sin conversacion. El envio
-- resolvio el contacto de Chatwoot por las dos formas y entro en la
-- conversacion 4, y la aceptacion choco con el indice unico del puntero de
-- conversacion (23505): el caso quedo trabado, sin seguimientos, y todo
-- carrito nuevo de esa persona contesta ya_en_curso.
--
-- Que cambia. Un reemplazo contado sobre la definicion VIGENTE de
-- _flow_engine_admit_native_flow, en la busqueda de la identidad: ademas de la
-- del numero exacto (de cualquier contacto, como hoy), entran las de la otra
-- forma del movil (_whatsapp_phone_variants) que sean del mismo contacto,
-- esten activas y no tengan otra bandeja en metadata.inbox_id. De las que
-- entran se queda con una, en este orden: del mismo contacto, activa, de la
-- bandeja del flujo, con conversacion (external_conversation_id), la del
-- numero exacto, la mas vieja. Si no hay ninguna crea la identidad con el
-- numero del evento, como hoy.
--
-- Lo que no cambia. Una identidad de la otra forma que es de OTRO contacto no
-- entra: el arranque sigue como hoy (crea la del numero exacto, o con la del
-- numero exacto de otro contacto aborta con channel_identity_contact_mismatch,
-- que 20261125000100 convierte en no_entra:identidad_de_otro_contacto). Atar
-- contactos es del correlador. Los chequeos de despues (contacto, estado y
-- bandeja de la identidad elegida) y todo lo demas del arranque quedan iguales:
-- el destino del evento se sigue pasando igual a la audiencia, el tope por
-- persona y el freno de bajas. Los otros arranques (palabra clave, audiencia,
-- formularios) y los planificadores del legado no se tocan; para ellos queda la
-- red de 20261219100000.
--
-- Lo que no hace: no crea funciones ni roles, no cambia permisos ni atributos
-- (create or replace conserva el ACL), no toca filas. Correrla dos veces aborta
-- con 55000 sin cambiar nada.

begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

do $already$
begin
    if to_regprocedure('public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamp with time zone,bigint,bigint,text)') is null then
        raise exception using errcode = '55000', message = 'flow_engine_native_identity_variants_function_missing',
            detail = 'public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamp with time zone,bigint,bigint,text)';
    end if;
    if position('flow_engine_native_identity_by_phone_variants'
                in pg_get_functiondef('public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamp with time zone,bigint,bigint,text)'::regprocedure)) > 0 then
        raise exception using errcode = '55000', message = 'flow_engine_native_identity_variants_already_applied',
            detail = 'public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamp with time zone,bigint,bigint,text)';
    end if;
end;
$already$;

create function pg_temp.flow_engine_native_identity_variants_patch(
    p_signature text, p_anchor text, p_replacement text, p_marker text)
returns void
language plpgsql
as $function$
declare
    v_definition text;
begin
    if to_regprocedure(p_signature) is null then
        raise exception using errcode = '55000', message = 'flow_engine_native_identity_variants_function_missing',
            detail = p_signature;
    end if;
    if to_regprocedure('public._whatsapp_phone_variants(text)') is null then
        raise exception using errcode = '55000', message = 'flow_engine_native_identity_variants_function_missing',
            detail = 'public._whatsapp_phone_variants(text)';
    end if;
    if (select p.proowner from pg_proc p where p.oid = p_signature::regprocedure)
       is distinct from (select r.oid from pg_roles r where r.rolname = current_user) then
        raise exception using errcode = '55000', message = 'flow_engine_native_identity_variants_owner_mismatch',
            detail = p_signature;
    end if;
    v_definition := pg_get_functiondef(p_signature::regprocedure);
    if position(p_marker in v_definition) > 0 then
        raise exception using errcode = '55000', message = 'flow_engine_native_identity_variants_already_applied',
            detail = p_signature;
    end if;
    if length(v_definition) - length(replace(v_definition, p_anchor, '')) <> length(p_anchor) then
        raise exception using errcode = '55000', message = 'unexpected_flow_engine_native_identity_variants_definition',
            detail = p_signature;
    end if;
    execute replace(v_definition, p_anchor, p_replacement);
    if position(p_marker in pg_get_functiondef(p_signature::regprocedure)) = 0 then
        raise exception using errcode = '55000', message = 'flow_engine_native_identity_variants_not_replaced',
            detail = p_signature;
    end if;
end;
$function$;

select pg_temp.flow_engine_native_identity_variants_patch(
    'public._flow_engine_admit_native_flow(public.flow_controls,public.webhook_events,uuid,text,timestamp with time zone,bigint,bigint,text)',
    $anchor$    select identity_row.* into v_identity
      from public.channel_identities identity_row
     where identity_row.channel = 'whatsapp' and identity_row.account_id = v_account
       and identity_row.external_user_id = p_destination
     for update;
$anchor$,
    $replacement$    -- flow_engine_native_identity_by_phone_variants: begin
    -- La del numero exacto (de cualquier contacto, como antes) o la de la otra
    -- forma del movil (52/521, 54/549) del mismo contacto, activa y de esta
    -- bandeja; primero la que ya tiene conversacion (20261219200000).
    select identity_row.* into v_identity
      from public.channel_identities identity_row
     where identity_row.channel = 'whatsapp' and identity_row.account_id = v_account
       and (identity_row.external_user_id = p_destination
            or (identity_row.external_user_id
                    = any(coalesce(public._whatsapp_phone_variants(p_destination), array[]::text[]))
                and identity_row.contact_id = p_contact_id
                and identity_row.identity_status = 'active'
                and (not identity_row.metadata ? 'inbox_id'
                     or identity_row.metadata ->> 'inbox_id' = p_inbox_id::text)))
     order by (identity_row.contact_id = p_contact_id) desc,
              (identity_row.identity_status = 'active') desc,
              (not identity_row.metadata ? 'inbox_id'
               or identity_row.metadata ->> 'inbox_id' = p_inbox_id::text) desc,
              (identity_row.external_conversation_id is not null) desc,
              (identity_row.external_user_id = p_destination) desc,
              identity_row.created_at, identity_row.id
     limit 1
     for update;
    -- flow_engine_native_identity_by_phone_variants: end
$replacement$,
    'flow_engine_native_identity_by_phone_variants');

commit;
