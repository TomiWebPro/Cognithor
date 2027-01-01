"""E4e: write-transition probe - does the agent ever execute a write?

E4c autopsy: in 8 Cognithor realworld-status-report runs the write tab was
opened once and a write execute happened **0 times**, vs 8/8 runs with writes
in the OpenCode arm.  The bundled goal (read notes, write report, read it
back) never isolates the read -> write transition.

This probe splits the same realworld task into TWO goals on the SAME agent:

* goal 1 (read phase): read the two meeting notes.
* goal 2 (write phase): "write the status report to report.txt" - the data is
  already in the agent's context from goal 1.

Per repeat it counts, for the write phase: write-tab opens (from the run
record - open events carry app_id null) vs write executes (ok/failed) vs
assertion passes.  Same seed, apps, assertions, temperature 0.0, 5 repeats,
fresh agent per repeat, kept during the batch.

Saves per repeat: eval-style report, both run records + decrypted events +
rendered context under ~/cognithor-research/raw/, and two results.csv rows
(read/write phase).  Agents are deleted at the end.

Usage (API server must be running):
    python3 tests/agentic/e4e_write_transition.py [--repeats 5]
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
from tasks import TASKS  # noqa: E402

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
MODEL_REF = "opencode-go::subq-savant-1.4-free"
REPEATS = 5
READ_MAX_TURNS = 8
WRITE_MAX_TURNS = 12
TIMEOUT_S = 300

TASK = next(t for t in TASKS if t["id"] == "realworld-status-report")
APPS = TASK["apps"]
SEED = TASK["seed"]
ASSERTIONS = TASK["goals"][0]["assertions"]
READ_GOAL = (
    "Read the meeting notes in {workdir}/notes and reply with a one-line "
    "summary of each note."
)
WRITE_GOAL = (
    "Now write the status report to report.txt in {workdir} with two "
    "sections: 'Summary' (2-3 sentences) and 'Action Items' (one bullet per "
    "owner, naming the owner)."
)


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
    """The path-ish value a file command carried, if any."""
    if not isinstance(params, dict):
        return None
    for key in ("filePath", "path", "dirPath", "directory"):
        if key in params:
            return params[key]
    action = params.get("action")
    if isinstance(action, dict):
        for key in ("filePath", "path", "dirPath", "directory"):
            if key in action:
                return action[key]
    return None


def _event_stats(events: list) -> dict:
    """Execute outcomes per app + tab opens, from the run event stream."""
    per_app: dict[str, dict] = {}
    opens: dict[str, int] = {}
    for ev in events:
        if not isinstance(ev, dict) or ev.get("type") != "tool_finished":
            continue
        data = ev.get("data") or {}
        cmd = data.get("command")
        if cmd == "open":
            app = data.get("app_id") or "?"
            opens[app] = opens.get(app, 0) + 1
        elif cmd == "execute":
            app = data.get("app_id") or "?"
            row = per_app.setdefault(app, {"ok": 0, "failed": 0,
                                           "empty_path": 0,
                                           "params_recorded": 0})
            if data.get("ok"):
                row["ok"] += 1
            else:
                row["failed"] += 1
                params = data.get("params")
                if params is not None:
                    row["params_recorded"] += 1
                    if _path_value(params) == "":
                        row["empty_path"] += 1
    return {"per_app": per_app, "opens": opens}


def _turn_stats(record: dict) -> dict:
    """Per-app execute outcomes + write-tab opens from the run record turns."""
    per_app: dict[str, dict] = {}
    write_tabs_opened = 0
    for turn in (record or {}).get("turns") or []:
        for c in turn.get("command_results") or []:
            cmd, app = c.get("command"), c.get("app_id")
            data = c.get("data") or {}
            if cmd == "open" and data.get("app_id") == "write_to_file":
                write_tabs_opened += 1
            if cmd != "execute":
                continue
            row = per_app.setdefault(app or "?", {"ok": 0, "failed": 0,
                                                  "empty_path": 0,
                                                  "params_recorded": 0})
            if "error" in data:
                row["failed"] += 1
                params = c.get("params")
                if params is not None:
                    row["params_recorded"] += 1
                    if _path_value(params) == "":
                        row["empty_path"] += 1
            else:
                row["ok"] += 1
    return {"per_app": per_app, "write_tabs_opened": write_tabs_opened}


def _goal_result(run: dict, elapsed: float, checks: list) -> dict:
    run = run or {}
    return {
        "status": run.get("status"), "turn_count": run.get("turn_count"),
        "elapsed_seconds": elapsed,
        "final_response": str(run.get("final_response") or "")[:2000],
        "usage": run.get("usage"), "hints": run.get("hints"),
        "stall_reason": run.get("stall_reason"),
        "repeat_streak": run.get("repeat_streak"),
        "target_repeat_streak": run.get("target_repeat_streak"),
        "turns_without_commands": run.get("turns_without_commands"),
        "error": run.get("error"), "checks": checks,
        "ok": all(c["ok"] for c in checks) if checks else False,
    }


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=REPEATS)
    parser.add_argument("--tag", default="",
                        help="suffix for raw filenames (verification runs)")
    parser.add_argument("--read-max-turns", type=int, default=READ_MAX_TURNS,
                        help="turn cap for the read goal (E4e2: 20)")
    parser.add_argument("--write-max-turns", type=int, default=WRITE_MAX_TURNS,
                        help="turn cap for the write goal (E4e2: 20)")
    parser.add_argument("--timeout", type=int, default=TIMEOUT_S,
                        help="per-goal timeout seconds")
    parser.add_argument("--arm", default="cognithor-e4e",
                        help="results.csv arm label")
    parser.add_argument("--max-past-actions", type=int, default=128,
                        help="agent max_past_actions (E4e4: 200; evaluator "
                             "default is 128)")
    args = parser.parse_args()
    E.TEMPERATURE = 0.0
    E.ARM = args.arm
    client = E.Client()
    summary = []
    agents = []
    try:
        for run_index in range(1, args.repeats + 1):
            task = {
                "id": f"e4e-r{run_index}",
                "category": TASK["category"],
                "apps": APPS,
                "workdir": f"agentic-eval/e4e-r{run_index}",
                "seed": SEED,
            }
            workdir = REPO / task["workdir"]
            E._seed_workdir(task, workdir)
            agent_id = E._create_agent(
                client, task, MODEL_REF, f"{int(time.time())}-e4e",
                max_past_actions=args.max_past_actions)
            agents.append(agent_id)
            print(f"== r{run_index}: agent {agent_id}", flush=True)

            goal1 = READ_GOAL.replace("{workdir}", str(workdir))
            t0 = time.monotonic()
            r1, run1 = client.call("POST", f"/agents/{agent_id}/runs", json={
                "goal": goal1, "max_turns": args.read_max_turns,
                "timeout_seconds": args.timeout, "max_tokens": 32768,
                "temperature": 0.0,
            })
            elapsed1 = round(time.monotonic() - t0, 1)
            run1 = run1 or {}
            run1_id = run1.get("run_id")
            record1, events1 = {}, []
            if run1_id:
                _, record1 = client.call(
                    "GET", f"/agents/{agent_id}/runs/{run1_id}")
                try:
                    events1 = fetch_events(client, agent_id, run1_id)
                except Exception as exc:
                    print(f"   events1 fetch failed: {exc}", flush=True)
            ev1 = _event_stats(events1)
            reads = ev1["per_app"].get("read_from_file", {})
            print(f"   read phase: status={run1.get('status')} "
                  f"turns={run1.get('turn_count')} reads ok/fail="
                  f"{reads.get('ok', 0)}/{reads.get('failed', 0)} "
                  f"elapsed={elapsed1}s", flush=True)

            goal2 = WRITE_GOAL.replace("{workdir}", str(workdir))
            t0 = time.monotonic()
            r2, run2 = client.call("POST", f"/agents/{agent_id}/runs", json={
                "goal": goal2, "max_turns": args.write_max_turns,
                "timeout_seconds": args.timeout, "max_tokens": 32768,
                "temperature": 0.0,
            })
            elapsed2 = round(time.monotonic() - t0, 1)
            run2 = run2 or {}
            run2_id = run2.get("run_id")
            checks = []
            if r2.status_code < 400:
                for a in ASSERTIONS:
                    ok, detail = E._check_assertion(
                        client, agent_id, workdir, a, run2)
                    checks.append({"assertion": a, "ok": ok, "detail": detail})
            record2, events2 = {}, []
            if run2_id:
                _, record2 = client.call(
                    "GET", f"/agents/{agent_id}/runs/{run2_id}")
                try:
                    events2 = fetch_events(client, agent_id, run2_id)
                except Exception as exc:
                    print(f"   events2 fetch failed: {exc}", flush=True)
            ev2 = _event_stats(events2)
            writes = ev2["per_app"].get("write_to_file", {})
            turns2 = _turn_stats(record2)
            report = workdir / "report.txt"
            print(f"   write phase: status={run2.get('status')} "
                  f"turns={run2.get('turn_count')} "
                  f"write opens={ev2['opens'].get('write_to_file', 0)} "
                  f"exec ok/fail={writes.get('ok', 0)}/{writes.get('failed', 0)} "
                  f"passed={all(c['ok'] for c in checks)} "
                  f"report={report.exists()} elapsed={elapsed2}s", flush=True)

            goal1_res = _goal_result(run1, elapsed1, [])
            goal2_res = _goal_result(run2, elapsed2, checks)
            # The read goal has no assertions; its row's pass means the
            # precondition for the write phase was met (>=2 successful reads).
            goal1_res["ok"] = (r1.status_code < 400
                               and reads.get("ok", 0) >= 2)
            goal1_res["index"] = 1
            goal1_res["goal"] = goal1
            goal2_res["index"] = 2
            goal2_res["goal"] = goal2
            res = {
                "id": task["id"], "category": TASK["category"],
                "agent_id": agent_id, "workdir": str(workdir),
                "goals": [goal1_res, goal2_res],
                "passed": bool(goal2_res["ok"]),
            }
            ts = time.strftime("%Y%m%d-%H%M%S")
            name = (f"{ts}-opencode-go-subq-savant-1.4-free-E4e-r{run_index}"
                    + (f"-{args.tag}" if args.tag else ""))
            report_doc = {
                "model_ref": MODEL_REF, "timestamp": ts,
                "experiment": "E4e-write-transition", "run_index": run_index,
                "read_max_turns": args.read_max_turns,
                "write_max_turns": args.write_max_turns,
                "timeout_s": args.timeout,
                "max_past_actions": args.max_past_actions,
                "read_goal": goal1, "write_goal": goal2,
                "passed": bool(goal2_res["ok"]), "total": 1, "results": [res],
            }
            (RAW / f"{name}.json").write_text(
                json.dumps(report_doc, indent=2, ensure_ascii=False),
                encoding="utf-8")
            E._append_csv(CSV, [res], MODEL_REF)

            _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
            context = ""
            if isinstance(ctx_body, dict):
                context = ctx_body.get("context") or ""
            (RAW / f"{name}-run.json").write_text(json.dumps({
                "agent_id": agent_id,
                "read_run": {"run_id": run1_id, "run": record1,
                             "events": events1, "event_stats": ev1},
                "write_run": {"run_id": run2_id, "run": record2,
                              "events": events2, "event_stats": ev2,
                              "turn_stats": turns2},
            }, indent=2, ensure_ascii=False), encoding="utf-8")
            (RAW / f"{name}-context.txt").write_text(context, encoding="utf-8")

            entry = {
                "run_index": run_index, "agent_id": agent_id,
                "read_run_id": run1_id, "write_run_id": run2_id,
                "read": {"status": goal1_res["status"],
                         "turns": goal1_res["turn_count"],
                         "elapsed_s": elapsed1,
                         "exec_ok": reads.get("ok", 0),
                         "exec_failed": reads.get("failed", 0),
                         "exec_failed_empty_path": reads.get("empty_path", 0),
                         "usage": goal1_res["usage"],
                         "hints": goal1_res["hints"]},
                "write": {"status": goal2_res["status"],
                          "turns": goal2_res["turn_count"],
                          "elapsed_s": elapsed2,
                          # open events carry app_id null; the run record's
                          # command_results is the source for write-tab opens.
                          "write_tab_opens_record": turns2["write_tabs_opened"],
                          "exec_ok": writes.get("ok", 0),
                          "exec_failed": writes.get("failed", 0),
                          "exec_failed_empty_path": writes.get("empty_path", 0),
                          "passed": bool(goal2_res["ok"]),
                          "report_exists": report.exists(),
                          "stall_reason": goal2_res["stall_reason"],
                          "hints": goal2_res["hints"],
                          "usage": goal2_res["usage"]},
                "raw": name,
            }
            summary.append(entry)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / (f"{ts}-E4e-write-transition-summary"
                 + (f"-{args.tag}" if args.tag else "") + ".json")
    out.write_text(json.dumps({"model_ref": MODEL_REF, "runs": summary,
                               "read_max_turns": args.read_max_turns,
                               "write_max_turns": args.write_max_turns,
                               "timeout_s": args.timeout,
                               "max_past_actions": args.max_past_actions},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
