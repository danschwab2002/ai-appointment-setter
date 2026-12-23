"""Text checks of 20261007000100: the per-person proactive cap across flows.

The behaviour (the cap across two scopes of a tenant, the replay, another person,
the other form of the phone, another tenant, the window, max 2, the closed table)
is proven in PGlite by tests/sql/followup_engine/validate_pilot_proactive_contact_cap.mjs.
These checks pin what PGlite cannot: that the migration applies on every live
definition of the shared gate (Johanna does not have the 2026-09-29 to
2026-10-01 migrations), that it creates no function, and that the inventory and
the SQL suite know about it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "supabase" / "migrations"
MIGRATION = MIGRATIONS / "20261007000100_pilot_proactive_contact_cap.sql"
INVENTORY = ROOT / "scripts" / "supabase_schema_inventory.sql"
SQL_SUITE = ROOT / "tests" / "sql" / "followup_engine" / "package.json"

ANCHOR = "    v_local_date := (v_authorized_at at time zone v_scope.timezone)::date;\n"
# Every migration that (re)defines the shared gate, in the order they apply.
GATE_DEFINITIONS = (
    "20260810000100_lancemos_pilot_boundary.sql",
    "20260929000100_pilot_scope_additional_offers.sql",
    "20260929000200_pilot_scope_additional_source_events.sql",
    "20260930000300_pilot_scope_audience_mode.sql",
)


def _sql() -> str:
    return MIGRATION.read_text(encoding="utf-8")


def _gate_body(filename: str) -> str:
    sql = (MIGRATIONS / filename).read_text(encoding="utf-8")
    start = sql.index("create or replace function public.authorize_lancemos_pilot_request_start(")
    end = sql.index("$function$;", sql.index("as $function$", start))
    return sql[start:end]


def test_migration_comes_right_after_the_sck_one_and_creates_no_function() -> None:
    versions = sorted(path.name.split("_", 1)[0] for path in MIGRATIONS.glob("*.sql"))
    position = versions.index("20261007000100")
    assert versions[position - 1] == "20261005000100"
    # Despues van el arreglo de la adopcion (20261009000200), la reserva
    # portable del seguimiento con cupon (20261010000100) y el ultimo pago
    # rechazado con los eventos de la ficha (20261012000100), los filtros de la
    # revision diaria (20261015000100), las lecturas del Automation Expert
    # (20261015000200), el almacen de las definiciones de flujo
    # (20261016000100) y lo que hizo la persona (20261016000200), con la
    # compra hecha con nuestro link (20261016000300), y el link del producto
    # que nombra el agente (20261016000400), y el cupon personal del carrito
    # (20261018000100), con el link del primer mensaje del carrito
    # (20261018000200), el primer contacto de la ficha de pago
    # (20261019000100), B1 del pago rechazado (20261019000200) y la compra de
    # cualquier oferta del producto (20261019000300), los recordatorios de la
    # ficha (20261019000400), el cupon de otro caso que le llego a la persona
    # (20261019000500), los pasos con plantilla y cupon (20261019000600), el
    # seguimiento del pago rechazado (20261019000700), la ficha que sobrevive
    # a una respuesta (20261019000800), la autorizacion del link con el
    # intento ya arrancado (20261020000100) y el rol del Automation Expert para
    # proponer cambios de flujo (20261021000100) y las rutas del motor de flujos,
    # que suman la bolsa de los dos caminos a la puerta comun (20261021000200),
    # el tope de la historia del motor en 4 MB (20261021000300), la lectura
    # de /flows del Automation Expert sin timeout (20261021000400) y el camino
    # del motor para el carrito, que no toca el tope por persona de la puerta
    # comun y le suma un disparador a la tabla (20261022000100), lo que el
    # bridge del motor lee y marca (20261022000200) y las lecturas que cuentan
    # lo del motor (20261022000300), el modo «solo guardar» de Hotmart
    # (20261024000100) y el motor nativo (20261024000200), que le suma al
    # tope por persona solo lo que ya hacia su disparador: una ruta nativa es
    # una ruta en motor, y el link para quien se dio de baja y escribe por su
    # cuenta (20261024000400), que no toca la puerta, y el bridge del motor
    # nativo (20261024000500), el AE que crea flujos (20261024000600) y sus
    # lecturas del motor nativo (20261025000100), que tampoco.
    assert versions[position + 1:] == [
        "20261009000200",
        "20261010000100",
        "20261012000100",
        "20261015000100",
        "20261015000200",
        "20261016000100",
        "20261016000200",
        "20261016000300",
        "20261016000400",
        "20261018000100",
        "20261018000200",
        "20261019000100",
        "20261019000200",
        "20261019000300",
        "20261019000400",
        "20261019000500",
        "20261019000600",
        "20261019000700",
        "20261019000800",
        "20261020000100",
        "20261021000100",
        "20261021000200",
        "20261021000300",
        "20261021000400",
        "20261022000100",
        "20261022000200",
        "20261022000300",
        "20261024000100",
        "20261024000200",
        "20261024000400",
        "20261024000500",
        "20261024000600",
        "20261025000100",
        "20261025000200",
        "20261025000300",
        "20261025000400",
        "20261026000100",
        "20261026000200",
        "20261028000100",
        "20261028000200",
        "20261028000300",
        "20261028000400",
        "20261030000100",
        "20261030000200",
        "20261030000300",
        "20261030000400",
        "20261101000100",
        "20261101000200",
        "20261101000300",
        # La renovacion por respuesta y el cupon del turno (E-267).
        "20261102000100",
        "20261102000200",
        # El barrido del seguimiento a 24 h nativo (E-269).
        "20261102000300",
        "20261102000400",
        # Los rechazos de Meta y el unico reintento del 131049 (E-284): no
        # tocan la puerta comun.
        "20261103000500",
        # El historial de la pagina de aprobacion (E-295): dos lecturas del rol de la pagina.
        "20261103000600",
        # Si la persona ya es cliente (20261103000700, E-297).
        "20261103000700",
        # Las cuatro ramas del pago rechazado nativo (20261103000900, E-306).
        "20261103000900",
        # El aviso de derivaciones sin atender (20261103001000, E-309).
        "20261103001000",
        # La etiqueta de un segmento en un flujo nativo (20261103001300, E-316).
        "20261103001300",
        # La entrada a una campana: lo que contesto cada conversacion a la pregunta (20261103001500, E-317).
        "20261103001500",
        # El origen de un recorrido nativo para la campana por landing (20261103001700, E-321): una lectura de service_role.
        "20261103001700",
        # El cierre del caso por el cupon de una campana (20261106000100, E-339): una RPC de service_role.
        "20261106000100",
        # El rechazo de la cuenta espera a que la cuenta vuelva (20261107000100, E-348): dos tablas y ocho RPC de service_role.
        "20261107000100",
        # El almacen dice quien ejecuta cada flujo (20261108000100, E-353).
        "20261108000100",
        # La base no publica una version nativa que el motor no ejecuta (20261108004100, E-357).
        "20261108004100",
        # Las campanas del Automation Expert como dato (20261108005000, E-355).
        "20261108005000",
        # El sondeo de Meta y el aviso en el hilo (20261109000100, E-361).
        "20261109000100",
        # La oferta de la campana en el link del agente (20261110000500, E-410).
        "20261110000500",
        # El caso se cierra cuando su ultimo toque termina sin salir (20261111000100, E-423).
        "20261111000100",
        # Un pago pendiente que se cancela no clasifica la intencion (20261111000200, E-423).
        "20261111000200",
        # Los numeros del tablero (20261112200000, E-507).
        "20261112200000",
        "20261112210000",
        "20261112210100",
        "20261112210200",
        # El pago rechazado completo en el nativo (20261112210300, E-483, C3).
        "20261112210300",
        # El pago rechazado sin formulario de una oferta de campana (20261112210400, E-483, pieza PF).
        "20261112210400",
        # El cupon propio por persona en el nativo (20261112210500, E-483, C2).
        "20261112210500",
        # El evento de un disparo por audiencia en el nativo (20261112210600, E-483, para E-484).
        "20261112210600",
        # El disparo por audiencia y su lista congelada (20261112220000, E-484).
        "20261112220000",
        # El tope por persona del nativo (20261112230000, E-483, C6).
        "20261112230000",
        # La ficha de OXXO nativa (20261113200000, E-528, C4).
        "20261113200000",
        # El correlador que decide solo y su pregunta (20261114000100 y 20261114000150, E-536).
        "20261114000100",
        "20261114000150",
        # Las ofertas huerfanas de Hotmart (20261114000300, E-565).
        "20261114000300",
        # El producto que suma el AE (20261115000100, E-569).
        "20261115000100",
        # Publicar con siembra el producto del AE (20261115000200, E-575).
        "20261115000200",
        # La audiencia de hoy de un flujo de audiencia para el rol del agente (20261116000100, E-622).
        "20261116000100",
        # El registro de permiso de WhatsApp (20261116000200, E-627).
        "20261116000200",
        # El destinatario de un flujo nativo de audiencia (20261117000500, E-661).
        "20261117000500",
        # La repeticion de un flujo de audiencia cuenta solo a quien arranco (20261117000600, E-665).
        "20261117000600",
        # Los motivos de quien no arranco en un envio a una audiencia (20261117000700, E-666).
        "20261117000700",
        # El numero de conversacion de los avisos del correlador (20261118000300, E-656).
        "20261118000300",
        # El choque de identidad en la admision es un rechazo con nombre (20261125000100).
        "20261125000100",
        # El almacen del masivo (20261125000200).
        "20261125000200",
        # Preparar y los vetos de la base del masivo (20261125000300).
        "20261125000300",
        # El registro por persona del masivo (20261125000400).
        "20261125000400",
        # La pausa del agente (20261126100000, 5.4).
        "20261126100000",
        # La instruccion temporal para todas las conversaciones (20261126200000, 5.3 de Z1).
        "20261126200000",
        # Exportar contactos (20261126300000).
        "20261126300000",
        # Las reglas de palabra clave (20261126400000, Z1 3.9).
        "20261126400000",
        # Las corridas del juez de una campana que pide el AE (20261126500000).
        "20261126500000",
        # El conocimiento vivo del AE (20261126600000, pieza 5.5).
        "20261126600000",
        # El pais y la hora del evento de la audiencia (20261126700000, piezas 4.4 y 4.5).
        "20261126700000",
        # Las fases del lanzamiento (20261126800000).
        "20261126800000",
        # Los frenos ante Meta (20261127100000, F1).
        "20261127100000",
        "20261127300000",
        # El flujo de la palabra clave (20261127400000, Z2 3.9).
        "20261127400000",
        # La confirmacion de registro (20261127500000, 4.3).
        "20261127500000",
        # El texto fijo tercero del seguimiento por silencio (U4), que no toca la puerta.
        "20261128100000",
        # La reanudacion por la decision vista de una persona (20261128200000, E-577).
        "20261128200000",
        # El cierre de la conversacion que Chatwoot resolvio (20261128300000, parte 3 de E-539).
        "20261128300000",
        # El recordatorio antes del evento de un registro (20261128400000, T6).
        "20261128400000",
        # A quien va un masivo (20261201000100, bulk-send-audience-v1).
        "20261201000100",
        # Las listas para ir a buscar de la exportacion (20261203100000, contact-export-v1.1).
        "20261203100000",
        # La oferta que suma el AE (20261210100000, instance-offer-additions-v1).
        "20261210100000",
        # Aprobar la oferta desde la pagina (20261210200000, instance-offer-additions-v1 1.2.0).
        "20261210200000",
        # El tope por persona cuenta el masivo y no frena el registro (20261211100000, G1-16).
        "20261211100000",
        # El medio del encabezado de una plantilla (20261211200000, G1-17 E3).
        "20261211200000",
        "20261211300000",
        # El mismo movil en dos formas (20261219100000 y 20261219200000, 1.54.3).
        "20261219100000",
        "20261219200000",
        # El flujo pone la etiqueta que se elija (20261222100000, flow-chosen-labels-v1).
        "20261222100000",
        # El recordatorio despues del mensaje de la compra (20261223100000, purchase-reminder-v1).
        "20261223100000",
    ]

    sql = _sql()
    assert sql.lstrip().startswith("-- Migration:")
    assert "\nbegin;\n" in sql and sql.rstrip().endswith("commit;")
    # The gate is changed in place (create or replace keeps its grants) and the
    # DO blocks are anonymous: nothing new to grant or revoke but the table.
    assert "create function" not in sql
    assert "create or replace function" not in sql
    assert "drop function" not in sql


def test_every_definition_of_the_gate_has_the_anchor_exactly_once() -> None:
    names = sorted(
        path.name
        for path in MIGRATIONS.glob("*.sql")
        if "create or replace function public.authorize_lancemos_pilot_request_start("
        in path.read_text(encoding="utf-8")
    )
    assert tuple(names) == GATE_DEFINITIONS
    for name in GATE_DEFINITIONS:
        body = _gate_body(name)
        assert body.count(ANCHOR) == 1, name
        # The block reads the selected identity and the scope tenant, which every
        # definition has before the anchor.
        assert body.index("into v_identity") < body.index(ANCHOR), name
        assert "v_scope.tenant_key" in body, name


def test_the_block_goes_before_the_scope_budgets_and_fails_closed() -> None:
    sql = _sql()
    assert "v_anchor constant text :=\n" in sql
    assert "E'    v_local_date := (v_authorized_at at time zone v_scope.timezone)::date;\\n'" in sql
    # Insert before the anchor, so the cap runs after the replay, the cohort and
    # the audience, and before the total and daily budgets of the scope.
    assert "execute replace(v_definition, v_anchor, v_block || v_anchor);" in sql
    # Exactly once, never twice, never on a definition someone changed.
    assert "<> length(v_anchor)" in sql
    assert "position('pilot_proactive_contact_cap: begin' in v_definition) > 0" in sql
    assert sql.count("errcode = '55000'") == 3
    compact = re.sub(r"\s+", " ", sql)
    # Serialized per person across scopes: the control lock is per scope.
    assert "pg_advisory_xact_lock(hashtextextended(" in compact
    assert "''pilot-proactive-contact-cap:'' || v_scope.tenant_key" in compact
    # Counted across every scope of the tenant, by contact and by phone form.
    assert "where scope_row.tenant_key = v_scope.tenant_key" in compact
    assert "public._whatsapp_phone_variants(v_identity.external_user_id)" in compact
    assert "and other.account_id = v_identity.account_id" in compact
    assert "''pilot_contact_proactive_cap_reached''::text" in compact


def test_the_cap_table_is_opt_in_and_closed_to_the_api() -> None:
    sql = _sql()
    assert "create table public.pilot_proactive_contact_caps (" in sql
    assert "tenant_key text primary key" in sql
    assert "check (max_request_starts between 1 and 20)" in sql
    assert "alter table public.pilot_proactive_contact_caps enable row level security;" in sql
    assert "revoke all on table public.pilot_proactive_contact_caps from public;" in sql
    assert "rolname in ('anon','authenticated','service_role')" in sql
    assert "revoke all on table public.pilot_proactive_contact_caps from %I" in sql
    # Nothing seeds a tenant: without a row there is no cap.
    assert "insert into public.pilot_proactive_contact_caps" not in sql


def test_the_inventory_fingerprints_the_migration() -> None:
    inventory = INVENTORY.read_text(encoding="utf-8")
    block = inventory.split("'20261007000100',", 1)[1].split("'pilot_proactive_contact_cap'", 1)[0]
    assert "'20261007000100_pilot_proactive_contact_cap.sql'" in block
    for marker in (
        "relation.relname = 'pilot_proactive_contact_caps'",
        "to_regclass('public.pilot_proactive_contact_caps') is null then 0",
        "pilot_outbound_authorizations_contact_time_idx",
        "authorize_lancemos_pilot_request_start(text,integer,text,bigint,bigint,text,text,text,text,text,text,uuid,uuid,uuid,timestamptz)",
        "pilot_proactive_contact_cap: begin",
    ):
        assert marker in block
    assert re.sub(r"\s+", "", block).endswith(",4,")


def test_the_sql_suite_runs_the_validator() -> None:
    script = json.loads(SQL_SUITE.read_text(encoding="utf-8"))["scripts"]["test"]
    assert "node validate_pilot_proactive_contact_cap.mjs" in script
