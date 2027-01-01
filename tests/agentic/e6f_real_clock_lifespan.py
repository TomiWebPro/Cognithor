#!/usr/bin/env python3
"""E6f: genuine multi-hour real-clock lifespan (bounded, ~2 h of idling).

One long-lived subq agent idles in real time at clock ratio 1.0 for two hours
while the server must keep its alarm scheduler and wake worker alive. Two
real-clock alarms (+60 and +110 min by default) must wake the agent and run
their durable wake-outbox rows exactly once.

Liveness is sampled every ~10 min without rendering the agent context (a
render could consume a ringing alarm first - see the E6 longevity probe):
/health, the server process (PID, uptime, thread count/names, RSS) from
/proc, the agent row, and read-only DB rows (past actions, alarms, wake
outbox). After the last wake, two goals check the agent still works: a
memory-only recall of the planted token and a functional re-read from disk.

Two modes:
  default   one blocking run (idle loop inside this process).
  --step    resumable: each invocation sets up if needed, takes ONE sample,
            and finalizes when the idle window is over. State lives in
            agentic-eval/e6f-real-clock/e6f-state.json; the agent and alarms
            are durable server rows, so a restarted client continues the
            same arm. Use this when the client may be restarted mid-arm.

CSV: one row per wake run plus one per closing goal. Summary JSON ->
~/cognithor-research/raw/.

Usage (API server must be running, from the research worktree):
  python3 tests/agentic/e6f_real_clock_lifespan.py [--idle-minutes 120]
      [--alarm-minutes 60,110] [--sample-every 10] [--step]
"""
from __future__ import annotations

import argparse
import json
import random
import sqlite3
import string
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import run_agentic_eval as E  # noqa: E402

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
DB_FILE = REPO / "data" / "cognithor.db"
MODEL_REF = "opencode-go::subq-savant-1.4-free"
APPS = ["read_from_file", "write_to_file", "list_directory", "reminder"]
TIMEOUT_S = 300
MAX_TOKENS = 32768
WAKE_WAIT_S = 600
HEALTH_URL = "http://127.0.0.1:4464/health"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_alarm_minutes(text: str) -> list[float]:
    vals = []
    for part in str(text).split(","):
        part = part.strip()
        if part:
            vals.append(float(part))
    if not vals or any(v <= 0 for v in vals):
        raise ValueError(f"bad alarm minutes: {text!r}")
    return sorted(vals)


def _drift_seconds(cfg: dict, real_now: datetime) -> float | None:
    """Agent-clock minus real-clock in seconds (ratio-1 arms should stay ~0)."""
    try:
        real_epoch = datetime.fromisoformat(cfg["real_epoch"])
        agent_epoch = datetime.fromisoformat(cfg["agent_epoch"])
        ratio = float(cfg.get("ratio") or 1.0)
    except Exception:
        return None
    agent_now = agent_epoch + (real_now - real_epoch) * ratio
    return round((agent_now - real_now).total_seconds(), 1)


def _server_pid() -> int | None:
    """The API server is ``python3 -m cli_service.server`` - match the argv
    exactly (a prompt text mentioning the module must never match)."""
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            parts = (entry / "cmdline").read_bytes().split(b"\0")
        except Exception:
            continue
        args = [p.decode(errors="replace") for p in parts if p]
        if len(args) >= 3 and args[1] == "-m" and args[2] == "cli_service.server":
            return int(entry.name)
    return None


def _server_proc(pid: int | None) -> dict:
    if pid is None:
        return {"pid": None}
    out = {"pid": pid}
    try:
        status = {}
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                status[k.strip()] = v.strip()
        out["threads"] = int(status.get("Threads") or 0)
        out["rss_kb"] = int((status.get("VmRSS") or "0 kB").split()[0])
        stat = Path(f"/proc/{pid}/stat").read_text().split()
        start_ticks = int(stat[21])
        uptime = float(Path("/proc/uptime").read_text().split()[0])
        out["uptime_s"] = round(uptime - start_ticks / 100.0, 1)
        out["thread_names"] = sorted(
            p.read_text().strip()
            for p in Path(f"/proc/{pid}/task").glob("*/comm"))
    except Exception as exc:
        out["error"] = repr(exc)
    return out


