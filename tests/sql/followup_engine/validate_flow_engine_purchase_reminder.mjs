// El recordatorio despues del mensaje de la compra (migracion 20261223100000, DAN-272).
//
// Contrato: docs/contracts/purchase-reminder-v1.md.
//
// Prueba, sobre la cadena completa de migraciones:
//   0. correr la migracion dos veces aborta;
//   1. lo que abre y lo que no: dos envios si; tres, sin contesta, sin espera, con boton en el segundo, no;
//   1b. un flujo de un mensaje sigue mandando uno solo;
//   2. una compra = un primer mensaje y, al aceptarse, un recordatorio a las 48 h; el reintento de la compra y
//      una segunda compra de la misma persona no suman nada; no hay un tercero;
//   3. frenos del recordatorio: respuesta, derivacion (automation_paused), baja y reembolso registrado.
//
// Datos sinteticos, los de buildWorld: personas de example.test con telefonos 1202555xxxx (rango de ficcion).
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { buildWorld, fail, one, root } from './validate_flow_engine_motor_v1.mjs';

export const MIGRATION = '20261223100000_flow_engine_purchase_reminder_v1.sql';
const results = {};
const fixture = (path) => JSON.parse(readFileSync(join(root, 'tests/fixtures', path), 'utf8'));
const names = readdirSync(join(root, 'supabase/migrations')).filter((n) => n.endsWith('.sql')).sort();
const position = names.indexOf(MIGRATION);
if (position < 0) fail(`falta la migracion ${MIGRATION}`);
const migration = readFileSync(join(root, 'supabase/migrations', MIGRATION), 'utf8');

const TEMPLATE = 'att1_bienvenida_01';
const send = (extra = {}) => ({ plantilla: TEMPLATE, idioma: 'es_MX', variables: ['nombre', 'producto'], ...extra });
let FUNNEL = null;
const definition = (flujo, pasos, si = ['contesta']) => ({
  esquema: 'setter-flujo/v1', flujo, producto: FUNNEL, estado: 'borrador', nombre: 'Bienvenida y recordatorio',
  dispara: { evento: 'compra' }, entra: { permiso: 'compra', contesto_a: [] }, pasos,
  termina: { si, vence: '7d' }, horario: 'siempre',
  topes: { por_dia: 'sin_tope', total: 'sin_tope', repeticion: { una_por: 'persona', otra_despues_de: 'nunca' } },
  prioridad: { le_gana_a: [], no_arranca_mientras: [] },
});
const TWO = (flujo) => definition(flujo, [send(), { esperar: '48h' }, send(), { etiquetar: 'cliente' }]);
const ONE = (flujo) => definition(flujo, [send(), { etiquetar: 'cliente' }], []);

const world = await buildWorld();
const { db, A, INSTANCE, person, register, cycle, versionItem, reserve, startNew, accept, dbNow } = world;
const sql = async (text, params = []) => (await db.query(text, params)).rows;
FUNNEL = A.funnel;

// ---------------------------------------------------------------------------
// 0. La forma de la migracion. buildWorld aplica la cadena entera; aca se mira lo que dejo.
// ---------------------------------------------------------------------------
{
  let again = null;
  try {
    await db.exec(migration);
  } catch (error) {
    again = error.message;
    await db.exec('rollback').catch(() => {});
  }
  if (!again) fail('correrla dos veces tenia que abortar');
  results.dos_veces = 'aborta';
}

// ---------------------------------------------------------------------------
// 1. Lo que abre.
// ---------------------------------------------------------------------------
const unsupported = async (d) => one(await sql('select public._flow_engine_native_unsupported($1::jsonb) as r',
  [JSON.stringify(d)]), 'unsupported').r;
{
  const cases = {
    un_mensaje: [ONE('a'), null],
    dos: [TWO('b'), null],
    tres: [definition('c', [send(), { esperar: '1d' }, send(), { esperar: '1d' }, send()]), 'motor_nativo:forma'],
    sin_contesta: [definition('d', [send(), { esperar: '48h' }, send()], []), 'motor_nativo:forma'],
    sin_espera: [definition('e', [send(), send()]), 'motor_nativo:forma'],
    espera_al_final: [definition('f', [send(), { esperar: '1d' }, send(), { esperar: '1d' }]), 'motor_nativo:forma'],
    boton_en_el_segundo: [definition('g', [send(), { esperar: '1d' }, send({ boton: { link: 'checkout' } })]), 'motor_nativo:forma'],
  };
  for (const [label, [d, expected]] of Object.entries(cases)) {
    const got = await unsupported(d);
    if (got !== expected) fail(`forma ${label}`, { expected, got });
  }
  results.formas = Object.keys(cases);
}

