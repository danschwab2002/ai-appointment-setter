// El Automation Expert ve el motor nativo (migracion 20261025000100, el PR 5
// del hito 4), con las RPC reales sobre la cadena completa de migraciones.
//
// Contratos: docs/contracts/automation-expert-read-v1.md (1.2.0),
// docs/contracts/flow-engine-v2.md (seccion 15) y
// docs/contracts/flow-change-cycle-v1.md (1.8.0).
//
// Prueba, con un rojo a proposito por pieza (el rojo se afirma):
//   0. la migracion: agrega exactamente sus tres lecturas, solo para
//      service_role; cambia exactamente cuatro funciones, cada una con su
//      marca, sin tocar permisos; todas las demas quedan iguales; correrla dos
//      veces aborta y otro duenio aborta;
//   1. un flujo nativo de punta a punta (la bienvenida del PR 4, en cohorte):
//      la compra de la cohorte arranca el recorrido, sale el envio, y otra
//      compra de la misma persona la ata el recuperador al caso;
//   2. los flujos nativos: estado, version, bolsa, cohorte y lo observado, sin
//      nada de una persona;
//   3. la historia: los momentos del recorrido (arranco, programado,
//      autorizado, aceptado, compro); el anclaje deja ver a una persona que
//      solo tiene un recorrido nativo (rojo: sin el parche, la historia y la
//      busqueda no la encuentran);
//   4. las ventas por flujo: una compra despues del envio, en el toque que
//      salio, y la compra que disparo el recorrido no cuenta; la ventana de
//      mas da 22023;
//   5. prender con a: cohorte: de pausado vuelve a la cohorte (rojo: sin el
//      parche de los items no se guarda); prender sin a sigue llevando a
//      prendido.
//
// Datos sinteticos, los de buildWorld: personas de example.test con
// telefonos 1202555xxxx (rango de ficcion) y el manifiesto de ATT1.
import { PGlite } from '@electric-sql/pglite';
import { mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { buildWorld, expectError, fail, one, root, sameSet } from './validate_flow_engine_motor_v1.mjs';

export const MIGRATION = '20261025000100_automation_expert_native_reads_v1.sql';
const TZ = 'timestamp with time zone';
const results = {};
// --emit-fixture: deja lo que devolvieron las tres lecturas en
// tests/fixtures/automation_expert_native/, para las pruebas del bridge.
const EMIT = process.argv.includes('--emit-fixture');
const emitted = {};
const fixture = (path) => JSON.parse(readFileSync(join(root, 'tests/fixtures', path), 'utf8'));
const BRIDGE = fixture('flow_change_new_flow/ae_bienvenida_20261024.json');

// ---------------------------------------------------------------------------
// 0. La forma de la migracion, en una base propia: antes y despues.
// ---------------------------------------------------------------------------
const snapshot = async (db) => new Map((await db.query(`
  select p.oid::regprocedure::text as signature, pg_get_functiondef(p.oid) as definition,
         has_function_privilege('service_role', p.oid, 'execute') as service_x,
         has_function_privilege('automation_expert_change', p.oid, 'execute') as agent_x,
         has_function_privilege('anon', p.oid, 'execute')
           or has_function_privilege('authenticated', p.oid, 'execute') as api_x,
         coalesce(p.proacl::text, '') as acl
  from pg_proc p where p.pronamespace = 'public'::regnamespace and p.prokind = 'f'
`)).rows.map((row) => [row.signature, row]));

const ADDED = [
  'read_automation_expert_native_flows_v1(jsonb)',
  'read_automation_expert_native_history_v1(jsonb,uuid)',
  `read_flow_sales_v1(jsonb,${TZ})`,
];
const PATCHED = {
  'read_automation_expert_lead_history_v1(jsonb,uuid)': 'automation_expert_native_anchor_v1',
  'find_automation_expert_lead_v1(jsonb,bigint,text,text)': 'automation_expert_native_anchor_v1',
  '_flow_change_items_are_valid(jsonb)': 'flow_change_prender_a_cohorte_v1',
  '_flow_change_publish(text,text,uuid,text,jsonb)': 'flow_change_prender_a_cohorte_v1',
};

const shapeDb = new PGlite();
await shapeDb.waitReady;
await shapeDb.exec(`
  create role anon nologin;
  create role authenticated nologin;
  create role service_role nologin;
  alter default privileges in schema public grant execute on functions to anon, authenticated;
  alter default privileges in schema public grant all on functions to service_role;
  alter default privileges in schema public grant all on tables to anon, authenticated, service_role;
  grant usage on schema public to service_role, anon;
`);
const names = readdirSync(join(root, 'supabase/migrations')).filter((n) => n.endsWith('.sql')).sort();
const position = names.indexOf(MIGRATION);
if (position < 0) fail(`${MIGRATION} no esta en la cadena`);
// Despues va solo el btrim del nombre del producto en el pago rechazado (E-087), que solo parcha esa admision.
if (JSON.stringify(names.slice(position + 1)) !== JSON.stringify(['20261025000200_payment_failure_product_name_btrim.sql',
  // La lectura del link para la nota privada al derivar (F-034 D8): una funcion nueva.
  '20261025000300_handoff_link_note_v1.sql',
  // Las conversaciones del comprador para pausar al agente (E-100): una funcion nueva.
  '20261025000400_purchase_agent_pause_v1.sql',
  // La forma nativa con las variables del paso (E-115): parcha la forma nativa y el compilador.
  '20261026000100_flow_engine_native_template_shape_v1.sql',
  // La oferta del evento en el caso nativo (E-122): parcha la admision nativa y el contexto del despacho.
  '20261026000200_flow_engine_native_offer_in_context_v1.sql',
  // La pagina de aprobacion (A′ PR 2): el rol del aprobador, sus sesiones, la cohorte con slack y la ruta
  // nativa firmada por slack. No toca lo que esta prueba mira.
  '20261028000100_flow_change_slack_approver_v1.sql',
  // El carrito nativo (E-161): parcha la admision y el arranque nativos y vuelve a crear el contexto del paso.
  '20261028000200_flow_engine_native_cart_v1.sql',
  // Sumar ofertas a un scope publicado (E-163): solo el trigger de pilot_scope_versions.
  '20261028000300_pilot_scope_offer_append_v1.sql',
  // La compra con nuestro link cuenta siempre (E-169): el helper del cierre por el link y el correlador.
  '20261028000400_purchase_by_our_link_counts_v1.sql',
  // El doble caso del carrito (E-204): la admision nativa y el planificador del carrito, por reemplazo contado.
  '20261030000100_flow_engine_native_legacy_double_case_v1.sql',
  // El pago rechazado nativo (E-207): el disparador pago_fallido, por reemplazo contado.
  '20261030000200_flow_engine_native_payment_failure_v1.sql',
  // La lista de las propuestas del AE (E-208): una lectura nueva, sin tocar ninguna funcion.
  '20261030000300_flow_change_list_v1.sql',
  // Los frenos de la compra ven nuestro link (E-215): reemplazos contados en los dos frenos portables.
  '20261030000400_portable_purchase_stops_see_our_link_v1.sql',
  // El primer contacto nativo (E-247): el disparador intencion, por reemplazos contados.
  '20261101000100_flow_engine_native_intent_v1.sql',
  // El seguimiento a 24 h nativo (E-251): el silencio del agente, por reemplazos contados.
  '20261101000200_flow_engine_native_silence_v1.sql',
  // Los frenos del seguimiento (E-263): las dos reservas, por reemplazo contado.
  '20261101000300_followup_stops_after_last_touch_and_pending_payment_v1.sql', '20261102000100_recovery_coupon_by_reply_v1.sql',
  '20261102000200_meta_template_requests_v1.sql', '20261102000300_flow_engine_native_silence_sweep_v1.sql',
  // El reciclado de un telefono de prueba (20261102000400, E-270).
  '20261102000400_identity_recycle_v1.sql',
  // Los rechazos de Meta (20261103000500, E-284).
  '20261103000500_meta_delivery_rejections_v1.sql',
  // El historial de la pagina de aprobacion (20261103000600, E-295): dos lecturas del rol de la pagina.
  '20261103000600_flow_approval_history_v1.sql',
  // Si la persona ya es cliente (20261103000700, E-297): una lectura de service_role.
  '20261103000700_customer_status_v1.sql',
  // Las cuatro ramas del pago rechazado nativo (20261103000900, E-306).
  '20261103000900_flow_engine_native_payment_failure_branches_v1.sql',
  // El aviso de derivaciones sin atender (20261103001000, E-309): una lectura de service_role.
  '20261103001000_handoff_wait_alerts_v1.sql',
  // La etiqueta de un segmento en un flujo nativo (20261103001300, E-316): un reemplazo contado en la forma nativa.
  '20261103001300_flow_engine_native_segment_label_v1.sql',
  // La entrada a una campana: lo que contesto cada conversacion a la pregunta (20261103001500, E-317).
  '20261103001500_segment_entry_answers_v1.sql',
  // El origen de un recorrido nativo para la campana por landing (20261103001700, E-321): una lectura de service_role.
  '20261103001700_flow_engine_native_campaign_origin_v1.sql',
  // El cierre del caso por el cupon de una campana (20261106000100, E-339): una RPC de service_role.
  '20261106000100_recovery_case_segment_coupon_close_v1.sql',
  // El rechazo de la cuenta espera a que la cuenta vuelva (20261107000100, E-348): dos tablas y ocho RPC de service_role.
  '20261107000100_meta_account_hold_retry_v1.sql',
  // El almacen dice quien ejecuta cada flujo (20261108000100, E-353): una clave mas en read_flow_store_v1.
  '20261108000100_flow_store_route_executor_v1.sql',
  // La base no publica una version nativa que el motor no ejecuta (20261108004100, E-357).
  '20261108004100_flow_change_publish_native_version_guard_v1.sql',
  // Las campanas del Automation Expert como dato (20261108005000, E-355).
  '20261108005000_agent_campaigns_v1.sql',
  // El sondeo de Meta y el aviso en el hilo (20261109000100, E-361).
  '20261109000100_meta_template_request_notices_v1.sql',
  // La oferta de la campana en el link del agente (20261110000500, E-410).
  '20261110000500_campaign_offer_checkout_issuance_v1.sql',
  '20261111000100_close_recovery_case_without_pending_touch_v1.sql',
  '20261111000200_pending_cancel_keeps_first_contact_v1.sql',
  // Los numeros del tablero (20261112200000, E-507): una lectura nueva.
  '20261112200000_read_results_v1.sql',
  // El motor nativo de varios toques (20261112210000, E-483).
  '20261112210000_e483_native_multitouch_v1.sql',
  // en_curso: cancelar en el nativo (20261112210100, E-483).
  '20261112210100_e483_native_cancel_in_flight_v1.sql',
  // prioridad.le_gana_a en el nativo (20261112210200, E-483, C7).
  '20261112210200_e483_native_priority_wins_v1.sql',
  // El pago rechazado completo en el nativo (20261112210300, E-483, C3).
  '20261112210300_e483_native_condition_after_send_v1.sql',
  // El pago rechazado sin formulario de una oferta de campana (20261112210400, E-483, pieza PF).
  '20261112210400_e483_payment_failure_by_phone_v1.sql',
  // El cupon propio por persona en el nativo (20261112210500, E-483, C2).
  '20261112210500_e483_native_personal_coupon_v1.sql',
  // El evento de un disparo por audiencia en el nativo (20261112210600, E-483, para E-484).
  '20261112210600_e483_native_audience_source_v1.sql', '20261112220000_flow_audience_triggers_v1.sql', '20261112230000_e483_native_person_cap_v1.sql',
  // La ficha de OXXO nativa (20261113200000, E-528, C4).
  '20261113200000_e528_native_payment_slip_v1.sql',
    // El correlador que decide solo y su pregunta (20261114000100 y 20261114000150, E-536).
    '20261114000100_identity_link_decider_v1.sql', '20261114000150_identity_link_question_v1.sql',
    // Las ofertas huerfanas de Hotmart (20261114000300, E-565): dos tablas y dos RPC de service_role.
    '20261114000300_hotmart_unknown_offers_v1.sql',
    // El producto que suma el AE (20261115000100, E-569): dos tablas y cuatro RPC del AE.
    '20261115000100_agent_products_v1.sql',
    // Publicar con siembra el producto del AE (20261115000200, E-575).
    '20261115000200_agent_products_publish_v1.sql',
    // La audiencia de hoy de un flujo de audiencia para el rol del agente (20261116000100, E-622).
    '20261116000100_flow_audience_reach_v1.sql',
    // El registro de permiso de WhatsApp (20261116000200, E-627).
    '20261116000200_permission_registry_v1.sql',
    // El destinatario de un flujo nativo de audiencia (20261117000500, E-661).
    '20261117000500_flow_engine_native_audience_recipient_v1.sql',
    // La repeticion de un flujo de audiencia cuenta solo a quien arranco (20261117000600, E-665).
    '20261117000600_flow_audience_repeat_counts_started_v1.sql',
    // Los motivos de quien no arranco en un envio a una audiencia (20261117000700, E-666).
    '20261117000700_flow_audience_start_reasons_v1.sql',
    // El numero de conversacion de los avisos del correlador (20261118000300, E-656).
    '20261118000300_identity_link_conversation_number_account_v1.sql',
    // El choque de identidad en la admision es un rechazo con nombre (20261125000100).
    '20261125000100_flow_engine_admission_identity_mismatch_v1.sql',
    // El almacen del masivo (20261125000200).
    '20261125000200_bulk_send_store_v1.sql',
    // Preparar y los vetos del masivo (20261125000300).
    '20261125000300_bulk_send_prepared_and_base_vetoes_v1.sql',
    // El registro por persona del masivo (20261125000400).
    '20261125000400_bulk_send_recipients_read_v1.sql',
    // La pausa del agente (20261126100000, 5.4).
    '20261126100000_agent_global_pause_v1.sql',
    // La instruccion temporal (20261126200000, 5.3 de Z1): tablas y RPC propias, no toca lo que se prueba aca.
    '20261126200000_agent_temporary_instructions_v1.sql',
    // Exportar contactos (20261126300000).
    '20261126300000_contact_export_v1.sql',
    // Las reglas de palabra clave (20261126400000, Z1 3.9).
    '20261126400000_keyword_rules_v1.sql',
    // Las corridas del juez (20261126500000, 4.9).
    '20261126500000_agent_campaign_judge_runs_v1.sql',
    // El conocimiento vivo del AE (20261126600000, pieza 5.5).
    '20261126600000_agent_live_knowledge_v1.sql',
    // El pais y la hora del evento de la audiencia (20261126700000, piezas 4.4 y 4.5).
    '20261126700000_flow_audience_country_and_event_hour_v1.sql',
    // Las fases del lanzamiento (20261126800000).
    '20261126800000_agent_campaign_phases_v1.sql',
    // Los frenos ante Meta (20261127100000, F1).
    '20261127100000_meta_enforcement_brakes_v1.sql',
    // El texto fijo en las variables de un paso nativo (20261127300000, F4).
    '20261127300000_flow_engine_literal_variables_v1.sql',
    // El flujo de la palabra clave (20261127400000, Z2 3.9).
    '20261127400000_flow_engine_keyword_trigger_v1.sql',
    // La confirmacion de registro (20261127500000, 4.3).
    '20261127500000_own_forms_registration_confirmation_v1.sql',
    // El texto fijo tercero del seguimiento por silencio (20261128100000, U4).
    '20261128100000_flow_engine_native_silence_literal_v1.sql',
    // La reanudacion por la decision vista de una persona (20261128200000, E-577).
    '20261128200000_operator_resume_attends_handoff_v1.sql',
    // El cierre de la conversacion que Chatwoot resolvio (20261128300000, parte 3 de E-539).
    '20261128300000_close_resolved_conversation_v1.sql',
    // El recordatorio antes del evento de un registro (20261128400000, T6).
    '20261128400000_own_forms_registration_reminder_v1.sql',
    // A quien va un masivo (20261201000100, bulk-send-audience-v1).
    '20261201000100_bulk_send_audience_v1.sql',
    // Las listas para ir a buscar de la exportacion (20261203100000, contact-export-v1.1).
    '20261203100000_contact_export_recover_lists_v1.sql',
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
  fail(`despues de ${MIGRATION} va solo la del btrim del nombre del producto`, names.slice(position + 1));
}
const applyFile = async (db, file) => db.exec(readFileSync(file, 'utf8').replace(
  /create extension if not exists pgcrypto;/gi, '-- pgcrypto is built into PGlite'));
await applyFile(shapeDb, join(root, 'supabase/baseline/20260803_public_schema.sql'));
for (const name of names.slice(0, position)) await applyFile(shapeDb, join(root, 'supabase/migrations', name));
const before = await snapshot(shapeDb);
const target = join(root, 'supabase/migrations', MIGRATION);
{
  await shapeDb.exec('create role otro_duenio nologin');
  const error = await expectError(shapeDb, 'otro duenio', async () => {
    await shapeDb.exec('alter function public.find_automation_expert_lead_v1(jsonb,bigint,text,text) owner to otro_duenio');
    await applyFile(shapeDb, target);
  }, { code: '55000', message: 'automation_expert_native_owner_mismatch' });
  results.duenio = `${error.code}:${error.message}`;
}
await applyFile(shapeDb, target);
const after = await snapshot(shapeDb);
{
  const added = [...after.keys()].filter((signature) => !before.has(signature));
  const removed = [...before.keys()].filter((signature) => !after.has(signature));
  const changed = [...before.keys()].filter((signature) => after.has(signature)
    && after.get(signature).definition !== before.get(signature).definition);
  const aclChanged = [...before.keys()].filter((signature) => after.has(signature)
    && ['service_x', 'agent_x', 'api_x', 'acl'].some((key) => after.get(signature)[key] !== before.get(signature)[key]));
  if (!sameSet(added, ADDED) || removed.length !== 0 || !sameSet(changed, Object.keys(PATCHED))
      || aclChanged.length !== 0) {
    fail('la migracion cambio otra cosa', { added, removed, changed, aclChanged });
  }
  for (const signature of ADDED) {
    const row = after.get(signature);
    if (row.api_x || !row.service_x || row.agent_x) fail(`${signature}: permisos`, row);
  }
  for (const [signature, marker] of Object.entries(PATCHED)) {
    if (!after.get(signature).definition.includes(marker)) fail(`${signature}: falta ${marker}`);
    if (before.get(signature).definition.includes(marker)) fail(`${signature}: ${marker} ya estaba`);
  }
  const error = await expectError(shapeDb, 'correr la migracion dos veces', () => applyFile(shapeDb, target),
    { code: '55000', message: 'automation_expert_native_reads_already_applied' });
  results.segunda_corrida = `${error.code}:${error.message}`;
  results.forma = { agregadas: added.length, cambiadas: changed.length, iguales: before.size - changed.length };
}
await shapeDb.close();
const previous = (signature) => before.get(signature).definition;

// ---------------------------------------------------------------------------
// El mundo: ATT1 (A) con el carrito en el almacen (buildWorld).
// ---------------------------------------------------------------------------
const world = await buildWorld();
const { db, A, INSTANCE, person, rpc, cycle, stateItem, control, pauseFlow, dbNow, reserve, startNew, accept } = world;
const sql = async (text, params = []) => (await db.query(text, params)).rows;
const INSTANCE_ZONE = { ...INSTANCE, time_zone: A.timezone };
// La marca de instancia de las lecturas del AE (InstanceMark.to_rpc del bridge).
const AE_INSTANCE = {
  ...INSTANCE, chatwoot_account_id: A.accountId, chatwoot_inbox_id: A.inboxId, hotmart_product_id: String(A.productId),
  inbound_scope_key: 'att1-inbound', agent_scope_ref: 'att1-agente', time_zone: A.timezone, scopes: [],
};
const AE = 'U0123456789';
const SHA = 'a'.repeat(64);
const CLEAN = { blocks: [], warnings: [] };
const rolledBack = async (run) => {
  await db.exec('begin');
  try {
    return await run();
  } finally {
    await db.exec('rollback');
  }
};
// Con la transaccion abortada no se puede resetear: el rollback de expectError
// deshace tambien el set role.
const asRole = async (role, run) => {
  await db.exec(`set role ${role}`);
  const value = await run();
  await db.exec('reset role');
  return value;
};
const read = async (fn, ...params) => asRole('service_role', () => rpc(fn, ...params));

// ---------------------------------------------------------------------------
// 1. La bienvenida del PR 4, publicada en cohorte, con un recorrido que vende.
// ---------------------------------------------------------------------------
const instanceBase = async () => (await db.query('select public._flow_store_base($1, $2, $3::uuid[]) b',
  [A.tenant, A.ally, []])).rows[0].b;
const WELCOME = {};
{
  const item = structuredClone(BRIDGE.items[0]);
  const validatedBase = await instanceBase();
  await db.exec('set role automation_expert_change');
  const saved = await rpc('save_flow_change_draft_v1', INSTANCE, null, null, [item], {}, BRIDGE.purpose, AE);
  const recorded = await rpc('record_flow_change_validation_v1', INSTANCE, saved.proposal_id, saved.revision,
    validatedBase, BRIDGE.validator, BRIDGE.result, BRIDGE.preview, AE);
  await db.exec('reset role');
  const approved = await rpc('operator_approve_flow_change_v1', INSTANCE, saved.proposal_id, recorded.fingerprint, 'dan');
  const published = await rpc('operator_publish_flow_change_v1', INSTANCE_ZONE, saved.proposal_id, recorded.fingerprint, {
    fingerprint: recorded.fingerprint, validator: BRIDGE.validator, result: CLEAN, catalog_sha256: SHA,
    validated_at: new Date().toISOString(),
  });
  if (!saved.ok || !approved.ok || !published.ok || published.published[0].state !== 'cohorte') {
    fail('publicar la bienvenida', { saved, recorded, approved, published });
  }
  WELCOME.flow = published.published[0].flow_id;
  WELCOME.pool = published.published[0].pool;
}
const contactFor = async (lead) => {
  if (lead.contact) return lead.contact;
  lead.contact = one(await sql(`insert into public.contacts (full_name, email, phone, country_iso)
    values ($1, $2, $3, 'MX') returning id`, [lead.name, lead.email, lead.phone]), 'contacto').id;
  await sql(`insert into public.contact_points (contact_id, type, raw_value, normalized_value, source)
    values ($1, 'email', $2, $2, 'hotmart'), ($1, 'phone', $3, $3, 'hotmart')`, [lead.contact, lead.email, lead.phone]);
  return lead.contact;
};
const CAPTURED_PURCHASE = fixture('hotmart_cash_payment_approved_att1_20261012.json').eventos[1].payload;
let purchaseSerial = 0;
const purchaseFor = async (lead) => {
  purchaseSerial += 1;
  const now = await dbNow();
  const payload = structuredClone(CAPTURED_PURCHASE);
  payload.id = `lecturas-compra-${lead.email}-${purchaseSerial}`;
  payload.creation_date = now.getTime() - 60_000;
  Object.assign(payload.data.buyer, { name: lead.name, first_name: lead.name.split(' ')[0], email: lead.email,
    checkout_phone: lead.phone });
  payload.data.product.id = A.productId;
  payload.data.purchase.offer.code = lead.offer.offer_code;
  payload.data.purchase.transaction = `HP${String(920000000 + purchaseSerial)}`;
  payload.data.purchase.approved_date = now.getTime() - 60_000;
  payload.data.purchase.order_date = now.getTime() - 120_000;
  const admitted = one(await sql('select * from public.admit_portable_hotmart_purchase_approved($1,$2,$3,$4,$5::jsonb,$6,$7)',
    [A.tenant, A.funnel, A.bindingVersion, payload.id, JSON.stringify(payload), lead.email, lead.phone]), 'compra');
  if (admitted.outcome !== 'inserted') fail('admitir la compra', admitted);
  await contactFor(lead);
  one(await sql('select * from public.apply_hotmart_purchase_approved($1,$2,$3,$4,$5,$6,$7::timestamptz)',
    [admitted.webhook_event_id, lead.email, lead.phone, String(A.productId), lead.offer.offer_code,
      payload.data.purchase.transaction, new Date(payload.data.purchase.approved_date).toISOString()]), 'aplicar');
  return { id: admitted.webhook_event_id, moment: new Date(payload.creation_date).toISOString() };
};
const admitNative = async (lead, purchase) => asRole('service_role', async () => (await db.query(
  'select * from public.admit_flow_engine_event_v1($1::jsonb, $2::jsonb)', [
    JSON.stringify(INSTANCE), JSON.stringify({
      fuente: 'hotmart', tipo: 'compra', evento_id: purchase.id, producto_ref: A.funnel, oferta: lead.offer.offer_code,
      contacto_id: lead.contact, momento: purchase.moment, chatwoot: { account_id: A.accountId, inbox_id: A.inboxId },
      destino: lead.phone,
    })])).rows);
const buyer = person('lecturas-cohorte');
{
  await contactFor(buyer);
  const added = await rpc('operator_flow_cohort_v1', INSTANCE, A.funnel, 'bienvenida', 'agregar', buyer.phone, 'dan',
    'el telefono de prueba');
  if (!added.ok) fail('la cohorte', added);
  const trigger = await purchaseFor(buyer);
  const started = one((await admitNative(buyer, trigger)).filter((row) => row.flow_id === WELCOME.flow), 'arranque');
  if (started.outcome !== 'motor_arranco') fail('la compra de la cohorte', started);
  buyer.plan = { recovery_case_id: started.recovery_case_id };
  const reserved = await reserve(buyer, started.scheduled_action_id);
  const send = await startNew(reserved);
  if (send.outcome !== 'request_started') fail('el arranque nativo', send);
  await accept(buyer, reserved);
  WELCOME.trigger = trigger.id;
  WELCOME.case = started.recovery_case_id;
  WELCOME.action = started.scheduled_action_id;
  // Otra compra de la misma persona, con el caso abierto: la ata el recuperador.
  const repeat = await purchaseFor(buyer);
  const stored = one(await sql('select status, purchase_event_id from public.recovery_cases where id = $1',
    [WELCOME.case]), 'caso');
  WELCOME.repeat = repeat.id;
  WELCOME.attached = stored.purchase_event_id === repeat.id;
  results.recorrido = { caso: stored.status, compra_atada: WELCOME.attached };
}

// ---------------------------------------------------------------------------
// 2. Los flujos nativos.
// ---------------------------------------------------------------------------
{
  const native = await read('read_automation_expert_native_flows_v1', AE_INSTANCE);
  emitted.rpc_native_flows = native;
  const flow = one(native.flows.filter((row) => row.flow_key === 'bienvenida'), 'bienvenida');
  if (native.flows.some((row) => row.flow_key === 'carrito')) fail('el carrito del legado no es nativo', native.flows);
  if (flow.state !== 'cohorte' || flow.active_version !== 1 || flow.pool !== WELCOME.pool || flow.pool_timezone !== A.timezone
      || flow.cohort_members !== 1 || flow.observed.runs_started !== 1 || flow.observed.accepted_by_chatwoot !== 1
      || flow.starts_today !== 1 || flow.definition?.dispara?.evento !== 'compra') {
    fail('el flujo nativo', flow);
  }
  const text = JSON.stringify(native);
  if (text.includes(buyer.phone) || text.includes(buyer.email) || text.includes(buyer.contact)) {
    fail('la lectura de los flujos trae datos de una persona');
  }
  const denied = await expectError(db, 'el rol del agente no lee', () => asRole('automation_expert_change',
    () => rpc('read_automation_expert_native_flows_v1', AE_INSTANCE)), { code: '42501' });
  results.flujos = { estado: flow.state, cohorte: flow.cohort_members, observado: flow.observed, rol_agente: denied.code };
}

// ---------------------------------------------------------------------------
// 3. La historia de la persona.
// ---------------------------------------------------------------------------
{
  const native = await read('read_automation_expert_native_history_v1', AE_INSTANCE, buyer.contact);
  emitted.rpc_native_history = native;
  const kinds = native.moments.map((moment) => moment.kind);
  for (const kind of ['entered_flow', 'scheduled', 'start_authorized', 'accepted_by_chatwoot']) {
    if (!kinds.includes(kind)) fail(`la historia nativa no trae ${kind}`, kinds);
  }
  if (WELCOME.attached && !kinds.includes('purchased')) fail('la historia nativa no trae la compra atada', kinds);
  if (native.moments.some((moment) => moment.flow_key !== 'bienvenida' || moment.flow_version.definition !== 1)
      || JSON.stringify(native.cohort_of) !== JSON.stringify(['bienvenida'])) {
    fail('los momentos nativos', native);
  }
  const text = JSON.stringify(native);
  if (text.includes(buyer.phone) || text.includes(buyer.email)) fail('la historia nativa trae el telefono o el mail');
  const stranger = person('lecturas-nadie');
  await contactFor(stranger);
  const nobody = await read('read_automation_expert_native_history_v1', AE_INSTANCE, stranger.contact);
  if (nobody !== null) fail('una persona sin recorridos nativos', nobody);
  // El anclaje: la persona solo tiene el recorrido nativo.
  const history = await read('read_automation_expert_lead_history_v1', AE_INSTANCE, buyer.contact);
  const found = await read('find_automation_expert_lead_v1', AE_INSTANCE, null, null, buyer.name.split(' ')[0]);
  const redAnchor = await rolledBack(async () => {
    await db.exec(previous('read_automation_expert_lead_history_v1(jsonb,uuid)'));
    await db.exec(previous('find_automation_expert_lead_v1(jsonb,bigint,text,text)'));
    return {
      history: await read('read_automation_expert_lead_history_v1', AE_INSTANCE, buyer.contact),
      found: await read('find_automation_expert_lead_v1', AE_INSTANCE, null, null, buyer.name.split(' ')[0]),
    };
  });
  const foundText = JSON.stringify(found);
  if (history === null || !foundText.includes(buyer.contact) || redAnchor.history !== null
      || JSON.stringify(redAnchor.found ?? null).includes(buyer.contact)) {
    fail('el anclaje de la persona con un recorrido nativo', { history: history !== null, found, redAnchor });
  }
  results.historia = { momentos: kinds, cohorte_de: native.cohort_of, sin_el_parche: 'no la encuentra' };
}

// ---------------------------------------------------------------------------
// 4. Las ventas por flujo.
// ---------------------------------------------------------------------------
{
  const sales = await read('read_flow_sales_v1', AE_INSTANCE, new Date(Date.now() - 7 * 86_400_000).toISOString());
  emitted.rpc_flow_sales = sales;
  const welcome = one(sales.flows.filter((row) => row.flow_key === 'bienvenida'), 'ventas de la bienvenida');
  // La bienvenida es de un solo envio: al salir, el caso cierra (sequence_exhausted) y la otra compra no
  // la ata ningun caso. Cuenta por la persona (by_identity), en el toque que salio. La compra que disparo
  // el recorrido no cuenta.
  if (WELCOME.attached) fail('la otra compra quedo atada al caso: la prueba esperaba el caso cerrado');
  if (sales.rule !== 'purchase_after_accepted_send_v1' || welcome.native !== true || welcome.runs_started !== 1
      || welcome.purchases_after_send !== 1 || welcome.by_identity !== 1 || welcome.by_case !== 0
      || welcome.people_after_send !== 1 || welcome.purchases_before_send !== 0
      || JSON.stringify(Object.values(welcome.by_step)) !== '[1]') {
    fail('las ventas de la bienvenida', welcome);
  }
  // Rojo: sin el envio aceptado, la misma compra no cuenta.
  const unsent = await rolledBack(async () => {
    await sql("update public.followup_delivery_attempts set accepted_at = now() + interval '1 hour' where action_id = $1",
      [WELCOME.action]);
    return read('read_flow_sales_v1', AE_INSTANCE, new Date(Date.now() - 7 * 86_400_000).toISOString());
  });
  if (one(unsent.flows.filter((row) => row.flow_key === 'bienvenida'), 'sin envio').purchases_after_send !== 0) {
    fail('una compra antes del envio conto como venta', unsent);
  }
  const text = JSON.stringify(sales);
  if (text.includes(buyer.contact) || text.includes(buyer.email) || text.includes(buyer.phone)) {
    fail('las ventas traen datos de una persona');
  }
  const tooWide = await expectError(db, 'la ventana de mas', () => read('read_flow_sales_v1', AE_INSTANCE,
    new Date(Date.now() - 40 * 86_400_000).toISOString()), { code: '22023', message: 'flow_sales_window_too_wide' });
  results.ventas = { bienvenida: welcome, ventana: tooWide.message };
}

// ---------------------------------------------------------------------------
// 5. prender con a: cohorte.
// ---------------------------------------------------------------------------
{
  await pauseFlow(WELCOME.flow, A.funnel, 'bienvenida');
  const toCohort = { ...stateItem(WELCOME.flow, A.funnel, 'bienvenida', 'prender'), a: 'cohorte' };
  // Rojo: sin el parche de los items, prender con a no se guarda.
  const red = await rolledBack(async () => {
    await db.exec(previous('_flow_change_items_are_valid(jsonb)'));
    await db.exec('savepoint rojo');
    try {
      await rpc('operator_save_flow_change_draft_v1', INSTANCE, null, null, [toCohort],
        { [WELCOME.flow]: { active_version: 1 } }, 'volver a la cohorte', 'dan');
      return 'paso';
    } catch (error) {
      await db.exec('rollback to savepoint rojo');
      return error.message;
    }
  });
  if (red !== 'flow_change_items_invalid') fail('sin el parche de los items', red);
  const wrong = await expectError(db, 'a distinto de cohorte', () => rpc('operator_save_flow_change_draft_v1', INSTANCE,
    null, null, [{ ...toCohort, a: 'prendido' }], { [WELCOME.flow]: { active_version: 1 } }, 'x', 'dan'),
    { message: 'flow_change_items_invalid' });
  await cycle([toCohort], 'volver a la cohorte');
  const back = await control(WELCOME.flow);
  if (back.state !== 'cohorte') fail('de pausado a la cohorte', back);
  await cycle([stateItem(WELCOME.flow, A.funnel, 'bienvenida', 'prender')], 'para todos');
  const everyone = await control(WELCOME.flow);
  if (everyone.state !== 'prendido') fail('prender sin a sigue llevando a prendido', everyone);
  results.prender_a_cohorte = { pausado: 'cohorte', sin_a: everyone.state, a_otro: wrong.message };
}

// ---------------------------------------------------------------------------
// 6. read_results_v1 (20261112200000, E-507): los numeros del tablero.
// La misma persona de 1: un envio aceptado de la bienvenida y otra compra
// despues. Es de la cohorte, asi que es una prueba y no cuenta (rojo a
// proposito); sin la cohorte y con el envio una hora antes, cuenta por
// identidad, con la comision PRODUCER en USD del payload capturado (39.08).
// ---------------------------------------------------------------------------
{
  const RESULTS_MIGRATION = '20261112200000_read_results_v1.sql';
  if (!names.includes(RESULTS_MIGRATION)) fail(`${RESULTS_MIGRATION} no esta en la cadena`);
  const window = async (extra = {}) => {
    const p = { desde: new Date(Date.now() - 2 * 86_400_000).toISOString(),
      hasta: new Date(Date.now() + 86_400_000).toISOString(), tz: 'America/Mexico_City', pruebas: [],
      dias: 7, piso: 15, ...extra };
    return asRole('service_role', async () => one((await db.query(
      'select public.read_results_v1($1::timestamptz, $2::timestamptz, $3, $4::text[], $5, $6) as r',
      [p.desde, p.hasta, p.tz, p.pruebas, p.dias, p.piso])).rows, 'read_results_v1').r);
  };
  // Con la cohorte: la persona es prueba, ninguna venta.
  const cohort = await window();
  const viaPrueba = cohort.compras.find((row) => row.via === 'prueba');
  if (cohort.ventas.length !== 0 || !viaPrueba || viaPrueba.n !== 2) fail('la cohorte cuenta como prueba', cohort);
  // Sin la cohorte y con el envio una hora antes de la compra: venta por identidad.
  const counted = await rolledBack(async () => {
    await sql('delete from public.flow_cohort_members');
    await sql("update public.followup_delivery_attempts set accepted_at = accepted_at - interval '1 hour', "
      + "request_started_at = request_started_at - interval '1 hour' where action_id = $1", [WELCOME.action]);
    // La compra que arranco el recorrido queda antes del envio (no se vendio por el).
    await sql("update public.webhook_events set received_at = received_at - interval '2 hours' where id = $1",
      [WELCOME.trigger]);
    return window();
  });
  emitted.rpc_read_results = counted;
  const sale = one(counted.ventas, 'la venta');
  const flow = one(counted.flujos.filter((row) => row.flujo === 'bienvenida'), 'el flujo');
  if (sale.via !== 'identidad' || sale.flujo !== 'bienvenida' || sale.ejecutor !== 'motor'
      || Number(sale.neto_usd) !== 39.08 || sale.moneda !== 'MXN' || sale.pais !== 'MX'
      || sale.venta.length !== 6 || flow.ventas !== 1 || flow.por_identidad !== 1 || flow.aceptados !== 1) {
    fail('la venta por identidad', counted);
  }
  // El mismo envio con el prefijo del contacto en p_pruebas: vuelve a ser prueba.
  const byPrefix = await rolledBack(async () => {
    await sql('delete from public.flow_cohort_members');
    await sql("update public.followup_delivery_attempts set accepted_at = accepted_at - interval '1 hour' "
      + 'where action_id = $1', [WELCOME.action]);
    return window({ pruebas: [buyer.contact.slice(0, 8)] });
  });
  if (byPrefix.ventas.length !== 0) fail('el prefijo de prueba no excluyo la venta', byPrefix);
  // Bajo el piso: la compra a menos de 15 minutos del envio no cuenta.
  const underFloor = await rolledBack(async () => {
    await sql('delete from public.flow_cohort_members');
    return window();
  });
  if (underFloor.ventas.length !== 0 || !underFloor.compras.some((row) => row.via === 'bajo_piso')) {
    fail('la compra bajo el piso conto', underFloor);
  }
  const text = JSON.stringify(counted);
  if (text.includes(buyer.contact) || text.includes(buyer.email) || text.includes(buyer.phone)
      || text.includes(buyer.name)) {
    fail('read_results_v1 trae datos de una persona');
  }
  // Los parametros fuera de rango dan 22023; solo service_role la ejecuta.
  const empty = await expectError(db, 'ventana vacia', () => window({ hasta: new Date(Date.now() - 3 * 86_400_000).toISOString() }),
    { code: '22023' });
  const zone = await expectError(db, 'zona desconocida', () => window({ tz: 'Marte/Olympus' }), { code: '22023' });
  const prefix = await expectError(db, 'prefijo malo', () => window({ pruebas: ["x' or 1=1"] }), { code: '22023' });
  const grants = one(await sql(`select has_function_privilege('service_role', p.oid, 'execute') s,
      has_function_privilege('anon', p.oid, 'execute') a, has_function_privilege('authenticated', p.oid, 'execute') u
    from pg_proc p where p.oid = to_regprocedure('public.read_results_v1(timestamptz,timestamptz,text,text[],integer,integer)')`), 'permisos');
  if (!grants.s || grants.a || grants.u) fail('read_results_v1 es solo de service_role', grants);
  results.resultados = { cohorte: viaPrueba.n, identidad: sale.via, neto_usd: sale.neto_usd,
    errores: [empty.code, zone.code, prefix.code] };
}

if (EMIT) {
  const dir = join(root, 'tests/fixtures/automation_expert_native');
  mkdirSync(dir, { recursive: true });
  for (const [name, value] of Object.entries(emitted)) {
    writeFileSync(join(dir, `${name}.json`), `${JSON.stringify({
      _capture: { source: 'tests/sql/followup_engine/validate_automation_expert_native_reads.mjs --emit-fixture',
        migration: MIGRATION, note: 'la salida real de la funcion sobre la cadena de migraciones en PGlite, datos sinteticos' },
      value }, null, 2)}\n`);
  }
}
console.log(JSON.stringify({ validate_automation_expert_native_reads: 'ok', ...results }, null, 2));
