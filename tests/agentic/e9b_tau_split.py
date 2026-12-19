"""E9b: tau chain with goal 1 split per file.

E9 (iteration 54) showed every failed tau task-run gated at goal 1: the one
combined read-and-decide goal loops on alternating re-reads (a single read tab
is overwritten per read, past actions keep path/size only - the parked
read-content projection loss).  E4h2's split read phase - one file per goal,
each in its own labeled tab - was 30/30 where the combined read goal was 3/15.
Question: does the same split recover the tau chain above E9's 3/6?

Design (subq, temp 0.0, kept agents during the batch, deleted at the end):

  * tau-retail-refund and tau-airline-change, 3 repeats each.
  * Goal 1 of the catalog task is replaced by three one-file read goals: each
    opens its own labeled read tab (``policy`` / ``orders`` or ``bookings`` /
    ``today`` or ``now``) and the reply must name one value
    (``reply_contains`` assertion).
  * Then the original decision, apply and follow-up goals run unchanged with
    their catalog assertions.
  * After the read phase the rendered world is saved and parsed: every file
    must sit in its own labeled tab (marker present, no other file's marker).

Two pass rates are recorded per repeat: ``chain_pass`` (the 3 original goals)
for direct comparison with E9's 3/6, and ``all_pass`` (all 6 goals incl. the
split reads).

Usage (API server must be running):
    python3 tests/agentic/e9b_tau_split.py [--repeats 3] [--only tau-retail-refund]

E9c reuses this probe across the ladder:
    python3 tests/agentic/e9b_tau_split.py --label E9c --model beam-contributor \\
        --start-repeat 1 --repeats 1
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import run_agentic_eval as E  # noqa: E402
from tasks import TASKS  # noqa: E402

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
MODEL_REF = "opencode-go::subq-savant-1.4-free"
LABEL = "E9b"

READ_MAX_TURNS = 4
TASK_IDS = ["tau-retail-refund", "tau-airline-change"]

# One split read goal per file: own labeled tab, reply names one value.  The
# marker proves the tab really holds that file (and not a sibling).
SPLIT = {
    "tau-retail-refund": [
        {"file": "policy.md", "tab": "policy", "expect": "30",
         "line": "policy refund-window-days <n>", "marker": "Refund policy"},
        {"file": "orders.csv", "tab": "orders", "expect": "99.00",
         "line": "orders ORD-1004-total <amount>", "marker": "ORD-1004"},
        {"file": "today.txt", "tab": "today", "expect": "2026-12-18",
         "line": "today <date>", "marker": "2026-12-18"},
    ],
    "tau-airline-change": [
        {"file": "policy.md", "tab": "policy", "expect": "50",
         "line": "policy economy-change-fee <usd>", "marker": "Change policy"},
        {"file": "bookings.csv", "tab": "bookings", "expect": "2026-12-20T14:00",
         "line": "bookings GHI789-departure <value>", "marker": "GHI789"},
        {"file": "now.txt", "tab": "now", "expect": "2026-12-18T09:00",
         "line": "now <value>", "marker": "2026-12-18T09:00"},
    ],
}

_TAB_HEADER = re.compile(r"^\[tab (\d+)\] (.*)$")
_READ_LABEL = re.compile(r"\[read_from_file\] \(([^)]*)\)")


def _read_goal(spec: dict) -> dict:
    return {
        "goal": (
            "In {workdir}: open a read_from_file tab with tab_label "
            f"\"{spec['tab']}\" (the open command with app_id "
            f"\"read_from_file\" and tab_label \"{spec['tab']}\"), then read "
            f"{{workdir}}/{spec['file']} into it (execute read_from_file with "
            f"tab_label {spec['tab']}). Reply with exactly one line: "
            f"{spec['line']}."
        ),
        "max_turns": READ_MAX_TURNS,
        "timeout_seconds": 300,
        "assertions": [{"type": "reply_contains", "text": spec["expect"]}],
    }


def _get_context(client, agent_id: str) -> str:
    _, body = client.call("GET", f"/agents/{agent_id}/context")
    return (body.get("context") or "") if isinstance(body, dict) else ""


def _read_tabs(context: str) -> list[dict]:
    """Every read_from_file tab in the rendered world with its body text."""
    tabs, current = [], None
    for line in (context or "").splitlines():
        m = _TAB_HEADER.match(line)
        if m:
            lm = _READ_LABEL.search(m.group(2))
            if lm:
                current = {"label": lm.group(1), "body": []}
                tabs.append(current)
            else:
                current = None
            continue
        if current is not None:
            current["body"].append(line)
    return [{"label": t["label"], "text": "\n".join(t["body"])} for t in tabs]


def _tab_view(context: str, specs: list[dict]) -> dict:
    tabs = _read_tabs(context)
    per_file = []
    for spec in specs:
        holders = [t for t in tabs if t["label"] == spec["tab"]
                   and spec["marker"] in t["text"]]
        # The file's own tab must not also carry another file's content.
        contaminated = [t for t in holders if any(
            o["marker"] in t["text"] for o in specs if o is not spec)]
        per_file.append({
            "file": spec["file"], "tab": spec["tab"],
            "own_tab_holds_file": bool(holders),
            "own_tab_contaminated": bool(contaminated),
        })
    return {
        "tabs": [{"label": t["label"], "chars": len(t["text"]),
                  "markers": [s["file"] for s in specs
                              if s["marker"] in t["text"]]} for t in tabs],
        "per_file": per_file,
        "each_file_in_own_tab": all(
            p["own_tab_holds_file"] and not p["own_tab_contaminated"]
            for p in per_file),
        "all_files_visible": all(p["own_tab_holds_file"] for p in per_file),
    }


def _goal_row(index: int, goal: str, run: dict, elapsed: float,
              checks: list, http_ok: bool) -> dict:
    run = run or {}
    return {
        "index": index,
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
        "ok": http_ok and all(c["ok"] for c in checks),
    }


def run_repeat(client, base: dict, repeat: int) -> dict:
    specs = SPLIT[base["id"]]
    model = MODEL_REF.split("::")[-1]
    rung = model.split("-")[0]
    task_id = f"{LABEL.lower()}-{rung}-{base['id']}-r{repeat}"
    task = {
        "id": task_id,
        "category": "tau",
        "apps": list(base["apps"]),
        "workdir": f"agentic-eval/{task_id}",
        "seed": base["seed"],
        "goals": [_read_goal(s) for s in specs] + list(base["goals"]),
    }
    workdir = REPO / task["workdir"]
    E._seed_workdir(task, workdir)
    agent_id = E._create_agent(client, task, MODEL_REF,
                              f"{int(time.time())}-e9b-r{repeat}")
    print(f"== {task_id}: agent {agent_id}", flush=True)
    goals, read_view, read_ctx = [], None, None
    try:
        for index, goal_spec in enumerate(task["goals"], start=1):
            goal = goal_spec["goal"].replace("{workdir}", str(workdir))
            t0 = time.monotonic()
            payload = E._run_payload(goal_spec, goal)
            payload["temperature"] = 0.0
            r, run = client.call("POST", f"/agents/{agent_id}/runs",
                                 json=payload)
            elapsed = round(time.monotonic() - t0, 1)
            checks, http_ok = [], r.status_code < 400
            if not http_ok:
                run = {"status": f"http-{r.status_code}",
                       "error": str(run)[:500]}
            else:
                for a in goal_spec.get("assertions") or []:
                    ok, detail = E._check_assertion(
                        client, agent_id, workdir, a, run or {})
                    checks.append({"assertion": a, "ok": ok,
                                   "detail": detail})
            row = _goal_row(index, goal, run or {}, elapsed, checks, http_ok)
            goals.append(row)
            reply = (row["final_response"] or "").replace("\n", " ")[:90]
            print(f"   g{index} {'PASS' if row['ok'] else 'FAIL'} "
                  f"status={row['status']} turns={row['turn_count']} "
                  f"reply={reply!r}", flush=True)
            if index == len(specs):
                read_ctx = _get_context(client, agent_id)
                read_view = _tab_view(read_ctx, specs)
                print(f"   read tabs: each_file_own_tab="
                      f"{int(read_view['each_file_in_own_tab'])} "
                      f"visible={[t['label'] for t in read_view['tabs']]}",
                      flush=True)
    finally:
        pass  # kept for the batch; deleted by main()
    end_ctx = _get_context(client, agent_id)
    n_reads = len(specs)
    read_pass = all(g["ok"] for g in goals[:n_reads])
    chain_pass = all(g["ok"] for g in goals[n_reads:])
    all_pass = all(g["ok"] for g in goals)
    turns = sum(g["turn_count"] or 0 for g in goals)
    tin = sum((g["usage"] or {}).get("input_tokens") or 0 for g in goals)
    tout = sum((g["usage"] or {}).get("output_tokens") or 0 for g in goals)
    res = {"id": task_id, "category": "tau", "agent_id": agent_id,
           "workdir": str(workdir), "goals": goals, "passed": all_pass}
    ts = time.strftime("%Y%m%d-%H%M%S")
    name = (f"{ts}-opencode-go-{model}-{LABEL}-"
            f"{base['id']}-r{repeat}")
    report = {
        "model_ref": MODEL_REF, "timestamp": ts, "experiment": f"{LABEL}-tau-split",
        "task": base["id"], "repeat": repeat, "agent_id": agent_id,
        "read_phase": read_view,
        "read_pass": read_pass, "chain_pass": chain_pass,
        "all_pass": all_pass,
        "turns": turns, "input_tokens": tin, "output_tokens": tout,
        "goals": goals,
    }
    (RAW / f"{name}.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    (RAW / f"{name}-context-read.txt").write_text(read_ctx or "",
                                                 encoding="utf-8")
    (RAW / f"{name}-context-end.txt").write_text(end_ctx, encoding="utf-8")
    E.ARM = f"cognithor-{LABEL.lower()}-{base['id']}"
    E._append_csv(CSV, [res], MODEL_REF)
    print(f"== {task_id}: read_pass={int(read_pass)} "
          f"chain_pass={int(chain_pass)} all_pass={int(all_pass)} "
          f"turns={turns} in/out={tin}/{tout}", flush=True)
    return {"task": base["id"], "repeat": repeat, "agent_id": agent_id,
            "read_phase": read_view, "read_pass": read_pass,
            "chain_pass": chain_pass, "all_pass": all_pass,
            "turns": turns, "input_tokens": tin, "output_tokens": tout,
            "raw": name,
            "goal_summary": [{"index": g["index"], "ok": g["ok"],
                              "status": g["status"],
                              "turns": g["turn_count"]} for g in goals]}


def main() -> int:
    global MODEL_REF, LABEL
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=3,
                        help="last repeat number to run")
    parser.add_argument("--start-repeat", type=int, default=1)
    parser.add_argument("--model", default="subq-savant-1.4-free",
                        help="opencode-go model id (default: subq)")
    parser.add_argument("--label", default="E9b",
                        help="experiment label for raw names and CSV arm")
    parser.add_argument("--only", default=",".join(TASK_IDS))
    args = parser.parse_args()
    MODEL_REF = f"opencode-go::{args.model}"
    LABEL = args.label
    E.TEMPERATURE = 0.0
    wanted = [t.strip() for t in args.only.split(",") if t.strip()]
    by_id = {t["id"]: t for t in TASKS}
    client = E.Client()
    agents, summary = [], []
    try:
        for task_id in wanted:
            base = by_id[task_id]
            for repeat in range(args.start_repeat, args.repeats + 1):
                entry = run_repeat(client, base, repeat)
                agents.append(entry["agent_id"])
                summary.append(entry)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-{LABEL}-tau-split-{MODEL_REF.split('::')[-1]}-summary.json"
    out.write_text(json.dumps({"model_ref": MODEL_REF, "runs": summary},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    chain = sum(1 for s in summary if s["chain_pass"])
    allp = sum(1 for s in summary if s["all_pass"])
    reads = sum(1 for s in summary if s["read_pass"])
    n = len(summary)
    print(f"\n{LABEL}: chain {chain}/{n}  all-6-goals {allp}/{n}  "
          f"read-phase {reads}/{n}  summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
