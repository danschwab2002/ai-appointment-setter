"""The inbox change of an instance (scripts/publish_inbox_binding_version.py), end to end, on a real PostgreSQL.

The script runs on the VPS with ``docker exec ... psql`` against the database of
the instance and, read only, against the database of Chatwoot. Here ``docker``
is a shim that sends ``exec ... psql`` to the local ``psql`` (the instance to
this database, Chatwoot to a second one) and the terminal types the code the
script shows. The whole migration chain is applied; nothing else is replaced.

The instance is the shape of Maribel on 2026-10-25 (read in a read only session
of maribel_db that day): one active binding v1 of ``lancemos``, its inbound
scope v1, its handoff policy v1, its catalog row, its purchase policy, and two
pilot scopes (recovery and first contact) with their controls ``inactive``, all
on the provisional inbox 12 of account 3. The Chatwoot side is the capture
tests/fixtures/inbox_binding_version/chatwoot_inboxes_20261025.json: inbox 12
(Channel::Api, account 3) and inbox 11 (WhatsApp Cloud of ATT1, account 2), plus
two synthetic ones built from those shapes: 13, the WhatsApp inbox of the number
in account 3 (inbox 11 with account 3), and 14, another Channel::Api of
account 3. The values of the business come from the ATT1 fixture
(tests/fixtures/instances/att1): only the inbox and the account matter here.

What it proves, in order:

1. the same inbox, an inbox of another account, a Channel::Api that never had
   the binding and an inbox that does not exist are refused, and nothing changes;
2. with a control ``armed`` it refuses (cases in flight); once ``paused`` it
   goes on, and the activation leaves it ``inactive`` (never armed);
3. dry run (no ``--aplicar``) with inbox 13: it shows the plan and writes
   nothing (every table counted before and after);
4. ``--aplicar`` with a wrong code writes nothing;
5. ``--aplicar`` publishes binding v2 (active, inbox 13; v1 retired), the
   purchase policy v2, inbound scope v2 with its catalog row, handoff policy v2,
   and v2 of both pilot scopes with ``chatwoot-inbox:13``, each control pointing
   to it, ``inactive``; the RPC the bridge reads resolves v2;
6. running it again with 13 is refused (same inbox);
7. going back with inbox 12 (the provisional Channel::Api, which had a binding)
   publishes v3 on inbox 12;
8. every psql call carried its values in the COPY block, never in the SQL text.

The base has the table of the offers added from the page (the whole chain is applied) and
no row in it: the script reads no ``sumadas`` and goes on without ``--manifiesto``, as
before G1-06 E5.

Then ATT1 with an offer added from the page (G1-06 E5, instance-offer-additions-v1 1.3.0),
in a second disposable database: the base is the one tests/sql/followup_engine/
real_postgres_add_instance_offers.py builds (binding att1 v1 with gopi6lh7 and three
additional offers on inbox 11 of account 2, its inbound scope, its catalog row and the
four pilot scopes), the controls paused, and si2c5i2i proposed, validated and approved
through approver_publish_instance_offer_v1 with the plan the page builds. The new inbox
is 15, a WhatsApp inbox of account 2 built from the shape of inbox 11. The new manifest
is tests/fixtures/instances/att1-523da17-20261210/instancia.toml (si2c5i2i at the end)
with the inbox, the binding version and the inbound scope version of the change:

9. without ``--manifiesto``, and with a manifest that does not declare si2c5i2i (the one of
   2026-12-03), it refuses, in seco and with ``--aplicar``, and nothing changes;
10. a manifest that declares si2c5i2i with another landing, or in another place of the
    list, is refused too (the bridge compares the row with the manifest tuple by tuple and
    in order: it would give 503), and nothing changes;
11. with the manifest that declares it in the same place, it publishes: binding v2 on inbox
    15 keeps si2c5i2i at the end with its landing, the catalog row of si2c5i2i is copied to
    the inbound scope v2 and the four pilot scopes v2 keep it; the bridge with the new
    manifest reads exactly that row (resolve_commercial_ally_runtime_binding_v2 gives no
    ``sumadas`` for v2, and the manifest is the row), so /ready would be 200;
12. after that, the script reads no ``sumadas`` (the addition is tied to the retired v1).
"""

