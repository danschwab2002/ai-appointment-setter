-- instance-offer-additions-v1: el almacen y la propuesta de una oferta nueva de
-- un producto que la instancia ya tiene, sumada por el Automation Expert (E-684,
-- G1-06 E2). Contrato: docs/contracts/instance-offer-additions-v1.md.
--
-- Por que. Hoy una oferta nueva de Hotmart se suma con un PR al manifiesto o con
-- el kit de add_instance_offers.py, y los dos pasan por Dan. G1-06 quiere que el
-- equipo la pida al AE y la apruebe una persona de la lista de aprobadores. Esta
-- migracion es solo el almacen: el AE guarda la oferta como borrador (con lo que
-- el bridge leyo de Hotmart en ese momento), la valida y la base la congela 24
-- horas con su huella. Publicar, descartar y retirar (con la escritura sobre el
-- binding, el catalogo y el piloto) son de E4 y E5.
--
-- 1. Dos tablas nuevas, vacias: instance_offer_additions (una fila por
--    propuesta) e instance_offer_addition_events (solo agregar). Sin permisos
--    para nadie de la API, con RLS.
-- 2. Cuatro funciones del Automation Expert, solo para automation_expert_change
--    (20261021000100): proponer (guardar o rehacer un borrador), registrar la
--    validacion, obtener una y listarlas. Ninguna publica.
-- 3. resolve_commercial_ally_runtime_binding_v2, solo para service_role: la
--    fila del binding activo y, en la misma lectura, las sumadas publicadas de
--    ese binding en el orden en que se publicaron. Todavia no la llama nadie
--    (la capa del bridge es E3); la v1 queda igual.
--
-- La base no corre las reglas del contrato (las corre el bridge,
-- instance_offer_additions.py, contra Hotmart y el manifiesto): mira la forma,
-- para que una fila no pueda traer otra cosa, y que un codigo o una landing no
-- los tome dos veces una propuesta viva.
--
-- Aditiva: no cambia ninguna funcion, tabla ni permiso existente, y sin
-- AGENT_OFFER_ADDITIONS_ENABLED el bridge no llama a ninguna de estas funciones.
-- Correrla dos veces aborta con 55000 sin cambiar nada.
--
-- Errores: 22023 entrada invalida; P0002 no existe o no es de esta instancia;
-- 55000 un estado que no lo permite. Los resultados del ciclo (revision vieja,
-- vencida, tope, codigo o landing tomados...) vuelven como
-- {"ok": false, "reason_code"}.

begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

do $already$
begin
    if to_regprocedure('public._flow_store_instance(jsonb)') is null
       or to_regprocedure('public._flow_store_actor_is_valid(text,text)') is null
       or to_regprocedure('public._flow_store_free_text_is_valid(text)') is null
       or to_regprocedure('public.set_updated_at()') is null
       or to_regclass('public.commercial_ally_runtime_bindings') is null then
        raise exception using errcode = '55000', message = 'instance_offer_additions_prerequisite_missing';
    end if;
    if to_regclass('public.instance_offer_additions') is not null then
        raise exception using errcode = '55000', message = 'instance_offer_additions_already_applied';
    end if;
end;
$already$;

-- ===========================================================================
-- 1. La forma que usan los CHECK.
-- ===========================================================================

-- La oferta que guarda el bridge: las claves exactas, los tipos y los topes;
-- no las reglas contra Hotmart ni contra el manifiesto.
create function public._instance_offer_addition_offer_is_valid(p_offer jsonb)
returns boolean
language sql
immutable
security invoker
set search_path = pg_catalog, pg_temp
as $function$
    select coalesce(
        jsonb_typeof(p_offer) = 'object'
        and (select array_agg(k order by k) from jsonb_object_keys(p_offer) k) = array[
            'binding_version', 'codigo', 'funnel_ref', 'hotmart', 'landing_id', 'origen', 'page_host',
            'page_path', 'producto', 'site']
        and (jsonb_typeof(p_offer -> 'producto') = 'null'
             or (jsonb_typeof(p_offer -> 'producto') = 'string'
                 and p_offer ->> 'producto' ~ '^[a-z0-9][a-z0-9-]{0,127}$'))
        and jsonb_typeof(p_offer -> 'funnel_ref') = 'string'
        and p_offer ->> 'funnel_ref' ~ '^[a-z0-9][a-z0-9-]{0,127}$'
        and jsonb_typeof(p_offer -> 'binding_version') = 'number'
        and p_offer ->> 'binding_version' ~ '^[1-9][0-9]{0,8}$'
        and jsonb_typeof(p_offer -> 'codigo') = 'string'
        and p_offer ->> 'codigo' ~ '^[A-Za-z0-9]{4,32}$'
        and jsonb_typeof(p_offer -> 'site') = 'string'
        and p_offer ->> 'site' ~ '^[a-z0-9][a-z0-9-]{0,127}$'
        and jsonb_typeof(p_offer -> 'landing_id') = 'string'
        and p_offer ->> 'landing_id' ~ '^[a-z0-9][a-z0-9-]{0,127}$'
        and jsonb_typeof(p_offer -> 'page_host') = 'string'
        and p_offer ->> 'page_host' ~ '^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$'
        and jsonb_typeof(p_offer -> 'page_path') = 'string'
        and p_offer ->> 'page_path' ~ '^/[A-Za-z0-9._~/-]*$' and length(p_offer ->> 'page_path') <= 512
        and jsonb_typeof(p_offer -> 'origen') = 'string'
        and p_offer ->> 'origen' in ('pauta', 'organico', 'otro')
        and jsonb_typeof(p_offer -> 'hotmart') = 'object'
        and (select array_agg(k order by k) from jsonb_object_keys(p_offer -> 'hotmart') k) = array[
            'huella', 'leido_en', 'modo_de_pago', 'moneda', 'nombre', 'precio', 'producto_id']
        and jsonb_typeof(p_offer -> 'hotmart' -> 'producto_id') = 'number'
        and p_offer -> 'hotmart' ->> 'producto_id' ~ '^[1-9][0-9]{0,17}$'
        and (jsonb_typeof(p_offer -> 'hotmart' -> 'nombre') = 'null'
             or (jsonb_typeof(p_offer -> 'hotmart' -> 'nombre') = 'string'
                 and length(p_offer -> 'hotmart' ->> 'nombre') between 1 and 300))
        and jsonb_typeof(p_offer -> 'hotmart' -> 'precio') = 'string'
        and p_offer -> 'hotmart' ->> 'precio' ~ '^[0-9]{1,12}(\.[0-9]{1,2})?$'
        and (p_offer -> 'hotmart' ->> 'precio')::numeric > 0
        and jsonb_typeof(p_offer -> 'hotmart' -> 'moneda') = 'string'
        and p_offer -> 'hotmart' ->> 'moneda' ~ '^[A-Z]{3}$'
        and jsonb_typeof(p_offer -> 'hotmart' -> 'modo_de_pago') = 'string'
        and p_offer -> 'hotmart' ->> 'modo_de_pago' in ('PAY_IN_FULL', 'UNIQUE_PAYMENT')
        and jsonb_typeof(p_offer -> 'hotmart' -> 'leido_en') = 'string'
        and p_offer -> 'hotmart' ->> 'leido_en' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$'
        and jsonb_typeof(p_offer -> 'hotmart' -> 'huella') = 'string'
        and p_offer -> 'hotmart' ->> 'huella' ~ '^[0-9a-f]{64}$',
        false)
