-- Un flujo pone la etiqueta que se elija y una campana se entra por ella
-- (contrato docs/contracts/flow-chosen-labels-v1.md, DAN-267).
--
-- Que cambia. Dos reemplazos contados, sin tablas ni permisos nuevos:
--
-- 1. flow_engine_native_step_tail_v1 suma ``etiquetas``: todas las del camino, en
--    orden. Un flujo de compra puede poner la de su campana antes de la plantilla y
--    ``cliente`` despues; ``etiquetar`` sigue siendo la primera.
-- 2. _agent_campaign_draft_is_valid acepta ``entra_por_etiqueta: true``, que vale como
--    forma de entrar: con ella la palabra clave y la pregunta son opcionales. Un
--    borrador de hoy no trae la clave y sigue valido.
--
-- Correrla dos veces aborta (55000).

begin;

set local lock_timeout = '5s';
set local statement_timeout = '60s';

do $flow_chosen_labels$
declare
    c_tail constant text := 'public.flow_engine_native_step_tail_v1(uuid)';
    c_draft constant text := 'public._agent_campaign_draft_is_valid(jsonb)';
    c_tail_old constant text := E'               ''producto'', recovery.product_name,\n';
    c_tail_new constant text :=
        E'               -- flow_chosen_labels: todas las etiquetas del camino, en orden (20261222100000).\n'
        || E'               ''etiquetas'', (select coalesce(jsonb_agg(step.value ->> ''etiquetar'' order by step.ordinality), ''[]''::jsonb)\n'
        || E'                               from jsonb_array_elements(coalesce(definition_row.definition -> ''pasos'', ''[]''::jsonb))\n'
        || E'                                    with ordinality as step(value, ordinality)\n'
        || E'                              where jsonb_typeof(step.value) = ''object''\n'
        || E'                                and jsonb_typeof(step.value -> ''etiquetar'') = ''string''),\n'
        || E'               ''producto'', recovery.product_name,\n';
    c_keys_old constant text := E'''desde'', ''etiqueta'', ''faq''';
    c_keys_new constant text := E'''desde'', ''entra_por_etiqueta'', ''etiqueta'', ''faq''';
    c_entry_old constant text :=
        E'        and (p_draft ? ''palabras_clave'' or p_draft ? ''pregunta_entrada'')\n';
    c_entry_new constant text :=
        E'        -- flow_chosen_labels: o entra quien recibe la etiqueta por un flujo (20261222100000).\n'
        || E'        and (p_draft ? ''palabras_clave'' or p_draft ? ''pregunta_entrada'' or p_draft ? ''entra_por_etiqueta'')\n'
        || E'        and (not p_draft ? ''entra_por_etiqueta'' or p_draft -> ''entra_por_etiqueta'' = ''true''::jsonb)\n';
    v_tail text;
    v_draft text;
begin
    if to_regprocedure(c_tail) is null or to_regprocedure(c_draft) is null then
        raise exception using errcode = '55000', message = 'flow_chosen_labels_prerequisite_missing';
    end if;
    v_tail := pg_get_functiondef(c_tail::regprocedure);
    v_draft := pg_get_functiondef(c_draft::regprocedure);
    if position('flow_chosen_labels' in v_tail) > 0 or position('flow_chosen_labels' in v_draft) > 0 then
        raise exception using errcode = '55000', message = 'flow_chosen_labels_already_applied';
    end if;
    if length(v_tail) - length(replace(v_tail, c_tail_old, '')) <> length(c_tail_old) then
        raise exception using errcode = '55000', message = 'unexpected_flow_chosen_labels_definition', detail = c_tail;
    end if;
    if length(v_draft) - length(replace(v_draft, c_keys_old, '')) <> length(c_keys_old)
       or length(v_draft) - length(replace(v_draft, c_entry_old, '')) <> length(c_entry_old) then
        raise exception using errcode = '55000', message = 'unexpected_flow_chosen_labels_definition', detail = c_draft;
    end if;
    execute replace(v_tail, c_tail_old, c_tail_new);
    execute replace(replace(v_draft, c_keys_old, c_keys_new), c_entry_old, c_entry_new);
end;
$flow_chosen_labels$;

commit;