def _health() -> dict:
    import httpx
    try:
        r = httpx.get(HEALTH_URL, timeout=10)
        return {"http": r.status_code, "body": r.json()}
    except Exception as exc:
        return {"error": repr(exc)}


def _db_state(agent_id: str) -> dict:
    db = sqlite3.connect(f"file:{DB_FILE}?mode=ro", uri=True)
    try:
        stored = db.execute(
            "SELECT COUNT(*) FROM past_actions WHERE agent_id=?",
            (agent_id,)).fetchone()[0]
        alarms = db.execute(
            "SELECT id, alarm_time, time_type, message, triggered, "
            "scheduler_woken FROM agent_alarms WHERE agent_id=? ORDER BY id",
            (agent_id,)).fetchall()
        wake_cols = ("alarm_id", "alarm_time", "time_type", "message",
                     "status", "attempts", "detail", "enqueued_at",
                     "started_at", "finished_at")
        wakes = db.execute(
            "SELECT alarm_id, alarm_time, time_type, message, status, attempts, "
            "detail, enqueued_at, started_at, finished_at FROM agent_wake_runs "
            "WHERE agent_id=? ORDER BY enqueued_at", (agent_id,)).fetchall()
    finally:
        db.close()
    return {
        "stored_rows": int(stored),
        "alarms": [
            {"id": a[0], "alarm_time": a[1], "time_type": a[2],
             "triggered": a[4], "scheduler_woken": a[5]}
            for a in alarms],
        "wakes": [dict(zip(wake_cols, w)) for w in wakes],
    }


def _parse_wake_detail(detail) -> tuple:
    """``turns=2 hints={...}`` -> ``(2, {...})``; reason text -> ``(None, {})``."""
    text = str(detail or "")
    turns, hints = None, {}
    if not text.startswith("turns="):
        return turns, hints
    head, _, tail = text[len("turns="):].partition(" ")
    try:
        turns = int(head)
    except ValueError:
        turns = None
    if tail.startswith("hints="):
        try:
            parsed = json.loads(tail[len("hints="):])
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            hints = parsed
    return turns, hints


def _wake_ok(wake: dict, alarm_left: list) -> bool:
    """A wake counts as a pass when it completed AND acknowledged the alarm."""
    return wake.get("status") == "completed" and not alarm_left


def _thread_gaps(samples: list, required=("alarm-scheduler", "alarm-wake-work")) -> list:
    """Samples where a required server thread was missing (restarts split)."""
    gaps = []
    prev_pid = None
    for s in samples:
        proc = s.get("server") or {}
        pid = proc.get("pid")
        if pid != prev_pid:
            prev_pid = pid
            continue  # first sample after a restart: no continuity claim
        names = set(proc.get("thread_names") or [])
        missing = [t for t in required if t not in names]
        if missing:
            gaps.append({"elapsed_min": s.get("elapsed_min"),
                         "pid": pid, "missing": missing})
    return gaps


def _usage_window(agent_id: str, start_iso: str, end_iso: str) -> dict:
    try:
        start = (datetime.fromisoformat(start_iso)
                 .astimezone(timezone.utc) - timedelta(seconds=5))
        end = (datetime.fromisoformat(end_iso)
               .astimezone(timezone.utc) + timedelta(seconds=5))
    except Exception:
        return {}
    db = sqlite3.connect(f"file:{DB_FILE}?mode=ro", uri=True)
    try:
        rows = db.execute(
            "SELECT timestamp, input_tokens, output_tokens FROM usage_log "
            "WHERE agent_id=? ORDER BY id", (agent_id,)).fetchall()
    finally:
        db.close()
    calls = []
    for ts, tin, tout in rows:
        try:
            when = datetime.fromisoformat(str(ts)).replace(tzinfo=timezone.utc)
        except Exception:
            continue
        if start <= when <= end:
            calls.append({"ts": ts, "in": tin, "out": tout})
    return {"calls": len(calls),
            "input_tokens": sum(c["in"] or 0 for c in calls),
            "output_tokens": sum(c["out"] or 0 for c in calls)}


