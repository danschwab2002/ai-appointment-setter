// La oferta nueva que suma el Automation Expert (migracion 20261210100000, instance-offer-additions-v1, E-684,
// G1-06 E2), con las RPC reales sobre la cadena completa de migraciones.
// Contrato: docs/contracts/instance-offer-additions-v1.md.
//
// Prueba, con un rojo por pieza:
//   0. la forma: agrega exactamente sus funciones y sus dos tablas, no cambia ninguna otra funcion; las cuatro
//      del AE las ejecuta solo automation_expert_change, la del bridge (resolve_..._v2) solo service_role, y
//      nadie mas (ni flow_change_approver: publicar es de E4); las tablas con RLS y sin permisos para la API;
//      correrla dos veces aborta (55000);
//   1. proponer: guardar, rehacer, revision vieja, codigo inmutable, una oferta sin la forma (22023), el codigo,
//      la landing y la pagina tomados por otra viva, el tope de cinco abiertas;
//   2. validar: con bloqueos queda borrador y sin huella; con otra lectura de Hotmart no valida; sin bloqueos,
//      validada 24 h; validar dos veces; la huella cambia al rehacer; el vencimiento a las 24 h libera el codigo;
//   3. listar y obtener: taken trae las vivas, el agente no ve ningun ID de Slack, P0002 y otra instancia;
//      automation_expert_change no lee la tabla ni la publica, ni llama a la lectura del bridge;
//   4. la lectura del bridge: el binding activo y solo las publicadas de ese binding, en orden de publicacion;
//   5. los disparadores: contenido congelado desde validada, recorrido invalido, permanente, solo agregar.
//
// La oferta es la de la captura real de Hotmart de ATT1 del 2026-12-10 (si2c5i2i, 47 USD, PAY_IN_FULL; la
// misma que usa tests/test_instance_offer_additions.py), con la pagina en un dominio de una oferta declarada.
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { PGlite } from '@electric-sql/pglite';
import { buildWorld, expectError, fail, one, root, sameSet } from './validate_flow_engine_motor_v1.mjs';

export const MIGRATION = '20261210100000_instance_offer_additions_v1.sql';

const AE_FUNCTIONS = [
  'save_instance_offer_addition_draft_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)',
  'record_instance_offer_addition_validation_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)',
  'get_instance_offer_addition_v1(jsonb,uuid)',
  'list_instance_offer_additions_v1(jsonb,boolean,integer)',
];
const BRIDGE_FUNCTIONS = ['resolve_commercial_ally_runtime_binding_v2(text,text,integer)'];
const INTERNAL_FUNCTIONS = [
  '_instance_offer_addition_offer_is_valid(jsonb)',
  '_instance_offer_addition_findings_are_valid(jsonb)',
  'reject_instance_offer_addition_mutation()',
  'validate_instance_offer_addition_change()',
  '_instance_offer_addition_event(instance_offer_additions,text,text,text,text,jsonb)',
  '_instance_offer_addition_fingerprint(instance_offer_additions)',
  '_instance_offer_addition_expire_if_due(instance_offer_additions)',
  '_instance_offer_additions_expire_due(text,text)',
  '_instance_offer_addition_view(instance_offer_additions)',
  '_instance_offer_additions_open(text,text)',
];
const ALL_FUNCTIONS = [...AE_FUNCTIONS, ...BRIDGE_FUNCTIONS, ...INTERNAL_FUNCTIONS];

const snapshot = async (db) => new Map((await db.query(`
  select p.oid::regprocedure::text as signature, pg_get_functiondef(p.oid) as definition,
         coalesce(p.proacl::text, '') as acl
  from pg_proc p where p.pronamespace = 'public'::regnamespace and p.prokind = 'f'
`)).rows.map((row) => [row.signature.replace(/^public\./, '').replace(/ /g, ''), row]));
const tables = async (db) => (await db.query(`select c.relname from pg_class c
  where c.relnamespace = 'public'::regnamespace and c.relkind = 'r' order by 1`)).rows.map((row) => row.relname);

