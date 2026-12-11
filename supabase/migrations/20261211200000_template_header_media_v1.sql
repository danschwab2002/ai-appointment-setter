-- template-header-media-v1: el medio (imagen o video) del encabezado de una
-- plantilla de Meta, cargado por el Automation Expert y aprobado por una persona
-- de la lista de aprobadores (G1-17 E3). Contrato:
-- docs/contracts/template-header-media-v1.md.
--
-- Por que. Hoy el medio que lleva una plantilla al mandarse solo lo declara el
-- manifiesto ([plantillas.imagenes], por PR y solo imagen). G1-17 quiere que el
-- equipo lo cargue por el AE (un link https, tipicamente de la biblioteca de
-- medios de GHL) y lo apruebe en la pagina /flow-approval/m/<id>, sin PR. Esta
-- migracion es la capa en la base: el AE propone el link (con lo que el bridge
-- bajo y midio en ese momento: tipo, peso, codecs y sha256), lo valida y la base
-- lo congela 24 horas con su huella; un aprobador lo publica, lo descarta o lo
-- retira. **Nada de lo que factura la lee todavia**: el envio y el validador de
-- flujos siguen leyendo solo el manifiesto hasta E4.
--
-- 1. Dos tablas nuevas, vacias: template_header_media (una fila por propuesta)
--    y template_header_media_events (solo agregar). Sin permisos para nadie de
--    la API, con RLS. Una sola publicada por (instancia, bandeja, plantilla,
--    idioma) y una sola abierta (borrador o validada) por lo mismo.
-- 2. Cuatro funciones del Automation Expert, solo para automation_expert_change
--    (20261021000100): proponer (guardar o rehacer un borrador), registrar la
--    validacion, obtener una y listarlas. Ninguna publica.
-- 3. Cuatro de la pagina, solo para flow_change_approver (20261028000100), con
--    la sesion viva: leer, publicar (exige la huella y que el sha256 que el
--    bridge acaba de bajar sea el validado; retira en la misma transaccion la
--    publicada anterior de la misma plantilla), descartar y retirar.
-- 4. Dos para service_role: resolve_template_header_media_v1 (las publicadas de
--    la bandeja; E4 la va a leer para mandar, hoy solo el recheo diario) y
--    record_template_header_media_check_v1 (el resultado del recheo diario:
--    ok o con_problema, sin cambiar el estado ni el contenido).
--
-- La base no corre las reglas del contrato (las corre el bridge,
-- template_header_media.py, contra el catalogo de la bandeja, el manifiesto y el
-- archivo bajado): mira la forma, para que una fila no pueda traer otra cosa.
--
-- Aditiva: no cambia ninguna funcion, tabla ni permiso existente, y sin
-- TEMPLATE_MEDIA_LAYER_ENABLED el bridge no llama a ninguna de estas funciones.
-- Correrla dos veces aborta con 55000 sin cambiar nada.
--
-- Errores: 22023 entrada invalida; 28000 sin sesion; P0002 no existe o no es de
-- esta instancia; 55000 un estado que no lo permite. Los resultados del ciclo
-- (revision vieja, vencida, tope, plantilla tomada, medio cambiado...) vuelven
-- como {"ok": false, "reason_code"}.

begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

do $already$
begin
    if to_regprocedure('public._flow_store_instance(jsonb)') is null
       or to_regprocedure('public._flow_store_actor_is_valid(text,text)') is null
       or to_regprocedure('public._flow_store_free_text_is_valid(text)') is null
       or to_regprocedure('public._flow_approval_session_actor(text,text,text)') is null
       or to_regprocedure('public.set_updated_at()') is null then
        raise exception using errcode = '55000', message = 'template_header_media_prerequisite_missing';
    end if;
    if to_regclass('public.template_header_media') is not null then
        raise exception using errcode = '55000', message = 'template_header_media_already_applied';
    end if;
end;
$already$;

-- ===========================================================================
-- 1. La forma que usan los CHECK.
-- ===========================================================================

-- El link: https, sin espacios, sin %, sin comillas ni <>, hasta 1000. La forma
-- estrecha entera (la que Chatwoot 4.13 no reescribe) la mira el bridge con
-- TemplateHeaderMedia; la base mira lo que no puede faltar.
create function public._template_header_media_url_is_valid(p_url text)
returns boolean
language sql
immutable
security invoker
set search_path = pg_catalog, pg_temp
as $function$
    select coalesce(p_url ~ '^https://[a-z0-9][a-z0-9.-]{0,252}/[A-Za-z0-9._~/?=&-]+$'
        and length(p_url) <= 1000, false)
$function$;

-- El medio que guarda el bridge: las claves exactas, los tipos, los topes de Meta
-- (imagen 5 MiB, video 16 MiB) y que el tipo de encabezado, el tipo de medio y
-- el content-type digan lo mismo.
create function public._template_header_media_is_valid(p_media jsonb)
returns boolean
language sql
immutable
security invoker
set search_path = pg_catalog, pg_temp
as $function$
    select coalesce(
        jsonb_typeof(p_media) = 'object'
        and (select array_agg(k order by k) from jsonb_object_keys(p_media) k) = array[
            'audio_codec', 'bytes', 'checked_at', 'content_type', 'header_format', 'inbox_id', 'language',
            'media_type', 'sha256', 'template_name', 'url', 'video_codec']
        and jsonb_typeof(p_media -> 'inbox_id') = 'number'
        and p_media ->> 'inbox_id' ~ '^[1-9][0-9]{0,9}$'
        and jsonb_typeof(p_media -> 'template_name') = 'string'
        and p_media ->> 'template_name' ~ '^[a-z0-9_]+$' and length(p_media ->> 'template_name') <= 512
        and jsonb_typeof(p_media -> 'language') = 'string'
        and p_media ->> 'language' ~ '^[A-Za-z]{2,3}([_-][A-Za-z0-9]{2,8})?$'
        and jsonb_typeof(p_media -> 'header_format') = 'string'
        and jsonb_typeof(p_media -> 'media_type') = 'string'
        and jsonb_typeof(p_media -> 'content_type') = 'string'
        and ((p_media ->> 'header_format' = 'IMAGE' and p_media ->> 'media_type' = 'image'
              and p_media ->> 'content_type' in ('image/png', 'image/jpeg')
              and jsonb_typeof(p_media -> 'video_codec') = 'null'
              and jsonb_typeof(p_media -> 'audio_codec') = 'null')
             or (p_media ->> 'header_format' = 'VIDEO' and p_media ->> 'media_type' = 'video'
                 and p_media ->> 'content_type' = 'video/mp4'
                 and jsonb_typeof(p_media -> 'video_codec') = 'string'
                 and p_media ->> 'video_codec' ~ '^[A-Za-z0-9.-]{4}$'
                 and (jsonb_typeof(p_media -> 'audio_codec') = 'null'
                      or (jsonb_typeof(p_media -> 'audio_codec') = 'string'
                          and p_media ->> 'audio_codec' ~ '^[A-Za-z0-9.-]{4}$'))))
        and jsonb_typeof(p_media -> 'url') = 'string'
        and public._template_header_media_url_is_valid(p_media ->> 'url')
        and jsonb_typeof(p_media -> 'sha256') = 'string'
        and p_media ->> 'sha256' ~ '^[0-9a-f]{64}$'
        and jsonb_typeof(p_media -> 'bytes') = 'number'
        and p_media ->> 'bytes' ~ '^[1-9][0-9]{0,8}$'
        and (p_media ->> 'bytes')::bigint <= case p_media ->> 'media_type'
            when 'image' then 5242880 else 16777216 end
        and jsonb_typeof(p_media -> 'checked_at') = 'string'
        and p_media ->> 'checked_at' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$',
        false)
