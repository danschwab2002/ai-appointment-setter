"""Adding offers to a running instance (scripts/add_instance_offers.py), end to end, on a real PostgreSQL.

The script runs on the VPS with ``docker exec ... psql`` against the database of
the instance. Here ``docker`` is a shim that sends ``exec ... psql`` to the
local ``psql``, answers the ``/ready`` probe with what the test sets, and the
terminal types the code the script shows. The whole migration chain is applied;
nothing else is replaced.

The instance is the shape of Maribel on 2026-10-28: the manifest is
tests/fixtures/instances/maribel/instancia.toml (setter-instancia-maribel,
origin/main 4b07f72), the binding v2 (active, one offer u8ikyx78; v1 retired),
its intent scope and purchase policy, the inbound scope v2 with its catalog row,
and three pilot scopes of the product with their controls: maribel-recuperacion
v4 (armed), maribel-primer-contacto v4 (inactive) and maribel-pago-rechazado v1
(armed). The new manifests are that file with ``[[hotmart.ofertas]]`` blocks
appended, as the instance PR does.

What it proves, in order:

1. an offer that the manifest does not declare, the default offer, and a
   manifest that differs from the base in something else (the price) are
   refused, and nothing changes;
2. dry run with mmliigg5: it shows the plan, predicts the ``/ready`` and writes
   nothing (every table counted before and after);
3. ``--aplicar`` with a wrong code writes nothing;
4. ``--aplicar`` completes the same binding row (still v2, still active), adds
   the intent scope, the catalog row and the offer to the three pilot scopes in
   their versions; no control changes version, state or generation;
5. running it again does nothing;
6. a second manifest with s4y32uzp and o11h7tn3 too adds those two, after
   mmliigg5, in one transaction;
7. ``--verificar`` gives VERIFICADO against the new manifest, NO VERIFICADO
   against a manifest the base does not have, and with ``CONTENEDOR_BRIDGE`` it
   reads the ``/ready`` of the running bridge (200 VERIFICADO, 503 not);
8. every psql call carried its values in the COPY block, never in the SQL text.

Then ATT1 (G1-06 E4, instance-offer-additions-v1 1.2.0): the base has the shape measured
for the kit 4 of 2026-12-03 (binding att1 v1 with gopi6lh7 and three additional offers,
the four pilot scopes att1-ficha v3, att1-pago-rechazado v2, att1-primer-contacto v2 and
att1-recuperacion v7, armed with generations 4, 4, 6 and 20), with the manifest
tests/fixtures/instances/att1-85a2d1f-20261203/instancia.toml. The offer si2c5i2i of the
kit 4, proposed and validated by the AE, is approved through
approver_publish_instance_offer_v1 with the plan the page builds (offer_approval.publish_plan):

9. the approval writes exactly the lines of the dry run of the kit 4 (the same lines the
   script prints in its dry run against the same base), and afterwards the script's
   --verificar against the manifest with si2c5i2i declared (att1-523da17-20261210) says
   VERIFICADO: the page and the PR + script leave the same base;
10. a second approval returns ya_publicada and changes nothing;
11. an approval built on a binding read before si2c5i2i (the base changed in the middle)
    gives add_offer_binding_changed and writes nothing; discard closes it;
12. retire takes the code out of the binding row and leaves the rest inert;
13. only flow_change_approver runs the page functions; nobody of the API runs
    _append_instance_offers; without a session, 28000.

And the scripts with the layer (G1-06 E5, instance-offer-additions-v1 1.3.0), on that same base:

14. with si2c5i2i added from the page, --verificar against the manifest that declares it at the
    end says «absorbida» and VERIFICADO; against one that declares it with another landing,
    «choca» and NO VERIFICADO;
15. the script adding another offer by PR (zzzz9999, a manifest without si2c5i2i) counts the
    added offer as part of the base: the dry run keeps it at the end and predicts /ready 200;
16. retiring and adding the same offer again: a new proposal of si2c5i2i is approved with the
    plan of the page, the binding gets it back at the end, and the intent scope, the catalog row
    and the pilot scopes stay one each (nothing duplicated, no control touched).
"""

from __future__ import annotations

import importlib.util
import io
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
STORE_SPEC = importlib.util.spec_from_file_location(
    "real_postgres_flow_store", ROOT / "tests/sql/followup_engine/real_postgres_flow_store.py")
SCRIPT_SPEC = importlib.util.spec_from_file_location(
    "add_instance_offers", ROOT / "scripts/add_instance_offers.py")
assert STORE_SPEC and STORE_SPEC.loader and SCRIPT_SPEC and SCRIPT_SPEC.loader
store = importlib.util.module_from_spec(STORE_SPEC)
STORE_SPEC.loader.exec_module(store)
script = importlib.util.module_from_spec(SCRIPT_SPEC)
sys.modules[SCRIPT_SPEC.name] = script
SCRIPT_SPEC.loader.exec_module(script)
sys.path.insert(0, str(ROOT / "src"))
from bridge.instance_manifest import InstanceManifest  # noqa: E402
from bridge.offer_approval import publish_plan, retire_plan  # noqa: E402