// ---------------------------------------------------------------------------
// 0. La forma.
// ---------------------------------------------------------------------------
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
const applyFile = async (db, file) => db.exec(readFileSync(file, 'utf8').replace(
  /create extension if not exists pgcrypto;/gi, '-- pgcrypto is built into PGlite'));
await applyFile(shapeDb, join(root, 'supabase/baseline/20260803_public_schema.sql'));
for (const name of names.slice(0, position)) await applyFile(shapeDb, join(root, 'supabase/migrations', name));
const before = await snapshot(shapeDb);
const tablesBefore = await tables(shapeDb);
const target = join(root, 'supabase/migrations', MIGRATION);
await applyFile(shapeDb, target);
const after = await snapshot(shapeDb);
{
  const added = [...after.keys()].filter((signature) => !before.has(signature));
  const removed = [...before.keys()].filter((signature) => !after.has(signature));
  const changed = [...before.keys()].filter((signature) => after.has(signature)
    && (after.get(signature).definition !== before.get(signature).definition
        || after.get(signature).acl !== before.get(signature).acl));
  if (!sameSet(added, ALL_FUNCTIONS) || removed.length !== 0 || changed.length !== 0) {
    fail('la migracion cambio otra cosa', { added, removed, changed });
  }
  const newTables = (await tables(shapeDb)).filter((table) => !tablesBefore.includes(table));
  if (!sameSet(newTables, ['instance_offer_additions', 'instance_offer_addition_events'])) fail('las tablas', newTables);
  const can = async (role, signature) => one((await shapeDb.query(
    `select has_function_privilege($1, to_regprocedure('public.${signature}'), 'execute') as x`, [role])).rows,
  role).x;
  const roles = ['automation_expert_change', 'flow_change_approver', 'service_role', 'anon', 'authenticated'];
  for (const signature of ALL_FUNCTIONS) {
    const allowed = [];
    for (const role of roles) if (await can(role, signature)) allowed.push(role);
    let expected = [];
    if (AE_FUNCTIONS.includes(signature)) expected = ['automation_expert_change'];
    if (BRIDGE_FUNCTIONS.includes(signature)) expected = ['service_role'];
    if (!sameSet(allowed, expected)) fail(`los permisos de ${signature}`, allowed);
  }
  const definers = (await shapeDb.query(`select p.oid::regprocedure::text sig, prosecdef,
      coalesce(array_to_string(proconfig, ','), '') config
    from pg_proc p where p.pronamespace = 'public'::regnamespace
      and (p.proname like '%instance_offer_addition%' or p.proname = 'resolve_commercial_ally_runtime_binding_v2')`)).rows;
  if (definers.length !== ALL_FUNCTIONS.length) fail('las funciones de ofertas', definers.map((row) => row.sig));
  for (const row of definers) {
    const signature = row.sig.replace(/^public\./, '').replace(/ /g, '');
    const publicOne = AE_FUNCTIONS.includes(signature) || BRIDGE_FUNCTIONS.includes(signature);
    if (row.prosecdef !== publicOne) fail(`security definer solo las publicas: ${signature}`, row);
    if (!row.config.includes('search_path=')) fail(`search_path fijo: ${signature}`, row);
  }
  const tableAcl = (await shapeDb.query(`select c.relname, c.relrowsecurity,
      has_table_privilege('anon', c.oid, 'select') a, has_table_privilege('authenticated', c.oid, 'select') u,
      has_table_privilege('service_role', c.oid, 'select') s,
      has_table_privilege('automation_expert_change', c.oid, 'select') x,
      has_table_privilege('flow_change_approver', c.oid, 'select') f
    from pg_class c where c.oid in ('public.instance_offer_additions'::regclass,
      'public.instance_offer_addition_events'::regclass)`)).rows;
  if (tableAcl.length !== 2) fail('las dos tablas', tableAcl);
  for (const row of tableAcl) {
    if (!row.relrowsecurity || row.a || row.u || row.s || row.x || row.f) fail('las tablas, sin permisos y con RLS', row);
  }
  await expectError(shapeDb, 'correr la migracion dos veces', () => applyFile(shapeDb, target),
    { code: '55000', message: 'instance_offer_additions_already_applied' });
}
await shapeDb.close();

