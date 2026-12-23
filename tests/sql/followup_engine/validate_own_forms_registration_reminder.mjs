// El recordatorio antes del evento de un formulario de registro (4.3 parte 3,
// T6; migracion 20261128400000; la confirmacion es 20261127500000, #532).
//
// Por que: un registro a un evento recibia solo la confirmacion. El recordatorio
// vive en el mismo flujo (opcion C del mapa de T6): confirmacion,
// {esperar: {evento: {antes: "24h"}}}, recordatorio, con evento {el, zona}.
//
// Datos: el mundo de ATT1 de validate_flow_engine_motor_v1.mjs (la cadena
// entera) y el formulario capturado de Maribel (tests/fixtures/
// ghl_form_maribel_20261031.json, anonimizado en el servidor), como
// validate_own_forms_registration_confirmation.mjs: el formulario propio de
// registro manda el mismo lead.precheckout (tests/fixtures/own_forms/
// att1_own_form_submission_shape_20261126.json). Personas sinteticas. La
// plantilla es la de Maribel (maribel_retomar_proceso_01).
//
// Prueba:
//   0. la forma: cambian exactamente las seis funciones del encargo, nacen la
//      forma (de nadie de la API) y el freno por salud (solo service_role,
//      security definer); el check de reason suma registration_reminder;
//      correrla dos veces aborta;
//   1. sin cambio para lo que corre hoy: la forma nativa y la politica
//      compilada de la confirmacion sola, del primer contacto comercial de uno
//      y de varios toques y del carrito son las mismas, byte a byte, con las
//      funciones de antes y las de ahora;
//   2. la forma del recordatorio: abre la definicion del mapa; no abre antes de
//      10m ni de 80h, la salida contesta, un boton, cuatro pasos, una zona o una
//      fecha que no existen, ni evento sin la espera; rojo: antes, la definicion
//      del mapa era motor_nativo:forma;
//   3. la cadena: el registro abre el caso con la secuencia registration_reminder;
//      la confirmacion sale y, al aceptarse, queda el recordatorio
//      (native_touch_2) con el evento en el paso; la reevaluacion lo difiere
//      hasta evento - 24h sin gastar reintentos;
//   4. el momento: con el evento a 23 h y la confirmacion de hace 4 h sale; con
//      la confirmacion despues de evento - antes (tarde), a menos de 2 h, despues
//      del vencimiento o con el evento pasado, no sale y el caso cierra; fuera de
//      horario se difiere al proximo horario, salvo que caiga despues del evento;
//   5. R1: con una respuesta de la persona sale igual (rojo: antes,
//      prospect_replied), y mientras espera el agente adopta la conversacion
//      (sin cambio: el toque siguiente es approved_template; control: un
//      primer contacto pendiente si frena);
//   6. R3: un carrito abandonado (la intencion confirmed_abandonment) no lo
//      cancela ni en la reevaluacion ni en el arranque (rojo: antes,
//      superseded_by_provider_event); la compra si; en una confirmacion sola,
//      el carrito sigue frenando;
//   7. R2: el freno por salud difiere una hora sin reservar intento; si esa hora
//      cae despues del evento, cierra; otra accion no se toca; la entrada y la
//      lease se validan;
//   8. el recordatorio sale, se acepta y la secuencia termina.
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { PGlite } from '@electric-sql/pglite';
import { buildWorld, errorOf, fail, one, root, sameSet } from './validate_flow_engine_motor_v1.mjs';

const MIGRATION = '20261128400000_own_forms_registration_reminder_v1.sql';
const TZ = 'timestamp with time zone';
const UNSUPPORTED = '_flow_engine_native_unsupported(jsonb)';
const COMPILE = '_flow_engine_compile_policy_core(jsonb,text,integer,text,text)';
const ADMIT_NATIVE = `_flow_engine_admit_native_flow(flow_controls,webhook_events,uuid,text,${TZ},bigint,bigint,text)`;
const REEVALUATE = `reevaluate_followup_action(uuid,text,bigint,${TZ},boolean,text,text,${TZ},text,boolean,boolean,boolean,boolean,boolean)`;
const STOP = '_flow_engine_native_intent_stop_reason(uuid)';
const TAIL = `_flow_engine_authorize_native_tail(uuid,uuid,flow_engine_runs,recovery_cases,flow_controls,${TZ})`;
const CHANGED = [UNSUPPORTED, COMPILE, ADMIT_NATIVE, REEVALUATE, STOP, TAIL];
const SHAPE = '_flow_engine_native_registration_reminder(jsonb)';
const HEALTH = `defer_registration_reminder_for_meta_health_v1(uuid,text,bigint,${TZ},text)`;
const LATE_STOPS = '_flow_engine_native_registration_reminder_late_stops(uuid,uuid)';
const EVENT = 'clase-recordatorio';
const ZONE = 'America/Mexico_City';
const maribel = JSON.parse(readFileSync(join(root,
  'tests/fixtures/chatwoot_message_templates_inbox_13_maribel_reconstruida_20261027.json'), 'utf8')).message_templates[0];
