// `en_curso: cancelar` en la version de un flujo nativo (migracion
// 20261112210100, E-483, C8 del mapa «el AE maneja todos los flujos»,
// 2026-11-12).
//
// Por que: con varios toques (20261112210000), una version con un error deja
// gente a mitad de la secuencia (A1 mandado, A2 esperando con la plantilla
// vieja). Hasta aca la base aceptaba solo `en_curso: seguir`.
//
// Datos: el mundo de ATT1 de validate_flow_engine_motor_v1.mjs (con el carrito
// capturado hotmart_cart_abandonment_rejected_v1.json) y la plantilla de
// Maribel (tests/fixtures/chatwoot_message_templates_inbox_13_maribel_reconstruida_20261027.json),
// como validate_e483_native_multitouch.mjs.
//
// Prueba:
//   0. la forma: cambian _flow_change_items_are_valid y _flow_change_publish con
//      su marca, se suma _flow_change_cancel_in_flight_v1 sin permisos para la
//      API; correrla dos veces aborta;
//   1. un carrito nativo de tres toques en cohorte: Maria con A1 mandado y A2
//      esperando; Juana con A1 mandado y A2 reservado (un intento empezado);
//   2. seguir: la v2 con en_curso: seguir deja A2 de Maria pendiente, en su
//      recorrido de la v1;
//   3. rojo: con la publicacion de antes, la v3 con cancelar publica y A2 sigue
//      pendiente; con la forma de antes, cancelar ni se guarda;
//   4. cancelar: la v3 con cancelar cancela A2 de Maria (cambio_de_version),
//      cierra su caso y su secuencia con ese motivo y Z no se agenda; Juana no
//      se toca; el resumen de la publicacion lo cuenta;
//   5. un recorrido nuevo arranca con la version activa (la v3);
//   6. el legado: cancelar en el carrito del legado no publica
//      (en_curso_not_supported) y migrar no se guarda.
//   7. los bordes: un caso pausado y un lease vencido se cancelan; un lease
//      vigente, delivery_unknown y un intento sin terminar sin lease no se
//      tocan; un volver cancela solo los recorridos de otra version que la
//      que vuelve a quedar activa.
import { PGlite } from '@electric-sql/pglite';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { buildWorld, fail, one, root, sameSet } from './validate_flow_engine_motor_v1.mjs';

const MIGRATION = '20261112210100_e483_native_cancel_in_flight_v1.sql';
const CHANGED = ['_flow_change_items_are_valid(jsonb)', '_flow_change_publish(text,text,uuid,text,jsonb)'];
const ADDED = ['_flow_change_cancel_in_flight_v1(uuid,integer,uuid,timestamp with time zone)'];
const maribel = JSON.parse(readFileSync(join(root,
  'tests/fixtures/chatwoot_message_templates_inbox_13_maribel_reconstruida_20261027.json'), 'utf8')).message_templates[0];
