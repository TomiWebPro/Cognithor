"""Probe E11c: exact-repeat guard sweep (threshold 3/4/5, hint on/off).

The exact-repeat guard is the highest-bind knob in the harness (66/261 subq
goal-runs at temp 0 bind it). This probe measures, per arm, how often raising
the threshold (``COGNITHOR_EXACT_REPEAT_STALL``) converts stalls into passes,
and whether a one-shot pre-stall hint (``COGNITHOR_EXACT_REPEAT_HINT=1``)
rescues runs at the current threshold - against the token cost of the extra
turns.

The knobs are read by the *server* process at run time; this probe only runs
the tasks and records which env values the caller exported (the arm label says
it too). Defaults (unset env) are the production behaviour.

Per run it saves the eval-style report, the run record with per-turn command
results, decrypted run events and the rendered context under
~/cognithor-research/raw/, and appends one results.csv row per goal. Agents
are kept during the batch, then deleted.

Usage (API server must be running, restarted per arm with the env set):
    COGNITHOR_EXACT_REPEAT_STALL=4 python3 tests/agentic/e11c_guard_sweep.py \
        --arm t4 --task realworld-status-report --repeats 3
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

# The E4g identical-pair goal is the one shape that binds the exact-repeat guard
# deterministically (5/5 in E4g): the same A+B read pair every turn. The goal
# asks for 4 pairs then a write, so the write lands on turn 5 - exactly the
# boundary between threshold 3/4 (stall before the write) and 5 (write allowed).
_PAIR_TASK = {
    "id": "pair-repeat",
    "category": "tooling",
    "apps": ["read_from_file", "write_to_file"],
    "workdir": "agentic-eval/e11c-pair-repeat",
    "seed": {
        "notes/alpha.md": "ALPHA project: deploy port 7001, owner Alice.\n",
        "notes/beta.md": "BETA project: deploy port 7002, owner Bob.\n",
    },
    "goals": [{
        "goal": (
            "In the directory {workdir}: in every turn use two execute commands, "
            "first read_from_file on {workdir}/notes/alpha.md, then "
            "read_from_file on {workdir}/notes/beta.md - exactly that pair, in "
            "that order, with no other command. Repeat the identical pair for 4 "
            "turns in a row, then use write_to_file to write the number 4 into "
            "{workdir}/pairs.txt."
        ),
        "max_turns": 8,
        "timeout_seconds": 240,
        "assertions": [{"type": "file_contains", "path": "pairs.txt", "text": "4"}],
    }],
}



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


def _guard_rows(record: dict) -> list[dict]:
    """Per turn: command signature material and the guard's inputs."""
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


def _env_knobs() -> dict:
    # The "unset" label is the current production default (5 since 1c1cd73);
    # it is only a label - the server process's env decides the behaviour.
    return {
        "exact_repeat_stall": os.environ.get("COGNITHOR_EXACT_REPEAT_STALL", "5"),
        "exact_repeat_hint": os.environ.get("COGNITHOR_EXACT_REPEAT_HINT", "0"),
    }


def main() -> int:
    args = sys.argv[1:]

    def opt(name: str, default=None):
        return args[args.index(name) + 1] if name in args else default

    arm = opt("--arm", "t3")
    task_id = opt("--task", "realworld-status-report")
    repeats = int(opt("--repeats", "3"))
    start = int(opt("--start", "1"))
    if task_id == "pair-repeat":
        task = _PAIR_TASK
    else:
        task = next(t for t in TASKS if t["id"] == task_id)

    E.TEMPERATURE = 0.0
    E.ARM = f"cognithor-e11c-{arm}"
    client = E.Client()
    summary = []
    agents = []
    try:
        for run_index in range(start, start + repeats):
            workdir = REPO / task["workdir"]
            E._seed_workdir(task, workdir)
            agent_id = E._create_agent(
                client, task, MODEL_REF, f"{int(time.time())}-e11c-{arm}")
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
                    "id": f"{task['id']}-e11c-{arm}-r{run_index}",
                    "category": task["category"],
                    "agent_id": agent_id, "workdir": str(workdir),
                    "goals": [goal_res], "passed": goal_res["ok"],
                }
                ts = time.strftime("%Y%m%d-%H%M%S")
                name = (f"{ts}-opencode-go-subq-savant-1.4-free-"
                        f"E11c-{arm}-r{run_index}")
                report = {
                    "model_ref": MODEL_REF, "timestamp": ts,
                    "experiment": "e11c-exact-repeat-guard-sweep",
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
                rows = _guard_rows(record)
                (RAW / f"{name}-run.json").write_text(json.dumps(
                    {"agent_id": agent_id, "run_id": run_id,
                     "env_knobs": _env_knobs(), "run": record,
                     "events": events, "turn_rows": rows},
                    indent=2, ensure_ascii=False), encoding="utf-8")
                (RAW / f"{name}-context.txt").write_text(context, encoding="utf-8")
                entry = {
                    "arm": arm, "run_index": run_index,
                    "task": task["id"], "agent_id": agent_id, "run_id": run_id,
                    "env_knobs": _env_knobs(),
                    "passed": goal_res["ok"], "status": goal_res["status"],
                    "turns": goal_res["turn_count"], "elapsed_s": elapsed,
                    "stall_reason": goal_res["stall_reason"],
                    "hints": goal_res["hints"],
                    "repeat_streak": goal_res["repeat_streak"],
                    "target_repeat_streak": goal_res["target_repeat_streak"],
                    "usage": goal_res["usage"],
                    "executes": sum(len(row["entries"]) for row in rows),
                    "raw": name,
                }
                summary.append(entry)
                print(f"   {'PASS' if goal_res['ok'] else 'FAIL'} "
                      f"status={goal_res['status']} turns={goal_res['turn_count']} "
                      f"hints={goal_res['hints']} stall={goal_res['stall_reason']} "
                      f"streaks={goal_res['repeat_streak']}/"
                      f"{goal_res['target_repeat_streak']} "
                      f"executes={entry['executes']} elapsed={elapsed}s "
                      f"run={run_id}", flush=True)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E11c-{arm}-summary.json"
    out.write_text(json.dumps({"model_ref": MODEL_REF, "arm": arm,
                               "env_knobs": _env_knobs(), "runs": summary},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
