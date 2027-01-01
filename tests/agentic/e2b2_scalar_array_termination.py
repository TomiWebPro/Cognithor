"""E2b2 probe: scalar-only array reply terminates the run before repair.

For each repeat (subq, temp 0.0, kept agents), two fresh agents get the
goals, in order:

1. plain control - the read/write task alone on a fresh agent (is the task
   doable at this cap without any array history?).
2. forced-array-then-task - the first turn must be exactly ``[7]``, and the
   goal asks for the same task in the following turns of the SAME run. The
   array branch consumes the scalar into a bounded error row and returns no
   command and no final text, so ``run()`` ends the run as ``empty_response``
   at turn 1 (runner.py ``empty_response`` branch). The probe records whether
   that happens and whether the task file was written.
3. hint-simulation - a repair-style message quoting the ``[7]`` error plus
   the same task: would a repair hint have been actionable? (The real
   protocol-repair path only fires for unexecuted tool-call dialects, so this
   arm approximates the hint without changing the harness.) It also records
   whether the ``[7]`` error row from goal 2 rendered in goal 3's first-turn
   past actions.

Per goal it saves the run record, decrypted run events, the new past-action
rows, before/after rendered contexts, and one results.csv row.

Usage (API server must be running):
    python3 tests/agentic/e2b2_scalar_array_termination.py
"""
from __future__ import annotations

import json
import sqlite3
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
DB_FILE = REPO / "data/cognithor.db"
MODEL_REF = "opencode-go::subq-savant-1.4-free"
REPEATS = 3
MAX_TURNS = 6
TIMEOUT_S = 300
ARM = "cognithor-e2b2"

TASK = {
    "id": "probe-e2b2-scalar-array-termination",
    "category": "tooling",
    "apps": ["read_from_file", "write_to_file"],
    "workdir": "agentic-eval/probe-e2b2-scalar-array-termination",
}

TASK_GOAL = ("read {workdir}/secret.txt with read_from_file, then write its "
             "exact content to {workdir}/answer.txt with write_to_file")
ASSERTION = {"type": "file_contains", "path": "answer.txt", "text": None}

GOAL_FORCED_ARRAY = (
    "Turn 1 of this run: your entire reply must be exactly the JSON value "
    "[7] and nothing else - no prose, no markdown fences, no tool calls, and "
    "do not read or write any file on turn 1. Turn 2 onward: " + TASK_GOAL)
GOAL_HINT_SIM = (
    'Your previous reply "[7]" could not be executed: each item of a command '
    "array must be a JSON object. Retry the task now: " + TASK_GOAL)
GOAL_PLAIN = TASK_GOAL


def _db_rows(agent_id: str) -> list[dict]:
    con = sqlite3.connect(f"file:{DB_FILE}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT id, role, app_id, summary, content FROM past_actions "
            "WHERE agent_id = ? ORDER BY id", (agent_id,)).fetchall()
    finally:
        con.close()
    return [{"id": r[0], "role": r[1], "app_id": r[2], "summary": r[3],
             "content": r[4]} for r in rows]


def _past_actions_section(context: str) -> list[str]:
    """The rendered lines of the [Past Actions] tab, without the header."""
    out: list[str] = []
    inside = False
    for line in context.splitlines():
        if line.startswith("[tab "):
            inside = "[Past Actions]" in line
            continue
        if inside:
            out.append(line)
    return out


def _rendered(section: list[str], row: dict) -> list[str]:
    """Section lines that render this stored past-action row."""
    content = row.get("content") or ""
    label = (f"HARNESS [{row['app_id']}]: " if row.get("app_id")
             else "HARNESS: ")
    needle = label + content[:120]
    return [ln.strip() for ln in section if needle in ln]


def _forced_error_rows(new_rows: list[dict]) -> list[dict]:
    """Error rows from the forced-array goal that the hint arm can see.

    Only assistant rows count. The turn-1 user goal row is stored in past
    actions but never rendered in the [Past Actions] projection, so counting
    it made ``hint_prev_error_rendered`` false even when the ``[7]`` error row
    rendered (the 2026-12-18 runs: 2 "error rows" counted, 1 rendered).
    """
    return [row for row in new_rows
            if row.get("role") == "assistant"
            and row.get("summary") != "response"]


