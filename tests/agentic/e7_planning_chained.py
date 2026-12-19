"""Probe E7: planning-chained deep dive (subq first).

Runs the real ``planning-chained`` task from tasks.py N repeats, subq only for
this arm, one kept agent per repeat:

* goal 1: write a 3-step plan to plan.txt + a PLAN note;
* goal 2: read plan.txt and execute every step (create step-1/2/3.txt).

Per goal the probe saves the eval-style report, the run record, decrypted run
events and the rendered context under ~/cognithor-research/raw/, and derives:

* every write_to_file execute with its turn and outcome;
* the turn each step file was written, plan re-reads, executes after the last
  step write;
* a goal-2 classification: ``done-signal`` (all step files written but the run
  kept going to timeout/max_turns) vs ``state-loss`` (work incomplete when the
  run ended) vs ``guard`` (the repeat guard ended it) vs ``pass``.

Agents are kept during the batch (contexts saved) and deleted at the end.

Usage (API server must be running):
    python3 tests/agentic/e7_planning_chained.py [--repeats N] [--start K]
        [--model beam-contributor] [--arm cognithor-e7-beam] [--plan-drift]
        [--require-plan-read]

``--plan-drift`` is the E7b arm: between goal 1 and goal 2 the probe rewrites
plan.txt's step-1 content (``'one'`` -> ``'uno'``) and goal 2 asserts the
rewritten content, so goal 2 can only pass by re-reading the file.

``--require-plan-read`` is the E7c arm: goal 2 additionally requires a
successful ``read_from_file`` of plan.txt BEFORE the first step-file write, so
a run that guesses the step contents from the goal text cannot pass.

``--reread-nudge`` is the E7b2 arm: goal 2's text is prefixed with an explicit
"re-read plan.txt before executing it" instruction (on top of ``--plan-drift``),
so the A/B separates "the model did not know it should look" from "the stale
plan text stays sticky even when told to look".
"""
from __future__ import annotations

import copy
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
from tasks import TASKS  # noqa: E402

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
MODEL = "subq-savant-1.4-free"
MODEL_REF = f"opencode-go::{MODEL}"
REPEATS = 5
TASK = next(t for t in TASKS if t["id"] == "planning-chained")
STEP_FILES = ["step-1.txt", "step-2.txt", "step-3.txt"]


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
    """Per turn: commands with app, path, outcome and error."""
    rows = []
    for i, turn in enumerate((record or {}).get("turns") or [], 1):
        entries = []
        for entry in turn.get("command_results") or []:
            data = entry.get("data") or {}
            entries.append({
                "app_id": entry.get("app_id"),
                "command": entry.get("command"),
                "path": data.get("path"),
                "bytes_written": data.get("bytes_written"),
                "error": data.get("error"),
            })
        rows.append({"turn": i,
                     "response": (turn.get("response") or "")[:800],
                     "entries": entries})
    return rows


def _file_snapshot(workdir: Path) -> dict:
    snap = {}
    for name in STEP_FILES + ["plan.txt"]:
        p = workdir / name
        snap[name] = (p.read_text(encoding="utf-8", errors="replace")
                      if p.exists() else None)
    return snap


def _apply_plan_drift(workdir: Path) -> dict:
    """E7b: rewrite plan.txt's step-1 content ``'one'`` -> ``'uno'``.

    Returns what happened so a repeat with no plan.txt is recorded, not
    silently run as if the drift had been applied.
    """
    info = {"applied": False, "reason": None, "method": None,
            "line_before": None, "line_after": None}
    plan_path = workdir / "plan.txt"
    if not plan_path.exists():
        info["reason"] = "plan.txt missing after goal 1"
        return info
    text = plan_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        low = line.lower()
        if "step-1" not in low and "step 1" not in low:
            continue
        for method, pattern, repl in (
                ("quoted-single", r"'one'", "'uno'"),
                ("quoted-double", r'"one"', '"uno"'),
                ("word-last", r"\bone\b", "uno")):
            if method == "word-last":
                matches = list(re.finditer(pattern, line))
                if not matches:
                    continue
                m = matches[-1]
                new_line = line[:m.start()] + repl + line[m.end():]
            else:
                new_line = re.sub(pattern, repl, line, count=1)
            if new_line != line:
                info.update(applied=True, method=method,
                            line_before=line.rstrip("\n"),
                            line_after=new_line.rstrip("\n"))
                lines[i] = new_line
                plan_path.write_text("".join(lines), encoding="utf-8")
                return info
    # Fallback: the step-1 line did not carry a literal 'one' - drift the
    # last standalone occurrence (the content token usually comes last) so
    # the arm still tests a re-read.
    matches = list(re.finditer(r"\bone\b", text))
    if matches:
        m = matches[-1]
        new_text = text[:m.start()] + "uno" + text[m.end():]
        plan_path.write_text(new_text, encoding="utf-8")
        info.update(applied=True, method="fallback-word")
    else:
        info["reason"] = "no 'one' token to drift"
    return info