from __future__ import annotations

import dataclasses
import importlib.util
import io
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tests" / "fixtures"
STORE_SPEC = importlib.util.spec_from_file_location(
    "real_postgres_flow_store", ROOT / "tests/sql/followup_engine/real_postgres_flow_store.py")
SCRIPT_SPEC = importlib.util.spec_from_file_location(
    "publish_inbox_binding_version", ROOT / "scripts/publish_inbox_binding_version.py")
assert STORE_SPEC and STORE_SPEC.loader and SCRIPT_SPEC and SCRIPT_SPEC.loader
store = importlib.util.module_from_spec(STORE_SPEC)
STORE_SPEC.loader.exec_module(store)
script = importlib.util.module_from_spec(SCRIPT_SPEC)
sys.modules[SCRIPT_SPEC.name] = script
SCRIPT_SPEC.loader.exec_module(script)
# La base con forma de ATT1 y la aprobacion de una sumada: las del arnes de add_instance_offers.
OFFERS_SPEC = importlib.util.spec_from_file_location(
    "real_postgres_add_instance_offers", ROOT / "tests/sql/followup_engine/real_postgres_add_instance_offers.py")
assert OFFERS_SPEC and OFFERS_SPEC.loader
offers = importlib.util.module_from_spec(OFFERS_SPEC)
OFFERS_SPEC.loader.exec_module(offers)
from bridge.commercial_ally import CommercialAllyConfig  # noqa: E402
from bridge.instance_manifest import InstanceManifest  # noqa: E402
from bridge.offer_approval import publish_plan  # noqa: E402
from bridge.offer_overlay import expected_with_additions, parse_additions  # noqa: E402

CAPTURE = json.loads((FIXTURES / "inbox_binding_version/chatwoot_inboxes_20261025.json").read_text(encoding="utf-8"))
MANIFEST = tomllib.loads((FIXTURES / "instances/att1/instancia.toml").read_text(encoding="utf-8"))
PILOT = json.loads((FIXTURES / "instances/att1/politica-piloto.json").read_text(encoding="utf-8"))
TENANT = "lancemos"
FUNNEL = "maribel"
ACCOUNT = 3
OLD_INBOX = 12
NEW_INBOX = 13
ENV = {"CONTENEDOR_DB": "maribel_db", "CONTENEDOR_CHATWOOT_DB": "chatwoot-db", "BASE_CHATWOOT_DB": "infra",
       "CONTENEDOR_BRIDGE": "maribel_appointment-bridge"}
SCOPES = ("maribel-recuperacion", "maribel-primer-contacto")
ATT1_NEW_INBOX = 15
TABLES = ("commercial_ally_runtime_bindings", "commercial_ally_hotmart_purchase_policies",
          "inbound_commercial_scope_versions", "checkout_offer_catalog", "human_handoff_projection_policies",
          "pilot_scope_versions", "pilot_runtime_controls", "pilot_control_events")


def chatwoot_env() -> dict[str, str]:
    env = store.pg_env()
    env["PGDATABASE"] = env["PGDATABASE"] + "_chatwoot"
    return env


class ShimDocker:
    """``docker``, sin docker: psql local, y un /ready que no se pide en este arnes."""

    def __init__(self) -> None:
        self.scripts: list[str] = []

    def run(self, argv, stdin=""):
        argv = list(argv)
        if argv[:1] == ["ps"]:
            return subprocess.CompletedProcess(argv, 0, argv[2].removeprefix("name=") + "\n", "")
        if argv[:2] == ["exec", "-i"] and argv[3:5] == ["psql", "-X"]:
            container, cleaned, rest = argv[2], [store.PSQL], iter(argv[4:])
            for arg in rest:
                if arg in ("-U", "-d"):
                    next(rest)
                    continue
                cleaned.append(arg)
            self.scripts.append(stdin)
            env = store.pg_env() if container == "maribel_db" else chatwoot_env()
            return subprocess.run(cleaned, input=stdin, text=True, capture_output=True, env=env, check=False)
        raise AssertionError(f"unexpected docker call: {argv[:3]}")


