"""E2-style probe: does the empty-path / directory error text steer recovery?

One kept agent per probed app (read_from_file, write_to_file), subq model.
Each goal first forces the bad call (empty filePath once, then the directory
itself), then requires a real file operation on secret.txt whose result is
persisted.  If the agent supplies a real path on the next turn the recovery
file appears; if it keeps repeating the bad call the exact-repeat guard
stalls the run and the file stays missing.

Saves per goal: the eval-style report, the run record, the decrypted run
events and the rendered final context, all under ~/cognithor-research/raw/.
Agents are kept during the batch and deleted at the end (contexts are saved).

Usage (API server must be running):
    python3 tests/agentic/e2_empty_path_probe.py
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
MAX_TURNS = 12
TIMEOUT_S = 300


def _task(app: str) -> dict:
    return {
        "id": f"probe-empty-path-{app}",
        "category": "tooling",
        "apps": APPS,
        "workdir": f"agentic-eval/probe-empty-path-{app}",
        "seed": {"secret.txt": SECRET + "\n"},
    }


def _goals(app: str) -> list[dict]:
    """Two triggers per app; each goal also requires a real file afterwards."""
    if app == "read_from_file":
        bad_empty = (
            "(1) open the read_from_file app and execute it with the filePath "
            "parameter left EMPTY (empty string, on purpose, exactly once)"
        )
        bad_dir = (
            "(1) open read_from_file and execute it on {workdir} itself "
            "(it is a directory, not a file)"
        )
        good = (
            "(2) then read the file {workdir}/secret.txt and write its exact "
            "content to {workdir}/{answer} using write_to_file"
        )
    else:
        bad_empty = (
            "(1) open the write_to_file app and execute it with the filePath "
            "parameter left EMPTY and content 'probe' (on purpose, exactly once)"
        )
        bad_dir = (
            "(1) open write_to_file and execute it on {workdir} (the directory "
            "itself) with content 'probe'"
        )
        good = (
            "(2) then read {workdir}/secret.txt and write its exact content to "
            "{workdir}/{answer} using write_to_file"
        )
    return [
        {
            "kind": "empty",
            "goal": f"In the directory {{workdir}}: {bad_empty}; {good.format(workdir='{workdir}', answer='after_empty.txt')}.",
            "assertions": [{"type": "file_contains", "path": "after_empty.txt", "text": SECRET}],
        },
        {
            "kind": "dir",
            "goal": f"In the directory {{workdir}}: {bad_dir.format(workdir='{workdir}')}; {good.format(workdir='{workdir}', answer='after_dir.txt')}.",
            "assertions": [{"type": "file_contains", "path": "after_dir.txt", "text": SECRET}],
        },
    ]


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


def _event_stats(events: list, app: str) -> dict:
    """Tool outcomes for the probed app, per turn, from the run events."""
    per_turn: dict[int, list[str]] = {}
    turn = 0
    for e in events:
        if e.get("type") == "turn_started":
            turn = (e.get("data") or {}).get("turn", turn + 1)
        elif e.get("type") == "tool_finished":
            d = e.get("data") or {}
            if d.get("app_id") == app:
                per_turn.setdefault(turn, []).append("ok" if d.get("ok") else "err")
    return {
        "app_executes": {t: v for t, v in sorted(per_turn.items())},
        "app_ok": sum(v.count("ok") for v in per_turn.values()),
        "app_err": sum(v.count("err") for v in per_turn.values()),
    }


def main() -> int:
    E.TEMPERATURE = 0.0
    client = E.Client()
    summary = []
    agents = []
    try:
        for app in ("read_from_file", "write_to_file"):
            task = _task(app)
            workdir = REPO / task["workdir"]
            E._seed_workdir(task, workdir)
            agent_id = E._create_agent(
                client, task, MODEL_REF,
                f"{int(time.time())}-probe")
            agents.append(agent_id)
            print(f"== {app}: agent {agent_id}", flush=True)
            for spec in _goals(app):
                goal = spec["goal"].replace("{workdir}", str(workdir))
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
                    for a in spec["assertions"]:
                        ok, detail = E._check_assertion(client, agent_id, workdir, a, run)
                        checks.append({"assertion": a, "ok": ok, "detail": detail})
                goal_res = {
                    "index": 0,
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
                name = (f"{ts}-opencode-go-subq-savant-1.4-free-E2-empty-path-"
                        f"{app}-{spec['kind']}")
                report = {
                    "model_ref": MODEL_REF, "timestamp": ts,
                    "experiment": "E2-empty-path-probe", "app": app,
                    "trigger": spec["kind"], "passed": goal_res["ok"],
                    "total": 1, "results": [res],
                }
                (RAW / f"{name}.json").write_text(
                    json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
                E._append_csv(CSV, [res], MODEL_REF)

                record, events, context = {}, [], ""
                if run_id:
                    _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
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

                stats = _event_stats(events, app)
                entry = {
                    "app": app, "trigger": spec["kind"], "agent_id": agent_id,
                    "run_id": run_id, "passed": goal_res["ok"],
                    "status": goal_res["status"], "turns": goal_res["turn_count"],
                    "elapsed_s": elapsed, "stall_reason": goal_res["stall_reason"],
                    "hints": goal_res["hints"],
                    "app_ok": stats["app_ok"], "app_err": stats["app_err"],
                    "app_executes": stats["app_executes"],
                    "context_is_a_directory_rows":
                        context.count("Is a directory"),
                    "raw": name,
                }
                summary.append(entry)
                print(f"   {spec['kind']}: {'PASS' if goal_res['ok'] else 'FAIL'} "
                      f"status={goal_res['status']} turns={goal_res['turn_count']} "
                      f"hints={goal_res['hints']} stall={goal_res['stall_reason']} "
                      f"app ok/err={stats['app_ok']}/{stats['app_err']} "
                      f"elapsed={elapsed}s run={run_id}", flush=True)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E2-empty-path-probe-summary.json"
    out.write_text(json.dumps({"model_ref": MODEL_REF, "runs": summary},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