MANIFEST = (ROOT / "tests/fixtures/instances/maribel/instancia.toml").read_text(encoding="utf-8")
ENV = {"CONTENEDOR_DB": "maribel_db"}
TABLES = ("commercial_ally_runtime_bindings", "hotmart_purchase_intent_scopes", "checkout_offer_catalog",
          "pilot_scope_versions", "pilot_runtime_controls", "pilot_control_events",
          "commercial_ally_hotmart_purchase_policies")
OFFERS = {
    "mmliigg5": ("epma-vsl-org-a", "https://www.elprotocolo.net/epma/evg/vsl/org-a", "organico"),
    "s4y32uzp": ("epma-ret-ads-a1", "https://www.elprotocolo.net/epma/evg/ret/ads-a1", "pauta"),
    "o11h7tn3": ("epma-ret-ads-a2", "https://www.elprotocolo.net/epma/evg/ret/ads-a2", "pauta"),
}


def manifest_with(*codes: str, text: str = MANIFEST) -> Path:
    blocks = [text.replace('\n[chatwoot]\n', '\n' + "".join(
        f'[[hotmart.ofertas]]\ncodigo = "{code}"\nsite = "elprotocolo"\nlanding_id = "{OFFERS[code][0]}"\n'
        f'url = "{OFFERS[code][1]}"\norigen = "{OFFERS[code][2]}"\n\n' for code in codes) + '[chatwoot]\n', 1)]
    handle = tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False, encoding="utf-8")
    handle.write(blocks[0])
    handle.close()
    return Path(handle.name)


class ShimDocker:
    """``docker``, sin docker: psql local, y un /ready con el codigo que pone la prueba."""

    def __init__(self) -> None:
        self.scripts: list[str] = []
        self.ready_code = 200

    def run(self, argv, stdin=""):
        argv = list(argv)
        if argv[:1] == ["ps"]:
            return subprocess.CompletedProcess(argv, 0, argv[2].removeprefix("name=") + "\n", "")
        if argv[:2] == ["exec", "-i"] and argv[3:5] == ["psql", "-X"]:
            cleaned, rest = [store.PSQL], iter(argv[4:])
            for arg in rest:
                if arg in ("-U", "-d"):
                    next(rest)
                    continue
                cleaned.append(arg)
            self.scripts.append(stdin)
            return subprocess.run(cleaned, input=stdin, text=True, capture_output=True, env=store.pg_env(),
                                  check=False)
        if argv[:2] == ["exec", "-i"] and argv[3:5] == ["python", "-"]:
            ready = {"status": "ready", "commercial_ally_binding": "active"} if self.ready_code == 200 else {
                "detail": "commercial_ally_binding_unavailable"}
            return subprocess.CompletedProcess(argv, 0, json.dumps({"code": self.ready_code, "ready": ready}) + "\n", "")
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
    common = ("tenant_ref, funnel_ref, binding_version, status, ally_ref, lead_ally_name, lead_site, lead_landing_id, "
              "lead_page_host, lead_page_path, product_hotlink, product_name, product_price, currency, offer_code, "
              "consent_copy_version, hotmart_product_id, chatwoot_account_id, chatwoot_inbox_id, "
              "inbound_scope_key, inbound_scope_version")
    values = ("'lancemos', 'maribel', {v}, {s}, 'maribel', 'El Protocolo', 'elprotocolo', 'epma-vsl-ads-a', "
              "'www.elprotocolo.net', '/epma/evg/vsl/ads-a', 'F107441770M', 'El Protocolo Biohacking +', 1397, 'MXN', "
              "'u8ikyx78', 'maribel-whatsapp-contact-v1', 8443991, 3, {inbox}, 'maribel-inbound', {inbound}")
    store.query(f"""
      insert into public.commercial_ally_runtime_bindings ({common}) values
        ({values.format(v=1, s=lit('retired'), inbox=12, inbound=1)}),
        ({values.format(v=2, s=lit('active'), inbox=13, inbound=2)});
      insert into public.commercial_ally_hotmart_purchase_policies (tenant_ref, funnel_ref, binding_version, enabled, max_lookback)
      values ('lancemos', 'maribel', 1, true, '7 days'), ('lancemos', 'maribel', 2, true, '7 days');
      insert into public.hotmart_purchase_intent_scopes
        (tenant_ref, funnel_ref, hotmart_product_id, purchase_intent_product_ref, offer_ref, max_lookback, active)
      values ('lancemos', 'maribel', '8443991', 'F107441770M', 'u8ikyx78', '24 hours', true);
      insert into public.inbound_commercial_scope_versions
        (scope_key, version, status, tenant_key, chatwoot_account_id, chatwoot_inbox_id, external_product_id,
         offer_code, approved_by, approved_at, published_at)
      values ('maribel-inbound', 1, 'published', 'lancemos', 3, 12, 'F107441770M', 'u8ikyx78', 'aprovisionar', now(), now()),
             ('maribel-inbound', 2, 'published', 'lancemos', 3, 13, 'F107441770M', 'u8ikyx78', 'inbox-binding:dan', now(), now());
      insert into public.checkout_offer_catalog
        (tenant_ref, funnel_ref, scope_key, scope_version, product_ref, landing_ref, offer_code,
         checkout_base_url, checkout_mode, default_for_inbound, status, version, approved_by, approved_at)
      values ('lancemos', 'maribel', 'maribel-inbound', 2, 'F107441770M', 'epma-vsl-ads-a', 'u8ikyx78',
              'https://pay.hotmart.com/F107441770M', 10, true, 'active', 1, 'inbox-binding:dan', now());
      insert into public.followup_policy_versions
        (policy_key, version, status, purpose, timezone, business_windows, grace_period, expires_after,
         max_automatic_messages, steps, approved_by, approved_at, published_at)
      values ('maribel-recuperacion-un-toque', 1, 'published', 'cart_recovery', 'America/Mexico_City',
              '[{{"days":[1,2,3,4,5,6,7],"start":"09:00","end":"21:00"}}]'::jsonb, '0 seconds', '1 day', 1,
              '[{{"mode":"freeform","step_key":"first_contact"}}]'::jsonb, 'aprovisionar', now(), now());
    """.replace("{{", "{").replace("}}", "}"))
    scopes = (("maribel-recuperacion", 4, "hotmart", "PURCHASE_OUT_OF_SHOPPING_CART", "manual_cohort"),
              ("maribel-primer-contacto", 4, "landing", "PRECHECKOUT_FORM_SUBMITTED", "consented_intent_in_cohort"),
              ("maribel-pago-rechazado", 1, "hotmart", "PURCHASE_CANCELED", "manual_cohort"))
    for key, last, source, event, mode in scopes:
        for version in range(1, last + 1):
            store.query(f"""
              insert into public.pilot_scope_versions
                (scope_key, version, status, tenant_key, chatwoot_account_id, chatwoot_inbox_id, channel,
                 channel_provider, channel_account_ref, source, source_event_type, additional_source_event_types,
                 external_product_id, offer_code, additional_offer_codes, purpose, policy_key, policy_version,
                 timezone, max_cohort_contacts, max_outbound_request_starts_total,
                 max_outbound_request_starts_per_day, audience_mode, approved_by, approved_at, published_at)
              values ({lit(key)}, {version}, 'published', 'lancemos', 3, 13, 'whatsapp', 'waba', 'chatwoot-inbox:13',
                {lit(source)}, {lit(event)}, '{{}}'::text[], '8443991', 'u8ikyx78', '{{}}'::text[], 'cart_recovery',
                'maribel-recuperacion-un-toque', 1, 'America/Mexico_City', 20, 3000, 150, {lit(mode)},
                'aprovisionar', now(), now());""")
        store.query(f"""insert into public.pilot_runtime_controls
            (scope_key, scope_version, runtime_state, generation, changed_by, change_reason)
            values ({lit(key)}, {last}, 'inactive', 0, 'aprovisionar', 'desarmado')""")
    for key, last in (("maribel-recuperacion", 4), ("maribel-pago-rechazado", 1)):
        state = store.query(f"select runtime_state from public.set_lancemos_pilot_runtime_state("
                            f"{lit(key)}, {last}, 0, 'armed', 'test', 'armado como en Maribel')")
        store.require(state == "armed", state)


