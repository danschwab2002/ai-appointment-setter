// La pagina de aprobacion en la base (migracion 20261028000100, A′ PR 2), con
// las RPC reales sobre la cadena completa de migraciones.
//
// Contrato: docs/contracts/flow-change-cycle-v1.md, «El sí por un link en el
// chat del Automation Expert (1.9.0)», «Lo que pide a la base».
//
// Prueba, con un rojo por pieza:
//   0. la forma: agrega exactamente sus quince funciones y sus dos tablas;
//      cambia solo operator_flow_cohort_v1, con su marca y sin tocar permisos;
//      el rol ejecuta exactamente sus trece y ninguna otra de public; ni anon,
//      ni authenticated, ni service_role ejecutan ninguna ni tocan las
//      tablas; correrla dos veces aborta;
//   1. la sesion: crear el state, consumirlo una sola vez (el hash del nonce
//      vuelve), crear la sesion con ese state (una sola), validarla, y
//      revocarla. Rojos: el state consumido dos veces, una sesion sin state
//      consumido, un state de otra instancia, un vencimiento de mas de 8 h, la
//      sesion revocada, vencida o de otra instancia, y el tope de 200 states
//      pendientes;
//   2. el ciclo de la pagina, como el rol: releer una propuesta del agente con
//      su vista previa, las otras abiertas del mismo flujo (sin su para que),
//      la lista, aprobar (approved_by slack con el ID de la sesion, no de un
//      parametro), publicar y crear el flujo nativo en cohorte, sumar un
//      telefono a la cohorte (added_by slack, sin telefono en la respuesta ni
//      en el evento), pausar con la generacion y descartar. Sin sesion, cada
//      envoltorio da 28000;
//   3. lo que el rol no puede: las operator_*, los envoltorios del agente, el
//      SELECT y el INSERT directos, todo 42501;
//   4. la cohorte del operador sigue igual: agrega como operador y saca.
//
// Datos sinteticos, los de buildWorld: personas de example.test con
// telefonos 1202555xxxx (rango de ficcion) y el manifiesto de ATT1. Los IDs de
// Slack son de forma valida e inventados: no hay captura de Slack en esta
// prueba (la base no habla con Slack; el OIDC es del bridge, A′ PR 3a).
import { PGlite } from '@electric-sql/pglite';
import { createHash } from 'node:crypto';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { buildWorld, expectError, fail, one, root, sameSet } from './validate_flow_engine_motor_v1.mjs';

export const MIGRATION = '20261028000100_flow_change_slack_approver_v1.sql';
const TZ = 'timestamp with time zone';
const results = {};
const fixture = (path) => JSON.parse(readFileSync(join(root, 'tests/fixtures', path), 'utf8'));
const BRIDGE = fixture('flow_change_new_flow/ae_bienvenida_20261024.json');
const sha = (text) => createHash('sha256').update(text).digest('hex');

const WRAPPERS = [
  'begin_flow_approval_oidc_v1(jsonb,text,text,text,timestamp with time zone)',
  'consume_flow_approval_oidc_v1(jsonb,text)',
  'create_flow_approval_session_v1(jsonb,text,text,text,text,timestamp with time zone)',
  'validate_flow_approval_session_v1(jsonb,text)',
  'revoke_flow_approval_session_v1(jsonb,text)',
  'approver_get_flow_change_proposal_v1(jsonb,text,uuid)',
  'approver_read_flow_store_v1(jsonb,text)',
  'approver_read_open_flow_changes_v1(jsonb,text,uuid)',
  'approver_approve_flow_change_v1(jsonb,text,uuid,text)',
  'approver_publish_flow_change_v1(jsonb,text,uuid,text,jsonb)',
  'approver_pause_flow_v1(jsonb,text,text,text,bigint,text)',
  'approver_discard_flow_change_v1(jsonb,text,uuid,text)',
  'approver_flow_cohort_v1(jsonb,text,text,text,text,text)',
];
const INTERNAL = [
  '_flow_approval_session_actor(text,text,text)',
  '_flow_cohort_change(text,text,text,text,text,text,text,text,text)',
];