$function$;

-- Las advertencias o los bloqueos: una lista de {code, field?, detail?}.
create function public._instance_offer_addition_findings_are_valid(p_findings jsonb)
returns boolean
language sql
immutable
security invoker
set search_path = pg_catalog, pg_temp
as $function$
    select coalesce(
        jsonb_typeof(p_findings) = 'array'
        and jsonb_array_length(p_findings) <= 30
        and not exists (
            select 1 from jsonb_array_elements(p_findings) f
             where jsonb_typeof(f) is distinct from 'object'
                or not (f ? 'code')
                or jsonb_typeof(f -> 'code') is distinct from 'string'
                or f ->> 'code' !~ '^[a-z][a-z0-9_]{0,79}$'
                or exists (select 1 from jsonb_object_keys(f) k where k not in ('code', 'field', 'detail'))
                or (f ? 'field' and (jsonb_typeof(f -> 'field') is distinct from 'string'
                                     or length(f ->> 'field') > 80))
                or (f ? 'detail' and octet_length((f -> 'detail')::text) > 1024)),
        false)
$function$;

-- ===========================================================================
-- 2. Las tablas.
-- ===========================================================================

create table public.instance_offer_additions (
    id uuid primary key default gen_random_uuid(),
    tenant_ref text not null check (tenant_ref ~ '^[a-z0-9][a-z0-9-]{0,127}$'),
    ally_ref text not null check (ally_ref ~ '^[a-z0-9][a-z0-9-]{0,127}$'),
    status text not null check (status in (
        'borrador', 'validada', 'publicada', 'retirada', 'vencida', 'descartada')),
    revision integer not null check (revision > 0),
    -- De quien: el producto del manifiesto (null = el principal sin [[productos]]) y su binding al proponer.
    product_key text check (product_key is null or product_key ~ '^[a-z0-9][a-z0-9-]{0,127}$'),
    funnel_ref text not null check (funnel_ref ~ '^[a-z0-9][a-z0-9-]{0,127}$'),
    binding_version integer not null check (binding_version > 0),
    -- La oferta y donde va su link.
    offer_code text not null check (offer_code ~ '^[A-Za-z0-9]{4,32}$'),
    site text not null check (site ~ '^[a-z0-9][a-z0-9-]{0,127}$'),
    landing_id text not null check (landing_id ~ '^[a-z0-9][a-z0-9-]{0,127}$'),
    page_host text not null check (page_host ~ '^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$'),
    page_path text not null check (page_path ~ '^/[A-Za-z0-9._~/-]*$' and length(page_path) <= 512),
    origen text not null check (origen in ('pauta', 'organico', 'otro')),
    -- Lo leido de Hotmart por el bridge; nunca lo que dijo el modelo.
    hotmart_product_id bigint not null check (hotmart_product_id > 0),
    hotmart_offer_name text check (hotmart_offer_name is null or length(hotmart_offer_name) between 1 and 300),
    price numeric(14, 2) not null check (price > 0),
    currency text not null check (currency ~ '^[A-Z]{3}$'),
    payment_mode text not null check (payment_mode in ('PAY_IN_FULL', 'UNIQUE_PAYMENT')),
    hotmart_read_at timestamptz not null,
    reading_sha text not null check (reading_sha ~ '^[0-9a-f]{64}$'),
    warnings jsonb not null default '[]'::jsonb
        check (public._instance_offer_addition_findings_are_valid(warnings)),
    purpose text not null check (public._flow_store_free_text_is_valid(purpose)),
    requested_by_kind text not null check (requested_by_kind = 'automation_expert'),
    requested_by_ref text not null,
    validation jsonb check (validation is null or (jsonb_typeof(validation) = 'object'
        and octet_length(validation::text) <= 65536)),
    fingerprint text check (fingerprint ~ '^[0-9a-f]{64}$'),
    validated_at timestamptz,
    expires_at timestamptz,
    approved_at timestamptz,
    approved_by_slack text,
    retired_at timestamptz,
    retired_by_slack text,
    retire_reason text check (retire_reason is null or public._flow_store_free_text_is_valid(retire_reason)),
    closed_at timestamptz,
    closed_by_kind text check (closed_by_kind in ('slack', 'sistema')),
    closed_by_ref text,
    close_reason text check (close_reason is null or public._flow_store_free_text_is_valid(close_reason)),
    created_at timestamptz not null default clock_timestamp(),
    updated_at timestamptz not null default clock_timestamp(),
    constraint instance_offer_additions_requested_by
        check (public._flow_store_actor_is_valid(requested_by_kind, requested_by_ref)),
    constraint instance_offer_additions_approved_by
        check (approved_by_slack is null or public._flow_store_actor_is_valid('slack', approved_by_slack)),
    constraint instance_offer_additions_retired_by
        check (retired_by_slack is null or public._flow_store_actor_is_valid('slack', retired_by_slack)),
    constraint instance_offer_additions_closed_by
        check ((closed_by_kind is null and closed_by_ref is null)
               or public._flow_store_actor_is_valid(closed_by_kind, closed_by_ref)),
    -- El CASE entero adentro de coalesce: una comparacion con NULL no deja pasar la fila.
    constraint instance_offer_additions_state_coherent check (coalesce(case status
        when 'borrador' then fingerprint is null and validated_at is null and expires_at is null
            and approved_at is null and approved_by_slack is null and retired_at is null and closed_at is null
        when 'validada' then fingerprint is not null and validation is not null and validated_at is not null
            and expires_at > validated_at and approved_at is null and retired_at is null and closed_at is null
        when 'publicada' then fingerprint is not null and approved_at is not null
            and approved_by_slack is not null and retired_at is null and closed_at is null
        when 'retirada' then approved_at is not null and approved_by_slack is not null
            and retired_at is not null and retired_by_slack is not null and retire_reason is not null
            and closed_at is null
        when 'vencida' then fingerprint is not null and expires_at is not null and approved_at is null
            and closed_at is not null and closed_by_kind = 'sistema'
        when 'descartada' then approved_at is null and closed_at is not null and closed_by_kind is not null
            and close_reason is not null
    end, false))
);