class ShimTerminal:
    def __init__(self) -> None:
        self.wrong_next = False

    def ask(self, prompt: str) -> str:
        code = re.search(r"escribi ([0-9a-f]+)", prompt)
        assert code, prompt
        if self.wrong_next:
            self.wrong_next = False
            return "000000"
        return code.group(1)


def seed() -> None:
    lit = store.literal
    inst, hot, offer = MANIFEST["instancia"], MANIFEST["hotmart"], MANIFEST["hotmart"]["ofertas"][0]
    policy = PILOT["first_contact"]["policy"]
    page = offer["url"].split("://", 1)[1]
    host, path = page.split("/", 1)
    store.query(f"""
      insert into public.commercial_ally_runtime_bindings
        (tenant_ref, funnel_ref, binding_version, status, ally_ref, lead_ally_name, lead_site, lead_landing_id,
         lead_page_host, lead_page_path, product_hotlink, product_name, product_price, currency, offer_code,
         consent_copy_version, hotmart_product_id, chatwoot_account_id, chatwoot_inbox_id,
         inbound_scope_key, inbound_scope_version)
      values ({lit(TENANT)}, {lit(FUNNEL)}, 1, 'active', {lit(FUNNEL)}, {lit(inst['marca'])},
        {lit(offer['site'])}, {lit(offer['landing_id'])}, {lit(host)}, {lit('/' + path)},
        {lit(hot['hotlink'])}, {lit(hot['product_name'])}, {lit(hot['precio'])}::numeric, {lit(hot['moneda'])},
        {lit(offer['codigo'])}, {lit(MANIFEST['consentimiento']['copy_version'])}, {hot['product_id']},
        {ACCOUNT}, {OLD_INBOX}, 'maribel-inbound', 1);
      insert into public.commercial_ally_hotmart_purchase_policies (tenant_ref, funnel_ref, binding_version, enabled, max_lookback)
      values ({lit(TENANT)}, {lit(FUNNEL)}, 1, true, '30 days'::interval);
      insert into public.inbound_commercial_scope_versions
        (scope_key, version, status, tenant_key, chatwoot_account_id, chatwoot_inbox_id, external_product_id,
         offer_code, approved_by, approved_at, published_at)
      values ('maribel-inbound', 1, 'published', {lit(TENANT)}, {ACCOUNT}, {OLD_INBOX}, {lit(hot['hotlink'])},
        {lit(offer['codigo'])}, 'aprovisionar-maribel-v1', now(), now());
      insert into public.checkout_offer_catalog
        (tenant_ref, funnel_ref, scope_key, scope_version, product_ref, landing_ref, offer_code,
         checkout_base_url, checkout_mode, default_for_inbound, status, version, approved_by, approved_at)
      values ({lit(TENANT)}, {lit(FUNNEL)}, 'maribel-inbound', 1, {lit(hot['hotlink'])}, {lit(offer['landing_id'])},
        {lit(offer['codigo'])}, {lit('https://pay.hotmart.com/' + hot['hotlink'])}, 10, true, 'active', 1,
        'aprovisionar-maribel-v1', now());
      insert into public.human_handoff_projection_policies
        (policy_key, policy_version, expected_team_id, note_template_key, note_template_version,
         private_note_body, active, inbound_scope_key, inbound_scope_version)
      values ('maribel-derivacion-entrante', 1, 3, 'maribel-nota-derivacion', 1,
        'Derivacion automatica del setter.', true, 'maribel-inbound', 1);
      insert into public.followup_policy_versions
        (policy_key, version, status, purpose, timezone, business_windows, grace_period, expires_after,
         max_automatic_messages, steps, approved_by, approved_at, published_at)
      values ({lit(policy['policy_key'])}, {policy['version']}, 'published', {lit(policy['purpose'])},
        {lit(inst['zona_horaria'])}, {lit(policy['business_windows'])}, {lit(policy['grace_period'])}::interval,
        {lit(policy['expires_after'])}::interval, {policy['max_automatic_messages']}, {lit(policy['steps'])},
        'aprovisionar-maribel-v1', now(), now());
    """)
    for key in SCOPES:
        store.query(f"""
          insert into public.pilot_scope_versions
            (scope_key, version, status, tenant_key, chatwoot_account_id, chatwoot_inbox_id, channel,
             channel_provider, channel_account_ref, source, source_event_type, additional_source_event_types,
             external_product_id, offer_code, additional_offer_codes, purpose, policy_key, policy_version,
             timezone, max_cohort_contacts, max_outbound_request_starts_total,
             max_outbound_request_starts_per_day, audience_mode, approved_by, approved_at, published_at)
          values ({lit(key)}, 1, 'published', {lit(TENANT)}, {ACCOUNT}, {OLD_INBOX}, 'whatsapp', 'waba',
            {lit(f'chatwoot-inbox:{OLD_INBOX}')}, 'hotmart', 'PURCHASE_OUT_OF_SHOPPING_CART', '{{}}'::text[],
            {lit(str(hot['product_id']))}, {lit(offer['codigo'])}, '{{}}'::text[], 'cart_recovery',
            {lit(policy['policy_key'])}, {policy['version']}, {lit(inst['zona_horaria'])}, 5, 20, 20,
            'manual_cohort', 'aprovisionar-maribel-v1', now(), now());
          insert into public.pilot_runtime_controls (scope_key, scope_version, runtime_state, generation, changed_by, change_reason)
          values ({lit(key)}, 1, 'inactive', 0, 'aprovisionar-maribel-v1', 'desarmado');
        """)