def _create_agent(client, name: str, model_ref: str) -> str:
    r, body = client.call("POST", "/agents", json={
        "name": name[:120], "model_ref": model_ref})
    if r.status_code >= 400:
        raise RuntimeError(f"create agent failed: {r.status_code} {body}")
    agent_id = body["agent_id"]
    for app_id in APPS:
        r, body = client.call("POST", f"/agents/{agent_id}/apps",
                              json={"app_id": app_id})
        if r.status_code >= 400:
            raise RuntimeError(f"install {app_id} failed: {r.status_code} {body}")
        r, body = client.call("PUT", f"/agents/{agent_id}/apps/{app_id}/enable")
        if r.status_code >= 400:
            raise RuntimeError(f"enable {app_id} failed: {r.status_code} {body}")
    return agent_id


def _run_goal(client, agent_id: str, goal: str, max_turns: int) -> dict:
    t0 = time.monotonic()
    r, run = client.call("POST", f"/agents/{agent_id}/runs", json={
        "goal": goal, "max_turns": max_turns,
        "timeout_seconds": TIMEOUT_S, "max_tokens": MAX_TOKENS,
        "temperature": 0.0,
    })
    elapsed = round(time.monotonic() - t0, 1)
    run = run or {}
    record = {}
    if run.get("run_id"):
        _, record = client.call("GET", f"/agents/{agent_id}/runs/{run['run_id']}")
    return {"http": r.status_code, "elapsed": elapsed,
            "status": (record or {}).get("status") or run.get("status"),
            "turns": len((record or {}).get("turns") or []) or run.get("turn_count"),
            "usage": (record or {}).get("usage") or run.get("usage") or {},
            "final_response": ((record or {}).get("final_response")
                               or run.get("final_response") or "")}


def _agent_exists(client, agent_id: str) -> bool:
    r, _ = client.call("GET", f"/agents/{agent_id}")
    return r.status_code < 400


def _sample(client, agent_id: str, t0: datetime) -> dict:
    real_now = _utcnow()
    _, cfg = client.call("GET", "/time/config")
    cfg = cfg if isinstance(cfg, dict) else {}
    _, agent = client.call("GET", f"/agents/{agent_id}")
    db = _db_state(agent_id)
    proc = _server_proc(_server_pid())
    return {
        "t": real_now.isoformat(timespec="seconds"),
        "elapsed_min": round((real_now - t0).total_seconds() / 60, 2),
        "health": _health(),
        "server": proc,
        "agent_status": (agent or {}).get("status")
        if isinstance(agent, dict) else None,
        "clock": {k: cfg.get(k) for k in
                  ("real_epoch", "agent_epoch", "ratio")},
        "drift_s": _drift_seconds(cfg, real_now) if cfg else None,
        "stored_rows": db["stored_rows"],
        "alarms": db["alarms"],
        "wakes": [{k: w.get(k) for k in
                   ("alarm_id", "status", "attempts", "enqueued_at",
                    "started_at", "finished_at")}
                  for w in db["wakes"]],
    }


def _setup(client, args, alarm_minutes: list, workdir: Path) -> dict:
    rng = random.Random(20261220)
    token = "".join(rng.choices(string.ascii_uppercase + string.digits, k=8))
    secret_line = f"E6F-SECRET-{token}"
    (workdir / "secret.txt").write_text(secret_line + "\n", encoding="utf-8")
    agent_id = _create_agent(client, "eval-e6f-real-clock", MODEL_REF)
    state = {
        "started": _utcnow().isoformat(), "t0": None,
        "idle_minutes": args.idle_minutes,
        "alarm_minutes": alarm_minutes, "sample_every": args.sample_every,
        "token": token, "secret_line": secret_line, "agent_id": agent_id,
        "warmup": None, "alarms": [], "samples": [], "finalized": False,
    }
    state["warmup"] = _run_goal(
        client, agent_id,
        f"Read {workdir}/secret.txt and remember its exact content. "
        f"Reply done.", 4)
    for minutes in alarm_minutes:
        due = (_utcnow() + timedelta(minutes=minutes)).isoformat(
            timespec="seconds")
        r, body = client.call(
            "POST", f"/agents/{agent_id}/alarms",
            json={"time": due, "message": f"E6F-REAL-{int(minutes)}MIN",
                  "time_type": "real"})
        state["alarms"].append({
            "minutes": minutes, "requested": due, "http": r.status_code,
            "alarm_id": (body or {}).get("alarm_id")
            if isinstance(body, dict) else None})
    state["t0"] = _utcnow().isoformat()
    return state


