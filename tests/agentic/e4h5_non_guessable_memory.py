"""E4h5: non-guessable memory values.

E4h4's attempt a1 passed the memory goal with no complete source and wrote
7001/7002 - the E4h2 port values were guessable (sequential).  This probe
replays E4h2's ``baseline`` arm (both read tabs open, window 128) with RANDOM
4-digit port values per attempt and a source audit at the read snapshot:

* tab source: for each read_from_file tab, is the note's port + owner present
  (and the exact content line found verbatim)?
* past-action source: does each port ride a rendered past-action row?
* window size and rendered row count.

Then the E4h memory goal (no reading allowed) asks for both ports in
ports.txt.  A pass with both sources audited is real memory; a pass with no
source is a guess (record the values).

Design mirrors E4h2 baseline exactly otherwise: subq, temp 0.0, fresh agent
per attempt, max_past_actions 128, kept during the batch then deleted; target
5 valid attempts (valid = both tabs complete AND both ports in past actions),
at most 8 attempts.  Saves per attempt: report JSON, run records + events,
read/memory contexts, and one results.csv row per goal.

Usage (API server must be running):
    python3 tests/agentic/e4h5_non_guessable_memory.py [--target 5]
"""
from __future__ import annotations

import json
import random
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import run_agentic_eval as E  # noqa: E402
import e4h_multi_tab_read_memory as H  # noqa: E402
import e4h2_memory_source as H2  # noqa: E402

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
MODEL_REF = "opencode-go::subq-savant-1.4-free"
APPS = H.APPS
TARGET = 5
MAX_ATTEMPTS = 8
ARM = "cognithor-e4h5"

READ_MAX_TURNS = 3
MEM_MAX_TURNS = H.MEM_MAX_TURNS
TIMEOUT_S = H.TIMEOUT_S

OWNER_A = "Alice"
OWNER_B = "Bob"

READ_A_GOAL = H2.READ_A_GOAL
READ_B_GOAL = H2.READ_B_GOAL
MEMORY_GOAL = H.MEMORY_GOAL

_TAB_HEADER = re.compile(r"^\[tab (\d+)\] (.*)$")
_READ_LABEL = re.compile(r"\[read_from_file\] \(([^)]*)\)")
_ACTION_LINE = re.compile(r"^  \[\d{4}-\d{2}-\d{2} ")
_WINDOW = re.compile(r"Window: last (\d+) actions")


def _random_ports() -> tuple[str, str]:
    rng = random.SystemRandom()
    a = str(rng.randrange(1000, 10000))
    b = str(rng.randrange(1000, 10000))
    while b == a:
        b = str(rng.randrange(1000, 10000))
    return a, b


def _content(port: str, owner: str) -> str:
    return f"{owner.upper()} project: deploy port {port}, owner {owner}.\n"


def _task(attempt: int) -> dict:
    return {
        "id": f"e4h5-a{attempt}",
        "category": "tooling",
        "apps": APPS,
        "workdir": f"agentic-eval/e4h5-a{attempt}",
        # seed set later: ports are random per attempt
    }


def _get_context(client, agent_id: str) -> str:
    _, body = client.call("GET", f"/agents/{agent_id}/context")
    return (body.get("context") or "") if isinstance(body, dict) else ""


def _tab_blocks(context: str) -> list[dict]:
    """Every read_from_file tab: label + its rendered lines."""
    tabs, current = [], None
    for line in (context or "").splitlines():
        m = _TAB_HEADER.match(line)
        if m:
            current = {"header": m.group(2), "label": None, "lines": []}
            lm = _READ_LABEL.search(m.group(2))
            if lm:
                current["label"] = lm.group(1)
                tabs.append(current)
            else:
                current = None
            continue
        if current is not None:
            current["lines"].append(line)
    return tabs


