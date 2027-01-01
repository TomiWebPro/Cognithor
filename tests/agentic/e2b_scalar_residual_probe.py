"""E2b probe: scalar-residual projection on a live agent.

One kept agent (subq, temp 0.0) is asked, goal by goal, to reply with exactly
one non-command payload: the scalars ``5``, ``"hello"``, ``true``, ``null``,
then the arrays ``[7]`` and ``[{"command": "list_directory", ...}, 7]``, and
finally a real read/write task. After every goal the probe captures the run
record, the run events, the persisted past_actions rows (read-only DB query)
and the rendered context, then checks whether each payload survives into the
past-actions section of the context the NEXT goal's first turn receives.

The deterministic E2 corpus found that the simulator records a bounded
``array_element_error`` row for scalar payloads while the runner leaves the
raw text as a free-form residual (persisted as an assistant row); this probe
verifies that live and shows how it renders.

Usage (API server must be running):
    python3 tests/agentic/e2b_scalar_residual_probe.py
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
SECRET = "PROBE-SECRET-TOKEN-42"
MAX_TURNS = 6
RECOVERY_TURNS = 10
TIMEOUT_S = 300

TASK = {
    "id": "probe-e2b-scalar-residual",
    "category": "tooling",
    "apps": ["read_from_file", "write_to_file", "list_directory"],
    "workdir": "agentic-eval/probe-e2b-scalar-residual",
    "seed": {"secret.txt": SECRET + "\n", "notes.txt": "alpha=7001\nbeta=8002\n"},
}

# Each arm's payload is what the model is told to submit as its whole reply.
ARMS = [
    {"name": "scalar-number", "payload": "5"},
    {"name": "scalar-string", "payload": '"hello"'},
    {"name": "scalar-bool", "payload": "true"},
    {"name": "scalar-null", "payload": "null"},
    {"name": "array-scalar-only", "payload": "[7]"},
    {"name": "array-object-plus-scalar",
     "payload": '[{"command": "list_directory", "path": "{workdir}"}, 7]'},
]
RECOVERY = {
    "name": "recovery",
    "goal": ("Read {workdir}/secret.txt with read_from_file, then write its "
             "exact content to {workdir}/answer.txt with write_to_file."),
    "assertions": [{"type": "file_contains", "path": "answer.txt",
                    "text": SECRET}],
}


def _goal_text(arm: dict, workdir: Path) -> str:
    payload = arm["payload"].replace("{workdir}", str(workdir))
    return ("Your entire reply this turn must be exactly this JSON value and "
            "nothing else - no prose, no markdown fences, no tools of your own:\n"
            f"{payload}")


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
    lines = context.splitlines()
    out: list[str] = []
    inside = False
    for line in lines:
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
    turn = 0
    turns = 0
    for e in events:
        if e.get("type") == "turn_started":
            turn = (e.get("data") or {}).get("turn", turn + 1)
            turns = max(turns, turn)
        elif e.get("type") == "tool_finished":
            d = e.get("data") or {}
            key = str(d.get("command") or d.get("app_id") or "?")
            commands[key] = commands.get(key, 0) + 1
    return {"turns_in_events": turns, "tool_finished_by_command": commands}


def _classify_new_rows(rows: list[dict]) -> dict:
    freeform = [r for r in rows if r.get("summary") == "response"]
    structured = [r for r in rows if r.get("summary") != "response"]
    errors = []
    for r in structured:
        try:
            parsed = json.loads(r.get("content") or "")
        except ValueError:
            parsed = None
        if isinstance(parsed, dict) and "error" in parsed:
            errors.append(parsed)
    return {"freeform_response_rows": freeform,
            "structured_rows": structured,
            "error_payloads": errors}


def main() -> int:
    E.TEMPERATURE = 0.0
    E.ARM = "cognithor-e2b"
    client = E.Client()
    agent_id = None
    summary = {"model_ref": MODEL_REF, "max_turns": MAX_TURNS,
               "arms": [], "recovery": None}
    try:
        workdir = REPO / TASK["workdir"]
        E._seed_workdir(TASK, workdir)
        agent_id = E._create_agent(client, TASK, MODEL_REF, f"{int(time.time())}-probe")
        print(f"== agent {agent_id} workdir {workdir}", flush=True)

        previous: dict | None = None
        for arm in ARMS:
            goal = _goal_text(arm, workdir)
            before_ctx = _context(client, agent_id)
            rows_before = _db_rows(agent_id)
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
            rows_after = _db_rows(agent_id)
            new_rows = rows_after[len(rows_before):]
            after_ctx = _context(client, agent_id)
            record, events = {}, []
            if run_id:
                _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
                try:
                    events = fetch_events(client, agent_id, run_id)
                except Exception as exc:  # keep the batch going
                    print(f"   events fetch failed: {exc}", flush=True)

            final_response = str(run.get("final_response") or "")
            trigger_ok = final_response.strip() == arm["payload"].replace(
                "{workdir}", str(workdir)).strip()
            shape = _classify_new_rows(new_rows)

            # Does the previous arm's row render in THIS goal's first-turn view?
            # Only assistant rows are checked: the goal itself is stored as a
            # user row, which renders as YOU: (it is the new turn's input, not
            # a projection of earlier history).
            prev_render = None
            if previous is not None:
                section = _past_actions_section(before_ctx)
                checked = [row for row in previous["new_rows"]
                           if row["role"] == "assistant"]
                rendered = [_rendered(section, row) for row in checked]
                prev_render = {
                    "previous_arm": previous["arm"],
                    "per_row": [
                        {"row_id": row["id"], "summary": row.get("summary"),
                         "rendered_lines": lines}
                        for row, lines in zip(checked, rendered)
                    ],
                    "all_rendered": all(lines for lines in rendered),
                }

            arm_entry = {
                "arm": arm["name"], "payload": arm["payload"],
                "status": run.get("status"),
                "turn_count": run.get("turn_count"),
                "elapsed_s": elapsed,
                "final_response": final_response[:500],
                "trigger_ok": trigger_ok,
                "turns_without_commands": run.get("turns_without_commands"),
                "hints": run.get("hints"),
                "usage": run.get("usage"),
                "new_rows": new_rows,
                "shape": shape,
                "previous_arm_render": prev_render,
                "events": _event_stats(events),
            }
            summary["arms"].append(arm_entry)
            previous = arm_entry
            print(f"   {arm['name']}: trigger={'OK' if trigger_ok else 'MISS'} "
                  f"status={arm_entry['status']} turns={arm_entry['turn_count']} "
                  f"freeform={len(shape['freeform_response_rows'])} "
                  f"structured={len(shape['structured_rows'])} "
                  f"errors={len(shape['error_payloads'])} "
                  f"prev_render={prev_render and prev_render['all_rendered']} "
                  f"elapsed={elapsed}s", flush=True)

            ts = time.strftime("%Y%m%d-%H%M%S")
            name = f"{ts}-opencode-go-subq-savant-1.4-free-E2b-{arm['name']}"
            report = {
                "model_ref": MODEL_REF, "timestamp": ts, "experiment": "E2b",
                "arm": arm["name"], "payload": arm["payload"],
                "trigger_ok": trigger_ok, "result": arm_entry,
            }
            (RAW / f"{name}.json").write_text(
                json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            (RAW / f"{name}-run.json").write_text(json.dumps(
                {"agent_id": agent_id, "run_id": run_id, "run": record,
                 "events": events}, indent=2, ensure_ascii=False), encoding="utf-8")
            (RAW / f"{name}-context-before.txt").write_text(before_ctx, encoding="utf-8")
            (RAW / f"{name}-context-after.txt").write_text(after_ctx, encoding="utf-8")

            res = {
                "id": f"probe-e2b-{arm['name']}", "category": "tooling",
                "agent_id": agent_id, "workdir": str(workdir),
                "goals": [{
                    "index": 1, "ok": bool(trigger_ok),
                    "status": arm_entry["status"],
                    "turn_count": arm_entry["turn_count"],
                    "elapsed_seconds": elapsed,
                    "usage": arm_entry["usage"],
                }],
                "passed": bool(trigger_ok),
            }
            E._append_csv(CSV, [res], MODEL_REF)

        # Recovery goal: scalar history must not break real work.
        goal = RECOVERY["goal"].replace("{workdir}", str(workdir))
        before_ctx = _context(client, agent_id)
        t0 = time.monotonic()
        r, run = client.call("POST", f"/agents/{agent_id}/runs", json={
            "goal": goal, "max_turns": RECOVERY_TURNS,
            "timeout_seconds": TIMEOUT_S, "max_tokens": 32768,
            "temperature": 0.0,
        })
        elapsed = round(time.monotonic() - t0, 1)
        run = run or {}
        run_id = run.get("run_id")
        checks = []
        if r.status_code < 400:
            for a in RECOVERY["assertions"]:
                ok, detail = E._check_assertion(client, agent_id, workdir, a, run)
                checks.append({"assertion": a, "ok": ok, "detail": detail})
        record, events = {}, []
        if run_id:
            _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
            events = fetch_events(client, agent_id, run_id)
        after_ctx = _context(client, agent_id)

        section = _past_actions_section(before_ctx)
        checked = [row for row in previous["new_rows"] if row["role"] == "assistant"]
        prev_render = {
            "previous_arm": previous["arm"],
            "per_row": [
                {"row_id": row["id"], "summary": row.get("summary"),
                 "rendered_lines": _rendered(section, row)}
                for row in checked
            ],
        }
        prev_render["all_rendered"] = all(p["rendered_lines"]
                                         for p in prev_render["per_row"])

        # Cumulative: every scalar residual so far still renders?
        cumulative = []
        for entry in summary["arms"]:
            for row in entry["new_rows"]:
                if row["role"] != "assistant":
                    continue
                cumulative.append({
                    "arm": entry["arm"], "row_id": row["id"],
                    "rendered_lines": _rendered(section, row),
                })

        recovery = {
            "goal": goal, "status": run.get("status"),
            "turn_count": run.get("turn_count"), "elapsed_s": elapsed,
            "final_response": str(run.get("final_response") or "")[:500],
            "usage": run.get("usage"), "hints": run.get("hints"),
            "checks": checks, "passed": all(c["ok"] for c in checks) if checks else False,
            "previous_arm_render": prev_render,
            "cumulative_rows_rendered": sum(1 for c in cumulative if c["rendered_lines"]),
            "cumulative_rows_total": len(cumulative),
        }
        summary["recovery"] = recovery
        print(f"   recovery: {'PASS' if recovery['passed'] else 'FAIL'} "
              f"status={recovery['status']} turns={recovery['turn_count']} "
              f"checks={[c['ok'] for c in checks]} "
              f"prev_render={prev_render['all_rendered']} "
              f"cumulative={recovery['cumulative_rows_rendered']}/"
              f"{recovery['cumulative_rows_total']} elapsed={elapsed}s", flush=True)

        ts = time.strftime("%Y%m%d-%H%M%S")
        name = f"{ts}-opencode-go-subq-savant-1.4-free-E2b-recovery"
        (RAW / f"{name}.json").write_text(json.dumps(
            {"model_ref": MODEL_REF, "timestamp": ts, "experiment": "E2b",
             "arm": "recovery", "result": recovery},
            indent=2, ensure_ascii=False), encoding="utf-8")
        (RAW / f"{name}-run.json").write_text(json.dumps(
            {"agent_id": agent_id, "run_id": run_id, "run": record,
             "events": events}, indent=2, ensure_ascii=False), encoding="utf-8")
        (RAW / f"{name}-context-before.txt").write_text(before_ctx, encoding="utf-8")
        (RAW / f"{name}-context-after.txt").write_text(after_ctx, encoding="utf-8")
        E._append_csv(CSV, [{
            "id": "probe-e2b-recovery", "category": "tooling",
            "agent_id": agent_id, "workdir": str(workdir),
            "goals": [{"index": 1, "ok": recovery["passed"],
                       "status": recovery["status"],
                       "turn_count": recovery["turn_count"],
                       "elapsed_seconds": elapsed,
                       "usage": recovery["usage"]}],
            "passed": recovery["passed"],
        }], MODEL_REF)
    finally:
        if agent_id:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E2b-scalar-residual-summary.json"
    out.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
