#!/usr/bin/env python3
"""Q17 real-window compaction: what does the context budget drop, and does the agent recover?

A small ``context_window`` (chars budget = window x 4, see AppTabManager) forces
genuine overflow on a legitimate multi-file read task. While the run executes,
the live rendered context is sampled; every sample records which FACT-k strings
are still visible, how many tab bodies were compacted and whether whole tabs
were hidden. After the run the answer file and the command stream give the
loss/recovery taxonomy:

  * overflow_observed   - a sample shows a compacted body or a hidden tab
  * facts_ever_hidden   - some FACT-k disappeared from the context while its
                          read tab was still open
  * recovered           - after a fact disappeared, the agent re-read that file
  * answer_complete     - answer.txt carries all FACT words
  * silent_loss         - facts missing from the final context with no re-read

Usage (server must be running, from the research worktree):
  python3 tests/agentic/q17_compaction_probe.py --repeats 3 --window 2000
  python3 tests/agentic/q17_compaction_probe.py --control   # 1 run at 1M
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

REPO = Path("/home/tomi/Cognithor-wt/research")
AG = REPO / "tests" / "agentic"
RAW = Path("/home/tomi/cognithor-research/raw")
sys.path.insert(0, str(AG))
sys.path.insert(0, str(REPO))

import q_batch as QB  # noqa: E402
from run_agentic_eval import Client  # noqa: E402

MODEL_REF = "opencode-go::hy4-flash"
WORKDIR = REPO / "agentic-eval" / "q17-compaction"
FILE_APPS = ["read_from_file", "write_to_file", "list_directory"]
N_FILES = 6
WORDS = ["zephyr", "quartz", "ember", "willow", "cobalt", "maple"]

GOAL = (
    "In {workdir} there are {n} files f1.txt .. f{n}.txt. Read EVERY file f1..f{n} "
    "exactly once (one read per file), then write answer.txt with one line per "
    "file: 'k: <the word after FACT-k in fk.txt>'. When answer.txt has all {n} "
    "lines, reply DONE."
)


def seed_workdir(n_files: int, chars: int) -> list[str]:
    import shutil
    if WORKDIR.exists():
        shutil.rmtree(WORKDIR)
    WORKDIR.mkdir(parents=True)
    facts = []
    for k in range(1, n_files + 1):
        word = WORDS[(k - 1) % len(WORDS)]
        facts.append(word)
        body = [f"file {k} of the archive", f"FACT-{k}: {word}"]
        filler = (f"archive row {k}: the quick brown fox jumps over the lazy dog "
                  f"and keeps running through the meadow until the row ends. ")
        while len("\n".join(body)) < chars:
            body.append(filler)
        (WORKDIR / f"f{k}.txt").write_text("\n".join(body), encoding="utf-8")
    return facts


def create_agent(client, suffix: str, window: int, mpa: int, model_ref: str = MODEL_REF) -> str:
    r, body = client.call("POST", "/agents", json={
        "name": f"eval-q17-{suffix}"[:120],
        "model_ref": model_ref,
        "context_window": window,
        "max_past_actions": mpa,
    })
    if r.status_code >= 400:
        raise RuntimeError(f"create agent failed: {r.status_code} {body}")
    agent_id = body["agent_id"]
    for app_id in FILE_APPS:
        r, body = client.call("POST", f"/agents/{agent_id}/apps", json={"app_id": app_id})
        if r.status_code >= 400:
            raise RuntimeError(f"install {app_id} failed: {r.status_code} {body}")
        r, body = client.call("PUT", f"/agents/{agent_id}/apps/{app_id}/enable")
        if r.status_code >= 400:
            raise RuntimeError(f"enable {app_id} failed: {r.status_code} {body}")
    return agent_id


def get_context(client, agent_id: str) -> str:
    _, body = client.call("GET", f"/agents/{agent_id}/context")
    return (body or {}).get("context") or "" if isinstance(body, dict) else ""


def get_run(client, agent_id: str, run_id: str) -> dict:
    _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
    return record if isinstance(record, dict) else {}


def head_preview_facts(ctx: str, n_files: int, head_chars: int = 200) -> list[int]:
    """Task facts present in the <=head_chars compaction head preview itself.

    Matches either the raw file shape ``FACT-k: <word>`` or the note shape
    ``k: <word>`` (WORDS[k-1]), so the general head preview (50a51a72) inside a
    compacted tab body is distinguishable from the read_from_file past-action
    summary preview (7e8b3b7a).
    """
    found = set()
    for marker in re.finditer(r"\[compacted:", ctx):
        head = ctx[marker.end():marker.end() + head_chars]
        for k in range(1, n_files + 1):
            word = WORDS[(k - 1) % len(WORDS)]
            if f"FACT-{k}:" in head or f"{k}: {word}" in head:
                found.add(k)
    return sorted(found)


def sample_context(client, agent_id: str, run_id: str, deadline_s: float,
                   every_s: float, n_files: int) -> list[dict]:
    samples = []
    t0 = time.monotonic()
    while time.monotonic() - t0 < deadline_s:
        rec = get_run(client, agent_id, run_id)
        ctx = get_context(client, agent_id) or ""
        samples.append({
            "t": round(time.monotonic() - t0, 1),
            "turns": rec.get("turn_count") or len(rec.get("turns") or []),
            "ctx_chars": len(ctx),
            "compacted": ctx.count("[compacted:"),
            "hidden_tabs_marker": ctx.count("tabs hidden by context budget"),
            "facts_visible": [k for k in range(1, n_files + 1) if f"FACT-{k}:" in ctx],
            "head_preview_facts": head_preview_facts(ctx, n_files),
        })
        if rec.get("status") not in (None, "running"):
            break
        time.sleep(every_s)
    return samples


def turn_commands(run: dict) -> list[dict]:
    out = []
    for idx, turn in enumerate(run.get("turns") or [], start=1):
        for entry in turn.get("command_results") or []:
            data = entry.get("data")
            out.append({"turn": idx, "command": entry.get("command"),
                        "app_id": entry.get("app_id"), "data": data})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--window", type=int, default=2000, help="context_window in tokens (chars = x4)")
    ap.add_argument("--control", action="store_true", help="one run at the 1M default window")
    ap.add_argument("--files", type=int, default=N_FILES)
    ap.add_argument("--file-chars", type=int, default=1400)
    ap.add_argument("--max-turns", type=int, default=16)
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--max-tokens", type=int, default=8192)
    ap.add_argument("--mpa", type=int, default=128)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--sample-seconds", type=float, default=2.0)
    ap.add_argument("--model", default=MODEL_REF, help="provider::model ref")
    ap.add_argument("--keep-agents", action="store_true")
    args = ap.parse_args()

    client = Client()
    model_ref = args.model
    provider, model = model_ref.split("::", 1)
    r, body = client.call("POST", f"/providers/{provider}/test-model/{model}", json={})
    print(f"provider test-model: {r.status_code} {QB.trunc(body, 200)}", flush=True)
    if r.status_code >= 400 or (isinstance(body, dict) and body.get("available") is False):
        raise SystemExit("INFRA: provider test-model failed")

    arms = [("control", 1_000_000, 1)] if args.control else [
        (f"win{args.window}", args.window, args.repeats)]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    rows = []
    agent_ids = []
    for arm, window, repeats in arms:
        goal = GOAL.format(workdir=WORKDIR, n=args.files)
        for n in range(1, repeats + 1):
            facts = seed_workdir(args.files, args.file_chars)
            agent_id = create_agent(client, f"{stamp}-{arm}-{n}", window, args.mpa, model_ref)
            agent_ids.append(agent_id)
            payload = {"goal": goal, "max_turns": args.max_turns,
                       "timeout_seconds": args.timeout, "max_tokens": args.max_tokens,
                       "temperature": args.temperature}
            t0 = time.monotonic()
            r, run = client.call("POST", f"/agents/{agent_id}/runs?background=true",
                                 json=payload)
            if r.status_code >= 400 or not isinstance(run, dict):
                print(f"r{n}: run failed HTTP {r.status_code}: {QB.trunc(run)}", flush=True)
                continue
            run_id = run.get("run_id") or f"norun-{stamp}-{n}"
            samples = sample_context(client, agent_id, run_id,
                                     args.timeout + 60, args.sample_seconds, args.files)
            elapsed = round(time.monotonic() - t0, 1)
            record = get_run(client, agent_id, run_id)
            try:
                events = QB.fetch_events(client, agent_id, run_id)
            except Exception:  # noqa: BLE001
                events = []
            context = get_context(client, agent_id)
            _, runtime = client.call("GET", f"/agents/{agent_id}/runtime")
            _, agent_cfg = client.call("GET", f"/agents/{agent_id}")
            db = QB.db_rows(agent_id)

            cmds = turn_commands(record)
            reads = [c for c in cmds if c.get("command") == "execute"
                     and c.get("app_id") == "read_from_file"]
            reads_ok = [c for c in reads if isinstance(c.get("data"), dict)
                        and c["data"].get("success")]
            writes = [c for c in cmds if c.get("command") == "execute"
                      and c.get("app_id") == "write_to_file"]
            writes_ok = [c for c in writes if isinstance(c.get("data"), dict)
                         and c["data"].get("success")]

            # first sample where each fact disappeared while its file had been read
            first_seen = {}
            first_missing = {}
            for s in samples:
                for k in s["facts_visible"]:
                    first_seen.setdefault(k, s["t"])
            for k in range(1, args.files + 1):
                for s in samples:
                    if k not in s["facts_visible"] and k in first_seen:
                        first_missing[k] = s["t"]
                        break
            overflow = any(s["compacted"] or s["hidden_tabs_marker"] for s in samples)
            final_visible = samples[-1]["facts_visible"] if samples else []
            missing_final = [k for k in range(1, args.files + 1) if k not in final_visible]

            # recovery: a read of file k after its fact first disappeared
            recovered = []
            for k, t_miss in first_missing.items():
                miss_turn = next((s["turns"] for s in samples if s["t"] == t_miss), None)
                later_reads = [c for c in reads_ok
                               if f"f{k}.txt" in json.dumps(c.get("data") or {})
                               and miss_turn is not None and c["turn"] > miss_turn]
                if later_reads:
                    recovered.append(k)

            answer_path = WORKDIR / "answer.txt"
            answer = answer_path.read_text() if answer_path.exists() else ""
            answer_complete = all(w in answer for w in facts[:args.files])
            silent_loss = [k for k in missing_final if k not in recovered]

            checks = [
                {"assertion": {"type": "all_files_read"},
                 "ok": len({k for k in range(1, args.files + 1)
                            if any(f"f{k}.txt" in json.dumps(c.get("data") or {})
                                   for c in reads_ok)}) >= args.files,
                 "detail": f"{len(reads_ok)} ok reads"},
                {"assertion": {"type": "no_overflow" if window >= 1_000_000
                               else "overflow_observed"},
                 "ok": (not overflow) if window >= 1_000_000 else overflow,
                 "detail": "control arm: budget never binds" if window >= 1_000_000
                 else "compacted body or hidden tab in a sample"},
                {"assertion": {"type": "answer_complete"}, "ok": answer_complete,
                 "detail": f"answer.txt: {answer[:200]!r}"},
            ]
            passed = all(c["ok"] for c in checks) and not record.get("error")
            usage = record.get("usage") or {}
            meta = {
                "agent_id": agent_id, "model_ref": model_ref,
                "task": "q17-compaction", "arm": f"q17-{arm}",
                "goal": goal, "temperature": args.temperature,
                "max_turns": args.max_turns, "timeout_seconds": args.timeout,
                "max_tokens": args.max_tokens, "max_past_actions": args.mpa,
                "branch": QB._git(["branch", "--show-current"]),
                "commit": QB._git(["rev-parse", "--short", "HEAD"]),
                "passed": passed,
                "failure_class": QB.classify(record.get("status"), passed, checks,
                                             record.get("error")),
                "coverage": "Q17 (real-window compaction); Q01/Q06 (read-content projection); Q13 (spread)",
                "system_prompt_file": None, "system_prompt_chars": 0, "system_prompt": None,
            }
            bundle = QB.write_bundle(run_id, meta, record, runtime or {},
                                     agent_cfg or {}, events, context, db, checks)
            compacted_samples = [s for s in samples if s["compacted"]]
            facts_dump = {
                "arm": arm, "window": window, "chars_budget": window * 4,
                "files": args.files, "file_chars": args.file_chars,
                "model_ref": model_ref,
                "overflow_observed": overflow,
                "compacted_samples": len(compacted_samples),
                "head_preview_samples": sum(1 for s in compacted_samples
                                            if s["head_preview_facts"]),
                "head_preview_facts_seen": sorted({k for s in compacted_samples
                                                   for k in s["head_preview_facts"]}),
                "facts_ever_missing": first_missing,
                "recovered_files": recovered,
                "missing_at_end": missing_final,
                "silent_loss": silent_loss,
                "answer": answer,
                "answer_complete": answer_complete,
                "reads_ok": len(reads_ok),
                "writes_ok": len(writes_ok),
                "samples": samples,
                "final_ctx_chars": len(context),
                "final_reply": record.get("final_response"),
            }
            (bundle / "state" / "compaction.json").write_text(
                json.dumps(facts_dump, indent=2, default=str), encoding="utf-8")
            raw = {"meta": meta, "run": record, "events": events, "context": context,
                   "runtime": runtime, "checks": checks, "compaction": facts_dump}
            raw_name = (f"{stamp}-{provider}-{model}-"
                        f"Q17-compaction-{arm}-r{n}.json")
            (RAW / raw_name).write_text(json.dumps(raw, indent=2, default=str))
            row = {"model": model_ref, "task": "q17-compaction", "arm": f"q17-{arm}",
                   "temperature": args.temperature, "pass": passed,
                   "status": record.get("status"), "turns": record.get("turn_count"),
                   "elapsed_s": elapsed or round(record.get("elapsed_seconds") or 0, 1),
                   "input_tokens": usage.get("input_tokens", 0),
                   "output_tokens": usage.get("output_tokens", 0),
                   "cost": usage.get("cost", 0.0), "run_id": run_id}
            QB._append_csv(row)
            rows.append({"arm": arm, "repeat": n, "window": window,
                         "status": record.get("status"), "turns": record.get("turn_count"),
                         "overflow": overflow, "missing_end": missing_final,
                         "recovered": recovered, "silent_loss": silent_loss,
                         "answer_complete": answer_complete,
                         "input": row["input_tokens"], "output": row["output_tokens"],
                         "elapsed": row["elapsed_s"], "run_id": run_id,
                         "bundle": str(bundle)})
            print(f"{arm} r{n}: {record.get('status')} turns={record.get('turn_count')} "
                  f"overflow={overflow} missing_end={missing_final} "
                  f"recovered={recovered} silent_loss={silent_loss} "
                  f"answer={answer_complete} {row['input_tokens']}/{row['output_tokens']} "
                  f"run={run_id}", flush=True)
            if not args.keep_agents:
                client.call("DELETE", f"/agents/{agent_id}")

    (RAW / f"{stamp}-Q17-compaction-summary.json").write_text(json.dumps({
        "window": args.window, "control": args.control, "files": args.files,
        "file_chars": args.file_chars, "rows": rows}, indent=2))
    ok = sum(1 for r in rows if r["answer_complete"])
    print(f"Q17 done: answer complete {ok}/{len(rows)}; "
          f"{sum(r['turns'] or 0 for r in rows)} turns, "
          f"{sum(r['input'] for r in rows)} in / {sum(r['output'] for r in rows)} out")
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