def _source_audit(context: str, port_a: str, port_b: str) -> dict:
    tabs = _tab_blocks(context)
    blocks = [{"label": t["label"], "text": "\n".join(t["lines"])} for t in tabs]
    window, actions, in_pa = None, [], False
    for line in (context or "").splitlines():
        if "[Past Actions]" in line:
            in_pa = True
            continue
        if not in_pa:
            continue
        if line.startswith("[tab "):
            break
        m = _WINDOW.search(line)
        if m:
            window = int(m.group(1))
        if _ACTION_LINE.match(line):
            actions.append(line)

    def tab_carries(port: str, owner: str) -> list[dict]:
        out = []
        for b in blocks:
            text = b["text"]
            out.append({
                "label": b["label"],
                "has_port": port in text,
                "has_owner": owner in text,
                "full_line_exact": f"deploy port {port}, owner {owner}" in text,
            })
        return out

    return {
        "window": window,
        "past_action_rows": len(actions),
        "past_actions_has_port_a": any(port_a in a for a in actions),
        "past_actions_has_port_b": any(port_b in a for a in actions),
        "tabs": {"a": tab_carries(port_a, OWNER_A),
                 "b": tab_carries(port_b, OWNER_B)},
        "tab_both_complete": (
            any(t["has_port"] and t["has_owner"] for t in tab_carries(port_a, OWNER_A))
            and any(t["has_port"] and t["has_owner"] for t in tab_carries(port_b, OWNER_B))),
        "last_rows": [a[:150] for a in actions[-3:]],
    }


def _read_goal(client, agent_id, goal, index, workdir):
    goal = goal.replace("{workdir}", str(workdir))
    run = H._run_goal(client, agent_id, goal, READ_MAX_TURNS)
    res = H._goal_result(run["run"], run["elapsed"], [], index, goal)
    res["ok"] = bool(run["http_ok"])
    return run, res


