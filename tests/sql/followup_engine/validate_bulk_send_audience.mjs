// A quien va un masivo manejado por el AE (migracion 20261201000100,
// bulk-send-audience-v1, contrato docs/contracts/bulk-send-audience-v1.md).
//
// Datos: la instancia de prueba de validate_bulk_send_store.mjs (ATT1 y otra
// aliada) y borradores sinteticos; ninguna persona ni telefono.
//
// Prueba:
//   0. la forma: solo cambian create_bulk_send_v1 y _bulk_send_view, con la misma
//      ACL (el borrador solo de service_role, la vista de nadie); ninguna funcion
//      nueva; la columna con su check; correrla dos veces aborta;
//   1. lo que ya existia queda en prospectos;
//   2. sin audience el borrador va a prospectos; con compradoras, a compradoras;
//   3. un valor que no es de los dos (otro texto, un numero, null explicito no
//      cuenta como invalido) se rechaza con 22023 bulk_send_invalid, y la tabla
//      tampoco lo acepta por fuera de la funcion;
//   4. read_bulk_send_v1 y read_bulk_sends_v1 muestran audience;
//   5. sin la migracion, la vista no la muestra (el rojo).
import { PGlite } from '@electric-sql/pglite';
import { readFileSync, readdirSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../..');
const fail = (message, detail) => {
  console.error(`validate_bulk_send_audience: ${message}`, detail === undefined ? '' : JSON.stringify(detail));
  process.exit(1);
};
const MIGRATION = '20261201000100_bulk_send_audience_v1.sql';
const CHANGED = ['_bulk_send_view(uuid)', 'create_bulk_send_v1(jsonb,jsonb)'];
const results = {};

const names = readdirSync(join(root, 'supabase/migrations')).filter((n) => n.endsWith('.sql')).sort();
const position = names.indexOf(MIGRATION);
if (position < 0) fail(`falta la migracion ${MIGRATION}`);
// G1-16 (20261211100000): suma read_bulk_send_person_cap_v1 y un indice por la huella; no toca la audiencia.
const KNOWN_LATER = ['20261211100000_person_cap_bulk_and_registration_v1.sql',
    '20261211200000_template_header_media_v1.sql', '20261211300000_meta_template_request_media_header_v1.sql',
    // El mismo movil en dos formas (20261219100000 y 20261219200000, 1.54.3).
    '20261219100000_followup_acceptance_keeps_foreign_conversation_pointer_v1.sql', '20261219200000_flow_engine_native_identity_by_phone_variants_v1.sql',
    // El flujo pone la etiqueta que se elija (20261222100000, flow-chosen-labels-v1).
    '20261222100000_flow_chosen_labels_v1.sql',
    // Los carritos que quedaban sin mensaje (20261223200000, DAN-265).
    '20261223200000_carts_left_without_message_v1.sql'];
for (const name of names.slice(position + 1)) {
  if (!KNOWN_LATER.includes(name) && readFileSync(join(root, 'supabase/migrations', name), 'utf8').includes('bulk_')) {
    fail(`${name} toca el masivo: revisar esta prueba`);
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

await db.exec(`
  set session_replication_role = replica;
  insert into public.commercial_ally_runtime_bindings (tenant_ref, funnel_ref, binding_version, status,
    ally_ref, lead_ally_name, lead_site, lead_landing_id, lead_page_host, lead_page_path, product_hotlink,
    product_name, product_price, currency, offer_code, consent_copy_version, hotmart_product_id,
    chatwoot_account_id, chatwoot_inbox_id, inbound_scope_key, inbound_scope_version)
  values ('lancemos', 'att1', 1, 'active', 'att1', 'Aliada de prueba', 'sitio', 'landing', 'prueba.example',
    '/landing', 'H00000000', 'Producto de prueba', 10, 'MXN', 'OFR11', 'copy-v1', 1011, 2, 11, 'att1-inbound', 1);
  set session_replication_role = origin;
`);
const INSTANCE = { tenant_ref: 'lancemos', ally_ref: 'att1', funnel_ref: 'att1' };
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
// Con la transaccion abortada no se puede ni volver de rol: el rol va con set local y lo deshace el rollback.
const errorOf = async (run, role = null) => {
  await db.exec('begin');
  try {
    if (role !== null) await db.exec(`set local role ${role}`);
    await run();
    return 'paso';
  } catch (error) {
    return error.message;
  } finally {
    await db.exec('rollback');
  }
};
const bridge = (fn, ...args) => as('service_role', () => rpc(fn, ...args));
const draft = (extra = {}) => ({
  template_name: 'testimonios_alumnas', template_language: 'es_MX', template_variables: [{ de: 'nombre' }],
  scheduled_at: '2026-12-10T19:00:00Z', product_refs: ['att1'], ...extra,
});

// ---------------------------------------------------------------------------
// 5 (el rojo) y 1: antes de la migracion la vista no trae audience; un borrador de antes.
// ---------------------------------------------------------------------------
const before = await bridge('create_bulk_send_v1', INSTANCE, draft());
if (before.ok !== true) fail('el borrador de antes', before);
{
  const view = await bridge('read_bulk_send_v1', INSTANCE, before.send_id);
  if ('audience' in view) fail('sin la migracion la vista ya trae audience', view);
  results.sin_migracion = { audience_en_la_vista: false };
}

// ---------------------------------------------------------------------------
// 0. La forma.
// ---------------------------------------------------------------------------
{
  const shapeBefore = await snapshot(db);
  await applyFile(db, join(root, 'supabase/migrations', MIGRATION));
  const after = await snapshot(db);
  const changed = [...shapeBefore.keys()].filter((s) => after.has(s)
    && ['definition', 'acl', 'prosecdef'].some((k) => after.get(s)[k] !== shapeBefore.get(s)[k])).sort();
  const aclChanged = CHANGED.filter((s) => ['acl', 'prosecdef', 'service_x', 'page_x', 'api_x']
    .some((k) => after.get(s)[k] !== shapeBefore.get(s)[k]));
  const added = [...after.keys()].filter((s) => !shapeBefore.has(s));
  if (JSON.stringify(changed) !== JSON.stringify([...CHANGED].sort()) || aclChanged.length || added.length) {
    fail('la migracion cambio otra cosa', { changed, aclChanged, added });
  }
  const create = after.get('create_bulk_send_v1(jsonb,jsonb)');
  if (!create.service_x || create.page_x || create.api_x || !create.prosecdef) {
    fail('create_bulk_send_v1: solo service_role', create);
  }
  const view = after.get('_bulk_send_view(uuid)');
  if (view.service_x || view.page_x || view.api_x) fail('_bulk_send_view: de nadie', view);
  const column = one(await sql(`select a.attnotnull, pg_get_expr(d.adbin, d.adrelid) as def
      from pg_attribute a left join pg_attrdef d on d.adrelid = a.attrelid and d.adnum = a.attnum
      where a.attrelid = 'public.bulk_sends'::regclass and a.attname = 'audience'`), 'la columna');
  if (!column.attnotnull || !String(column.def).includes('prospectos')) fail('la columna', column);
  try {
    await applyFile(db, join(root, 'supabase/migrations', MIGRATION));
    fail('correrla dos veces tendria que abortar');
  } catch (error) {
    if (error.message !== 'bulk_send_audience_already_applied') fail('la segunda corrida', error.message);
    await db.exec('rollback');
  }
  results.forma = { redefinidas: changed.length, nuevas: added.length };
}

// ---------------------------------------------------------------------------
// 1. Lo que ya existia queda en prospectos.
// ---------------------------------------------------------------------------
{
  const view = await bridge('read_bulk_send_v1', INSTANCE, before.send_id);
  if (view.audience !== 'prospectos') fail('el borrador de antes', view.audience);
  results.existente = view.audience;
}

// ---------------------------------------------------------------------------
// 2 y 4. Sin audience, prospectos; con compradoras, compradoras; las lecturas la muestran.
// ---------------------------------------------------------------------------
{
  const plain = await bridge('create_bulk_send_v1', INSTANCE, draft());
  const explicit = await bridge('create_bulk_send_v1', INSTANCE, draft({ audience: 'prospectos' }));
  const buyers = await bridge('create_bulk_send_v1', INSTANCE, draft({ audience: 'compradoras' }));
  const nulled = await bridge('create_bulk_send_v1', INSTANCE, draft({ audience: null }));
  for (const created of [plain, explicit, buyers, nulled]) if (created.ok !== true) fail('crear', created);
  const audienceOf = async (id) => (await bridge('read_bulk_send_v1', INSTANCE, id)).audience;
  const got = {
    sin: await audienceOf(plain.send_id), prospectos: await audienceOf(explicit.send_id),
    compradoras: await audienceOf(buyers.send_id), nulo: await audienceOf(nulled.send_id),
  };
  if (JSON.stringify(got) !== JSON.stringify(
    { sin: 'prospectos', prospectos: 'prospectos', compradoras: 'compradoras', nulo: 'prospectos' })) {
    fail('la audiencia del borrador', got);
  }
  const stored = one(await sql('select audience from public.bulk_sends where id = $1', [buyers.send_id]), 'fila');
  if (stored.audience !== 'compradoras') fail('la columna guarda compradoras', stored);
  const listed = await bridge('read_bulk_sends_v1', INSTANCE, 10);
  const byId = Object.fromEntries(listed.map((v) => [v.send_id, v.audience]));
  if (byId[buyers.send_id] !== 'compradoras' || byId[plain.send_id] !== 'prospectos') fail('el listado', byId);
  results.borradores = got;
}

// ---------------------------------------------------------------------------
// 3. Lo que no es de los dos, rechazado.
// ---------------------------------------------------------------------------
{
  const rejected = {};
  for (const [label, value] of [['otro_texto', 'todas'], ['mayusculas', 'Compradoras'], ['numero', 1],
    ['lista', ['compradoras']], ['vacio', '']]) {
    rejected[label] = await errorOf(() => rpc('create_bulk_send_v1', INSTANCE, draft({ audience: value })),
      'service_role');
    if (rejected[label] !== 'bulk_send_invalid') fail(`audience ${label}`, rejected[label]);
  }
  const direct = await errorOf(() => sql(`insert into public.bulk_sends (tenant_ref, ally_ref, template_name,
      template_language, scheduled_at, created_by, audience)
    values ('lancemos', 'att1', 'x', 'es', now(), 'automation_expert', 'todas')`));
  if (!direct.includes('bulk_sends_audience_check')) fail('la tabla acepta otro valor', direct);
  results.rechazados = Object.keys(rejected).length + 1;
}

console.log(JSON.stringify({ ok: true, ...results }));
