// El mismo movil en dos formas ya no traba el caso (1.54.3, migraciones
// 20261219100000 y 20261219200000).
//
// Por que: en Vanessa (19/12, lectura del diagnostico) una prueba de entrada
// por WhatsApp creo la identidad con 521... y la conversacion 4; el carrito de
// Hotmart trajo 52..., el arranque nativo busco la identidad solo por numero
// exacto y creo otra, sin conversacion; el envio entro en la conversacion 4 y
// record_and_finalize_followup_acceptance choco con el indice unico del puntero
// (23505): el caso quedo delivery_unknown, sin seguimientos, y todo carrito
// nuevo de esa persona contesta ya_en_curso.
//
// Datos: el mundo de ATT1 de validate_flow_engine_motor_v1.mjs (la cadena
// entera) con el carrito nativo de un toque de
// validate_flow_engine_native_cart.mjs. La persona es de Mexico: el carrito trae
// 52 + 10 digitos y la identidad que ya existe (la de su entrada por WhatsApp)
// tiene 521 + 10, activa, de la bandeja de la instancia, con la conversacion de
// Chatwoot en el puntero y su fila de conversations en draft_only, como la deja
// la admision entrante.
//
// Prueba:
//   0. la forma: cada migracion cambia exactamente su funcion, sin funciones
//      nuevas ni otros atributos ni permisos; correrla dos veces aborta;
//   1. rojo: sin las migraciones, el arranque crea otra identidad con 52... y la
//      aceptacion en la conversacion de la de 521... da 23505;
//   2. verde de 20261219100000 (sin la del arranque): la aceptacion pasa, el
//      caso queda con su conversacion bajo su identidad, el puntero se queda en
//      la de 521... y queda el evento channel_identity_conversation_pointer_kept;
//      sin choque el puntero avanza como antes;
//   3. verde de 20261219200000: el arranque reusa la identidad de 521... (no
//      crea otra), la aceptacion pasa sin evento; una identidad de la otra forma
//      de OTRO contacto no se reusa (el arranque crea la suya, como antes) y la
//      aceptacion la salva la red de 20261219100000.
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { buildWorld, fail, one, root, sameSet, expectError } from './validate_flow_engine_motor_v1.mjs';

const KEEP = '20261219100000_followup_acceptance_keeps_foreign_conversation_pointer_v1.sql';
const VARIANTS = '20261219200000_flow_engine_native_identity_by_phone_variants_v1.sql';
const ACCEPT = 'record_and_finalize_followup_acceptance(uuid,uuid,text,bigint,text,text,text,timestamp with time zone)';
const ADMIT_NATIVE = '_flow_engine_admit_native_flow(flow_controls,webhook_events,uuid,text,timestamp with time zone,bigint,bigint,text)';
const KEPT_EVENT = 'channel_identity_conversation_pointer_kept';
const maribel = JSON.parse(readFileSync(join(root,
  'tests/fixtures/chatwoot_message_templates_inbox_13_maribel_reconstruida_20261027.json'), 'utf8')).message_templates[0];
const results = {};

const names = readdirSync(join(root, 'supabase/migrations')).filter((n) => n.endsWith('.sql')).sort();
// Despues va solo la etiqueta que se elija (20261222100000, flow-chosen-labels-v1): no toca estas dos funciones.
const CHOSEN = '20261222100000_flow_chosen_labels_v1.sql';
// Y la de los carritos sin mensaje (20261223200000, DAN-265).
const CARTS = '20261223200000_carts_left_without_message_v1.sql';
if (JSON.stringify(names.slice(-4)) !== JSON.stringify([KEEP, VARIANTS, CHOSEN, CARTS])) {
  fail('las dos migraciones tienen que ser las ultimas de la cadena antes de la etiqueta', names.slice(-5));
}

// ---------------------------------------------------------------------------
// El mundo: ATT1 sin las dos migraciones, con el carrito nativo de un toque.
// ---------------------------------------------------------------------------
const world = await buildWorld({ skip: [KEEP, VARIANTS] });
const { db, A, INSTANCE, register, cycle, versionItem, cartFor, person, reserve, startNew, dbNow } = world;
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
const applyFile = async (file) => db.exec(readFileSync(file, 'utf8').replace(
  /create extension if not exists pgcrypto;/gi, '-- pgcrypto is built into PGlite'));