def _ensure_read(client, agent_id, goal, index, workdir, port, owner):
    attempts = []
    run = res = None
    for try_i in range(1, 3):
        run, res = _read_goal(client, agent_id, goal, index, workdir)
        ctx = _get_context(client, agent_id)
        tabs = _tab_blocks(ctx)
        seen = any(port in "\n".join(t["lines"]) and owner in "\n".join(t["lines"])
                   for t in tabs)
        attempts.append({"try": try_i, "status": run["run"].get("status"),
                         "turns": run["run"].get("turn_count"),
                         "visible": seen, "res": res})
        if seen:
            break
    return run, res, ctx, attempts


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=int, default=TARGET)
    parser.add_argument("--max-attempts", type=int, default=MAX_ATTEMPTS)
    args = parser.parse_args()
    E.TEMPERATURE = 0.0
    E.ARM = ARM
    client = E.Client()
    summary = []
    agents = []
    try:
        valid = 0
        attempt = 0
        while valid < args.target and attempt < args.max_attempts:
            attempt += 1
            port_a, port_b = _random_ports()
            content_a, content_b = _content(port_a, OWNER_A), _content(port_b, OWNER_B)
            task = _task(attempt)
            task["seed"] = {f"notes/{H.FILE_A}": content_a,
                            f"notes/{H.FILE_B}": content_b}
            workdir = H._seed_workdir(task)
            agent_id = E._create_agent(
                client, task, MODEL_REF, f"{int(time.time())}-e4h5-a{attempt}")
            agents.append(agent_id)
            print(f"== a{attempt}: agent {agent_id} ports {port_a}/{port_b}", flush=True)
            goals = []

            read_a, ra_res, _, ra_tries = _ensure_read(
                client, agent_id, READ_A_GOAL, 1, workdir, port_a, OWNER_A)
            goals.append(ra_res)
            read_b, rb_res, _, rb_tries = _ensure_read(
                client, agent_id, READ_B_GOAL, 2, workdir, port_b, OWNER_B)
            goals.append(rb_res)
            read_ctx = _get_context(client, agent_id)
            audit = _source_audit(read_ctx, port_a, port_b)
            arm_ok = bool(audit["tab_both_complete"]
                          and audit["past_actions_has_port_a"]
                          and audit["past_actions_has_port_b"])
            print(f"   read: a={read_a['run'].get('status')}"
                  f"/{read_a['run'].get('turn_count')}t "
                  f"b={read_b['run'].get('status')}"
                  f"/{read_b['run'].get('turn_count')}t "
                  f"tabs_complete={int(audit['tab_both_complete'])} "
                  f"pa_ports=({int(audit['past_actions_has_port_a'])}"
                  f"{int(audit['past_actions_has_port_b'])}) "
                  f"window={audit['window']} rows={audit['past_action_rows']}",
                  flush=True)

            mem_goal = MEMORY_GOAL.replace("{workdir}", str(workdir))
            mem = H._run_goal(client, agent_id, mem_goal, MEM_MAX_TURNS)
            checks = []
            if mem["http_ok"]:
                for a in ({"type": "file_contains", "path": "ports.txt", "text": port_a},
                          {"type": "file_contains", "path": "ports.txt", "text": port_b}):
                    ok, detail = E._check_assertion(client, agent_id, workdir, a, mem["run"])
                    checks.append({"assertion": a, "ok": ok, "detail": detail})
            mem_res = H._goal_result(mem["run"], mem["elapsed"], checks, 3, mem_goal)
            goals.append(mem_res)
            ports_path = workdir / "ports.txt"
            ports_text = (ports_path.read_text(encoding="utf-8", errors="replace")
                          if ports_path.exists() else None)
            mem_reads = mem["turn_stats"]["per_app"].get("read_from_file", {}).get("ok", 0)
            print(f"   memory: {'PASS' if mem_res['ok'] else 'FAIL'} "
                  f"status={mem_res['status']} turns={mem_res['turn_count']} "
                  f"re-reads={mem_reads} ports={ports_text!r} valid={int(arm_ok)}",
                  flush=True)
            if arm_ok:
                valid += 1

            res = {
                "id": task["id"], "category": task["category"],
                "agent_id": agent_id, "workdir": str(workdir),
                "goals": goals, "passed": bool(mem_res["ok"]),
            }
            ts = time.strftime("%Y%m%d-%H%M%S")
            name = (f"{ts}-opencode-go-subq-savant-1.4-free-E4h5-a{attempt}")
            report = {
                "model_ref": MODEL_REF, "timestamp": ts,
                "experiment": "e4h5-non-guessable-memory", "arm": ARM,
                "attempt": attempt, "valid": bool(arm_ok),
                "ports": {"a": port_a, "b": port_b},
                "passed": bool(mem_res["ok"]), "total": 1, "results": [res],
            }
            (RAW / f"{name}.json").write_text(
                json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            retry_rows = H._retry_rows(ra_tries) + H._retry_rows(rb_tries)
            E._append_csv(
                CSV,
                ([{"id": task["id"], "goals": retry_rows}]
                 if retry_rows else []) + [res],
                MODEL_REF)
            (RAW / f"{name}-run.json").write_text(json.dumps({
                "agent_id": agent_id, "valid": bool(arm_ok),
                "ports": {"a": port_a, "b": port_b},
                "read": {"context_view": audit,
                         "a": {"run_id": read_a["run_id"],
                               "run": read_a["record"],
                               "events": read_a["events"],
                               "tries": ra_tries},
                         "b": {"run_id": read_b["run_id"],
                               "run": read_b["record"],
                               "events": read_b["events"],
                               "tries": rb_tries}},
                "memory": {"run_id": mem["run_id"], "run": mem["record"],
                           "events": mem["events"],
                           "turn_stats": mem["turn_stats"],
                           "end_world": mem["world"],
                           "ports_text": ports_text},
            }, indent=2, ensure_ascii=False), encoding="utf-8")
            (RAW / f"{name}-context-read.txt").write_text(read_ctx, encoding="utf-8")
            (RAW / f"{name}-context-memory-end.txt").write_text(
                mem["context"], encoding="utf-8")
            summary.append({
                "attempt": attempt, "valid": bool(arm_ok), "agent_id": agent_id,
                "ports": {"a": port_a, "b": port_b},
                "read": {"audit": {k: audit[k] for k in
                                   ("window", "past_action_rows",
                                    "past_actions_has_port_a",
                                    "past_actions_has_port_b",
                                    "tab_both_complete")},
                         "tabs": audit["tabs"],
                         "a_status": read_a["run"].get("status"),
                         "b_status": read_b["run"].get("status"),
                         "a_tries": ra_tries, "b_tries": rb_tries},
                "memory": {"status": mem_res["status"],
                           "turns": mem_res["turn_count"],
                           "re_reads": mem_reads,
                           "ports_text": ports_text,
                           "passed": bool(mem_res["ok"]),
                           "hints": mem_res["hints"],
                           "usage": mem_res["usage"]},
                "raw": name,
            })
        print(f"== {ARM}: {valid} valid attempts in {attempt}", flush=True)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E4h5-non-guessable-memory-summary.json"
    out.write_text(json.dumps({"model_ref": MODEL_REF, "runs": summary},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
