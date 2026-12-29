// Las derivaciones sin atender de una bandeja (migracion 20261103001000, E-309,
// P-20; contrato docs/contracts/handoff-wait-alerts-v1.md), contra la cadena
// completa de migraciones.
//
// Prueba:
//   0. que la migracion agrega exactamente una funcion, no cambia ninguna otra
//      definicion ni ACL, que es solo de service_role y que correrla dos veces
//      aborta con handoff_wait_alerts_already_applied;
//   1. la forma de Maribel medida el 2026-11-02 (E-308, esperas.sh): cuatro
//      derivaciones en la cuenta 3 / bandeja 13, una atendida (no sale) y tres
//      sin respuesta (#8, #39, #46), cada una con su motivo fino;
//   2. una conversacion derivada dos veces sin respuesta sale una vez, con la
//      derivacion mas nueva;
//   3. lo que no entra: otra cuenta o bandeja (ATT1, cuenta 2 / bandeja 11),
//      una derivacion en dead_letter, una anterior a p_since; una en
//      'requested' (todavia sin proyectar) si entra;
//   4. el limite, el orden (de la mas vieja a la mas nueva) y que una entrada
//      invalida da 22023; y que la fila no lleva la nota privada.
//
// Datos: las filas se siembran con session_replication_role = replica, como en
// validate_automation_expert_read.mjs, para no armar la cadena de claves
// ajenas (conversacion, caso); sus CHECK siguen valiendo. Los numeros de
// conversacion y los motivos son los de E-308; ids, horas y notas, sinteticos.
import { PGlite } from '@electric-sql/pglite';
import { readFileSync, readdirSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../..');
const MIGRATION = '20261103001000_handoff_wait_alerts_v1.sql';
const db = new PGlite();
await db.waitReady;
await db.exec(`
  create role anon nologin;
  create role authenticated nologin;
  create role service_role nologin;
  alter default privileges in schema public grant execute on functions to anon, authenticated;
  alter default privileges in schema public grant all on functions to service_role;
`);

const fail = (message, detail) => {
  throw new Error(detail === undefined ? message : `${message}: ${JSON.stringify(detail)}`);
};
const results = {};

// ---------------------------------------------------------------------------
// 0. La migracion agrega una funcion y nada mas.
// ---------------------------------------------------------------------------
const names = readdirSync(join(root, 'supabase/migrations')).filter((n) => n.endsWith('.sql')).sort();
const position = names.indexOf(MIGRATION);
if (position < 0) fail(`${MIGRATION} no esta en la cadena`);
// Despues van la etiqueta de un segmento en un flujo nativo (20261103001300, E-316): un reemplazo
// contado en la forma nativa, que no toca las derivaciones; y las respuestas a la pregunta de entrada de
// una campana (20261103001500, E-317): una tabla nueva. Esta prueba aplica la cadena hasta la suya.
if (JSON.stringify(names.slice(position + 1)) !== JSON.stringify(['20261103001300_flow_engine_native_segment_label_v1.sql', '20261103001500_segment_entry_answers_v1.sql',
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
  fail(`despues de ${MIGRATION} va solo la de la etiqueta de un segmento`, names.slice(position + 1));
}
const apply = async (file) => db.exec(readFileSync(file, 'utf8').replace(
  /create extension if not exists pgcrypto;/gi,
  '-- pgcrypto is built into PGlite',
));
const snapshot = async () => new Map((await db.query(`
  select p.oid::regprocedure::text as signature,
         pg_get_functiondef(p.oid) as definition,
         has_function_privilege('service_role', p.oid, 'execute') as service_x,
         has_function_privilege('anon', p.oid, 'execute')
           or has_function_privilege('authenticated', p.oid, 'execute') as api_x
  from pg_proc p
  where p.pronamespace = 'public'::regnamespace
    and p.prokind = 'f'
`)).rows.map((row) => [row.signature, row]));

await apply(join(root, 'supabase/baseline/20260803_public_schema.sql'));
for (const name of names.slice(0, position)) {
  await apply(join(root, 'supabase/migrations', name));
}
const before = await snapshot();
await apply(join(root, 'supabase/migrations', MIGRATION));
const after = await snapshot();

const ENTRYPOINT = 'list_unattended_human_handoffs_v1(bigint,bigint,timestamp with time zone,integer)';
const added = [...after.keys()].filter((signature) => !before.has(signature));
const removed = [...before.keys()].filter((signature) => !after.has(signature));
const changed = [...before.keys()].filter((signature) => after.has(signature)
  && (after.get(signature).definition !== before.get(signature).definition
      || after.get(signature).service_x !== before.get(signature).service_x
      || after.get(signature).api_x !== before.get(signature).api_x));
if (JSON.stringify(added) !== JSON.stringify([ENTRYPOINT]) || removed.length || changed.length) {
  fail('the migration changed something else', { added, removed, changed });
}
{
  const row = after.get(ENTRYPOINT);
  if (row.service_x !== true || row.api_x !== false) fail(`${ENTRYPOINT} is not service_role only`, row);
}
try {
  await apply(join(root, 'supabase/migrations', MIGRATION));
  fail('running the migration twice passed');
} catch (error) {
  if (!String(error.message).includes('handoff_wait_alerts_already_applied')) throw error;
  await db.exec('rollback;');
}
if ((await snapshot()).size !== after.size) fail('the second run left something');
results.migration = { added: 1, changed: 0, twice: 'handoff_wait_alerts_already_applied' };

// ---------------------------------------------------------------------------
// Las filas: Maribel (cuenta 3, bandeja 13) y ruido de ATT1 (cuenta 2, bandeja 11).
// ---------------------------------------------------------------------------
const NOW = new Date('2026-11-02T21:45:00Z');
const hoursAgo = (hours) => new Date(NOW.getTime() - hours * 3600 * 1000).toISOString();
let serial = 0;
const uuid = () => {
  serial += 1;
  return `00000000-0000-4000-8000-${String(serial).padStart(12, '0')}`;
};
const rows = [];
const handoff = (account, inbox, conversation, primary, detail, status, createdHoursAgo, attendedHoursAgo = null) => {
  const id = uuid();
  rows.push({ id, conversation, createdHoursAgo, detail, account });
  const projected = status === 'projected' ? `'${hoursAgo(createdHoursAgo)}'` : 'null';
  const attended = attendedHoursAgo === null ? 'null' : `'${hoursAgo(attendedHoursAgo)}'`;
  return `('${id}', '${uuid()}', 'handoff:${account}:${conversation}:${serial}', '${primary}', 'agent', 'handoff-policy', 1,
           ${account}, ${inbox}, ${conversation}, 3, 'handoff-note', 1, 'CANARY_NOTE nota privada', '${status}',
           '${hoursAgo(createdHoursAgo)}', ${projected}, '${uuid()}', 'inbound', 1,
           ${detail === null ? 'null' : `'${detail}'`}, ${attended})`;
};
const values = [
  // 1. Maribel: la atendida en 2 minutos (no sale) y las tres sin respuesta.
  handoff(3, 13, 20, 'commercial_exception', 'explicit_human_request', 'projected', 140, 139.9),
  handoff(3, 13, 8, 'commercial_exception', 'payment_link_purchase_already_approved', 'projected', 125.7),
  handoff(3, 13, 39, 'commercial_exception', 'agent_turn_failed', 'projected', 76.5),
  // 2. La 46 derivada dos veces: sale la mas nueva.
  handoff(3, 13, 46, 'commercial_exception', 'explicit_human_request', 'projected', 70),
  handoff(3, 13, 46, 'commercial_exception', 'policy_requires_human', 'projected', 66.1),
  // 3. Lo que no entra, y la que si (requested).
  handoff(2, 11, 655, 'commercial_exception', 'payment_link_conversation_advanced', 'projected', 5.5),
  handoff(3, 9, 77, 'commercial_exception', null, 'projected', 10),
  handoff(3, 13, 90, 'commercial_exception', null, 'dead_letter', 12),
  handoff(3, 13, 91, 'explicit_human_request', null, 'projected', 200),
  handoff(3, 13, 92, 'policy_requires_human', null, 'requested', 1),
];
await db.exec(`
  set session_replication_role = replica;
  insert into public.human_handoff_requests (id, conversation_id, command_key, primary_reason_code, requested_by,
    projection_policy_key, projection_policy_version, chatwoot_account_id, chatwoot_inbox_id, external_conversation_id,
    expected_team_id, note_template_key, note_template_version, private_note_body, status, created_at, projected_at,
    commercial_case_id, inbound_scope_key, inbound_scope_version, detail_reason_code, attended_at)
  values ${values.join(',\n')};
  set session_replication_role = origin;
`);

await db.query('set role service_role');
const list = async (account, inbox, sinceHours, limit = 200) => (await db.query(
  `select * from public.list_unattended_human_handoffs_v1($1, $2, $3::timestamptz, $4)`,
  [account, inbox, hoursAgo(sinceHours), limit],
)).rows;

const maribel = await list(3, 13, 168);
const expected = [
  [8, 'payment_link_purchase_already_approved'],
  [39, 'agent_turn_failed'],
  [46, 'policy_requires_human'],
  [92, null],
];
const got = maribel.map((row) => [Number(row.external_conversation_id), row.detail_reason_code]);
if (JSON.stringify(got) !== JSON.stringify(expected)) fail('maribel unattended', got);
const newest46 = rows.filter((row) => row.conversation === 46 && row.account === 3).at(-1).id;
if (maribel[2].handoff_request_id !== newest46) fail('46 must come with its newest handoff', maribel[2]);
const keys = Object.keys(maribel[0]).sort().join(',');
if (keys !== 'created_at,detail_reason_code,external_conversation_id,handoff_request_id,primary_reason_code') {
  fail('row shape', keys);
}
if (JSON.stringify(maribel).includes('CANARY_NOTE')) fail('the private note leaked');
results.maribel = got;

// La ventana deja afuera la 91 (200 h) y, con 100 h, tambien la 8 (125,7 h).
const shorter = (await list(3, 13, 100)).map((row) => Number(row.external_conversation_id));
if (JSON.stringify(shorter) !== JSON.stringify([39, 46, 92])) fail('since window', shorter);
const withOld = (await list(3, 13, 240)).map((row) => Number(row.external_conversation_id));
if (JSON.stringify(withOld) !== JSON.stringify([91, 8, 39, 46, 92])) fail('older ceiling', withOld);
// El limite corta por la mas vieja primero.
const limited = (await list(3, 13, 168, 2)).map((row) => Number(row.external_conversation_id));
if (JSON.stringify(limited) !== JSON.stringify([8, 39])) fail('limit', limited);
// ATT1 ve solo lo suyo.
const att1 = (await list(2, 11, 168)).map((row) => Number(row.external_conversation_id));
if (JSON.stringify(att1) !== JSON.stringify([655])) fail('att1 scope', att1);
results.scope = { shorter, withOld, limited, att1 };

for (const args of [[0, 13, 168, 10], [3, null, 168, 10], [3, 13, 168, 0], [3, 13, 168, 501]]) {
  try {
    await db.query(
      `select * from public.list_unattended_human_handoffs_v1($1, $2, $3::timestamptz, $4)`,
      [args[0], args[1], hoursAgo(args[2]), args[3]],
    );
    fail('invalid input passed', args);
  } catch (error) {
    if (!String(error.message).includes('list_unattended_human_handoffs_invalid_input')) throw error;
  }
}
results.invalid_input = '22023';

await db.query('reset role');
await db.query('set role anon');
try {
  await db.query(`select * from public.list_unattended_human_handoffs_v1(3, 13, now(), 10)`);
  fail('anon can read the unattended handoffs');
} catch (error) {
  if (!/permission denied/i.test(String(error.message))) throw error;
}
await db.query('reset role');

console.log(`handoff_wait_alerts=OK ${JSON.stringify(results)}`);
