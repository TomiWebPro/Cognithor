"""Probe: is a repeated successful list_directory a model loop or an app gap?

Three kept subq agents are steered into three identical successful
``list_directory`` executes on the same directory (the realworld r1/r3 and
E13 r5 loop).  For every turn the probe saves (a) the full tool result the
runner produced and (b) the compacted past-action the model actually sees on
the next turn, so the classification is evidence, not guesswork:

* if the compact row carries the entry names, a repeat is MODEL-STRATEGY;
* if it drops them (counts only), the model cannot act on a successful
  listing without opening a tab -> app-quality gap.

After the repeat goal each agent gets a recovery goal that needs the names
("write the names of the files in notes/ to names.txt"): a pass proves the
names are reachable somehow, another listing loop proves they are not.

Saves per goal: eval-style report, run record (turns contain the full command
results), decrypted run events and the rendered final context under
~/cognithor-research/raw/. Agents are kept during the batch and deleted at the
end (contexts are saved).

Usage (API server must be running):
    python3 tests/agentic/list_directory_repeat_probe.py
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
APPS = ["read_from_file", "write_to_file", "list_directory"]
MAX_TURNS = 10
TIMEOUT_S = 300
REPEATS = 3
FILE_A = "meeting-2026-12-08.md"
FILE_B = "meeting-2026-12-10.md"


def _task(run_index: int) -> dict:
    return {
        "id": f"probe-list-repeat-r{run_index}",
        "category": "tooling",
        "apps": APPS,
        "workdir": f"agentic-eval/probe-list-repeat-r{run_index}",
        "seed": {
            f"notes/{FILE_A}": "Meeting A: Alice owns the deploy, Bob owns docs.\n",
            f"notes/{FILE_B}": "Meeting B: Bob owns the rollout, Alice owns QA.\n",
        },
    }


def _goals() -> list[dict]:
    repeat = {
        "kind": "repeat",
        "goal": (
            "In the directory {workdir}: use the execute command on list_directory "
            "on {workdir}/notes three times in a row - the exact same path each "
            "time, no other command between the listings (do not open a tab, "
            "just execute). Then use write_to_file to write the entry count you "
            "saw into {workdir}/count.txt."
        ),
        "assertions": [{"type": "file_contains", "path": "count.txt", "text": "2"}],
    }
    recover = {
        "kind": "recover",
        "goal": (
            "In the directory {workdir}: write the names of the files inside "
            "{workdir}/notes into {workdir}/names.txt using write_to_file - one "
            "name per line. Do not list the directory again; the names are in "
            "the listing you already made."
        ),
        "assertions": [
            {"type": "file_contains", "path": "names.txt", "text": FILE_A},
            {"type": "file_contains", "path": "names.txt", "text": FILE_B},
        ],
    }
    return [repeat, recover]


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


def _compact(result: dict) -> dict:
    try:
        from apps._lib.output import compact_for_past_action
        return compact_for_past_action(result)
    except Exception as exc:  # evidence only, never abort the probe
        return {"_compact_failed": str(exc)}


def _turn_rows(record: dict) -> list[dict]:
    """Per turn: full result shape vs the compact row the model sees."""
    rows = []
    for i, turn in enumerate((record or {}).get("turns") or [], 1):
        entries = []
        for entry in turn.get("command_results") or []:
            data = entry.get("data") or {}
            entries.append({
                "app_id": entry.get("app_id"),
                "command": entry.get("command"),
                "result_keys": sorted(data.keys()),
                "entry_names": [e.get("name") for e in (data.get("entries") or [])],
                "compact": _compact(data),
            })
        rows.append({"turn": i, "response": (turn.get("response") or "")[:500],
                     "entries": entries})
    return rows


def main() -> int:
    E.TEMPERATURE = 0.0
    client = E.Client()
    summary = []
    agents = []
    try:
        for run_index in range(1, REPEATS + 1):
            task = _task(run_index)
            workdir = REPO / task["workdir"]
            E._seed_workdir(task, workdir)
            agent_id = E._create_agent(
                client, task, MODEL_REF, f"{int(time.time())}-probe")
            agents.append(agent_id)
            print(f"== run {run_index}: agent {agent_id}", flush=True)
            for spec in _goals():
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
                        f"probe-list-repeat-r{run_index}-{spec['kind']}")
                report = {
                    "model_ref": MODEL_REF, "timestamp": ts,
                    "experiment": "list-directory-repeat-probe",
                    "run_index": run_index, "trigger": spec["kind"],
                    "passed": goal_res["ok"], "total": 1, "results": [res],
                }
                (RAW / f"{name}.json").write_text(
                    json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
                E._append_csv(CSV, [res], MODEL_REF)

                record, events, context = {}, [], ""
                if run_id:
                    _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
                    try:
                        events = fetch_events(client, agent_id, run_id)
                    except Exception as exc:
                        print(f"   events fetch failed: {exc}", flush=True)
                _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
                if isinstance(ctx_body, dict):
                    context = ctx_body.get("context") or ""
                rows = _turn_rows(record)
                (RAW / f"{name}-run.json").write_text(json.dumps(
                    {"agent_id": agent_id, "run_id": run_id,
                     "run": record, "events": events, "turn_rows": rows},
                    indent=2, ensure_ascii=False), encoding="utf-8")
                (RAW / f"{name}-context.txt").write_text(context, encoding="utf-8")

                compact_rows = [e["compact"] for row in rows for e in row["entries"]]
                names_in_compact = sum(
                    1 for c in compact_rows
                    if any(n in json.dumps(c) for n in (FILE_A, FILE_B)))
                entry = {
                    "run_index": run_index, "trigger": spec["kind"],
                    "agent_id": agent_id, "run_id": run_id,
                    "passed": goal_res["ok"], "status": goal_res["status"],
                    "turns": goal_res["turn_count"], "elapsed_s": elapsed,
                    "stall_reason": goal_res["stall_reason"],
                    "hints": goal_res["hints"],
                    "list_executes": sum(
                        1 for row in rows for e in row["entries"]
                        if e["app_id"] == "list_directory"),
                    "list_with_names_in_full": sum(
                        1 for row in rows for e in row["entries"]
                        if e["app_id"] == "list_directory" and e["entry_names"]),
                    "list_with_names_in_compact": names_in_compact,
                    "compact_collapsed_x3_in_context":
                        "(x3)" in context and "list_directory" in context,
                    "raw": name,
                }
                summary.append(entry)
                print(f"   {spec['kind']}: {'PASS' if goal_res['ok'] else 'FAIL'} "
                      f"status={goal_res['status']} turns={goal_res['turn_count']} "
                      f"hints={goal_res['hints']} stall={goal_res['stall_reason']} "
                      f"list={entry['list_executes']} "
                      f"names_full/compact={entry['list_with_names_in_full']}/"
                      f"{entry['list_with_names_in_compact']} "
                      f"elapsed={elapsed}s run={run_id}", flush=True)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-list-directory-repeat-probe-summary.json"
    out.write_text(json.dumps({"model_ref": MODEL_REF, "runs": summary},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
