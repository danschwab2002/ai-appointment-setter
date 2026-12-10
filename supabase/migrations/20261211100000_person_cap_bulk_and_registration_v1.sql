-- person-cap-bulk-and-registration-v1: el tope por persona del nativo cuenta el
-- masivo y no toca lo que la persona pidio (G1-16, H5 del mapa «G1-15 y G1-16:
-- el masivo del lanzamiento y el tope por persona», 2026-12-10). Contrato:
-- docs/contracts/flow-engine-v2.md («El tope por persona en el nativo», v2).
--
-- Por que. El tope de 20261112230000 (E-483 C6) cuenta solo los envios del
-- motor nativo: el masivo no suma, asi que una persona de la lista de un
-- lanzamiento recibe el masivo y despues sus cuatro toques nativos. Y corta sin
-- posponer (D-C6-1): con 4 cada 120 h, a una registrada se le cerraba sin salir
-- la confirmacion o un recordatorio del evento, que es justo lo que pidio. Asi
-- no se podia dejar prendido.
--
-- Que trae:
-- 1. Dos auxiliares de nadie (security invoker, sin execute para la API ni para
--    service_role):
--    * _person_cap_phone_fingerprints(telefono): las huellas del masivo
--      (_bulk_send_fingerprint('phone', ...)) de todas las formas del telefono
--      (_whatsapp_phone_variants). La lista del masivo guarda la huella aunque
--      la purga borre el telefono.
--    * _person_cap_recent_v1(tenant, contacto, telefono, cuenta, desde, envio
--      a excluir): lo que la persona recibio desde «desde», en dos partes:
--      - los envios nativos autorizados (como hasta hoy: la persona es el
--        contacto o cualquier contacto con una identidad de WhatsApp en alguna
--        de las formas del telefono, en la cuenta si viene), SALVO los de un
--        recorrido de registro (recovery_cases.context.registration_event);
--      - el masivo: las personas de un envio de la instancia en enviado o
--        dudoso, reservadas en la ventana, por la huella del telefono.
-- 2. _flow_engine_authorize_native_tail: el bloque del tope
--    (e483_native_person_cap) no corre en un caso de registro (ni cuenta ni
--    frena la confirmacion ni el recordatorio), y cuenta con la auxiliar, o sea
--    que suma el masivo y deja de sumar el registro. Lo demas del bloque (el
--    lock por persona, la validacion, el cierre con tope_por_persona) igual.
-- 3. read_bulk_send_person_cap_v1 (nueva, solo service_role): para el masivo,
--    las personas de un envio que ya estan en el tope (las posiciones pedidas,
--    o todas las que van si no se piden), con el tope de la instancia. El motor
--    las veta por tanda (tope_por_persona) y la pagina muestra cuantas son.
-- 4. Dos indices: bulk_list_members por la huella del telefono y
--    flow_engine_request_authorizations por contacto y momento. Las dos
--    lecturas del tope los usan.
--
-- Decisiones (con su default; las revisa Dan, D-H5-1 a D-H5-6):
-- D-H5-1. Lo que «pidio la persona» es el registro a un evento: la confirmacion
--    y el recordatorio de un flujo con dispara.registro. Ni cuentan ni se
--    frenan. La palabra clave (la persona escribio la palabra) sigue contando:
--    puede mandar varios pasos comerciales y no es un aviso de algo que la
--    persona agendo.
-- D-H5-2. Del masivo cuentan enviado y dudoso (el dudoso pudo haber salido, y
--    contar de mas solo frena un mensaje comercial). Fallido y vetado no. Cuenta
--    el momento en que se reservo.
-- D-H5-3. El masivo cuenta para el tope del nativo y lo respeta: a quien ya
--    esta en el tope no se le manda el masivo (veto por tanda). El mismo envio
--    no se cuenta a si mismo.
-- D-H5-4. Los numeros son los del nativo: FLOW_ENGINE_NATIVE_PERSON_CAP_* (4
--    cada 120 h por defecto); no hay un tope aparte para el masivo.
-- D-H5-5. El masivo no toma el lock por persona del nativo: un toque nativo y
--    el masivo a la misma persona en el mismo segundo pueden pasar los dos. La
--    carrera es de segundos y el exceso es de un mensaje.
-- D-H5-6. El legado (el carrito de ATT1 en ruta motor) sigue sin contar
--    (D-C6-3): el tope del legado es otro.
--
-- Lo que no cambia. Sin FLOW_ENGINE_NATIVE_PERSON_CAP_ENABLED el bridge no
-- llama a la v2 del arranque ni a la lectura nueva: el tope no existe, igual
-- que hoy. Con el flag prendido y sin masivos ni registros, el conteo es el de
-- siempre (lo prueba validate_person_cap_bulk_and_registration).
--
-- Como: el metodo de 20261112230000, sobre la definicion VIGENTE, con un texto
-- exacto que tiene que aparecer una sola vez, la marca que no puede estar, el
-- duenio que aplica y los permisos que no cambian. Correrla dos veces aborta
-- con 55000. No toca filas.
--
-- Errores: 22023 entrada invalida; 55000 un estado que no lo permite; P0002 lo
-- que no existe.

begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

do $already$
begin
    if to_regprocedure('public._flow_engine_authorize_native_tail(uuid,uuid,public.flow_engine_runs,public.recovery_cases,public.flow_controls,timestamptz)') is null
       or to_regprocedure('public.mark_flow_engine_request_started_v2(uuid,uuid,text,bigint,timestamptz,jsonb)') is null
       or to_regprocedure('public._bulk_send_fingerprint(text,text)') is null
       or to_regprocedure('public._whatsapp_phone_variants(text)') is null
       or to_regprocedure('public._flow_store_instance(jsonb)') is null
       or to_regclass('public.bulk_send_recipients') is null
       or position('e483_native_person_cap: begin' in pg_get_functiondef(
              'public._flow_engine_authorize_native_tail(uuid,uuid,public.flow_engine_runs,public.recovery_cases,public.flow_controls,timestamptz)'::regprocedure)) = 0 then
        raise exception using errcode = '55000', message = 'person_cap_bulk_and_registration_missing';
    end if;
    if to_regprocedure('public.read_bulk_send_person_cap_v1(jsonb,uuid,integer[],jsonb,timestamptz)') is not null
       or position('person_cap_bulk_and_registration' in pg_get_functiondef(
              'public._flow_engine_authorize_native_tail(uuid,uuid,public.flow_engine_runs,public.recovery_cases,public.flow_controls,timestamptz)'::regprocedure)) > 0 then
        raise exception using errcode = '55000', message = 'person_cap_bulk_and_registration_already_applied';
    end if;
end;
$already$;

-- ===========================================================================
-- 4. Los indices.
-- ===========================================================================
create index bulk_list_members_phone_fingerprint
    on public.bulk_list_members (phone_fingerprint);
create index flow_engine_request_authorizations_contact_time
    on public.flow_engine_request_authorizations (contact_id, authorized_at);

-- ===========================================================================
-- 1. Las auxiliares.
-- ===========================================================================

-- Las huellas del masivo de todas las formas de un telefono; vacio sin telefono.
create function public._person_cap_phone_fingerprints(p_phone text)
returns text[]
language sql
stable
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
    select coalesce(array_agg(distinct public._bulk_send_fingerprint('phone', variant.phone)), '{}'::text[])
      from unnest(coalesce(public._whatsapp_phone_variants(p_phone),
                           case when p_phone ~ '^[1-9][0-9]{7,14}$' then array[p_phone] end)) as variant(phone)
     where variant.phone ~ '^[1-9][0-9]{7,14}$'
$function$;