-- El id es un uuid y no un identity: una secuencia recibiria permisos por los
-- privilegios por defecto de Supabase.
create table public.instance_offer_addition_events (
    id uuid primary key default gen_random_uuid(),
    tenant_ref text not null check (tenant_ref ~ '^[a-z0-9][a-z0-9-]{0,127}$'),
    ally_ref text not null check (ally_ref ~ '^[a-z0-9][a-z0-9-]{0,127}$'),
    addition_id uuid not null references public.instance_offer_additions (id) on delete restrict,
    event_type text not null check (event_type in (
        'instance_offer_draft_saved', 'instance_offer_validation_blocked', 'instance_offer_validated',
        'instance_offer_expired', 'instance_offer_published', 'instance_offer_publish_refused',
        'instance_offer_discarded', 'instance_offer_retired')),
    actor_kind text not null check (actor_kind in ('automation_expert', 'slack', 'operador', 'sistema')),
    actor_ref text not null,
    reason_code text not null check (reason_code ~ '^[a-z][a-z0-9_:]{0,79}$'),
    data jsonb not null default '{}'::jsonb check (jsonb_typeof(data) = 'object'
        and octet_length(data::text) <= 16384),
    created_at timestamptz not null default clock_timestamp(),
    constraint instance_offer_addition_events_actor
        check (public._flow_store_actor_is_valid(actor_kind, actor_ref))
);

-- Una oferta viva una sola vez por instancia: un borrador, una validada o una
-- publicada. Lo mismo con la landing (sitio + landing_id) y con la pagina.
create unique index instance_offer_additions_code_once
    on public.instance_offer_additions (tenant_ref, ally_ref, offer_code)
    where status in ('borrador', 'validada', 'publicada');
create unique index instance_offer_additions_landing_once
    on public.instance_offer_additions (tenant_ref, ally_ref, site, landing_id)
    where status in ('borrador', 'validada', 'publicada');
create unique index instance_offer_additions_page_once
    on public.instance_offer_additions (tenant_ref, ally_ref, page_host, page_path)
    where status in ('borrador', 'validada', 'publicada');
create index instance_offer_additions_instance_time_idx
    on public.instance_offer_additions (tenant_ref, ally_ref, created_at desc);
create index instance_offer_additions_published_idx
    on public.instance_offer_additions (tenant_ref, funnel_ref, binding_version, approved_at)
    where status = 'publicada';
create index instance_offer_addition_events_addition_time_idx
    on public.instance_offer_addition_events (addition_id, created_at);

alter table public.instance_offer_additions enable row level security;
alter table public.instance_offer_addition_events enable row level security;

-- ===========================================================================
-- 3. Los disparadores.
-- ===========================================================================

create function public.reject_instance_offer_addition_mutation()
returns trigger
language plpgsql
security invoker
set search_path = pg_catalog, pg_temp
as $function$
begin
    raise exception using errcode = '55000', message = case tg_table_name
        when 'instance_offer_addition_events' then 'instance_offer_event_is_append_only'
        else 'instance_offer_addition_is_permanent'
    end;
end;
$function$;

-- El recorrido. Desde validada el contenido queda congelado (volver a borrador
-- es rehacerlo, con otra revision); desde publicada, tambien la aprobacion; un
-- estado final no acepta ningun UPDATE.
create function public.validate_instance_offer_addition_change()
returns trigger
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
begin
    if old.status in ('retirada', 'vencida', 'descartada') then
        raise exception using errcode = '55000', message = 'instance_offer_frozen';
    end if;
    if row(new.id, new.tenant_ref, new.ally_ref, new.requested_by_kind, new.requested_by_ref, new.created_at)
       is distinct from row(old.id, old.tenant_ref, old.ally_ref, old.requested_by_kind, old.requested_by_ref,
                            old.created_at) then
        raise exception using errcode = '55000', message = 'instance_offer_identity_is_immutable';
    end if;
    if new.status is distinct from old.status and not (
        (old.status = 'borrador' and new.status in ('validada', 'descartada'))
        or (old.status = 'validada' and new.status in ('borrador', 'publicada', 'descartada', 'vencida'))
        or (old.status = 'publicada' and new.status = 'retirada')
    ) then
        raise exception using errcode = '23514', message = 'instance_offer_transition_invalid';
    end if;
    if old.status = 'borrador' or (old.status = 'validada' and new.status = 'borrador') then
        if new.status = 'borrador'
           and row(new.product_key, new.funnel_ref, new.binding_version, new.offer_code, new.site,
                   new.landing_id, new.page_host, new.page_path, new.origen, new.hotmart_product_id,
                   new.hotmart_offer_name, new.price, new.currency, new.payment_mode, new.hotmart_read_at,
                   new.reading_sha, new.purpose)
               is distinct from row(old.product_key, old.funnel_ref, old.binding_version, old.offer_code,
                   old.site, old.landing_id, old.page_host, old.page_path, old.origen, old.hotmart_product_id,
                   old.hotmart_offer_name, old.price, old.currency, old.payment_mode, old.hotmart_read_at,
                   old.reading_sha, old.purpose)
           and new.revision is distinct from old.revision + 1 then
            raise exception using errcode = '23514', message = 'instance_offer_revision_must_increment';
        end if;
        if old.status = 'borrador' and new.status <> 'borrador'
           and row(new.product_key, new.funnel_ref, new.binding_version, new.offer_code, new.site,
                   new.landing_id, new.page_host, new.page_path, new.origen, new.hotmart_product_id,
                   new.hotmart_offer_name, new.price, new.currency, new.payment_mode, new.hotmart_read_at,
                   new.reading_sha, new.purpose, new.revision)
               is distinct from row(old.product_key, old.funnel_ref, old.binding_version, old.offer_code,
                   old.site, old.landing_id, old.page_host, old.page_path, old.origen, old.hotmart_product_id,
                   old.hotmart_offer_name, old.price, old.currency, old.payment_mode, old.hotmart_read_at,
                   old.reading_sha, old.purpose, old.revision) then
            raise exception using errcode = '55000', message = 'instance_offer_frozen';
        end if;
    else
        if row(new.product_key, new.funnel_ref, new.binding_version, new.offer_code, new.site, new.landing_id,
               new.page_host, new.page_path, new.origen, new.hotmart_product_id, new.hotmart_offer_name,
               new.price, new.currency, new.payment_mode, new.hotmart_read_at, new.reading_sha, new.warnings,
               new.purpose, new.revision, new.fingerprint, new.validated_at, new.validation)
           is distinct from row(old.product_key, old.funnel_ref, old.binding_version, old.offer_code, old.site,
               old.landing_id, old.page_host, old.page_path, old.origen, old.hotmart_product_id,
               old.hotmart_offer_name, old.price, old.currency, old.payment_mode, old.hotmart_read_at,
               old.reading_sha, old.warnings, old.purpose, old.revision, old.fingerprint, old.validated_at,
               old.validation) then
            raise exception using errcode = '55000', message = 'instance_offer_frozen';
        end if;
        if old.status = 'publicada'
           and row(new.approved_at, new.approved_by_slack)
               is distinct from row(old.approved_at, old.approved_by_slack) then
            raise exception using errcode = '55000', message = 'instance_offer_frozen';
        end if;
    end if;
    return new;
