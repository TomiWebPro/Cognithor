"""Probe E17: wrap-up hint content/timing A/B on the realworld task.

The loop emits exactly one close-out hint before the turn cap. This probe
runs `realworld-status-report` x repeats per arm and records, per run, whether
the hint fired, what the model did in the turns after it (writes, final
answer), and the usual pass/turns/tokens - so the wording arm (generic vs
explicit, `COGNITHOR_WRAP_UP_HINT`) and the timing arm (T-2 vs T-4,
`COGNITHOR_WRAP_UP_TURNS_LEFT`) can be compared on close-out rate rather than
pass rate alone.

The knobs are read by the *server* process at run time (restart the server per
arm). The probe therefore records the knobs from the server process's
environment (`/proc/<pid>/environ`, only the two knob keys are ever extracted),
never from its own caller environment; `--arm-env K=V,...` is accepted when the
server cannot be inspected, and either way the hint text rendered in the saved
context is cross-checked against the label. Unset env is the production default
(generic, T-2).

Per run it saves the eval-style report, the run record with per-turn command
results, decrypted run events and the rendered context under
~/cognithor-research/raw/, and appends one results.csv row per goal. Agents
are kept during the batch, then deleted.

Usage (API server must be running, restarted per arm with the env set):
    COGNITHOR_WRAP_UP_HINT=explicit python3 tests/agentic/e17_wrapup_hint_ab.py \
        --arm explicit --repeats 5
    COGNITHOR_WRAP_UP_HINT=explicit COGNITHOR_WRAP_UP_TURNS_LEFT=4 \
        python3 tests/agentic/e17_wrapup_hint_ab.py \
        --arm explicit-t4 --hint-turns-left 4 --repeats 5
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import run_agentic_eval as E  # noqa: E402
from api_service.encryption import decrypt_payload, request_aad  # noqa: E402
from tasks import TASKS  # noqa: E402

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
MODEL_REF = "opencode-go::subq-savant-1.4-free"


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


KNOB_KEYS = ("COGNITHOR_WRAP_UP_HINT", "COGNITHOR_WRAP_UP_TURNS_LEFT")
# Mirrors core.agent.runner._WRAP_UP_HINT_* (parity asserted in the unit test);
# duplicated here so the probe stays a light client and never imports the agent.
_HINT_TEXT = {
    "generic": "{n} turns left: if the goal is done, reply with the final answer now",
    "explicit": "{n} turns left: stop reading; write the deliverable and finish now",
}
_HINT_MARKERS = {
    "generic": "if the goal is done, reply with the final answer",
    "explicit": "stop reading; write the deliverable",
}


def _listening_pid(port: int = 4464) -> int | None:
    """PID listening on `port`, from /proc (no ss/netstat dependency)."""
    inodes = set()
    for name in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            lines = Path(name).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            fields = line.split()
            if len(fields) < 10 or fields[3] != "0A":  # 0A = LISTEN
                continue
            try:
                if int(fields[1].rsplit(":", 1)[1], 16) == port:
                    inodes.add(fields[9])
            except ValueError:
                continue
    if not inodes:
        return None
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            fds = list((entry / "fd").iterdir())
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            if target.startswith("socket:[") and target[8:-1] in inodes:
                return int(entry.name)
    return None


def _parse_environ_blob(blob: bytes, keys=KNOB_KEYS) -> dict:
    """Only the named keys from a NUL-separated environ blob (nothing else)."""
    env = {}
    for chunk in blob.split(b"\0"):
        key, sep, value = chunk.partition(b"=")
        if not sep:
            continue
        name = key.decode("utf-8", "replace")
        if name in keys:
            env[name] = value.decode("utf-8", "replace")
    return env


def _server_env(pid: int, keys=KNOB_KEYS) -> dict | None:
    """The whitelisted keys of the server's environ; None if unreadable.

    The full environment is never returned, copied or printed - it can hold
    provider credentials.
    """
    try:
        blob = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return None
    return _parse_environ_blob(blob, keys)


def _parse_arm_env(text: str) -> dict:
    """`K=V,K=V` (the --arm-env form); unknown keys are dropped."""
    env = {}
    for part in (text or "").split(","):
        key, sep, value = part.partition("=")
        if sep and key.strip() in KNOB_KEYS:
            env[key.strip()] = value.strip()
    return env


def _env_knobs(port: int = 4464, override: dict | None = None) -> dict:
    """The wrap-up knobs as the *server* process sees them.

    E17's first summaries labelled the explicit arm "generic" because this
    read the probe's own os.environ. The server process is the only authority:
    `override` (--arm-env) is an explicit claim used when it cannot be read.
    `source` says where the values came from; `*_set` says whether the server
    exported the variable or is on the production default.
    """
    knobs = {
        "source": "unavailable", "server_pid": None,
        "wrap_up_hint": None, "wrap_up_hint_set": None,
        "wrap_up_turns_left": None, "wrap_up_turns_left_set": None,
    }
    env = None
    if override:
        env = {k: v for k, v in override.items() if k in KNOB_KEYS}
        knobs["source"] = "arm-env-arg"
    else:
        pid = _listening_pid(port)
        if pid is not None:
            knobs["server_pid"] = pid
            env = _server_env(pid)
            knobs["source"] = "server-proc-env"
    if env is None:
        return knobs
    hint = env.get("COGNITHOR_WRAP_UP_HINT")
    turns = env.get("COGNITHOR_WRAP_UP_TURNS_LEFT")
    knobs["wrap_up_hint"] = hint if hint is not None else "generic"
    knobs["wrap_up_hint_set"] = hint is not None
    knobs["wrap_up_turns_left"] = turns if turns is not None else "2"
    knobs["wrap_up_turns_left_set"] = turns is not None
    return knobs


def _turns_left(knobs: dict, fallback: int) -> int:
    """Server turns-left when known, else the CLI arm intent."""
    try:
        return int(knobs.get("wrap_up_turns_left"))
    except (TypeError, ValueError):
        return fallback


def _expected_hint_text(knobs: dict, fallback_turns_left: int) -> str | None:
    mode = str(knobs.get("wrap_up_hint") or "").strip().lower()
    if not mode:
        return None
    template = _HINT_TEXT.get(mode, _HINT_TEXT["generic"])
    return template.format(n=_turns_left(knobs, fallback_turns_left))


def _context_hint_check(context: str, knobs: dict, hint_fired: bool,
                        fallback_turns_left: int,
                        turns_after_hint: int | None = None) -> dict:
    """Cross-check the env label against the hint text rendered in the context.

    `label_truthful` is None when it cannot be decided (hint not fired, hint
    fired on the last turn so no later context ever rendered it, no server
    env, no saved context) - never silently true.
    """
    check = {"hint_fired": bool(hint_fired), "expected_text": None,
             "found_in_context": None, "other_wording_in_context": None,
             "label_truthful": None}
    if not hint_fired:
        return check
    if turns_after_hint is not None and turns_after_hint <= 0:
        check["hint_on_last_turn"] = True
        return check
    expected = _expected_hint_text(knobs, fallback_turns_left)
    check["expected_text"] = expected
    if expected is None or not context:
        return check
    label_mode = str(knobs.get("wrap_up_hint") or "").strip().lower()
    if label_mode not in _HINT_MARKERS:
        label_mode = "generic"
    check["found_in_context"] = expected in context
    for mode, marker in _HINT_MARKERS.items():
        if mode != label_mode and marker in context:
            check["other_wording_in_context"] = mode
    check["label_truthful"] = (check["found_in_context"]
                               and check["other_wording_in_context"] is None)
    return check


def _turn_rows(record: dict) -> list[dict]:
    rows = []
    for i, turn in enumerate((record or {}).get("turns") or [], 1):
        entries = []
        for entry in turn.get("command_results") or []:
            data = entry.get("data") or {}
            entries.append({
                "app_id": entry.get("app_id"),
                "command": entry.get("command"),
                "path": data.get("path"),
                "error": data.get("error"),
            })
        rows.append({"turn": i,
                     "response": (turn.get("response") or "")[:300],
                     "entries": entries})
    return rows


def _closeout_metrics(record: dict, max_turns: int, hint_fired: bool,
                      turns_left: int = 2) -> dict:
    """What happened after the hint (fired after turn max_turns-turns_left)."""
    rows = _turn_rows(record)
    hint_after_turn = max_turns - turns_left
    after = rows[hint_after_turn:]
    wrote_after = any(e["app_id"] == "write_to_file" and not e["error"]
                      for row in after for e in row["entries"])
    commands_after = [len(row["entries"]) for row in after]
    ended_on_answer = bool(rows) and not rows[-1]["entries"]
    return {
        "hint_fired": bool(hint_fired),
        "hint_after_turn": hint_after_turn,
        "turns_after_hint": len(after),
        "commands_after_hint": commands_after,
        "wrote_after_hint": wrote_after,
        "ended_on_answer": ended_on_answer,
        "closed_out": bool(hint_fired) and len(after) > 0 and (
            ended_on_answer or wrote_after),
    }


def main() -> int:
    args = sys.argv[1:]

    def opt(name: str, default=None):
        return args[args.index(name) + 1] if name in args else default

    arm = opt("--arm", "generic")
    task_id = opt("--task", "realworld-status-report")
    repeats = int(opt("--repeats", "5"))
    start = int(opt("--start", "1"))
    hint_turns_left = int(opt("--hint-turns-left", "2"))
    arm_env = _parse_arm_env(opt("--arm-env", ""))
    port = int(opt("--port", "4464"))
    task = next(t for t in TASKS if t["id"] == task_id)
    max_turns = task["goals"][0].get("max_turns", 20)

    E.TEMPERATURE = 0.0
    E.ARM = f"cognithor-e17-{arm}"
    client = E.Client()
    summary = []
    agents = []
    try:
        for run_index in range(start, start + repeats):
            workdir = REPO / task["workdir"]
            E._seed_workdir(task, workdir)
            agent_id = E._create_agent(
                client, task, MODEL_REF, f"{int(time.time())}-e17-{arm}")
            agents.append(agent_id)
            print(f"== {arm} run {run_index}: agent {agent_id}", flush=True)
            for index, goal_spec in enumerate(task["goals"], start=1):
                goal = goal_spec["goal"].replace("{workdir}", str(workdir))
                t0 = time.monotonic()
                payload = E._run_payload(goal_spec, goal)
                payload["temperature"] = 0.0
                r, run = client.call(
                    "POST", f"/agents/{agent_id}/runs", json=payload)
                elapsed = round(time.monotonic() - t0, 1)
                run = run or {}
                run_id = run.get("run_id")
                # Server truth for this run: the probe's own env is never read
                # as a knob value (that was the E17 mislabel).
                knobs = _env_knobs(port, arm_env)
                turns_left = _turns_left(knobs, hint_turns_left)
                checks = []
                if r.status_code < 400:
                    for a in goal_spec.get("assertions") or []:
                        ok, detail = E._check_assertion(
                            client, agent_id, workdir, a, run)
                        checks.append({"assertion": a, "ok": ok, "detail": detail})
                goal_res = {
                    "index": index, "goal": goal,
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
                    "temperature": 0.0, "error": run.get("error"),
                    "checks": checks,
                    "ok": (r.status_code < 400) and all(c["ok"] for c in checks),
                }
                res = {
                    "id": f"{task['id']}-e17-{arm}-r{run_index}",
                    "category": task["category"],
                    "agent_id": agent_id, "workdir": str(workdir),
                    "goals": [goal_res], "passed": goal_res["ok"],
                }
                ts = time.strftime("%Y%m%d-%H%M%S")
                name = (f"{ts}-opencode-go-subq-savant-1.4-free-"
                        f"E17-{arm}-r{run_index}")
                report = {
                    "model_ref": MODEL_REF, "timestamp": ts,
                    "experiment": "e17-wrapup-hint-content-ab",
                    "arm": arm, "env_knobs": knobs,
                    "run_index": run_index,
                    "passed": goal_res["ok"], "total": 1, "results": [res],
                }
                (RAW / f"{name}.json").write_text(
                    json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
                E._append_csv(CSV, [res], MODEL_REF)

                record, events, context = {}, [], ""
                if run_id:
                    _, record = client.call(
                        "GET", f"/agents/{agent_id}/runs/{run_id}")
                    try:
                        events = fetch_events(client, agent_id, run_id)
                    except Exception as exc:
                        print(f"   events fetch failed: {exc}", flush=True)
                _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
                if isinstance(ctx_body, dict):
                    context = ctx_body.get("context") or ""
                hint_fired = bool((goal_res["hints"] or {}).get("wrap_up"))
                metrics = _closeout_metrics(
                    record, max_turns, hint_fired, turns_left)
                hint_check = _context_hint_check(
                    context, knobs, hint_fired, hint_turns_left,
                    metrics["turns_after_hint"])
                (RAW / f"{name}-run.json").write_text(json.dumps(
                    {"agent_id": agent_id, "run_id": run_id,
                     "env_knobs": knobs, "run": record,
                     "events": events, "turn_rows": _turn_rows(record),
                     "closeout": metrics, "hint_cross_check": hint_check},
                    indent=2, ensure_ascii=False), encoding="utf-8")
                (RAW / f"{name}-context.txt").write_text(context, encoding="utf-8")
                entry = {
                    "arm": arm, "run_index": run_index,
                    "task": task["id"], "agent_id": agent_id, "run_id": run_id,
                    "env_knobs": knobs,
                    "hint_turns_left": hint_turns_left,
                    "effective_turns_left": turns_left,
                    "passed": goal_res["ok"], "status": goal_res["status"],
                    "turns": goal_res["turn_count"], "elapsed_s": elapsed,
                    "stall_reason": goal_res["stall_reason"],
                    "hints": goal_res["hints"],
                    "usage": goal_res["usage"],
                    "closeout": metrics,
                    "hint_cross_check": hint_check,
                    "raw": name,
                }
                summary.append(entry)
                print(f"   {'PASS' if goal_res['ok'] else 'FAIL'} "
                      f"status={goal_res['status']} turns={goal_res['turn_count']} "
                      f"hints={goal_res['hints']} stall={goal_res['stall_reason']} "
                      f"closeout={metrics['closed_out']} "
                      f"after={metrics['turns_after_hint']} "
                      f"wrote_after={metrics['wrote_after_hint']} "
                      f"env={knobs['source']}:{knobs['wrap_up_hint']}/"
                      f"T-{turns_left} label_ok={hint_check['label_truthful']} "
                      f"elapsed={elapsed}s run={run_id}", flush=True)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E17-{arm}-summary.json"
    out.write_text(json.dumps({"model_ref": MODEL_REF, "arm": arm,
                               "hint_turns_left": hint_turns_left,
                               "arm_env": arm_env,
                               "env_knobs": _env_knobs(port, arm_env),
                               "runs": summary},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
