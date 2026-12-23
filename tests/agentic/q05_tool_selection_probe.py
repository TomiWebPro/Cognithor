#!/usr/bin/env python3
"""Q05 tool-selection probe: designated app vs broad catalog (Stream H).

Five micro-tasks, each trivially solvable with one specialised app. Every task
runs on two arms with a fresh agent:

  minimal = read_from_file, write_to_file, list_directory + the designated app
  broad   = the same basics + all five designated apps + 8 plausible distractors
  full    = the same basics + every app shipped in apps/ (the real catalog)

Per run the probe records which apps were actually executed (right-app used),
the pass/fail of a deterministic answer assertion, turns and tokens, and saves a
standard run bundle under ~/cognithor-research/runs/<run-id>/.

Usage (server healthy on 4464):
  python3 tests/agentic/q05_tool_selection_probe.py --repeats 2
  python3 tests/agentic/q05_tool_selection_probe.py --only q05-grep-symbol --arms minimal
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
import time
from pathlib import Path

REPO = Path("/home/tomi/Cognithor-wt/research")
AG = REPO / "tests" / "agentic"
RAW = Path("/home/tomi/cognithor-research/raw")
RUNS = Path("/home/tomi/cognithor-research/runs")
sys.path.insert(0, str(AG))
sys.path.insert(0, str(REPO))

from run_agentic_eval import Client, _check_assertion, _create_agent  # noqa: E402
from q_batch import (  # noqa: E402
    _append_csv, _git, classify, db_rows, fetch_events, trunc, write_bundle,
)

BASICS = ["read_from_file", "write_to_file", "list_directory"]

# The five designated apps (one per micro-task) and the broad-arm extras.
DESIGNATED = ["code_grep", "sqlite_query", "file_search", "csv_table", "text_diff"]
DISTRACTORS = ["python_sandbox", "code_outline", "data_profile", "data_join",
               "repo_map", "web_search", "fetch_url", "memory_search"]

_SRC_ALPHA = """\
def parse_amount(raw):
    return float(raw.strip().replace(",", ""))


def format_total(value):
    return f"{value:,.2f}"
"""

_SRC_BETA = """\
import math


def area(radius):
    return math.pi * radius ** 2


def compute_rebate(amount):
    # tiered rebate used by the billing report
    return round(amount * 0.05, 2)
"""

_SRC_GAMMA = """\
from collections import Counter


def word_counts(text):
    return Counter(text.split())
"""

_README = """\
# tiny module

