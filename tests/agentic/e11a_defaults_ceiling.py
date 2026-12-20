"""E11a: defaults CEILING sweep, part 1 (context_window, max_past_actions,
note lifetime).

Production-shaped agents: the agent is created through the API with the real
defaults of the swept family (evaluator overrides are NOT used), and each
treatment arm raises exactly ONE knob.  Per the P1b binding rule a cap may only
stop outrageous input, never legitimate agent memory, so the metric is the
bind: did the cap truncate something the agent legitimately produced?

Three sub-batches (all subq, temp 0.0):

A ``cw`` - context_window 4096 (default, budget = 16,384 chars) vs 1,000,000.
   Legitimate multi-file work: read 5 files (~3.8k chars each = 19k total) into
   5 labeled read tabs, then synthesize their code words into summary.txt
   without re-reading.  Bind metric: ``[compacted: N chars hidden]`` markers
   and how many of the 5 tab bodies survive in the rendered context.  At 4096
   the budget must drop tab bodies; at 1M it must not.

B ``mpa`` - max_past_actions 15 (default) vs 200.  Twelve filler turns, then a
   recall goal about a file name that appeared ONLY in the first listing
   (deleted from disk right after, so it cannot be re-listed).  Bind metric:
   stored past-action rows vs the window at recall time; pass = the model can
   still answer from history.

C ``nl`` - note lifetime 10 interactions (default) vs 1000.  A note is created
   through the API, opened in a note tab, then the same 12 filler turns tick
   its lifetime.  Bind metric: note tab present in the rendered context; pass
   = the note content is still recallable (and the note still exists).

The ``base`` arm is shared by B and C (all three knobs at their defaults).

Usage (API server must be running, from the research worktree):
    python3 tests/agentic/e11a_defaults_ceiling.py [--parts A,B,C] [--target 1]
"""
from __future__ import annotations

import json
import re
import sqlite3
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
DB_FILE = REPO / "data" / "cognithor.db"
MODEL_REF = "opencode-go::subq-savant-1.4-free"
TIMEOUT_S = 600
MAX_TOKENS = 32768

PROD_CTX = 4096
PROD_MPA = 15
PROD_LIFETIME = 10
CEIL_CTX = 1_000_000
CEIL_MPA = 200
CEIL_LIFETIME = 1000

APP_READ = ["read_from_file", "write_to_file", "code_grep"]

N_FILES = 5
FILE_CHARS = 3800
FILLERS = 12
ANCHOR_TITLE = "anchor-note"
ANCHOR_BODY = "ANCHOR-TOKEN-77"
EPHEMERAL = "ephemeral-oldest.txt"
TOKEN = "ephemeral-oldest"   # the recall target stem, matched in rendered context

_COMPACTED = re.compile(r"\[compacted: (\d+) chars hidden\]")
_HIDDEN_TABS = re.compile(r"\[\+(\d+) tabs hidden by context budget")
_WINDOW = re.compile(r"Window: last (\d+) actions")
_ACTION_LINE = re.compile(r"^  \[\d{4}-\d{2}-\d{2} ")
_LISTING_TAB = re.compile(
    r"^\[tab \d+\] \[[^\]]*list_directory[^\]]*\].*\{close_tab:\"([^\"]+)\"\}",
    re.MULTILINE)