def run(ops, *argv: str) -> tuple[int, str]:
    ops.out = io.StringIO()
    code = script.main(list(argv), ops=ops)
    return code, ops.out.getvalue()


def snapshot() -> dict[str, str]:
    return {table: store.query(f"select count(*) || ':' || coalesce(md5(string_agg(t::text, '|' order by t::text)), '') "
                               f"from public.{table} t") for table in TABLES}


def controls() -> str:
    return store.query("select string_agg(scope_key || ':' || scope_version || ':' || runtime_state || ':' || generation,"
                       " ',' order by scope_key) from public.pilot_runtime_controls")


def main() -> None:
    store.install_schema()
    seed()
    docker, terminal = ShimDocker(), ShimTerminal()
    ops = script.Ops(script.Config.from_env(ENV), docker=docker, terminal=terminal)
    one = manifest_with("mmliigg5")
    three = manifest_with("mmliigg5", "s4y32uzp", "o11h7tn3")
    base = ["--quien", "dan"]
    before, controls_before = snapshot(), controls()

    # 1. lo que no es sumar una oferta se frena sin escribir.
    code, out = run(ops, "--manifiesto", str(one), "--ofertas", "zzzz9999", *base)
    store.require(code == 1 and "no esta en el manifiesto" in out, out)
    code, out = run(ops, "--manifiesto", str(one), "--ofertas", "u8ikyx78", *base)
    store.require(code == 1 and "oferta por defecto" in out, out)
    other_price = manifest_with("mmliigg5", text=MANIFEST.replace('precio = "1397"', 'precio = "1497"', 1))
    code, out = run(ops, "--manifiesto", str(other_price), "--ofertas", "mmliigg5", *base)
    store.require(code == 1 and "difiere en product_price" in out, out)
    store.require(snapshot() == before, "a refusal changed something")

    # 2. en seco.
    code, out = run(ops, "--manifiesto", str(one), "--ofertas", "mmliigg5", *base)
    store.require(code == 0, out)
    for line in ("binding maribel v2 (la misma fila, sigue active): additional_offer_codes [] -> ['mmliigg5']",
                 "scope de intencion nuevo: oferta mmliigg5, activo, max_lookback 24:00:00",
                 "catalogo: fila nueva de mmliigg5 (landing epma-vsl-org-a) en maribel-inbound v2, no por defecto",
                 "scope del piloto maribel-recuperacion v4 (la misma version): suma ['mmliigg5'] a []; "
                 "control armed, generacion 1, sin tocar",
                 "scope del piloto maribel-primer-contacto v4 (la misma version)",
                 "scope del piloto maribel-pago-rechazado v1 (la misma version)",
                 "Carrito frenado: 0 s.", "EN SECO",
                 "el bridge daria /ready 200 con commercial_ally_binding=active"):
        store.require(line in out, f"dry run without {line!r}:\n{out}")
    store.require(snapshot() == before, "the dry run changed something")

    # 3. un codigo equivocado no escribe.
    terminal.wrong_next = True
    code, out = run(ops, "--manifiesto", str(one), "--ofertas", "mmliigg5", *base, "--aplicar")
    store.require(code == 1 and "el codigo no coincide" in out, out)
    store.require(snapshot() == before, "a wrong code changed something")

    # 4. aplicar.
    code, out = run(ops, "--manifiesto", str(one), "--ofertas", "mmliigg5", *base, "--aplicar")
    store.require(code == 0 and "APLICADO: commit. La transaccion duro" in out, out)
    store.require(store.query("select string_agg(binding_version || ':' || status, ',' order by binding_version) "
                              "from public.commercial_ally_runtime_bindings") == "1:retired,2:active", "bindings")
    store.require(store.query("select array_to_string(additional_offer_codes, ',') || ':' "
                              "|| (additional_offer_landings -> 0 ->> 'page_path') from public.resolve_commercial_ally_runtime_binding"
                              "('lancemos', 'maribel', 2)") == "mmliigg5:/epma/evg/vsl/org-a", "binding row")
    store.require(store.query("select string_agg(scope_key || '/' || version, ',' order by scope_key) "
                              "from public.pilot_scope_versions where additional_offer_codes = '{mmliigg5}'")
                  == "maribel-pago-rechazado/1,maribel-primer-contacto/4,maribel-recuperacion/4", "pilot scopes")
    store.require(controls() == controls_before, f"a control changed: {controls()}")

    # 5. otra vez: nada.
    after = snapshot()
    code, out = run(ops, "--manifiesto", str(one), "--ofertas", "mmliigg5", *base, "--aplicar")
    store.require(code == 0 and "nada que hacer" in out, out)
    store.require(snapshot() == after, "a second run changed something")

    # 6. las otras dos, juntas, despues de mmliigg5.
    code, out = run(ops, "--manifiesto", str(three), "--ofertas", "mmliigg5,s4y32uzp,o11h7tn3", *base, "--aplicar")
    store.require(code == 0 and "['mmliigg5'] -> ['mmliigg5', 's4y32uzp', 'o11h7tn3']" in out, out)
    store.require(store.query("select count(*) from public.pilot_scope_versions "
                              "where additional_offer_codes = '{mmliigg5,s4y32uzp,o11h7tn3}'") == "3", "three offers")
    store.require(store.query("select count(*) from public.checkout_offer_catalog where status = 'active' "
                              "and scope_key = 'maribel-inbound' and scope_version = 2") == "4", "catalog")
    store.require(controls() == controls_before, f"a control changed: {controls()}")

    # 7. verificar.
    code, out = run(ops, "--manifiesto", str(three), "--ofertas", "mmliigg5,s4y32uzp,o11h7tn3", "--verificar")
    store.require(code == 0 and out.rstrip().endswith("VERIFICADO") and "prediccion" in out, out)
    code, out = run(ops, "--manifiesto", str(other_price), "--ofertas", "mmliigg5", "--verificar")
    store.require(code == 1 and "difiere del manifiesto en product_price" in out and "NO VERIFICADO" in out, out)
    with_bridge = script.Ops(script.Config.from_env({**ENV, "CONTENEDOR_BRIDGE": "maribel_appointment-bridge"}),
                             docker=docker, terminal=terminal)
    code, out = run(with_bridge, "--manifiesto", str(three), "--ofertas", "mmliigg5,s4y32uzp,o11h7tn3", "--verificar")
    store.require(code == 0 and "/ready del bridge que corre: 200" in out, out)
    docker.ready_code = 503
    code, out = run(with_bridge, "--manifiesto", str(three), "--ofertas", "mmliigg5", "--verificar")
    store.require(code == 1 and "NO VERIFICADO" in out, out)

    # 8. los valores fueron por COPY, nunca en el texto del SQL.
    for sql in docker.scripts:
        body = sql.split("\\.\n", 1)[1]
        for literal in ("lancemos", "mmliigg5", "'dan'", "epma-vsl-org-a"):
            store.require(literal not in body, f"{literal} in the SQL text")
    for path in (one, three, other_price):
        path.unlink()
    att1(ops, docker)
    print("add_instance_offers_real_postgres=OK")


