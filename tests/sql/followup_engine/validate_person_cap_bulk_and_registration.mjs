// El tope por persona del nativo cuenta el masivo y no toca el registro a un
// evento (migracion 20261211100000, G1-16 / H5 del mapa «G1-15 y G1-16: el
// masivo del lanzamiento y el tope por persona», 2026-12-10).
//
// Por que: el tope de 20261112230000 (E-483 C6) contaba solo los envios del
// nativo, asi que el masivo no sumaba; y cortaba sin posponer, asi que con 4
// cada 120 h a una registrada se le cerraba la confirmacion o el recordatorio.
//
// Datos: el mundo de ATT1 de validate_flow_engine_motor_v1.mjs (la cadena
// entera), el carrito de tres toques de validate_e483_native_person_cap.mjs con
// la plantilla de Maribel
// (tests/fixtures/chatwoot_message_templates_inbox_13_maribel_reconstruida_20261027.json),
// y el registro real: el formulario capturado de Maribel
// (tests/fixtures/ghl_form_maribel_20261031.json, anonimizado en el servidor)
// por admit_and_route_registration_lead_precheckout_v1, como
// validate_own_forms_registration_reminder.mjs. El masivo, con las filas que
// escribe el motor (bulk_sends, bulk_lists, bulk_list_members,
// bulk_send_recipients) y la huella real (_bulk_send_fingerprint). Personas
// sinteticas. Las horas salen del reloj de la base: nada vence solo.
//
// Prueba:
//   0. la forma: cambia solo la autorizacion nativa; nacen las dos auxiliares
//      (de nadie) y la lectura del masivo (solo service_role); correrla dos
//      veces aborta;
//   1. el masivo cuenta: con A1 ya enviado y el tope {2, 120 h}, un masivo
//      enviado o dudoso a la otra forma del movil frena A2 (tope_por_persona);
//      fallido, vetado, fuera de la ventana o de otra instancia no; rojo: con la
//      autorizacion de antes, el masivo no contaba;
//   2. el registro no se frena ni cuenta: una registrada con dos masivos en la
//      ventana recibe la confirmacion igual (rojo: antes se cerraba con
//      tope_por_persona), y su confirmacion no le suma al conteo;
//   3. la lectura del masivo: las posiciones en el tope, todas las que van, el
//      envio que se lee no se cuenta a si mismo, los permisos y los errores.
//
// Las respuestas de la lectura van a
// tests/fixtures/bulk_send_vetoes/person_cap_read_20261211.json, que lee
// tests/test_person_cap_bulk_and_registration.py (el cliente del bridge, el
// veto por tanda y la pagina). Sin --check la escribe; con --check (el de npm
// test) la compara y falla si cambio.
import { PGlite } from '@electric-sql/pglite';
import { mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { buildWorld, fail, one, root, sameSet } from './validate_flow_engine_motor_v1.mjs';

const MIGRATION = '20261211100000_person_cap_bulk_and_registration_v1.sql';
const TZ = 'timestamp with time zone';
const TAIL = `_flow_engine_authorize_native_tail(uuid,uuid,flow_engine_runs,recovery_cases,flow_controls,${TZ})`;
const FINGERPRINTS = '_person_cap_phone_fingerprints(text)';
const RECENT = `_person_cap_recent_v1(text,uuid,text,text,${TZ},uuid)`;
const READ = `read_bulk_send_person_cap_v1(jsonb,uuid,integer[],jsonb,${TZ})`;
const maribel = JSON.parse(readFileSync(join(root,
  'tests/fixtures/chatwoot_message_templates_inbox_13_maribel_reconstruida_20261027.json'), 'utf8')).message_templates[0];
const CAPTURED = JSON.parse(readFileSync(join(root, 'tests/fixtures/ghl_form_maribel_20261031.json'), 'utf8')).envios;
const results = {};
const names = readdirSync(join(root, 'supabase/migrations')).filter((n) => n.endsWith('.sql')).sort();
const position = names.indexOf(MIGRATION);
if (position < 0) fail(`falta la migracion ${MIGRATION}`);
if (JSON.stringify(names.slice(position + 1)) !== JSON.stringify(['20261211200000_template_header_media_v1.sql', '20261211300000_meta_template_request_media_header_v1.sql',
    // El mismo movil en dos formas (20261219100000 y 20261219200000, 1.54.3).
    '20261219100000_followup_acceptance_keeps_foreign_conversation_pointer_v1.sql', '20261219200000_flow_engine_native_identity_by_phone_variants_v1.sql',
    // El flujo pone la etiqueta que se elija (20261222100000, flow-chosen-labels-v1).
    '20261222100000_flow_chosen_labels_v1.sql',
    // Los carritos que quedaban sin mensaje (20261223200000, DAN-265).
    '20261223200000_carts_left_without_message_v1.sql'])) {
  fail(`despues de ${MIGRATION} va solo la del medio por plantilla`, names.slice(position + 1));
}

// ---------------------------------------------------------------------------
// 0. La forma de la migracion.
// ---------------------------------------------------------------------------
const applyFile = async (db, file) => db.exec(readFileSync(file, 'utf8').replace(
  /create extension if not exists pgcrypto;/gi, '-- pgcrypto is built into PGlite'));
const snapshot = async (db) => new Map((await db.query(`
  select p.oid::regprocedure::text as signature, pg_get_functiondef(p.oid) as definition,
         coalesce(p.proacl::text, '') as acl, p.prosecdef, p.provolatile, p.proowner,
         has_function_privilege('service_role', p.oid, 'execute') as service_x,
         has_function_privilege('anon', p.oid, 'execute')
           or has_function_privilege('authenticated', p.oid, 'execute') as api_x
  from pg_proc p where p.pronamespace = 'public'::regnamespace and p.prokind = 'f'
`)).rows.map((row) => [row.signature, row]));
const previous = {};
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
    && ['acl', 'prosecdef', 'provolatile', 'proowner'].some((k) => after.get(s)[k] !== before.get(s)[k]));
  if (!sameSet(changed, [TAIL]) || !sameSet(added, [FINGERPRINTS, RECENT, READ]) || removed.length !== 0
      || attributes.length !== 0) {
    fail('la migracion cambio otra cosa', { changed, added, removed, attributes });
  }
  if (!after.get(TAIL).definition.includes('person_cap_bulk_and_registration')
      || !after.get(TAIL).definition.includes('e483_native_person_cap: begin')) fail('la autorizacion sin la marca');
  previous[TAIL] = before.get(TAIL).definition;
  for (const helper of [FINGERPRINTS, RECENT]) {
    const fn = after.get(helper);
    if (fn.service_x || fn.api_x || fn.prosecdef) fail(`${helper} no es de nadie`, fn);
  }
  const read = after.get(READ);
  if (!read.service_x || read.api_x || !read.prosecdef) fail('la lectura del masivo es solo de service_role', read);
  const indexes = (await db.query(`select indexname from pg_indexes where indexname in
    ('bulk_list_members_phone_fingerprint', 'flow_engine_request_authorizations_contact_time')`)).rows;
  if (indexes.length !== 2) fail('los dos indices', indexes);
  let error = null;
  try {
    await applyFile(db, join(root, 'supabase/migrations', MIGRATION));
  } catch (caught) {
    error = caught;
  }
  if (error?.message !== 'person_cap_bulk_and_registration_already_applied') {
    fail('correrla dos veces tendria que abortar', error?.message ?? 'paso');
  }
  await db.exec('rollback').catch(() => {});
  results.forma = { cambiadas: changed, nuevas: added.length, lectura: 'solo service_role' };
  await db.close();
}