// ---------------------------------------------------------------------------
// El mundo: ATT1, con la cadena entera.
// ---------------------------------------------------------------------------
const world = await buildWorld();
const { db, A, INSTANCE, rpc } = world;
const sql = async (text, params = []) => (await db.query(text, params)).rows;
const AE = 'U0123456789';
const APPROVER = 'U0AAAAAAAA1';
const later = async () => db.exec('select pg_sleep(0.01)');
const as = async (role, run) => {
  await later();
  // Sin finally, como las campanas: dentro de expectError el rollback deshace el set role.
  await db.exec(`set role ${role}`);
  const out = await run();
  await db.exec('reset role');
  return out;
};
const agent = (run) => as('automation_expert_change', run);
const shift = async (text, params) => {
  await db.exec('set session_replication_role = replica');
  await sql(text, params);
  await db.exec('set session_replication_role = origin');
};
const row = async (id) => one(await sql('select * from public.instance_offer_additions where id = $1', [id]), 'fila');

// La captura real de Hotmart (si2c5i2i) y la pagina en el dominio de gopi6lh7.
const CAPTURE = JSON.parse(readFileSync(join(root, 'tests/fixtures/hotmart_api_product_offers_att1_20261210.json'),
  'utf8')).respuestas['200'].items;
const SI2 = CAPTURE.find((item) => item.code === 'si2c5i2i');
if (!SI2) fail('la captura no trae si2c5i2i');
const HUELLA = 'a'.repeat(64);
const OFFER = (overrides = {}, hotmart = {}) => ({
  producto: null, funnel_ref: A.funnel, binding_version: A.bindingVersion, codigo: SI2.code,
  site: 'metodoraizana', landing_id: 'att1-prueba-ae', page_host: 'www.metodoraizana.com',
  page_path: '/att1/prueba-ae', origen: 'otro',
  hotmart: { producto_id: 5071808, nombre: SI2.name, precio: String(SI2.price.value), moneda: SI2.price.currency_code,
    modo_de_pago: SI2.payment_mode, leido_en: '2026-12-10T02:55:00Z', huella: HUELLA, ...hotmart },
  ...overrides,
});
const other = (n) => OFFER({ codigo: `otra${n}xx`, landing_id: `otra-${n}`, page_path: `/att1/otra-${n}` });
const VALIDATOR = { contract: 'instance-offer-additions-v1', rules_version: 1, product_version: 'v1.49.0',
  git_sha: 'c679a97' };
const CLEAN = { blocks: [], warnings: [] };
const WARNED = { blocks: [], warnings: [{ code: 'precio_distinto_del_producto', field: 'codigo_oferta' }] };
const save = (offer, extra = {}) => agent(() => rpc('save_instance_offer_addition_draft_v1', INSTANCE, extra.id ?? null,
  extra.revision ?? null, offer, extra.warnings ?? [], extra.purpose ?? 'Sumar la oferta de prueba', AE));
const record = (id, revision, result = CLEAN, sha = HUELLA) => agent(() => rpc(
  'record_instance_offer_addition_validation_v1', INSTANCE, id, revision, VALIDATOR, result, sha, AE));
const list = (onlyOpen = true, limit = 50) => agent(() => rpc('list_instance_offer_additions_v1', INSTANCE, onlyOpen,
  limit));

