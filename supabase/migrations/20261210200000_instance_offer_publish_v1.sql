-- instance-offer-additions-v1 1.2.0: aprobar, descartar y retirar una oferta
-- sumada por el Automation Expert, desde la pagina /flow-approval/o/<id>
-- (E-686, G1-06 E4). Contrato: docs/contracts/instance-offer-additions-v1.md §7.
--
-- Por que. 20261210100000 (E2) dejo el almacen: el AE propone y valida, la base
-- congela 24 horas lo validado con su huella. Faltaba el si de una persona de la
-- lista de aprobadores y lo que hoy hace una persona con
-- scripts/add_instance_offers.py despues de un PR al manifiesto: sumar la oferta
-- al binding activo de su producto, a un scope de intencion, al catalogo del
-- scope entrante y a cada scope del piloto del producto. Esta migracion lo hace
-- en la misma transaccion del si.
--
-- 1. _append_instance_offers(plan, actor): el cuerpo SQL de
--    add_instance_offers.py (pasos 1 a 5), movido sin cambiar su semantica a una
--    funcion interna (de nadie de la API). El script pasa a llamarla: una sola
--    copia del SQL que escribe en lo que factura.
-- 2. Cuatro funciones de la pagina, solo para flow_change_approver
--    (20261028000100), con la sesion viva (el actor slack sale de la sesion,
--    nunca de un parametro): leer, publicar, descartar y retirar.
--    - Publicar exige la fila validada sin vencer y la huella, mira que el plan
--      sea exactamente "las listas de hoy + esta oferta" y corre
--      _append_instance_offers. Si la base cambio entre la lectura del bridge y
--      la escritura (add_offer_binding_changed y los demas add_offer_*), no
--      queda nada escrito: solo el evento del rechazo. Una segunda vez devuelve
--      ya_publicada sin tocar nada.
--    - Retirar (la pagina lo usa en E5) saca el codigo de la fila del binding
--      con el where de las listas de hoy, como 8-vuelta-atras.sh del kit 4; el
--      catalogo, la intencion y el piloto quedan inertes (el catalogo solo admite
--      filas nuevas y un scope publicado solo deja sumar).
--
-- Sin AGENT_OFFER_ADDITIONS_ENABLED el bridge no llama a ninguna de estas
-- funciones. Aditiva: no cambia ninguna funcion, tabla ni permiso existente.
-- Correrla dos veces aborta con 55000 sin cambiar nada.
--
-- Errores: 22023 entrada invalida; 28000 sin sesion; P0002 no existe o no es de
-- esta instancia. Los resultados del ciclo vuelven como {"ok": false,
-- "reason_code"}.

begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

do $already$
begin
    if to_regclass('public.instance_offer_additions') is null
       or to_regprocedure('public._instance_offer_addition_view(public.instance_offer_additions)') is null
       or to_regprocedure('public._flow_approval_session_actor(text,text,text)') is null
       or to_regprocedure('public.resolve_commercial_ally_runtime_binding(text,text,integer)') is null then
        raise exception using errcode = '55000', message = 'instance_offer_publish_prerequisite_missing';
    end if;
    if to_regprocedure('public._append_instance_offers(jsonb,text)') is not null then
        raise exception using errcode = '55000', message = 'instance_offer_publish_already_applied';
    end if;
end;
$already$;

-- ===========================================================================
-- 1. El cuerpo de add_instance_offers.py, una sola copia.
-- ===========================================================================