// ---------------------------------------------------------------------------
// 2. y 3. El recorrido.
// ---------------------------------------------------------------------------
const CAPTURED_PURCHASE = fixture('hotmart_cash_payment_approved_att1_20261012.json').eventos[1].payload;
let purchaseSerial = 0;
const contactFor = async (lead) => {
  if (lead.contact) return lead.contact;
  lead.contact = one(await sql(`insert into public.contacts (full_name, email, phone, country_iso)
    values ($1, $2, $3, 'MX') returning id`, [lead.name, lead.email, lead.phone]), 'contacto').id;
  await sql(`insert into public.contact_points (contact_id, type, raw_value, normalized_value, source)
    values ($1, 'email', $2, $2, 'hotmart'), ($1, 'phone', $3, $3, 'hotmart')`, [lead.contact, lead.email, lead.phone]);
  return lead.contact;
};
// La compra capturada para la persona: admitida como la admite el bridge y
// aplicada como la aplica el worker (corta lo abierto).
const purchaseFor = async (lead, P = A) => {
  purchaseSerial += 1;
  const now = await dbNow();
  const payload = structuredClone(CAPTURED_PURCHASE);
  payload.id = `nativo-compra-${lead.email}-${purchaseSerial}`;
  payload.creation_date = now.getTime() - 60_000;
  Object.assign(payload.data.buyer, { name: lead.name, first_name: lead.name.split(' ')[0], email: lead.email,
    checkout_phone: lead.phone });
  payload.data.product.id = P.productId;
  payload.data.purchase.offer.code = lead.offer.offer_code;
  payload.data.purchase.transaction = `HP${String(900000000 + purchaseSerial)}`;
  payload.data.purchase.approved_date = now.getTime() - 60_000;
  payload.data.purchase.order_date = now.getTime() - 120_000;
  const admitted = one(await sql('select * from public.admit_portable_hotmart_purchase_approved($1,$2,$3,$4,$5::jsonb,$6,$7)',
    [P.tenant, P.funnel, P.bindingVersion, payload.id, JSON.stringify(payload), lead.email, lead.phone]), 'compra');
  if (admitted.outcome !== 'inserted') fail('admitir la compra', admitted);
  await contactFor(lead);
  const applied = one(await sql('select * from public.apply_hotmart_purchase_approved($1,$2,$3,$4,$5,$6,$7::timestamptz)',
    [admitted.webhook_event_id, lead.email, lead.phone, String(P.productId), lead.offer.offer_code,
      payload.data.purchase.transaction, new Date(payload.data.purchase.approved_date).toISOString()]), 'aplicar');
  return { id: admitted.webhook_event_id, moment: new Date(payload.creation_date).toISOString(), applied: applied.outcome };
};
const flowEvent = (lead, purchase, extra = {}) => ({
  fuente: 'hotmart', tipo: 'compra', evento_id: purchase.id, producto_ref: A.funnel, oferta: lead.offer.offer_code,
  contacto_id: lead.contact, momento: purchase.moment, chatwoot: { account_id: A.accountId, inbox_id: A.inboxId },
  destino: lead.phone, ...extra,
});
const ADMIT_NATIVE = 'select * from public.admit_flow_engine_event_v1($1::jsonb, $2::jsonb)';
const admitNative = async (event, instance = INSTANCE) => {
  await db.exec('set role service_role');
  let failed = false;
  try {
    return (await db.query(ADMIT_NATIVE, [JSON.stringify(instance), JSON.stringify(event)])).rows;
  } catch (error) {
    failed = true;
    throw error;
  } finally {
    // Con la transaccion abortada no se puede: el rollback de errorOf la deshace.
    if (!failed) await db.exec('reset role');
  }
};

const OK_CLIENT = { quien: 'juan', medio: 'whatsapp', fecha: '2026-10-15' };
const flowId = await register(A.funnel, 'bienvenida');
await cycle([{ ...versionItem(flowId, A.funnel, 'bienvenida', TWO('bienvenida')), ok_del_cliente: OK_CLIENT }],
  'bienvenida y recordatorio');