// ---------------------------------------------------------------------------
// 0. La forma de la migracion, en una base propia: antes y despues.
// ---------------------------------------------------------------------------
const snapshot = async (db) => new Map((await db.query(`
  select p.oid::regprocedure::text as signature, pg_get_functiondef(p.oid) as definition,
         has_function_privilege('service_role', p.oid, 'execute') as service_x,
         has_function_privilege('anon', p.oid, 'execute')
           or has_function_privilege('authenticated', p.oid, 'execute') as api_x,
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
// Despues va solo la del carrito nativo (E-161), que no toca lo que esta prueba mira.
if (JSON.stringify(names.slice(position + 1)) !== JSON.stringify(['20261028000200_flow_engine_native_cart_v1.sql',
  // Sumar ofertas a un scope publicado (E-163): solo el trigger de pilot_scope_versions.
  '20261028000300_pilot_scope_offer_append_v1.sql',
  // La compra con nuestro link cuenta siempre (E-169): el helper del cierre por el link y el correlador.
  '20261028000400_purchase_by_our_link_counts_v1.sql',
  // El doble caso del carrito (E-204): la admision nativa y el planificador del carrito, por reemplazo contado.
  '20261030000100_flow_engine_native_legacy_double_case_v1.sql',
  // El pago rechazado nativo (E-207): el disparador pago_fallido, por reemplazo contado.
  '20261030000200_flow_engine_native_payment_failure_v1.sql',
  // La lista de las propuestas del AE (E-208): una lectura nueva, sin tocar ninguna funcion.
  '20261030000300_flow_change_list_v1.sql',
  // Los frenos de la compra ven nuestro link (E-215): reemplazos contados en los dos frenos portables.
  '20261030000400_portable_purchase_stops_see_our_link_v1.sql',
  // El primer contacto nativo (E-247): el disparador intencion, por reemplazos contados.
  '20261101000100_flow_engine_native_intent_v1.sql',
  // El seguimiento a 24 h nativo (E-251): el silencio del agente, por reemplazos contados.
  '20261101000200_flow_engine_native_silence_v1.sql',
  // Los frenos del seguimiento (E-263): las dos reservas, por reemplazo contado.
  '20261101000300_followup_stops_after_last_touch_and_pending_payment_v1.sql', '20261102000100_recovery_coupon_by_reply_v1.sql',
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
  fail(`despues de ${MIGRATION} va solo la del carrito nativo`, names.slice(position + 1));
}
const applyFile = async (db, file) => db.exec(readFileSync(file, 'utf8').replace(
  /create extension if not exists pgcrypto;/gi, '-- pgcrypto is built into PGlite'));
await applyFile(shapeDb, join(root, 'supabase/baseline/20260803_public_schema.sql'));
for (const name of names.slice(0, position)) await applyFile(shapeDb, join(root, 'supabase/migrations', name));
const before = await snapshot(shapeDb);
const target = join(root, 'supabase/migrations', MIGRATION);
await applyFile(shapeDb, target);
const after = await snapshot(shapeDb);
{
  const added = [...after.keys()].filter((signature) => !before.has(signature));
  const removed = [...before.keys()].filter((signature) => !after.has(signature));
  const changed = [...before.keys()].filter((signature) => after.has(signature)
    && after.get(signature).definition !== before.get(signature).definition);
  const aclChanged = [...before.keys()].filter((signature) => after.has(signature)
    && ['service_x', 'api_x', 'acl'].some((key) => after.get(signature)[key] !== before.get(signature)[key]));
  if (!sameSet(added, [...WRAPPERS, ...INTERNAL]) || removed.length !== 0
      || !sameSet(changed, ['operator_flow_cohort_v1(jsonb,text,text,text,text,text,text)', 'record_flow_engine_route_change()']) || aclChanged.length !== 0) {
    fail('la migracion cambio otra cosa', { added, removed, changed, aclChanged });
  }
  if (!after.get('operator_flow_cohort_v1(jsonb,text,text,text,text,text,text)').definition
    .includes('flow_change_slack_approver(20261028000100)')) {
    fail('operator_flow_cohort_v1 sin su marca');
  }
  for (const signature of [...WRAPPERS, ...INTERNAL]) {
    const row = after.get(signature);
    if (row.api_x || row.service_x) fail(`${signature}: la API la ejecuta`, row);
  }
  const approverExecutes = (await shapeDb.query(`
    select p.oid::regprocedure::text as signature from pg_proc p
     where p.pronamespace = 'public'::regnamespace and p.prokind = 'f'
       and has_function_privilege('flow_change_approver', p.oid, 'execute')`)).rows
    .map((row) => row.signature.replace(/^public\./, ''));
  if (!sameSet(approverExecutes, WRAPPERS)) fail('el rol ejecuta otra cosa que sus trece', approverExecutes);
  const role = one((await shapeDb.query(`select rolcanlogin, rolinherit, rolsuper, rolbypassrls, rolcreaterole
    from pg_roles where rolname = 'flow_change_approver'`)).rows, 'rol');
  if (role.rolcanlogin || role.rolinherit || role.rolsuper || role.rolbypassrls || role.rolcreaterole) {
    fail('los atributos del rol', role);
  }
  const membership = (await shapeDb.query(`select m.rolname member, a.inherit_option, a.set_option
    from pg_auth_members a join pg_roles m on m.oid = a.member
    where a.roleid = 'flow_change_approver'::regrole`)).rows;
  if (!membership.some((row) => row.member === 'authenticator' && row.set_option && !row.inherit_option)) {
    fail('authenticator asume el rol', membership);
  }
  for (const table of ['flow_approval_oidc_states', 'flow_approval_sessions']) {
    const grants = (await shapeDb.query(`select grantee, privilege_type from information_schema.role_table_grants
      where table_schema = 'public' and table_name = $1 and grantee in ('anon', 'authenticated', 'service_role',
      'flow_change_approver')`, [table])).rows;
    if (grants.length !== 0) fail(`${table}: permisos para la API o el rol`, grants);
  }
  const error = await expectError(shapeDb, 'correr la migracion dos veces', () => applyFile(shapeDb, target),
    { code: '55000', message: 'flow_change_slack_approver_already_applied' });
  // El bloque del rol falla cerrado si alguien mas lo asume.
  const sql = readFileSync(target, 'utf8');
  const roleBlock = sql.slice(sql.indexOf('do $role$'), sql.indexOf('$role$;') + 7);
  await shapeDb.exec(roleBlock);
  await shapeDb.exec('grant flow_change_approver to anon');
  await expectError(shapeDb, 'el rol con anon como miembro', () => shapeDb.exec(roleBlock),
    { code: '55000', message: 'flow_change_approver_role_unsafe' });
  results.forma = { agregadas: added.length, cambiadas: changed.length, segunda_corrida: error.message };
}
await shapeDb.close();

// ---------------------------------------------------------------------------
// El mundo: ATT1 (A), con la cadena entera.
// ---------------------------------------------------------------------------
const world = await buildWorld();
const { db, A, INSTANCE, person, rpc, control } = world;
const sql = async (text, params = []) => (await db.query(text, params)).rows;
const INSTANCE_ZONE = { ...INSTANCE, time_zone: A.timezone };
const OTHER = { ...INSTANCE, ally_ref: 'otra-aliada' };
const AE = 'U0123456789';
const DAN = 'U0DANSCHWAB1';
const BRAYAN = 'U0BRAYANGHL2';
const TEAM = 'T0LANCEMOS01';
const SHA = 'a'.repeat(64);
const CLEAN = { blocks: [], warnings: [] };
const as = async (role, run) => {
  await db.exec(`set role ${role}`);
  let failed = false;
  try {
    return await run();
  } catch (error) {
    failed = true;
    throw error;
  } finally {
    if (!failed) await db.exec('reset role');
  }
};
const approver = (run) => as('flow_change_approver', run);
// Un error esperado como el rol, sin deshacer lo de antes.
const refused = async (run) => {
  await db.exec('begin');
  try {
    await approver(run);
  } catch (error) {
    await db.exec('rollback');
    return error;
  }
  await db.exec('rollback');
  return null;
};
const inMinutes = async (minutes) => new Date((await world.dbNow()).getTime() + minutes * 60_000).toISOString();

// Entrar como lo hace el bridge: state y nonce, consumir, sesion.
let serial = 0;
const signIn = async (userId, { instance = INSTANCE, returnPath = '/flow-approval/', hours = 8 } = {}) => {
  serial += 1;
  const state = sha(`state-${serial}`);
  const nonce = sha(`nonce-${serial}`);
  const session = sha(`session-${serial}`);
  return approver(async () => {
    const begun = await rpc('begin_flow_approval_oidc_v1', instance, state, nonce, returnPath, await inMinutes(10));
    const consumed = await rpc('consume_flow_approval_oidc_v1', instance, state);
    const created = await rpc('create_flow_approval_session_v1', instance, state, session, TEAM, userId,
      await inMinutes(hours * 60));
    return { state, nonce, session, begun, consumed, created };
  });
};

// ---------------------------------------------------------------------------
// 1. La sesion.
// ---------------------------------------------------------------------------
const DAN_SESSION = {};
{
  const entered = await signIn(DAN, { returnPath: '/flow-approval/p/00000000-0000-4000-8000-000000000001' });
  if (!entered.begun.ok || entered.consumed.nonce_hash !== entered.nonce
      || entered.consumed.return_path !== '/flow-approval/p/00000000-0000-4000-8000-000000000001'
      || !entered.created.ok) {
    fail('entrar', entered);
  }
  Object.assign(DAN_SESSION, entered);
  const valid = await approver(() => rpc('validate_flow_approval_session_v1', INSTANCE, entered.session));
  if (!valid.ok || valid.slack_user_id !== DAN || valid.slack_team_id !== TEAM) fail('validar la sesion', valid);
  const stored = one(await sql('select * from public.flow_approval_sessions where session_hash = $1', [entered.session]),
    'sesion');
  const storedText = JSON.stringify(stored);
  if (storedText.includes(`state-`) || stored.tenant_ref !== A.tenant || stored.revoked_at !== null) {
    fail('la fila de la sesion', stored);
  }

  const twice = await refused(() => rpc('consume_flow_approval_oidc_v1', INSTANCE, entered.state));
  const secondSession = await refused(() => rpc('create_flow_approval_session_v1', INSTANCE, entered.state,
    sha('otra-sesion'), TEAM, DAN, new Date(Date.now() + 3600_000).toISOString()));
  const unconsumedState = sha('sin-consumir');
  const unconsumed = await refused(async () => {
    await rpc('begin_flow_approval_oidc_v1', INSTANCE, unconsumedState, sha('n-sin-consumir'), '/flow-approval/',
      await inMinutes(5));
    return rpc('create_flow_approval_session_v1', INSTANCE, unconsumedState, sha('s-sin-consumir'), TEAM, DAN,
      await inMinutes(60));
  });
  const otherInstanceState = sha('otra-instancia');
  const otherInstance = await refused(async () => {
    await rpc('begin_flow_approval_oidc_v1', INSTANCE, otherInstanceState, sha('n-otra'), '/flow-approval/',
      await inMinutes(5));
    return rpc('consume_flow_approval_oidc_v1', OTHER, otherInstanceState);
  });
  const tooLong = await refused(async () => {
    const state = sha('largo');
    await rpc('begin_flow_approval_oidc_v1', INSTANCE, state, sha('n-largo'), '/flow-approval/', await inMinutes(5));
    await rpc('consume_flow_approval_oidc_v1', INSTANCE, state);
    return rpc('create_flow_approval_session_v1', INSTANCE, state, sha('s-largo'), TEAM, DAN, await inMinutes(9 * 60));
  });
  const stateTooLong = await refused(async () => rpc('begin_flow_approval_oidc_v1', INSTANCE, sha('st-largo'),
    sha('n-st-largo'), '/flow-approval/', await inMinutes(11)));
  const badPath = await refused(async () => rpc('begin_flow_approval_oidc_v1', INSTANCE, sha('ruta'), sha('n-ruta'),
    'https://example.test/', await inMinutes(5)));
  const otherInstanceSession = await refused(() => rpc('validate_flow_approval_session_v1', OTHER, entered.session));
  const codes = { twice, secondSession, unconsumed, otherInstance, otherInstanceSession, tooLong, stateTooLong, badPath };
  const expected = {
    twice: ['28000', 'flow_approval_oidc_state_invalid'],
    secondSession: ['28000', 'flow_approval_oidc_state_invalid'],
    unconsumed: ['28000', 'flow_approval_oidc_state_invalid'],
    // Una aliada que la base no tiene ni llega a mirar el state o la sesion.
    otherInstance: ['22023', 'flow_store_instance_not_bound'],
    otherInstanceSession: ['22023', 'flow_store_instance_not_bound'],
    tooLong: ['22023', 'flow_approval_session_expiry_invalid'],
    stateTooLong: ['22023', 'flow_approval_oidc_expiry_invalid'],
    badPath: ['22023', 'flow_approval_return_path_invalid'],
  };
  for (const [key, [code, message]] of Object.entries(expected)) {
    if (codes[key]?.code !== code || codes[key]?.message !== message) {
      fail(`la sesion: ${key}`, codes[key] ? { code: codes[key].code, message: codes[key].message } : 'paso');
    }
  }

  // Revocar: la siguiente validacion falla, y revocar otra vez contesta igual.
  const leaving = await signIn(DAN);
  const revoked = await approver(() => rpc('revoke_flow_approval_session_v1', INSTANCE, leaving.session));
  const again = await approver(() => rpc('revoke_flow_approval_session_v1', INSTANCE, leaving.session));
  const afterRevoke = await refused(() => rpc('validate_flow_approval_session_v1', INSTANCE, leaving.session));
  if (!revoked.ok || !again.ok || afterRevoke?.message !== 'flow_approval_session_invalid') {
    fail('revocar', { revoked, again, afterRevoke: afterRevoke?.message });
  }
  // Vencida: se corre el vencimiento a mano, como duenio.
  const expiring = await signIn(DAN);
  await sql(`update public.flow_approval_sessions set issued_at = issued_at - interval '9 hours',
    expires_at = issued_at - interval '9 hours' + interval '8 hours' where session_hash = $1`, [expiring.session]);
  const expired = await refused(() => rpc('validate_flow_approval_session_v1', INSTANCE, expiring.session));
  if (expired?.message !== 'flow_approval_session_invalid') fail('una sesion vencida', expired?.message ?? 'paso');

  // El tope de 200 states pendientes por instancia.
  await sql(`insert into public.flow_approval_oidc_states (state_hash, tenant_ref, ally_ref, nonce_hash, return_path,
    expires_at) select encode(sha256(convert_to('tope-' || i, 'UTF8')), 'hex'), $1, $2,
    encode(sha256(convert_to('n-tope-' || i, 'UTF8')), 'hex'), '/flow-approval/', clock_timestamp() + interval '5 minutes'
    from generate_series(1, 200) i`, [A.tenant, A.ally]);
  const busy = await approver(async () => rpc('begin_flow_approval_oidc_v1', INSTANCE, sha('el-201'), sha('n-201'),
    '/flow-approval/', await inMinutes(5)));
  if (busy.ok || busy.reason_code !== 'flow_approval_oidc_busy') fail('el tope de states', busy);
  await sql(`delete from public.flow_approval_oidc_states where state_hash in (select encode(sha256(convert_to('tope-' || i,
    'UTF8')), 'hex') from generate_series(1, 200) i)`);
  results.sesion = Object.fromEntries(Object.entries(codes).map(([key, error]) => [key, error.message]));
  results.sesion.tope = busy.reason_code;
}

// ---------------------------------------------------------------------------
// 2. El ciclo de la pagina, como el rol.
// ---------------------------------------------------------------------------
const instanceBase = async () => (await db.query('select public._flow_store_base($1, $2, $3::uuid[]) b',
  [A.tenant, A.ally, []])).rows[0].b;
const bridgeItem = (flujo) => {
  const item = structuredClone(BRIDGE.items[0]);
  item.flujo = flujo;
  item.definicion.flujo = flujo;
  item.definicion.topes.bolsa = `${A.funnel}-${flujo}`.slice(0, 40);
  return item;
};
const agentProposes = async (items) => {
  const validatedBase = await instanceBase();
  return as('automation_expert_change', async () => {
    const saved = await rpc('save_flow_change_draft_v1', INSTANCE, null, null, items, {}, BRIDGE.purpose, AE);
    if (!saved.ok) fail('guardar', saved);
    const recorded = await rpc('record_flow_change_validation_v1', INSTANCE, saved.proposal_id, saved.revision,
      validatedBase, BRIDGE.validator, BRIDGE.result, BRIDGE.preview, AE);
    if (recorded.status !== 'validada') fail('validar', recorded);
    return { id: saved.proposal_id, fingerprint: recorded.fingerprint };
  });
};
const S = DAN_SESSION.session;
const NOT_A_SESSION = sha('no-es-una-sesion');
let welcomeFlow;
{
  const welcome = await agentProposes([bridgeItem('bienvenida')]);
  const rival = await agentProposes([bridgeItem('bienvenida')]);
  const unrelated = await agentProposes([bridgeItem('otra_cosa')]);

  const shown = await approver(() => rpc('approver_get_flow_change_proposal_v1', INSTANCE, S, welcome.id));
  if (shown.status !== 'validada' || shown.fingerprint !== welcome.fingerprint
      || shown.validation?.preview?.simulacion?.status !== 'built') {
    fail('releer la propuesta con su vista previa', shown);
  }
  const others = await approver(() => rpc('approver_read_open_flow_changes_v1', INSTANCE, S, welcome.id));
  const otherIds = others.proposals.map((row) => row.proposal_id);
  if (!sameSet(otherIds, [rival.id]) || JSON.stringify(others).includes(BRIDGE.purpose)
      || 'purpose' in others.proposals[0]) {
    fail('las otras abiertas del mismo flujo, sin su para que', others);
  }
  const listing = await approver(() => rpc('approver_read_open_flow_changes_v1', INSTANCE, S, null));
  if (!sameSet(listing.proposals.map((row) => row.proposal_id), [welcome.id, rival.id, unrelated.id])) {
    fail('la lista de la pagina', listing);
  }
  const store = await approver(() => rpc('approver_read_flow_store_v1', INSTANCE, S));
  if (!Array.isArray(store.flows)) fail('leer el almacen', store);

  // Aprobar: el ID es el de la sesion de Brayan, aunque Dan haya entrado antes.
  const brayan = await signIn(BRAYAN);
  const approved = await approver(() => rpc('approver_approve_flow_change_v1', INSTANCE, brayan.session, welcome.id,
    welcome.fingerprint));
  if (!approved.ok || approved.approved_by_kind !== 'slack' || approved.approved_by_ref !== BRAYAN
      || approved.simulation !== 'built') {
    fail('aprobar con el ID de la sesion', approved);
  }
  const replay = await approver(() => rpc('approver_approve_flow_change_v1', INSTANCE, S, welcome.id,
    welcome.fingerprint));
  if (!replay.ok || replay.replayed !== true || replay.approved_by_ref !== BRAYAN) fail('aprobar otra vez', replay);
  const published = await approver(async () => rpc('approver_publish_flow_change_v1', INSTANCE_ZONE, S, welcome.id,
    welcome.fingerprint, { fingerprint: welcome.fingerprint, validator: BRIDGE.validator, result: CLEAN,
      catalog_sha256: SHA, validated_at: new Date().toISOString() }));
  const [entry] = published.published ?? [];
  if (!published.ok || entry?.state !== 'cohorte') fail('publicar el flujo nuevo', published);
  welcomeFlow = entry.flow_id;
  const definition = one(await sql(`select approved_by_kind, approved_by_ref from public.flow_definitions
    where flow_id = $1 and version = 1`, [welcomeFlow]), 'v1');
  if (definition.approved_by_kind !== 'slack' || definition.approved_by_ref !== BRAYAN) fail('la v1 con el aprobador', definition);
  // La ruta nativa la firma Brayan, y su evento dice slack (antes de la migracion: 23514 al publicar).
  const routeEvent = one(await sql(`select actor_kind, actor_ref from public.flow_change_events
    where flow_id = $1 and event_type = 'flow_route_created'`, [welcomeFlow]), 'evento de la ruta');
  if (routeEvent.actor_kind !== 'slack' || routeEvent.actor_ref !== BRAYAN) fail('el evento de la ruta nativa', routeEvent);
  // La rival quedo vieja: la base ya no la deja aprobar.
  const stale = await approver(() => rpc('approver_approve_flow_change_v1', INSTANCE, S, rival.id, rival.fingerprint));
  if (stale.ok) fail('la rival se aprueba sobre una base vieja', stale);

  // La cohorte desde la pagina.
  const tester = person('pagina-1');
  tester.contact = one(await sql(`insert into public.contacts (full_name, email, phone, country_iso)
    values ($1, $2, $3, 'MX') returning id`, [tester.name, tester.email, tester.phone]), 'contacto').id;
  const added = await approver(() => rpc('approver_flow_cohort_v1', INSTANCE, S, A.funnel, 'bienvenida', tester.phone,
    'el telefono de prueba de la pagina'));
  const member = one(await sql('select added_by_kind, added_by_ref from public.flow_cohort_members where flow_id = $1',
    [welcomeFlow]), 'miembro');
  const event = one(await sql(`select actor_kind, actor_ref, data from public.flow_change_events
    where flow_id = $1 and event_type = 'flow_cohort_changed'`, [welcomeFlow]), 'evento');
  const text = JSON.stringify([added, event]);
  if (!added.ok || !added.changed || added.members !== 1 || member.added_by_kind !== 'slack' || member.added_by_ref !== DAN
      || event.actor_kind !== 'slack' || event.actor_ref !== DAN || text.includes(tester.phone)
      || text.includes(tester.contact)) {
    fail('sumar un telefono desde la pagina', { added, member, event });
  }

  // Pausar con la generacion que mostro la pagina; con otra, no pausa.
  const generation = (await control(welcomeFlow)).generation;
  const wrongGeneration = await approver(() => rpc('approver_pause_flow_v1', INSTANCE, S, A.funnel, 'bienvenida',
    generation - 1, 'pausa desde la pagina'));
  const paused = await approver(() => rpc('approver_pause_flow_v1', INSTANCE, S, A.funnel, 'bienvenida', generation,
    'pausa desde la pagina'));
  const pauseRow = one(await sql(`select changed_by_kind, changed_by_ref, state from public.flow_controls
    where flow_id = $1`, [welcomeFlow]), 'control');
  if (wrongGeneration.ok || wrongGeneration.reason_code !== 'flow_control_generation_mismatch' || !paused.ok
      || !paused.changed || pauseRow.state !== 'pausado' || pauseRow.changed_by_kind !== 'slack'
      || pauseRow.changed_by_ref !== DAN) {
    fail('pausar desde la pagina', { wrongGeneration, paused, pauseRow });
  }

  // Descartar.
  const discarded = await approver(() => rpc('approver_discard_flow_change_v1', INSTANCE, S, unrelated.id,
    'no hace falta'));
  const discardEvent = one(await sql(`select actor_kind, actor_ref from public.flow_change_events
    where proposal_id = $1 and event_type = 'flow_change_discarded'`, [unrelated.id]), 'descarte');
  if (!discarded.ok || discardEvent.actor_kind !== 'slack' || discardEvent.actor_ref !== DAN) {
    fail('descartar desde la pagina', { discarded, discardEvent });
  }

  // Sin sesion, cada envoltorio da 28000 y no escribe.
  const calls = {
    get: () => rpc('approver_get_flow_change_proposal_v1', INSTANCE, NOT_A_SESSION, welcome.id),
    store: () => rpc('approver_read_flow_store_v1', INSTANCE, NOT_A_SESSION),
    open: () => rpc('approver_read_open_flow_changes_v1', INSTANCE, NOT_A_SESSION, null),
    approve: () => rpc('approver_approve_flow_change_v1', INSTANCE, NOT_A_SESSION, rival.id, rival.fingerprint),
    publish: () => rpc('approver_publish_flow_change_v1', INSTANCE_ZONE, NOT_A_SESSION, rival.id, rival.fingerprint, null),
    pause: () => rpc('approver_pause_flow_v1', INSTANCE, NOT_A_SESSION, A.funnel, 'bienvenida', 0, 'x'),
    discard: () => rpc('approver_discard_flow_change_v1', INSTANCE, NOT_A_SESSION, rival.id, 'x'),
    cohort: () => rpc('approver_flow_cohort_v1', INSTANCE, NOT_A_SESSION, A.funnel, 'bienvenida', tester.phone, 'x'),
  };
  for (const [label, run] of Object.entries(calls)) {
    const error = await refused(run);
    if (error?.code !== '28000' || error.message !== 'flow_approval_session_invalid') {
      fail(`sin sesion: ${label}`, error ? { code: error.code, message: error.message } : 'paso');
    }
  }
  results.ciclo = { aprobada_por: approved.approved_by_kind, publicada: entry.state, cohorte: added.members,
    pausa: pauseRow.state, otras_abiertas: otherIds.length, sin_sesion: Object.keys(calls).length };
}

// ---------------------------------------------------------------------------
// 3. Lo que el rol no puede.
// ---------------------------------------------------------------------------
{
  const denied = {
    operator_approve: `select public.operator_approve_flow_change_v1('${JSON.stringify(INSTANCE)}'::jsonb,
      gen_random_uuid(), '${SHA}', 'dan')`,
    operator_cohort: `select public.operator_flow_cohort_v1('${JSON.stringify(INSTANCE)}'::jsonb, 'att1', 'bienvenida',
      'agregar', '12025550100', 'dan', 'x')`,
    agent_get: `select public.get_flow_change_proposal_v1('${JSON.stringify(INSTANCE)}'::jsonb, gen_random_uuid())`,
    internal_actor: `select public._flow_approval_session_actor('a', 'b', '${SHA}')`,
    internal_cohort: `select public._flow_cohort_change('a','b','c','d','agregar','1','slack','${DAN}','x')`,
    select_sessions: 'select * from public.flow_approval_sessions',
    select_states: 'select * from public.flow_approval_oidc_states',
    insert_session: `insert into public.flow_approval_sessions (session_hash, tenant_ref, ally_ref, slack_team_id,
      slack_user_id, expires_at) values ('${SHA}', 'a', 'b', '${TEAM}', '${DAN}', now() + interval '1 hour')`,
    select_proposals: 'select * from public.flow_change_proposals',
  };
  for (const [label, text] of Object.entries(denied)) {
    const error = await refused(() => db.query(text));
    if (error?.code !== '42501') fail(`el rol no puede: ${label}`, error ? { code: error.code, message: error.message } : 'paso');
  }
  results.el_rol_no_puede = Object.keys(denied);
}

// ---------------------------------------------------------------------------
// 4. La cohorte del operador sigue igual.
// ---------------------------------------------------------------------------
{
  const lead = person('operador-1');
  await sql(`insert into public.contacts (full_name, email, phone, country_iso) values ($1, $2, $3, 'MX')`,
    [lead.name, lead.email, lead.phone]);
  const added = await rpc('operator_flow_cohort_v1', INSTANCE, A.funnel, 'bienvenida', 'agregar', lead.phone, 'dan',
    'el telefono de prueba');
  const kinds = (await sql(`select added_by_kind, added_by_ref from public.flow_cohort_members where flow_id = $1
    order by added_at`, [welcomeFlow])).map((row) => `${row.added_by_kind}:${row.added_by_ref}`);
  const removed = await rpc('operator_flow_cohort_v1', INSTANCE, A.funnel, 'bienvenida', 'sacar', lead.phone, 'dan',
    'el telefono de prueba');
  if (!added.ok || added.members !== 2 || JSON.stringify(kinds) !== JSON.stringify([`slack:${DAN}`, 'operador:dan'])
      || !removed.ok || removed.members !== 1 || JSON.stringify(Object.keys(added).sort())
         !== JSON.stringify(['action', 'changed', 'max_members', 'members', 'ok'])) {
    fail('la cohorte del operador', { added, kinds, removed });
  }
  const operatorEvent = (await sql(`select actor_kind from public.flow_change_events where flow_id = $1
    and event_type = 'flow_cohort_changed' order by created_at`, [welcomeFlow])).map((row) => row.actor_kind);
  if (JSON.stringify(operatorEvent) !== JSON.stringify(['slack', 'operador', 'operador'])) {
    fail('los eventos de la cohorte', operatorEvent);
  }
  // La pagina no saca: la funcion de la pagina siempre agrega, y la interna rechaza sacar con slack.
  const slackRemove = await expectError(db, 'sacar con slack', () => db.query(`select public._flow_cohort_change($1, $2,
    $3, 'bienvenida', 'sacar', $4, 'slack', $5, 'x')`, [A.tenant, A.ally, A.funnel, lead.phone, DAN]),
  { code: '22023', message: 'flow_store_actor_invalid' });
  results.operador = { cohorte: kinds, sacar_con_slack: slackRemove.message };
}

console.log(JSON.stringify({ validate_flow_change_slack_approver: 'ok', ...results }, null, 2));