// 1. Proponer.
let si2Id;
{
  const saved = await save(OFFER());
  if (!saved.ok || saved.status !== 'borrador' || saved.revision !== 1) fail('guardar', saved);
  si2Id = saved.addition_id;
  const stored = await row(si2Id);
  if (stored.offer_code !== 'si2c5i2i' || stored.currency !== 'USD' || Number(stored.price) !== 47
      || stored.payment_mode !== 'PAY_IN_FULL' || Number(stored.hotmart_product_id) !== 5071808
      || stored.reading_sha !== HUELLA || stored.funnel_ref !== A.funnel
      || stored.binding_version !== A.bindingVersion || stored.product_key !== null) fail('lo que guarda la fila', stored);
  const redo = await save(OFFER({ origen: 'pauta' }), { id: si2Id, revision: 1 });
  if (!redo.ok || redo.revision !== 2) fail('rehacer', redo);
  const stale = await save(OFFER(), { id: si2Id, revision: 1 });
  if (stale.ok || stale.reason_code !== 'instance_offer_revision_mismatch') fail('la revision vieja', stale);
  const code = await save(OFFER({ codigo: '42urk6fc' }), { id: si2Id, revision: 2 });
  if (code.ok || code.reason_code !== 'instance_offer_code_is_immutable') fail('el codigo no cambia', code);
  for (const [label, offer] of [
    ['una clave de mas', { ...OFFER(), precio: '47' }],
    ['un codigo con guion', OFFER({ codigo: 'si2-c5i2i' })],
    ['un origen que no existe', OFFER({ origen: 'webinar' })],
    ['una ruta sin barra', OFFER({ page_path: 'att1/prueba' })],
    ['un host con mayusculas', OFFER({ page_host: 'WWW.metodoraizana.com' })],
    ['el precio como numero', OFFER({}, { precio: 47 })],
    ['un precio en cero', OFFER({}, { precio: '0' })],
    ['cuotas', OFFER({}, { modo_de_pago: 'INSTALLMENTS' })],
    ['una moneda en minusculas', OFFER({}, { moneda: 'usd' })],
    ['una huella corta', OFFER({}, { huella: 'abc' })],
    ['una lectura sin hora', OFFER({}, { leido_en: '2026-12-10' })],
  ]) {
    await expectError(db, label, () => save(offer), { code: '22023', message: 'instance_offer_invalid' });
  }
  await expectError(db, 'advertencias sin la forma', () => save(other(9), { warnings: [{ code: 'Mal Codigo' }] }),
    { code: '22023', message: 'instance_offer_warnings_invalid' });
  await expectError(db, 'el id sin la revision', () => save(OFFER(), { id: si2Id }),
    { code: '22023', message: 'instance_offer_redo_invalid' });
  await expectError(db, 'un pedido de otro', () => agent(() => rpc('save_instance_offer_addition_draft_v1', INSTANCE,
    null, null, other(8), [], 'Sumar', 'nadie')), { code: '22023', message: 'flow_store_actor_invalid' });

  // Lo tomado por otra viva.
  const sameCode = await save(OFFER({ landing_id: 'otra-landing', page_path: '/att1/otra-landing' }));
  if (sameCode.ok || sameCode.reason_code !== 'instance_offer_code_taken') fail('el codigo tomado', sameCode);
  const sameLanding = await save(OFFER({ codigo: 'otra0xxx', page_path: '/att1/otra-pagina' }));
  if (sameLanding.ok || sameLanding.reason_code !== 'instance_offer_landing_taken') fail('la landing tomada', sameLanding);
  const samePage = await save(OFFER({ codigo: 'otra0xxx', landing_id: 'otra-landing' }));
  if (samePage.ok || samePage.reason_code !== 'instance_offer_page_taken') fail('la pagina tomada', samePage);

  // El tope: cinco abiertas.
  for (const n of [1, 2, 3, 4]) {
    const saved2 = await save(other(n));
    if (!saved2.ok) fail(`guardar otra${n}`, saved2);
  }
  const limit = await save(other(5));
  if (limit.ok || limit.reason_code !== 'instance_offer_open_limit' || limit.open !== 5) fail('el tope', limit);
}