-- El plan es una lista; cada item es un binding con sus listas de antes
-- (old_codes, old_landings), las nuevas (new_codes, new_landings) y las ofertas
-- a sumar con su landing (offers). Devuelve lo que cambio, para mostrarlo.
-- Los frenos son P0001 add_offer_* (REASONS de add_instance_offers.py). Quien la
-- llama pone los timeouts: el script con set local, la pagina en su funcion.
create function public._append_instance_offers(p_plan jsonb, p_actor text)
returns jsonb
language plpgsql
volatile
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    c_plan     jsonb := p_plan;
    c_actor    text  := p_actor;
    c_approved text  := 'add-offers:' || p_actor;
    v_p        jsonb;
    v_o        jsonb;
    v_b        public.commercial_ally_runtime_bindings%rowtype;
    v_s        record;
    v_n        integer;
    v_lookback interval;
    v_default  public.checkout_offer_catalog%rowtype;
    v_add      text[];
    v_bindings jsonb := '[]'::jsonb;
    v_intents  jsonb := '[]'::jsonb;
    v_catalog  jsonb := '[]'::jsonb;
    v_pilot    jsonb := '[]'::jsonb;
    v_untouched jsonb := '[]'::jsonb;
    v_offers   text[];
begin
    for v_p in select * from jsonb_array_elements(c_plan) loop
        select b.* into v_b from public.commercial_ally_runtime_bindings b
         where b.tenant_ref = v_p ->> 'tenant_ref' and b.funnel_ref = v_p ->> 'funnel_ref'
           and b.binding_version = (v_p ->> 'binding_version')::integer and b.status = 'active'
         for update;
        if not found then
            raise exception using errcode = 'P0001', message = 'add_offer_binding_changed';
        end if;

        -- 1. El binding: la misma fila, con las listas del manifiesto nuevo. El where exige las de antes.
        if v_b.additional_offer_codes is distinct from
               array(select jsonb_array_elements_text(v_p -> 'new_codes')) then
            if v_b.additional_offer_codes is distinct from
                   array(select jsonb_array_elements_text(v_p -> 'old_codes'))
               or v_b.additional_offer_landings is distinct from (v_p -> 'old_landings') then
                raise exception using errcode = 'P0001', message = 'add_offer_binding_changed';
            end if;
            update public.commercial_ally_runtime_bindings
               set additional_offer_codes = array(select jsonb_array_elements_text(v_p -> 'new_codes')),
                   additional_offer_landings = v_p -> 'new_landings',
                   updated_at = now()
             where tenant_ref = v_b.tenant_ref and funnel_ref = v_b.funnel_ref
               and binding_version = v_b.binding_version and status = 'active';
            get diagnostics v_n = row_count;
            if v_n <> 1 then
                raise exception using errcode = 'P0001', message = 'add_offer_binding_changed';
            end if;
            v_bindings := v_bindings || jsonb_build_object('funnel_ref', v_b.funnel_ref,
                'binding_version', v_b.binding_version,
                'from_codes', to_jsonb(v_b.additional_offer_codes), 'to_codes', v_p -> 'new_codes');
        end if;

        -- 2. El scope de intencion de cada oferta, con el max_lookback de la oferta por defecto.
        select s.max_lookback into v_lookback from public.hotmart_purchase_intent_scopes s
         where s.active and s.hotmart_product_id = v_b.hotmart_product_id::text and s.offer_ref = v_b.offer_code
           and s.tenant_ref = v_b.tenant_ref and s.funnel_ref = v_b.funnel_ref
           and s.purchase_intent_product_ref = v_b.product_hotlink;
        if not found then
            raise exception using errcode = 'P0001', message = 'add_offer_default_intent_scope_missing';
        end if;
        for v_o in select * from jsonb_array_elements(v_p -> 'offers') loop
            select count(*) into v_n from public.hotmart_purchase_intent_scopes s
             where s.active and s.hotmart_product_id = v_b.hotmart_product_id::text
               and s.offer_ref = v_o ->> 'offer_code'
               and (s.tenant_ref <> v_b.tenant_ref or s.funnel_ref <> v_b.funnel_ref
                    or s.purchase_intent_product_ref <> v_b.product_hotlink);
            if v_n > 0 then
                raise exception using errcode = 'P0001', message = 'add_offer_intent_scope_taken';
            end if;
            if not exists (select 1 from public.hotmart_purchase_intent_scopes s
                            where s.active and s.hotmart_product_id = v_b.hotmart_product_id::text
                              and s.offer_ref = v_o ->> 'offer_code') then
                insert into public.hotmart_purchase_intent_scopes (
                    tenant_ref, funnel_ref, hotmart_product_id, purchase_intent_product_ref,
                    offer_ref, max_lookback, active
                ) values (
                    v_b.tenant_ref, v_b.funnel_ref, v_b.hotmart_product_id::text, v_b.product_hotlink,
                    v_o ->> 'offer_code', v_lookback, true
                );
                v_intents := v_intents || jsonb_build_object('offer_code', v_o ->> 'offer_code',
                    'max_lookback', v_lookback::text);
            end if;
        end loop;

        -- 3. El catalogo del scope entrante del binding: solo filas nuevas, copiadas de la por defecto.
        select k.* into v_default from public.checkout_offer_catalog k
         where k.tenant_ref = v_b.tenant_ref and k.scope_key = v_b.inbound_scope_key
           and k.scope_version = v_b.inbound_scope_version and lower(k.product_ref) = lower(v_b.product_hotlink)
           and k.status = 'active' and k.default_for_inbound;
        if not found then
            raise exception using errcode = 'P0001', message = 'add_offer_catalog_default_missing';
        end if;
        for v_o in select * from jsonb_array_elements(v_p -> 'offers') loop
            if not exists (select 1 from public.checkout_offer_catalog k
                            where k.tenant_ref = v_b.tenant_ref and k.scope_key = v_b.inbound_scope_key
                              and k.scope_version = v_b.inbound_scope_version
                              and k.product_ref = v_default.product_ref
                              and k.offer_code = v_o ->> 'offer_code' and k.status = 'active') then
                insert into public.checkout_offer_catalog (
                    tenant_ref, funnel_ref, scope_key, scope_version, product_ref, landing_ref, offer_code,
                    checkout_base_url, checkout_mode, default_for_inbound, status, version,
                    approved_by, approved_at
                ) values (
                    v_default.tenant_ref, v_default.funnel_ref, v_default.scope_key, v_default.scope_version,
                    v_default.product_ref, v_o ->> 'landing_id', v_o ->> 'offer_code',
                    v_default.checkout_base_url, v_default.checkout_mode, false, 'active',
                    coalesce((select max(k.version) from public.checkout_offer_catalog k
                               where k.tenant_ref = v_default.tenant_ref and k.scope_key = v_default.scope_key
                                 and k.scope_version = v_default.scope_version
                                 and k.product_ref = v_default.product_ref
                                 and k.offer_code = v_o ->> 'offer_code'), 0) + 1,
                    c_approved, now()
                );
                v_catalog := v_catalog || jsonb_build_object('offer_code', v_o ->> 'offer_code',
                    'landing_ref', v_o ->> 'landing_id', 'scope_key', v_default.scope_key,
                    'scope_version', v_default.scope_version);
            end if;
        end loop;

        -- 4. Cada scope del piloto del producto al que apunta un control no cerrado: la oferta al final,
        -- en la misma version. El control no se toca (ni su estado ni su generacion).
        v_offers := array(select o ->> 'offer_code' from jsonb_array_elements(v_p -> 'offers') o);
        for v_s in
            select s.scope_key, s.version, s.offer_code, s.additional_offer_codes, c.runtime_state, c.generation
              from public.pilot_runtime_controls c
              join public.pilot_scope_versions s on s.scope_key = c.scope_key and s.version = c.scope_version
             where s.status = 'published' and c.runtime_state <> 'closed'
               and s.tenant_key = v_b.tenant_ref and s.external_product_id = v_b.hotmart_product_id::text
             order by s.scope_key
             for update of s
        loop
            v_add := array(select x from unnest(v_offers) with ordinality as t(x, n)
                            where x <> v_s.offer_code and x <> all(v_s.additional_offer_codes) order by n);
            if cardinality(v_add) = 0 then
                v_untouched := v_untouched || jsonb_build_object('scope_key', v_s.scope_key,
                    'version', v_s.version, 'runtime_state', v_s.runtime_state);
                continue;
            end if;
            perform set_config('pilot_scope.offer_append', v_s.scope_key || '/' || v_s.version, true);
            update public.pilot_scope_versions
               set additional_offer_codes = v_s.additional_offer_codes || v_add
             where scope_key = v_s.scope_key and version = v_s.version
               and additional_offer_codes = v_s.additional_offer_codes;
            get diagnostics v_n = row_count;
            perform set_config('pilot_scope.offer_append', '', true);
            if v_n <> 1 then
                raise exception using errcode = 'P0001', message = 'add_offer_pilot_scope_changed';
            end if;
            v_pilot := v_pilot || jsonb_build_object('scope_key', v_s.scope_key, 'version', v_s.version,
                'runtime_state', v_s.runtime_state, 'generation', v_s.generation,
                'from_codes', to_jsonb(v_s.additional_offer_codes), 'added', to_jsonb(v_add));
        end loop;

        -- 5. La verificacion, por presencia: la fila que lee el bridge con las listas nuevas, y cada oferta en
        -- su scope de intencion, en el catalogo y en cada scope del piloto del producto.
        if (select count(*) from public.resolve_commercial_ally_runtime_binding(
                v_b.tenant_ref, v_b.funnel_ref, v_b.binding_version) r
             where r.additional_offer_codes = array(select jsonb_array_elements_text(v_p -> 'new_codes'))
               and r.additional_offer_landings = v_p -> 'new_landings') <> 1
           or exists (
            select 1 from unnest(v_offers) x
             where not exists (select 1 from public.hotmart_purchase_intent_scopes s
                                where s.active and s.hotmart_product_id = v_b.hotmart_product_id::text
                                  and s.offer_ref = x and s.tenant_ref = v_b.tenant_ref
                                  and s.funnel_ref = v_b.funnel_ref)
                or not exists (select 1 from public.checkout_offer_catalog k
                                where k.tenant_ref = v_b.tenant_ref and k.scope_key = v_b.inbound_scope_key
                                  and k.scope_version = v_b.inbound_scope_version and k.offer_code = x
                                  and k.status = 'active')
                or exists (select 1 from public.pilot_runtime_controls c
                             join public.pilot_scope_versions s
                               on s.scope_key = c.scope_key and s.version = c.scope_version
                            where s.status = 'published' and c.runtime_state <> 'closed'
                              and s.tenant_key = v_b.tenant_ref
                              and s.external_product_id = v_b.hotmart_product_id::text
                              and x <> s.offer_code and x <> all(s.additional_offer_codes))) then
            raise exception using errcode = 'P0001', message = 'add_offer_verification_failed';
        end if;
    end loop;

    return jsonb_build_object(
        'bindings', v_bindings, 'intent_scopes', v_intents, 'catalog_rows', v_catalog,
        'pilot_scopes', v_pilot, 'pilot_scopes_already', v_untouched,
        'resolved', (select coalesce(jsonb_agg(jsonb_build_object(
                'funnel_ref', p ->> 'funnel_ref',
                'row', (select to_jsonb(r) from public.resolve_commercial_ally_runtime_binding(
                            p ->> 'tenant_ref', p ->> 'funnel_ref', (p ->> 'binding_version')::integer) r
                         limit 1))), '[]'::jsonb)
            from jsonb_array_elements(c_plan) p));
