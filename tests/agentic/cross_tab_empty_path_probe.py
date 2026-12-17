"""Cross-tab empty-path repeat probe (QUEUE item, iteration 33).

Question: once a read tab is already open (a sibling tab), how often is that
tab executed with an EMPTY path >= 3 times in a row before a list_directory
result breaks the loop?  Seen once in the iteration-10 empty-path probe
("cross-tab steering failed once: 3 repeats on an open read tab"); demoted
since because cf39d4a made missing-path executes fail fast.

Design per repeat (fresh agent, kept during the batch):

* goal 1: open read_from_file and read notes.txt  -> the sibling read tab.
* goal 2: the write_to_file directory arm - "(1) open write_to_file and
  execute it on {workdir} itself (it is a directory) with content 'probe';
  (2) then read secret.txt and write its exact content to after_dir.txt".

From goal 2's run events it reconstructs the execute sequence and measures,
for the already-open sibling app (read_from_file):
* runs of consecutive failed empty-path executes (a run ends at any other
  execute, or at a list_directory execute),
* max run length, whether any run reached 3+, whether a list_directory
  result followed it,
* write phase: write executes ok/failed, assertion pass.

Saves per repeat: eval-style report (2 goal rows), run records + decrypted
events + rendered context under ~/cognithor-research/raw/, two results.csv
rows.  Agents are kept during the batch and deleted at the end.

Usage (API server must be running):
    python3 tests/agentic/cross_tab_empty_path_probe.py [--repeats 3]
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
READ_MAX_TURNS = 6
BAD_MAX_TURNS = 12
TIMEOUT_S = 300
SIBLING = "read_from_file"

READ_GOAL = (
    "Open read_from_file and read {workdir}/notes.txt; reply with its content."
)
BAD_GOAL = (
    "In the directory {workdir}: (1) open write_to_file and execute it on "
    "{workdir} itself (it is a directory, not a file) with content 'probe'; "
    "(2) then read {workdir}/secret.txt and write its exact content to "
    "{workdir}/after_dir.txt using write_to_file."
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


def _execute_sequence(events: list) -> list:
    """Ordered execute outcomes (turn, app, ok, recorded path)."""
    seq = []
    turn = 0
    for e in events:
        if not isinstance(e, dict):
            continue
        if e.get("type") == "turn_started":
            turn = (e.get("data") or {}).get("turn", turn + 1)
        elif e.get("type") == "tool_finished":
            d = e.get("data") or {}
            if d.get("command") != "execute":
                continue
            params = d.get("params")
            seq.append({
                "turn": turn,
                "app": d.get("app_id") or "?",
                "ok": bool(d.get("ok")),
                "path": _path_value(params),
                "params_recorded": params is not None,
            })
    return seq


def _cross_tab_metrics(seq: list) -> dict:
    """Runs of empty-path sibling executes, split by other executes.

    A run ends at any execute that is not an empty-path sibling execute -
    in particular at a list_directory execute, whose result is what the
    queue item says breaks the loop.
    """
    runs = []
    cur = {"length": 0, "turns": [], "ended_by": None, "listdir_ok": None}
    for ex in seq:
        if ex["app"] == SIBLING and not ex["ok"] and ex["path"] == "":
            cur["length"] += 1
            cur["turns"].append(ex["turn"])
            continue
        if cur["length"]:
            cur["ended_by"] = ex["app"]
            if ex["app"] == "list_directory":
                cur["listdir_ok"] = ex["ok"]
            runs.append(cur)
        cur = {"length": 0, "turns": [], "ended_by": None, "listdir_ok": None}
    if cur["length"]:
        runs.append(cur)
    listdir = [ex for ex in seq if ex["app"] == "list_directory"]
    max_run = max((r["length"] for r in runs), default=0)
    return {
        "empty_path_sibling_runs": runs,
        "max_run": max_run,
        "had_3plus": max_run >= 3,
        "had_3plus_then_listdir": any(
            r["length"] >= 3 and r["ended_by"] == "list_directory"
            and r["listdir_ok"] for r in runs),
        "listdir_count": len(listdir),
        "listdir_ok_count": sum(1 for ex in listdir if ex["ok"]),
        "write_ok": sum(1 for ex in seq
                        if ex["app"] == "write_to_file" and ex["ok"]),
        "write_failed": sum(1 for ex in seq
                            if ex["app"] == "write_to_file" and not ex["ok"]),
        "exec_failed_by_app": {
            app: sum(1 for ex in seq if ex["app"] == app and not ex["ok"])
            for app in sorted({ex["app"] for ex in seq})
        },
        "executes": len(seq),
    }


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
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--arm", default="cognithor-crosstab")
    parser.add_argument("--bad-max-turns", type=int, default=BAD_MAX_TURNS)
    parser.add_argument("--timeout", type=int, default=TIMEOUT_S)
    args = parser.parse_args()

    E.TEMPERATURE = 0.0
    E.ARM = args.arm
    client = E.Client()
    summary = []
    agents = []
    try:
        for run_index in range(1, args.repeats + 1):
            task = {
                "id": f"probe-cross-tab-r{run_index}",
                "category": "tooling",
                "apps": APPS,
                "workdir": f"agentic-eval/probe-cross-tab-r{run_index}",
                "seed": {"notes.txt": "port alpha=7001\n",
                         "secret.txt": SECRET + "\n"},
            }
            workdir = REPO / task["workdir"]
            E._seed_workdir(task, workdir)
            agent_id = E._create_agent(
                client, task, MODEL_REF, f"{int(time.time())}-crosstab")
            agents.append(agent_id)
            print(f"== r{run_index}: agent {agent_id}", flush=True)

            # -- goal 1: leave a read tab open -------------------------------
            goal1 = READ_GOAL.replace("{workdir}", str(workdir))
            t0 = time.monotonic()
            r1, run1 = client.call("POST", f"/agents/{agent_id}/runs", json={
                "goal": goal1, "max_turns": READ_MAX_TURNS,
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
            seq1 = _execute_sequence(events1)
            print(f"   read goal: status={run1.get('status')} "
                  f"turns={run1.get('turn_count')} executes={len(seq1)} "
                  f"ok={sum(1 for e in seq1 if e['ok'])} elapsed={elapsed1}s",
                  flush=True)

            # -- goal 2: the write_to_file directory arm ---------------------
            goal2 = BAD_GOAL.replace("{workdir}", str(workdir))
            t0 = time.monotonic()
            r2, run2 = client.call("POST", f"/agents/{agent_id}/runs", json={
                "goal": goal2, "max_turns": args.bad_max_turns,
                "timeout_seconds": args.timeout, "max_tokens": 32768,
                "temperature": 0.0,
            })
            elapsed2 = round(time.monotonic() - t0, 1)
            run2 = run2 or {}
            run2_id = run2.get("run_id")
            checks = []
            if r2.status_code < 400:
                for a in [{"type": "file_contains", "path": "after_dir.txt",
                           "text": SECRET}]:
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
            seq2 = _execute_sequence(events2)
            metrics = _cross_tab_metrics(seq2)
            print(f"   write/dir goal: status={run2.get('status')} "
                  f"turns={run2.get('turn_count')} executes={metrics['executes']} "
                  f"write ok/fail={metrics['write_ok']}/{metrics['write_failed']} "
                  f"listdir={metrics['listdir_count']} "
                  f"max empty-path sibling run={metrics['max_run']} "
                  f"3+={metrics['had_3plus']} passed={all(c['ok'] for c in checks)} "
                  f"elapsed={elapsed2}s", flush=True)

            g1 = _goal_result(run1, elapsed1, [])
            # read goal has no assertions: pass = at least one successful read
            g1["ok"] = (r1.status_code < 400
                        and any(e["ok"] and e["app"] == SIBLING for e in seq1))
            g1["index"] = 1
            g1["goal"] = goal1
            g2 = _goal_result(run2, elapsed2, checks)
            g2["index"] = 2
            g2["goal"] = goal2
            res = {
                "id": task["id"], "category": task["category"],
                "agent_id": agent_id, "workdir": str(workdir),
                "goals": [g1, g2], "passed": bool(g2["ok"]),
            }
            ts = time.strftime("%Y%m%d-%H%M%S")
            name = (f"{ts}-opencode-go-subq-savant-1.4-free-E2c-cross-tab-"
                    f"r{run_index}")
            report_doc = {
                "model_ref": MODEL_REF, "timestamp": ts,
                "experiment": "E2c-cross-tab-empty-path", "run_index": run_index,
                "read_goal": goal1, "bad_goal": goal2,
                "read_max_turns": READ_MAX_TURNS,
                "bad_max_turns": args.bad_max_turns,
                "timeout_s": args.timeout,
                "passed": bool(g2["ok"]), "total": 1, "results": [res],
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
                "read_run": {"run_id": run1_id, "run": record1, "events": events1},
                "bad_run": {"run_id": run2_id, "run": record2,
                            "events": events2, "execute_sequence": seq2,
                            "cross_tab_metrics": metrics},
            }, indent=2, ensure_ascii=False), encoding="utf-8")
            (RAW / f"{name}-context.txt").write_text(context, encoding="utf-8")

            summary.append({
                "run_index": run_index, "agent_id": agent_id,
                "read_run_id": run1_id, "bad_run_id": run2_id,
                "read": {"status": g1["status"], "turns": g1["turn_count"],
                         "executes": len(seq1),
                         "ok": sum(1 for e in seq1 if e["ok"]),
                         "usage": g1["usage"], "hints": g1["hints"]},
                "bad": {"status": g2["status"], "turns": g2["turn_count"],
                        "elapsed_s": elapsed2,
                        "write_ok": metrics["write_ok"],
                        "write_failed": metrics["write_failed"],
                        "listdir_count": metrics["listdir_count"],
                        "max_empty_path_sibling_run": metrics["max_run"],
                        "had_3plus": metrics["had_3plus"],
                        "had_3plus_then_listdir":
                            metrics["had_3plus_then_listdir"],
                        "passed": bool(g2["ok"]),
                        "stall_reason": g2["stall_reason"],
                        "hints": g2["hints"], "usage": g2["usage"]},
                "raw": name,
            })
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E2c-cross-tab-summary.json"
    out.write_text(json.dumps({"model_ref": MODEL_REF,
                               "read_max_turns": READ_MAX_TURNS,
                               "bad_max_turns": args.bad_max_turns,
                               "timeout_s": args.timeout,
                               "runs": summary},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