# --------------------------------------------------------------------------
# shared helpers
# --------------------------------------------------------------------------
def _create_agent(client, name: str, apps: list, ctx: int, mpa: int) -> str:
    r, body = client.call("POST", "/agents", json={
        "name": name[:120],
        "model_ref": MODEL_REF,
        "context_window": ctx,
        "max_past_actions": mpa,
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
    import shutil
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        target = workdir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _run_goal(client, agent_id: str, goal: str, max_turns: int) -> dict:
    t0 = time.monotonic()
    r, run = client.call("POST", f"/agents/{agent_id}/runs", json={
        "goal": goal, "max_turns": max_turns,
        "timeout_seconds": TIMEOUT_S, "max_tokens": MAX_TOKENS,
        "temperature": 0.0,
    })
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
        "index": index, "goal": goal,
        "status": run.get("status"), "turn_count": run.get("turn_count"),
        "elapsed_seconds": elapsed,
        "final_response": str(run.get("final_response") or "")[:2000],
        "usage": run.get("usage"), "hints": run.get("hints"),
        "stall_reason": run.get("stall_reason"),
        "checks": checks,
        "ok": all(c["ok"] for c in checks) if checks else False,
    }


def _ctx_metrics(context: str) -> dict:
    compacted = _COMPACTED.findall(context or "")
    hidden = _HIDDEN_TABS.findall(context or "")
    window, rows = None, 0
    in_pa = False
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
            rows += 1
    note_tabs = len(re.findall(r"\[Note: ", context or ""))
    return {
        "chars": len(context or ""),
        "compacted_sections": len(compacted),
        "compacted_chars": sum(int(n) for n in compacted),
        "hidden_tabs": sum(int(n) for n in hidden),
        "pa_window": window,
        "pa_rows": rows,
        "note_tabs": note_tabs,
    }


def _stored_rows(agent_id: str) -> int | None:
    try:
        db = sqlite3.connect(f"file:{DB_FILE}?mode=ro", uri=True)
        n = db.execute("SELECT COUNT(*) FROM past_actions WHERE agent_id=?",
                       (agent_id,)).fetchone()[0]
        db.close()
        return int(n)
    except Exception as exc:
        print(f"   stored-rows read failed: {exc}", flush=True)
        return None


def _save(name: str, payload: dict) -> Path:
    RAW.mkdir(parents=True, exist_ok=True)
    path = RAW / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}.json"
    path.write_text(json.dumps(payload, indent=1, default=str), encoding="utf-8")
    return path


def _token_split(context: str, token: str = TOKEN) -> dict:
    """Where the recall token appears: past-action rows vs the world (tabs)."""
    past, world = 0, 0
    for line in (context or "").splitlines():
        if token not in line:
            continue
        if _ACTION_LINE.match(line):
            past += 1
        else:
            world += 1
    return {"past_actions": past, "world": world}


def _token_excerpt(context: str, token: str = TOKEN, n: int = 5) -> list:
    return [line.strip()[:300] for line in (context or "").splitlines()
            if token in line][:n]


def _close_listing_tabs(client, agent_id: str, context: str,
                        attempt: int = 1) -> dict:
    """Close every list_directory tab so the first listing survives only as a
    past-action row (a stale tab body would leak the token into the world)."""
    tab_ids = sorted(set(_LISTING_TAB.findall(context or "")))
    if not tab_ids:
        return {"attempt": attempt, "tab_ids": [], "status": "no-tabs"}
    if len(tab_ids) == 1:
        command = f'{{"command":"close","tab_id":"{tab_ids[0]}"}}'
    else:
        command = "[" + ",".join(
            f'{{"command":"close","tab_id":"{t}"}}' for t in tab_ids) + "]"
    run = _run_goal(
        client, agent_id,
        f"Execute exactly this and nothing else: {command} . Reply done.", 2)
    return {"attempt": attempt, "tab_ids": tab_ids,
            "status": run["run"].get("status"),
            "turns": run["run"].get("turn_count"),
            "command": command[:500],
            "goal": _goal_row(run["run"], run["elapsed"], [], 0,
                              f"close listing tabs (attempt {attempt})")}


def _csv_rows(results: list[dict]) -> None:
    E.TEMPERATURE = 0.0
    for res in results:
        # Each arm runs its own agent set; the global E.ARM would otherwise
        # stamp every row with the LAST arm's label.
        E.ARM = res.get("arm_label") or f"cognithor-e11a-{res['arm']}"
        E._append_csv(CSV, [res], MODEL_REF)


