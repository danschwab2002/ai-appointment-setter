# instance-offer-additions-v1

Versión 1.3.0. Encargos E-684 (G1-06 E2, el almacén y la propuesta), E-685 (G1-06 E3, la capa en el bridge, §8), E-686 (G1-06 E4, aprobar desde la página, §9) y E-688 (G1-06 E5 y E6, retirar, los scripts con la capa y la guía del AE, §10) del plan de ofertas sumadas por el AE.

## 1. Qué es

Es el almacén y la propuesta de una **oferta nueva de Hotmart** para un producto que la instancia ya tiene. El Automation Expert (AE) la propone y la valida. Sumarla, descartarla y retirarla lo hace un aprobador en la página `/flow-approval/o/<addition_id>`.

Desde la 1.2.0 la página existe (§9) y suma o descarta. Desde la 1.3.0 también retira una publicada («Retirar», §10), y `add_instance_offers.py` y `publish_inbox_binding_version.py` cuentan las sumadas.

Desde la 1.1.0, con el flag prendido, el bridge lee las sumadas publicadas con `resolve_commercial_ally_runtime_binding_v2` y las suma a las ofertas que acepta (§8). Con el flag apagado nada lee la tabla.

## 2. El flag

`AGENT_OFFER_ADDITIONS_ENABLED`: apagado por defecto y portable.

Para prenderlo hacen falta:

- `HOTMART_CATALOG_READ_ENABLED`, con las credenciales de la API de Hotmart;
- `AUTOMATION_EXPERT_CHANGE_ENABLED`;
- `FLOW_APPROVAL_ENABLED`;
- un manifiesto de instancia (`INSTANCE_MANIFEST_PATH`).

Si falta cualquiera, el bridge no arranca.

Con el flag apagado, las rutas no existen (404 genérico) y el plugin contesta `offers_not_enabled`. La base no se toca: es el comportamiento de hoy, byte por byte.

## 3. La base

La migración `20261210100000_instance_offer_additions_v1.sql` crea dos tablas:

- `instance_offer_additions`, con filas permanentes;
- `instance_offer_addition_events`, de solo agregar.

Las dos tienen RLS y ningún grant a la API.

### Estados

```
borrador ─▶ validada ─▶ publicada ─▶ retirada
   │           │  ╲
   ▼           ▼   ▶ vencida (24 h sin aprobar, al tocarla)
descartada  borrador (al rehacerla) · descartada
```

- **Desde `validada`** el contenido queda congelado. La huella (`fingerprint`, sha256 sobre el contenido) la calcula la base.
- **Desde `publicada`** queda congelada también la aprobación.
- **Unicidad entre las filas vivas** (`borrador`, `validada` y `publicada`): no se repiten el código de la oferta, el par `(site, landing_id)` ni el par `(page_host, page_path)`.
- **Tope:** 5 abiertas por instancia (`instance_offer_open_limit`).

### RPC

Las RPC del AE son `security definer` y solo las puede ejecutar el rol `automation_expert_change`:

| RPC | Qué hace |
| --- | --- |
| `save_instance_offer_addition_draft_v1` | Guarda o rehace el borrador. |
| `record_instance_offer_addition_validation_v1` | Graba la validación con el contrato, la versión de las reglas y la huella de la lectura de Hotmart. Si la huella no es la del borrador, devuelve `instance_offer_reading_changed`. |
| `get_instance_offer_addition_v1` | Lee una oferta. |
| `list_instance_offer_additions_v1` | Lista las ofertas. Trae además `taken`: las filas vivas, para revisar choques. |

`resolve_commercial_ally_runtime_binding_v2(tenant, ally, binding_version)` es solo para `service_role`. Devuelve el binding activo, igual que la v1, y además `sumadas`: las ofertas publicadas de ese binding, en el orden en que se aprobaron.

## 4. Rutas del bridge

Todas van bajo `/internal/automation-expert/v1/offer-additions` y usan el token del AE.

| Ruta | Qué hace |
| --- | --- |
| `POST /` | Recibe `{offer, purpose, requested_by, addition_id?, revision?}`. Relee Hotmart, aplica las reglas y guarda el borrador (201). |
| `POST /{id}/validate` | Recibe `{revision, requested_by}`. Relee Hotmart y el manifiesto, aplica de nuevo las reglas y graba la validación. Si queda `validada`, devuelve `approval_url`. |
| `GET /?estado=abiertas\|todas&limit=` | Lista las ofertas. |
| `GET /{id}` | Lee una oferta. |

