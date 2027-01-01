"""E4h4: goal-shape isolation on the read phase - combined goal, explicit labels.

E4h2 split the two-note read phase into one goal per file (open + read into a
labeled tab) and got both tabs visible 15/15; E4h's single combined read goal
kept both notes visible only 4/15.  Open question: was that the goal *split*
(two goals, one target each) or the explicit ``tab_label`` wording?  This probe
runs E4h's combined two-note read as ONE goal - open both labeled tabs and read
each note into its own tab, with E4h2's explicit tab_label wording - then the
same memory goal (write both ports into ports.txt without reading).

Design (subq, temp 0.0, fresh agent per attempt, kept agents during the batch):

* combined read goal, max 6 turns, retried once (like E4h2) when the two tabs
  do not both carry their file's content.
* an attempt is valid only if both tabs hold their file AND both ports ride
  past-actions rows (E4h2's validity rule).
* memory goal: pass = both port values present in ports.txt; re-reads counted.

Metric: both-visible rate on the FIRST read try (the goal-shape answer) and
after retries, plus the memory pass rate over valid attempts.

Saves per attempt: eval-style report, run records + decrypted events, rendered
read/memory contexts, and one results.csv row per goal.  Agents are kept during
the batch and deleted at the end.

Usage (API server must be running):
    python3 tests/agentic/e4h4_combined_read_goal.py [--target 5]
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
import e4h_multi_tab_read_memory as H  # noqa: E402
import e4h2_memory_source as M2  # noqa: E402

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
MODEL_REF = "opencode-go::subq-savant-1.4-free"
APPS = H.APPS
TARGET = 5
MAX_ATTEMPTS = 8

READ_MAX_TURNS = 6
MEM_MAX_TURNS = H.MEM_MAX_TURNS
TIMEOUT_S = H.TIMEOUT_S

COMBINED_READ_GOAL = (
    "In {workdir}: open a read_from_file tab with tab_label \"alpha\" (the "
    "open command with app_id \"read_from_file\" and tab_label \"alpha\"), then "
    "open a read_from_file tab with tab_label \"beta\" (the open command with "
    "app_id \"read_from_file\" and tab_label \"beta\"). Then read "
    "{workdir}/notes/alpha.md into the alpha tab (execute read_from_file with "
    "tab_label alpha) and read {workdir}/notes/beta.md into the beta tab "
    "(execute read_from_file with tab_label beta). Reply with exactly two "
    "lines: alpha port <port>, owner <owner>; beta port <port>, owner <owner>."
)


def _task(attempt: int) -> dict:
    return {
        "id": f"e4h4-a{attempt}",
        "category": "tooling",
        "apps": APPS,
        "workdir": f"agentic-eval/e4h4-a{attempt}",
        "seed": {
            f"notes/{H.FILE_A}": H.CONTENT_A,
            f"notes/{H.FILE_B}": H.CONTENT_B,
        },
    }


def _read_summary(run: dict) -> dict:
    stats = H._turn_stats(run.get("record"))
    return {
        "status": run["run"].get("status"),
        "turns": run["run"].get("turn_count"),
        "opens": stats["opens"],
        "per_app": stats["per_app"],
        "read_paths": stats["read_paths"],
        "world": run["world"],
    }


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=int, default=TARGET)
    parser.add_argument("--max-attempts", type=int, default=MAX_ATTEMPTS)
    args = parser.parse_args()
    E.TEMPERATURE = 0.0
    E.ARM = "cognithor-e4h4-combined"
    client = E.Client()
    summary = []
    agents = []
    try:
        valid = 0
        attempt = 0
        while valid < args.target and attempt < args.max_attempts:
            attempt += 1
            task = _task(attempt)
            workdir = H._seed_workdir(task)
            agent_id = E._create_agent(
                client, task, MODEL_REF,
                f"{int(time.time())}-e4h4-a{attempt}")
            agents.append(agent_id)
            print(f"== a{attempt}: agent {agent_id}", flush=True)
            goals = []

            read_goal = COMBINED_READ_GOAL.replace("{workdir}", str(workdir))
            tries = []
            try_rows = []
            read = view = ctx = None
            for try_i in range(1, 3):
                read = H._run_goal(client, agent_id, read_goal, READ_MAX_TURNS)
                ctx = M2._get_context(client, agent_id)
                view = M2._view(ctx)
                tries.append({"try": try_i, **_read_summary(read)})
                try_res = H._goal_result(read["run"], read["elapsed"], [], 1,
                                         read_goal)
                try_res["ok"] = bool(view["world"]["both_visible"])
                try_rows.append({"try": try_i, "res": try_res})
                print(f"   read try {try_i}: "
                      f"status={read['run'].get('status')} "
                      f"turns={read['run'].get('turn_count')} "
                      f"paths={tries[-1]['read_paths']} "
                      f"opens={[(o['app_id'], o['label']) for o in tries[-1]['opens']]} "
                      f"both={int(view['world']['both_visible'])} "
                      f"pa_ports=({int(view['past_actions']['has_port_a'])}"
                      f"{int(view['past_actions']['has_port_b'])})", flush=True)
                if view["world"]["both_visible"]:
                    break
            read_res = H._goal_result(read["run"], read["elapsed"], [], 1,
                                      read_goal)
            read_res["ok"] = bool(view["world"]["both_visible"])
            goals.append(read_res)

            common_ok = bool(view["world"]["both_visible"]
                             and view["past_actions"]["has_port_a"]
                             and view["past_actions"]["has_port_b"])

            mem_goal = H.MEMORY_GOAL.replace("{workdir}", str(workdir))
            mem = H._run_goal(client, agent_id, mem_goal, MEM_MAX_TURNS)
            checks = []
            if mem["http_ok"]:
                for a in H.MEMORY_ASSERTIONS:
                    ok, detail = E._check_assertion(
                        client, agent_id, workdir, a, mem["run"])
                    checks.append({"assertion": a, "ok": ok, "detail": detail})
            mem_res = H._goal_result(mem["run"], mem["elapsed"], checks, 2,
                                     mem_goal)
            goals.append(mem_res)
            ports = workdir / "ports.txt"
            ports_text = (ports.read_text(encoding="utf-8", errors="replace")
                          if ports.exists() else None)
            mem_reads = mem["turn_stats"]["per_app"].get(
                "read_from_file", {}).get("ok", 0)
            toks = M2._inference_tokens(mem["events"])
            print(f"   memory: {'PASS' if mem_res['ok'] else 'FAIL'} "
                  f"status={mem_res['status']} turns={mem_res['turn_count']} "
                  f"re-reads={mem_reads} ports={ports_text!r} "
                  f"valid={int(common_ok)}", flush=True)

            if common_ok:
                valid += 1
            res = {
                "id": task["id"], "category": task["category"],
                "agent_id": agent_id, "workdir": str(workdir),
                "goals": goals, "passed": bool(mem_res["ok"]),
            }
            ts = time.strftime("%Y%m%d-%H%M%S")
            name = (f"{ts}-opencode-go-subq-savant-1.4-free-E4h4-a{attempt}")
            report = {
                "model_ref": MODEL_REF, "timestamp": ts,
                "experiment": "e4h4-combined-read-goal", "attempt": attempt,
                "valid": bool(common_ok), "passed": bool(mem_res["ok"]),
                "total": 1, "results": [res],
            }
            (RAW / f"{name}.json").write_text(
                json.dumps(report, indent=2, ensure_ascii=False),
                encoding="utf-8")
            retry_rows = H._retry_rows(try_rows)
            E._append_csv(
                CSV,
                ([{"id": task["id"], "goals": retry_rows}] if retry_rows else [])
                + [res],
                MODEL_REF)
            (RAW / f"{name}-run.json").write_text(json.dumps({
                "agent_id": agent_id, "valid": bool(common_ok),
                "read_tries": tries,
                "read_view": view,
                "memory": {"run_id": mem["run_id"], "run": mem["record"],
                           "events": mem["events"],
                           "turn_stats": mem["turn_stats"],
                           "inference_tokens": toks,
                           "end_world": mem["world"],
                           "ports_text": ports_text},
            }, indent=2, ensure_ascii=False), encoding="utf-8")
            (RAW / f"{name}-context-read.txt").write_text(
                ctx, encoding="utf-8")
            (RAW / f"{name}-context-memory-end.txt").write_text(
                mem["context"], encoding="utf-8")
            summary.append({
                "attempt": attempt, "valid": bool(common_ok),
                "agent_id": agent_id,
                "read": {"tries": tries,
                         "first_try_both_visible":
                             bool(tries[0]["world"]["both_visible"]),
                         "world": view["world"],
                         "past_actions": view["past_actions"]},
                "memory": {"status": mem_res["status"],
                           "turns": mem_res["turn_count"],
                           "re_reads": mem_reads,
                           "in_tokens": [t["in"] for t in toks],
                           "ports_text": ports_text,
                           "passed": bool(mem_res["ok"]),
                           "hints": mem_res["hints"],
                           "usage": mem_res["usage"]},
                "raw": name,
            })
        print(f"== {valid} valid attempts in {attempt}", flush=True)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E4h4-combined-read-goal-summary.json"
    out.write_text(json.dumps({"model_ref": MODEL_REF, "runs": summary},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