end;
$function$;

create trigger instance_offer_additions_validate
before update on public.instance_offer_additions
for each row execute function public.validate_instance_offer_addition_change();
create trigger instance_offer_additions_permanent
before delete on public.instance_offer_additions
for each row execute function public.reject_instance_offer_addition_mutation();
create trigger instance_offer_additions_no_truncate
before truncate on public.instance_offer_additions
for each statement execute function public.reject_instance_offer_addition_mutation();
create trigger instance_offer_additions_set_updated_at
before update on public.instance_offer_additions
for each row execute function public.set_updated_at();
create trigger instance_offer_addition_events_append_only
before update or delete on public.instance_offer_addition_events
for each row execute function public.reject_instance_offer_addition_mutation();
create trigger instance_offer_addition_events_no_truncate
before truncate on public.instance_offer_addition_events
for each statement execute function public.reject_instance_offer_addition_mutation();

-- ===========================================================================
-- 4. Los helpers internos (security invoker, de nadie de la API).
-- ===========================================================================

create function public._instance_offer_addition_event(
    p_addition public.instance_offer_additions, p_event_type text, p_actor_kind text, p_actor_ref text,
    p_reason_code text, p_data jsonb)
returns void
language sql
volatile
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
    insert into public.instance_offer_addition_events (tenant_ref, ally_ref, addition_id, event_type,
        actor_kind, actor_ref, reason_code, data)
    values (p_addition.tenant_ref, p_addition.ally_ref, p_addition.id, p_event_type,
        p_actor_kind, p_actor_ref, p_reason_code, coalesce(p_data, '{}'::jsonb))
$function$;

-- La huella la calcula solo la base, al congelar, sobre todo lo que se va a
-- aprobar: la oferta, donde va, lo leido de Hotmart (con su huella) y el binding.
create function public._instance_offer_addition_fingerprint(p_addition public.instance_offer_additions)
returns text
language sql
stable
security invoker
set search_path = pg_catalog, pg_temp
as $function$
    select encode(sha256(convert_to(jsonb_build_object(
        'contract', 'instance-offer-additions-v1', 'addition_id', p_addition.id,
        'revision', p_addition.revision, 'product_key', p_addition.product_key,
        'funnel_ref', p_addition.funnel_ref, 'binding_version', p_addition.binding_version,
        'offer_code', p_addition.offer_code, 'site', p_addition.site, 'landing_id', p_addition.landing_id,
        'page_host', p_addition.page_host, 'page_path', p_addition.page_path, 'origen', p_addition.origen,
        'hotmart_product_id', p_addition.hotmart_product_id, 'hotmart_offer_name', p_addition.hotmart_offer_name,
        'price', p_addition.price, 'currency', p_addition.currency, 'payment_mode', p_addition.payment_mode,
        'reading_sha', p_addition.reading_sha, 'purpose', p_addition.purpose)::text, 'UTF8')), 'hex')
$function$;

-- Con la fila ya bloqueada: si esta validada y vencio, la pasa a vencida con
-- sistema/vencimiento y deja su evento. No hay barrido.
create function public._instance_offer_addition_expire_if_due(p_addition public.instance_offer_additions)
returns boolean
language plpgsql
volatile
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
begin
    if p_addition.status is distinct from 'validada'
       or not coalesce(clock_timestamp() >= p_addition.expires_at, false) then
        return false;
    end if;
    update public.instance_offer_additions
       set status = 'vencida', closed_at = clock_timestamp(),
           closed_by_kind = 'sistema', closed_by_ref = 'vencimiento'
     where id = p_addition.id;
    perform public._instance_offer_addition_event(p_addition, 'instance_offer_expired', 'sistema', 'vencimiento',
        'instance_offer_expired', jsonb_build_object('expires_at', p_addition.expires_at));
    return true;
end;
$function$;

-- Vence, con su evento, las validadas de la instancia que ya pasaron sus 24
-- horas. Lo llama proponer antes de mirar el codigo y la landing: una validada
-- vencida no tiene que ocupar el lugar de una propuesta nueva.
create function public._instance_offer_additions_expire_due(p_tenant_ref text, p_ally_ref text)
returns void
language plpgsql
volatile
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_addition public.instance_offer_additions%rowtype;
begin
    for v_addition in
        select * from public.instance_offer_additions a
         where a.tenant_ref = p_tenant_ref and a.ally_ref = p_ally_ref
           and a.status = 'validada' and clock_timestamp() >= a.expires_at
         order by a.id
         for update
    loop
        perform public._instance_offer_addition_expire_if_due(v_addition);
    end loop;
