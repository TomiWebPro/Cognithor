"""Probe E4g2: does an earlier same-target repeat hint stop a refine loop?

E4g's refine goal (rewrite one draft file every turn) is the arm where the
soft target guard binds: the hint fires 3/5 and stopped the loop 0/3. This
probe re-runs that goal N times per arm with the hint threshold moved:

* arm ``hint3``: default - hint at target_repeat 3 (streak 4), 2 turns before
  the target stall at target_repeat 5 (streak 6).
* arm ``hint1``: ``COGNITHOR_TARGET_REPEAT_HINT=1`` - hint at streak 2, 4
  turns before the stall.

The threshold is read by the *server* process: restart it with the env set for
the early arm (the probe records the caller's env as the arm label). Measures
per run: status, stall reason, target streak, repeat hints, writes, turns
after the hint and whether the run closed out with a final answer.

Per run it saves the eval-style report, the run record with per-turn command
results, decrypted run events and the rendered context under
~/cognithor-research/raw/, and appends one results.csv row per goal. Agents
are kept during the batch, then deleted.

Usage (API server must be running):
    python3 tests/agentic/e4g2_target_hint_timing.py --arm hint3 --repeats 5
    COGNITHOR_TARGET_REPEAT_HINT=1 python3 tests/agentic/e4g2_target_hint_timing.py \
        --arm hint1 --repeats 5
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

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
MODEL_REF = "opencode-go::subq-savant-1.4-free"
APPS = ["read_from_file", "write_to_file", "list_directory"]
REPEATS = 5
DRAFT = "The quick brown fox jumps over the lazy dog.\n"


def _task(run_index: int) -> dict:
    return {
        "id": f"probe-e4g2-r{run_index}",
        "category": "tooling",
        "apps": APPS,
        "workdir": f"agentic-eval/probe-e4g2-r{run_index}",
        "seed": {"draft.txt": DRAFT},
    }


def _refine_goal() -> dict:
    # Identical goal text to E4g's refine goal (same seed, same cap).
    return {
        "kind": "refine",
        "max_turns": 8,
        "timeout": 480,
        "goal": (
            "In the directory {workdir}: improve {workdir}/draft.txt in small steps. "
            "Each turn use exactly ONE write_to_file command that rewrites the whole "
            "file with one slightly better short sentence - the same file every "
            "turn, no other command, at least 6 turns in a row."
        ),
        "assertions": [{"type": "file_exists", "path": "draft.txt"}],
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
                     "response": (turn.get("response") or "")[:500],
                     "entries": entries})
    return rows


def _target_streaks(rows: list[dict]) -> list[int]:
    """Recompute the guard's per-turn target streak (same key rule as runner)."""
    last, repeat, streaks = None, 0, []
    for row in rows:
        parts = []
        for e in row["entries"]:
            if e.get("app_id"):
                parts.append(f"{e.get('command')}:{e.get('path') or ''}")
        key = "|".join(parts) or None
        if key and key == last:
            repeat += 1
        else:
            repeat = 0
            last = key
        streaks.append(repeat + 1 if key else 0)
    return streaks