$function$;

-- Las advertencias o los bloqueos: una lista de {code, field?, detail?}.
create function public._template_header_media_findings_are_valid(p_findings jsonb)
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

create table public.template_header_media (
    id uuid primary key default gen_random_uuid(),
    tenant_ref text not null check (tenant_ref ~ '^[a-z0-9][a-z0-9-]{0,127}$'),
    ally_ref text not null check (ally_ref ~ '^[a-z0-9][a-z0-9-]{0,127}$'),
    status text not null check (status in (
        'borrador', 'validada', 'publicada', 'retirada', 'vencida', 'descartada')),
    revision integer not null check (revision > 0),
    -- Para que plantilla: la bandeja de Chatwoot de la WABA, el nombre y el idioma, y el
    -- formato del encabezado leido del catalogo al proponer.
    inbox_id integer not null check (inbox_id > 0),
    template_name text not null check (template_name ~ '^[a-z0-9_]+$' and length(template_name) <= 512),
    template_language text not null check (template_language ~ '^[A-Za-z]{2,3}([_-][A-Za-z0-9]{2,8})?$'),
    header_format text not null check (header_format in ('IMAGE', 'VIDEO')),
    -- El medio: lo que el bridge bajo y midio, nunca lo que dijo el modelo.
    media_type text not null check (media_type in ('image', 'video')),
    url text not null check (public._template_header_media_url_is_valid(url)),
    sha256 text not null check (sha256 ~ '^[0-9a-f]{64}$'),
    bytes bigint not null check (bytes > 0 and bytes <= 16777216),
    content_type text not null check (content_type in ('image/png', 'image/jpeg', 'video/mp4')),
    video_codec text check (video_codec is null or video_codec ~ '^[A-Za-z0-9.-]{4}$'),
    audio_codec text check (audio_codec is null or audio_codec ~ '^[A-Za-z0-9.-]{4}$'),
    media_checked_at timestamptz not null,
    -- El recheo diario de una publicada (D-g): ok o con_problema. No cambia el estado: una
    -- publicada con problema sigue publicada (un flujo sin el medio fallaria igual en Meta).
    check_state text not null default 'ok' check (check_state in ('ok', 'con_problema')),
    last_check_at timestamptz,
    last_check_problem text check (last_check_problem is null
        or (length(last_check_problem) between 1 and 300 and last_check_problem !~ '[[:cntrl:]]')),
    warnings jsonb not null default '[]'::jsonb
        check (public._template_header_media_findings_are_valid(warnings)),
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
    retired_by_kind text check (retired_by_kind in ('slack', 'sistema')),
    retired_by_ref text,
    retire_reason text check (retire_reason is null or public._flow_store_free_text_is_valid(retire_reason)),
    replaced_by uuid references public.template_header_media (id) on delete restrict,
    closed_at timestamptz,
    closed_by_kind text check (closed_by_kind in ('slack', 'sistema')),
    closed_by_ref text,
    close_reason text check (close_reason is null or public._flow_store_free_text_is_valid(close_reason)),
    created_at timestamptz not null default clock_timestamp(),
    updated_at timestamptz not null default clock_timestamp(),
    constraint template_header_media_kind_coherent check (
        (header_format = 'IMAGE' and media_type = 'image' and content_type in ('image/png', 'image/jpeg')
         and video_codec is null and audio_codec is null and bytes <= 5242880)
        or (header_format = 'VIDEO' and media_type = 'video' and content_type = 'video/mp4'
            and video_codec is not null)),
    constraint template_header_media_requested_by
        check (public._flow_store_actor_is_valid(requested_by_kind, requested_by_ref)),
    constraint template_header_media_approved_by
        check (approved_by_slack is null or public._flow_store_actor_is_valid('slack', approved_by_slack)),
    constraint template_header_media_retired_by
        check ((retired_by_kind is null and retired_by_ref is null)
               or public._flow_store_actor_is_valid(retired_by_kind, retired_by_ref)),
    constraint template_header_media_closed_by
        check ((closed_by_kind is null and closed_by_ref is null)
               or public._flow_store_actor_is_valid(closed_by_kind, closed_by_ref)),
    constraint template_header_media_check_coherent
        check ((check_state = 'ok' and last_check_problem is null)
               or (check_state = 'con_problema' and last_check_problem is not null and last_check_at is not null)),
    -- El CASE entero adentro de coalesce: una comparacion con NULL no deja pasar la fila.
    constraint template_header_media_state_coherent check (coalesce(case status
        when 'borrador' then fingerprint is null and validated_at is null and expires_at is null
            and approved_at is null and approved_by_slack is null and retired_at is null and closed_at is null
        when 'validada' then fingerprint is not null and validation is not null and validated_at is not null
            and expires_at > validated_at and approved_at is null and retired_at is null and closed_at is null
        when 'publicada' then fingerprint is not null and approved_at is not null
            and approved_by_slack is not null and retired_at is null and closed_at is null
        when 'retirada' then approved_at is not null and approved_by_slack is not null
            and retired_at is not null and retired_by_kind is not null and retire_reason is not null
            and closed_at is null
        when 'vencida' then fingerprint is not null and expires_at is not null and approved_at is null
            and closed_at is not null and closed_by_kind = 'sistema'
        when 'descartada' then approved_at is null and closed_at is not null and closed_by_kind is not null
            and close_reason is not null
    end, false))
);

-- El id es un uuid y no un identity: una secuencia recibiria permisos por los
-- privilegios por defecto de Supabase.
create table public.template_header_media_events (
    id uuid primary key default gen_random_uuid(),
    tenant_ref text not null check (tenant_ref ~ '^[a-z0-9][a-z0-9-]{0,127}$'),
    ally_ref text not null check (ally_ref ~ '^[a-z0-9][a-z0-9-]{0,127}$'),
    media_id uuid not null references public.template_header_media (id) on delete restrict,
    event_type text not null check (event_type in (
        'template_media_draft_saved', 'template_media_validation_blocked', 'template_media_validated',
        'template_media_expired', 'template_media_published', 'template_media_publish_refused',
        'template_media_discarded', 'template_media_retired', 'template_media_replaced',
        'template_media_check_problem', 'template_media_check_ok')),
    actor_kind text not null check (actor_kind in ('automation_expert', 'slack', 'operador', 'sistema')),
    actor_ref text not null,
    reason_code text not null check (reason_code ~ '^[a-z][a-z0-9_:]{0,79}$'),
    data jsonb not null default '{}'::jsonb check (jsonb_typeof(data) = 'object'
        and octet_length(data::text) <= 16384),
    created_at timestamptz not null default clock_timestamp(),
    constraint template_header_media_events_actor
        check (public._flow_store_actor_is_valid(actor_kind, actor_ref))
);

-- Una sola publicada por plantilla e idioma de la bandeja (la regla del envio), y una
-- sola abierta (borrador o validada) por lo mismo: dos propuestas en vuelo para la misma
-- plantilla no se pisan.
create unique index template_header_media_published_once
    on public.template_header_media (tenant_ref, ally_ref, inbox_id, template_name, template_language)
    where status = 'publicada';