def install() -> None:
    # La guarda del arnes del almacen: ALLOW_DISPOSABLE_DATABASE=flow-store y una base vacia que
    # empieza con flow_store (flow_store_inbox_binding_ci en la CI).
    store.install_schema()
    seed()
    install_chatwoot()


def install_chatwoot() -> None:
    """La base de Chatwoot de la base de la instancia en uso (la de Maribel o la de ATT1)."""
    chatwoot = chatwoot_env()["PGDATABASE"]
    store.query(f'drop database if exists "{chatwoot}"')
    store.query(f'create database "{chatwoot}"')
    whatsapp = CAPTURE["channel_whatsapp"][0]
    templates = json.dumps(whatsapp["message_templates"], ensure_ascii=True).replace("'", "''")
    inboxes = [*CAPTURE["inboxes"],
               {**CAPTURE["inboxes"][0], "id": NEW_INBOX, "account_id": ACCOUNT, "channel_id": 30},
               {**CAPTURE["inboxes"][1], "id": 14, "channel_id": 31},
               {**CAPTURE["inboxes"][0], "id": ATT1_NEW_INBOX, "account_id": 2, "channel_id": 32}]
    sql = ["create table inboxes (id integer primary key, account_id integer, channel_type text, "
           "channel_id integer, enable_auto_assignment boolean);",
           "create table channel_whatsapp (id integer primary key, account_id integer, phone_number text, "
           "provider text, message_templates jsonb);",
           f"insert into channel_whatsapp values ({whatsapp['id']}, {whatsapp['account_id']}, '+10000000000', "
           f"'{whatsapp['provider']}', '{templates}'::jsonb);",
           f"insert into channel_whatsapp values (30, {ACCOUNT}, '+10000000001', 'whatsapp_cloud', '{templates}'::jsonb);",
           f"insert into channel_whatsapp values (32, 2, '+10000000002', 'whatsapp_cloud', '{templates}'::jsonb);"]
    for inbox in inboxes:
        sql.append(f"insert into inboxes values ({inbox['id']}, {inbox['account_id']}, '{inbox['channel_type']}', "
                   f"{inbox['channel_id']}, {str(inbox['enable_auto_assignment']).lower()});")
    result = subprocess.run([store.PSQL, "-X", "-q", "-v", "ON_ERROR_STOP=1"], input="\n".join(sql) + "\n",
                            text=True, capture_output=True, env=chatwoot_env(), check=False)
    store.require(result.returncode == 0, result.stderr)


def run(ops, *argv: str) -> tuple[int, str]:
    ops.out = io.StringIO()
    code = script.main(list(argv), ops=ops)
    return code, ops.out.getvalue()


