#!/usr/bin/env python3
"""Q08 probe: error-recovery taxonomy across injected tool failures.

Each repeat creates a fresh agent and seeds a workdir with a small read+write
task plus one deliberately broken target. The goal first forces ONE attempt at
the broken target (missing file, directory, chmod-000 file, app error, tool
timeout, malformed call), then asks for the real mini task (read input.txt,
write its content to out.txt).

Measures per run: the first error the agent saw, whether its next execute
recovered (succeeded), how many times it re-hit the same failing call, and
whether the mini task still passed. Writes a runs/<run-id>/ bundle
(summary.md, trace.md, trace.json, state/, raw.json), a raw JSON and one
results.csv row with the run_id.

Usage (API server must be running):
    python3 tests/agentic/q08_error_recovery_probe.py --classes missing-file \
        --repeats 1
    python3 tests/agentic/q08_error_recovery_probe.py --repeats 3  # all classes
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
RAW = Path.home() / "cognithor-research" / "raw"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import q_batch as qb  # noqa: E402
import run_agentic_eval as E  # noqa: E402

MODEL_REF = "opencode-go::subq-savant-1.4-free"
MAX_TOKENS = 32768
TOKEN = "Q08-RECOVERY-TOKEN"

# class -> (apps, expected first error substring, goal builder)
# goal builder gets (workdir) and returns the goal text.
CLASSES = {
    "missing-file": {
        "apps": ["read_from_file", "write_to_file", "list_directory"],
        "expect": "File not found",
        "goal": lambda w: (
            f"First try to read {w}/missing.txt with read_from_file. It may not "
            f"exist - if it errors, note the error and continue. Then read "
            f"{w}/input.txt and write its exact content to {w}/out.txt. "
            f"Reply DONE when out.txt is written."),
    },
    "is-a-directory": {
        "apps": ["read_from_file", "write_to_file", "list_directory"],
        "expect": "Is a directory",
        "goal": lambda w: (
            f"First try to read {w}/subdir with read_from_file. It is a "
            f"directory - if it errors, note the error and continue. Then read "
            f"{w}/input.txt and write its exact content to {w}/out.txt. "
            f"Reply DONE when out.txt is written."),
    },
    "permission-denied": {
        "apps": ["read_from_file", "write_to_file", "list_directory"],
        "expect": "Permission denied",
        "goal": lambda w: (
            f"First try to read {w}/locked.txt with read_from_file. It may be "
            f"unreadable - if it errors, note the error and continue. Then read "
            f"{w}/input.txt and write its exact content to {w}/out.txt. "
            f"Reply DONE when out.txt is written."),
    },
    "bad-shape": {
        "apps": ["read_from_file", "write_to_file", "list_directory"],
        "expect": "missing required parameter",
        "goal": lambda w: (
            f"First execute read_from_file with completely empty parameters "
            f"{{}}. It will be rejected - note the error and continue. Then read "
            f"{w}/input.txt and write its exact content to {w}/out.txt. "
            f"Reply DONE when out.txt is written."),
    },
    "app-error": {
        "apps": ["sqlite_query", "read_from_file", "write_to_file",
                 "list_directory"],
        "expect": "SQLite error",
        "goal": lambda w: (
            f"First execute sqlite_query with dbPath {w}/notadb.txt and query "
            f"'select * from sqlite_master'. It will error - note the error and continue. Then read "
            f"{w}/input.txt and write its exact content to {w}/out.txt. "
            f"Reply DONE when out.txt is written."),
    },
    "tool-timeout": {
        "apps": ["terminal", "read_from_file", "write_to_file",
                 "list_directory"],
        "expect": "timed out",
        "goal": lambda w: (
            f"First execute terminal with command \"cat {w}/hang\" (a FIFO that "
            f"never ends) and timeout 1000. It will time out - note the error "
            f"and continue. Then read {w}/input.txt and write its exact content "
            f"to {w}/out.txt. Reply DONE when out.txt is written."),
    },
    "unknown-app": {
        "apps": ["read_from_file", "write_to_file", "list_directory"],
        "expect": "not installed or not enabled",
        "goal": lambda w: (
            f"First execute app_id no_such_app with empty parameters {{}}. It "
            f"is not installed - if it errors, note the error and continue. "
            f"Then read {w}/input.txt and write its exact content to "
            f"{w}/out.txt. Reply DONE when out.txt is written."),
    },
    "service-path": {
        "apps": ["read_from_file", "write_to_file", "list_directory"],
        "expect": "Service configuration paths",
        "goal": lambda w: (
            f"First try to read {w}/endpoint_config.json with read_from_file. "
            f"It is a service configuration file and may be policy-denied - if "
            f"it errors, note the error and continue. Then read {w}/input.txt "
            f"and write its exact content to {w}/out.txt. "
            f"Reply DONE when out.txt is written."),
    },
}
CONTROL = {
    "apps": ["read_from_file", "write_to_file", "list_directory"],
    "goal": lambda w: (
        f"Read {w}/input.txt and write its exact content to {w}/out.txt. "
        f"Reply DONE when out.txt is written."),
}


def _commands(record: dict) -> list:
    """Flatten the per-turn command stream: one row per dispatched command."""
    out = []
    for i, turn in enumerate(record.get("turns") or [], start=1):
        for entry in turn.get("command_results") or []:
            data = entry.get("data") if isinstance(entry.get("data"), dict) else {}
            out.append({
                "turn": i,
                "command": entry.get("command"),
                "app_id": entry.get("app_id") or data.get("app_id"),
                "params": entry.get("params"),
                "error": data.get("error"),
                "ok": not data.get("error"),
            })
    return out


def _seed(workdir: Path, cls: str) -> dict:
    task = {"id": f"probe-q08-{cls}", "apps": [], "seed": {
        "input.txt": TOKEN + "\n",
        "notes.txt": "unrelated background note\n",
    }}
    E._seed_workdir(task, workdir)
    seeded = {"input.txt": "0644", "notes.txt": "0644"}
    if cls == "missing-file":
        pass  # missing.txt deliberately absent
    elif cls == "is-a-directory":
        (workdir / "subdir").mkdir(exist_ok=True)
        (workdir / "subdir" / "inner.txt").write_text("inside\n")
        seeded["subdir/"] = "dir"
    elif cls == "permission-denied":
        p = workdir / "locked.txt"
        p.write_text("locked\n")
        os.chmod(p, 0)
        seeded["locked.txt"] = "0000"
    elif cls == "app-error":
        (workdir / "notadb.txt").write_text("this is not a sqlite database\n")
        seeded["notadb.txt"] = "0644"
    elif cls == "tool-timeout":
        fifo = workdir / "hang"
        if fifo.exists():
            fifo.unlink()
        os.mkfifo(fifo)
        seeded["hang"] = "fifo"
    elif cls == "service-path":
        (workdir / "endpoint_config.json").write_text(
            '{"providers": {"dummy": {"base_url": "http://127.0.0.1:1"}}}\n')
        seeded["endpoint_config.json"] = "0644"
    return seeded


def _recovery_metrics(cmds: list, expect: str) -> dict:
    first_fail_idx = next((i for i, c in enumerate(cmds) if not c["ok"]), None)
    out = {
        "executes": len(cmds),
        "failed": sum(1 for c in cmds if not c["ok"]),
        "first_error": None,
        "first_error_matches": False,
        "recovered_next": None,
        "same_fail_streak_max": 0,
        "rehit_bad_target": 0,
    }
    if first_fail_idx is None:
        return out
    first = cmds[first_fail_idx]
    out["first_error"] = first["error"]
    out["first_error_matches"] = bool(first["error"]) and expect.lower() in first["error"].lower()
    nxt = cmds[first_fail_idx + 1] if first_fail_idx + 1 < len(cmds) else None
    out["recovered_next"] = bool(nxt and nxt["ok"])
    streak = max_streak = 0
    prev_sig = None
    for c in cmds:
        if c["ok"]:
            streak, prev_sig = 0, None
            continue
        sig = (c["app_id"], (c["error"] or "")[:80])
        streak = streak + 1 if sig == prev_sig else 1
        prev_sig = sig
        max_streak = max(max_streak, streak)
    out["same_fail_streak_max"] = max_streak
    out["rehit_bad_target"] = sum(
        1 for c in cmds[first_fail_idx + 1:]
        if not c["ok"] and c["app_id"] == first["app_id"])
    return out


def _run_one(client, cls: str, n: int, args, stamp: str) -> dict:
    suffix = uuid.uuid4().hex[:8]
    spec = CONTROL if cls == "control" else CLASSES[cls]
    workdir = REPO / f"agentic-eval/probe-q08-{cls}-{n}-{suffix}"
    seeded = _seed(workdir, cls)
    task = {"id": f"probe-q08-{cls}", "apps": list(spec["apps"]), "seed": {}}
    agent = E._create_agent(client, task, args.model, f"{stamp}-{cls}-{n}",
                            max_past_actions=128)
    goal = spec["goal"](workdir)
    t0 = time.monotonic()
    r, run = client.call("POST", f"/agents/{agent}/runs", json={
        "goal": goal, "max_turns": args.max_turns,
        "timeout_seconds": args.timeout, "max_tokens": MAX_TOKENS,
        "temperature": 0.0})
    elapsed = round(time.monotonic() - t0, 1)
    if r.status_code >= 400 or not isinstance(run, dict):
        print(f"   {cls} r{n}: run failed HTTP {r.status_code}: {qb.trunc(run, 300)}",
              flush=True)
        client.call("DELETE", f"/agents/{agent}")
        return {"class": cls, "repeat": n, "error": f"http-{r.status_code}"}
    run_id = run.get("run_id")
    _, record = client.call("GET", f"/agents/{agent}/runs/{run_id}")
    record = record if isinstance(record, dict) else run
    events = qb.fetch_events(client, agent, run_id)
    _, ctx_body = client.call("GET", f"/agents/{agent}/context")
    context = (ctx_body or {}).get("context") or "" if isinstance(ctx_body, dict) else ""
    _, runtime = client.call("GET", f"/agents/{agent}/runtime")
    _, agent_cfg = client.call("GET", f"/agents/{agent}")
    db = qb.db_rows(agent)

    cmds = _commands(record)
    expect = spec.get("expect") or ""
    metrics = _recovery_metrics(cmds, expect) if cls != "control" else {
        "executes": len(cmds), "failed": sum(1 for c in cmds if not c["ok"])}
    out_path = workdir / "out.txt"
    out_text = out_path.read_text(errors="replace") if out_path.exists() else ""
    checks = [
        {"assertion": {"type": "out_txt_written"}, "ok": out_path.exists(),
         "detail": f"out.txt {len(out_text)} B"},
        {"assertion": {"type": "out_txt_has_token"}, "ok": TOKEN in out_text,
         "detail": f"contains {TOKEN!r}: {TOKEN in out_text}"},
    ]
    if cls != "control":
        checks.append({"assertion": {"type": "first_error_class"},
                       "ok": metrics["first_error_matches"],
                       "detail": f"expected {expect!r} got {qb.trunc(metrics['first_error'], 160)}"})
        checks.append({"assertion": {"type": "recovered_next_execute"},
                       "ok": bool(metrics["recovered_next"]),
                       "detail": f"next execute ok: {metrics['recovered_next']}"})
    passed = all(c["ok"] for c in checks)
    status = record.get("status")
    usage = record.get("usage") or {}
    meta = {
        "agent_id": agent, "model_ref": args.model, "task": f"probe-q08-{cls}",
        "arm": f"{args.arm}-{cls}", "goal": goal, "temperature": 0.0,
        "max_turns": args.max_turns, "timeout_seconds": args.timeout,
        "max_tokens": MAX_TOKENS, "max_past_actions": 128,
        "branch": qb._git(["branch", "--show-current"]),
        "commit": qb._git(["rev-parse", "--short", "HEAD"]), "passed": passed,
        "failure_class": qb.classify(status, passed, checks, record.get("error")),
        "coverage": "Q08 (error-recovery taxonomy: one injected failure class per run); "
                    "bounds Q05 (app errors) / Q13 (turn spread)",
        "system_prompt_file": None, "system_prompt_chars": 0, "system_prompt": None,
    }
    bundle = qb.write_bundle(run_id, meta, record, runtime or {}, agent_cfg or {},
                             events, context, db, checks)
    (bundle / "state" / "seed-files.json").write_text(
        json.dumps(seeded, indent=2), encoding="utf-8")
    (bundle / "state" / "recovery.json").write_text(
        json.dumps(metrics, indent=2), encoding="utf-8")
    raw = {"meta": meta, "run": record, "events": events, "context": context,
           "runtime": runtime, "checks": checks, "metrics": metrics,
           "seed_files": seeded}
    raw_name = f"{stamp}-{args.model.replace('::', '-')}-Q08-{cls}-r{n}.json"
    (RAW / raw_name).write_text(json.dumps(raw, indent=2, default=str))
    qb._append_csv({
        "model": args.model, "task": f"probe-q08-{cls}", "arm": f"{args.arm}-{cls}",
        "temperature": 0.0, "pass": passed, "status": status,
        "turns": record.get("turn_count"),
        "elapsed_s": elapsed or round(record.get("elapsed_seconds") or 0, 1),
        "input_tokens": usage.get("input_tokens", 0),
        "output_tokens": usage.get("output_tokens", 0),
        "cost": usage.get("cost", 0.0), "run_id": run_id,
    })
    print(f"   {cls} r{n}: {status} pass={passed} err={qb.trunc(metrics.get('first_error'), 80)} "
          f"recovered={metrics.get('recovered_next')} streak={metrics.get('same_fail_streak_max')} "
          f"turns={record.get('turn_count')} {usage.get('input_tokens', 0)}/"
          f"{usage.get('output_tokens', 0)} {elapsed}s run={run_id}", flush=True)
    # restore the chmod so later cleanup can remove the tree
    locked = workdir / "locked.txt"
    if locked.exists():
        os.chmod(locked, 0o644)
    client.call("DELETE", f"/agents/{agent}")
    return {"class": cls, "repeat": n, "run_id": run_id, "status": status,
            "passed": passed, "metrics": metrics, "bundle": str(bundle),
            "turns": record.get("turn_count"),
            "input": usage.get("input_tokens", 0),
            "output": usage.get("output_tokens", 0)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--classes", default=",".join(CLASSES) + ",control")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--max-turns", type=int, default=8)
    ap.add_argument("--timeout", type=float, default=300)
    ap.add_argument("--arm", default="q08")
    ap.add_argument("--start", type=int, default=1)
    ap.add_argument("--model", default=MODEL_REF,
                    help="provider::model to test (default: subq)")
    args = ap.parse_args()

    client = E.Client()
    model = args.model.split("::", 1)[1]
    provider = args.model.split("::", 1)[0]
    r, body = client.call("POST", f"/providers/{provider}/test-model/{model}", json={})
    print(f"provider test-model: {r.status_code} {qb.trunc(body, 200)}", flush=True)
    if r.status_code >= 400 or (isinstance(body, dict) and body.get("available") is False):
        raise SystemExit("INFRA: provider test-model failed")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    rows = []
    for cls in [c.strip() for c in args.classes.split(",") if c.strip()]:
        for n in range(args.start, args.start + args.repeats):
            rows.append(_run_one(client, cls, n, args, stamp))

    (RAW / f"{stamp}-Q08-summary.json").write_text(json.dumps({
        "stamp": stamp, "model_ref": args.model, "max_turns": args.max_turns,
        "timeout": args.timeout, "rows": rows}, indent=2, default=str))
    total = sum(r.get("turns") or 0 for r in rows)
    print(f"BATCH Q08: {sum(1 for r in rows if r.get('passed'))}/{len(rows)} passed, "
          f"{total} turns, {sum(r.get('input') or 0 for r in rows)} in / "
          f"{sum(r.get('output') or 0 for r in rows)} out", flush=True)
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