create unique index template_header_media_open_once
    on public.template_header_media (tenant_ref, ally_ref, inbox_id, template_name, template_language)
    where status in ('borrador', 'validada');
create index template_header_media_instance_time_idx
    on public.template_header_media (tenant_ref, ally_ref, created_at desc);
create index template_header_media_events_media_time_idx
    on public.template_header_media_events (media_id, created_at);

alter table public.template_header_media enable row level security;
alter table public.template_header_media_events enable row level security;

-- ===========================================================================
-- 3. Los disparadores.
-- ===========================================================================

create function public.reject_template_header_media_mutation()
returns trigger
language plpgsql
security invoker
set search_path = pg_catalog, pg_temp
as $function$
begin
    raise exception using errcode = '55000', message = case tg_table_name
        when 'template_header_media_events' then 'template_media_event_is_append_only'
        else 'template_media_is_permanent'
    end;
end;
$function$;

-- El recorrido. Desde validada el contenido queda congelado (volver a borrador es
-- rehacerlo, con otra revision); desde publicada, tambien la aprobacion (solo cambia el
-- recheo); un estado final no acepta ningun UPDATE.
create function public.validate_template_header_media_change()
returns trigger
language plpgsql
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
begin
    if old.status in ('retirada', 'vencida', 'descartada') then
        raise exception using errcode = '55000', message = 'template_media_frozen';
    end if;
    if row(new.id, new.tenant_ref, new.ally_ref, new.inbox_id, new.template_name, new.template_language,
           new.requested_by_kind, new.requested_by_ref, new.created_at)
       is distinct from row(old.id, old.tenant_ref, old.ally_ref, old.inbox_id, old.template_name,
           old.template_language, old.requested_by_kind, old.requested_by_ref, old.created_at) then
        raise exception using errcode = '55000', message = 'template_media_identity_is_immutable';
    end if;
    if new.status is distinct from old.status and not (
        (old.status = 'borrador' and new.status in ('validada', 'descartada'))
        or (old.status = 'validada' and new.status in ('borrador', 'publicada', 'descartada', 'vencida'))
        or (old.status = 'publicada' and new.status = 'retirada')
    ) then
        raise exception using errcode = '23514', message = 'template_media_transition_invalid';
    end if;
    if old.status <> 'publicada' and row(new.check_state, new.last_check_at, new.last_check_problem)
       is distinct from row(old.check_state, old.last_check_at, old.last_check_problem) then
        raise exception using errcode = '55000', message = 'template_media_check_only_published';
    end if;
    if old.status = 'borrador' or (old.status = 'validada' and new.status = 'borrador') then
        if new.status = 'borrador'
           and row(new.header_format, new.media_type, new.url, new.sha256, new.bytes, new.content_type,
                   new.video_codec, new.audio_codec, new.media_checked_at, new.purpose)
               is distinct from row(old.header_format, old.media_type, old.url, old.sha256, old.bytes,
                   old.content_type, old.video_codec, old.audio_codec, old.media_checked_at, old.purpose)
           and new.revision is distinct from old.revision + 1 then
            raise exception using errcode = '23514', message = 'template_media_revision_must_increment';
        end if;
        if old.status = 'borrador' and new.status <> 'borrador'
           and row(new.header_format, new.media_type, new.url, new.sha256, new.bytes, new.content_type,
                   new.video_codec, new.audio_codec, new.media_checked_at, new.purpose, new.revision)
               is distinct from row(old.header_format, old.media_type, old.url, old.sha256, old.bytes,
                   old.content_type, old.video_codec, old.audio_codec, old.media_checked_at, old.purpose,
                   old.revision) then
            raise exception using errcode = '55000', message = 'template_media_frozen';
        end if;
    else
        if row(new.header_format, new.media_type, new.url, new.sha256, new.bytes, new.content_type,
               new.video_codec, new.audio_codec, new.media_checked_at, new.warnings, new.purpose, new.revision,
               new.fingerprint, new.validated_at, new.validation)
           is distinct from row(old.header_format, old.media_type, old.url, old.sha256, old.bytes,
               old.content_type, old.video_codec, old.audio_codec, old.media_checked_at, old.warnings,
               old.purpose, old.revision, old.fingerprint, old.validated_at, old.validation) then
            raise exception using errcode = '55000', message = 'template_media_frozen';
        end if;
        if old.status = 'publicada'
           and row(new.approved_at, new.approved_by_slack)
               is distinct from row(old.approved_at, old.approved_by_slack) then
            raise exception using errcode = '55000', message = 'template_media_frozen';
        end if;
    end if;
    return new;
end;
$function$;

create trigger template_header_media_validate
before update on public.template_header_media
for each row execute function public.validate_template_header_media_change();
create trigger template_header_media_permanent
before delete on public.template_header_media
for each row execute function public.reject_template_header_media_mutation();
create trigger template_header_media_no_truncate
before truncate on public.template_header_media
for each statement execute function public.reject_template_header_media_mutation();
create trigger template_header_media_set_updated_at
before update on public.template_header_media
for each row execute function public.set_updated_at();
create trigger template_header_media_events_append_only
before update or delete on public.template_header_media_events
for each row execute function public.reject_template_header_media_mutation();
create trigger template_header_media_events_no_truncate
before truncate on public.template_header_media_events
for each statement execute function public.reject_template_header_media_mutation();

-- ===========================================================================
-- 4. Los helpers internos (security invoker, de nadie de la API).
-- ===========================================================================

create function public._template_header_media_event(
    p_media public.template_header_media, p_event_type text, p_actor_kind text, p_actor_ref text,
    p_reason_code text, p_data jsonb)
returns void
language sql
volatile
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
    insert into public.template_header_media_events (tenant_ref, ally_ref, media_id, event_type,
        actor_kind, actor_ref, reason_code, data)
    values (p_media.tenant_ref, p_media.ally_ref, p_media.id, p_event_type,
        p_actor_kind, p_actor_ref, p_reason_code, coalesce(p_data, '{}'::jsonb))
$function$;

-- La huella la calcula solo la base, al congelar, sobre todo lo que se va a aprobar:
-- la plantilla, el link y lo que el bridge midio del archivo (con su sha256).
create function public._template_header_media_fingerprint(p_media public.template_header_media)
returns text
language sql
stable
security invoker
set search_path = pg_catalog, pg_temp
as $function$
    select encode(sha256(convert_to(jsonb_build_object(
        'contract', 'template-header-media-v1', 'media_id', p_media.id, 'revision', p_media.revision,
        'inbox_id', p_media.inbox_id, 'template_name', p_media.template_name,
        'template_language', p_media.template_language, 'header_format', p_media.header_format,
        'media_type', p_media.media_type, 'url', p_media.url, 'sha256', p_media.sha256,
        'bytes', p_media.bytes, 'content_type', p_media.content_type, 'video_codec', p_media.video_codec,
        'audio_codec', p_media.audio_codec, 'purpose', p_media.purpose)::text, 'UTF8')), 'hex')
$function$;