const CAPTURED = JSON.parse(readFileSync(join(root, 'tests/fixtures/ghl_form_maribel_20261031.json'), 'utf8')).envios;
const results = {};

const names = readdirSync(join(root, 'supabase/migrations')).filter((n) => n.endsWith('.sql')).sort();
// Despues va solo a quien va un masivo (20261201000100, bulk-send-audience-v1): no toca nada de lo que se prueba aca.
if (JSON.stringify(names.slice(names.indexOf(MIGRATION) + 1))
    !== JSON.stringify(['20261201000100_bulk_send_audience_v1.sql', '20261203100000_contact_export_recover_lists_v1.sql',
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
  fail(`despues de ${MIGRATION} va solo la de la audiencia del masivo`, names.slice(-3));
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
  for (const name of names.slice(0, names.indexOf(MIGRATION))) await applyFile(db, join(root, 'supabase/migrations', name));
  const before = await snapshot(db);
  await applyFile(db, join(root, 'supabase/migrations', MIGRATION));
  const after = await snapshot(db);
  const changed = [...before.keys()].filter((s) => after.has(s) && after.get(s).definition !== before.get(s).definition);
  const added = [...after.keys()].filter((s) => !before.has(s));
  const removed = [...before.keys()].filter((s) => !after.has(s));
  const attributes = [...before.keys()].filter((s) => after.has(s)
    && ['acl', 'prosecdef', 'provolatile', 'proowner'].some((k) => after.get(s)[k] !== before.get(s)[k]));
  if (!sameSet(changed, CHANGED) || !sameSet(added, [SHAPE, HEALTH, LATE_STOPS]) || removed.length !== 0 || attributes.length !== 0) {
    fail('la migracion cambio otra cosa', { changed, added, removed, attributes });
  }
  for (const signature of CHANGED) {
    if (!after.get(signature).definition.includes('own_forms_registration_reminder')) fail(`${signature}: sin la marca`);
    previous[signature] = before.get(signature).definition;
  }
  const health = after.get(HEALTH);
  if (!health.service_x || health.api_x || !health.prosecdef) fail('el freno por salud es solo de service_role', health);
  for (const privateName of [SHAPE, LATE_STOPS]) {
    const fn = after.get(privateName);
    if (fn.service_x || fn.api_x || fn.prosecdef) fail(`${privateName} no es de la API`, fn);
  }
  const check = one((await db.query(`select pg_get_constraintdef(oid) as d from pg_constraint
    where conname = 'followup_sequences_reason_check'`)).rows, 'check').d;
  if (!check.includes("'registration_reminder'") || !check.includes("'payment_slip'") || !check.includes("'recovery'")) {
    fail('el check de reason', check);
  }
  let error = null;
  try {
    await applyFile(db, join(root, 'supabase/migrations', MIGRATION));
  } catch (caught) {
    error = caught;
  }
  if (error?.message !== 'own_forms_registration_reminder_already_applied') {
    fail('correrla dos veces tendria que abortar', error?.message ?? 'paso');
  }
  await db.exec('rollback').catch(() => {});
  results.forma = { cambiadas: changed.length, nuevas: added.length };
  await db.close();
}

// ---------------------------------------------------------------------------
// El mundo: ATT1 (buildWorld).
// ---------------------------------------------------------------------------
const world = await buildWorld();
const { db, A, register, cycle, versionItem, dbNow, reserve, startNew, accept, person, claim, reevaluate, evidence } = world;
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
const withPrevious = async (signatures, run) => rolledBack(async () => {
  for (const signature of signatures) await db.exec(previous[signature]);
  return run();
});

let formSerial = 0;
const formOf = (lead, submittedAt) => {
  formSerial += 1;
  const { offer } = lead;
  const P = lead.product ?? A;
  const id = `t6-form-${formSerial}-${lead.email}`;
  const pageUrl = `https://${offer.page_host}${offer.page_path}`;
  const checkoutUrl = `https://pay.hotmart.com/${P.hotlink}?off=${offer.offer_code}&checkoutMode=10`;
  const raw = structuredClone(CAPTURED[0].raw);
  raw.id = id;
  raw.created_at = submittedAt.toISOString();
  raw.dedupe_key = `${offer.site}:${offer.offer_code}:${lead.email}:${formSerial}`;
  raw.source = { ...raw.source, site: offer.site, aliado: P.brand, landing_id: offer.landing_id, page_url: pageUrl };
  raw.data.buyer = { name: lead.name, email: lead.email, phone: `+${lead.phone}`, phone_country_code: lead.country,
    phone_national: lead.phone.slice(lead.country.length) };
  raw.data.product = { ...raw.data.product, hotlink: P.hotlink, name: P.productName, price: Number(P.price), currency: P.currency };
  raw.data.offer = { code: offer.offer_code };
  raw.data.checkout_url = checkoutUrl;
  raw.data.checkout_country = { ...raw.data.checkout_country, iso: lead.iso };
  raw.data.consent = { ...raw.data.consent, copy_version: P.copyVersion };
  const canonical = structuredClone(CAPTURED[0].canonical);
  canonical.external_submission_id = id;
  canonical.submitted_at = raw.created_at;
  canonical.dedupe_key = raw.dedupe_key;
  canonical.source = { ...canonical.source, tenant_ref: P.tenant, funnel_ref: P.funnel, landing_ref: offer.landing_id,
    page_url: pageUrl, aliado: P.brand };
  canonical.identity = { ...canonical.identity, email: lead.email, phone: lead.phone, phone_country_iso: lead.iso };
  canonical.lead = { full_name: lead.name };
  canonical.commerce = { ...canonical.commerce, product_ref: P.hotlink, product_name: P.productName,
    offer_ref: offer.offer_code, price: String(P.price), currency: P.currency, checkout_url: checkoutUrl };
  canonical.consent = { ...canonical.consent, copy_version: P.copyVersion };
  return { id, raw, canonical };
};
const REGISTRATION_SQL = 'select * from public.admit_and_route_registration_lead_precheckout_v1($1,$2,$3,$4,$5::jsonb,$6::jsonb,$7,$8)';
const register_ = async (lead, { event = EVENT } = {}) => {
  const at = new Date((await dbNow()).getTime() - 60_000);
  const used = formOf(lead, at);
  return one(await asService(async () => (await db.query(REGISTRATION_SQL,
    [A.tenant, A.funnel, A.bindingVersion, used.id, JSON.stringify(used.raw), JSON.stringify(used.canonical),
      event, null])).rows), `${lead.label} registro`);
};
const seed = async (lead) => {
  lead.contact = one(await sql(`insert into public.contacts (full_name, email, phone, country_iso)
    values ($1,$2,$3,'MX') returning id`, [lead.name, lead.email, lead.phone]), 'contacto').id;
  await sql(`insert into public.contact_points (contact_id, type, raw_value, normalized_value, source)
    values ($1,'email',$2,$2,'system'), ($1,'phone',$3,$3,'system')`, [lead.contact, lead.email, lead.phone]);
  return lead;
};
const flowRow = (row, flowId) => one(row.flujos.filter((f) => f.flow_id === flowId), 'fila del flujo');
const actionsOf = async (caseId) => sql('select * from public.scheduled_actions where recovery_case_id = $1 order by created_at',
  [caseId]);
const caseRow = async (caseId) => one(await sql('select * from public.recovery_cases where id = $1', [caseId]), 'caso');

// El evento: dentro de tres dias, en la hora local de Mexico.
const localIn = async (interval) => one(await sql(
  `select to_char((now() + $1::interval) at time zone '${ZONE}', 'YYYY-MM-DD"T"HH24:MI') as t`, [interval]), 'hora').t;
const EVENT_LOCAL = await localIn('3 days');
const STEP = { plantilla: maribel.name, idioma: 'es_MX', variables: ['nombre', 'producto'] };
const REMINDER = {
  esquema: 'setter-flujo/v1', flujo: 'recordatorio_registro', producto: A.funnel, nombre: 'Confirmacion y recordatorio de la clase',
  estado: 'borrador', dispara: { evento: 'intencion', registro: EVENT }, entra: { permiso: 'formulario', contesto_a: [] },
  evento: { el: EVENT_LOCAL, zona: ZONE },
  pasos: [STEP, { esperar: { evento: { antes: '24h' } } }, { ...STEP, variables: ['nombre'] }],
  termina: { si: ['compra'], vence: '21d' }, horario: 'siempre',
  topes: { bolsa: 'att1-registro-recordatorio-t6', por_dia: 500, total: 5000,
    repeticion: { una_por: 'persona', otra_despues_de: 'nunca' } },
  prioridad: { le_gana_a: [], no_arranca_mientras: [] },
};
const CONFIRMATION = { ...REMINDER, flujo: 'confirmacion_sola', dispara: { evento: 'intencion', registro: 'clase-sola' },
  pasos: [STEP] };
delete CONFIRMATION.evento;
const COMMERCIAL = { ...CONFIRMATION, flujo: 'primer_contacto', dispara: { evento: 'intencion' },
  pasos: [{ esperar: '60m' }, STEP], topes: { ...CONFIRMATION.topes, repeticion: { una_por: 'persona', otra_despues_de: '24h' } } };
const COMMERCIAL_MULTI = { ...COMMERCIAL, termina: { si: ['compra', 'contesta'], vence: '3d' },
  pasos: [{ esperar: '60m' }, STEP, { esperar: '1d' }, STEP] };
const CART = { ...COMMERCIAL, dispara: { evento: 'carrito' }, pasos: [{ esperar: '30m' }, STEP] };
const FLOW_ID = '00000000-0000-4000-8000-0000000000aa';

// ---------------------------------------------------------------------------
// 1. Sin cambio para lo que corre hoy.
// ---------------------------------------------------------------------------
const formOfDefinition = async (definition, kind) => {
  const shape = one(await sql('select public._flow_engine_native_unsupported($1::jsonb) as r',
    [JSON.stringify(definition)]), 'forma').r;
  const compiled = shape === null ? one(await sql(`select row_to_json(p)::text as r
      from public._flow_engine_compile_policy_core($1::jsonb, $2, 1, $3, $4) p`,
  [JSON.stringify(definition), FLOW_ID, kind, A.timezone]), 'politica').r : null;
  return JSON.stringify({ shape, compiled });
};
{
  const today = [[CONFIRMATION, 'nativo:intencion'], [COMMERCIAL, 'nativo:intencion'],
    [COMMERCIAL_MULTI, 'nativo:intencion'], [CART, 'nativo:carrito']];
  const now = [];
  for (const [definition, kind] of today) now.push(await formOfDefinition(definition, kind));
  const before = await withPrevious([UNSUPPORTED, COMPILE], async () => {
    const out = [];
    for (const [definition, kind] of today) out.push(await formOfDefinition(definition, kind));
    return out;
  });
  if (JSON.stringify(now) !== JSON.stringify(before) || now.some((item) => JSON.parse(item).shape !== null)) {
    fail('lo que corre hoy cambio', { now, before });
  }
  results.sin_cambio = today.length;
}

// ---------------------------------------------------------------------------
// 2. La forma del recordatorio.
// ---------------------------------------------------------------------------
{
  const shape = async (definition) => one(await sql('select public._flow_engine_native_registration_reminder($1::jsonb)::text as r',
    [JSON.stringify(definition)]), 'recordatorio').r;
  const unsupported = async (definition) => one(await sql('select public._flow_engine_native_unsupported($1::jsonb) as r',
    [JSON.stringify(definition)]), 'forma').r;
  const withWait = (antes) => ({ ...REMINDER, pasos: [STEP, { esperar: { evento: { antes } } }, STEP] });
  const ok = JSON.parse(await shape(REMINDER));
  const expectedAt = one(await sql(`select to_char(($1::timestamp at time zone '${ZONE}') at time zone 'UTC',
    'YYYY-MM-DD"T"HH24:MI:SS"Z"') as t`, [EVENT_LOCAL]), 'evento').t;
  if (ok.event_at !== expectedAt || ok.before_minutes !== 1440 || await unsupported(REMINDER) !== null) {
    fail('la definicion del mapa', ok);
  }
  const refused = {
    diez_minutos: withWait('10m'),
    ochenta_horas: withWait('80h'),
    contesta: { ...REMINDER, termina: { si: ['compra', 'contesta'], vence: '21d' } },
    boton: { ...REMINDER, pasos: [STEP, REMINDER.pasos[1], { ...STEP, boton: { link: 'checkout' } }] },
    cuatro_pasos: { ...REMINDER, pasos: [...REMINDER.pasos, STEP] },
    zona: { ...REMINDER, evento: { el: EVENT_LOCAL, zona: 'America/Atlantida' } },
    fecha: { ...REMINDER, evento: { el: '2026-02-30T20:00', zona: ZONE } },
    sin_espera: { ...REMINDER, pasos: [STEP] },
    espera_de_mas: { ...REMINDER, pasos: [STEP, { esperar: { evento: { antes: '24h', otra: 1 } } }, STEP] },
    etiquetar: { ...REMINDER, pasos: [STEP, REMINDER.pasos[1], { ...STEP, etiquetar: 'cliente' }] },
  };
  const out = {};
  for (const [label, definition] of Object.entries(refused)) {
    out[label] = { forma: await shape(definition), nativo: await unsupported(definition) };
    if (out[label].forma !== null || out[label].nativo !== 'motor_nativo:forma') fail(`no abre: ${label}`, out[label]);
  }
  const red = await withPrevious([UNSUPPORTED], () => unsupported(REMINDER));
  if (red !== 'motor_nativo:forma') fail('antes, la definicion del mapa era motor_nativo:forma', red);
  results.forma_recordatorio = { abre: true, no_abre: Object.keys(out).length, rojo: red };
}

// ---------------------------------------------------------------------------
// 3. La cadena: registro, confirmacion, recordatorio diferido.
// ---------------------------------------------------------------------------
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
const reminderId = await openFlow('recordatorio_registro', REMINDER);
const confirmationId = await openFlow('confirmacion_sola', CONFIRMATION);
let chatwootSerial = 990000;
const member = async (label) => {
  const lead = await seed(person(label));
  chatwootSerial += 1;
  lead.chatwoot = String(chatwootSerial);
  await sql(`insert into public.flow_cohort_members (flow_id, contact_id, added_by_ref) values ($1, $3, 'dan'), ($2, $3, 'dan')`,
    [reminderId, confirmationId, lead.contact]);
  return lead;
};
// Registra y manda la confirmacion: devuelve el recordatorio que queda.
const confirmed = async (label, { event = EVENT, flowId = reminderId } = {}) => {
  const lead = await member(label);
  const row = await register_(lead, { event });
  const cell = flowRow(row, flowId);
  if (cell.outcome !== 'motor_arranco') fail(`${label}: el registro abre el flujo`, row);
  lead.caseId = cell.recovery_case_id;
  lead.intent = row.purchase_intent_id;
  const [first] = await actionsOf(lead.caseId);
  const reserved = await reserve(lead, first.id);
  const started = await startNew(reserved);
  if (started.outcome !== 'request_started') fail(`${label}: el arranque de la confirmacion`, started);
  await accept(lead, reserved);
  const following = (await actionsOf(lead.caseId)).filter((a) => a.step_key === 'native_touch_2');
  lead.reminder = following[0] ?? null;
  return lead;
};
const sequenceOf = async (caseId) => one(await sql('select * from public.followup_sequences where recovery_case_id = $1',
  [caseId]), 'secuencia');
const decide = async (lead, chatwoot = {}) => {
  const fence = await claim(lead.label, lead.reminder.id);
  return { fence, decision: await reevaluate(lead.reminder.id, fence, { ...evidence(lead, fence.now), ...chatwoot }) };
};
// Lleva el recordatorio a «le toca»: el evento a 23 h y la confirmacion de hace 4 h.
const dueNow = async (lead, { eventIn = '23 hours', confirmedAgo = '4 hours' } = {}) => {
  const eventAt = one(await sql(`select to_char((now() + $1::interval) at time zone 'UTC',
    'YYYY-MM-DD"T"HH24:MI:SS"Z"') as t`, [eventIn]), 'evento').t;
  // La politica publicada es inmutable (protect_published_followup_policy): la prueba la mueve sin el trigger.
  await db.exec('set session_replication_role = replica');
  await sql(`update public.followup_policy_versions
      set steps = jsonb_set(steps, '{1,registration_event_at}', to_jsonb($2::text))
    where policy_key = $1`, [lead.reminder.policy_key, eventAt]);
  await db.exec('reset session_replication_role');
  await sql(`update public.scheduled_actions set anchor_observed_at = now() - $2::interval where id = $1`,
    [lead.reminder.id, confirmedAgo]);
};
const ana = await confirmed('t6-ana');
{
  const sequence = await sequenceOf(ana.caseId);
  const step = one(await sql(`select s from public.followup_policy_versions p, jsonb_array_elements(p.steps) s
    where p.policy_key = $1 and s ->> 'step_key' = 'native_touch_2'`, [ana.reminder.policy_key]), 'paso').s;
  if (sequence.reason !== 'registration_reminder' || !ana.reminder || ana.reminder.status !== 'pending'
      || step.registration_reminder_before_minutes !== 1440 || step.delay !== '1 minute') {
    fail('la cadena deja el recordatorio', { sequence, reminder: ana.reminder, step });
  }
  const { decision } = await decide(ana);
  const after = one(await sql('select * from public.scheduled_actions where id = $1', [ana.reminder.id]), 'recordatorio');
  const target = new Date(new Date(step.registration_event_at).getTime() - 24 * 3600_000);
  if (decision.decision !== 'defer' || decision.reason_code !== 'registration_reminder_not_due'
      || after.status !== 'deferred' || Math.abs(new Date(after.due_at) - target) > 1000
      || after.execution_attempt_count !== 0 || after.next_attempt_at !== null) {
    fail('el recordatorio espera hasta evento - 24h sin gastar reintentos', { decision, after });
  }
  results.cadena = { secuencia: sequence.reason, decision: decision.reason_code, reintentos: after.execution_attempt_count };
}

// ---------------------------------------------------------------------------
// 4. El momento.
// ---------------------------------------------------------------------------
{
  const cases = {
    le_toca: [{}, 'execute', 'eligible_for_execution'],
    tarde: [{ eventIn: '23 hours', confirmedAgo: '30 minutes' }, 'cancel', 'flow_engine_native_registration_reminder_late'],
    muy_cerca: [{ eventIn: '23 hours', confirmedAgo: '90 minutes' }, 'cancel',
      'flow_engine_native_registration_reminder_too_close'],
    evento_pasado: [{ eventIn: '-1 minute', confirmedAgo: '2 days' }, 'cancel', 'flow_engine_native_event_passed'],
  };
  const out = {};
  for (const [label, [when, decision, reason]] of Object.entries(cases)) {
    out[label] = await rolledBack(async () => {
      await dueNow(ana, when);
      const { decision: got } = await decide(ana);
      const kase = await caseRow(ana.caseId);
      const sequence = await sequenceOf(ana.caseId);
      if (got.decision !== decision || got.reason_code !== reason
          || (decision === 'cancel') !== (kase.status === 'cancelled')
          || (decision === 'cancel') !== (sequence.status === 'completed')) {
        fail(`el momento: ${label}`, { got, kase: kase.status, sequence: sequence.status });
      }
      return got.reason_code;
    });
  }
  // Despues del vencimiento: el evento a 25 dias (vence 21 d).
  out.despues_del_vencimiento = await rolledBack(async () => {
    await dueNow(ana, { eventIn: '25 days' });
    const { decision } = await decide(ana);
    if (decision.reason_code !== 'flow_engine_native_registration_reminder_after_expiry') fail('despues del vencimiento', decision);
    return decision.reason_code;
  });
  // Fuera de horario: se difiere al proximo horario; si cae despues del evento, no sale.
  const offHours = async (eventIn) => rolledBack(async () => {
    await dueNow(ana, { eventIn, confirmedAgo: '2 days' });
    const hour = Number(one(await sql(`select extract(hour from now() at time zone '${A.timezone}') as h`), 'hora').h);
    const open = `${String((hour + 3) % 24).padStart(2, '0')}:00`;
    const close = `${String((hour + 4) % 24).padStart(2, '0')}:00`;
    await db.exec('set session_replication_role = replica');
    await sql(`update public.followup_policy_versions set business_windows = $2::jsonb where policy_key = $1`,
      [ana.reminder.policy_key, JSON.stringify([{ days: [1, 2, 3, 4, 5, 6, 7], start: open, end: close }])]);
    await db.exec('reset session_replication_role');
    const { decision } = await decide(ana);
    const after = one(await sql('select due_at from public.scheduled_actions where id = $1', [ana.reminder.id]), 'r');
    return { reason: decision.reason_code, due: after.due_at };
  });
  const later = await offHours('20 hours');
  const tooLate = await offHours('2 hours');
  if (later.reason !== 'business_window_closed' || new Date(later.due) <= await dbNow()
      || tooLate.reason !== 'flow_engine_native_registration_reminder_late') fail('fuera de horario', { later, tooLate });
  out.fuera_de_horario = later.reason;
  out.fuera_de_horario_tarde = tooLate.reason;
  results.momento = out;
}

// ---------------------------------------------------------------------------
// 5. R1: la respuesta de la persona.
// ---------------------------------------------------------------------------
{
  const replied = { p_chatwoot_inbound_after_anchor: true, p_chatwoot_can_reply: false, p_chatwoot_status: 'resolved' };
  const now = await rolledBack(async () => {
    await dueNow(ana);
    return (await decide(ana, replied)).decision;
  });
  const red = await withPrevious([REEVALUATE], async () => {
    await dueNow(ana);
    return (await decide(ana, replied)).decision;
  });
  if (now.decision !== 'execute' || red.reason_code !== 'prospect_replied') fail('contestar no lo corta', { now, red });
  // La adopcion mientras espera (el recordatorio diferido de ana).
  const adopt = async () => asService(async () => {
    await db.exec('savepoint adopcion');
    let rows = null;
    const error = await errorOf(db, async () => {
      rows = (await db.query('select * from public.admit_portable_inbound_commercial_case_v1($1,$2,$3,$4)',
        [A.inboundScope, A.inboundVersion, Number(ana.chatwoot), ana.phone])).rows;
    });
    if (error) await db.exec('rollback to savepoint adopcion');
    return error ? { error: error.message } : { outcome: rows[0].outcome };
  });
  const status = one(await sql('select status from public.scheduled_actions where id = $1', [ana.reminder.id]), 'r').status;
  if (status !== 'deferred') fail('el recordatorio de ana espera', status);
  // La adopcion no cambia: el toque nativo siguiente es approved_template (recovery_followup_steps,
  // 20261019000600). Control: sin approved_template en el paso, el recordatorio pendiente frena.
  const adopted = await rolledBack(adopt);
  const adoptedRed = await rolledBack(async () => {
    await db.exec('set session_replication_role = replica');
    await sql(`update public.followup_policy_versions set steps = jsonb_set(steps, '{1,approved_template}', 'false')
      where policy_key = $1`, [ana.reminder.policy_key]);
    await db.exec('reset session_replication_role');
    return adopt();
  });
  if (!adopted.outcome || adopted.error || !adoptedRed.error) fail('el agente toma la respuesta mientras espera', { adopted, adoptedRed });
  // Y el recordatorio sigue esperando despues de la adopcion.
  const survived = await rolledBack(async () => {
    await adopt();
    return one(await sql('select status from public.scheduled_actions where id = $1', [ana.reminder.id]), 'r').status;
  });
  if (survived !== 'deferred') fail('el recordatorio sobrevive a la adopcion', survived);
  results.r1 = { respuesta: now.reason_code, rojo: red.reason_code, adopcion: adopted.outcome, adopcion_control: adoptedRed.error };
}

// ---------------------------------------------------------------------------
// 6. R3: el carrito no lo cancela; la compra si.
// ---------------------------------------------------------------------------
{
  const stop = async (caseId) => one(await sql('select public._flow_engine_native_intent_stop_reason($1) as r', [caseId]), 'freno').r;
  const abandoned = (lead, run) => rolledBack(async () => {
    await sql("update public.purchase_intents set current_classification = 'confirmed_abandonment' where id = $1", [lead.intent]);
    return run();
  });
  const reminderStop = await abandoned(ana, () => stop(ana.caseId));
  const reminderRed = await withPrevious([STOP], async () => {
    await sql("update public.purchase_intents set current_classification = 'confirmed_abandonment' where id = $1", [ana.intent]);
    return stop(ana.caseId);
  });
  // El carrito no lo corta, pero la derivacion de la conversacion si (rojo de la revision: sin
  // _flow_engine_native_registration_reminder_late_stops, el carrito la tapaba).
  const handedOff = await abandoned(ana, async () => {
    await sql('update public.conversations set human_takeover = true where contact_id = $1', [ana.contact]);
    return stop(ana.caseId);
  });
  if (handedOff !== 'precheckout_conversation_handoff') fail('con el carrito, la derivacion sigue cortando', handedOff);
  const bought = await rolledBack(async () => {
    await sql("update public.purchase_intents set lifecycle_state = 'purchased' where id = $1", [ana.intent]);
    return stop(ana.caseId);
  });
  // La confirmacion sola: el carrito sigue frenando.
  const solo = await member('t6-solo');
  const soloRow = await register_(solo, { event: 'clase-sola' });
  const soloCase = flowRow(soloRow, confirmationId).recovery_case_id;
  const soloStop = await abandoned({ intent: soloRow.purchase_intent_id }, () => stop(soloCase));
  if (reminderStop !== null || reminderRed !== 'superseded_by_provider_event' || bought !== 'intent_purchased'
      || soloStop !== 'superseded_by_provider_event' || (await sequenceOf(soloCase)).reason !== 'recovery') {
    fail('R3 en la reevaluacion', { reminderStop, reminderRed, bought, soloStop });
  }
  // El arranque del recordatorio, con el carrito.
  const start = (signatures) => withPrevious(signatures, async () => {
    await dueNow(ana);
    await sql("update public.purchase_intents set current_classification = 'confirmed_abandonment' where id = $1", [ana.intent]);
    const reserved = await reserve(ana, ana.reminder.id);
    const started = await startNew(reserved);
    return started.outcome ?? started.reason;
  });
  const started = await start([]);
  const startedRed = await start([TAIL]);
  if (started !== 'request_started' || startedRed === 'request_started') fail('R3 en el arranque', { started, startedRed });
  results.r3 = { reevaluacion: reminderStop, rojo: reminderRed, derivada: handedOff, compra: bought, confirmacion_sola: soloStop,
    arranque: started, arranque_rojo: startedRed };
}

// ---------------------------------------------------------------------------
// 7. R2: el freno por salud de Meta.
// ---------------------------------------------------------------------------
{
  const HEALTH_SQL = 'select * from public.defer_registration_reminder_for_meta_health_v1($1,$2,$3,$4,$5)';
  const braked = async (lead, { eventIn = '23 hours', actionId = lead.reminder.id } = {}) => rolledBack(async () => {
    if (actionId === lead.reminder.id) await dueNow(lead, { eventIn, confirmedAgo: '3 days' });
    const fence = await claim(lead.label, actionId);
    const decision = await reevaluate(actionId, fence, evidence(lead, fence.now));
    if (decision.decision !== 'execute') fail('el freno: la reevaluacion lo deja salir', decision);
    const row = one(await asService(async () => (await db.query(HEALTH_SQL,
      [actionId, fence.worker, fence.lease, fence.now, 'meta_salud:rojo'])).rows), 'freno');
    const after = one(await sql('select * from public.scheduled_actions where id = $1', [actionId]), 'accion');
    const kase = await caseRow(after.recovery_case_id);
    const sequenceStatus = (await sequenceOf(after.recovery_case_id)).status;
    const attempts = (await sql('select count(*)::int as n from public.followup_delivery_attempts where action_id = $1',
      [actionId]))[0].n;
    const failing = async (params) => {
      await db.exec('savepoint freno');
      const error = await errorOf(db, () => db.query(HEALTH_SQL, params));
      await db.exec('rollback to savepoint freno');
      return error;
    };
    const badInput = await failing([actionId, fence.worker, fence.lease, fence.now, 'rojo']);
    const noLease = await failing([actionId, 'otro-worker', fence.lease, fence.now, 'meta_salud:rojo']);
    return { row, after, kase: kase.status, sequenceStatus, attempts, badInput: badInput?.message, noLease: noLease?.message, fence };
  });
  const deferred = await braked(ana);
  const late = await braked(ana, { eventIn: '50 minutes' });
  if (deferred.row.outcome !== 'diferido' || deferred.after.status !== 'deferred' || deferred.after.execution_attempt_count !== 0
      || deferred.attempts !== 0 || Math.abs(new Date(deferred.after.due_at) - deferred.fence.now - 3600_000) > 1000
      || deferred.kase !== 'active' || deferred.badInput !== 'registration_reminder_health_invalid_input'
      || deferred.noLease !== 'current_action_lease_not_found') fail('el freno difiere una hora', deferred);
  if (late.row.outcome !== 'tarde' || late.after.status !== 'cancelled' || late.kase !== 'cancelled'
      || late.sequenceStatus !== 'completed') {
    fail('el freno cerca del evento cierra', late);
  }
  // Otra accion: la confirmacion de alguien que todavia no la recibio.
  const other = await member('t6-otra');
  const otherRow = await register_(other);
  const otherCase = flowRow(otherRow, reminderId).recovery_case_id;
  const [firstAction] = await actionsOf(otherCase);
  other.reminder = firstAction;
  const untouched = await rolledBack(async () => {
    const fence = await claim(other.label, firstAction.id);
    await reevaluate(firstAction.id, fence, null);
    const before = one(await sql('select status, due_at, lease_owner from public.scheduled_actions where id = $1',
      [firstAction.id]), 'a');
    const row = one(await asService(async () => (await db.query(HEALTH_SQL,
      [firstAction.id, fence.worker, fence.lease, fence.now, 'meta_salud:rojo'])).rows), 'freno');
    const after = one(await sql('select status, due_at, lease_owner from public.scheduled_actions where id = $1',
      [firstAction.id]), 'a');
    return { row, same: JSON.stringify(before) === JSON.stringify(after) };
  });
  if (untouched.row.outcome !== 'no_es_recordatorio' || !untouched.same) fail('otra accion no se toca', untouched);
  // Un toque siguiente de otra secuencia (la misma accion con la secuencia de un nativo cualquiera): no se toca.
  const otherSequence = await rolledBack(async () => {
    await dueNow(ana, { confirmedAgo: '3 days' });
    const fence = await claim(ana.label, ana.reminder.id);
    await reevaluate(ana.reminder.id, fence, evidence(ana, fence.now));
    await sql("update public.followup_sequences set reason = 'recovery' where recovery_case_id = $1", [ana.caseId]);
    return one(await asService(async () => (await db.query(HEALTH_SQL,
      [ana.reminder.id, fence.worker, fence.lease, fence.now, 'meta_salud:rojo'])).rows), 'freno').outcome;
  });
  if (otherSequence !== 'no_es_recordatorio') fail('un toque de otra secuencia no se toca', otherSequence);
  results.r2 = { otra_secuencia: otherSequence, freno: deferred.row.outcome, cerca_del_evento: late.row.outcome, otra: untouched.row.outcome };
}

// ---------------------------------------------------------------------------
// 8. El recordatorio sale.
// ---------------------------------------------------------------------------
{
  await dueNow(ana);
  const reserved = await reserve(ana, ana.reminder.id);
  const step = one(await asService(async () => (await db.query('select * from public.flow_engine_execution_context_v1($1)',
    [ana.reminder.id])).rows), 'contexto del paso');
  const started = await startNew(reserved);
  await accept(ana, reserved);
  const sequence = await sequenceOf(ana.caseId);
  if (step.step_key !== 'native_touch_2' || JSON.stringify(step.template_variables) !== JSON.stringify(['nombre'])
      || started.outcome !== 'request_started' || sequence.status !== 'completed'
      || sequence.automatic_messages_accepted !== 2) fail('el recordatorio sale', { step, started, sequence });
  results.sale = { paso: step.step_key, secuencia: sequence.completion_reason };
}

await db.close();
console.log(JSON.stringify(results, null, 2));
