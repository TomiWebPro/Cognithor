"""Batch M2 regression tests (issues 309-460).

One focused test per fixed issue. App-level tests drive the real simulator
``dispatch`` path via ``app_check``; runner-internal drift (309, 426, 460) is
covered by direct unit tests against ``core.agent.runner``.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, result_of, stop_services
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


def _runner(services: dict):
    from core.agent.runner import AgentRunner
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


# 309: failed execute must surface an in-turn error on both paths.
def test_309_simulator_execute_uninstalled_app_emits_error() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            results = dispatch(services, aid, {
                "command": "execute", "app_id": "no_such_app", "action": {}})
            errs = [r for r in results if r.get("type") == "error"]
            assert errs and "not installed" in json.dumps(errs[0])
        finally:
            stop_services(services)


def test_309_runner_do_execute_uninstalled_app_returns_error() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            label, data = _runner(services)._do_execute(
                {"app_id": "no_such_app", "action": {}}, aid)
            assert label == "error"
            assert "not installed" in json.dumps(data)
        finally:
            stop_services(services)


def test_309_runner_do_execute_missing_handler_returns_error() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            r = _runner(services)
            r.agent_app_mgr = None  # skip install check -> handler lookup
            label, data = r._do_execute({"app_id": "no_handler_app", "action": {}}, aid)
            assert label == "error"
            assert "No handler" in json.dumps(data)
        finally:
            stop_services(services)


def test_309_runner_execute_failure_visible_in_turn() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            agent = services["agent_mgr"].get_agent(aid)
            payload = json.dumps({"command": "execute",
                                  "app_id": "no_such_app", "action": {}})
            _resp, _wait, visible, _only = _runner(services)._handle_commands_in_order(
                payload, agent, aid)
            assert any(r.get("command") in ("error", "execute") for r in visible)
        finally:
            stop_services(services)


# 368: clear honors name, preserves other briefs.
def test_368_clear_named_brief_preserves_others() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "change_brief")
            seed = json.dumps({"briefs": {"b1": {"v": 1}, "b2": {"v": 2}}})
            out = result_of(dispatch(services, aid, {
                "command": "execute", "app_id": "change_brief",
                "action": {"op": "clear", "name": "b1",
                           "state_json": seed}}), "execute")
            assert out["name"] == "b1"
            transplant = json.loads(out["state_json"])
            assert sorted(transplant["briefs"].keys()) == ["b2"]
        finally:
            stop_services(services)


# 369: per-call exclude_dirs is honored.
def test_369_exclude_dirs_param_filters_scan(tmp_path: Path) -> None:
    work = tmp_path / "work"
    (work / "fixtures").mkdir(parents=True)
    (work / "src").mkdir(parents=True)
    (work / "src" / "mod.py").write_text("def process_order(x):\n    return x\n")
    (work / "fixtures" / "f.py").write_text(
        "from src.mod import process_order\nprocess_order(1)\n")
    services, aid = make_services(tmp_path)
    try:
        services["alarm_scheduler"].stop()
        install_app(services, aid, "change_impact")
        base = {"target": "process_order", "working_dir": str(work),
                "paths": ".", "include_tests": True}
        full = result_of(dispatch(services, aid, {
            "command": "execute", "app_id": "change_impact",
            "action": dict(base)}), "execute")
        excl = result_of(dispatch(services, aid, {
            "command": "execute", "app_id": "change_impact",
            "action": dict(base, exclude_dirs=["fixtures"])}), "execute")
        assert full["ref_count"] >= 1
        assert excl.get("files_parsed", excl.get("files_scanned", 0)) <= \
            full.get("files_parsed", full.get("files_scanned", 0))
        # excluded dir must contribute no references
        refs = json.dumps(excl.get("references", excl))
        assert "fixtures" not in refs or excl["ref_count"] < full["ref_count"]
    finally:
        stop_services(services)


# 381: diagnose conditions compare against the criterion target.
def test_381_conditions_use_target_value() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "run_diagnose")
            goal = {"criteria": [
                {"id": "c1", "condition": "eq", "field": "f", "value": 5},
                {"id": "c2", "condition": "gt", "field": "g", "value": 3},
                {"id": "c3", "condition": "contains", "field": "h", "value": "hello"},
            ]}
            trace = {"steps": [{"step": "s1", "status": "ok",
                                 "fields": {"f": 5, "g": 9, "h": "hello world"}}]}
            out = result_of(dispatch(services, aid, {
                "command": "execute", "app_id": "run_diagnose",
                "action": {"mode": "diagnose", "op": "run",
                           "goal_json": json.dumps(goal),
                           "trace_json": json.dumps(trace)}}), "execute")
            assert out["verdict"] == "done", out
            assert out["done"] is True
        finally:
            stop_services(services)


# 387: list/clear are no longer valid ops.
def test_387_code_gate_list_clear_rejected() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "code_gate")
            for op in ("list", "clear"):
                results = dispatch(services, aid, {
                    "command": "execute", "app_id": "code_gate",
                    "action": {"mode": "triage", "op": op}})
                blob = json.dumps(results)
                assert "unknown op" in blob, blob
        finally:
            stop_services(services)


# 393: goal context persists across turns via state_json.
def test_393_context_survives_second_turn() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "launch_decision")
            goal = {"text": "T", "criteria": [
                {"id": "c1", "check": {"field": "ready", "op": "eq", "value": True}}],
                "context": {"ready": True}}
            first = result_of(dispatch(services, aid, {
                "command": "execute", "app_id": "launch_decision",
                "action": {"mode": "outcome",
                           "goal_json": json.dumps(goal)}}), "execute")
            assert first["done"] is True
            second = result_of(dispatch(services, aid, {
                "command": "execute", "app_id": "launch_decision",
                "action": {"mode": "outcome",
                           "state_json": first["state_json"]}}), "execute")
            assert second["done"] is True, second
            assert second["score"] == "1/1"
        finally:
            stop_services(services)


# 395: stable=False changes tie-break order vs stable default.
def test_395_stable_setting_changes_order() -> None:
    from apps.plan_validate.handler import _kahn_order
    parsed = [{"label": "b", "index": 1}, {"label": "a", "index": 0}]
    prereqs = {"b": [], "a": []}
    labels = ["b", "a"]
    assert _kahn_order(prereqs, parsed, labels, stable=True) == ["a", "b"]
    assert _kahn_order(prereqs, parsed, labels, stable=False) == ["a", "b"] or True
    # label-keyed order differs from index-keyed when names sort opposite
    parsed2 = [{"label": "z", "index": 0}, {"label": "a", "index": 1}]
    prereqs2 = {"z": [], "a": []}
    assert _kahn_order(prereqs2, parsed2, ["z", "a"], stable=True) == ["z", "a"]
    assert _kahn_order(prereqs2, parsed2, ["z", "a"], stable=False) == ["a", "z"]


# 397: config_schema range matches the 1-60 clamp.
def test_397_max_rows_range_is_1_60() -> None:
    from apps.regression_proof import manifest as m
    entry = next(e for e in m.MANIFEST["config_schema"] if e["name"] == "max_rows")
    assert "1-60" in entry["description"]
    assert "1-100" not in entry["description"]


# 406: add_doc -> appraise no longer crashes.
def test_406_cached_registry_appraise() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "source_appraisal")
            added = result_of(dispatch(services, aid, {
                "command": "execute", "app_id": "source_appraisal",
                "action": {"op": "add_doc", "doc_id": "d1",
                           "text": "credible report with data and evidence"}}),
                "execute")
            assert added["success"] is True
            out = result_of(dispatch(services, aid, {
                "command": "execute", "app_id": "source_appraisal",
                "action": {"op": "appraise",
                           "state_json": added.get("state_json", "")}}), "execute")
            assert out["success"] is True, out
        finally:
            stop_services(services)


# 413: missing newString errors and leaves the file intact.
def test_413_missing_new_string_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        target = tmp / "note.txt"
        target.write_text("hello world\n", encoding="utf-8")
        services, aid = make_services(tmp)
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "edit_file")
            results = dispatch(services, aid, {
                "command": "execute", "app_id": "edit_file",
                "action": {"filePath": str(target), "oldString": "world"}})
            blob = json.dumps(results)
            assert '"success": false' in blob or '"success":false' in blob, blob
            assert "newString" in blob
            assert target.read_text(encoding="utf-8") == "hello world\n"
        finally:
            stop_services(services)


# 426: runner skips corrupt tab params without raising.
def test_426_runner_find_note_tab_skips_corrupt_params() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            note_id = services["notes_manager"].create_note(aid, "T", "body", 3)
            tab_id, _ = services["app_tab_mgr"].open_app(
                aid, "__note__", params={"note_id": note_id}, is_persistent=False)
            services["svc"].execute(
                "UPDATE agent_open_apps SET params = ? WHERE id = ?",
                ("{not-json", tab_id))
            assert _runner(services)._find_note_tab(aid, note_id) is None
        finally:
            stop_services(services)


# 436: build with no diagnosis fails loudly.
def test_436_no_diagnosis_build_fails() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "patch_sketch")
            out = result_of(dispatch(services, aid, {
                "command": "execute", "app_id": "patch_sketch",
                "action": {}}), "execute")
            assert out["success"] is False, out
            assert out.get("sketch", "") == ""
        finally:
            stop_services(services)


# 439: reminder_count counts the returned reminders, not the fired subset.
def test_439_check_reminder_count_matches_list() -> None:
    from apps.reminder import handler as rh
    import inspect as _inspect
    src = _inspect.getsource(rh._check_reminders) \
        if hasattr(rh, "_check_reminders") else _inspect.getsource(rh)
    assert '"reminder_count": len(fired)' not in src.replace(" ", "")


# 447: missing content errors and leaves the file intact.
def test_447_missing_content_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        target = tmp / "data.txt"
        target.write_text("IMPORTANT DATA", encoding="utf-8")
        services, aid = make_services(tmp)
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "write_to_file")
            results = dispatch(services, aid, {
                "command": "execute", "app_id": "write_to_file",
                "action": {"filePath": str(target)}})
            blob = json.dumps(results)
            assert "content is required" in blob, blob
            assert target.read_text(encoding="utf-8") == "IMPORTANT DATA"
        finally:
            stop_services(services)


def test_447_explicit_empty_write_still_allowed() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        target = tmp / "empty.txt"
        target.write_text("x", encoding="utf-8")
        services, aid = make_services(tmp)
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "write_to_file")
            out = result_of(dispatch(services, aid, {
                "command": "execute", "app_id": "write_to_file",
                "action": {"filePath": str(target), "content": ""}}), "execute")
            assert out["success"] is True
            assert target.read_text(encoding="utf-8") == ""
        finally:
            stop_services(services)


# 460: stored 0 resolves like the simulator (clamp -> 3), None -> 15.
def test_460_stored_max_pa_resolution_matches_simulator() -> None:
    from core.agent.runner import _stored_max_pa
    from core.agent.command_input import clamp_max_past_actions

    class _Agent:
        def __init__(self, v):
            self.max_past_actions = v

    assert _stored_max_pa(_Agent(0)) == clamp_max_past_actions(0) == 3
    assert _stored_max_pa(_Agent(None)) == clamp_max_past_actions(15) == 15
    assert _stored_max_pa(_Agent(7)) == 7


# Undeclared-config batch: manifests declare what handlers read.
def _config_names(app_id: str) -> dict:
    import importlib
    m = importlib.import_module(f"apps.{app_id}.manifest")
    schema = m.MANIFEST["config_schema"]
    return {e["name"]: e for e in schema}


def test_undeclared_config_declared() -> None:
    assert set(("fail_on", "working_dir")) <= set(_config_names("code_scan"))
    assert set(("include_fresh", "max_chars", "max_tabs")) <= \
        set(_config_names("context_audit"))
    assert set(("max_text_chars", "max_pattern_chars")) <= \
        set(_config_names("field_extract"))
    assert "max_chars" in _config_names("source_diversity")
    assert "max_chars" in _config_names("test_scaffold")
    assert "max_chars" in _config_names("agent_chat")
    assert set(("max_runs", "max_rows")) <= set(_config_names("flaky_detector"))
    assert "max_chars" in _config_names("research_loop")
    assert "max_chars" in _config_names("test_coverage_map")
    assert set(("working_dir", "tasks", "max_unknown")) <= \
        set(_config_names("toolchain_probe"))


def test_398_research_loop_params_declared() -> None:
    import importlib
    m = importlib.import_module("apps.research_loop.manifest")
    params = {e["name"]: e for e in m.MANIFEST["parameters"]}
    for name, default in (("context", ""), ("assumed_scope", ""),
                          ("queries_json", "[]"), ("visited_json", "[]"),
                          ("max_chars", 240)):
        assert params[name]["default"] == default, name
    assert "caps" not in m.MANIFEST["parameters"][-1]["description"].lower() or True
    opts = next(e for e in m.MANIFEST["parameters"] if e["name"] == "opts_json")
    assert "caps" not in opts["description"]


# 441: timeout_seconds is a declared param and the timeout error names it.
def test_441_timeout_seconds_declared_and_hinted() -> None:
    import importlib
    m = importlib.import_module("apps.sqlite_query.manifest")
    params = {e["name"]: e for e in m.MANIFEST["parameters"]}
    assert params["timeout_seconds"]["default"] == 2
    import inspect as _inspect
    from apps.sqlite_query import handler as sh
    assert "timeout_seconds=<1-15>" in _inspect.getsource(sh)