-- Con la fila ya bloqueada: si esta validada y vencio, la pasa a vencida con
-- sistema/vencimiento y deja su evento. No hay barrido.
create function public._template_header_media_expire_if_due(p_media public.template_header_media)
returns boolean
language plpgsql
volatile
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
begin
    if p_media.status is distinct from 'validada'
       or not coalesce(clock_timestamp() >= p_media.expires_at, false) then
        return false;
    end if;
    update public.template_header_media
       set status = 'vencida', closed_at = clock_timestamp(), closed_by_kind = 'sistema',
           closed_by_ref = 'vencimiento'
     where id = p_media.id;
    perform public._template_header_media_event(p_media, 'template_media_expired', 'sistema', 'vencimiento',
        'template_media_expired', jsonb_build_object('expires_at', p_media.expires_at));
    return true;
end;
$function$;

-- Vence, con su evento, las validadas de la instancia que ya pasaron sus 24 horas. Lo
-- llama proponer antes de mirar la plantilla: una validada vencida no ocupa el lugar.
create function public._template_header_media_expire_due(p_tenant_ref text, p_ally_ref text)
returns void
language plpgsql
volatile
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_media public.template_header_media%rowtype;
begin
    for v_media in
        select * from public.template_header_media m
         where m.tenant_ref = p_tenant_ref and m.ally_ref = p_ally_ref
           and m.status = 'validada' and clock_timestamp() >= m.expires_at
         order by m.id
         for update
    loop
        perform public._template_header_media_expire_if_due(v_media);
    end loop;
end;
$function$;

-- El lock por instancia (el mismo de proponer, publicar y retirar) y la fila bloqueada.
create function public._template_header_media_lock(p_tenant_ref text, p_ally_ref text, p_media_id uuid)
returns public.template_header_media
language plpgsql
volatile
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_media public.template_header_media%rowtype;
begin
    perform set_config('lock_timeout', '5s', true);
    perform pg_advisory_xact_lock(hashtextextended(
        'template_header_media:' || p_tenant_ref || ':' || p_ally_ref, 0));
    select * into v_media from public.template_header_media m
     where m.id = p_media_id and m.tenant_ref = p_tenant_ref and m.ally_ref = p_ally_ref
     for update;
    if not found then
        raise exception using errcode = 'P0002', message = 'template_media_not_found';
    end if;
    return v_media;
end;
$function$;

-- Lo que se muestra de una propuesta al agente y a la pagina. Nunca quien la pidio ni
-- quien la aprobo (ningun ID de Slack). ``publicada_actual``: el medio que hoy esta
-- publicado para la misma plantilla, si es otro (lo que esta propuesta reemplazaria).
create function public._template_header_media_view(p_media public.template_header_media)
returns jsonb
language sql
stable
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
    select jsonb_build_object(
        'media_id', p_media.id,
        'status', p_media.status,
        'effective_status', case
            when p_media.status = 'validada' and clock_timestamp() >= p_media.expires_at then 'vencida'
            else p_media.status end,
        'revision', p_media.revision,
        'inbox_id', p_media.inbox_id,
        'plantilla', p_media.template_name,
        'idioma', p_media.template_language,
        'formato', p_media.header_format,
        'medio', jsonb_build_object(
            'tipo', p_media.media_type,
            'url', p_media.url,
            'sha256', p_media.sha256,
            'bytes', p_media.bytes,
            'content_type', p_media.content_type,
            'video_codec', p_media.video_codec,
            'audio_codec', p_media.audio_codec,
            'medido_en', p_media.media_checked_at),
        'recheo', jsonb_build_object(
            'estado', p_media.check_state,
            'ultimo', p_media.last_check_at,
            'problema', p_media.last_check_problem),
        'advertencias', p_media.warnings,
        'purpose', p_media.purpose,
        'validation', p_media.validation,
        'fingerprint', p_media.fingerprint,
        'validated_at', p_media.validated_at,
        'expires_at', p_media.expires_at,
        'approved_at', p_media.approved_at,
        'retired_at', p_media.retired_at,
        'replaced_by', p_media.replaced_by,
        'closed_at', p_media.closed_at,
        'closed_by_kind', p_media.closed_by_kind,
        'created_at', p_media.created_at,
        'publicada_actual', (
            select jsonb_build_object('media_id', c.id, 'tipo', c.media_type, 'url', c.url,
                                      'sha256', c.sha256, 'approved_at', c.approved_at)
              from public.template_header_media c
             where c.tenant_ref = p_media.tenant_ref and c.ally_ref = p_media.ally_ref
               and c.inbox_id = p_media.inbox_id and c.template_name = p_media.template_name
               and c.template_language = p_media.template_language and c.status = 'publicada'
               and c.id <> p_media.id),
        'events', coalesce((
            select jsonb_agg(jsonb_build_object('event_type', e.event_type, 'actor_kind', e.actor_kind,
                                                'reason_code', e.reason_code, 'created_at', e.created_at)
                             order by e.created_at desc, e.id)
              from (select * from public.template_header_media_events e
                     where e.media_id = p_media.id
                     order by e.created_at desc, e.id limit 50) e), '[]'::jsonb))
$function$;

-- Las abiertas del agente: un borrador o una validada sin vencer.
create function public._template_header_media_open(p_tenant_ref text, p_ally_ref text)
returns integer
language sql
stable
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
    select count(*)::integer from public.template_header_media m
     where m.tenant_ref = p_tenant_ref and m.ally_ref = p_ally_ref
       and (m.status = 'borrador' or (m.status = 'validada' and clock_timestamp() < m.expires_at))
$function$;

-- ===========================================================================
-- 5. Las cuatro del Automation Expert.
-- ===========================================================================

-- Proponer: guardar o rehacer un borrador. Sin p_media_id crea una propuesta nueva.
-- Rehacer tambien vale sobre una validada que nadie publico; la huella se borra, asi que
-- una pagina abierta antes ya no puede publicarla. La plantilla no puede ser la de otra
-- propuesta abierta de la instancia; si ya tiene un medio publicado, la propuesta lo
-- reemplazaria al publicarse (D-f): no se frena aca, el bridge lo avisa.
create function public.save_template_header_media_draft_v1(
    p_instance jsonb, p_media_id uuid, p_expected_revision integer, p_media jsonb, p_warnings jsonb,
    p_purpose text, p_requested_by_ref text)
returns jsonb
language plpgsql
volatile
security definer
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_instance record;
    v_media public.template_header_media%rowtype;
    v_open integer;
