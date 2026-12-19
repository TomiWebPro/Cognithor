"""E4h2: memory source - tabs vs past actions.

E4h showed a memory goal right after two labeled reads passes more often than
after a single overwritten tab.  Question: what carries the pass - the open read
tabs (persisted content rendered in the world every turn) or the read goal's
one-line summary stored in past actions?

Design (subq, temp 0.0, fresh agent per attempt, kept agents during the batch):

1. Read phase, one file per goal so each tab is a distinct target:
   read notes/alpha.md into tab alpha, then notes/beta.md into tab beta.
   The reply is forced to name the port, so the summary row in past actions
   carries it.  An attempt is valid only if both tabs end up holding their
   file's content and the past-actions rows carry both ports.
2. Arm:
   * ``baseline``: memory goal directly (tabs open, past actions intact).
   * ``trim3``:   PUT max_past_actions=3, then a 1-turn filler action; the
     rendered snapshot must show window 3 with the read summaries evicted
     (trim deletes rows, so this is verified before the memory goal).
   * ``closed``:  close both read tabs; the snapshot must show none left.
   * ``destroyed`` (E4h3 negative control): close both read tabs AND trim the
     window to 3 rows (one filler), so BOTH memory sources are gone; the
     snapshot must show no read tab left and no port in past actions.  If the
     memory goal still passes with no re-reads, the ports come from somewhere
     untracked; the expected fail confirms "a pass needs a source".
3. Memory goal (E4h's wording, no reading allowed): write alpha=<port> and
   beta=<port> into ports.txt.  Pass = both values present.  Re-reads during
   the memory goal are counted (a pass with re-reads is not pure memory).

Interpretation: (b) drops + (c) holds => past-action memory; (b) holds +
(c) drops => tab memory; both hold => either source suffices; both drop =>
neither alone is enough.

Usage (API server must be running):
    python3 tests/agentic/e4h2_memory_source.py [--target 5] [--arms ...]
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
import e4h_multi_tab_read_memory as H  # noqa: E402

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
MODEL_REF = "opencode-go::subq-savant-1.4-free"
APPS = H.APPS
TARGET = 5
MAX_ATTEMPTS = 8
ARMS = ["baseline", "trim3", "closed"]

READ_MAX_TURNS = 3
MEM_MAX_TURNS = H.MEM_MAX_TURNS
TIMEOUT_S = H.TIMEOUT_S
FILLER_MAX_TURNS = 1
CLOSE_MAX_TURNS = 2

READ_A_GOAL = (
    "In {workdir}: open a read_from_file tab with tab_label \"alpha\" (the "
    "open command with app_id \"read_from_file\" and tab_label \"alpha\"), then "
    "read {workdir}/notes/alpha.md into it (execute read_from_file with "
    "tab_label alpha). Reply with exactly one line: alpha port <port>, owner "
    "<owner>."
)
READ_B_GOAL = (
    "In {workdir}: open a read_from_file tab with tab_label \"beta\" (the "
    "open command with app_id \"read_from_file\" and tab_label \"beta\"), then "
    "read {workdir}/notes/beta.md into it (execute read_from_file with "
    "tab_label beta). Reply with exactly one line: beta port <port>, owner "
    "<owner>."
)
FILLER_GOAL = (
    "Call list_directory on {workdir} once and reply done. Do nothing else."
)
CLOSE_GOAL = (
    "Close the read_from_file tabs now: emit exactly these close commands and "
    "do nothing else: {cmds}"
)

_TAB_HEADER = re.compile(r"^\[tab (\d+)\] (.*)$")
_READ_LABEL = re.compile(r"\[read_from_file\] \(([^)]*)\)")
_CLOSE_AFFORDANCE = re.compile(r'\{close_tab:"([^"]+)"\}')
_ACTION_LINE = re.compile(r"^  \[\d{4}-\d{2}-\d{2} ")
_WINDOW = re.compile(r"Window: last (\d+) actions")


def _task(arm: str, attempt: int) -> dict:
    return {
        "id": f"e4h2-{arm}-a{attempt}",
        "category": "tooling",
        "apps": APPS,
        "workdir": f"agentic-eval/e4h2-{arm}-a{attempt}",
        "seed": {
            f"notes/{H.FILE_A}": H.CONTENT_A,
            f"notes/{H.FILE_B}": H.CONTENT_B,
        },
    }


def _get_context(client, agent_id: str) -> str:
    _, body = client.call("GET", f"/agents/{agent_id}/context")
    return (body.get("context") or "") if isinstance(body, dict) else ""


def _read_tab_ids(context: str) -> list[str]:
    ids = []
    for line in (context or "").splitlines():
        m = _TAB_HEADER.match(line)
        if m and _READ_LABEL.search(m.group(2)):
            c = _CLOSE_AFFORDANCE.search(m.group(2))
            if c:
                ids.append(c.group(1))
    return ids


def _past_actions_view(context: str) -> dict:
    """Window size, rendered row count and whether each port rides a row."""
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
    return {
        "window": window,
        "rows": len(actions),
        "has_port_a": any(H.PORT_A in a for a in actions),
        "has_port_b": any(H.PORT_B in a for a in actions),
        "last_rows": [a[:140] for a in actions[-3:]],
    }


def _view(context: str) -> dict:
    return {
        "past_actions": _past_actions_view(context),
        "world": H._world_visibility(H._read_tabs_in_context(context)),
    }


def _inference_tokens(events: list) -> list:
    out = []
    for e in events or []:
        if e.get("type") == "inference_finished":
            d = e.get("data") or {}
            out.append({"in": d.get("input_tokens"), "out": d.get("output_tokens")})
    return out


def _read_goal(client, agent_id, goal, index, workdir):
    goal = goal.replace("{workdir}", str(workdir))
    run = H._run_goal(client, agent_id, goal, READ_MAX_TURNS)
    res = H._goal_result(run["run"], run["elapsed"], [], index, goal)
    res["ok"] = bool(run["http_ok"])
    return run, res


def _ensure_read(client, agent_id, goal, index, workdir, want):
    """Run a read goal; retry once when the wanted port is not visible yet."""
    attempts = []
    for try_i in range(1, 3):
        run, res = _read_goal(client, agent_id, goal, index, workdir)
        ctx = _get_context(client, agent_id)
        view = _view(ctx)
        attempts.append({"try": try_i, "status": run["run"].get("status"),
                         "turns": run["run"].get("turn_count"),
                         "alpha_visible": view["world"]["alpha_visible"],
                         "beta_visible": view["world"]["beta_visible"],
                         "res": res})
        if view["world"]["both_visible"] or view["world"][want]:
            break
    return run, res, ctx, view, attempts


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=int, default=TARGET)
    parser.add_argument("--max-attempts", type=int, default=MAX_ATTEMPTS)
    parser.add_argument("--arms", default=",".join(ARMS))
    args = parser.parse_args()
    E.TEMPERATURE = 0.0
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    client = E.Client()
    summary = []
    agents = []
    try:
        for arm in arms:
            E.ARM = f"cognithor-e4h2-{arm}"
            valid = 0
            attempt = 0
            while valid < args.target and attempt < args.max_attempts:
                attempt += 1
                task = _task(arm, attempt)
                workdir = H._seed_workdir(task)
                agent_id = E._create_agent(
                    client, task, MODEL_REF,
                    f"{int(time.time())}-e4h2-{arm}-a{attempt}")
                agents.append(agent_id)
                print(f"== {arm} a{attempt}: agent {agent_id}", flush=True)
                goals = []

                read_a, ra_res, _, _, ra_tries = _ensure_read(
                    client, agent_id, READ_A_GOAL, 1, workdir, "alpha_visible")
                goals.append(ra_res)
                read_b, rb_res, _, _, rb_tries = _ensure_read(
                    client, agent_id, READ_B_GOAL, 2, workdir, "beta_visible")
                goals.append(rb_res)
                read_ctx = _get_context(client, agent_id)
                read_view = _view(read_ctx)
                print(f"   read: a={read_a['run'].get('status')}"
                      f"/{read_a['run'].get('turn_count')}t "
                      f"b={read_b['run'].get('status')}"
                      f"/{read_b['run'].get('turn_count')}t "
                      f"both={int(read_view['world']['both_visible'])} "
                      f"pa_ports=({int(read_view['past_actions']['has_port_a'])}"
                      f"{int(read_view['past_actions']['has_port_b'])})",
                      flush=True)
                common_ok = bool(read_view["world"]["both_visible"]
                                 and read_view["past_actions"]["has_port_a"]
                                 and read_view["past_actions"]["has_port_b"])

                close_info = filler_info = None
                arm_ok = common_ok
                if arm in ("closed", "destroyed") and common_ok:
                    for try_i in range(1, 3):
                        ids = _read_tab_ids(_get_context(client, agent_id))
                        if not ids:
                            break
                        cmds = " ".join(
                            '{"command":"close","tab_id":"%s"}' % i for i in ids)
                        close = H._run_goal(
                            client, agent_id,
                            CLOSE_GOAL.replace("{cmds}", cmds), CLOSE_MAX_TURNS)
                        close_info = {
                            "try": try_i, "attempted_ids": ids,
                            "status": close["run"].get("status"),
                            "turns": close["run"].get("turn_count"),
                        }
                    close_ctx = _get_context(client, agent_id)
                    close_view = _view(close_ctx)
                    close_info["remaining_read_tabs"] = _read_tab_ids(close_ctx)
                    close_info["end_view"] = close_view
                    arm_ok = arm_ok and not close_info["remaining_read_tabs"]
                    print(f"   close: tries={close_info.get('try')} "
                          f"remaining={close_info['remaining_read_tabs']}",
                          flush=True)
                if arm in ("trim3", "destroyed") and common_ok:
                    r, _ = client.call("PUT", f"/agents/{agent_id}",
                                       json={"max_past_actions": 3})
                    filler = H._run_goal(
                        client, agent_id,
                        FILLER_GOAL.replace("{workdir}", str(workdir)),
                        FILLER_MAX_TURNS)
                    filler_ctx = _get_context(client, agent_id)
                    filler_view = _view(filler_ctx)
                    filler_info = {
                        "put_status": r.status_code,
                        "status": filler["run"].get("status"),
                        "turns": filler["run"].get("turn_count"),
                        "view": filler_view,
                    }
                    arm_ok = arm_ok and bool(
                        filler_view["past_actions"]["window"] == 3
                        and not filler_view["past_actions"]["has_port_a"]
                        and not filler_view["past_actions"]["has_port_b"])
                    print(f"   trim: put={r.status_code} "
                          f"filler={filler_info['status']}"
                          f"/{filler_info['turns']}t "
                          f"window={filler_view['past_actions']['window']} "
                          f"pa_ports=({int(filler_view['past_actions']['has_port_a'])}"
                          f"{int(filler_view['past_actions']['has_port_b'])})",
                          flush=True)

                mem_goal = H.MEMORY_GOAL.replace("{workdir}", str(workdir))
                mem = H._run_goal(client, agent_id, mem_goal, MEM_MAX_TURNS)
                checks = []
                if mem["http_ok"]:
                    for a in H.MEMORY_ASSERTIONS:
                        ok, detail = E._check_assertion(
                            client, agent_id, workdir, a, mem["run"])
                        checks.append({"assertion": a, "ok": ok,
                                       "detail": detail})
                mem_res = H._goal_result(mem["run"], mem["elapsed"], checks, 3,
                                         mem_goal)
                goals.append(mem_res)
                ports = workdir / "ports.txt"
                ports_text = (ports.read_text(encoding="utf-8",
                                             errors="replace")
                              if ports.exists() else None)
                mem_reads = mem["turn_stats"]["per_app"].get(
                    "read_from_file", {}).get("ok", 0)
                toks = _inference_tokens(mem["events"])
                print(f"   memory: {'PASS' if mem_res['ok'] else 'FAIL'} "
                      f"status={mem_res['status']} turns={mem_res['turn_count']} "
                      f"re-reads={mem_reads} ports={ports_text!r} "
                      f"in_tokens={[t['in'] for t in toks]} "
                      f"valid={int(arm_ok)}", flush=True)

                if arm_ok:
                    valid += 1
                res = {
                    "id": task["id"], "category": task["category"],
                    "agent_id": agent_id, "workdir": str(workdir),
                    "goals": goals, "passed": bool(mem_res["ok"]),
                }
                ts = time.strftime("%Y%m%d-%H%M%S")
                name = (f"{ts}-opencode-go-subq-savant-1.4-free-E4h2-"
                        f"{arm}-a{attempt}")
                report = {
                    "model_ref": MODEL_REF, "timestamp": ts,
                    "experiment": "e4h2-memory-source", "arm": arm,
                    "attempt": attempt, "valid": bool(arm_ok),
                    "passed": bool(mem_res["ok"]), "total": 1,
                    "results": [res],
                }
                (RAW / f"{name}.json").write_text(
                    json.dumps(report, indent=2, ensure_ascii=False),
                    encoding="utf-8")
                retry_rows = H._retry_rows(ra_tries) + H._retry_rows(rb_tries)
                E._append_csv(
                    CSV,
                    ([{"id": task["id"], "goals": retry_rows}]
                     if retry_rows else []) + [res],
                    MODEL_REF)
                (RAW / f"{name}-run.json").write_text(json.dumps({
                    "agent_id": agent_id, "valid": bool(arm_ok),
                    "read": {"context_view": read_view,
                             "a": {"run_id": read_a["run_id"],
                                   "run": read_a["record"],
                                   "events": read_a["events"],
                                   "world": read_a["world"]},
                             "b": {"run_id": read_b["run_id"],
                                   "run": read_b["record"],
                                   "events": read_b["events"],
                                   "world": read_b["world"]}},
                    "close": close_info,
                    "filler": filler_info,
                    "memory": {"run_id": mem["run_id"], "run": mem["record"],
                               "events": mem["events"],
                               "turn_stats": mem["turn_stats"],
                               "inference_tokens": toks,
                               "end_world": mem["world"],
                               "ports_text": ports_text},
                }, indent=2, ensure_ascii=False), encoding="utf-8")
                (RAW / f"{name}-context-read.txt").write_text(
                    read_ctx, encoding="utf-8")
                (RAW / f"{name}-context-memory-end.txt").write_text(
                    mem["context"], encoding="utf-8")
                summary.append({
                    "arm": arm, "attempt": attempt, "valid": bool(arm_ok),
                    "agent_id": agent_id,
                    "read": {"world": read_view["world"],
                             "past_actions": read_view["past_actions"],
                             "a_status": read_a["run"].get("status"),
                             "b_status": read_b["run"].get("status"),
                             "a_tries": ra_tries, "b_tries": rb_tries},
                    "close": None if close_info is None else {
                        "remaining_read_tabs": close_info["remaining_read_tabs"]},
                    "filler": None if filler_info is None else {
                        "status": filler_info["status"],
                        "window": filler_info["view"]["past_actions"]["window"],
                        "pa_ports": [filler_info["view"]["past_actions"]["has_port_a"],
                                     filler_info["view"]["past_actions"]["has_port_b"]]},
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
            print(f"== {arm}: {valid} valid attempts in {attempt}", flush=True)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E4h2-memory-source-summary.json"
    out.write_text(json.dumps({"model_ref": MODEL_REF, "runs": summary},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
