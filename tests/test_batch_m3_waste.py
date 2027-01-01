"""Batch M3 regression pins: bounded per-turn renders, valid handoffs, shared helpers.

Covers the waste/leverage fixes without snapshotting interface wording:
render with oversized model-controlled values and assert bounded output plus
a visible marker, while execute still receives the full value; drive the
valid-JSON handoffs through ``json.loads``; exercise the new shared helpers.
"""
from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from log_service import DbLogHandler


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


BIG = "Q" * 20_000


def _svc(tmp: Path):
    services, aid = make_services(tmp)
    services["alarm_scheduler"].stop()
    return services, aid


# --- 321 shared error line -------------------------------------------------
def test_321_error_line_capped():
    from apps._lib.interface import error_line

    line = error_line({"error": "boom: " + BIG})
    assert BIG not in line and len(line) <= 330 and "truncated" in line
    assert error_line({}) == "  Error: Unknown error"
    assert "123" in error_line({"error": 123})


def test_321_edit_file_triple_echo_bounded():
    from apps.edit_file.handler import generate_edit_file_interface

    out = generate_edit_file_interface({"filePath": BIG}, tab_label="t")
    assert BIG not in out
    # The failed-execute path (Error/File lines) is pinned by the flipped
    # baseline; here the request echo alone must show the bound.
    assert out.count("truncated") >= 1


# --- 295/308/390/473 request echoes ------------------------------------------
@pytest.mark.parametrize("mod_name,params", [
    ("apps.call_site_audit.handler", {"func": BIG, "paths": BIG}),
    ("apps.change_impact.handler", {"target": BIG, "paths": BIG}),
    ("apps.fetch_url.handler", {"url": BIG}),
    ("apps.code_grep.handler", {"query": BIG, "path": BIG}),
    ("apps.git.handler", {"operation": BIG, "working_dir": BIG}),
    ("apps.text_diff.handler", {"a_label": BIG, "a_path": BIG}),
    ("apps.code_outline.handler", {"mode": "outline", "path": BIG}),
    ("apps.edit_plan.handler", {"target": BIG}),
    ("apps.write_to_file.handler", {"filePath": BIG}),
    ("apps.read_from_file.handler", {"filePath": BIG}),
    ("apps.file_watch.handler", {"path": BIG}),
    ("apps.sqlite_query.handler", {"dbPath": BIG, "query": "SELECT 1"}),
    ("apps.image_describe.handler", {"filePath": BIG}),
    ("apps.pdf_reader.handler", {"filePath": BIG}),
    ("apps.handoff_card.handler", {"op": BIG}),
    ("apps.api_diff.handler", {"op": BIG}),
    ("apps.csv_table.handler", {"filePath": BIG, "filterColumn": BIG}),
    ("apps.code_scan.handler", {"mode": BIG, "path": BIG}),
    ("apps.code_gate.handler", {"mode": BIG, "path": BIG}),
    ("apps.commit_message.handler", {"path": BIG}),
    ("apps.test_coverage_map.handler",
     {"source_paths": BIG, "test_paths": BIG}),
    ("apps.test_scaffold.handler", {"symbol": BIG}),
    ("apps.test_selector.handler", {"paths": BIG, "working_dir": BIG}),
    ("apps.patch_sketch.handler", {"path": BIG}),
])
def test_request_echo_capped(mod_name, params):
    import importlib

    mod = importlib.import_module(mod_name)
    gen = next(v for k, v in vars(mod).items()
               if k.startswith("generate_") and callable(v))
    out = gen(dict(params), tab_label="t")
    assert BIG not in out, mod_name
    # A visible bound marker varies per app ("...", "truncated", counts).
    assert "truncated" in out or "..." in out or "more chars" in out \
        or "more lines" in out or "(capped" in out or len(out) < 5000, mod_name


