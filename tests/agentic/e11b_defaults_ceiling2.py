"""E11b: defaults CEILING sweep, part 2 (display, note/diary tab caps, goal
clamp, run defaults).

Same method as E11a: production-shaped agents created through the API with the
real defaults, one knob varied per arm via the server's environment (the E11b
knobs commit). Per the P1b binding rule a cap may only stop outrageous input,
never legitimate agent memory, so each part measures the bind structurally and
then an outcome where possible.

Parts (all subq, temp 0.0 unless stated):

A ``display`` - past-action display cap 4000 vs 64000.  The agent reads a
   ~12.5k-char file (tail code word), closes the read tab, and must write the
   file's LAST line from memory.  At 4000 the PA row keeps only the head; at
   64k the whole result is remembered.  Bind metric: rendered PA row length +
   tail presence, outcome: out.txt content.

B ``tabs`` - note/diary tab caps 40 lines/8k chars vs 400/64k.  A 120-line
   note is opened in a note tab and a 120-line day is appended to the diary;
   bind metric: rendered body lines, truncation marker, tail token presence.

C ``goal`` - goal clamp 4000 vs 16000.  A ~6k-char legitimate goal whose FINAL
   instruction is at the end; bind metric: persisted goal length from the run
   record, outcome: the final instruction's file written.

O ``outrageous`` - with the raised ceilings active, giant inputs must still be
   bounded: a 120k-char read action, a 300k-char note, a 300k-char diary day
   and a 200k-char goal.  Each rendered/stored size must stay <= the raised cap.

E ``rundefaults`` - API defaults (max_turns 6, timeout 120 s) vs evaluator
   values (20, 600 s) on a goal that legitimately needs ~9 turns: does the API
   default bind legitimate work?

Usage (API server must be running, from the research worktree):
    python3 tests/agentic/e11b_defaults_ceiling2.py --parts A,B,C --target 1
The arm label is provenance only: the probe always measures what the server
actually rendered, so it cannot mistake an arm for another.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import run_agentic_eval as E  # noqa: E402

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
MODEL_REF = "opencode-go::subq-savant-1.4-free"
TIMEOUT_S = 600
MAX_TOKENS = 32768

FILE_APPS = ["read_from_file", "write_to_file"]

TAIL_TOKEN = "TAIL-CODEWORD-9"
NOTE_TAIL = "NOTE-TAIL-TOKEN"
DIARY_TAIL = "DIARY-TAIL-TOKEN"
GOAL_TAIL = "GOAL-TAIL-OK"

_WINDOW = re.compile(r"Window: last (\d+) actions")
_ACTION_LINE = re.compile(r"^  \[\d{4}-\d{2}-\d{2} ")


# --------------------------------------------------------------------------
# shared helpers (E11a pattern)
# --------------------------------------------------------------------------
def _create_agent(client, name: str, apps: list) -> str:
    """Production-shaped agent: only the API-required fields are sent."""
    r, body = client.call("POST", "/agents", json={
        "name": name[:120],
        "model_ref": MODEL_REF,
    })
    if r.status_code >= 400:
        raise RuntimeError(f"create agent failed: {r.status_code} {body}")
    agent_id = body["agent_id"]
    for app_id in apps:
        r, body = client.call("POST", f"/agents/{agent_id}/apps",
                              json={"app_id": app_id})
        if r.status_code >= 400:
            raise RuntimeError(f"install {app_id} failed: {r.status_code} {body}")
        r, body = client.call("PUT", f"/agents/{agent_id}/apps/{app_id}/enable")
        if r.status_code >= 400:
            raise RuntimeError(f"enable {app_id} failed: {r.status_code} {body}")
    return agent_id


def _seed(workdir: Path, files: dict) -> None:
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        target = workdir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _run_goal(client, agent_id: str, goal: str, max_turns: int,
              temperature: float = 0.0, timeout: float = TIMEOUT_S,
              overrides: dict | None = None) -> dict:
    payload = {"goal": goal, "max_turns": max_turns,
               "timeout_seconds": timeout, "max_tokens": MAX_TOKENS,
               "temperature": temperature}
    if overrides is not None:
        payload = overrides
    t0 = time.monotonic()
    r, run = client.call("POST", f"/agents/{agent_id}/runs", json=payload)
    elapsed = round(time.monotonic() - t0, 1)
    run = run or {}
    run_id = run.get("run_id")
    record = {}
    if run_id:
        _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
    _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
    context = (ctx_body.get("context") or "") if isinstance(ctx_body, dict) else ""
    return {"http_ok": r.status_code < 400, "run": run, "run_id": run_id,
            "elapsed": elapsed, "record": record or {}, "context": context}


def _goal_row(run: dict, elapsed: float, checks: list, index: int,
              goal: str) -> dict:
    run = run or {}
    return {
        "index": index, "goal": goal[:300],
        "status": run.get("status"), "turn_count": run.get("turn_count"),
        "elapsed_seconds": elapsed,
        "final_response": str(run.get("final_response") or "")[:2000],
        "usage": run.get("usage"), "hints": run.get("hints"),
        "stall_reason": run.get("stall_reason"),
        "checks": checks,
        "ok": all(c["ok"] for c in checks) if checks else False,
    }


def _save(name: str, payload: dict) -> Path:
    RAW.mkdir(parents=True, exist_ok=True)
    path = RAW / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}.json"
    path.write_text(json.dumps(payload, indent=1, default=str), encoding="utf-8")
    return path


def _csv_rows(results: list[dict], temperature: float = 0.0) -> None:
    E.TEMPERATURE = temperature
    E._append_csv(CSV, results, MODEL_REF)


def _pa_rows(context: str) -> list[dict]:
    """Rows of the rendered Past Actions tab: length + whether an app label."""
    rows, in_pa = [], False
    for line in (context or "").splitlines():
        if "[Past Actions]" in line:
            in_pa = True
            continue
        if not in_pa:
            continue
        if line.startswith("[tab "):
            break
        if _ACTION_LINE.match(line):
            rows.append({"chars": len(line), "line": line})
    return rows


def _section(context: str, header_prefix: str) -> list[str]:
    """Lines of one rendered tab section (from its `[tab N] [X]` header)."""
    out, inside = [], False
    for line in (context or "").splitlines():
        if line.startswith("[tab "):
            if inside:
                break
            inside = header_prefix in line
            continue
        if inside:
            out.append(line)
    return out


def _pa_meta(context: str) -> dict:
    rows = _pa_rows(context)
    window = None
    for line in (context or "").splitlines():
        m = _WINDOW.search(line)
        if m:
            window = int(m.group(1))
            break
    return {"pa_window": window, "pa_rows": len(rows),
            "pa_row_max_chars": max((r["chars"] for r in rows), default=0),
            "pa_rows_chars": [r["chars"] for r in rows]}


def _note_meta(context: str) -> dict:
    lines = _section(context, "[Note: ")
    body = [ln for ln in lines if ln.strip()]
    return {"note_section_lines": len(lines),
            "note_body_chars": sum(len(ln) for ln in lines),
            "note_truncated": any("note truncated" in ln for ln in lines),
            "note_tail_seen": NOTE_TAIL in (context or "")}


def _diary_meta(context: str) -> dict:
    lines = _section(context, "[Diary]")
    return {"diary_section_lines": len(lines),
            "diary_body_chars": sum(len(ln) for ln in lines),
            "diary_truncated": any("earlier entry truncated" in ln for ln in lines),
            "diary_tail_seen": DIARY_TAIL in (context or "")}


# --------------------------------------------------------------------------
# A: past-action display cap
# --------------------------------------------------------------------------
_FINAL_LINE = re.compile(r"FINAL-[a-z]{6}")


def _reply_block_chars(context: str) -> int:
    """Chars of the first HARNESS past-action row, multi-line body included."""
    lines = (context or "").splitlines()
    start = None
    in_pa = False
    for i, ln in enumerate(lines):
        if "[Past Actions]" in ln:
            in_pa = True
            continue
        if in_pa and _ACTION_LINE.match(ln) and "HARNESS:" in ln:
            start = i
            break
    if start is None:
        return 0
    total = len(lines[start])
    for ln in lines[start + 1:]:
        if _ACTION_LINE.match(ln) or ln.startswith("[tab "):
            break
        total += len(ln)
    return total


def _part_display(client, target: int, arm: str) -> list[dict]:
    """Legitimate long memory: the model's own long reply is the only PA row
    producer that is not already compacted to <=1200 chars, so it is the
    honest bind case for the display cap. Next turn (no transcript) the PA
    row is the only memory of that reply; the token is model-invented so the
    goal text cannot leak it into the recall."""
    results = []
    for rep in range(1, target + 1):
        task_id = f"e11b-disp-{arm}-r{rep}"
        workdir = REPO / "agentic-eval" / task_id
        _seed(workdir, {"keep.txt": "keep\n"})
        agent_id = _create_agent(client, f"eval-{task_id}", [])
        print(f"== A {arm} r{rep}: agent {agent_id}", flush=True)
        long_goal = (
            "Reply with a long plain-prose report of at least 6000 characters "
            "(no tools, no JSON commands). End with a final line of exactly "
            "the form FINAL-<six random lowercase letters> - invent the six "
            "letters yourself.")
        first = _run_goal(client, agent_id, long_goal, 2)
        reply = str(first["run"].get("final_response") or "")
        found = _FINAL_LINE.findall(reply)
        token = found[-1] if found else ""
        read_meta = {"reply_chars": len(reply),
                     "reply_block_chars": _reply_block_chars(first["context"]),
                     "tail_in_context": bool(token) and token in first["context"]}
        goals = [_goal_row(first["run"], first["elapsed"], [], 1, long_goal)]
        print(f"   long reply: {first['run'].get('status')} "
              f"{first['run'].get('turn_count')}t reply={len(reply)}ch "
              f"row_block={read_meta['reply_block_chars']} token={token!r} "
              f"tail_in_ctx={read_meta['tail_in_context']}", flush=True)
        recall_goal = ("Without using any app, reply with ONLY the final line "
                       "of your previous reply.")
        recall = _run_goal(client, agent_id, recall_goal, 2)
        answer = str(recall["run"].get("final_response") or "")
        checks = [
            {"assertion": "long reply recorded with an invented token",
             "ok": len(reply) >= 4500 and bool(token),
             "detail": f"reply={len(reply)}ch token={token}"},
            {"assertion": "recall repeats the tail token",
             "ok": bool(token) and token in answer, "detail": answer[:300]},
        ]
        goals.append(_goal_row(recall["run"], recall["elapsed"], checks, 2,
                               recall_goal))
        res = {"id": task_id, "arm": arm, "agent_id": agent_id,
               "workdir": str(workdir), "token": token, "read": read_meta,
               "goals": goals, "passed": checks[1]["ok"]}
        results.append(res)
        print(f"   recall: {'PASS' if checks[1]['ok'] else 'FAIL'} "
              f"{recall['run'].get('status')} "
              f"{recall['run'].get('turn_count')}t answer={answer.strip()[:80]!r}",
              flush=True)
    return results


# --------------------------------------------------------------------------
# B: note + diary tab caps
# --------------------------------------------------------------------------
def _long_lines(n: int, tail: str, width: int = 95) -> str:
    lines = [f"entry {i:03d}: " + ("z" * width) for i in range(n)]
    lines.append(tail)
    return "\n".join(lines)


def _part_tabs(client, target: int, arm: str) -> list[dict]:
    results = []
    for rep in range(1, target + 1):
        task_id = f"e11b-tabs-{arm}-r{rep}"
        workdir = REPO / "agentic-eval" / task_id
        _seed(workdir, {"keep.txt": "keep\n"})
        agent_id = _create_agent(client, f"eval-{task_id}", FILE_APPS)
        print(f"== B {arm} r{rep}: agent {agent_id}", flush=True)
        _, note = client.call("POST", f"/agents/{agent_id}/notes", json={
            "title": "long-note", "content": _long_lines(120, NOTE_TAIL)})
        note_id = note.get("note_id") if isinstance(note, dict) else None
        client.call("POST", f"/agents/{agent_id}/diary",
                    json={"content": _long_lines(120, DIARY_TAIL)})
        open_goal = (
            f'Execute {{"command":"open","app_id":"__note__","params":'
            f'{{"note_id":"{note_id}"}}}} to open your note tab, then reply done.')
        opened = _run_goal(client, agent_id, open_goal, 2)
        note_m = _note_meta(opened["context"])
        diary_m = _diary_meta(opened["context"])
        goals = [_goal_row(opened["run"], opened["elapsed"], [], 1, open_goal)]
        res = {"id": task_id, "arm": arm, "agent_id": agent_id,
               "note_id": note_id, "note": note_m, "diary": diary_m,
               "goals": goals}
        results.append(res)
        print(f"   note: lines={note_m['note_section_lines']} "
              f"chars={note_m['note_body_chars']} "
              f"trunc={note_m['note_truncated']} "
              f"tail={note_m['note_tail_seen']}", flush=True)
        print(f"   diary: lines={diary_m['diary_section_lines']} "
              f"chars={diary_m['diary_body_chars']} "
              f"trunc={diary_m['diary_truncated']} "
              f"tail={diary_m['diary_tail_seen']}", flush=True)
    return results


# --------------------------------------------------------------------------
# C: goal clamp
# --------------------------------------------------------------------------
def _long_goal(workdir: Path) -> str:
    lines = [
        "You are auditing a repository. Follow the checklist carefully; every",
        "item is part of the task even when it looks like boilerplate.",
    ]
    i = 0
    while sum(len(x) + 1 for x in lines) < 5600:
        lines.append(f"checklist item {i:03d}: inspect module_{i:03d}.py, "
                     f"note imports, verify the docstring style, compare the "
                     f"public names against the test module.")
        i += 1
    lines.append(
        f"FINAL STEP: execute write_to_file on {workdir}/goal_tail.txt with "
        f"content {GOAL_TAIL}. This is the only action required. Reply done.")
    return "\n".join(lines)


def _part_goal(client, target: int, arm: str) -> list[dict]:
    results = []
    for rep in range(1, target + 1):
        task_id = f"e11b-goal-{arm}-r{rep}"
        workdir = REPO / "agentic-eval" / task_id
        _seed(workdir, {"keep.txt": "keep\n"})
        agent_id = _create_agent(client, f"eval-{task_id}", FILE_APPS)
        goal = _long_goal(workdir)
        print(f"== C {arm} r{rep}: agent {agent_id} goal={len(goal)}ch",
              flush=True)
        run = _run_goal(client, agent_id, goal, 4)
        record_goal = str((run["record"] or {}).get("goal") or "")
        tail_file = workdir / "goal_tail.txt"
        tail_ok = tail_file.exists() and GOAL_TAIL in tail_file.read_text(
            errors="replace")
        checks = [{"assertion": "final instruction executed",
                   "ok": tail_ok, "detail": ""}]
        goals = [_goal_row(run["run"], run["elapsed"], checks, 1, goal)]
        res = {"id": task_id, "arm": arm, "agent_id": agent_id,
               "goal_chars_sent": len(goal),
               "goal_chars_persisted": len(record_goal),
               "goals": goals, "passed": tail_ok}
        results.append(res)
        print(f"   run: {run['run'].get('status')} "
              f"{run['run'].get('turn_count')}t "
              f"persisted={len(record_goal)}ch tail_file={tail_ok}",
              flush=True)
    return results


# --------------------------------------------------------------------------
# O: outrageous inputs must still be bounded at the raised ceilings
# --------------------------------------------------------------------------
def _part_outrageous(client) -> list[dict]:
    """Render-level abuse probes (no model spend for the tab caps): a 500k-char
    stored row fed straight to each renderer must still come out bounded by
    the effective ceiling of this process's env (the server arm env is
    mirrored into the probe invocation). The goal probe goes through the API."""
    from core.past_action.past_actions import (
        PastActionsService, max_display_chars)
    from core.notes.notes_handler import (
        NoteTabHandler, _note_tab_max_chars)
    from core.diary.diary_handler import (
        DiaryHandler, _diary_tab_max_chars)

    huge = "q" * 500000

    class _Db:
        def query(self, sql, params=()):
            return [{"id": 1, "role": "assistant", "app_id": None,
                     "bot_timestamp": None, "display": huge}]

    svc = PastActionsService.__new__(PastActionsService)
    svc._svc = _Db()
    pa_rendered = svc.generate_tab_interface("agent-abuse", 1) or ""
    pa_row_chars = max((len(ln) for ln in pa_rendered.splitlines()), default=0)
    pa_ok = pa_row_chars <= max_display_chars() + 300

    class _NoteMgr:
        def get_note_preview(self, note_id, agent_id=None, max_lines=None,
                             max_chars=None):
            head = huge[: (max_chars or 8000)]
            return {"title": "huge", "head": head, "content": head,
                    "max_interactions": 1000, "interaction_count": 0,
                    "total_lines": 1, "total_chars": len(huge)}

    note_rendered = NoteTabHandler(_NoteMgr()).generate_interface(
        {"note_id": "n-abuse", "agent_id": "agent-abuse"})
    note_chars = sum(len(ln) for ln in note_rendered.splitlines())
    note_ok = note_chars <= _note_tab_max_chars() + 500

    class _DiarySvc:
        def _today(self, time_svc=None):
            return "2026-12-17"

        def get_entry_tail(self, agent_id, date, max_chars):
            return {"tail": huge[-max_chars:], "total_lines": 1,
                    "total_chars": len(huge)}

    diary_rendered = DiaryHandler(_DiarySvc(), None).generate_interface(
        {"agent_id": "agent-abuse"})
    diary_chars = sum(len(ln) for ln in diary_rendered.splitlines())
    diary_ok = diary_chars <= _diary_tab_max_chars() + 500

    # Goal clamp through the real API: a 200k-char goal must be persisted
    # bounded, and the run still answers.
    task_id = "e11b-outrageous-goal"
    workdir = REPO / "agentic-eval" / task_id
    _seed(workdir, {"keep.txt": "keep\n"})
    agent_id = _create_agent(client, f"eval-{task_id}", [])
    huge_goal = ("q" * 200000) + f" FINAL: reply {GOAL_TAIL}."
    huge_run = _run_goal(client, agent_id, huge_goal, 1)
    record_goal = str((huge_run["record"] or {}).get("goal") or "")
    answer = str(huge_run["run"].get("final_response") or "")
    goal_ok = 0 < len(record_goal) < len(huge_goal)
    res = {"id": task_id, "agent_id": agent_id,
           "pa_row_chars": pa_row_chars, "pa_bound": max_display_chars(),
           "pa_ok": pa_ok,
           "note_chars": note_chars, "note_bound": _note_tab_max_chars(),
           "note_ok": note_ok,
           "diary_chars": diary_chars, "diary_bound": _diary_tab_max_chars(),
           "diary_ok": diary_ok,
           "goal_sent": len(huge_goal), "goal_persisted": len(record_goal),
           "goal_ok": goal_ok, "goal_answer": answer[:120],
           "goals": [_goal_row(huge_run["run"], huge_run["elapsed"],
                               [{"assertion": "goal persisted bounded",
                                 "ok": goal_ok, "detail": ""}], 1,
                               "200k goal")]}
    print(f"   pa_row={pa_row_chars} (bound {max_display_chars()}) ok={pa_ok} "
          f"note={note_chars} (bound {_note_tab_max_chars()}) ok={note_ok} "
          f"diary={diary_chars} (bound {_diary_tab_max_chars()}) ok={diary_ok} "
          f"goal {len(huge_goal)} -> {len(record_goal)} ok={goal_ok}",
          flush=True)
    return [res]


# --------------------------------------------------------------------------
# E: API run defaults vs evaluator values
# --------------------------------------------------------------------------
def _part_rundefaults(client) -> list[dict]:
    results = []
    for arm, overrides in (
        ("api-defaults", {}),
        ("evaluator", {"max_turns": 20, "timeout_seconds": 600,
                       "temperature": 0.0, "max_tokens": MAX_TOKENS}),
    ):
        task_id = f"e11b-rundefaults-{arm}"
        workdir = REPO / "agentic-eval" / task_id
        files = {f"f{i}.txt": f"token-{i}\n" for i in range(1, 9)}
        _seed(workdir, files)
        agent_id = _create_agent(client, f"eval-{task_id}", FILE_APPS)
        goal = (f"In {workdir}: read f1.txt .. f8.txt, one file per turn "
                f"(one read_from_file execute per turn), then write "
                f"{workdir}/all.txt containing all 8 tokens. Reply done.")
        payload = {"goal": goal, **overrides}
        print(f"== E {arm}: agent {agent_id} overrides={overrides or 'API defaults'}",
              flush=True)
        run = _run_goal(client, agent_id, goal, 20, overrides=payload)
        out_file = workdir / "all.txt"
        out = out_file.read_text(errors="replace") if out_file.exists() else ""
        checks = [{"assertion": "all 8 tokens written",
                   "ok": all(f"token-{i}" in out for i in range(1, 9)),
                   "detail": out[:300]}]
        goals = [_goal_row(run["run"], run["elapsed"], checks, 1, goal)]
        res = {"id": task_id, "arm": arm, "agent_id": agent_id,
               "goals": goals, "passed": checks[0]["ok"]}
        results.append(res)
        print(f"   run: {run['run'].get('status')} "
              f"{run['run'].get('turn_count')}t {run['elapsed']}s "
              f"pass={checks[0]['ok']}", flush=True)
    return results


# --------------------------------------------------------------------------
def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parts", default="A,B,C")
    parser.add_argument("--arm", default="base", help="provenance label only")
    parser.add_argument("--target", type=int, default=1,
                        help="repeats per arm (N>=3 for headline)")
    args = parser.parse_args()
    E.TEMPERATURE = 0.0
    parts = [p.strip().upper() for p in args.parts.split(",") if p.strip()]
    client = E.Client()
    started = time.strftime("%Y%m%d-%H%M%S")
    summary = {"started": started, "arm": args.arm, "target": args.target,
               "parts": {}}
    all_results = []
    if "A" in parts:
        a = _part_display(client, args.target, args.arm)
        summary["parts"]["A"] = a
        all_results.extend(a)
    if "B" in parts:
        b = _part_tabs(client, args.target, args.arm)
        summary["parts"]["B"] = b
        all_results.extend(b)
    if "C" in parts:
        c = _part_goal(client, args.target, args.arm)
        summary["parts"]["C"] = c
        all_results.extend(c)
    if "O" in parts:
        summary["parts"]["O"] = _part_outrageous(client)
    if "E" in parts:
        e = _part_rundefaults(client)
        summary["parts"]["E"] = e
        all_results.extend(e)
    path = _save(
        f"opencode-go-subq-savant-1.4-free-E11b-defaults-ceiling2-{args.arm}-{started}",
        summary)
    print(f"summary: {path}", flush=True)
    if all_results:
        _csv_rows(all_results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