end;
$function$;

-- ===========================================================================
-- 2. Los helpers de la pagina (security invoker, de nadie de la API).
-- ===========================================================================

-- La landing de la sumada, con las claves de additional_offer_landings (OfferLanding).
create function public._instance_offer_addition_landing(p_addition public.instance_offer_additions)
returns jsonb
language sql
immutable
security invoker
set search_path = pg_catalog, pg_temp
as $function$
    select jsonb_build_object('offer_code', p_addition.offer_code, 'site', p_addition.site,
        'landing_id', p_addition.landing_id, 'page_host', p_addition.page_host, 'page_path', p_addition.page_path)
$function$;

-- El plan que arma el bridge, mirado contra la fila: un solo binding, el de la
-- sumada y de esta instancia, y "nuevas = viejas + esta oferta" (publicar) o
-- "nuevas = viejas sin esta oferta" (retirar). Las listas viejas son las que el
-- bridge leyo; si la base ya no las tiene, el where del binding lo frena. Null si
-- el plan sirve; el codigo del freno si no.
create function public._instance_offer_addition_plan_problem(
    p_addition public.instance_offer_additions, p_plan jsonb, p_retire boolean)
returns text
language plpgsql
stable
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_p jsonb;
    v_landing jsonb := public._instance_offer_addition_landing(p_addition);
    v_code jsonb := to_jsonb(p_addition.offer_code);