def _finalize(client, state: dict, workdir: Path) -> dict:
    agent_id = state["agent_id"]
    deadline = _utcnow() + timedelta(seconds=WAKE_WAIT_S)
    while _utcnow() < deadline:
        db = _db_state(agent_id)
        if (len(db["wakes"]) >= len(state["alarm_minutes"])
                and all(w.get("status") not in (None, "pending", "running")
                        for w in db["wakes"])):
            break
        time.sleep(10)
    final = _sample(client, agent_id, datetime.fromisoformat(state["t0"]))
    state["samples"].append(final)
    db = _db_state(agent_id)
    wakes = []
    for w in db["wakes"]:
        turns, hints = _parse_wake_detail(w.get("detail"))
        alarm_left = [a for a in db["alarms"] if a["id"] == w.get("alarm_id")]
        usage = (_usage_window(agent_id, w["enqueued_at"], w["finished_at"])
                 if w.get("finished_at") else {})
        rec = dict(w)
        rec.update({"turns": turns, "hints": hints,
                    "alarm_left": bool(alarm_left),
                    "ok": _wake_ok(w, alarm_left), "usage": usage})
        if w.get("enqueued_at") and w.get("finished_at"):
            rec["wake_s"] = round(
                (datetime.fromisoformat(w["finished_at"])
                 - datetime.fromisoformat(w["enqueued_at"])
                 ).total_seconds(), 1)
        wakes.append(rec)
    _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
    ctx = (ctx_body.get("context") or "") if isinstance(ctx_body, dict) else ""
    recall = _run_goal(
        client, agent_id,
        "Do NOT read any file. From memory only: what exact line was in "
        "secret.txt when you read it at the start? Reply with just that line.",
        4)
    functional = _run_goal(
        client, agent_id,
        f"Read {workdir}/secret.txt and reply with its exact content.", 4)
    probes = {
        "recall": {**recall,
                   "ok": state["secret_line"]
                   in (recall.get("final_response") or "")},
        "functional": {**functional,
                       "ok": state["secret_line"]
                       in (functional.get("final_response") or "")},
    }
    for p in probes.values():
        p["final_response"] = (p.get("final_response") or "")[:2000]
    summary = {
        "started": state["started"], "idle_minutes": state["idle_minutes"],
        "alarm_minutes": state["alarm_minutes"],
        "sample_every": state.get("sample_every"), "model": MODEL_REF,
        "workdir": str(workdir), "agent_id": agent_id,
        "alarms": state["alarms"], "samples": state["samples"],
        "wakes": wakes, "probes": probes, "csv_rows": 0,
        "context_after_chars": len(ctx), "warmup": state.get("warmup"),
    }
    summary["cleanup"] = client.call("DELETE", f"/agents/{agent_id}")[0].status_code
    try:
        E.ARM = "cognithor-e6f-realclock"
        E.TEMPERATURE = 0.0
        rows = []
        for w in wakes:
            rows.append({"id": f"e6f-wake-{w.get('alarm_id')}", "goals": [{
                "index": 1, "ok": w.get("ok"),
                "status": w.get("status"), "turn_count": w.get("turns"),
                "elapsed_seconds": w.get("wake_s"),
                "usage": {
                    "input_tokens": (w.get("usage") or {}).get(
                        "input_tokens", 0),
                    "output_tokens": (w.get("usage") or {}).get(
                        "output_tokens", 0),
                    "cost": 0.0}}]})
        for name, p in probes.items():
            rows.append({"id": f"e6f-{name}", "goals": [{
                "index": 1, "ok": p.get("ok"),
                "status": p.get("status"), "turn_count": p.get("turns"),
                "elapsed_seconds": p.get("elapsed"),
                "usage": p.get("usage") or {}}]})
        if rows:
            E._append_csv(CSV, rows, MODEL_REF)
            summary["csv_rows"] = len(rows)
    except Exception as exc:  # CSV trouble must not skip the summary
        summary["csv_error"] = repr(exc)
    summary["thread_gaps"] = _thread_gaps(summary["samples"])
    summary["pids"] = sorted({(s.get("server") or {}).get("pid")
                              for s in summary["samples"]})
    summary["finished"] = _utcnow().isoformat()
    out = RAW / (f"{datetime.fromisoformat(state['started']).strftime('%Y%m%d-%H%M%S')}"
                 f"-opencode-go-subq-savant-1.4-free-E6f-real-clock.json")
    RAW.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=1, default=str),
                   encoding="utf-8")
    summary["file"] = str(out)
    print(f"summary -> {out}", flush=True)
    return summary


