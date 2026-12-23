// Los carritos que se quedaban sin mensaje (migracion 20261223200000).
//
// Datos: el mundo de ATT1 de validate_flow_engine_motor_v1.mjs (la cadena
// entera) con el carrito nativo de un toque de
// validate_flow_engine_native_cart.mjs y repeticion de 30 dias. El carrito, el
// pago rechazado, la ficha y la compra son las capturas de
// tests/fixtures/ con persona, fecha, producto y oferta sustituidos. Las
// personas son sinteticas.
//
// El mismo recorrido corre dos veces: sin la migracion (el antes, la falla
// reproducida) y con ella. Los casos que tienen que seguir frenando dan lo
// mismo en las dos.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { buildWorld, fail, one, root, sameSet } from './validate_flow_engine_motor_v1.mjs';

const MIGRATION = '20261223200000_carts_left_without_message_v1.sql';
const fixture = (name) => JSON.parse(readFileSync(join(root, 'tests/fixtures', name), 'utf8'));
const maribel = fixture('chatwoot_message_templates_inbox_13_maribel_reconstruida_20261027.json').message_templates[0];
const CART_CAPTURED = fixture('hotmart_cart_abandonment_rejected_v1.json').payload;
const REFUSAL_CAPTURED = fixture('hotmart_purchase_canceled_att1_20261019.json').eventos[0].payload;
const SLIP_CAPTURED = fixture('hotmart_payment_slip_printed_att1_20261018.json').eventos[0].payload;
const PURCHASE_CAPTURED = fixture('hotmart_purchase_approved_att1_bienvenida_20261026.json').payload;
const DAY = 24 * 60;

// ---------------------------------------------------------------------------
// 0. La forma: la migracion cambia esas cuatro funciones, suma dos que no son
//    de ningun rol de la API, no toca las de Johanna y no se aplica dos veces.
// ---------------------------------------------------------------------------
const shape = async () => {
  let report;
  const snapshot = async (db) => new Map((await db.query(`
    select p.oid::regprocedure::text as signature, pg_get_functiondef(p.oid) as definition,
           coalesce(p.proacl::text, '') as acl,
           has_function_privilege('service_role', p.oid, 'execute') as service_x,
           has_function_privilege('anon', p.oid, 'execute')
             or has_function_privilege('authenticated', p.oid, 'execute') as api_x
      from pg_proc p where p.pronamespace = 'public'::regnamespace and p.prokind = 'f'
  `)).rows.map((row) => [row.signature, row]));
  const world = await buildWorld({ skip: [MIGRATION] });
  const { db } = world;
  const text = readFileSync(join(root, 'supabase/migrations', MIGRATION), 'utf8');
  const before = await snapshot(db);
  await db.exec(text);
  const after = await snapshot(db);
  const changed = [...before.keys()].filter((s) => after.has(s) && after.get(s).definition !== before.get(s).definition);
  const added = [...after.keys()].filter((s) => !before.has(s));
  const removed = [...before.keys()].filter((s) => !after.has(s));
  const aclChanged = [...before.keys()].filter((s) => after.has(s) && after.get(s).acl !== before.get(s).acl);
  if (!sameSet(changed, [
    '_correlate_portable_hotmart_purchase_intent(uuid)',
    'admit_portable_hotmart_purchase_approved(text,text,integer,text,jsonb,text,text)',
    'admit_portable_observed_lead_precheckout(text,text,integer,text,jsonb,jsonb)',
    '_flow_engine_admit_native_flow(flow_controls,webhook_events,uuid,text,timestamp with time zone,bigint,bigint,text)',
  ]) || !sameSet(added, [
    '_purchase_intent_submitted_between(uuid,timestamp with time zone,timestamp with time zone,timestamp with time zone)',
    '_flow_engine_case_may_have_sent(uuid)',
  ]) || removed.length !== 0 || aclChanged.length !== 0) {
    fail('la migracion cambio otra cosa', { changed, added, removed, aclChanged });
  }
  for (const signature of added) {
    if (after.get(signature).service_x || after.get(signature).api_x) fail(`${signature}: no es de ningun rol de la API`);
  }
  try {
    await db.exec(text);
    fail('aplicarla dos veces tendria que abortar');
  } catch (error) {
    if (!/already exists|carts_left_without_message_unexpected_definition/.test(error.message)) throw error;
  }
  await db.exec('rollback').catch(() => {});
  report = { cambiadas: changed.length, nuevas: added.length };
  await db.close();
  return report;
};