begin
    if jsonb_typeof(p_plan) is distinct from 'array' or jsonb_array_length(p_plan) <> 1 then
        return 'instance_offer_plan_invalid';
    end if;
    v_p := p_plan -> 0;
    if jsonb_typeof(v_p) is distinct from 'object'
       or v_p ->> 'tenant_ref' is distinct from p_addition.tenant_ref
       or v_p ->> 'funnel_ref' is distinct from p_addition.funnel_ref
       or jsonb_typeof(v_p -> 'binding_version') is distinct from 'number'
       or (v_p ->> 'binding_version')::numeric is distinct from p_addition.binding_version
       or jsonb_typeof(v_p -> 'old_codes') is distinct from 'array'
       or jsonb_typeof(v_p -> 'old_landings') is distinct from 'array'
       or jsonb_typeof(v_p -> 'new_codes') is distinct from 'array'
       or jsonb_typeof(v_p -> 'new_landings') is distinct from 'array' then
        return 'instance_offer_plan_invalid';
    end if;
    if not exists (select 1 from public.commercial_ally_runtime_bindings b
                    where b.tenant_ref = p_addition.tenant_ref and b.ally_ref = p_addition.ally_ref
                      and b.funnel_ref = p_addition.funnel_ref and b.binding_version = p_addition.binding_version
                      and b.status = 'active') then
        return 'instance_offer_binding_not_active';
    end if;
    if not p_retire then
        if (v_p -> 'old_codes') @> jsonb_build_array(v_code)
           or v_p -> 'offers' is distinct from jsonb_build_array(jsonb_build_object(
                  'offer_code', p_addition.offer_code, 'landing_id', p_addition.landing_id))
           or v_p -> 'new_codes' is distinct from (v_p -> 'old_codes') || jsonb_build_array(v_code)
           or v_p -> 'new_landings' is distinct from (v_p -> 'old_landings') || jsonb_build_array(v_landing) then
            return 'instance_offer_plan_invalid';
        end if;
    else
        if not (v_p -> 'old_codes') @> jsonb_build_array(v_code)
           or v_p -> 'new_codes' is distinct from (
                  select coalesce(jsonb_agg(x order by n), '[]'::jsonb)
                    from jsonb_array_elements(v_p -> 'old_codes') with ordinality as t(x, n) where x <> v_code)
           or v_p -> 'new_landings' is distinct from (
                  select coalesce(jsonb_agg(x order by n), '[]'::jsonb)
                    from jsonb_array_elements(v_p -> 'old_landings') with ordinality as t(x, n)
                   where x ->> 'offer_code' is distinct from p_addition.offer_code)
           or jsonb_array_length(v_p -> 'new_landings') <> jsonb_array_length(v_p -> 'old_landings') - 1 then
            return 'instance_offer_plan_invalid';
        end if;
    end if;
    return null;