# ---------------------------------------------------------------------------
# ATT1: aprobar si2c5i2i desde la pagina (G1-06 E4).
# ---------------------------------------------------------------------------

ATT1_BEFORE = ROOT / "tests/fixtures/instances/att1-85a2d1f-20261203/instancia.toml"
ATT1_AFTER = ROOT / "tests/fixtures/instances/att1-523da17-20261210/instancia.toml"
ATT1_TABLES = ("commercial_ally_runtime_bindings", "hotmart_purchase_intent_scopes", "checkout_offer_catalog",
               "pilot_scope_versions", "pilot_runtime_controls", "instance_offer_additions")
ATT1_INSTANCE = {"tenant_ref": "lancemos", "ally_ref": "att1"}
APPROVER = "U095CHRRHBR"
SESSION = "5" * 64
# El seco del kit 4 (arnes/salida-arnes.txt del 2026-12-03, con la oferta de oferta.txt).
KIT4_SECO = (
    "binding att1 v1 (la misma fila, sigue active): additional_offer_codes ['bmaztyhg', '2uafw5bg', 'wmkq4ba9'] "
    "-> ['bmaztyhg', '2uafw5bg', 'wmkq4ba9', 'si2c5i2i']",
    "scope de intencion nuevo: oferta si2c5i2i, activo, max_lookback 24:00:00",
    "catalogo: fila nueva de si2c5i2i (landing prueba-lanzamiento) en att1-inbound v1, no por defecto",
    "scope del piloto att1-ficha v3 (la misma version): suma ['si2c5i2i'] a ['bmaztyhg', '2uafw5bg', 'wmkq4ba9']; "
    "control armed, generacion 4, sin tocar",
    "scope del piloto att1-pago-rechazado v2 (la misma version): suma ['si2c5i2i'] a ['bmaztyhg', '2uafw5bg', "
    "'wmkq4ba9']; control armed, generacion 4, sin tocar",
    "scope del piloto att1-primer-contacto v2 (la misma version): suma ['si2c5i2i'] a ['bmaztyhg', '2uafw5bg', "
    "'wmkq4ba9']; control armed, generacion 6, sin tocar",
    "scope del piloto att1-recuperacion v7 (la misma version): suma ['si2c5i2i'] a ['bmaztyhg', '2uafw5bg', "
    "'wmkq4ba9']; control armed, generacion 20, sin tocar",
)
HUELLA = "a" * 64
VALIDATOR = {"contract": "instance-offer-additions-v1", "rules_version": 1, "product_version": "v1.49.0",
             "git_sha": "c679a97"}