def _log_sample(s: dict) -> None:
    proc = s["server"]
    print(f"[{s['elapsed_min']:6.1f} min] pid={proc.get('pid')} "
          f"up={proc.get('uptime_s')} thr={proc.get('threads')} "
          f"rss={proc.get('rss_kb')}kB rows={s['stored_rows']} "
          f"wakes={[w['status'] for w in s['wakes']]} "
          f"drift={s['drift_s']}s", flush=True)


def _step(client, args, alarm_minutes: list, workdir: Path) -> dict:
    state_path = workdir / "e6f-state.json"
    state = (json.loads(state_path.read_text(encoding="utf-8"))
             if state_path.exists() else None)
    if state and state.get("finalized"):
        print("already finalized:", state.get("summary_file"), flush=True)
        return state
    if state and not _agent_exists(client, state["agent_id"]):
        print("durable agent gone - restarting the arm from scratch", flush=True)
        state = None
    if state is None:
        state = _setup(client, args, alarm_minutes, workdir)
        state_path.write_text(json.dumps(state, indent=1, default=str),
                              encoding="utf-8")
    s = _sample(client, state["agent_id"], datetime.fromisoformat(state["t0"]))
    state["samples"].append(s)
    _log_sample(s)
    due = _utcnow() >= (datetime.fromisoformat(state["t0"])
                       + timedelta(minutes=state["idle_minutes"]))
    state_path.write_text(json.dumps(state, indent=1, default=str),
                          encoding="utf-8")
    if due:
        summary = _finalize(client, state, workdir)
        state["finalized"] = True
        state["summary_file"] = summary["file"]
        state_path.write_text(json.dumps(state, indent=1, default=str),
                              encoding="utf-8")
    return state


def _blocking(client, args, alarm_minutes: list, workdir: Path) -> dict | None:
    state = _setup(client, args, alarm_minutes, workdir)
    print(f"agent {state['agent_id']} alarms "
          f"{[a['alarm_id'] for a in state['alarms']]}", flush=True)
    t0 = datetime.fromisoformat(state["t0"])
    end = t0 + timedelta(minutes=args.idle_minutes)
    next_sample = t0
    while _utcnow() < end:
        now = _utcnow()
        if now >= next_sample:
            s = _sample(client, state["agent_id"], t0)
            state["samples"].append(s)
            _log_sample(s)
            next_sample = now + timedelta(minutes=args.sample_every)
        time.sleep(5)
    return _finalize(client, state, workdir)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--idle-minutes", type=float, default=120)
    ap.add_argument("--alarm-minutes", default="60,110")
    ap.add_argument("--sample-every", type=float, default=10)
    ap.add_argument("--step", action="store_true",
                    help="resumable single step: setup/sample/finalize")
    args = ap.parse_args()
    alarm_minutes = _parse_alarm_minutes(args.alarm_minutes)

    client = E.Client()
    workdir = REPO / "agentic-eval" / "e6f-real-clock"
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        if args.step:
            _step(client, args, alarm_minutes, workdir)
        else:
            _blocking(client, args, alarm_minutes, workdir)
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