def snapshot() -> dict[str, str]:
    return {table: store.query(f"select count(*) || ':' || coalesce(md5(string_agg(t::text, '|' order by t::text)), '') "
                               f"from public.{table} t") for table in TABLES}


def base(inbox: int) -> list[str]:
    return ["--tenant", TENANT, "--inbox-nuevo", str(inbox), "--quien", "dan", "--motivo", "llego el numero"]


def main() -> None:
    install()
    docker, terminal = ShimDocker(), ShimTerminal()
    ops = script.Ops(script.Config.from_env(ENV, needs_bridge=False), docker=docker, terminal=terminal)
    before = snapshot()

    # 0. la tabla de las sumadas existe y esta vacia: la lectura no trae ninguna y nada pide --manifiesto.
    store.require(store.query("select to_regclass('public.instance_offer_additions') is not null") == "t",
                  "the chain has the table of the added offers")
    store.require(ops.read_current(TENANT).get("sumadas") == [], "no added offers in Maribel")

    # 1. lo que no sirve se frena sin escribir.
    for inbox, expected in ((OLD_INBOX, "ya tiene el binding"), (11, "es de la cuenta 2"),
                            (14, "no de WhatsApp"), (99, "no existe")):
        code, out = run(ops, *base(inbox))
        store.require(code == 1 and expected in out, f"inbox {inbox}: {code} {out}")
    store.require(snapshot() == before, "a refused inbox changed something")

    # 2. un control armado frena.
    armed = store.query("select runtime_state from public.set_lancemos_pilot_runtime_state("
                        "'maribel-recuperacion', 1, 0, 'armed', 'test', 'armado para la prueba')")
    store.require(armed == "armed", armed)
    code, out = run(ops, *base(NEW_INBOX))
    store.require(code == 1 and "inbox_binding_control_armed" in out, out)
    paused = store.query("select runtime_state from public.set_lancemos_pilot_runtime_state("
                         "'maribel-recuperacion', 1, 1, 'paused', 'test', 'pausado')")
    store.require(paused == "paused", paused)
    before = snapshot()

    # 3. en seco: el plan, y nada escrito.
    code, out = run(ops, *base(NEW_INBOX))
    store.require(code == 0, out)
    for line in ("binding maribel: v1 (retired) -> v2 (active)", "scope entrante maribel-inbound: v1 -> v2",
                 "derivacion maribel-derivacion-entrante: v1 -> v2", "catalogo de ofertas: 1 filas",
                 "scope del piloto maribel-primer-contacto: v1 -> v2", "scope del piloto maribel-recuperacion: v1 -> v2",
                 "politica de compra maribel: copiada de v1 a v2", "CHATWOOT_INBOX_ID=13",
                 "LANCEMOS_PILOT_CHANNEL_ACCOUNT_REF=chatwoot-inbox:13", "CHATWOOT_CUT_B_SCOPE_VERSION=2",
                 "HANDOFF_PROJECTION_POLICY_VERSION=2", "[instancia].binding_version = 2",
                 "[chatwoot].inbox_id = 13", "[inbound].scope_version = 2", "EN SECO"):
        store.require(line in out, f"dry run without {line!r}:\n{out}")
    store.require(snapshot() == before, "the dry run changed something")

    # 4. un codigo equivocado no escribe.
    terminal.wrong_next = True
    code, out = run(ops, *base(NEW_INBOX), "--aplicar")
    store.require(code == 1 and "el codigo no coincide" in out, out)
    store.require(snapshot() == before, "a wrong code changed something")

    # 5. aplicar.
    code, out = run(ops, *base(NEW_INBOX), "--aplicar")
    store.require(code == 0 and "APLICADO" in out, out)
    bindings = store.query("select string_agg(binding_version || ':' || status || ':' || chatwoot_inbox_id || ':' "
                           "|| inbound_scope_version, ',' order by binding_version) "
                           "from public.commercial_ally_runtime_bindings")
    store.require(bindings == "1:retired:12:1,2:active:13:2", bindings)
    resolved = store.query("select chatwoot_inbox_id from public.resolve_commercial_ally_runtime_binding("
                           "'lancemos', 'maribel', 2)")
    store.require(resolved == "13", resolved)
    store.require(store.query("select count(*) from public.commercial_ally_hotmart_purchase_policies "
                              "where binding_version = 2 and enabled") == "1", "purchase policy v2")
    store.require(store.query("select chatwoot_inbox_id || ':' || status from public.inbound_commercial_scope_versions "
                              "where scope_key = 'maribel-inbound' and version = 2") == "13:published", "inbound v2")
    store.require(store.query("select count(*) from public.checkout_offer_catalog where scope_key = 'maribel-inbound' and scope_version = 2 "
                              "and status = 'active' and default_for_inbound") == "1", "catalog v2")
    store.require(store.query("select inbound_scope_version || ':' || active from public.human_handoff_projection_policies "
                              "where policy_key = 'maribel-derivacion-entrante' and policy_version = 2") == "2:true",
                  "handoff v2")
    for key, state in zip(SCOPES, ("inactive", "inactive"), strict=True):
        row = store.query(f"select c.scope_version || ':' || c.runtime_state || ':' || s.channel_account_ref "
                          f"from public.pilot_runtime_controls c join public.pilot_scope_versions s "
                          f"on s.scope_key = c.scope_key and s.version = c.scope_version where c.scope_key = '{key}'")
        store.require(row == f"2:{state}:chatwoot-inbox:13", f"{key}: {row}")

    # 6. otra vez con el mismo inbox: frena.
    code, out = run(ops, *base(NEW_INBOX), "--aplicar")
    store.require(code == 1 and "ya tiene el binding" in out, out)

    # 7. volver a la bandeja provisoria.
    code, out = run(ops, *base(OLD_INBOX), "--aplicar")
    store.require(code == 0 and "binding maribel: v2 (retired) -> v3 (active)" in out, out)
    store.require(store.query("select chatwoot_inbox_id || ':' || inbound_scope_version from "
                              "public.commercial_ally_runtime_bindings where status = 'active'") == "12:3", "v3")

    # 8. los valores fueron por COPY, nunca en el texto del SQL.
    for sql in docker.scripts:
        body = sql.split("\\.\n", 1)[1]
        for literal in ("'lancemos'", "llego el numero", "'dan'"):
            store.require(literal not in body, f"{literal} in the SQL text")

    att1()
    print("inbox_binding_version_real_postgres=OK")