const snapshot = async () => new Map((await sql(`
  select p.oid::regprocedure::text as signature, pg_get_functiondef(p.oid) as definition,
         coalesce(p.proacl::text, '') as acl, p.prosecdef, p.provolatile, p.proconfig::text as config
  from pg_proc p where p.pronamespace = 'public'::regnamespace and p.prokind = 'f'
`)).map((row) => [row.signature, row]));
// 0. La forma: aplica la migracion y verifica que cambio solo su funcion.
const applyChecked = async (migration, signature, marker, already) => {
  const before = await snapshot();
  await applyFile(join(root, 'supabase/migrations', migration));
  const after = await snapshot();
  const changed = [...before.keys()].filter((s) => after.has(s) && after.get(s).definition !== before.get(s).definition);
  const added = [...after.keys()].filter((s) => !before.has(s));
  const removed = [...before.keys()].filter((s) => !after.has(s));
  const attributes = [...before.keys()].filter((s) => after.has(s)
    && ['acl', 'prosecdef', 'provolatile', 'config'].some((k) => after.get(s)[k] !== before.get(s)[k]));
  if (!sameSet(changed, [signature]) || added.length !== 0 || removed.length !== 0 || attributes.length !== 0) {
    fail(`${migration} cambio otra cosa`, { changed, added, removed, attributes });
  }
  if (!after.get(signature).definition.includes(marker)) fail(`${migration}: falta la marca`, marker);
  try {
    await applyFile(join(root, 'supabase/migrations', migration));
    fail(`${migration}: correrla dos veces tendria que abortar`);
  } catch (error) {
    if (error.message !== already) fail(`${migration}: la segunda corrida aborto por otra cosa`, error.message);
  }
  await db.exec('rollback').catch(() => {});
  return { cambiadas: changed, nuevas: added.length };
};

const CART = {
  esquema: 'setter-flujo/v1', flujo: 'carrito_nativo', producto: A.funnel, estado: 'borrador', nombre: 'Carrito nativo',
  dispara: { evento: 'carrito' }, entra: { permiso: 'formulario', contesto_a: [] },
  pasos: [{ plantilla: maribel.name, idioma: maribel.language, variables: ['nombre', 'producto'] }],
  termina: { si: ['compra'], vence: '1d' }, horario: 'siempre',
  topes: { bolsa: 'att1-carrito-nativo', por_dia: 150, total: 3000,
    repeticion: { una_por: 'persona_y_oferta', otra_despues_de: '0m' } },
  prioridad: { le_gana_a: [], no_arranca_mientras: [] },
};
const flowId = await register(A.funnel, 'carrito_nativo');
await cycle([versionItem(flowId, A.funnel, 'carrito_nativo', CART)], 'v1 de carrito_nativo');
const proposalId = one(await sql('select proposal_id from public.flow_definitions where flow_id = $1 and version = 1',
  [flowId]), 'propuesta').proposal_id;
const opened = JSON.parse(one(await sql('select public._flow_engine_open_native_flow($1, $2, $3)::text as r',
  [flowId, proposalId, A.timezone]), 'abrir').r);
if (!opened.ok || opened.state !== 'cohorte') fail('abrir el carrito nativo', opened);
const account = `chatwoot:${A.accountId}`;