end;
$function$;

-- La sumada de la instancia, bloqueada, con el mismo lock que proponer: nadie
-- propone, publica ni retira otra de la instancia en el medio.
create function public._instance_offer_addition_lock(p_tenant_ref text, p_ally_ref text, p_addition_id uuid)
returns public.instance_offer_additions
language plpgsql
volatile
security invoker
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_addition public.instance_offer_additions%rowtype;
begin
    perform set_config('lock_timeout', '5s', true);
    perform pg_advisory_xact_lock(hashtextextended(
        'instance_offer_additions:' || p_tenant_ref || ':' || p_ally_ref, 0));
    select * into v_addition from public.instance_offer_additions a
     where a.id = p_addition_id and a.tenant_ref = p_tenant_ref and a.ally_ref = p_ally_ref
     for update;
    if not found then
        raise exception using errcode = 'P0002', message = 'instance_offer_not_found';
    end if;
    return v_addition;
end;
$function$;

-- ===========================================================================
-- 3. Las de la pagina (solo flow_change_approver, con la sesion viva).
-- ===========================================================================

create function public.approver_get_instance_offer_v1(p_instance jsonb, p_session_hash text, p_addition_id uuid)
returns jsonb
language plpgsql
volatile
security definer
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_instance record;
    v_addition public.instance_offer_additions%rowtype;