end;
$function$;

-- Lo que se muestra de una propuesta al agente. Nunca quien la pidio ni quien la
-- aprobo (ningun ID de Slack).
create function public._instance_offer_addition_view(p_addition public.instance_offer_additions)
returns jsonb
language sql
stable
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
    select jsonb_build_object(
        'addition_id', p_addition.id,
        'status', p_addition.status,
        'effective_status', case
            when p_addition.status = 'validada' and clock_timestamp() >= p_addition.expires_at then 'vencida'
            else p_addition.status end,
        'revision', p_addition.revision,
        'producto', p_addition.product_key,
        'funnel_ref', p_addition.funnel_ref,
        'binding_version', p_addition.binding_version,
        'codigo', p_addition.offer_code,
        'site', p_addition.site,
        'landing_id', p_addition.landing_id,
        'url', 'https://' || p_addition.page_host || p_addition.page_path,
        'origen', p_addition.origen,
        'hotmart', jsonb_build_object(
            'producto_id', p_addition.hotmart_product_id,
            'nombre', p_addition.hotmart_offer_name,
            'precio', p_addition.price::text,
            'moneda', p_addition.currency,
            'modo_de_pago', p_addition.payment_mode,
            'leido_en', p_addition.hotmart_read_at,
            'huella', p_addition.reading_sha),
        'advertencias', p_addition.warnings,
        'purpose', p_addition.purpose,
        'validation', p_addition.validation,
        'fingerprint', p_addition.fingerprint,
        'validated_at', p_addition.validated_at,
        'expires_at', p_addition.expires_at,
        'approved_at', p_addition.approved_at,
        'retired_at', p_addition.retired_at,
        'closed_at', p_addition.closed_at,
        'closed_by_kind', p_addition.closed_by_kind,
        'created_at', p_addition.created_at,
        'events', coalesce((
            select jsonb_agg(jsonb_build_object('event_type', e.event_type, 'actor_kind', e.actor_kind,
                                                'reason_code', e.reason_code, 'created_at', e.created_at)
                             order by e.created_at desc, e.id)
              from (select * from public.instance_offer_addition_events e
                     where e.addition_id = p_addition.id
                     order by e.created_at desc, e.id limit 50) e), '[]'::jsonb))
$function$;

-- Las abiertas del agente: un borrador o una validada sin vencer.
create function public._instance_offer_additions_open(p_tenant_ref text, p_ally_ref text)
returns integer
language sql
stable
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
    select count(*)::integer from public.instance_offer_additions a
     where a.tenant_ref = p_tenant_ref and a.ally_ref = p_ally_ref
       and (a.status = 'borrador' or (a.status = 'validada' and clock_timestamp() < a.expires_at))
$function$;

-- ===========================================================================
-- 5. Las cuatro del Automation Expert.
-- ===========================================================================

-- Proponer: guardar o rehacer un borrador. Sin p_addition_id crea una
-- propuesta nueva. Rehacer tambien vale sobre una validada que nadie publico;
-- la huella se borra, asi que una pagina abierta antes ya no puede publicarla.
-- El codigo, la landing y la pagina no pueden ser los de otra propuesta viva
-- (borrador, validada sin vencer o publicada) de la instancia.
create function public.save_instance_offer_addition_draft_v1(
    p_instance jsonb, p_addition_id uuid, p_expected_revision integer, p_offer jsonb, p_warnings jsonb,
    p_purpose text, p_requested_by_ref text)
returns jsonb
language plpgsql
volatile
security definer
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_instance record;
    v_addition public.instance_offer_additions%rowtype;
    v_open integer;
    v_taken text;
