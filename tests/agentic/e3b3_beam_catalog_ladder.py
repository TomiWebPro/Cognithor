"""E3b3: beam catalog re-check + raw provider ladder extension.

Question (QUEUE item 11): E1a recorded beam 0/15 ``empty_response`` on catalog
prompts, but E3b2's catalog sanity check saw 1 PASS + 1 http-500 on
``swe-fix-calc``. Settle it with ``swe-fix-calc`` x5 (beam, temp 0.0, kept
agents) and extend the direct provider ladder to 64k/128k input tokens (no
harness cost) to find beam's mute point if one exists.

Per harness run: eval-style report, run record + decrypted events, rendered
final context under ~/cognithor-research/raw/, one results.csv row. Agents are
kept during the batch and deleted at the end. The raw provider calls are one
summary JSON with key-free request metadata; the key is read from
~/.config/cognithor/opencode-go-api-key and never printed.

Usage (API server must be running):
    python3 tests/agentic/e3b3_beam_catalog_ladder.py
"""
from __future__ import annotations

import json
import sys
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import httpx  # noqa: E402

import floor_probe as F  # noqa: E402
import run_agentic_eval as E  # noqa: E402
from tasks import TASKS  # noqa: E402

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
KEY_FILE = Path.home() / ".config/cognithor/opencode-go-api-key"

EXPERIMENT = "E3b3-beam-catalog-ladder"
ARM = "cognithor-e3b3"
MODEL = "beam-contributor"
REPEATS = 5
TEMP = 0.0

# Raw provider ladder: target prompt tokens (extends E3b2's 32k ceiling).
RAW_TARGET_TOKENS = [64000, 128000]
RAW_MAX_CALLS = 4  # bounded retries when the char/token estimate misses

FILLER = (
    "Background detail for the prompt-length probe (no action required): the "
    "harness renders one fresh message per turn from the system prompt, the "
    "identity, the open app tabs and a bounded window of past actions. This "
    "paragraph only makes the prompt longer so the model's behaviour at "
    "different prompt sizes can be compared; its content is not part of the "
    "task. "
)


