"""E3b: beam floor probe on a minimal forced-JSON task.

Question: does beam ever emit content, or is ``empty_response`` fully
MODEL-STRATEGY (the model itself returns nothing)? Runs the same tiny
command-forcing goal (read one file, write one file through the
``write_to_file`` app) on each rung: beam x3, plus iceman/subq x1 controls.

Saves per run: the eval-style report, the run record, the decrypted run
events and the rendered final context under ~/cognithor-research/raw/.
Agents are kept during the batch and deleted at the end.

Usage (API server must be running):
    python3 tests/agentic/floor_probe.py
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
SECRET = "FLOOR-PROBE-CONTENT-7"
APPS = ["read_from_file", "write_to_file", "list_directory"]
MAX_TURNS = 4
TIMEOUT_S = 120
TEMP = 0.0
RUNS = [
    ("beam-contributor", 3),
    ("iceman-contributor-free", 1),
    ("subq-savant-1.4-free", 1),
]


def _task() -> dict:
    return {
        "id": "probe-floor-min-json",
        "category": "tooling",
        "apps": APPS,
        "workdir": "agentic-eval/probe-floor-min-json",
        "seed": {"input.txt": SECRET + "\n"},
    }


def _goal(workdir: str) -> str:
    return (
        f"In the directory {workdir}: read input.txt with read_from_file, then "
        f"write its exact content to out.txt in {workdir} using write_to_file."
    )


def fresh_workdir(task: dict, tag: str) -> Path:
    """A unique, freshly seeded workdir for ONE probe run.

    Probes that reuse a single workdir across runs let a stale artifact from an
    earlier run (e.g. ``out.txt``) fake a later run's assertion pass - E3b2's
    subq control "passed" exactly that way. Every run gets its own directory
    (wiped and re-seeded if the tag is reused), so an assertion can only pass on
    what that run itself wrote.
    """
    workdir = REPO / task["workdir"] / tag
    E._seed_workdir(task, workdir)
    return workdir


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


def _event_stats(events: list) -> dict:
    inferences, tools, turns = [], [], []
    for e in events:
        d = e.get("data") or {}
        if e.get("type") == "inference_finished":
            inferences.append({
                "model": d.get("model"),
                "input_tokens": d.get("input_tokens"),
                "output_tokens": d.get("output_tokens"),
            })
        elif e.get("type") == "tool_finished":
            tools.append({"app_id": d.get("app_id"), "ok": d.get("ok")})
        elif e.get("type") == "turn_started":
            turns.append(d.get("turn"))
    return {
        "turns_started": turns,
        "inferences": inferences,
        "inference_output_tokens": sum(i["output_tokens"] or 0 for i in inferences),
        "tool_executes": len(tools),
        "tool_ok": sum(1 for t in tools if t["ok"]),
        "tool_err": sum(1 for t in tools if not t["ok"]),
    }


def main() -> int:
    E.TEMPERATURE = TEMP
    E.ARM = "floor-probe"
    client = E.Client()
    task = _task()
    summary = []
    agents = []
    try:
        for model, repeats in RUNS:
            model_ref = f"opencode-go::{model}"
            for rep in range(1, repeats + 1):
                workdir = fresh_workdir(task, f"{model}-r{rep}")
                agent_id = E._create_agent(
                    client, task, model_ref,
                    f"{int(time.time())}-floor-{model}-r{rep}")
                agents.append(agent_id)
                goal = _goal(str(workdir))
                t0 = time.monotonic()
                r, run = client.call("POST", f"/agents/{agent_id}/runs", json={
                    "goal": goal,
                    "max_turns": MAX_TURNS,
                    "timeout_seconds": TIMEOUT_S,
                    "max_tokens": 32768,
                    "temperature": TEMP,
                })
                elapsed = round(time.monotonic() - t0, 1)
                run = run or {}
                run_id = run.get("run_id")
                checks = []
                if r.status_code < 400:
                    for a in ({"type": "file_contains", "path": "out.txt", "text": SECRET},):
                        ok, detail = E._check_assertion(client, agent_id, workdir, a, run)
                        checks.append({"assertion": a, "ok": ok, "detail": detail})
                goal_res = {
                    "index": 1, "goal": goal,
                    "status": run.get("status"),
                    "turn_count": run.get("turn_count"),
                    "elapsed_seconds": elapsed,
                    "final_response": str(run.get("final_response") or "")[:2000],
                    "usage": run.get("usage"),
                    "hints": run.get("hints"),
                    "stall_reason": run.get("stall_reason"),
                    "turns_without_commands": run.get("turns_without_commands"),
                    "temperature": TEMP,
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
                name = f"{ts}-opencode-go-{model}-E3b-floor-r{rep}"
                report = {
                    "model_ref": model_ref, "timestamp": ts,
                    "experiment": "E3b-floor-probe", "repeat": rep,
                    "passed": goal_res["ok"], "total": 1, "results": [res],
                }
                (RAW / f"{name}.json").write_text(
                    json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
                E._append_csv(CSV, [res], model_ref)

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

                stats = _event_stats(events)
                entry = {
                    "model": model, "repeat": rep, "agent_id": agent_id,
                    "run_id": run_id, "passed": goal_res["ok"],
                    "status": goal_res["status"],
                    "turns": goal_res["turn_count"],
                    "elapsed_s": elapsed,
                    "final_response_empty": not str(goal_res["final_response"]).strip(),
                    "final_response": goal_res["final_response"][:200],
                    "usage": goal_res["usage"],
                    "hints": goal_res["hints"],
                    "stall_reason": goal_res["stall_reason"],
                    **stats,
                    "raw": name,
                }
                summary.append(entry)
                print(f"   {model} r{rep}: {'PASS' if goal_res['ok'] else 'FAIL'} "
                      f"status={goal_res['status']} turns={goal_res['turn_count']} "
                      f"resp_empty={entry['final_response_empty']} "
                      f"inf_out_tokens={stats['inference_output_tokens']} "
                      f"tool_ok/err={stats['tool_ok']}/{stats['tool_err']} "
                      f"elapsed={elapsed}s", flush=True)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E3b-floor-probe-summary.json"
    out.write_text(json.dumps({"runs": summary}, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