begin
    v_instance := public._flow_store_instance(p_instance);
    perform public._flow_approval_session_actor(v_instance.o_tenant_ref, v_instance.o_ally_ref, p_session_hash);
    select * into v_addition from public.instance_offer_additions a
     where a.id = p_addition_id and a.tenant_ref = v_instance.o_tenant_ref and a.ally_ref = v_instance.o_ally_ref;
    if not found then
        raise exception using errcode = 'P0002', message = 'instance_offer_not_found';
    end if;
    return public._instance_offer_addition_view(v_addition);
end;
$function$;

-- Publicar: el si de una persona de la lista, con la huella que mostro la pagina
-- y el plan que armo el bridge (las listas que leyo + esta oferta). Suma en la
-- misma transaccion; si la base no es la que leyo el bridge, no suma nada.
create function public.approver_publish_instance_offer_v1(
    p_instance jsonb, p_session_hash text, p_addition_id uuid, p_fingerprint text, p_plan jsonb)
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
    v_addition public.instance_offer_additions%rowtype;
    v_problem text;
    v_result jsonb;
    v_message text;
begin
    v_instance := public._flow_store_instance(p_instance);
    v_actor := public._flow_approval_session_actor(v_instance.o_tenant_ref, v_instance.o_ally_ref, p_session_hash);
    if not coalesce(p_fingerprint ~ '^[0-9a-f]{64}$', false) then
        raise exception using errcode = '22023', message = 'instance_offer_fingerprint_invalid';
    end if;
    v_addition := public._instance_offer_addition_lock(v_instance.o_tenant_ref, v_instance.o_ally_ref,
        p_addition_id);
    if v_addition.status = 'publicada' then
        return jsonb_build_object('ok', true, 'replayed', true, 'status', 'publicada',
            'reason_code', 'ya_publicada');
    end if;
    if public._instance_offer_addition_expire_if_due(v_addition) then
        return jsonb_build_object('ok', false, 'reason_code', 'instance_offer_expired');
    end if;
    if v_addition.status is distinct from 'validada' then
        return jsonb_build_object('ok', false, 'reason_code', 'instance_offer_not_validated',
            'status', v_addition.status);
    end if;
    -- La huella se recalcula: lo que se publica es exactamente lo validado.
    if p_fingerprint is distinct from v_addition.fingerprint
       or v_addition.fingerprint is distinct from public._instance_offer_addition_fingerprint(v_addition) then
        raise exception using errcode = '22023', message = 'instance_offer_fingerprint_mismatch';
    end if;
    v_problem := public._instance_offer_addition_plan_problem(v_addition, p_plan, false);
    if v_problem is null then
        begin
            v_result := public._append_instance_offers(p_plan, 'slack:' || v_actor);
        exception when sqlstate 'P0001' then
            get stacked diagnostics v_message = message_text;
            if v_message !~ '^add_offer_[a-z_]{1,60}$' then
                raise;
            end if;
            v_problem := v_message;
        end;
    end if;
    if v_problem is not null then
        perform public._instance_offer_addition_event(v_addition, 'instance_offer_publish_refused', 'slack',
            v_actor, v_problem, jsonb_build_object('fingerprint', v_addition.fingerprint));
        return jsonb_build_object('ok', false, 'reason_code', v_problem);
    end if;
    update public.instance_offer_additions
       set status = 'publicada', approved_at = clock_timestamp(), approved_by_slack = v_actor
     where id = v_addition.id;
    perform public._instance_offer_addition_event(v_addition, 'instance_offer_published', 'slack', v_actor,
        'instance_offer_published', jsonb_build_object('fingerprint', v_addition.fingerprint,
            'written', v_result - 'resolved'));
    return jsonb_build_object('ok', true, 'replayed', false, 'status', 'publicada', 'written', v_result - 'resolved');
