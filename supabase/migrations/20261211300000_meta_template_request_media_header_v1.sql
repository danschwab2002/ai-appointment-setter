-- template-header-media-v1 §10 (G1-17 E5): una solicitud de plantilla a Meta
-- puede llevar un encabezado de imagen o video. Contratos:
-- docs/contracts/template-header-media-v1.md y template-request-v1.
--
-- Por que. Hasta hoy el borrador de una solicitud (meta_template_requests.draft,
-- 20261102000200) admite solo un encabezado de texto (encabezado). Para pedir a
-- Meta una plantilla con imagen o video, el borrador apunta al medio de la capa
-- (template_header_media, 20261211200000) que el AE propuso y valido para esa
-- plantilla: la clave nueva encabezado_medio, el uuid de ese medio. El bridge
-- arma el pedido con el encabezado IMAGE o VIDEO y un marcador en el handle; al
-- mandar, sube el archivo a Meta y lo reemplaza. La base no ve el archivo.
--
-- 1. public._meta_template_draft_is_valid(jsonb) se reemplaza (misma firma, la
--    usa el CHECK de meta_template_requests.draft y la RPC de guardar): acepta
--    ademas encabezado_medio, un uuid en texto, y nunca junto con encabezado
--    (un encabezado es de texto o de medio). Todo borrador que valia sigue
--    valiendo: la funcion nueva es la vieja mas una clave opcional. Las filas
--    que ya existen no se vuelven a chequear.
-- 2. Nada mas: el pedido congelado (_meta_template_meta_request_is_valid) no
--    mira los componentes, asi que un HEADER de medio ya entra. Sin tablas,
--    sin permisos nuevos (create or replace conserva los de la funcion, que es
--    interna de nadie).
--
-- Vuelta atrás: volver a la definicion de 20261102000200 solo si no hay ninguna
-- fila con encabezado_medio (si las hay, el reemplazo falla por el CHECK en las
-- filas nuevas que se escriban, no en las viejas).
--
-- Errores: 55000 si falta la base de 20261102000200 o si ya se aplico.

begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

do $already$
begin
    if to_regprocedure('public._meta_template_draft_is_valid(jsonb)') is null
       or to_regclass('public.meta_template_requests') is null
       or to_regclass('public.template_header_media') is null then
        raise exception using errcode = '55000', message = 'meta_template_request_media_header_prerequisite_missing';
    end if;
    if position('encabezado_medio' in pg_get_functiondef('public._meta_template_draft_is_valid(jsonb)'::regprocedure)) > 0 then
        raise exception using errcode = '55000', message = 'meta_template_request_media_header_already_applied';
    end if;
end;
$already$;

-- ===========================================================================
-- 1. El borrador acepta encabezado_medio.
-- ===========================================================================
create or replace function public._meta_template_draft_is_valid(p_draft jsonb)
returns boolean
language plpgsql
immutable
security invoker
set search_path = pg_catalog, pg_temp
as $function$
declare
    v_keys text[];
begin
    if jsonb_typeof(p_draft) is distinct from 'object' or octet_length(p_draft::text) > 16384 then
        return false;
    end if;
    select array_agg(k order by k) into v_keys from jsonb_object_keys(p_draft) k;
    if not v_keys <@ array['botones', 'categoria', 'cuerpo', 'encabezado', 'encabezado_medio', 'idioma', 'nombre',
                           'pie', 'variables']
       or not v_keys @> array['botones', 'categoria', 'cuerpo', 'idioma', 'nombre', 'variables'] then
        return false;
    end if;
    return coalesce(
        jsonb_typeof(p_draft -> 'nombre') = 'string'
        and p_draft ->> 'nombre' ~ '^[a-z0-9][a-z0-9_]{1,99}$'
        and jsonb_typeof(p_draft -> 'idioma') = 'string'
        and p_draft ->> 'idioma' ~ '^[a-z]{2,3}(_[A-Z]{2})?$'
        and p_draft -> 'categoria' in ('"UTILITY"'::jsonb, '"MARKETING"'::jsonb)
        and jsonb_typeof(p_draft -> 'cuerpo') = 'string'
        and length(p_draft ->> 'cuerpo') between 1 and 1024
        and jsonb_typeof(p_draft -> 'variables') = 'array'
        and jsonb_array_length(p_draft -> 'variables') <= 10
        and jsonb_typeof(p_draft -> 'botones') = 'array'
        and jsonb_array_length(p_draft -> 'botones') <= 10
        and (not p_draft ? 'encabezado' or (jsonb_typeof(p_draft -> 'encabezado') = 'string'
             and length(p_draft ->> 'encabezado') between 1 and 60))
        -- G1-17 E5: el medio de la capa, por su uuid; excluyente con el de texto.
        and (not p_draft ? 'encabezado_medio' or (jsonb_typeof(p_draft -> 'encabezado_medio') = 'string'
             and p_draft ->> 'encabezado_medio'
                 ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
             and not p_draft ? 'encabezado'))
        and (not p_draft ? 'pie' or (jsonb_typeof(p_draft -> 'pie') = 'string'
             and length(p_draft ->> 'pie') between 1 and 60)), false);
end;
$function$;

commit;
