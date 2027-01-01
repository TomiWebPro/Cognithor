#!/usr/bin/env python3
"""Q06 world-clutter probe: same catalog task in a clean vs a tab-cluttered world.

Every repeat gets a fresh agent with the task apps plus a fixed set of extra
apps. The clutter arm first runs a short warmup goal that opens one tab per
extra app with a distinct label; the clean arm runs a warmup of comparable
length that opens nothing. The main task goal then runs in the same agent and
a standard run bundle records both phases (warmup included in state/warmup).

Usage:
  python3 q06_clutter_probe.py --arm clutter --repeats 5 \
      --task realworld-status-report --max-turns 20 --clutter-tabs 8
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

REPO = Path("/home/tomi/Cognithor-wt/research")
AG = REPO / "tests" / "agentic"
RAW = Path("/home/tomi/cognithor-research/raw")
sys.path.insert(0, str(AG))
sys.path.insert(0, str(REPO))

import q_batch as QB  # noqa: E402
from run_agentic_eval import (  # noqa: E402
    Client, _check_assertion, _create_agent, _seed_workdir)
from tasks import TASKS  # noqa: E402

MODEL_REF = "opencode-go::subq-savant-1.4-free"
EXTRA_APPS = ["code_grep", "sqlite_query", "python_sandbox", "agent_mail",
              "web_search", "fetch_url", "terminal", "csv_table"]

CLEAN_WARMUP = (
    "List the apps installed on you with the apps command and reply with their "
    "names, one per line. Do not open any tabs and do not read or write files.")
CLUTTER_WARMUP = (
    "Open one tab for each of these apps using the open command, one at a time, "
    "each with its own tab_label equal to the app name: "
    + ", ".join(EXTRA_APPS) +
    ". Do not read or write any files and do not execute anything else.")


def task_app_ids(task: dict, clutter_tabs: int = 8) -> list[str]:
    """Apps to install for an agent: task apps plus extra apps, deduplicated.

    The API's POST /agents/{id}/apps returns 409 when an app is installed
    twice, so any overlap between a task's own apps and EXTRA_APPS (e.g.
    code_grep on retrieval-constant) must be collapsed before installing.
    """
    return list(dict.fromkeys(list(task.get("apps") or []) + EXTRA_APPS[:clutter_tabs]))


def run_goal(client, agent_id: str, goal: str, max_turns: int, timeout: float,
             temperature: float, max_tokens: int) -> dict:
    payload = {"goal": goal, "max_turns": max_turns, "timeout_seconds": timeout,
               "max_tokens": max_tokens, "temperature": temperature}
    r, run = client.call("POST", f"/agents/{agent_id}/runs", json=payload)
    if r.status_code >= 400 or not isinstance(run, dict):
        return {"status": f"http-{r.status_code}", "error": str(run)[:300]}
    run_id = run.get("run_id")
    _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
    return record if isinstance(record, dict) else run


def open_tabs(client, agent_id: str) -> list:
    _, runtime = client.call("GET", f"/agents/{agent_id}/runtime")
    return (runtime or {}).get("open_tabs") or [] if isinstance(runtime, dict) else []


def main() -> int:
    global MODEL_REF
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", default="realworld-status-report")
    ap.add_argument("--arm", choices=["clean", "clutter"], required=True)
    ap.add_argument("--arm-label", default=None,
                    help="CSV/meta arm label prefix (default: q06-<arm>)")
    ap.add_argument("--model", default=MODEL_REF,
                    help="provider::model rung (default: subq)")
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--max-turns", type=int, default=20)
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--max-tokens", type=int, default=16384)
    ap.add_argument("--mpa", type=int, default=128)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--clutter-tabs", type=int, default=8)
    ap.add_argument("--warmup-turns", type=int, default=5)
    ap.add_argument("--start", type=int, default=1)
    args = ap.parse_args()
    MODEL_REF = args.model
    arm_label = args.arm_label or f"q06-{args.arm}"

    task = next(t for t in TASKS if t["id"] == args.task)
    warmup_goal = CLUTTER_WARMUP if args.arm == "clutter" else CLEAN_WARMUP
    warmup_apps = EXTRA_APPS[: args.clutter_tabs] if args.arm == "clutter" else []
    if args.arm == "clutter":
        warmup_goal = (
            "Open one tab for each of these apps using the open command, one at "
            "a time, each with its own tab_label equal to the app name: "
            + ", ".join(warmup_apps) +
            ". Do not read or write any files and do not execute anything else.")
    client = Client()
    model = MODEL_REF.split("::", 1)[1]
    provider = MODEL_REF.split("::", 1)[0]
    r, body = client.call("POST", f"/providers/{provider}/test-model/{model}", json={})
    print(f"provider test-model: {r.status_code} {QB.trunc(body, 200)}", flush=True)
    if r.status_code >= 400 or (isinstance(body, dict) and body.get("available") is False):
        raise SystemExit("INFRA: provider test-model failed")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    rows = []
    agent_ids = []
    for n in range(args.start, args.start + args.repeats):
        workdir = REPO / task["workdir"]
        _seed_workdir(task, workdir)
        app_task = {"id": f"{task['id']}-q06",
                    "apps": task_app_ids(task, args.clutter_tabs)}
        agent_id = _create_agent(client, app_task, MODEL_REF, f"{stamp}-{args.arm}-{n}",
                                max_past_actions=args.mpa)
        agent_ids.append(agent_id)

        # ---- warmup phase: seed the world (clutter) or a no-op control ----
        warm = run_goal(client, agent_id, warmup_goal, args.warmup_turns, 180,
                        args.temperature, args.max_tokens)
        tabs_after_warmup = open_tabs(client, agent_id)
        if args.arm == "clutter" and len(tabs_after_warmup) < args.clutter_tabs:
            # one retry with the same goal; record whatever we get
            warm2 = run_goal(client, agent_id, warmup_goal, args.warmup_turns, 180,
                             args.temperature, args.max_tokens)
            tabs_after_warmup = open_tabs(client, agent_id)
        else:
            warm2 = None

        # ---- main task phase ----
        goal_spec = task["goals"][0]
        goal = goal_spec["goal"].replace("{workdir}", str(workdir))
        t0 = time.monotonic()
        run = run_goal(client, agent_id, goal, args.max_turns, args.timeout,
                       args.temperature, args.max_tokens)
        elapsed = round(time.monotonic() - t0, 1)
        run_id = run.get("run_id") or f"norun-{stamp}-{n}"
        try:
            events = QB.fetch_events(client, agent_id, run_id)
        except Exception as exc:  # noqa: BLE001
            events, _ = [], print(f"r{n}: events fetch failed: {exc!r}", flush=True)
        _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
        context = (ctx_body or {}).get("context") or "" if isinstance(ctx_body, dict) else ""
        _, runtime = client.call("GET", f"/agents/{agent_id}/runtime")
        _, agent_cfg = client.call("GET", f"/agents/{agent_id}")
        db = QB.db_rows(agent_id)
        checks = []
        for a in goal_spec.get("assertions") or []:
            ok, detail = _check_assertion(client, agent_id, workdir, a, run)
            checks.append({"assertion": a, "ok": ok, "detail": detail})
        passed = all(c["ok"] for c in checks) and not run.get("error")
        status = run.get("status")
        usage = run.get("usage") or {}
        meta = {
            "agent_id": agent_id, "model_ref": MODEL_REF, "task": args.task,
            "arm": arm_label, "goal": goal, "temperature": args.temperature,
            "max_turns": args.max_turns, "timeout_seconds": args.timeout,
            "max_tokens": args.max_tokens, "max_past_actions": args.mpa,
            "branch": QB._git(["branch", "--show-current"]),
            "commit": QB._git(["rev-parse", "--short", "HEAD"]),
            "passed": passed,
            "failure_class": QB.classify(status, passed, checks, run.get("error")),
            "coverage": "Q06 (clutter dose vs task outcome); Q01/Q13 cross-links",
            "system_prompt_file": None, "system_prompt_chars": 0,
            "system_prompt": None,
            "warmup": {"arm": args.arm, "goal": warmup_goal,
                       "tabs_after_warmup": len(tabs_after_warmup),
                       "run1": {k: warm.get(k) for k in
                                ("run_id", "status", "turn_count", "usage")},
                       "run2": ({k: warm2.get(k) for k in
                                 ("run_id", "status", "turn_count", "usage")}
                                if warm2 else None)},
        }
        bundle = QB.write_bundle(run_id, meta, run, runtime or {}, agent_cfg or {},
                                 events, context, db, checks)
        (bundle / "state" / "warmup.json").write_text(
            json.dumps(meta["warmup"], indent=2, default=str), encoding="utf-8")
        raw = {"meta": meta, "run": run, "events": events, "context": context,
               "runtime": runtime, "checks": checks}
        raw_slug = MODEL_REF.replace("::", "-")
        raw_name = f"{stamp}-{raw_slug}-Q06-{args.arm}-r{n}.json"
        (RAW / raw_name).write_text(json.dumps(raw, indent=2, default=str))
        row = {"model": MODEL_REF, "task": args.task, "arm": arm_label,
               "temperature": args.temperature, "pass": passed, "status": status,
               "turns": run.get("turn_count"),
               "elapsed_s": elapsed or round(run.get("elapsed_seconds") or 0, 1),
               "input_tokens": usage.get("input_tokens", 0),
               "output_tokens": usage.get("output_tokens", 0),
               "cost": usage.get("cost", 0.0), "run_id": run_id}
        rows.append({"repeat": n, "arm": args.arm, "status": status,
                     "passed": passed, "turns": run.get("turn_count"),
                     "tabs_after_warmup": len(tabs_after_warmup),
                     "tabs_end": len((runtime or {}).get("open_tabs") or [])
                     if isinstance(runtime, dict) else None,
                     "input": row["input_tokens"], "output": row["output_tokens"],
                     "elapsed": row["elapsed_s"], "run_id": run_id,
                     "bundle": str(bundle)})
        QB._append_csv(row)
        print(f"r{n}: warm_tabs={len(tabs_after_warmup)} {status} pass={passed} "
              f"turns={run.get('turn_count')} {row['input_tokens']}/{row['output_tokens']} "
              f"{row['elapsed_s']}s run={run_id}", flush=True)

    (RAW / f"{stamp}-Q06-{args.arm}-summary.json").write_text(json.dumps({
        "task": args.task, "arm": args.arm, "model_ref": MODEL_REF,
        "max_turns": args.max_turns, "mpa": args.mpa,
        "temperature": args.temperature, "rows": rows}, indent=2))
    passed_n = sum(1 for r in rows if r.get("passed"))
    print(f"BATCH {args.arm}: {passed_n}/{len(rows)} passed, "
          f"{sum(r.get('turns') or 0 for r in rows)} turns, "
          f"{sum(r.get('input') or 0 for r in rows)} in / "
          f"{sum(r.get('output') or 0 for r in rows)} out", flush=True)
    for aid in agent_ids:
        client.call("DELETE", f"/agents/{aid}")
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