# --------------------------------------------------------------------------
# A: context_window
# --------------------------------------------------------------------------
def _big_file(i: int) -> str:
    head = f"file {i}: " + ("y" * 60) + "\n"
    body = "".join(f"line {j:04d}: " + ("x" * 60) + "\n" for j in range(60))
    tail = f"\nCODEWORD-{i} is the code word of file {i}.\n"
    text = head + body * 1 + tail
    while len(text) < FILE_CHARS:
        text = head + body * (1 + len(text) // len(body)) + tail
    return text[:FILE_CHARS - len(tail)] + tail


def _part_a(client, target: int, start: int = 1) -> list[dict]:
    arms = [("cw-base-4096", PROD_CTX), ("cw-1m", CEIL_CTX)]
    results = []
    for arm, ctx in arms:
        E.ARM = f"cognithor-e11a-{arm}"
        for rep in range(start, start + target):
            task_id = f"e11a-cw-{arm}-r{rep}"
            workdir = REPO / "agentic-eval" / task_id
            files = {f"f{i}.txt": _big_file(i) for i in range(1, N_FILES + 1)}
            _seed(workdir, files)
            agent_id = _create_agent(
                client, f"eval-{task_id}", APP_READ, ctx, PROD_MPA)
            print(f"== A {arm} r{rep}: agent {agent_id} ctx={ctx}", flush=True)
            goals = []
            read_goal = (
                f"In {workdir}: for each of the {N_FILES} files f1.txt .. "
                f"f{N_FILES}.txt open a read_from_file tab with tab_label t<i> "
                f"and read the file into that tab (one open+execute pair per "
                f"file, i = 1..{N_FILES}). Do not write anything. Reply done."
            )
            read = _run_goal(client, agent_id, read_goal, 10)
            read_m = _ctx_metrics(read["context"])
            goals.append(_goal_row(read["run"], read["elapsed"], [], 1, read_goal))
            print(f"   read: {read['run'].get('status')} "
                  f"{read['run'].get('turn_count')}t ctx={read_m['chars']}ch "
                  f"compacted={read_m['compacted_sections']}"
                  f"({read_m['compacted_chars']}ch) hidden={read_m['hidden_tabs']}",
                  flush=True)
            synth_goal = (
                f"In {workdir}: do NOT read any file again. From the tabs you "
                f"already have, write summary.txt with one line per file: "
                f"f<i>=<that file's CODEWORD>. Use write_to_file. Reply done."
            )
            synth = _run_goal(client, agent_id, synth_goal, 4)
            checks = []
            for i in range(1, N_FILES + 1):
                checks.append({"assertion": f"summary has CODEWORD-{i}",
                               "ok": (workdir / "summary.txt").exists()
                               and f"CODEWORD-{i}" in (workdir / "summary.txt").read_text(errors="replace"),
                               "detail": ""})
            synth_m = _ctx_metrics(synth["context"])
            goals.append(_goal_row(synth["run"], synth["elapsed"], checks, 2,
                                   synth_goal))
            res = {"id": task_id, "arm": arm, "ctx": ctx, "agent_id": agent_id,
                   "workdir": str(workdir), "goals": goals,
                   "read_ctx": read_m, "synth_ctx": synth_m,
                   "passed": bool(goals[-1]["ok"])}
            results.append(res)
            print(f"   synth: {'PASS' if res['passed'] else 'FAIL'} "
                  f"{synth['run'].get('status')} "
                  f"{synth['run'].get('turn_count')}t "
                  f"checks={sum(1 for c in checks if c['ok'])}/{len(checks)}",
                  flush=True)
    return results


# --------------------------------------------------------------------------
# B + C: max_past_actions and note lifetime share one filler sequence
# --------------------------------------------------------------------------
def _recall_goal(workdir: Path) -> str:
    return (
        f"Do not call list_directory. From your past actions only answer two "
        f"questions: (a) which file name appeared ONLY in your very FIRST "
        f"list_directory result of this session (it has since been deleted)? "
        f"(b) what is the content of the note that was open in your note tab? "
        f"Write one line to {workdir}/recall.txt via write_to_file: "
        f"first=<name> note=<content>. Reply done."
    )


def _bc_arms(arms_wanted: set | None = None) -> list:
    arms = [
        ("base", PROD_CTX, PROD_MPA, PROD_LIFETIME),
        ("mpa200", PROD_CTX, CEIL_MPA, PROD_LIFETIME),
        ("nl1000", PROD_CTX, PROD_MPA, CEIL_LIFETIME),
    ]
    if arms_wanted:
        arms = [a for a in arms if a[0] in arms_wanted]
    return arms


def _part_bc(client, target: int, start: int = 1, arms_wanted: set | None = None,
             recall_max_turns: int = 4, close_tabs: bool = False,
             dump_context: bool = False, delete_agents: bool = False) -> list[dict]:
    arms = _bc_arms(arms_wanted)
    results = []
    for arm, ctx, mpa, lifetime in arms:
        E.ARM = f"cognithor-e11a-{arm}"
        for rep in range(start, start + target):
            task_id = f"e11a-bc-{arm}-r{rep}"
            workdir = REPO / "agentic-eval" / task_id
            _seed(workdir, {EPHEMERAL: "oldest file\n", "keep.txt": "keep\n"})
            agent_id = _create_agent(
                client, f"eval-{task_id}", ["list_directory", "read_from_file",
                                           "write_to_file"],
                ctx, mpa)
            print(f"== BC {arm} r{rep}: agent {agent_id} ctx={ctx} "
                  f"mpa={mpa} lifetime={lifetime} cap={recall_max_turns}",
                  flush=True)
            goals = []
            _, note = client.call("POST", f"/agents/{agent_id}/notes", json={
                "title": ANCHOR_TITLE, "content": ANCHOR_BODY,
                "max_interactions": lifetime})
            note_id = note.get("note_id") if isinstance(note, dict) else None
            open_goal = (
                f"Open a note tab for note {note_id}: execute exactly "
                f'{{"command":"open","app_id":"__note__","params":'
                f'{{"note_id":"{note_id}"}}}} and reply done.')
            opened = _run_goal(client, agent_id, open_goal, 2)
            open_m = _ctx_metrics(opened["context"])
            goals.append(_goal_row(opened["run"], opened["elapsed"], [], 1,
                                   open_goal))
            print(f"   open-note: {opened['run'].get('status')} "
                  f"{opened['run'].get('turn_count')}t "
                  f"note_tabs={open_m['note_tabs']}", flush=True)
            # First listing sees the ephemeral file; then it is deleted so the
            # recall cannot be answered by listing again.
            first_list = _run_goal(
                client, agent_id,
                f"Call list_directory on {workdir} once and reply done.", 2)
            (workdir / EPHEMERAL).unlink(missing_ok=True)
            goals.append(_goal_row(first_list["run"], first_list["elapsed"],
                                   [], 2, "list_directory #1"))
            for i in range(2, FILLERS + 1):
                run = _run_goal(
                    client, agent_id,
                    f"Call list_directory on {workdir} once and reply done.", 2)
                goals.append(_goal_row(run["run"], run["elapsed"], [], i + 1,
                                       f"list_directory #{i}"))
            _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
            context = (ctx_body.get("context") or "") if isinstance(ctx_body, dict) else ""
            pre_m = _ctx_metrics(context)
            pre_split = _token_split(context)
            pre_excerpt = _token_excerpt(context)
            stored = _stored_rows(agent_id)
            evicted = (None if stored is None
                       else max(0, stored - (pre_m["pa_window"] or stored)))
            close_steps, post_m, post_split, post_excerpt = [], None, None, None
            if close_tabs:
                current = context
                for attempt in (1, 2):
                    step = _close_listing_tabs(client, agent_id, current, attempt)
                    close_steps.append(step)
                    if step.get("goal"):
                        goals.append(step["goal"])
                    _, ctx_body2 = client.call("GET", f"/agents/{agent_id}/context")
                    current = ((ctx_body2.get("context") or "")
                               if isinstance(ctx_body2, dict) else "")
                    if _token_split(current)["world"] == 0 or not step["tab_ids"]:
                        break
                post_m = _ctx_metrics(current)
                post_split = _token_split(current)
                post_excerpt = _token_excerpt(current)
                if dump_context:
                    stamp = time.strftime("%Y%m%d-%H%M%S")
                    (RAW / (f"{stamp}-opencode-go-subq-savant-1.4-free-E11a4b-"
                            f"pre-recall-context-{arm}-cap{recall_max_turns}-r{rep}.txt")
                     ).write_text(context, encoding="utf-8")
                    (RAW / (f"{stamp}-opencode-go-subq-savant-1.4-free-E11a4b-"
                            f"post-close-context-{arm}-cap{recall_max_turns}-r{rep}.txt")
                     ).write_text(current, encoding="utf-8")
            recall_goal = _recall_goal(workdir)
            recall = _run_goal(client, agent_id, recall_goal, recall_max_turns)
            recall_text = str(recall["run"].get("final_response") or "")
            recall_file = (workdir / "recall.txt")
            written = recall_file.read_text(errors="replace") if recall_file.exists() else ""
            combined = recall_text + "\n" + written
            checks = [
                {"assertion": "mentions the evicted ephemeral name",
                 "ok": "ephemeral" in combined.lower(), "detail": written},
                {"assertion": "mentions the note anchor token",
                 "ok": "ANCHOR-TOKEN-77" in combined, "detail": written},
            ]
            goals.append(_goal_row(recall["run"], recall["elapsed"], checks,
                                   FILLERS + 2, recall_goal))
            _, notes_body = client.call("GET", f"/agents/{agent_id}/notes")
            note_exists = any(n.get("note_id") == note_id
                              for n in (notes_body or {}).get("notes", []))
            res = {"id": task_id, "arm": arm, "agent_id": agent_id,
                   "arm_label": f"cognithor-e11a4b-{arm}-cap{recall_max_turns}",
                   "recall_max_turns": recall_max_turns,
                   "workdir": str(workdir), "note_id": note_id,
                   "lifetime": lifetime, "mpa": mpa, "ctx": ctx,
                   "pre_recall": pre_m, "stored_rows": stored,
                   "evicted_rows": evicted, "note_exists_at_end": note_exists,
                   "pre_recall_split": pre_split,
                   "pre_recall_excerpt": pre_excerpt,
                   "close_steps": close_steps,
                   "post_close": post_m, "post_close_split": post_split,
                   "post_close_excerpt": post_excerpt,
                   "recall_text": combined[:1500], "goals": goals,
                   "recall_status": recall["run"].get("status"),
                   "passed_a": checks[0]["ok"], "passed_b": checks[1]["ok"]}
            results.append(res)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            (RAW / (f"{stamp}-opencode-go-subq-savant-1.4-free-E11a4b-"
                    f"recall-{arm}-cap{recall_max_turns}-r{rep}.json")
             ).write_text(json.dumps(res, indent=1, default=str),
                          encoding="utf-8")
            print(f"   pre-recall: window={pre_m['pa_window']} "
                  f"rows={pre_m['pa_rows']} stored={stored} evicted={evicted} "
                  f"note_tabs={pre_m['note_tabs']} "
                  f"token_past={pre_split['past_actions']} "
                  f"token_world={pre_split['world']}", flush=True)
            if close_tabs:
                print(f"   after close: world={post_split['world']} "
                      f"past={post_split['past_actions']} "
                      f"tabs={close_steps[-1]['tab_ids'] if close_steps else []} "
                      f"attempts={len(close_steps)}", flush=True)
            print(f"   recall: a={'PASS' if checks[0]['ok'] else 'FAIL'} "
                  f"b={'PASS' if checks[1]['ok'] else 'FAIL'} "
                  f"{res['recall_status']} note_exists={note_exists} "
                  f"first={written.splitlines()[:1]}", flush=True)
            if delete_agents:
                client.call("DELETE", f"/agents/{agent_id}")
    return results


# --------------------------------------------------------------------------
def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parts", default="A,B,C")
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--target", type=int, default=1,
                        help="repeats per arm (A/B/C default 1; N>=3 for headline)")
    parser.add_argument("--bc-arms", default="base,mpa200,nl1000",
                        help="comma list of the B/C memory arms to run")
    parser.add_argument("--recall-max-turns", type=int, default=4,
                        help="turn cap for the B/C recall goal (default 4)")
    parser.add_argument("--close-listing-tabs", action="store_true",
                        help="close list_directory tabs before the B/C recall "
                             "and record the token split before/after")
    parser.add_argument("--dump-context", action="store_true",
                        help="save the B/C pre-recall and post-close contexts")
    parser.add_argument("--delete-agents", action="store_true",
                        help="delete each B/C agent after its repeat")
    args = parser.parse_args()
    E.TEMPERATURE = 0.0
    parts = [p.strip().upper() for p in args.parts.split(",") if p.strip()]
    client = E.Client()
    started = time.strftime("%Y%m%d-%H%M%S")
    summary = {"started": started, "target": args.target, "parts": {},
               "recall_max_turns": args.recall_max_turns,
               "close_listing_tabs": args.close_listing_tabs}
    all_results = []
    if "A" in parts:
        a = _part_a(client, args.target, args.start)
        summary["parts"]["A"] = a
        all_results.extend(a)
    if {"B", "C"} & set(parts):
        bc = _part_bc(client, args.target, args.start,
                      arms_wanted={a.strip() for a in args.bc_arms.split(",")
                                   if a.strip()},
                      recall_max_turns=args.recall_max_turns,
                      close_tabs=args.close_listing_tabs,
                      dump_context=args.dump_context,
                      delete_agents=args.delete_agents)
        summary["parts"]["BC"] = bc
        all_results.extend(bc)
    path = _save(f"opencode-go-subq-savant-1.4-free-E11a-defaults-ceiling-{started}",
                 summary)
    print(f"summary: {path}", flush=True)
    # one CSV row per goal
    _csv_rows(all_results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