// ---------------------------------------------------------------------------
// El mundo.
// ---------------------------------------------------------------------------
const world = await buildWorld();
const { db, A, INSTANCE, register, cycle, versionItem, reserve, accept, cartFor, dbNow, person } = world;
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
const rolledBack = async (run) => {
  await db.exec('begin');
  try {
    return await run();
  } finally {
    await db.exec('rollback');
  }
};
const CAP = { max_sends: 2, window_hours: 120 };
const MARK_CAP = 'select * from public.mark_flow_engine_request_started_v2($1,$2,$3,$4,$5,$6::jsonb)';
const start = async (reserved, cap = CAP) => one((await db.query(MARK_CAP,
  [reserved.actionId, reserved.attempt.id, reserved.worker, reserved.lease, await dbNow(), JSON.stringify(cap)])).rows,
'arranque');
const openFlow = async (flowKey, definition) => {
  const flowId = await register(A.funnel, flowKey);
  await cycle([versionItem(flowId, A.funnel, flowKey, definition)], `v1 de ${flowKey}`);
  const proposalId = one(await sql('select proposal_id from public.flow_definitions where flow_id = $1 and version = 1',
    [flowId]), 'propuesta').proposal_id;
  const opened = JSON.parse(one(await sql('select public._flow_engine_open_native_flow($1, $2, $3)::text as r',
    [flowId, proposalId, A.timezone]), 'abrir').r);
  if (!opened.ok || opened.state !== 'cohorte') fail(`abrir ${flowKey}`, opened);
  return flowId;
};
const variantsOf = async (phone) => one(await sql('select public._whatsapp_phone_variants($1) as v', [phone]), 'formas').v;

