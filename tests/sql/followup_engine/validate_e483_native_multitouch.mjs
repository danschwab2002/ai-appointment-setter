// El motor nativo manda hasta tres toques con espera (migracion 20261112210000,
// E-483, C1 y C5 del mapa «el AE maneja todos los flujos», 2026-11-12).
//
// Por que: un flujo nativo era de un solo envio por un literal de la base
// (_flow_engine_native_steps) y la forma que abria _flow_engine_native_unsupported.
// El sustrato del legado (compilador, agenda del paso siguiente, contexto del
// paso, arranque y bolsa) ya sabe varios pasos: lo mide esta prueba.
//
// Datos: el mundo de ATT1 de validate_flow_engine_motor_v1.mjs (la cadena
// entera, con el carrito capturado hotmart_cart_abandonment_rejected_v1.json) y
// la plantilla de Maribel (tests/fixtures/chatwoot_message_templates_inbox_13_maribel_reconstruida_20261027.json).
//
// Prueba:
//   0. la forma: cambian solo las dos funciones, con su marca; correrla dos
//      veces aborta; la compra sigue de un envio;
//   1. un carrito nativo de tres toques (A1, 1 minuto, A2, 2 minutos, Z, con
//      compra y contesta) se publica, se abre y su politica tiene tres pasos;
//   2. el despacho: A1 sale y, al aceptarse, queda agendado native_touch_2 a su
//      espera; su contexto trae su plantilla y sus variables, el arranque lo
//      autoriza y la bolsa cuenta dos envios; al aceptarlo queda native_touch_3;
//   3. la respuesta corta: con un mensaje de la persona despues de A2, Z se
//      cancela con prospect_replied y no sale;
//   4. lo que no abre: sin contesta, la compra con dos envios, cuatro envios, un
//      boton en el segundo envio, un pago rechazado con una plantilla y una
//      condicion; y lo de un toque, igual que antes;
//   5. rojo: con las definiciones de antes, el carrito de tres toques es
//      motor_nativo:forma.
import { PGlite } from '@electric-sql/pglite';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { buildWorld, fail, one, root, sameSet } from './validate_flow_engine_motor_v1.mjs';

const MIGRATION = '20261112210000_e483_native_multitouch_v1.sql';
const CHANGED = ['_flow_engine_native_steps(text)', '_flow_engine_native_unsupported(jsonb)'];
const maribel = JSON.parse(readFileSync(join(root,
  'tests/fixtures/chatwoot_message_templates_inbox_13_maribel_reconstruida_20261027.json'), 'utf8')).message_templates[0];
const results = {};
const names = readdirSync(join(root, 'supabase/migrations')).filter((n) => n.endsWith('.sql')).sort();
const position = names.indexOf(MIGRATION);
if (position < 0) fail(`falta la migracion ${MIGRATION}`);
// Despues van en_curso: cancelar en el nativo (20261112210100, E-483, C8) y prioridad.le_gana_a en el nativo
// (20261112210200, E-483, C7): ninguna toca la forma nativa.
if (JSON.stringify(names.slice(position + 1)) !== JSON.stringify(['20261112210100_e483_native_cancel_in_flight_v1.sql',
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
    '20261223100000_flow_engine_purchase_reminder_v1.sql'])) {
  fail(`despues de ${MIGRATION} van solo las de C8 y C7`, names.slice(position + 1));
}

// ---------------------------------------------------------------------------
// 0. La forma de la migracion.
// ---------------------------------------------------------------------------
const applyFile = async (db, file) => db.exec(readFileSync(file, 'utf8').replace(
  /create extension if not exists pgcrypto;/gi, '-- pgcrypto is built into PGlite'));
