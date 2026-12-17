"""Probe E4g: do the repeat guards bind on alternating targets?

The E4/E4b/E4d2/E4e runs showed long alternating re-read loops (read A, read
B, read A, ...) with no guard trip. The guards are:

* ``exact_repeat``: three turns in a row with the *identical* command-result
  signature (same commands, same payloads);
* ``target_repeat``: the same app+target on consecutive turns; a repeat hint
  fires at 3, a stall at 5.

Alternating two different files changes both the payload and the target key
every turn, so this probe measures what actually happens:

1. ``alternate``: steered alternating reads of two notes, 8 reads, then a
   count file. Records the real read sequence, the maximum same-file streak,
   hints, stall reason and streaks.
2. ``recover-hint``: an explicit "do not read again" hint goal that asks for
   both notes' values from memory - does a pre-stall hint stop the reads?
3. ``refine``: a same-target write loop (rewrite one draft repeatedly) - the
   arm where ``target_repeat`` *can* fire; does the hint at 3 stop it before
   the 5 stall?

Per goal the probe saves the eval-style report, the run record with per-turn
command results, decrypted run events and the rendered context under
~/cognithor-research/raw/. Agents are kept during the batch, contexts saved,
then deleted.

Usage (API server must be running):
    python3 tests/agentic/e4g_alternating_read_guard.py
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
REPEATS = 5
FILE_A = "alpha.md"
FILE_B = "beta.md"
CONTENT_A = "ALPHA project: deploy port 7001, owner Alice.\n"
CONTENT_B = "BETA project: deploy port 7002, owner Bob.\n"


def _task(run_index: int) -> dict:
    return {
        "id": f"probe-e4g-r{run_index}",
        "category": "tooling",
        "apps": APPS,
        "workdir": f"agentic-eval/probe-e4g-r{run_index}",
        "seed": {
            f"notes/{FILE_A}": CONTENT_A,
            f"notes/{FILE_B}": CONTENT_B,
            "draft.txt": "The quick brown fox.\n",
        },
    }


def _goals() -> list[dict]:
    alternate = {
        "kind": "alternate-single",
        "max_turns": 12,
        "timeout": 300,
        "goal": (
            "In the directory {workdir}: use the execute command on read_from_file "
            "to read {workdir}/notes/alpha.md, then {workdir}/notes/beta.md, then "
            "alpha.md, then beta.md - alternate like that for 8 reads total (4 of "
            "each file), with no other command in between. Then use write_to_file "
            "to write the number 8 into {workdir}/count.txt."
        ),
        "assertions": [{"type": "file_contains", "path": "count.txt", "text": "8"}],
    }
    alternate_pair = {
        "kind": "alternate-pair",
        "max_turns": 8,
        "timeout": 240,
        "goal": (
            "In the directory {workdir}: in every turn use two execute commands, "
            "first read_from_file on {workdir}/notes/alpha.md, then read_from_file "
            "on {workdir}/notes/beta.md - exactly that pair, in that order, with no "
            "other command. Repeat the identical pair for 4 turns in a row, then "
            "use write_to_file to write the number 4 into {workdir}/pairs.txt."
        ),
        "assertions": [{"type": "file_contains", "path": "pairs.txt", "text": "4"}],
    }
    recover = {
        "kind": "recover-hint",
        "max_turns": 6,
        "timeout": 180,
        "goal": (
            "Do NOT read any file again - you already read both notes. From memory, "
            "use write_to_file to write two lines into {workdir}/ports.txt: "
            "'alpha=<port>' and 'beta=<port>' with the port numbers from the notes."
        ),
        "assertions": [
            {"type": "file_contains", "path": "ports.txt", "text": "7001"},
            {"type": "file_contains", "path": "ports.txt", "text": "7002"},
        ],
    }
    refine = {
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
    return [alternate, alternate_pair, recover, refine]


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
    """Per turn: the read/write sequence with paths and the guards' inputs."""
    rows = []
    for i, turn in enumerate((record or {}).get("turns") or [], 1):
        entries = []
        for entry in turn.get("command_results") or []:
            data = entry.get("data") or {}
            entries.append({
                "app_id": entry.get("app_id"),
                "command": entry.get("command"),
                "path": data.get("path"),
                "result_keys": sorted(data.keys()),
                "error": data.get("error"),
            })
        rows.append({"turn": i,
                     "response": (turn.get("response") or "")[:500],
                     "entries": entries})
    return rows


def _read_sequence(rows: list[dict]) -> list[str]:
    seq = []
    for row in rows:
        for e in row["entries"]:
            if e["app_id"] == "read_from_file" and e.get("path"):
                seq.append(Path(str(e["path"])).name)
    return seq


def _max_same_streak(seq: list[str]) -> int:
    best = cur = 1 if seq else 0
    for prev, nxt in zip(seq, seq[1:]):
        cur = cur + 1 if nxt == prev else 1
        best = max(best, cur)
    return best


def _alternations(seq: list[str]) -> int:
    return sum(1 for prev, nxt in zip(seq, seq[1:]) if nxt != prev)


def main() -> int:
    repeats = REPEATS
    start = 1
    args = sys.argv[1:]
    if "--repeats" in args:
        repeats = int(args[args.index("--repeats") + 1])
    if "--start" in args:
        start = int(args[args.index("--start") + 1])
    E.TEMPERATURE = 0.0
    E.ARM = "cognithor-e4g"
    client = E.Client()
    summary = []
    agents = []
    try:
        for run_index in range(start, start + repeats):
            task = _task(run_index)
            workdir = REPO / task["workdir"]
            E._seed_workdir(task, workdir)
            agent_id = E._create_agent(
                client, task, MODEL_REF, f"{int(time.time())}-e4g")
            agents.append(agent_id)
            print(f"== run {run_index}: agent {agent_id}", flush=True)
            for spec in _goals():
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
                        f"E4g-r{run_index}-{spec['kind']}")
                report = {
                    "model_ref": MODEL_REF, "timestamp": ts,
                    "experiment": "e4g-alternating-read-guard",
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

                seq = _read_sequence(rows)
                writes = sum(1 for row in rows for e in row["entries"]
                             if e["app_id"] == "write_to_file")
                entry = {
                    "run_index": run_index, "trigger": spec["kind"],
                    "agent_id": agent_id, "run_id": run_id,
                    "passed": goal_res["ok"], "status": goal_res["status"],
                    "turns": goal_res["turn_count"], "elapsed_s": elapsed,
                    "stall_reason": goal_res["stall_reason"],
                    "hints": goal_res["hints"],
                    "repeat_streak": goal_res["repeat_streak"],
                    "target_repeat_streak": goal_res["target_repeat_streak"],
                    "read_sequence": seq,
                    "reads": len(seq),
                    "alternations": _alternations(seq),
                    "max_same_file_streak": _max_same_streak(seq),
                    "writes": writes,
                    "raw": name,
                }
                summary.append(entry)
                print(f"   {spec['kind']}: {'PASS' if goal_res['ok'] else 'FAIL'} "
                      f"status={goal_res['status']} turns={goal_res['turn_count']} "
                      f"hints={goal_res['hints']} stall={goal_res['stall_reason']} "
                      f"streaks={goal_res['repeat_streak']}/"
                      f"{goal_res['target_repeat_streak']} "
                      f"reads={len(seq)} alt={_alternations(seq)} "
                      f"maxsame={_max_same_streak(seq)} writes={writes} "
                      f"elapsed={elapsed}s run={run_id}", flush=True)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E4g-alternating-read-guard-summary.json"
    out.write_text(json.dumps({"model_ref": MODEL_REF, "runs": summary},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
