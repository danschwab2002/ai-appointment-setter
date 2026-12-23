// El flujo pone la etiqueta que se elija y una campana se entra por ella (migracion 20261222100000,
// DAN-267, contrato docs/contracts/flow-chosen-labels-v1.md), con la cadena entera en PGlite.
//
// Datos: la compra capturada de ATT1 (hotmart_purchase_approved_att1_bienvenida_20261026.json) y la plantilla
// de carrito de validate_followup_identity_phone_variants.mjs. La etiqueta es un ejemplo.
//
// Lo que fija:
//   0. la forma: cambian solo sus dos funciones, sin ACL ni atributos nuevos, y la segunda corrida aborta;
//   1. la cola del paso de una compra con [taller, plantilla, cliente]: antes de la migracion solo se ve la
//      primera (el rojo: cliente se perdia); despues, las dos en orden, y etiquetar sigue siendo la primera;
//   2. la cola de un carrito con la etiqueta primero;
//   3. el borrador de campana: con entra_por_etiqueta alcanza sin palabra clave ni pregunta; solo vale true;
//      los borradores de siempre dan lo mismo.
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { buildWorld, fail, one, root, sameSet } from './validate_flow_engine_motor_v1.mjs';

const MIGRATION = '20261222100000_flow_chosen_labels_v1.sql';
const TAIL = 'flow_engine_native_step_tail_v1(uuid)';
const DRAFT_VALID = '_agent_campaign_draft_is_valid(jsonb)';
const LABEL = 'taller-ejemplo';
const names = readdirSync(join(root, 'supabase/migrations')).filter((n) => n.endsWith('.sql')).sort();
// Despues va solo el recordatorio de la compra (20261223100000, DAN-272): no toca estas dos funciones.
if (JSON.stringify(names.slice(-2)) !== JSON.stringify([MIGRATION, '20261223100000_flow_engine_purchase_reminder_v1.sql'])) {
  fail(`despues de ${MIGRATION} va solo el recordatorio de la compra`, names.slice(-2));
}
const captured = JSON.parse(readFileSync(join(root,
  'tests/fixtures/hotmart_purchase_approved_att1_bienvenida_20261026.json'), 'utf8'));
const maribel = JSON.parse(readFileSync(join(root,
  'tests/fixtures/chatwoot_message_templates_inbox_13_maribel_reconstruida_20261027.json'), 'utf8')).message_templates[0];

const world = await buildWorld({ skip: [MIGRATION] });
const { db, A, INSTANCE, register, cycle, versionItem, cartFor, person, dbNow } = world;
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
const admit = (event) => asService(() => sql('select * from public.admit_flow_engine_event_v1($1::jsonb, $2::jsonb)',
  [JSON.stringify(INSTANCE), JSON.stringify(event)]));
const tailOf = async (action) => one(await asService(() => sql(
  'select public.flow_engine_native_step_tail_v1($1) as t', [action])), 'cola').t;
const open = async (key, definition, extra = {}) => {
  const flowId = await register(A.funnel, key);
  await cycle([{ ...versionItem(flowId, A.funnel, key, definition), ...extra }], `v1 de ${key}`);
  const proposalId = one(await sql('select proposal_id from public.flow_definitions where flow_id = $1 and version = 1',
    [flowId]), 'propuesta').proposal_id;
  const opened = JSON.parse(one(await sql('select public._flow_engine_open_native_flow($1, $2, $3)::text as r',
    [flowId, proposalId, A.timezone]), 'abrir').r);
  if (!opened.ok || opened.state !== 'cohorte') fail(`abrir ${key}`, opened);
  return flowId;
};
const cohort = (flowId, contact) => sql(
  `insert into public.flow_cohort_members (flow_id, contact_id, added_by_ref) values ($1, $2, 'dan')`, [flowId, contact]);

// La compra capturada, con la bienvenida [taller, plantilla, cliente].
const BASE = { esquema: 'setter-flujo/v1', producto: A.funnel, estado: 'borrador', horario: 'siempre',
  prioridad: { le_gana_a: [], no_arranca_mientras: [] } };