# ---------------------------------------------------------------------------
# ATT1 con una oferta sumada desde la pagina (G1-06 E5).
# ---------------------------------------------------------------------------

ATT1_TABLES = (*TABLES, "instance_offer_additions", "hotmart_purchase_intent_scopes")
ATT1_SCOPES = ("att1-ficha", "att1-pago-rechazado", "att1-primer-contacto", "att1-recuperacion")


def use_att1_database() -> None:
    """Una base descartable aparte: el binding de un tenant se mueve entero, y el de Maribel ya esta."""
    url = urlsplit(store.DATABASE_URL)
    name = url.path.lstrip("/") + "_att1"
    store.query(f'drop database if exists "{name}"')
    store.query(f'create database "{name}"')
    other = urlunsplit(url._replace(path="/" + name))
    store.DATABASE_URL = other
    offers.store.DATABASE_URL = other


def att1_manifest(text: str | None = None, *, replace: tuple[tuple[str, str], ...] = ()) -> Path:
    """El manifiesto nuevo de ATT1: el del 2026-12-10 (si2c5i2i al final) con lo que cambia el inbox."""
    text = offers.ATT1_AFTER.read_text(encoding="utf-8") if text is None else text
    for old, new in (("\ninbox_id = 11\n", f"\ninbox_id = {ATT1_NEW_INBOX}\n"), ("\nbinding_version = 1\n", "\nbinding_version = 2\n"),
                     ("\nscope_version = 1\n", "\nscope_version = 2\n"), *replace):
        store.require(text.count(old) == 1, f"{old!r} is not once in the manifest")
        text = text.replace(old, new)
    return offers.att1_text(text)