// 2. Validar.
let si2Fingerprint;
{
  const blocked = await record(si2Id, 2, { blocks: [{ code: 'oferta_ya_declarada', field: 'codigo_oferta' }],
    warnings: [] });
  if (!blocked.ok || blocked.status !== 'borrador' || blocked.blocks !== 1) fail('con bloqueos', blocked);
  if ((await row(si2Id)).fingerprint !== null) fail('con bloqueos no hay huella');
  const changed = await record(si2Id, 2, CLEAN, 'b'.repeat(64));
  if (changed.ok || changed.reason_code !== 'instance_offer_reading_changed') fail('otra lectura de Hotmart', changed);
  await expectError(db, 'un resultado sin la forma', () => record(si2Id, 2, { blocks: [{ code: 'Precio 47' }],
    warnings: [] }), { code: '22023', message: 'instance_offer_result_invalid' });
  await expectError(db, 'otro contrato', () => agent(() => rpc('record_instance_offer_addition_validation_v1',
    INSTANCE, si2Id, 2, { ...VALIDATOR, contract: 'product-card-v1' }, CLEAN, HUELLA, AE)),
  { code: '22023', message: 'instance_offer_validator_invalid' });

  const recorded = await record(si2Id, 2, WARNED);
  if (!recorded.ok || recorded.status !== 'validada' || !/^[0-9a-f]{64}$/.test(recorded.fingerprint)) fail('validar', recorded);
  si2Fingerprint = recorded.fingerprint;
  const frozen = await row(si2Id);
  if ((new Date(frozen.expires_at) - new Date(frozen.validated_at)) / 3_600_000 !== 24) fail('24 h', frozen);
  if (JSON.stringify(frozen.warnings) !== JSON.stringify(WARNED.warnings)) fail('las advertencias de la validacion', frozen);
  const again = await record(si2Id, 2);
  if (again.ok || again.reason_code !== 'instance_offer_not_draft') fail('validar dos veces', again);

  // Rehacer una validada le saca la huella; validarla de nuevo da otra (la revision entra en la huella).
  const o1 = (await list(true)).additions.find((addition) => addition.codigo === 'otra1xx');
  const v1 = await record(o1.addition_id, 1);
  if (v1.status !== 'validada') fail('validar otra1', v1);
  const redone = await save(other(1), { id: o1.addition_id, revision: 1, purpose: 'Otra vuelta' });
  if (!redone.ok || redone.status !== 'borrador' || redone.revision !== 2) fail('rehacer una validada', redone);
  const cleared = await row(o1.addition_id);
  if (cleared.fingerprint !== null || cleared.validated_at !== null || cleared.validation !== null) fail('sin huella', cleared);
  const v2 = await record(o1.addition_id, 2);
  if (v2.status !== 'validada' || v2.fingerprint === v1.fingerprint) fail('la huella nueva', { v1, v2 });

  // El vencimiento: una validada vieja pasa a vencida al tocarla, con su evento, y libera su codigo.
  const o2 = (await list(true)).additions.find((addition) => addition.codigo === 'otra2xx');
  await record(o2.addition_id, 1);
  await shift(`update public.instance_offer_additions set validated_at = now() - interval '2 days',
               expires_at = now() - interval '1 day' where id = $1`, [o2.addition_id]);
  const expired = await save(other(2), { id: o2.addition_id, revision: 1 });
  if (expired.ok || expired.reason_code !== 'instance_offer_expired') fail('vencida', expired);
  if ((await row(o2.addition_id)).status !== 'vencida') fail('queda vencida');
  const events = await sql(`select event_type, actor_kind from public.instance_offer_addition_events
    where addition_id = $1 order by created_at`, [o2.addition_id]);
  if (events.at(-1)?.event_type !== 'instance_offer_expired' || events.at(-1)?.actor_kind !== 'sistema') {
    fail('el evento del vencimiento', events);
  }
  const reproposed = await save(other(2));
  if (!reproposed.ok || reproposed.addition_id === o2.addition_id) fail('la vencida libera el codigo', reproposed);
}

