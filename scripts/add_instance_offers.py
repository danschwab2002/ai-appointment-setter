#!/usr/bin/env python3
"""Suma una o varias ofertas a una instancia que ya corre, sin version nueva de nada.

El caso que lo motiva: Maribel, 2026-10-28. La landing organica
``/epma/evg/vsl/org-a`` usa la oferta ``mmliigg5`` del mismo producto, que la
instancia no tiene: el formulario da ``422 ghl_landing_unknown`` y un carrito de
esa landing moriria en ``pilot_offer_mismatch``. Una oferta no esta en un solo
lugar. Este comando la suma, en una transaccion, a todo lo que la nombra:

* el binding activo de su producto (``commercial_ally_runtime_bindings``):
  ``additional_offer_codes`` y ``additional_offer_landings`` quedan iguales a los
  que arma el bridge con el manifiesto nuevo. **Se completa la fila, no se
  publica un ``binding_version`` nuevo**: la base admite un solo binding activo
  por producto, los eventos de Hotmart ya admitidos guardan su version en la
  procedencia y las RPC de planificacion exigen que siga activa; retirar la
  version dejaria sin planificar lo que ya entro (docs/instalar.md, «Por que se
  completa la fila»). La politica de compra y las de descuento van por version
  del binding, asi que tampoco se tocan;
* un scope de intencion de compra activo por oferta
  (``hotmart_purchase_intent_scopes``), con el ``max_lookback`` de la oferta por
  defecto;
* una fila activa del catalogo de ofertas del scope entrante del binding
  (``checkout_offer_catalog``, que solo admite filas nuevas), copiada de la fila
  por defecto con la landing de la oferta, sin marcarla por defecto;
* cada scope del piloto del producto al que apunta un control no cerrado (el
  carrito, el primer contacto, el pago rechazado...): la oferta se agrega al
  final de su ``additional_offer_codes``, **en la misma version**. Es la unica
  edicion que la base admite sobre un scope publicado (migracion
  ``20261028000300``), y la pide la transaccion para cada fila. Una version
  nueva perderia casos: el arranque de cada envio se autoriza con la version
  con la que se planifico el caso, y un control que apunta a otra lo rechaza
  (``pilot_scope_version_mismatch``). Por eso **ningun control se pausa, se
  activa ni se arma**: el carrito no se frena, y la generacion de cada control
  queda igual.

Lo que se suma sale del manifiesto nuevo (``instancia.toml`` con las ofertas ya
agregadas, el del PR mergeado), leido con el mismo codigo que el bridge
(``bridge.instance_manifest``). El comando exige que la base sea exactamente ese
manifiesto **sin** las ofertas pedidas (o ya con ellas: entonces no hace nada).
Cualquier otra diferencia (otro precio, otro inbox, una oferta sacada o
reordenada) frena sin escribir: no es una oferta nueva y este comando no la
resuelve.

Uso, en el VPS como root, desde el arbol del producto de la version que corre::

    python3 scripts/add_instance_offers.py --manifiesto <instancia.toml nuevo> --ofertas <a,b> --quien <q>
    python3 scripts/add_instance_offers.py ... --aplicar
    python3 scripts/add_instance_offers.py --manifiesto <instancia.toml nuevo> --ofertas <a,b> --verificar

* Sin ``--aplicar`` (en seco): corre la transaccion entera, verifica y hace
  ``rollback``. Dice exactamente que fila crea o cambia, y si con el manifiesto
  nuevo el bridge daria ``commercial_ally_binding: active``.
* ``--aplicar``: lo mismo con ``commit``, despues de un codigo que se lee de la
  terminal (lo corre una persona). Mide cuanto duro la transaccion.
* ``--verificar``: solo lectura. Que cada binding del manifiesto nuevo resuelva
  igual campo por campo (la comparacion del ``/ready`` del bridge, con el mismo
  codigo), y que cada oferta este en su scope de intencion, en el catalogo y en
  cada scope del piloto del producto. Con ``CONTENEDOR_BRIDGE``, mira ademas el
  ``/ready`` del bridge que corre (despues del redeploy).

**No toca el manifiesto ni las variables, ni reinicia nada.** El bridge lee el
manifiesto al arrancar: entre ``--aplicar`` y el redeploy, el bridge viejo sigue
atendiendo todo lo de antes (la base no cambio nada de lo que el ya usa), pero su
``/ready`` da 503 ``commercial_ally_binding_unavailable`` porque la fila ya tiene
la oferta y su manifiesto no. Al reves es peor: un bridge que arranca con el
manifiesto nuevo antes del ``--aplicar`` no resuelve su binding, y con
``SLACK_CONNECTOR_PROJECTION_ENABLED=true`` no arranca. Por eso, entre el merge
del manifiesto y este comando, nadie sincroniza el repo de la instancia ni
reinicia el bridge; y despues del ``--aplicar``, el redeploy va enseguida.

**Las ofertas sumadas desde la pagina** (instance-offer-additions-v1 1.3.0, G1-06 E5). Si la
base tiene la tabla de las sumadas (migracion ``20261210100000``), el comando lee con la misma
lectura del bridge (``resolve_commercial_ally_runtime_binding_v2``) las sumadas publicadas de cada
binding y las cuenta como parte de la base: lo esperado antes es el manifiesto nuevo sin las
ofertas pedidas **mas las sumadas que el manifiesto no declara, al final y en el orden en que se
publicaron**; las listas nuevas las conservan al final. Una sumada que el manifiesto nuevo declara
queda **absorbida** si la declara con la misma landing y en el mismo lugar de la lista; si no,
**choca** y el comando frena (el bridge daria 503). ``--verificar`` dice de cada sumada si es
de la pagina, absorbida o choca. Sin la tabla, todo es como antes.

Variables (como ``publish_inbox_binding_version.py``):

* ``CONTENEDOR_DB``: filtro de ``docker ps --filter name=`` de la base de la
  instancia; tiene que dar exactamente un contenedor. ``USUARIO_DB`` y
  ``BASE_DB`` (``postgres``): el duenio de las tablas.
* ``CONTENEDOR_BRIDGE`` (opcional, solo ``--verificar``) y ``PUERTO_BRIDGE``
  (``8000``).

El SQL va por la entrada estandar de ``psql -X``; los valores, en una tabla
temporal cargada con ``COPY ... FROM STDIN``, nunca pegados en el texto. No lee
ni imprime telefonos, tokens ni secretos.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import secrets
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

# El codigo del manifiesto y del binding es el del bridge, del mismo arbol del
# producto: la prediccion del /ready no puede separarse de lo que hace el bridge.
_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from bridge.commercial_ally import CommercialAllyConfig, OfferLanding  # noqa: E402
from bridge.instance_manifest import InstanceManifest, ManifestError  # noqa: E402
from bridge.offer_overlay import expected_with_additions, parse_additions  # noqa: E402

EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_USAGE = 2

_PG_ERROR = re.compile(r"ERROR:\s+([a-z][a-z0-9_]{1,79})\b")
_NAME = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_OFFER = re.compile(r"^[A-Za-z0-9]{4,32}$")

# Lo que dice cada freno de la base, en castellano.
REASONS = {
    "add_offer_binding_changed": "el binding de la base cambio entre la lectura y la escritura: correr otra vez",
    "add_offer_default_intent_scope_missing":
        "la oferta por defecto no tiene scope de intencion activo: no hay de donde copiar el max_lookback",
    "add_offer_intent_scope_taken":
        "la oferta ya tiene un scope de intencion activo de otro tenant, funnel o hotlink",
    "add_offer_catalog_default_missing":
        "el scope entrante del binding no tiene una fila por defecto activa en el catalogo",
    "add_offer_pilot_scope_changed": "un scope del piloto cambio entre la lectura y la escritura: correr otra vez",
    "add_offer_verification_failed": "la verificacion del final no cerro: no quedo nada",
    "add_offer_function_missing":
        "la base no tiene public._append_instance_offers: falta la migracion 20261210200000",
    "published_pilot_scope_is_immutable":
        "la base no deja sumar la oferta al scope del piloto: falta la migracion 20261028000300",
}


class Refused(Exception):
    """El comando no sigue: el motivo se imprime y sale con ``code``."""

    def __init__(self, message: str, code: int = EXIT_REFUSED) -> None:
        super().__init__(message)
        self.code = code


class Docker:
    """``docker`` con los argumentos como lista, sin un shell en el medio."""

    def run(self, argv: Sequence[str], stdin: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(["docker", *argv], input=stdin, text=True, capture_output=True, check=False)


class Terminal:
    """La terminal de quien corre el comando. Sin ``/dev/tty``, no hay confirmacion."""

    def ask(self, prompt: str) -> str:
        try:
            with open("/dev/tty", "w", encoding="utf-8") as out, open("/dev/tty", encoding="utf-8") as tty:
                out.write(prompt)
                out.flush()
                return tty.readline().strip()
        except OSError as error:
            raise Refused("sin terminal no se confirma: --aplicar lo corre una persona") from error


@dataclass
class Config:
    db_filter: str
    db_user: str
    db_name: str
    bridge_filter: str
    bridge_port: int

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Config:
        db_filter = env.get("CONTENEDOR_DB", "").strip()
        if not db_filter:
            raise Refused("falta la variable CONTENEDOR_DB", EXIT_USAGE)
        port = env.get("PUERTO_BRIDGE", "8000").strip() or "8000"
        if not port.isdigit():
            raise Refused("PUERTO_BRIDGE tiene que ser un numero", EXIT_USAGE)
        return cls(
            db_filter=db_filter,
            db_user=env.get("USUARIO_DB", "postgres").strip() or "postgres",
            db_name=env.get("BASE_DB", "postgres").strip() or "postgres",
            bridge_filter=env.get("CONTENEDOR_BRIDGE", "").strip(),
            bridge_port=int(port),
        )


def _copy_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")


def _args_block(args: Mapping[str, object]) -> str:
    lines = ["create temp table _args (k text primary key, v text);", "copy pg_temp._args (k, v) from stdin;"]
    for key, value in args.items():
        if not re.fullmatch(r"[a-z_]{1,32}", key):
            raise ValueError("arg_key_invalid")
        lines.append(f"{key}\t{chr(92) + 'N' if value is None else _copy_escape(str(value))}")
    lines.append("\\.")
    return "\n".join(lines) + "\n"


def _arg(key: str) -> str:
    return f"(select v from pg_temp._args where k = '{key}')"


# ---------------------------------------------------------------------------
# El SQL. La lectura va en una transaccion de solo lectura; lo que cambia, en
# SQL_APPLY, en una transaccion que Python cierra con commit (--aplicar) o
# rollback (en seco). El pedido llega como un JSON en _args.plan.
# ---------------------------------------------------------------------------

# Lo que la base tiene de cada binding pedido (la fila que lee el bridge), y de
# cada oferta: su scope de intencion, su fila del catalogo y los scopes del
# piloto del producto con su control.
SQL_READ = f"""select jsonb_build_object(
    'bindings', coalesce((select jsonb_agg(jsonb_build_object(
        'tenant_ref', p ->> 'tenant_ref', 'funnel_ref', p ->> 'funnel_ref',
        'binding_version', (p ->> 'binding_version')::integer,
        'row', (select to_jsonb(r) from public.resolve_commercial_ally_runtime_binding(
                    p ->> 'tenant_ref', p ->> 'funnel_ref', (p ->> 'binding_version')::integer) r limit 1),
        'status', (select b.status from public.commercial_ally_runtime_bindings b
                    where b.tenant_ref = p ->> 'tenant_ref' and b.funnel_ref = p ->> 'funnel_ref'
                      and b.binding_version = (p ->> 'binding_version')::integer),
        'sumadas', @SUMADAS@,
        'offers', coalesce((select jsonb_agg(jsonb_build_object(
            'offer_code', o ->> 'offer_code',
            'intent_scopes', coalesce((select jsonb_agg(jsonb_build_object(
                    'tenant_ref', s.tenant_ref, 'funnel_ref', s.funnel_ref,
                    'purchase_intent_product_ref', s.purchase_intent_product_ref,
                    'max_lookback', s.max_lookback::text))
                from public.hotmart_purchase_intent_scopes s
                join public.commercial_ally_runtime_bindings b
                  on b.tenant_ref = p ->> 'tenant_ref' and b.funnel_ref = p ->> 'funnel_ref'
                 and b.binding_version = (p ->> 'binding_version')::integer
               where s.active and s.hotmart_product_id = b.hotmart_product_id::text
                 and s.offer_ref = o ->> 'offer_code'), '[]'::jsonb),
            'catalog', coalesce((select jsonb_agg(jsonb_build_object(
                    'landing_ref', k.landing_ref, 'default_for_inbound', k.default_for_inbound))
                from public.checkout_offer_catalog k
                join public.commercial_ally_runtime_bindings b
                  on b.tenant_ref = p ->> 'tenant_ref' and b.funnel_ref = p ->> 'funnel_ref'
                 and b.binding_version = (p ->> 'binding_version')::integer
               where k.tenant_ref = b.tenant_ref and k.scope_key = b.inbound_scope_key
                 and k.scope_version = b.inbound_scope_version and k.product_ref = b.product_hotlink
                 and k.offer_code = o ->> 'offer_code' and k.status = 'active'), '[]'::jsonb)))
          from jsonb_array_elements(p -> 'offers') o), '[]'::jsonb),
        'pilot_scopes', coalesce((select jsonb_agg(jsonb_build_object(
                'scope_key', s.scope_key, 'version', s.version, 'source', s.source,
                'offer_code', s.offer_code, 'additional_offer_codes', to_jsonb(s.additional_offer_codes),
                'runtime_state', c.runtime_state, 'generation', c.generation) order by s.scope_key)
            from public.pilot_runtime_controls c
            join public.pilot_scope_versions s on s.scope_key = c.scope_key and s.version = c.scope_version
            join public.commercial_ally_runtime_bindings b
              on b.tenant_ref = p ->> 'tenant_ref' and b.funnel_ref = p ->> 'funnel_ref'
             and b.binding_version = (p ->> 'binding_version')::integer
           where s.status = 'published' and c.runtime_state <> 'closed'
             and s.tenant_key = b.tenant_ref and s.external_product_id = b.hotmart_product_id::text),
          '[]'::jsonb)))
      from jsonb_array_elements({_arg('plan')}::jsonb) p), '[]'::jsonb))::text;"""

# Las sumadas publicadas de cada binding, con la lectura del bridge (la v2). Una base sin la
# migracion 20261210100000 no tiene la funcion: psql elige la lectura sin sumadas con \if, porque
# nombrar una funcion que no existe falla al analizar la consulta aunque no se llame.
_V2 = "public.resolve_commercial_ally_runtime_binding_v2(text,text,integer)"
SQL_READ_ADDITIONS = (
    f"select to_regprocedure('{_V2}') is not null as offer_additions \\gset\n"
    "\\if :offer_additions\n"
    + SQL_READ.replace("@SUMADAS@", "coalesce(public.resolve_commercial_ally_runtime_binding_v2(\n"
                       "            p ->> 'tenant_ref', p ->> 'funnel_ref', (p ->> 'binding_version')::integer)\n"
                       "            -> 'sumadas', '[]'::jsonb)")
    + "\n\\else\n"
    + SQL_READ.replace("@SUMADAS@", "'[]'::jsonb")
    + "\n\\endif\n"
)

# El cuerpo que escribe vive en la base, una sola copia: public._append_instance_offers
# (migracion 20261210200000, instance-offer-additions-v1 1.2.0), la misma funcion que corre la
# pagina de aprobacion de una oferta sumada por el Automation Expert. Sin esa migracion, frena
# sin escribir.
SQL_APPLY = f"""begin;
set local lock_timeout = '5s';
set local statement_timeout = '30s';
do $falta$
begin
    if to_regprocedure('public._append_instance_offers(jsonb,text)') is null then
        raise exception using errcode = '55000', message = 'add_offer_function_missing';
    end if;
