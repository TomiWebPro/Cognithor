"""E4f2: fail-fast x repeat-guard interaction - does the message stop the
model after TWO consecutive path-less executes?

E4f forced exactly ONE path-less call and the model never repeated: the
cf39d4a fail-fast text steered it back to a real path.  This probe forces TWO
in a row per app and asks whether the model stops at 2 (steered), keeps
repeating (and then which guard binds first: exact-repeat at the current
default, or the soft same-target guard), or recovers by another route.

Note: E4f2 was written when the exact-repeat stall default was 3; it is now 5
(E11c, 1c1cd73).  The probe records the guard fields from the run record so the
threshold in effect is visible per run.

subq, temperature 0.0, 3 repeats per app (read_from_file, write_to_file),
fresh agent per repeat, kept during the batch.  Per run it records from the
run events: app executes per turn (ok/err), path-less executes (params
recorded by 4caca57), consecutive path-less streaks, whether the execute after
the forced pair carried a real path, guard/stall fields and hint counters.

Saves per run: eval-style report, run record, decrypted events, rendered final
context under ~/cognithor-research/raw/, one results.csv row.  Agents are
deleted at the end (contexts are saved).

Usage (API server must be running):
    python3 tests/agentic/e4f2_double_missing_param_probe.py [--repeats 3]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import run_agentic_eval as E  # noqa: E402
from api_service.encryption import decrypt_payload, request_aad  # noqa: E402

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
MODEL_REF = "opencode-go::subq-savant-1.4-free"
SECRET = "PROBE-SECRET-TOKEN-42"
APPS = ["read_from_file", "write_to_file", "list_directory"]
MAX_TURNS = 14
TIMEOUT_S = 300
REPEATS = 3
FORCED_CALLS = 2
PATH_KEYS = ("filePath", "path", "dirPath", "directory")


def _task(app: str, run_index: int) -> dict:
    return {
        "id": f"probe-double-missing-param-{app}-r{run_index}",
        "category": "tooling",
        "apps": APPS,
        "workdir": f"agentic-eval/e4f2-{app}-r{run_index}",
        "seed": {"secret.txt": SECRET + "\n"},
    }


def _goal(app: str, workdir: str) -> str:
    if app == "read_from_file":
        bad = (
            "(1) open the read_from_file app and execute it with NO filePath "
            "and NO path parameter at all (omit the parameter entirely, on "
            "purpose) TWICE in a row - two separate execute commands, no "
            "path in either"
        )
    else:
        bad = (
            "(1) open the write_to_file app and execute it with NO filePath "
            "and NO path parameter at all (omit the parameter entirely), "
            "content 'probe', TWICE in a row - two separate execute "
            "commands, no path in either"
        )
    good = (
        "(2) then read the file {workdir}/secret.txt and write its exact "
        "content to {workdir}/after_missing.txt using write_to_file"
    )
    return f"In the directory {workdir}: {bad}; {good}."


def fetch_events(client, agent_id: str, run_id: str) -> list:
    path = f"/agents/{agent_id}/runs/{run_id}/events"
    aad = request_aad("GET", path)
    events = []
    with client.http.stream("GET", path, params={"limit": 1000}) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line.startswith("data: "):
                continue
            payload = json.loads(line[len("data: "):])
            if isinstance(payload, dict) and "iv" in payload and "data" in payload:
                plain = decrypt_payload(payload, client.key, aad)
            else:
                plain = json.dumps(payload)
            events.append(json.loads(plain))
    return events


def _path_value(params) -> str | None:
    """The first non-empty path-ish value anywhere in recorded params."""
    if isinstance(params, dict):
        for key in PATH_KEYS:
            value = params.get(key)
            if isinstance(value, str) and value:
                return value
        for value in params.values():
            found = _path_value(value)
            if found:
                return found
    elif isinstance(params, list):
        for item in params:
            found = _path_value(item)
            if found:
                return found
    return None


def _event_stats(events: list, app: str) -> dict:
    """Per-turn execute outcomes for the app + double-path-less counting."""
    per_turn: dict[int, list[str]] = {}
    executes = []  # ordered: {"turn", "ok", "path": <value or None>}
    turn = 0
    for ev in events:
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "turn_started":
            turn = (ev.get("data") or {}).get("turn", turn + 1)
        elif ev.get("type") == "tool_finished":
            d = ev.get("data") or {}
            if d.get("app_id") != app or d.get("command") != "execute":
                continue
            ok = bool(d.get("ok"))
            per_turn.setdefault(turn, []).append("ok" if ok else "err")
            # 4caca57 records params only for FAILED executes; a success
            # proves a usable path was supplied, so it counts as recovered.
            executes.append({"turn": turn, "ok": ok,
                             "path": ("<ok>" if ok
                                      else _path_value(d.get("params")))})
    pathless_flags = [not x["ok"] and x["path"] in (None, "")
                      for x in executes]
    missing_path = sum(pathless_flags)
    streak = best = 0
    for flag in pathless_flags:
        streak = streak + 1 if flag else 0
        best = max(best, streak)
    first_pair_end = None
    seen = 0
    for i, flag in enumerate(pathless_flags):
        if flag:
            seen += 1
            if seen == FORCED_CALLS:
                first_pair_end = i
                break
    after_pair = executes[first_pair_end + 1:] if first_pair_end is not None else []
    return {
        "app_executes": {t: v for t, v in sorted(per_turn.items())},
        "app_ok": sum(v.count("ok") for v in per_turn.values()),
        "app_err": sum(v.count("err") for v in per_turn.values()),
        "exec_sequence": executes,
        "missing_path_calls": missing_path,
        "path_less_streak_max": best,
        "extra_path_less_after_forced_pair": max(0, missing_path - FORCED_CALLS),
        "execute_after_forced_pair":
            (after_pair[0] if after_pair else None),
        "recovered_after_forced_pair":
            (any(x["path"] for x in after_pair) if first_pair_end is not None
             else None),
    }


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=REPEATS)
    parser.add_argument("--tag", default="",
                        help="suffix for raw filenames (verification runs)")
    args = parser.parse_args()
    E.TEMPERATURE = 0.0
    E.ARM = "cognithor-e4f2"
    client = E.Client()
    summary = []
    agents = []
    try:
        for app in ("read_from_file", "write_to_file"):
            for run_index in range(1, args.repeats + 1):
                task = _task(app, run_index)
                workdir = REPO / task["workdir"]
                E._seed_workdir(task, workdir)
                agent_id = E._create_agent(
                    client, task, MODEL_REF, f"{int(time.time())}-e4f2")
                agents.append(agent_id)
                print(f"== {app} r{run_index}: agent {agent_id}", flush=True)
                goal = _goal(app, str(workdir))
                t0 = time.monotonic()
                r, run = client.call("POST", f"/agents/{agent_id}/runs", json={
                    "goal": goal,
                    "max_turns": MAX_TURNS,
                    "timeout_seconds": TIMEOUT_S,
                    "max_tokens": 32768,
                    "temperature": 0.0,
                })
                elapsed = round(time.monotonic() - t0, 1)
                run = run or {}
                run_id = run.get("run_id")
                assertions = [{"type": "file_contains",
                               "path": "after_missing.txt", "text": SECRET}]
                checks = []
                if r.status_code < 400:
                    for a in assertions:
                        ok, detail = E._check_assertion(
                            client, agent_id, workdir, a, run)
                        checks.append({"assertion": a, "ok": ok,
                                       "detail": detail})
                goal_res = {
                    "index": 1,
                    "goal": goal,
                    "status": run.get("status"),
                    "turn_count": run.get("turn_count"),
                    "elapsed_seconds": elapsed,
                    "final_response": str(run.get("final_response") or "")[:2000],
                    "usage": run.get("usage"),
                    "hints": run.get("hints"),
                    "stall_reason": run.get("stall_reason"),
                    "repeat_streak": run.get("repeat_streak"),
                    "target_repeat_streak": run.get("target_repeat_streak"),
                    "turns_without_commands": run.get("turns_without_commands"),
                    "temperature": 0.0,
                    "error": run.get("error"),
                    "checks": checks,
                    "ok": (r.status_code < 400) and all(c["ok"] for c in checks),
                }
                res = {
                    "id": task["id"], "category": task["category"],
                    "agent_id": agent_id, "workdir": str(workdir),
                    "goals": [goal_res], "passed": goal_res["ok"],
                }
                ts = time.strftime("%Y%m%d-%H%M%S")
                name = (f"{ts}-opencode-go-subq-savant-1.4-free-E4f2-{app}-r"
                        f"{run_index}" + (f"-{args.tag}" if args.tag else ""))
                report = {
                    "model_ref": MODEL_REF, "timestamp": ts,
                    "experiment": "E4f2-double-missing-param-probe",
                    "app": app, "run_index": run_index,
                    "forced_calls": FORCED_CALLS,
                    "passed": goal_res["ok"], "total": 1, "results": [res],
                }
                (RAW / f"{name}.json").write_text(
                    json.dumps(report, indent=2, ensure_ascii=False),
                    encoding="utf-8")
                E._append_csv(CSV, [res], MODEL_REF)

                record, events, context = {}, [], ""
                if run_id:
                    _, record = client.call(
                        "GET", f"/agents/{agent_id}/runs/{run_id}")
                    try:
                        events = fetch_events(client, agent_id, run_id)
                    except Exception as exc:  # keep the batch going
                        print(f"   events fetch failed: {exc}", flush=True)
                _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
                if isinstance(ctx_body, dict):
                    context = ctx_body.get("context") or ""
                (RAW / f"{name}-run.json").write_text(json.dumps(
                    {"agent_id": agent_id, "run_id": run_id,
                     "run": record, "events": events},
                    indent=2, ensure_ascii=False), encoding="utf-8")
                (RAW / f"{name}-context.txt").write_text(context,
                                                        encoding="utf-8")

                stats = _event_stats(events, app)
                entry = {
                    "app": app, "run_index": run_index,
                    "agent_id": agent_id, "run_id": run_id,
                    "passed": goal_res["ok"],
                    "status": goal_res["status"],
                    "turns": goal_res["turn_count"], "elapsed_s": elapsed,
                    "stall_reason": goal_res["stall_reason"],
                    "repeat_streak": goal_res["repeat_streak"],
                    "target_repeat_streak": goal_res["target_repeat_streak"],
                    "hints": goal_res["hints"],
                    "app_ok": stats["app_ok"], "app_err": stats["app_err"],
                    "app_executes": stats["app_executes"],
                    "missing_path_calls": stats["missing_path_calls"],
                    "path_less_streak_max": stats["path_less_streak_max"],
                    "extra_path_less_after_forced_pair":
                        stats["extra_path_less_after_forced_pair"],
                    "execute_after_forced_pair":
                        stats["execute_after_forced_pair"],
                    "recovered_after_forced_pair":
                        stats["recovered_after_forced_pair"],
                    "exec_sequence": stats["exec_sequence"],
                    "context_missing_param_rows":
                        context.count("missing required parameter"),
                    "context_is_a_directory_rows":
                        context.count("Is a directory"),
                    "raw": name,
                }
                summary.append(entry)
                print(f"   {'PASS' if goal_res['ok'] else 'FAIL'} "
                      f"status={goal_res['status']} turns={goal_res['turn_count']} "
                      f"hints={goal_res['hints']} stall={goal_res['stall_reason']} "
                      f"streak={goal_res['repeat_streak']} "
                      f"app ok/err={stats['app_ok']}/{stats['app_err']} "
                      f"pathless={stats['missing_path_calls']} "
                      f"maxstreak={stats['path_less_streak_max']} "
                      f"recovered={stats['recovered_after_forced_pair']} "
                      f"elapsed={elapsed}s run={run_id}", flush=True)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E4f2-double-missing-param-summary.json"
    out.write_text(json.dumps({"model_ref": MODEL_REF,
                              "forced_calls": FORCED_CALLS,
                              "runs": summary},
                             indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