// El masivo, con las filas que escribe el motor. members: [{phone, exclusion}]; recipients: [{position, state, ago}]
// con ago un intervalo hacia atras desde el reloj de la base.
let sendSerial = 0;
const SLACK = 'slack:U0123456789';
const makeSend = async ({ tenant = A.tenant, ally = A.ally, members, recipients = [] }) => {
  sendSerial += 1;
  const send = one(await sql(`insert into public.bulk_sends (tenant_ref, ally_ref, template_name, template_language,
      scheduled_at, created_by) values ($1, $2, $3, 'es_MX', now(), 'automation_expert') returning id`,
  [tenant, ally, maribel.name]), 'envio').id;
  const list = one(await sql(`insert into public.bulk_lists (send_id, tenant_ref, ally_ref, uploaded_by, file_sha256,
      source_kind, notice_declared, member_count, state, vetted_at)
    values ($1, $2, $3, $4, encode(sha256(convert_to($5, 'UTF8')), 'hex'), 'otra', true, $6, 'revisada', now())
    returning id`, [send, tenant, ally, SLACK, `lista-${sendSerial}`, members.length]), 'lista').id;
  for (const [index, member] of members.entries()) {
    await sql(`insert into public.bulk_list_members (list_id, position, phone, phone_fingerprint, exclusion_reason)
      values ($1, $2, $3, public._bulk_send_fingerprint('phone', $3), $4)`,
    [list, index, member.phone, member.exclusion ?? null]);
  }
  await sql(`update public.bulk_sends set list_id = $2, state = 'enviando', confirmed_by = $3, confirmed_at = now(),
      confirmed_count = $4, confirmed_health = 'verde', started_at = now() where id = $1`,
  [send, list, SLACK, members.filter((m) => !m.exclusion).length]);
  for (const recipient of recipients) {
    await sql(`insert into public.bulk_send_recipients (send_id, list_id, position, state, reserved_at, closed_at,
        chatwoot_conversation_id, chatwoot_message_id)
      values ($1, $2, $3, $4, now() - $5::interval, now() - $5::interval, $6, $7)`,
    [send, list, recipient.position, recipient.state, recipient.ago ?? '1 hour',
      recipient.state === 'enviado' ? 7000 + sendSerial : null, recipient.state === 'enviado' ? 8000 + sendSerial : null]);
  }
  return { send, list };
};

// ---------------------------------------------------------------------------
// 1. El masivo cuenta.
// ---------------------------------------------------------------------------
const send = (variables = ['nombre', 'producto']) => ({ plantilla: maribel.name, idioma: maribel.language, variables });
const CART = {
  esquema: 'setter-flujo/v1', flujo: 'carrito_tope_masivo', producto: A.funnel, estado: 'borrador',
  nombre: 'Carrito con tope y masivo', dispara: { evento: 'carrito' }, entra: { permiso: 'formulario', contesto_a: [] },
  pasos: [send(), { esperar: '1m' }, send(['nombre']), { esperar: '2m' }, send()],
  termina: { si: ['compra', 'contesta'], vence: '1d' }, horario: 'siempre',
  topes: { bolsa: 'att1-carrito-tope-masivo', por_dia: 150, total: 3000,
    repeticion: { una_por: 'persona_y_oferta', otra_despues_de: '0m' } },
  prioridad: { le_gana_a: [], no_arranca_mientras: [] },
};
const cartFlow = await openFlow('carrito_tope_masivo', CART);
// Un movil de Mexico con el 1 despues del 52: la lista del masivo lo trae en la otra forma.
const maria = await cartFor({ ...person('masivo-maria', A, '52155512350'), country: '52', iso: 'MX' });
await sql(`insert into public.flow_cohort_members (flow_id, contact_id, added_by_ref) values ($1, $2, 'dan')`,
  [cartFlow, maria.contact]);
