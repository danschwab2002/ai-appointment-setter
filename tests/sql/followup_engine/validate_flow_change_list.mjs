// La lista de las propuestas del Automation Expert (migracion 20261030000300,
// E-208, el paso P7 del mapa M16), con la RPC real sobre la cadena completa de
// migraciones.
//
// Contrato: docs/contracts/flow-change-cycle-v1.md, «La lista de las
// propuestas (1.10.0)».
//
// Prueba, con un rojo por pieza:
//   0. la forma: agrega exactamente list_flow_changes_v1 y no cambia ninguna
//      otra funcion ni permiso; la ejecuta solo automation_expert_change (ni
//      anon, ni authenticated, ni service_role); correrla dos veces aborta.
//      Antes de la migracion la funcion no existe (el rojo de todo lo demas);
//   1. la lista, como el rol del agente: con p_only_open, solo un borrador y
//      una validada sin vencer (no la vencida, ni la publicada, ni la
//      descartada), con open igual al tope de save_flow_change_draft_v1; sin
//      p_only_open, todas, de la mas nueva a la mas vieja, con effective_status
//      vencida en la que paso las 24 h; el para que solo en las del agente; los
//      flujos de cada item; el ultimo evento; p_limit corta; y nada del ID de
//      Slack de quien la pidio;
//   2. los rojos de la entrada: p_limit 0, 51 o null y p_only_open null dan
//      22023 flow_change_list_parameters_invalid; otra aliada, 22023
//      flow_store_instance_not_bound; anon, 42501.
//
// Datos sinteticos, los de buildWorld (el manifiesto de ATT1). El ID de Slack
// es de forma valida e inventado. --emit-fixture deja la respuesta, con uuid y
// horas normalizados, en tests/fixtures/flow_change_list/ para las pruebas del
// bridge (tests/test_flow_change_list.py); --check verifica que siga igual.
import { PGlite } from '@electric-sql/pglite';
import { mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { buildWorld, expectError, fail, one, root, sameSet } from './validate_flow_engine_motor_v1.mjs';

export const MIGRATION = '20261030000300_flow_change_list_v1.sql';
const SIGNATURE = 'list_flow_changes_v1(jsonb,boolean,integer)';
const EMIT = process.argv.includes('--emit-fixture');
// --check: la salida de hoy tiene que ser exactamente el fixture guardado.
const CHECK = process.argv.includes('--check');
const results = {};
const fixture = (path) => JSON.parse(readFileSync(join(root, 'tests/fixtures', path), 'utf8'));
const BRIDGE = fixture('flow_change_new_flow/ae_bienvenida_20261024.json');

// ---------------------------------------------------------------------------
// 0. La forma de la migracion, en una base propia: antes y despues.
// ---------------------------------------------------------------------------
const snapshot = async (db) => new Map((await db.query(`
  select p.oid::regprocedure::text as signature, pg_get_functiondef(p.oid) as definition,
         coalesce(p.proacl::text, '') as acl
  from pg_proc p where p.pronamespace = 'public'::regnamespace and p.prokind = 'f'
`)).rows.map((row) => [row.signature.replace(/^public\./, ''), row]));

const shapeDb = new PGlite();
await shapeDb.waitReady;
await shapeDb.exec(`
  create role anon nologin;
  create role authenticated nologin;
  create role service_role nologin;
  create role authenticator noinherit login;
  alter default privileges in schema public grant execute on functions to anon, authenticated;
  alter default privileges in schema public grant all on functions to service_role;
  alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
  grant usage on schema public to service_role, anon;
`);
const names = readdirSync(join(root, 'supabase/migrations')).filter((n) => n.endsWith('.sql')).sort();
const position = names.indexOf(MIGRATION);
if (position < 0) fail(`${MIGRATION} no esta en la cadena`);
// Despues va solo la de los frenos de la compra con nuestro link (E-215), que no toca esta lectura.
if (JSON.stringify(names.slice(position + 1)) !== JSON.stringify(['20261030000400_portable_purchase_stops_see_our_link_v1.sql', '20261101000100_flow_engine_native_intent_v1.sql', '20261101000200_flow_engine_native_silence_v1.sql', '20261101000300_followup_stops_after_last_touch_and_pending_payment_v1.sql', '20261102000100_recovery_coupon_by_reply_v1.sql',
  '20261102000200_meta_template_requests_v1.sql', '20261102000300_flow_engine_native_silence_sweep_v1.sql',
  // El reciclado de un telefono de prueba (20261102000400, E-270).
  '20261102000400_identity_recycle_v1.sql',
  // Los rechazos de Meta (20261103000500, E-284).
  '20261103000500_meta_delivery_rejections_v1.sql',
  // El historial de la pagina de aprobacion (20261103000600, E-295): dos lecturas del rol de la pagina.
  '20261103000600_flow_approval_history_v1.sql',
  // Si la persona ya es cliente (20261103000700, E-297): una lectura de service_role.
  '20261103000700_customer_status_v1.sql',
  // Las cuatro ramas del pago rechazado nativo (20261103000900, E-306).
  '20261103000900_flow_engine_native_payment_failure_branches_v1.sql',
  // El aviso de derivaciones sin atender (20261103001000, E-309): una lectura de service_role.
  '20261103001000_handoff_wait_alerts_v1.sql',
  // La etiqueta de un segmento en un flujo nativo (20261103001300, E-316): un reemplazo contado en la forma nativa.
  '20261103001300_flow_engine_native_segment_label_v1.sql',
  // La entrada a una campana: lo que contesto cada conversacion a la pregunta (20261103001500, E-317).
  '20261103001500_segment_entry_answers_v1.sql',
  // El origen de un recorrido nativo para la campana por landing (20261103001700, E-321): una lectura de service_role.
  '20261103001700_flow_engine_native_campaign_origin_v1.sql',
  // El cierre del caso por el cupon de una campana (20261106000100, E-339): una RPC de service_role.
  '20261106000100_recovery_case_segment_coupon_close_v1.sql',
  // El rechazo de la cuenta espera a que la cuenta vuelva (20261107000100, E-348): dos tablas y ocho RPC de service_role.
  '20261107000100_meta_account_hold_retry_v1.sql',
  // El almacen dice quien ejecuta cada flujo (20261108000100, E-353): una clave mas en read_flow_store_v1.
  '20261108000100_flow_store_route_executor_v1.sql',
  // La base no publica una version nativa que el motor no ejecuta (20261108004100, E-357).
  '20261108004100_flow_change_publish_native_version_guard_v1.sql',
  // Las campanas del Automation Expert como dato (20261108005000, E-355).
  '20261108005000_agent_campaigns_v1.sql',
  // El sondeo de Meta y el aviso en el hilo (20261109000100, E-361).
  '20261109000100_meta_template_request_notices_v1.sql',
  // La oferta de la campana en el link del agente (20261110000500, E-410).
  '20261110000500_campaign_offer_checkout_issuance_v1.sql',
  '20261111000100_close_recovery_case_without_pending_touch_v1.sql',
  '20261111000200_pending_cancel_keeps_first_contact_v1.sql',
  // Los numeros del tablero (20261112200000, E-507): una lectura nueva.
  '20261112200000_read_results_v1.sql',
  // El motor nativo de varios toques (20261112210000, E-483).
  '20261112210000_e483_native_multitouch_v1.sql',
  // en_curso: cancelar en el nativo (20261112210100, E-483).
  '20261112210100_e483_native_cancel_in_flight_v1.sql',
  // prioridad.le_gana_a en el nativo (20261112210200, E-483, C7).
  '20261112210200_e483_native_priority_wins_v1.sql',
  // El pago rechazado completo en el nativo (20261112210300, E-483, C3).
  '20261112210300_e483_native_condition_after_send_v1.sql',
  // El pago rechazado sin formulario de una oferta de campana (20261112210400, E-483, pieza PF).
  '20261112210400_e483_payment_failure_by_phone_v1.sql',
  // El cupon propio por persona en el nativo (20261112210500, E-483, C2).
  '20261112210500_e483_native_personal_coupon_v1.sql',
  // El evento de un disparo por audiencia en el nativo (20261112210600, E-483, para E-484).
  '20261112210600_e483_native_audience_source_v1.sql', '20261112220000_flow_audience_triggers_v1.sql', '20261112230000_e483_native_person_cap_v1.sql',
  // La ficha de OXXO nativa (20261113200000, E-528, C4).
  '20261113200000_e528_native_payment_slip_v1.sql',
    // El correlador que decide solo y su pregunta (20261114000100 y 20261114000150, E-536).
    '20261114000100_identity_link_decider_v1.sql', '20261114000150_identity_link_question_v1.sql',
    // Las ofertas huerfanas de Hotmart (20261114000300, E-565): dos tablas y dos RPC de service_role.
    '20261114000300_hotmart_unknown_offers_v1.sql',
    // El producto que suma el AE (20261115000100, E-569): dos tablas y cuatro RPC del AE.
    '20261115000100_agent_products_v1.sql',
    // Publicar con siembra el producto del AE (20261115000200, E-575).
    '20261115000200_agent_products_publish_v1.sql',
    // La audiencia de hoy de un flujo de audiencia para el rol del agente (20261116000100, E-622).
    '20261116000100_flow_audience_reach_v1.sql',
    // El registro de permiso de WhatsApp (20261116000200, E-627).
    '20261116000200_permission_registry_v1.sql',
    // El destinatario de un flujo nativo de audiencia (20261117000500, E-661).
    '20261117000500_flow_engine_native_audience_recipient_v1.sql',
    // La repeticion de un flujo de audiencia cuenta solo a quien arranco (20261117000600, E-665).
    '20261117000600_flow_audience_repeat_counts_started_v1.sql',
    // Los motivos de quien no arranco en un envio a una audiencia (20261117000700, E-666).
    '20261117000700_flow_audience_start_reasons_v1.sql',
    // El numero de conversacion de los avisos del correlador (20261118000300, E-656).
    '20261118000300_identity_link_conversation_number_account_v1.sql',
    // El choque de identidad en la admision es un rechazo con nombre (20261125000100).
    '20261125000100_flow_engine_admission_identity_mismatch_v1.sql',
    // El almacen del masivo (20261125000200).
    '20261125000200_bulk_send_store_v1.sql',
    // Preparar y los vetos del masivo (20261125000300).
    '20261125000300_bulk_send_prepared_and_base_vetoes_v1.sql',
    // El registro por persona del masivo (20261125000400).
    '20261125000400_bulk_send_recipients_read_v1.sql',
    // La pausa del agente (20261126100000, 5.4).
    '20261126100000_agent_global_pause_v1.sql',
    // La instruccion temporal (20261126200000, 5.3 de Z1): tablas y RPC propias, no toca lo que se prueba aca.
    '20261126200000_agent_temporary_instructions_v1.sql',
    // Exportar contactos (20261126300000).
    '20261126300000_contact_export_v1.sql',
    // Las reglas de palabra clave (20261126400000, Z1 3.9).
    '20261126400000_keyword_rules_v1.sql',
    // Las corridas del juez (20261126500000, 4.9).
    '20261126500000_agent_campaign_judge_runs_v1.sql',
    // El conocimiento vivo del AE (20261126600000, pieza 5.5).
    '20261126600000_agent_live_knowledge_v1.sql',
    // El pais y la hora del evento de la audiencia (20261126700000, piezas 4.4 y 4.5).
    '20261126700000_flow_audience_country_and_event_hour_v1.sql',
    // Las fases del lanzamiento (20261126800000).
    '20261126800000_agent_campaign_phases_v1.sql',
    // Los frenos ante Meta (20261127100000, F1).
    '20261127100000_meta_enforcement_brakes_v1.sql',
    // El texto fijo en las variables de un paso nativo (20261127300000, F4).
    '20261127300000_flow_engine_literal_variables_v1.sql',
    // El flujo de la palabra clave (20261127400000, Z2 3.9).
    '20261127400000_flow_engine_keyword_trigger_v1.sql',
    // La confirmacion de registro (20261127500000, 4.3).
    '20261127500000_own_forms_registration_confirmation_v1.sql',
    // El texto fijo tercero del seguimiento por silencio (20261128100000, U4).
    '20261128100000_flow_engine_native_silence_literal_v1.sql',
    // La reanudacion por la decision vista de una persona (20261128200000, E-577).
    '20261128200000_operator_resume_attends_handoff_v1.sql',
    // El cierre de la conversacion que Chatwoot resolvio (20261128300000, parte 3 de E-539).
    '20261128300000_close_resolved_conversation_v1.sql',
    // El recordatorio antes del evento de un registro (20261128400000, T6).
    '20261128400000_own_forms_registration_reminder_v1.sql',
    // A quien va un masivo (20261201000100, bulk-send-audience-v1).
    '20261201000100_bulk_send_audience_v1.sql',
    // Las listas para ir a buscar de la exportacion (20261203100000, contact-export-v1.1).
    '20261203100000_contact_export_recover_lists_v1.sql',
    // La oferta que suma el AE (20261210100000, instance-offer-additions-v1).
    '20261210100000_instance_offer_additions_v1.sql', '20261210200000_instance_offer_publish_v1.sql',
    // El tope por persona cuenta el masivo y no frena el registro (20261211100000, G1-16).
    '20261211100000_person_cap_bulk_and_registration_v1.sql',
    '20261211200000_template_header_media_v1.sql', '20261211300000_meta_template_request_media_header_v1.sql',
    // El mismo movil en dos formas (20261219100000 y 20261219200000, 1.54.3).
    '20261219100000_followup_acceptance_keeps_foreign_conversation_pointer_v1.sql', '20261219200000_flow_engine_native_identity_by_phone_variants_v1.sql',
    // El flujo pone la etiqueta que se elija (20261222100000, flow-chosen-labels-v1).
    '20261222100000_flow_chosen_labels_v1.sql',
    // Los carritos que quedaban sin mensaje (20261223200000, DAN-265).
    '20261223200000_carts_left_without_message_v1.sql'])) {
  fail(`despues de ${MIGRATION} va solo la de E-215`, names.slice(position + 1));
}
const applyFile = async (db, file) => db.exec(readFileSync(file, 'utf8').replace(
  /create extension if not exists pgcrypto;/gi, '-- pgcrypto is built into PGlite'));
await applyFile(shapeDb, join(root, 'supabase/baseline/20260803_public_schema.sql'));
for (const name of names.slice(0, position)) await applyFile(shapeDb, join(root, 'supabase/migrations', name));
const before = await snapshot(shapeDb);
if (before.has(SIGNATURE)) fail('la lista ya existe antes de la migracion');
const target = join(root, 'supabase/migrations', MIGRATION);
await applyFile(shapeDb, target);
const after = await snapshot(shapeDb);
{
  const added = [...after.keys()].filter((signature) => !before.has(signature));
  const removed = [...before.keys()].filter((signature) => !after.has(signature));
  const changed = [...before.keys()].filter((signature) => after.has(signature)
    && (after.get(signature).definition !== before.get(signature).definition
        || after.get(signature).acl !== before.get(signature).acl));
  if (!sameSet(added, [SIGNATURE]) || removed.length !== 0 || changed.length !== 0) {
    fail('la migracion cambio otra cosa', { added, removed, changed });
  }
  const can = async (role) => one((await shapeDb.query(
    `select has_function_privilege($1, to_regprocedure('public.${SIGNATURE}'), 'execute') as x`, [role])).rows,
  role).x;
  const grants = {
    automation_expert_change: await can('automation_expert_change'), service_role: await can('service_role'),
    anon: await can('anon'), authenticated: await can('authenticated'),
  };
  if (!grants.automation_expert_change || grants.service_role || grants.anon || grants.authenticated) {
    fail('los permisos de la lista', grants);
  }
  const definer = one((await shapeDb.query(`select prosecdef, provolatile from pg_proc
    where oid = to_regprocedure('public.${SIGNATURE}')`)).rows, 'funcion');
  if (!definer.prosecdef || definer.provolatile !== 's') fail('security definer y stable', definer);
  const error = await expectError(shapeDb, 'correr la migracion dos veces', () => applyFile(shapeDb, target),
    { code: '55000', message: 'flow_change_list_already_applied' });
  results.forma = { agregadas: added, permisos: grants, segunda_corrida: error.message };
}
await shapeDb.close();

// ---------------------------------------------------------------------------
// El mundo: ATT1 (A), con la cadena entera. Los flujos del motor ya dejaron
// una propuesta del operador publicada ('el motor del carrito').
// ---------------------------------------------------------------------------
const world = await buildWorld();
const { db, A, INSTANCE, rpc } = world;
const sql = async (text, params = []) => (await db.query(text, params)).rows;
const OTHER = { ...INSTANCE, ally_ref: 'otra-aliada' };
const AE = 'U0123456789';
// Si falla adentro de expectError, el rollback de la transaccion deshace el set role.
const as = async (role, run) => {
  await db.exec(`set role ${role}`);
  const out = await run();
  await db.exec('reset role');
  return out;
};
const agent = (run) => as('automation_expert_change', run);
const instanceBase = async () => (await db.query('select public._flow_store_base($1, $2, $3::uuid[]) b',
  [A.tenant, A.ally, []])).rows[0].b;
const bridgeItem = (flujo) => {
  const item = structuredClone(BRIDGE.items[0]);
  item.flujo = flujo;
  item.definicion.flujo = flujo;
  item.definicion.topes.bolsa = `${A.funnel}-${flujo}`.slice(0, 40);
  return item;
};
const agentDraft = async (flujo, purpose) => agent(async () => {
  const saved = await rpc('save_flow_change_draft_v1', INSTANCE, null, null, [bridgeItem(flujo)], {}, purpose, AE);
  if (!saved.ok) fail('guardar', saved);
  return saved;
});
const agentValidated = async (flujo, purpose) => {
  const saved = await agentDraft(flujo, purpose);
  const validatedBase = await instanceBase();
  return agent(async () => {
    const recorded = await rpc('record_flow_change_validation_v1', INSTANCE, saved.proposal_id, saved.revision,
      validatedBase, BRIDGE.validator, BRIDGE.result, BRIDGE.preview, AE);
    if (recorded.status !== 'validada') fail('validar', recorded);
    return { id: saved.proposal_id, fingerprint: recorded.fingerprint };
  });
};
const later = async () => db.exec("select pg_sleep(0.01)");

// ---------------------------------------------------------------------------
// 1. La lista, como el rol del agente.
// ---------------------------------------------------------------------------
const operatorPublished = (await sql(`select id from public.flow_change_proposals
  where requested_by_kind = 'operador' and status = 'publicada'`)).map((row) => row.id);
if (operatorPublished.length < 1) fail('el mundo no tiene una propuesta publicada del operador');
await later();
const expiring = await agentValidated('vencida', 'la que se vence');
// Vencida: se corre la validacion 25 h atras, como duenio y sin los disparadores (el metodo de
// validate_flow_store.mjs, 4m). Queda validada con expires_at en el pasado, como en la base antes
// de que algo la materialice.
await db.exec('set session_replication_role = replica');
await sql(`update public.flow_change_proposals set validated_at = validated_at - interval '25 hours',
  expires_at = expires_at - interval '25 hours' where id = $1`, [expiring.id]);
await db.exec('set session_replication_role = origin');
await later();
const discarded = await agentDraft('descartada', 'la que se descarta');
// PGlite guarda clock_timestamp con milisegundos: sin la pausa, el borrador y el descarte empatan.
await later();
const discard = await rpc('operator_discard_flow_change_v1', INSTANCE, discarded.proposal_id, 'dan',
  'no va mas');
if (!discard.ok) fail('descartar', discard);
await later();
const validated = await agentValidated('bienvenida', BRIDGE.purpose);
await later();
const draft = await agentDraft('borrador_vivo', 'el borrador que sigue abierto');

const open = await agent(() => rpc('list_flow_changes_v1', INSTANCE, true, 50));
const all = await agent(() => rpc('list_flow_changes_v1', INSTANCE, false, 50));
const firstOnly = await agent(() => rpc('list_flow_changes_v1', INSTANCE, false, 1));
{
  const ids = (listing) => listing.proposals.map((row) => row.proposal_id);
  if (JSON.stringify(ids(open)) !== JSON.stringify([draft.proposal_id, validated.id])) {
    fail('las abiertas: el borrador y la validada sin vencer, la mas nueva primero', ids(open));
  }
  const tope = one(await sql(`select count(*)::integer n from public.flow_change_proposals p
    where p.requested_by_kind = 'automation_expert' and (p.status = 'borrador'
      or (p.status in ('validada', 'aprobada') and clock_timestamp() < p.expires_at))`), 'tope').n;
  if (open.open !== tope || open.open !== 2 || open.open_limit !== 10) fail('open y su tope', open);
  const expected = [draft.proposal_id, validated.id, discarded.proposal_id, expiring.id, ...operatorPublished];
  if (!sameSet(ids(all), expected) || ids(all).slice(0, 4).join() !== expected.slice(0, 4).join()) {
    fail('todas, de la mas nueva a la mas vieja', ids(all));
  }
  const byId = Object.fromEntries(all.proposals.map((row) => [row.proposal_id, row]));
  const vencida = byId[expiring.id];
  if (vencida.status !== 'validada' || vencida.effective_status !== 'vencida') fail('la vencida', vencida);
  if (byId[discarded.proposal_id].status !== 'descartada' || byId[discarded.proposal_id].closed_by_kind !== 'operador'
      || byId[discarded.proposal_id].last_event?.event_type !== 'flow_change_discarded') {
    fail('la descartada, con su ultimo evento', byId[discarded.proposal_id]);
  }
  const mine = byId[validated.id];
  if (mine.purpose !== BRIDGE.purpose || mine.requested_by_kind !== 'automation_expert'
      || mine.flows.length !== 1 || mine.flows[0].producto !== A.funnel || mine.flows[0].flujo !== 'bienvenida'
      || mine.flows[0].tipo !== 'nuevo'
      || mine.last_event?.event_type !== 'flow_change_validated' || mine.revision !== 1
      || mine.validated_at === null || mine.expires_at === null) {
    fail('la validada del agente', mine);
  }
  const operator = byId[operatorPublished[0]];
  if (operator.purpose !== null || operator.requested_by_kind !== 'operador' || operator.status !== 'publicada'
      || operator.flows.length < 1) {
    fail('la del operador: sin el para que', operator);
  }
  if (JSON.stringify(all).includes(AE) || JSON.stringify(all).includes('"dan"')) {
    fail('la lista lleva el ID de quien pidio o aprobo', all);
  }
  for (const row of all.proposals) {
    for (const key of ['requested_by_ref', 'approved_by_ref', 'items', 'validation', 'draft_base']) {
      if (key in row) fail(`la fila trae ${key}`, row);
    }
  }
  if (firstOnly.proposals.length !== 1 || firstOnly.proposals[0].proposal_id !== draft.proposal_id) {
    fail('p_limit corta', firstOnly);
  }
  results.lista = { abiertas: open.proposals.length, todas: all.proposals.length, open: open.open };
}

// ---------------------------------------------------------------------------
// 2. Los rojos de la entrada.
// ---------------------------------------------------------------------------
{
  const bad = {};
  for (const [label, onlyOpen, limit] of [['cero', true, 0], ['51', true, 51], ['limite_nulo', true, null],
    ['estado_nulo', null, 10]]) {
    const error = await expectError(db, `p_limit ${label}`,
      () => agent(() => rpc('list_flow_changes_v1', INSTANCE, onlyOpen, limit)),
      { code: '22023', message: 'flow_change_list_parameters_invalid' });
    bad[label] = error.message;
  }
  const other = await expectError(db, 'otra aliada', () => agent(() => rpc('list_flow_changes_v1', OTHER, true, 10)),
    { code: '22023', message: 'flow_store_instance_not_bound' });
  const anon = await expectError(db, 'anon', () => as('anon', () => rpc('list_flow_changes_v1', INSTANCE, true, 10)),
    { code: '42501' });
  results.rojos = { ...bad, otra_aliada: other.message, anon: anon.code };
}

if (EMIT || CHECK) {
  // uuid y horas normalizados: el bridge solo mira la forma.
  const ids = new Map();
  const normalize = (value) => JSON.parse(JSON.stringify(value)
    .replace(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/g, (id) => {
      if (!ids.has(id)) ids.set(id, `00000000-0000-4000-8000-${String(ids.size + 1).padStart(12, '0')}`);
      return ids.get(id);
    })
    .replace(/\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?([+-]\d{2}:\d{2}|Z)/g, '2026-10-30T12:00:00.000000+00:00'));
  const dir = join(root, 'tests/fixtures/flow_change_list');
  const text = `${JSON.stringify({
    _capture: {
      source: 'tests/sql/followup_engine/validate_flow_change_list.mjs --emit-fixture',
      migration: MIGRATION,
      note: 'la salida real de list_flow_changes_v1 sobre la cadena de migraciones en PGlite, datos sinteticos; '
        + 'uuid y horas normalizados',
    },
    open: normalize(open),
    all: normalize(all),
  }, null, 2)}\n`;
  if (CHECK && readFileSync(join(dir, 'list_flow_changes_v1.json'), 'utf8') !== text) {
    fail('tests/fixtures/flow_change_list/list_flow_changes_v1.json no es la salida de hoy: regenerarlo con --emit-fixture');
  }
  if (EMIT) {
    mkdirSync(dir, { recursive: true });
    writeFileSync(join(dir, 'list_flow_changes_v1.json'), text);
  }
}

await world.db.close();
console.log(JSON.stringify({ ok: true, migration: MIGRATION, results }, null, 2));