// Una persona de Mexico: el carrito con 52 + 10 y, si se pide, la identidad de
// su entrada por WhatsApp con 521 + 10 (de ella o de otro contacto), con la
// conversacion de Chatwoot en el puntero y su fila en draft_only.
let prefixSerial = 0;
const mexican = async (label, { inbound = 'own' } = {}) => {
  prefixSerial += 1;
  const lead = person(label, A, `52555${String(prefixSerial).padStart(3, '0')}00`);
  lead.country = '52';
  lead.iso = 'MX';
  if (!/^52[0-9]{10}$/.test(lead.phone)) fail(`${label}: el telefono no es 52 + 10`, lead.phone);
  lead.variant = `521${lead.phone.slice(2)}`;
  await cartFor(lead);
  await sql(`insert into public.flow_cohort_members (flow_id, contact_id, added_by_ref) values ($1, $2, 'dan')`,
    [flowId, lead.contact]);
  if (inbound !== 'none') {
    const owner = inbound === 'own' ? lead.contact
      : one(await sql('insert into public.contacts (full_name, email, phone) values (null, null, null) returning id'),
        'contacto de WhatsApp').id;
    lead.inboundContact = owner;
    lead.inboundIdentity = one(await sql(`insert into public.channel_identities
        (contact_id, channel, account_id, external_user_id, external_conversation_id, identity_status, metadata)
      values ($1, 'whatsapp', $2, $3, $4, 'active', jsonb_build_object('inbox_id', $5::text)) returning id`,
    [owner, account, lead.variant, lead.chatwoot, String(A.inboxId)]), 'identidad de 521').id;
    lead.inboundConversation = one(await sql(`insert into public.conversations
        (contact_id, channel_identity_id, status, automation_status, human_takeover, commercial_context)
      values ($1, $2, 'active', 'draft_only', false, jsonb_build_object('chatwoot_conversation_id', $3::text))
      returning id`, [owner, lead.inboundIdentity, lead.chatwoot]), 'conversacion de la entrada').id;
  }
  return lead;
};
const admitNative = async (lead) => one((await asService(async () => (await db.query(
  'select * from public.admit_flow_engine_event_v1($1::jsonb, $2::jsonb)',
  [JSON.stringify(INSTANCE), JSON.stringify({
    fuente: 'hotmart', tipo: 'carrito', evento_id: lead.event, producto_ref: A.funnel, oferta: lead.offer.offer_code,
    contacto_id: lead.contact, momento: lead.cartArgs[6], chatwoot: { account_id: A.accountId, inbox_id: A.inboxId },
    destino: lead.phone,
  })])).rows)).filter((row) => row.flow_id === flowId), `admision de ${lead.label}`);
let wamid = 0;
const ACCEPT_SQL = 'select * from public.record_and_finalize_followup_acceptance($1,$2,$3,$4,$5,$6,$7,$8)';
const acceptArgs = async (lead, reserved) => {
  wamid += 1;
  return [reserved.actionId, reserved.attempt.id, reserved.worker, reserved.lease, lead.chatwoot,
    `variantes-wamid-${wamid}`, `Texto sembrado variantes ${wamid}`, await dbNow()];
};
// Arranca el carrito nativo y deja el intento en request_started.
const startAndSend = async (lead) => {
  const started = await admitNative(lead);
  if (started.outcome !== 'motor_arranco' || started.created !== true) fail(`${lead.label}: el carrito arranca`, started);
  const reserved = await reserve({ label: lead.label, chatwoot: lead.chatwoot }, started.scheduled_action_id);
  const send = await startNew(reserved);
  if (send.outcome !== 'request_started') fail(`${lead.label}: el arranque del envio`, send);
  return { started, reserved };
};
const identitiesOf = async (lead) => sql(`select id, contact_id, external_user_id, external_conversation_id
  from public.channel_identities where channel = 'whatsapp' and account_id = $1 and external_user_id in ($2, $3)
  order by external_user_id`, [account, lead.phone, lead.variant]);
const caseOf = async (caseId) => one(await sql('select * from public.recovery_cases where id = $1', [caseId]), 'caso');
const keptEvents = async (caseId) => sql(`select data from public.conversation_events
  where recovery_case_id = $1 and event_type = $2`, [caseId, KEPT_EVENT]);

// ---------------------------------------------------------------------------
// 1. Rojo: sin las migraciones.
// ---------------------------------------------------------------------------
const red = await mexican('variantes-rojo');
const redSend = await startAndSend(red);
const redCase = await caseOf(redSend.started.recovery_case_id);
const redIdentities = await identitiesOf(red);
if (redIdentities.length !== 2 || redCase.selected_channel_identity_id === red.inboundIdentity) {
  fail('sin la migracion del arranque se crea otra identidad con 52', { redIdentities, redCase });
}
const redArgs = await acceptArgs(red, redSend.reserved);
const redError = await expectError(db, 'sin las migraciones la aceptacion choca',
  () => db.query(ACCEPT_SQL, redArgs), { code: '23505' });