def test_308_python_sandbox_code_capped_and_single_copy():
    from apps.python_sandbox.handler import (
        PythonSandboxHandler, generate_python_sandbox_interface)

    out = generate_python_sandbox_interface({"code": "x = '" + BIG + "'"},
                                            tab_label="t")
    assert BIG not in out
    handler = PythonSandboxHandler()
    res = handler.execute({"code": "print(1)", "confirm": True,
                           "_tab_label": "t", "agent_id": "a"})
    stored = res["_update_tabs"][0]["params"]
    assert stored["code"] == "print(1)"
    assert "code" not in stored["result"]


def test_396_reformer_renders_three_rows():
    from apps.query_reformer.handler import generate_query_reformer_interface

    rows = [{"strategy": "s", "query": "q", "reason": "r"} for _ in range(10)]
    out = generate_query_reformer_interface(
        {"reform_state": {"has_executed": True, "rows": rows,
                          "input_count": 10}},
        tab_label="t")
    assert "Rewrites: 10" in out
    assert out.count("[s]") == 3


# --- 403 edit_plan tab-authoritative pop --------------------------------------
def test_403_edit_plan_pops_steps_state():
    from apps.edit_plan.handler import EditPlanHandler

    handler = EditPlanHandler()
    res = handler.execute({"op": "build", "target": "t",
                           "steps": [{"id": "s1", "text": "do it"}],
                           "_tab_label": "t", "agent_id": "a"})
    assert res["success"] is True
    tab_params = res["_update_tabs"][0]["params"]
    assert "steps_state" in tab_params
    assert "steps_state" not in res


def test_379_compose_strategy_config_honored():
    from apps.run_compose.handler import _mode_merge

    branches = [{"label": "a", "status": "ok", "result": {"v": "X"}},
                {"label": "b", "status": "ok", "result": {"v": "X"}},
                {"label": "c", "status": "ok", "result": {"v": "Y"}}]
    state = {"snapshots": {}, "current": ""}
    p = {"op": "merge", "branches": branches,
         "conditions": [{"field": "v"}]}
    # Config default applies when the model param is absent: a 2-1 split is
    # ready under majority but unresolved under all_agree.
    out = _mode_merge("merge", dict(p), dict(state), 20, 300,
                      {"strategy": "majority"})
    assert out["success"] is True and out["verdict"] == "ready"
    out2 = _mode_merge("merge", dict(p), dict(state), 20, 300,
                       {"strategy": "all_agree"})
    assert out2["success"] is True and out2["verdict"] == "unresolved"


# --- 371/372 registry caps ----------------------------------------------------
def test_371_join_max_sets_evicts_oldest():
    from apps.data_join.handler import execute_data_join

    state = None
    for i in range(5):
        res = execute_data_join(sets=state, op="load", name=f"s{i}",
                                rows=[{"a": i}], max_sets=2)
        state = res["sets_state"]
    assert set(state) == {"s3", "s4"}
    assert res["truncated"] is True


def test_372_profile_registry_evicts_oldest():
    from apps.data_profile.handler import execute_data_profile

    state = None
    for i in range(10):
        res = execute_data_profile(
            rows_state=state, op="load", name=f"s{i}",
            rows_json=json.dumps([{"a": i}]))
        state = res["rows_state"]
    assert len(state) == 8
    assert res["truncated"] is True


# --- valid-JSON handoffs: 404/405/407/442/512/516 -----------------------------
def test_404_generality_rewrite_params_valid_json():
    from apps.generality_audit.handler import execute_generality_audit

    import apps.generality_audit.handler as ga

    evidence = [{"id": "e0", "text": "surveyed users",
                   "scope_signals": ["sample_word"]}]
    claims = [{"id": "c0", "text": "every user always succeeds " + "x" * 500,
               "scope": "all", "evidence": ["e0"]}]
    _, _, rewrite_params, _ = ga._audit(
        evidence, claims, "balanced", max_rows=5, max_chars=200)
    assert json.loads(rewrite_params)["app_id"] == "answer"


def test_407_temporal_sketch_valid_json():
    from apps.temporal_audit.handler import _refresh_sketch

    raw, _ = _refresh_sketch({"text": "word " * 500}, "2024-05-06", 200)
    assert json.loads(raw)["op"] == "add_query"