const scenario = async (migrated) => {
  const world = await buildWorld({ skip: migrated ? [] : [MIGRATION] });
  const { db, A, INSTANCE, register, cycle, versionItem, dbNow, reserve, startNew, accept } = world;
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
  const at = (base, minutes) => new Date(base.getTime() + minutes * 60_000);
  const offer = A.offers.at(-1);

  const flowId = await register(A.funnel, 'carrito_nativo');
  await cycle([versionItem(flowId, A.funnel, 'carrito_nativo', {
    esquema: 'setter-flujo/v1', flujo: 'carrito_nativo', producto: A.funnel, estado: 'borrador', nombre: 'Carrito nativo',
    dispara: { evento: 'carrito' }, entra: { permiso: 'formulario', contesto_a: [] },
    pasos: [{ plantilla: maribel.name, idioma: maribel.language, variables: ['nombre', 'producto'] }],
    termina: { si: ['compra'], vence: '1d' }, horario: 'siempre',
    topes: { bolsa: 'att1-carrito-nativo', por_dia: 150, total: 3000,
      repeticion: { una_por: 'persona_y_oferta', otra_despues_de: '30d' } },
    prioridad: { le_gana_a: [], no_arranca_mientras: [] },
  })], 'v1 del carrito nativo');
  const proposal = one(await sql('select proposal_id from public.flow_definitions where flow_id = $1 and version = 1',
    [flowId]), 'propuesta').proposal_id;
  const opened = JSON.parse(one(await sql('select public._flow_engine_open_native_flow($1, $2, $3)::text as r',
    [flowId, proposal, A.timezone]), 'abrir').r);
  if (!opened.ok) fail('abrir el carrito nativo', opened);

  let serial = 0;
  // Una persona: un movil y un mail. El contacto es el que el bridge resuelve
  // para sus eventos.
  const person = () => {
    serial += 1;
    const n = String(serial).padStart(2, '0');
    return { name: `Persona Sintetica ${n}`, email: `persona-${n}@example.test`, other: `persona-${n}-otro@example.test`,
      phone: `120255507${n}`, otherPhone: `120255508${n}`, chatwoot: String(970000 + serial), contact: null };
  };
  // El envio del formulario de la landing, hace `minutesAgo` minutos.
  const form = async (who, minutesAgo, { email = who.email, phone = who.phone, consent = true } = {}) => {
    serial += 1;
    const submittedAt = at(await dbNow(), -minutesAgo);
    const id = `carritos-form-${serial}`;
    const pageUrl = `https://${offer.page_host}${offer.page_path}`;
    const checkoutUrl = `https://pay.hotmart.com/${A.hotlink}?off=${offer.offer_code}&checkoutMode=10`;
    const version = consent ? '1.1.0' : '1.0.0';
    const rawConsent = consent
      ? { marketing_optin: true, whatsapp_contact: true, copy_version: A.copyVersion }
      : { marketing_optin: false, notice: 'aviso sin optin' };
    const raw = {
      id, event: 'lead.precheckout', version, created_at: submittedAt.toISOString(),
      source: { system: 'landing', site: offer.site, aliado: A.brand, landing_id: offer.landing_id, page_url: pageUrl },
      data: {
        buyer: { name: who.name, email, phone: `+${phone}`, phone_country_code: '1', phone_national: phone.slice(1) },
        product: { hotlink: A.hotlink, id: null, name: A.productName, price: Number(A.price), currency: A.currency },
        offer: { code: offer.offer_code }, checkout_url: checkoutUrl,
        checkout_country: { iso: 'US', source: 'phone_country_code' }, consent: rawConsent,
      },
      dedupe_key: `${offer.site}:${offer.offer_code}:${email}`,
    };
    const canonical = {
      external_submission_id: id, event_type: 'PRECHECKOUT_FORM_SUBMITTED', contract_version: version,
      submitted_at: raw.created_at,
      source: { tenant_ref: A.tenant, funnel_ref: A.funnel, landing_ref: offer.landing_id, page_url: pageUrl, aliado: A.brand },
      identity: { email, phone, phone_valid: true, phone_country_iso: 'US' },
      lead: { full_name: who.name },
      commerce: { product_ref: A.hotlink, product_name: A.productName, offer_ref: offer.offer_code,
        price: String(A.price), currency: A.currency, checkout_url: checkoutUrl },
      dedupe_key: raw.dedupe_key,
      consent: { terms_accepted: false, privacy_accepted: false, marketing_optin: consent, whatsapp_contact: consent,
        copy_version: consent ? A.copyVersion : 'lead-precheckout-v1-no-explicit-optin' },
      assurance: { provisional: false, provider_observed: true, activation_authorized: consent },
    };
    const admitted = one(await sql(
      'select * from public.admit_portable_observed_lead_precheckout($1,$2,$3,$4,$5::jsonb,$6::jsonb)',
      [A.tenant, A.funnel, A.bindingVersion, id, JSON.stringify(raw), JSON.stringify(canonical)]), 'formulario');
    if (admitted.outcome !== 'inserted') fail('formulario', admitted);
    return admitted.purchase_intent_id;
  };
  const intentOf = async (id) => one(await sql(`select normalized_email as email, normalized_phone as phone,
    lifecycle_state as state, current_classification as classification,
    whatsapp_contact_authorized as whatsapp, activation_authorized as activation
    from public.purchase_intents where id = $1`, [id]), 'intencion');
  const ensureContact = async (who, eventId) => {
    if (who.contact) return;
    who.contact = one(await sql(`insert into public.contacts (full_name, email, phone, country_iso)
      values ($1,$2,$3,'MX') returning id`, [who.name, who.email, who.phone]), 'contacto').id;
    await db.query(`insert into public.contact_points (contact_id, type, raw_value, normalized_value, source, source_event_id)
      values ($1,'email',$2,$2,'hotmart',$4), ($1,'phone',$3,$3,'hotmart',$4)`, [who.contact, who.email, who.phone, eventId]);
  };
  const correlationOf = async (eventId) => {
    const row = one(await sql(`select outcome, reason_code from public.hotmart_purchase_intent_correlations
      where webhook_event_id = $1`, [eventId]), 'correlacion');
    return `${row.outcome}:${row.reason_code}`;
  };
  // Un carrito de Hotmart, admitido y correlacionado.
  const cartEvent = async (who, { email = who.email, phone = who.phone } = {}) => {
    serial += 1;
    const payload = structuredClone(CART_CAPTURED);
    payload.id = `carritos-cart-${serial}`;
    payload.creation_date = at(await dbNow(), -30).getTime();
    payload.data.product = { id: A.productId, name: A.productName };
    payload.data.offer = { code: offer.offer_code };
    payload.data.buyer = { name: who.name, email, phone };
    const admitted = one(await sql(
      'select * from public.admit_portable_hotmart_cart_abandonment($1,$2,$3,$4,$5::jsonb,$6,$7)',
      [A.tenant, A.funnel, A.bindingVersion, payload.id, JSON.stringify(payload), email, phone]), 'carrito');
    if (admitted.outcome !== 'inserted') fail('carrito', admitted);
    return { id: admitted.webhook_event_id, momento: new Date(payload.creation_date).toISOString() };
  };
  // El carrito entero: la admision, el contacto y el arranque del motor nativo.
  const cart = async (who, identity = {}) => {
    const event = await cartEvent(who, identity);
    await ensureContact(who, event.id);
    await db.query(`insert into public.flow_cohort_members (flow_id, contact_id, added_by_ref)
      values ($1, $2, 'dan') on conflict do nothing`, [flowId, who.contact]);
    const flowEvent = { fuente: 'hotmart', tipo: 'carrito', evento_id: event.id, producto_ref: A.funnel,
      oferta: offer.offer_code, contacto_id: who.contact, momento: event.momento,
      chatwoot: { account_id: A.accountId, inbox_id: A.inboxId }, destino: who.phone };
    const rows = await asService(async () => (await db.query('select * from public.admit_flow_engine_event_v1($1::jsonb, $2::jsonb)',
      [JSON.stringify(INSTANCE), JSON.stringify(flowEvent)])).rows);
    const row = one(rows.filter((candidate) => candidate.flow_id === flowId), 'arranque del carrito');
    return {
      correlation: await correlationOf(event.id),
      start: row.outcome === 'motor_arranco' ? 'arranco' : row.reason,
      action: row.scheduled_action_id, case: row.recovery_case_id,
    };
  };
  // El envio de punta a punta. Devuelve el estado y el telefono al que sale.
  const send = async (who, started) => {
    const lead = { label: `envio-${who.chatwoot}`, chatwoot: who.chatwoot };
    const reserved = await reserve(lead, started.action);
    const context = await asService(async () => one((await db.query(
      'select * from public.get_followup_execution_context($1, $2, $3, $4)',
      [started.action, reserved.worker, reserved.lease, reserved.now])).rows, 'contexto'));
    if (context.buyer_phone !== who.phone) fail('el envio sale a otro telefono', { to: context.buyer_phone, expected: who.phone });
    const request = await startNew(reserved);
    if (request.outcome !== 'request_started') return { sent: request.reason };
    await accept(lead, reserved);
    return { sent: 'aceptado', reserved };
  };
  const cartAndSend = async (who, identity = {}) => {
    const started = await cart(who, identity);
    const result = { correlation: started.correlation, start: started.start };
    if (started.start === 'arranco') result.sent = (await send(who, started)).sent;
    return result;
  };
  const short = (result) => [result.correlation, result.start, result.sent].filter(Boolean).join(' | ');

  const results = {};

  // -------------------------------------------------------------------------
  // 1. Formulario repetido: alguno de sus formularios cae en la ventana.
  // -------------------------------------------------------------------------
  {
    const who = person();
    await form(who, 3 * DAY);
    await form(who, 40);
    results.repetido_carrito = short(await cartAndSend(who));
  }
  {
    const who = person();
    await form(who, 3 * DAY);
    await form(who, 2 * DAY);
    results.todos_viejos = short(await cartAndSend(who));
  }
  {
    // Pago rechazado.
    const who = person();
    await form(who, 3 * DAY);
    await form(who, 40);
    const payload = structuredClone(REFUSAL_CAPTURED);
    payload.id = `carritos-refusal-${who.chatwoot}`;
    payload.creation_date = at(await dbNow(), -30).getTime();
    payload.data.product = { ...payload.data.product, id: A.productId, name: A.productName };
    payload.data.buyer = { ...payload.data.buyer, name: who.name, email: who.email, checkout_phone: who.phone };
    payload.data.purchase.offer.code = offer.offer_code;
    const admitted = one(await sql('select * from public.admit_portable_hotmart_payment_failure($1,$2,$3,$4,$5::jsonb,$6,$7)',
      [A.tenant, A.funnel, A.bindingVersion, payload.id, JSON.stringify(payload), who.email, who.phone]), 'rechazo');
    results.repetido_pago_rechazado = await correlationOf(admitted.webhook_event_id);
  }
  {
    // Ficha impresa.
    const who = person();
    await form(who, 3 * DAY);
    await form(who, 40);
    const payload = structuredClone(SLIP_CAPTURED);
    payload.id = `carritos-slip-${who.chatwoot}`;
    payload.creation_date = at(await dbNow(), -30).getTime();
    payload.data.product = { ...payload.data.product, id: A.productId, name: A.productName };
    payload.data.buyer = { ...payload.data.buyer, name: who.name, email: who.email, checkout_phone: who.phone };
    payload.data.purchase.offer.code = offer.offer_code;
    const admitted = one(await sql('select * from public.admit_portable_hotmart_payment_slip_v2($1,$2,$3,$4,$5::jsonb,$6,$7)',
      [A.tenant, A.funnel, A.bindingVersion, payload.id, JSON.stringify(payload), who.email, who.phone]), 'ficha');
    results.repetido_ficha = await correlationOf(admitted.webhook_event_id);
  }
  const purchase = async (who, { email = who.email, phone = who.phone } = {}) => {
    serial += 1;
    const payload = structuredClone(PURCHASE_CAPTURED);
    const now = await dbNow();
    const shift = now.getTime() - 60_000 - payload.creation_date;
    for (const key of ['approved_date', 'order_date']) payload.data.purchase[key] += shift;
    payload.creation_date += shift;
    payload.id = `carritos-purchase-${serial}`;
    payload.data.buyer = { ...payload.data.buyer, name: who.name, email, checkout_phone: phone };
    payload.data.product = { ...payload.data.product, id: A.productId };
    payload.data.purchase.offer.code = offer.offer_code;
    payload.data.purchase.transaction = `HPCARRITOS${serial}`;
    const admitted = one(await sql('select * from public.admit_portable_hotmart_purchase_approved($1,$2,$3,$4,$5::jsonb,$6,$7)',
      [A.tenant, A.funnel, A.bindingVersion, payload.id, JSON.stringify(payload), email, phone]), 'compra');
    if (admitted.outcome !== 'inserted') fail('compra', admitted);
    const row = one(await sql('select outcome, reason_code from public.portable_hotmart_purchase_correlations where webhook_event_id = $1',
      [admitted.webhook_event_id]), 'correlacion de la compra');
    return `${row.outcome}:${row.reason_code}`;
  };
  {
    // La ventana de la compra es de 7 dias.
    const who = person();
    const intent = await form(who, 10 * DAY);
    await form(who, 40);
    results.repetido_compra = `${await purchase(who)} | ${(await intentOf(intent)).state}`;
  }
  {
    const who = person();
    const intent = await form(who, 10 * DAY);
    await form(who, 9 * DAY);
    results.compra_todos_viejos = `${await purchase(who)} | ${(await intentOf(intent)).state}`;
  }

  // -------------------------------------------------------------------------
  // 2. El permiso apagado por un evento de Hotmart con otro dato.
  // -------------------------------------------------------------------------
  const switchedOff = async () => {
    const who = person();
    const intent = await form(who, 40);
    await cartEvent(who, { email: who.other });
    const state = await intentOf(intent);
    if (state.activation || !state.whatsapp) fail('el evento con otro mail apaga solo la activacion', state);
    return { who, intent };
  };
  {
    const { who, intent } = await switchedOff();
    results.permiso_apagado = short(await cartAndSend(who));
    results.permiso_apagado_intencion = (await intentOf(intent)).activation;
  }
  {
    const { who, intent } = await switchedOff();
    await db.query('update public.purchase_intents set whatsapp_contact_authorized = false where id = $1', [intent]);
    results.permiso_whatsapp_falso = short(await cartAndSend(who));
  }
  {
    // Baja del contacto.
    const { who } = await switchedOff();
    const event = await cartEvent(who, { email: who.other, phone: who.phone });
    await ensureContact(who, event.id);
    await db.query("update public.contacts set contact_permission = 'opted_out' where id = $1", [who.contact]);
    results.baja_del_contacto = short(await cartAndSend(who));
  }
  {
    // Baja que llego por Chatwoot antes de que hubiera contacto.
    const { who } = await switchedOff();
    await db.query(`insert into public.contact_opt_out_events (channel, purpose, source, canonical_account_id,
        canonical_inbox_id, canonical_conversation_id, canonical_message_id, external_user_id, occurred_at,
        normalized_rule_key, correlation_status)
      values ('whatsapp','cart_recovery','chatwoot',$1,$2,$3,$3,$4,clock_timestamp(),'no_me_escriban','unmatched')`,
    [A.accountId, A.inboxId, Number(who.chatwoot), who.phone]);
    results.baja_por_chatwoot = short(await cartAndSend(who));
  }
  {
    // Conflicto entre formularios (mismo mail, otro telefono): el carrito
    // exacto no vuelve a prender nada.
    const who = person();
    const intent = await form(who, 60);
    await form(who, 40, { phone: who.otherPhone });
    results.conflicto_entre_formularios = short(await cartAndSend(who));
    const state = await intentOf(intent);
    results.conflicto_entre_formularios_permisos = `${state.whatsapp}/${state.activation}`;
  }
  {
    // El telefono nuevo de ese conflicto tampoco recibe.
    const who = person();
    await form(who, 60);
    await form(who, 40, { phone: who.otherPhone });
    who.phone = who.otherPhone;
    results.conflicto_telefono_nuevo = short(await cartAndSend(who));
  }

  // -------------------------------------------------------------------------
  // 3. Mismo telefono con otro mail: queda el ultimo mail.
  // -------------------------------------------------------------------------
  const changedMail = async (first = 60) => {
    const who = person();
    const intent = await form(who, first);
    await form(who, 40, { email: who.other });
    return { who, intent };
  };
  {
    const { who, intent } = await changedMail();
    results.otro_mail = short(await cartAndSend(who, { email: who.other }));
    const state = await intentOf(intent);
    results.otro_mail_queda = state.email === who.other ? 'el ultimo mail' : 'el primero';
  }
  {
    // Los dos problemas juntos: formulario viejo y otro mail.
    const { who } = await changedMail(3 * DAY);
    results.otro_mail_y_viejo = short(await cartAndSend(who, { email: who.other }));
  }
  {
    // Un carrito con el mail anterior: es el conflicto, no sale nada.
    const { who } = await changedMail();
    results.carrito_con_mail_anterior = short(await cartAndSend(who));
  }
  {
    // El mail anterior con otro telefono: nada, ni al nuevo ni al viejo.
    const { who } = await changedMail();
    who.phone = who.otherPhone;
    results.mail_anterior_otro_telefono = short(await cartAndSend(who));
  }
  {
    // El segundo formulario sin permiso de WhatsApp: sigue el freno.
    const who = person();
    const intent = await form(who, 60);
    await form(who, 40, { email: who.other, consent: false });
    results.otro_mail_sin_permiso = short(await cartAndSend(who, { email: who.other }));
    const state = await intentOf(intent);
    results.otro_mail_sin_permiso_intencion = `${state.classification}/${state.whatsapp}`;
  }
  {
    // Dos personas: cada una su intencion, y cada mensaje a su telefono.
    const first = person();
    const second = person();
    const a = await form(first, 50);
    const b = await form(second, 45);
    const one_ = short(await cartAndSend(first));
    const two = short(await cartAndSend(second));
    results.dos_personas = `${a === b ? 'fusionadas' : 'separadas'} || ${one_} || ${two}`;
  }
  {
    // El mail de una con el telefono de la otra: conflicto para las dos.
    const first = person();
    const second = person();
    const a = await form(first, 50);
    const b = await form(second, 45);
    await form(second, 40, { email: first.email });
    const states = [await intentOf(a), await intentOf(b)];
    results.identidades_cruzadas = states.map((s) => `${s.classification}/${s.whatsapp}/${s.email === first.email ? 'mail-1' : 'mail-2'}`).join(' ');
    results.identidades_cruzadas_envios = `${short(await cartAndSend(first))} || ${short(await cartAndSend(second))}`;
  }
  {
    // Compro con el mail anterior: el carrito siguiente no manda.
    const { who } = await changedMail();
    await purchase(who);
    const started = await cart(who, { email: who.other });
    let after = started.start;
    if (started.start === 'arranco') {
      const reserved = await reserve({ label: 'compro', chatwoot: who.chatwoot }, started.action, { expect: 'cancel' });
      after = reserved.decision.reason_code;
    }
    results.compro_con_mail_anterior = after;
  }

  // -------------------------------------------------------------------------
  // 4. La repeticion de 30 dias cuenta solo si el mensaje salio.
  // -------------------------------------------------------------------------
  const startedCart = async () => {
    const who = person();
    await form(who, 40);
    const started = await cart(who);
    if (started.start !== 'arranco') fail('el primer carrito', started);
    return { who, started };
  };
  const closeCase = async (started, status = 'cancelled') => {
    await db.query('update public.recovery_cases set status = $2 where id = $1', [started.case, status]);
  };
  const stepOf = async (id) => one(await sql('select status from public.scheduled_actions where id = $1', [id]), 'accion').status;
  {
    // El mensaje vencio esperando (el caso de las 352).
    const { who, started } = await startedCart();
    await db.query("update public.scheduled_actions set status = 'expired' where id = $1", [started.action]);
    await closeCase(started, 'expired');
    results.no_salio_y_vuelve = short(await cartAndSend(who));
    results.no_salio_vencido_queda = await stepOf(started.action);
  }
  {
    const { who, started } = await startedCart();
    await send(who, started);
    await closeCase(started, 'sequence_exhausted');
    results.salio_y_vuelve = short(await cartAndSend(who));
  }
  {
    // Dos carritos seguidos con el primero pendiente.
    const { who } = await startedCart();
    results.dos_carritos_seguidos = short(await cartAndSend(who));
  }
  {
    // Pedido en vuelo y el caso cerrado.
    const { who, started } = await startedCart();
    const reserved = await reserve({ label: 'en-vuelo', chatwoot: who.chatwoot }, started.action);
    if ((await startNew(reserved)).outcome !== 'request_started') fail('arrancar el pedido en vuelo');
    await closeCase(started);
    results.pedido_en_vuelo = short(await cartAndSend(who));
  }
  for (const [label, outcome] of [['resultado_desconocido', 'delivery_unknown'], ['rechazado_por_chatwoot', 'rejected']]) {
    const { who, started } = await startedCart();
    const reserved = await reserve({ label, chatwoot: who.chatwoot }, started.action);
    if ((await startNew(reserved)).outcome !== 'request_started') fail(`arrancar ${label}`);
    const now = await dbNow();
    await sql(`select * from public.finalize_followup_delivery_attempt(p_action_id => $1, p_attempt_id => $2,
        p_worker_id => $3, p_lease_generation => $4, p_outcome => $5, p_remote_message_id => null,
        p_accepted_message_id => null, p_reason_code => 'prueba', p_next_attempt_at => null,
        p_reconciliation_deadline => $6, p_now => $7)`,
    [started.action, reserved.attempt.id, reserved.worker, reserved.lease, outcome,
      outcome === 'delivery_unknown' ? at(now, 15).toISOString() : null, now]);
    await closeCase(started);
    results[label] = short(await cartAndSend(who));
  }

  // Revision: el conflicto que dejo un evento de Hotmart no queda pegado. Cada
  // secuencia termina en un solo envio.
  {
    const who = person();
    await form(who, 60);
    await cartEvent(who, { email: who.other });
    await form(who, 40);
    results.conflicto_hotmart_mismo_mail = short(await cartAndSend(who));
  }
  {
    const who = person();
    await form(who, 60);
    await cartEvent(who, { email: who.other });
    await form(who, 40, { email: who.other });
    results.conflicto_hotmart_otro_mail = short(await cartAndSend(who, { email: who.other }));
  }
  {
    const who = person();
    await form(who, 90);
    await form(who, 60, { email: who.other });
    await cartEvent(who);
    await form(who, 40, { email: who.other });
    results.carrito_mail_anterior_y_formulario = short(await cartAndSend(who, { email: who.other }));
  }
  results.pedidos = one(await sql(
    'select count(*)::int as n from public.flow_engine_request_authorizations where flow_id = $1', [flowId]), 'pedidos').n;
  await db.close();
  return results;
};