begin
    v_instance := public._flow_store_instance(p_instance);
    if not public._flow_store_actor_is_valid('automation_expert', p_requested_by_ref) then
        raise exception using errcode = '22023', message = 'flow_store_actor_invalid';
    end if;
    if not public._flow_store_free_text_is_valid(p_purpose) then
        raise exception using errcode = '22023', message = 'flow_store_text_invalid';
    end if;
    if not coalesce(public._template_header_media_is_valid(p_media), false) then
        raise exception using errcode = '22023', message = 'template_media_invalid';
    end if;
    if not coalesce(public._template_header_media_findings_are_valid(p_warnings), false) then
        raise exception using errcode = '22023', message = 'template_media_warnings_invalid';
    end if;
    if (p_media_id is null) is distinct from (p_expected_revision is null) then
        raise exception using errcode = '22023', message = 'template_media_redo_invalid';
    end if;

    -- Un lock por instancia: dos propuestas a la vez no pasan el tope ni toman la misma plantilla.
    perform set_config('lock_timeout', '5s', true);
    perform pg_advisory_xact_lock(hashtextextended(
        'template_header_media:' || v_instance.o_tenant_ref || ':' || v_instance.o_ally_ref, 0));
    perform public._template_header_media_expire_due(v_instance.o_tenant_ref, v_instance.o_ally_ref);

    if p_media_id is not null then
        select * into v_media from public.template_header_media m
         where m.id = p_media_id and m.tenant_ref = v_instance.o_tenant_ref and m.ally_ref = v_instance.o_ally_ref
         for update;
        if not found then
            raise exception using errcode = 'P0002', message = 'template_media_not_found';
        end if;
        if v_media.status = 'vencida' then
            return jsonb_build_object('ok', false, 'reason_code', 'template_media_expired');
        end if;
        if v_media.status not in ('borrador', 'validada') then
            return jsonb_build_object('ok', false, 'reason_code', 'template_media_not_draft',
                'status', v_media.status);
        end if;
        if v_media.revision is distinct from p_expected_revision then
            return jsonb_build_object('ok', false, 'reason_code', 'template_media_revision_mismatch',
                'revision', v_media.revision);
        end if;
        if v_media.revision >= 100 then
            return jsonb_build_object('ok', false, 'reason_code', 'template_media_revision_limit');
        end if;
        if row(v_media.inbox_id, v_media.template_name, v_media.template_language)
           is distinct from row((p_media ->> 'inbox_id')::integer, p_media ->> 'template_name',
                                p_media ->> 'language') then
            return jsonb_build_object('ok', false, 'reason_code', 'template_media_template_is_immutable');
        end if;
    else
        v_open := public._template_header_media_open(v_instance.o_tenant_ref, v_instance.o_ally_ref);
        if v_open >= 5 then
            return jsonb_build_object('ok', false, 'reason_code', 'template_media_open_limit', 'open', v_open);
        end if;
        if exists (
            select 1 from public.template_header_media m
             where m.tenant_ref = v_instance.o_tenant_ref and m.ally_ref = v_instance.o_ally_ref
               and m.inbox_id = (p_media ->> 'inbox_id')::integer
               and m.template_name = p_media ->> 'template_name'
               and m.template_language = p_media ->> 'language'
               and m.status in ('borrador', 'validada')) then
            return jsonb_build_object('ok', false, 'reason_code', 'template_media_template_taken');
        end if;
    end if;

    if p_media_id is null then
        insert into public.template_header_media (tenant_ref, ally_ref, status, revision, inbox_id,
            template_name, template_language, header_format, media_type, url, sha256, bytes, content_type,
            video_codec, audio_codec, media_checked_at, warnings, purpose, requested_by_kind, requested_by_ref)
        values (v_instance.o_tenant_ref, v_instance.o_ally_ref, 'borrador', 1,
            (p_media ->> 'inbox_id')::integer, p_media ->> 'template_name', p_media ->> 'language',
            p_media ->> 'header_format', p_media ->> 'media_type', p_media ->> 'url', p_media ->> 'sha256',
            (p_media ->> 'bytes')::bigint, p_media ->> 'content_type', p_media ->> 'video_codec',
            p_media ->> 'audio_codec', (p_media ->> 'checked_at')::timestamptz, p_warnings, p_purpose,
            'automation_expert', p_requested_by_ref)
        returning * into v_media;
    else
        update public.template_header_media
           set status = 'borrador', revision = revision + 1, header_format = p_media ->> 'header_format',
               media_type = p_media ->> 'media_type', url = p_media ->> 'url', sha256 = p_media ->> 'sha256',
               bytes = (p_media ->> 'bytes')::bigint, content_type = p_media ->> 'content_type',
               video_codec = p_media ->> 'video_codec', audio_codec = p_media ->> 'audio_codec',
               media_checked_at = (p_media ->> 'checked_at')::timestamptz, warnings = p_warnings,
               purpose = p_purpose, validation = null, fingerprint = null, validated_at = null,
               expires_at = null
         where id = v_media.id
        returning * into v_media;
    end if;

    perform public._template_header_media_event(v_media, 'template_media_draft_saved', 'automation_expert',
        p_requested_by_ref, 'template_media_draft_saved', jsonb_build_object(
            'revision', v_media.revision,
            'template_name', v_media.template_name,
            'sha256', v_media.sha256,
            'purpose_sha256', encode(sha256(convert_to(p_purpose, 'UTF8')), 'hex'),
            'warnings', (select coalesce(jsonb_agg(f ->> 'code'), '[]'::jsonb)
                           from jsonb_array_elements(p_warnings) f)));
    return jsonb_build_object('ok', true, 'media_id', v_media.id, 'revision', v_media.revision,
        'status', v_media.status);
end;
$function$;

-- Registrar la validacion que corrio el bridge (con el catalogo y el archivo releidos en
-- el momento). La base no corre las reglas: exige que el sha256 que bajo el bridge sea el
-- guardado (p_sha256) y arma ella la huella. Sin bloqueos, congela la propuesta 24 horas.
create function public.record_template_header_media_validation_v1(
    p_instance jsonb, p_media_id uuid, p_revision integer, p_validator jsonb, p_result jsonb,
    p_sha256 text, p_requested_by_ref text)
returns jsonb
language plpgsql
volatile
security definer
set search_path = pg_catalog, public, pg_temp
set lock_timeout = '5s'
as $function$
declare
    v_instance record;
    v_media public.template_header_media%rowtype;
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
        and p_validator ->> 'contract' = 'template-header-media-v1'
        and jsonb_typeof(p_validator -> 'rules_version') = 'number'
        and p_validator ->> 'rules_version' ~ '^[1-9][0-9]{0,3}$'
        and p_validator ->> 'product_version' ~ '^v?[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$'
        and p_validator ->> 'git_sha' ~ '^[0-9a-f]{7,40}$', false) then
        raise exception using errcode = '22023', message = 'template_media_validator_invalid';
    end if;
    if not coalesce(jsonb_typeof(p_result) = 'object'
        and (select array_agg(k order by k) from jsonb_object_keys(p_result) k) = array['blocks', 'warnings']
        and public._template_header_media_findings_are_valid(p_result -> 'blocks')
        and public._template_header_media_findings_are_valid(p_result -> 'warnings'), false) then
        raise exception using errcode = '22023', message = 'template_media_result_invalid';
    end if;
    if p_revision is null then
        raise exception using errcode = '22023', message = 'template_media_revision_invalid';
    end if;
    if p_sha256 is null or p_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception using errcode = '22023', message = 'template_media_sha256_invalid';
    end if;

    select * into v_media from public.template_header_media m
     where m.id = p_media_id and m.tenant_ref = v_instance.o_tenant_ref and m.ally_ref = v_instance.o_ally_ref
     for update;
    if not found then
        raise exception using errcode = 'P0002', message = 'template_media_not_found';
    end if;
    select count(*) into v_validations from public.template_header_media_events e
     where e.media_id = v_media.id
       and e.event_type in ('template_media_validated', 'template_media_validation_blocked');
    if v_validations >= 100 then
        return jsonb_build_object('ok', false, 'reason_code', 'template_media_validation_limit');
    end if;
    if v_media.status is distinct from 'borrador' then
        return jsonb_build_object('ok', false, 'reason_code', 'template_media_not_draft',
            'status', v_media.status);
    end if;
    if v_media.revision is distinct from p_revision then
        return jsonb_build_object('ok', false, 'reason_code', 'template_media_revision_mismatch',
            'revision', v_media.revision);
    end if;
    if v_media.sha256 is distinct from p_sha256 then
        return jsonb_build_object('ok', false, 'reason_code', 'template_media_file_changed');
    end if;

    v_validation := jsonb_build_object('validator', p_validator, 'result', p_result);
    if jsonb_array_length(p_result -> 'blocks') > 0 then
        update public.template_header_media set validation = v_validation where id = v_media.id;
        perform public._template_header_media_event(v_media, 'template_media_validation_blocked',
            'automation_expert', p_requested_by_ref, 'template_media_validation_blocked',
            jsonb_build_object('revision', v_media.revision,
                'codes', (select coalesce(jsonb_agg(f ->> 'code'), '[]'::jsonb)
                            from jsonb_array_elements(p_result -> 'blocks') f),
                'validator', p_validator));
        return jsonb_build_object('ok', true, 'status', 'borrador',
            'blocks', jsonb_array_length(p_result -> 'blocks'));
    end if;

    v_now := clock_timestamp();
    v_fingerprint := public._template_header_media_fingerprint(v_media);
    update public.template_header_media
       set status = 'validada', fingerprint = v_fingerprint, validated_at = v_now,
           expires_at = v_now + interval '24 hours', validation = v_validation,
           warnings = p_result -> 'warnings'
     where id = v_media.id
    returning * into v_media;
    perform public._template_header_media_event(v_media, 'template_media_validated', 'automation_expert',
        p_requested_by_ref, 'template_media_validated', jsonb_build_object('revision', v_media.revision,
            'fingerprint', v_fingerprint, 'validator', p_validator,
            'warnings', (select coalesce(jsonb_agg(f ->> 'code'), '[]'::jsonb)
                           from jsonb_array_elements(p_result -> 'warnings') f),
            'expires_at', v_media.expires_at));
    return jsonb_build_object('ok', true, 'status', 'validada', 'fingerprint', v_fingerprint,
        'expires_at', v_media.expires_at);