def att1_config():
    return InstanceManifest.from_toml_file(ATT1_BEFORE).to_commercial_ally_config()


def seed_att1() -> None:
    lit = store.literal
    config = att1_config()
    row = {f: getattr(config, f) for f in (x.name for x in script.dataclasses.fields(config)) if f != "overlay"}
    row["additional_offer_codes"] = list(config.additional_offer_codes)
    row["additional_offer_landings"] = script._landings_json(config)
    row["product_price"] = str(config.product_price)
    row["status"] = "active"
    columns = ", ".join(row)
    store.query(f"""
      insert into public.commercial_ally_runtime_bindings ({columns})
      select {columns} from jsonb_populate_record(null::public.commercial_ally_runtime_bindings,
                                                  {lit(json.dumps(row))}::jsonb);
      insert into public.hotmart_purchase_intent_scopes
        (tenant_ref, funnel_ref, hotmart_product_id, purchase_intent_product_ref, offer_ref, max_lookback, active)
      values ('lancemos', 'att1', '5071808', 'D98014973Y', 'gopi6lh7', '24 hours', true);
      insert into public.inbound_commercial_scope_versions
        (scope_key, version, status, tenant_key, chatwoot_account_id, chatwoot_inbox_id, external_product_id,
         offer_code, approved_by, approved_at, published_at)
      values ('att1-inbound', 1, 'published', 'lancemos', 2, 11, 'D98014973Y', 'gopi6lh7', 'aprovisionar', now(), now());
      insert into public.checkout_offer_catalog
        (tenant_ref, funnel_ref, scope_key, scope_version, product_ref, landing_ref, offer_code,
         checkout_base_url, checkout_mode, default_for_inbound, status, version, approved_by, approved_at)
      values ('lancemos', 'att1', 'att1-inbound', 1, 'D98014973Y', 'ads-a', 'gopi6lh7',
              'https://pay.hotmart.com/D98014973Y', 10, true, 'active', 1, 'aprovisionar', now());
    """)
    scopes = (("att1-ficha", 3, "hotmart", "PURCHASE_BILLET_PRINTED", "manual_cohort", 4),
              ("att1-pago-rechazado", 2, "hotmart", "PURCHASE_CANCELED", "manual_cohort", 4),
              ("att1-primer-contacto", 2, "landing", "PRECHECKOUT_FORM_SUBMITTED", "consented_intent_in_cohort", 6),
              ("att1-recuperacion", 7, "hotmart", "PURCHASE_OUT_OF_SHOPPING_CART", "manual_cohort", 20))
    for key, last, source, event, mode, generation in scopes:
        for version in range(1, last + 1):
            store.query(f"""
              insert into public.pilot_scope_versions
                (scope_key, version, status, tenant_key, chatwoot_account_id, chatwoot_inbox_id, channel,
                 channel_provider, channel_account_ref, source, source_event_type, additional_source_event_types,
                 external_product_id, offer_code, additional_offer_codes, purpose, policy_key, policy_version,
                 timezone, max_cohort_contacts, max_outbound_request_starts_total,
                 max_outbound_request_starts_per_day, audience_mode, approved_by, approved_at, published_at)
              values ({lit(key)}, {version}, 'published', 'lancemos', 2, 11, 'whatsapp', 'waba', 'chatwoot-inbox:11',
                {lit(source)}, {lit(event)}, '{{}}'::text[], '5071808', 'gopi6lh7', '{{bmaztyhg,2uafw5bg,wmkq4ba9}}'::text[],
                'cart_recovery', 'maribel-recuperacion-un-toque', 1, 'America/Mexico_City', 20, 3000, 150, {lit(mode)},
                'aprovisionar', now(), now());""")
        store.query(f"""insert into public.pilot_runtime_controls
            (scope_key, scope_version, runtime_state, generation, changed_by, change_reason)
            values ({lit(key)}, {last}, 'inactive', 0, 'aprovisionar', 'desarmado')""")
        for gen in range(generation):  # pausado y armado, alternados, hasta la generacion medida (todas pares)
            state = "paused" if gen % 2 == 0 else "armed"
            got = store.query(f"select runtime_state from public.set_lancemos_pilot_runtime_state("
                              f"{lit(key)}, {last}, {gen}, {lit(state)}, 'test', 'como en ATT1')")
            store.require(got == state, got)
    store.query(f"""insert into public.flow_approval_sessions
        (session_hash, tenant_ref, ally_ref, slack_team_id, slack_user_id, expires_at)
        values ({lit(SESSION)}, 'lancemos', 'att1', 'T0123456789', {lit(APPROVER)}, now() + interval '1 hour')""")