end;
$function$;

create function public.approver_discard_instance_offer_v1(
    p_instance jsonb, p_session_hash text, p_addition_id uuid, p_reason text)
returns jsonb
language plpgsql
volatile
security definer
set search_path = pg_catalog, public, pg_temp
as $function$
declare
    v_instance record;
    v_actor text;
    v_addition public.instance_offer_additions%rowtype;
begin
    v_instance := public._flow_store_instance(p_instance);
    v_actor := public._flow_approval_session_actor(v_instance.o_tenant_ref, v_instance.o_ally_ref, p_session_hash);
    if not public._flow_store_free_text_is_valid(p_reason) then
        raise exception using errcode = '22023', message = 'flow_store_text_invalid';
    end if;
    v_addition := public._instance_offer_addition_lock(v_instance.o_tenant_ref, v_instance.o_ally_ref,
        p_addition_id);
    if v_addition.status = 'descartada' then
        return jsonb_build_object('ok', true, 'replayed', true, 'status', 'descartada');
    end if;
    if public._instance_offer_addition_expire_if_due(v_addition) then
        return jsonb_build_object('ok', false, 'reason_code', 'instance_offer_final', 'status', 'vencida');
    end if;
    if v_addition.status not in ('borrador', 'validada') then
        return jsonb_build_object('ok', false, 'reason_code', 'instance_offer_final', 'status', v_addition.status);
    end if;
    update public.instance_offer_additions
       set status = 'descartada', closed_at = clock_timestamp(), closed_by_kind = 'slack',
           closed_by_ref = v_actor, close_reason = p_reason
     where id = v_addition.id;
    perform public._instance_offer_addition_event(v_addition, 'instance_offer_discarded', 'slack', v_actor,
        'instance_offer_discarded', jsonb_build_object('from_status', v_addition.status,
            'close_reason_sha256', encode(sha256(convert_to(p_reason, 'UTF8')), 'hex')));
    return jsonb_build_object('ok', true, 'replayed', false, 'status', 'descartada');
end;
$function$;

-- Retirar (el boton es de E5): la misma fila del binding sin el codigo, con el
-- where de las listas que leyo el bridge. Catalogo, intencion y piloto quedan
-- inertes, como en la vuelta atras del kit 4.
create function public.approver_retire_instance_offer_v1(
    p_instance jsonb, p_session_hash text, p_addition_id uuid, p_reason text, p_plan jsonb)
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
    v_addition public.instance_offer_additions%rowtype;
    v_problem text;
    v_p jsonb;
    v_n integer;