const SENT = 'resolved:exact_email_and_phone | arranco | aceptado';
const NOT_FOUND = 'unmatched:identity_not_found | no_entra:permiso';
const BLOCKED = 'resolved:exact_email_and_phone | no_entra:permiso';
const CONFLICT = 'conflict:email_phone_conflict | no_entra:permiso';
const EXPECTED = {
  // clave: [antes, despues]
  repetido_carrito: [NOT_FOUND, SENT],
  todos_viejos: [NOT_FOUND, NOT_FOUND],
  repetido_pago_rechazado: ['unmatched:identity_not_found', 'resolved:exact_email_and_phone'],
  repetido_ficha: ['unmatched:identity_not_found', 'resolved:exact_email_and_phone'],
  repetido_compra: ['unmatched:identity_not_found | waiting_for_purchase', 'resolved:exact_email_and_phone | purchased'],
  compra_todos_viejos: ['unmatched:identity_not_found | waiting_for_purchase',
    'unmatched:identity_not_found | waiting_for_purchase'],
  permiso_apagado: [BLOCKED, SENT],
  permiso_apagado_intencion: [false, true],
  permiso_whatsapp_falso: [BLOCKED, BLOCKED],
  baja_del_contacto: [BLOCKED, 'resolved:exact_email_and_phone | baja'],
  baja_por_chatwoot: [BLOCKED, 'resolved:exact_email_and_phone | baja'],
  conflicto_entre_formularios: [BLOCKED, BLOCKED],
  conflicto_entre_formularios_permisos: ['false/false', 'false/false'],
  conflicto_telefono_nuevo: [CONFLICT, CONFLICT],
  otro_mail: [CONFLICT, SENT],
  otro_mail_queda: ['el primero', 'el ultimo mail'],
  otro_mail_y_viejo: [NOT_FOUND, SENT],
  carrito_con_mail_anterior: [BLOCKED, CONFLICT],
  mail_anterior_otro_telefono: [CONFLICT, NOT_FOUND],
  otro_mail_sin_permiso: [CONFLICT, CONFLICT],
  otro_mail_sin_permiso_intencion: ['identity_conflict/false', 'identity_conflict/false'],
  dos_personas: [`separadas || ${SENT} || ${SENT}`, `separadas || ${SENT} || ${SENT}`],
  identidades_cruzadas: ['identity_conflict/false/mail-1 identity_conflict/false/mail-2',
    'identity_conflict/false/mail-1 identity_conflict/false/mail-2'],
  identidades_cruzadas_envios: [`${BLOCKED} || ${BLOCKED}`, `${BLOCKED} || ${BLOCKED}`],
  // Con el formulario nuevo la compra del mail anterior ya no correlaciona,
  // pero el envio lo corta igual el freno de compra por telefono.
  compro_con_mail_anterior: ['no_entra:permiso', 'purchase_detected_any_offer'],
  no_salio_y_vuelve: ['resolved:exact_email_and_phone | ya_disparado', SENT],
  no_salio_vencido_queda: ['expired', 'expired'],
  salio_y_vuelve: ['resolved:exact_email_and_phone | ya_disparado', 'resolved:exact_email_and_phone | ya_disparado'],
  dos_carritos_seguidos: ['resolved:exact_email_and_phone | ya_en_curso', 'resolved:exact_email_and_phone | ya_en_curso'],
  pedido_en_vuelo: ['resolved:exact_email_and_phone | ya_disparado', 'resolved:exact_email_and_phone | ya_disparado'],
  resultado_desconocido: ['resolved:exact_email_and_phone | ya_disparado', 'resolved:exact_email_and_phone | ya_disparado'],
  rechazado_por_chatwoot: ['resolved:exact_email_and_phone | ya_disparado', SENT],
  conflicto_hotmart_mismo_mail: ['resolved:exact_email_and_phone | no_entra:permiso', SENT],
  conflicto_hotmart_otro_mail: ['conflict:email_phone_conflict | no_entra:permiso', SENT],
  carrito_mail_anterior_y_formulario: ['conflict:email_phone_conflict | no_entra:permiso', SENT],
  // Cuantos pedidos de envio salieron en todo el recorrido: ninguno de mas.
  pedidos: [6, 15],
};

const form = await shape();
const before = await scenario(false);
const after = await scenario(true);
if (process.argv.includes('--show')) console.log(JSON.stringify({ before, after }, null, 2));
const wrong = [];
for (const [key, [expectedBefore, expectedAfter]] of Object.entries(EXPECTED)) {
  if (before[key] !== expectedBefore) wrong.push({ key, when: 'antes', got: before[key] });
  if (after[key] !== expectedAfter) wrong.push({ key, when: 'despues', got: after[key] });
}
if (!sameSet(Object.keys(after), Object.keys(EXPECTED))) wrong.push({ keys: Object.keys(after) });
if (wrong.length) fail('los carritos sin mensaje', wrong);
console.log(JSON.stringify({ ok: true, forma: form, antes: before, despues: after }));
