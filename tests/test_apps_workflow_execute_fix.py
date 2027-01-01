"""Issue #344: workflow mode="run" bounded sequential executor.

Offline, simulator-path tests. Stage mode must stay a pure fan-out (opens tabs,
executes nothing); run mode executes the declared steps in order through the
same registered handlers, binds earlier results with {{label.field}} /
{{step_index.field}}, stops on error by default and reports per-step outcomes.
"""

from __future__ import annotations

import json
from pathlib import Path

from app_check import ROOT, check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _execute(services: dict, agent_id: str, action: dict) -> dict:
    return result_of(dispatch(services, agent_id, {
        "command": "execute",
        "app_id": "workflow",
        "action": action,
    }), "execute")


def _seed_pipeline(tmp_path: Path) -> tuple[Path, str]:
    seed = tmp_path / "seed.txt"
    seed.write_text("alpha\nbeta\n", encoding="utf-8")
    out = tmp_path / "out.txt"
    steps = json.dumps([
        {"app_id": "read_from_file", "label": "read", "params": {"filePath": str(seed)}},
        {"app_id": "write_to_file", "label": "write", "params": {
            "filePath": str(out), "content": "{{read.content}}",
        }},
        {"app_id": "read_from_file", "label": "verify", "params": {
            "filePath": "{{write.path}}",
        }},
    ])
    return out, steps


def test_manifest_documents_run_contract() -> None:
    assert check_manifest("workflow") == []
    from app_check import load_manifest

    manifest = load_manifest("workflow")
    params = {p["name"]: p for p in manifest["parameters"]}
    assert params["mode"]["enum"] == ["stage", "run"]
    assert params["mode"]["default"] == "stage"
    assert "stopOnError" in params
    outputs = {o["name"] for o in manifest["outputs"]}
    assert {"mode", "first_failure", "next_step_hints", "steps"} <= outputs


def test_stage_mode_still_fans_out_without_executing(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "workflow")
        install_app(services, agent_id, "write_to_file")
        target = tmp_path / "must_not_exist.txt"
        steps = json.dumps([
            {"app_id": "write_to_file", "tab_label": "write", "params": {
                "filePath": str(target), "content": "nope",
            }},
        ])
        res = _execute(services, agent_id, {"recipe": "custom", "stepsJson": steps})
        assert res["success"] is True
        assert "mode" not in res
        assert res["opened_tabs"] == 1
        assert res["step_count"] == 1
        assert not target.exists(), "stage mode must never execute a step"

        # Explicit mode="stage" behaves the same.
        res2 = _execute(services, agent_id, {
            "mode": "stage", "recipe": "custom", "stepsJson": steps,
        })
        assert res2["success"] is True
        assert res2["opened_tabs"] == 1
        assert not target.exists()
    finally:
        stop_services(services)