begin
    v_instance := public._flow_store_instance(p_instance);
    if not public._flow_store_actor_is_valid('automation_expert', p_requested_by_ref) then
        raise exception using errcode = '22023', message = 'flow_store_actor_invalid';
    end if;
    if not public._flow_store_free_text_is_valid(p_purpose) then
        raise exception using errcode = '22023', message = 'flow_store_text_invalid';
    end if;
    if not coalesce(public._instance_offer_addition_offer_is_valid(p_offer), false) then
        raise exception using errcode = '22023', message = 'instance_offer_invalid';
    end if;
    if not coalesce(public._instance_offer_addition_findings_are_valid(p_warnings), false) then
        raise exception using errcode = '22023', message = 'instance_offer_warnings_invalid';
    end if;
    if (p_addition_id is null) is distinct from (p_expected_revision is null) then
        raise exception using errcode = '22023', message = 'instance_offer_redo_invalid';
    end if;

    -- Un lock por instancia: dos propuestas a la vez no pasan el tope ni toman el mismo codigo.
    perform set_config('lock_timeout', '5s', true);
    perform pg_advisory_xact_lock(hashtextextended(
        'instance_offer_additions:' || v_instance.o_tenant_ref || ':' || v_instance.o_ally_ref, 0));
    perform public._instance_offer_additions_expire_due(v_instance.o_tenant_ref, v_instance.o_ally_ref);

    if p_addition_id is not null then
        select * into v_addition from public.instance_offer_additions a
         where a.id = p_addition_id and a.tenant_ref = v_instance.o_tenant_ref
           and a.ally_ref = v_instance.o_ally_ref
         for update;
        if not found then
            raise exception using errcode = 'P0002', message = 'instance_offer_not_found';
        end if;
        if v_addition.status = 'vencida' then
            return jsonb_build_object('ok', false, 'reason_code', 'instance_offer_expired');
        end if;
        if v_addition.status not in ('borrador', 'validada') then
            return jsonb_build_object('ok', false, 'reason_code', 'instance_offer_not_draft',
                'status', v_addition.status);
        end if;
        if v_addition.revision is distinct from p_expected_revision then
            return jsonb_build_object('ok', false, 'reason_code', 'instance_offer_revision_mismatch',
                'revision', v_addition.revision);
        end if;
        if v_addition.revision >= 100 then
            return jsonb_build_object('ok', false, 'reason_code', 'instance_offer_revision_limit');
        end if;
        if v_addition.offer_code is distinct from p_offer ->> 'codigo' then
            return jsonb_build_object('ok', false, 'reason_code', 'instance_offer_code_is_immutable');
        end if;
    else
        v_open := public._instance_offer_additions_open(v_instance.o_tenant_ref, v_instance.o_ally_ref);
        if v_open >= 5 then
            return jsonb_build_object('ok', false, 'reason_code', 'instance_offer_open_limit', 'open', v_open);
        end if;
    end if;

    select case
             when a.offer_code = p_offer ->> 'codigo' then 'instance_offer_code_taken'
             when a.site = p_offer ->> 'site' and a.landing_id = p_offer ->> 'landing_id'
                 then 'instance_offer_landing_taken'
             else 'instance_offer_page_taken' end
      into v_taken
      from public.instance_offer_additions a
     where a.tenant_ref = v_instance.o_tenant_ref and a.ally_ref = v_instance.o_ally_ref
       and a.status in ('borrador', 'validada', 'publicada')
       and a.id is distinct from p_addition_id
       and (a.offer_code = p_offer ->> 'codigo'
            or (a.site = p_offer ->> 'site' and a.landing_id = p_offer ->> 'landing_id')
            or (a.page_host = p_offer ->> 'page_host' and a.page_path = p_offer ->> 'page_path'))
     order by (a.offer_code = p_offer ->> 'codigo') desc, a.created_at
     limit 1;
    if v_taken is not null then
        return jsonb_build_object('ok', false, 'reason_code', v_taken);
    end if;

    if p_addition_id is null then
        insert into public.instance_offer_additions (tenant_ref, ally_ref, status, revision, product_key,
            funnel_ref, binding_version, offer_code, site, landing_id, page_host, page_path, origen,
            hotmart_product_id, hotmart_offer_name, price, currency, payment_mode, hotmart_read_at, reading_sha,
            warnings, purpose, requested_by_kind, requested_by_ref)
        values (v_instance.o_tenant_ref, v_instance.o_ally_ref, 'borrador', 1, p_offer ->> 'producto',
            p_offer ->> 'funnel_ref', (p_offer ->> 'binding_version')::integer, p_offer ->> 'codigo',
            p_offer ->> 'site', p_offer ->> 'landing_id', p_offer ->> 'page_host', p_offer ->> 'page_path',
            p_offer ->> 'origen', (p_offer -> 'hotmart' ->> 'producto_id')::bigint,
            p_offer -> 'hotmart' ->> 'nombre', (p_offer -> 'hotmart' ->> 'precio')::numeric,
            p_offer -> 'hotmart' ->> 'moneda', p_offer -> 'hotmart' ->> 'modo_de_pago',
            (p_offer -> 'hotmart' ->> 'leido_en')::timestamptz, p_offer -> 'hotmart' ->> 'huella',
            p_warnings, p_purpose, 'automation_expert', p_requested_by_ref)
        returning * into v_addition;
    else
        update public.instance_offer_additions
           set status = 'borrador', revision = revision + 1, product_key = p_offer ->> 'producto',
               funnel_ref = p_offer ->> 'funnel_ref', binding_version = (p_offer ->> 'binding_version')::integer,
               site = p_offer ->> 'site', landing_id = p_offer ->> 'landing_id',
               page_host = p_offer ->> 'page_host', page_path = p_offer ->> 'page_path',
               origen = p_offer ->> 'origen', hotmart_product_id = (p_offer -> 'hotmart' ->> 'producto_id')::bigint,
               hotmart_offer_name = p_offer -> 'hotmart' ->> 'nombre',
               price = (p_offer -> 'hotmart' ->> 'precio')::numeric, currency = p_offer -> 'hotmart' ->> 'moneda',
               payment_mode = p_offer -> 'hotmart' ->> 'modo_de_pago',
               hotmart_read_at = (p_offer -> 'hotmart' ->> 'leido_en')::timestamptz,
               reading_sha = p_offer -> 'hotmart' ->> 'huella', warnings = p_warnings, purpose = p_purpose,
               validation = null, fingerprint = null, validated_at = null, expires_at = null
         where id = v_addition.id
        returning * into v_addition;
    end if;

    perform public._instance_offer_addition_event(v_addition, 'instance_offer_draft_saved', 'automation_expert',
        p_requested_by_ref, 'instance_offer_draft_saved', jsonb_build_object(
            'revision', v_addition.revision,
            'offer_code', v_addition.offer_code,
            'reading_sha', v_addition.reading_sha,
            'purpose_sha256', encode(sha256(convert_to(p_purpose, 'UTF8')), 'hex'),
            'warnings', (select coalesce(jsonb_agg(f ->> 'code'), '[]'::jsonb)
                           from jsonb_array_elements(p_warnings) f)));
    return jsonb_build_object('ok', true, 'addition_id', v_addition.id, 'revision', v_addition.revision,
        'status', v_addition.status);
end;
$function$;

-- Registrar la validacion que corrio el bridge (con Hotmart releido en el
-- momento). La base no corre las reglas: le cree a quien registra el
-- resultado, pero exige que la lectura de Hotmart sea la misma que la guardada
-- (p_reading_sha) y arma ella la huella. Sin bloqueos, congela la propuesta 24
-- horas y guarda las advertencias que dio la validacion.
create function public.record_instance_offer_addition_validation_v1(
    p_instance jsonb, p_addition_id uuid, p_revision integer, p_validator jsonb, p_result jsonb,
    p_reading_sha text, p_requested_by_ref text)
returns jsonb
language plpgsql
volatile
security definer
set search_path = pg_catalog, public, pg_temp
set lock_timeout = '5s'
as $function$
declare
    v_instance record;
    v_addition public.instance_offer_additions%rowtype;
    v_validations integer;
    v_now timestamptz;
    v_fingerprint text;
    v_validation jsonb;