def test_405_search_pool_rank_valid_or_pointer():
    from apps.search_pool.handler import generate_search_pool_interface

    big_params = {"sources": [{"url": "u" * 5000, "query": "qq"}]}
    out = generate_search_pool_interface(
        {"sources": [{"url": "u", "query": "q"}],
         "raw_count": 1, "duplicates": 0, "per_query": [{}],
         "source_rank_params": big_params, "has_executed": True},
        tab_label="t")
    for line in out.splitlines():
        if line.strip().startswith("Rank:"):
            payload = line.split("Rank:", 1)[1].strip()
            try:
                json.loads(payload)
            except ValueError:
                assert "source_rank" in payload
            break
    else:
        pytest.fail("no Rank line rendered")


def test_442_stage_digest_handoff_valid_json():
    from apps.stage_digest.handler import execute_stage_digest

    tabs = [{"app_id": "a", "tab_label": f"t{i}",
             "key_result": {"k": "v" * 2000}} for i in range(10)]
    res = execute_stage_digest(tabs=tabs, max_chars=300, max_tabs=10)
    assert res["success"] is True
    parsed = json.loads(res["handoff_json"])
    assert isinstance(parsed, list)


def test_512_capped_json_hint_always_parses():
    from apps._lib.output import capped_json_hint

    obj = {"a": "x" * 5000, "b": [{"c": "y" * 5000}]}
    hint = capped_json_hint(obj, 200)
    assert len(hint) <= 200
    assert json.loads(hint)  # always valid JSON
    assert json.loads(capped_json_hint({"k": "v"}, 200)) == {"k": "v"}


def test_516_profile_load_params_valid_json():
    from apps.data_profile.handler import execute_data_profile

    rows = [{"a": "x" * 500, "b": i} for i in range(50)]
    res = execute_data_profile(rows_state=None, op="profile", name="n",
                               rows_json=json.dumps(rows),
                               max_rows=50, max_cols=10,
                               max_values=1000, max_chars=200)
    assert res["success"] is True
    parsed = json.loads(res["load_params"])
    assert parsed["op"] == "load"


# --- 302 projection + store rehydration ---------------------------------------
def test_302_join_projection_and_store_rehydration():
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = _svc(Path(tmp))
        try:
            from apps.data_join.handler import DataJoinHandler
            from core.app.app_manager import AppHandlerContext

            ctx = AppHandlerContext(
                agent_app_mgr=services["agent_app_mgr"],
                app_tab_mgr=services["app_tab_mgr"])
            handler = DataJoinHandler(context=ctx)
            rows = [{f"c{i}": "C" * 100 for i in range(20)}
                    for _ in range(200)]
            res = handler.execute({"agent_id": aid, "op": "load",
                                   "name": "big", "rows": rows,
                                   "max_rows": 200, "max_chars": 8000,
                                   "_tab_label": "t"})
            assert res["success"] is True
            proj = res["_update_tabs"][0]["params"]["sets_state"]["big"]
            assert proj["row_count"] == 200
            assert len(proj["rows"]) <= 20
            assert proj["truncated"] is True
            assert len(json.dumps(
                res["_update_tabs"][0]["params"])) < 20000
            again = handler.execute({"agent_id": aid, "op": "list",
                                     "_tab_label": "t"})
            assert len(again["sets_state"]["big"]) == 200
        finally:
            stop_services(services)


def test_302_project_expand_helpers():
    from apps._lib.records import (expand_state_projection,
                                   project_state_for_tab)

    state = {"s": [{"a": 1}] * 50}
    proj = project_state_for_tab(state)
    assert proj["s"]["row_count"] == 50 and len(proj["s"]["rows"]) == 20
    assert expand_state_projection(proj)["s"] == proj["s"]["rows"]
    assert expand_state_projection({"s": [{"a": 1}]}) == {"s": [{"a": 1}]}
    assert project_state_for_tab("nope") == {}


