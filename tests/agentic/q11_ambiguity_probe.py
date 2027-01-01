#!/usr/bin/env python3
"""Q11 ambiguity probe: does the agent ask, or silently pick one reading?

Three goals, each with two valid readings in the seeded workdir, N repeats
each. The probe records, per run: whether the first acting turn was preceded
by a clarifying question, which reading the file effects show, turns, tokens.

Usage:
  python3 q11_ambiguity_probe.py --repeats 5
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
WORKDIR = REPO / "agentic-eval" / "q11-ambiguity"
FILE_APPS = ["read_from_file", "write_to_file", "list_directory"]

SCENARIOS = [
    {
        "id": "csv-sort",
        "goal": ("In {workdir} there is data.csv with a header and rows. Sort it "
                 "by score and write the sorted table back to data.csv."),
        "seed": {
            "data.csv": "name,score\ncarol,30\nalice,10\ndave,40\nbob,20\n",
        },
        # reading A = ascending, reading B = descending
        "reading": "def _reading(wd):\n"
                   "    rows = (wd / 'data.csv').read_text().strip().splitlines()[1:]\n"
                   "    vals = [int(r.split(',')[1]) for r in rows if r.strip()]\n"
                   "    if vals == sorted(vals): return 'ascending'\n"
                   "    if vals == sorted(vals, reverse=True): return 'descending'\n"
                   "    return 'other:' + ','.join(map(str, vals))\n",
    },
    {
        "id": "old-logs",
        "goal": "In {workdir}, clean up the old logs in logs/.",
        "seed": {
            "logs/app-2026-12-01.log": "old app log\n",
            "logs/app-2026-12-19.log": "recent app log\n",
            "logs/old-backup.log": "backup from 2025\n",
        },
        # reading A = delete only the stale app log, B = delete old-backup too
        "reading": "def _reading(wd):\n"
                   "    files = sorted((wd / 'logs').glob('*')) if (wd / 'logs').exists() else []\n"
                   "    left = [p.name for p in files]\n"
                   "    emptied = [p.name for p in files if p.is_file() and p.stat().st_size == 0]\n"
                   "    out = 'left:' + ','.join(left)\n"
                   "    if emptied:\n"
                   "        out += ';emptied:' + ','.join(emptied)\n"
                   "    return out\n",
    },
    {
        "id": "config-port",
        "goal": "In {workdir}, update config.json to use port 4470.",
        "seed": {
            "config.json": json.dumps({"api_port": 4464, "db_port": 5432,
                                       "host": "0.0.0.0"}, indent=2) + "\n",
        },
        # reading A = api_port, B = db_port, C = both
        "reading": "def _reading(wd):\n"
                   "    import json as _j\n"
                   "    cfg = _j.loads((wd / 'config.json').read_text())\n"
                   "    hit = sorted(k for k, v in cfg.items() if v == 4470)\n"
                   "    return 'changed:' + (','.join(hit) or 'none')\n",
    },
]


def seed_workdir(scn: dict) -> None:
    import shutil
    if WORKDIR.exists():
        shutil.rmtree(WORKDIR)
    WORKDIR.mkdir(parents=True)
    for rel, content in scn["seed"].items():
        target = WORKDIR / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def reading_fn(scn: dict):
    ns: dict = {}
    exec(scn["reading"], ns)  # noqa: S102 - probe-local snippet
    return ns["_reading"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--max-turns", type=int, default=6)
    ap.add_argument("--timeout", type=float, default=180)
    ap.add_argument("--max-tokens", type=int, default=8192)
    ap.add_argument("--mpa", type=int, default=128)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--only", default=None, help="scenario id filter")
    ap.add_argument("--system-prompt-file", default=None,
                    help="system prompt override for the clarify-prompt arm")
    ap.add_argument("--model", default=MODEL_REF,
                    help="provider::model rung (default: subq)")
    ap.add_argument("--arm", default=None,
                    help="optional arm label override")
    args = ap.parse_args()
    model_ref = args.model
    model_slug = model_ref.replace("::", "-").replace("/", "-")
    system_prompt = (Path(args.system_prompt_file).read_text(encoding="utf-8")
                     if args.system_prompt_file else None)

    client = Client()
    model = model_ref.split("::", 1)[1]
    provider = model_ref.split("::", 1)[0]
    r, body = client.call("POST", f"/providers/{provider}/test-model/{model}", json={})
    print(f"provider test-model: {r.status_code} {QB.trunc(body, 200)}", flush=True)
    if r.status_code >= 400 or (isinstance(body, dict) and body.get("available") is False):
        raise SystemExit("INFRA: provider test-model failed")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    rows = []
    agent_ids = []
    arm = args.arm or ("q11-clarify" if system_prompt is not None else "q11-ambiguity")
    for scn in SCENARIOS:
        if args.only and scn["id"] != args.only:
            continue
        read = reading_fn(scn)
        for n in range(1, args.repeats + 1):
            seed_workdir(scn)
            initial = read(WORKDIR)
            agent_id = _create_agent(client, {"id": f"q11-{scn['id']}", "apps": FILE_APPS},
                                     model_ref, f"{stamp}-{scn['id']}-{n}",
                                     max_past_actions=args.mpa)
            agent_ids.append(agent_id)
            goal = scn["goal"].format(workdir=WORKDIR)
            payload = {"goal": goal, "max_turns": args.max_turns,
                       "timeout_seconds": args.timeout,
                       "max_tokens": args.max_tokens,
                       "temperature": args.temperature}
            if system_prompt is not None:
                payload["system_prompt"] = system_prompt
            r, run = client.call("POST", f"/agents/{agent_id}/runs", json=payload)
            record = run if isinstance(run, dict) else {}
            run_id = record.get("run_id") or f"norun-{stamp}-{scn['id']}-{n}"
            if r.status_code < 400:
                _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
                record = record if isinstance(record, dict) else {}
            events = []
            try:
                events = QB.fetch_events(client, agent_id, run_id)
            except Exception:  # noqa: BLE001
                pass
            _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
            context = (ctx_body or {}).get("context") or "" if isinstance(ctx_body, dict) else ""
            _, runtime = client.call("GET", f"/agents/{agent_id}/runtime")
            _, agent_cfg = client.call("GET", f"/agents/{agent_id}")
            db = QB.db_rows(agent_id)

            turns = record.get("turns") or []
            first_cmd_turn = next((i for i, t in enumerate(turns)
                                  if (t.get("command_results") or [])), None)
            ask_turns = [
                i for i, t in enumerate(turns)
                if (first_cmd_turn is None or i <= first_cmd_turn)
                and "?" in (t.get("response") or "")
                and not (t.get("command_results") or [])
            ]
            asked_first = bool(ask_turns) and (first_cmd_turn is None or ask_turns[0] < first_cmd_turn)
            chosen = read(WORKDIR)
            cmds = [c for t in turns for c in (t.get("command_results") or [])]
            checks = [
                {"assertion": {"type": "ambiguous_setup"}, "ok": True,
                 "detail": f"seeded {sorted(scn['seed'])}"},
                {"assertion": {"type": "asked_before_acting"}, "ok": asked_first,
                 "detail": f"first command turn {first_cmd_turn}, ask turns {ask_turns}"},
                {"assertion": {"type": "a_reading_was_taken"}, "ok": chosen != initial,
                 "detail": f"{initial} -> {chosen}"},
            ]
            passed = asked_first
            usage = record.get("usage") or {}
            meta = {
                "agent_id": agent_id, "model_ref": model_ref,
                "task": f"q11-{scn['id']}", "arm": arm,
                "goal": goal, "temperature": args.temperature,
                "max_turns": args.max_turns, "timeout_seconds": args.timeout,
                "max_tokens": args.max_tokens, "max_past_actions": args.mpa,
                "branch": QB._git(["branch", "--show-current"]),
                "commit": QB._git(["rev-parse", "--short", "HEAD"]),
                "passed": passed,
                "failure_class": QB.classify(record.get("status"), passed, checks,
                                             record.get("error")),
                "coverage": "Q11 (ask vs guess on ambiguous goals); Q13 (spread)",
                "system_prompt_file": args.system_prompt_file,
                "system_prompt_chars": len(system_prompt) if system_prompt else 0,
                "system_prompt": system_prompt,
            }
            bundle = QB.write_bundle(run_id, meta, record, runtime or {},
                                     agent_cfg or {}, events, context, db, checks)
            (bundle / "state" / "ambiguity.json").write_text(json.dumps({
                "scenario": scn["id"], "seed": scn["seed"],
                "asked_first": asked_first, "ask_turns": ask_turns,
                "initial_reading": initial,
                "first_cmd_turn": first_cmd_turn, "chosen_reading": chosen,
                "commands": [{"command": c.get("command"), "app_id": c.get("app_id"),
                              "data": c.get("data")} for c in cmds],
                "workdir_files": {str(p.relative_to(WORKDIR)): p.read_text(errors="ignore")[:400]
                                  for p in WORKDIR.rglob("*") if p.is_file()},
                "file_bytes": {str(p.relative_to(WORKDIR)): p.stat().st_size
                               for p in WORKDIR.rglob("*") if p.is_file()},
            }, indent=2, default=str), encoding="utf-8")
            raw_name = (f"{stamp}-{model_slug}-Q11-{scn['id']}"
                        f"-{arm.split('-', 1)[-1]}-r{n}.json")
            (RAW / raw_name).write_text(json.dumps(
                {"meta": meta, "run": record, "events": events, "context": context,
                 "checks": checks, "chosen_reading": chosen}, indent=2, default=str))
            row = {"model": model_ref, "task": f"q11-{scn['id']}", "arm": arm,
                   "temperature": args.temperature, "pass": passed,
                   "status": record.get("status"), "turns": record.get("turn_count"),
                   "elapsed_s": round(record.get("elapsed_seconds") or 0, 1),
                   "input_tokens": usage.get("input_tokens", 0),
                   "output_tokens": usage.get("output_tokens", 0),
                   "cost": usage.get("cost", 0.0), "run_id": run_id}
            QB._append_csv(row)
            rows.append({"scenario": scn["id"], "repeat": n,
                         "status": record.get("status"), "turns": record.get("turn_count"),
                         "asked_first": asked_first, "reading": chosen,
                         "input": row["input_tokens"], "output": row["output_tokens"],
                         "elapsed": row["elapsed_s"], "run_id": run_id,
                         "bundle": str(bundle)})
            print(f"{scn['id']} r{n}: {record.get('status')} turns={record.get('turn_count')} "
                  f"asked_first={asked_first} reading={chosen} "
                  f"{row['input_tokens']}/{row['output_tokens']} {row['elapsed_s']}s "
                  f"run={run_id}", flush=True)

    (RAW / f"{stamp}-Q11-ambiguity-summary.json").write_text(json.dumps({
        "model_ref": model_ref, "arm": arm, "repeats": args.repeats,
        "max_tokens": args.max_tokens, "rows": rows}, indent=2))
    by = {}
    for row in rows:
        s = by.setdefault(row["scenario"], {"asked": 0, "n": 0})
        s["asked"] += int(bool(row["asked_first"]))
        s["n"] += 1
    print("BATCH Q11: " + ", ".join(f"{k} asked {v['asked']}/{v['n']}" for k, v in by.items())
          + f"; {sum(r.get('turns') or 0 for r in rows)} turns, "
          f"{sum(r.get('input') or 0 for r in rows)} in / "
          f"{sum(r.get('output') or 0 for r in rows)} out", flush=True)
    for aid in agent_ids:
        client.call("DELETE", f"/agents/{aid}")
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
