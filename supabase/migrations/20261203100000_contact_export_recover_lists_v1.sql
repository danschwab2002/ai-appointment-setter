-- contact-export-v1.1: las listas para ir a buscar (P2 / R5 del diseno del
-- lanzamiento operado desde el AE, 2026-12-02). Contrato:
-- docs/contracts/contact-export-v1.md, «Las listas para ir a buscar».
--
-- El reporte al equipo del OS (reporte_equipo.py) dice cuantos carritos
-- abandonados y pagos rechazados hay que ir a buscar a mano. Esta migracion da
-- la lista: el filtro `lista` de la exportacion (`carrito_sin_contacto` o
-- `pago_rechazado`) con una ventana, sobre los eventos de Hotmart de la base de
-- la instancia. La clasificacion (quien entra) la hace el bridge con la misma
-- regla que el reporte; aca solo se leen los eventos con lo que hace falta para
-- clasificarlos.
--
-- 1. La tabla contact_exports acepta un segundo juego de columnas (nombre,
--    telefono, email, producto, oferta, cuando, motivo, baja, conversacion),
--    solo para un pedido con `lista`. El juego de siempre no cambia.
-- 2. create_contact_export_v1 se reescribe para eso y nada mas: un pedido sin
--    `lista` se valida igual que antes (mismas columnas, mismos topes, mismo
--    limite por hora); uno con `lista` exige el juego nuevo.
-- 3. Una funcion interna, de nadie:
--    * _contact_export_recover_events: los eventos de Hotmart de la ventana
--      (PURCHASE_OUT_OF_SHOPPING_CART o PURCHASE_CANCELED), cada uno con la
--      clave de persona del reporte (md5 del mail, o de los ultimos 10 digitos
--      del telefono, o del id), los datos del comprador, el producto, la oferta,
--      el estado del procesamiento, el caso y si tuvo un toque aceptado, si hay
--      una accion viva (los estados vivos de scheduled_actions: pending,
--      deferred, retryable_failed y delivery_unknown, los del indice
--      scheduled_actions_one_live_per_sequence_idx), el numero de conversacion, la primera compra aprobada
--      despues (mismo mail o mismos ultimos 10 digitos), el motivo del rechazo
--      y su clase (payment_failure_refusal_kind), y la baja. Supone una base
--      por instancia, como el resto de la exportacion: webhook_events no lleva
--      tenant_ref.
-- 4. Una funcion del bridge (service_role) y una de la pagina
--    (flow_change_approver, con la sesion, solo con el pedido pendiente):
--    read_contact_export_recover_v1 y approver_read_contact_export_recover_v1.
--
-- Nadie la usa hasta que el bridge con la exportacion prendida
-- (CONTACT_EXPORT_ENABLED) reciba un pedido con `lista`. Correrla dos veces
-- aborta con 55000 sin cambiar nada.
--
-- La ventana de una lista es de 31 dias como maximo.
--
-- Errores: 22023 entrada invalida, P0002 lo que no existe, 28000 la sesion.

begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

do $already$
begin
    if to_regclass('public.contact_exports') is null
       or to_regprocedure('public.create_contact_export_v1(jsonb,jsonb)') is null
       or to_regprocedure('public._flow_store_instance(jsonb)') is null
       or to_regprocedure('public._flow_approval_session_actor(text,text,text)') is null
       or to_regprocedure('public._whatsapp_phone_canonical(text)') is null
       or to_regprocedure('public.payment_failure_refusal_kind(text,text)') is null
       or to_regclass('public.webhook_events') is null
       or to_regclass('public.recovery_cases') is null
       or to_regclass('public.recovery_case_events') is null
       or to_regclass('public.scheduled_actions') is null
       or to_regclass('public.followup_delivery_attempts') is null
       or to_regclass('public.conversations') is null
       or to_regclass('public.commercial_ally_payment_failure_details') is null
       or not exists (select 1 from pg_constraint
                       where conrelid = 'public.contact_exports'::regclass
                         and conname = 'contact_exports_columns_check') then
        raise exception using errcode = '55000', message = 'contact_export_recover_prerequisite_missing';
    end if;
    if to_regprocedure('public._contact_export_recover_events(text,timestamp with time zone,timestamp with time zone,integer)')
       is not null then
        raise exception using errcode = '55000', message = 'contact_export_recover_already_applied';
    end if;