-- Lo que la persona recibio desde p_since: los envios nativos autorizados que no son de un registro, mas el
-- masivo (enviado o dudoso) de la instancia. La persona es p_contact_id y todo contacto con una identidad de
-- WhatsApp en alguna forma de p_phone (en la cuenta p_account_id, si viene). p_exclude_send: un envio masivo que
-- no se cuenta (el que se esta mandando).
create function public._person_cap_recent_v1(
    p_tenant_ref text, p_contact_id uuid, p_phone text, p_account_id text, p_since timestamptz,
    p_exclude_send uuid)
returns integer
language sql
stable
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
    -- person_cap_bulk_and_registration (20261211100000)
    with person as (
        select p_contact_id as contact_id
         where p_contact_id is not null
        union
        select other.contact_id
          from public.channel_identities other
         where other.channel = 'whatsapp'
           and (p_account_id is null or other.account_id = p_account_id)
           and p_phone is not null
           and other.external_user_id = any(
               coalesce(public._whatsapp_phone_variants(p_phone), array[p_phone]))
    ),
    native as (
        select count(*)::integer as n
          from public.flow_engine_request_authorizations cap_row
          join public.flow_controls cap_control on cap_control.flow_id = cap_row.flow_id
         where cap_control.tenant_ref = p_tenant_ref
           and cap_row.authorized_at > p_since
           and cap_row.contact_id in (select person.contact_id from person)
           and exists (
               select 1 from public.scheduled_actions cap_action
                 join public.flow_engine_native_runs cap_native
                   on cap_native.recovery_case_id = cap_action.recovery_case_id
                 join public.recovery_cases cap_case on cap_case.id = cap_action.recovery_case_id
                where cap_action.id = cap_row.action_id
                  and cap_case.context ->> 'registration_event' is null)
    ),
    bulk as (
        select count(*)::integer as n
          from public.bulk_list_members member
          join public.bulk_lists list on list.id = member.list_id
          join public.bulk_send_recipients recipient
            on recipient.send_id = list.send_id and recipient.position = member.position
          join public.bulk_sends send on send.id = recipient.send_id
         where member.phone_fingerprint = any(public._person_cap_phone_fingerprints(p_phone))
           and send.tenant_ref = p_tenant_ref
           and send.id is distinct from p_exclude_send
           and recipient.state in ('enviado', 'dudoso')
           and recipient.reserved_at > p_since
    )
    select (select n from native) + (select n from bulk)
$function$;

do $helpers$
declare
    v_role text;
    v_signature text;
begin
    foreach v_signature in array array[
        'public._person_cap_phone_fingerprints(text)',
        'public._person_cap_recent_v1(text,uuid,text,text,timestamptz,uuid)']
    loop
        execute format('revoke all on function %s from public', v_signature);
        for v_role in
            select r.rolname from pg_roles r where r.rolname in ('anon', 'authenticated', 'service_role')
             order by r.rolname
        loop
            execute format('revoke all on function %s from %I', v_signature, v_role);
        end loop;
    end loop;
end;
$helpers$;

-- Los reemplazos por ancla: cada ancla una sola vez, la marca ninguna; despues, la marca.
create function pg_temp.person_cap_bulk_patch(
    p_signature text, p_anchors text[], p_replacements text[], p_marker text)
returns void
language plpgsql
as $function$
declare
    v_definition text;
    v_acl text;
    v_index integer;