end;
$function$;

-- Obtener una propuesta, sin el ID de Slack de nadie.
create function public.get_template_header_media_v1(p_instance jsonb, p_media_id uuid)
returns jsonb
language plpgsql
stable
security definer
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_instance record;
    v_media public.template_header_media%rowtype;
begin
    v_instance := public._flow_store_instance(p_instance);
    select * into v_media from public.template_header_media m
     where m.id = p_media_id and m.tenant_ref = v_instance.o_tenant_ref and m.ally_ref = v_instance.o_ally_ref;
    if not found then
        raise exception using errcode = 'P0002', message = 'template_media_not_found';
    end if;
    return public._template_header_media_view(v_media);
end;
$function$;

-- Las propuestas de la instancia, de la mas nueva a la mas vieja, hasta p_limit (1 a 50).
-- Con p_only_open: los borradores, las validadas sin vencer y las publicadas. Ademas,
-- siempre y sin tope, las publicadas (plantilla, idioma, tipo y recheo) y las abiertas:
-- lo que el bridge mira para decir que plantilla ya tiene medio y cual esta tomada.
create function public.list_template_header_media_v1(p_instance jsonb, p_only_open boolean, p_limit integer)
returns jsonb
language plpgsql
stable
security definer
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_instance record;
    v_rows jsonb;
    v_published jsonb;
    v_taken jsonb;
begin
    v_instance := public._flow_store_instance(p_instance);
    if p_only_open is null or p_limit is null or p_limit < 1 or p_limit > 50 then
        raise exception using errcode = '22023', message = 'template_media_list_parameters_invalid';
    end if;
    select coalesce(jsonb_agg(row_data order by created_at desc, media_id), '[]'::jsonb)
      into v_rows
      from (
        select m.created_at, m.id as media_id, jsonb_build_object(
                   'media_id', m.id,
                   'status', m.status,
                   'effective_status', case
                       when m.status = 'validada' and clock_timestamp() >= m.expires_at then 'vencida'
                       else m.status end,
                   'revision', m.revision,
                   'plantilla', m.template_name,
                   'idioma', m.template_language,
                   'formato', m.header_format,
                   'tipo', m.media_type,
                   'url', m.url,
                   'bytes', m.bytes,
                   'recheo', m.check_state,
                   'advertencias', (select coalesce(jsonb_agg(f ->> 'code'), '[]'::jsonb)
                                      from jsonb_array_elements(m.warnings) f),
                   'purpose', m.purpose,
                   'expires_at', m.expires_at,
                   'approved_at', m.approved_at,
                   'retired_at', m.retired_at,
                   'closed_at', m.closed_at,
                   'created_at', m.created_at) as row_data
          from public.template_header_media m
         where m.tenant_ref = v_instance.o_tenant_ref and m.ally_ref = v_instance.o_ally_ref
           and (not p_only_open
                or m.status in ('borrador', 'publicada')
                or (m.status = 'validada' and clock_timestamp() < m.expires_at))
         order by m.created_at desc, m.id
         limit p_limit) listed;
    select coalesce(jsonb_agg(jsonb_build_object(
               'media_id', m.id, 'inbox_id', m.inbox_id, 'plantilla', m.template_name,
               'idioma', m.template_language, 'tipo', m.media_type, 'recheo', m.check_state,
               'approved_at', m.approved_at)
             order by m.template_name, m.template_language), '[]'::jsonb)
      into v_published
      from public.template_header_media m
     where m.tenant_ref = v_instance.o_tenant_ref and m.ally_ref = v_instance.o_ally_ref
       and m.status = 'publicada';
    select coalesce(jsonb_agg(jsonb_build_object(
               'media_id', m.id, 'status', m.status, 'inbox_id', m.inbox_id, 'plantilla', m.template_name,
               'idioma', m.template_language)
             order by m.created_at, m.id), '[]'::jsonb)
      into v_taken
      from public.template_header_media m
     where m.tenant_ref = v_instance.o_tenant_ref and m.ally_ref = v_instance.o_ally_ref
       and (m.status = 'borrador' or (m.status = 'validada' and clock_timestamp() < m.expires_at));
    return jsonb_build_object('media', v_rows, 'published', v_published, 'taken', v_taken,
        'open', public._template_header_media_open(v_instance.o_tenant_ref, v_instance.o_ally_ref),
        'open_limit', 5, 'database_at', clock_timestamp());
end;
$function$;

-- ===========================================================================
-- 6. Las de la pagina (solo flow_change_approver, con la sesion viva).
-- ===========================================================================

create function public.approver_get_template_header_media_v1(p_instance jsonb, p_session_hash text,
                                                             p_media_id uuid)
returns jsonb
language plpgsql
volatile
security definer
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_instance record;
    v_media public.template_header_media%rowtype;
begin
    v_instance := public._flow_store_instance(p_instance);
    perform public._flow_approval_session_actor(v_instance.o_tenant_ref, v_instance.o_ally_ref, p_session_hash);
    select * into v_media from public.template_header_media m
     where m.id = p_media_id and m.tenant_ref = v_instance.o_tenant_ref and m.ally_ref = v_instance.o_ally_ref;
    if not found then
        raise exception using errcode = 'P0002', message = 'template_media_not_found';
    end if;
    return public._template_header_media_view(v_media);
end;
$function$;

