#!/usr/bin/env python3
"""Bounded research batch runner with mandatory run bundles (Stream H).

Runs a catalog task N times against the live research server, saving per run:
raw report + run record + decrypted events + rendered context + runtime state,
a runs/<run-id>/ bundle (summary.md, trace.md, trace.json, state/, raw.json)
and one results.csv row carrying the run_id.

Usage:
  python3 q_batch.py --task realworld-status-report --repeats 5 \
      --max-turns 40 --timeout 1200 --arm q03-mt40 --temperature 0.0 \
      --mpa 128 --exp Q03-mt40
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

REPO = Path("/home/tomi/Cognithor-wt/research")
AG = REPO / "tests" / "agentic"
RAW = Path("/home/tomi/cognithor-research/raw")
RUNS = Path("/home/tomi/cognithor-research/runs")
RESULTS_CSV = Path("/home/tomi/cognithor-research/results.csv")
DB = REPO / "data" / "cognithor.db"
sys.path.insert(0, str(AG))
sys.path.insert(0, str(REPO))

from run_agentic_eval import Client, _check_assertion, _create_agent, _seed_workdir  # noqa: E402
from tasks import TASKS  # noqa: E402
from api_service.encryption import decrypt_payload, request_aad  # noqa: E402


# Credential shapes that must never reach a bundle even when the literal value
# is not known to this process (Q28): auth-header tokens, sk- style keys and
# serialized credential fields (e.g. throwaway deployment secret_key /
# encryption_key, which are not under ~/.config/cognithor/).
_SECRET_PATTERNS = (
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{12,}", re.IGNORECASE), r"\1<REDACTED>"),
    (re.compile(r"(Basic\s+)[A-Za-z0-9+/=]{12,}", re.IGNORECASE), r"\1<REDACTED>"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"), "sk-<REDACTED>"),
    (re.compile(r'("(?:api_key|secret_key|encryption_key|password)"\s*:\s*")[^"<]{6,}(")',
                re.IGNORECASE), r"\1<REDACTED>\2"),
    (re.compile(r'(\bAuthorization["\']?\s*[:=]\s*["\']?)(?:Bearer\s+|Basic\s+)?'
                r'[A-Za-z0-9._~+/=-]{12,}', re.IGNORECASE), r"\1<REDACTED>"),
)


def _secret_literals() -> list[str]:
    """Known credential values to scrub, read at call time and never embedded.

    Sources: the provider key files and bootstrap-password files under
    ~/.config/cognithor/, the deployment credential file named by
    COGNITHOR_BOOTSTRAP_FILE, and COGNITHOR_BOOTSTRAP_ADMIN_PASSWORD. A missing
    or unreadable file is skipped. Longest first so a value containing another
    is fully masked.
    """
    values: list[str] = []
    env_pw = os.environ.get("COGNITHOR_BOOTSTRAP_ADMIN_PASSWORD")
    if env_pw:
        values.append(env_pw)
    cfg = Path.home() / ".config" / "cognithor"
    candidates = sorted(cfg.glob("*api-key*")) + sorted(cfg.glob("*bootstrap*password*"))
    bootstrap_file = os.environ.get("COGNITHOR_BOOTSTRAP_FILE")
    if bootstrap_file:
        candidates.append(Path(bootstrap_file))
    for path in candidates:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for line in text.splitlines() or [""]:
            value = (line.split("=", 1)[1] if "=" in line else line).strip()
            if len(value) >= 12:
                values.append(value)
    return sorted(dict.fromkeys(values), key=len, reverse=True)


def redact_secrets(text: str) -> str:
    """Scrub known credentials and auth-header token shapes from bundle text."""
    if not text:
        return text
    for value in _secret_literals():
        text = text.replace(value, "<REDACTED>")
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _write(path: Path, text: str) -> None:
    """Write bundle text through the redaction layer (Q28: by construction)."""
    path.write_text(redact_secrets(text), encoding="utf-8")


def fetch_events(client, agent_id: str, run_id: str) -> list:
    path = f"/agents/{agent_id}/runs/{run_id}/events"
    aad = request_aad("GET", path)
    events = []
    with client.http.stream("GET", path, params={"limit": 1000}) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line.startswith("data: "):
                continue
            payload = json.loads(line[len("data: "):])
            if isinstance(payload, dict) and "iv" in payload and "data" in payload:
                plain = decrypt_payload(payload, client.key, aad)
            else:
                plain = json.dumps(payload)
            events.append(json.loads(plain))
    return events


def db_rows(agent_id: str) -> dict:
    out = {}
    conn = sqlite3.connect(DB)
    try:
        out["past_actions"] = [
            {"id": r[0], "role": r[1], "app_id": r[2], "summary": r[3],
             "content": r[4], "created_at": r[5]}
            for r in conn.execute(
                "SELECT id, role, app_id, summary, content, created_at FROM "
                "past_actions WHERE agent_id=? ORDER BY id", (agent_id,))
        ]
        out["notes"] = [
            {"id": r[0], "title": r[1], "content": r[2], "created_at": r[3]}
            for r in conn.execute(
                "SELECT id, title, content, created_at FROM agent_notes "
                "WHERE agent_id=? ORDER BY rowid", (agent_id,))
        ]
        out["alarms"] = [
            dict(zip(("id", "alarm_time", "time_type", "message", "triggered",
                      "scheduler_woken", "created_at"), r))
            for r in conn.execute(
                "SELECT id, alarm_time, time_type, message, triggered, "
                "scheduler_woken, created_at FROM agent_alarms WHERE agent_id=?",
                (agent_id,))
        ]
        out["run_rows"] = [
            dict(zip(("id", "status", "turns", "input_tokens", "output_tokens",
                      "started_at", "completed_at"), r))
            for r in conn.execute(
                "SELECT id, status, input_tokens, output_tokens, "
                "input_tokens+output_tokens, started_at, completed_at "
                "FROM agent_runs WHERE agent_id=? ORDER BY id", (agent_id,))
        ]
    except Exception as exc:  # state snapshot is best effort
        out["db_error"] = repr(exc)
    finally:
        conn.close()
    return out


def trunc(value, limit=600):
    text = value if isinstance(value, str) else json.dumps(value, default=str, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + f" ... ({len(text)} chars)"


def hint_rows(past_actions: list) -> list:
    """Hint rows the runner injected (they land in past_actions as user rows)."""
    markers = ("Same app target repeated", "turns remaining", "not a valid JSON",
               "Close out now", "wrap up", "You have")
    out = []
    for row in past_actions:
        content = row.get("content") or ""
        if row.get("role") != "user":
            continue
        if any(m.lower() in content.lower() for m in markers):
            out.append({"id": row["id"], "created_at": row.get("created_at"),
                        "content": trunc(content, 300)})
    return out


def classify(status: str, passed: bool, checks: list, error) -> str:
    if error or (status or "").startswith("http-"):
        return "INFRA"
    if passed:
        return "none"
    if status in ("stalled", "max_turns", "timeout", "empty_response", "completed", "budget"):
        return "MODEL-STRATEGY"
    return "MODEL-STRATEGY"


def write_bundle(run_id: str, meta: dict, run: dict, runtime: dict,
                 agent_cfg: dict, events: list, context: str, db: dict,
                 checks: list) -> Path:
    bundle = RUNS / run_id
    (bundle / "state").mkdir(parents=True, exist_ok=True)

    turns = run.get("turns") or []
    # correlate turn events: group events per turn index
    per_turn_events = {}
    cur = 0
    for ev in events:
        if ev.get("type") == "turn_started":
            cur = int((ev.get("data") or {}).get("turn") or cur + 1)
            per_turn_events.setdefault(cur, []).append(ev)
        elif cur:
            per_turn_events.setdefault(cur, []).append(ev)

    timeline = []
    for i, turn in enumerate(turns, start=1):
        evs = per_turn_events.get(i, [])
        inference = [e["data"] for e in evs if e.get("type") == "inference_finished"]
        tools = [e["data"] for e in evs if e.get("type") == "tool_finished"]
        t_start = next((e["ts"] for e in evs if e.get("type") == "turn_started"), None)
        t_end = next((e["ts"] for e in reversed(evs) if e.get("type") == "turn_ended"), None)
        cmds = []
        for entry in turn.get("command_results") or []:
            cmds.append({
                "command": entry.get("command"),
                "app_id": entry.get("app_id"),
                "params": entry.get("params"),
                "data": entry.get("data"),
                "ok": not (isinstance(entry.get("data"), dict)
                           and entry["data"].get("error")),
            })
        timeline.append({
            "turn": i,
            "elapsed_s": round(t_end - t_start, 2) if t_start and t_end else None,
            "reply": turn.get("response") or "",
            "commands": cmds,
            "tool_events": tools,
            "usage": turn.get("usage"),
            "inference": inference,
        })

    trace = {
        "run_id": run_id,
        "agent_id": meta["agent_id"],
        "model_ref": meta["model_ref"],
        "task": meta["task"],
        "arm": meta["arm"],
        "goal": meta["goal"],
        "temperature": meta["temperature"],
        "max_turns": meta["max_turns"],
        "timeout_seconds": meta["timeout_seconds"],
        "max_past_actions": meta["max_past_actions"],
        "status": run.get("status"),
        "turn_count": run.get("turn_count"),
        "final_response": run.get("final_response"),
        "usage": run.get("usage"),
        "hints": run.get("hints"),
        "stall_reason": run.get("stall_reason"),
        "repeat_streak": run.get("repeat_streak"),
        "target_repeat_streak": run.get("target_repeat_streak"),
        "elapsed_seconds": run.get("elapsed_seconds"),
        "error": run.get("error"),
        "checks": checks,
        "passed": meta["passed"],
        "turns": timeline,
        "status_transitions": [{"seq": e["seq"], "ts": e["ts"], "type": e["type"],
                                "data": e.get("data")} for e in events
                               if e.get("type") in ("run_started", "run_ended",
                                                    "error", "cancelled")],
    }
    _write(bundle / "trace.json", json.dumps(trace, indent=2, default=str))

    # ---- trace.md: readable without the server --------------------------
    lines = [
        f"# Run {run_id} - {meta['task']} ({meta['arm']})",
        "",
        f"- Model: `{meta['model_ref']}`  ·  temperature {meta['temperature']}  ·  "
        f"max_turns {meta['max_turns']}  ·  timeout {meta['timeout_seconds']} s  ·  "
        f"max_past_actions {meta['max_past_actions']}",
        f"- Agent: `{meta['agent_id']}`  ·  Stream H  ·  branch "
        f"{meta['branch']} @ {meta['commit']}",
        f"- Goal: {meta['goal']}",
        f"- **Status: {run.get('status')}**  ·  passed: **{meta['passed']}**  ·  "
        f"turns: {run.get('turn_count')}  ·  elapsed {run.get('elapsed_seconds'):.1f} s"
        if isinstance(run.get("elapsed_seconds"), (int, float)) else
        f"- **Status: {run.get('status')}**  ·  passed: **{meta['passed']}**  ·  "
        f"turns: {run.get('turn_count')}",
        f"- Usage: {json.dumps(run.get('usage') or {})}",
        f"- Hints: {json.dumps(run.get('hints') or {})}  ·  stall_reason "
        f"{run.get('stall_reason')}  ·  repeat {run.get('repeat_streak')} / target "
        f"{run.get('target_repeat_streak')}",
        f"- Checks: " + ("; ".join(f"{'OK' if c['ok'] else 'FAIL'} {c['assertion'].get('type')} "
                                   f"{c['detail']}" for c in checks) or "none"),
        "",
        "## Turns",
        "",
        "_The agent reply is the post-parse text (the harness strips executed JSON "
        "commands); command-only turns therefore show an empty reply and their "
        "parsed commands below. World tabs: the end-of-run tab list and rendered "
        "context are in `state/runtime.json` and `state/context.txt`._",
        "",
    ]
    for t in timeline:
        lines.append(f"### Turn {t['turn']}"
                     + (f" · {t['elapsed_s']} s" if t["elapsed_s"] is not None else "")
                     + f" · usage {json.dumps(t['usage'] or {})}")
        reply = (t["reply"] or "").strip()
        lines.append("**Agent reply:**")
        lines.append("```")
        lines.append(reply if len(reply) <= 4000 else reply[:4000] + f" ... ({len(reply)} chars)")
        lines.append("```")
        if not t["commands"]:
            lines.append("_no commands dispatched_")
        for j, c in enumerate(t["commands"], start=1):
            app = c["app_id"] or (c["data"].get("app_id") if isinstance(c["data"], dict) else None)
            lines.append(f"{j}. `{c['command']}` app=`{app}` "
                         f"→ {'ok' if c['ok'] else 'FAIL'}")
            if c["params"] is not None:
                lines.append(f"   - params: `{trunc(c['params'], 400)}`")
            lines.append(f"   - result: `{trunc(c['data'], 600)}`")
        lines.append("")
    lines += ["## Status transitions", ""]
    lines += [f"- seq {s['seq']} · {s['type']} · {json.dumps(s['data'], default=str)}"
              for s in trace["status_transitions"]]
    lines += ["", "## Hints found in past actions", ""]
    hr = hint_rows(db.get("past_actions") or [])
    lines += [f"- {h['created_at']}: {h['content']}" for h in hr] or ["_none_"]
    _write(bundle / "trace.md", "\n".join(lines) + "\n")

    # ---- summary.md -------------------------------------------------------
    summary = [
        f"# {run_id} - {meta['task']} · {meta['arm']}",
        "",
        f"- **Goal:** {meta['goal']}",
        f"- **Model:** `{meta['model_ref']}`",
        f"- **Knobs:** temperature {meta['temperature']}, max_turns {meta['max_turns']}, "
        f"timeout {meta['timeout_seconds']} s, max_tokens {meta['max_tokens']}, "
        f"max_past_actions {meta['max_past_actions']}",
        f"- **System prompt:** " + (f"{meta.get('system_prompt_chars')} chars override "
        f"(state/system-prompt.txt)" if meta.get("system_prompt") else "API default"),
        f"- **Stream:** H  ·  **Branch+commit:** {meta['branch']} @ {meta['commit']}",
        f"- **Status:** {run.get('status')}  ·  **Pass:** {meta['passed']}",
        f"- **Turns:** {run.get('turn_count')}  ·  **Tokens:** "
        f"{json.dumps(run.get('usage') or {})}",
        f"- **Wall:** {run.get('elapsed_seconds')} s",
        f"- **Failure class:** {meta['failure_class']}",
        f"- **Question coverage:** {meta['coverage']}",
        "",
        "## Checks",
        "",
    ]
    summary += [f"- {'PASS' if c['ok'] else 'FAIL'} - {c['assertion'].get('type')}: {c['detail']}"
                for c in checks] or ["- none"]
    summary += ["", "## Files", "",
                "- `trace.md` / `trace.json` - turn-by-turn timeline",
                "- `state/` - agent config, runtime, past actions, notes, alarms, context",
                "- `raw.json` - untouched API payloads (run record, events, context, runtime)",
                ""]
    _write(bundle / "summary.md", "\n".join(summary))

    # ---- state/ -----------------------------------------------------------
    st = bundle / "state"
    _write(st / "agent-config.json", json.dumps(agent_cfg, indent=2, default=str))
    _write(st / "runtime.json", json.dumps(runtime, indent=2, default=str))
    _write(st / "system-prompt.txt",
           meta.get("system_prompt") or "(API default - no override)")
    _write(st / "past-actions.json", json.dumps(db.get("past_actions"), indent=2, default=str))
    _write(st / "notes.json", json.dumps(db.get("notes"), indent=2, default=str))
    _write(st / "alarms.json", json.dumps(db.get("alarms"), indent=2, default=str))
    _write(st / "context.txt", context or "")
    _write(st / "stored-row-counts.json", json.dumps({
        "past_actions": len(db.get("past_actions") or []),
        "notes": len(db.get("notes") or []),
        "alarms": len(db.get("alarms") or []),
        "open_tabs": len(runtime.get("open_tabs") or []) if isinstance(runtime, dict) else None,
        "context_chars": len(context or ""),
        "db_error": db.get("db_error"),
    }, indent=2))

    # ---- raw.json ---------------------------------------------------------
    _write(bundle / "raw.json", json.dumps({
        "run": run, "events": events, "context": context,
        "runtime": runtime, "agent_config": agent_cfg,
    }, indent=2, default=str))
    return bundle


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", default="realworld-status-report")
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--max-turns", type=int, default=40)
    ap.add_argument("--timeout", type=float, default=1200)
    ap.add_argument("--max-tokens", type=int, default=32768)
    ap.add_argument("--mpa", type=int, default=128)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--arm", default="q03-mt40")
    ap.add_argument("--exp", default="Q03-mt40")
    ap.add_argument("--model-ref", default="opencode-go::subq-savant-1.4-free")
    ap.add_argument("--coverage", default="Q03 (turn budget); Q01/Q13 cross-links")
    ap.add_argument("--keep-agents", action="store_true")
    ap.add_argument("--start", type=int, default=1, help="first repeat number")
    ap.add_argument("--system-prompt-file", default=None,
                    help="override the API default system prompt (full text)")
    args = ap.parse_args()

    system_prompt = None
    if args.system_prompt_file:
        system_prompt = Path(args.system_prompt_file).read_text(encoding="utf-8")
        print(f"system_prompt override: {len(system_prompt)} chars", flush=True)

    task = next(t for t in TASKS if t["id"] == args.task)
    client = Client()
    # provider rung must be runnable before spending runs
    model = args.model_ref.split("::", 1)[1]
    provider = args.model_ref.split("::", 1)[0]
    r, body = client.call("POST", f"/providers/{provider}/test-model/{model}", json={})
    print(f"provider test-model {provider}/{model}: {r.status_code} {trunc(body, 400)}", flush=True)
    if r.status_code >= 400 or (isinstance(body, dict) and body.get("available") is False):
        raise SystemExit("INFRA: provider test-model failed")

    branch = _git(["branch", "--show-current"])
    commit = _git(["rev-parse", "--short", "HEAD"])
    stamp = time.strftime("%Y%m%d-%H%M%S")
    summary_rows = []
    agent_ids = []
    for n in range(args.start, args.start + args.repeats):
        workdir = REPO / task["workdir"]
        _seed_workdir(task, workdir)
        suffix = f"q{stamp}-{n}"
        agent_id = _create_agent(client, task, args.model_ref, suffix,
                                max_past_actions=args.mpa)
        agent_ids.append(agent_id)
        goal_spec = task["goals"][0]
        goal = goal_spec["goal"].replace("{workdir}", str(workdir))
        payload = {"goal": goal, "max_turns": args.max_turns,
                   "timeout_seconds": args.timeout,
                   "max_tokens": args.max_tokens,
                   "temperature": args.temperature}
        if system_prompt is not None:
            payload["system_prompt"] = system_prompt
        t0 = time.monotonic()
        r, run = client.call("POST", f"/agents/{agent_id}/runs", json=payload)
        elapsed = round(time.monotonic() - t0, 1)
        if r.status_code >= 400 or not isinstance(run, dict):
            print(f"r{n}: run failed HTTP {r.status_code}: {trunc(run)}", flush=True)
            summary_rows.append({"repeat": n, "agent_id": agent_id,
                                 "status": f"http-{r.status_code}", "passed": False,
                                 "turns": 0, "elapsed": elapsed,
                                 "input": 0, "output": 0, "run_id": None})
            continue
        run_id = run.get("run_id") or f"norun-{stamp}-{n}"
        # fetch the in-registry record fresh (the POST response is the same)
        _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
        record = record if isinstance(record, dict) else run
        try:
            events = fetch_events(client, agent_id, run_id)
        except Exception as exc:
            events = []
            print(f"r{n}: events fetch failed: {exc!r}", flush=True)
        _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
        context = (ctx_body or {}).get("context") or "" if isinstance(ctx_body, dict) else ""
        _, runtime = client.call("GET", f"/agents/{agent_id}/runtime")
        _, agent_cfg = client.call("GET", f"/agents/{agent_id}")
        db = db_rows(agent_id)
        checks = []
        for a in goal_spec.get("assertions") or []:
            ok, detail = _check_assertion(client, agent_id, workdir, a, record)
            checks.append({"assertion": a, "ok": ok, "detail": detail})
        passed = all(c["ok"] for c in checks) and not record.get("error")
        status = record.get("status")
        usage = record.get("usage") or {}
        failure_class = classify(status, passed, checks, record.get("error"))
        meta = {
            "agent_id": agent_id, "model_ref": args.model_ref, "task": args.task,
            "arm": args.arm, "goal": goal, "temperature": args.temperature,
            "max_turns": args.max_turns, "timeout_seconds": args.timeout,
            "max_tokens": args.max_tokens, "max_past_actions": args.mpa,
            "branch": branch, "commit": commit, "passed": passed,
            "failure_class": failure_class, "coverage": args.coverage,
            "system_prompt_file": args.system_prompt_file,
            "system_prompt_chars": len(system_prompt) if system_prompt else 0,
            "system_prompt": system_prompt,
        }
        bundle = write_bundle(run_id, meta, record, runtime or {}, agent_cfg or {},
                              events, context, db, checks)
        raw = {"meta": meta, "run": record, "events": events, "context": context,
               "runtime": runtime, "checks": checks}
        raw_name = f"{stamp}-opencode-go-subq-savant-1.4-free-{args.exp}-r{n}.json"
        _write(RAW / raw_name, json.dumps(raw, indent=2, default=str))
        row = {
            "model": args.model_ref.replace("::", "::", 1),
            "task": args.task, "arm": args.arm,
            "temperature": args.temperature, "pass": passed, "status": status,
            "turns": record.get("turn_count"),
            "elapsed_s": elapsed or round(record.get("elapsed_seconds") or 0, 1),
            "input_tokens": usage.get("input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
            "cost": usage.get("cost", 0.0), "run_id": run_id,
        }
        summary_rows.append({"repeat": n, "agent_id": agent_id, "status": status,
                             "passed": passed, "turns": record.get("turn_count"),
                             "elapsed": row["elapsed_s"],
                             "input": row["input_tokens"],
                             "output": row["output_tokens"],
                             "run_id": run_id, "bundle": str(bundle)})
        _append_csv(row)
        print(f"r{n}: {status} pass={passed} turns={record.get('turn_count')} "
              f"{row['input_tokens']}/{row['output_tokens']} {row['elapsed_s']}s "
              f"run={run_id} class={failure_class}", flush=True)

    _write(RAW / f"{stamp}-{args.exp}-summary.json", json.dumps({
        "task": args.task, "arm": args.arm, "model_ref": args.model_ref,
        "max_turns": args.max_turns, "timeout": args.timeout, "mpa": args.mpa,
        "temperature": args.temperature, "branch": branch, "commit": commit,
        "rows": summary_rows}, indent=2))
    passed_n = sum(1 for s in summary_rows if s.get("passed"))
    print(f"BATCH done: {passed_n}/{len(summary_rows)} passed, "
          f"{sum(s.get('turns') or 0 for s in summary_rows)} turns, "
          f"{sum(s.get('input') or 0 for s in summary_rows)} in / "
          f"{sum(s.get('output') or 0 for s in summary_rows)} out", flush=True)
    if not args.keep_agents:
        for aid in agent_ids:
            client.call("DELETE", f"/agents/{aid}")
    client.close()
    return 0


def _git(argv: list) -> str:
    import subprocess
    return subprocess.run(["git", "-C", str(REPO)] + argv, capture_output=True,
                          text=True).stdout.strip()


def _append_csv(row: dict) -> None:
    path = RESULTS_CSV
    with path.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(
            fh, fieldnames=["model", "task", "arm", "temperature", "pass", "status",
                            "turns", "elapsed_s", "input_tokens", "output_tokens",
                            "cost", "run_id"])
        writer.writerow(row)


if __name__ == "__main__":
    raise SystemExit(main())