OTRA_PR = ('[[hotmart.ofertas]]\ncodigo = "zzzz8888"\nsite = "metodoraizana"\nlanding_id = "prueba-pr"\n'
           'url = "https://www.metodoraizana.com/att1/prueba/pr"\norigen = "otro"\n\n')


def att1_text(text: str) -> Path:
    handle = tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False, encoding="utf-8")
    handle.write(text)
    handle.close()
    return Path(handle.name)


def att1_offer_counts(code: str) -> str:
    """Scopes de intencion activos, filas activas del catalogo y scopes del piloto que tienen la oferta."""
    lit = store.literal(code)
    return store.query(
        f"select (select count(*) from public.hotmart_purchase_intent_scopes where offer_ref = {lit} and active) || ':' ||"
        f" (select count(*) from public.checkout_offer_catalog where offer_code = {lit} and status = 'active') || ':' ||"
        f" (select string_agg(scope_key || 'v' || version || 'x' || (select count(*) from unnest(additional_offer_codes) c"
        f"   where c = {lit}), ',' order by scope_key, version) from public.pilot_scope_versions"
        f"   where {lit} = any(additional_offer_codes))")


def att1_snapshot() -> dict[str, str]:
    return {table: store.query(f"select count(*) || ':' || coalesce(md5(string_agg(t::text, '|' order by t::text)), '') "
                               f"from public.{table} t") for table in ATT1_TABLES}


def att1_controls() -> str:
    return store.query("select string_agg(scope_key || ':' || scope_version || ':' || runtime_state || ':' || generation,"
                       " ',' order by scope_key) from public.pilot_runtime_controls where scope_key like 'att1-%'")


def validated_addition(code: str, landing_id: str, path: str) -> str:
    """Propuesta y validada por el AE (las RPC de E2), como la deja validate_offer."""
    offer = {"producto": None, "funnel_ref": "att1", "binding_version": 1, "codigo": code, "site": "metodoraizana",
             "landing_id": landing_id, "page_host": "www.metodoraizana.com", "page_path": path, "origen": "otro",
             "hotmart": {"producto_id": 5071808, "nombre": "Oferta de prueba", "precio": "47", "moneda": "USD",
                         "modo_de_pago": "PAY_IN_FULL", "leido_en": "2026-12-10T02:55:00Z", "huella": HUELLA}}
    saved = store.call("save_instance_offer_addition_draft_v1", {**ATT1_INSTANCE, "funnel_ref": "att1"}, None, None,
                       offer, [], "Sumar la oferta de prueba del kit 4", "U0123456789")
    store.require(saved.get("ok") is True, saved)
    done = store.call("record_instance_offer_addition_validation_v1", {**ATT1_INSTANCE, "funnel_ref": "att1"},
                      saved["addition_id"], saved["revision"], VALIDATOR, {"blocks": [], "warnings": []}, HUELLA,
                      "U0123456789")
    store.require(done.get("status") == "validada", done)
    return saved["addition_id"]


