// El borrador de una solicitud de plantilla acepta encabezado_medio (migracion 20261211300000,
// template-header-media-v1 §10, G1-17 E5), sobre la cadena completa de migraciones.
//
// Contrato: docs/contracts/template-header-media-v1.md (§10).
//
// Prueba, con un rojo por pieza:
//   0. la forma: cambia solo public._meta_template_draft_is_valid(jsonb), sin agregar ni sacar funciones ni
//      cambiar permisos o atributos; sigue sin execute para la API; correrla dos veces aborta;
//   1. antes de la migracion un borrador con encabezado_medio no vale (el rojo); despues vale, y todo borrador
//      que valia (sin encabezado, con el de texto) sigue valiendo;
//   2. encabezado_medio tiene que ser un uuid canonico en minusculas, en texto, y nunca junto con encabezado;
//   3. el CHECK de meta_template_requests.draft usa la funcion nueva: guardar por la RPC del agente un
//      borrador con encabezado_medio entra, y uno con los dos encabezados no (22023).
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { PGlite } from '@electric-sql/pglite';
import { buildWorld, expectError, fail, root, sameSet } from './validate_flow_engine_motor_v1.mjs';

const MIGRATION = '20261211300000_meta_template_request_media_header_v1.sql';
const FN = '_meta_template_draft_is_valid(jsonb)';
const results = {};
const names = readdirSync(join(root, 'supabase/migrations')).filter((n) => n.endsWith('.sql')).sort();
const position = names.indexOf(MIGRATION);
if (position < 0) fail(`falta la migracion ${MIGRATION}`);
// Ya no es la ultima: la siguen las dos del mismo movil en dos formas (20261219100000 y 20261219200000, 1.54.3),
// que no tocan el borrador de una solicitud de plantilla.
if (JSON.stringify(names.slice(position + 1)) !== JSON.stringify([
  '20261219100000_followup_acceptance_keeps_foreign_conversation_pointer_v1.sql',
  '20261219200000_flow_engine_native_identity_by_phone_variants_v1.sql',
    // El flujo pone la etiqueta que se elija (20261222100000, flow-chosen-labels-v1).
    '20261222100000_flow_chosen_labels_v1.sql',
    // Los carritos que quedaban sin mensaje (20261223200000, DAN-265).
    '20261223200000_carts_left_without_message_v1.sql'])) {
  fail(`despues de ${MIGRATION} van solo las del mismo movil en dos formas`, names.slice(position + 1));
}

const MEDIA = '3f2a9c1e-5b7d-4e8f-9a0b-1c2d3e4f5a6b';
const BASE = {
  nombre: 'att1_bienvenida_video_01', idioma: 'es_MX', categoria: 'MARKETING',
  cuerpo: 'Hola {{1}}, te dejo el video de bienvenida.', variables: ['nombre'], botones: [],
};
const CASES = [
  ['sin encabezado', BASE, true, true],
  ['con encabezado de texto', { ...BASE, encabezado: 'Bienvenida' }, true, true],
  ['con encabezado_medio', { ...BASE, encabezado_medio: MEDIA }, false, true],
  ['con los dos', { ...BASE, encabezado: 'Bienvenida', encabezado_medio: MEDIA }, false, false],
  ['uuid en mayusculas', { ...BASE, encabezado_medio: MEDIA.toUpperCase() }, false, false],
  ['uuid sin guiones', { ...BASE, encabezado_medio: MEDIA.replaceAll('-', '') }, false, false],
  ['no es texto', { ...BASE, encabezado_medio: 7 }, false, false],
  ['vacio', { ...BASE, encabezado_medio: '' }, false, false],
  ['otra clave', { ...BASE, encabezado_imagen: MEDIA }, false, false],
];

const applyFile = async (db, file) => db.exec(readFileSync(file, 'utf8').replace(
  /create extension if not exists pgcrypto;/gi, '-- pgcrypto is built into PGlite'));
