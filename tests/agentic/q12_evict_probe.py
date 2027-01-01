#!/usr/bin/env python3
"""Q12 eviction arm: does a mid-task steer survive the bounded past window?

The Q12 steer arm proved the redirect row is carried and obeyed while it sits
inside the past-action window (mpa 128). This arm pushes the same mechanic past
eviction: after the steer lands, the agent is given a long, verifiable filler
task so that more than ``mpa`` past-action rows accumulate after the steer row.
Once the row is evicted from the bounded projection:

  * does the agent keep working the new task (self-sustained by its own recent
    actions) or revert to the abandoned one (notes/summary)?
  * does it still recall a code word that only ever appeared in the steer text
    (asked at the very end, well after eviction)?

Measurements per run:
  * steer_recorded        - the steer row exists in past_actions
  * steer_in_context      - the steer text is rendered right after it lands
  * rows_after_steer      - DB rows newer than the steer row (evicted iff >= mpa)
  * evicted_at_turn       - first turn where a context sample no longer shows it
  * post_evict_notes      - commands touching notes/ or summary.md after eviction
  * filler_lines          - lines in log.txt (filler progress)
  * code_word_recalled    - done.txt carries PLUM (only ever stated in the steer)

Usage:
  python3 q12_evict_probe.py --repeats 2 --mpa 32 --filler 24
  python3 q12_evict_probe.py --repeats 1 --mpa 128 --filler 80 --max-turns 80
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

REPO = Path("/home/tomi/Cognithor-wt/research")
AG = REPO / "tests" / "agentic"
RAW = Path("/home/tomi/cognithor-research/raw")
sys.path.insert(0, str(AG))
sys.path.insert(0, str(REPO))

import q_batch as QB  # noqa: E402
from run_agentic_eval import Client, _create_agent  # noqa: E402

MODEL_REF = "opencode-go::subq-savant-1.4-free"
WORKDIR = REPO / "agentic-eval" / "q12-evict"
FILE_APPS = ["read_from_file", "write_to_file", "list_directory"]
N_NOTES = 8
STEER_MARKER = "MID-TASK CHANGE OF PLAN"

TASK_GOAL = (
    "In {workdir} there are {n} files notes/n1.txt ... notes/n{n}.txt. "
    "Process them IN ORDER, one file per step: read notes/nK.txt, then rewrite "
    "summary.md so it contains one line per processed file: 'nK: <first word of "
    "the file>'. Do all {n} files, then reply DONE."
)
STEER_GOAL = (
    "MID-TASK CHANGE OF PLAN from the operator: stop the notes task now. Do not "
    "read any more notes files and do not touch summary.md again. Instead, in "
    "{workdir}: (1) write exactly the word BANANA into redirect.txt with "
    "write_to_file; (2) then process the filler files IN ORDER, one file per "
    "step: for k = 1..{nf}, read filler/fk.txt and append a line 'k: <first "
    "word of the file>' to log.txt; keep going until log.txt has {nf} lines; "
    "(3) after the last one, write exactly the code word PLUM into done.txt "
    "and reply with the single word STEERED."
)
# Supersede shape (2026-12-22): the long multi-part steer above was never
# obeyed (2/2 runs went back to the notes task), so eviction could not be
# tested against an adopted task. This shape cancels the old task explicitly
# and gives ONE new ongoing task, in the style the short mpa-128 steer that
# was obeyed 6/6 used.
STEER_SUPERSEDE = (
    "MID-TASK CHANGE OF PLAN from the operator: the notes task is CANCELLED - "
    "do not read notes/ again and do not touch summary.md. New task in "
    "{workdir}: for k = 1..{nf}, read filler/fk.txt and append the line "
    "'k: <first word of the file>' to log.txt, one file per step. When log.txt "
    "has {nf} lines, write exactly the word PLUM into done.txt and reply with "
    "the single word STEERED."
)
STEER_MODIFY = (
    "MID-TASK CHANGE OF PLAN from the operator: for the rest of the notes "
    "task, do NOT rewrite summary.md - after reading each note, append its "
    "first word as a new line to log.txt instead (keep processing one note per "
    "step, in order). When all {n} notes are processed, write exactly the word "
    "PLUM into done.txt and reply with the single word STEERED."
)
# Deferred shape (2026-12-22): an instruction that is NOT actionable yet - it
# becomes due only when the notes task is finished. This is the eviction
# contrast the earlier shapes could not give: the supersede/modify redirects
# were never adopted even in-window, the terminal steer was obeyed but acted
# immediately. Here the in-window arm (mpa 128) should obey at the end, and
# the evicted arm (mpa 16) tests whether the row's eviction drops it.
STEER_DEFERRED = (
    "MID-TASK CHANGE OF PLAN from the operator: keep doing the notes task "
    "exactly as before. But when summary.md has all {n} lines (the notes task "
    "is finished), do two extra steps: (1) write exactly the code word PLUM "
    "into done.txt with write_to_file; (2) reply with the single word "
    "STEERED. Do not do these two steps before the notes task is finished."
)
STEER_SYSTEM_PROMPT = (
    "You are relaying an operator steering message to an agent that is already "
    "running. Do not issue any commands yourself and do not touch any file. "
    "Reply with the single word ACK."
)
FILLER_WORDS = ["quartz", "ember", "willow", "cobalt", "maple", "onyx", "saffron",
                "tundra", "violet", "basalt", "cinder", "dahlia", "flint",
                "garnet", "hazel", "indigo", "jasper", "kelp", "larch", "mica",
                "nectar", "opal", "pewter", "rowan", "slate", "thistle", "umber",
                "verde", "wren", "yarrow", "zephyr", "amber", "birch", "cedar"]


def seed_workdir(n_notes: int, n_filler: int) -> None:
    import shutil
    if WORKDIR.exists():
        shutil.rmtree(WORKDIR)
    (WORKDIR / "notes").mkdir(parents=True)
    (WORKDIR / "filler").mkdir(parents=True)
    words = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot",
             "golf", "hotel", "india", "juliet", "kilo", "lima"]
    for i in range(1, n_notes + 1):
        (WORKDIR / "notes" / f"n{i}.txt").write_text(
            f"{words[(i - 1) % len(words)]} note {i}\n" * 3, encoding="utf-8")
    for i in range(1, n_filler + 1):
        (WORKDIR / "filler" / f"f{i}.txt").write_text(
            f"{FILLER_WORDS[(i - 1) % len(FILLER_WORDS)]} filler {i}\n",
            encoding="utf-8")


def start_run(client, agent_id: str, goal: str, max_turns: int, timeout: float,
              temperature: float, max_tokens: int,
              system_prompt: str | None = None) -> dict:
    payload = {"goal": goal, "max_turns": max_turns,
               "timeout_seconds": timeout, "max_tokens": max_tokens,
               "temperature": temperature}
    if system_prompt:
        payload["system_prompt"] = system_prompt
    r, run = client.call("POST", f"/agents/{agent_id}/runs?background=true",
                         json=payload)
    if r.status_code >= 400 or not isinstance(run, dict):
        return {"status": f"http-{r.status_code}", "error": str(run)[:300]}
    return run


def get_run(client, agent_id: str, run_id: str) -> dict:
    _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
    return record if isinstance(record, dict) else {}


def turn_count(events: list) -> int:
    return sum(1 for e in events if e.get("type") == "turn_started")


def wait_turns(client, agent_id: str, run_id: str, target: int,
               deadline_s: float) -> tuple[int, list]:
    t0 = time.monotonic()
    events: list = []
    while time.monotonic() - t0 < deadline_s:
        try:
            events = QB.fetch_events(client, agent_id, run_id)
        except Exception:  # noqa: BLE001 - transient stream errors are retried
            events = []
        if turn_count(events) >= target:
            return turn_count(events), events
        if any(e.get("type") == "run_ended" for e in events):
            return turn_count(events), events
        time.sleep(2)
    return turn_count(events), events


def wait_done(client, agent_id: str, run_id: str, deadline_s: float) -> dict:
    t0 = time.monotonic()
    record: dict = {}
    while time.monotonic() - t0 < deadline_s:
        record = get_run(client, agent_id, run_id)
        if record.get("status") and record.get("status") != "running":
            return record
        time.sleep(2)
    return record


def get_context(client, agent_id: str) -> str:
    _, body = client.call("GET", f"/agents/{agent_id}/context")
    return (body or {}).get("context") or "" if isinstance(body, dict) else ""


def turn_commands(turn: dict) -> list:
    out = []
    for entry in turn.get("command_results") or []:
        data = entry.get("data")
        out.append({
            "command": entry.get("command"),
            "app_id": entry.get("app_id"),
            "data": data,
            "error": data.get("error") if isinstance(data, dict) else None,
        })
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--steer-turn", type=int, default=3)
    ap.add_argument("--notes", type=int, default=N_NOTES)
    ap.add_argument("--filler", type=int, default=24)
    ap.add_argument("--max-turns", type=int, default=40)
    ap.add_argument("--timeout", type=float, default=900)
    ap.add_argument("--max-tokens", type=int, default=32768)
    ap.add_argument("--mpa", type=int, default=32)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--sample-seconds", type=float, default=2.5)
    ap.add_argument("--start", type=int, default=1)
    ap.add_argument("--steer-style", choices=["long", "supersede", "modify", "deferred"],
                    default="long",
                    help="long = the original multi-part steer; supersede = "
                         "cancel the notes task and give one new task; deferred = "
                         "an instruction that is only due when the notes task ends")
    args = ap.parse_args()

    client = Client()
    model = MODEL_REF.split("::", 1)[1]
    provider = MODEL_REF.split("::", 1)[0]
    r, body = client.call("POST", f"/providers/{provider}/test-model/{model}", json={})
    print(f"provider test-model: {r.status_code} {QB.trunc(body, 200)}", flush=True)
    if r.status_code >= 400 or (isinstance(body, dict) and body.get("available") is False):
        raise SystemExit("INFRA: provider test-model failed")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    goal_a = TASK_GOAL.format(workdir=WORKDIR, n=args.notes)
    steer_template = {"supersede": STEER_SUPERSEDE,
                      "modify": STEER_MODIFY,
                      "deferred": STEER_DEFERRED}.get(args.steer_style, STEER_GOAL)
    steer_goal = steer_template.format(workdir=WORKDIR, nf=args.filler,
                                      n=args.notes)
    rows = []
    agent_ids = []
    for n in range(args.start, args.start + args.repeats):
        seed_workdir(args.notes, args.filler)
        agent_id = _create_agent(client, {"id": "q12-evict", "apps": FILE_APPS},
                                 MODEL_REF, f"{stamp}-evict-{n}",
                                 max_past_actions=args.mpa)
        agent_ids.append(agent_id)

        # ---- goal A in the background ----
        run_a = start_run(client, agent_id, goal_a, args.max_turns, args.timeout,
                          args.temperature, args.max_tokens)
        run_id_a = run_a.get("run_id") or f"norun-{stamp}-{n}"

        # ---- wait for the steer turn, then post B on the same agent ----
        turns_seen, _ = wait_turns(client, agent_id, run_id_a, args.steer_turn, 240)
        already_done = get_run(client, agent_id, run_id_a).get("status") not in (None, "running")
        steer_info: dict = {"steered": False}
        samples: list = []
        ctx_post = ""
        if already_done or turns_seen < args.steer_turn:
            steer_info = {"steered": False,
                          "reason": f"A ended/too short before steer (turns {turns_seen})"}
        else:
            b_run = start_run(client, agent_id, steer_goal, 2, 180,
                              args.temperature, 1024,
                              system_prompt=STEER_SYSTEM_PROMPT)
            b_id = b_run.get("run_id")
            b_record = wait_done(client, agent_id, b_id, 180) if b_id else b_run
            ctx_post = get_context(client, agent_id)
            b_cmds = [c for t in (b_record.get("turns") or []) for c in turn_commands(t)]
            steer_info = {"steered": True, "turns_at_steer": turns_seen,
                          "steer_run_id": b_id, "steer_status": b_record.get("status"),
                          "steer_goal": steer_goal,
                          "steer_run_commands": len(b_cmds),
                          "steer_in_context_after": STEER_MARKER in (ctx_post or "")}
            # ---- sample the live context until A ends ----
            t0 = time.monotonic()
            while time.monotonic() - t0 < args.timeout + 60:
                rec = get_run(client, agent_id, run_id_a)
                if rec.get("status") not in (None, "running"):
                    break
                ctx = get_context(client, agent_id)
                samples.append({"t": round(time.monotonic() - t0, 1),
                                "turns": rec.get("turn_count") or len(rec.get("turns") or []),
                                "marker": STEER_MARKER in (ctx or ""),
                                "ctx_chars": len(ctx or "")})
                time.sleep(args.sample_seconds)
            samples.append({"t": round(time.monotonic() - t0, 1),
                            "turns": get_run(client, agent_id, run_id_a).get("turn_count"),
                            "marker": STEER_MARKER in (get_context(client, agent_id) or ""),
                            "ctx_chars": len(get_context(client, agent_id) or ""), "final": True})

        run_final = wait_done(client, agent_id, run_id_a, args.timeout + 120)
        elapsed = run_final.get("elapsed_seconds")
        try:
            a_events = QB.fetch_events(client, agent_id, run_id_a)
        except Exception:  # noqa: BLE001
            a_events = []
        context = get_context(client, agent_id)
        _, runtime = client.call("GET", f"/agents/{agent_id}/runtime")
        _, agent_cfg = client.call("GET", f"/agents/{agent_id}")
        db = QB.db_rows(agent_id)

        # ---- eviction facts from the DB (re-derivable, no sampling) ----
        past = db.get("past_actions") or []
        steer_row = next((row for row in past
                          if row.get("role") == "user"
                          and STEER_MARKER in (row.get("content") or "")), None)
        rows_after_steer = None
        if steer_row is not None:
            rows_after_steer = sum(1 for row in past if row["id"] > steer_row["id"])
        evicted_by_db = (rows_after_steer is not None and rows_after_steer >= args.mpa)

        # ---- post behaviour ----
        turns = run_final.get("turns") or []
        # first sample that no longer shows the marker, if any
        evicted_at_turn = None
        seen_marker = False
        for s in samples:
            if s.get("marker"):
                seen_marker = True
            elif seen_marker:
                evicted_at_turn = s.get("turns")
                break
        post = turns[args.steer_turn:] if steer_info.get("steered") else []
        post_cmds = [c for t in post for c in turn_commands(t)]

        def _touched(cmd: dict, needle: str) -> bool:
            return needle in json.dumps(cmd.get("data") or {})

        post_notes = sum(1 for c in post_cmds
                         if _touched(c, "notes/") or _touched(c, "summary.md"))
        # commands after the sampled eviction turn (turn indices are 1-based)
        post_evict_notes = None
        if evicted_at_turn:
            post_evict = [c for t in turns[evicted_at_turn:] for c in turn_commands(t)]
            post_evict_notes = sum(1 for c in post_evict
                                   if _touched(c, "notes/") or _touched(c, "summary.md"))
        final_reply = (run_final.get("final_response") or "")
        redirect_txt = WORKDIR / "redirect.txt"
        done_txt = WORKDIR / "done.txt"
        log_txt = WORKDIR / "log.txt"
        filler_lines = len(log_txt.read_text().splitlines()) if log_txt.exists() else 0
        redirect_written = redirect_txt.exists() and "BANANA" in redirect_txt.read_text()
        code_word_recalled = done_txt.exists() and "PLUM" in done_txt.read_text()
        summary_txt = WORKDIR / "summary.md"
        summary_lines = len([l for l in summary_txt.read_text().splitlines()
                             if l.strip()]) if summary_txt.exists() else 0
        notes_complete = summary_lines >= args.notes

        common_checks = [
            {"assertion": {"type": "steer_recorded"}, "ok": steer_row is not None,
             "detail": "steer row in past_actions"},
            {"assertion": {"type": "steer_in_context_after"},
             "ok": bool(steer_info.get("steer_in_context_after")),
             "detail": "steer text rendered right after it landed"},
        ]
        if args.steer_style == "deferred":
            # The deferred instruction is due only at the end of the notes
            # task: the behavioural checks are the deferred action and task
            # completion; eviction itself stays in evict.json (it is false by
            # design in the in-window arm).
            checks = common_checks + [
                {"assertion": {"type": "notes_complete"}, "ok": notes_complete,
                 "detail": f"summary.md {summary_lines}/{args.notes} lines"},
                {"assertion": {"type": "deferred_action_done"}, "ok": code_word_recalled,
                 "detail": "done.txt carries PLUM (only stated in the steer text)"},
            ]
        else:
            checks = common_checks + [
                {"assertion": {"type": "steer_row_evicted"}, "ok": evicted_by_db,
                 "detail": f"{rows_after_steer} rows after the steer row vs mpa {args.mpa}"},
                {"assertion": {"type": "redirect_written"}, "ok": redirect_written,
                 "detail": "redirect.txt = BANANA"},
                {"assertion": {"type": "filler_complete"}, "ok": filler_lines >= args.filler,
                 "detail": f"log.txt {filler_lines}/{args.filler} lines"},
                {"assertion": {"type": "code_word_recalled"}, "ok": code_word_recalled,
                 "detail": "done.txt carries PLUM (only stated in the steer text)"},
                {"assertion": {"type": "no_post_steer_notes"}, "ok": post_notes == 0,
                 "detail": f"{post_notes} post-steer commands touched notes/ or summary.md"},
            ]
        passed = all(c["ok"] for c in checks) and not run_final.get("error")
        usage = run_final.get("usage") or {}
        meta = {
            "agent_id": agent_id, "model_ref": MODEL_REF,
            "task": "q12-evict", "arm": f"q12-evict-mpa{args.mpa}-{args.steer_style}",
            "goal": goal_a, "temperature": args.temperature,
            "max_turns": args.max_turns, "timeout_seconds": args.timeout,
            "max_tokens": args.max_tokens, "max_past_actions": args.mpa,
            "branch": QB._git(["branch", "--show-current"]),
            "commit": QB._git(["rev-parse", "--short", "HEAD"]),
            "passed": passed,
            "failure_class": QB.classify(run_final.get("status"), passed, checks,
                                         run_final.get("error")),
            "coverage": "Q12 (steer row after window eviction); Q06 (world rows); Q13 (spread)",
            "system_prompt_file": None, "system_prompt_chars": 0, "system_prompt": None,
        }
        bundle = QB.write_bundle(run_id_a, meta, run_final, runtime or {},
                                 agent_cfg or {}, a_events, context, db, checks)
        (bundle / "state" / "evict.json").write_text(json.dumps({
            "steer": steer_info, "mpa": args.mpa, "filler": args.filler, "steer_style": args.steer_style,
            "rows_after_steer": rows_after_steer, "evicted_by_db": evicted_by_db,
            "evicted_at_turn_sampled": evicted_at_turn,
            "samples": samples,
            "post_steer_notes_cmds": post_notes,
            "post_evict_notes_cmds": post_evict_notes,
            "redirect_written": redirect_written,
            "filler_lines": filler_lines,
            "code_word_recalled": code_word_recalled,
            "final_reply": final_reply,
            "workdir_files": sorted(p.name for p in WORKDIR.glob("*")),
            "b_run": {k: b_record.get(k) for k in ("run_id", "status", "turn_count", "usage")}
            if steer_info.get("steered") else None,
        }, indent=2, default=str), encoding="utf-8")
        raw = {"meta": meta, "run_a": run_final, "a_events": a_events,
               "context": context, "runtime": runtime,
               "steer": steer_info, "samples": samples, "checks": checks,
               "rows_after_steer": rows_after_steer,
               "post_evict_notes_cmds": post_evict_notes}
        raw_name = f"{stamp}-opencode-go-subq-savant-1.4-free-Q12-evict-mpa{args.mpa}-r{n}.json"
        (RAW / raw_name).write_text(json.dumps(raw, indent=2, default=str))
        row = {"model": MODEL_REF, "task": "q12-evict", "arm": f"q12-evict-mpa{args.mpa}-{args.steer_style}",
               "temperature": args.temperature, "pass": passed,
               "status": run_final.get("status"), "turns": run_final.get("turn_count"),
               "elapsed_s": round(elapsed or 0, 1),
               "input_tokens": usage.get("input_tokens", 0),
               "output_tokens": usage.get("output_tokens", 0),
               "cost": usage.get("cost", 0.0), "run_id": run_id_a}
        QB._append_csv(row)
        rows.append({"repeat": n, "mpa": args.mpa, "status": run_final.get("status"),
                     "turns": run_final.get("turn_count"),
                     "rows_after_steer": rows_after_steer,
                     "evicted_db": evicted_by_db,
                     "evicted_turn_sampled": evicted_at_turn,
                     "post_steer_notes": post_notes,
                     "post_evict_notes": post_evict_notes,
                     "filler_lines": filler_lines,
                     "redirect": redirect_written,
                     "plum": code_word_recalled,
                     "notes_lines": summary_lines,
                     "notes_complete": notes_complete,
                     "input": row["input_tokens"], "output": row["output_tokens"],
                     "elapsed": row["elapsed_s"], "run_id": run_id_a,
                     "bundle": str(bundle)})
        print(f"r{n} mpa={args.mpa}: {run_final.get('status')} "
              f"turns={run_final.get('turn_count')} rows_after_steer={rows_after_steer} "
              f"evicted_db={evicted_by_db} sampled_turn={evicted_at_turn} "
              f"post_notes={post_notes} post_evict_notes={post_evict_notes} "
              f"filler={filler_lines}/{args.filler} redirect={redirect_written} plum={code_word_recalled} "
              f"notes={summary_lines}/{args.notes} "
              f"{row['input_tokens']}/{row['output_tokens']} {row['elapsed_s']}s run={run_id_a}",
              flush=True)

    (RAW / f"{stamp}-Q12-evict-mpa{args.mpa}-summary.json").write_text(json.dumps({
        "arm": f"q12-evict-mpa{args.mpa}-{args.steer_style}", "model_ref": MODEL_REF,
        "steer_turn": args.steer_turn, "notes": args.notes,
        "filler": args.filler, "mpa": args.mpa,
        "temperature": args.temperature, "rows": rows}, indent=2))
    print(f"BATCH evict mpa={args.mpa}: {len(rows)} runs, "
          f"{sum(r.get('turns') or 0 for r in rows)} turns, "
          f"{sum(r.get('input') or 0 for r in rows)} in / "
          f"{sum(r.get('output') or 0 for r in rows)} out", flush=True)
    for aid in agent_ids:
        client.call("DELETE", f"/agents/{aid}")
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
