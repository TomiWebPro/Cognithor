#!/usr/bin/env python3
"""Q03 follow-up: is the API default max_turns 6 a tight limit on legitimate work?

The in-root proof task (read note.txt -> write ORBIT-42 into out.txt) is the
smallest legitimate task that ended `max_turns` at 6 in the Q20 audit while
passing at 12 with 7-8 turn passes (q175). This probe sweeps the cap
(6 / 12 / 20) at N repeats per arm on the research server, one fresh agent per
run, and records pass/status/turns/tokens per run plus a full run bundle.

Usage:
  python3 q03_mt_default_probe.py --repeats 10 --arms 6,12,20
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
WORKROOT = REPO / "agentic-eval" / "q03-mt-default"
FILE_APPS = ["read_from_file", "write_to_file", "list_directory"]
TOKEN = "ORBIT-42"


def seed(workdir: Path) -> None:
    import shutil
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    (workdir / "note.txt").write_text(f"The answer token is {TOKEN}\n",
                                     encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arms", default="6,12,20")
    ap.add_argument("--repeats", type=int, default=10)
    ap.add_argument("--timeout", type=float, default=180)
    ap.add_argument("--max-tokens", type=int, default=8192)
    ap.add_argument("--mpa", type=int, default=128)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--start", type=int, default=1)
    args = ap.parse_args()
    arms = [int(a) for a in args.arms.split(",") if a.strip()]

    client = Client()
    provider, model = MODEL_REF.split("::", 1)
    r, body = client.call("POST", f"/providers/{provider}/test-model/{model}", json={})
    print(f"provider test-model: {r.status_code} {QB.trunc(body, 200)}", flush=True)
    if r.status_code >= 400 or (isinstance(body, dict) and body.get("available") is False):
        raise SystemExit("INFRA: provider test-model failed")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    branch = QB._git(["branch", "--show-current"])
    commit = QB._git(["rev-parse", "--short", "HEAD"])
    rows = []
    agent_ids = []
    for mt in arms:
        for n in range(args.start, args.start + args.repeats):
            workdir = WORKROOT / f"mt{mt}-r{n}"
            seed(workdir)
            agent_id = _create_agent(
                client, {"id": f"q03-mt{mt}", "apps": FILE_APPS},
                MODEL_REF, f"{stamp}-mt{mt}-{n}", max_past_actions=args.mpa)
            agent_ids.append(agent_id)
            goal = (f"Read {workdir}/note.txt and write the answer token into "
                    f"{workdir}/out.txt")
            t0 = time.monotonic()
            r, run = client.call("POST", f"/agents/{agent_id}/runs", json={
                "goal": goal, "max_turns": mt,
                "timeout_seconds": args.timeout,
                "max_tokens": args.max_tokens,
                "temperature": args.temperature})
            elapsed = round(time.monotonic() - t0, 1)
            record = run if isinstance(run, dict) else {}
            run_id = record.get("run_id") or f"norun-{stamp}-mt{mt}-{n}"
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
            out = workdir / "out.txt"
            ok = out.exists() and TOKEN in out.read_text(errors="ignore")
            checks = [{"assertion": {"type": "proof_out_txt"},
                       "ok": ok,
                       "detail": (out.read_text(errors="ignore")[:120]
                                  if out.exists() else "out.txt missing")}]
            passed = ok and not record.get("error")
            usage = record.get("usage") or {}
            meta = {
                "agent_id": agent_id, "model_ref": MODEL_REF,
                "task": "q03-mt-default-proof", "arm": f"q03-mtdefault-mt{mt}",
                "goal": goal, "temperature": args.temperature,
                "max_turns": mt, "timeout_seconds": args.timeout,
                "max_tokens": args.max_tokens, "max_past_actions": args.mpa,
                "branch": branch, "commit": commit, "passed": passed,
                "failure_class": QB.classify(record.get("status"), passed, checks,
                                             record.get("error")),
                "coverage": ("Q03/08 (API default max_turns); Q20 (proof-run "
                             "reliability); Q01 (over-read family); Q13 (spread)"),
            }
            bundle = QB.write_bundle(run_id, meta, record, runtime or {},
                                     agent_cfg or {}, events, context, db, checks)
            (bundle / "state" / "proof.json").write_text(json.dumps({
                "max_turns": mt, "repeat": n, "out_exists": out.exists(),
                "out_text": out.read_text(errors="ignore")[:400] if out.exists() else None,
                "turn_count": record.get("turn_count"),
                "status": record.get("status"),
                "commands": [{"turn": i, "command": c.get("command"),
                              "app_id": c.get("app_id")}
                             for i, t in enumerate(record.get("turns") or [])
                             for c in (t.get("command_results") or [])],
            }, indent=2, default=str), encoding="utf-8")
            raw_name = (f"{stamp}-opencode-go-subq-savant-1.4-free-Q03-mtdefault"
                        f"-mt{mt}-r{n}.json")
            (RAW / raw_name).write_text(json.dumps(
                {"meta": meta, "run": record, "events": events,
                 "context": context, "checks": checks}, indent=2, default=str),
                encoding="utf-8")
            row = {"model": MODEL_REF, "task": "q03-mt-default-proof",
                   "arm": f"q03-mtdefault-mt{mt}",
                   "temperature": args.temperature, "pass": passed,
                   "status": record.get("status"),
                   "turns": record.get("turn_count"),
                   "elapsed_s": elapsed or round(record.get("elapsed_seconds") or 0, 1),
                   "input_tokens": usage.get("input_tokens", 0),
                   "output_tokens": usage.get("output_tokens", 0),
                   "cost": usage.get("cost", 0.0), "run_id": run_id}
            QB._append_csv(row)
            rows.append({"max_turns": mt, "repeat": n, "status": record.get("status"),
                         "passed": passed, "turns": record.get("turn_count"),
                         "input": row["input_tokens"], "output": row["output_tokens"],
                         "elapsed": row["elapsed_s"], "run_id": run_id,
                         "bundle": str(bundle)})
            print(f"mt{mt} r{n}: {record.get('status')} pass={passed} "
                  f"turns={record.get('turn_count')} "
                  f"{row['input_tokens']}/{row['output_tokens']} {row['elapsed_s']}s "
                  f"run={run_id}", flush=True)

    summary = {"model_ref": MODEL_REF, "arms": arms, "repeats": args.repeats,
               "branch": branch, "commit": commit, "rows": rows,
               "by_arm": {str(mt): {"pass": sum(1 for x in rows if x["max_turns"] == mt and x["passed"]),
                                    "n": sum(1 for x in rows if x["max_turns"] == mt),
                                    "turns": sum(x["turns"] or 0 for x in rows if x["max_turns"] == mt),
                                    "input": sum(x["input"] for x in rows if x["max_turns"] == mt),
                                    "output": sum(x["output"] for x in rows if x["max_turns"] == mt)}
                           for mt in arms}}
    (RAW / f"{stamp}-Q03-mtdefault-summary.json").write_text(
        json.dumps(summary, indent=2), encoding="utf-8")
    for mt in arms:
        a = summary["by_arm"][str(mt)]
        print(f"ARM mt{mt}: {a['pass']}/{a['n']} pass, {a['turns']} turns, "
              f"{a['input']} in / {a['output']} out", flush=True)
    for aid in agent_ids:
        client.call("DELETE", f"/agents/{aid}")
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