begin
    v_instance := public._flow_store_instance(p_instance);
    if not public._flow_store_actor_is_valid('automation_expert', p_requested_by_ref) then
        raise exception using errcode = '22023', message = 'flow_store_actor_invalid';
    end if;
    if not coalesce(jsonb_typeof(p_validator) = 'object'
        and (select array_agg(k order by k) from jsonb_object_keys(p_validator) k)
            = array['contract', 'git_sha', 'product_version', 'rules_version']
        and p_validator ->> 'contract' = 'instance-offer-additions-v1'
        and jsonb_typeof(p_validator -> 'rules_version') = 'number'
        and p_validator ->> 'rules_version' ~ '^[1-9][0-9]{0,3}$'
        and p_validator ->> 'product_version' ~ '^v?[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$'
        and p_validator ->> 'git_sha' ~ '^[0-9a-f]{7,40}$', false) then
        raise exception using errcode = '22023', message = 'instance_offer_validator_invalid';
    end if;
    if not coalesce(jsonb_typeof(p_result) = 'object'
        and (select array_agg(k order by k) from jsonb_object_keys(p_result) k) = array['blocks', 'warnings']
        and public._instance_offer_addition_findings_are_valid(p_result -> 'blocks')
        and public._instance_offer_addition_findings_are_valid(p_result -> 'warnings'), false) then
        raise exception using errcode = '22023', message = 'instance_offer_result_invalid';
    end if;
    if p_revision is null then
        raise exception using errcode = '22023', message = 'instance_offer_revision_invalid';
    end if;
    if p_reading_sha is null or p_reading_sha !~ '^[0-9a-f]{64}$' then
        raise exception using errcode = '22023', message = 'instance_offer_reading_invalid';
    end if;

    select * into v_addition from public.instance_offer_additions a
     where a.id = p_addition_id and a.tenant_ref = v_instance.o_tenant_ref and a.ally_ref = v_instance.o_ally_ref
     for update;
    if not found then
        raise exception using errcode = 'P0002', message = 'instance_offer_not_found';
    end if;
    select count(*) into v_validations from public.instance_offer_addition_events e
     where e.addition_id = v_addition.id
       and e.event_type in ('instance_offer_validated', 'instance_offer_validation_blocked');
    if v_validations >= 100 then
        return jsonb_build_object('ok', false, 'reason_code', 'instance_offer_validation_limit');
    end if;
    if v_addition.status is distinct from 'borrador' then
        return jsonb_build_object('ok', false, 'reason_code', 'instance_offer_not_draft',
            'status', v_addition.status);
    end if;
    if v_addition.revision is distinct from p_revision then
        return jsonb_build_object('ok', false, 'reason_code', 'instance_offer_revision_mismatch',
            'revision', v_addition.revision);
    end if;
    if v_addition.reading_sha is distinct from p_reading_sha then
        return jsonb_build_object('ok', false, 'reason_code', 'instance_offer_reading_changed');
    end if;

    v_validation := jsonb_build_object('validator', p_validator, 'result', p_result);
    if jsonb_array_length(p_result -> 'blocks') > 0 then
        update public.instance_offer_additions set validation = v_validation where id = v_addition.id;
        perform public._instance_offer_addition_event(v_addition, 'instance_offer_validation_blocked',
            'automation_expert', p_requested_by_ref, 'instance_offer_validation_blocked',
            jsonb_build_object('revision', v_addition.revision,
                'codes', (select coalesce(jsonb_agg(f ->> 'code'), '[]'::jsonb)
                            from jsonb_array_elements(p_result -> 'blocks') f),
                'validator', p_validator));
        return jsonb_build_object('ok', true, 'status', 'borrador',
            'blocks', jsonb_array_length(p_result -> 'blocks'));
    end if;

    v_now := clock_timestamp();
    v_fingerprint := public._instance_offer_addition_fingerprint(v_addition);
    update public.instance_offer_additions
       set status = 'validada', fingerprint = v_fingerprint, validated_at = v_now,
           expires_at = v_now + interval '24 hours', validation = v_validation,
           warnings = p_result -> 'warnings'
     where id = v_addition.id
    returning * into v_addition;
    perform public._instance_offer_addition_event(v_addition, 'instance_offer_validated', 'automation_expert',
        p_requested_by_ref, 'instance_offer_validated', jsonb_build_object('revision', v_addition.revision,
            'fingerprint', v_fingerprint, 'validator', p_validator,
            'warnings', (select coalesce(jsonb_agg(f ->> 'code'), '[]'::jsonb)
                           from jsonb_array_elements(p_result -> 'warnings') f),
            'expires_at', v_addition.expires_at));
    return jsonb_build_object('ok', true, 'status', 'validada', 'fingerprint', v_fingerprint,
        'expires_at', v_addition.expires_at);
end;
$function$;

-- Obtener una propuesta, sin el ID de Slack de nadie.
create function public.get_instance_offer_addition_v1(p_instance jsonb, p_addition_id uuid)
returns jsonb
language plpgsql
stable
security definer
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_instance record;
    v_addition public.instance_offer_additions%rowtype;
begin
    v_instance := public._flow_store_instance(p_instance);
    select * into v_addition from public.instance_offer_additions a
     where a.id = p_addition_id and a.tenant_ref = v_instance.o_tenant_ref and a.ally_ref = v_instance.o_ally_ref;
    if not found then
        raise exception using errcode = 'P0002', message = 'instance_offer_not_found';
    end if;
    return public._instance_offer_addition_view(v_addition);
end;
$function$;

-- Las propuestas de la instancia, de la mas nueva a la mas vieja, hasta p_limit
-- (1 a 50). Con p_only_open: los borradores, las validadas sin vencer y las
-- publicadas. Ademas, siempre y sin tope, las vivas (taken): codigo, landing,
-- pagina y producto de cada borrador, validada sin vencer o publicada, que es
-- lo que el bridge mira para no proponer dos veces la misma oferta ni pasar el
-- tope de ofertas de un producto.
create function public.list_instance_offer_additions_v1(p_instance jsonb, p_only_open boolean, p_limit integer)
returns jsonb
language plpgsql
stable
security definer
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_instance record;
    v_rows jsonb;
    v_taken jsonb;