const snapshot = async (db) => new Map((await db.query(`
  select p.oid::regprocedure::text as signature, pg_get_functiondef(p.oid) as definition,
         coalesce(p.proacl::text, '') as acl, p.prosecdef, p.provolatile
  from pg_proc p where p.pronamespace = 'public'::regnamespace and p.prokind = 'f'
`)).rows.map((row) => [row.signature, row]));
const previousDefinitions = {};
{
  const db = new PGlite();
  await db.waitReady;
  await db.exec(`
    create role anon nologin;
    create role authenticated nologin;
    create role service_role nologin;
    alter default privileges in schema public grant execute on functions to anon, authenticated;
    alter default privileges in schema public grant all on functions to service_role;
    alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
    grant usage on schema public to service_role, anon;
  `);
  await applyFile(db, join(root, 'supabase/baseline/20260803_public_schema.sql'));
  for (const name of names.slice(0, position)) await applyFile(db, join(root, 'supabase/migrations', name));
  const before = await snapshot(db);
  await applyFile(db, join(root, 'supabase/migrations', MIGRATION));
  const after = await snapshot(db);
  const changed = [...before.keys()].filter((s) => after.has(s) && after.get(s).definition !== before.get(s).definition);
  const added = [...after.keys()].filter((s) => !before.has(s));
  const removed = [...before.keys()].filter((s) => !after.has(s));
  const attributes = [...before.keys()].filter((s) => after.has(s)
    && ['acl', 'prosecdef', 'provolatile'].some((k) => after.get(s)[k] !== before.get(s)[k]));
  if (!sameSet(changed, CHANGED) || added.length !== 0 || removed.length !== 0 || attributes.length !== 0) {
    fail('la migracion cambio otra cosa', { changed, added, removed, attributes });
  }
  for (const signature of CHANGED) {
    if (!after.get(signature).definition.includes('e483_native_multitouch')) fail(`${signature}: sin la marca`);
    previousDefinitions[signature] = before.get(signature).definition;
  }
  const lengths = (await db.query(`select k, jsonb_array_length(public._flow_engine_native_steps('nativo:' || k)) n
    from unnest(array['compra', 'carrito', 'intencion', 'pago_fallido']) k order by k`)).rows;
  if (JSON.stringify(lengths.map((r) => [r.k, r.n])) !== JSON.stringify([['carrito', 3], ['compra', 1], ['intencion', 3], ['pago_fallido', 3]])) {
    fail('las formas', lengths);
  }
  try {
    await applyFile(db, join(root, 'supabase/migrations', MIGRATION));
    fail('correrla dos veces tendria que abortar');
  } catch (error) {
    if (error.message !== 'e483_native_multitouch_already_applied') fail('la segunda corrida aborto por otra cosa', error.message);
  }
  await db.exec('rollback').catch(() => {});
  results.forma = { cambiadas: changed.length, formas: Object.fromEntries(lengths.map((r) => [r.k, r.n])) };
  await db.close();
}

// ---------------------------------------------------------------------------
// El mundo.
// ---------------------------------------------------------------------------
const world = await buildWorld();
const { db, A, INSTANCE, register, cycle, versionItem, reserve, startNew, accept, cartFor } = world;
const sql = async (text, params = []) => (await db.query(text, params)).rows;
await db.exec('alter role service_role bypassrls');
const asService = async (run) => {
  await db.exec('set role service_role');
  try {
    return await run();
  } finally {
    await db.exec('reset role');
  }
};
const send = (variables = ['nombre', 'producto'], extra = {}) => ({
  plantilla: maribel.name, idioma: maribel.language, variables, ...extra });
const CART = {
  esquema: 'setter-flujo/v1', flujo: 'carrito_tres', producto: A.funnel, estado: 'borrador', nombre: 'Carrito de tres toques',
  dispara: { evento: 'carrito' }, entra: { permiso: 'formulario', contesto_a: [] },
  pasos: [send(), { esperar: '1m' }, send(['nombre']), { esperar: '2m' }, send()],
  termina: { si: ['compra', 'contesta'], vence: '1d' }, horario: 'siempre',
  topes: { bolsa: 'att1-carrito-tres', por_dia: 150, total: 3000,
    repeticion: { una_por: 'persona_y_oferta', otra_despues_de: '0m' } },
  prioridad: { le_gana_a: [], no_arranca_mientras: [] },
};
const unsupported = async (definition) => one(await sql('select public._flow_engine_native_unsupported($1::jsonb) as r',
  [JSON.stringify(definition)]), 'unsupported').r;

// ---------------------------------------------------------------------------
// 1. Se publica, se abre y compila a tres pasos.
// ---------------------------------------------------------------------------
const flowId = await register(A.funnel, 'carrito_tres');
await cycle([versionItem(flowId, A.funnel, 'carrito_tres', CART)], 'v1 del carrito de tres toques');
const proposalId = one(await sql('select proposal_id from public.flow_definitions where flow_id = $1 and version = 1',
  [flowId]), 'propuesta').proposal_id;
const opened = JSON.parse(one(await sql('select public._flow_engine_open_native_flow($1, $2, $3)::text as r',
  [flowId, proposalId, A.timezone]), 'abrir').r);
