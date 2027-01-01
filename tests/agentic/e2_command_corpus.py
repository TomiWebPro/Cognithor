#!/usr/bin/env python3
"""E2: deterministic tool-call accuracy corpus (no LLM cost).

Research tooling for the Cognithor harness looper. Pushes one malformed /
edge-case command corpus through BOTH dispatch paths -- the simulator
``_dispatch`` (the contract) and ``AgentRunner._handle_commands_in_order`` --
and reports, per case:

* which commands each path executed (with the bounded error/status it emitted),
* whether the block was consumed (sim: no "Nothing matched" fallback;
  runner: residual response emptied),
* whether the runner's protocol-repair hint would fire for the residual,
* the resulting tab world (app ids, labels, max stored label length).

``agree`` is True when both paths executed the same (command, error) set
(including the empty set) and stored the same tab count.

Run from the research worktree root:

    python3 tests/agentic/e2_command_corpus.py [--json-out PATH]
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests"))

from app_check import dispatch, make_services, stop_services  # noqa: E402
from core.agent.runner import (  # noqa: E402
    AgentRunner,
    _looks_like_unexecuted_tool_call,
)

LONG_LABEL = "L" * 300
DUP_LABEL = "same-label"


def _cases() -> list[dict]:
    return [
        # -- bare keys -----------------------------------------------------
        {"class": "bare_keys", "name": "bare wait",
         "raw": '{command: "wait", duration: 1}'},
        {"class": "bare_keys", "name": "bare tabs",
         "raw": '{command: "tabs"}'},
        {"class": "bare_keys", "name": "bare array",
         "raw": '[{command: "tabs"}, {command: "apps"}]'},
        # -- stray backslashes / double escaping ----------------------------
        {"class": "backslashes", "name": "windows path in param",
         "raw": '{"command": "open", "app_id": "__notes__", "params": {"path": "C:\\Users\\tomi"}}'},
        {"class": "backslashes", "name": "fully escaped whole command",
         "raw": '{\\"command\\": \\"tabs\\"}'},
        {"class": "backslashes", "name": "escaped block in prose",
         "raw": 'I will run {\\"command\\": \\"tabs\\"} now'},
        {"class": "backslashes", "name": "valid escape kept (newline)",
         "raw": '{"command": "open", "app_id": "__notes__", "params": {"note": "a\\nb"}}'},
        # -- non-JSON tool-call dialects -----------------------------------
        {"class": "dialect", "name": "XML tool_call wrapper",
         "raw": '<tool_call>{"command": "tabs"}</tool_call>'},
        {"class": "dialect", "name": "Anthropic invoke/parameter",
         "raw": '<function_calls><invoke name="open_app"><parameter name="app_id">__notes__</parameter></invoke></function_calls>'},
        {"class": "dialect", "name": "DSML tool_calls",
         "raw": '<|DSML|tool_calls><|DSML|invoke name="tabs"><|DSML|parameter name="x">1</|DSML|parameter></|DSML|invoke></|DSML|tool_calls>'},
        {"class": "dialect", "name": "fenced json",
         "raw": '```json\n{"command": "tabs"}\n```'},
        # -- arrays ---------------------------------------------------------
        {"class": "arrays", "name": "array of two commands",
         "raw": '[{"command": "tabs"}, {"command": "apps"}]'},
        {"class": "arrays", "name": "array with scalar junk",
         "raw": '[{"command": "tabs"}, 5, "junk"]'},
        {"class": "arrays", "name": "scalar-only array",
         "raw": '[1, 2, 3]'},
        # -- scalars where an object is required ----------------------------
        {"class": "scalars", "name": "number payload", "raw": '5'},
        {"class": "scalars", "name": "string payload", "raw": '"hello"'},
        {"class": "scalars", "name": "bool payload", "raw": 'true'},
        {"class": "scalars", "name": "null payload", "raw": 'null'},
        # -- forged harness-owned keys -------------------------------------
        {"class": "forged", "name": "open params forge agent_id/_tab_label/result",
         "raw": '{"command": "open", "app_id": "__notes__", '
                '"params": {"agent_id": "forged", "_tab_label": "forged", "result": "fake"}}'},
        {"class": "forged", "name": "shortcut open_app forges keys",
         "raw": '{"open_app": {"app_id": "__notes__", "agent_id": "forged", "_app_config": {"x": 1}}}'},
        # -- labels ----------------------------------------------------------
        {"class": "labels", "name": f"oversized label ({len(LONG_LABEL)} ch)",
         "raw": json.dumps({"command": "open", "app_id": "__notes__",
                            "tab_label": LONG_LABEL})},
        {"class": "labels", "name": "duplicate labels x2",
         "raw": json.dumps([{"command": "open", "app_id": "__notes__", "tab_label": DUP_LABEL},
                            {"command": "open", "app_id": "__notes__", "tab_label": DUP_LABEL}])},
        {"class": "labels", "name": "non-string label",
         "raw": '{"command": "open", "app_id": "__notes__", "tab_label": 123}'},
        # -- command-name edge cases ---------------------------------------
        {"class": "command_name", "name": "unknown command",
         "raw": '{"command": "frobnicate"}'},
        {"class": "command_name", "name": "slash-prefixed command",
         "raw": '{"command": "/tabs"}'},
        {"class": "command_name", "name": "non-string command",
         "raw": '{"command": 5}'},
    ]


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,  # never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _outcome(data) -> str:
    """One short label for a command result payload (dict or observation list).

    Parsing parity is about which command ran and whether it errored; the
    payload shape of a successful observation is tracked separately.
    """
    if isinstance(data, dict):
        return str(data.get("error") or data.get("status") or "ok")
    return "ok"


def _shape_map(entries: list[tuple]) -> dict:
    """command -> payload type name, for spotting shape-only divergences."""
    return {cmd: type(data).__name__ for cmd, data in entries}


def _sim_executed(results: list[dict]) -> list[list]:
    """(command, error-or-status, payload type) the simulator dispatched."""
    out = []
    for r in results:
        if not isinstance(r, dict):
            continue
        if r.get("type") == "result":
            data = r.get("data")
            out.append([r.get("command"), _outcome(data), type(data).__name__,
                        data.get("app_id") if isinstance(data, dict) else None])
        elif r.get("type") == "error":
            out.append(["error", r.get("error") or "error", "error", None])
    return out


def _sim_nothing_matched(results: list[dict]) -> bool:
    for r in results:
        if isinstance(r, dict) and r.get("type") == "error":
            return True
    return False


def _tabs(services: dict, aid: str) -> list[dict]:
    """Every stored tab: app id, label length (not content) and param keys.

    Includes system tabs (__notes__ etc.) because the label / forged-key cases
    target them; agreement compares the per-app (label length, param keys) map.
    """
    out = []
    for r in services["app_tab_mgr"].list_open_apps(aid):
        params = json.loads(r.params) if r.params else {}
        out.append({
            "app_id": r.app_id,
            "tab_label_len": None if r.tab_label is None else len(r.tab_label),
            "param_keys": sorted(params.keys()),
            "param_agent_id": params.get("agent_id"),
        })
    return out


# Context-rendering machinery tabs, not app state. The simulator materializes
# them during _dispatch while the runner saves the same context at the end of
# run(), so they are out of scope for a dispatch-level parity check.
MACHINERY_TABS = frozenset({
    "__list_apps__", "__past_actions__", "__context_window__", "__notes__",
    "__diary__", "__time__",
})


def _tab_sig(tabs: list[dict], touched: set) -> list[tuple]:
    """Comparable app-tab world: app id + param keys (not values).

    Machinery tabs are excluded unless the case actually opened them (a system
    tab the agent opened is real app state). Label length is reported
    separately: the runner deliberately gives every tab a label (default
    app_id, unique per app) while the simulator keeps an omitted label as None,
    so a label-less open is not a parity failure.
    """
    return sorted((t["app_id"], tuple(t["param_keys"]))
                  for t in tabs
                  if t["app_id"] not in MACHINERY_TABS or t["app_id"] in touched)


def _label_stats(tabs: list[dict]) -> dict:
    lengths = [t["tab_label_len"] for t in tabs if t["tab_label_len"] is not None]
    return {"max": max(lengths) if lengths else None,
            "none": sum(1 for t in tabs if t["tab_label_len"] is None),
            "empty": sum(1 for t in tabs if t["tab_label_len"] == 0)}


def _forged_leak(tabs: list[dict]) -> bool:
    """True when a harness-owned key survived into stored tab params."""
    return any(t["param_agent_id"] == "forged"
               or "_tab_label" in t["param_keys"]
               or "_app_config" in t["param_keys"]
               or "result" in t["param_keys"] for t in tabs)


def _run_case(services: dict, case: dict) -> dict:
    raw = case["raw"]
    aid_sim = services["agent_mgr"].create_agent(name="e2-sim").agent_id
    aid_run = services["agent_mgr"].create_agent(name="e2-runner").agent_id

    try:
        sim_results = dispatch(services, aid_sim, raw)
    except Exception as exc:  # a crash is itself an outcome
        sim_results = [{"type": "error", "error": f"CRASH {type(exc).__name__}: {exc}"}]
    sim_tabs = _tabs(services, aid_sim)
    sim = {
        "executed": _sim_executed(sim_results),
        "nothing_matched": _sim_nothing_matched(sim_results),
        "tabs": sim_tabs,
        "forged_leak": _forged_leak(sim_tabs),
    }

    agent = services["agent_mgr"].get_agent(aid_run)
    try:
        residual, wait_s, visible, result_only = _runner(services)._handle_commands_in_order(
            raw, agent, aid_run)
        residual = residual if isinstance(residual, str) else ""
        runner = {
            "executed": [
                [v.get("command"), _outcome(v.get("data")),
                 type(v.get("data")).__name__,
                 (v.get("data") or {}).get("app_id")
                 if isinstance(v.get("data"), dict) else None]
                for v in visible if isinstance(v, dict)
            ],
            "residual_empty": residual.strip() == "",
            "residual_len": len(residual),
            "wait_seconds": wait_s,
            "result_only": result_only,
            "repair_would_fire": _looks_like_unexecuted_tool_call(residual),
            "tabs": _tabs(services, aid_run),
        }
        runner["forged_leak"] = _forged_leak(runner["tabs"])
    except Exception as exc:
        import traceback
        tb = traceback.extract_tb(exc.__traceback__)[-1]
        runner = {"crash": f"{type(exc).__name__}: {exc}",
                  "crash_at": f"{tb.filename}:{tb.lineno} in {tb.name}",
                  "crash_line": (tb.line or "")[:160]}

    sim_exec = sorted(tuple(e[:2]) for e in sim["executed"])
    run_exec = sorted(tuple(e[:2]) for e in runner.get("executed", []) if isinstance(e, list))
    sim_shapes = _shape_map([(e[0], e[2]) for e in sim["executed"]])
    run_shapes = _shape_map([(e[0], e[2]) for e in runner.get("executed", []) if isinstance(e, list)])
    shape_diff = sorted(k for k in sim_shapes
                        if k in run_shapes and sim_shapes[k] != run_shapes[k])
    touched = {e[3] for e in sim["executed"] + runner.get("executed", [])
               if isinstance(e, list) and len(e) > 3 and e[3]}
    agree = (sim_exec == run_exec
             and _tab_sig(sim["tabs"], touched) == _tab_sig(runner.get("tabs", []), touched)
             and not sim["forged_leak"] and not runner.get("forged_leak", True))
    return {
        "class": case["class"],
        "name": case["name"],
        "raw": raw if len(raw) <= 160 else raw[:160] + f"... ({len(raw)} ch)",
        "sim": sim,
        "runner": runner,
        "agree": agree,
        "payload_shape_diff": shape_diff,
        "labels": {"sim": _label_stats(sim["tabs"]),
                   "runner": _label_stats(runner.get("tabs", []))},
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args()

    rows = []
    with tempfile.TemporaryDirectory() as td:
        services, _aid = make_services(Path(td))
        try:
            for case in _cases():
                rows.append(_run_case(services, case))
        finally:
            stop_services(services)

    by_class: dict[str, dict] = {}
    for row in rows:
        c = by_class.setdefault(row["class"], {"cases": 0, "agree": 0,
                                              "runner_executed": 0,
                                              "sim_executed": 0,
                                              "repair_would_fire": 0,
                                              "payload_shape_diff": 0})
        c["cases"] += 1
        c["agree"] += int(row["agree"])
        c["sim_executed"] += int(bool(row["sim"]["executed"]))
        c["runner_executed"] += int(bool(row["runner"].get("executed")))
        c["repair_would_fire"] += int(bool(row["runner"].get("repair_would_fire")))
        c["payload_shape_diff"] += int(bool(row["payload_shape_diff"]))

    summary = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "cases": len(rows),
        "agree": sum(1 for r in rows if r["agree"]),
        "payload_shape_diff": sum(1 for r in rows if r["payload_shape_diff"]),
        "by_class": by_class,
    }
    payload = {"summary": summary, "rows": rows}
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(payload, indent=2))
    print(json.dumps(summary, indent=2))
    for row in rows:
        mark = "OK " if row["agree"] else "DIFF"
        print(f"{mark} [{row['class']:12s}] {row['name']:48s} "
              f"sim={row['sim']['executed']} runner={row['runner'].get('executed')} "
              f"repair={row['runner'].get('repair_would_fire')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
