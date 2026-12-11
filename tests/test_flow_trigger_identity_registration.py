"""La clave del registro es parte de la identidad del disparador (trigger_change_is_another_flow).

Hasta esta rama ``_trigger_identity`` miraba solo ``dispara.evento`` (o el ``lo_ultimo`` del silencio): una version
que convertia un primer contacto en un registro (``{evento: intencion}`` -> ``{evento: intencion, registro: <clave>}``),
o que cambiaba la clave del registro de un evento a otro, pasaba como el mismo flujo. Pero el registro es parte del
evento (own-forms-v1 D-43.8, 20261127500000): el formulario comercial no toma un flujo de registro y el envio de un
registro prueba solo los flujos con su clave. Es el criterio de ``_native_event`` (PR #574) y de la simulacion
(``uncounted_trigger``): un cambio ahi es otro flujo.

Lo que fija esta rama:

* ``trigger_change_is_another_flow`` tambien con el registro, para el operador y para el agente;
* para el agente, una sola vez: ``_scope`` no repite la clave del registro como ``native_change_other``;
* el texto que ve el equipo dice con que arranca la version publicada y con que la nueva;
* ``structural_changes`` (la pagina y la simulacion de un ``volver``, que no pasa por la identidad) sigue nombrando
  el registro.

Las definiciones son las de ATT1 de las pruebas del registro (``test_own_forms_registration_confirmation`` y
``test_flow_same_event_native``: el primer contacto nativo y la confirmacion de registro); no hay borde externo nuevo.
"""

from __future__ import annotations

import copy
from typing import Any

import pytest
from test_flow_same_event_native import (
    ATT1_EVENT,
    FIRST_CONTACT_ID,
    OTHER_EVENT,
    REGISTRATION_ID,
    _att1_live,
    _first_contact,
    _registration,
    _registration_runtime_instance,
    _world_flow,
)
from test_flow_validator import CLIENT_OK, check, draft_of, live, native_catalog, version_item, world

from bridge import flow_validator as fv
from bridge.flow_definition import FlowWorld, ProposalItem
from bridge.flow_validator import _trigger_identity, structural_changes

CODE = "trigger_change_is_another_flow"


def _written(definition: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in definition.items() if name not in ("esquema", "flujo", "producto",
                                                                               "estado")}


def _change(key: str, flow_id: str, active: dict[str, Any], draft: dict[str, Any], *, actor: str):
    """Una version de un nativo de ATT1 con el registro prendido en la cuenta."""
    flows = FlowWorld([*_att1_live(), _world_flow(key, flow_id, "cohorte", active)])
    item = ProposalItem(producto="att1", flujo=key, flow_id=flow_id, tipo="version",
                        definicion={**_written(draft), "flujo": key}, en_curso="seguir", ok_del_cliente=CLIENT_OK)
    return check([item], actor=actor, in_world=flows, catalog=native_catalog(), phase="draft",
                 instance=_registration_runtime_instance())


def _blocks(result) -> list[tuple[str, str]]:
    return [(f.code, f.definition_path) for f in result.blocks]


# ----------------------------------------------------------------- la identidad


def test_the_registration_key_is_part_of_the_identity() -> None:
    assert _trigger_identity(_first_contact()) == ("evento", "intencion", None)
    assert _trigger_identity(_registration()) == ("evento", "intencion", ATT1_EVENT)
    assert _trigger_identity(_registration()) != _trigger_identity(_registration(OTHER_EVENT))
    assert _trigger_identity({"dispara": {"silencio": {"lo_ultimo": "agente"}}}) == ("silencio", "agente", None)


# ----------------------------------------------------------------- el bloqueo


@pytest.mark.parametrize("actor", fv.ACTORS)
@pytest.mark.parametrize(("active", "draft"), [
    (_registration, lambda: _registration(OTHER_EVENT)),
    (_first_contact, _registration),
    (_registration, _first_contact),
], ids=["otra-clave", "primer-contacto-a-registro", "registro-a-primer-contacto"])
def test_another_registration_is_another_flow(actor: str, active, draft) -> None:
    result = _change("confirmacion_registro", REGISTRATION_ID, active(), draft(), actor=actor)
    blocks = _blocks(result)
    assert (CODE, "/dispara") in blocks
    # Una sola vez: el alcance del agente no la vuelve a decir como un cambio de estructura del nativo.
    assert [path for _, path in blocks if path.startswith("/dispara")] == ["/dispara"]