const welcomeId = await open('bienvenida', { ...BASE, flujo: 'bienvenida', nombre: 'Bienvenida del taller',
  dispara: { evento: 'compra' }, entra: { permiso: 'compra', contesto_a: [] },
  pasos: [{ etiquetar: LABEL }, { plantilla: 'att1_bienvenida_01', idioma: 'es_MX', variables: ['producto'] },
    { etiquetar: 'cliente' }],
  termina: { si: [], vence: '1d' },
  topes: { bolsa: 'att1-bienvenida', por_dia: 'sin_tope', total: 'sin_tope',
    repeticion: { una_por: 'persona', otra_despues_de: 'nunca' } } },
{ ok_del_cliente: { quien: 'dan', medio: 'whatsapp', fecha: '2026-10-26' } });
const payload = structuredClone(captured.payload);
const { buyer } = payload.data;
const phone = buyer.checkout_phone.replace(/\D/g, '');
const offer = payload.data.purchase.offer.code;
const shift = (await dbNow()).getTime() - 60_000 - payload.creation_date;
for (const key of ['approved_date', 'order_date']) payload.data.purchase[key] += shift;
payload.creation_date += shift;
const contactId = one(await sql(`insert into public.contacts (full_name, email, phone, country_iso)
  values ($1, $2, $3, 'MX') returning id`, [buyer.name, buyer.email, phone]), 'contacto').id;
await sql(`insert into public.contact_points (contact_id, type, raw_value, normalized_value, source)
  values ($1, 'email', $2, $2, 'hotmart'), ($1, 'phone', $3, $3, 'hotmart')`, [contactId, buyer.email, phone]);
await cohort(welcomeId, contactId);
const admitted = one(await sql('select * from public.admit_portable_hotmart_purchase_approved($1,$2,$3,$4,$5::jsonb,$6,$7)',
  [A.tenant, A.funnel, A.bindingVersion, payload.id, JSON.stringify(payload), buyer.email, phone]), 'compra');
await sql('select * from public.apply_hotmart_purchase_approved($1,$2,$3,$4,$5,$6,$7::timestamptz)',
  [admitted.webhook_event_id, buyer.email, phone, String(payload.data.product.id), offer,
    payload.data.purchase.transaction, new Date(payload.data.purchase.approved_date).toISOString()]);
const bought = one((await admit({ fuente: 'hotmart', tipo: 'compra', evento_id: admitted.webhook_event_id,
  producto_ref: A.funnel, oferta: offer, contacto_id: contactId, momento: new Date(payload.creation_date).toISOString(),
  chatwoot: { account_id: A.accountId, inbox_id: A.inboxId }, destino: phone,
})).filter((row) => row.flow_id === welcomeId), 'fila de la bienvenida');
if (bought.outcome !== 'motor_arranco') fail('la compra abre la bienvenida', bought);

// El carrito, con la etiqueta primero.
const cartId = await open('carrito_taller', { ...BASE, flujo: 'carrito_taller', nombre: 'Carrito del taller',
  dispara: { evento: 'carrito' }, entra: { permiso: 'formulario', contesto_a: [] },
  pasos: [{ etiquetar: LABEL }, { plantilla: maribel.name, idioma: maribel.language, variables: ['nombre', 'producto'] }],
  termina: { si: ['compra'], vence: '1d' },
  topes: { bolsa: 'att1-carrito-nativo', por_dia: 150, total: 3000,
    repeticion: { una_por: 'persona_y_oferta', otra_despues_de: '0m' } } });
const lead = person('etiqueta-carrito', A, '5255500100');
lead.country = '52';
lead.iso = 'MX';
await cartFor(lead);
await cohort(cartId, lead.contact);
const carted = one((await admit({ fuente: 'hotmart', tipo: 'carrito', evento_id: lead.event, producto_ref: A.funnel,
  oferta: lead.offer.offer_code, contacto_id: lead.contact, momento: lead.cartArgs[6],
  chatwoot: { account_id: A.accountId, inbox_id: A.inboxId }, destino: lead.phone,
})).filter((row) => row.flow_id === cartId), 'fila del carrito');
if (carted.outcome !== 'motor_arranco') fail('el carrito abre su flujo', carted);

