"""Probe E17: wrap-up hint content/timing A/B on the realworld task.

The loop emits exactly one close-out hint before the turn cap. This probe
runs `realworld-status-report` x repeats per arm and records, per run, whether
the hint fired, what the model did in the turns after it (writes, final
answer), and the usual pass/turns/tokens - so the wording arm (generic vs
explicit, `COGNITHOR_WRAP_UP_HINT`) and the timing arm (T-2 vs T-4,
`COGNITHOR_WRAP_UP_TURNS_LEFT`) can be compared on close-out rate rather than
pass rate alone.

The knobs are read by the *server* process at run time; this probe only records
which env values the caller exported (restart the server per arm). Unset env is
the production default (generic, T-2).

Per run it saves the eval-style report, the run record with per-turn command
results, decrypted run events and the rendered context under
~/cognithor-research/raw/, and appends one results.csv row per goal. Agents
are kept during the batch, then deleted.

Usage (API server must be running, restarted per arm with the env set):
    COGNITHOR_WRAP_UP_HINT=explicit python3 tests/agentic/e17_wrapup_hint_ab.py \
        --arm explicit --repeats 5
    COGNITHOR_WRAP_UP_HINT=explicit COGNITHOR_WRAP_UP_TURNS_LEFT=4 \
        python3 tests/agentic/e17_wrapup_hint_ab.py \
        --arm explicit-t4 --hint-turns-left 4 --repeats 5
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import run_agentic_eval as E  # noqa: E402
from api_service.encryption import decrypt_payload, request_aad  # noqa: E402
from tasks import TASKS  # noqa: E402

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
MODEL_REF = "opencode-go::subq-savant-1.4-free"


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


def _env_knobs() -> dict:
    return {
        "wrap_up_hint": os.environ.get("COGNITHOR_WRAP_UP_HINT", "generic"),
        "wrap_up_turns_left": os.environ.get("COGNITHOR_WRAP_UP_TURNS_LEFT", "2"),
    }


def _turn_rows(record: dict) -> list[dict]:
    rows = []
    for i, turn in enumerate((record or {}).get("turns") or [], 1):
        entries = []
        for entry in turn.get("command_results") or []:
            data = entry.get("data") or {}
            entries.append({
                "app_id": entry.get("app_id"),
                "command": entry.get("command"),
                "path": data.get("path"),
                "error": data.get("error"),
            })
        rows.append({"turn": i,
                     "response": (turn.get("response") or "")[:300],
                     "entries": entries})
    return rows


def _closeout_metrics(record: dict, max_turns: int, hint_fired: bool,
                      turns_left: int = 2) -> dict:
    """What happened after the hint (fired after turn max_turns-turns_left)."""
    rows = _turn_rows(record)
    hint_after_turn = max_turns - turns_left
    after = rows[hint_after_turn:]
    wrote_after = any(e["app_id"] == "write_to_file" and not e["error"]
                      for row in after for e in row["entries"])
    commands_after = [len(row["entries"]) for row in after]
    ended_on_answer = bool(rows) and not rows[-1]["entries"]
    return {
        "hint_fired": bool(hint_fired),
        "hint_after_turn": hint_after_turn,
        "turns_after_hint": len(after),
        "commands_after_hint": commands_after,
        "wrote_after_hint": wrote_after,
        "ended_on_answer": ended_on_answer,
        "closed_out": bool(hint_fired) and len(after) > 0 and (
            ended_on_answer or wrote_after),
    }


def main() -> int:
    args = sys.argv[1:]

    def opt(name: str, default=None):
        return args[args.index(name) + 1] if name in args else default

    arm = opt("--arm", "generic")
    task_id = opt("--task", "realworld-status-report")
    repeats = int(opt("--repeats", "5"))
    start = int(opt("--start", "1"))
    hint_turns_left = int(opt("--hint-turns-left", "2"))
    task = next(t for t in TASKS if t["id"] == task_id)
    max_turns = task["goals"][0].get("max_turns", 20)

    E.TEMPERATURE = 0.0
    E.ARM = f"cognithor-e17-{arm}"
    client = E.Client()
    summary = []
    agents = []
    try:
        for run_index in range(start, start + repeats):
            workdir = REPO / task["workdir"]
            E._seed_workdir(task, workdir)
            agent_id = E._create_agent(
                client, task, MODEL_REF, f"{int(time.time())}-e17-{arm}")
            agents.append(agent_id)
            print(f"== {arm} run {run_index}: agent {agent_id}", flush=True)
            for index, goal_spec in enumerate(task["goals"], start=1):
                goal = goal_spec["goal"].replace("{workdir}", str(workdir))
                t0 = time.monotonic()
                payload = E._run_payload(goal_spec, goal)
                payload["temperature"] = 0.0
                r, run = client.call(
                    "POST", f"/agents/{agent_id}/runs", json=payload)
                elapsed = round(time.monotonic() - t0, 1)
                run = run or {}
                run_id = run.get("run_id")
                checks = []
                if r.status_code < 400:
                    for a in goal_spec.get("assertions") or []:
                        ok, detail = E._check_assertion(
                            client, agent_id, workdir, a, run)
                        checks.append({"assertion": a, "ok": ok, "detail": detail})
                goal_res = {
                    "index": index, "goal": goal,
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
                    "temperature": 0.0, "error": run.get("error"),
                    "checks": checks,
                    "ok": (r.status_code < 400) and all(c["ok"] for c in checks),
                }
                res = {
                    "id": f"{task['id']}-e17-{arm}-r{run_index}",
                    "category": task["category"],
                    "agent_id": agent_id, "workdir": str(workdir),
                    "goals": [goal_res], "passed": goal_res["ok"],
                }
                ts = time.strftime("%Y%m%d-%H%M%S")
                name = (f"{ts}-opencode-go-subq-savant-1.4-free-"
                        f"E17-{arm}-r{run_index}")
                report = {
                    "model_ref": MODEL_REF, "timestamp": ts,
                    "experiment": "e17-wrapup-hint-content-ab",
                    "arm": arm, "env_knobs": _env_knobs(),
                    "run_index": run_index,
                    "passed": goal_res["ok"], "total": 1, "results": [res],
                }
                (RAW / f"{name}.json").write_text(
                    json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
                E._append_csv(CSV, [res], MODEL_REF)

                record, events, context = {}, [], ""
                if run_id:
                    _, record = client.call(
                        "GET", f"/agents/{agent_id}/runs/{run_id}")
                    try:
                        events = fetch_events(client, agent_id, run_id)
                    except Exception as exc:
                        print(f"   events fetch failed: {exc}", flush=True)
                _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
                if isinstance(ctx_body, dict):
                    context = ctx_body.get("context") or ""
                hint_fired = bool((goal_res["hints"] or {}).get("wrap_up"))
                metrics = _closeout_metrics(
                    record, max_turns, hint_fired, hint_turns_left)
                (RAW / f"{name}-run.json").write_text(json.dumps(
                    {"agent_id": agent_id, "run_id": run_id,
                     "env_knobs": _env_knobs(), "run": record,
                     "events": events, "turn_rows": _turn_rows(record),
                     "closeout": metrics},
                    indent=2, ensure_ascii=False), encoding="utf-8")
                (RAW / f"{name}-context.txt").write_text(context, encoding="utf-8")
                entry = {
                    "arm": arm, "run_index": run_index,
                    "task": task["id"], "agent_id": agent_id, "run_id": run_id,
                    "env_knobs": _env_knobs(),
                    "hint_turns_left": hint_turns_left,
                    "passed": goal_res["ok"], "status": goal_res["status"],
                    "turns": goal_res["turn_count"], "elapsed_s": elapsed,
                    "stall_reason": goal_res["stall_reason"],
                    "hints": goal_res["hints"],
                    "usage": goal_res["usage"],
                    "closeout": metrics,
                    "raw": name,
                }
                summary.append(entry)
                print(f"   {'PASS' if goal_res['ok'] else 'FAIL'} "
                      f"status={goal_res['status']} turns={goal_res['turn_count']} "
                      f"hints={goal_res['hints']} stall={goal_res['stall_reason']} "
                      f"closeout={metrics['closed_out']} "
                      f"after={metrics['turns_after_hint']} "
                      f"wrote_after={metrics['wrote_after_hint']} "
                      f"elapsed={elapsed}s run={run_id}", flush=True)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E17-{arm}-summary.json"
    out.write_text(json.dumps({"model_ref": MODEL_REF, "arm": arm,
                               "hint_turns_left": hint_turns_left,
                               "env_knobs": _env_knobs(), "runs": summary},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