if (!opened.ok || opened.state !== 'cohorte') fail('abrir el carrito de tres toques', opened);
const maria = await cartFor('tres-maria');
await sql(`insert into public.flow_cohort_members (flow_id, contact_id, added_by_ref) values ($1, $2, 'dan')`,
  [flowId, maria.contact]);
const flowEvent = {
  fuente: 'hotmart', tipo: 'carrito', evento_id: maria.event, producto_ref: A.funnel, oferta: maria.offer.offer_code,
  contacto_id: maria.contact, momento: maria.cartArgs[6], chatwoot: { account_id: A.accountId, inbox_id: A.inboxId },
  destino: maria.phone,
};
const started = one((await asService(async () => (await db.query(
  'select * from public.admit_flow_engine_event_v1($1::jsonb, $2::jsonb)',
  [JSON.stringify(INSTANCE), JSON.stringify(flowEvent)])).rows)).filter((row) => row.flow_id === flowId), 'arranque');
if (started.outcome !== 'motor_arranco') fail('el carrito de tres toques arranca', started);
const kase = one(await sql('select * from public.recovery_cases where id = $1', [started.recovery_case_id]), 'caso');
const policy = one(await sql('select * from public.followup_policy_versions where policy_key = $1', [kase.policy_key]), 'politica');
if (policy.max_automatic_messages !== 3
    || JSON.stringify(policy.steps.map((s) => [s.step_key, s.delay ?? null, s.approved_template ?? null]))
       !== JSON.stringify([['first_contact', null, null], ['native_touch_2', '1 minute', true], ['native_touch_3', '3 minutes', true]])) {
  fail('la politica de tres toques', policy.steps);
}
results.publicacion = { estado: opened.state, pasos: policy.steps.map((s) => s.step_key) };

// ---------------------------------------------------------------------------
// 2. El despacho de los tres toques.
// ---------------------------------------------------------------------------
const lead = { label: 'tres-maria', chatwoot: '540' };
const actions = async () => sql(`select id, step_key, action_type, status from public.scheduled_actions
  where recovery_case_id = $1 order by created_at`, [started.recovery_case_id]);
const dueNow = async (id) => sql("update public.scheduled_actions set due_at = now() - interval '1 second' where id = $1", [id]);
const first = await reserve(lead, started.scheduled_action_id);
if ((await startNew(first)).outcome !== 'request_started') fail('el arranque de A1');
await accept(lead, first);
const second = (await actions()).find((row) => row.step_key === 'native_touch_2');
if (!second || second.action_type !== 'no_reply_review' || second.status !== 'pending') fail('A2 agendado', await actions());
await dueNow(second.id);
const secondReserved = await reserve(lead, second.id);
const context = one(await asService(async () => (await db.query('select * from public.flow_engine_execution_context_v1($1)',
  [second.id])).rows), 'contexto de A2');
if (context.send_ordinal !== 2 || context.template_name !== maribel.name
    || JSON.stringify(context.template_variables) !== JSON.stringify(['nombre']) || context.template_button !== null) {
  fail('el contexto de A2', context);
}
const secondStart = await startNew(secondReserved);
if (secondStart.outcome !== 'request_started' || !secondStart.flow_authorization_id) fail('el arranque de A2', secondStart);
await accept(lead, secondReserved);
const pool = one(await sql('select count(*)::int as n from public.flow_engine_request_authorizations where pool = $1',
  ['att1-carrito-tres']), 'bolsa').n;
if (pool !== 2) fail('la bolsa cuenta cada envio', pool);
const third = (await actions()).find((row) => row.step_key === 'native_touch_3');
if (!third || third.status !== 'pending') fail('Z agendado', await actions());
results.despacho = { a2: secondStart.outcome, bolsa: pool, z: third.status };

// ---------------------------------------------------------------------------
// 3. La respuesta corta el toque siguiente.
// ---------------------------------------------------------------------------
await dueNow(third.id);
{
  const claimed = await (async () => {
    const now = (await sql('select now() as n'))[0].n;
    const rows = await sql("select * from public.claim_due_followup_actions($1,$2,interval '5 minutes',100)", ['w-tres', now]);
    return { now, row: one(rows.filter((r) => r.id === third.id), 'claim de Z') };
  })();
  const decision = one(await sql(`select * from public.reevaluate_followup_action(p_action_id => $1, p_worker_id => $2,
    p_lease_generation => $3, p_now => $4, p_chatwoot_checked => true, p_chatwoot_conversation_id => $5,
    p_chatwoot_checkpoint_message_id => '9', p_chatwoot_checkpoint_at => $4, p_chatwoot_status => 'open',
    p_chatwoot_can_reply => true, p_chatwoot_anchor_found => true, p_chatwoot_automation_paused => false,
    p_chatwoot_inbound_after_anchor => true, p_chatwoot_human_activity_after_anchor => false)`,
  [third.id, 'w-tres', claimed.row.lease_generation, claimed.now, lead.chatwoot]), 'reevaluacion de Z');
  if (decision.decision !== 'cancel' || decision.reason_code !== 'prospect_replied') fail('la respuesta corta Z', decision);
  results.respuesta = { decision: decision.decision, motivo: decision.reason_code };
}