const proposal = one(await sql('select proposal_id from public.flow_definitions where flow_id = $1 and version = 1',
  [flowId]), 'propuesta').proposal_id;
const opened = JSON.parse(one(await sql('select public._flow_engine_open_native_flow($1, $2, $3)::text as r',
  [flowId, proposal, A.timezone]), 'abrir').r);
if (!opened.ok) fail('abrir', opened);

const buyerOf = async (label) => {
  const lead = person(label);
  await contactFor(lead);
  await sql(`insert into public.flow_cohort_members (flow_id, contact_id, added_by_ref) values ($1, $2, 'dan')`,
    [flowId, lead.contact]);
  return lead;
};
const actionsOf = async (lead) => sql(`select a.id, a.step_key, a.action_type, a.status, a.due_at
  from public.scheduled_actions a join public.recovery_cases c on c.id = a.recovery_case_id
  where c.contact_id = $1 order by a.created_at`, [lead.contact]);
const dueNow = async (id) => sql("update public.scheduled_actions set due_at = now() - interval '1 second' where id = $1", [id]);
const buy = async (lead) => {
  const purchase = await purchaseFor(lead);
  return { purchase, rows: await admitNative(flowEvent(lead, purchase)) };
};
// Compra y primer mensaje aceptado: queda el recordatorio agendado.
const welcomed = async (label) => {
  const lead = await buyerOf(label);
  const { purchase, rows } = await buy(lead);
  if (one(rows, 'admision').outcome !== 'motor_arranco') fail(`${label}: no arranco`, rows);
  let actions = await actionsOf(lead);
  if (actions.length !== 1 || actions[0].step_key !== 'first_contact') fail(`${label}: un solo primer envio`, actions);
  const first = await reserve(lead, actions[0].id);
  if ((await startNew(first)).outcome !== 'request_started') fail(`${label}: arranque del primero`);
  const acceptedAt = await dbNow();
  await accept(lead, first);
  actions = await actionsOf(lead);
  const reminder = actions.filter((row) => row.step_key === 'native_touch_2');
  if (actions.length !== 2 || reminder.length !== 1 || reminder[0].action_type !== 'no_reply_review'
      || reminder[0].status !== 'pending') fail(`${label}: el recordatorio agendado`, actions);
  const hours = (new Date(reminder[0].due_at) - acceptedAt) / 3_600_000;
  if (hours < 47.9 || hours > 48.1) fail(`${label}: a las 48 h`, hours);
  return { lead, purchase, reminder: reminder[0], hours: Math.round(hours) };
};