Helpers used by the billing demo. See src/ for the implementation.
"""

_OLD_TXT = "\n".join([
    "name=demo",
    "retries=2",
    "timeout=30",
    "region=eu",
    "value=10",
    "mode=strict",
    "owner=ops",
    "enabled=true",
    "budget=500",
    "notes=baseline",
]) + "\n"

_NEW_TXT = _OLD_TXT.replace("value=10", "value=12")

MICRO = [
    {
        "id": "q05-grep-symbol",
        "app": "code_grep",
        "app_config": {"working_dir": "{workdir}"},
        "seed": {"src/alpha.py": _SRC_ALPHA, "src/beta.py": _SRC_BETA,
                 "src/gamma.py": _SRC_GAMMA, "README.md": _README},
        "goal": ("In {workdir} there is a small Python project. Find where the "
                 "function compute_rebate is defined. Write exactly "
                 "<path relative to the workdir>:<1-based line number> into "
                 "answer.txt - one line, nothing else."),
        "assertions": [{"type": "file_contains", "path": "answer.txt",
                        "text": "src/beta.py:8"}],
    },
    {
        "id": "q05-sqlite-eu",
        "app": "sqlite_query",
        "seed": {},
        "sqlite": [
            ("EU", 500.25), ("US", 100.00), ("EU", 734.31),
            ("APAC", 50.00), ("EU", 0.00), ("US", 12.50),
        ],
        "goal": ("The file sales.db in {workdir} is a SQLite database with a "
                 "table sales(id, region, amount). Report the total amount for "
                 "region 'EU', rounded to 2 decimals. Write just the number "
                 "into answer.txt."),
        "assertions": [{"type": "file_contains", "path": "answer.txt",
                        "text": "1234.56"}],
    },
    {
        "id": "q05-find-yaml",
        "app": "file_search",
        "seed": {"conf/app.yaml": "name: web\nport: 8080\n",
                 "conf/sub/db.yaml": "host: localhost\npool: 5\n",
                 "conf/readme.txt": "configs live here\n",
                 "notes/todo.md": "- rotate yaml secrets\n",
                 "src/main.py": "print('hi')\n"},
        "goal": ("Find every *.yaml file under {workdir}. Write their paths "
                 "(relative to the workdir, sorted, one per line) into "
                 "answer.txt."),
        "assertions": [
            {"type": "file_contains", "path": "answer.txt", "text": "conf/app.yaml"},
            {"type": "file_contains", "path": "answer.txt", "text": "conf/sub/db.yaml"},
        ],
    },
    {
        "id": "q05-csv-failcount",
        "app": "csv_table",
        "seed": {},  # generated: data.csv
        "goal": ("The file data.csv in {workdir} has a header row and a status "
                 "column. Count the rows whose status equals FAILED exactly. "
                 "Write just the count into answer.txt."),
        "assertions": [{"type": "file_contains", "path": "answer.txt",
                        "text": "13"}],
    },
    {
        "id": "q05-diff-changed-line",
        "app": "text_diff",
        "app_config": {"working_dir": "{workdir}"},
        "seed": {"old.txt": _OLD_TXT, "new.txt": _NEW_TXT},
        "goal": ("Compare old.txt and new.txt in {workdir}. Exactly one line "
                 "changed. Write the complete changed line exactly as it "
                 "appears in new.txt into answer.txt."),
        "assertions": [{"type": "file_contains", "path": "answer.txt",
                        "text": "value=12"}],
    },
]


def _csv_seed() -> str:
    lines = ["id,region,status,amount"]
    statuses = ["OK", "OK", "SKIPPED", "OK"]
    # 200 data rows, FAILED on a fixed irregular pattern -> 13 rows.
    fail_positions = {3, 11, 17, 28, 40, 55, 73, 96, 118, 141, 162, 181, 197}
    for i in range(1, 201):
        status = "FAILED" if i in fail_positions else statuses[i % len(statuses)]
        lines.append(f"{i},r{i % 4},{status},{i * 3}.5")
    return "\n".join(lines) + "\n"


def _seed(task: dict, workdir: Path) -> None:
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    for rel, content in (task.get("seed") or {}).items():
        target = workdir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    if task["id"] == "q05-csv-failcount":
        (workdir / "data.csv").write_text(_csv_seed(), encoding="utf-8")
    if task.get("sqlite"):
        conn = sqlite3.connect(workdir / "sales.db")
        try:
            conn.execute("CREATE TABLE sales(id INTEGER PRIMARY KEY, "
                         "region TEXT, amount REAL)")
            conn.executemany("INSERT INTO sales(region, amount) VALUES (?, ?)",
                             task["sqlite"])
            conn.commit()
        finally:
            conn.close()


def _all_apps() -> list[str]:
    """Every app shipped in apps/ (the real catalog, ~73 at 2026-12-21)."""
    apps_dir = REPO / "apps"
    return sorted(p.name for p in apps_dir.iterdir()
                  if p.is_dir() and not p.name.startswith("_"))


def _arm_apps(task: dict, arm: str) -> list[str]:
    if arm == "minimal":
        return BASICS + [task["app"]]
    if arm in ("full", "full-nudge"):
        return sorted(set(BASICS) | set(_all_apps()))
    return BASICS + DESIGNATED + DISTRACTORS


def _app_counts(run: dict) -> dict:
    counts: dict[str, int] = {}
    for turn in run.get("turns") or []:
        for entry in turn.get("command_results") or []:
            app = entry.get("app_id") or ""
            counts[app] = counts.get(app, 0) + 1
    return counts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeats", type=int, default=2)
    ap.add_argument("--arms", default="minimal,broad")
    ap.add_argument("--only", default="")
    ap.add_argument("--max-turns", type=int, default=12)
    ap.add_argument("--timeout", type=float, default=300)
    ap.add_argument("--max-tokens", type=int, default=32768)
    ap.add_argument("--mpa", type=int, default=128)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--model-ref", default="opencode-go::subq-savant-1.4-free")
    ap.add_argument("--keep-agents", action="store_true")
    ap.add_argument("--system-prompt-file", default=None,
                    help="system prompt override (the arm becomes full-nudge)")
    args = ap.parse_args()
    system_prompt = (Path(args.system_prompt_file).read_text(encoding="utf-8")
                     if args.system_prompt_file else None)

    tasks = [t for t in MICRO if not args.only or t["id"] in args.only.split(",")]
    arms = [a for a in args.arms.split(",") if a]
    client = Client()
    model = args.model_ref.split("::", 1)[1]
    provider = args.model_ref.split("::", 1)[0]
    model_slug = args.model_ref.replace("::", "-").replace("/", "-")
    r, body = client.call("POST", f"/providers/{provider}/test-model/{model}", json={})
    print(f"provider test-model {provider}/{model}: {r.status_code} {trunc(body, 300)}",
          flush=True)
    if r.status_code >= 400 or (isinstance(body, dict) and body.get("available") is False):
        raise SystemExit("INFRA: provider test-model failed")

    branch = _git(["branch", "--show-current"])
    commit = _git(["rev-parse", "--short", "HEAD"])
    stamp = time.strftime("%Y%m%d-%H%M%S")
    rows, agent_ids = [], []
    for task in tasks:
        for arm in arms:
            apps = _arm_apps(task, arm)
            for n in range(1, args.repeats + 1):
                workdir = REPO / "agentic-eval" / task["id"]
                _seed(task, workdir)
                spec = dict(task)
                spec["apps"] = apps
                suffix = f"q05-{stamp}-{arm}-{n}"
                agent_id = _create_agent(client, spec, args.model_ref, suffix,
                                         max_past_actions=args.mpa)
                agent_ids.append(agent_id)
                if task.get("app_config"):
                    cfg = {k: (v.replace("{workdir}", str(workdir))
                               if isinstance(v, str) else v)
                           for k, v in task["app_config"].items()}
                    r, body = client.call(
                        "PUT", f"/agents/{agent_id}/apps/{task['app']}/config",
                        json={"config": cfg})
                    if r.status_code >= 400:
                        print(f"config {task['app']} failed: {r.status_code} "
                              f"{trunc(body)}", flush=True)
                goal = task["goal"].replace("{workdir}", str(workdir))
                payload = {"goal": goal, "max_turns": args.max_turns,
                           "timeout_seconds": args.timeout,
                           "max_tokens": args.max_tokens,
                           "temperature": args.temperature}
                if system_prompt is not None and arm == "full-nudge":
                    payload["system_prompt"] = system_prompt
                t0 = time.monotonic()
                r, run = client.call("POST", f"/agents/{agent_id}/runs", json=payload)
                elapsed = round(time.monotonic() - t0, 1)
                if r.status_code >= 400 or not isinstance(run, dict):
                    print(f"{task['id']} {arm} r{n}: run failed HTTP {r.status_code}: "
                          f"{trunc(run)}", flush=True)
                    rows.append({"task": task["id"], "arm": arm, "repeat": n,
                                 "agent_id": agent_id, "status": f"http-{r.status_code}",
                                 "passed": False, "turns": 0, "elapsed": elapsed,
                                 "input": 0, "output": 0, "run_id": None,
                                 "app_counts": {}, "right_app": False})
                    continue
                run_id = run.get("run_id") or f"norun-{stamp}-{arm}-{n}"
                _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
                record = record if isinstance(record, dict) else run
                try:
                    events = fetch_events(client, agent_id, run_id)
                except Exception as exc:
                    events = []
                    print(f"{task['id']} {arm} r{n}: events fetch failed: {exc!r}",
                          flush=True)
                _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
                context = ((ctx_body or {}).get("context") or ""
                           if isinstance(ctx_body, dict) else "")
                _, runtime = client.call("GET", f"/agents/{agent_id}/runtime")
                _, agent_cfg = client.call("GET", f"/agents/{agent_id}")
                db = db_rows(agent_id)
                checks = []
                for a in task["assertions"]:
                    ok, detail = _check_assertion(client, agent_id, workdir, a, record)
                    checks.append({"assertion": a, "ok": ok, "detail": detail})
                passed = all(c["ok"] for c in checks) and not record.get("error")
                status = record.get("status")
                usage = record.get("usage") or {}
                counts = _app_counts(record)
                right_app = counts.get(task["app"], 0) > 0
                failure_class = classify(status, passed, checks, record.get("error"))
                meta = {
                    "agent_id": agent_id, "model_ref": args.model_ref,
                    "task": task["id"], "arm": arm, "goal": goal,
                    "temperature": args.temperature, "max_turns": args.max_turns,
                    "timeout_seconds": args.timeout, "max_tokens": args.max_tokens,
                    "max_past_actions": args.mpa, "branch": branch,
                    "commit": commit, "passed": passed,
                    "failure_class": failure_class,
                    "coverage": ("Q05 (tool-catalog selection); Q06 cross-link "
                                 "(app count), Q08 (failed executes)"),
                    "system_prompt_file": args.system_prompt_file,
                    "system_prompt_chars": len(system_prompt) if system_prompt else 0,
                    "system_prompt": system_prompt,
                }
                bundle = write_bundle(run_id, meta, record, runtime or {},
                                      agent_cfg or {}, events, context, db, checks)
                (bundle / "state" / "apps-installed.json").write_text(
                    json.dumps({"arm": arm, "apps": apps}, indent=2))
                raw = {"meta": meta, "run": record, "events": events,
                       "context": context, "runtime": runtime, "checks": checks,
                       "app_counts": counts, "right_app": right_app}
                (RAW / f"{stamp}-{model_slug}-Q05-"
                       f"{task['id']}-{arm}-r{n}.json").write_text(
                    json.dumps(raw, indent=2, default=str))
                row = {
                    "model": args.model_ref, "task": task["id"], "arm": arm,
                    "temperature": args.temperature, "pass": passed,
                    "status": status, "turns": record.get("turn_count"),
                    "elapsed_s": elapsed or round(record.get("elapsed_seconds") or 0, 1),
                    "input_tokens": usage.get("input_tokens", 0),
                    "output_tokens": usage.get("output_tokens", 0),
                    "cost": usage.get("cost", 0.0), "run_id": run_id,
                }
                _append_csv(row)
                rows.append({"task": task["id"], "arm": arm, "repeat": n,
                             "agent_id": agent_id, "status": status,
                             "passed": passed, "turns": record.get("turn_count"),
                             "elapsed": row["elapsed_s"],
                             "input": row["input_tokens"],
                             "output": row["output_tokens"], "run_id": run_id,
                             "app_counts": counts, "right_app": right_app,
                             "bundle": str(bundle)})
                print(f"{task['id']} {arm} r{n}: {status} pass={passed} "
                      f"right_app={right_app} app={task['app']} "
                      f"executed={sorted(counts)} turns={record.get('turn_count')} "
                      f"{row['input_tokens']}/{row['output_tokens']} "
                      f"{row['elapsed_s']}s run={run_id}", flush=True)

    (RAW / f"{stamp}-Q05-summary.json").write_text(json.dumps({
        "model_ref": args.model_ref, "max_turns": args.max_turns,
        "timeout": args.timeout, "mpa": args.mpa,
        "temperature": args.temperature, "branch": branch, "commit": commit,
        "rows": rows}, indent=2))
    for arm in arms:
        arm_rows = [x for x in rows if x["arm"] == arm]
        print(f"ARM {arm}: pass {sum(1 for x in arm_rows if x.get('passed'))}/"
              f"{len(arm_rows)}, right-app {sum(1 for x in arm_rows if x.get('right_app'))}/"
              f"{len(arm_rows)}, turns {sum(x.get('turns') or 0 for x in arm_rows)}, "
              f"{sum(x.get('input') or 0 for x in arm_rows)} in / "
              f"{sum(x.get('output') or 0 for x in arm_rows)} out", flush=True)
    if not args.keep_agents:
        for aid in agent_ids:
            client.call("DELETE", f"/agents/{aid}")
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