const started = one((await asService(async () => (await db.query(
  'select * from public.admit_flow_engine_event_v1($1::jsonb, $2::jsonb)',
  [JSON.stringify(INSTANCE), JSON.stringify({
    fuente: 'hotmart', tipo: 'carrito', evento_id: maria.event, producto_ref: A.funnel, oferta: maria.offer.offer_code,
    contacto_id: maria.contact, momento: maria.cartArgs[6], chatwoot: { account_id: A.accountId, inbox_id: A.inboxId },
    destino: maria.phone,
  })])).rows)).filter((row) => row.flow_id === cartFlow), 'arranque');
if (started.outcome !== 'motor_arranco') fail('el carrito arranca', started);
const lead = { label: 'masivo-maria', chatwoot: '561' };
const actions = async () => sql(`select id, step_key, status from public.scheduled_actions
  where recovery_case_id = $1 order by created_at`, [started.recovery_case_id]);
const first = await reserve(lead, started.scheduled_action_id);
if ((await start(first)).outcome !== 'request_started') fail('A1 sale con el tope');
await accept(lead, first);
const second = (await actions()).find((row) => row.step_key === 'native_touch_2');
await sql("update public.scheduled_actions set due_at = now() - interval '1 second' where id = $1", [second.id]);
const secondReserved = await reserve(lead, second.id);
const mariaIdentity = one(await sql(`select identity_row.external_user_id from public.recovery_cases case_row
  join public.channel_identities identity_row on identity_row.id = case_row.selected_channel_identity_id
  where case_row.id = $1`, [started.recovery_case_id]), 'identidad').external_user_id;
const mariaOther = (await variantsOf(mariaIdentity)).find((v) => v !== mariaIdentity);
if (!mariaOther) fail('el movil de la prueba tiene otra forma', mariaIdentity);
const a2With = async (setup) => rolledBack(async () => {
  await setup();
  return (await start(secondReserved)).outcome;
});
const masivo = (state, extra = {}) => () => makeSend({ members: [{ phone: mariaOther }],
  recipients: [{ position: 0, state, ...extra }], ...extra });
const outcomes = {
  sin_masivo: await a2With(async () => {}),
  masivo_enviado: await a2With(masivo('enviado')),
  masivo_dudoso: await a2With(masivo('dudoso')),
  masivo_fallido: await a2With(masivo('fallido')),
  masivo_vetado: await a2With(masivo('vetado')),
  masivo_fuera_de_ventana: await a2With(masivo('enviado', { ago: '121 hours' })),
  masivo_de_otra_instancia: await a2With(masivo('enviado', { tenant: 'otra-instancia' })),
  rojo_sin_la_migracion: await a2With(async () => {
    await db.exec(previous[TAIL]);
    await masivo('enviado')();
  }),
};
const expected = {
  sin_masivo: 'request_started', masivo_enviado: 'terminado', masivo_dudoso: 'terminado',
  masivo_fallido: 'request_started', masivo_vetado: 'request_started', masivo_fuera_de_ventana: 'request_started',
  masivo_de_otra_instancia: 'request_started', rojo_sin_la_migracion: 'request_started',
};
if (JSON.stringify(outcomes) !== JSON.stringify(expected)) fail('el masivo cuenta', { outcomes, expected });
// El cierre con el masivo es el de siempre: tope_por_persona, sin autorizacion.
{
  const closed = await rolledBack(async () => {
    await masivo('enviado')();
    const row = await start(secondReserved);
    const attempt = one(await sql('select outcome, reason_code from public.followup_delivery_attempts where id = $1',
      [secondReserved.attempt.id]), 'intento');
    return { row: `${row.outcome}:${row.reason}`, attempt: `${attempt.outcome}:${attempt.reason_code}` };
  });
  if (closed.row !== 'terminado:tope_por_persona' || closed.attempt !== 'failed_before_request:tope_por_persona') {
    fail('el cierre con el masivo', closed);
  }
  results.masivo = { ...outcomes, cierre: closed.row };
}