def si2_elsewhere() -> str:
    """El manifiesto del 2026-12-10 con el bloque de si2c5i2i antes de la primera oferta adicional."""
    text = offers.ATT1_AFTER.read_text(encoding="utf-8")
    start = text.index('[[hotmart.ofertas]]\ncodigo = "si2c5i2i"')
    block = text[start:text.index("\n\n", start) + 2]
    first = text.index('[[hotmart.ofertas]]\ncodigo = "bmaztyhg"')
    return text[:first] + block + text[first:start] + text[start + len(block):]


def att1_snapshot() -> dict[str, str]:
    return {table: store.query(f"select count(*) || ':' || coalesce(md5(string_agg(t::text, '|' order by t::text)), '') "
                               f"from public.{table} t") for table in ATT1_TABLES}


def att1() -> None:
    use_att1_database()
    store.install_schema()
    # La politica que nombran los scopes del piloto de la base de add_instance_offers (alli la siembra Maribel).
    store.query("""
      insert into public.followup_policy_versions
        (policy_key, version, status, purpose, timezone, business_windows, grace_period, expires_after,
         max_automatic_messages, steps, approved_by, approved_at, published_at)
      values ('maribel-recuperacion-un-toque', 1, 'published', 'cart_recovery', 'America/Mexico_City',
              '[{"days":[1,2,3,4,5,6,7],"start":"09:00","end":"21:00"}]'::jsonb, '0 seconds', '1 day', 1,
              '[{"mode":"freeform","step_key":"first_contact"}]'::jsonb, 'aprovisionar', now(), now())""")
    offers.seed_att1()
    install_chatwoot()
    for key in ATT1_SCOPES:  # la base las deja armadas, como en ATT1; el cambio de inbox pide pausarlas
        version, generation = store.query(f"select scope_version || '|' || generation from public.pilot_runtime_controls "
                                          f"where scope_key = '{key}'").split("|")
        paused = store.query(f"select runtime_state from public.set_lancemos_pilot_runtime_state("
                             f"'{key}', {version}, {generation}, 'paused', 'test', 'pausado para mover el inbox')")
        store.require(paused == "paused", f"{key}: {paused}")
    si2 = offers.validated_addition("si2c5i2i", "prueba-lanzamiento", "/att1/prueba/lanzamiento")
    view = offers.approver("approver_get_instance_offer_v1", si2)
    published = offers.approver("approver_publish_instance_offer_v1", si2, view["fingerprint"],
                                publish_plan(offers.att1_config(), view))
    store.require(published.get("ok") is True and published.get("status") == "publicada", published)

    docker, terminal = ShimDocker(), ShimTerminal()
    ops = script.Ops(script.Config.from_env(ENV, needs_bridge=False), docker=docker, terminal=terminal)
    # Lo que lee el script: la sumada, su lugar en la fila del binding (cuarta adicional) y su landing.
    landing = {"offer_code": "si2c5i2i", "site": "metodoraizana", "landing_id": "prueba-lanzamiento",
               "page_host": "www.metodoraizana.com", "page_path": "/att1/prueba/lanzamiento"}
    read_before = ops.read_current(TENANT).get("sumadas")
    store.require(read_before == [{"funnel_ref": "att1", "codigo": "si2c5i2i", "posicion": 4, "landing": landing}],
                  f"the added offer: {read_before}")
    base_att1 = ["--tenant", TENANT, "--inbox-nuevo", str(ATT1_NEW_INBOX), "--quien", "dan", "--motivo", "otro numero"]
    before = att1_snapshot()

    # 9. sin --manifiesto, o con uno que no la declara: frena, en seco y con --aplicar, sin escribir.
    old = offers.att1_text(offers.ATT1_BEFORE.read_text(encoding="utf-8").replace(
        "\ninbox_id = 11\n", f"\ninbox_id = {ATT1_NEW_INBOX}\n", 1))
    for extra, expected in (((), "hay ofertas sumadas desde la pagina publicadas (att1: si2c5i2i)"),
                            (("--manifiesto", str(old)), "el manifiesto nuevo no declara ofertas sumadas desde la "
                                                          "pagina que estan publicadas (att1: si2c5i2i)")):
        for apply in ((), ("--aplicar",)):
            code, out = run(ops, *base_att1, *extra, *apply)
            store.require(code == 1 and expected in out, f"{extra} {apply}: {code} {out}")
    store.require(att1_snapshot() == before, "a refused publish changed something")

    # 10. declarada con otra landing o en otro lugar de la lista: el bridge daria 503, frena.
    other_landing = att1_manifest(replace=(("/att1/prueba/lanzamiento", "/att1/prueba/choca"),))
    other_place = att1_manifest(si2_elsewhere())
    for manifest, expected in ((other_landing, "att1: si2c5i2i (el manifiesto la declara con otra landing)"),
                               (other_place, "att1: si2c5i2i (el manifiesto la declara en otro lugar de la lista)")):
        for apply in ((), ("--aplicar",)):
            code, out = run(ops, *base_att1, "--manifiesto", str(manifest), *apply)
            store.require(code == 1 and expected in out, f"{manifest} {apply}: {code} {out}")
    store.require(att1_snapshot() == before, "a clashing manifest changed something")

    # 11. declarada en el mismo lugar: publica.
    manifest = att1_manifest()
    code, out = run(ops, *base_att1, "--manifiesto", str(manifest))
    store.require(code == 0 and "binding att1: v1 (retired) -> v2 (active)" in out and "EN SECO" in out, out)
    store.require(att1_snapshot() == before, "the dry run changed something")
    code, out = run(ops, *base_att1, "--manifiesto", str(manifest), "--aplicar")
    store.require(code == 0 and "APLICADO" in out, out)
    bindings = store.query("select string_agg(binding_version || ':' || status || ':' || chatwoot_inbox_id || ':' "
                           "|| inbound_scope_version, ',' order by binding_version) "
                           "from public.commercial_ally_runtime_bindings where funnel_ref = 'att1'")
    store.require(bindings == f"1:retired:11:1,2:active:{ATT1_NEW_INBOX}:2", bindings)
    read = json.loads(store.query("select public.resolve_commercial_ally_runtime_binding_v2('lancemos', 'att1', 2)::text"))
    row = CommercialAllyConfig.from_binding_row(read["binding"])
    store.require(row.additional_offer_codes == ("bmaztyhg", "2uafw5bg", "wmkq4ba9", "si2c5i2i"),
                  f"binding v2: {row.additional_offer_codes}")
    store.require(read.get("sumadas") == [], f"v2 has no added offers of its own: {read.get('sumadas')}")
    config = InstanceManifest.from_toml_file(manifest).to_commercial_ally_config()
    expected, layer = expected_with_additions(config, parse_additions(read["sumadas"]))
    store.require(layer == () and expected == row,
                  "the bridge with the new manifest would not read binding v2: "
                  + ", ".join(f.name for f in dataclasses.fields(row) if getattr(row, f.name) != getattr(expected, f.name)))
    store.require(store.query("select count(*) from public.checkout_offer_catalog where offer_code = 'si2c5i2i' "
                              "and scope_key = 'att1-inbound' and scope_version = 2 and status = 'active'") == "1",
                  "catalog row of si2c5i2i in the inbound scope v2")
    for key in ATT1_SCOPES:
        got = store.query(f"select c.scope_version || ':' || c.runtime_state || ':' || s.chatwoot_inbox_id || ':' || "
                          f"('si2c5i2i' = any(s.additional_offer_codes)) from public.pilot_runtime_controls c "
                          f"join public.pilot_scope_versions s on s.scope_key = c.scope_key and s.version = c.scope_version "
                          f"where c.scope_key = '{key}'")
        store.require(got.split(":", 1)[1] == f"inactive:{ATT1_NEW_INBOX}:true", f"{key}: {got}")

    # 12. la sumada quedo atada a la v1 retirada: la lectura ya no la trae.
    store.require(ops.read_current(TENANT).get("sumadas") == [], "the added offer still counts after the change")
    for sql in docker.scripts:
        body = sql.split("\\.\n", 1)[1]
        for literal in ("'lancemos'", "otro numero", "'dan'"):
            store.require(literal not in body, f"{literal} in the SQL text")


if __name__ == "__main__":
    main()