const CAMPAIGN = { clave: 'taller-ejemplo', nombre: 'Taller', etiqueta: LABEL, macro_etiqueta: 77,
  desde: '2026-12-20T00:00:00-06:00', hasta: '2099-12-01T00:00:00-06:00', asesoramiento: ['Es un taller en vivo.'] };
const DRAFTS = {
  de_siempre: { ...CAMPAIGN, palabras_clave: ['Taller'] },
  con_pregunta: { ...CAMPAIGN, pregunta_entrada: '¿Nos escribes por el taller?' },
  sin_entrada: CAMPAIGN,
  por_etiqueta: { ...CAMPAIGN, entra_por_etiqueta: true },
  las_dos: { ...CAMPAIGN, palabras_clave: ['Taller'], entra_por_etiqueta: true },
  por_etiqueta_false: { ...CAMPAIGN, palabras_clave: ['Taller'], entra_por_etiqueta: false },
  por_etiqueta_texto: { ...CAMPAIGN, entra_por_etiqueta: 'true' },
  clave_de_mas: { ...CAMPAIGN, palabras_clave: ['Taller'], otra: 1 },
};
const drafts = async () => {
  const out = {};
  for (const [name, draft] of Object.entries(DRAFTS)) {
    out[name] = one(await sql('select public._agent_campaign_draft_is_valid($1::jsonb) as r', [JSON.stringify(draft)]), name).r;
  }
  return out;
};
const expectDrafts = (got, wanted, when) => {
  for (const name of Object.keys(DRAFTS)) {
    if ((got[name] === true) !== wanted.includes(name)) fail(`${when}: el borrador ${name}`, got);
  }
};

// Antes: el rojo.
const redTail = await tailOf(bought.scheduled_action_id);
if (redTail.etiquetar !== LABEL || 'etiquetas' in redTail) fail('sin la migracion se ve solo la primera etiqueta', redTail);
expectDrafts(await drafts(), ['de_siempre', 'con_pregunta'], 'sin la migracion');

const snapshot = async () => new Map((await sql(`
  select p.oid::regprocedure::text as signature, pg_get_functiondef(p.oid) as definition, coalesce(p.proacl::text, '') as acl,
         p.prosecdef, p.provolatile, p.proconfig::text as config
  from pg_proc p where p.pronamespace = 'public'::regnamespace and p.prokind = 'f'`)).map((row) => [row.signature, row]));
const text = readFileSync(join(root, 'supabase/migrations', MIGRATION), 'utf8');
const before = await snapshot();
await db.exec(text);
const after = await snapshot();
const changed = [...after.keys()].filter((s) => JSON.stringify(before.get(s)) !== JSON.stringify(after.get(s)));
if (!sameSet(changed, [TAIL, DRAFT_VALID]) || before.size !== after.size) fail('cambio otra cosa', changed);
for (const signature of changed) {
  for (const key of ['acl', 'prosecdef', 'provolatile', 'config']) {
    if (before.get(signature)[key] !== after.get(signature)[key]) fail(`${signature}: cambio ${key}`);
  }
}
let again = null;
try {
  await db.exec(text);
} catch (error) {
  again = error;
}
await db.exec('rollback').catch(() => {});
if (again?.code !== '55000' || again.message !== 'flow_chosen_labels_already_applied') fail('la segunda corrida', again?.message);

// Despues.
const tail = await tailOf(bought.scheduled_action_id);
if (tail.etiquetar !== LABEL || JSON.stringify(tail.etiquetas) !== JSON.stringify([LABEL, 'cliente'])
    || tail.producto !== redTail.producto || tail.momento !== redTail.momento) fail('la cola de la compra', tail);
const cartTail = await tailOf(carted.scheduled_action_id);
if (cartTail.etiquetar !== LABEL || JSON.stringify(cartTail.etiquetas) !== JSON.stringify([LABEL])) {
  fail('la cola del carrito', cartTail);
}
expectDrafts(await drafts(), ['de_siempre', 'con_pregunta', 'por_etiqueta', 'las_dos'], 'con la migracion');

await db.close();
console.log(JSON.stringify({ ok: true, cambiadas: changed, compra: tail.etiquetas, carrito: cartTail.etiquetas }));