En el `offer` entran solo `producto?`, `codigo_oferta`, `url` y `origen` (`pauta`, `organico` u `otro`).

**Precio, moneda, nombre y modo de pago salen siempre de la lectura de Hotmart.** El modelo nunca los manda: si los manda, la ruta los rechaza como claves desconocidas.

La URL tiene que ser https, sin puerto, sin query y sin fragmento. El `landing_id` se deriva de los segmentos del path unidos con `-`, y el `site` se toma del manifiesto.

Con bloqueos, la ruta contesta 422 `offer_addition_blocked` con `blocks` y `warnings`, y no guarda nada.

## 5. Reglas (versión 1)

### Bloquean

| Código | Cuándo |
| --- | --- |
| `oferta_no_esta_en_hotmart` | El código no aparece en el producto de Hotmart. |
| `oferta_ya_declarada` | La oferta ya está en el manifiesto de la instancia. |
| `oferta_ya_sumada` | La oferta ya está viva en la tabla. |
| `oferta_no_sumable` | La oferta está en `ofertas_no_sumables` del manifiesto. |
| `moneda_distinta_del_producto` | La moneda no es la de la oferta principal del producto. |
| `modo_de_pago_no_unico` | El modo de pago no es `PAY_IN_FULL` ni `UNIQUE_PAYMENT`, o falta. |
| `precio_invalido` | El precio es cero, negativo o no se puede leer. |
| `tope_de_ofertas` | Ya hay 16 ofertas adicionales, sumando las declaradas y las vivas. |
| `pagina_en_otro_dominio` | El host no es de un dominio que la instancia ya usa. |
| `pagina_en_dominio_ambiguo` | El host es de más de un `site`. |
| `landing_no_derivable` | El path no da un `landing_id`. |
| `pagina_ya_usada` | La página ya la usa otra oferta, del manifiesto o de la tabla. |
| `landing_ya_usada` | El par `(site, landing_id)` ya está usado. |

Al validar se suman dos bloqueos más:

- `lectura_de_hotmart_cambio`: cambió la huella de la lectura de Hotmart.
- `instancia_cambio`: cambió el producto, el funnel, el binding, el site o la landing.

En los dos casos, el borrador se rehace con `propose_offer`.

### Avisan, sin frenar

| Código | Cuándo |
| --- | --- |
| `precio_distinto_del_producto` | El precio no es el del producto. Fuera de una campaña con su propio precio, el agente comercial no lo puede decir. |
| `producto_no_activo_en_hotmart` | El producto no figura activo en Hotmart. |
| `ofertas_no_sumables_sin_declarar` | El manifiesto no declara `ofertas_no_sumables`. |

Contra los fixtures reales de ATT1 (`hotmart_api_*_att1_20261210.json` y `instances/att1-85a2d1f-20261203`):

| Oferta | Resultado |
| --- | --- |
| `q9ll2c9p` (MXN) | Bloquea por moneda. |
| `42urk6fc` (67 USD) | Avisa por precio. |
| `83utgyow` | Bloquea por no sumable. |
| Una oferta declarada | Bloquea. |
| `si2c5i2i` | Pasa. |

## 6. Códigos de error

| Origen | Códigos |
| --- | --- |
| Entrada | `invalid_body`, `invalid_query`, `identifier_not_allowed`, `offer_invalid`, `producto_invalid`, `producto_desconocido`, `invalid_offer_addition_id` |
| Lectura de Hotmart | `hotmart_product_not_found`, `hotmart_read_rejected`, `hotmart_read_unavailable` |
| Base | `instance_offer_not_found`, `instance_offer_open_limit`, `instance_offer_revision_limit`, `instance_offer_validation_limit`, `instance_offer_revision_mismatch`, `instance_offer_not_draft`, `instance_offer_expired`, `instance_offer_code_is_immutable`, `instance_offer_code_taken`, `instance_offer_landing_taken`, `instance_offer_page_taken`, `instance_offer_reading_changed` |
| Bridge | `automation_expert_change_busy`, `automation_expert_change_unavailable` |

## 7. Herramientas del AE

Viven en el plugin `automation-expert-change` 0.19.0:

- `propose_offer`
- `validate_offer`: si la oferta queda validada sin bloqueos, postea el botón «Revisar y aprobar» a `/flow-approval/o/<id>`, por el mismo canal que el botón de flujos.
- `get_offer`
- `list_offers`

