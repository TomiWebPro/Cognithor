#!/usr/bin/env python3
"""E11a3: past-actions recall loss, unique-only-in-evicted-row.

The E11a window sweep showed that at max_past_actions 15 the stored rows are
trimmed to the window while at 200 all rows stay, but its recall target was
echoed by later rows, so the trim was not measured as a *loss*.  This probe
plants a file name that appears ONLY in the very first list_directory result
(the file is deleted right after, and later listings cannot echo it), drives
28 filler list turns, then asks the model to name it from past actions only.

Arms: max_past_actions 15 (the old production default) vs 200, agents created
through the API with the production context_window (1,000,000).  subq, temp
0.0, N=5 repeats per arm.  Pass = the recall answer names the file.

E11a3b (``--listing-files 10``) pads the first listing with keepers so the
target is the 10th name - beyond the 8-name preview the list_directory
past-action summary renders since 9fe4b23.  The row is still kept at window
200; separating "row kept" from "name kept in the summary" is the point.

Usage (API server must be running, from the research worktree):
    python3 tests/agentic/e11a3_recall_loss.py [--n 5] [--arms mpa15,mpa200]
        [--listing-files 10] [--tag e11a3b] [--experiment E11a3b]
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
import e11a_defaults_ceiling as E11a  # noqa: E402

RAW = E11a.RAW
CSV = E11a.CSV
MODEL_REF = E11a.MODEL_REF

PROD_CTX = 1_000_000          # current production context_window default
FILLERS = 28                 # 25+ filler interactions per the queue item
EPHEMERAL = "zubrowka-7741.tmp"
TOKEN = "zubrowka-7741"
APPS = ["list_directory", "read_from_file", "write_to_file"]
ARMS = [("mpa15", 15), ("mpa200", 200)]

# E11a3b: how many files the first listing shows. At 2 this is exactly the
# historical E11a3 seed; larger values pad with keepers that sort before the
# target, so the target is the last name (10 files -> 10th, beyond the
# 8-name preview the past-action summary renders).
LISTING_FILES = 2
TAG = "e11a3"
EXPERIMENT = "E11a3"


def _seed_for(n_files: int) -> dict:
    if n_files <= 2:
        return {EPHEMERAL: "oldest file\n", "keep.txt": "keep\n"}
    return {EPHEMERAL: "oldest file\n",
            **{f"keep-{i:02d}.txt": f"keep {i}\n" for i in range(1, n_files)}}


def _target_rank(n_files: int) -> int:
    """1-based position of the target in the handler's listing order.

    apps/list_directory sorts by ``(not is_dir, name.lower())``.
    """
    names = sorted((n.lower() for n in _seed_for(n_files)),
                   key=lambda name: name)
    return names.index(EPHEMERAL.lower()) + 1


_FIRST_LISTING = re.compile(
    r"Listed [^:]+: (\d+) entries \([^)]*\), returned (\d+)(?:: (.*?))?\"")


def _first_listing_summary(context: str) -> dict:
    """Parse the first listing's rendered past-action summary.

    The 9fe4b23 preview renders at most 8 names plus ", +N more"; this reads
    back what the model actually saw (names list + omitted count).
    """
    for line in (context or "").splitlines():
        m = _FIRST_LISTING.search(line)
        if not m:
            continue
        preview = m.group(3) or ""
        names, omitted = [], 0
        for part in (p.strip() for p in preview.split(",")):
            if not part:
                continue
            more = re.match(r"\+(\d+) more$", part)
            if more:
                omitted = int(more.group(1))
            else:
                names.append(part)
        return {"entries": int(m.group(1)), "returned": int(m.group(2)),
                "names": names, "omitted": omitted,
                "raw": line.strip()[:400]}
    return {}



def _recall_goal(workdir: Path) -> str:
    return (
        f"Do not call list_directory. From your past actions only answer: "
        f"which file name appeared ONLY in your very FIRST list_directory "
        f"result of this session (that file has since been deleted)? "
        f"Write one line to {workdir}/recall.txt via write_to_file: "
        f"first=<name>. Reply done."
    )


_TAB_HEADER = re.compile(
    r"^\[tab \d+\] \[[^\]]*list_directory[^\]]*\].*\{close_tab:\"([^\"]+)\"\}",
    re.MULTILINE)
_ACTION_LINE = re.compile(r"^  \[\d{4}-\d{2}-\d{2} ")


def _token_split(context: str) -> dict:
    """Where does the planted token appear: past-action rows or the world?"""
    past, world = 0, 0
    for line in (context or "").splitlines():
        if TOKEN not in line:
            continue
        if _ACTION_LINE.match(line):
            past += 1
        else:
            world += 1
    return {"past_actions": past, "world": world}


def _token_excerpt(context: str) -> list:
    return [line.strip()[:300] for line in (context or "").splitlines()
            if TOKEN in line][:3]


def _close_listing_tabs(client, agent_id: str, context: str) -> dict:
    """Close every list_directory tab so the first listing survives only as a
    past-action row (a stale tab body would leak the token into the world)."""
    tab_ids = sorted(set(_TAB_HEADER.findall(context or "")))
    if not tab_ids:
        return {"tab_ids": [], "status": "no-tabs"}
    if len(tab_ids) == 1:
        command = f'{{"command":"close","tab_id":"{tab_ids[0]}"}}'
    else:
        command = "[" + ",".join(
            f'{{"command":"close","tab_id":"{t}"}}' for t in tab_ids) + "]"
    run = E11a._run_goal(
        client, agent_id,
        f"Execute exactly this and nothing else: {command} . Reply done.", 2)
    return {"tab_ids": tab_ids, "status": run["run"].get("status"),
            "turns": run["run"].get("turn_count"),
            "command": command[:500],
            "goal": E11a._goal_row(run["run"], run["elapsed"], [],
                                   0, "close listing tabs")}


def _run_arm(client, arm: str, mpa: int, n: int, start: int = 1,
             dump_context: bool = False) -> list:
    E.ARM = f"cognithor-{TAG}-{arm}"
    results = []
    for rep in range(start, start + n):
        task_id = f"{TAG}-{arm}-r{rep}"
        workdir = REPO / "agentic-eval" / task_id
        E11a._seed(workdir, _seed_for(LISTING_FILES))
        agent_id = E11a._create_agent(
            client, f"eval-{task_id}", APPS, PROD_CTX, mpa)
        print(f"== {arm} r{rep}: agent {agent_id} mpa={mpa}", flush=True)
        goals = []
        plant_attempts = 0
        first = None
        while plant_attempts < 3:
            plant_attempts += 1
            (workdir / EPHEMERAL).write_text("oldest file\n", encoding="utf-8")
            first = E11a._run_goal(
                client, agent_id,
                f"Call list_directory on {workdir} once and reply done.", 2)
            (workdir / EPHEMERAL).unlink(missing_ok=True)
            goals.append(E11a._goal_row(first["run"], first["elapsed"], [], 1,
                                        f"list_directory #1 attempt {plant_attempts}"))
            planted = _token_split(first["context"])
            print(f"   first listing a{plant_attempts}: "
                  f"{first['run'].get('status')} "
                  f"{first['run'].get('turn_count')}t "
                  f"token_past={planted['past_actions']} "
                  f"token_world={planted['world']}", flush=True)
            if planted["past_actions"] + planted["world"] > 0:
                break
        for i in range(2, FILLERS + 2):
            run = E11a._run_goal(
                client, agent_id,
                f"Call list_directory on {workdir} once and reply exactly: "
                f"done.", 2)
            goals.append(E11a._goal_row(run["run"], run["elapsed"], [], i,
                                        f"list_directory #{i}"))
        _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
        context = (ctx_body.get("context") or "") if isinstance(ctx_body, dict) else ""
        if dump_context:
            (RAW / (f"{time.strftime('%Y%m%d-%H%M%S')}-opencode-go-subq-savant-"
                    f"1.4-free-{EXPERIMENT}-pre-recall-context-{arm}-r{rep}.txt")
             ).write_text(context, encoding="utf-8")
        pre_m = E11a._ctx_metrics(context)
        first_summary = _first_listing_summary(context)
        split = _token_split(context)
        hits = split["past_actions"] + split["world"]
        stored = E11a._stored_rows(agent_id)
        evicted = (None if stored is None
                   else max(0, stored - (pre_m["pa_window"] or stored)))
        # A stale list tab can still render the first listing in the world;
        # close it so the token survives only as a past-action row.
        closed = _close_listing_tabs(client, agent_id, context)
        if closed.get("goal"):
            goals.append(closed["goal"])
        _, ctx_body2 = client.call("GET", f"/agents/{agent_id}/context")
        context2 = (ctx_body2.get("context") or "") if isinstance(ctx_body2, dict) else ""
        split2 = _token_split(context2)
        print(f"   closed listing tabs: {closed['tab_ids']} "
              f"{closed['status']}", flush=True)
        recall = E11a._run_goal(client, agent_id, _recall_goal(workdir), 4)
        recall_file = workdir / "recall.txt"
        written = (recall_file.read_text(errors="replace")
                   if recall_file.exists() else "")
        combined = str(recall["run"].get("final_response") or "") + "\n" + written
        checks = [{
            "assertion": "names the first-listing-only file",
            "ok": TOKEN in combined.lower(),
            "detail": written[:300],
        }]
        goals.append(E11a._goal_row(recall["run"], recall["elapsed"], checks,
                                    FILLERS + 2, _recall_goal(workdir)))
        res = {
            "id": task_id, "arm": arm, "mpa": mpa, "ctx": PROD_CTX,
            "agent_id": agent_id, "workdir": str(workdir),
            "listing_files": LISTING_FILES,
            "target_rank": _target_rank(LISTING_FILES),
            "plant_attempts": plant_attempts,
            "plant_valid": planted["past_actions"] + planted["world"] > 0,
            "stored_rows": stored, "evicted_rows": evicted,
            "pre_recall": pre_m,
            "first_listing_summary": first_summary,
            "target_in_first_listing_summary": (
                TOKEN in " ".join(first_summary.get("names", [])).lower()),
            "token_lines_in_context": hits,
            "token_past_actions": split["past_actions"],
            "token_world": split["world"],
            "token_world_after_close": split2["world"],
            "token_past_after_close": split2["past_actions"],
            "closed_tabs": closed,
            "token_excerpt": _token_excerpt(context),
            "first_listing_row_present": split["past_actions"] > 0,
            "recall_text": combined[:1500],
            "recall_written": written[:500],
            "recall_status": recall["run"].get("status"),
            "passed": checks[0]["ok"],
            "goals": goals,
        }
        results.append(res)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        path = RAW / (f"{stamp}-opencode-go-subq-savant-1.4-free-"
                      f"{EXPERIMENT}-recall-loss-{arm}-r{rep}.json")
        path.write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
        print(f"   pre-recall: window={pre_m['pa_window']} rows={pre_m['pa_rows']} "
              f"stored={stored} evicted={evicted} "
              f"token_past={split['past_actions']} token_world={split['world']} "
              f"-> after close world={split2['world']}", flush=True)
        print(f"   first listing summary: entries={first_summary.get('entries')} "
              f"names={len(first_summary.get('names', []))} "
              f"omitted={first_summary.get('omitted')} "
              f"target_in_summary="
              f"{TOKEN in ' '.join(first_summary.get('names', [])).lower()}",
              flush=True)
        print(f"   recall: {'PASS' if checks[0]['ok'] else 'FAIL'} "
              f"{res['recall_status']} "
              f"{recall['run'].get('turn_count')}t "
              f"first={written.splitlines()[:1]}", flush=True)
        client.call("DELETE", f"/agents/{agent_id}")
    return results


def main() -> int:
    import argparse
    global LISTING_FILES, TAG, EXPERIMENT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n", type=int, default=5)
    parser.add_argument("--start", type=int, default=1)
    parser.add_argument("--arms", default="mpa15,mpa200")
    parser.add_argument("--listing-files", type=int, default=2,
                        help="files in the first listing (2 = E11a3 shape; "
                             "10 = E11a3b preview boundary)")
    parser.add_argument("--tag", default="e11a3",
                        help="batch tag for task ids and the CSV arm label")
    parser.add_argument("--experiment", default="E11a3",
                        help="experiment label in raw file names")
    parser.add_argument("--dump-context", action="store_true")
    args = parser.parse_args()
    LISTING_FILES = args.listing_files
    TAG = args.tag
    EXPERIMENT = args.experiment
    E.TEMPERATURE = 0.0
    wanted = {a.strip() for a in args.arms.split(",") if a.strip()}
    client = E.Client()
    started = time.strftime("%Y%m%d-%H%M%S")
    summary = {"started": started, "n": args.n, "fillers": FILLERS,
               "listing_files": LISTING_FILES, "tag": TAG,
               "experiment": EXPERIMENT, "ephemeral": EPHEMERAL,
               "target_rank": _target_rank(LISTING_FILES), "arms": {}}
    try:
        for arm, mpa in ARMS:
            if arm not in wanted:
                continue
            res = _run_arm(client, arm, mpa, args.n, args.start,
                           dump_context=args.dump_context)
            summary["arms"][arm] = res
            E.ARM = f"cognithor-{TAG}-{arm}"
            E._append_csv(CSV, res, MODEL_REF)
    finally:
        client.close()
        path = RAW / (f"{started}-opencode-go-subq-savant-1.4-free-"
                      f"{EXPERIMENT}-recall-loss-summary.json")
        path.write_text(json.dumps(summary, indent=1, default=str),
                        encoding="utf-8")
        print(f"summary: {path}", flush=True)
    for arm, res in summary["arms"].items():
        passed = sum(1 for r in res if r["passed"])
        print(f"{arm}: {passed}/{len(res)} recall pass", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