// 3. Listar y obtener.
{
  const listed = await list(true);
  const codes = listed.additions.map((addition) => addition.codigo).sort();
  if (!sameSet(codes, ['si2c5i2i', 'otra1xx', 'otra2xx', 'otra3xx', 'otra4xx'])) fail('las abiertas', codes);
  if (listed.open !== 5 || listed.open_limit !== 5) fail('el conteo de abiertas', listed);
  if (!sameSet(listed.taken.map((t) => t.codigo), codes)) fail('taken: las vivas', listed.taken);
  const si2Taken = listed.taken.find((t) => t.codigo === 'si2c5i2i');
  if (si2Taken.site !== 'metodoraizana' || si2Taken.landing_id !== 'att1-prueba-ae' || si2Taken.funnel_ref !== A.funnel
      || si2Taken.page_host !== 'www.metodoraizana.com' || si2Taken.page_path !== '/att1/prueba-ae') {
    fail('taken: donde va una oferta', si2Taken);
  }
  const all = await list(false, 2);
  if (all.additions.length !== 2 || all.taken.length !== 5) fail('el tope del listado no corta taken', all);
  if ((await list(false)).additions.length !== 6) fail('todas, con la vencida');
  await expectError(db, 'un tope fuera de rango', () => list(true, 51),
    { code: '22023', message: 'instance_offer_list_parameters_invalid' });

  const shown = await agent(() => rpc('get_instance_offer_addition_v1', INSTANCE, si2Id));
  if (shown.status !== 'validada' || shown.fingerprint !== si2Fingerprint || shown.codigo !== 'si2c5i2i'
      || shown.url !== 'https://www.metodoraizana.com/att1/prueba-ae' || shown.hotmart.precio !== '47.00'
      || shown.hotmart.moneda !== 'USD' || shown.origen !== 'pauta') fail('obtener', shown);
  if (JSON.stringify(shown).includes(AE) || 'requested_by_ref' in shown || 'approved_by_slack' in shown) {
    fail('el agente no ve IDs de Slack', shown);
  }
  await expectError(db, 'una que no existe', () => agent(() => rpc('get_instance_offer_addition_v1', INSTANCE,
    '00000000-0000-4000-8000-000000000000')), { code: 'P0002', message: 'instance_offer_not_found' });
  await expectError(db, 'una instancia sin binding', () => agent(() => rpc('get_instance_offer_addition_v1',
    { ...INSTANCE, ally_ref: 'otra-aliada' }, si2Id)), { code: '22023', message: 'flow_store_instance_not_bound' });
  await expectError(db, 'el agente no lee la tabla', () => agent(() => sql(
    'select * from public.instance_offer_additions')), { code: '42501' });
  await expectError(db, 'el agente no publica', () => agent(() => sql(
    `update public.instance_offer_additions set status = 'publicada' where id = $1`, [si2Id])), { code: '42501' });
  await expectError(db, 'el agente no llama a la lectura del bridge', () => agent(() => rpc(
    'resolve_commercial_ally_runtime_binding_v2', A.tenant, A.funnel, A.bindingVersion)), { code: '42501' });
  await expectError(db, 'un aprobador tampoco publica desde aca', () => as('flow_change_approver', () => sql(
    `update public.instance_offer_additions set status = 'publicada' where id = $1`, [si2Id])), { code: '42501' });
}