-- Publicar: el si de una persona de la lista, con la huella que mostro la pagina y el
-- sha256 que el bridge acaba de bajar del link (tiene que ser el validado: si el archivo
-- cambio, no se publica). Retira en la misma transaccion la publicada anterior de la
-- misma plantilla e idioma (D-f), con su evento. Una segunda vez devuelve ya_publicada.
create function public.approver_publish_template_header_media_v1(
    p_instance jsonb, p_session_hash text, p_media_id uuid, p_fingerprint text, p_sha256 text)
returns jsonb
language plpgsql
volatile
security definer
set search_path = pg_catalog, public, pg_temp
set lock_timeout = '5s'
as $function$
declare
    v_instance record;
    v_actor text;
    v_media public.template_header_media%rowtype;
    v_previous public.template_header_media%rowtype;
begin
    v_instance := public._flow_store_instance(p_instance);
    v_actor := public._flow_approval_session_actor(v_instance.o_tenant_ref, v_instance.o_ally_ref, p_session_hash);
    if not coalesce(p_fingerprint ~ '^[0-9a-f]{64}$', false) then
        raise exception using errcode = '22023', message = 'template_media_fingerprint_invalid';
    end if;
    if not coalesce(p_sha256 ~ '^[0-9a-f]{64}$', false) then
        raise exception using errcode = '22023', message = 'template_media_sha256_invalid';
    end if;
    v_media := public._template_header_media_lock(v_instance.o_tenant_ref, v_instance.o_ally_ref, p_media_id);
    if v_media.status = 'publicada' then
        return jsonb_build_object('ok', true, 'replayed', true, 'status', 'publicada',
            'reason_code', 'ya_publicada');
    end if;
    if public._template_header_media_expire_if_due(v_media) then
        return jsonb_build_object('ok', false, 'reason_code', 'template_media_expired');
    end if;
    if v_media.status is distinct from 'validada' then
        return jsonb_build_object('ok', false, 'reason_code', 'template_media_not_validated',
            'status', v_media.status);
    end if;
    -- La huella se recalcula: lo que se publica es exactamente lo validado.
    if p_fingerprint is distinct from v_media.fingerprint
       or v_media.fingerprint is distinct from public._template_header_media_fingerprint(v_media) then
        raise exception using errcode = '22023', message = 'template_media_fingerprint_mismatch';
    end if;
    if p_sha256 is distinct from v_media.sha256 then
        perform public._template_header_media_event(v_media, 'template_media_publish_refused', 'slack', v_actor,
            'template_media_file_changed', jsonb_build_object('fingerprint', v_media.fingerprint));
        return jsonb_build_object('ok', false, 'reason_code', 'template_media_file_changed');
    end if;

    select * into v_previous from public.template_header_media m
     where m.tenant_ref = v_media.tenant_ref and m.ally_ref = v_media.ally_ref and m.inbox_id = v_media.inbox_id
       and m.template_name = v_media.template_name and m.template_language = v_media.template_language
       and m.status = 'publicada'
     for update;
    if found then
        update public.template_header_media
           set status = 'retirada', retired_at = clock_timestamp(), retired_by_kind = 'slack',
               retired_by_ref = v_actor, retire_reason = 'reemplazada por otro medio aprobado',
               replaced_by = v_media.id
         where id = v_previous.id;
        perform public._template_header_media_event(v_previous, 'template_media_replaced', 'slack', v_actor,
            'template_media_replaced', jsonb_build_object('replaced_by', v_media.id));
    end if;
    update public.template_header_media
       set status = 'publicada', approved_at = clock_timestamp(), approved_by_slack = v_actor
     where id = v_media.id;
    perform public._template_header_media_event(v_media, 'template_media_published', 'slack', v_actor,
        'template_media_published', jsonb_build_object('fingerprint', v_media.fingerprint,
            'replaced', case when v_previous.id is null then null else v_previous.id end));
    return jsonb_build_object('ok', true, 'replayed', false, 'status', 'publicada',
        'replaced', case when v_previous.id is null then null else v_previous.id end);
end;
$function$;

create function public.approver_discard_template_header_media_v1(
    p_instance jsonb, p_session_hash text, p_media_id uuid, p_reason text)
returns jsonb
language plpgsql
volatile
security definer
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_instance record;
    v_actor text;
    v_media public.template_header_media%rowtype;
begin
    v_instance := public._flow_store_instance(p_instance);
    v_actor := public._flow_approval_session_actor(v_instance.o_tenant_ref, v_instance.o_ally_ref, p_session_hash);
    if not public._flow_store_free_text_is_valid(p_reason) then
        raise exception using errcode = '22023', message = 'flow_store_text_invalid';
    end if;
    v_media := public._template_header_media_lock(v_instance.o_tenant_ref, v_instance.o_ally_ref, p_media_id);
    if v_media.status = 'descartada' then
        return jsonb_build_object('ok', true, 'replayed', true, 'status', 'descartada');
    end if;
    if public._template_header_media_expire_if_due(v_media) then
        return jsonb_build_object('ok', false, 'reason_code', 'template_media_final', 'status', 'vencida');
    end if;
    if v_media.status not in ('borrador', 'validada') then
        return jsonb_build_object('ok', false, 'reason_code', 'template_media_final', 'status', v_media.status);
    end if;
    update public.template_header_media
       set status = 'descartada', closed_at = clock_timestamp(), closed_by_kind = 'slack',
           closed_by_ref = v_actor, close_reason = p_reason
     where id = v_media.id;
    perform public._template_header_media_event(v_media, 'template_media_discarded', 'slack', v_actor,
        'template_media_discarded', jsonb_build_object('from_status', v_media.status,
            'close_reason_sha256', encode(sha256(convert_to(p_reason, 'UTF8')), 'hex')));
    return jsonb_build_object('ok', true, 'replayed', false, 'status', 'descartada');
end;
$function$;

-- Retirar una publicada: la plantilla se queda sin medio de la capa (hoy no cambia nada
-- para nadie: nada que factura la lee hasta E4).
create function public.approver_retire_template_header_media_v1(
    p_instance jsonb, p_session_hash text, p_media_id uuid, p_reason text)
returns jsonb
language plpgsql
volatile
security definer
set search_path = pg_catalog, public, pg_temp
set lock_timeout = '5s'
as $function$
declare
    v_instance record;
    v_actor text;
    v_media public.template_header_media%rowtype;
begin
    v_instance := public._flow_store_instance(p_instance);
    v_actor := public._flow_approval_session_actor(v_instance.o_tenant_ref, v_instance.o_ally_ref, p_session_hash);
    if not public._flow_store_free_text_is_valid(p_reason) then
        raise exception using errcode = '22023', message = 'flow_store_text_invalid';
    end if;
    v_media := public._template_header_media_lock(v_instance.o_tenant_ref, v_instance.o_ally_ref, p_media_id);
    if v_media.status = 'retirada' then
        return jsonb_build_object('ok', true, 'replayed', true, 'status', 'retirada');
    end if;
    if v_media.status is distinct from 'publicada' then
        return jsonb_build_object('ok', false, 'reason_code', 'template_media_not_published',
            'status', v_media.status);
    end if;
    update public.template_header_media
       set status = 'retirada', retired_at = clock_timestamp(), retired_by_kind = 'slack',
           retired_by_ref = v_actor, retire_reason = p_reason
     where id = v_media.id;
    perform public._template_header_media_event(v_media, 'template_media_retired', 'slack', v_actor,
        'template_media_retired', jsonb_build_object(
            'retire_reason_sha256', encode(sha256(convert_to(p_reason, 'UTF8')), 'hex')));
    return jsonb_build_object('ok', true, 'replayed', false, 'status', 'retirada');