end
$falta$;
select public._append_instance_offers({_arg('plan')}::jsonb, {_arg('actor')})::text as plan;
"""


@dataclass
class Ops:
    config: Config
    docker: Docker = field(default_factory=Docker)
    terminal: Terminal = field(default_factory=Terminal)
    out: TextIO = sys.stdout
    code: Callable[[], str] = lambda: secrets.token_hex(3)
    clock: Callable[[], float] = time.monotonic
    _containers: dict[str, str] = field(default_factory=dict)

    def say(self, line: str = "") -> None:
        self.out.write(line + "\n")

    def container(self, name_filter: str) -> str:
        if name_filter in self._containers:
            return self._containers[name_filter]
        listed = self.docker.run(["ps", "--filter", f"name={name_filter}", "--format", "{{.Names}}"])
        names = [line.strip() for line in listed.stdout.splitlines() if line.strip()]
        if listed.returncode or len(names) != 1:
            raise Refused(f"el filtro {name_filter!r} tiene que dar exactamente un contenedor (dio {len(names)})")
        self._containers[name_filter] = names[0]
        return names[0]

    def _psql(self, script: str) -> Any:
        result = self.docker.run(
            ["exec", "-i", self.container(self.config.db_filter), "psql", "-X", "-q", "-A", "-t",
             "-v", "ON_ERROR_STOP=1", "-U", self.config.db_user, "-d", self.config.db_name],
            stdin=script,
        )
        if result.returncode:
            found = _PG_ERROR.search(result.stderr or "")
            code = found.group(1) if found else "error de psql"
            raise Refused(f"la base rechazo el pedido: {code}" + (f" ({REASONS[code]})" if code in REASONS else ""))
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        if len(lines) != 1:
            raise Refused("la base devolvio una respuesta inesperada")
        return json.loads(lines[0])

    def read(self, plan: list[dict[str, Any]]) -> dict[str, Any]:
        script = (_args_block({"plan": json.dumps(plan)}) + "begin transaction read only;\n" + SQL_READ_ADDITIONS
                  + "commit;\n")
        return self._psql(script)

    def apply(self, plan: list[dict[str, Any]], actor: str, *, commit: bool) -> tuple[dict[str, Any], float]:
        script = _args_block({"plan": json.dumps(plan), "actor": actor})
        script += SQL_APPLY + ("commit;\n" if commit else "rollback;\n")
        started = self.clock()
        result = self._psql(script)
        return result, self.clock() - started

    def ready(self) -> tuple[int, dict[str, Any]]:
        """El ``/ready`` del bridge desde adentro de su contenedor: el codigo y las claves que importan."""
        probe = (
            "import json, urllib.request, urllib.error\n"
            f"url = 'http://127.0.0.1:{self.config.bridge_port}/ready'\n"
            "try:\n"
            "    r = urllib.request.urlopen(url, timeout=15); code, body = r.status, r.read()\n"
            "except urllib.error.HTTPError as e:\n"
            "    code, body = e.code, e.read()\n"
            "try:\n"
            "    data = json.loads(body)\n"
            "except ValueError:\n"
            "    data = {}\n"
            "keep = ('status', 'detail', 'commercial_ally_binding', 'commercial_ally_bindings',\n"
            "        'instance_ally', 'instance_product_version')\n"
            "print(json.dumps({'code': code, 'ready': {k: data.get(k) for k in keep if k in data}}))\n"
        )
        result = self.docker.run(["exec", "-i", self.container(self.config.bridge_filter), "python", "-"],
                                 stdin=probe)
        try:
            out = json.loads(result.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError) as error:
            raise Refused("no se pudo leer el /ready del bridge") from error
        return int(out.get("code", 0)), dict(out.get("ready") or {})


# ---------------------------------------------------------------------------
# El pedido: del manifiesto nuevo y de lo que tiene la base.
# ---------------------------------------------------------------------------

def _landings_json(config: CommercialAllyConfig) -> list[dict[str, str]]:
    return [dataclasses.asdict(landing) for landing in config.additional_offer_landings]


def _without(config: CommercialAllyConfig, codes: Sequence[str]) -> CommercialAllyConfig:
    """El binding del manifiesto sin esas ofertas: lo que la base tiene que tener antes."""
    return dataclasses.replace(
        config,
        additional_offer_codes=tuple(c for c in config.additional_offer_codes if c not in codes),
        additional_offer_landings=tuple(
            landing for landing in config.additional_offer_landings if landing.offer_code not in codes),
    )


def _differences(a: CommercialAllyConfig, b: CommercialAllyConfig) -> list[str]:
    return [item.name for item in dataclasses.fields(a) if getattr(a, item.name) != getattr(b, item.name)]


def load_targets(manifest_path: Path, offers: Sequence[str]) -> list[tuple[CommercialAllyConfig, list[str]]]:
    """Cada binding del manifiesto que declara alguna de las ofertas, con las suyas."""
    try:
        manifest = InstanceManifest.from_toml_file(manifest_path)
    except ManifestError as error:
        raise Refused(f"el manifiesto no valida: {error}") from error
    configs = manifest.to_commercial_ally_configs()
    targets: list[tuple[CommercialAllyConfig, list[str]]] = []
    for config in configs:
        mine = [code for code in config.additional_offer_codes if code in offers]
        if mine:
            targets.append((config, mine))
    for code in offers:
        if any(code == config.offer_code for config in configs):
            raise Refused(f"{code} es la oferta por defecto de un binding: este comando solo suma ofertas adicionales")
        if not any(code in mine for _, mine in targets):
            raise Refused(f"la oferta {code} no esta en el manifiesto ({manifest_path}): se agrega ahi primero")
    return targets


def build_plan(targets: Sequence[tuple[CommercialAllyConfig, list[str]]]) -> list[dict[str, Any]]:
    plan = []
    for config, mine in targets:
        landing = {item.offer_code: item for item in config.additional_offer_landings}
        plan.append({
            "tenant_ref": config.tenant_ref, "funnel_ref": config.funnel_ref,
            "binding_version": config.binding_version,
            "new_codes": list(config.additional_offer_codes), "new_landings": _landings_json(config),
            "offers": [{"offer_code": code, "landing_id": landing[code].landing_id} for code in mine],
        })
    return plan


def additions_of(current: Mapping[str, Any]) -> dict[str, tuple[OfferLanding, ...]]:
    """Las sumadas publicadas de cada binding leido, por ``funnel_ref`` (vacio sin la tabla)."""
    out: dict[str, tuple[OfferLanding, ...]] = {}
    for b in current.get("bindings") or []:
        try:
            out[str(b.get("funnel_ref"))] = parse_additions(b.get("sumadas") or [])
        except ValueError as error:
            raise Refused(f"las ofertas sumadas del binding {b.get('funnel_ref')} no se leen como las lee "
                          "el bridge") from error
    return out


def _expected(config: CommercialAllyConfig, additions: Sequence[OfferLanding]) -> CommercialAllyConfig:
    try:
        return expected_with_additions(config, additions)[0]
    except ValueError as error:
        raise Refused(f"el binding {config.funnel_ref} no puede llevar ofertas sumadas: {error}") from error


def additions_report(config: CommercialAllyConfig, row: CommercialAllyConfig | None,
                     additions: Sequence[OfferLanding]) -> list[tuple[str, str]]:
    """De cada sumada publicada: ``(codigo, "de la pagina" | "absorbida" | "choca: <por que>")``.

    Absorbida: el manifiesto la declara con la misma landing y en el mismo lugar de la lista que
    tiene en la base. Choca: el manifiesto la declara de otra forma (el bridge daria 503).
    """
    declared = {landing.offer_code: landing for landing in config.additional_offer_landings}
    out = []
    for landing in additions:
        code = landing.offer_code
        if code == config.offer_code:
            out.append((code, "choca: el manifiesto la tiene como oferta por defecto"))
        elif code not in config.additional_offer_codes:
            out.append((code, "de la pagina"))
        elif code in declared and declared[code] != landing:
            out.append((code, "choca: el manifiesto la declara con otra landing"))
        elif row is not None and (code not in row.additional_offer_codes or config.additional_offer_codes.index(code)
                                  != row.additional_offer_codes.index(code)):
            out.append((code, "choca: el manifiesto la declara en otro lugar de la lista"))
        else:
            out.append((code, "absorbida"))
    return out


def check_current(targets: Sequence[tuple[CommercialAllyConfig, list[str]]], current: Mapping[str, Any],
                  plan: list[dict[str, Any]]) -> dict[str, tuple[OfferLanding, ...]]:
    """Frena si la base no es el manifiesto nuevo sin (algunas de) las ofertas pedidas.

    La base cuenta las ofertas sumadas desde la pagina (publicadas) que el manifiesto no declara,
    al final. Completa en ``plan`` las listas de antes, que el SQL exige en su ``where``, y las
    nuevas con esas sumadas al final. Devuelve las sumadas de cada binding.
    """
    by_funnel = {b["funnel_ref"]: b for b in current.get("bindings") or []}
    additions = additions_of(current)
    for (config, mine), item in zip(targets, plan, strict=True):
        found = by_funnel.get(config.funnel_ref) or {}
        if found.get("row") is None:
            raise Refused(f"el binding {config.funnel_ref} v{config.binding_version} no esta activo en la base "
                          f"(estado: {found.get('status')})")
        try:
            row = CommercialAllyConfig.from_binding_row(found["row"])
        except ValueError as error:
            raise Refused(f"la fila del binding {config.funnel_ref} no se lee como la lee el bridge") from error
        missing = [code for code in mine if code not in row.additional_offer_codes]
        added = additions.get(config.funnel_ref, ())
        clashes = [f"{code} ({state})" for code, state in additions_report(config, row, added)
                   if state.startswith("choca")]
        if clashes:
            raise Refused(f"el manifiesto nuevo choca con ofertas sumadas desde la pagina: {', '.join(clashes)}. "
                          "Una sumada se declara en el manifiesto al final, en el mismo orden y con la misma landing")
        before = _expected(_without(config, missing), added)
        if row != before:
            raise Refused(f"el binding {config.funnel_ref} de la base no es el manifiesto nuevo sin "
                          f"{', '.join(missing) or 'las ofertas'}"
                          + (" (mas las ofertas sumadas desde la pagina)" if added else "")
                          + f": difiere en {', '.join(_differences(row, before))}. "
                          "Este comando solo suma ofertas al final; lo otro es otra cosa")
        after = _expected(config, added)
        item["new_codes"] = list(after.additional_offer_codes)
        item["new_landings"] = _landings_json(after)
        item["old_codes"] = list(row.additional_offer_codes)
        item["old_landings"] = _landings_json(row)
    return additions


def predicted_ready(targets: Sequence[tuple[CommercialAllyConfig, list[str]]],
                    resolved: Sequence[Mapping[str, Any]],
                    additions: Mapping[str, Sequence[OfferLanding]] | None = None) -> list[str]:
    """Lo que el bridge con el manifiesto nuevo veria en su ``/ready``: la lista de fallas.

    Con ofertas sumadas, lo esperado es el del bridge con la capa: el manifiesto mas las sumadas
    que no declara, al final.
    """
    rows = {item.get("funnel_ref"): item.get("row") for item in resolved}
    failures = []
    for manifest_config, _ in targets:
        try:
            config = expected_with_additions(manifest_config, (additions or {}).get(manifest_config.funnel_ref, ()))[0]
        except ValueError as error:
            failures.append(f"el binding {manifest_config.funnel_ref} no puede llevar ofertas sumadas: {error}")
            continue
        row = rows.get(config.funnel_ref)
        if row is None:
            failures.append(f"el binding {config.funnel_ref} v{config.binding_version} no resuelve")
            continue
        try:
            got = CommercialAllyConfig.from_binding_row(row)
        except ValueError:
            failures.append(f"la fila del binding {config.funnel_ref} no se lee como la lee el bridge")
            continue
        if row.get("status") != "active":
            failures.append(f"el binding {config.funnel_ref} no esta active")
        elif got != config:
            failures.append(f"el binding {config.funnel_ref} difiere del manifiesto en "
                            f"{', '.join(_differences(got, config))}")
    return failures


# ---------------------------------------------------------------------------
# Los comandos.
# ---------------------------------------------------------------------------

def show_plan(ops: Ops, result: Mapping[str, Any], *, applied: bool, seconds: float) -> None:
    say = ops.say
    for b in result.get("bindings") or []:
        say(f"binding {b['funnel_ref']} v{b['binding_version']} (la misma fila, sigue active): "
            f"additional_offer_codes {b['from_codes']} -> {b['to_codes']}")
    for s in result.get("intent_scopes") or []:
        say(f"scope de intencion nuevo: oferta {s['offer_code']}, activo, max_lookback {s['max_lookback']}")
    for k in result.get("catalog_rows") or []:
        say(f"catalogo: fila nueva de {k['offer_code']} (landing {k['landing_ref']}) en "
            f"{k['scope_key']} v{k['scope_version']}, no por defecto")
    for s in result.get("pilot_scopes") or []:
        say(f"scope del piloto {s['scope_key']} v{s['version']} (la misma version): suma {s['added']} "
            f"a {s['from_codes']}; control {s['runtime_state']}, generacion {s['generation']}, sin tocar")
    for s in result.get("pilot_scopes_already") or []:
        say(f"scope del piloto {s['scope_key']} v{s['version']}: ya tenia las ofertas")
    if not any(result.get(k) for k in ("bindings", "intent_scopes", "catalog_rows", "pilot_scopes")):
        say("nada que hacer: la base ya tiene todas las ofertas pedidas")
    say("controles del piloto: ninguno se pausa, se activa ni se arma. Carrito frenado: 0 s.")
    say("")
    if applied:
        say(f"APLICADO: commit. La transaccion duro {seconds:.2f} s.")
        say("ahora: sincronizar el repo de la instancia (el manifiesto nuevo) y el redeploy del bridge, enseguida. "
            "Hasta el redeploy, el /ready del bridge viejo da 503 commercial_ally_binding_unavailable.")
    else:
        say(f"EN SECO: todo corrio y verifico, y se hizo rollback. No quedo nada. (La transaccion duro {seconds:.2f} s.)")


def cmd_publish(ops: Ops, args: argparse.Namespace, targets: list[tuple[CommercialAllyConfig, list[str]]]) -> int:
    plan = build_plan(targets)
    additions = check_current(targets, ops.read(plan), plan)
    dry, seconds = ops.apply(plan, args.quien, commit=False)
    failures = predicted_ready(targets, dry.get("resolved") or [], additions)
    if failures:
        show_plan(ops, dry, applied=False, seconds=seconds)
        raise Refused("con el manifiesto nuevo el bridge no daria commercial_ally_binding=active: " + "; ".join(failures))
    if not args.aplicar:
        show_plan(ops, dry, applied=False, seconds=seconds)
        ops.say("con el manifiesto nuevo, el bridge daria /ready 200 con commercial_ally_binding=active.")
        return EXIT_OK
    code = ops.code()
    answer = ops.terminal.ask(f"para sumar {', '.join(args.ofertas)}, escribi {code}: ")
    if answer != code:
        raise Refused("el codigo no coincide: no se escribio nada")
    applied, seconds = ops.apply(plan, args.quien, commit=True)
    show_plan(ops, applied, applied=True, seconds=seconds)
    return EXIT_OK


def cmd_verify(ops: Ops, args: argparse.Namespace, targets: list[tuple[CommercialAllyConfig, list[str]]]) -> int:
    plan = build_plan(targets)
    current = ops.read(plan)
    additions = additions_of(current)
    failures = predicted_ready(targets, current.get("bindings") or [], additions)
    configs = {config.funnel_ref: config for config, _ in targets}
    for b in current.get("bindings") or []:
        ops.say(f"binding {b['funnel_ref']} v{b['binding_version']}: {b.get('status')}")
        try:
            row = CommercialAllyConfig.from_binding_row(b["row"]) if b.get("row") is not None else None
        except ValueError:
            row = None
        for code, state in additions_report(configs[b["funnel_ref"]], row, additions.get(b["funnel_ref"], ())):
            ops.say(f"  oferta sumada desde la pagina {code}: {state}")
            if state.startswith("choca"):
                failures.append(f"la oferta sumada {code} {state}")
        for offer in b.get("offers") or []:
            intents = [s for s in offer.get("intent_scopes") or []
                       if s.get("tenant_ref") == b["tenant_ref"] and s.get("funnel_ref") == b["funnel_ref"]]
            ops.say(f"  oferta {offer['offer_code']}: {len(intents)} scope de intencion activo, "
                    f"{len(offer.get('catalog') or [])} fila activa en el catalogo")
            if len(intents) != 1:
                failures.append(f"la oferta {offer['offer_code']} no tiene su scope de intencion activo")
            if not offer.get("catalog"):
                failures.append(f"la oferta {offer['offer_code']} no esta en el catalogo del scope entrante")
        for scope in b.get("pilot_scopes") or []:
            codes = [scope["offer_code"], *(scope.get("additional_offer_codes") or [])]
            ops.say(f"  scope del piloto {scope['scope_key']} v{scope['version']} ({scope['runtime_state']}, "
                    f"generacion {scope['generation']}): {codes}")
            for offer in b.get("offers") or []:
                if offer["offer_code"] not in codes:
                    failures.append(f"el scope del piloto {scope['scope_key']} v{scope['version']} no tiene "
                                    f"{offer['offer_code']}")
    if not failures:
        ops.say("prediccion: con el manifiesto nuevo, el bridge daria /ready 200 con commercial_ally_binding=active")
    if ops.config.bridge_filter:
        code, ready = ops.ready()
        ops.say(f"/ready del bridge que corre: {code} {json.dumps(ready, ensure_ascii=True, sort_keys=True)}")
        if code != 200 or ready.get("commercial_ally_binding") != "active":
            failures.append("el /ready del bridge que corre no da 200 con commercial_ally_binding=active "
                            "(falta sincronizar el manifiesto o el redeploy)")
    for failure in failures:
        ops.say(f"falta: {failure}")
    ops.say("VERIFICADO" if not failures else "NO VERIFICADO")
    return EXIT_OK if not failures else EXIT_REFUSED


def _offers(value: str) -> list[str]:
    codes = [code.strip() for code in value.split(",") if code.strip()]
    if not codes or any(not _OFFER.fullmatch(code) for code in codes) or len(set(codes)) != len(codes):
        raise argparse.ArgumentTypeError("--ofertas: codigos de oferta de Hotmart, separados por comas, sin repetir")
    return codes


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="add_instance_offers", description=__doc__.split("\n\n")[0])
    root.add_argument("--manifiesto", required=True, type=Path)
    root.add_argument("--ofertas", required=True, type=_offers)
    root.add_argument("--quien")
    mode = root.add_mutually_exclusive_group()
    mode.add_argument("--aplicar", action="store_true")
    mode.add_argument("--verificar", action="store_true")
    return root


def main(argv: Sequence[str] | None = None, *, env: Mapping[str, str] | None = None,
         ops: Ops | None = None) -> int:
    args = parser().parse_args(argv)
    out = ops.out if ops is not None else sys.stdout
    try:
        if not args.verificar:
            if not args.quien or not _NAME.fullmatch(args.quien):
                raise Refused("--quien es obligatorio: un nombre corto ([a-z0-9_.-])", EXIT_USAGE)
        targets = load_targets(args.manifiesto, args.ofertas)
        if ops is None:
            ops = Ops(Config.from_env(os.environ if env is None else env))
        return cmd_verify(ops, args, targets) if args.verificar else cmd_publish(ops, args, targets)
    except Refused as refused:
        out.write(f"no: {refused}\n")
        return refused.code


if __name__ == "__main__":
    raise SystemExit(main())