def approver(function: str, *params: object) -> dict:
    return store.call(function, {**ATT1_INSTANCE, "funnel_ref": "att1"}, SESSION, *params)


def att1(ops, docker) -> None:
    seed_att1()
    controls_before = att1_controls()
    store.require(controls_before == "att1-ficha:3:armed:4,att1-pago-rechazado:2:armed:4,"
                  "att1-primer-contacto:2:armed:6,att1-recuperacion:7:armed:20", controls_before)

    # 9. El seco del script contra esta base, y la aprobacion: las mismas lineas.
    code, out = run(ops, "--manifiesto", str(ATT1_AFTER), "--ofertas", "si2c5i2i", "--quien", "dan")
    store.require(code == 0, out)
    for line in KIT4_SECO:
        store.require(line in out, f"the dry run of the script without {line!r}:\n{out}")
    before = att1_snapshot()
    si2 = validated_addition("si2c5i2i", "prueba-lanzamiento", "/att1/prueba/lanzamiento")
    view = approver("approver_get_instance_offer_v1", si2)
    store.require(view["status"] == "validada" and view["url"] == "https://www.metodoraizana.com/att1/prueba/lanzamiento",
                  view)
    plan = publish_plan(att1_config(), view)
    published = approver("approver_publish_instance_offer_v1", si2, view["fingerprint"], plan)
    store.require(published.get("ok") is True and published.get("replayed") is False, published)
    shown = io.StringIO()
    script.show_plan(script.Ops(script.Config.from_env(ENV), out=shown), published["written"], applied=True, seconds=0)
    store.require(tuple(line for line in shown.getvalue().splitlines() if line.startswith(("binding ", "scope ", "catalogo")))
                  == KIT4_SECO, shown.getvalue())
    store.require(att1_controls() == controls_before, f"a control changed: {att1_controls()}")
    store.require(store.query("select status || ':' || approved_by_slack from public.instance_offer_additions "
                              f"where id = {store.literal(si2)}") == f"publicada:{APPROVER}", "the row")
    store.require(store.query("select approved_by from public.checkout_offer_catalog where offer_code = 'si2c5i2i'")
                  == f"add-offers:slack:{APPROVER}", "approved_by of the catalog row")
    code, out = run(ops, "--manifiesto", str(ATT1_AFTER), "--ofertas", "si2c5i2i", "--verificar")
    store.require(code == 0 and out.rstrip().endswith("VERIFICADO"), out)
    # 14. La sumada, declarada igual al final por el PR: absorbida. Con otra landing: choca.
    store.require("oferta sumada desde la pagina si2c5i2i: absorbida" in out, out)
    clash = att1_text(ATT1_AFTER.read_text(encoding="utf-8").replace(
        'landing_id = "prueba-lanzamiento"', 'landing_id = "prueba-choca"').replace(
        "/att1/prueba/lanzamiento", "/att1/prueba/choca"))
    code, out = run(ops, "--manifiesto", str(clash), "--ofertas", "si2c5i2i", "--verificar")
    store.require(code == 1 and "si2c5i2i: choca: el manifiesto la declara con otra landing" in out
                  and out.rstrip().endswith("NO VERIFICADO"), out)
    # 15. Otra oferta por PR, con la sumada viva: la base la cuenta, y la sumada queda al final.
    other_pr = att1_text(ATT1_BEFORE.read_text(encoding="utf-8").replace("\n[chatwoot]\n", "\n" + OTRA_PR + "[chatwoot]\n", 1))
    snap = att1_snapshot()
    code, out = run(ops, "--manifiesto", str(other_pr), "--ofertas", "zzzz8888", "--quien", "dan")
    store.require(code == 0 and "binding att1 v1 (la misma fila, sigue active): additional_offer_codes "
                  "['bmaztyhg', '2uafw5bg', 'wmkq4ba9', 'si2c5i2i'] -> "
                  "['bmaztyhg', '2uafw5bg', 'wmkq4ba9', 'zzzz8888', 'si2c5i2i']" in out
                  and "el bridge daria /ready 200 con commercial_ally_binding=active" in out, out)
    store.require(att1_snapshot() == snap, "the dry run with an added offer changed something")

    # 10. Otra vez: ya_publicada, sin tocar nada.
    after = att1_snapshot()
    store.require(after != before, "the approval changed nothing")
    again = approver("approver_publish_instance_offer_v1", si2, view["fingerprint"], plan)
    store.require(again == {"ok": True, "replayed": True, "status": "publicada", "reason_code": "ya_publicada"}, again)
    store.require(att1_snapshot() == after, "a second approval changed something")

    # 11. Un plan armado con el binding de antes de si2c5i2i: la base cambio en el medio.
    other = validated_addition("zzzz9999", "prueba-otra", "/att1/prueba/otra")
    other_view = approver("approver_get_instance_offer_v1", other)
    stale = publish_plan(att1_config(), other_view)
    refused = approver("approver_publish_instance_offer_v1", other, other_view["fingerprint"], stale)
    store.require(refused == {"ok": False, "reason_code": "add_offer_binding_changed"}, refused)
    mid = att1_snapshot()
    store.require({k: v for k, v in mid.items() if k != "instance_offer_additions"}
                  == {k: v for k, v in after.items() if k != "instance_offer_additions"}, "a refusal wrote something")
    store.require(store.query(f"select status from public.instance_offer_additions where id = {store.literal(other)}")
                  == "validada", "the refused row moved")
    store.require(store.query("select count(*) from public.instance_offer_addition_events "
                              "where event_type = 'instance_offer_publish_refused' "
                              "and reason_code = 'add_offer_binding_changed'") == "1", "the refusal event")
    bad = approver("approver_publish_instance_offer_v1", other, other_view["fingerprint"],
                   [{**stale[0], "new_codes": stale[0]["old_codes"]}])
    store.require(bad == {"ok": False, "reason_code": "instance_offer_plan_invalid"}, bad)
    discarded = approver("approver_discard_instance_offer_v1", other, "no va")
    store.require(discarded.get("ok") is True and discarded.get("status") == "descartada", discarded)
    store.require(approver("approver_discard_instance_offer_v1", other, "no va").get("replayed") is True, "discard twice")

    # 12. Retirar: la fila del binding sin el codigo; lo demas, inerte.
    # Lo que el bridge lee despues de aprobar: el manifiesto de antes + la sumada = el manifiesto con si2c5i2i.
    expected = InstanceManifest.from_toml_file(ATT1_AFTER).to_commercial_ally_config()
    retired = approver("approver_retire_instance_offer_v1", si2, "fin de la prueba", retire_plan(expected, view))
    store.require(retired.get("ok") is True and retired.get("status") == "retirada", retired)
    store.require(store.query("select array_to_string(additional_offer_codes, ',') from public.commercial_ally_runtime_bindings"
                              " where funnel_ref = 'att1'") == "bmaztyhg,2uafw5bg,wmkq4ba9", "retired binding")
    store.require(store.query("select count(*) from public.checkout_offer_catalog where offer_code = 'si2c5i2i' "
                              "and status = 'active'") == "1", "the catalog row stays, inert")
    store.require(att1_controls() == controls_before, "retire touched a control")

    # 16. Volver a sumar la misma oferta despues de retirarla: una propuesta nueva, el mismo plan de la pagina.
    counts = att1_offer_counts("si2c5i2i")
    again_id = validated_addition("si2c5i2i", "prueba-lanzamiento", "/att1/prueba/lanzamiento")
    store.require(again_id != si2, "a new proposal")
    again_view = approver("approver_get_instance_offer_v1", again_id)
    readded = approver("approver_publish_instance_offer_v1", again_id, again_view["fingerprint"],
                       publish_plan(att1_config(), again_view))
    store.require(readded.get("ok") is True and readded.get("replayed") is False, readded)
    store.require(store.query("select array_to_string(additional_offer_codes, ',') from public.commercial_ally_runtime_bindings"
                              " where funnel_ref = 'att1'") == "bmaztyhg,2uafw5bg,wmkq4ba9,si2c5i2i", "re-added binding")
    store.require(att1_offer_counts("si2c5i2i") == counts, f"re-adding duplicated something: {att1_offer_counts('si2c5i2i')}")
    store.require(att1_controls() == controls_before, "re-adding touched a control")
    store.require(store.query("select string_agg(status, ',' order by approved_at) from public.instance_offer_additions "
                              "where offer_code = 'si2c5i2i'") == "retirada,publicada", "the two rows")
    code, out = run(ops, "--manifiesto", str(ATT1_AFTER), "--ofertas", "si2c5i2i", "--verificar")
    store.require(code == 0 and "si2c5i2i: absorbida" in out and out.rstrip().endswith("VERIFICADO"), out)

    # 13. Permisos y sesion.
    if store.query("select to_regrole('flow_change_approver') is not null") == "t":
        for fn in ("approver_get_instance_offer_v1(jsonb,text,uuid)",
                   "approver_publish_instance_offer_v1(jsonb,text,uuid,text,jsonb)",
                   "approver_discard_instance_offer_v1(jsonb,text,uuid,text)",
                   "approver_retire_instance_offer_v1(jsonb,text,uuid,text,jsonb)"):
            store.require(store.query(f"select has_function_privilege('flow_change_approver', 'public.{fn}', 'execute')")
                          == "t", fn)
    for role in ("anon", "authenticated", "service_role"):
        for fn in ("_append_instance_offers(jsonb,text)", "approver_publish_instance_offer_v1(jsonb,text,uuid,text,jsonb)"):
            store.require(store.query(f"select has_function_privilege('{role}', 'public.{fn}', 'execute')") == "f",
                          f"{role} {fn}")
    no_session = store.query(f"select public.approver_get_instance_offer_v1('{{\"tenant_ref\":\"lancemos\","
                             f"\"ally_ref\":\"att1\"}}'::jsonb, {store.literal('6' * 64)}, {store.literal(si2)})",
                             expect_failure=True)
    store.require("flow_approval_session_invalid" in no_session, no_session)


if __name__ == "__main__":
    main()