end;
$function$;

-- ===========================================================================
-- 7. Las del bridge (service_role).
-- ===========================================================================

-- Las publicadas de la bandeja de la instancia: plantilla e idioma -> el medio. E4 la va a
-- leer para mandar; hoy la lee solo el recheo diario. Security definer porque
-- service_role no lee template_header_media.
create function public.resolve_template_header_media_v1(p_instance jsonb, p_inbox_id integer)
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
    if p_inbox_id is null or p_inbox_id < 1 then
        raise exception using errcode = '22023', message = 'template_media_inbox_invalid';
    end if;
    return jsonb_build_object(
        'media', coalesce((
            select jsonb_agg(jsonb_build_object(
                       'media_id', m.id, 'plantilla', m.template_name, 'idioma', m.template_language,
                       'formato', m.header_format, 'tipo', m.media_type, 'url', m.url, 'sha256', m.sha256,
                       'bytes', m.bytes, 'recheo', m.check_state, 'ultimo_recheo', m.last_check_at,
                       'medido_en', m.media_checked_at, 'approved_at', m.approved_at)
                     order by m.template_name, m.template_language)
              from public.template_header_media m
             where m.tenant_ref = v_instance.o_tenant_ref and m.ally_ref = v_instance.o_ally_ref
               and m.inbox_id = p_inbox_id and m.status = 'publicada'), '[]'::jsonb),
        'database_at', clock_timestamp());
end;
$function$;

-- El resultado del recheo diario de una publicada (D-g): p_problem null = el link bajo y
-- el sha256 es el aprobado; si no, el problema en una linea. No cambia el estado ni el
-- contenido. Devuelve si el estado del recheo cambio, para avisar una sola vez.
create function public.record_template_header_media_check_v1(
    p_instance jsonb, p_media_id uuid, p_sha256 text, p_problem text)
returns jsonb
language plpgsql
volatile
security definer
set search_path = pg_catalog, public, pg_temp
set lock_timeout = '5s'
as $function$
declare
    v_instance record;
    v_media public.template_header_media%rowtype;
    v_state text;
    v_problem text;
begin
    v_instance := public._flow_store_instance(p_instance);
    if p_sha256 is not null and p_sha256 !~ '^[0-9a-f]{64}$' then
        raise exception using errcode = '22023', message = 'template_media_sha256_invalid';
    end if;
    if p_problem is not null and not (length(p_problem) between 1 and 300 and p_problem !~ '[[:cntrl:]]') then
        raise exception using errcode = '22023', message = 'template_media_problem_invalid';
    end if;
    select * into v_media from public.template_header_media m
     where m.id = p_media_id and m.tenant_ref = v_instance.o_tenant_ref and m.ally_ref = v_instance.o_ally_ref
     for update;
    if not found then
        raise exception using errcode = 'P0002', message = 'template_media_not_found';
    end if;
    if v_media.status is distinct from 'publicada' then
        return jsonb_build_object('ok', false, 'reason_code', 'template_media_not_published',
            'status', v_media.status);
    end if;
    v_problem := p_problem;
    if v_problem is null and p_sha256 is distinct from v_media.sha256 then
        v_problem := 'el archivo del link cambio desde que se aprobo';
    end if;
    v_state := case when v_problem is null then 'ok' else 'con_problema' end;
    update public.template_header_media
       set check_state = v_state, last_check_at = clock_timestamp(), last_check_problem = v_problem
     where id = v_media.id;
    if v_state is distinct from v_media.check_state then
        perform public._template_header_media_event(v_media,
            case v_state when 'ok' then 'template_media_check_ok' else 'template_media_check_problem' end,
            'sistema', 'recheo', case v_state when 'ok' then 'template_media_check_ok'
                                 else 'template_media_check_problem' end,
            jsonb_build_object('sha256', p_sha256));
    end if;
    return jsonb_build_object('ok', true, 'check_state', v_state,
        'changed', v_state is distinct from v_media.check_state);
end;
$function$;

-- ===========================================================================
-- 8. Los permisos. Las tablas, para nadie de la API. Las internas y los
--    disparadores, para nadie. Las cuatro del AE, solo para el AE; las cuatro de
--    la pagina, solo para flow_change_approver; las dos del bridge, solo para
--    service_role.
-- ===========================================================================

do $acl$
declare
    v_table text;
    v_function regprocedure;
    v_role text;
begin
    foreach v_table in array array['template_header_media', 'template_header_media_events'] loop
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
        'public._template_header_media_url_is_valid(text)',
        'public._template_header_media_is_valid(jsonb)',
        'public._template_header_media_findings_are_valid(jsonb)',
        'public.reject_template_header_media_mutation()',
        'public.validate_template_header_media_change()',
        'public._template_header_media_event(public.template_header_media,text,text,text,text,jsonb)',
        'public._template_header_media_fingerprint(public.template_header_media)',
        'public._template_header_media_expire_if_due(public.template_header_media)',
        'public._template_header_media_expire_due(text,text)',
        'public._template_header_media_lock(text,text,uuid)',
        'public._template_header_media_view(public.template_header_media)',
        'public._template_header_media_open(text,text)',
        'public.save_template_header_media_draft_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)',
        'public.record_template_header_media_validation_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)',
        'public.get_template_header_media_v1(jsonb,uuid)',
        'public.list_template_header_media_v1(jsonb,boolean,integer)',
        'public.approver_get_template_header_media_v1(jsonb,text,uuid)',
        'public.approver_publish_template_header_media_v1(jsonb,text,uuid,text,text)',
        'public.approver_discard_template_header_media_v1(jsonb,text,uuid,text)',
        'public.approver_retire_template_header_media_v1(jsonb,text,uuid,text)',
        'public.resolve_template_header_media_v1(jsonb,integer)',
        'public.record_template_header_media_check_v1(jsonb,uuid,text,text)'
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
            'public.save_template_header_media_draft_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)',
            'public.record_template_header_media_validation_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)',
            'public.get_template_header_media_v1(jsonb,uuid)',
            'public.list_template_header_media_v1(jsonb,boolean,integer)'
        ]::regprocedure[] loop
            execute format('grant execute on function %s to automation_expert_change', v_function);
        end loop;
    end if;
    -- El rol lo crea 20261028000100; una base sin el no lo nombra.
    if to_regrole('flow_change_approver') is not null then
        foreach v_function in array array[
            'public.approver_get_template_header_media_v1(jsonb,text,uuid)',
            'public.approver_publish_template_header_media_v1(jsonb,text,uuid,text,text)',
            'public.approver_discard_template_header_media_v1(jsonb,text,uuid,text)',
            'public.approver_retire_template_header_media_v1(jsonb,text,uuid,text)'
        ]::regprocedure[] loop
            execute format('grant execute on function %s to flow_change_approver', v_function);
        end loop;
    end if;
    if to_regrole('service_role') is not null then
        grant execute on function public.resolve_template_header_media_v1(jsonb, integer) to service_role;
        grant execute on function public.record_template_header_media_check_v1(jsonb, uuid, text, text)
            to service_role;
    end if;
end;
$acl$;

commit;
