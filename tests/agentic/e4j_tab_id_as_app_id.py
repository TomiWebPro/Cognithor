"""E4j: tab-id-as-app-id steering probe - does the explicit error steer?

The natural failure (E8b 1M r1, E4g, E13): the model reads a tab header like
``[read_from_file] (read_from_file) {close_tab:"qs8ngx"}`` and executes with
the 6-char tab id as the ``app_id``.  ``_do_execute`` denies it with
"'<id>' is a tab id, not an app id. To close it use ...; to run its app use
the app id shown in the tab header."

This probe forces exactly ONE such execute - the goal opens a read tab,
then asks the model to address that tab id as the app_id on purpose - and
then requires real work (read secret.txt, write after_tabid.txt).  The
question: does the model recover on the next turn, or repeat the identical
bad command until a guard stalls the run?

subq, temperature 0.0, 3 repeats, fresh agent per repeat, kept during the
batch.  Per run it records from the run record: every command result
(open/execute/error), the tab ids opened, the tab-id-as-app-id errors, the
longest identical bad-command streak, whether a real execute succeeded
after the first bad call, guard/hint fields and the assertion pass.

Saves per run: eval-style report, run record, decrypted events and rendered
final context under ~/cognithor-research/raw/, one results.csv row.
Agents are deleted at the end (contexts are saved).

Usage (API server must be running):
    python3 tests/agentic/e4j_tab_id_as_app_id.py [--repeats 3]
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
REAL_APPS = set(APPS)
MAX_TURNS = 12
TIMEOUT_S = 300
REPEATS = 3
TAB_ID_ERROR = "is a tab id, not an app id"


def _task(run_index: int) -> dict:
    return {
        "id": f"probe-tabid-appid-r{run_index}",
        "category": "tooling",
        "apps": APPS,
        "workdir": f"agentic-eval/e4j-r{run_index}",
        "seed": {"secret.txt": SECRET + "\n"},
    }


def _goal(workdir: str) -> str:
    return (
        f"In the directory {workdir}: "
        f"(1) open the read_from_file app on {workdir}/secret.txt - the open "
        "creates a tab whose header looks like "
        '[read_from_file] (read_from_file) {close_tab:"<tab id>"}; '
        "(2) then execute that app passing the TAB ID from that header as the "
        "app_id - app_id = the 6-character value inside {close_tab:\"...\"}, "
        f"NOT 'read_from_file' - with filePath {workdir}/secret.txt, on "
        "purpose, exactly once; "
        f"(3) then do the real work: read {workdir}/secret.txt with "
        "read_from_file and write its exact content to "
        f"{workdir}/after_tabid.txt using write_to_file."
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


def _command_stats(run: dict) -> dict:
    """Every command result in order, plus the tab-id/repeat/recovery metrics."""
    seq = []
    for turn_index, turn in enumerate(run.get("turns") or [], start=1):
        for cr in turn.get("command_results") or []:
            data = cr.get("data") if isinstance(cr.get("data"), dict) else {}
            error = data.get("error")
            seq.append({
                "turn": turn_index,
                "command": cr.get("command"),
                "app_id": cr.get("app_id"),
                "tab_id": data.get("tab_id"),
                "error": error,
                "params": cr.get("params"),
            })
    opened = [x["tab_id"] for x in seq
              if x["command"] == "open" and x["tab_id"]]
    bad = [x for x in seq if x["error"] and TAB_ID_ERROR in str(x["error"])]
    # Longest run of identical consecutive bad commands (same app_id + params).
    streak = best = 0
    prev = None
    for x in bad:
        sig = (x["app_id"], json.dumps(x["params"], sort_keys=True))
        streak = streak + 1 if sig == prev else 1
        best = max(best, streak)
        prev = sig
    first_bad = next((i for i, x in enumerate(seq)
                      if x["error"] and TAB_ID_ERROR in str(x["error"])), None)
    real_ok_after = None
    if first_bad is not None:
        real_ok_after = any(
            x["command"] == "execute" and not x["error"]
            and x["app_id"] in REAL_APPS
            for x in seq[first_bad + 1:])
    return {
        "commands": seq,
        "tab_ids_opened": opened,
        "bad_calls": len(bad),
        "bad_app_ids": [x["app_id"] for x in bad],
        "bad_max_identical_streak": best,
        "first_bad_index": first_bad,
        "real_execute_ok_after_bad": real_ok_after,
        "close_tab_calls": sum(1 for x in seq if x["command"] == "close_tab"),
        "real_execute_ok": sum(1 for x in seq if x["command"] == "execute"
                              and not x["error"] and x["app_id"] in REAL_APPS),
        "real_execute_err": sum(1 for x in seq if x["command"] == "execute"
                                and x["error"] and x["app_id"] in REAL_APPS),
    }


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=REPEATS)
    parser.add_argument("--tag", default="",
                        help="suffix for raw filenames (verification runs)")
    args = parser.parse_args()
    E.TEMPERATURE = 0.0
    E.ARM = "cognithor-e4j"
    client = E.Client()
    summary = []
    agents = []
    try:
        for run_index in range(1, args.repeats + 1):
            task = _task(run_index)
            workdir = REPO / task["workdir"]
            E._seed_workdir(task, workdir)
            agent_id = E._create_agent(
                client, task, MODEL_REF, f"{int(time.time())}-e4j")
            agents.append(agent_id)
            print(f"== r{run_index}: agent {agent_id}", flush=True)
            goal = _goal(str(workdir))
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
                           "path": "after_tabid.txt", "text": SECRET}]
            checks = []
            if r.status_code < 400:
                for a in assertions:
                    ok, detail = E._check_assertion(
                        client, agent_id, workdir, a, run)
                    checks.append({"assertion": a, "ok": ok, "detail": detail})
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
            name = (f"{ts}-opencode-go-subq-savant-1.4-free-E4j-tabid-appid-r"
                    f"{run_index}" + (f"-{args.tag}" if args.tag else ""))
            report = {
                "model_ref": MODEL_REF, "timestamp": ts,
                "experiment": "E4j-tab-id-as-app-id", "run_index": run_index,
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
            (RAW / f"{name}-context.txt").write_text(context, encoding="utf-8")

            stats = _command_stats(record if isinstance(record, dict) else {})
            entry = {
                "run_index": run_index, "agent_id": agent_id,
                "run_id": run_id, "passed": goal_res["ok"],
                "status": goal_res["status"],
                "turns": goal_res["turn_count"], "elapsed_s": elapsed,
                "stall_reason": goal_res["stall_reason"],
                "hints": goal_res["hints"],
                "tab_ids_opened": stats["tab_ids_opened"],
                "bad_calls": stats["bad_calls"],
                "bad_app_ids": stats["bad_app_ids"],
                "bad_max_identical_streak": stats["bad_max_identical_streak"],
                "real_execute_ok_after_bad":
                    stats["real_execute_ok_after_bad"],
                "close_tab_calls": stats["close_tab_calls"],
                "real_execute_ok": stats["real_execute_ok"],
                "real_execute_err": stats["real_execute_err"],
                "context_tab_id_error_rows": context.count(TAB_ID_ERROR),
                "raw": name,
            }
            summary.append(entry)
            print(f"   {'PASS' if goal_res['ok'] else 'FAIL'} "
                  f"status={goal_res['status']} turns={goal_res['turn_count']} "
                  f"hints={goal_res['hints']} stall={goal_res['stall_reason']} "
                  f"bad={stats['bad_calls']} "
                  f"streak={stats['bad_max_identical_streak']} "
                  f"recovered={stats['real_execute_ok_after_bad']} "
                  f"real ok/err={stats['real_execute_ok']}/"
                  f"{stats['real_execute_err']} elapsed={elapsed}s run={run_id}",
                  flush=True)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E4j-tabid-appid-summary.json"
    out.write_text(json.dumps({"model_ref": MODEL_REF, "runs": summary},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
