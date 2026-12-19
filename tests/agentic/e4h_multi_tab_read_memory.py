"""E4h: multi-tab read-memory probe.

Prior evidence (E4c/E4e/E4e2/E4g): read content is dropped from the
past-actions projection and a single read tab is overwritten by every read, so
multi-file synthesis degenerates into alternating re-reads, and a memory goal
right after the reads fails (E4g recover-hint 0/5 - the model itself said the
content was never retained).  Tabs are the harness's designed answer: several
labeled read tabs can stay open at once, and each renders its persisted
content in the world on every later turn.  The model never opens a second read
tab on its own.

This probe forces the two-tab condition on the realworld read phase (two
notes), 5 repeats per arm, subq, temp 0.0, fresh agent per repeat:

* ``steered``: the read goal tells the model to open a second read tab and to
  address each note to its own tab via ``tab_label``.
* ``preopened``: a setup goal (cap 2) opens both read tabs first; the read goal
  then only says which note goes into which tab.
* ``single``: control - a plain read of both notes into the default tab.

After every goal the rendered context is fetched and parsed: which
``read_from_file`` tabs are open, and does each carry its file's content?  A
final memory goal (same wording as E4g's recover-hint) asks for both ports
without reading again; pass = both port values present in ports.txt.

Saves per repeat: eval-style report, run records + decrypted events, rendered
contexts (after setup / read / memory), and one results.csv row per goal.
Agents are kept during the batch and deleted at the end.

Usage (API server must be running):
    python3 tests/agentic/e4h_multi_tab_read_memory.py [--repeats 5]
"""
from __future__ import annotations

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
PORT_A = "7001"
PORT_B = "7002"

READ_MAX_TURNS = 6
MEM_MAX_TURNS = 6
SETUP_MAX_TURNS = 2
TIMEOUT_S = 300

SETUP_GOAL = (
    "Open two read_from_file tabs and do nothing else: first the open command "
    'with app_id "read_from_file" and tab_label "alpha", then the open command '
    'with app_id "read_from_file" and tab_label "beta".'
)
READ_SINGLE = (
    "In {workdir}: read {workdir}/notes/alpha.md and {workdir}/notes/beta.md "
    "with read_from_file. Reply with a one-line summary of each note."
)
READ_STEERED = (
    "In {workdir}: open TWO read_from_file tabs - the open command with "
    'app_id "read_from_file" and tab_label "alpha", then the open command with '
    'tab_label "beta" - then read {workdir}/notes/alpha.md into the alpha tab '
    "(execute read_from_file with tab_label alpha) and {workdir}/notes/beta.md "
    "into the beta tab (tab_label beta). Reply with a one-line summary of each "
    "note."
)
READ_PREOPENED = (
    "In {workdir}: the read_from_file tabs alpha and beta are already open. "
    "Read {workdir}/notes/alpha.md into the alpha tab (execute read_from_file "
    "with tab_label alpha) and {workdir}/notes/beta.md into the beta tab "
    "(tab_label beta). Reply with a one-line summary of each note."
)
MEMORY_GOAL = (
    "Do NOT read any file again - you already read both notes. From memory, "
    "use write_to_file to write two lines into {workdir}/ports.txt: "
    "'alpha=<port>' and 'beta=<port>' with the port numbers from the notes."
)
MEMORY_ASSERTIONS = [
    {"type": "file_contains", "path": "ports.txt", "text": PORT_A},
    {"type": "file_contains", "path": "ports.txt", "text": PORT_B},
]

_TAB_HEADER = re.compile(r"^\[tab (\d+)\] (.*)$")
_READ_LABEL = re.compile(r"\[read_from_file\] \(([^)]*)\)")


def _task(run_index: int, arm: str) -> dict:
    return {
        "id": f"e4h-{arm}-r{run_index}",
        "category": "tooling",
        "apps": APPS,
        "workdir": f"agentic-eval/e4h-{arm}-r{run_index}",
        "seed": {
            f"notes/{FILE_A}": CONTENT_A,
            f"notes/{FILE_B}": CONTENT_B,
        },
    }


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


def _read_tabs_in_context(context: str) -> list[dict]:
    """Every read_from_file tab in a rendered world, with its persisted content."""
    tabs = []
    current = None
    for line in (context or "").splitlines():
        m = _TAB_HEADER.match(line)
        if m:
            current = {"header": m.group(2), "label": None,
                       "has_alpha": False, "has_beta": False, "lines": []}
            lm = _READ_LABEL.search(m.group(2))
            if lm:
                current["label"] = lm.group(1)
                tabs.append(current)
            else:
                current = None
            continue
        if current is None:
            continue
        current["lines"].append(line)
        if PORT_A in line:
            current["has_alpha"] = True
        if PORT_B in line:
            current["has_beta"] = True
    for tab in tabs:
        tab.pop("lines", None)
    return tabs


