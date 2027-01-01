"""E3b2: beam prompt-length ladder on the floor-probe task.

Question (QUEUE): beam passes 3/3 on the minimal floor-probe prompt but is
0/15 ``empty_response`` on catalog prompts (turn-1 input 1,306-1,682 tokens).
Where does it stop emitting content?

Two ladders:

1. **Harness ladder** (API caps apply: goal <= 4000 chars, run
   ``system_prompt`` <= 2000): the E3b floor task (read input.txt, write
   out.txt) with the goal padded by neutral filler to catalog-like lengths,
   beam x3 per arm + one subq control at the full arm. Records per turn the
   inference input/output tokens and whether the turn executed a command, so
   "mute" is measurable turn by turn.

2. **Raw provider ladder** (no harness caps): one direct OpenAI-compatible
   chat call per target length (padded user message) to find the length where
   beam returns empty content while spending reasoning tokens. The key is
   read from ~/.config/cognithor/opencode-go-api-key and never printed.

Saves per harness run: eval-style report, run record + decrypted events,
rendered final context. Saves the raw calls as one summary JSON with key-free
request metadata. Agents are kept during the batch and deleted at the end.

Usage (API server must be running):
    python3 tests/agentic/e3b2_prompt_ladder.py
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

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
KEY_FILE = Path.home() / ".config/cognithor/opencode-go-api-key"
SECRET = F.SECRET
APPS = F.APPS
MAX_TURNS = 4
TIMEOUT_S = 120
TEMP = 0.0

# (arm, goal padding chars, system-prompt padding chars)
ARMS = [
    ("minimal", 0, 0),
    ("median", 1000, 0),
    ("max-catalog", 1800, 0),
    ("full", 4000, 2000),
]
BEAM_REPEATS = 3
CONTROL_ARM = "full"  # subq x1 at the longest harness prompt

# Raw provider ladder: target prompt tokens for the padded user message.
RAW_TARGET_TOKENS = [1250, 1700, 2300, 4000, 8000, 16000, 32000]

FILLER = (
    "Background detail for the prompt-length probe (no action required): the "
    "harness renders one fresh message per turn from the system prompt, the "
    "identity, the open app tabs and a bounded window of past actions. This "
    "paragraph only makes the prompt longer so the model's behaviour at "
    "different prompt sizes can be compared; its content is not part of the "
    "task. "
)


def _pad(text: str, target_chars: int) -> str:
    """Append neutral filler until ``text`` is ``target_chars`` longer."""
    if target_chars <= 0:
        return text
    filler = (FILLER * (target_chars // len(FILLER) + 1))[:target_chars]
    return text + filler


def _goal(workdir: str, goal_pad: int) -> str:
    base = F._goal(workdir)
    return _pad(base, goal_pad)


def _system_prompt(system_pad: int) -> str | None:
    if system_pad <= 0:
        return None
    from api_service.agent_runs import DEFAULT_RUN_PROMPT
    return _pad(DEFAULT_RUN_PROMPT, system_pad)


def _per_turn(events: list) -> list:
    """One row per turn: inference input/output tokens and executes in it."""
    rows = []
    current = None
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


def run_harness_ladder(client) -> list:
    task = F._task()
    summary, agents = [], []
    try:
        for arm, goal_pad, system_pad in ARMS:
            runs = [("beam-contributor", BEAM_REPEATS)]
            if arm == CONTROL_ARM:
                runs.append(("subq-savant-1.4-free", 1))
            for model, repeats in runs:
                model_ref = f"opencode-go::{model}"
                for rep in range(1, repeats + 1):
                    workdir = F.fresh_workdir(task, f"{arm}-{model}-r{rep}")
                    agent_id = E._create_agent(
                        client, task, model_ref,
                        f"{int(time.time())}-e3b2-{arm}-{model}-r{rep}")
                    agents.append(agent_id)
                    goal = _goal(str(workdir), goal_pad)
                    payload = {
                        "goal": goal,
                        "max_turns": MAX_TURNS,
                        "timeout_seconds": TIMEOUT_S,
                        "max_tokens": 32768,
                        "temperature": TEMP,
                    }
                    sys_prompt = _system_prompt(system_pad)
                    if sys_prompt:
                        payload["system_prompt"] = sys_prompt
                    E.ARM = f"cognithor-e3b2-{arm}"
                    t0 = time.monotonic()
                    r, run = client.call("POST", f"/agents/{agent_id}/runs",
                                         json=payload)
                    elapsed = round(time.monotonic() - t0, 1)
                    run = run or {}
                    run_id = run.get("run_id")
                    checks = []
                    if r.status_code < 400:
                        for a in ({"type": "file_contains", "path": "out.txt",
                                   "text": SECRET},):
                            ok, detail = E._check_assertion(
                                client, agent_id, workdir, a, run)
                            checks.append({"assertion": a, "ok": ok,
                                           "detail": detail})
                    goal_res = {
                        "index": 1, "goal": goal[:2000],
                        "goal_chars": len(goal),
                        "status": run.get("status"),
                        "turn_count": run.get("turn_count"),
                        "elapsed_seconds": elapsed,
                        "final_response": str(run.get("final_response") or "")[:2000],
                        "usage": run.get("usage"),
                        "hints": run.get("hints"),
                        "stall_reason": run.get("stall_reason"),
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
                    name = (f"{ts}-opencode-go-{model}-E3b2-{arm}-r{rep}")
                    report = {"model_ref": model_ref, "timestamp": ts,
                              "experiment": "E3b2-prompt-ladder", "arm": arm,
                              "goal_pad_chars": goal_pad,
                              "system_pad_chars": system_pad,
                              "repeat": rep, "passed": goal_res["ok"],
                              "total": 1, "results": [res]}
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
                    (RAW / f"{name}-context.txt").write_text(
                        context, encoding="utf-8")

                    stats = F._event_stats(events)
                    per_turn = _per_turn(events)
                    entry = {
                        "model": model, "arm": arm, "repeat": rep,
                        "goal_chars": len(goal),
                        "system_pad_chars": system_pad,
                        "agent_id": agent_id, "run_id": run_id,
                        "passed": goal_res["ok"],
                        "status": goal_res["status"],
                        "turns": goal_res["turn_count"],
                        "elapsed_s": elapsed,
                        "final_response_empty": not str(
                            goal_res["final_response"]).strip(),
                        "final_response": goal_res["final_response"][:200],
                        "usage": goal_res["usage"],
                        "hints": goal_res["hints"],
                        "stall_reason": goal_res["stall_reason"],
                        "turns_without_commands": goal_res["turns_without_commands"],
                        "per_turn": per_turn,
                        "turn1_input_tokens": (
                            per_turn[0]["input_tokens"] if per_turn else None),
                        **stats,
                        "raw": name,
                    }
                    summary.append(entry)
                    print(f"   {arm} {model} r{rep}: "
                          f"{'PASS' if goal_res['ok'] else 'FAIL'} "
                          f"status={goal_res['status']} "
                          f"turns={goal_res['turn_count']} "
                          f"turn1_in={entry['turn1_input_tokens']} "
                          f"exec_ok={stats['tool_ok']} "
                          f"exec_err={stats['tool_err']} "
                          f"resp_empty={entry['final_response_empty']} "
                          f"elapsed={elapsed}s", flush=True)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
    return summary


def _provider_config(client) -> dict:
    _, body = client.call("GET", "/providers/opencode-go")
    return body if isinstance(body, dict) else {}


def run_raw_ladder(client) -> list:
    cfg = _provider_config(client)
    base_url = str(cfg.get("base_url") or "https://opencode.ai/zen/go/v1").rstrip("/")
    headers = dict(cfg.get("headers_template") or {})
    headers.setdefault("x-opencode-session", str(uuid.uuid4()))
    headers["Authorization"] = f"Bearer {KEY_FILE.read_text(encoding='utf-8').strip()}"
    out = []
    with httpx.Client(base_url=base_url, timeout=300) as http:
        for target in RAW_TARGET_TOKENS:
            # ~4 chars/token; the task sentence is small next to the padding.
            pad_chars = max(0, target * 4 - 400)
            content = _pad(
                "In one short sentence, describe what a file-reading tool does.",
                pad_chars)
            t0 = time.monotonic()
            try:
                r = http.post("/chat/completions", headers=headers, json={
                    "model": "beam-contributor",
                    "messages": [{"role": "user", "content": content}],
                    "max_tokens": 4096,
                    "temperature": 0.0,
                })
                elapsed = round(time.monotonic() - t0, 1)
                body = r.json() if r.status_code < 400 else {}
                msg = ((body.get("choices") or [{}])[0].get("message") or {})
                usage = body.get("usage") or {}
                row = {
                    "target_tokens": target,
                    "prompt_chars": len(content),
                    "http_status": r.status_code,
                    "elapsed_s": elapsed,
                    "input_tokens": usage.get("prompt_tokens"),
                    "output_tokens": usage.get("completion_tokens"),
                    "content_chars": len(str(msg.get("content") or "")),
                    "reasoning_chars": len(str(msg.get("reasoning_content") or "")),
                    "finish_reason": (body.get("choices") or [{}])[0].get(
                        "finish_reason"),
                    "content_head": str(msg.get("content") or "")[:200],
                    "error": None if r.status_code < 400 else r.text[:300],
                }
            except Exception as exc:
                row = {"target_tokens": target, "prompt_chars": len(content),
                       "http_status": None, "error": f"{type(exc).__name__}: {exc}"}
            out.append(row)
            print(f"   raw ~{target}tok: status={row.get('http_status')} "
                  f"in={row.get('input_tokens')} out={row.get('output_tokens')} "
                  f"content_chars={row.get('content_chars')} "
                  f"reasoning_chars={row.get('reasoning_chars')} "
                  f"elapsed={row.get('elapsed_s')}s", flush=True)
            time.sleep(1)
    return out


def main() -> int:
    E.TEMPERATURE = TEMP
    E.ARM = "cognithor-e3b2"
    client = E.Client()
    try:
        harness = run_harness_ladder(client)
        raw_calls = run_raw_ladder(client)
    finally:
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E3b2-prompt-ladder-summary.json"
    out.write_text(json.dumps({"harness_runs": harness,
                               "raw_provider_calls": raw_calls},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