begin
    if (select p.proowner from pg_proc p where p.oid = p_signature::regprocedure)
       is distinct from (select r.oid from pg_roles r where r.rolname = current_user) then
        raise exception using errcode = '55000', message = 'person_cap_bulk_and_registration_owner_mismatch',
            detail = p_signature;
    end if;
    v_definition := pg_get_functiondef(p_signature::regprocedure);
    if position(p_marker in v_definition) > 0 then
        raise exception using errcode = '55000', message = 'unexpected_person_cap_bulk_and_registration_definition',
            detail = p_signature || ' ' || p_marker;
    end if;
    for v_index in 1 .. array_length(p_anchors, 1) loop
        if length(v_definition) - length(replace(v_definition, p_anchors[v_index], ''))
               <> length(p_anchors[v_index]) then
            raise exception using errcode = '55000', message = 'unexpected_person_cap_bulk_and_registration_definition',
                detail = p_signature || ' ' || v_index::text;
        end if;
        v_definition := replace(v_definition, p_anchors[v_index], p_replacements[v_index]);
    end loop;
    select coalesce(p.proacl::text, '') into v_acl from pg_proc p where p.oid = p_signature::regprocedure;
    execute v_definition;
    if position(p_marker in pg_get_functiondef(p_signature::regprocedure)) = 0 then
        raise exception using errcode = '55000', message = 'person_cap_bulk_and_registration_not_replaced',
            detail = p_signature;
    end if;
    if (select coalesce(p.proacl::text, '') from pg_proc p where p.oid = p_signature::regprocedure)
       is distinct from v_acl then
        raise exception using errcode = '55000', message = 'person_cap_bulk_and_registration_acl_changed',
            detail = p_signature;
    end if;
end;
$function$;

-- ===========================================================================
-- 2. El tope en la autorizacion nativa: sin registro, con el masivo.
-- ===========================================================================
do $tail$
declare
    c_gate_anchor constant text :=
        E'        if v_person_cap is not null then\n';
    c_gate constant text :=
        E'        -- person_cap_bulk_and_registration (20261211100000): el registro a un\n'
        || E'        -- evento (la confirmacion y el recordatorio) ni cuenta ni se frena.\n'
        || E'        if v_person_cap is not null and p_case.context ->> ''registration_event'' is null then\n';
    c_count_anchor constant text :=
        E'            select count(*)::integer into v_person_cap_recent\n'
        || E'              from public.flow_engine_request_authorizations cap_row\n'
        || E'              join public.flow_controls cap_control on cap_control.flow_id = cap_row.flow_id\n'
        || E'             where cap_control.tenant_ref = p_control.tenant_ref\n'
        || E'               and cap_row.authorized_at > p_clock\n'
        || E'                   - make_interval(hours => (v_person_cap ->> ''window_hours'')::integer)\n'
        || E'               and exists (\n'
        || E'                   select 1 from public.scheduled_actions cap_action\n'
        || E'                     join public.flow_engine_native_runs cap_native\n'
        || E'                       on cap_native.recovery_case_id = cap_action.recovery_case_id\n'
        || E'                    where cap_action.id = cap_row.action_id)\n'
        || E'               and (\n'
        || E'                   cap_row.contact_id = p_case.contact_id\n'
        || E'                   or cap_row.contact_id in (\n'
        || E'                       select other.contact_id\n'
        || E'                         from public.channel_identities other\n'
        || E'                        where other.channel = ''whatsapp''\n'
        || E'                          and other.account_id = v_identity.account_id\n'
        || E'                          and other.external_user_id = any(\n'
        || E'                              coalesce(\n'
        || E'                                  public._whatsapp_phone_variants(v_identity.external_user_id),\n'
        || E'                                  array[v_identity.external_user_id]\n'
        || E'                              )\n'
        || E'                          )\n'
        || E'                   )\n'
        || E'               );\n';
    c_count constant text :=
        E'            -- person_cap_bulk_and_registration: los nativos sin los de un registro, mas el masivo.\n'
        || E'            v_person_cap_recent := public._person_cap_recent_v1(\n'
        || E'                p_control.tenant_ref, p_case.contact_id, v_identity.external_user_id,\n'
        || E'                v_identity.account_id,\n'
        || E'                p_clock - make_interval(hours => (v_person_cap ->> ''window_hours'')::integer),\n'
        || E'                null);\n';
begin
    perform pg_temp.person_cap_bulk_patch(
        'public._flow_engine_authorize_native_tail(uuid,uuid,public.flow_engine_runs,public.recovery_cases,public.flow_controls,timestamptz)',
        array[c_gate_anchor, c_count_anchor], array[c_gate, c_count], 'person_cap_bulk_and_registration');
end;
$tail$;