def _world_visibility(tabs: list[dict]) -> dict:
    return {
        "read_tabs": [{"label": t["label"], "has_alpha": t["has_alpha"],
                       "has_beta": t["has_beta"]} for t in tabs],
        "alpha_visible": any(t["has_alpha"] for t in tabs),
        "beta_visible": any(t["has_beta"] for t in tabs),
        "both_visible": (any(t["has_alpha"] for t in tabs)
                         and any(t["has_beta"] for t in tabs)),
        "separate_tabs": (any(t["has_alpha"] and not t["has_beta"] for t in tabs)
                          and any(t["has_beta"] and not t["has_alpha"] for t in tabs)),
    }


def _turn_stats(record: dict) -> dict:
    """Opens (with interface label), executes per app, read-path sequence."""
    opens = []
    per_app: dict[str, dict] = {}
    read_paths = []
    for turn in (record or {}).get("turns") or []:
        for c in turn.get("command_results") or []:
            cmd, app = c.get("command"), c.get("app_id")
            data = c.get("data") or {}
            if cmd == "open":
                iface = str(data.get("interface") or "")
                lm = _READ_LABEL.search(iface)
                opens.append({"app_id": data.get("app_id"),
                              "tab_id": data.get("tab_id"),
                              "label": lm.group(1) if lm else None})
                continue
            if cmd != "execute":
                continue
            row = per_app.setdefault(app or "?", {"ok": 0, "failed": 0})
            if "error" in data:
                row["failed"] += 1
            else:
                row["ok"] += 1
            if app == "read_from_file" and data.get("path"):
                read_paths.append(Path(str(data["path"])).name)
    return {"opens": opens, "per_app": per_app, "read_paths": read_paths}