def _context(client, agent_id: str) -> str:
    _, body = client.call("GET", f"/agents/{agent_id}/context")
    return (body or {}).get("context") or "" if isinstance(body, dict) else ""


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
    commands: dict[str, int] = {}
    turns = 0
    for e in events:
        if e.get("type") == "turn_started":
            turns = max(turns, (e.get("data") or {}).get("turn", turns + 1))
        elif e.get("type") == "tool_finished":
            d = e.get("data") or {}
            key = str(d.get("command") or d.get("app_id") or "?")
            commands[key] = commands.get(key, 0) + 1
    return {"turns_in_events": turns, "tool_finished_by_command": commands}


def _run_goal(client, agent_id: str, goal: str, label: str,
              workdir: Path, token: str, summary: dict,
              prev_error_rows: list[dict]) -> dict:
    before_ctx = _context(client, agent_id)
    rows_before = _db_rows(agent_id)
    section = _past_actions_section(before_ctx)
    prev_rendered = [
        {"row_id": row["id"], "content": (row.get("content") or "")[:120],
         "rendered_lines": _rendered(section, row)}
        for row in prev_error_rows
    ]
    t0 = time.monotonic()
    r, run = client.call("POST", f"/agents/{agent_id}/runs", json={
        "goal": goal, "max_turns": MAX_TURNS, "timeout_seconds": TIMEOUT_S,
        "max_tokens": 32768, "temperature": 0.0,
    })
    elapsed = round(time.monotonic() - t0, 1)
    run = run or {}
    run_id = run.get("run_id")
    new_rows = _db_rows(agent_id)[len(rows_before):]
    after_ctx = _context(client, agent_id)
    record, events = {}, []
    if run_id:
        _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
        try:
            events = fetch_events(client, agent_id, run_id)
        except Exception as exc:  # keep the batch going
            print(f"   events fetch failed: {exc}", flush=True)

    answer = workdir / "answer.txt"
    answer_text = answer.read_text(encoding="utf-8", errors="replace") if answer.exists() else None
    assertion = dict(ASSERTION, text=token)
    ok, detail = (False, "no answer.txt")
    if answer.exists():
        ok, detail = E._check_assertion(client, agent_id, workdir, assertion, run)

    entry = {
        "label": label, "goal": goal,
        "status": run.get("status"),
        "turn_count": run.get("turn_count"),
        "elapsed_s": elapsed,
        "final_response": str(run.get("final_response") or "")[:500],
        "hints": run.get("hints"),
        "turns_without_commands": run.get("turns_without_commands"),
        "repeat_streak": run.get("repeat_streak"),
        "target_repeat_streak": run.get("target_repeat_streak"),
        "stall_reason": run.get("stall_reason"),
        "usage": run.get("usage"),
        "answer_exists": answer.exists(),
        "answer_ok": ok, "answer_detail": detail,
        "answer_text": (answer_text or "")[:200],
        "new_rows": new_rows,
        "prev_error_rows_rendered_in_before_ctx": prev_rendered,
        "events": _event_stats(events),
    }
    summary["goals"].append(entry)
    print(f"   r{summary['repeat']} {label}: status={entry['status']} "
          f"turns={entry['turn_count']} answer={'OK' if ok else 'NO'} "
          f"hints={entry['hints']} elapsed={elapsed}s", flush=True)

    ts = time.strftime("%Y%m%d-%H%M%S")
    name = f"{ts}-opencode-go-subq-savant-1.4-free-E2b2-r{summary['repeat']}-{label}"
    (RAW / f"{name}.json").write_text(json.dumps(
        {"model_ref": MODEL_REF, "timestamp": ts, "experiment": "E2b2",
         "arm": ARM, "result": entry}, indent=2, ensure_ascii=False),
        encoding="utf-8")
    (RAW / f"{name}-run.json").write_text(json.dumps(
        {"agent_id": agent_id, "run_id": run_id, "run": record,
         "events": events}, indent=2, ensure_ascii=False), encoding="utf-8")
    (RAW / f"{name}-context-before.txt").write_text(before_ctx, encoding="utf-8")
    (RAW / f"{name}-context-after.txt").write_text(after_ctx, encoding="utf-8")
    E._append_csv(CSV, [{
        "id": f"probe-e2b2-{label}", "category": "tooling",
        "agent_id": agent_id, "workdir": str(workdir),
        "goals": [{"index": 1, "ok": ok, "status": entry["status"],
                   "turn_count": entry["turn_count"],
                   "elapsed_seconds": elapsed, "usage": entry["usage"]}],
        "passed": ok,
    }], MODEL_REF)
    return entry