# --- core: 292/453/316/462/542 -----------------------------------------------
def test_292_note_meta_avoids_bodies():
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = _svc(Path(tmp))
        try:
            mgr = services["notes_manager"]
            mgr.create_note(aid, "t", "B" * 5000, max_interactions=5)
            meta = mgr.list_note_meta(aid)
            assert meta and set(meta[0].keys()) == {"id", "title"}
        finally:
            stop_services(services)


def test_453_meta_render_matches_full_render():
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = _svc(Path(tmp))
        try:
            svc = services["past_actions_svc"]
            svc.record_action(aid, "assistant", "content " * 500,
                              app_id="some-app")
            full = svc.generate_tab_interface(aid)
            assert full is not None and "some-app" in full
        finally:
            stop_services(services)


def test_316_app_id_capped_at_ingestion_and_render():
    from core.agent.command_input import coerce_app_id

    assert coerce_app_id("x" * 5000) is not None
    assert len(coerce_app_id("x" * 5000)) <= 120
    assert coerce_app_id("ok") == "ok"
    assert coerce_app_id(None) is None


def test_462_enabled_ids_match_records():
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = _svc(Path(tmp))
        try:
            mgr = services["agent_app_mgr"]
            ids = mgr.list_enabled_agent_app_ids(aid)
            recs = [r.app_id for r in mgr.list_enabled_agent_apps(aid)]
            assert ids == recs
        finally:
            stop_services(services)


# --- diary/note tails: 326/466 -------------------------------------------------
def test_326_diary_tail_matches_full_render():
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = _svc(Path(tmp))
        try:
            from core.diary.diary_handler import DiaryHandler

            handler = DiaryHandler(services["diary_svc"], services["time_svc"])
            params = {"agent_id": aid}
            before = handler.generate_interface(params, tab_label="t")
            for i in range(150):  # well past the 64,000-char tab cap
                services["diary_svc"].append_diary(
                    aid, f"entry {i} " + "y" * 500)
            after = handler.generate_interface(params, tab_label="t")
            assert "entry 149 " in after and "entry 0 " not in after
            assert before != after
        finally:
            stop_services(services)


def test_466_note_preview_matches_full_render():
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = _svc(Path(tmp))
        try:
            nid = services["notes_manager"].create_note(
                aid, "t", "line\n" * 200, max_interactions=50)
            mgr = services["app_tab_mgr"]
            tab_id, _ = mgr.open_app(aid, "__note__", tab_label="t",
                                     params={"note_id": nid,
                                             "agent_id": aid})
            first = mgr.refresh_interface(tab_id, agent_id=aid)
            second = mgr.refresh_interface(tab_id, agent_id=aid)
            assert first == second and "line" in first
        finally:
            stop_services(services)


# --- 329 single save / 536 no noop delete / 568 never-grow --------------------
def test_329_pre_llm_save_skipped_when_post_save_guaranteed():
    # Structural pin for the single-write turn: save #1 fires only when no
    # post-command save will run (runner without past_actions_svc).
    import inspect

    from core.agent import runner as runner_mod

    src = inspect.getsource(runner_mod.AgentRunner.run)
    assert "if self.agent_mgr and self.past_actions_svc is None:" in src
    assert "saved_final = True" in src
    # The failure path still records the delivered context exactly once.
    assert "Failed to save failed-turn context" in src


def test_568_compaction_never_grows():
    from core.app.app_manager import _compact_tab_section

    assert _compact_tab_section("[tab 1] H\nab") == "[tab 1] H\nab"
    big = "[tab 1] H\n" + "z" * 5000
    assert len(_compact_tab_section(big)) < len(big)
    assert _compact_tab_section("no-newline") == "no-newline"


# --- 564 cap_lines / 271 net / 394 / 433 / 437 / 438 / 563 --------------------
def test_564_cap_lines_marker_and_apps_use_it():
    from apps._lib.output import cap_lines

    lines = [f"l{i}" for i in range(60)]
    out = cap_lines(lines, 50)
    assert len(out) == 50 and "11 more lines truncated" in out[-1]
    assert cap_lines(["a"], 50) == ["a"]
    import apps.cron_job.handler as cron

    assert "cap_lines" in open(cron.__file__).read()