results.sin_las_migraciones = { identidades: redIdentities.length, aceptacion: redError.code,
  indice: redError.constraint ?? null };

// ---------------------------------------------------------------------------
// 2. Verde de 20261219100000 (la del arranque todavia no).
// ---------------------------------------------------------------------------
results.forma_aceptacion = await applyChecked(KEEP, ACCEPT, 'followup_acceptance_keeps_foreign_conversation_pointer',
  'followup_acceptance_keeps_pointer_already_applied');
// El intento del rojo se acepta ahora con los mismos datos.
const keptRows = (await db.query(ACCEPT_SQL, redArgs)).rows;
if (keptRows.length !== 1 || keptRows[0].status !== 'accepted_by_chatwoot') fail('con la red la aceptacion pasa', keptRows);
const keptCase = await caseOf(redSend.started.recovery_case_id);
const keptConversation = one(await sql('select * from public.conversations where id = $1', [keptCase.conversation_id]),
  'conversacion del caso');
const keptIdentities = await identitiesOf(red);
const inboundRow = keptIdentities.find((row) => row.id === red.inboundIdentity);
const caseRow = keptIdentities.find((row) => row.id === keptCase.selected_channel_identity_id);
if (keptConversation.channel_identity_id !== keptCase.selected_channel_identity_id
    || keptConversation.commercial_context.chatwoot_conversation_id !== red.chatwoot
    || keptConversation.id === red.inboundConversation) {
  fail('la conversacion del caso queda bajo su propia identidad', keptConversation);
}
if (inboundRow.external_conversation_id !== red.chatwoot || caseRow.external_conversation_id !== null) {
  fail('el puntero se queda en la identidad de 521', keptIdentities);
}
const sequence = one(await sql('select * from public.followup_sequences where recovery_case_id = $1',
  [keptCase.id]), 'secuencia');
const attempt = one(await sql('select * from public.followup_delivery_attempts where id = $1',
  [redSend.reserved.attempt.id]), 'intento');
if (sequence.conversation_id !== keptCase.conversation_id || attempt.outcome !== 'accepted_by_chatwoot'
    || attempt.phase !== 'completed') {
  fail('la secuencia y el intento quedan aceptados', { sequence, attempt });
}
const kept = await keptEvents(keptCase.id);
if (kept.length !== 1 || kept[0].data.pointer_channel_identity_id !== red.inboundIdentity
    || kept[0].data.case_channel_identity_id !== keptCase.selected_channel_identity_id
    || kept[0].data.chatwoot_conversation_id !== red.chatwoot
    || kept[0].data.attempt_id !== redSend.reserved.attempt.id) {
  fail('el evento del puntero conservado', kept);
}
// La conversacion de la entrada no se toca.
const inboundConversation = one(await sql('select automation_status, version from public.conversations where id = $1',
  [red.inboundConversation]), 'conversacion de la entrada');
if (inboundConversation.automation_status !== 'draft_only') fail('la conversacion de la entrada', inboundConversation);
// Sin choque, el puntero avanza como antes y no hay evento.
const clean = await mexican('variantes-sin-choque', { inbound: 'none' });
const cleanSend = await startAndSend(clean);
const cleanAccepted = (await db.query(ACCEPT_SQL, await acceptArgs(clean, cleanSend.reserved))).rows;
const cleanIdentities = await identitiesOf(clean);
if (cleanAccepted[0]?.status !== 'accepted_by_chatwoot' || cleanIdentities.length !== 1
    || cleanIdentities[0].external_user_id !== clean.phone || cleanIdentities[0].external_conversation_id !== clean.chatwoot
    || (await keptEvents(cleanSend.started.recovery_case_id)).length !== 0) {
  fail('sin choque el puntero avanza como antes', { cleanAccepted, cleanIdentities });
}
results.red_de_la_aceptacion = { aceptacion: keptRows[0].status, puntero: 'se queda en la de 521',
  evento: KEPT_EVENT, sin_choque: 'avanza' };