begin
    v_instance := public._flow_store_instance(p_instance);
    v_actor := public._flow_approval_session_actor(v_instance.o_tenant_ref, v_instance.o_ally_ref, p_session_hash);
    if not public._flow_store_free_text_is_valid(p_reason) then
        raise exception using errcode = '22023', message = 'flow_store_text_invalid';
    end if;
    v_addition := public._instance_offer_addition_lock(v_instance.o_tenant_ref, v_instance.o_ally_ref,
        p_addition_id);
    if v_addition.status = 'retirada' then
        return jsonb_build_object('ok', true, 'replayed', true, 'status', 'retirada');
    end if;
    if v_addition.status is distinct from 'publicada' then
        return jsonb_build_object('ok', false, 'reason_code', 'instance_offer_not_published',
            'status', v_addition.status);
    end if;
    v_problem := public._instance_offer_addition_plan_problem(v_addition, p_plan, true);
    if v_problem is null then
        v_p := p_plan -> 0;
        update public.commercial_ally_runtime_bindings
           set additional_offer_codes = array(select jsonb_array_elements_text(v_p -> 'new_codes')),
               additional_offer_landings = v_p -> 'new_landings',
               updated_at = now()
         where tenant_ref = v_addition.tenant_ref and funnel_ref = v_addition.funnel_ref
           and binding_version = v_addition.binding_version and status = 'active'
           and additional_offer_codes = array(select jsonb_array_elements_text(v_p -> 'old_codes'))
           and additional_offer_landings = v_p -> 'old_landings';
        get diagnostics v_n = row_count;
        if v_n <> 1 then
            v_problem := 'add_offer_binding_changed';
        end if;
    end if;
    if v_problem is not null then
        perform public._instance_offer_addition_event(v_addition, 'instance_offer_publish_refused', 'slack',
            v_actor, 'retire:' || v_problem, '{}'::jsonb);
        return jsonb_build_object('ok', false, 'reason_code', v_problem);
    end if;
    update public.instance_offer_additions
       set status = 'retirada', retired_at = clock_timestamp(), retired_by_slack = v_actor, retire_reason = p_reason
     where id = v_addition.id;
    perform public._instance_offer_addition_event(v_addition, 'instance_offer_retired', 'slack', v_actor,
        'instance_offer_retired', jsonb_build_object(
            'retire_reason_sha256', encode(sha256(convert_to(p_reason, 'UTF8')), 'hex')));
    return jsonb_build_object('ok', true, 'replayed', false, 'status', 'retirada');
end;
$function$;

-- ===========================================================================
-- 4. Los permisos. Las internas, para nadie; las cuatro de la pagina, solo
--    para flow_change_approver.
-- ===========================================================================

do $acl$
declare
    v_function regprocedure;
    v_role text;
begin
    foreach v_function in array array[
        'public._append_instance_offers(jsonb,text)',
        'public._instance_offer_addition_landing(public.instance_offer_additions)',
        'public._instance_offer_addition_plan_problem(public.instance_offer_additions,jsonb,boolean)',
        'public._instance_offer_addition_lock(text,text,uuid)',
        'public.approver_get_instance_offer_v1(jsonb,text,uuid)',
        'public.approver_publish_instance_offer_v1(jsonb,text,uuid,text,jsonb)',
        'public.approver_discard_instance_offer_v1(jsonb,text,uuid,text)',
        'public.approver_retire_instance_offer_v1(jsonb,text,uuid,text,jsonb)'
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
    -- El rol lo crea 20261028000100; una base sin el no lo nombra.
    if to_regrole('flow_change_approver') is not null then
        foreach v_function in array array[
            'public.approver_get_instance_offer_v1(jsonb,text,uuid)',
            'public.approver_publish_instance_offer_v1(jsonb,text,uuid,text,jsonb)',
            'public.approver_discard_instance_offer_v1(jsonb,text,uuid,text)',
            'public.approver_retire_instance_offer_v1(jsonb,text,uuid,text,jsonb)'
        ]::regprocedure[] loop
            execute format('grant execute on function %s to flow_change_approver', v_function);
        end loop;
    end if;
end;
$acl$;

commit;