El AE no tiene herramienta para sumar, descartar ni retirar una oferta. Desde la 1.3.0 su guía es la skill `ofertas/sumar-una-oferta` (§10).

## 8. La capa en el bridge (1.1.0, E-685)

Solo con `AGENT_OFFER_ADDITIONS_ENABLED` (el mismo flag de §2). Apagado, el bridge lee el binding con la v1 de siempre y `CommercialAllyConfig` no lleva capa: el comportamiento es el de antes, byte a byte. Por eso, con el flag apagado y una sumada publicada en la base, la fila ya no coincide con el manifiesto y `/ready` da 503 `commercial_ally_binding_unavailable`, como cualquier diferencia entre la base y el manifiesto.

### La regla

El binding de la base es el que arma el manifiesto más las sumadas publicadas, al final y en el orden en que se aprobaron. Una sumada cuyo código el manifiesto ya declara está **absorbida**: el bridge la ignora. Si el manifiesto la declara al final y en el mismo orden, lo esperado no cambia; si la declara en otro lugar o con otra landing, la comparación falla y `/ready` da 503.

### La lectura

`SupabaseClient.resolve_commercial_ally_runtime_binding_v2(config)`, por cada producto de la instancia:

1. llama a la RPC v2 con el `tenant_ref`, el `funnel_ref` y el `binding_version` del producto;
2. arma lo esperado: el binding del manifiesto sin la capa, más las sumadas no absorbidas al final de `additional_offer_codes` y `additional_offer_landings`;
3. lo compara campo por campo con la fila, igual que la v1 (`resolved != expected`);
4. si coincide, devuelve la fila y esas sumadas, y el bridge las deja en la capa.

Los errores son los de la v1: `commercial_ally_runtime_binding_resolve_not_active`, `_invalid_shape`, `_invalid_json`, `_invalid_row` (también para una sumada con otra forma o un código repetido) y `_config_drift`. Si la lectura falla o no coincide, la capa queda como estaba.

### La capa

`OfferOverlay` (`bridge/commercial_ally.py`) es un objeto compartido con, por `funnel_ref`, las landings de las sumadas no absorbidas. `CommercialAllyConfig` tiene el campo `overlay` (por defecto `None`) con `compare=False` y `repr=False`: no entra en la comparación con la base, en el hash ni en el log, y no se lee de ningún manifiesto ni fila. Con el flag, `create_app` cuelga la misma capa del binding principal y de cada producto de `[[productos]]` antes de que nada lea la configuración.

`accepted_offer_codes` devuelve `(offer_code, *additional_offer_codes, *overlay.codes(funnel_ref))`. Por esa propiedad pasan la admisión del webhook de Hotmart (carrito, cancelación, boleto), la ruta por producto (`for_hotmart`), las ofertas huérfanas y el destinatario del despacho.

`offer_landings` y `offer_landing()` **no** suman la capa: un formulario en la landing de una sumada sigue dando `422 ghl_landing_unknown`. Las sumadas no tienen formulario.

### Cuándo se refresca

- Al arrancar, antes de los workers. Si la base no contesta, la capa queda vacía (lo del manifiesto) y se reintenta. Con la proyección de Slack, el arranque además exige la lectura, como con la v1.
- En cada `/ready`, con la misma lectura que decide el 503. Con el flag, `/ready` suma `"offer_additions": "sumadas:<n>"`.
- Cada 60 segundos.
- En el acto, con `app.state.offer_overlay_refresher.refresh()`. Lo llama la página de aprobación (E4) después de publicar o retirar.

### Campañas del AE

Con el flag, `CampaignContext.offer_overlay` lleva la capa:

- `effective_offer_codes_of_product(manifest, overlay, producto)` reemplaza a `manifest.offer_codes_of_product` en la validación de la oferta de una campaña. Así `campaign_offer_unknown` deja pasar una sumada del producto.
- `effective_offers(manifest, overlay)` reemplaza a `declared_offers` en la entrada por oferta (`agent_campaign_entries`). La entrada reconoce la sumada y su landing.

Una sumada nunca es la oferta por defecto. Los segmentos del manifiesto (`[[campanas]]`) no cambian: tienen que declarar la oferta en el repo.

La guarda de precio tampoco cambia. No suma el precio de una sumada fuera de una campaña que lo traiga.

## 9. Aprobar desde la página (1.2.0, E-686)