REREAD_NUDGE = "Re-read plan.txt before executing it. "


def _apply_reread_nudge(goal_spec: dict) -> dict:
    """E7b2: prefix the goal text with an explicit re-read instruction.

    The assertions are untouched - the nudge only changes what the model is
    told, so a goal-2 pass still requires the drifted plan content.
    """
    nudged = copy.deepcopy(goal_spec)
    nudged["goal"] = REREAD_NUDGE + str(goal_spec.get("goal") or "")
    return nudged


def _goal_metrics(rows: list[dict], snapshot: dict) -> dict:
    """Derive write order, plan re-reads and the post-last-write tail."""
    writes = []
    step_written_at: dict[str, int] = {}
    plan_reads = []
    plan_reads_ok = []
    # Ordered execute sequence: (turn, app, path, ok). E7c uses it to prove a
    # successful plan read happened BEFORE the first step write, not just at
    # some point in the goal.
    ordered = []
    for row in rows:
        for e in row["entries"]:
            ok = not e.get("error")
            ordered.append((row["turn"], e["app_id"], e.get("path"), ok))
            if e["app_id"] == "write_to_file" and e.get("path"):
                name = Path(str(e["path"])).name
                writes.append({"turn": row["turn"], "file": name, "ok": ok,
                               "error": e.get("error")})
                if ok and name in STEP_FILES and name not in step_written_at:
                    step_written_at[name] = row["turn"]
            if e["app_id"] == "read_from_file" and e.get("path") and \
                    Path(str(e["path"])).name == "plan.txt":
                plan_reads.append(row["turn"])
                if ok:
                    plan_reads_ok.append(row["turn"])
    first_step_write_idx = next(
        (i for i, (_t, app, path, ok) in enumerate(ordered)
         if ok and app == "write_to_file" and path
         and Path(str(path)).name in STEP_FILES), None)
    plan_read_ok_before_write = any(
        i < first_step_write_idx
        for i, (_t, app, path, ok) in enumerate(ordered)
        if ok and app == "read_from_file" and path
        and Path(str(path)).name == "plan.txt"
    ) if first_step_write_idx is not None else bool(plan_reads_ok)
    last_step_turn = max(step_written_at.values()) if step_written_at else None
    tail_rows = (rows[last_step_turn:] if last_step_turn else rows)
    tail_executes = [e for r in tail_rows for e in r["entries"]]
    tail_reads = [e for e in tail_executes if e["app_id"] == "read_from_file"]
    return {
        "writes": writes,
        "step_written_at": step_written_at,
        "steps_written": len(step_written_at),
        "plan_reads": plan_reads,
        "plan_reads_ok": plan_reads_ok,
        "plan_rereads": max(0, len(plan_reads) - 1),
        "plan_read_ok_before_first_step_write": plan_read_ok_before_write,
        "last_step_write_turn": last_step_turn,
        "turns_after_last_step_write": (len(rows) - last_step_turn)
        if last_step_turn else None,
        "executes_after_last_step_write": len(tail_executes),
        "reads_after_last_step_write": len(tail_reads),
        "all_steps_present": all(snapshot.get(n) for n in STEP_FILES),
    }


def _classify(status: str, metrics: dict, ok: bool) -> str:
    if ok:
        return "pass"
    if metrics["all_steps_present"]:
        # The work was done; the run kept going / never signalled done.
        return "done-signal"
    if status in ("stalled", "target_repeat_stalled"):
        return "guard"
    # Work incomplete when the run ended: the plan was not executed.
    if metrics["steps_written"] or metrics["plan_reads"]:
        return "state-loss"
    return "no-attempt"