@pytest.mark.parametrize("actor", fv.ACTORS)
def test_the_same_registration_with_other_steps_is_the_same_flow(actor: str) -> None:
    draft = _registration()
    draft["pasos"] = copy.deepcopy(draft["pasos"])
    draft["pasos"].insert(0, {"esperar": "5m"})
    result = _change("confirmacion_registro", REGISTRATION_ID, _registration(), draft, actor=actor)
    assert CODE not in {f.code for f in result.blocks}


@pytest.mark.parametrize("actor", fv.ACTORS)
def test_a_first_contact_version_is_still_the_same_flow(actor: str) -> None:
    result = _change("primer_contacto", FIRST_CONTACT_ID, _first_contact(), _first_contact(), actor=actor)
    assert CODE not in {f.code for f in result.blocks}


# ----------------------------------------------------------------- el texto


def _reason(active: dict[str, Any], draft: dict[str, Any]) -> str:
    result = _change("confirmacion_registro", REGISTRATION_ID, active, draft, actor="automation_expert")
    [finding] = [f for f in result.blocks if f.code == CODE]
    return finding.reason


def test_the_text_says_which_registration_it_was_and_which_it_is() -> None:
    assert _reason(_registration(), _registration(OTHER_EVENT)) == (
        f"Un disparador distinto es otro flujo: la versión publicada arranca con el registro al evento {ATT1_EVENT} "
        f"y esta, con el registro al evento {OTHER_EVENT}.")


def test_the_text_says_the_form_became_a_registration() -> None:
    assert _reason(_first_contact(), _registration()) == (
        "Un disparador distinto es otro flujo: la versión publicada arranca con el formulario (el primer contacto) "
        f"y esta, con el registro al evento {ATT1_EVENT}.")


def test_the_text_of_another_event_and_another_last_speaker() -> None:
    draft = draft_of("carrito", lambda d: d["dispara"].update(evento="pago_fallido"))
    [finding] = [f for f in check([version_item(draft, "carrito")], in_world=world(live("carrito"))).blocks
                 if f.code == CODE]
    assert finding.reason == ("Un disparador distinto es otro flujo: la versión publicada arranca con el evento "
                              "carrito y esta, con el evento pago_fallido.")
    draft = draft_of("descuento", lambda d: d["dispara"]["silencio"].update(lo_ultimo="persona"))
    [finding] = [f for f in check([version_item(draft, "descuento")], in_world=world(live("descuento"))).blocks
                 if f.code == CODE]
    assert finding.reason == ("Un disparador distinto es otro flujo: la versión publicada arranca con un silencio "
                              "con lo_ultimo: agente y esta, con un silencio con lo_ultimo: persona.")


def test_a_value_without_the_schema_shape_does_not_grow_the_text() -> None:
    draft = _registration()
    draft["dispara"] = {"evento": "intencion", "registro": "x" * 500}
    reason = _reason(_registration(), draft)
    assert len(reason) < 300 and reason.endswith("….")


def test_the_catalog_text_names_the_registration() -> None:
    spec = fv.TRIGGER_CHANGE_IS_ANOTHER_FLOW
    assert "registro" in spec.reason and "registro" in spec.alternative


# ----------------------------------------------------------------- la pagina de un volver


def test_structural_changes_still_names_the_registration_for_a_rollback() -> None:
    # Un volver no pasa por la identidad: la pagina y la simulacion lo dicen como un cambio de estructura.
    assert structural_changes(_written(_registration()), _written(_registration(OTHER_EVENT))) == ("dispara/registro",)
    as_registration = _first_contact()
    as_registration["dispara"] = {"evento": "intencion", "registro": ATT1_EVENT}
    assert structural_changes(_written(_first_contact()), _written(as_registration)) == ("dispara/registro",)