// ---------------------------------------------------------------------------
// 4. Lo que no abre, y lo de un toque igual.
// ---------------------------------------------------------------------------
const PAY_CHAIN = { condicion: { dato: 'tipo_de_rechazo', es: ['sin_saldo'] }, entonces: [send()], si_no: [send()] };
const cases = {
  sin_contesta: { ...CART, termina: { si: ['compra'], vence: '1d' } },
  // Desde 20261223100000 (DAN-272) la compra abre dos (el recordatorio, detras de su flag: lo mide
  // validate_flow_engine_purchase_reminder.mjs), nunca tres.
  compra_tres: { ...CART, dispara: { evento: 'compra' }, entra: { permiso: 'compra', contesto_a: [] },
    pasos: [send(), { esperar: '1m' }, send(), { esperar: '1m' }, send()] },
  cuatro: { ...CART, pasos: [...CART.pasos, { esperar: '3m' }, send()] },
  boton_segundo: { ...CART, dispara: { evento: 'pago_fallido' },
    pasos: [send(), { esperar: '1m' }, send(['nombre', 'producto'], { boton: { link: 'checkout' } })] },
  pago_plantilla_y_condicion: { ...CART, dispara: { evento: 'pago_fallido' }, pasos: [send(), { esperar: '1m' }, PAY_CHAIN] },
  // La regla del validador (correccion de la revision, 2026-11-13): al menos un minuto entre dos envios y
  // ninguna espera despues del ultimo. Antes la base los abria.
  sin_espera: { ...CART, pasos: [send(), send()] },
  sin_espera_entre_el_1_y_el_2: { ...CART, pasos: [send(), send(['nombre']), { esperar: '2m' }, send()] },
  espera_cero: { ...CART, pasos: [send(), { esperar: '0m' }, send()] },
  espera_final: { ...CART, pasos: [send(), { esperar: '1m' }, send(), { esperar: '1m' }] },
};
const refusals = {};
for (const [label, definition] of Object.entries(cases)) {
  refusals[label] = await unsupported(definition);
  if (refusals[label] !== 'motor_nativo:forma') fail(`${label} no se abre`, refusals[label]);
}
const ONE = { ...CART, pasos: [send()], termina: { si: ['compra'], vence: '1d' } };
const oneTouch = {
  carrito: await unsupported(ONE),
  boton_primero: await unsupported({ ...CART, dispara: { evento: 'pago_fallido' },
    pasos: [send(['nombre', 'producto'], { boton: { link: 'checkout' } }), { esperar: '1m' }, send()] }),
  intencion_tres: await unsupported({ ...CART, dispara: { evento: 'intencion' } }),
  pago_cadena: await unsupported({ ...ONE, dispara: { evento: 'pago_fallido' }, pasos: [PAY_CHAIN] }),
  espera_antes_del_primero: await unsupported({ ...CART, pasos: [{ esperar: '5m' }, send(), { esperar: '1m' }, send()] }),
  espera_en_horas: await unsupported({ ...CART, pasos: [send(), { esperar: '24h' }, send()] }),
};
for (const [label, reason] of Object.entries(oneTouch)) {
  if (reason !== null) fail(`${label} se abre`, reason);
}
results.no_abre = refusals;

// ---------------------------------------------------------------------------
// 5. Rojo: con las definiciones de antes.
// ---------------------------------------------------------------------------
await db.exec('begin');
let red;
try {
  for (const signature of CHANGED) await db.exec(previousDefinitions[signature]);
  red = await unsupported(CART);
} finally {
  await db.exec('rollback');
}
if (red !== 'motor_nativo:forma') fail('sin la migracion, tres toques no se abren', red);
results.rojo = red;

console.log(JSON.stringify(results, null, 2));
await db.close();