const results = {};
const names = readdirSync(join(root, 'supabase/migrations')).filter((n) => n.endsWith('.sql')).sort();
const position = names.indexOf(MIGRATION);
if (position < 0) fail(`falta la migracion ${MIGRATION}`);
// Despues va solo prioridad.le_gana_a en el nativo (20261112210200, E-483, C7): no toca la publicacion.
if (JSON.stringify(names.slice(position + 1)) !== JSON.stringify(['20261112210200_e483_native_priority_wins_v1.sql',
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
  fail(`despues de ${MIGRATION} van solo las de C7 y C3`, names.slice(position + 1));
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
  if (!sameSet(changed, CHANGED) || !sameSet(added, ADDED) || removed.length !== 0 || attributes.length !== 0) {
    fail('la migracion cambio otra cosa', { changed, added, removed, attributes });
  }
  for (const signature of CHANGED) {
    if (!after.get(signature).definition.includes('e483_native_cancel_in_flight')) fail(`${signature}: sin la marca`);
    previousDefinitions[signature] = before.get(signature).definition;
  }
  const privileges = (await db.query(`select r.rolname, has_function_privilege(r.rolname, $1, 'EXECUTE') as can
    from pg_roles r where r.rolname in ('anon', 'authenticated', 'service_role') order by r.rolname`,
  [`public.${ADDED[0]}`])).rows;
  if (privileges.some((row) => row.can)) fail('la funcion nueva no es para la API', privileges);
  try {
    await applyFile(db, join(root, 'supabase/migrations', MIGRATION));
    fail('correrla dos veces tendria que abortar');
  } catch (error) {
    if (error.message !== 'e483_native_cancel_in_flight_already_applied') fail('la segunda corrida aborto por otra cosa', error.message);
  }
  await db.exec('rollback').catch(() => {});
  results.forma = { cambiadas: changed.length, agregadas: added.length };
  await db.close();
}

// ---------------------------------------------------------------------------
// El mundo.
// ---------------------------------------------------------------------------
const world = await buildWorld();
const { db, A, FLOWS, INSTANCE, rpc, register, cycle, versionItem, reserve, startNew, accept, cartFor, cartDefinition } = world;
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
const withWait = (wait) => ({ ...CART, pasos: [send(), { esperar: wait }, send(['nombre']), { esperar: '2m' }, send()] });

// La publicacion paso a paso (como cycle del mundo), devolviendo cada respuesta.
const VALIDATOR = { contract: 'setter-flujo/v1', rules_version: 1, phase: 'publish', actor: 'operador',
  product_version: 'v1.9.0', git_sha: 'abcdef0' };
const CLEAN = { blocks: [], warnings: [] };
const publishSteps = async (items, purpose) => {
  const flowIds = [...new Set(items.map((item) => item.flow_id))];
  const draftBase = one(await sql(`select coalesce(jsonb_object_agg(flow_id::text, jsonb_build_object('active_version',
    active_version)), '{}'::jsonb) b from public.flow_controls where flow_id = any($1::uuid[])`, [flowIds]), 'base').b;
  const saved = await rpc('operator_save_flow_change_draft_v1', INSTANCE, null, null, items, draftBase, purpose, 'dan');
  if (!saved.ok) return { saved };
  const instanceBase = one(await sql('select public._flow_store_base($1, $2, $3::uuid[]) b',
    [A.tenant, A.ally, flowIds]), 'base de la instancia').b;
  const validated = await rpc('operator_record_flow_change_validation_v1', INSTANCE, saved.proposal_id, saved.revision,
    instanceBase, VALIDATOR, CLEAN, {}, 'dan');
  const approved = await rpc('operator_approve_flow_change_v1', INSTANCE, saved.proposal_id, validated.fingerprint, 'dan');
  const published = await rpc('operator_publish_flow_change_v1', INSTANCE, saved.proposal_id, validated.fingerprint, {
    fingerprint: validated.fingerprint, validator: VALIDATOR, result: CLEAN, catalog_sha256: 'a'.repeat(64),
    validated_at: new Date().toISOString(),
  });
  return { saved, validated, approved, published };
};
const cancelItem = (flowId, product, flujo, definicion) => ({ ...versionItem(flowId, product, flujo, definicion), en_curso: 'cancelar' });

// ---------------------------------------------------------------------------
// 1. El carrito de tres toques, con Maria esperando A2 y Juana mandandolo.
// ---------------------------------------------------------------------------
const flowId = await register(A.funnel, 'carrito_tres');
await cycle([versionItem(flowId, A.funnel, 'carrito_tres', CART)], 'v1 del carrito de tres toques');
const proposalId = one(await sql('select proposal_id from public.flow_definitions where flow_id = $1 and version = 1',
  [flowId]), 'propuesta').proposal_id;
const opened = JSON.parse(one(await sql('select public._flow_engine_open_native_flow($1, $2, $3)::text as r',
  [flowId, proposalId, A.timezone]), 'abrir').r);
if (!opened.ok || opened.state !== 'cohorte') fail('abrir el carrito de tres toques', opened);
const activeVersion = async () => one(await sql('select active_version from public.flow_controls where flow_id = $1',
  [flowId]), 'control').active_version;

const startRun = async (label, chatwoot) => {
  const lead = await cartFor(label);
  await sql(`insert into public.flow_cohort_members (flow_id, contact_id, added_by_ref) values ($1, $2, 'dan')`,
    [flowId, lead.contact]);
  const flowEvent = {
    fuente: 'hotmart', tipo: 'carrito', evento_id: lead.event, producto_ref: A.funnel, oferta: lead.offer.offer_code,
    contacto_id: lead.contact, momento: lead.cartArgs[6], chatwoot: { account_id: A.accountId, inbox_id: A.inboxId },
    destino: lead.phone,
  };
  const started = one((await asService(async () => (await db.query(
    'select * from public.admit_flow_engine_event_v1($1::jsonb, $2::jsonb)',
    [JSON.stringify(INSTANCE), JSON.stringify(flowEvent)])).rows)).filter((row) => row.flow_id === flowId), `${label} arranque`);
  if (started.outcome !== 'motor_arranco') fail(`${label} arranca`, started);
  return { label, chatwoot, caseId: started.recovery_case_id, first: started.scheduled_action_id };
};
const actionsOf = async (caseId) => sql(`select id, step_key, status, terminal_reason, lease_owner, policy_version
  from public.scheduled_actions where recovery_case_id = $1 order by created_at`, [caseId]);
const caseRow = async (caseId) => one(await sql(`select status, next_contact_reason, context
  from public.recovery_cases where id = $1`, [caseId]), 'caso');
const runVersion = async (caseId) => one(await sql('select version from public.flow_engine_runs where recovery_case_id = $1',
  [caseId]), 'recorrido').version;
const sendFirst = async (run) => {
  const reserved = await reserve(run, run.first);
  if ((await startNew(reserved)).outcome !== 'request_started') fail(`${run.label}: el arranque de A1`);
  await accept(run, reserved);
  const second = (await actionsOf(run.caseId)).find((row) => row.step_key === 'native_touch_2');
  if (!second || second.status !== 'pending') fail(`${run.label}: A2 agendado`, await actionsOf(run.caseId));
  return second;
};

const maria = await startRun('cancel-maria', '610');
const mariaA2 = await sendFirst(maria);
const juana = await startRun('cancel-juana', '611');
const juanaA2 = await sendFirst(juana);
await sql("update public.scheduled_actions set due_at = now() - interval '1 second' where id = $1", [juanaA2.id]);
const juanaReserved = await reserve(juana, juanaA2.id);
if (juanaReserved.attempt.phase !== 'reserved') fail('el intento de A2 de Juana', juanaReserved.attempt);
results.mundo = { maria_a2: mariaA2.status, juana_a2: 'reservado' };

// ---------------------------------------------------------------------------
// 2. seguir: A2 de Maria sigue con la v1.
// ---------------------------------------------------------------------------
await cycle([versionItem(flowId, A.funnel, 'carrito_tres', withWait('2m'))], 'v2 con seguir');
if (await activeVersion() !== 2) fail('la v2 activa', await activeVersion());
{
  const a2 = (await actionsOf(maria.caseId)).find((row) => row.id === mariaA2.id);
  const kase = await caseRow(maria.caseId);
  if (a2.status !== 'pending' || a2.terminal_reason !== null || kase.status !== 'active' || await runVersion(maria.caseId) !== 1) {
    fail('con seguir, A2 sigue con la v1', { a2, kase });
  }
  results.seguir = { a2: a2.status, caso: kase.status, recorrido_version: 1 };
}

// ---------------------------------------------------------------------------
// 3. Rojo: con las definiciones de antes.
// ---------------------------------------------------------------------------
await db.exec('begin');
try {
  await db.exec(previousDefinitions['_flow_change_publish(text,text,uuid,text,jsonb)']);
  const steps = await publishSteps([cancelItem(flowId, A.funnel, 'carrito_tres', withWait('3m'))], 'rojo de la publicacion');
  const a2 = (await actionsOf(maria.caseId)).find((row) => row.id === mariaA2.id);
  if (!steps.published?.ok || a2.status !== 'pending') fail('sin la publicacion nueva, cancelar no cancela nada', { steps, a2 });
  results.rojo = { publicacion_vieja: { publica: steps.published.ok, a2: a2.status } };
} finally {
  await db.exec('rollback');
}
await db.exec('begin');
try {
  await db.exec(previousDefinitions['_flow_change_items_are_valid(jsonb)']);
  let saved;
  try {
    saved = (await publishSteps([cancelItem(flowId, A.funnel, 'carrito_tres', withWait('3m'))], 'rojo de la forma')).saved;
  } catch (error) {
    saved = { ok: false, error: error.message };
  }
  if (saved.ok) fail('sin la forma nueva, cancelar no se guarda', saved);
  results.rojo.forma_vieja = saved.error ?? saved.reason_code ?? 'rechazado';
} finally {
  await db.exec('rollback');
}
if (await activeVersion() !== 2) fail('el rojo se deshizo', await activeVersion());

// ---------------------------------------------------------------------------
// 4. cancelar: A2 de Maria se cancela, su caso se cierra y Z no se agenda.
// ---------------------------------------------------------------------------
{
  const steps = await publishSteps([cancelItem(flowId, A.funnel, 'carrito_tres', withWait('3m'))], 'v3 con cancelar');
  if (!steps.published?.ok) fail('la v3 con cancelar publica', steps);
  if (await activeVersion() !== 3) fail('la v3 activa', await activeVersion());
  const mariaActions = await actionsOf(maria.caseId);
  const a2 = mariaActions.find((row) => row.id === mariaA2.id);
  const kase = await caseRow(maria.caseId);
  const sequences = await sql('select status, cancel_reason from public.followup_sequences where recovery_case_id = $1',
    [maria.caseId]);
  const events = await sql(`select data from public.conversation_events
    where recovery_case_id = $1 and event_type = 'recovery_case_closed_by_version_change'`, [maria.caseId]);
  if (a2.status !== 'cancelled' || a2.terminal_reason !== 'cambio_de_version') fail('A2 de Maria cancelada', a2);
  if (kase.status !== 'cancelled' || kase.next_contact_reason !== 'cambio_de_version'
      || kase.context?.closed_by_version_change?.from_version !== 1
      || kase.context?.closed_by_version_change?.to_version !== 3) fail('el caso de Maria cerrado', kase);
  if (sequences.length === 0 || sequences.some((row) => row.status !== 'cancelled' || row.cancel_reason !== 'cambio_de_version')) {
    fail('las secuencias de Maria', sequences);
  }
  if (events.length !== 1 || events[0].data.reason_code !== 'cambio_de_version') fail('el evento del cierre', events);
  if (mariaActions.some((row) => row.step_key === 'native_touch_3')) fail('Z no se agenda', mariaActions);
  // Nada de lo de Maria vuelve a salir.
  const live = mariaActions.filter((row) => ['pending', 'deferred', 'retryable_failed', 'delivery_unknown'].includes(row.status));
  if (live.length !== 0) fail('a Maria no le queda nada vivo', live);

  // Juana: su A2 ya se esta mandando, no se toca.
  const juanaA2Now = (await actionsOf(juana.caseId)).find((row) => row.id === juanaA2.id);
  const juanaCase = await caseRow(juana.caseId);
  if (juanaA2Now.status !== 'pending' || juanaA2Now.lease_owner === null || juanaCase.status !== 'active'
      || juanaCase.context?.closed_by_version_change) fail('el intento empezado de Juana no se toca', { juanaA2Now, juanaCase });
  const attempt = one(await sql('select phase from public.followup_delivery_attempts where id = $1', [juanaReserved.attempt.id]), 'intento');
  if (attempt.phase !== 'reserved') fail('el intento de Juana sigue', attempt);

  // El resumen de la publicacion.
  const published = one(await sql(`select data from public.flow_change_events
    where proposal_id = $1 and event_type = 'flow_change_published'`, [steps.saved.proposal_id]), 'evento publicado').data;
  const summary = published.flows.find((row) => row.flow_id === flowId);
  if (summary.en_curso !== 'cancelar' || summary.cancelados?.cerrados !== 1 || summary.cancelados?.mandandose !== 1) {
    fail('el resumen de la publicacion', summary);
  }
  results.cancelar = { a2_maria: `${a2.status}:${a2.terminal_reason}`, caso_maria: kase.status,
    juana: { a2: juanaA2Now.status, caso: juanaCase.status }, resumen: summary.cancelados };
}

// ---------------------------------------------------------------------------
// 5. Un recorrido nuevo arranca con la v3.
// ---------------------------------------------------------------------------
{
  const ana = await startRun('cancel-ana', '612');
  const version = await runVersion(ana.caseId);
  const first = (await actionsOf(ana.caseId))[0];
  if (version !== 3 || first.status !== 'pending') fail('el recorrido nuevo arranca con la v3', { version, first });
  results.nuevo = { recorrido_version: version };
}

// ---------------------------------------------------------------------------
// 6. El legado: cancelar no publica y migrar no se guarda.
// ---------------------------------------------------------------------------
{
  const before = one(await sql('select active_version from public.flow_controls where flow_id = $1', [FLOWS.carrito]), 'legado').active_version;
  const steps = await publishSteps([cancelItem(FLOWS.carrito, A.funnel, 'carrito', cartDefinition(A.funnel, { a2Wait: '3m' }))],
    'cancelar en el legado');
  const after = one(await sql('select active_version from public.flow_controls where flow_id = $1', [FLOWS.carrito]), 'legado').active_version;
  if (steps.published?.ok !== false || steps.published?.reason_code !== 'en_curso_not_supported' || after !== before) {
    fail('cancelar en el legado no publica', { steps, before, after });
  }
  const rejected = one(await sql(`select reason_code from public.flow_change_events
    where proposal_id = $1 and event_type = 'flow_change_publish_rejected'`, [steps.saved.proposal_id]), 'rechazo').reason_code;
  if (rejected !== 'en_curso_not_supported') fail('el evento del rechazo', rejected);
  let migrate;
  try {
    migrate = (await publishSteps([{ ...versionItem(flowId, A.funnel, 'carrito_tres', withWait('4m')), en_curso: 'migrar' }],
      'migrar')).saved;
  } catch (error) {
    migrate = { ok: false, error: error.message };
  }
  if (migrate.ok) fail('migrar no se guarda', migrate);
  results.legado = { cancelar: steps.published.reason_code, migrar: migrate.error ?? migrate.reason_code ?? 'rechazado' };
}

// ---------------------------------------------------------------------------
// 7. Los bordes (correccion de la revision, 2026-11-13): un caso pausado y un
//    lease vencido se cancelan; delivery_unknown y un intento sin terminar sin
//    lease no se tocan; un volver cancela solo lo que no es de la version a la
//    que vuelve.
// ---------------------------------------------------------------------------
{
  const caseStatus = async (caseId) => (await caseRow(caseId)).status;
  const a2Of = async (run) => (await actionsOf(run.caseId)).find((row) => row.step_key === 'native_touch_2');
  const pausa = await startRun('cancel-pausa', '613');
  await sendFirst(pausa);
  await sql("update public.recovery_cases set status = 'paused' where id = $1", [pausa.caseId]);
  const vencido = await startRun('cancel-lease-vencido', '614');
  const vencidoA2 = await sendFirst(vencido);
  await sql(`update public.scheduled_actions set lease_owner = 'trabajador-caido', lease_generation = lease_generation + 1,
    lease_expires_at = now() - interval '5 minutes' where id = $1`, [vencidoA2.id]);
  const vigente = await startRun('cancel-lease-vigente', '618');
  const vigenteA2 = await sendFirst(vigente);
  await sql(`update public.scheduled_actions set lease_owner = 'trabajador-vivo', lease_generation = lease_generation + 1,
    lease_expires_at = now() + interval '1 hour' where id = $1`, [vigenteA2.id]);
  const incierto = await startRun('cancel-incierto', '615');
  const inciertoA2 = await sendFirst(incierto);
  await sql("update public.scheduled_actions set status = 'delivery_unknown' where id = $1", [inciertoA2.id]);
  const huerfano = await startRun('cancel-intento-sin-lease', '616');
  const huerfanoA2 = await sendFirst(huerfano);
  await sql("update public.scheduled_actions set due_at = now() - interval '1 second' where id = $1", [huerfanoA2.id]);
  await reserve(huerfano, huerfanoA2.id);
  await sql('update public.scheduled_actions set lease_owner = null, lease_expires_at = null where id = $1', [huerfanoA2.id]);
  const dora = await startRun('cancel-dora', '617');
  await sendFirst(dora);
  if (await runVersion(dora.caseId) !== 3) fail('Dora arranca con la v3');

  // La v4 con seguir y Bea en la v4.
  await cycle([versionItem(flowId, A.funnel, 'carrito_tres', withWait('5m'))], 'v4 con seguir');
  if (await activeVersion() !== 4) fail('la v4 activa', await activeVersion());
  const bea = await startRun('cancel-bea', '619');
  await sendFirst(bea);
  if (await runVersion(bea.caseId) !== 4) fail('Bea arranca con la v4');

  // volver a la v3 con cancelar: se corta Bea (v4); lo de la v3 no se toca.
  const back = await publishSteps([{ producto: A.funnel, flujo: 'carrito_tres', flow_id: flowId, tipo: 'volver',
    version: 3, en_curso: 'cancelar' }], 'volver a la v3 con cancelar');
  if (!back.published?.ok || await activeVersion() !== 3) fail('el volver a la v3 publica', back);
  const volver = {
    bea: await caseStatus(bea.caseId),
    dora: await caseStatus(dora.caseId),
    pausa: await caseStatus(pausa.caseId),
    vencido: await caseStatus(vencido.caseId),
  };
  if (volver.bea !== 'cancelled' || volver.dora !== 'active' || volver.pausa !== 'paused' || volver.vencido !== 'active') {
    fail('el volver filtra por la version a la que vuelve', volver);
  }

  // La v5 con cancelar.
  const steps = await publishSteps([cancelItem(flowId, A.funnel, 'carrito_tres', withWait('6m'))], 'v5 con cancelar');
  if (!steps.published?.ok || await activeVersion() !== 5) fail('la v5 con cancelar publica', steps);
  const pausaCase = await caseRow(pausa.caseId);
  const after = {
    pausa: `${pausaCase.status}:${pausaCase.context?.closed_by_version_change?.from_status}`,
    pausa_a2: (await a2Of(pausa)).status,
    lease_vencido: await caseStatus(vencido.caseId),
    lease_vencido_a2: (await a2Of(vencido)).status,
    lease_vigente: await caseStatus(vigente.caseId),
    lease_vigente_a2: (await a2Of(vigente)).status,
    delivery_unknown: await caseStatus(incierto.caseId),
    delivery_unknown_a2: (await a2Of(incierto)).status,
    intento_sin_lease: await caseStatus(huerfano.caseId),
    intento_sin_lease_a2: (await a2Of(huerfano)).status,
    dora: await caseStatus(dora.caseId),
  };
  const expected = {
    pausa: 'cancelled:paused', pausa_a2: 'cancelled',
    lease_vencido: 'cancelled', lease_vencido_a2: 'cancelled',
    lease_vigente: 'active', lease_vigente_a2: 'pending',
    delivery_unknown: 'active', delivery_unknown_a2: 'delivery_unknown',
    intento_sin_lease: 'active', intento_sin_lease_a2: 'pending',
    dora: 'cancelled',
  };
  if (JSON.stringify(after) !== JSON.stringify(expected)) fail('los bordes de cancelar', { after, expected });
  results.bordes = { volver, v5: after };
}

console.log(JSON.stringify(results, null, 2));
await db.close();