### La escritura, una sola copia

La migración `20261210200000_instance_offer_publish_v1.sql` crea `public._append_instance_offers(plan jsonb, actor text)`. Es el cuerpo que antes escribía `scripts/add_instance_offers.py`, sin cambios de semántica: valida el plan contra la base, agrega al final del binding, suma los códigos a cada scope del piloto en su versión, deja los controles con su generación y suma la fila del catálogo. El catálogo queda con `approved_by = 'add-offers:' || actor`. Es interna: sin `execute` para la API ni para `service_role`.

`add_instance_offers.py` ahora llama a esa función. Sin la migración, sale con `add_offer_function_missing` y no escribe. El plan, el seco y `--verificar` no cambian.

### RPC de la página

Son `security definer`. Solo las ejecuta `flow_change_approver`, con la sesión viva de la página. El actor sale de la sesión, nunca del cuerpo.

| RPC | Qué hace |
| --- | --- |
| `approver_get_instance_offer_v1(instance, session_hash, id)` | Lee la oferta. |
| `approver_publish_instance_offer_v1(instance, session_hash, id, fingerprint, plan)` | Suma la oferta. |
| `approver_discard_instance_offer_v1(instance, session_hash, id, reason)` | Descarta una en borrador o validada. |
| `approver_retire_instance_offer_v1(instance, session_hash, id, reason, plan)` | Retira una publicada. La llama el botón «Retirar» (1.3.0, §10). |

Publicar:

- Exige la fila `validada`, sin vencer, y la huella que vio la página.
- Valida el plan contra la fila: un solo ítem, la misma oferta y landing, y las listas nuevas iguales a las viejas más esta oferta.
- Llama a `_append_instance_offers` con el actor `slack:<user>`.
- Es idempotente: la segunda vez devuelve `ok: true, replayed: true, reason_code: "ya_publicada"` y no escribe.
- Si las listas viejas ya no son las del binding, devuelve `add_offer_binding_changed` y no escribe nada. Queda un evento `instance_offer_publish_refused`.

Retirar saca el código del binding, si las listas son las que vio el plan. Los scopes del piloto y el catálogo quedan como están: inertes sin el binding.

### La página

`GET /flow-approval/o/<id>` muestra la oferta en lenguaje de negocio:

- producto, oferta, precio y moneda, y cuándo se leyó de Hotmart;
- la página donde se vende;
- qué cambia para un lead si se aprueba;
- los avisos.

Tiene dos botones: «Aprobar y sumar» (solo si está validada) y «Descartar». Usa la misma lista de aprobadores, el mismo CSRF y el mismo PRG que las otras páginas.

Aprobar, en orden:

1. Relee la fila y compara la huella. Si es otra: `instance_offer_fingerprint_mismatch`.
2. Relee Hotmart. Si la oferta cambió o Hotmart no contesta, frena: `oferta_cambio_en_hotmart` o `hotmart_no_contesta`.
3. Arma el plan como `build_plan` del script, desde el binding activo (`resolve_commercial_ally_runtime_binding_v2`). Si la versión del binding no es la de la fila: `instance_offer_binding_not_active`. Si la base no contesta: `binding_no_cierra`.
4. Llama a la RPC.
5. Refresca la capa (§8) en el acto.
6. Avisa en el canal con OPS-005 `oferta_sumada`.

Con el flag apagado, o sin la capa o sin Supabase, la ruta no existe (404).

### Códigos nuevos

`instance_offer_fingerprint_invalid`, `instance_offer_fingerprint_mismatch`, `instance_offer_not_validated`, `instance_offer_not_published`, `instance_offer_final`, `instance_offer_plan_invalid`, `instance_offer_binding_not_active`, `add_offer_binding_changed` y los demás `add_offer_*` de la escritura, `oferta_cambio_en_hotmart`, `hotmart_no_contesta`, `binding_no_cierra`.

## 10. Retirar, los scripts con la capa y la guía del AE (1.3.0, E-688)

Sin migración: la RPC de retirar es de la 1.2.0. Todo detrás de `AGENT_OFFER_ADDITIONS_ENABLED`; apagado, la ruta nueva no existe (404) y los scripts, en una base sin la tabla, hacen lo de antes.

### «Retirar» en la página