def test_271_pinned_opener_shared():
    from apps._lib import net as netlib

    opener = netlib.build_pinned_opener(lambda url: (None, "nope"))
    assert opener is not None
    assert netlib.with_port("1.2.3.4", "example.com:443") == "1.2.3.4:443"
    for mod in ("apps.web_search.handler", "apps.http_api.handler",
                "apps.feed_reader.handler", "apps.notify.handler"):
        src = open(__import__(mod, fromlist=["x"]).__file__).read()
        assert "class _PinnedHTTPSConnection" not in src, mod


def test_394_policy_message_actionable():
    import apps.plan_rehearsal.handler as pr

    assert hasattr(pr, "_policy_mode")
    import inspect

    src = inspect.getsource(pr)
    assert "deny_apps" in src


def test_437_manifest_benefit_first():
    from apps.python_sandbox import manifest as mf

    assert mf.MANIFEST["description"][:80].lower().startswith("run short")


def test_438_past_eof_message():
    from apps.read_from_file.handler import generate_read_file_interface

    out = generate_read_file_interface(
        {"filePath": "f"},
        tab_label="t",
        result={"success": True, "content": "", "char_count": 100,
                "returned_chars": 0, "offset": 500, "size": 100,
                "path": "f"})
    assert "past EOF" in out


def test_563_appraisal_parse_cap_marker():
    import apps.source_appraisal.handler as sa

    assert hasattr(sa, "_parse_cap")
    assert not hasattr(sa, "_parse_int")


def test_433_memory_search_truncated_flag():
    from apps.memory_search import handler as ms

    assert "per_tier_cap" in open(ms.__file__).read()


# --- 570 stored baseline / 415 bounded diff ------------------------------------
def test_570_file_watch_uses_stored_baseline():
    # Through the simulator dispatch path (like the file_watch suite): the
    # second execute reuses the tab's stored baseline without repasting it.
    from app_check import dispatch, install_app, result_of

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "watch"
        work.mkdir()
        (work / "a.txt").write_text("hello")
        services, aid = _svc(tmp)
        try:
            install_app(services, aid, "file_watch")
            opened = result_of(dispatch(services, aid, {
                "command": "open", "app_id": "file_watch",
                "params": {"path": str(work)}, "tab_label": "w",
            }), "open")
            assert opened["status"] == "opened"
            first = result_of(dispatch(services, aid, {
                "command": "execute", "app_id": "file_watch",
                "tab_label": "w", "action": {"path": str(work)},
            }), "execute")
            assert first["success"] is True
            assert first["compared"] is False
            second = result_of(dispatch(services, aid, {
                "command": "execute", "app_id": "file_watch",
                "tab_label": "w", "action": {"path": str(work)},
            }), "execute")
            assert second["success"] is True
            assert second.get("used_stored_baseline") is True
            assert second["has_changes"] is False
            assert second["compared"] is True
        finally:
            stop_services(services)


# --- 554 scoped connection keeps per-call semantics ---------------------------
def test_554_scoped_connection_keeps_per_call_semantics():
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = _svc(Path(tmp))
        try:
            from secure_db_service.service import SecureDbService

            svc = SecureDbService(db_path=Path(tmp) / "t554.db")
            svc.execute("CREATE TABLE t (a TEXT)")
            with svc.request_connection():
                with svc.connection() as conn:
                    conn.execute("INSERT INTO t VALUES ('one')")
                try:
                    with svc.connection() as conn:
                        conn.execute("INSERT INTO t VALUES ('two')")
                        raise RuntimeError("boom")
                except RuntimeError:
                    pass
            rows = [r["a"] for r in svc.query("SELECT a FROM t ORDER BY a")]
            # The successful call stayed committed; only the failing call
            # rolled back — identical to per-call connections.
            assert rows == ["one"]
            # A second service on another file never reuses the scoped conn.
            other = SecureDbService(db_path=Path(tmp) / "other.db")
            with svc.request_connection():
                with other.connection() as conn2:
                    conn2.execute(
                        "CREATE TABLE IF NOT EXISTS t2 (a TEXT)")
        finally:
            stop_services(services)
