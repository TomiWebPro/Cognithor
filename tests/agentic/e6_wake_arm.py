#!/usr/bin/env python3
"""E6 wall-clock arm: hours-scale idle / alarm-wake reliability (bounded).

Simulates hours of idling with the agent-clock API (``PUT /time/config``) so
the alarm scheduler, the durable wake outbox (``agent_wake_runs``) and the
bounded wake run are all exercised without burning real hours:

  A  fresh agent: alarm +2h (agent time), jump +2h -> wake must run.
  B  same agent grown to a long-lived context (filler goals), then a series
     of alarms at +6h / +12h / +24h jumps -> measures whether the wake run's
     own caps (ALARM_WAKE_MAX_TURNS/SECONDS/TOTAL_TOKENS) bind on a
     legitimate long-lived agent.
  C  honest real-clock idle: alarm 2 min ahead (time_type=real, ratio 1),
     no jump -> the wake must still run on real time alone.
  D  optional iceman arm: one +2h jump wake on the floor rung.

Every wake records: the outbox row (status, attempts, detail, parsed turns and
hint counters, enqueue->finish seconds), the alarm row state, agent status
before/after, the assistant reply after the wake marker, context banner/message
flags and the rendered context size. CSV rows are written per wake with the
model of the arm they belong to (never a global fallback, so a floor-rung wake
can not be filed under subq). The original clock config is restored in a
``finally`` block. Summary JSON -> ~/cognithor-research/raw/.

Usage (API server must be running, from the research worktree):
  python3 tests/agentic/e6_wake_arm.py [--fillers 40] [--min-ctx-chars 24000]
                                      [--iceman] [--arms ABC]
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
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
ICEMAN_REF = "opencode-go::iceman-contributor-free"
APPS = ["read_from_file", "write_to_file", "list_directory", "reminder"]
TIMEOUT_S = 300
MAX_TOKENS = 32768
WAKE_TIMEOUT_S = 240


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
    # TimeService.now() = agent_epoch + (real_now - real_epoch) * ratio: a
    # clock jump that keeps the old real_epoch would double-count the elapsed
    # time, so an agent_epoch write always rebases real_epoch to now.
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
    return [{"role": r[0], "content": (r[1] or "")[-1500:],
             "created_at": r[2]} for r in rows]


def _context(client, agent_id: str) -> str:
    _, body = client.call("GET", f"/agents/{agent_id}/context")
    return (body.get("context") or "") if isinstance(body, dict) else ""


def _agent_status(client, agent_id: str) -> str:
    _, body = client.call("GET", f"/agents/{agent_id}")
    return (body or {}).get("status") if isinstance(body, dict) else None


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
            "usage": (record or {}).get("usage") or run.get("usage") or {}}


def _set_alarm(client, agent_id: str, minutes_ahead: float, message: str,
               time_type: str = "agent") -> dict:
    cfg = _cfg(client)
    if time_type == "real":
        base = _utcnow()
    else:
        base = _agent_now(cfg)
    due = (base + timedelta(minutes=minutes_ahead)).isoformat(timespec="seconds")
    r, body = client.call("POST", f"/agents/{agent_id}/alarms", json={
        "time": due, "message": message, "time_type": time_type})
    return {"requested": due, "time_type": time_type, "http": r.status_code,
            "message": message,
            "agent_now": _agent_now(cfg).isoformat(),
            "alarm_id": (body or {}).get("alarm_id")
            if isinstance(body, dict) else None}


def _parse_wake_detail(detail) -> tuple:
    """``turns=2 hints={...}`` -> ``(2, {...})``; reason text -> ``(None, {})``.

    The outbox detail is the only durable home of a wake's turn count and
    corrective-hint counters, so the probe parses it instead of re-reading
    them from the run summary (which is gone by the time the row is read).
    """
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


def _wait_wake(agent_id: str, alarm_id: str, timeout: float = WAKE_TIMEOUT_S) -> dict:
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
    out["turns"], out["hints"] = _parse_wake_detail(row.get("detail"))
    if row.get("enqueued_at") and row.get("finished_at"):
        try:
            out["wake_s"] = round((datetime.fromisoformat(row["finished_at"])
                                   - datetime.fromisoformat(row["enqueued_at"])
                                   ).total_seconds(), 1)
        except Exception:
            out["wake_s"] = None
    return out


def _usage_window(agent_id: str, start_iso: str, end_iso: str) -> dict:
    """Sum provider usage for an agent inside [start, end] (±5 s buffer).

    usage_log rows carry per-call input/output tokens; the wake run is the
    only work this agent does in the window, so the sum is its cost.
    """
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


def _wake_observation(client, agent_id: str, alarm: dict, wake: dict,
                      context_before_len: int) -> dict:
    ctx = _context(client, agent_id)
    rows = _db_rows(agent_id)
    after = (wake.get("enqueued_at") or "1970-01-01T00:00:00+00:00")
    replies = _assistant_replies(agent_id, after) if wake.get("found") else []
    usage = (_usage_window(agent_id, wake["enqueued_at"], wake["finished_at"])
             if wake.get("finished_at") else {})
    return {
        "alarm": alarm,
        "wake": wake,
        "wake_usage": usage,
        "alarm_row_left": [a for a in rows["alarms"]
                           if a["id"] == alarm.get("alarm_id")],
        "agent_status": _agent_status(client, agent_id),
        "stored_rows": rows["stored_rows"],
        "context_chars": len(ctx),
        "context_chars_before": context_before_len,
        "context_flags": {
            "ringing_banner": "[Alarm Ringing!]" in ctx,
            "message_text": (alarm.get("message") or "") in ctx
            if alarm.get("message") else None,
        },
        "post_wake_rows": replies,
    }


def _jump_and_wake(client, agent_id: str, label: str, hours: float,
                   message: str, time_type: str = "agent") -> dict:
    out = {"label": label}
    ctx_before = _context(client, agent_id)
    out["ctx_before_chars"] = len(ctx_before)
    out["alarm"] = _set_alarm(client, agent_id, hours * 60, message, time_type)
    if not out["alarm"].get("alarm_id"):
        out["error"] = "alarm not created"
        return out
    cfg = _cfg(client)
    jumped = _agent_now(cfg) + timedelta(hours=hours)
    t0 = time.monotonic()
    # TimeService.now() = agent_epoch + (real_now - real_epoch) * ratio, so a
    # jump must rebase real_epoch too or the elapsed time is double-counted.
    _set_clock(client, real_epoch=_utcnow(), agent_epoch=jumped)
    out["jump_s"] = round(time.monotonic() - t0, 1)
    out["agent_now_after_jump"] = _agent_now(_cfg(client)).isoformat()
    wake = _wait_wake(agent_id, out["alarm"]["alarm_id"])
    out.update(_wake_observation(client, agent_id, out["alarm"], wake,
                                 len(ctx_before)))
    return out


def _grow_context(client, agent_id: str, fillers: int, min_chars: int) -> dict:
    workdir = REPO / "agentic-eval" / "e6-wake"
    workdir.mkdir(parents=True, exist_ok=True)
    for name in ("alpha.txt", "beta.txt"):
        if not (workdir / name).exists():
            (workdir / name).write_text(f"{name} seed\n", encoding="utf-8")
    done, ctx_chars = 0, 0
    for i in range(1, fillers + 1):
        res = _run_goal(client, agent_id,
                        f"Call list_directory on {workdir} once and reply "
                        f"done. Do nothing else.", 2)
        done += 1
        if i % 5 == 0 or i == fillers:
            ctx_chars = len(_context(client, agent_id))
            print(f"   filler {i}: rows={_db_rows(agent_id)['stored_rows']} "
                  f"ctx_chars={ctx_chars} last_status={res.get('status')}",
                  flush=True)
        if ctx_chars >= min_chars:
            break
    return {"fillers_run": done, "ctx_chars": ctx_chars,
            "stored_rows": _db_rows(agent_id)["stored_rows"]}


def _arm_A(client, model_ref: str, fillers: int, min_chars: int,
           label: str = "A") -> dict:
    out = {"arm": label, "model": model_ref}
    agent_id = _create_agent(client, f"eval-e6-wake-{label}", model_ref)
    out["agent_id"] = agent_id
    try:
        ctx = _context(client, agent_id)
        out["ctx_initial_chars"] = len(ctx)
        r = _run_goal(client, agent_id,
                      "Reply done. Do nothing else.", 1)
        out["warmup"] = r
        out["wakes"] = [
            _jump_and_wake(client, agent_id, f"{label}-fresh-2h", 2,
                           f"E6-WAKE-{label}-2H-PROBE"),
        ]
        out["grow"] = _grow_context(client, agent_id, fillers, min_chars)
        # Cumulative horizons on the agent clock: 2h (above), then 6h, 24h.
        for hours, tag in ((4, "6h"), (18, "24h")):
            out["wakes"].append(_jump_and_wake(
                client, agent_id, f"{label}-grown-{tag}", hours,
                f"E6-WAKE-{label}-{tag.upper()}-PROBE"))
    finally:
        out["cleanup"] = client.call("DELETE", f"/agents/{agent_id}")[0].status_code
    return out


def _arm_C(client, model_ref: str) -> dict:
    """Honest real-clock idle: alarm 2 min ahead, wait for a real wake."""
    out = {"arm": "C", "model": model_ref}
    agent_id = _create_agent(client, "eval-e6-wake-C", model_ref)
    out["agent_id"] = agent_id
    try:
        _run_goal(client, agent_id, "Reply done. Do nothing else.", 1)
        ctx_before = _context(client, agent_id)
        out["alarm"] = _set_alarm(client, agent_id, 2, "E6-WAKE-C-REAL-2MIN",
                                 "real")
        wake = _wait_wake(agent_id, out["alarm"]["alarm_id"],
                          timeout=3 * 60 + 60)
        out.update(_wake_observation(client, agent_id, out["alarm"], wake,
                                     len(ctx_before)))
    finally:
        out["cleanup"] = client.call("DELETE", f"/agents/{agent_id}")[0].status_code
    return out


def _wake_records(arm: dict) -> dict:
    """CSV rows and hint totals for one arm's wakes.

    ``model`` is the arm's own model ref. The writer must never fall back to
    the subq default: that fallback is how the iceman D-arm wake rows ended up
    labelled ``opencode-go::subq-savant-1.4-free`` in results.csv.
    """
    rows = []
    hint_totals = {"protocol_repair": 0, "wrap_up": 0, "repeat": 0}
    for wake in arm.get("wakes") or []:
        w = wake.get("wake") or {}
        usage = wake.get("wake_usage") or {}
        turns = w.get("turns")
        if turns is None:
            turns, _ = _parse_wake_detail(w.get("detail"))
        hints = w.get("hints") or {}
        for key in hint_totals:
            hint_totals[key] += int(hints.get(key) or 0)
        acked = not wake.get("alarm_row_left")
        rows.append({"id": f"e6-wake-{wake['label']}", "goals": [{
            "index": 1,
            "ok": w.get("status") == "completed" and acked,
            "status": w.get("status"),
            "turn_count": turns,
            "elapsed_seconds": w.get("wake_s"),
            "usage": {
                "input_tokens": usage.get("input_tokens", 0),
                "output_tokens": usage.get("output_tokens", 0),
                "cost": 0.0,
            },
        }]})
    return {"model": arm.get("model"), "rows": rows,
            "hint_totals": hint_totals}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fillers", type=int, default=40)
    ap.add_argument("--min-ctx-chars", type=int, default=24000)
    ap.add_argument("--arms", default="ABC")
    ap.add_argument("--iceman", action="store_true",
                    help="add arm D on iceman-contributor-free")
    ap.add_argument("--floor-model", default=None,
                    help="arm D model ref (implies arm D; default iceman)")
    args = ap.parse_args()

    client = E.Client()
    original = _cfg(client)
    summary = {"started": _utcnow().isoformat(), "clock_original": original,
               "fillers": args.fillers, "min_ctx_chars": args.min_ctx_chars,
               "arms": {}}
    try:
        for arm in args.arms.replace(",", ""):
            print(f"== arm {arm}", flush=True)
            if arm == "A":
                summary["arms"]["A"] = _arm_A(
                    client, MODEL_REF, args.fillers, args.min_ctx_chars)
            elif arm == "C":
                summary["arms"]["C"] = _arm_C(client, MODEL_REF)
            elif arm == "D" and (args.iceman or args.floor_model):
                ref = args.floor_model or ICEMAN_REF
                summary["arms"]["D"] = _arm_A(
                    client, f"opencode-go::{ref}" if "::" not in ref else ref,
                    fillers=2, min_chars=10**9, label="D")
            print(f"   arm {arm} done", flush=True)
    finally:
        try:
            # One CSV row per wake run (the measured unit); filler goals are
            # plain 1-turn list_directory successes and stay in the summary.
            for arm in summary["arms"].values():
                records = _wake_records(arm)
                rows, model = records["rows"], records["model"]
                if not rows:
                    continue
                arm["wake_hint_totals"] = records["hint_totals"]
                if not model:
                    summary.setdefault("csv_skipped", []).append({
                        "arm": arm.get("arm"), "wakes": len(rows),
                        "reason": "arm has no model - no fallback label"})
                    continue
                E.ARM = "cognithor-e6-wake"
                E.TEMPERATURE = 0.0
                E._append_csv(CSV, rows, model)
                summary.setdefault("csv_rows", 0)
                summary["csv_rows"] += len(rows)
        except Exception as exc:  # CSV trouble must not skip the restore
            summary["csv_error"] = repr(exc)
        try:
            # Restore the original clock config exactly as it was found.
            restored = _set_clock(
                client,
                real_epoch=datetime.fromisoformat(original["real_epoch"]),
                agent_epoch=datetime.fromisoformat(original["agent_epoch"]),
                ratio=float(original["ratio"]))
            summary["clock_restored"] = restored
        except Exception as exc:  # never leave a jumped clock behind
            summary["clock_restore_error"] = repr(exc)
        summary["finished"] = _utcnow().isoformat()
        out = RAW / (f"{_utcnow().strftime('%Y%m%d-%H%M%S')}-opencode-go-"
                     f"subq-savant-1.4-free-E6-wake-arm.json")
        out.write_text(json.dumps(summary, indent=1), encoding="utf-8")
        print(f"summary -> {out}", flush=True)
        client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