const snapshot = async (db) => new Map((await db.query(`
  select p.oid::regprocedure::text as signature, pg_get_functiondef(p.oid) as definition,
         coalesce(p.proacl::text, '') as acl, p.prosecdef, p.provolatile, p.proowner,
         has_function_privilege('anon', p.oid, 'execute')
           or has_function_privilege('authenticated', p.oid, 'execute') as api_x
  from pg_proc p where p.pronamespace = 'public'::regnamespace and p.prokind = 'f'
`)).rows.map((row) => [row.signature, row]));
const valid = async (db, draft) => (await db.query(
  `select public._meta_template_draft_is_valid($1::jsonb) as ok`, [JSON.stringify(draft)])).rows[0].ok;

// ---------------------------------------------------------------------------
// 0 y 1. La forma, y el antes y el despues de cada caso.
// ---------------------------------------------------------------------------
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
  const antes = {};
  for (const [label, draft, expected] of CASES) {
    antes[label] = await valid(db, draft);
    if (antes[label] !== expected) fail(`antes de la migracion, ${label}`, antes[label]);
  }
  await applyFile(db, join(root, 'supabase/migrations', MIGRATION));
  const after = await snapshot(db);
  const changed = [...before.keys()].filter((s) => after.has(s) && after.get(s).definition !== before.get(s).definition);
  const added = [...after.keys()].filter((s) => !before.has(s));
  const removed = [...before.keys()].filter((s) => !after.has(s));
  const attributes = [...before.keys()].filter((s) => after.has(s)
    && ['acl', 'prosecdef', 'provolatile', 'proowner', 'api_x'].some((k) => after.get(s)[k] !== before.get(s)[k]));
  if (!sameSet(changed, [FN]) || added.length !== 0 || removed.length !== 0 || attributes.length !== 0) {
    fail('la migracion cambio otra cosa', { changed, added, removed, attributes });
  }
  if (after.get(FN).api_x || after.get(FN).prosecdef) fail('la funcion sigue siendo interna de nadie', after.get(FN));
  const despues = {};
  for (const [label, draft, , expected] of CASES) {
    despues[label] = await valid(db, draft);
    if (despues[label] !== expected) fail(`despues de la migracion, ${label}`, despues[label]);
  }
  let error = null;
  try {
    await applyFile(db, join(root, 'supabase/migrations', MIGRATION));
  } catch (caught) {
    error = caught;
  }
  if (error?.message !== 'meta_template_request_media_header_already_applied') {
    fail('correrla dos veces tendria que abortar', error?.message ?? 'paso');
  }
  await db.exec('rollback').catch(() => {});
  results.forma = { cambiadas: changed };
  results.casos = Object.fromEntries(CASES.map(([label]) => [label, { antes: antes[label], despues: despues[label] }]));
  await db.close();
}

// ---------------------------------------------------------------------------
// 3. El CHECK de la tabla, por la RPC del agente.
// ---------------------------------------------------------------------------
{
  const world = await buildWorld();
  const { db, INSTANCE, rpc } = world;
  const agent = async (run) => {
    // Un error deja la transaccion de expectError abortada: su rollback deshace tambien el set role.
    await db.exec('set role automation_expert_change');
    const out = await run();
    await db.exec('reset role');
    return out;
  };
  const save = (draft) => agent(() => rpc('save_meta_template_request_draft_v1', INSTANCE, null, null, draft,
    'avisar con un video de bienvenida', null, null, 'U0123456789'));
  const saved = await save({ ...BASE, encabezado_medio: MEDIA });
  if (saved?.ok !== true) fail('guardar un borrador con encabezado_medio', saved);
  const row = (await db.query('select draft from public.meta_template_requests where id = $1',
    [saved.request_id])).rows[0];
  if (row?.draft?.encabezado_medio !== MEDIA) fail('el borrador guardado lleva el medio', row);
  await expectError(db, 'los dos encabezados', () => save({ ...BASE, nombre: 'att1_bienvenida_video_02',
    encabezado: 'Hola', encabezado_medio: MEDIA }), { code: '22023' });
  results.tabla = { guardado: 'con encabezado_medio', los_dos: '22023' };
  await db.close();
}

console.log(JSON.stringify(results, null, 2));
console.log('meta_template_request_media_header: ok');