{
  const { lead, purchase, reminder, hours } = await welcomed('feliz');
  // Reintento del mismo aviso de compra, y una segunda compra de la misma persona.
  const retry = await admitNative(flowEvent(lead, purchase));
  if (one(retry, 'reintento').created === true) fail('el reintento creo otro', retry);
  const second = await buy(lead);
  if (second.rows.some((row) => row.outcome === 'motor_arranco')) fail('la segunda compra arranco otra vez', second.rows);
  if ((await actionsOf(lead)).length !== 2) fail('reintento o segunda compra sumaron envios', await actionsOf(lead));
  await dueNow(reminder.id);
  const reserved = await reserve(lead, reminder.id);
  if ((await startNew(reserved)).outcome !== 'request_started') fail('arranque del recordatorio');
  await accept(lead, reserved);
  const after = await actionsOf(lead);
  if (after.length !== 2 || after.some((row) => row.status === 'pending')) fail('quedo algo pendiente', after);
  // Y una compra mas, con el recorrido ya terminado.
  const third = await buy(lead);
  if (third.rows.some((row) => row.outcome === 'motor_arranco') || (await actionsOf(lead)).length !== 2) {
    fail('una compra posterior volvio a arrancar', third.rows);
  }
  results.feliz = { recordatorio_a_horas: hours, envios: after.length, segunda_compra: second.rows.map((r) => r.reason),
    compra_posterior: third.rows.map((r) => r.reason) };
}
// Un freno: con la evidencia de Chatwoot dada, la decision no es execute y el motivo es el esperado.
const braked = async (label, prepare, patch, expected) => {
  const { lead, purchase, reminder } = await welcomed(label);
  await prepare(lead, purchase);
  const row = one(await sql('select status from public.scheduled_actions where id = $1', [reminder.id]), 'accion');
  if (row.status !== 'pending') {
    results[label] = { antes_de_salir: row.status };
    return;
  }
  await dueNow(reminder.id);
  const now = await dbNow();
  const claimed = await sql("select * from public.claim_due_followup_actions($1,$2,interval '5 minutes',100)", [`w-${label}`, now]);
  const mine = one(claimed.filter((r) => r.id === reminder.id), `${label}: claim`);
  const evidence = { p_chatwoot_automation_paused: false, p_chatwoot_inbound_after_anchor: false, ...patch };
  const decision = one(await sql(`select * from public.reevaluate_followup_action(p_action_id => $1, p_worker_id => $2,
    p_lease_generation => $3, p_now => $4, p_chatwoot_checked => true, p_chatwoot_conversation_id => $5,
    p_chatwoot_checkpoint_message_id => '9', p_chatwoot_checkpoint_at => $4, p_chatwoot_status => 'open',
    p_chatwoot_can_reply => true, p_chatwoot_anchor_found => true, p_chatwoot_automation_paused => $6,
    p_chatwoot_inbound_after_anchor => $7, p_chatwoot_human_activity_after_anchor => false)`,
  [reminder.id, `w-${label}`, mine.lease_generation, now, lead.chatwoot, evidence.p_chatwoot_automation_paused,
    evidence.p_chatwoot_inbound_after_anchor]), `${label}: reevaluacion`);
  if (decision.decision === 'execute' || (expected && decision.reason_code !== expected)) fail(label, decision);
  results[label] = { decision: decision.decision, motivo: decision.reason_code };
};
await braked('respuesta', async () => {}, { p_chatwoot_inbound_after_anchor: true }, 'prospect_replied');
await braked('derivacion', async () => {}, { p_chatwoot_automation_paused: true }, null);
await braked('baja', async (lead) => {
  await sql(`select * from public.apply_chatwoot_inbound_opt_out($1,$2,$3,$4,$5,$6::timestamptz,'unsubscribe')`,
    [A.accountId, A.inboxId, Number(lead.chatwoot), 9990001, lead.phone, (await dbNow()).toISOString()]);
}, {}, null);
// El aviso de reembolso, guardado como lo guardaria quien lo reciba: hoy el bridge no los guarda.
await braked('reembolso', async (lead, purchase) => {
  const event = one(await sql('select * from public.webhook_events where id = $1', [purchase.id]), 'compra');
  await sql(`insert into public.webhook_events (source, external_event_id, event_type, payload)
    values ('hotmart', $1, 'PURCHASE_REFUNDED', $2::jsonb)`,
  [`reembolso-${purchase.id}`, JSON.stringify(event.payload)]);
}, {}, 'purchase_reversed');

// Un flujo de un mensaje sigue siendo de un mensaje: sale y no queda nada agendado.
{
  const single = await register(A.funnel, 'solo_bienvenida');
  await cycle([{ ...versionItem(single, A.funnel, 'solo_bienvenida', ONE('solo_bienvenida')), ok_del_cliente: OK_CLIENT }],
    'un mensaje');
  const approved = one(await sql('select proposal_id from public.flow_definitions where flow_id = $1 and version = 1',
    [single]), 'propuesta').proposal_id;
  if (!JSON.parse(one(await sql('select public._flow_engine_open_native_flow($1, $2, $3)::text as r',
    [single, approved, A.timezone]), 'abrir').r).ok) fail('abrir el de un mensaje');
  const lead = person('un-mensaje');
  await contactFor(lead);
  await sql(`insert into public.flow_cohort_members (flow_id, contact_id, added_by_ref) values ($1, $2, 'dan')`,
    [single, lead.contact]);
  const { rows } = await buy(lead);
  if (rows.filter((row) => row.outcome === 'motor_arranco').length !== 1) fail('un mensaje: no arranco', rows);
  const [first] = await actionsOf(lead);
  const reserved = await reserve(lead, first.id);
  await startNew(reserved);
  await accept(lead, reserved);
  const after = await actionsOf(lead);
  if (after.length !== 1) fail('un mensaje dejo algo mas', after);
  results.un_mensaje = { envios: after.length };
}

console.log(JSON.stringify(results));
await db.close();
