// Las listas para ir a buscar de la exportacion (migracion 20261203100000,
// contact-export-v1.1; P2 / R5 del 2026-12-02; lo usan
// src/bridge/contact_export.py y src/bridge/contact_export_recover.py).
//
// Datos: los eventos de Hotmart capturados, tal como los guarda el bridge:
//   * el carrito con telefono (tests/fixtures/hotmart_cart_abandonment_rejected_v1.json),
//   * el carrito sin telefono de ATT1 (hotmart_cart_abandonment_without_phone_att1_20261110.json),
//   * los 17 PURCHASE_CANCELED de ATT1 (hotmart_purchase_canceled_att1_20261019.json),
//   * la compra aprobada de Maribel (hotmart_purchase_approved_maribel_20261029.json),
// con el mail y el telefono sinteticos donde hace falta distinguir personas. Los
// casos, las acciones y los toques copian las filas de
// validate_automation_expert_read.mjs.
//
// Prueba:
//   0. la forma: cambia solo create_contact_export_v1 (con los mismos permisos),
//      suma una funcion del bridge solo de service_role, una de la pagina solo
//      de flow_change_approver y dos internas de nadie; correrla dos veces aborta;
//   1. el pedido: sin `lista`, igual que antes (las mismas columnas, los mismos
//      rechazos); con `lista`, solo las columnas nuevas y una lista conocida;
//   2. los eventos: solo el tipo de la lista y la ventana [desde, hasta); la
//      persona (mail, o los ultimos 10 digitos, o el evento); el telefono
//      canonico o nada; el producto y la oferta de las dos formas del payload; el
//      toque aceptado y la conversacion; la accion viva; la compra despues (no la
//      de antes); la baja; el motivo del rechazo (el de la base gana al del
//      payload) y su clase; el tope;
//   3. la pagina: con la sesion, solo pendiente y con la lista del pedido
//      guardado; sin sesion, 28000;
//   4. sin la migracion la funcion no existe (el rojo).
import { PGlite } from '@electric-sql/pglite';
import { createHash, randomUUID } from 'node:crypto';
import { readFileSync, readdirSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../..');
const fail = (message, detail) => {
  console.error(`validate_contact_export_recover_lists: ${message}`, detail === undefined ? '' : JSON.stringify(detail));
  process.exit(1);
};
const MIGRATION = '20261203100000_contact_export_recover_lists_v1.sql';
const BRIDGE = ['read_contact_export_recover_v1(jsonb,text,timestamp with time zone,timestamp with time zone,integer)'];
const PAGE = ['approver_read_contact_export_recover_v1(jsonb,text,uuid,timestamp with time zone,timestamp with time zone,integer)'];
const PRIVATE = ['_contact_export_recover_events(text,timestamp with time zone,timestamp with time zone,integer)',
  '_contact_export_check_recover(text,timestamp with time zone,timestamp with time zone,integer)'];
const CHANGED = ['create_contact_export_v1(jsonb,jsonb)'];
const fixture = (name) => JSON.parse(readFileSync(join(root, 'tests/fixtures', name), 'utf8'));
const CART_PHONE = fixture('hotmart_cart_abandonment_rejected_v1.json').payload;
const CART_NO_PHONE = fixture('hotmart_cart_abandonment_without_phone_att1_20261110.json').payload;
const CANCELED = fixture('hotmart_purchase_canceled_att1_20261019.json').eventos;
const APPROVED = fixture('hotmart_purchase_approved_maribel_20261029.json').payload;
const results = {};
const sha = (text) => createHash('sha256').update(text).digest('hex');
const md5 = (text) => createHash('md5').update(text).digest('hex');

const names = readdirSync(join(root, 'supabase/migrations')).filter((n) => n.endsWith('.sql')).sort();
const position = names.indexOf(MIGRATION);
if (position < 0) fail(`falta la migracion ${MIGRATION}`);
for (const name of names.slice(position + 1)) {
  if (readFileSync(join(root, 'supabase/migrations', name), 'utf8').includes('contact_export')) {
    fail(`${name} toca la exportacion: revisar esta prueba`);
  }
}

const applyFile = async (db, file) => db.exec(readFileSync(file, 'utf8').replace(
  /create extension if not exists pgcrypto;/gi, '-- pgcrypto is built into PGlite'));
const snapshot = async (db) => new Map((await db.query(`
  select replace(p.oid::regprocedure::text, 'public.', '') as signature, pg_get_functiondef(p.oid) as definition,
         coalesce(p.proacl::text, '') as acl, p.prosecdef,
         has_function_privilege('service_role', p.oid, 'execute') as service_x,
         has_function_privilege('flow_change_approver', p.oid, 'execute') as page_x,
         has_function_privilege('anon', p.oid, 'execute')
           or has_function_privilege('authenticated', p.oid, 'execute') as api_x
  from pg_proc p where p.pronamespace = 'public'::regnamespace and p.prokind = 'f'
`)).rows.map((row) => [row.signature, row]));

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

// ---------------------------------------------------------------------------
// 0. La forma.
// ---------------------------------------------------------------------------
{
  const before = await snapshot(db);
  await applyFile(db, join(root, 'supabase/migrations', MIGRATION));
  const after = await snapshot(db);
  const changed = [...before.keys()].filter((s) => after.has(s)
    && ['definition', 'acl', 'prosecdef', 'service_x', 'page_x', 'api_x'].some((k) => after.get(s)[k] !== before.get(s)[k]));
  const added = [...after.keys()].filter((s) => !before.has(s)).sort();
  if (JSON.stringify(changed) !== JSON.stringify(CHANGED)
      || JSON.stringify(added) !== JSON.stringify([...BRIDGE, ...PAGE, ...PRIVATE].sort())) {
    fail('la migracion cambio otra cosa', { changed, added });
  }
  for (const signature of CHANGED) {
    const [b, a] = [before.get(signature), after.get(signature)];
    if (['acl', 'prosecdef', 'service_x', 'page_x', 'api_x'].some((k) => a[k] !== b[k])) {
      fail(`${signature}: los permisos no cambian`, { b, a });
    }
  }
  for (const signature of BRIDGE) {
    const fn = after.get(signature);
    if (!fn.service_x || fn.page_x || fn.api_x || !fn.prosecdef) fail(`${signature}: solo service_role`, fn);
  }
  for (const signature of PAGE) {
    const fn = after.get(signature);
    if (fn.service_x || !fn.page_x || fn.api_x || !fn.prosecdef) fail(`${signature}: solo la pagina`, fn);
  }
  for (const signature of PRIVATE) {
    const fn = after.get(signature);
    if (fn.service_x || fn.page_x || fn.api_x) fail(`${signature}: la interna no se expone`, fn);
  }
  try {
    await applyFile(db, join(root, 'supabase/migrations', MIGRATION));
    fail('correrla dos veces tendria que abortar');
  } catch (error) {
    if (error.message !== 'contact_export_recover_already_applied') fail('la segunda corrida', error.message);
    await db.exec('rollback');
  }
  results.forma = { nuevas: added.length, cambiadas: changed.length };
}

// ---------------------------------------------------------------------------
// La instancia y la persona que entra por la pagina (como validate_contact_export.mjs).
// ---------------------------------------------------------------------------
await db.exec(`
  set session_replication_role = replica;
  insert into public.commercial_ally_runtime_bindings (tenant_ref, funnel_ref, binding_version, status,
    ally_ref, lead_ally_name, lead_site, lead_landing_id, lead_page_host, lead_page_path, product_hotlink,
    product_name, product_price, currency, offer_code, consent_copy_version, hotmart_product_id,
    chatwoot_account_id, chatwoot_inbox_id, inbound_scope_key, inbound_scope_version)
  values ('lancemos', 'att1', 1, 'active', 'att1', 'Aliada de prueba', 'sitio', 'landing', 'prueba.example',
    '/landing', 'H00000000', 'Producto de prueba', 10, 'MXN', 'OFR11', 'copy-v1', 1011, 2, 11, 'att1-inbound', 1),
    ('lancemos', 'maribel', 1, 'active', 'maribel', 'Otra aliada', 'sitio', 'landing', 'otra.example',
    '/landing', 'H00000001', 'Otro producto', 10, 'USD', 'OFR12', 'copy-v1', 1012, 3, 13, 'maribel-inbound', 1);
  set session_replication_role = origin;
`);
const INSTANCE = { tenant_ref: 'lancemos', ally_ref: 'att1' };
const TEAM = 'T0LANCEMOS01';
const DAN = 'U0DANSCHWAB1';
const one = (rows, label) => {
  if (rows.length !== 1) fail(`${label}: una fila`, rows);
  return rows[0];
};
const sql = async (text, params = []) => (await db.query(text, params)).rows;
const rpc = async (fn, ...args) => {
  const marks = args.map((_, i) => `$${i + 1}`).join(', ');
  const values = args.map((a) => (a !== null && typeof a === 'object' && !Array.isArray(a) ? JSON.stringify(a) : a));
  return JSON.parse(one(await sql(`select public.${fn}(${marks})::text as r`, values), fn).r);
};
const as = async (role, run) => {
  await db.exec(`set role ${role}`);
  try {
    return await run();
  } finally {
    await db.exec('reset role');
  }
};
const errorOf = async (run) => {
  await db.exec('begin');
  try {
    await run();
    return 'paso';
  } catch (error) {
    return error.message;
  } finally {
    await db.exec('rollback');
  }
};
const errorAs = async (role, run) => {
  await db.exec('begin');
  try {
    await db.exec(`set local role ${role}`);
    await run();
    return 'paso';
  } catch (error) {
    return error.message;
  } finally {
    await db.exec('rollback');
  }
};
const dbNow = async () => new Date(one(await sql('select clock_timestamp() as t'), 'ahora').t);
const inMinutes = async (minutes) => new Date((await dbNow()).getTime() + minutes * 60_000).toISOString();
const session = sha('recuperar-session');
await as('flow_change_approver', async () => {
  const state = sha('recuperar-state');
  await rpc('begin_flow_approval_oidc_v1', INSTANCE, state, sha('recuperar-nonce'), '/flow-approval/', await inMinutes(10));
  await rpc('consume_flow_approval_oidc_v1', INSTANCE, state);
  const created = await rpc('create_flow_approval_session_v1', INSTANCE, state, session, TEAM, DAN, await inMinutes(60));
  if (!created.ok) fail('entrar', created);
});
const service = (fn, ...args) => as('service_role', () => rpc(fn, ...args));
const page = (fn, ...args) => as('flow_change_approver', () => rpc(fn, ...args));

// ---------------------------------------------------------------------------
// 1. El pedido.
// ---------------------------------------------------------------------------
const classic = { filters: { compro: false }, columns: ['nombre', 'telefono', 'email', 'etiquetas', 'compro',
  'ultimo_formulario', 'pais', 'baja', 'productos'], matched_count: 2, requested_by: 'U0PIDEALAE1' };
const listed = { filters: { lista: 'carrito_sin_contacto', desde: '2026-12-01', hasta: '2026-12-01' },
  columns: ['nombre', 'telefono', 'email', 'producto', 'oferta', 'cuando', 'motivo', 'baja', 'conversacion'],
  matched_count: 3, requested_by: 'U0PIDEALAE1' };
const okClassic = await service('create_contact_export_v1', INSTANCE, classic);
const okListed = await service('create_contact_export_v1', INSTANCE, listed);
if (!okClassic.ok || !okListed.ok) fail('crear', { okClassic, okListed });
const wrong = {};
for (const [label, value] of Object.entries({
  // Lo de siempre se sigue rechazando igual.
  columna: { ...classic, columns: ['direccion'] },
  repetida: { ...classic, columns: ['telefono', 'telefono'] },
  clave: { ...classic, phones: ['525511111111'] },
  conteo: { ...classic, matched_count: 20001 },
  quien: { ...classic, requested_by: 'nadie' },
  filtros: { ...classic, filters: ['compro'] },
  // Sin lista, las columnas nuevas no; con lista, las de siempre no.
  nueva_sin_lista: { ...classic, columns: ['telefono', 'motivo'] },
  vieja_con_lista: { ...listed, columns: ['telefono', 'etiquetas'] },
  lista_desconocida: { ...listed, filters: { lista: 'todos', desde: '2026-12-01' } },
  lista_nula: { ...listed, filters: { lista: null, desde: '2026-12-01' } },
})) {
  wrong[label] = await errorOf(() => rpc('create_contact_export_v1', INSTANCE, value));
}
if (Object.values(wrong).some((e) => e !== 'contact_export_invalid')) fail('lo que no cierra', wrong);
const badTable = await errorOf(() => sql(`insert into public.contact_exports (tenant_ref, ally_ref, filters, columns,
    matched_count, requested_by, expires_at) values ('lancemos', 'att1', '{}', array['etiquetas', 'motivo'], 0,
    'slack:U0PIDEALAE1', now() + interval '10 minutes')`));
if (!badTable.includes('check constraint')) fail('la tabla no mezcla los dos juegos de columnas', badTable);
results.pedido = { de_siempre: 'igual', con_lista: 'columnas nuevas' };

// ---------------------------------------------------------------------------
// 2. Los eventos.
// ---------------------------------------------------------------------------
let eventNumber = 0;
const hotmart = async (payload, { at, type = payload.event, status = 'processed', error = null }) => {
  eventNumber += 1;
  return one(await sql(`insert into public.webhook_events (source, external_event_id, event_type, payload,
      processing_status, processing_error, received_at)
    values ('hotmart', $1, $2, $3::jsonb, $4, $5, $6) returning id`,
  [`recuperar-${eventNumber}`, type, JSON.stringify(payload), status, error, at]), 'evento').id;
};
const cart = (email, phone) => {
  const payload = structuredClone(CART_PHONE);
  payload.id = randomUUID();
  payload.data.buyer.email = email;
  if (phone === null) delete payload.data.buyer.phone;
  else payload.data.buyer.phone = phone;
  return payload;
};
const approved = (email) => {
  const payload = structuredClone(APPROVED);
  payload.data.buyer.email = email;
  payload.data.buyer.checkout_phone = '570000000000';
  payload.data.purchase.transaction = `HP${String(eventNumber).padStart(10, '0')}`;
  return payload;
};
const ids = Object.fromEntries(['contact', 'identity', 'conv', 'caseA', 'actionA', 'attemptA', 'messageA', 'caseG',
  'actionG', 'caseH', 'actionH'].map((k) => [k, randomUUID()]));
const DAY = '2026-12-01';
const t = (hhmm) => `${DAY}T${hhmm}:00Z`;

// Ana: dos carritos (con mail en mayusculas y sin): una persona. El primero abrio un caso con un toque aceptado.
const cartA = await hotmart(cart(' Ana@Example.com ', '525511111111'), { at: t('10:00') });
await hotmart(cart('ana@example.com', '5215511111111'), { at: t('11:00'), status: 'failed',
  error: 'pilot_scope_rejected:pilot_runtime_not_armed' });
// Bea: el carrito sin telefono capturado de ATT1.
await hotmart(CART_NO_PHONE, { at: t('12:00'), status: 'failed', error: 'pilot_scope_rejected:buyer_without_phone' });
// Caro: carrito y compra despues (del mismo mail). Dani: compro ANTES del carrito: no cuenta.
await hotmart(cart('caro@example.com', '5215522222222'), { at: t('13:00'), status: 'failed',
  error: 'pilot_scope_rejected:pilot_runtime_not_armed' });
await hotmart(approved('caro@example.com'), { at: t('15:00') });
await hotmart(approved('dani@example.com'), { at: t('09:00') });
await hotmart(cart('dani@example.com', '5215533333333'), { at: t('14:00'), status: 'ignored',
  error: 'product_without_recovery_flows' });
// Eli: pidio la baja por WhatsApp (en la otra forma del telefono).
await hotmart(cart('eli@example.com', '5215544444444'), { at: t('16:00'), status: 'failed',
  error: 'pilot_scope_rejected:pilot_runtime_not_armed' });
await sql(`insert into public.contact_opt_out_events (contact_id, channel, purpose, source, canonical_account_id,
    canonical_inbox_id, canonical_conversation_id, canonical_message_id, external_user_id, occurred_at,
    normalized_rule_key, correlation_status)
  values (null, 'whatsapp', 'cart_recovery', 'chatwoot', 2, 11, 502, 602, '525544444444', now(), 'baja', 'unmatched')`);
// Gabi: el caso todavia en gracia, con su accion viva.
const cartG = await hotmart(cart('gabi@example.com', '5215566666666'), { at: t('17:00') });
// Hugo: el caso pausado con una accion diferida (deferred, viva): espera el primer mensaje, no se va a buscar.
const cartH = await hotmart(cart('hugo@example.com', '5215599999999'), { at: t('17:30') });
// Fuera de la ventana: un segundo antes y el borde de arriba.
await hotmart(cart('antes@example.com', '5215577777777'), { at: '2026-11-30T23:59:59Z' });
await hotmart(cart('despues@example.com', '5215588888888'), { at: '2026-12-02T00:00:00Z' });

await db.exec('set session_replication_role = replica');
await sql(`insert into public.conversations (id, contact_id, channel_identity_id, status, automation_status,
    human_takeover, commercial_context)
  values ($1, $2, $3, 'active', 'draft_only', false, '{"chatwoot_conversation_id": "501"}')`,
[ids.conv, ids.contact, ids.identity]);
await sql(`insert into public.recovery_cases (id, contact_id, conversation_id, abandonment_event_id, source,
    external_product_id, product_name, status, grace_expires_at, context, policy_key, policy_version,
    commercial_case_id, created_at)
  values ($1, $3, $4, $5, 'hotmart', '8104005', 'Producto', 'sequence_exhausted', $7, '{}', 'att1-recuperacion', 1,
    $1, $7),
         ($2, $3, null, $6, 'hotmart', '8104005', 'Producto', 'grace_period', $8, '{}', 'att1-recuperacion', 1, $2, $8)`,
[ids.caseA, ids.caseG, ids.contact, ids.conv, cartA, cartG, t('10:01'), t('17:01')]);
await sql(`insert into public.recovery_cases (id, contact_id, conversation_id, abandonment_event_id, source,
    external_product_id, product_name, status, grace_expires_at, context, policy_key, policy_version,
    commercial_case_id, created_at)
  values ($1, $2, null, $3, 'hotmart', '8104005', 'Producto', 'paused', $4, '{}', 'att1-recuperacion', 1, $1, $4)`,
[ids.caseH, ids.contact, cartH, t('17:31')]);
await sql(`insert into public.scheduled_actions (id, recovery_case_id, followup_sequence_id, conversation_id,
    action_type, status, due_at, expires_at, expected_case_version, idempotency_key, policy_key, policy_version,
    step_key, anchor_type, anchor_subject_internal_id, anchor_observed_at, terminal_reason, created_at, updated_at)
  values ($1, $2, $3, null, 'first_contact_review', 'deferred', $4, '2026-12-05T00:00:00Z', 1, 'recuperar-h',
          'att1-recuperacion', 1, 'first_contact', 'cart_abandonment', $5, $4, null, $4, $4)`,
[ids.actionH, ids.caseH, randomUUID(), t('18:30'), cartH]);
await sql(`insert into public.recovery_case_events (recovery_case_id, webhook_event_id, event_role, observed_at)
  values ($1, $2, 'cart_abandonment', $3)`, [ids.caseA, cartA, t('10:00')]);
await sql(`insert into public.scheduled_actions (id, recovery_case_id, followup_sequence_id, conversation_id,
    action_type, status, due_at, expires_at, expected_case_version, idempotency_key, policy_key, policy_version,
    step_key, anchor_type, anchor_subject_internal_id, anchor_observed_at, terminal_reason, created_at, updated_at)
  values ($1, $3, $5, $6, 'first_contact_review', 'accepted_by_chatwoot', $7, $9, 1, 'recuperar-a',
          'att1-recuperacion', 1, 'first_contact', 'cart_abandonment', $10, $7, 'accepted_by_chatwoot', $7, $7),
         ($2, $4, $5, null, 'first_contact_review', 'pending', $8, $9, 1, 'recuperar-g',
          'att1-recuperacion', 1, 'first_contact', 'cart_abandonment', $11, $8, null, $8, $8)`,
[ids.actionA, ids.actionG, ids.caseA, ids.caseG, randomUUID(), ids.conv, t('10:30'), t('18:00'),
  '2026-12-05T00:00:00Z', cartA, cartG]);
await sql(`insert into public.messages (id, conversation_id, external_message_id, direction, actor_type, message_type,
    content, delivery_status, is_followup, semantic_metadata, occurred_at)
  values ($1, $2, '3001', 'outbound', 'ai_agent', 'followup', 'hola', 'accepted', false, '{}', $3)`,
[ids.messageA, ids.conv, t('10:31')]);
await sql(`insert into public.followup_delivery_attempts (id, action_id, idempotency_key, attempt_number, channel,
    mode, phase, outcome, remote_message_id, accepted_message_id, started_at, request_started_at, accepted_at,
    reason_code, lease_generation, expected_case_version, expected_sequence_revision, created_at)
  values ($1, $2, 'recuperar-intento-a', 1, 'whatsapp', 'approved_template', 'completed', 'accepted_by_chatwoot',
    'wamid.prueba', $3, $4, $4, $4, 'accepted_by_chatwoot', 1, 1, 1, $4)`,
[ids.attemptA, ids.actionA, ids.messageA, t('10:31')]);
await db.exec('set session_replication_role = origin');

const read = (list, from, to, limit = 100) => service('read_contact_export_recover_v1', INSTANCE, list, from, to, limit);
const carts = await read('carrito_sin_contacto', `${DAY}T00:00:00Z`, '2026-12-02T00:00:00Z');
const keys = (o) => JSON.stringify(Object.keys(o).sort());
const KEYS = JSON.stringify(['case_status', 'conversation', 'email', 'event_id', 'has_phone', 'name', 'offer',
  'opted_out', 'pending', 'person', 'phone', 'processing_error', 'processing_status', 'product', 'purchased_at',
  'received_at', 'refusal_kind', 'refusal_reason', 'touched_at'].sort());
const byEmail = (rows) => Object.groupBy(rows, (e) => e.email ?? 'sin-mail');
const c = byEmail(carts.events);
const [a1, a2] = c['ana@example.com'] ?? [];
const [bea] = c[CART_NO_PHONE.data.buyer.email] ?? [];
const [caro] = c['caro@example.com'] ?? [];
const [dani] = c['dani@example.com'] ?? [];
const [eli] = c['eli@example.com'] ?? [];
const [gabi] = c['gabi@example.com'] ?? [];
const [hugo] = c['hugo@example.com'] ?? [];
if (carts.truncated !== false || carts.events.length !== 8 || !carts.events.every((e) => keys(e) === KEYS)
    // Ana: una persona (el md5 del mail en minusculas), el telefono canonico, el toque y la conversacion del caso.
    || !a1 || !a2 || a1.person !== md5('ana@example.com') || a2.person !== a1.person
    || a1.phone !== '525511111111' || a2.phone !== '525511111111' || !a1.has_phone
    || !a1.touched_at || a1.conversation !== '501' || a1.case_status !== 'sequence_exhausted' || a2.touched_at
    || a2.processing_error !== 'pilot_scope_rejected:pilot_runtime_not_armed'
    || a1.product !== CART_PHONE.data.product.name || a1.offer !== CART_PHONE.data.offer.code
    || a1.refusal_reason !== null || a1.refusal_kind !== null
    // Bea: sin telefono, con el producto y la oferta del carrito capturado.
    || !bea || bea.has_phone || bea.phone !== null || bea.offer !== 'bmaztyhg' || bea.product !== 'Alimenta tu Tiroides'
    || bea.name !== CART_NO_PHONE.data.buyer.name
    // Caro compro despues; Dani compro antes: no cuenta.
    || !caro || !caro.purchased_at || new Date(caro.purchased_at).toISOString() !== '2026-12-01T15:00:00.000Z'
    || !dani || dani.purchased_at !== null || dani.processing_status !== 'ignored'
    // Eli: la baja. Gabi: accion viva y caso en gracia.
    || !eli || !eli.opted_out || a1.opted_out
    || !gabi || !gabi.pending || gabi.case_status !== 'grace_period' || a1.pending
    // Hugo: la accion deferred es viva (la de Ana, accepted_by_chatwoot, no).
    || !hugo || !hugo.pending || hugo.case_status !== 'paused') {
  fail('los carritos', carts);
}
// Solo el tipo de la lista: la compra aprobada no sale en ninguna. El tope corta y avisa.
const capped = await read('carrito_sin_contacto', `${DAY}T00:00:00Z`, '2026-12-02T00:00:00Z', 3);
if (!capped.truncated || capped.events.length !== 3) fail('el tope', capped);
const invalid = {};
for (const [label, args] of Object.entries({
  lista: ['todos', `${DAY}T00:00:00Z`, '2026-12-02T00:00:00Z', 10],
  orden: ['carrito_sin_contacto', '2026-12-02T00:00:00Z', `${DAY}T00:00:00Z`, 10],
  cero: ['carrito_sin_contacto', `${DAY}T00:00:00Z`, '2026-12-02T00:00:00Z', 0],
  tope: ['carrito_sin_contacto', `${DAY}T00:00:00Z`, '2026-12-02T00:00:00Z', 20001],
  sin_desde: ['carrito_sin_contacto', null, '2026-12-02T00:00:00Z', 10],
  mas_de_31_dias: ['carrito_sin_contacto', '2026-10-31T23:59:59Z', '2026-12-02T00:00:00Z', 10],
})) {
  invalid[label] = await errorOf(() => rpc('read_contact_export_recover_v1', INSTANCE, ...args));
}
if (Object.values(invalid).some((e) => e !== 'contact_export_recover_invalid')) fail('los limites', invalid);

// Los rechazos capturados de ATT1, en su fecha. Al primero, el motivo de la base (que gana al del payload).
const canceledIds = [];
for (const item of CANCELED) {
  canceledIds.push(await hotmart(item.payload, { at: item.recibido.replace('Z', ':00Z'), status: 'failed',
    error: 'payment_failure_correlation_unresolved' }));
}
await sql(`insert into public.commercial_ally_payment_failure_details (webhook_event_id, transaction_ref, refusal_reason)
  values ($1, 'HP-prueba', 'Saldo insuficiente.')`, [canceledIds[0]]);
const refused = await read('pago_rechazado', '2026-10-01T00:00:00Z', '2026-11-01T00:00:00Z');
const kinds = Object.groupBy(refused.events, (e) => e.refusal_kind);
const withReason = CANCELED.filter((e) => e.payload.data.purchase.payment.refusal_reason).length;
const persons = new Set(refused.events.map((e) => e.person));
const expectedPersons = new Set(CANCELED.map((e) => md5(e.payload.data.buyer.email.trim().toLowerCase())));
const first = refused.events.find((e) => e.event_id === canceledIds[0]);
if (refused.events.length !== CANCELED.length || refused.truncated
    || (kinds.not_a_refusal ?? []).length !== CANCELED.length - withReason
    || (kinds.insufficient_funds ?? []).length < 3
    || persons.size !== expectedPersons.size || [...persons].some((p) => !expectedPersons.has(p))
    || first.refusal_reason !== 'Saldo insuficiente.' || first.refusal_kind !== 'insufficient_funds'
    || !refused.events.every((e) => e.offer && e.product && e.phone && e.has_phone)
    || refused.events.some((e) => e.event_id === canceledIds[0] && e.touched_at)) {
  fail('los rechazos', { kinds: Object.keys(kinds), n: refused.events.length, persons: persons.size, first });
}
results.eventos = { carritos: carts.events.length, rechazos: refused.events.length, personas_rechazo: persons.size };

// ---------------------------------------------------------------------------
// 3. La pagina.
// ---------------------------------------------------------------------------
const id = okListed.export_id;
const fromPage = await page('approver_read_contact_export_recover_v1', INSTANCE, session, id,
  `${DAY}T00:00:00Z`, '2026-12-02T00:00:00Z', 100);
if (!fromPage.ok || fromPage.events.length !== carts.events.length) fail('la pagina lee la lista del pedido', fromPage);
// Un pedido sin lista no lee eventos.
const noList = await errorAs('flow_change_approver', () => rpc('approver_read_contact_export_recover_v1', INSTANCE,
  session, okClassic.export_id, `${DAY}T00:00:00Z`, '2026-12-02T00:00:00Z', 100));
const noSession = await errorAs('flow_change_approver', () => rpc('approver_read_contact_export_recover_v1', INSTANCE,
  sha('otra'), id, `${DAY}T00:00:00Z`, '2026-12-02T00:00:00Z', 100));
const serviceCannot = await errorAs('service_role', () => rpc('approver_read_contact_export_recover_v1', INSTANCE,
  session, id, `${DAY}T00:00:00Z`, '2026-12-02T00:00:00Z', 100));
const pageCannot = await errorAs('flow_change_approver', () => rpc('read_contact_export_recover_v1', INSTANCE,
  'carrito_sin_contacto', `${DAY}T00:00:00Z`, '2026-12-02T00:00:00Z', 100));
if (noList !== 'contact_export_recover_invalid' || noSession !== 'flow_approval_session_invalid'
    || !serviceCannot.includes('permission denied') || !pageCannot.includes('permission denied')) {
  fail('quien lee', { noList, noSession, serviceCannot, pageCannot });
}
const marked = await page('approver_mark_contact_export_downloaded_v1', INSTANCE, session, id, 3);
const after = await page('approver_read_contact_export_recover_v1', INSTANCE, session, id,
  `${DAY}T00:00:00Z`, '2026-12-02T00:00:00Z', 100);
if (!marked.ok || after.ok || after.reason_code !== 'contact_export_already_downloaded' || 'events' in after) {
  fail('se baja una vez', { marked, after });
}
const expired = one(await sql(`insert into public.contact_exports (tenant_ref, ally_ref, filters, columns,
    matched_count, requested_by, created_at, expires_at) values ('lancemos', 'att1',
    '{"lista": "pago_rechazado", "desde": "2026-10-01"}', array['telefono', 'motivo'], 0, 'slack:U0PIDEALAE1',
    now() - interval '1 hour', now() - interval '31 minutes') returning id`), 'vencido').id;
const expiredRead = await page('approver_read_contact_export_recover_v1', INSTANCE, session, expired,
  '2026-10-01T00:00:00Z', '2026-11-01T00:00:00Z', 100);
if (expiredRead.ok || expiredRead.reason_code !== 'contact_export_expired') fail('vencido', expiredRead);
results.pagina = { una_vez: true, vencido: true };

// ---------------------------------------------------------------------------
// 4. El rojo: sin la migracion no hay nada.
// ---------------------------------------------------------------------------
const missing = await errorOf(async () => {
  await db.exec('drop function public.read_contact_export_recover_v1(jsonb,text,timestamptz,timestamptz,integer)');
  await rpc('read_contact_export_recover_v1', INSTANCE, 'carrito_sin_contacto', `${DAY}T00:00:00Z`,
    '2026-12-02T00:00:00Z', 10);
});
if (!missing.includes('does not exist')) fail('sin la migracion la funcion no existe', missing);
results.sin_la_migracion = 'no_existe';

await db.close();
console.log(`validate_contact_export_recover_lists: ok ${JSON.stringify(results)}`);