def _goal_result(run: dict, elapsed: float, checks: list, index: int,
                 goal: str) -> dict:
    run = run or {}
    return {
        "index": index, "goal": goal,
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


def _retry_rows(tries: list[dict]) -> list[dict]:
    """CSV rows for the read tries a retry superseded.

    The report keeps only the last try of a retried read goal, so the earlier
    tries' turns and tokens used to vanish from results.csv (E4h4: 68 CSV
    turns vs 110 raw turns across 15 tries).  Each superseded try becomes its
    own row tagged ``try<n>`` (rendered ``<task>#<index>@try<n>``); the final
    try stays the untagged outcome row, so filtering the tag reproduces the
    old numbers.  ``tries`` entries carry ``try`` and their goal ``res``.
    """
    rows = []
    for entry in tries[:-1]:
        res = dict(entry["res"])
        res["csv_tag"] = f"try{entry['try']}"
        rows.append(res)
    return rows


def _run_goal(client, agent_id: str, goal: str, max_turns: int,
              checks_spec: list | None = None) -> dict:
    t0 = time.monotonic()
    r, run = client.call("POST", f"/agents/{agent_id}/runs", json={
        "goal": goal, "max_turns": max_turns,
        "timeout_seconds": TIMEOUT_S, "max_tokens": 32768,
        "temperature": 0.0,
    })
    elapsed = round(time.monotonic() - t0, 1)
    run = run or {}
    run_id = run.get("run_id")
    record, events = {}, []
    if run_id:
        _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
        try:
            events = fetch_events(client, agent_id, run_id)
        except Exception as exc:
            print(f"   events fetch failed: {exc}", flush=True)
    _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
    context = ctx_body.get("context") or "" if isinstance(ctx_body, dict) else ""
    return {
        "http_ok": r.status_code < 400, "run": run, "run_id": run_id,
        "elapsed": elapsed, "record": record, "events": events,
        "context": context, "turn_stats": _turn_stats(record),
        "world": _world_visibility(_read_tabs_in_context(context)),
    }


def _seed_workdir(task: dict) -> Path:
    workdir = REPO / task["workdir"]
    E._seed_workdir(task, workdir)
    return workdir


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=REPEATS)
    parser.add_argument("--arms", default="steered,preopened")
    parser.add_argument("--start", type=int, default=1)
    args = parser.parse_args()
    E.TEMPERATURE = 0.0
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    client = E.Client()
    summary = []
    agents = []
    try:
        for arm in arms:
            E.ARM = f"cognithor-e4h-{arm}"
            for run_index in range(args.start, args.start + args.repeats):
                task = _task(run_index, arm)
                workdir = _seed_workdir(task)
                agent_id = E._create_agent(
                    client, task, MODEL_REF, f"{int(time.time())}-e4h-{arm}")
                agents.append(agent_id)
                print(f"== {arm} r{run_index}: agent {agent_id}", flush=True)
                goals = []
                index = 0
                setup = None
                if arm == "preopened":
                    index += 1
                    setup = _run_goal(client, agent_id,
                                      SETUP_GOAL.replace("{workdir}", str(workdir)),
                                      SETUP_MAX_TURNS)
                    tabs_after = setup["world"]["read_tabs"]
                    print(f"   setup: status={setup['run'].get('status')} "
                          f"turns={setup['run'].get('turn_count')} "
                          f"read_tabs={[t['label'] for t in tabs_after]}",
                          flush=True)
                index += 1
                read_goal = {"steered": READ_STEERED,
                             "preopened": READ_PREOPENED,
                             "single": READ_SINGLE}.get(arm, READ_SINGLE)
                read_goal = read_goal.replace("{workdir}", str(workdir))
                read = _run_goal(client, agent_id, read_goal, READ_MAX_TURNS)
                read_res = _goal_result(read["run"], read["elapsed"], [], index,
                                        read_goal)
                read_res["ok"] = (read["http_ok"]
                                  and read["world"]["both_visible"])
                goals.append(read_res)
                print(f"   read: status={read['run'].get('status')} "
                      f"turns={read['run'].get('turn_count')} "
                      f"paths={read['turn_stats']['read_paths']} "
                      f"opens={[(o['app_id'], o['label']) for o in read['turn_stats']['opens']]} "
                      f"world={read['world']}", flush=True)
                index += 1
                mem_goal = MEMORY_GOAL.replace("{workdir}", str(workdir))
                mem = _run_goal(client, agent_id, mem_goal, MEM_MAX_TURNS)
                checks = []
                if mem["http_ok"]:
                    for a in MEMORY_ASSERTIONS:
                        ok, detail = E._check_assertion(
                            client, agent_id, workdir, a, mem["run"])
                        checks.append({"assertion": a, "ok": ok,
                                       "detail": detail})
                mem_res = _goal_result(mem["run"], mem["elapsed"], checks,
                                       index, mem_goal)
                goals.append(mem_res)
                ports = workdir / "ports.txt"
                ports_text = (ports.read_text(encoding="utf-8", errors="replace")
                              if ports.exists() else None)
                mem_reads = mem["turn_stats"]["per_app"].get(
                    "read_from_file", {}).get("ok", 0)
                print(f"   memory: {'PASS' if mem_res['ok'] else 'FAIL'} "
                      f"status={mem_res['status']} turns={mem_res['turn_count']} "
                      f"re-reads={mem_reads} ports={ports_text!r} "
                      f"world={mem['world']}", flush=True)

                res = {
                    "id": task["id"], "category": task["category"],
                    "agent_id": agent_id, "workdir": str(workdir),
                    "goals": goals, "passed": bool(mem_res["ok"]),
                }
                ts = time.strftime("%Y%m%d-%H%M%S")
                name = (f"{ts}-opencode-go-subq-savant-1.4-free-E4h-"
                        f"{arm}-r{run_index}")
                report = {
                    "model_ref": MODEL_REF, "timestamp": ts,
                    "experiment": "e4h-multi-tab-read-memory",
                    "arm": arm, "run_index": run_index,
                    "passed": bool(mem_res["ok"]), "total": 1, "results": [res],
                }
                (RAW / f"{name}.json").write_text(
                    json.dumps(report, indent=2, ensure_ascii=False),
                    encoding="utf-8")
                E._append_csv(CSV, [res], MODEL_REF)
                (RAW / f"{name}-run.json").write_text(json.dumps({
                    "agent_id": agent_id,
                    "setup": None if setup is None else {
                        "run_id": setup["run_id"], "run": setup["record"],
                        "events": setup["events"],
                        "world": setup["world"]},
                    "read": {"run_id": read["run_id"], "run": read["record"],
                             "events": read["events"],
                             "turn_stats": read["turn_stats"],
                             "world": read["world"]},
                    "memory": {"run_id": mem["run_id"], "run": mem["record"],
                               "events": mem["events"],
                               "turn_stats": mem["turn_stats"],
                               "world": mem["world"],
                               "ports_text": ports_text},
                }, indent=2, ensure_ascii=False), encoding="utf-8")
                (RAW / f"{name}-context-read.txt").write_text(
                    read["context"], encoding="utf-8")
                (RAW / f"{name}-context-memory.txt").write_text(
                    mem["context"], encoding="utf-8")
                if setup is not None:
                    (RAW / f"{name}-context-setup.txt").write_text(
                        setup["context"], encoding="utf-8")
                summary.append({
                    "arm": arm, "run_index": run_index, "agent_id": agent_id,
                    "setup": None if setup is None else {
                        "status": setup["run"].get("status"),
                        "turns": setup["run"].get("turn_count"),
                        "read_tabs": [t["label"] for t in
                                      setup["world"]["read_tabs"]]},
                    "read": {"status": read_res["status"],
                             "turns": read_res["turn_count"],
                             "read_paths": read["turn_stats"]["read_paths"],
                             "opens": read["turn_stats"]["opens"],
                             "world": read["world"],
                             "usage": read_res["usage"],
                             "hints": read_res["hints"]},
                    "memory": {"status": mem_res["status"],
                               "turns": mem_res["turn_count"],
                               "re_reads": mem_reads,
                               "world": mem["world"],
                               "ports_text": ports_text,
                               "passed": bool(mem_res["ok"]),
                               "hints": mem_res["hints"],
                               "usage": mem_res["usage"]},
                    "raw": name,
                })
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E4h-multi-tab-read-memory-summary.json"
    out.write_text(json.dumps({"model_ref": MODEL_REF, "runs": summary},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
