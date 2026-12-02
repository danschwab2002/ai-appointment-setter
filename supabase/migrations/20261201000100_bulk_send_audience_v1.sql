-- bulk-send-audience-v1: a quien va un masivo manejado por el Automation Expert
-- (contrato docs/contracts/bulk-send-audience-v1.md).
--
-- Por que hace falta: los vetos del masivo (src/bridge/bulk_send_vetoes.py,
-- 20261125000300) sacan siempre a quien ya compro el producto del envio
-- (motivo «compro») y a quien tiene la etiqueta cliente en Chatwoot («clienta»),
-- sin forma de apagarlo. Un envio PARA quienes ya compraron (pedir testimonios,
-- una encuesta, un aviso a las alumnas) no se puede armar: medido el 01/12 contra
-- la base de ATT1, de 200 compradoras 122 caen en «compro» y 58 en «clienta».
--
-- 1. Una columna nueva: bulk_sends.audience, 'prospectos' (el default: el
--    comportamiento de siempre) o 'compradoras' (el bridge no veta «compro» ni
--    «clienta»; el resto de los motivos, igual). Lo que ya existe queda en
--    'prospectos'.
-- 2. create_bulk_send_v1 (la de 20261125000300) acepta audience, opcional: sin
--    ella, 'prospectos'; con otro valor, 22023 bulk_send_invalid.
-- 3. _bulk_send_view (la de 20261125000300) muestra audience: lo leen
--    read_bulk_send_v1, read_bulk_sends_v1, approver_read_bulk_send_v1, el motor
--    y la pagina.
--
-- Los vetos se descartan en el bridge (build_list_vetoes): la base sigue
-- devolviendo «compro» en read_bulk_list_base_vetoes_v1, sin cambios. El
-- producto (product_refs) se pide igual en los dos casos: queda como registro.
--
-- Aditiva salvo las dos redefiniciones (create or replace, misma firma); la ACL
-- se repite igual (create_bulk_send_v1 solo de service_role, _bulk_send_view de
-- nadie). Correrla dos veces aborta con 55000 sin cambiar nada.
--
-- Errores: 22023 entrada invalida.

begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

do $already$
begin
    if to_regclass('public.bulk_sends') is null
       or to_regprocedure('public.create_bulk_send_v1(jsonb,jsonb)') is null
       or to_regprocedure('public._bulk_send_view(uuid)') is null
       or to_regclass('public.bulk_send_prepared') is null
       or not exists (select 1 from pg_attribute a
                       where a.attrelid = 'public.bulk_sends'::regclass and a.attname = 'product_refs'
                         and not a.attisdropped) then
        raise exception using errcode = '55000', message = 'bulk_send_audience_prerequisite_missing';
    end if;
    if exists (select 1 from pg_attribute a
                where a.attrelid = 'public.bulk_sends'::regclass and a.attname = 'audience'
                  and not a.attisdropped) then
        raise exception using errcode = '55000', message = 'bulk_send_audience_already_applied';
    end if;
end;
$already$;

-- ===========================================================================
-- 1. La columna.
-- ===========================================================================

alter table public.bulk_sends
    add column audience text not null default 'prospectos'
        constraint bulk_sends_audience_check check (audience in ('prospectos', 'compradoras'));

-- ===========================================================================
-- 2. El borrador: create_bulk_send_v1 de 20261125000300 con audience (opcional).
-- ===========================================================================

create or replace function public.create_bulk_send_v1(p_instance jsonb, p_send jsonb)
returns jsonb
language plpgsql
volatile
security definer
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_tenant text;
    v_ally text;
    v_id uuid;
    v_variable jsonb;
    v_products text[];