// ---------------------------------------------------------------------------
// 2. El registro a un evento ni se frena ni cuenta.
// ---------------------------------------------------------------------------
let formSerial = 0;
const formOf = (who, submittedAt) => {
  formSerial += 1;
  const { offer } = who;
  const P = who.product ?? A;
  const id = `g116-form-${formSerial}-${who.email}`;
  const pageUrl = `https://${offer.page_host}${offer.page_path}`;
  const checkoutUrl = `https://pay.hotmart.com/${P.hotlink}?off=${offer.offer_code}&checkoutMode=10`;
  const raw = structuredClone(CAPTURED[0].raw);
  raw.id = id;
  raw.created_at = submittedAt.toISOString();
  raw.dedupe_key = `${offer.site}:${offer.offer_code}:${who.email}:${formSerial}`;
  raw.source = { ...raw.source, site: offer.site, aliado: P.brand, landing_id: offer.landing_id, page_url: pageUrl };
  raw.data.buyer = { name: who.name, email: who.email, phone: `+${who.phone}`, phone_country_code: who.country,
    phone_national: who.phone.slice(who.country.length) };
  raw.data.product = { ...raw.data.product, hotlink: P.hotlink, name: P.productName, price: Number(P.price), currency: P.currency };
  raw.data.offer = { code: offer.offer_code };
  raw.data.checkout_url = checkoutUrl;
  raw.data.checkout_country = { ...raw.data.checkout_country, iso: who.iso };
  raw.data.consent = { ...raw.data.consent, copy_version: P.copyVersion };
  const canonical = structuredClone(CAPTURED[0].canonical);
  canonical.external_submission_id = id;
  canonical.submitted_at = raw.created_at;
  canonical.dedupe_key = raw.dedupe_key;
  canonical.source = { ...canonical.source, tenant_ref: P.tenant, funnel_ref: P.funnel, landing_ref: offer.landing_id,
    page_url: pageUrl, aliado: P.brand };
  canonical.identity = { ...canonical.identity, email: who.email, phone: who.phone, phone_country_iso: who.iso };
  canonical.lead = { full_name: who.name };
  canonical.commerce = { ...canonical.commerce, product_ref: P.hotlink, product_name: P.productName,
    offer_ref: offer.offer_code, price: String(P.price), currency: P.currency, checkout_url: checkoutUrl };
  canonical.consent = { ...canonical.consent, copy_version: P.copyVersion };
  return { id, raw, canonical };
};
const EVENT = 'clase-g116';
const STEP = { plantilla: maribel.name, idioma: 'es_MX', variables: ['nombre', 'producto'] };
const CONFIRMATION = {
  esquema: 'setter-flujo/v1', flujo: 'confirmacion_g116', producto: A.funnel, nombre: 'Confirmacion de la clase',
  estado: 'borrador', dispara: { evento: 'intencion', registro: EVENT }, entra: { permiso: 'formulario', contesto_a: [] },
  pasos: [STEP], termina: { si: ['compra'], vence: '21d' }, horario: 'siempre',
  topes: { bolsa: 'att1-registro-g116', por_dia: 500, total: 5000, repeticion: { una_por: 'persona', otra_despues_de: 'nunca' } },
  prioridad: { le_gana_a: [], no_arranca_mientras: [] },
};
const confirmationFlow = await openFlow('confirmacion_g116', CONFIRMATION);
const ana = person('registro-ana', A, '52155512360');
Object.assign(ana, { country: '52', iso: 'MX', chatwoot: '562' });
ana.contact = one(await sql(`insert into public.contacts (full_name, email, phone, country_iso)
  values ($1,$2,$3,'MX') returning id`, [ana.name, ana.email, ana.phone]), 'contacto').id;
await sql(`insert into public.contact_points (contact_id, type, raw_value, normalized_value, source)
  values ($1,'email',$2,$2,'system'), ($1,'phone',$3,$3,'system')`, [ana.contact, ana.email, ana.phone]);
await sql(`insert into public.flow_cohort_members (flow_id, contact_id, added_by_ref) values ($1, $2, 'dan')`,
  [confirmationFlow, ana.contact]);
const form = formOf(ana, new Date((await dbNow()).getTime() - 60_000));
const registered = one(await asService(async () => (await db.query(
  'select * from public.admit_and_route_registration_lead_precheckout_v1($1,$2,$3,$4,$5::jsonb,$6::jsonb,$7,$8)',
  [A.tenant, A.funnel, A.bindingVersion, form.id, JSON.stringify(form.raw), JSON.stringify(form.canonical), EVENT, null]))
  .rows), 'registro');