// ---------------------------------------------------------------------------
// 3. Verde de 20261219200000: el arranque reusa la identidad de la otra forma.
// ---------------------------------------------------------------------------
results.forma_arranque = await applyChecked(VARIANTS, ADMIT_NATIVE, 'flow_engine_native_identity_by_phone_variants',
  'flow_engine_native_identity_variants_already_applied');
const reuse = await mexican('variantes-reusa');
const reuseSend = await startAndSend(reuse);
const reuseCase = await caseOf(reuseSend.started.recovery_case_id);
const reuseIdentities = await identitiesOf(reuse);
if (reuseCase.selected_channel_identity_id !== reuse.inboundIdentity || reuseIdentities.length !== 1) {
  fail('el arranque reusa la identidad de 521 y no crea otra', { reuseCase, reuseIdentities });
}
const reuseAccepted = (await db.query(ACCEPT_SQL, await acceptArgs(reuse, reuseSend.reserved))).rows;
const reuseAfter = await caseOf(reuseSend.started.recovery_case_id);
if (reuseAccepted[0]?.status !== 'accepted_by_chatwoot' || reuseAfter.conversation_id !== reuse.inboundConversation
    || (await keptEvents(reuseAfter.id)).length !== 0) {
  fail('con la identidad reusada la aceptacion pasa sin evento', { reuseAccepted, reuseAfter });
}
// Prefiere la que tiene conversacion: si hay de las dos formas del mismo contacto, la de 521 con conversacion.
const both = await mexican('variantes-dos-identidades');
const bare = one(await sql(`insert into public.channel_identities (contact_id, channel, account_id, external_user_id,
    identity_status, metadata) values ($1, 'whatsapp', $2, $3, 'active', jsonb_build_object('inbox_id', $4::text))
  returning id`, [both.contact, account, both.phone, String(A.inboxId)]), 'identidad de 52 sin conversacion').id;
const bothSend = await startAndSend(both);
const bothCase = await caseOf(bothSend.started.recovery_case_id);
if (bothCase.selected_channel_identity_id !== both.inboundIdentity || bothCase.selected_channel_identity_id === bare) {
  fail('prefiere la identidad con conversacion', bothCase);
}
// La de la otra forma de OTRO contacto no se reusa: el arranque crea la suya, como antes.
const foreign = await mexican('variantes-otro-contacto', { inbound: 'other' });
const foreignSend = await startAndSend(foreign);
const foreignCase = await caseOf(foreignSend.started.recovery_case_id);
const foreignIdentities = await identitiesOf(foreign);
const foreignOwn = foreignIdentities.find((row) => row.id === foreignCase.selected_channel_identity_id);
if (!foreignOwn || foreignOwn.external_user_id !== foreign.phone || foreignOwn.contact_id !== foreign.contact
    || foreignIdentities.length !== 2) {
  fail('la identidad de otro contacto no se reusa', { foreignCase, foreignIdentities });
}
const foreignAccepted = (await db.query(ACCEPT_SQL, await acceptArgs(foreign, foreignSend.reserved))).rows;
const foreignKept = await keptEvents(foreignCase.id);
const foreignAfter = await identitiesOf(foreign);
if (foreignAccepted[0]?.status !== 'accepted_by_chatwoot' || foreignKept.length !== 1
    || foreignAfter.find((row) => row.id === foreign.inboundIdentity).contact_id !== foreign.inboundContact
    || foreignAfter.find((row) => row.id === foreign.inboundIdentity).external_conversation_id !== foreign.chatwoot) {
  fail('con otro contacto la aceptacion la salva la red', { foreignAccepted, foreignKept, foreignAfter });
}
results.arranque_por_variantes = { reusa: 'la de 521', prefiere: 'la que tiene conversacion',
  otro_contacto: 'crea la suya y acepta por la red' };

await db.close();
console.log(JSON.stringify({ ok: true, ...results }));