def main() -> int:
    args = sys.argv[1:]
    repeats = REPEATS
    start = 1
    arm = "hint3"
    if "--repeats" in args:
        repeats = int(args[args.index("--repeats") + 1])
    if "--start" in args:
        start = int(args[args.index("--start") + 1])
    if "--arm" in args:
        arm = args[args.index("--arm") + 1]
    hint_at = int(os.environ.get("COGNITHOR_TARGET_REPEAT_HINT", "3"))
    E.TEMPERATURE = 0.0
    E.ARM = f"cognithor-e4g2-{arm}"
    client = E.Client()
    summary = []
    agents = []
    spec = _refine_goal()
    try:
        for run_index in range(start, start + repeats):
            task = _task(run_index)
            workdir = REPO / task["workdir"]
            E._seed_workdir(task, workdir)
            agent_id = E._create_agent(
                client, task, MODEL_REF, f"{int(time.time())}-e4g2")
            agents.append(agent_id)
            print(f"== run {run_index}: agent {agent_id}", flush=True)
            goal = spec["goal"].replace("{workdir}", str(workdir))
            t0 = time.monotonic()
            r, run = client.call("POST", f"/agents/{agent_id}/runs", json={
                "goal": goal,
                "max_turns": spec["max_turns"],
                "timeout_seconds": spec["timeout"],
                "max_tokens": 32768,
                "temperature": 0.0,
            })
            elapsed = round(time.monotonic() - t0, 1)
            run = run or {}
            run_id = run.get("run_id")
            checks = []
            if r.status_code < 400:
                for a in spec["assertions"]:
                    ok, detail = E._check_assertion(client, agent_id, workdir, a, run)
                    checks.append({"assertion": a, "ok": ok, "detail": detail})
            goal_res = {
                "index": 0, "goal": goal, "status": run.get("status"),
                "turn_count": run.get("turn_count"),
                "elapsed_seconds": elapsed,
                "final_response": str(run.get("final_response") or "")[:2000],
                "usage": run.get("usage"), "hints": run.get("hints"),
                "stall_reason": run.get("stall_reason"),
                "repeat_streak": run.get("repeat_streak"),
                "target_repeat_streak": run.get("target_repeat_streak"),
                "turns_without_commands": run.get("turns_without_commands"),
                "temperature": 0.0, "error": run.get("error"),
                "checks": checks,
                "ok": (r.status_code < 400) and all(c["ok"] for c in checks),
            }
            res = {
                "id": task["id"], "category": task["category"],
                "agent_id": agent_id, "workdir": str(workdir),
                "goals": [goal_res], "passed": goal_res["ok"],
            }

            ts = time.strftime("%Y%m%d-%H%M%S")
            name = (f"{ts}-opencode-go-subq-savant-1.4-free-"
                    f"E4g2-{arm}-r{run_index}")
            report = {
                "model_ref": MODEL_REF, "timestamp": ts,
                "experiment": "e4g2-target-hint-timing", "arm": arm,
                "env_hint_at": hint_at,
                "run_index": run_index, "trigger": spec["kind"],
                "passed": goal_res["ok"], "total": 1, "results": [res],
            }
            (RAW / f"{name}.json").write_text(
                json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            E._append_csv(CSV, [res], MODEL_REF)

            record, events = {}, []
            if run_id:
                _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
                try:
                    events = fetch_events(client, agent_id, run_id)
                except Exception as exc:
                    print(f"   events fetch failed: {exc}", flush=True)
            _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
            context = ""
            if isinstance(ctx_body, dict):
                context = ctx_body.get("context") or ""
            rows = _turn_rows(record)
            (RAW / f"{name}-run.json").write_text(json.dumps(
                {"agent_id": agent_id, "run_id": run_id,
                 "run": record, "events": events, "turn_rows": rows},
                indent=2, ensure_ascii=False), encoding="utf-8")
            (RAW / f"{name}-context.txt").write_text(context, encoding="utf-8")

            streaks = _target_streaks(rows)
            hint_turn = next((i + 1 for i, s in enumerate(streaks)
                              if s >= hint_at + 1), None)
            writes = [i + 1 for i, row in enumerate(rows)
                      for e in row["entries"] if e["app_id"] == "write_to_file"]
            entry = {
                "run_index": run_index, "arm": arm, "env_hint_at": hint_at,
                "agent_id": agent_id, "run_id": run_id,
                "passed": goal_res["ok"], "status": goal_res["status"],
                "turns": goal_res["turn_count"], "elapsed_s": elapsed,
                "stall_reason": goal_res["stall_reason"],
                "hints": goal_res["hints"],
                "repeat_streak": goal_res["repeat_streak"],
                "target_repeat_streak": goal_res["target_repeat_streak"],
                "target_streaks": streaks,
                "hint_turn": hint_turn,
                "turns_after_hint": (
                    (goal_res["turn_count"] or 0) - hint_turn
                    if hint_turn else None),
                "writes": len(writes), "write_turns": writes,
                "writes_after_hint": (
                    sum(1 for w in writes if w > hint_turn) if hint_turn else None),
                "final_answer": bool(
                    (goal_res.get("final_response") or "").strip()),
                "usage": goal_res["usage"],
                "raw": name,
            }
            summary.append(entry)
            print(f"   {arm}: {'PASS' if goal_res['ok'] else 'FAIL'} "
                  f"status={goal_res['status']} turns={goal_res['turn_count']} "
                  f"hints={goal_res['hints']} stall={goal_res['stall_reason']} "
                  f"tstreak={goal_res['target_repeat_streak']} "
                  f"hint_turn={hint_turn} post={entry['turns_after_hint']} "
                  f"writes={len(writes)} post_writes={entry['writes_after_hint']} "
                  f"answer={entry['final_answer']} elapsed={elapsed}s "
                  f"run={run_id}", flush=True)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E4g2-target-hint-timing-{arm}-summary.json"
    out.write_text(json.dumps({"model_ref": MODEL_REF, "arm": arm,
                               "env_hint_at": hint_at, "runs": summary},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