def test_run_three_step_pipeline_binds_earlier_outputs(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        for app_id in ("workflow", "read_from_file", "write_to_file"):
            install_app(services, agent_id, app_id)
        out, steps = _seed_pipeline(tmp_path)

        res = _execute(services, agent_id, {
            "mode": "run", "recipe": "custom", "stepsJson": steps,
        })
        assert res["success"] is True, res
        assert res["mode"] == "run"
        assert res["step_count"] == 3
        assert res["executed_count"] == 3
        assert res["first_failure"] is None
        assert [s["status"] for s in res["steps"]] == ["ok", "ok", "ok"]
        assert [s["label"] for s in res["steps"]] == ["read", "write", "verify"]
        # Step 2 consumed step 1's content via a token; step 3 consumed step 2's
        # path via a token.
        assert out.read_text(encoding="utf-8") == "alpha\nbeta\n"
        for row in res["steps"]:
            assert row["duration_ms"] >= 0
            assert isinstance(row["result_summary"], str) and row["result_summary"]
    finally:
        stop_services(services)


def test_run_loads_handlers_that_were_registered_lazily(tmp_path: Path) -> None:
    """The API server registers handlers lazily; a step's app may not be loaded yet."""
    services, agent_id = make_services(tmp_path)
    try:
        for app_id in ("workflow", "read_from_file", "write_to_file"):
            install_app(services, agent_id, app_id)
        manager = services["app_tab_mgr"]
        for app_id in ("read_from_file", "write_to_file"):
            del manager._handlers[app_id]
        manager.scan_app_handlers(str(ROOT / "apps"), lazy=True)
        out, steps = _seed_pipeline(tmp_path)

        res = _execute(services, agent_id, {
            "mode": "run", "recipe": "custom", "stepsJson": steps,
        })

        assert res["success"] is True, res
        assert out.read_text(encoding="utf-8") == "alpha\nbeta\n"
    finally:
        stop_services(services)


def test_run_stop_on_error_skips_remaining_steps(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        for app_id in ("workflow", "read_from_file", "write_to_file"):
            install_app(services, agent_id, app_id)
        target = tmp_path / "never.txt"
        steps = json.dumps([
            {"app_id": "read_from_file", "label": "missing", "params": {
                "filePath": str(tmp_path / "does-not-exist.txt"),
            }},
            {"app_id": "write_to_file", "label": "write", "params": {
                "filePath": str(target), "content": "x",
            }},
        ])
        res = _execute(services, agent_id, {
            "mode": "run", "recipe": "custom", "stepsJson": steps,
        })
        assert res["success"] is False
        assert [s["status"] for s in res["steps"]] == ["error", "skipped"]
        assert res["first_failure"]["index"] == 1
        assert res["first_failure"]["label"] == "missing"
        assert res["next_step_hints"][0]["kind"] == "retry"
        assert not target.exists()

        # stopOnError=false keeps going after a failed step (overall still fails).
        res_continue = _execute(services, agent_id, {
            "mode": "run", "recipe": "custom", "stepsJson": steps,
            "stopOnError": False,
        })
        assert res_continue["success"] is False
        assert [s["status"] for s in res_continue["steps"]] == ["error", "ok"]
        assert res_continue["executed_count"] == 2
        assert target.exists()
    finally:
        stop_services(services)


def test_run_unresolved_token_is_a_clear_error(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        for app_id in ("workflow", "read_from_file", "write_to_file"):
            install_app(services, agent_id, app_id)
        seed = tmp_path / "seed.txt"
        seed.write_text("hello\n", encoding="utf-8")
        target = tmp_path / "never.txt"
        steps = json.dumps([
            {"app_id": "read_from_file", "label": "read", "params": {
                "filePath": str(seed),
            }},
            {"app_id": "write_to_file", "label": "write", "params": {
                "filePath": str(target), "content": "{{read.nope}}",
            }},
        ])
        res = _execute(services, agent_id, {
            "mode": "run", "recipe": "custom", "stepsJson": steps,
        })
        assert res["success"] is False
        assert res["steps"][0]["status"] == "ok"
        assert res["steps"][1]["status"] == "error"
        assert "nope" in res["steps"][1]["result_summary"]
        assert res["first_failure"]["index"] == 2
        assert not target.exists(), "unresolved tokens must not reach the app"
        assert res["next_step_hints"][0]["kind"] == "fix"
        assert res["next_step_hints"][0]["action"] == {}
        assert "{{" not in json.dumps(res["next_step_hints"][0]["action"])
    finally:
        stop_services(services)


def test_run_token_may_only_bind_earlier_steps(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        for app_id in ("workflow", "read_from_file", "write_to_file"):
            install_app(services, agent_id, app_id)
        target = tmp_path / "never.txt"
        steps = json.dumps([
            {"app_id": "write_to_file", "label": "write", "params": {
                "filePath": str(target), "content": "{{verify.content}}",
            }},
            {"app_id": "read_from_file", "label": "verify", "params": {
                "filePath": str(tmp_path / "seed.txt"),
            }},
        ])
        res = _execute(services, agent_id, {
            "mode": "run", "recipe": "custom", "stepsJson": steps,
        })
        assert res["success"] is False
        assert res["executed_count"] == 0
        assert "earlier step" in res["error"]
        assert not target.exists()
    finally:
        stop_services(services)


def test_run_unknown_and_uninstalled_apps_fail_before_execution(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "workflow")
        install_app(services, agent_id, "read_from_file")
        seed = tmp_path / "seed.txt"
        seed.write_text("x\n", encoding="utf-8")

        unknown = _execute(services, agent_id, {
            "mode": "run", "recipe": "custom", "stepsJson": json.dumps([
                {"app_id": "definitely_not_an_app", "label": "nope"},
            ]),
        })
        assert unknown["success"] is False
        assert unknown["steps"][0]["status"] == "error"
        assert "unknown app" in unknown["steps"][0]["result_summary"]

        uninstalled = _execute(services, agent_id, {
            "mode": "run", "recipe": "custom", "stepsJson": json.dumps([
                {"app_id": "list_directory", "label": "ls", "params": {"path": str(tmp_path)}},
            ]),
        })
        assert uninstalled["success"] is False
        assert uninstalled["steps"][0]["status"] == "error"
        assert "not installed" in uninstalled["steps"][0]["result_summary"]
    finally:
        stop_services(services)


def test_run_tab_persists_only_capped_outcomes(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        for app_id in ("workflow", "read_from_file"):
            install_app(services, agent_id, app_id)
        seed = tmp_path / "big.txt"
        seed.write_text("z" * 5000, encoding="utf-8")
        steps = json.dumps([
            {"app_id": "read_from_file", "label": "big", "params": {
                "filePath": str(seed), "max_chars": 3000,
            }},
        ])
        dispatch(services, agent_id, {
            "command": "open", "app_id": "workflow", "tab_label": "pipeline",
            "params": {"mode": "run"},
        })
        res = _execute(services, agent_id, {
            "mode": "run", "recipe": "custom", "stepsJson": steps,
            "tab_label": "pipeline", "maxChars": 300,
        })
        assert res["success"] is True

        records = [r for r in services["app_tab_mgr"].list_open_apps(agent_id)
                   if r.app_id == "workflow" and r.tab_label == "pipeline"]
        assert records, "workflow result tab should exist"
        stored = records[0].params or ""
        # The raw 3000-char read window is never persisted; only bounded rows,
        # which may carry the short preview from the read summary.
        assert "z" * 361 not in stored
        assert len(stored) <= 4000
        assert all(
            len(row["result_summary"]) <= 360
            for row in json.loads(stored)["result"]["steps"]
        )
    finally:
        stop_services(services)


def test_run_succeeds_when_only_a_step_summary_is_clipped(tmp_path: Path) -> None:
    """Reading an ordinary file must not fail the run because its preview is long."""
    services, agent_id = make_services(tmp_path)
    try:
        for app_id in ("workflow", "read_from_file"):
            install_app(services, agent_id, app_id)
        seed = tmp_path / "notes.md"
        seed.write_text("\n".join(f"line {i}: ordinary text" for i in range(80)), encoding="utf-8")
        res = _execute(services, agent_id, {
            "mode": "run", "recipe": "custom", "stepsJson": json.dumps([
                {"app_id": "read_from_file", "label": "read", "params": {"filePath": str(seed)}},
            ]),
        })
        assert res["steps"][0]["status"] == "ok"
        assert res["success"] is True
        assert res["error"] == ""
        assert res["truncated"] is True  # the clipped summary is still reported
    finally:
        stop_services(services)


def test_run_caps_steps_strings_and_rows(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        for app_id in ("workflow", "read_from_file"):
            install_app(services, agent_id, app_id)
        seed = tmp_path / "seed.txt"
        seed.write_text("z" * 4000, encoding="utf-8")
        steps = json.dumps([
            {"app_id": "read_from_file", "label": f"r{i}", "params": {
                "filePath": str(seed), "max_chars": 3000,
            }}
            for i in range(10)
        ])
        res = _execute(services, agent_id, {
            "mode": "run", "recipe": "custom", "stepsJson": steps,
            "maxSteps": 3, "maxChars": 120,
        })
        assert res["step_count"] == 3
        assert len(res["steps"]) == 3
        assert res["dropped_steps"] == 7
        assert res["truncated"] is True
        assert res["success"] is False
        assert len(res["plan"]) <= 160  # shared truncate_text leaves a short suffix
        for row in res["steps"]:
            assert len(row["result_summary"]) <= 160
        # Ready-to-paste hints are capped too.
        res2 = _execute(services, agent_id, {
            "mode": "run", "recipe": "custom", "maxChars": 300,
            "stepsJson": json.dumps([
                {"app_id": "read_from_file", "label": "big", "params": {
                    "filePath": str(tmp_path / "missing.txt") + "x" * 3000,
                }},
            ]),
        })
        assert res2["success"] is False
        assert len(res2["next_step_hints"]) <= 3
        hint_action = res2["next_step_hints"][0]["action"]
        assert len(json.dumps(hint_action)) <= 900
        assert all(
            not isinstance(v, str) or len(v) <= 240 for v in hint_action.values()
        )
    finally:
        stop_services(services)