`POST /flow-approval/o/<id>/retire`, con la sesión, el CSRF y el PRG de siempre y un `motivo` opcional (sin motivo: «retirada desde la pagina de aprobacion»). La página muestra el botón solo en una `publicada`, con qué cambia para un lead: la instancia deja de aceptar la oferta (una compra no recibe la bienvenida; un carrito o un pago rechazado de esa oferta no entra a la recuperación) y se puede volver a sumar.

En orden:

1. Relee la fila. `retirada`: `ya_retirada`. Otro estado que no sea `publicada`: `instance_offer_not_published`.
2. Si la versión del binding no es la de la fila: `instance_offer_binding_not_active`.
3. **Si el manifiesto declara la oferta (absorbida), frena:** `oferta_declarada_en_el_manifiesto`. Sacarla de la fila dejaría la base distinta del manifiesto y el `/ready` en 503; esa se saca con un PR al repo de la instancia.
4. Relee el binding con la v2 (`binding_no_cierra` si falla) y exige que la oferta esté en sus listas (`oferta_no_esta_en_el_binding` si no).
5. Llama a `approver_retire_instance_offer_v1` con `retire_plan` (las listas leídas y las mismas sin la oferta).
6. Refresca la capa en el acto y avisa en el canal con OPS-003 `oferta_retirada`.

**No relee Hotmart:** retirar tiene que poder hacerse aunque Hotmart no conteste.

Volver a sumar una oferta retirada es una propuesta nueva (otra fila), con el mismo camino. La escritura (`_append_instance_offers`) encuentra el scope de intención, la fila del catálogo y los scopes del piloto que quedaron de la vez anterior y no los duplica: solo vuelve el código al final de la fila del binding.

### Los scripts con la capa

**`add_instance_offers.py`.** Si la base tiene `resolve_commercial_ally_runtime_binding_v2`, lee con ella las sumadas publicadas de cada binding pedido (si no, `\if` de psql elige la lectura sin sumadas). Lo esperado antes es el manifiesto nuevo sin las ofertas pedidas **más las sumadas que el manifiesto no declara, al final**; las listas nuevas las dejan al final, detrás de las ofertas nuevas; la predicción del `/ready` es la del bridge con la capa (`expected_with_additions`). De cada sumada:

| Estado | Cuándo |
| --- | --- |
| de la página | El manifiesto no la declara: la cuenta la capa. |
| absorbida | El manifiesto la declara con la misma landing y en el mismo lugar de la lista que tiene en la base. |
| choca | La declara con otra landing, en otro lugar o como oferta por defecto. |

`--verificar` imprime el estado de cada una y da NO VERIFICADO si alguna choca. Sumar con un manifiesto que choca frena sin escribir.

**`publish_inbox_binding_version.py`.** Lee las sumadas publicadas sobre los bindings activos del tenant (con `\if`, si existe la tabla). Si hay alguna, frena sin escribir salvo que `--manifiesto <instancia.toml nuevo>` las declare a todas **como las tiene la fila**: en el mismo lugar de la lista de ofertas adicionales y con la misma landing, y no como oferta por defecto. La versión nueva copia la fila con ellas, pero las sumadas quedan atadas a la versión vieja y el bridge con el manifiesto nuevo no las contaría; compara la fila con el manifiesto tupla por tupla y en orden, así que una sumada declarada con otra landing o en otro lugar también dejaría el `/ready` en 503. La lectura trae, de cada sumada, su `posicion` en `additional_offer_codes` de la fila y su `landing` de `additional_offer_landings`. Probado contra Postgres real en `tests/sql/followup_engine/real_postgres_inbox_binding_version.py` (ATT1 con `si2c5i2i` aprobada desde la página).

### La guía del AE

`profiles/automation-expert/skills/ofertas/sumar-una-oferta/SKILL.md`: primero `read_hotmart_offers`, después la página y el origen, `propose_offer` y `validate_offer`, cómo decir los bloqueos y avisos, en qué quedó (`list_offers`, `get_offer`) y que sumar y retirar lo hace un aprobador en la página. El plugin de lectura sirve la categoría `ofertas` con `skill_view`. `flujos/armar-una-campana` deja de decir que sumar una oferta lo hace el equipo: con `campaign_offer_unknown`, la propone con `propose_offer`.

### Códigos nuevos

`ya_retirada`, `oferta_declarada_en_el_manifiesto`, `oferta_no_esta_en_el_binding`; de la 1.2.0 se usan además `instance_offer_not_published`, `instance_offer_binding_not_active` y `binding_no_cierra`.
