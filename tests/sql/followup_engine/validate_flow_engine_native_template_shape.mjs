// El paso de un flujo nativo compila con las variables que declara, de entre
// nombre y producto (migracion 20261026000100, E-115).
//
// Datos: la bienvenida real de ATT1 (att1_bienvenida_01, catalogo de la
// bandeja 11 leido el 2026-10-26,
// tests/fixtures/chatwoot_message_templates_inbox_11_bienvenida_20261026.json)
// tiene un solo {{1}}: el producto. Sin la migracion, el paso con
// ["producto"] no compila (variables_differ:first_contact); con ella, compila,
// y el legado compila igual que antes (compile_cases.json entero).
import { PGlite } from '@electric-sql/pglite';
import { readFileSync, readdirSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../..');
const MIGRATION = '20261026000100_flow_engine_native_template_shape_v1.sql';
const fail = (message, detail) => {
  console.error(`validate_flow_engine_native_template_shape: ${message}`);
  if (detail !== undefined) console.error(JSON.stringify(detail, null, 2));
  process.exit(1);
};
const names = readdirSync(join(root, 'supabase/migrations')).filter((n) => n.endsWith('.sql')).sort();
const position = names.indexOf(MIGRATION);
if (position < 0) fail(`falta la migracion ${MIGRATION}`);
// Despues van la de la oferta del evento en el caso nativo (E-122), la de la pagina de aprobacion
// (A′ PR 2) y la del carrito nativo (E-161, que reescribe la forma nativa con la de la compra igual):
// ninguna toca el compilador.
if (JSON.stringify(names.slice(position + 1)) !== JSON.stringify(['20261026000200_flow_engine_native_offer_in_context_v1.sql',
  // La pagina de aprobacion (A′ PR 2): el rol del aprobador, sus sesiones, la cohorte con slack y la ruta
  // nativa firmada por slack. No toca lo que esta prueba mira.
  '20261028000100_flow_change_slack_approver_v1.sql',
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
  fail(`despues de ${MIGRATION} van solo la de la oferta en el caso nativo, la de la pagina de aprobacion y la del carrito nativo`, names.slice(position + 1));
}

const fixture = (name) => JSON.parse(readFileSync(join(root, 'tests/fixtures', name), 'utf8'));
const welcome = fixture('chatwoot_message_templates_inbox_11_bienvenida_20261026.json').message_templates
  .find((template) => template.name === 'att1_bienvenida_01');
const welcomeBody = welcome.components.find((component) => component.type === 'BODY').text;
if (JSON.stringify(welcomeBody.match(/\{\{\d+\}\}/g)) !== JSON.stringify(['{{1}}'])) {
  fail('el fixture de la bienvenida no es el capturado (un solo {{1}})');
}

const boot = async (files) => {
  const db = new PGlite();
  await db.waitReady;
  await db.exec(`
    create role anon nologin;
    create role authenticated nologin;
    create role service_role nologin;
  `);
  for (const file of [join(root, 'supabase/baseline/20260803_public_schema.sql'),
    ...files.map((name) => join(root, 'supabase/migrations', name))]) {
    await db.exec(readFileSync(file, 'utf8').replace(
      /create extension if not exists pgcrypto;/gi, '-- pgcrypto is built into PGlite'));
  }
  return db;
};

const FLOW_ID = '00000000-0000-4000-8000-0000000e1150';
const definition = (variables) => {
  const step = { plantilla: welcome.name, idioma: welcome.language };
  if (variables !== undefined) step.variables = variables;
  return {
    esquema: 'setter-flujo/v1', flujo: 'bienvenida', producto: 'att1', estado: 'borrador',
    nombre: 'Bienvenida despues de la compra', dispara: { evento: 'compra' },
    entra: { permiso: 'compra', contesto_a: [] }, pasos: [step],
    termina: { si: [], vence: '1d' }, horario: 'siempre',
    topes: { por_dia: 'sin_tope', total: 'sin_tope', repeticion: { una_por: 'persona', otra_despues_de: 'nunca' } },
    prioridad: { le_gana_a: [], no_arranca_mientras: [] },
  };
};
const compileNative = async (db, variables) => {
  try {
    const row = (await db.query(`
      select p.steps from public._flow_engine_compile_policy_core($1::jsonb, $2, 1, 'nativo:compra',
                                                                  'America/Mexico_City') p
    `, [JSON.stringify(definition(variables)), FLOW_ID])).rows[0];
    return { ok: row.steps };
  } catch (error) {
    return { error: error.message };
  }
};
const DIFFER = 'flow_policy_not_compilable:variables_differ:first_contact';
const ACCEPTED = [['producto'], ['nombre'], ['nombre', 'producto'], ['producto', 'nombre']];
const REFUSED = [[], ['nombre', 'nombre'], ['precio'], ['producto', 'precio'], [1], ['nombre', 'producto', 'nombre']];
const acl = async (db) => (await db.query(`
  select p.oid::regprocedure::text as signature, coalesce(p.proacl::text, '') as acl, p.prosecdef, p.provolatile
    from pg_proc p
   where p.oid in ('public._flow_engine_native_steps(text)'::regprocedure,
                   'public._flow_engine_compile_policy_core(jsonb,text,integer,text,text)'::regprocedure)
   order by 1
`)).rows;
const COMPILE_CASES = fixture('flow_engine/compile_cases.json').cases;
const legacyCompiles = async (db) => {
  const out = [];
  for (const item of COMPILE_CASES) {
    const input = item.input;
    try {
      const row = (await db.query(`
        select p.steps, p.grace_period::text as grace, p.expires_after::text as expires
          from public._flow_engine_compile_policy_core($1::jsonb, $2, $3, $4, $5) p
      `, [JSON.stringify(input.definition), input.flow_id, input.version, input.legacy_kind,
        input.fixed_zone])).rows[0];
      out.push({ id: item.id, row });
    } catch (error) {
      out.push({ id: item.id, error: error.message });
    }
  }
  return out;
};

// Antes: la cadena sin esta migracion. El rojo que la justifica.
const before = await boot(names.slice(0, position));
const beforeWelcome = await compileNative(before, ['producto']);
if (beforeWelcome.error !== DIFFER) fail('sin la migracion, ["producto"] tendria que dar variables_differ', beforeWelcome);
const beforeAcl = await acl(before);
const beforeLegacy = await legacyCompiles(before);
const beforeExact = await compileNative(before, ['nombre', 'producto']);
await before.close();

// Despues: la cadena entera.
const db = await boot(names);
for (const variables of ACCEPTED) {
  const got = await compileNative(db, variables);
  if (got.error !== undefined) fail(`${JSON.stringify(variables)} tendria que compilar`, got);
  if (got.ok.length !== 1 || got.ok[0].step_key !== 'first_contact') fail('un solo paso first_contact', got.ok);
}
for (const variables of REFUSED) {
  const got = await compileNative(db, variables);
  if (got.error !== DIFFER) fail(`${JSON.stringify(variables)} tendria que dar variables_differ`, got);
}
{
  const got = await compileNative(db, undefined);
  if (got.error !== DIFFER) fail('un paso sin variables tendria que dar variables_differ', got);
}
// La forma de antes compila igual.
if (JSON.stringify(await compileNative(db, ['nombre', 'producto'])) !== JSON.stringify(beforeExact)) {
  fail('["nombre", "producto"] compila distinto que antes');
}
// El legado compila igual que antes, caso por caso (los variables_differ incluidos).
{
  const afterLegacy = await legacyCompiles(db);
  const differ = afterLegacy.filter((item, index) => JSON.stringify(item) !== JSON.stringify(beforeLegacy[index]));
  if (differ.length !== 0) fail('compile_cases.json compila distinto despues de la migracion', differ);
}
// La forma nativa suma variables_de y deja variables como estaba.
{
  const shape = (await db.query(`select public._flow_engine_native_steps('nativo:compra') as s`)).rows[0].s;
  if (JSON.stringify(shape[0].variables) !== JSON.stringify(['nombre', 'producto'])
      || JSON.stringify(shape[0].variables_de) !== JSON.stringify(['nombre', 'producto'])) {
    fail('la forma nativa no es la esperada', shape);
  }
  const legacy = (await db.query(`select public._flow_engine_legacy_steps('carrito')::text as s`)).rows[0].s;
  if (legacy.includes('variables_de')) fail('la forma del legado no tiene variables_de', legacy);
}
// El ACL y los atributos de las dos funciones no cambian.
if (JSON.stringify(await acl(db)) !== JSON.stringify(beforeAcl)) fail('cambio el ACL', [beforeAcl, await acl(db)]);
// Correrla dos veces aborta sin cambiar nada.
try {
  await db.exec(readFileSync(join(root, 'supabase/migrations', MIGRATION), 'utf8'));
  fail('correrla dos veces tendria que abortar');
} catch (error) {
  if (!String(error.message).includes('flow_engine_native_template_shape_already_applied')) {
    fail('la segunda corrida aborto por otra cosa', error.message);
  }
}
await db.exec('rollback').catch(() => {});
if ((await compileNative(db, ['producto'])).error !== undefined) fail('despues de la segunda corrida ya no compila');
await db.close();
console.log(`validate_flow_engine_native_template_shape: ok (${ACCEPTED.length} aceptadas, ${REFUSED.length + 1} rechazadas, ${COMPILE_CASES.length} casos del legado iguales)`);