// 4. La lectura del bridge.
const v2 = () => as('service_role', () => rpc('resolve_commercial_ally_runtime_binding_v2', A.tenant, A.funnel,
  A.bindingVersion));
{
  const empty = await v2();
  const binding = one(await sql(`select to_jsonb(b) j from public.commercial_ally_runtime_bindings b
    where tenant_ref = $1 and funnel_ref = $2 and binding_version = $3 and status = 'active'`,
  [A.tenant, A.funnel, A.bindingVersion]), 'binding').j;
  if (JSON.stringify(empty.binding) !== JSON.stringify(binding) || empty.sumadas.length !== 0) {
    fail('la v2 sin sumadas: la fila del binding, igual a la v1', empty);
  }
  // Publicar es de E4: aca se publica a mano para probar la lectura, primero otra3 y despues si2.
  const o3 = (await list(true)).additions.find((addition) => addition.codigo === 'otra3xx');
  await record(o3.addition_id, 1);
  for (const id of [o3.addition_id, si2Id]) {
    await later();
    await sql(`update public.instance_offer_additions set status = 'publicada', approved_at = clock_timestamp(),
      approved_by_slack = $2 where id = $1`, [id, APPROVER]);
  }
  const read = await v2();
  if (JSON.stringify(read.sumadas.map((s) => s.codigo)) !== JSON.stringify(['otra3xx', 'si2c5i2i'])) {
    fail('la v2: solo las publicadas, en el orden en que se publicaron', read.sumadas);
  }
  const si2 = read.sumadas[1];
  if (si2.site !== 'metodoraizana' || si2.landing_id !== 'att1-prueba-ae' || si2.page_path !== '/att1/prueba-ae'
      || si2.page_host !== 'www.metodoraizana.com') fail('la v2: donde va la sumada', si2);
  const otherVersion = await as('service_role', () => rpc('resolve_commercial_ally_runtime_binding_v2', A.tenant,
    A.funnel, A.bindingVersion + 1));
  if (otherVersion.binding !== null || otherVersion.sumadas.length !== 0) fail('la v2 de otro binding', otherVersion);
  // La v1 no cambia (sin set role: en PGlite service_role no salta el RLS de la tabla, en Supabase si).
  const v1 = await sql('select * from public.resolve_commercial_ally_runtime_binding($1,$2,$3)',
    [A.tenant, A.funnel, A.bindingVersion]);
  if (v1.length !== 1 || v1[0].offer_code !== binding.offer_code) fail('la v1', v1);
}

// 5. Los disparadores.
{
  await expectError(db, 'el contenido congelado', () => sql(
    `update public.instance_offer_additions set purpose = 'otra cosa' where id = $1`, [si2Id]),
  { code: '55000', message: 'instance_offer_frozen' });
  await expectError(db, 'la aprobacion congelada', () => sql(
    `update public.instance_offer_additions set approved_by_slack = 'U0BBBBBBBB2' where id = $1`, [si2Id]),
  { code: '55000', message: 'instance_offer_frozen' });
  await expectError(db, 'un recorrido invalido', () => sql(
    `update public.instance_offer_additions set status = 'borrador' where id = $1`, [si2Id]),
  { code: '23514', message: 'instance_offer_transition_invalid' });
  await expectError(db, 'la identidad', () => sql(
    `update public.instance_offer_additions set tenant_ref = 'otra' where id = $1`, [si2Id]),
  { code: '55000', message: 'instance_offer_identity_is_immutable' });
  await expectError(db, 'no se borra', () => sql('delete from public.instance_offer_additions where id = $1', [si2Id]),
    { code: '55000', message: 'instance_offer_addition_is_permanent' });
  await expectError(db, 'los eventos, solo agregar', () => sql(
    `delete from public.instance_offer_addition_events where addition_id = $1`, [si2Id]),
  { code: '55000', message: 'instance_offer_event_is_append_only' });
  const vencida = (await sql(`select id from public.instance_offer_additions where status = 'vencida'`))[0].id;
  await expectError(db, 'un final no se toca', () => sql(
    `update public.instance_offer_additions set status = 'borrador' where id = $1`, [vencida]),
  { code: '55000', message: 'instance_offer_frozen' });
  await expectError(db, 'retirar sin motivo', () => sql(
    `update public.instance_offer_additions set status = 'retirada', retired_at = now(), retired_by_slack = $2
     where id = $1`, [si2Id, APPROVER]), { code: '23514' });
}

await db.close();
console.log('INSTANCE_OFFER_ADDITIONS_OK');
