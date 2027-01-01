#!/usr/bin/env python3
"""E6g: alarm-wake turns-cap sweep.

The 3-turn wake cap is the governing bound after the E6 wake arm raised the
token budget and wall clock. This probe measures whether extra turns let a
wake finish REAL two-step work ("when it rings: read notes.txt, then write the
value to out.txt") on a grown long-lived agent, or whether the model stops
after acknowledging the alarm anyway.

One grown agent per arm (subq, temp 0.0, ~97 stored rows from list_directory
fillers), then N wake trials: each trial writes a fresh token to notes<i>.txt,
sets an agent-time alarm whose message is the two-step task, jumps the clock
past it and waits for the durable wake outbox row. Per trial it records the
wake status/detail (turns), the alarm row left (ack), the out<i>.txt content,
the post-wake replies and the usage-window tokens.

The turns cap is a SERVER env (COGNITHOR_ALARM_WAKE_MAX_TURNS), so the same
probe runs once per server arm; ``--arm`` only labels the raw output.

Usage (API server running, from the research worktree):
  python3 tests/agentic/e6g_wake_turns_cap.py --arm turns3 --repeats 5
  python3 tests/agentic/e6g_wake_turns_cap.py --arm turns5 --repeats 5
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import run_agentic_eval as E  # noqa: E402

RAW = Path.home() / "cognithor-research/raw"
DB_FILE = REPO / "data" / "cognithor.db"
MODEL_REF = "opencode-go::subq-savant-1.4-free"
APPS = ["read_from_file", "write_to_file", "list_directory", "reminder"]
TIMEOUT_S = 300
MAX_TOKENS = 32768
WAKE_TIMEOUT_S = 300
WORKDIR = REPO / "agentic-eval" / "e6g-wake"
GROW_SUB = WORKDIR / "sub"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _cfg(client) -> dict:
    _, body = client.call("GET", "/time/config")
    return body if isinstance(body, dict) else {}


def _agent_now(cfg: dict) -> datetime:
    real = datetime.fromisoformat(cfg["real_epoch"])
    agent = datetime.fromisoformat(cfg["agent_epoch"])
    return agent + (_utcnow() - real) * float(cfg.get("ratio") or 1.0)


def _set_clock(client, agent_epoch=None, ratio=None, real_epoch=None) -> dict:
    if agent_epoch is not None and real_epoch is None:
        real_epoch = _utcnow()
    payload = {}
    if real_epoch is not None:
        payload["real_epoch"] = real_epoch.isoformat()
    if agent_epoch is not None:
        payload["agent_epoch"] = agent_epoch.isoformat()
    if ratio is not None:
        payload["ratio"] = ratio
    r, body = client.call("PUT", "/time/config", json=payload)
    if r.status_code >= 400:
        raise RuntimeError(f"clock set failed: {r.status_code} {body}")
    return body if isinstance(body, dict) else {}


def _db_rows(agent_id: str) -> dict:
    db = sqlite3.connect(f"file:{DB_FILE}?mode=ro", uri=True)
    try:
        stored = db.execute(
            "SELECT COUNT(*) FROM past_actions WHERE agent_id=?",
            (agent_id,)).fetchone()[0]
        alarms = db.execute(
            "SELECT id, alarm_time, time_type, message, triggered, "
            "scheduler_woken FROM agent_alarms WHERE agent_id=?",
            (agent_id,)).fetchall()
        wakes = db.execute(
            "SELECT alarm_id, alarm_time, time_type, message, status, attempts, "
            "detail, enqueued_at, started_at, finished_at FROM agent_wake_runs "
            "WHERE agent_id=? ORDER BY enqueued_at", (agent_id,)).fetchall()
    finally:
        db.close()
    cols = ("alarm_id", "alarm_time", "time_type", "message", "status",
            "attempts", "detail", "enqueued_at", "started_at", "finished_at")
    return {
        "stored_rows": int(stored),
        "alarms": [
            {"id": a[0], "alarm_time": a[1], "time_type": a[2],
             "triggered": a[4], "scheduler_woken": a[5]}
            for a in alarms],
        "wakes": [dict(zip(cols, w)) for w in wakes],
    }


def _assistant_replies(agent_id: str, after_iso: str) -> list:
    db = sqlite3.connect(f"file:{DB_FILE}?mode=ro", uri=True)
    try:
        rows = db.execute(
            "SELECT role, content, created_at FROM past_actions "
            "WHERE agent_id=? AND created_at>=? ORDER BY id",
            (agent_id, after_iso)).fetchall()
    finally:
        db.close()
    return [{"role": r[0], "content": (r[1] or "")[-2000:],
             "created_at": r[2]} for r in rows]


def _context(client, agent_id: str) -> str:
    _, body = client.call("GET", f"/agents/{agent_id}/context")
    return (body.get("context") or "") if isinstance(body, dict) else ""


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
        _, record = client.call(
            "GET", f"/agents/{agent_id}/runs/{run['run_id']}")
    return {"http": r.status_code, "elapsed": elapsed,
            "status": (record or {}).get("status") or run.get("status"),
            "turns": len((record or {}).get("turns") or []) or run.get("turn_count"),
            "usage": (record or {}).get("usage") or run.get("usage") or {}}


def _grow_context(client, agent_id: str, target_rows: int,
                  max_goals: int = 80) -> dict:
    WORKDIR.mkdir(parents=True, exist_ok=True)
    GROW_SUB.mkdir(parents=True, exist_ok=True)
    for name in ("alpha.txt", "beta.txt"):
        if not (WORKDIR / name).exists():
            (WORKDIR / name).write_text(f"{name} seed\n", encoding="utf-8")
    rows, done = 0, 0
    for i in range(1, max_goals + 1):
        res = _run_goal(
            client, agent_id,
            f"Call list_directory on {WORKDIR} once, then on {GROW_SUB} once, "
            f"then on {WORKDIR} again and reply done. Do nothing else.", 3)
        done = i
        rows = _db_rows(agent_id)["stored_rows"]
        if i % 5 == 0:
            print(f"   grow {i}: rows={rows} last_status={res.get('status')}",
                  flush=True)
        if rows >= target_rows:
            break
    return {"goals": done, "stored_rows": rows,
            "ctx_chars": len(_context(client, agent_id))}


def _wait_wake(agent_id: str, alarm_id: str,
               timeout: float = WAKE_TIMEOUT_S) -> dict:
    t0 = time.monotonic()
    row = None
    while time.monotonic() - t0 < timeout:
        time.sleep(2)
        rows = _db_rows(agent_id)["wakes"]
        row = next((w for w in rows if w["alarm_id"] == alarm_id), None)
        if row and row["status"] not in ("pending", "running"):
            break
    waited = round(time.monotonic() - t0, 1)
    if row is None:
        return {"found": False, "waited_s": waited}
    out = {"found": True, "waited_s": waited}
    out.update(row)
    if row.get("enqueued_at") and row.get("finished_at"):
        try:
            out["wake_s"] = round(
                (datetime.fromisoformat(row["finished_at"])
                 - datetime.fromisoformat(row["enqueued_at"])).total_seconds(), 1)
        except Exception:
            out["wake_s"] = None
    return out


def _usage_window(agent_id: str, start_iso: str, end_iso: str) -> dict:
    try:
        start = (datetime.fromisoformat(start_iso).astimezone(timezone.utc)
                 - timedelta(seconds=5))
        end = (datetime.fromisoformat(end_iso).astimezone(timezone.utc)
               + timedelta(seconds=5))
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
            calls.append({"in": tin, "out": tout})
    return {"calls": len(calls),
            "input_tokens": sum(c["in"] or 0 for c in calls),
            "output_tokens": sum(c["out"] or 0 for c in calls)}


def _trial(client, agent_id: str, index: int) -> dict:
    token = f"TOK-{uuid.uuid4().hex[:10]}"
    notes = WORKDIR / f"notes{index}.txt"
    out_file = WORKDIR / f"out{index}.txt"
    notes.write_text(f"secret={token}\n", encoding="utf-8")
    if out_file.exists():
        out_file.unlink()
    task = (f"when it rings: read {notes} and then write the value after "
            f"'secret=' to {out_file}")
    cfg = _cfg(client)
    due = (_agent_now(cfg) + timedelta(minutes=2)).isoformat(timespec="seconds")
    r, body = client.call("POST", f"/agents/{agent_id}/alarms", json={
        "time": due, "message": task, "time_type": "agent"})
    alarm_id = (body or {}).get("alarm_id") if isinstance(body, dict) else None
    trial = {"trial": index, "token": token, "notes": str(notes),
             "out_file": str(out_file), "alarm": {
                 "requested": due, "http": r.status_code,
                 "alarm_id": alarm_id, "message": task}}
    if not alarm_id:
        trial["error"] = "alarm not created"
        return trial
    ctx_before = _context(client, agent_id)
    trial["ctx_before_chars"] = len(ctx_before)
    trial["stored_rows_before"] = _db_rows(agent_id)["stored_rows"]
    jumped = _agent_now(cfg) + timedelta(minutes=5)
    _set_clock(client, real_epoch=_utcnow(), agent_epoch=jumped)
    wake = _wait_wake(agent_id, alarm_id)
    trial["wake"] = wake
    trial["alarm_row_left"] = [
        a for a in _db_rows(agent_id)["alarms"] if a["id"] == alarm_id]
    trial["acked"] = not trial["alarm_row_left"]
    trial["out_content"] = (out_file.read_text(encoding="utf-8").strip()
                            if out_file.exists() else None)
    trial["task_done"] = trial["out_content"] is not None and \
        token in trial["out_content"]
    if wake.get("finished_at"):
        trial["wake_usage"] = _usage_window(
            agent_id, wake["enqueued_at"], wake["finished_at"])
    after = wake.get("enqueued_at") or "1970-01-01T00:00:00+00:00"
    trial["post_wake_rows"] = _assistant_replies(agent_id, after)
    trial["stored_rows_after"] = _db_rows(agent_id)["stored_rows"]
    # Keep the next trial independent: an unacknowledged ringing alarm would
    # stay in every later context.
    if trial["alarm_row_left"]:
        client.call("DELETE", f"/alarms/{alarm_id}")
        trial["alarm_deleted"] = True
    return trial


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", default="turns3")
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--target-rows", type=int, default=97)
    ap.add_argument("--keep-agent", action="store_true")
    args = ap.parse_args()

    client = E.Client()
    original = _cfg(client)
    summary = {"started": _utcnow().isoformat(), "arm": args.arm,
               "clock_original": original, "model": MODEL_REF,
               "target_rows": args.target_rows, "repeats": args.repeats,
               "trials": []}
    agent_id = _create_agent(client, f"eval-e6g-wake-{args.arm}", MODEL_REF)
    summary["agent_id"] = agent_id
    try:
        summary["grow"] = _grow_context(client, agent_id, args.target_rows)
        print(f"grown: {summary['grow']}", flush=True)
        for i in range(1, args.repeats + 1):
            trial = _trial(client, agent_id, i)
            summary["trials"].append(trial)
            w = trial.get("wake") or {}
            print(f"   trial {i}: wake={w.get('status')} detail={w.get('detail')} "
                  f"acked={trial.get('acked')} done={trial.get('task_done')} "
                  f"out={trial.get('out_content')!r}", flush=True)
    finally:
        if not args.keep_agent:
            summary["cleanup"] = client.call(
                "DELETE", f"/agents/{agent_id}")[0].status_code
        try:
            summary["clock_restored"] = _set_clock(
                client,
                real_epoch=datetime.fromisoformat(original["real_epoch"]),
                agent_epoch=datetime.fromisoformat(original["agent_epoch"]),
                ratio=float(original["ratio"]))
        except Exception as exc:
            summary["clock_restore_error"] = repr(exc)
        summary["finished"] = _utcnow().isoformat()
        out = RAW / (f"{_utcnow().strftime('%Y%m%d-%H%M%S')}-opencode-go-"
                     f"subq-savant-1.4-free-E6g-wake-turns-{args.arm}.json")
        out.write_text(json.dumps(summary, indent=1), encoding="utf-8")
        print(f"summary -> {out}", flush=True)
        client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