-- ===========================================================================
-- 3. Las personas de un masivo que ya estan en el tope.
-- ===========================================================================

-- p_person_cap = {"max_sends": N, "window_hours": H} (los rangos de la v2 del arranque). p_positions: las
-- posiciones de la lista a mirar (una tanda, hasta 500); null mira todas las que van (sin exclusion y con
-- telefono). Devuelve {"ok": true, "max_sends", "window_hours", "checked", "at_cap": [posiciones]}.
create function public.read_bulk_send_person_cap_v1(
    p_instance jsonb, p_send_id uuid, p_positions integer[], p_person_cap jsonb, p_now timestamptz default null)
returns jsonb
language plpgsql
stable
security definer
set search_path = pg_catalog, public, pg_temp
as $function$
-- person_cap_bulk_and_registration (20261211100000)
declare
    v_tenant text;
    v_ally text;
    v_list uuid;
    v_since timestamptz;
    v_max integer;
    v_checked integer;
    v_at_cap integer[];
begin
    if p_send_id is null or p_person_cap is null or jsonb_typeof(p_person_cap) <> 'object'
       or (select count(*) from jsonb_object_keys(p_person_cap)) <> 2
       or jsonb_typeof(p_person_cap -> 'max_sends') is distinct from 'number'
       or jsonb_typeof(p_person_cap -> 'window_hours') is distinct from 'number'
       or (p_person_cap ->> 'max_sends') !~ '^[0-9]{1,2}$'
       or (p_person_cap ->> 'window_hours') !~ '^[0-9]{1,3}$'
       or (p_person_cap ->> 'max_sends')::integer not between 1 and 20
       or (p_person_cap ->> 'window_hours')::integer not between 1 and 720
       or (p_positions is not null and (cardinality(p_positions) > 500
           or array_position(p_positions, null) is not null)) then
        raise exception using errcode = '22023', message = 'invalid_bulk_send_person_cap';
    end if;
    select i.o_tenant_ref, i.o_ally_ref into v_tenant, v_ally from public._flow_store_instance(p_instance) i;
    select s.list_id into v_list from public.bulk_sends s
     where s.id = p_send_id and s.tenant_ref = v_tenant and s.ally_ref = v_ally;
    if not found then
        raise exception using errcode = 'P0002', message = 'bulk_send_not_found';
    end if;
    v_max := (p_person_cap ->> 'max_sends')::integer;
    v_since := coalesce(p_now, clock_timestamp())
        - make_interval(hours => (p_person_cap ->> 'window_hours')::integer);
    select count(*)::integer,
           coalesce(array_agg(m.position order by m.position) filter (
               where public._person_cap_recent_v1(v_tenant, null, m.phone, null, v_since, p_send_id) >= v_max),
               '{}'::integer[])
      into v_checked, v_at_cap
      from public.bulk_list_members m
     where m.list_id = v_list
       and m.phone is not null
       and (case when p_positions is null then m.exclusion_reason is null
                 else m.position = any(p_positions) end);
    return jsonb_build_object('ok', true, 'max_sends', v_max,
        'window_hours', (p_person_cap ->> 'window_hours')::integer,
        'checked', v_checked, 'at_cap', to_jsonb(v_at_cap));
end;
$function$;

do $acl$
declare
    v_role text;
begin
    revoke all on function public.read_bulk_send_person_cap_v1(jsonb, uuid, integer[], jsonb, timestamptz) from public;
    for v_role in
        select r.rolname from pg_roles r where r.rolname in ('anon', 'authenticated', 'service_role')
         order by r.rolname
    loop
        execute format('revoke all on function public.read_bulk_send_person_cap_v1(jsonb, uuid, integer[], jsonb, timestamptz) from %I', v_role);
    end loop;
    if to_regrole('service_role') is not null then
        grant execute on function public.read_bulk_send_person_cap_v1(jsonb, uuid, integer[], jsonb, timestamptz)
            to service_role;
    end if;
end;
$acl$;

commit;