begin
    select i.o_tenant_ref, i.o_ally_ref into v_tenant, v_ally from public._flow_store_instance(p_instance) i;
    if jsonb_typeof(p_send) is distinct from 'object'
       or jsonb_typeof(p_send -> 'template_name') is distinct from 'string'
       or jsonb_typeof(p_send -> 'template_language') is distinct from 'string'
       or jsonb_typeof(p_send -> 'scheduled_at') is distinct from 'string'
       or coalesce(jsonb_typeof(p_send -> 'template_variables'), 'array') <> 'array'
       or coalesce(jsonb_typeof(p_send -> 'product_refs'), 'null') not in ('array', 'null')
       or coalesce(jsonb_typeof(p_send -> 'audience'), 'null') not in ('string', 'null')
       or coalesce(p_send ->> 'audience', 'prospectos') not in ('prospectos', 'compradoras') then
        raise exception using errcode = '22023', message = 'bulk_send_invalid';
    end if;
    for v_variable in select value from jsonb_array_elements(coalesce(p_send -> 'template_variables', '[]'::jsonb)) loop
        if not (jsonb_typeof(v_variable) = 'string' and char_length(v_variable #>> '{}') between 1 and 200
                or v_variable = '{"de": "nombre"}'::jsonb) then
            raise exception using errcode = '22023', message = 'bulk_send_variable_invalid';
        end if;
    end loop;
    if jsonb_typeof(p_send -> 'product_refs') = 'array' then
        if exists (select 1 from jsonb_array_elements(p_send -> 'product_refs') e where jsonb_typeof(e) <> 'string') then
            raise exception using errcode = '22023', message = 'bulk_send_invalid';
        end if;
        v_products := array(select e from jsonb_array_elements_text(p_send -> 'product_refs') e);
        if cardinality(v_products) <> (select count(distinct x) from unnest(v_products) x) then
            raise exception using errcode = '22023', message = 'bulk_send_invalid';
        end if;
    end if;
    begin
        insert into public.bulk_sends (tenant_ref, ally_ref, template_name, template_language, template_variables,
            header_image_url, campaign_label, scheduled_at, window_mode, rate_millis, recipient_cap, created_by,
            product_refs, audience)
        values (v_tenant, v_ally, p_send ->> 'template_name', p_send ->> 'template_language',
            coalesce(p_send -> 'template_variables', '[]'::jsonb), p_send ->> 'header_image_url',
            p_send ->> 'campaign_label', (p_send ->> 'scheduled_at')::timestamptz,
            coalesce(p_send ->> 'window_mode', 'centrada'), coalesce((p_send ->> 'rate_millis')::integer, 2500),
            coalesce((p_send ->> 'recipient_cap')::integer, 6000), coalesce(p_send ->> 'created_by', 'automation_expert'),
            v_products, coalesce(p_send ->> 'audience', 'prospectos'))
        returning id into v_id;
    exception when check_violation or invalid_datetime_format or invalid_text_representation
                   or datetime_field_overflow or numeric_value_out_of_range then
        raise exception using errcode = '22023', message = 'bulk_send_invalid';
    end;
    return jsonb_build_object('ok', true, 'send_id', v_id);
end;
$function$;

-- ===========================================================================
-- 3. La vista: _bulk_send_view de 20261125000300 con audience.
-- ===========================================================================

create or replace function public._bulk_send_view(p_send_id uuid)
returns jsonb
language sql
stable
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
    select jsonb_build_object(
        'send_id', s.id, 'state', s.state, 'template_name', s.template_name,
        'template_language', s.template_language, 'template_variables', s.template_variables,
        'header_image_url', s.header_image_url, 'campaign_label', s.campaign_label,
        'product_refs', to_jsonb(s.product_refs), 'audience', s.audience,
        'scheduled_at', s.scheduled_at, 'window_mode', s.window_mode, 'rate_millis', s.rate_millis,
        'recipient_cap', s.recipient_cap, 'created_by', s.created_by, 'created_at', s.created_at,
        'confirmed_by', s.confirmed_by, 'confirmed_at', s.confirmed_at, 'confirmed_count', s.confirmed_count,
        'confirmed_health', s.confirmed_health, 'started_at', s.started_at, 'finished_at', s.finished_at,
        'brake_reason', s.brake_reason, 'braked_by', s.braked_by, 'braked_at', s.braked_at,
        'list', case when l.id is null then null else jsonb_build_object(
            'list_id', l.id, 'state', l.state, 'uploaded_by', l.uploaded_by, 'uploaded_at', l.uploaded_at,
            'file_sha256', l.file_sha256, 'source_kind', l.source_kind, 'source_note', l.source_note,
            'notice_declared', l.notice_declared, 'rejected_counts', l.rejected_counts,
            'member_count', l.member_count, 'retention_days', l.retention_days, 'vetted_at', l.vetted_at,
            'purged_at', l.purged_at,
            'eligible_count', (select count(*) from public.bulk_list_members m
                                where m.list_id = l.id and m.exclusion_reason is null)::integer,
            'excluded_by_reason', (select coalesce(jsonb_object_agg(x.exclusion_reason, x.n), '{}'::jsonb)
                from (select m.exclusion_reason, count(*) as n from public.bulk_list_members m
                       where m.list_id = l.id and m.exclusion_reason is not null
                       group by m.exclusion_reason) x),
            'examples', (select coalesce(jsonb_agg(jsonb_build_object(
                    'phone', public._bulk_send_mask(e.phone),
                    'initial', case when e.first_name is null then null else upper(left(e.first_name, 1)) || '.' end)
                    order by e.position), '[]'::jsonb)
                from (select m.position, m.phone, m.first_name from public.bulk_list_members m
                       where m.list_id = l.id and m.exclusion_reason is null and m.phone is not null
                       order by m.position limit 5) e)
        ) end,
        'recipients_by_state', (select coalesce(jsonb_object_agg(r.state, r.n), '{}'::jsonb)
            from (select r.state, count(*) as n from public.bulk_send_recipients r
                   where r.send_id = s.id group by r.state) r))
      from public.bulk_sends s
      left join public.bulk_lists l on l.id = s.list_id
     where s.id = p_send_id
$function$;

-- ===========================================================================
-- 4. Los permisos, repetidos igual que en 20261125000200: el borrador solo de
--    service_role; la vista interna, de nadie.
-- ===========================================================================

do $acl$
declare
    v_function regprocedure;
    v_role text;
begin
    foreach v_function in array array[
        'public._bulk_send_view(uuid)',
        'public.create_bulk_send_v1(jsonb,jsonb)'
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
        grant execute on function public.create_bulk_send_v1(jsonb, jsonb) to service_role;
    end if;
end;
$acl$;

commit;
