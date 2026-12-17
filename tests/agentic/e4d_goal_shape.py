"""E4d: realworld goal-shape arm - does the goal's path shape cause empty-path reads?

E4c autopsy: 0/8 Cognithor realworld runs vs 8/8 OpenCode; 65/87 read
executes failed with ``path: ""`` (``Is a directory: <cwd>``) and 0 writes
ever executed.  This probe isolates ONE variable - the goal's path shape:

* ``current``: the catalog goal verbatim - every file path is absolute
  (``{workdir}/notes``, ``report.txt in {workdir}``).
* ``terse``: the workdir is still named, but every file is relative
  (``notes/``, ``report.txt``) - no absolute file path in the goal text.

Same seed, apps, assertions, max_turns 20, timeout 600, temperature 0.0,
5 repeats per arm, fresh agent per run, kept during the batch.  Since
``4caca57`` a failed execute's params are recorded on the run event, so this
probe also collects the exact command shapes (``params`` on ``tool_finished``
and on the turn's ``command_results``).

Saves per run: eval-style report, run record + decrypted events + rendered
context under ~/cognithor-research/raw/, and one results.csv row.  Agents are
deleted at the end (contexts are already saved).

Usage (API server must be running):
    python3 tests/agentic/e4d_goal_shape.py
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
MAX_TURNS = 20
TIMEOUT_S = 600

TASK = next(t for t in TASKS if t["id"] == "realworld-status-report")
APPS = TASK["apps"]
SEED = TASK["seed"]
ASSERTIONS = TASK["goals"][0]["assertions"]
CURRENT_GOAL = TASK["goals"][0]["goal"]
# Same instructions, same workdir named, but no absolute file path: the model
# has to join workdir + relative names itself.
TERSE_GOAL = (
    "Work in {workdir}. Read the meeting notes in notes/ and write a status "
    "report to report.txt with two sections: 'Summary' (2-3 sentences) and "
    "'Action Items' (one bullet per owner, naming the owner). Then read "
    "report.txt back to verify it."
)
ARMS = [("current", CURRENT_GOAL), ("terse", TERSE_GOAL)]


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
    """The path-ish value a failed file command carried, if any."""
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
    executes = {"ok": 0, "failed": 0}
    opens: dict[str, int] = {}
    failed_executes: list[dict] = []
    for ev in events:
        if not isinstance(ev, dict) or ev.get("type") != "tool_finished":
            continue
        data = ev.get("data") or {}
        cmd = data.get("command")
        if cmd == "execute":
            if data.get("ok"):
                executes["ok"] += 1
            else:
                executes["failed"] += 1
                failed_executes.append({
                    "app_id": data.get("app_id"),
                    "params": data.get("params"),
                    "path_value": _path_value(data.get("params")),
                })
        elif cmd == "open":
            app = data.get("app_id") or "?"
            opens[app] = opens.get(app, 0) + 1
    empty = sum(1 for f in failed_executes if f["path_value"] == "")
    return {"executes": executes, "opens": opens,
            "failed_executes": failed_executes,
            "failed_executes_empty_path": empty,
            "failed_executes_params_recorded": sum(
                1 for f in failed_executes if f["params"] is not None)}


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


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=REPEATS)
    parser.add_argument("--arms", default="current,terse",
                        help="comma list of arms to run (current,terse)")
    parser.add_argument("--tag", default="",
                        help="suffix for raw filenames (verification runs)")
    args = parser.parse_args()
    wanted = {a.strip() for a in args.arms.split(",") if a.strip()}
    arms = [(arm, goal) for arm, goal in ARMS if arm in wanted]
    E.TEMPERATURE = 0.0
    client = E.Client()
    summary = []
    agents = []
    try:
        for arm, goal_text in arms:
            E.ARM = f"cognithor-e4d-{arm}"
            for run_index in range(1, args.repeats + 1):
                task = {
                    "id": f"e4d-{arm}-r{run_index}",
                    "category": TASK["category"],
                    "apps": APPS,
                    "workdir": f"agentic-eval/e4d-{arm}-r{run_index}",
                    "seed": SEED,
                }
                workdir = REPO / task["workdir"]
                E._seed_workdir(task, workdir)
                agent_id = E._create_agent(
                    client, task, MODEL_REF, f"{int(time.time())}-e4d")
                agents.append(agent_id)
                goal = goal_text.replace("{workdir}", str(workdir))
                print(f"== {arm} r{run_index}: agent {agent_id}", flush=True)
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
                checks = []
                if r.status_code < 400:
                    for a in ASSERTIONS:
                        ok, detail = E._check_assertion(
                            client, agent_id, workdir, a, run)
                        checks.append({"assertion": a, "ok": ok, "detail": detail})
                goal_res = {
                    "index": 1, "goal": goal, "status": run.get("status"),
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
                        f"E4d-{arm}-r{run_index}" + (f"-{args.tag}" if args.tag else ""))
                report = {
                    "model_ref": MODEL_REF, "timestamp": ts,
                    "experiment": "E4d-goal-shape", "arm": arm,
                    "run_index": run_index, "goal_text": goal,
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
                    except Exception as exc:
                        print(f"   events fetch failed: {exc}", flush=True)
                _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
                if isinstance(ctx_body, dict):
                    context = ctx_body.get("context") or ""
                ev = _event_stats(events)
                turns = _turn_stats(record)
                (RAW / f"{name}-run.json").write_text(json.dumps(
                    {"agent_id": agent_id, "run_id": run_id, "run": record,
                     "events": events, "event_stats": ev,
                     "turn_stats": turns},
                    indent=2, ensure_ascii=False), encoding="utf-8")
                (RAW / f"{name}-context.txt").write_text(
                    context, encoding="utf-8")

                entry = {
                    "arm": arm, "run_index": run_index,
                    "agent_id": agent_id, "run_id": run_id,
                    "passed": goal_res["ok"], "status": goal_res["status"],
                    "turns": goal_res["turn_count"], "elapsed_s": elapsed,
                    "stall_reason": goal_res["stall_reason"],
                    "hints": goal_res["hints"],
                    "usage": goal_res["usage"],
                    "exec_ok": ev["executes"]["ok"],
                    "exec_failed": ev["executes"]["failed"],
                    "exec_failed_empty_path": ev["failed_executes_empty_path"],
                    "exec_failed_params_recorded":
                        ev["failed_executes_params_recorded"],
                    "opens": ev["opens"],
                    "write_tabs_opened": turns["write_tabs_opened"],
                    "per_app": turns["per_app"],
                    "raw": name,
                }
                summary.append(entry)
                print(
                    f"   {'PASS' if goal_res['ok'] else 'FAIL'} "
                    f"status={goal_res['status']} turns={goal_res['turn_count']} "
                    f"exec ok/fail={entry['exec_ok']}/{entry['exec_failed']} "
                    f"empty={entry['exec_failed_empty_path']} "
                    f"params={entry['exec_failed_params_recorded']} "
                    f"writes_open={entry['write_tabs_opened']} "
                    f"per_app={json.dumps(entry['per_app'])} "
                    f"elapsed={elapsed}s run={run_id}", flush=True)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E4d-goal-shape-summary.json"
    out.write_text(json.dumps({"model_ref": MODEL_REF, "runs": summary},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
