#!/usr/bin/env python3
"""El comando del operador del almacen de flujos: ver, validar, aprobar y publicar,
pausar, descartar y volver atras un flujo.

Diseno: el almacen, §10.2 («El comando del operador»), y el contrato del ciclo
(docs/contracts/flow-change-cycle-v1.md). Corre en el VPS, como archivo (no
por la entrada estandar de ``ssh``: ``docker exec -i`` se la comeria), solo
con la biblioteca estandar, con el molde de ``piloto.sh``.

**Lo corre una persona, en una terminal.** Toda escritura pide un codigo que
el script muestra y lee por ``/dev/tty``; sin terminal se niega. La garantia
real es ser root en el VPS: el codigo ataja un error, no a un root.
**Andy no corre ``publicar``, ``volver``, ``prender``, ``apagar``, ``pausar``,
``descartar``, ``registrar``, ``ruta``, ``mover`` ni ``cohorte``.**

``proponer`` acepta un archivo con un item ``nuevo`` (ciclo 1.7.0): crea un
flujo nativo y, al publicarlo, queda en ``cohorte``. ``cohorte`` agrega o saca
un contacto de la cohorte de prueba de un flujo nativo (hasta 5): el telefono
se lee de la terminal sin eco, se resuelve a su contacto en la base y no se
imprime ni queda en ningun log.

Subcomandos::

    estado
    listar
    ver <propuesta>
    proponer --archivo <items.json> --quien <q> --motivo "..."
    validar <propuesta> --quien <q>
    publicar <propuesta> --quien <q> [--sin-simulacion]
    volver <producto>/<flujo> <version> --quien <q> --motivo "..." [--sin-simulacion]
    prender <producto>/<flujo> --quien <q> --motivo "..." [--sin-simulacion]
    apagar <producto>/<flujo> --quien <q> --motivo "..." [--sin-simulacion]
    pausar <producto>/<flujo> --quien <q> --motivo "..."
    registrar <producto>/<flujo> --quien <q> --motivo "..."
    ruta <producto>/<flujo> --tipo carrito|pago_fallido|ficha --scope <scope del legado> --quien <q> --motivo "..."
    mover <producto>/<flujo> motor|legado --quien <q> --motivo "..."
    cohorte <producto>/<flujo> agregar|sacar --quien <q> --motivo "..."
    descartar <propuesta> --quien <q> --motivo "..."
    descartar --todo-del-agente --quien <q> --motivo "..."

Variables (las pone el envoltorio de la instancia; todas obligatorias salvo
las que dicen su valor por defecto):

* ``CONTENEDOR_DB``: filtro de ``docker ps --filter name=`` que tiene que dar
  exactamente un contenedor (el VPS es compartido: ``head -1`` no sirve).
* ``USUARIO_DB`` (``postgres``) y ``BASE_DB`` (``postgres``): el duenio de la
  base, que es quien puede ejecutar las ``operator_*``.
* ``CONTENEDOR_CHATWOOT_DB``, ``USUARIO_CHATWOOT_DB`` (``postgres``),
  ``BASE_CHATWOOT_DB`` y ``BANDEJA_CHATWOOT``: de donde se lee el catalogo de
  plantillas (``channel_whatsapp.message_templates``), en una sesion de solo
  lectura.
* ``IMAGEN_BRIDGE``: la imagen del bridge fijada por digest
  (``nombre@sha256:<64 hex>`` o ``sha256:<64 hex>``). El validador corre en un
  contenedor nuevo desde ahi, sin red y de solo lectura, nunca en el bridge
  vivo (V2#4).
* ``TENANT``, ``ALIADA`` y ``ZONA``: la instancia.
* ``APROBADORES``: los nombres que pueden escribir, separados por comas
  (``dan`` en ATT1). ``--quien`` tiene que estar en la lista.
* ``CONTENEDOR_BRIDGE`` (opcional, E-668): el filtro del contenedor del bridge
  vivo. Con el, el validador recibe lo que ejecuta el bridge
  (``flow_change_runtime`` de su ``/ready``, leido desde adentro: solo flags y
  el producto principal) y valida un flujo de audiencia o de varios toques
  como la ruta del agente. Sin el, como antes. Si esta y no se puede leer, no
  se valida. De la misma lectura sale ``flow_change_literal_variables`` (1.54.1,
  F4): con el texto fijo prendido en el bridge, el validador lo acepta en las
  variables de un paso; un bridge que no la publica, apagado, como antes. Y
  ``flow_change_keyword_rules`` (1.54.2): las claves de las reglas de palabra
  clave que sirve el bridge, para que el validador mire ``keyword_rule_unknown``
  como la ruta del AE y la pagina; un bridge que no la publica (sin
  ``KEYWORD_RULES_ENABLED``, o anterior), sin mirarla, como antes.

El SQL va siempre por la entrada estandar de ``psql -X``; los valores, en una
tabla temporal cargada con ``COPY ... FROM STDIN``, nunca pegados en el texto
del SQL. Todo lo que se imprime pasa por ``json.dumps(ensure_ascii=True)``.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import secrets
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, TextIO

EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_USAGE = 2
EXIT_BLOCKED = 3

OPEN_STATUSES = ("borrador", "validada", "aprobada")
GAP_SIMULATION = "simulation_not_built"
REVALIDATE_AFTER = timedelta(minutes=8)  # la base acepta hasta 10 (c_revalidation_window)
MODULE = "bridge.flow_change_operator"
ROUTE_MODULE = "bridge.flow_route_revalidation"
EXECUTORS = ("legado", "motor")
_IMAGE = re.compile(r"^(?:[A-Za-z0-9][A-Za-z0-9._/:-]*@)?sha256:[0-9a-f]{64}$")
_NAME = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_FLOW = re.compile(r"^([a-z0-9][a-z0-9-]{0,127})/([a-z][a-z0-9_]{1,39})$")
_PG_ERROR = re.compile(r"ERROR:\s+([a-z][a-z0-9_]{1,79})\b")
_INT = re.compile(r"^-?[0-9]+$")
# La primera linea de ``estado`` mientras el almacen no gobierne envios (§10.2).
NOT_GOVERNING = ("el almacen todavia no gobierna ningun envio: los flujos de la instancia "
                 "siguen en piloto.sh hasta que su ruta pase a motor")
AGENT_TEXT_OPEN = "--- escrito por quien propuso, no verificado ---"
AGENT_TEXT_CLOSE = "--- fin del texto de quien propuso ---"
# E-370: este comando no lee el manifiesto, asi que toda plantilla con imagen bloquea aca como no declarada.
IMAGE_BLOCK_NOTE = ("ojo: este comando no conoce [plantillas.imagenes] del manifiesto: una plantilla con imagen "
                    "bloquea aca aunque este declarada. Se valida y se publica por la pagina de aprobacion.")


class Refused(Exception):
    """El comando no sigue: el motivo se imprime y sale con ``code``."""

    def __init__(self, message: str, code: int = EXIT_REFUSED) -> None:
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------------
# Lo de afuera: docker y la terminal. Las pruebas los reemplazan.
# ---------------------------------------------------------------------------

class Docker:
    """``docker`` con los argumentos como lista, sin un shell en el medio."""

    def run(self, argv: Sequence[str], stdin: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(["docker", *argv], input=stdin, text=True, capture_output=True, check=False)


class Terminal:
    """La terminal de quien corre el comando. Sin ``/dev/tty``, no hay confirmacion."""

    def ask(self, prompt: str) -> str:
        # Una tty no admite seek: abierta en texto con "r+" da UnsupportedOperation, que es un
        # OSError y se leia como "sin terminal". Por eso se abre dos veces, para escribir y para leer.
        try:
            with open("/dev/tty", "w", encoding="utf-8") as out, open("/dev/tty", encoding="utf-8") as tty:
                out.write(prompt)
                out.flush()
                return tty.readline().strip()
        except OSError as error:
            raise Refused("sin terminal no se confirma: este comando lo corre una persona") from error

    def secret(self, prompt: str) -> str:
        """Un dato que no se muestra (el telefono de la cohorte): sin eco, desde ``/dev/tty``."""
        try:
            with open("/dev/tty", "w", encoding="utf-8") as out:
                return getpass.getpass(prompt, stream=out).strip()
        except (OSError, getpass.GetPassWarning) as error:
            raise Refused("sin terminal no se carga un telefono: este comando lo corre una persona") from error


@dataclass
class Config:
    db_filter: str
    db_user: str
    db_name: str
    chatwoot_filter: str
    chatwoot_user: str
    chatwoot_db: str
    inbox: int
    image: str
    tenant: str
    ally: str
    zone: str
    approvers: tuple[str, ...]
    # E-668: el contenedor del bridge vivo, de donde se lee lo que ejecuta (``flow_change_runtime`` de /ready).
    # Opcional: sin el, el validador no sabe que ejecuta el bridge, como antes.
    bridge_filter: str | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Config:
        def required(name: str) -> str:
            value = env.get(name, "").strip()
            if not value:
                raise Refused(f"falta la variable {name}", EXIT_USAGE)
            return value

        image = required("IMAGEN_BRIDGE")
        if not _IMAGE.fullmatch(image):
            raise Refused("IMAGEN_BRIDGE tiene que estar fijada por digest (sha256:<64 hex>)", EXIT_USAGE)
        inbox = required("BANDEJA_CHATWOOT")
        if not inbox.isdigit():
            raise Refused("BANDEJA_CHATWOOT tiene que ser un numero", EXIT_USAGE)
        approvers = tuple(a.strip() for a in required("APROBADORES").split(",") if a.strip())
        if not approvers or not all(_NAME.fullmatch(a) for a in approvers):
            raise Refused("APROBADORES tiene que ser una lista de nombres separados por comas", EXIT_USAGE)
        return cls(
            db_filter=required("CONTENEDOR_DB"),
            db_user=env.get("USUARIO_DB", "postgres").strip() or "postgres",
            db_name=env.get("BASE_DB", "postgres").strip() or "postgres",
            chatwoot_filter=required("CONTENEDOR_CHATWOOT_DB"),
            chatwoot_user=env.get("USUARIO_CHATWOOT_DB", "postgres").strip() or "postgres",
            chatwoot_db=required("BASE_CHATWOOT_DB"),
            inbox=int(inbox),
            image=image,
            tenant=required("TENANT"),
            ally=required("ALIADA"),
            zone=required("ZONA"),
            approvers=approvers,
            bridge_filter=env.get("CONTENEDOR_BRIDGE", "").strip() or None,
        )

    @property
    def instance(self) -> dict[str, str]:
        return {"tenant_ref": self.tenant, "ally_ref": self.ally}


@dataclass
class Ops:
    config: Config
    docker: Docker = field(default_factory=Docker)
    terminal: Terminal = field(default_factory=Terminal)
    out: TextIO = sys.stdout
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    code: Callable[[], str] = lambda: secrets.token_hex(3)
    _containers: dict[str, str] = field(default_factory=dict)
    _runtime: dict[str, Any] | None = None
    # F4 (1.54.1): FLOW_LITERAL_VARIABLES_ENABLED del bridge vivo, de la misma lectura de /ready.
    _literal_variables: bool = False
    # 1.54.2: las claves de las reglas de palabra clave que sirve el bridge vivo; None, no se miran.
    _keyword_rules: list[str] | None = None

    # -- salida ------------------------------------------------------------
    def say(self, line: str = "") -> None:
        self.out.write(line + "\n")

    def show(self, label: str, value: object) -> None:
        self.say(f"{label}: {json.dumps(value, ensure_ascii=True, sort_keys=True)}")

    # -- contenedores ------------------------------------------------------
    def container(self, name_filter: str) -> str:
        if name_filter in self._containers:
            return self._containers[name_filter]
        listed = self.docker.run(["ps", "--filter", f"name={name_filter}", "--format", "{{.Names}}"])
        names = [line.strip() for line in listed.stdout.splitlines() if line.strip()]
        if listed.returncode or len(names) != 1:
            raise Refused(f"el filtro {name_filter!r} tiene que dar exactamente un contenedor (dio {len(names)})")
        self._containers[name_filter] = names[0]
        return names[0]

    # -- psql ----------------------------------------------------------------
    def _psql(self, container: str, user: str, database: str, script: str) -> list[str]:
        result = self.docker.run(
            ["exec", "-i", container, "psql", "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1",
             "-U", user, "-d", database],
            stdin=script,
        )
        if result.returncode:
            found = _PG_ERROR.search(result.stderr or "")
            raise Refused(f"la base rechazo el pedido: {found.group(1) if found else 'error de psql'}")
        return [line for line in result.stdout.splitlines() if line.strip()]

    def sql(self, statements: str, args: Mapping[str, object] | None = None, *, read_only: bool = False) -> list[str]:
        """Corre ``statements`` en la base de la instancia; los valores van en ``pg_temp._args``."""
        script = _args_block(args or {})
        if read_only:
            script += "begin transaction read only;\n" + statements + "\ncommit;\n"
        else:
            script += statements + "\n"
        return self._psql(self.container(self.config.db_filter), self.config.db_user, self.config.db_name, script)

    def sql_json(self, statement: str, args: Mapping[str, object] | None = None, *, read_only: bool = False) -> Any:
        lines = self.sql(statement, args, read_only=read_only)
        if len(lines) != 1:
            raise Refused("la base devolvio una respuesta inesperada")
        return json.loads(lines[0])

    # -- lecturas ----------------------------------------------------------
    def read_world(self) -> dict[str, Any]:
        """La instancia con sus productos y el almacen con todas las versiones, en una lectura."""
        args = {"tenant": self.config.tenant, "ally": self.config.ally}
        lines = self.sql(SQL_PRODUCTS + "\n" + SQL_STORE, args, read_only=True)
        if len(lines) != 2:
            raise Refused("la base devolvio una respuesta inesperada")
        products, flows = json.loads(lines[0]), json.loads(lines[1])
        if not products:
            raise Refused("la instancia no tiene un producto con binding activo")
        return {
            "instance": {**self.config.instance, "products": products, "time_zone": self.config.zone},
            "store": {"flows": flows},
        }

    def read_proposal(self, proposal_id: str) -> dict[str, Any]:
        _require_uuid(proposal_id)
        args = {"tenant": self.config.tenant, "ally": self.config.ally, "id": proposal_id}
        found = self.sql_json(SQL_PROPOSAL, args, read_only=True)
        if found is None:
            raise Refused("no hay una propuesta con ese id en esta instancia")
        return found

    def read_catalog(self) -> dict[str, Any] | None:
        script = _args_block({"inbox": self.config.inbox}) + (
            "begin transaction read only;\n" + SQL_CATALOG + "\ncommit;\n")
        lines = self._psql(self.container(self.config.chatwoot_filter), self.config.chatwoot_user,
                           self.config.chatwoot_db, script)
        if len(lines) != 1 or lines[0] in ("", "null"):
            return None
        templates = json.loads(lines[0])
        return {"message_templates": templates} if isinstance(templates, list) else None

    # -- el validador, en un contenedor nuevo ----------------------------------
    def module(self, subcommand: str, payload: Mapping[str, Any], *, name: str = MODULE) -> tuple[int, dict[str, Any]]:
        result = self.docker.run(
            ["run", "--rm", "-i", "--read-only", "--network", "none", "--cap-drop", "ALL",
             "--security-opt", "no-new-privileges", "--user", "65534:65534",
             "-e", "PYTHONDONTWRITEBYTECODE=1", "--entrypoint", "python", self.config.image,
             "-m", name, subcommand],
            stdin=json.dumps(payload, ensure_ascii=True),
        )
        try:
            out = json.loads(result.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError) as error:
            raise Refused("el validador no devolvio una respuesta (mira la imagen fijada)") from error
        if result.returncode not in (0, 3) or not isinstance(out, dict):
            raise Refused(f"el validador rechazo la entrada: {out.get('reason_code') if isinstance(out, dict) else '?'}")
        return result.returncode, out

    def _new_flow_input(self, args: Mapping[str, Any], product: object, item: Mapping[str, Any]) -> dict[str, Any]:
        """Lo que lee la simulacion de un item ``nuevo``: los disparos de su disparador, o por que no."""
        if _new_audience_flow_form([item]) is not None:
            # Un disparo por audiencia no tiene evento que contar: el validador arma la simulacion
            # de la definicion, sin leer la base (E-621).
            return {"new_flow_audience": True}
        if _new_uncounted_flow([item]) is not None:
            # La palabra clave o un registro: el validador la arma sin leer la base.
            return {"new_flow_uncounted": True}
        trigger = _simulation_trigger(item.get("definicion"))
        try:
            counts = self.sql_json(SQL_NEW_FLOW_COUNTS, {**args, "product": product, "trigger": trigger},
                                   read_only=True)
        except Refused:
            return {"simulation_unavailable": "flow_engine_unavailable"}
        return {"new_flow_counts": counts}

    def read_engine_inputs(self, items: object, store: object = None) -> dict[str, Any]:
        """La lectura del motor y la historia del producto, o por que no se pudieron leer.

        Un cambio sobre un flujo nativo (``store`` es el almacen de ``read_world``) no lee la
        historia, que exige la ruta del carrito: cuenta los disparos del evento del flujo (E-241).
        """
        products = {item.get("producto") for item in items if isinstance(item, Mapping)} \
            if isinstance(items, list) else set()
        if len(products) != 1:
            return {"simulation_unavailable": "simulation_multi_product"}
        args = {"tenant": self.config.tenant, "ally": self.config.ally}
        new_flows = [item for item in items if isinstance(item, Mapping) and item.get("tipo") == "nuevo"] \
            if isinstance(items, list) else []
        if new_flows:
            if len(new_flows) != len(items):
                return {"simulation_unavailable": "simulation_new_flow_mixed"}
            # Varios nuevos (E-657): cada uno con su lectura; el validador arma uno por flujo.
            reads = [self._new_flow_input(args, next(iter(products)), item) for item in new_flows]
            return reads[0] if len(reads) == 1 else {"new_flows": reads}
        native = _native_flow_counts_request(store, items)
        if native is not None:
            if "simulation_unavailable" in native or "native_uncounted" in native:
                return native
            if "audience_reach" in native:
                # Prender o apagar un flujo de audiencia: sin evento, cuenta su audiencia de hoy (E-622).
                request = native["audience_reach"]
                try:
                    reach = self.sql_json(SQL_AUDIENCE_REACH, {**args, "flow": request["flow_id"],
                                                               "version": request["version"]}, read_only=True)
                except Refused:
                    return {"simulation_unavailable": "simulation_audience_reach_unavailable"}
                return {"native_audience_reach": reach}
            try:
                counts = self.sql_json(SQL_NEW_FLOW_COUNTS, {**args, "product": native["product_ref"],
                                                             "trigger": native["trigger"]}, read_only=True)
            except Refused:
                return {"simulation_unavailable": "flow_engine_unavailable"}
            return {"native_flow_counts": counts}
        try:
            engine: dict[str, Any] | None = None
            after = None
            for _ in range(ENGINE_PAGES_MAX):
                page = self.sql_json(SQL_ENGINE, {**args, "after": after}, read_only=True)
                if not isinstance(page, dict) or not isinstance(page.get("flows"), list):
                    raise Refused("la lectura del motor no tiene la forma del contrato")
                engine = page if engine is None else {**engine, "flows": engine["flows"] + page["flows"]}
                after = page.get("next")
                if after is None:
                    break
            else:
                raise Refused("la lectura del motor tiene demasiadas paginas")
            history = self.sql_json(SQL_HISTORY, {**args, "product": next(iter(products))}, read_only=True)
        except Refused:
            return {"simulation_unavailable": "flow_engine_unavailable"}
        return {"engine": engine, "history": history}

    def read_runtime(self) -> dict[str, Any] | None:
        """Lo que ejecuta el bridge vivo (E-668): ``flow_change_runtime`` de su /ready, o None sin CONTENEDOR_BRIDGE.

        Es el mismo ``InstanceRuntime`` con el que validan la ruta del AE y la pagina: sin el, el validador del
        operador no conoce las capacidades del motor (un flujo de audiencia da ``motor_nativo:disparador``, ``permiso``
        y ``forma``). Se lee desde adentro del contenedor (/ready no esta publicado afuera); solo sale esa clave, y
        se valida su forma. Con CONTENEDOR_BRIDGE puesto, no leerla es un rechazo: no se valida a ciegas.
        """
        if self.config.bridge_filter is None:
            return None
        if self._runtime is not None:
            return self._runtime
        result = self.docker.run(["exec", "-i", self.container(self.config.bridge_filter), "python", "-c",
                                  RUNTIME_PROBE])
        try:
            ready = json.loads(result.stdout.strip().splitlines()[-1])
            raw = ready.get("flow_change_runtime")
            runtime = json.loads(raw) if isinstance(raw, str) else None
            literal = ready.get("flow_change_literal_variables")
            raw_keywords = ready.get("flow_change_keyword_rules")
            keywords = None if raw_keywords is None else json.loads(raw_keywords)
        except (IndexError, ValueError, AttributeError, TypeError):
            runtime = literal = keywords = None
            raw_keywords = "ilegible"
        # F4 (1.54.1): solo "true" lo prende; sin la clave (un bridge anterior o el flag apagado), apagado.
        # 1.54.2: sin la clave de las reglas, no se miran; con ella, tiene que ser una lista de claves.
        if result.returncode or not _runtime_ok(runtime) or literal not in (None, "true") \
                or (raw_keywords is not None and not _keyword_rules_ok(keywords)):
            raise Refused("no se pudo leer lo que ejecuta el bridge (flow_change_runtime de /ready): no se valida")
        self._literal_variables = literal == "true"
        self._keyword_rules = None if keywords is None else sorted(keywords)
        self._runtime = runtime
        return runtime

    def validate(self, proposal: Mapping[str, Any], world: Mapping[str, Any],
                 catalog: Mapping[str, Any] | None) -> dict[str, Any]:
        runtime = self.read_runtime()
        if runtime is not None:
            world = {**world, "instance": {**world["instance"], "runtime": runtime,
                                           **({"literal_variables": True} if self._literal_variables else {}),
                                           **({"keyword_rules": self._keyword_rules}
                                              if self._keyword_rules is not None else {})}}
        payload = {**world, **self.read_engine_inputs(proposal["items"], world.get("store")), "catalog": catalog, "proposal": {
            key: proposal[key] for key in ("id", "revision", "items", "draft_base", "purpose", "requested_by_kind")}}
        _, out = self.module("validar", payload)
        return out

    # -- confirmar -----------------------------------------------------------
    def confirm(self, what: str) -> None:
        code = self.code()
        answer = self.terminal.ask(f"\nPara {what}, escribi este codigo: {code}\n> ")
        if answer != code:
            raise Refused("el codigo no coincide: no se escribio nada")

    def check_approver(self, who: str) -> None:
        if who not in self.config.approvers:
            raise Refused(f"{who!r} no esta en APROBADORES", EXIT_USAGE)


# ---------------------------------------------------------------------------
# El SQL. Los valores salen de pg_temp._args, nunca del texto.
# ---------------------------------------------------------------------------

def _arg(key: str) -> str:
    return f"(select v from pg_temp._args where k = '{key}')"


def _copy_escape(value: str) -> str:
    return (value.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r"))


def _args_block(args: Mapping[str, object]) -> str:
    lines = ["create temp table _args (k text primary key, v text);", "copy pg_temp._args (k, v) from stdin;"]
    for key, value in args.items():
        if not re.fullmatch(r"[a-z_]{1,32}", key):
            raise ValueError("arg_key_invalid")
        if value is None:
            text = "\\N"
        elif isinstance(value, (dict, list)):
            text = _copy_escape(json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")))
        else:
            text = _copy_escape(str(value))
        lines.append(f"{key}\t{text}")
    lines.append("\\.")
    return "\n".join(lines) + "\n"


INSTANCE_SQL = f"jsonb_build_object('tenant_ref', {_arg('tenant')}, 'ally_ref', {_arg('ally')})"

SQL_PRODUCTS = f"""select coalesce(jsonb_agg(distinct b.funnel_ref order by b.funnel_ref), '[]'::jsonb)::text
  from public.commercial_ally_runtime_bindings b
 where b.tenant_ref = {_arg('tenant')} and b.ally_ref = {_arg('ally')} and b.status = 'active';"""

SQL_STORE = f"""select coalesce(jsonb_agg(jsonb_build_object(
    'flow_id', c.flow_id, 'product_ref', c.product_ref, 'flow_key', c.flow_key, 'state', c.state,
    'active_version', c.active_version, 'generation', c.generation, 'changed_at', c.changed_at,
    'changed_by_kind', c.changed_by_kind,
    'versions', coalesce((select jsonb_object_agg(d.version::text, d.definition)
                            from public.flow_definitions d where d.flow_id = c.flow_id), '{{}}'::jsonb),
    'native', exists (select 1 from public.flow_engine_routes native_route
                       where native_route.flow_id = c.flow_id and native_route.legacy_kind is null),
    'route_executor', (select executor_route.executor from public.flow_engine_routes executor_route
                        where executor_route.flow_id = c.flow_id))
    order by c.product_ref, c.flow_key), '[]'::jsonb)::text
  from public.flow_controls c
 where c.tenant_ref = {_arg('tenant')} and c.ally_ref = {_arg('ally')};"""

_PROPOSAL_FIELDS = """'id', p.id, 'status', p.status,
    'effective_status', case when p.status in ('validada', 'aprobada') and p.expires_at is not null
                              and clock_timestamp() >= p.expires_at then 'vencida' else p.status end,
    'revision', p.revision, 'items', p.items, 'draft_base', p.draft_base, 'purpose', p.purpose,
    'requested_by_kind', p.requested_by_kind, 'fingerprint', p.fingerprint,
    'validated_at', p.validated_at, 'expires_at', p.expires_at, 'created_at', p.created_at,
    'approved_by_ref', p.approved_by_ref"""

SQL_PROPOSAL = f"""select coalesce((select jsonb_build_object({_PROPOSAL_FIELDS},
    'validation', p.validation)
  from public.flow_change_proposals p
 where p.id = {_arg('id')}::uuid and p.tenant_ref = {_arg('tenant')} and p.ally_ref = {_arg('ally')}),
 'null'::jsonb)::text;"""

SQL_OPEN = f"""select coalesce(jsonb_agg(jsonb_build_object({_PROPOSAL_FIELDS}) order by p.created_at), '[]'::jsonb)::text
  from public.flow_change_proposals p
 where p.tenant_ref = {_arg('tenant')} and p.ally_ref = {_arg('ally')}
   and p.status in ('borrador', 'validada', 'aprobada');"""

# Las rutas de los flujos de la instancia (20261021000200). Solo para mostrarlas en ``estado``.
SQL_ROUTES = f"""select coalesce(jsonb_agg(jsonb_build_object(
    'product_ref', c.product_ref, 'flow_key', c.flow_key, 'executor', r.executor, 'legacy_kind', r.legacy_kind,
    'legacy_scope_key', r.legacy_scope_key) order by c.product_ref, c.flow_key), '[]'::jsonb)::text
  from public.flow_engine_routes r join public.flow_controls c on c.flow_id = r.flow_id
 where c.tenant_ref = {_arg('tenant')} and c.ally_ref = {_arg('ally')};"""
# Los tipos del legado que frena la guarda del almacen (operator_create_flow_route_v1).
ROUTE_KINDS = ("carrito", "pago_fallido", "ficha")
# La ruta de un flujo, para ``mover``: la generacion (el CAS de operator_route_flow_v1), la huella de la
# version activa (la revalidacion la lleva), lo en curso de cada lado y lo que la base exige para mover.
SQL_ROUTE = f"""select coalesce((select jsonb_build_object(
    'executor', r.executor, 'generation', r.generation, 'legacy_kind', r.legacy_kind,
    'legacy_scope_key', r.legacy_scope_key, 'state', c.state, 'active_version', c.active_version,
    'definition_sha256', (select d.definition_sha256 from public.flow_definitions d
                           where d.flow_id = c.flow_id and d.version = c.active_version),
    'legacy_runtime_state', (select rc.runtime_state from public.pilot_runtime_controls rc
                              where rc.scope_key = r.legacy_scope_key),
    'legacy_scope_version', (select rc.scope_version from public.pilot_runtime_controls rc
                              where rc.scope_key = r.legacy_scope_key),
    'kind_supported', r.legacy_kind = any(public._flow_engine_route_kinds()),
    'person_cap_present', exists (select 1 from public.pilot_proactive_contact_caps k
                                   where k.tenant_key = c.tenant_ref),
    'en_curso_legado', public._flow_engine_legacy_in_flight(r.legacy_scope_key, r.legacy_kind),
    'en_curso_motor', (select count(*)::integer from public.flow_engine_runs fr
                         join public.recovery_cases rc on rc.id = fr.recovery_case_id
                        where fr.flow_id = c.flow_id and rc.status in ('grace_period', 'active', 'paused')))
  from public.flow_engine_routes r join public.flow_controls c on c.flow_id = r.flow_id
 where c.tenant_ref = {_arg('tenant')} and c.ally_ref = {_arg('ally')}
   and c.product_ref = {_arg('product')} and c.flow_key = {_arg('flow')}), 'null'::jsonb)::text;"""

# Las dos lecturas del motor (flow-engine-v1, secciones 1 y 2), para la simulacion de la vista previa.
# La historia se pide con el now() de la base: 8 dias menos 5 minutos, lo que la funcion acepta.
SQL_ENGINE = f"""select public.read_flow_engine_v1({INSTANCE_SQL}, {_arg('after')})::text;"""
SQL_HISTORY = f"""select public.read_flow_engine_history_v1({INSTANCE_SQL}, {_arg('product')},
    now() - interval '8 days' + interval '5 minutes')::text;"""
# La simulacion de un flujo nuevo (flow-engine-v2 §14): los disparos de su disparador en 7 dias.
SQL_NEW_FLOW_COUNTS = f"""select public.read_flow_engine_native_trigger_counts_v1({INSTANCE_SQL},
    {_arg('product')}, {_arg('trigger')}, now() - interval '7 days')::text;"""
# Prender o apagar un flujo de audiencia (E-622, 20261116000100): cuantas personas cumplen hoy su para.
SQL_AUDIENCE_REACH = f"""select public.read_flow_audience_reach_v1({INSTANCE_SQL},
    {_arg('flow')}::uuid, {_arg('version')}::integer)::text;"""
ENGINE_PAGES_MAX = 10

# E-668: lo que ejecuta el bridge, leido desde adentro de su contenedor. Solo sale flow_change_runtime de /ready,
# y (1.54.1, F4) flow_change_literal_variables, que el bridge publica solo con el texto fijo prendido, y (1.54.2)
# flow_change_keyword_rules, las claves de las reglas servidas, solo con KEYWORD_RULES_ENABLED.
RUNTIME_PROBE = (
    "import json,sys,urllib.request\n"
    "b=json.loads(urllib.request.urlopen('http://127.0.0.1:8000/ready',timeout=10).read())\n"
    "sys.stdout.write(json.dumps({'flow_change_runtime':b.get('flow_change_runtime'),"
    "'flow_change_literal_variables':b.get('flow_change_literal_variables'),"
    "'flow_change_keyword_rules':b.get('flow_change_keyword_rules')})+'\\n')\n"
)
# InstanceRuntime.to_json y NativeRuntime.to_json del bridge: los flags y el producto principal.
_RUNTIME_FLAGS = ("engine_enabled", "native_intent_enabled", "native_silence_sweeper", "cart_touches",
                  "native_multitouch_enabled", "native_personal_coupon_enabled", "native_payment_slip_enabled")


# Z2 3.9 y 4.3 (D-43.10): la palabra clave y la confirmacion de un registro; el bridge las publica solo prendidas.
# T6 (20261128400000): y el recordatorio antes del evento, igual.
_OPTIONAL_RUNTIME_FLAGS = ("native_keyword_enabled", "native_registration_enabled",
                           "native_registration_reminder_enabled")


# La forma de la clave de una regla de palabra clave (flow_definition._KEYWORD_RULE_KEY, Z2 3.9).
_KEYWORD_RULE_KEY = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def _keyword_rules_ok(keys: object) -> bool:
    """1.54.2: ``flow_change_keyword_rules`` de /ready, una lista (puede ser vacia) de claves sin repetir."""
    return isinstance(keys, list) and all(isinstance(key, str) and _KEYWORD_RULE_KEY.fullmatch(key) for key in keys) \
        and len(set(keys)) == len(keys)


def _runtime_ok(runtime: object) -> bool:
    return isinstance(runtime, dict) \
        and {*_RUNTIME_FLAGS, "main_product"} <= set(runtime) <= {*_RUNTIME_FLAGS, *_OPTIONAL_RUNTIME_FLAGS, "main_product"} \
        and all(type(runtime[key]) is bool for key in (*_RUNTIME_FLAGS, *_OPTIONAL_RUNTIME_FLAGS) if key in runtime) \
        and isinstance(runtime["main_product"], str) and bool(_NAME.fullmatch(runtime["main_product"]))

# La gemela de bridge.flow_change_simulation.native_flow_counts_request (E-241), sin importar el
# bridge: este script corre con la libreria estandar. test_flow_change_native_simulation.py fija que
# las dos contesten lo mismo.
# E-353 enmienda D6 de E-245: tambien version y volver, como NATIVE_ITEM_TYPES del bridge.
_NATIVE_ITEM_TYPES = frozenset({"prender", "apagar", "version", "volver"})


def _simulation_trigger(definition: object) -> str | None:
    """Gemela de flow_change_simulation.simulation_trigger: el evento, ``silencio`` (P22-3, E-269) o None."""
    if not isinstance(definition, Mapping):
        return None
    trigger = definition.get("dispara")
    if not isinstance(trigger, Mapping):
        return None
    event = trigger.get("evento")
    if isinstance(event, str):
        return event
    silence = trigger.get("silencio")
    if set(trigger) == {"silencio"} and isinstance(silence, Mapping) and silence.get("lo_ultimo") == "agente":
        return "silencio"
    return None


_AUDIENCE_FORMS = ("fecha", "cada", "manual")


_AUDIENCE_REACH_ITEM_TYPES = frozenset({"prender", "apagar"})
# Gemela de E-668: una version o un volver de un flujo de audiencia, con la misma audiencia que la activa.
_AUDIENCE_VERSION_ITEM_TYPES = frozenset({"version", "volver"})


def _audience_form(trigger: object) -> str | None:
    """Gemela de flow_audience.audience_form: ``fecha``, ``cada`` o ``manual`` si es la unica clave."""
    if not isinstance(trigger, Mapping) or len(trigger) != 1:
        return None
    (key,) = tuple(trigger)
    return key if key in _AUDIENCE_FORMS else None


def _is_audience(definition: object) -> bool:
    return isinstance(definition, Mapping) and _audience_form(definition.get("dispara")) is not None


def _same_audience(active: object, destination: object) -> bool:
    """Gemela de flow_change_simulation.same_audience (E-668): las dos de audiencia, mismo para y producto."""
    return _is_audience(active) and _is_audience(destination) \
        and active.get("para") == destination.get("para") \
        and active.get("producto") == destination.get("producto")  # type: ignore[union-attr]


# Gemela de flow_change_simulation.uncounted_trigger (deudas de #531 y #532): la palabra clave y el registro no
# se cuentan. Las formas de las claves son las de flow_definition (_KEYWORD_RULE_KEY) y flow_engine
# (REGISTRATION_EVENT); test_the_operator_script_agrees_on_what_is_not_counted (tests/test_keyword_flow_trigger.py)
# fija que las dos contesten lo mismo.
_KEYWORD_RULE_KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_REGISTRATION_EVENT = re.compile(r"[a-z0-9][a-z0-9-]{2,39}")


def _uncounted_trigger(definition: object) -> tuple[str, str] | None:
    if not isinstance(definition, Mapping) or not isinstance(definition.get("dispara"), Mapping):
        return None
    trigger = definition["dispara"]
    key = trigger.get("palabra_clave")
    if set(trigger) == {"palabra_clave"} and isinstance(key, str) and _KEYWORD_RULE_KEY.fullmatch(key):
        return "palabra_clave", key
    event = trigger.get("registro")
    if set(trigger) == {"evento", "registro"} and trigger.get("evento") == "intencion" \
            and isinstance(event, str) and _REGISTRATION_EVENT.fullmatch(event):
        return "registro", event
    return None


def _new_uncounted_flow(items: object) -> tuple[str, str] | None:
    """Gemela de flow_change_simulation.new_uncounted_flow."""
    if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], Mapping) \
            or items[0].get("tipo") != "nuevo":
        return None
    return _uncounted_trigger(items[0].get("definicion"))


def _new_audience_flow_form(items: object) -> str | None:
    """Gemela de flow_change_simulation.new_audience_flow_form (E-621): la forma del disparo por audiencia
    de un solo ``nuevo`` (``manual``, ``fecha`` o ``cada``, la unica clave de ``dispara``), o None."""
    if not isinstance(items, list) or len(items) != 1 or not isinstance(items[0], Mapping):
        return None
    item = items[0]
    definition = item.get("definicion")
    if item.get("tipo") != "nuevo" or not isinstance(definition, Mapping):
        return None
    trigger = definition.get("dispara")
    if not isinstance(trigger, Mapping) or len(trigger) != 1:
        return None
    (key,) = tuple(trigger)
    return key if key in _AUDIENCE_FORMS else None


def _native_flow_counts_request(store: object, items: object) -> dict[str, Any] | None:
    """None si algun item no es de un flujo nativo; si no, el producto y el evento a contar, o el motivo."""
    if not isinstance(items, list) or not items or not isinstance(store, Mapping) \
            or not isinstance(store.get("flows"), list):
        return None
    flows = {flow.get("flow_id"): flow for flow in store["flows"] if isinstance(flow, Mapping)}
    found = []
    for item in items:
        if not isinstance(item, Mapping) or item.get("tipo") not in _NATIVE_ITEM_TYPES:
            return None
        flow = flows.get(item.get("flow_id"))
        if not isinstance(flow, Mapping) or not (flow.get("native") is True or flow.get("state") == "cohorte"):
            return None
        found.append((item, flow))
    if len(found) != 1:
        return {"simulation_unavailable": "simulation_native_flow_mixed"}
    item, flow = found[0]
    versions = flow.get("versions") if isinstance(flow.get("versions"), Mapping) else {}
    if item["tipo"] == "version":
        definition = item.get("definicion")
    elif item["tipo"] == "volver":
        definition = versions.get(str(item.get("version")))
    else:
        definition = versions.get(str(flow.get("active_version")))
    product = item.get("producto")
    active = versions.get(str(flow.get("active_version")))
    if _uncounted_trigger(definition) is not None:
        return {"native_uncounted": True}
    if item["tipo"] in _AUDIENCE_VERSION_ITEM_TYPES and (_is_audience(definition) or _is_audience(active)):
        # Gemela de E-668: con otra audiencia que la activa no hay lectura que la cuente.
        if not _same_audience(active, definition):
            return {"simulation_unavailable": "simulation_audience_version_audience_changed"}
    if (item["tipo"] in _AUDIENCE_REACH_ITEM_TYPES or item["tipo"] in _AUDIENCE_VERSION_ITEM_TYPES) \
            and _is_audience(definition):
        # Gemela de E-622 y E-668: un disparo por audiencia no tiene evento; se cuenta su audiencia de hoy.
        version = flow.get("active_version")
        if not isinstance(product, str) or not isinstance(flow.get("flow_id"), str) \
                or type(version) is not int:
            return {"simulation_unavailable": "simulation_native_flow_counts_invalid"}
        return {"audience_reach": {"product_ref": product, "flow_id": flow["flow_id"], "version": version}}
    trigger = _simulation_trigger(definition)
    if not isinstance(trigger, str) or not isinstance(product, str):
        return {"simulation_unavailable": "simulation_native_flow_counts_invalid"}
    return {"product_ref": product, "trigger": trigger}


SQL_CATALOG = f"""select c.message_templates::jsonb::text
  from public.inboxes i join public.channel_whatsapp c on c.id = i.channel_id
 where i.id = {_arg('inbox')}::integer and i.channel_type = 'Channel::Whatsapp';"""


def _call(function: str, *params: tuple[str, str]) -> str:
    """``select public.<function>(...)::text`` con cada parametro leido de ``_args`` y su tipo."""
    rendered = ", ".join("null" if key == "" else f"{_arg(key)}::{kind}" for key, kind in params)
    return f"select public.{function}({rendered})::text;"


# ---------------------------------------------------------------------------
# El diff lo calcula este script, con la biblioteca estandar (V2#4): no le cree
# a la vista previa de la imagen.
# ---------------------------------------------------------------------------

_MISSING = object()


def _pointer(segments: Sequence[object]) -> str:
    return "".join("/" + str(s).replace("~", "~0").replace("/", "~1") for s in segments)


def json_diff(before: object, after: object) -> list[tuple[str, object, object]]:
    changes: list[tuple[str, object, object]] = []

    def walk(segments: tuple[object, ...], left: object, right: object) -> None:
        if isinstance(left, dict) and isinstance(right, dict):
            for key in list(left) + [k for k in right if k not in left]:
                walk(segments + (key,), left.get(key, _MISSING), right.get(key, _MISSING))
            return
        if isinstance(left, list) and isinstance(right, list):
            for index in range(max(len(left), len(right))):
                walk(segments + (index,), left[index] if index < len(left) else _MISSING,
                     right[index] if index < len(right) else _MISSING)
            return
        if left is _MISSING and right is _MISSING:
            return
        if left is _MISSING or right is _MISSING or json.dumps(left, sort_keys=True) != json.dumps(right, sort_keys=True):
            changes.append((_pointer(segments), None if left is _MISSING else left,
                            None if right is _MISSING else right))

    walk((), before, after)
    return [change for change in changes if change[0] not in ("/estado", "/version")]


def _flow_of(world: Mapping[str, Any], flow_id: str) -> Mapping[str, Any] | None:
    for flow in world["store"]["flows"]:
        if flow["flow_id"] == flow_id:
            return flow
    return None


def show_items(ops: Ops, items: Sequence[Mapping[str, Any]], world: Mapping[str, Any]) -> None:
    for item in items:
        ref = f"{item.get('producto')}/{item.get('flujo')}"
        if item.get("tipo") == "nuevo":
            ops.say(f"* {ref}: nuevo (un flujo nativo; al publicarlo queda en cohorte, prender: "
                    f"{json.dumps(item.get('prender'), ensure_ascii=True)})")
            for path, left, right in json_diff({}, item.get("definicion", {})):
                ops.say(f"  {json.dumps(path, ensure_ascii=True)}: {json.dumps(left, ensure_ascii=True, sort_keys=True)}"
                        f" -> {json.dumps(right, ensure_ascii=True, sort_keys=True)}")
            continue
        flow = _flow_of(world, item.get("flow_id", ""))
        if flow is None:
            ops.say(f"* {ref}: el flujo no esta en el almacen")
            continue
        active = flow.get("active_version")
        tipo = item.get("tipo")
        ops.say(f"* {ref}: {tipo} (hoy: version {active}, {flow.get('state')}, generacion {flow.get('generation')})")
        if tipo in ("prender", "apagar"):
            # Ciclo 1.8.0: prender con a: cohorte vuelve a la cohorte de prueba.
            after = ("cohorte" if item.get("a") == "cohorte" else "prendido") if tipo == "prender" else "apagado"
            ops.show("  estado despues", after)
            continue
        before = flow["versions"].get(str(active), {}) if active is not None else {}
        if tipo == "volver":
            target = flow["versions"].get(str(item.get("version")))
            if target is None:
                ops.say(f"  la version {item.get('version')} no existe")
                continue
            after: object = target
        else:
            after = item.get("definicion", {})
        for path, left, right in json_diff(before, after):
            ops.say(f"  {json.dumps(path, ensure_ascii=True)}: {json.dumps(left, ensure_ascii=True, sort_keys=True)}"
                    f" -> {json.dumps(right, ensure_ascii=True, sort_keys=True)}")
        ops.show("  en_curso", item.get("en_curso"))


def show_agent_text(ops: Ops, text: object) -> None:
    ops.say(AGENT_TEXT_OPEN)
    ops.say(json.dumps(text, ensure_ascii=True))
    ops.say(AGENT_TEXT_CLOSE)


def show_blocks(ops: Ops, blocks: Sequence[Mapping[str, Any]]) -> None:
    ops.show("bloqueos", [(b.get("code"), b.get("path")) for b in blocks])
    if any("imagen en el encabezado" in str(b.get("reason")) for b in blocks):
        ops.say(IMAGE_BLOCK_NOTE)


def show_validation(ops: Ops, validation: Mapping[str, Any]) -> None:
    show_blocks(ops, validation["result"]["blocks"])
    ops.show("advertencias", [(w.get("code"), w.get("path")) for w in validation["result"]["warnings"]])
    ops.show("huecos", [gap.get("code") for gap in validation["preview"].get("huecos", [])])


# ---------------------------------------------------------------------------
# Los subcomandos.
# ---------------------------------------------------------------------------

def cmd_estado(ops: Ops, _args: argparse.Namespace) -> int:
    ops.say(NOT_GOVERNING)
    world = ops.read_world()
    ops.show("instancia", world["instance"])
    try:
        found = ops.sql_json(SQL_ROUTES, {"tenant": ops.config.tenant, "ally": ops.config.ally}, read_only=True)
    except Refused:
        found = None
    routes = {(route["product_ref"], route["flow_key"]): route for route in found} \
        if isinstance(found, list) and all(isinstance(route, dict) for route in found) else None
    for flow in world["store"]["flows"]:
        ops.say(f"* {flow['product_ref']}/{flow['flow_key']}: {flow['state']}, version {flow['active_version']}, "
                f"generacion {flow['generation']}, versiones {sorted(int(v) for v in flow['versions'])}")
        route = None if routes is None else routes.get((flow["product_ref"], flow["flow_key"]))
        if routes is None:
            ops.say("  ruta: no se pudo leer (la base no tiene la migracion del motor)")
        elif route is None:
            ops.say("  ruta: ninguna; el estado de aca no frena nada del legado")
        elif route["legacy_kind"] is None:
            ops.say("  ruta: nativa (motor, sin legado); su vuelta atras es pausarlo o apagarlo")
        else:
            ops.say(f"  ruta: {route['executor']} ({route['legacy_kind']}, {route['legacy_scope_key']}); "
                    "pausarlo o apagarlo aca frena el legado")
    if not world["store"]["flows"]:
        ops.say("* no hay flujos registrados")
    return EXIT_OK


def cmd_listar(ops: Ops, _args: argparse.Namespace) -> int:
    rows = ops.sql_json(SQL_OPEN, {"tenant": ops.config.tenant, "ally": ops.config.ally}, read_only=True)
    for row in rows:
        refs = [f"{i.get('producto')}/{i.get('flujo')}:{i.get('tipo')}" for i in row["items"]]
        ops.say(f"* {row['id']} {row['effective_status']} r{row['revision']} {row['requested_by_kind']} "
                f"{row['created_at']} {json.dumps(refs, ensure_ascii=True)}")
    if not rows:
        ops.say("* no hay propuestas abiertas")
    return EXIT_OK


def cmd_ver(ops: Ops, args: argparse.Namespace) -> int:
    proposal = ops.read_proposal(args.propuesta)
    world = ops.read_world()
    ops.show("propuesta", {k: proposal[k] for k in ("id", "effective_status", "revision", "requested_by_kind",
                                                    "fingerprint", "expires_at", "approved_by_ref")})
    show_items(ops, proposal["items"], world)
    show_agent_text(ops, proposal["purpose"])
    if proposal["effective_status"] in OPEN_STATUSES:
        ops.say("la validacion de ahora (recalculada; la guardada no se muestra como verificada):")
        show_validation(ops, ops.validate(proposal, world, ops.read_catalog()))
    return EXIT_OK


def _record(ops: Ops, proposal: Mapping[str, Any], validation: Mapping[str, Any], who: str) -> dict[str, Any]:
    args = {"tenant": ops.config.tenant, "ally": ops.config.ally, "id": proposal["id"],
            "revision": proposal["revision"], "base": validation["validated_base"],
            "validator": validation["validator"], "result": validation["result"],
            "preview": validation["preview"], "who": who}
    return ops.sql_json(INSTANCE_ARGS + _call(
        "operator_record_flow_change_validation_v1", ("instance", "jsonb"), ("id", "uuid"),
        ("revision", "integer"), ("base", "jsonb"), ("validator", "jsonb"), ("result", "jsonb"),
        ("preview", "jsonb"), ("who", "text")), args)


# El p_instance de las operator_*, armado una vez en _args.
INSTANCE_ARGS = (f"insert into pg_temp._args (k, v) select 'instance', {INSTANCE_SQL}::text;\n")
# El de publicar, con la zona de la instancia (ZONA).
INSTANCE_ZONE_ARGS = ("insert into pg_temp._args (k, v) select 'instance', jsonb_build_object("
                      f"'tenant_ref', {_arg('tenant')}, 'ally_ref', {_arg('ally')}, "
                      f"'time_zone', {_arg('zone')})::text;\n")


def cmd_validar(ops: Ops, args: argparse.Namespace) -> int:
    ops.check_approver(args.quien)
    proposal = ops.read_proposal(args.propuesta)
    if proposal["requested_by_kind"] != "operador":
        raise Refused("una propuesta del Automation Expert la valida su ruta del bridge, no este comando")
    if proposal["status"] != "borrador":
        raise Refused(f"la propuesta esta {proposal['effective_status']}, no en borrador")
    world = ops.read_world()
    validation = ops.validate(proposal, world, ops.read_catalog())
    show_validation(ops, validation)
    recorded = _record(ops, proposal, validation, args.quien)
    ops.show("resultado", recorded)
    return EXIT_OK if recorded.get("status") == "validada" else EXIT_BLOCKED


def _publish(ops: Ops, proposal_id: str, who: str, without_simulation: bool) -> int:
    """El sí y la publicacion de una propuesta validada o aprobada (§10.2, ``publicar``)."""
    proposal = ops.read_proposal(proposal_id)
    if proposal["effective_status"] not in ("validada", "aprobada"):
        raise Refused(f"la propuesta esta {proposal['effective_status']}: solo se publica una validada o aprobada")
    world = ops.read_world()
    catalog = ops.read_catalog()
    validation = ops.validate(proposal, world, catalog)
    validated_at = ops.now()
    ops.show("propuesta", {k: proposal[k] for k in ("id", "effective_status", "revision", "requested_by_kind",
                                                    "fingerprint", "expires_at")})
    show_items(ops, proposal["items"], world)
    show_validation(ops, validation)
    show_agent_text(ops, proposal["purpose"])
    if not validation["ok"]:
        raise Refused("la validacion de ahora tiene bloqueos: no se publica", EXIT_BLOCKED)
    if validation.get("catalog_sha256") is None:
        raise Refused("no se pudo leer el catalogo de plantillas: no se publica")
    # Aprobar registra la simulacion de la validacion guardada (validation.preview.simulacion), no la de
    # ahora: sin una construida ahi, se publica solo con --sin-simulacion.
    stored = ((proposal.get("validation") or {}).get("preview") or {}).get("simulacion")
    if not (isinstance(stored, Mapping) and stored.get("status") == "built"):
        if not without_simulation:
            reason = stored.get("reason_code") if isinstance(stored, Mapping) else GAP_SIMULATION
            raise Refused(f"la validacion guardada no trae simulacion ({reason}): para publicar igual, --sin-simulacion")
    ops.confirm(f"aprobar y publicar {proposal['id'][:8]}")
    instance = {"tenant": ops.config.tenant, "ally": ops.config.ally, "id": proposal["id"],
                "fingerprint": proposal["fingerprint"], "who": who}
    if proposal["effective_status"] == "validada":
        approved = ops.sql_json(INSTANCE_ARGS + _call(
            "operator_approve_flow_change_v1", ("instance", "jsonb"), ("id", "uuid"), ("fingerprint", "text"),
            ("who", "text")), instance)
        ops.show("aprobacion", approved)
        if approved.get("ok") is not True:
            return EXIT_BLOCKED
    if ops.now() - validated_at > REVALIDATE_AFTER:
        validation = ops.validate(proposal, world, catalog)
        validated_at = ops.now()
        if not validation["ok"]:
            raise Refused("la revalidacion tiene bloqueos: queda aprobada sin publicar", EXIT_BLOCKED)
    revalidation = {
        "catalog_sha256": validation["catalog_sha256"], "fingerprint": proposal["fingerprint"],
        "result": validation["result"], "validator": validation["validator"],
        "validated_at": validated_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
    # La zona de la instancia viaja en p_instance: la bolsa de un flujo nuevo con horario: siempre
    # cuenta el dia en ella (flow-engine-v2 §3).
    published = ops.sql_json(INSTANCE_ZONE_ARGS + _call(
        "operator_publish_flow_change_v1", ("instance", "jsonb"), ("id", "uuid"), ("fingerprint", "text"),
        ("revalidation", "jsonb")), {**instance, "zone": ops.config.zone, "revalidation": revalidation})
    ops.show("publicacion", published)
    if published.get("ok") is not True:
        return EXIT_BLOCKED
    ops.say("despues:")
    cmd_estado(ops, argparse.Namespace())
    return EXIT_OK


def cmd_publicar(ops: Ops, args: argparse.Namespace) -> int:
    ops.check_approver(args.quien)
    return _publish(ops, args.propuesta, args.quien, args.sin_simulacion)


def _save_and_validate(ops: Ops, items: list[dict[str, Any]], draft_base: Mapping[str, Any], who: str,
                       reason: str) -> tuple[dict[str, Any], dict[str, Any]]:
    args = {"tenant": ops.config.tenant, "ally": ops.config.ally, "items": items, "base": dict(draft_base),
            "purpose": reason, "who": who}
    saved = ops.sql_json(INSTANCE_ARGS + _call(
        "operator_save_flow_change_draft_v1", ("instance", "jsonb"), ("", ""), ("", ""), ("items", "jsonb"),
        ("base", "jsonb"), ("purpose", "text"), ("who", "text")), args)
    ops.show("borrador", saved)
    if saved.get("ok") is not True:
        raise Refused("la base no guardo el borrador", EXIT_BLOCKED)
    proposal = ops.read_proposal(saved["proposal_id"])
    validation = ops.validate(proposal, ops.read_world(), ops.read_catalog())
    show_validation(ops, validation)
    recorded = _record(ops, proposal, validation, who)
    ops.show("validacion", recorded)
    if recorded.get("status") != "validada":
        raise Refused(f"la propuesta {saved['proposal_id']} quedo en borrador con bloqueos", EXIT_BLOCKED)
    return saved, recorded


def _find_flow(world: Mapping[str, Any], ref: str) -> Mapping[str, Any]:
    match = _FLOW.fullmatch(ref)
    if not match:
        raise Refused("el flujo va como <producto>/<flujo>", EXIT_USAGE)
    for flow in world["store"]["flows"]:
        if (flow["product_ref"], flow["flow_key"]) == match.groups():
            return flow
    raise Refused(f"no hay un flujo {ref} en esta instancia")


def cmd_estado_o_version(ops: Ops, args: argparse.Namespace) -> int:
    """``volver``, ``prender`` y ``apagar``: la propuesta y su sí en un comando (V1#16)."""
    ops.check_approver(args.quien)
    world = ops.read_world()
    flow = _find_flow(world, args.flujo)
    item: dict[str, Any] = {"producto": flow["product_ref"], "flujo": flow["flow_key"],
                            "flow_id": flow["flow_id"], "tipo": args.comando}
    if args.comando == "volver":
        if str(args.version) not in flow["versions"] or args.version == flow["active_version"]:
            raise Refused("la version de destino tiene que existir y no ser la activa")
        item.update(version=args.version, en_curso="seguir")
    draft_base = {flow["flow_id"]: {"active_version": flow["active_version"]}}
    saved, _ = _save_and_validate(ops, [item], draft_base, args.quien, args.motivo)
    return _publish(ops, saved["proposal_id"], args.quien, args.sin_simulacion)


def cmd_proponer(ops: Ops, args: argparse.Namespace) -> int:
    ops.check_approver(args.quien)
    try:
        with open(args.archivo, encoding="utf-8") as handle:
            items = json.load(handle)
    except (OSError, ValueError) as error:
        raise Refused("no se pudo leer el archivo de items", EXIT_USAGE) from error
    world = ops.read_world()
    code, normalized = ops.module("normalizar", {**world, "items": items, "catalog": ops.read_catalog()})
    if code != 0:
        show_blocks(ops, normalized["result"]["blocks"])
        raise Refused("los items tienen bloqueos: no se guardo nada", EXIT_BLOCKED)
    saved, recorded = _save_and_validate(ops, normalized["items"], normalized["draft_base"], args.quien, args.motivo)
    ops.say(f"para publicarla: publicar {saved['proposal_id']} --quien {args.quien}")
    return EXIT_OK


def cmd_pausar(ops: Ops, args: argparse.Namespace) -> int:
    ops.check_approver(args.quien)
    flow = _find_flow(ops.read_world(), args.flujo)
    generation = flow["generation"]
    ops.say(f"{args.flujo}: {flow['state']}, version {flow['active_version']}, generacion {generation}")
    ops.confirm(f"pausar {args.flujo}")
    params = {"tenant": ops.config.tenant, "ally": ops.config.ally, "product": flow["product_ref"],
              "flow": flow["flow_key"], "generation": generation, "who": args.quien, "reason": args.motivo}
    paused = ops.sql_json(INSTANCE_ARGS + _call(
        "operator_pause_flow_v1", ("instance", "jsonb"), ("product", "text"), ("flow", "text"),
        ("generation", "bigint"), ("who", "text"), ("reason", "text")), params)
    ops.show("pausa", paused)
    return EXIT_OK if paused.get("ok") is True else EXIT_BLOCKED


def cmd_registrar(ops: Ops, args: argparse.Namespace) -> int:
    """Registra un flujo nuevo en el almacen: queda apagado y sin version (operator_register_flow_v1).

    Despues va su v1 con ``proponer`` (una ``version`` y un ``prender`` en la misma propuesta).
    """
    ops.check_approver(args.quien)
    match = _FLOW.fullmatch(args.flujo)
    if not match:
        raise Refused("el flujo va como <producto>/<flujo>", EXIT_USAGE)
    world = ops.read_world()
    product, key = match.groups()
    if product not in world["instance"]["products"]:
        raise Refused(f"el producto {product} no tiene un binding activo en esta instancia")
    for flow in world["store"]["flows"]:
        if (flow["product_ref"], flow["flow_key"]) == (product, key):
            raise Refused(f"{args.flujo} ya esta registrado: {flow['flow_id']}")
    ops.say(f"{args.flujo}: se registra apagado y sin version; el almacen no lo ejecuta ni frena nada")
    ops.confirm(f"registrar {args.flujo}")
    params = {"tenant": ops.config.tenant, "ally": ops.config.ally, "product": product, "flow": key,
              "who": args.quien, "reason": args.motivo}
    registered = ops.sql_json(INSTANCE_ARGS + _call(
        "operator_register_flow_v1", ("instance", "jsonb"), ("product", "text"), ("flow", "text"),
        ("who", "text"), ("reason", "text")), params)
    ops.show("registro", registered)
    return EXIT_OK if registered.get("ok") is True else EXIT_BLOCKED


def cmd_ruta(ops: Ops, args: argparse.Namespace) -> int:
    """Crea la ruta de un flujo en ``legado`` (operator_create_flow_route_v1, contrato flow-engine-v1 §3).

    Desde ahi, la guarda del legado lee el estado del flujo en el almacen: pausarlo
    o apagarlo aca frena lo que manda el legado. Por eso el flujo tiene que estar
    prendido: con una ruta sobre un flujo apagado, el legado se frena al instante.
    """
    ops.check_approver(args.quien)
    if args.tipo not in ROUTE_KINDS:
        raise Refused(f"--tipo va como {', '.join(ROUTE_KINDS)}", EXIT_USAGE)
    flow = _find_flow(ops.read_world(), args.flujo)
    if flow["state"] != "prendido" or flow["active_version"] is None:
        raise Refused(f"{args.flujo} esta {flow['state']} (version {flow['active_version']}): con la ruta, el legado "
                      "se frenaria al instante; primero publica su version prendida")
    ops.say(f"{args.flujo}: prendido en la version {flow['active_version']}")
    ops.say(f"la ruta va en legado ({args.tipo}, {args.scope}): el legado sigue mandando lo mismo, pero desde ahora "
            f"pausar o apagar {args.flujo} en el almacen frena al legado")
    ops.confirm(f"crear la ruta de {args.flujo}")
    params = {"tenant": ops.config.tenant, "ally": ops.config.ally, "product": flow["product_ref"],
              "flow": flow["flow_key"], "kind": args.tipo, "scope": args.scope, "who": args.quien,
              "reason": args.motivo}
    created = ops.sql_json(INSTANCE_ARGS + _call(
        "operator_create_flow_route_v1", ("instance", "jsonb"), ("product", "text"), ("flow", "text"),
        ("kind", "text"), ("scope", "text"), ("who", "text"), ("reason", "text")), params)
    ops.show("ruta", created)
    return EXIT_OK if created.get("ok") is True else EXIT_BLOCKED


def cmd_mover(ops: Ops, args: argparse.Namespace) -> int:
    """Mueve la ruta de un flujo entre ``legado`` y ``motor`` (operator_route_flow_v1, flow-engine-v1 §3.2).

    A ``motor`` arma la revalidacion con el validador de la imagen fijada (``bridge.flow_route_revalidation``)
    sobre la version activa, y no pide el codigo si tiene bloqueos. A ``legado`` no la lleva: la base exige el
    scope del legado armado. En los dos sentidos, lo en curso no se mueve: lo que arranco el legado termina en
    el legado y lo que arranco el motor termina en el motor. Es tambien la vuelta atras de la T5: apagar
    ``FLOW_ENGINE_ENABLED`` no saca la ruta de ``motor``.
    """
    ops.check_approver(args.quien)
    if args.ejecutor not in EXECUTORS:
        raise Refused(f"el destino va como {' o '.join(EXECUTORS)}", EXIT_USAGE)
    world = ops.read_world()
    flow = _find_flow(world, args.flujo)
    params = {"tenant": ops.config.tenant, "ally": ops.config.ally, "product": flow["product_ref"],
              "flow": flow["flow_key"]}
    route = ops.sql_json(SQL_ROUTE, params, read_only=True)
    if not isinstance(route, dict):
        raise Refused(f"{args.flujo} no tiene ruta: primero va ``ruta`` (la crea en legado)")
    if route.get("active_version") != flow["active_version"]:
        raise Refused("la version activa cambio entre las dos lecturas: volve a correr el comando")
    ops.say(f"{args.flujo}: {flow['state']}, version {flow['active_version']}, generacion del flujo {flow['generation']}")
    ops.show("ruta hoy", {k: route.get(k) for k in ("executor", "generation", "legacy_kind", "legacy_scope_key",
                                                     "legacy_runtime_state", "legacy_scope_version")})
    ops.show("en_curso", {"legado": route.get("en_curso_legado"), "motor": route.get("en_curso_motor")})
    if route["executor"] == args.ejecutor:
        ops.say(f"la ruta ya esta en {args.ejecutor}: no hay nada que mover")
        return EXIT_OK
    ops.say(f"la ruta pasa de {route['executor']} a {args.ejecutor} (generacion {route['generation']} -> "
            f"{route['generation'] + 1}). Lo en curso no se mueve: cada caso termina en el camino que lo arranco; "
            f"los carritos nuevos los arranca {args.ejecutor}")
    revalidation = None
    if args.ejecutor == "motor":
        if flow["state"] == "apagado" or flow["active_version"] is None:
            raise Refused(f"{args.flujo} esta apagado: la base no mueve a motor un flujo apagado")
        if route.get("kind_supported") is not True:
            raise Refused(f"el motor de esta base no ejecuta {route.get('legacy_kind')}: la base no mueve esa ruta a motor")
        if route.get("person_cap_present") is True:
            raise Refused("la instancia tiene tope por persona (pilot_proactive_contact_caps): la base no mueve a motor")
        catalog = ops.read_catalog()
        if catalog is None:
            raise Refused("no se pudo leer el catalogo de plantillas: no se arma la revalidacion")
        payload = {**world, "catalog": catalog, "flow": {
            "product_ref": flow["product_ref"], "flow_key": flow["flow_key"], "legacy_kind": route["legacy_kind"],
            "definition_sha256": route["definition_sha256"]}}
        _, out = ops.module("revalidar", payload, name=ROUTE_MODULE)
        revalidation = out.get("revalidation")
        if not isinstance(revalidation, dict):
            raise Refused(f"el validador no devolvio la revalidacion: {out.get('reason_code', '?')}")
        ops.show("revalidacion", {k: revalidation.get(k) for k in ("version", "rules_version", "capabilities",
                                                                    "blocks", "validator")})
        ops.show("advertencias", [(w.get("code"), w.get("path")) for w in out.get("warnings", [])])
        if out.get("ok") is not True or revalidation.get("blocks") != []:
            ops.show("bloqueos", [(b.get("code"), b.get("path")) for b in out.get("blocks_detail", [])])
            raise Refused("la version activa tiene bloqueos con el motor: no se mueve", EXIT_BLOCKED)
        if route.get("legacy_kind") == "carrito":
            # E-165 (flow-engine-v2 2.8.0, seccion 20): el motor arranca sin A1 ni A2/Z, y sin ellos el bridge
            # manda este carrito al legado. La base no conoce los flags del bridge: los verifica el operador.
            ops.say("antes del codigo, verifica que /ready del bridge diga flow_engine_cart_touches: enabled (A1 con "
                    "cupon y A2/Z prendidos): con disabled, el bridge manda cada carrito al legado y MOT-001 avisa")
    elif route.get("legacy_runtime_state") != "armed":
        raise Refused(f"el scope {route.get('legacy_scope_key')} no esta armado: la base no vuelve la ruta a legado "
                      "(armalo con piloto.sh)")
    else:
        # La base no conoce la version del scope que tiene el bridge (flow-engine-v1 3.2): la verifica el operador.
        ops.say(f"antes del codigo, verifica que el bridge corre el scope {route.get('legacy_scope_key')} en la version "
                f"{route.get('legacy_scope_version')} (piloto.sh estado): con otra, el legado pierde los casos nuevos")
    ops.confirm(f"mover la ruta de {args.flujo} a {args.ejecutor}")
    moved = ops.sql_json(INSTANCE_ARGS + _call(
        "operator_route_flow_v1", ("instance", "jsonb"), ("product", "text"), ("flow", "text"),
        ("executor", "text"), ("generation", "bigint"), ("who", "text"), ("reason", "text"),
        ("revalidation", "jsonb")), {**params, "executor": args.ejecutor, "generation": route["generation"],
                                     "who": args.quien, "reason": args.motivo, "revalidation": revalidation})
    ops.show("ruta", moved)
    if moved.get("ok") is not True or moved.get("unchanged") is True:
        return EXIT_BLOCKED
    ops.say("despues (la ruta ya se movio; si esta lectura falla, no la vuelvas a mover):")
    try:
        cmd_estado(ops, argparse.Namespace())
    except Refused as refused:
        ops.say(f"no se pudo leer el estado despues: {refused}")
    return EXIT_OK


def cmd_cohorte(ops: Ops, args: argparse.Namespace) -> int:
    """Agrega o saca un contacto de la cohorte de prueba de un flujo nativo (flow-engine-v2 §7.3).

    El telefono se lee de la terminal sin eco y va a la base por ``_args``: no se imprime, no queda en
    el log y la respuesta trae solo cuantos miembros tiene la cohorte.
    """
    ops.check_approver(args.quien)
    if args.accion not in ("agregar", "sacar"):
        raise Refused("la accion es agregar o sacar", EXIT_USAGE)
    flow = _find_flow(ops.read_world(), args.flujo)
    if flow.get("native") is not True:
        raise Refused(f"{args.flujo} no es un flujo nativo: la cohorte de un flujo del legado vive en su scope")
    ops.say(f"{args.flujo}: {flow['state']}, version {flow['active_version']}")
    phone = ops.terminal.secret("Telefono del contacto (no se muestra): ")
    if not re.fullmatch(r"\+?[0-9 ()-]{8,24}", phone or ""):
        raise Refused("eso no tiene forma de telefono: no se escribio nada", EXIT_USAGE)
    ops.confirm(f"{args.accion} un contacto en la cohorte de {args.flujo}")
    params = {"tenant": ops.config.tenant, "ally": ops.config.ally, "product": flow["product_ref"],
              "flow": flow["flow_key"], "action": args.accion, "phone": phone, "who": args.quien,
              "reason": args.motivo}
    changed = ops.sql_json(INSTANCE_ARGS + _call(
        "operator_flow_cohort_v1", ("instance", "jsonb"), ("product", "text"), ("flow", "text"),
        ("action", "text"), ("phone", "text"), ("who", "text"), ("reason", "text")), params)
    ops.show("cohorte", changed)
    return EXIT_OK if changed.get("ok") is True else EXIT_BLOCKED


def _discard(ops: Ops, proposal_id: str, who: str, reason: str) -> dict[str, Any]:
    params = {"tenant": ops.config.tenant, "ally": ops.config.ally, "id": proposal_id, "who": who,
              "reason": reason}
    return ops.sql_json(INSTANCE_ARGS + _call(
        "operator_discard_flow_change_v1", ("instance", "jsonb"), ("id", "uuid"), ("who", "text"),
        ("reason", "text")), params)


def cmd_descartar(ops: Ops, args: argparse.Namespace) -> int:
    ops.check_approver(args.quien)
    if args.todo_del_agente:
        rows = ops.sql_json(SQL_OPEN, {"tenant": ops.config.tenant, "ally": ops.config.ally}, read_only=True)
        targets = [row["id"] for row in rows if row["requested_by_kind"] == "automation_expert"]
        if not targets:
            ops.say("no hay propuestas abiertas del Automation Expert")
            return EXIT_OK
        ops.show("se descartan", targets)
    else:
        if args.propuesta is None:
            raise Refused("falta la propuesta (o --todo-del-agente)", EXIT_USAGE)
        targets = [ops.read_proposal(args.propuesta)["id"]]
    ops.confirm(f"descartar {len(targets)} propuesta(s)")
    worst = EXIT_OK
    for proposal_id in targets:
        result = _discard(ops, proposal_id, args.quien, args.motivo)
        ops.show(proposal_id, result)
        if result.get("ok") is not True:
            worst = EXIT_BLOCKED
    return worst


def _require_uuid(value: str) -> None:
    if not _UUID.fullmatch(value or ""):
        raise Refused("la propuesta va con su id (uuid)", EXIT_USAGE)


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="flow_change_operator", description=__doc__.split("\n\n")[0])
    sub = root.add_subparsers(dest="comando", required=True)

    def writer(name: str) -> argparse.ArgumentParser:
        command = sub.add_parser(name)
        command.add_argument("--quien", required=True)
        return command

    sub.add_parser("estado")
    sub.add_parser("listar")
    sub.add_parser("ver").add_argument("propuesta")
    command = writer("proponer")
    command.add_argument("--archivo", required=True)
    command.add_argument("--motivo", required=True)
    writer("validar").add_argument("propuesta")
    command = writer("publicar")
    command.add_argument("propuesta")
    command.add_argument("--sin-simulacion", action="store_true")
    for name in ("volver", "prender", "apagar"):
        command = writer(name)
        command.add_argument("flujo")
        if name == "volver":
            command.add_argument("version", type=int)
        command.add_argument("--motivo", required=True)
        command.add_argument("--sin-simulacion", action="store_true")
    command = writer("pausar")
    command.add_argument("flujo")
    command.add_argument("--motivo", required=True)
    command = writer("registrar")
    command.add_argument("flujo")
    command.add_argument("--motivo", required=True)
    command = writer("ruta")
    command.add_argument("flujo")
    command.add_argument("--tipo", required=True)
    command.add_argument("--scope", required=True)
    command.add_argument("--motivo", required=True)
    command = writer("mover")
    command.add_argument("flujo")
    command.add_argument("ejecutor")
    command.add_argument("--motivo", required=True)
    command = writer("cohorte")
    command.add_argument("flujo")
    command.add_argument("accion")
    command.add_argument("--motivo", required=True)
    command = writer("descartar")
    command.add_argument("propuesta", nargs="?")
    command.add_argument("--todo-del-agente", action="store_true")
    command.add_argument("--motivo", required=True)
    return root


COMMANDS: dict[str, Callable[[Ops, argparse.Namespace], int]] = {
    "estado": cmd_estado, "listar": cmd_listar, "ver": cmd_ver, "proponer": cmd_proponer,
    "validar": cmd_validar, "publicar": cmd_publicar, "volver": cmd_estado_o_version,
    "prender": cmd_estado_o_version, "apagar": cmd_estado_o_version, "pausar": cmd_pausar,
    "descartar": cmd_descartar, "registrar": cmd_registrar, "ruta": cmd_ruta,
    "mover": cmd_mover, "cohorte": cmd_cohorte,
}


def main(argv: Sequence[str] | None = None, *, env: Mapping[str, str] | None = None,
         ops: Ops | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if ops is None:
            ops = Ops(Config.from_env(os.environ if env is None else env))
        return COMMANDS[args.comando](ops, args)
    except Refused as refused:
        (ops.out if ops is not None else sys.stdout).write(f"no: {refused}\n")
        return refused.code


if __name__ == "__main__":
    raise SystemExit(main())