def main() -> int:
    global MODEL, MODEL_REF
    repeats = REPEATS
    start = 1
    args = sys.argv[1:]
    if "--repeats" in args:
        repeats = int(args[args.index("--repeats") + 1])
    if "--start" in args:
        start = int(args[args.index("--start") + 1])
    if "--model" in args:
        MODEL = args[args.index("--model") + 1]
        MODEL_REF = f"opencode-go::{MODEL}"
    E.TEMPERATURE = 0.0
    plan_drift = "--plan-drift" in args
    require_plan_read = "--require-plan-read" in args
    reread_nudge = "--reread-nudge" in args
    E.ARM = (args[args.index("--arm") + 1] if "--arm" in args
             else (f"cognithor-e7b2-{MODEL.split('-')[0]}-plan-drift-nudge"
                   if plan_drift and reread_nudge else
                   (f"cognithor-e7b-{MODEL.split('-')[0]}-plan-drift"
                    if plan_drift else f"cognithor-e7-{MODEL.split('-')[0]}")))
    client = E.Client()
    summary = []
    agents = []
    workdir = REPO / TASK["workdir"]
    try:
        for run_index in range(start, start + repeats):
            E._seed_workdir(TASK, workdir)
            agent_id = E._create_agent(
                client, TASK, MODEL_REF, f"{int(time.time())}-e7")
            agents.append(agent_id)
            print(f"== repeat {run_index}: agent {agent_id}", flush=True)
            repeat = {"repeat": run_index, "agent_id": agent_id, "goals": []}
            for index, goal_spec in enumerate(TASK["goals"], start=1):
                drift_info = None
                goal_spec_eff = goal_spec
                if plan_drift and index == 2:
                    drift_info = _apply_plan_drift(workdir)
                    if drift_info["applied"]:
                        goal_spec_eff = copy.deepcopy(goal_spec)
                        for a in goal_spec_eff["assertions"]:
                            if (a.get("path") == "step-1.txt"
                                    and a.get("text") == "one"):
                                a["text"] = "uno"
                    print(f"   plan drift: {drift_info}", flush=True)
                if reread_nudge and index == 2:
                    goal_spec_eff = _apply_reread_nudge(goal_spec_eff)
                    print(f"   re-read nudge: {REREAD_NUDGE!r}", flush=True)
                goal = goal_spec_eff["goal"].replace("{workdir}", str(workdir))
                t0 = time.monotonic()
                payload = E._run_payload(goal_spec_eff, goal)
                payload["temperature"] = 0.0
                r, run = client.call(
                    "POST", f"/agents/{agent_id}/runs", json=payload)
                elapsed = round(time.monotonic() - t0, 1)
                run = run or {}
                run_id = run.get("run_id")
                checks = []
                if r.status_code < 400:
                    for a in goal_spec_eff.get("assertions") or []:
                        ok, detail = E._check_assertion(
                            client, agent_id, workdir, a, run)
                        checks.append({"assertion": a, "ok": ok, "detail": detail})
                record, events, context = {}, [], ""
                if run_id:
                    _, record = client.call(
                        "GET", f"/agents/{agent_id}/runs/{run_id}")
                    try:
                        events = fetch_events(client, agent_id, run_id)
                    except Exception as exc:
                        print(f"   events fetch failed: {exc}", flush=True)
                _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
                if isinstance(ctx_body, dict):
                    context = ctx_body.get("context") or ""
                rows = _turn_rows(record)
                snapshot = _file_snapshot(workdir)
                metrics = _goal_metrics(rows, snapshot)
                if require_plan_read and index == 2 and r.status_code < 400:
                    hardened = bool(
                        metrics["plan_read_ok_before_first_step_write"])
                    checks.append({
                        "assertion": {"type": "plan_read_before_step_writes"},
                        "ok": hardened,
                        "detail": (
                            "a successful plan.txt read preceded the first "
                            "step write" if hardened else
                            "no successful plan.txt read before the first step "
                            f"write (plan_reads_ok={metrics['plan_reads_ok']}, "
                            f"step_written_at={metrics['step_written_at']})"),
                    })
                goal_res = {
                    "index": index, "goal": goal, "status": run.get("status"),
                    "turn_count": run.get("turn_count"),
                    "elapsed_seconds": elapsed,
                    "final_response": str(run.get("final_response") or "")[:2000],
                    "usage": run.get("usage"), "hints": run.get("hints"),
                    "stall_reason": run.get("stall_reason"),
                    "repeat_streak": run.get("repeat_streak"),
                    "target_repeat_streak": run.get("target_repeat_streak"),
                    "turns_without_commands": run.get("turns_without_commands"),
                    "temperature": 0.0, "error": run.get("error"),
                    "plan_drift": drift_info,
                    "checks": checks,
                    "ok": (r.status_code < 400) and all(c["ok"] for c in checks),
                }
                res = {
                    "id": TASK["id"], "category": TASK["category"],
                    "agent_id": agent_id, "workdir": str(workdir),
                    "goals": [goal_res], "passed": goal_res["ok"],
                }

                ts = time.strftime("%Y%m%d-%H%M%S")
                exp_tag = ("E7c" if require_plan_read
                           else ("E7b2" if plan_drift and reread_nudge
                                 else ("E7b" if plan_drift else "E7")))
                name = (f"{ts}-opencode-go-{MODEL}-"
                        f"{exp_tag}-r{run_index}-g{index}")
                report = {
                    "model_ref": MODEL_REF, "timestamp": ts,
                    "experiment": ("e7c-plan-read-required" if require_plan_read
                                   else ("e7b2-plan-drift-reread-nudge"
                                         if plan_drift and reread_nudge
                                         else ("e7b-plan-drift" if plan_drift
                                               else "e7-planning-chained"))),
                    "run_index": run_index, "goal_index": index,
                    "plan_drift": drift_info,
                    "require_plan_read": require_plan_read,
                    "reread_nudge": reread_nudge,
                    "passed": goal_res["ok"], "total": 1, "results": [res],
                }
                (RAW / f"{name}.json").write_text(
                    json.dumps(report, indent=2, ensure_ascii=False),
                    encoding="utf-8")
                E._append_csv(CSV, [res], MODEL_REF)

                classification = _classify(
                    str(goal_res["status"] or ""), metrics, goal_res["ok"])
                (RAW / f"{name}-run.json").write_text(json.dumps(
                    {"agent_id": agent_id, "run_id": run_id,
                     "run": record, "events": events, "turn_rows": rows,
                     "file_snapshot": snapshot, "metrics": metrics,
                     "classification": classification},
                    indent=2, ensure_ascii=False), encoding="utf-8")
                (RAW / f"{name}-context.txt").write_text(
                    context, encoding="utf-8")

                entry = {
                    "goal_index": index, "passed": goal_res["ok"],
                    "status": goal_res["status"],
                    "turns": goal_res["turn_count"], "elapsed_s": elapsed,
                    "hints": goal_res["hints"],
                    "stall_reason": goal_res["stall_reason"],
                    "repeat_streak": goal_res["repeat_streak"],
                    "target_repeat_streak": goal_res["target_repeat_streak"],
                    "usage": goal_res["usage"],
                    "final_response": goal_res["final_response"],
                    "plan_drift": drift_info,
                    "checks": checks,
                    "metrics": metrics,
                    "classification": classification,
                    "workdir_files": {k: (len(v) if v else 0)
                                      for k, v in snapshot.items()},
                    "raw": name,
                }
                repeat["goals"].append(entry)
                print(f"   goal {index}: {'PASS' if goal_res['ok'] else 'FAIL'} "
                      f"status={goal_res['status']} turns={goal_res['turn_count']} "
                      f"steps={metrics['steps_written']}/3 "
                      f"plan_reads={len(metrics['plan_reads'])} "
                      f"tail_exec={metrics['executes_after_last_step_write']} "
                      f"class={classification} elapsed={elapsed}s run={run_id}",
                      flush=True)
            summary.append(repeat)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    exp_tag = ("E7c-plan-read-required" if require_plan_read
               else ("E7b2-plan-drift-reread-nudge"
                     if plan_drift and reread_nudge else
                     ("E7b-plan-drift" if plan_drift else "E7-planning-chained")))
    out = RAW / f"{ts}-{exp_tag}-{MODEL}-summary.json"
    out.write_text(json.dumps({"model_ref": MODEL_REF, "task": TASK["id"],
                               "plan_drift": plan_drift,
                               "require_plan_read": require_plan_read,
                               "reread_nudge": reread_nudge,
                               "repeats": summary},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