def _pad(text: str, target_chars: int) -> str:
    if target_chars <= 0:
        return text
    filler = (FILLER * (target_chars // len(FILLER) + 1))[:target_chars]
    return text + filler


def _task() -> dict:
    for task in TASKS:
        if task["id"] == "swe-fix-calc":
            return task
    raise SystemExit("swe-fix-calc not found in tasks.py")


def _per_turn(events: list) -> list:
    rows, current = [], None
    for e in events:
        d = e.get("data") or {}
        if e.get("type") == "turn_started":
            current = {"turn": d.get("turn"), "input_tokens": None,
                       "output_tokens": None, "executes": 0, "executes_ok": 0}
            rows.append(current)
        elif current is None:
            continue
        elif e.get("type") == "inference_finished":
            current["input_tokens"] = d.get("input_tokens")
            current["output_tokens"] = d.get("output_tokens")
        elif e.get("type") == "tool_finished":
            current["executes"] += 1
            current["executes_ok"] += 1 if d.get("ok") else 0
    return rows


def run_catalog_arm(client) -> list:
    task = _task()
    workdir = REPO / task["workdir"]
    goal_spec = task["goals"][0]
    model_ref = f"opencode-go::{MODEL}"
    summary, agents = [], []
    try:
        for rep in range(1, REPEATS + 1):
            E._seed_workdir(task, workdir)
            agent_id = E._create_agent(
                client, task, model_ref,
                f"{int(time.time())}-e3b3-{MODEL}-r{rep}")
            agents.append(agent_id)
            goal = goal_spec["goal"].replace("{workdir}", str(workdir))
            payload = {
                "goal": goal,
                "max_turns": goal_spec.get("max_turns", 20),
                "timeout_seconds": goal_spec.get("timeout_seconds", 600),
                "max_tokens": 32768,
                "temperature": TEMP,
            }
            t0 = time.monotonic()
            r, run = client.call("POST", f"/agents/{agent_id}/runs", json=payload)
            elapsed = round(time.monotonic() - t0, 1)
            run = run or {}
            run_id = run.get("run_id")
            checks = []
            if r.status_code < 400:
                for a in goal_spec.get("assertions") or []:
                    ok, detail = E._check_assertion(client, agent_id, workdir, a, run)
                    checks.append({"assertion": a, "ok": ok, "detail": detail})
            goal_res = {
                "index": 1, "goal": goal,
                "status": run.get("status"),
                "turn_count": run.get("turn_count"),
                "elapsed_seconds": elapsed,
                "final_response": str(run.get("final_response") or "")[:2000],
                "usage": run.get("usage"),
                "hints": run.get("hints"),
                "stall_reason": run.get("stall_reason"),
                "repeat_streak": run.get("repeat_streak"),
                "target_repeat_streak": run.get("target_repeat_streak"),
                "turns_without_commands": run.get("turns_without_commands"),
                "temperature": TEMP,
                "error": run.get("error"),
                "checks": checks,
                "ok": (r.status_code < 400) and all(c["ok"] for c in checks),
            }
            res = {"id": task["id"], "category": task["category"],
                   "agent_id": agent_id, "workdir": str(workdir),
                   "goals": [goal_res], "passed": goal_res["ok"]}
            ts = time.strftime("%Y%m%d-%H%M%S")
            name = f"{ts}-opencode-go-{MODEL}-{EXPERIMENT}-swe-r{rep}"
            report = {"model_ref": model_ref, "timestamp": ts,
                      "experiment": EXPERIMENT, "arm": ARM, "repeat": rep,
                      "passed": goal_res["ok"], "total": 1, "results": [res]}
            (RAW / f"{name}.json").write_text(
                json.dumps(report, indent=2, ensure_ascii=False),
                encoding="utf-8")
            E._append_csv(CSV, [res], model_ref)

            record, events, context = {}, [], ""
            if run_id:
                _, record = client.call(
                    "GET", f"/agents/{agent_id}/runs/{run_id}")
                try:
                    events = F.fetch_events(client, agent_id, run_id)
                except Exception as exc:
                    print(f"   events fetch failed: {exc}", flush=True)
            _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
            if isinstance(ctx_body, dict):
                context = ctx_body.get("context") or ""
            (RAW / f"{name}-run.json").write_text(json.dumps(
                {"agent_id": agent_id, "run_id": run_id,
                 "run": record, "events": events},
                indent=2, ensure_ascii=False), encoding="utf-8")
            (RAW / f"{name}-context.txt").write_text(context, encoding="utf-8")

            per_turn = _per_turn(events)
            entry = {
                "model": MODEL, "repeat": rep, "agent_id": agent_id,
                "run_id": run_id, "passed": goal_res["ok"],
                "status": goal_res["status"],
                "turns": goal_res["turn_count"],
                "elapsed_s": elapsed,
                "final_response_empty": not str(
                    goal_res["final_response"]).strip(),
                "final_response": goal_res["final_response"][:200],
                "usage": goal_res["usage"], "hints": goal_res["hints"],
                "stall_reason": goal_res["stall_reason"],
                "turns_without_commands": goal_res["turns_without_commands"],
                "per_turn": per_turn,
                "turn1_input_tokens": (
                    per_turn[0]["input_tokens"] if per_turn else None),
                **F._event_stats(events),
                "raw": name,
            }
            summary.append(entry)
            print(f"   swe-fix-calc {MODEL} r{rep}: "
                  f"{'PASS' if goal_res['ok'] else 'FAIL'} "
                  f"status={goal_res['status']} turns={goal_res['turn_count']} "
                  f"turn1_in={entry['turn1_input_tokens']} "
                  f"exec_ok={entry['tool_ok']} exec_err={entry['tool_err']} "
                  f"resp_empty={entry['final_response_empty']} "
                  f"elapsed={elapsed}s", flush=True)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
    return summary


def _provider_config(client) -> dict:
    _, body = client.call("GET", "/providers/opencode-go")
    return body if isinstance(body, dict) else {}


def _raw_call(http, headers, content: str, target: int) -> dict:
    t0 = time.monotonic()
    try:
        r = http.post("/chat/completions", headers=headers, json={
            "model": MODEL,
            "messages": [{"role": "user", "content": content}],
            "max_tokens": 4096,
            "temperature": 0.0,
        })
        elapsed = round(time.monotonic() - t0, 1)
        body = r.json() if r.status_code < 400 else {}
        msg = ((body.get("choices") or [{}])[0].get("message") or {})
        usage = body.get("usage") or {}
        return {
            "target_tokens": target,
            "prompt_chars": len(content),
            "http_status": r.status_code,
            "elapsed_s": elapsed,
            "input_tokens": usage.get("prompt_tokens"),
            "output_tokens": usage.get("completion_tokens"),
            "content_chars": len(str(msg.get("content") or "")),
            "reasoning_chars": len(str(msg.get("reasoning_content") or "")),
            "finish_reason": (body.get("choices") or [{}])[0].get("finish_reason"),
            "content_head": str(msg.get("content") or "")[:200],
            "error": None if r.status_code < 400 else r.text[:300],
        }
    except Exception as exc:
        return {"target_tokens": target, "prompt_chars": len(content),
                "http_status": None, "error": f"{type(exc).__name__}: {exc}"}


def run_raw_ladder(client) -> list:
    cfg = _provider_config(client)
    base_url = str(cfg.get("base_url") or "https://opencode.ai/zen/go/v1").rstrip("/")
    headers = dict(cfg.get("headers_template") or {})
    headers.setdefault("x-opencode-session", str(uuid.uuid4()))
    headers["Authorization"] = (
        f"Bearer {KEY_FILE.read_text(encoding='utf-8').strip()}")
    calls, ratio = [], 5.0  # chars/token: E3b2 measured ~5.18 at 24.6k tokens
    with httpx.Client(base_url=base_url, timeout=300) as http:
        for target in RAW_TARGET_TOKENS:
            attempts = 0
            while attempts < 2 and len(calls) < RAW_MAX_CALLS:
                attempts += 1
                pad_chars = max(0, int(target * ratio) - 400)
                content = _pad(
                    "In one short sentence, describe what a file-reading tool "
                    "does.", pad_chars)
                row = _raw_call(http, headers, content, target)
                calls.append(row)
                if row.get("input_tokens"):
                    ratio = row["prompt_chars"] / row["input_tokens"]
                print(f"   raw ~{target}tok: status={row.get('http_status')} "
                      f"in={row.get('input_tokens')} out={row.get('output_tokens')} "
                      f"content_chars={row.get('content_chars')} "
                      f"reasoning_chars={row.get('reasoning_chars')} "
                      f"elapsed={row.get('elapsed_s')}s", flush=True)
                actual = row.get("input_tokens")
                if not actual or abs(actual - target) <= 0.15 * target:
                    break
                time.sleep(1)
            time.sleep(1)
    return calls


def main() -> int:
    E.TEMPERATURE = TEMP
    E.ARM = ARM
    client = E.Client()
    try:
        catalog = run_catalog_arm(client)
        raw_calls = run_raw_ladder(client)
    finally:
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-{EXPERIMENT}-summary.json"
    out.write_text(json.dumps({"catalog_runs": catalog,
                               "raw_provider_calls": raw_calls},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