begin
    v_instance := public._flow_store_instance(p_instance);
    if p_only_open is null or p_limit is null or p_limit < 1 or p_limit > 50 then
        raise exception using errcode = '22023', message = 'instance_offer_list_parameters_invalid';
    end if;
    select coalesce(jsonb_agg(row_data order by created_at desc, addition_id), '[]'::jsonb)
      into v_rows
      from (
        select a.created_at, a.id as addition_id, jsonb_build_object(
                   'addition_id', a.id,
                   'status', a.status,
                   'effective_status', case
                       when a.status = 'validada' and clock_timestamp() >= a.expires_at then 'vencida'
                       else a.status end,
                   'revision', a.revision,
                   'producto', a.product_key,
                   'codigo', a.offer_code,
                   'nombre', a.hotmart_offer_name,
                   'precio', a.price::text,
                   'moneda', a.currency,
                   'url', 'https://' || a.page_host || a.page_path,
                   'advertencias', (select coalesce(jsonb_agg(f ->> 'code'), '[]'::jsonb)
                                      from jsonb_array_elements(a.warnings) f),
                   'purpose', a.purpose,
                   'expires_at', a.expires_at,
                   'approved_at', a.approved_at,
                   'retired_at', a.retired_at,
                   'closed_at', a.closed_at,
                   'created_at', a.created_at) as row_data
          from public.instance_offer_additions a
         where a.tenant_ref = v_instance.o_tenant_ref and a.ally_ref = v_instance.o_ally_ref
           and (not p_only_open
                or a.status in ('borrador', 'publicada')
                or (a.status = 'validada' and clock_timestamp() < a.expires_at))
         order by a.created_at desc, a.id
         limit p_limit) listed;
    select coalesce(jsonb_agg(jsonb_build_object(
               'addition_id', a.id,
               'status', a.status,
               'producto', a.product_key,
               'funnel_ref', a.funnel_ref,
               'codigo', a.offer_code,
               'site', a.site,
               'landing_id', a.landing_id,
               'page_host', a.page_host,
               'page_path', a.page_path)
             order by a.created_at, a.id), '[]'::jsonb)
      into v_taken
      from public.instance_offer_additions a
     where a.tenant_ref = v_instance.o_tenant_ref and a.ally_ref = v_instance.o_ally_ref
       and (a.status in ('borrador', 'publicada')
            or (a.status = 'validada' and clock_timestamp() < a.expires_at));
    return jsonb_build_object('additions', v_rows, 'taken', v_taken,
        'open', public._instance_offer_additions_open(v_instance.o_tenant_ref, v_instance.o_ally_ref),
        'open_limit', 5, 'database_at', clock_timestamp());
end;
$function$;

-- ===========================================================================
-- 6. La lectura del bridge (E3 la va a usar; hoy no la llama nadie).
-- ===========================================================================

-- La fila del binding activo (la misma que devuelve la v1) y las sumadas
-- publicadas de ese binding, en el orden en que se publicaron, en la misma
-- lectura: la base y la capa del bridge nunca se leen desfasadas. Sin binding
-- activo, binding es null y no hay sumadas. Security definer porque
-- service_role no lee instance_offer_additions.
create function public.resolve_commercial_ally_runtime_binding_v2(
    p_tenant_ref text, p_funnel_ref text, p_binding_version integer)
returns jsonb
language sql
stable
security definer
set search_path = ''
as $function$
    select jsonb_build_object(
        'binding', (select to_jsonb(b) from public.commercial_ally_runtime_bindings as b
                     where b.tenant_ref = p_tenant_ref and b.funnel_ref = p_funnel_ref
                       and b.binding_version = p_binding_version and b.status = 'active'),
        'sumadas', coalesce((
            select pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
                       'addition_id', a.id, 'codigo', a.offer_code, 'site', a.site,
                       'landing_id', a.landing_id, 'page_host', a.page_host, 'page_path', a.page_path,
                       'approved_at', a.approved_at)
                     order by a.approved_at, a.id)
              from public.instance_offer_additions as a
              join public.commercial_ally_runtime_bindings as b
                on b.tenant_ref = a.tenant_ref and b.ally_ref = a.ally_ref
               and b.funnel_ref = a.funnel_ref and b.binding_version = a.binding_version
               and b.status = 'active'
             where a.tenant_ref = p_tenant_ref and a.funnel_ref = p_funnel_ref
               and a.binding_version = p_binding_version and a.status = 'publicada'), '[]'::jsonb))
$function$;

-- ===========================================================================
-- 7. Los permisos. Las tablas, para nadie de la API. Las internas y los
--    disparadores, para nadie. Las cuatro del AE, solo para el AE; la del
--    bridge, solo para service_role.
-- ===========================================================================

do $acl$
declare
    v_table text;
    v_function regprocedure;
    v_role text;
begin
    foreach v_table in array array['instance_offer_additions', 'instance_offer_addition_events'] loop
        execute format('revoke all on table public.%I from public', v_table);
        for v_role in
            select r.rolname from pg_roles r
             where r.rolname in ('anon', 'authenticated', 'service_role')
             order by r.rolname
        loop
            execute format('revoke all on table public.%I from %I', v_table, v_role);
        end loop;
    end loop;
    foreach v_function in array array[
        'public._instance_offer_addition_offer_is_valid(jsonb)',
        'public._instance_offer_addition_findings_are_valid(jsonb)',
        'public.reject_instance_offer_addition_mutation()',
        'public.validate_instance_offer_addition_change()',
        'public._instance_offer_addition_event(public.instance_offer_additions,text,text,text,text,jsonb)',
        'public._instance_offer_addition_fingerprint(public.instance_offer_additions)',
        'public._instance_offer_addition_expire_if_due(public.instance_offer_additions)',
        'public._instance_offer_additions_expire_due(text,text)',
        'public._instance_offer_addition_view(public.instance_offer_additions)',
        'public._instance_offer_additions_open(text,text)',
        'public.save_instance_offer_addition_draft_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)',
        'public.record_instance_offer_addition_validation_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)',
        'public.get_instance_offer_addition_v1(jsonb,uuid)',
        'public.list_instance_offer_additions_v1(jsonb,boolean,integer)',
        'public.resolve_commercial_ally_runtime_binding_v2(text,text,integer)'
    ]::regprocedure[] loop
        execute format('revoke all on function %s from public', v_function);
        for v_role in
            select r.rolname from pg_roles r
             where r.rolname in ('anon', 'authenticated', 'service_role')
             order by r.rolname
        loop
            execute format('revoke all on function %s from %I', v_function, v_role);
        end loop;
    end loop;
    -- El rol lo crea 20261021000100; una base sin el no lo nombra.
    if to_regrole('automation_expert_change') is not null then
        foreach v_function in array array[
            'public.save_instance_offer_addition_draft_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)',
            'public.record_instance_offer_addition_validation_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)',
            'public.get_instance_offer_addition_v1(jsonb,uuid)',
            'public.list_instance_offer_additions_v1(jsonb,boolean,integer)'
        ]::regprocedure[] loop
            execute format('grant execute on function %s to automation_expert_change', v_function);
        end loop;
    end if;
    if to_regrole('service_role') is not null then
        grant execute on function public.resolve_commercial_ally_runtime_binding_v2(text, text, integer)
            to service_role;
    end if;
end;
$acl$;

commit;