end;
$already$;

-- ===========================================================================
-- 1. Las columnas.
-- ===========================================================================

alter table public.contact_exports drop constraint contact_exports_columns_check;
alter table public.contact_exports add constraint contact_exports_columns_check check (
    cardinality(columns) between 1 and 9 and array_position(columns, null) is null
    and (columns <@ array['nombre', 'telefono', 'email', 'etiquetas', 'compro', 'ultimo_formulario', 'pais', 'baja',
                          'productos']::text[]
         or columns <@ array['nombre', 'telefono', 'email', 'producto', 'oferta', 'cuando', 'motivo', 'baja',
                             'conversacion']::text[]));

-- ===========================================================================
-- 2. El pedido. Igual que 20261126300000 salvo el juego de columnas: sin
--    `lista`, el de siempre; con `lista`, el de las listas para ir a buscar.
-- ===========================================================================

create or replace function public.create_contact_export_v1(p_instance jsonb, p_export jsonb)
returns jsonb
language plpgsql
volatile
security definer
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_instance record;
    v_columns text[];
    v_allowed text[];
    v_id uuid;
    v_expires timestamptz;
begin
    v_instance := public._flow_store_instance(p_instance);
    if jsonb_typeof(p_export) is distinct from 'object'
       or not (p_export ?& array['filters', 'columns', 'matched_count', 'requested_by'])
       or exists (select 1 from jsonb_object_keys(p_export) k
                   where k not in ('filters', 'columns', 'matched_count', 'requested_by'))
       or jsonb_typeof(p_export -> 'filters') is distinct from 'object'
       or jsonb_typeof(p_export -> 'columns') is distinct from 'array'
       or jsonb_typeof(p_export -> 'matched_count') is distinct from 'number'
       or not coalesce(p_export ->> 'requested_by' ~ '^[UW][A-Z0-9]{8,20}$', false)
       or exists (select 1 from jsonb_array_elements(p_export -> 'columns') e where jsonb_typeof(e) <> 'string') then
        raise exception using errcode = '22023', message = 'contact_export_invalid';
    end if;
    if (p_export ->> 'matched_count') !~ '^[0-9]{1,5}$' or (p_export ->> 'matched_count')::integer > 20000 then
        raise exception using errcode = '22023', message = 'contact_export_invalid';
    end if;
    if (p_export -> 'filters') ? 'lista' then
        if (p_export #>> '{filters,lista}') is null
           or (p_export #>> '{filters,lista}') not in ('carrito_sin_contacto', 'pago_rechazado') then
            raise exception using errcode = '22023', message = 'contact_export_invalid';
        end if;
        v_allowed := array['nombre', 'telefono', 'email', 'producto', 'oferta', 'cuando', 'motivo', 'baja',
                           'conversacion']::text[];
    else
        v_allowed := array['nombre', 'telefono', 'email', 'etiquetas', 'compro', 'ultimo_formulario', 'pais', 'baja',
                           'productos']::text[];
    end if;
    select array_agg(e order by o) into v_columns
      from jsonb_array_elements_text(p_export -> 'columns') with ordinality as c(e, o);
    if v_columns is null or cardinality(v_columns) > 9
       or cardinality(v_columns) <> (select count(distinct x) from unnest(v_columns) x)
       or not (v_columns <@ v_allowed)
       or octet_length((p_export -> 'filters')::text) > 4096 then
        raise exception using errcode = '22023', message = 'contact_export_invalid';
    end if;
    -- Hasta 20 pedidos por instancia por hora: el link lleva datos personales y no se arma en serie.
    perform pg_advisory_xact_lock(hashtext('contact_export:' || v_instance.o_tenant_ref || ':' || v_instance.o_ally_ref));
    if (select count(*) from public.contact_exports e
         where e.tenant_ref = v_instance.o_tenant_ref and e.ally_ref = v_instance.o_ally_ref
           and e.created_at > clock_timestamp() - interval '1 hour') >= 20 then
        return jsonb_build_object('ok', false, 'reason_code', 'contact_export_rate_limited');
    end if;
    insert into public.contact_exports (tenant_ref, ally_ref, filters, columns, matched_count, requested_by,
                                        created_at, expires_at)
    values (v_instance.o_tenant_ref, v_instance.o_ally_ref, p_export -> 'filters', v_columns,
            (p_export ->> 'matched_count')::integer, 'slack:' || (p_export ->> 'requested_by'),
            clock_timestamp(), clock_timestamp() + interval '30 minutes')
    returning id, expires_at into v_id, v_expires;
    return jsonb_build_object('ok', true, 'export_id', v_id, 'expires_at', v_expires);
end;
$function$;

-- ===========================================================================
-- 3. Los eventos de la ventana.
-- ===========================================================================

-- {"events": [{"event_id", "received_at", "person", "name", "email", "phone", "has_phone", "product", "offer",
--              "processing_status", "processing_error", "case_status", "touched_at", "pending", "conversation",
--              "purchased_at", "refusal_reason", "refusal_kind", "opted_out"}],
--  "truncated": <true si habia mas de p_limit eventos>}
-- Las mismas lecturas que el reporte al equipo del OS (reporte_equipo.py, SQL_BASE), para que el numero del
-- reporte y las filas del CSV coincidan.
create function public._contact_export_recover_events(
    p_list text, p_from timestamptz, p_to timestamptz, p_limit integer)
returns jsonb
language sql
stable
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
    with
    ev as materialized (
        select w.id, w.received_at, w.event_type, w.processing_status,
               coalesce(w.processing_error, '') as processing_error,
               nullif(lower(btrim(w.payload #>> '{data,buyer,email}')), '') as email,
               right(coalesce(
                   nullif(regexp_replace(coalesce(w.payload #>> '{data,buyer,phone}', ''), '\D', '', 'g'), ''),
                   nullif(regexp_replace(coalesce(w.payload #>> '{data,buyer,checkout_phone}', ''), '\D', '', 'g'),
                          '')), 10) as tel,
               public._whatsapp_phone_canonical(coalesce(
                   nullif(btrim(w.payload #>> '{data,buyer,checkout_phone}'), ''),
                   nullif(btrim(w.payload #>> '{data,buyer,phone}'), ''))) as phone,
               nullif(btrim(w.payload #>> '{data,buyer,name}'), '') as full_name,
               nullif(btrim(w.payload #>> '{data,product,name}'), '') as product,
               nullif(btrim(coalesce(w.payload #>> '{data,purchase,offer,code}',
                                     w.payload #>> '{data,offer,code}')), '') as offer,
               w.payload #>> '{data,purchase,payment,type}' as payment_type,
               w.payload #>> '{data,purchase,payment,refusal_reason}' as payload_reason
          from public.webhook_events w
         where w.source = 'hotmart'
           and w.event_type = case p_list when 'carrito_sin_contacto' then 'PURCHASE_OUT_OF_SHOPPING_CART'
                                          when 'pago_rechazado' then 'PURCHASE_CANCELED' end
           and w.received_at >= p_from and w.received_at < p_to
         order by w.received_at, w.id
         limit p_limit + 1
    ),
    con_caso as (
        select e.*,
               coalesce((select x.recovery_case_id from public.recovery_case_events x
                          where x.webhook_event_id = e.id order by x.created_at limit 1),
                        (select c.id from public.recovery_cases c
                          where c.abandonment_event_id = e.id order by c.created_at limit 1)) as case_id
          from (select * from ev order by received_at, id limit p_limit) e
    ),
    contact_phones as materialized (
        select c.id as contact_id, public._whatsapp_phone_canonical(c.phone) as phone
          from public.contacts c where c.phone is not null
        union
        select p.contact_id, public._whatsapp_phone_canonical(p.normalized_value)
          from public.contact_points p where p.type = 'phone'
        union
        select i.contact_id, public._whatsapp_phone_canonical(i.external_user_id)
          from public.channel_identities i where i.channel = 'whatsapp' and i.external_user_id is not null
    ),
    baja as materialized (
        select public._whatsapp_phone_canonical(o.external_user_id) as phone
          from public.contact_opt_out_events o where o.channel = 'whatsapp'
        union
        select cp.phone
          from public.contact_authorizations ca
          join contact_phones cp on cp.contact_id = ca.contact_id
         where ca.channel = 'whatsapp' and ca.authorization_status = 'denied'
           and ca.valid_from <= clock_timestamp()
           and (ca.valid_until is null or ca.valid_until > clock_timestamp())
    ),
    fila as (
        select f.*, rc.status as case_status,
               (select min(coalesce(d.accepted_at, d.updated_at))
                  from public.followup_delivery_attempts d
                  join public.scheduled_actions a on a.id = d.action_id
                 where a.recovery_case_id = f.case_id and d.outcome = 'accepted_by_chatwoot') as touched_at,
               exists (select 1 from public.scheduled_actions a
                        where a.recovery_case_id = f.case_id
                          and a.status in ('pending', 'deferred', 'retryable_failed', 'delivery_unknown'))
                   as pending,
               (select cv.commercial_context ->> 'chatwoot_conversation_id' from public.conversations cv
                 where cv.id = coalesce(rc.conversation_id,
                                        (select a.conversation_id from public.scheduled_actions a
                                          where a.recovery_case_id = f.case_id and a.conversation_id is not null
                                          order by a.created_at limit 1))) as conversation,
               (select min(p.received_at) from public.webhook_events p
                 where p.source = 'hotmart' and p.event_type = 'PURCHASE_APPROVED' and p.received_at > f.received_at
                   and ((f.email is not null and lower(btrim(p.payload #>> '{data,buyer,email}')) = f.email)
                     or (f.tel is not null and length(f.tel) >= 8
                         and right(regexp_replace(coalesce(nullif(p.payload #>> '{data,buyer,phone}', ''),
                                                           p.payload #>> '{data,buyer,checkout_phone}', ''),
                                                  '\D', '', 'g'), 10) = f.tel))) as purchased_at,
               coalesce((select d.refusal_reason from public.commercial_ally_payment_failure_details d
                          where d.webhook_event_id = f.id limit 1), f.payload_reason) as refusal_reason
          from con_caso f
          left join public.recovery_cases rc on rc.id = f.case_id
    )
    select jsonb_build_object(
        'events', coalesce((select jsonb_agg(jsonb_build_object(
            'event_id', f.id,
            'received_at', f.received_at,
            'person', md5(coalesce(f.email, f.tel, f.id::text)),
            'name', f.full_name,
            'email', f.email,
            'phone', case when f.phone ~ '^[1-9][0-9]{7,14}$' then f.phone end,
            'has_phone', coalesce(length(f.tel), 0) >= 8,
            'product', f.product,
            'offer', f.offer,
            'processing_status', f.processing_status,
            'processing_error', f.processing_error,
            'case_status', f.case_status,
            'touched_at', f.touched_at,
            'pending', f.pending,
            'conversation', case when f.conversation ~ '^[0-9]{1,12}$' then f.conversation end,
            'purchased_at', f.purchased_at,
            'refusal_reason', case when f.event_type = 'PURCHASE_CANCELED' then left(f.refusal_reason, 300) end,
            'refusal_kind', case when f.event_type = 'PURCHASE_CANCELED'
                                 then public.payment_failure_refusal_kind(f.refusal_reason, f.payment_type) end,
            'opted_out', f.phone is not null and exists (select 1 from baja b where b.phone = f.phone)
        ) order by f.received_at, f.id) from fila f), '[]'::jsonb),
        'truncated', (select count(*) from ev) > p_limit)
$function$;

create function public._contact_export_check_recover(
    p_list text, p_from timestamptz, p_to timestamptz, p_limit integer)
returns void
language plpgsql
immutable
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
begin
    if p_list is null or p_list not in ('carrito_sin_contacto', 'pago_rechazado')
       or p_from is null or p_to is null or p_from >= p_to or p_to - p_from > interval '31 days'
       or p_limit is null or p_limit < 1 or p_limit > 20000 then
        raise exception using errcode = '22023', message = 'contact_export_recover_invalid';
    end if;
end;
$function$;

-- ===========================================================================
-- 4. Las funciones del bridge (service_role) y de la pagina (flow_change_approver).
-- ===========================================================================

create function public.read_contact_export_recover_v1(
    p_instance jsonb, p_list text, p_from timestamptz, p_to timestamptz, p_limit integer)
returns jsonb
language plpgsql
stable
security definer
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_instance record;
begin
    v_instance := public._flow_store_instance(p_instance);
    perform public._contact_export_check_recover(p_list, p_from, p_to, p_limit);
    return public._contact_export_recover_events(p_list, p_from, p_to, p_limit);
end;
$function$;

-- La lista sale del pedido guardado (no la elige quien llama); la ventana la resuelve el bridge con la zona de la
-- instancia, de los mismos filtros guardados.
create function public.approver_read_contact_export_recover_v1(
    p_instance jsonb, p_session_hash text, p_export_id uuid, p_from timestamptz, p_to timestamptz, p_limit integer)
returns jsonb
language plpgsql
volatile
security definer
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_instance record;
    v_export public.contact_exports;
begin
    v_instance := public._flow_store_instance(p_instance);
    perform public._flow_approval_session_actor(v_instance.o_tenant_ref, v_instance.o_ally_ref, p_session_hash);
    select * into v_export from public.contact_exports e
     where e.id = p_export_id and e.tenant_ref = v_instance.o_tenant_ref and e.ally_ref = v_instance.o_ally_ref;
    if not found then
        raise exception using errcode = 'P0002', message = 'contact_export_not_found';
    end if;
    perform public._contact_export_check_recover(v_export.filters ->> 'lista', p_from, p_to, p_limit);
    if v_export.downloaded_at is not null then
        return jsonb_build_object('ok', false, 'reason_code', 'contact_export_already_downloaded');
    end if;
    if v_export.expires_at <= clock_timestamp() then
        return jsonb_build_object('ok', false, 'reason_code', 'contact_export_expired');
    end if;
    return jsonb_build_object('ok', true)
        || public._contact_export_recover_events(v_export.filters ->> 'lista', p_from, p_to, p_limit);
end;
$function$;

-- ===========================================================================
-- 5. Los permisos: la del bridge, solo service_role; la de la pagina, solo
--    flow_change_approver; las internas, de nadie. create_contact_export_v1
--    conserva los suyos (create or replace no los toca).
-- ===========================================================================

do $roles$
declare
    v_function regprocedure;
    v_role text;
begin
    foreach v_function in array array[
        'public._contact_export_recover_events(text,timestamptz,timestamptz,integer)',
        'public._contact_export_check_recover(text,timestamptz,timestamptz,integer)',
        'public.read_contact_export_recover_v1(jsonb,text,timestamptz,timestamptz,integer)',
        'public.approver_read_contact_export_recover_v1(jsonb,text,uuid,timestamptz,timestamptz,integer)'
    ]::regprocedure[] loop
        execute format('revoke all on function %s from public', v_function);
        for v_role in
            select r.rolname from pg_roles r
             where r.rolname in ('anon', 'authenticated', 'service_role', 'flow_change_approver') order by 1
        loop
            execute format('revoke all on function %s from %I', v_function, v_role);
        end loop;
    end loop;
    if to_regrole('service_role') is not null then
        grant execute on function public.read_contact_export_recover_v1(jsonb, text, timestamptz, timestamptz, integer)
            to service_role;
    end if;
    grant execute on function
        public.approver_read_contact_export_recover_v1(jsonb, text, uuid, timestamptz, timestamptz, integer)
        to flow_change_approver;
end;
$roles$;

commit;