const cell = one(registered.flujos.filter((f) => f.flow_id === confirmationFlow), 'fila del flujo');
if (cell.outcome !== 'motor_arranco') fail('el registro abre la confirmacion', registered);
const anaCase = one(await sql('select context, contact_id from public.recovery_cases where id = $1',
  [cell.recovery_case_id]), 'caso del registro');
// El caso lo marca la base real (20261127500000): es lo que mira el tope.
if (anaCase.context?.registration_event !== EVENT) fail('el caso de registro lleva registration_event', anaCase.context);
const anaFirst = one(await sql('select id from public.scheduled_actions where recovery_case_id = $1',
  [cell.recovery_case_id]), 'confirmacion').id;
const confirmation = await reserve(ana, anaFirst);
const anaPhone = one(await sql(`select identity_row.external_user_id from public.recovery_cases case_row
  join public.channel_identities identity_row on identity_row.id = case_row.selected_channel_identity_id
  where case_row.id = $1`, [cell.recovery_case_id]), 'identidad').external_user_id;
const twoBulk = async () => {
  await makeSend({ members: [{ phone: anaPhone }], recipients: [{ position: 0, state: 'enviado' }] });
  await makeSend({ members: [{ phone: anaPhone }], recipients: [{ position: 0, state: 'enviado' }] });
};
const registration = {
  con_dos_masivos: await rolledBack(async () => {
    await twoBulk();
    return (await start(confirmation)).outcome;
  }),
  rojo_sin_la_migracion: await rolledBack(async () => {
    await db.exec(previous[TAIL]);
    await twoBulk();
    // Antes, los dos masivos no contaban: para ver el freno al registro hacen falta dos envios nativos.
    for (let i = 0; i < 2; i += 1) {
      await sql(`insert into public.flow_engine_request_authorizations (flow_id, version, pool, legacy_scope_key,
          action_id, attempt_id, contact_id, local_budget_date, flow_generation, authorized_at)
        values ($1, 1, 'att1-carrito-tope-masivo', null, $2, gen_random_uuid(), $3, current_date, 0, now())`,
      [cartFlow, started.scheduled_action_id, ana.contact]);
    }
    const row = await start(confirmation);
    return `${row.outcome}:${row.reason}`;
  }),
};
if (registration.con_dos_masivos !== 'request_started' || registration.rojo_sin_la_migracion !== 'terminado:tope_por_persona') {
  fail('el registro no se frena', registration);
}
// La confirmacion sale de verdad y no le suma: el conteo de ana despues es cero.
const confirmationStart = await start(confirmation);
if (confirmationStart.outcome !== 'request_started') fail('la confirmacion sale', confirmationStart);
await accept(ana, confirmation);
const recentOf = async (contact, phone) => one(await sql(`select public._person_cap_recent_v1($1, $2, $3, null,
  now() - interval '120 hours', null) as n`, [A.tenant, contact, phone]), 'conteo').n;
const anaAuthorizations = one(await sql(`select count(*)::int as n from public.flow_engine_request_authorizations
  where contact_id = $1`, [ana.contact]), 'autorizaciones').n;
const anaRecent = await recentOf(ana.contact, anaPhone);
const mariaRecent = await recentOf(maria.contact, mariaIdentity);
if (anaAuthorizations !== 1 || anaRecent !== 0 || mariaRecent !== 1) {
  fail('la confirmacion no cuenta y el carrito si', { anaAuthorizations, anaRecent, mariaRecent });
}
results.registro = { ...registration, confirmacion: confirmationStart.outcome, autorizaciones_de_ana: anaAuthorizations,
  conteo_de_ana: anaRecent, conteo_de_maria: mariaRecent };

// ---------------------------------------------------------------------------
// 3. La lectura del masivo.
// ---------------------------------------------------------------------------
const READ_SQL = 'select public.read_bulk_send_person_cap_v1($1::jsonb, $2, $3::integer[], $4::jsonb, $5) as r';
const SHOP = { tenant_ref: A.tenant, ally_ref: A.ally };
const readCap = async (sendId, positions, cap = CAP) => asService(async () => one((await db.query(READ_SQL,
  [JSON.stringify(SHOP), sendId, positions, JSON.stringify(cap), null])).rows, 'lectura').r);
