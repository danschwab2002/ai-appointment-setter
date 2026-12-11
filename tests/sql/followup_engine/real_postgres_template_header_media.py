"""The media of a template header (template-header-media-v1, G1-17 E3), on a real PostgreSQL.

The whole migration chain is applied (real_postgres_flow_store.install_schema), with the
roles of Supabase. The instance is ATT1 (binding att1 v1, inbox 11) and the template is
the one of 2026-12-10, att1_entrevista_vouch_03 (HEADER VIDEO), with the video that went
out to the buyers that day: the link of GHL, its sha256 and its bytes as measured on
2026-12-10 (tests/fixtures/header_media/ORIGEN.json, from PR #572). The second video and
the image are the other measured files of that fixture.

What it proves, in order:

1. the AE proposes the video (as the bridge saves it after downloading and measuring it);
   a second open proposal for the same template and language is refused
   (template_media_template_taken); a shape the base does not accept (an image measured
   as video/mp4, over 16 MiB, a link with %) is 22023 and writes nothing;
2. validating with a sha256 that is not the stored one gives template_media_file_changed;
   with blocks it stays borrador; clean, it is validada with the fingerprint of the base;
3. the page publishes only with the session, the fingerprint and the sha256 just
   downloaded: another sha256 is refused with its event and nothing changes; the right
   one publishes; again, ya_publicada; two publications at the same time end in one
   publicada and one ya_publicada;
4. resolve_template_header_media_v1 (service_role) gives the published one of the inbox,
   and nothing for another inbox;
5. another video for the same template (D-f): proposed while the first is published,
   validated and published, the first one is retirada with replaced_by in the same
   transaction, and there is exactly one publicada;
6. the daily check: the same sha256 keeps ok (changed false); another sha256 or a problem
   gives con_problema once (changed true, one event), then ok again; on a row that is not
   published it is refused;
7. a validada past its 24 hours is not published (template_media_expired) and is vencida;
   discard closes a borrador; retire leaves the template without media;
8. permissions: only automation_expert_change runs the four of the AE, only
   flow_change_approver the four of the page, only service_role the two of the bridge;
   nobody of the API reads the tables; without a session, 28000;
9. the content of a validada or publicada row cannot be changed, nor a final one, and
   the events are append-only;
10. applying the migration again aborts with template_header_media_already_applied.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
STORE_SPEC = importlib.util.spec_from_file_location(
    "real_postgres_flow_store", ROOT / "tests/sql/followup_engine/real_postgres_flow_store.py")
assert STORE_SPEC and STORE_SPEC.loader
store = importlib.util.module_from_spec(STORE_SPEC)
STORE_SPEC.loader.exec_module(store)

MIGRATION = ROOT / "supabase/migrations/20261211200000_template_header_media_v1.sql"
ORIGEN = json.loads((ROOT / "tests/fixtures/header_media/ORIGEN.json").read_text(encoding="utf-8"))
NINA = ORIGEN["att1_vouch_nina_mp4_head_20261210.bin"]
INSTANCE = {"tenant_ref": "lancemos", "ally_ref": "att1"}
INBOX = 11
APPROVER = "U095CHRRHBR"
SESSION = "5" * 64
REQUESTER = "U0123456789"
VALIDATOR = {"contract": "template-header-media-v1", "rules_version": 1, "product_version": "v1.52.0",
             "git_sha": "abcdef0"}
CLEAN = {"blocks": [], "warnings": []}
TEMPLATE = "att1_entrevista_vouch_03"


def video(sha256: str = NINA["sha256_del_archivo"], url: str = NINA["link"], size: int = NINA["bytes_del_archivo"],
          **changes: object) -> dict:
    media = {"inbox_id": INBOX, "template_name": TEMPLATE, "language": "es_MX", "header_format": "VIDEO",
             "media_type": "video", "url": url, "sha256": sha256, "bytes": size, "content_type": "video/mp4",
             "video_codec": "avc1", "audio_codec": "mp4a", "checked_at": "2026-12-10T21:30:00Z"}
    media.update(changes)
    return media


def seed() -> None:
    store.query("""
      set session_replication_role = replica;
      insert into public.commercial_ally_runtime_bindings (tenant_ref, funnel_ref, binding_version, status,
        ally_ref, lead_ally_name, lead_site, lead_landing_id, lead_page_host, lead_page_path, product_hotlink,
        product_name, product_price, currency, offer_code, consent_copy_version, hotmart_product_id,
        chatwoot_account_id, chatwoot_inbox_id, inbound_scope_key, inbound_scope_version)
      values ('lancemos', 'att1', 1, 'active', 'att1', 'Aliada de prueba', 'sitio', 'landing', 'prueba.example',
        '/landing', 'H00000000', 'Producto de prueba', 10, 'MXN', 'OFR11', 'copy-v1', 1011, 2, 11,
        'att1-inbound', 1);
    """)
    store.query(f"""insert into public.flow_approval_sessions
        (session_hash, tenant_ref, ally_ref, slack_team_id, slack_user_id, expires_at)
        values ({store.literal(SESSION)}, 'lancemos', 'att1', 'T0123456789', {store.literal(APPROVER)},
                now() + interval '1 hour')""")


def propose(media: dict, purpose: str = "El video de Nina para la entrevista de Vouch") -> dict:
    return store.call("save_template_header_media_draft_v1", INSTANCE, None, None, media, [], purpose, REQUESTER)


def validate(media_id: str, revision: int, sha256: str, result: dict = CLEAN) -> dict:
    return store.call("record_template_header_media_validation_v1", INSTANCE, media_id, revision, VALIDATOR,
                      result, sha256, REQUESTER)


def approver(function: str, *params: object) -> dict:
    return store.call(function, INSTANCE, SESSION, *params)


def count(sql: str) -> int:
    return int(store.query(sql))


def tables() -> str:
    return store.query("select (select count(*) from public.template_header_media) || ':' || "
                       "(select count(*) from public.template_header_media_events)")


def status(media_id: str) -> str:
    return store.query(f"select status from public.template_header_media where id = {store.literal(media_id)}")


def at_once(sql: str, times: int = 2) -> list[dict]:
    """The same call in ``times`` sessions started together; their results."""
    procs = [subprocess.Popen(store.args("-A", "-t", "-c", sql), env=store.pg_env(), text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(times)]
    out = []
    for proc in procs:
        stdout, stderr = proc.communicate(timeout=60)
        store.require(proc.returncode == 0, stderr)
        out.append(json.loads(stdout.strip()))
    return out


def main() -> None:
    store.install_schema()
    seed()

    # 1. Proponer; una segunda abierta para la misma plantilla, no; una forma que no cierra, 22023.
    saved = propose(video())
    store.require(saved.get("ok") is True and saved["revision"] == 1 and saved["status"] == "borrador", saved)
    first = saved["media_id"]
    taken = propose(video())
    store.require(taken == {"ok": False, "reason_code": "template_media_template_taken"}, taken)
    before = tables()
    for bad in (video(content_type="image/png"), video(size=16 * 1024 * 1024 + 1),
                video(url="https://files.leadconnectorhq.com/file/a%20b.mp4"),
                video(header_format="IMAGE", media_type="image", content_type="image/jpeg")):
        error = store.query(store.call_sql("save_template_header_media_draft_v1", INSTANCE, None, None, bad, [],
                                           "x", REQUESTER), expect_failure=True)
        store.require("template_media_invalid" in error, error)
    store.require(tables() == before, "a refused shape wrote something")
    other_instance = store.query(store.call_sql("save_template_header_media_draft_v1",
                                                {"tenant_ref": "lancemos", "ally_ref": "maribel"}, None, None,
                                                video(), [], "x", REQUESTER), expect_failure=True)
    store.require("flow_store_instance_not_bound" in other_instance, other_instance)

    # 2. Validar: otro sha256, con bloqueos, y limpio.
    changed = validate(first, 1, "0" * 64)
    store.require(changed == {"ok": False, "reason_code": "template_media_file_changed"}, changed)
    blocked = validate(first, 1, NINA["sha256_del_archivo"],
                       {"blocks": [{"code": "plantilla_no_aprobada", "field": "plantilla"}], "warnings": []})
    store.require(blocked.get("status") == "borrador" and blocked.get("blocks") == 1, blocked)
    done = validate(first, 1, NINA["sha256_del_archivo"],
                    {"blocks": [], "warnings": [{"code": "medio_pesado", "field": "url"}]})
    store.require(done.get("status") == "validada" and len(done.get("fingerprint", "")) == 64, done)
    fingerprint = done["fingerprint"]

    # 3. Publicar desde la pagina: sha256 de otro archivo, huella vieja, el bueno, otra vez, y a la vez.
    view = approver("approver_get_template_header_media_v1", first)
    store.require(view["status"] == "validada" and view["fingerprint"] == fingerprint
                  and view["medio"]["sha256"] == NINA["sha256_del_archivo"] and view["publicada_actual"] is None, view)
    store.require("approved_by_slack" not in json.dumps(view) and REQUESTER not in json.dumps(view), view)
    refused = approver("approver_publish_template_header_media_v1", first, fingerprint, "1" * 64)
    store.require(refused == {"ok": False, "reason_code": "template_media_file_changed"}, refused)
    store.require(status(first) == "validada", "a refused publication changed the row")
    store.require(count("select count(*) from public.template_header_media_events where event_type = "
                        "'template_media_publish_refused'") == 1, "the refusal left no event")
    wrong = store.query(store.call_sql("approver_publish_template_header_media_v1", INSTANCE, SESSION, first,
                                       "2" * 64, NINA["sha256_del_archivo"]), expect_failure=True)
    store.require("template_media_fingerprint_mismatch" in wrong, wrong)
    both = at_once(store.call_sql("approver_publish_template_header_media_v1", INSTANCE, SESSION, first,
                                  fingerprint, NINA["sha256_del_archivo"]))
    replays = sorted(bool(result.get("replayed")) for result in both)
    store.require(replays == [False, True] and all(result.get("ok") is True for result in both), both)
    store.require(status(first) == "publicada", "not published")
    again = approver("approver_publish_template_header_media_v1", first, fingerprint, NINA["sha256_del_archivo"])
    store.require(again.get("replayed") is True and again.get("reason_code") == "ya_publicada", again)

    # 4. Lo que lee el bridge.
    resolved = store.call("resolve_template_header_media_v1", INSTANCE, INBOX)
    media = resolved["media"]
    store.require(len(media) == 1 and media[0]["plantilla"] == TEMPLATE and media[0]["tipo"] == "video"
                  and media[0]["url"] == NINA["link"] and media[0]["recheo"] == "ok", resolved)
    store.require(store.call("resolve_template_header_media_v1", INSTANCE, 13)["media"] == [], "another inbox")

    # 5. Otro video para la misma plantilla (D-f): al publicarse, retira el anterior en la misma transaccion.
    second_sha = "a" * 64
    second_url = "https://files.leadconnectorhq.com/file/6b1b2f123f7f1446f6275c59/att1-vouch-nina-8mb.mp4"
    saved2 = propose(video(sha256=second_sha, url=second_url, size=8_000_000), "Uno mas liviano")
    store.require(saved2.get("ok") is True, saved2)
    second = saved2["media_id"]
    redo = store.call("save_template_header_media_draft_v1", INSTANCE, second, 1,
                      video(sha256=second_sha, url=second_url, size=8_000_000), [], "Uno mas liviano, rehecho",
                      REQUESTER)
    store.require(redo.get("revision") == 2, redo)
    other_template = store.call("save_template_header_media_draft_v1", INSTANCE, second, 2,
                                video(sha256=second_sha, url=second_url, size=8_000_000, template_name="otra"), [],
                                "x", REQUESTER)
    store.require(other_template.get("reason_code") == "template_media_template_is_immutable", other_template)
    done2 = validate(second, 2, second_sha)
    view2 = approver("approver_get_template_header_media_v1", second)
    store.require(view2["publicada_actual"]["media_id"] == first, view2)
    published2 = approver("approver_publish_template_header_media_v1", second, done2["fingerprint"], second_sha)
    store.require(published2.get("ok") is True and published2.get("replaced") == first, published2)
    store.require(status(first) == "retirada" and status(second) == "publicada", "replacement")
    store.require(store.query(f"select replaced_by from public.template_header_media where id = "
                              f"{store.literal(first)}") == second, "replaced_by")
    store.require(count("select count(*) from public.template_header_media where status = 'publicada'") == 1,
                  "more than one published")
    store.require(count(f"select count(*) from public.template_header_media_events where media_id = "
                        f"{store.literal(first)} and event_type = 'template_media_replaced'") == 1, "replaced event")

    # 6. El recheo diario.
    def check(sha: str | None, problem: str | None, media_id: str = second) -> dict:
        return store.call("record_template_header_media_check_v1", INSTANCE, media_id, sha, problem)

    ok = check(second_sha, None)
    store.require(ok == {"ok": True, "check_state": "ok", "changed": False}, ok)
    moved = check("b" * 64, None)
    store.require(moved == {"ok": True, "check_state": "con_problema", "changed": True}, moved)
    still = check(None, "no se pudo bajar (HTTP 404)")
    store.require(still == {"ok": True, "check_state": "con_problema", "changed": False}, still)
    store.require(store.query(f"select last_check_problem from public.template_header_media where id = "
                              f"{store.literal(second)}") == "no se pudo bajar (HTTP 404)", "problem text")
    back = check(second_sha, None)
    store.require(back == {"ok": True, "check_state": "ok", "changed": True}, back)
    store.require(count(f"select count(*) from public.template_header_media_events where media_id = "
                        f"{store.literal(second)} and event_type like 'template_media_check_%'") == 2, "check events")
    store.require(status(second) == "publicada", "a check changed the state")
    retired_check = check(NINA["sha256_del_archivo"], None, first)
    store.require(retired_check.get("reason_code") == "template_media_not_published", retired_check)

    # 7. Vencida, descartar y retirar.
    image = video(header_format="IMAGE", media_type="image", content_type="image/jpeg", template_name="att1_clase_01",
                  language="es", url="https://files.leadconnectorhq.com/file/x/imagen-en-vivo-800-q70.jpg",
                  sha256=ORIGEN["imagen_en_vivo_800_q70_jpg_head_20261129.bin"]["sha256_del_archivo"], size=82270,
                  video_codec=None, audio_codec=None)
    late = propose(image)["media_id"]
    late_done = validate(late, 1, image["sha256"])
    store.query(f"set session_replication_role = replica; update public.template_header_media set "
                f"validated_at = now() - interval '25 hours', expires_at = now() - interval '1 hour' "
                f"where id = {store.literal(late)}")
    expired = approver("approver_publish_template_header_media_v1", late, late_done["fingerprint"], image["sha256"])
    store.require(expired == {"ok": False, "reason_code": "template_media_expired"}, expired)
    store.require(status(late) == "vencida", "expired")
    draft = propose(image)["media_id"]
    discarded = approver("approver_discard_template_header_media_v1", draft, "no era esa")
    store.require(discarded.get("status") == "descartada" and status(draft) == "descartada", discarded)
    store.require(approver("approver_discard_template_header_media_v1", draft, "otra vez").get("replayed") is True,
                  "discard twice")
    not_published = approver("approver_retire_template_header_media_v1", draft, "x")
    store.require(not_published.get("reason_code") == "template_media_not_published", not_published)
    retired = approver("approver_retire_template_header_media_v1", second, "ya no va")
    store.require(retired.get("status") == "retirada" and status(second) == "retirada", retired)
    store.require(store.call("resolve_template_header_media_v1", INSTANCE, INBOX)["media"] == [], "still served")

    # 8. Permisos y sesion.
    ae = ("save_template_header_media_draft_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)",
          "record_template_header_media_validation_v1(jsonb,uuid,integer,jsonb,jsonb,text,text)",
          "get_template_header_media_v1(jsonb,uuid)", "list_template_header_media_v1(jsonb,boolean,integer)")
    page = ("approver_get_template_header_media_v1(jsonb,text,uuid)",
            "approver_publish_template_header_media_v1(jsonb,text,uuid,text,text)",
            "approver_discard_template_header_media_v1(jsonb,text,uuid,text)",
            "approver_retire_template_header_media_v1(jsonb,text,uuid,text)")
    bridge = ("resolve_template_header_media_v1(jsonb,integer)",
              "record_template_header_media_check_v1(jsonb,uuid,text,text)")
    roles = {"automation_expert_change": ae, "flow_change_approver": page, "service_role": bridge}
    for role, mine in roles.items():
        store.require(store.query(f"select to_regrole('{role}') is not null") == "t", f"role {role} missing")
        for fn in (*ae, *page, *bridge):
            allowed = store.query(f"select has_function_privilege('{role}', 'public.{fn}', 'execute')") == "t"
            store.require(allowed == (fn in mine), f"{role} {fn} allowed={allowed}")
    for role in ("anon", "authenticated"):
        for fn in (*ae, *page, *bridge, "_template_header_media_view(public.template_header_media)"):
            store.require(store.query(f"select has_function_privilege('{role}', 'public.{fn}', 'execute')") == "f",
                          f"{role} {fn}")
    for role in ("anon", "authenticated", "service_role", "automation_expert_change", "flow_change_approver"):
        for table in ("template_header_media", "template_header_media_events"):
            store.require(store.query(f"select has_table_privilege('{role}', 'public.{table}', 'select')") == "f",
                          f"{role} reads {table}")
    no_session = store.query(store.call_sql("approver_get_template_header_media_v1", INSTANCE, "6" * 64, second),
                             expect_failure=True)
    store.require("flow_approval_session_invalid" in no_session, no_session)

    # 9. Congelada, final y eventos de solo agregar.
    frozen = store.query(f"update public.template_header_media set url = {store.literal(NINA['link'] + 'x')} "
                         f"where id = {store.literal(first)}", expect_failure=True)
    store.require("template_media_frozen" in frozen, frozen)
    published = propose(video())["media_id"]
    done3 = validate(published, 1, NINA["sha256_del_archivo"])
    approver("approver_publish_template_header_media_v1", published, done3["fingerprint"], NINA["sha256_del_archivo"])
    frozen = store.query(f"update public.template_header_media set bytes = 1 where id = {store.literal(published)}",
                         expect_failure=True)
    store.require("template_media_frozen" in frozen, frozen)
    for sql in ("delete from public.template_header_media_events",
                "update public.template_header_media_events set reason_code = 'x'",
                f"delete from public.template_header_media where id = {store.literal(first)}"):
        error = store.query(sql, expect_failure=True)
        store.require("append_only" in error or "permanent" in error, error)

    # 10. Dos veces, no.
    error = store.query(MIGRATION.read_text(encoding="utf-8"), expect_failure=True)
    store.require("template_header_media_already_applied" in error, error)
    print("template_header_media_real_postgres=OK")


if __name__ == "__main__":
    main()