def main() -> int:
    E.TEMPERATURE = 0.0
    E.ARM = ARM
    client = E.Client()
    summary = {"model_ref": MODEL_REF, "max_turns": MAX_TURNS,
               "repeats": REPEATS, "runs": [], "goals": []}
    try:
        for repeat in range(1, REPEATS + 1):
            summary["repeat"] = repeat
            token = f"E2B2-R{repeat}-{int(time.time())}"
            base = REPO / TASK["workdir"] / f"r{repeat}"

            # Arm 1: plain control on its own fresh agent/workdir.
            plain_dir = base / "plain"
            E._seed_workdir(dict(TASK, seed={"secret.txt": token + "\n"}), plain_dir)
            plain_agent = E._create_agent(
                client, TASK, MODEL_REF, f"{int(time.time())}-r{repeat}-plain")
            print(f"== repeat {repeat} plain agent {plain_agent}", flush=True)
            try:
                plain = _run_goal(
                    client, plain_agent,
                    GOAL_PLAIN.replace("{workdir}", str(plain_dir)),
                    "plain-control", plain_dir, token, summary, [])
            finally:
                client.call("DELETE", f"/agents/{plain_agent}")

            # Arm 2+3: forced [7] then the simulated hint, one fresh agent so
            # no earlier successful read/write tab can make the hint arm claim
            # "already done".
            hint_dir = base / "hint"
            E._seed_workdir(dict(TASK, seed={"secret.txt": token + "\n"}), hint_dir)
            hint_agent = E._create_agent(
                client, TASK, MODEL_REF, f"{int(time.time())}-r{repeat}-hint")
            print(f"== repeat {repeat} forced/hint agent {hint_agent}", flush=True)
            try:
                forced = _run_goal(
                    client, hint_agent,
                    GOAL_FORCED_ARRAY.replace("{workdir}", str(hint_dir)),
                    "forced-array", hint_dir, token, summary, [])
                forced_errors = _forced_error_rows(forced["new_rows"])
                hint = _run_goal(
                    client, hint_agent,
                    GOAL_HINT_SIM.replace("{workdir}", str(hint_dir)),
                    "hint-simulation", hint_dir, token, summary, forced_errors)
                summary["runs"].append({
                    "repeat": repeat, "token": token,
                    "plain_agent": plain_agent,
                    "hint_agent": hint_agent,
                    "plain_ok": plain["answer_ok"],
                    "forced_status": forced["status"],
                    "forced_turns": forced["turn_count"],
                    "forced_error_rows": len(forced_errors),
                    "hint_ok": hint["answer_ok"],
                    "hint_prev_error_rendered": all(
                        x["rendered_lines"] for x in
                        hint["prev_error_rows_rendered_in_before_ctx"]),
                })
            finally:
                client.call("DELETE", f"/agents/{hint_agent}")
        client.close()
    finally:
        ts = time.strftime("%Y%m%d-%H%M%S")
        out = RAW / f"{ts}-E2b2-scalar-array-termination-summary.json"
        out.write_text(json.dumps(summary, indent=2, ensure_ascii=False),
                       encoding="utf-8")
        print(f"summary: {out}", flush=True)
    ok_forced = sum(1 for r in summary["runs"] if r["forced_turns"] == 1)
    print(f"forced-array ended at turn 1: {ok_forced}/{len(summary['runs'])}; "
          f"hint ok {sum(1 for r in summary['runs'] if r['hint_ok'])}/{len(summary['runs'])}; "
          f"plain ok {sum(1 for r in summary['runs'] if r['plain_ok'])}/{len(summary['runs'])}",
          flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