const fresh = person('masivo-nueva', A, '52155512370').phone;
{
  const reading = await rolledBack(async () => {
    // maria: A1 (nativo) + un masivo anterior = 2. ana: solo su confirmacion (no cuenta). La nueva: nada.
    await makeSend({ members: [{ phone: mariaOther }], recipients: [{ position: 0, state: 'enviado' }] });
    const current = await makeSend({ members: [{ phone: mariaOther }, { phone: fresh }, { phone: anaPhone },
      { phone: '5491122334455', exclusion: 'baja' }],
    recipients: [{ position: 1, state: 'enviado' }] });
    const batch = await readCap(current.send, [0, 1, 2]);
    const all = await readCap(current.send, null);
    // El envio que se lee no se cuenta a si mismo; otro envio con la nueva si ve el de recien.
    const other = await makeSend({ members: [{ phone: fresh }] });
    const otherRead = await readCap(other.send, null, { max_sends: 1, window_hours: 120 });
    const ownRead = await readCap(current.send, [1], { max_sends: 1, window_hours: 120 });
    return { batch, all, otherRead, ownRead };
  });
  if (JSON.stringify(reading.batch.at_cap) !== '[0]' || reading.batch.checked !== 3
      || JSON.stringify(reading.all.at_cap) !== '[0]' || reading.all.checked !== 3
      || JSON.stringify(reading.otherRead.at_cap) !== '[0]' || JSON.stringify(reading.ownRead.at_cap) !== '[]'
      || reading.batch.max_sends !== 2 || reading.batch.window_hours !== 120) {
    fail('la lectura del masivo', reading);
  }
  const errors = {};
  // Cada error en una transaccion que se deshace, con el rol de la API puesto con set local (el rollback lo saca).
  const expectCode = async (label, { setup, sendId, cap = CAP }, code, message) => {
    await db.exec('begin');
    try {
      const id = setup ? await setup() : sendId;
      await db.exec('set local role service_role');
      await db.query(READ_SQL, [JSON.stringify(SHOP), id, null, JSON.stringify(cap), null]);
      fail(`${label}: tendria que fallar`);
    } catch (error) {
      if (error.code !== code || error.message !== message) fail(`${label}: otro error`, { code: error.code, m: error.message });
      errors[label] = code;
    } finally {
      await db.exec('rollback');
    }
  };
  const NONE = '00000000-0000-4000-8000-000000000001';
  await expectCode('tope_invalido', { sendId: NONE, cap: { max_sends: 0, window_hours: 120 } },
    '22023', 'invalid_bulk_send_person_cap');
  await expectCode('clave_de_mas', { sendId: NONE, cap: { ...CAP, otra: 1 } }, '22023', 'invalid_bulk_send_person_cap');
  await expectCode('envio_inexistente', { sendId: NONE }, 'P0002', 'bulk_send_not_found');
  await expectCode('envio_de_otra_instancia', {
    setup: async () => (await makeSend({ tenant: 'otra-instancia', members: [{ phone: fresh }] })).send,
  }, 'P0002', 'bulk_send_not_found');
  const anon = await rolledBack(async () => {
    await db.exec('set local role anon');
    try {
      await db.query(READ_SQL, [JSON.stringify(SHOP), '00000000-0000-4000-8000-000000000001', null, JSON.stringify(CAP), null]);
      return 'paso';
    } catch (error) {
      return error.code;
    }
  });
  if (anon !== '42501') fail('anon no la lee', anon);
  results.lectura = { tanda: reading.batch.at_cap, tanda_entera: reading.batch, todas: reading.all, mismo_envio: reading.ownRead.at_cap, errores: errors,
    anon };
}

// La respuesta real de la base, para el cliente del bridge.
const FIXTURE = join(root, 'tests/fixtures/bulk_send_vetoes/person_cap_read_20261211.json');
const emitted = {
  _origen: 'validate_person_cap_bulk_and_registration.mjs (PGlite, la migracion 20261211100000); no editar a mano',
  tanda: results.lectura.tanda_entera,
  todas: results.lectura.todas,
  rechazo: { code: '22023', message: 'invalid_bulk_send_person_cap' },
};
delete results.lectura.tanda_entera;
if (process.argv.includes('--check')) {
  const stored = JSON.parse(readFileSync(FIXTURE, 'utf8'));
  if (JSON.stringify(stored) !== JSON.stringify(emitted)) fail('la fixture de la lectura cambio', { stored, emitted });
} else {
  mkdirSync(dirname(FIXTURE), { recursive: true });
  writeFileSync(FIXTURE, `${JSON.stringify(emitted, null, 2)}\n`);
}

console.log(JSON.stringify(results, null, 2));
await db.close();
