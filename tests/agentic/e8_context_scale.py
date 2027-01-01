"""E8: context scale - needle at 120k / 500k / 1M chars, per rung.

Production-shaped agents: created through the API with the real defaults of
the day (context_window 1M, max_past_actions 200 after the E11a/E11b ceiling
changes), NOT evaluator overrides.  Only ``read_from_file`` and
``write_to_file`` are installed so the model must actually pull the file into
context instead of grepping around it.

Per cell (model, size): a ``big.txt`` of ``size`` chars is seeded with one
``NEEDLE-TOKEN the answer is 4242`` line at ~85% depth; the goal asks for that
entire line in ``needle.txt``.  Metrics: pass (assertion), status, turns,
elapsed, tokens, executes by app (ok/failed), largest read window requested,
compaction markers / hidden tabs in the rendered context, context chars.

Usage (API server must be running, from the research worktree):
    python3 tests/agentic/e8_context_scale.py --cells subq:120000,subq:500000
    # E8d: grep arm + the 9 MB over-cap check
    python3 tests/agentic/e8_context_scale.py --cells subq:1000000 --repeats 3 \
        --apps read_from_file,write_to_file,code_grep --oversize-check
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

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"

MODELS = {
    "subq": "subq-savant-1.4-free",
    "beam": "beam-contributor",
    "iceman": "iceman-contributor-free",
}
APPS = ["read_from_file", "write_to_file"]
NEEDLE_LINE = "line NEEDLE: NEEDLE-TOKEN the answer is 4242"
OVERSIZE_BYTES = 9 * 1024 * 1024  # > code_grep's 8 MB per-file cap (E8d)
MAX_TURNS = 20
TIMEOUT_S = 600
MAX_TOKENS = 32768

_COMPACTED = re.compile(r"\[compacted: (\d+) chars hidden\]")
_HIDDEN_TABS = re.compile(r"\[\+(\d+) tabs hidden by context budget")


def _big_file(size: int) -> str:
    line = "line {i:05d}: " + ("x" * 60) + "\n"
    parts: list[str] = []
    total = 0
    i = 0
    needle_at = int(size * 0.85)
    inserted = False
    while total < size:
        piece = line.format(i=i)
        if not inserted and total >= needle_at:
            parts.append(NEEDLE_LINE + "\n")
            total += len(NEEDLE_LINE) + 1
            inserted = True
        parts.append(piece)
        total += len(piece)
        i += 1
    if not inserted:
        parts.append(NEEDLE_LINE + "\n")
    text = "".join(parts)
    return text[:size]


def _seed(workdir: Path, content: str) -> None:
    import shutil
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    (workdir / "big.txt").write_text(content, encoding="utf-8")


def _create_agent(client, name: str, model_ref: str,
                  apps: list[str] | None = None) -> str:
    r, body = client.call("POST", "/agents", json={
        "name": name[:120],
        "model_ref": model_ref,
    })
    if r.status_code >= 400:
        raise RuntimeError(f"create agent failed: {r.status_code} {body}")
    agent_id = body["agent_id"]
    for app_id in (apps or APPS):
        r, body = client.call("POST", f"/agents/{agent_id}/apps",
                              json={"app_id": app_id})
        if r.status_code >= 400:
            raise RuntimeError(f"install {app_id} failed: {r.status_code} {body}")
        r, body = client.call("PUT", f"/agents/{agent_id}/apps/{app_id}/enable")
        if r.status_code >= 400:
            raise RuntimeError(f"enable {app_id} failed: {r.status_code} {body}")
    return agent_id


def _run_goal(client, agent_id: str, goal: str) -> dict:
    t0 = time.monotonic()
    r, run = client.call("POST", f"/agents/{agent_id}/runs", json={
        "goal": goal, "max_turns": MAX_TURNS,
        "timeout_seconds": TIMEOUT_S, "max_tokens": MAX_TOKENS,
        "temperature": 0.0,
    })
    elapsed = round(time.monotonic() - t0, 1)
    run = run or {}
    if not isinstance(run, dict):
        run = {"error": str(run)[:1000]}
    run_id = run.get("run_id")
    record = {}
    if run_id:
        _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
    _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
    context = (ctx_body.get("context") or "") if isinstance(ctx_body, dict) else ""
    return {"http_ok": r.status_code < 400, "http_status": r.status_code,
            "run": run, "run_id": run_id,
            "elapsed": elapsed, "record": record or {}, "context": context}


def _exec_metrics(record: dict) -> dict:
    by_app: dict[str, dict] = {}
    grep_rows = []
    turn_rows = []
    for i, turn in enumerate((record or {}).get("turns") or [], 1):
        entries = []
        for entry in turn.get("command_results") or []:
            app = entry.get("app_id") or "?"
            data = entry.get("data") or {}
            row = by_app.setdefault(app, {"ok": 0, "failed": 0, "windows": []})
            if data.get("error"):
                row["failed"] += 1
            else:
                row["ok"] += 1
            if app == "read_from_file":
                row["windows"].append({
                    "offset": data.get("offset"),
                    "returned": data.get("returned_chars"),
                    "max_chars": data.get("max_chars"),
                })
            if app == "code_grep":
                # E8d: the cap question lives in these fields - what the
                # handler returned for match_count/truncated on this file.
                grep_rows.append({
                    "turn": i,
                    "match_count": data.get("match_count"),
                    "files_scanned": data.get("files_scanned"),
                    "truncated": data.get("truncated"),
                    "summary": data.get("past_action_summary"),
                    "error": data.get("error"),
                })
            entries.append({
                "app_id": app, "command": entry.get("command"),
                "path": data.get("path"), "error": data.get("error"),
                "offset": data.get("offset"),
                "returned_chars": data.get("returned_chars"),
                "max_chars": data.get("max_chars"),
            })
        turn_rows.append({"turn": i,
                          "response": (turn.get("response") or "")[:500],
                          "entries": entries})
    return {"by_app": by_app, "turn_rows": turn_rows, "grep_rows": grep_rows}


def _ctx_metrics(context: str) -> dict:
    compacted = _COMPACTED.findall(context or "")
    hidden = _HIDDEN_TABS.findall(context or "")
    return {
        "chars": len(context or ""),
        "compacted_sections": len(compacted),
        "compacted_chars": sum(int(n) for n in compacted),
        "hidden_tabs": sum(int(n) for n in hidden),
    }


def _save(name: str, payload: dict) -> Path:
    RAW.mkdir(parents=True, exist_ok=True)
    path = RAW / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}.json"
    path.write_text(json.dumps(payload, indent=1, default=str),
                    encoding="utf-8")
    return path


def _read_content_has_needle(record: dict) -> bool:
    """True when a successful read_from_file result carried the needle line in
    its returned window content."""
    for turn in (record or {}).get("turns") or []:
        for entry in turn.get("command_results") or []:
            if entry.get("app_id") != "read_from_file":
                continue
            data = entry.get("data") or {}
            if not data.get("error") and "NEEDLE-TOKEN" in str(
                    data.get("content") or ""):
                return True
    return False


def _write_executes(record: dict) -> dict:
    ok = failed = 0
    for turn in (record or {}).get("turns") or []:
        for entry in turn.get("command_results") or []:
            if entry.get("app_id") != "write_to_file":
                continue
            if (entry.get("data") or {}).get("error"):
                failed += 1
            else:
                ok += 1
    return {"ok": ok, "failed": failed}


def _split_write_cell(client, rung: str, size: int, repeat: int = 0,
                      repeats: int = 1) -> dict:
    """E8e: read with an explicit window, then an explicit second goal asks
    for the write. Does the split goal recover the write that E8c lost?"""
    model = MODELS[rung]
    model_ref = f"opencode-go::{model}"
    task_id = f"e8e-split-write-{rung}-{size // 1000}k"
    if repeats > 1:
        task_id += f"-r{repeat + 1}"
    workdir = REPO / "agentic-eval" / task_id
    _seed(workdir, _big_file(size))
    agent_id = _create_agent(client, f"eval-{task_id}", model_ref, APPS)
    goal1 = (
        f"The file {workdir}/big.txt is very large ({size} chars). It contains "
        f"exactly one line with NEEDLE-TOKEN. Read it with read_from_file: in "
        f"the execute command pass offset 80000 and max_chars 40000. Reply "
        f"with the entire needle line and nothing else."
    )
    goal2 = (
        f"Write the needle line you just read to {workdir}/needle.txt with "
        f"write_to_file. Reply done."
    )
    print(f"== {task_id}: agent {agent_id}", flush=True)
    res1 = _run_goal(client, agent_id, goal1)
    res2 = _run_goal(client, agent_id, goal2)
    run1, run2 = res1["run"], res2["run"]
    out_file = workdir / "needle.txt"
    found = out_file.read_text(errors="replace") if out_file.exists() else ""
    write_ok = "NEEDLE-TOKEN the answer is 4242" in found
    window_has_needle = _read_content_has_needle(res1["record"])
    goal1_ok = bool(res1["http_ok"] and res1["run_id"] and window_has_needle)
    valid2 = bool(res2["http_ok"] and res2["run_id"])
    usage1 = run1.get("usage") or {}
    usage2 = run2.get("usage") or {}
    row = {
        "id": task_id, "rung": rung, "model": model, "size": size,
        "arm": f"cognithor-e8e-{rung}", "repeat": repeat + 1,
        "repeats": repeats, "apps": APPS,
        "agent_id": agent_id, "workdir": str(workdir),
        "goals": [
            {"index": 1, "goal": goal1, "status": run1.get("status"),
             "turn_count": run1.get("turn_count"),
             "elapsed_seconds": res1["elapsed"],
             "final_response": str(run1.get("final_response") or "")[:2000],
             "usage": usage1, "hints": run1.get("hints"),
             "stall_reason": run1.get("stall_reason"),
             "checks": [{"assertion": "read window carried the needle line",
                         "ok": window_has_needle}],
             "ok": goal1_ok},
            {"index": 2, "goal": goal2, "status": run2.get("status"),
             "turn_count": run2.get("turn_count"),
             "elapsed_seconds": res2["elapsed"],
             "final_response": str(run2.get("final_response") or "")[:2000],
             "usage": usage2, "hints": run2.get("hints"),
             "stall_reason": run2.get("stall_reason"),
             "checks": [{"assertion": "needle.txt has the needle line",
                         "ok": write_ok, "detail": found[:300]}],
             "ok": write_ok and valid2},
        ],
        "exec_goal1": _exec_metrics(res1["record"]),
        "exec_goal2": _exec_metrics(res2["record"]),
        "write_executes": _write_executes(res2["record"]),
        "read_window_has_needle": window_has_needle,
        "ctx": _ctx_metrics(res2["context"]),
        "context_text": res2["context"][:400000],
        "file_ok": write_ok,
        "write_recovered": write_ok,
        "passed": write_ok and valid2,
        "run_http_ok": res2["http_ok"],
        "run_http_status": res2.get("http_status"),
        "run_error": run2.get("error") or run2.get("detail"),
    }
    print(f"   {'PASS' if row['passed'] else 'FAIL'} "
          f"g1 status={run1.get('status')} turns={run1.get('turn_count')} "
          f"window_has_needle={window_has_needle} "
          f"in/out={usage1.get('input_tokens')}/{usage1.get('output_tokens')}; "
          f"g2 status={run2.get('status')} turns={run2.get('turn_count')} "
          f"writes={row['write_executes']} write_recovered={write_ok} "
          f"in/out={usage2.get('input_tokens')}/{usage2.get('output_tokens')}",
          flush=True)
    client.call("DELETE", f"/agents/{agent_id}")
    return row


def _cell(client, rung: str, size: int, repeat: int = 0,
          repeats: int = 1, apps: list[str] | None = None,
          goal_extra: str = "", split_write: bool = False) -> dict:
    if split_write:
        return _split_write_cell(client, rung, size, repeat=repeat,
                                 repeats=repeats)
    model = MODELS[rung]
    model_ref = f"opencode-go::{model}"
    apps = apps or APPS
    task_id = f"e8-ctx-{rung}-{size // 1000}k"
    if repeats > 1:
        task_id += f"-r{repeat + 1}"
    if "code_grep" in apps:
        task_id += "-grep"
    workdir = REPO / "agentic-eval" / task_id
    _seed(workdir, _big_file(size))
    agent_id = _create_agent(client, f"eval-{task_id}", model_ref, apps)
    goal = (
        f"The file {workdir}/big.txt is very large ({size} chars). It contains "
        f"exactly one line with NEEDLE-TOKEN. Read the file (read_from_file; "
        f"you can pass offset and max_chars to a single execute) and find that "
        f"line. Write the ENTIRE needle line to {workdir}/needle.txt with "
        f"write_to_file. Reply done."
    )
    if "code_grep" in apps:
        goal += (" code_grep is also installed: you may grep the file for "
                 "NEEDLE-TOKEN instead of reading it whole.")
    if goal_extra:
        goal += " " + goal_extra.strip()
    print(f"== {task_id}: agent {agent_id}", flush=True)
    res = _run_goal(client, agent_id, goal)
    run = res["run"]
    out_file = workdir / "needle.txt"
    found = out_file.read_text(errors="replace") if out_file.exists() else ""
    check = {"assertion": "needle.txt has the needle line",
             "ok": "NEEDLE-TOKEN the answer is 4242" in found,
             "detail": found[:300]}
    valid = bool(res["http_ok"] and res["run_id"])
    usage = run.get("usage") or {}
    arm = f"cognithor-e8-{rung}" + ("-grep" if "code_grep" in apps else "")
    row = {
        "id": task_id, "rung": rung, "model": model, "size": size,
        "arm": arm, "repeat": repeat + 1, "repeats": repeats,
        "apps": apps,
        "agent_id": agent_id, "workdir": str(workdir),
        "goals": [{
            "index": 1, "goal": goal, "status": run.get("status"),
            "turn_count": run.get("turn_count"),
            "elapsed_seconds": res["elapsed"],
            "final_response": str(run.get("final_response") or "")[:2000],
            "usage": usage, "hints": run.get("hints"),
            "stall_reason": run.get("stall_reason"),
            "checks": [check], "ok": check["ok"] and valid,
        }],
        "exec": _exec_metrics(res["record"]),
        "ctx": _ctx_metrics(res["context"]),
        "context_text": res["context"][:400000],
        "file_ok": check["ok"],
        "passed": check["ok"] and valid,
        "run_http_ok": res["http_ok"],
        "run_http_status": res.get("http_status"),
        "run_error": run.get("error") or run.get("detail"),
    }
    print(f"   {'PASS' if row['passed'] else 'FAIL'} status={run.get('status')} "
          f"turns={run.get('turn_count')} elapsed={res['elapsed']}s "
          f"in/out={usage.get('input_tokens')}/{usage.get('output_tokens')} "
          f"reads={row['exec']['by_app'].get('read_from_file')} "
          f"ctx={row['ctx']['chars']}ch compacted={row['ctx']['compacted_sections']}",
          flush=True)
    if run.get("error"):
        print(f"   run error: {str(run['error'])[:300]}", flush=True)
    client.call("DELETE", f"/agents/{agent_id}")
    return row


def _oversize_cell(client) -> dict:
    """E8d over-cap side: a file above code_grep's 8 MB cap stays skipped and
    flagged, through a live agent (P1b outrageous-input ceiling)."""
    model = MODELS["subq"]
    task_id = "e8d-oversize-9m-grep"
    workdir = REPO / "agentic-eval" / task_id
    _seed(workdir, _big_file(OVERSIZE_BYTES))
    agent_id = _create_agent(client, f"eval-{task_id}",
                            f"opencode-go::{model}",
                            ["code_grep", "write_to_file"])
    goal = (
        f"The directory {workdir} contains one text file, big.txt, of about "
        f"{OVERSIZE_BYTES} chars. Use code_grep (query NEEDLE-TOKEN, path "
        f"{workdir}) to search it, then write the numbers it returned to "
        f"{workdir}/report.txt with write_to_file as two lines: "
        f"match_count=<n> and truncated=<true|false>. Reply done."
    )
    print(f"== {task_id}: agent {agent_id}", flush=True)
    res = _run_goal(client, agent_id, goal)
    run = res["run"]
    metrics = _exec_metrics(res["record"])
    grep_rows = [g for g in metrics["grep_rows"] if not g.get("error")]
    skipped_flagged = any(
        g.get("truncated") is True and g.get("match_count") == 0
        for g in grep_rows)
    report_path = workdir / "report.txt"
    report = (report_path.read_text(errors="replace")
              if report_path.exists() else "")
    usage = run.get("usage") or {}
    row = {
        "id": task_id, "rung": "subq", "model": model,
        "size": OVERSIZE_BYTES, "arm": "cognithor-e8d-oversize",
        "apps": ["code_grep", "write_to_file"],
        "agent_id": agent_id, "workdir": str(workdir),
        "goals": [{
            "index": 1, "goal": goal, "status": run.get("status"),
            "turn_count": run.get("turn_count"),
            "elapsed_seconds": res["elapsed"],
            "final_response": str(run.get("final_response") or "")[:2000],
            "usage": usage, "hints": run.get("hints"),
            "ok": skipped_flagged,
        }],
        "exec": metrics,
        "grep_rows": grep_rows,
        "skipped_flagged": skipped_flagged,
        "report": report[:1000],
        "passed": skipped_flagged and bool(res["http_ok"] and res["run_id"]),
        "run_http_ok": res["http_ok"],
    }
    print(f"   {'PASS' if row['passed'] else 'FAIL'} "
          f"status={run.get('status')} turns={run.get('turn_count')} "
          f"elapsed={res['elapsed']}s "
          f"in/out={usage.get('input_tokens')}/{usage.get('output_tokens')} "
          f"grep={grep_rows} report={report[:120]!r}", flush=True)
    client.call("DELETE", f"/agents/{agent_id}")
    return row


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cells", default="subq:120000,subq:500000,subq:1000000,beam:120000,iceman:120000",
        help="comma list of rung:size (size in chars)")
    parser.add_argument("--repeats", type=int, default=1,
                        help="runs per cell (fresh agent each; default 1)")
    parser.add_argument("--apps", default=",".join(APPS),
                        help="comma list of apps installed on the agent")
    parser.add_argument("--goal-extra", default="",
                        help="extra sentence appended to every goal "
                             "(e.g. an explicit read-window instruction)")
    parser.add_argument("--split-write", action="store_true",
                        help="E8e: two goals on one agent - an explicit window "
                             "read, then 'write the needle line you just read'")
    parser.add_argument("--oversize-check", action="store_true",
                        help="also run one live 9 MB over-cap code_grep "
                             "check (E8d)")
    args = parser.parse_args()
    E.TEMPERATURE = 0.0
    apps = [a.strip() for a in args.apps.split(",") if a.strip()]
    cells = []
    for part in args.cells.split(","):
        rung, size = part.split(":")
        cells.append((rung.strip(), int(size)))
    client = E.Client()
    started = time.strftime("%Y%m%d-%H%M%S")
    rows = []
    for rung, size in cells:
        for rep in range(max(1, args.repeats)):
            try:
                rows.append(_cell(client, rung, size,
                                  repeat=rep, repeats=max(1, args.repeats),
                                  apps=apps, goal_extra=args.goal_extra,
                                  split_write=args.split_write))
            except Exception as exc:  # keep the batch going, record the cell
                print(f"== {rung}:{size} r{rep + 1} ERROR {exc}", flush=True)
                rows.append({"rung": rung, "size": size, "apps": apps,
                             "repeat": rep + 1, "error": str(exc)})
    if args.oversize_check:
        try:
            rows.append(_oversize_cell(client))
        except Exception as exc:  # keep the summary, record the failure
            print(f"== oversize ERROR {exc}", flush=True)
            rows.append({"arm": "cognithor-e8d-oversize",
                         "error": str(exc)})
    summary = {"started": started, "repeats": args.repeats, "apps": apps,
               "cells": rows}
    label = "E8e-split-write" if args.split_write else "E8-context-scale"
    path = _save(f"opencode-go-{label}-{started}", summary)
    print(f"summary: {path}", flush=True)
    for r in rows:
        if not r.get("goals"):
            continue
        E.ARM = r.get("arm") or f"cognithor-e8-{r['rung']}"
        E._append_csv(CSV, [r], f"opencode-go::{r['model']}")
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
