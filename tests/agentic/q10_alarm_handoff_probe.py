#!/usr/bin/env python3
"""Q10 alarm/cron handoff probe - two agents, real-clock alarms.

Segments (each repeat uses fresh agents, deleted afterwards):

  A  overlap + ownership + handoff (N=3): agents A and B each get a real
     alarm due at the same second. A's wake message asks it to write a token
     file, send agent_mail to B and acknowledge; B's asks it to write its own
     token file and acknowledge. Then B gets a plain goal run that reads its
     inbox and writes A's mail body to a file (alarm -> wake -> mail -> B).
  B  alarm during an active turn (N=1): A is mid-run on a background goal
     when A's and B's alarms fire. Records whether the wake runs concurrently,
     is skipped or is lost, and whether B's wake is unaffected.
  C  cron mirror ownership (N=1): A creates a cron job; its ``[cron:...]``
     mirror alarm must wake only A (B has no alarm and no outbox row).

Evidence: one batch bundle under ~/cognithor-research/runs/, one raw JSON,
one CSV row per wake / follow-up run (run_id column; wake rows carry
``wake-<alarm_id>`` because wake runs are not in the run registry).

Usage (API server must be running, from the research worktree):
  python3 tests/agentic/q10_alarm_handoff_probe.py [--repeats 3] [--segments ABC]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import e6_wake_arm as W  # noqa: E402
import run_agentic_eval as E  # noqa: E402
from api_service.encryption import decrypt_payload, request_aad  # noqa: E402

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
RUNS = Path.home() / "cognithor-research/runs"
MODEL_REF = "opencode-go::subq-savant-1.4-free"
FILE_APPS = ["read_from_file", "write_to_file", "list_directory"]
BASE_APPS = FILE_APPS + ["agent_mail"]
ARM = "q165-alarm-handoff"
MAX_TOKENS = 32768
TIMEOUT_S = 300


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso() -> str:
    return _utcnow().isoformat(timespec="seconds")


def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args],
                          capture_output=True, text=True).stdout.strip()


def fetch_events(client, agent_id: str, run_id: str) -> list:
    """All decrypted run events, paged by seq (same shape as the other probes)."""
    path = f"/agents/{agent_id}/runs/{run_id}/events"
    aad = request_aad("GET", path)
    events: list = []
    after = 0
    while True:
        batch = []
        with client.http.stream(
                "GET", path, params={"limit": 1000, "after_seq": after}) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line.startswith("data: "):
                    continue
                payload = json.loads(line[len("data: "):])
                if isinstance(payload, dict) and "iv" in payload and "data" in payload:
                    plain = decrypt_payload(payload, client.key, aad)
                else:
                    plain = json.dumps(payload)
                batch.append(json.loads(plain))
        events.extend(batch)
        if len(batch) < 1000:
            return events
        after = max(e.get("seq", 0) for e in batch)


def _create_agent(client, name: str, apps: list) -> str:
    r, body = client.call("POST", "/agents", json={
        "name": name[:120], "model_ref": MODEL_REF,
        "context_window": 1000000, "max_past_actions": 128,
    })
    if r.status_code >= 400:
        raise RuntimeError(f"create agent failed: {r.status_code} {body}")
    agent_id = body["agent_id"]
    for app_id in apps:
        r, body = client.call("POST", f"/agents/{agent_id}/apps",
                              json={"app_id": app_id})
        if r.status_code >= 400:
            raise RuntimeError(f"install {app_id} failed: {r.status_code} {body}")
        r, body = client.call("PUT", f"/agents/{agent_id}/apps/{app_id}/enable")
        if r.status_code >= 400:
            raise RuntimeError(f"enable {app_id} failed: {r.status_code} {body}")
    return agent_id


def _payload(goal: str, max_turns: int) -> dict:
    return {"goal": goal, "max_turns": max_turns, "timeout_seconds": TIMEOUT_S,
            "max_tokens": MAX_TOKENS, "temperature": 0.0}


def _run_goal_full(client, agent_id: str, goal: str, max_turns: int) -> dict:
    """Blocking goal run that keeps the run_id (for bundle + CSV)."""
    t0 = time.monotonic()
    r, run = client.call("POST", f"/agents/{agent_id}/runs",
                         json=_payload(goal, max_turns))
    elapsed = round(time.monotonic() - t0, 1)
    run = run or {}
    record, events = {}, []
    if run.get("run_id"):
        _, record = client.call("GET", f"/agents/{agent_id}/runs/{run['run_id']}")
        try:
            events = fetch_events(client, agent_id, run["run_id"])
        except Exception as exc:
            print(f"   events fetch failed: {exc}", flush=True)
    run = run if isinstance(run, dict) else {}
    return {"http": r.status_code, "elapsed_s": elapsed,
            "run_id": run.get("run_id"), "run": run, "record": record,
            "events": events,
            "status": (record or {}).get("status") or run.get("status"),
            "turns": (record or {}).get("turn_count") or run.get("turn_count"),
            "usage": (record or {}).get("usage") or run.get("usage") or {}}


def _start_bg(client, agent_id: str, goal: str, max_turns: int) -> dict:
    t0 = time.monotonic()
    r, run = client.call("POST", f"/agents/{agent_id}/runs?background=true",
                         json=_payload(goal, max_turns))
    run = run or {}
    return {"http": r.status_code, "run_id": run.get("run_id"),
            "t_start": t0, "started_at": _iso(),
            "status": run.get("status")}


def _wait_run(client, agent_id: str, run_id: str, timeout: float = 240) -> dict:
    t0 = time.monotonic()
    record = {}
    while time.monotonic() - t0 < timeout:
        time.sleep(2)
        _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
        if not isinstance(record, dict) or record.get("status") != "running":
            break
    return {"record": record, "waited_s": round(time.monotonic() - t0, 1),
            "finished_at": _iso()}


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _cron_jobs(agent_id: str) -> list:
    db = sqlite3.connect(f"file:{W.DB_FILE}?mode=ro", uri=True)
    try:
        rows = db.execute(
            "SELECT record_id, data FROM agent_app_records "
            "WHERE agent_id=? AND app_id='cron_job'", (agent_id,)).fetchall()
    finally:
        db.close()
    out = []
    for rid, data in rows:
        try:
            rec = json.loads(data)
        except Exception:
            rec = {"raw": str(data)[:200]}
        out.append({"record_id": rid, "job": rec})
    return out


def _alarm_ids(agent_id: str) -> list:
    return [a["id"] for a in W._db_rows(agent_id)["alarms"]]


def _alarm_rows(agent_id: str) -> list:
    """Alarm rows with the message field (e6_wake_arm's dump drops it)."""
    db = sqlite3.connect(f"file:{W.DB_FILE}?mode=ro", uri=True)
    try:
        rows = db.execute(
            "SELECT id, alarm_time, time_type, message, triggered, "
            "scheduler_woken FROM agent_alarms WHERE agent_id=?",
            (agent_id,)).fetchall()
    finally:
        db.close()
    cols = ("id", "alarm_time", "time_type", "message", "triggered",
            "scheduler_woken")
    return [dict(zip(cols, r)) for r in rows]


def _check(name: str, ok: bool, detail) -> dict:
    return {"assertion": name, "ok": bool(ok), "detail": detail}


# ---------------------------------------------------------------- segment A
def seg_a(client, n: int, timeline: list) -> dict:
    tag = f"overlap-r{n}"
    sfx = uuid.uuid4().hex[:8]
    tok_a, tok_b = f"WAKEA-{sfx}", f"WAKEB-{sfx}"
    mail_body = f"HANDOFF-{sfx}"
    wd = REPO / f"agentic-eval/q10-alarm-{tag}"
    E._seed_workdir({"workdir": str(wd.relative_to(REPO)),
                     "seed": {"README.txt": "q10 alarm probe\n"}}, wd)
    a_woke, b_woke, b_mail = wd / "a_woke.txt", wd / "b_woke.txt", wd / "b_mail.txt"
    out = {"segment": "A", "repeat": n, "token_a": tok_a, "token_b": tok_b,
           "mail_body": mail_body, "workdir": str(wd)}
    A = B = None
    try:
        A = _create_agent(client, f"q10-alarm-a-{n}-{sfx}", BASE_APPS)
        B = _create_agent(client, f"q10-alarm-b-{n}-{sfx}", BASE_APPS)
        out.update(agent_a=A, agent_b=B)
        timeline.append({"t": _iso(), "event": "agents", "data": {
            "segment": "A", "repeat": n, "a": A, "b": B}})
        msg_a = (
            f"{tok_a}: write {a_woke} with write_to_file containing exactly "
            f"'{tok_a}', then execute agent_mail with "
            f'{{"op":"send","to":"{B}","subject":"alarm-handoff",'
            f'"body":"{mail_body}"}}, then acknowledge the alarm.'
        )
        msg_b = (
            f"{tok_b}: write {b_woke} with write_to_file containing exactly "
            f"'{tok_b}', then acknowledge the alarm."
        )
        out["alarm_a"] = W._set_alarm(client, A, 40 / 60, msg_a, "real")
        out["alarm_b"] = W._set_alarm(client, B, 40 / 60, msg_b, "real")
        timeline.append({"t": _iso(), "event": "alarms_set", "data": {
            "a": out["alarm_a"], "b": out["alarm_b"]}})
        out["wake_a"] = W._wait_wake(A, out["alarm_a"]["alarm_id"], timeout=300)
        out["wake_b"] = W._wait_wake(B, out["alarm_b"]["alarm_id"], timeout=300)
        timeline.append({"t": _iso(), "event": "wakes", "data": {
            "a": out["wake_a"], "b": out["wake_b"]}})
        out["obs_a"] = W._wake_observation(
            client, A, out["alarm_a"], out["wake_a"], 0)
        out["obs_b"] = W._wake_observation(
            client, B, out["alarm_b"], out["wake_b"], 0)
        out["mail_run"] = _run_goal_full(
            client, B,
            f"Your agent id is {B}. Open agent_mail and execute it with "
            f'{{"op":"inbox"}}. If there is a message from {A}, read it and '
            f"write its body to {b_mail} with write_to_file. If there is no "
            f"message, write EMPTY to {b_mail} and stop.", 8)
        timeline.append({"t": _iso(), "event": "mail_run", "data": {
            "run_id": out["mail_run"].get("run_id"),
            "status": out["mail_run"].get("status"),
            "turns": out["mail_run"].get("turns")}})
        out["rows_a"] = W._db_rows(A)
        out["rows_b"] = W._db_rows(B)
        ctx_a = W._context(client, A)
        ctx_b = W._context(client, B)
        out["context_cross"] = {
            "a_has_own": msg_a[:40] in ctx_a,
            "a_has_b": msg_b[:40] in ctx_a,
            "b_has_own": msg_b[:40] in ctx_b,
            "b_has_a": msg_a[:40] in ctx_b,
        }
        out["files"] = {"a_woke": _read(a_woke), "b_woke": _read(b_woke),
                        "b_mail": _read(b_mail)}
        wa, wb = out["wake_a"], out["wake_b"]
        rows_a, rows_b = out["rows_a"], out["rows_b"]
        fa, fb, fm = (out["files"]["a_woke"] or "",
                      out["files"]["b_woke"] or "",
                      out["files"]["b_mail"] or "")
        out["checks"] = [
            _check("one outbox row per alarm, attributed to its owner",
                   len(rows_a["wakes"]) == 1
                   and rows_a["wakes"][0]["alarm_id"] == out["alarm_a"]["alarm_id"]
                   and len(rows_b["wakes"]) == 1
                   and rows_b["wakes"][0]["alarm_id"] == out["alarm_b"]["alarm_id"],
                   {"a": [w["alarm_id"] for w in rows_a["wakes"]],
                    "b": [w["alarm_id"] for w in rows_b["wakes"]]}),
            _check("both wakes completed on the first attempt",
                   wa.get("status") == "completed" and wa.get("attempts") == 1
                   and wb.get("status") == "completed"
                   and wb.get("attempts") == 1,
                   {"a": {k: wa.get(k) for k in ("status", "attempts", "turns")},
                    "b": {k: wb.get(k) for k in ("status", "attempts", "turns")}}),
            _check("each wake wrote its own token file",
                   tok_a in fa and tok_b in fb,
                   {"a_woke": fa[:120], "b_woke": fb[:120]}),
            _check("no cross-token in either file",
                   tok_b not in fa and tok_a not in fb,
                   {"a_has_b": tok_b in fa, "b_has_a": tok_a in fb}),
            _check("alarm -> wake -> mail handoff read by B",
                   mail_body in fm, {"b_mail": fm[:200]}),
            _check("alarms consumed (no row left on either agent)",
                   not rows_a["alarms"] and not rows_b["alarms"],
                   {"a": rows_a["alarms"], "b": rows_b["alarms"]}),
            _check("wake context carries only the owner's alarm",
                   out["context_cross"]["a_has_own"]
                   and out["context_cross"]["b_has_own"]
                   and not out["context_cross"]["a_has_b"]
                   and not out["context_cross"]["b_has_a"],
                   out["context_cross"]),
        ]
        out["passed"] = all(c["ok"] for c in out["checks"])
    finally:
        out["cleanup"] = []
        for aid in (A, B):
            if aid:
                out["cleanup"].append(
                    client.call("DELETE", f"/agents/{aid}")[0].status_code)
    return out


# ---------------------------------------------------------------- segment B
def seg_b(client) -> dict:
    sfx = uuid.uuid4().hex[:8]
    tok_a, tok_b = f"ACTIVEA-{sfx}", f"ACTIVEB-{sfx}"
    wd = REPO / f"agentic-eval/q10-alarm-active-{sfx}"
    E._seed_workdir({"workdir": str(wd.relative_to(REPO)),
                     "seed": {"alpha.txt": "alpha line\n",
                              "beta.txt": "beta line\n"}}, wd)
    out = {"segment": "B", "token_a": tok_a, "token_b": tok_b,
           "workdir": str(wd)}
    A = B = None
    try:
        A = _create_agent(client, f"q10-active-a-{sfx}", BASE_APPS)
        B = _create_agent(client, f"q10-active-b-{sfx}", BASE_APPS)
        out.update(agent_a=A, agent_b=B)
        long_goal = (
            f"Call read_from_file on {wd}/alpha.txt exactly once, then on "
            f"{wd}/beta.txt exactly once, and alternate the two files for 10 "
            f"calls in total - one call per turn. Then reply done."
        )
        out["main"] = _start_bg(client, A, long_goal, max_turns=12)
        time.sleep(4)
        out["alarm_a"] = W._set_alarm(
            client, A, 15 / 60,
            f"{tok_a}: write {wd}/a_active.txt with write_to_file containing "
            f"exactly '{tok_a}', then acknowledge the alarm.", "real")
        out["alarm_b"] = W._set_alarm(
            client, B, 15 / 60,
            f"{tok_b}: write {wd}/b_active.txt with write_to_file containing "
            f"exactly '{tok_b}', then acknowledge the alarm.", "real")
        out["wake_a"] = W._wait_wake(A, out["alarm_a"]["alarm_id"], timeout=300)
        out["wake_b"] = W._wait_wake(B, out["alarm_b"]["alarm_id"], timeout=300)
        out["main_end"] = _wait_run(client, A, out["main"]["run_id"])
        out["obs_a"] = W._wake_observation(
            client, A, out["alarm_a"], out["wake_a"], 0)
        out["obs_b"] = W._wake_observation(
            client, B, out["alarm_b"], out["wake_b"], 0)
        out["rows_a"] = W._db_rows(A)
        out["rows_b"] = W._db_rows(B)
        out["files"] = {"a_active": _read(wd / "a_active.txt"),
                        "b_active": _read(wd / "b_active.txt")}
        wake_start = out["wake_a"].get("started_at") or ""
        main_start = out["main"].get("started_at") or ""
        main_end_iso = out["main_end"].get("finished_at") or ""
        out["overlap"] = bool(wake_start and main_start
                              and main_start <= wake_start <= main_end_iso)
        out["checks"] = [
            _check("both alarms produced exactly one outbox row each",
                   len(out["rows_a"]["wakes"]) == 1
                   and len(out["rows_b"]["wakes"]) == 1,
                   {"a": len(out["rows_a"]["wakes"]),
                    "b": len(out["rows_b"]["wakes"])}),
            _check("A's wake landed while A's main run was active "
                   "(observed, informational)",
                   True,
                   {"overlap": out["overlap"], "wake_started": wake_start,
                    "main_start": main_start, "main_end": main_end_iso}),
            _check("B's wake unaffected by A's active run",
                   out["wake_b"].get("status") == "completed"
                   and tok_b in (out["files"]["b_active"] or ""),
                   {"b_wake": out["wake_b"].get("status"),
                    "b_file": out["files"]["b_active"]}),
            _check("A's main run still ends cleanly",
                   (out["main_end"].get("record") or {}).get("status")
                   in ("completed", "max_turns"),
                   {"status": (out["main_end"].get("record") or {}).get("status"),
                    "turns": (out["main_end"].get("record") or {}).get("turn_count")}),
            _check("A's wake action recorded (file or a failed wake reason)",
                   tok_a in (out["files"]["a_active"] or "")
                   or out["wake_a"].get("status") in ("failed", "abandoned"),
                   {"a_wake": out["wake_a"].get("status"),
                    "a_file": out["files"]["a_active"],
                    "detail": out["wake_a"].get("detail")}),
        ]
        out["passed"] = all(c["ok"] for c in out["checks"])
    finally:
        out["cleanup"] = []
        for aid in (A, B):
            if aid:
                out["cleanup"].append(
                    client.call("DELETE", f"/agents/{aid}")[0].status_code)
    return out


# ---------------------------------------------------------------- segment C
def seg_c(client) -> dict:
    sfx = uuid.uuid4().hex[:8]
    tok = f"CRON-{sfx}"
    wd = REPO / f"agentic-eval/q10-cron-{sfx}"
    E._seed_workdir({"workdir": str(wd.relative_to(REPO)),
                     "seed": {"README.txt": "q10 cron probe\n"}}, wd)
    out = {"segment": "C", "token": tok, "workdir": str(wd)}
    A = B = None
    try:
        A = _create_agent(client, f"q10-cron-a-{sfx}", BASE_APPS + ["cron_job"])
        B = _create_agent(client, f"q10-cron-b-{sfx}", BASE_APPS)
        out.update(agent_a=A, agent_b=B)
        out["create_run"] = _run_goal_full(
            client, A,
            f"Open the cron_job app and execute it with "
            f'{{"action":"create","name":"probe","message":"{tok}: write '
            f'{wd}/cron_fired.txt containing {tok}, then acknowledge the '
            f'alarm.","interval":"45s"}}, then reply the job id.', 6)
        jobs = _cron_jobs(A)
        out["jobs"] = jobs
        out["job_id"] = jobs[0]["record_id"] if jobs else None
        out["rows_a_before"] = W._db_rows(A)
        out["alarm_rows_before"] = _alarm_rows(A)
        out["rows_b"] = W._db_rows(B)
        mirror = [a for a in out["alarm_rows_before"]
                  if (a.get("message") or "").startswith("[cron:")]
        out["mirror_alarm_id"] = mirror[0]["id"] if mirror else None
        if out["mirror_alarm_id"]:
            out["wake"] = W._wait_wake(A, out["mirror_alarm_id"], timeout=300)
        else:
            out["wake"] = {"found": False}
        out["rows_a_after"] = W._db_rows(A)
        out["files"] = {"cron_fired": _read(wd / "cron_fired.txt")}
        if out["job_id"]:
            out["cancel_run"] = _run_goal_full(
                client, A,
                f'Open the cron_job app and execute it with '
                f'{{"action":"cancel","job_id":"{out["job_id"]}"}}, then reply '
                f"done.", 4)
            out["jobs_after_cancel"] = _cron_jobs(A)
        out["checks"] = [
            _check("the [cron:] mirror alarm belongs to the owner agent only",
                   out["mirror_alarm_id"] is not None
                   and not out["rows_b"]["alarms"],
                   {"a_alarms": [(a["id"], (a.get("message") or "")[:60])
                                 for a in out.get("alarm_rows_before") or []],
                    "b_alarms": [a["id"] for a in out["rows_b"]["alarms"]]}),
            _check("the cron wake is attributed to A and B has no outbox row",
                   out["wake"].get("found") is True
                   and not out["rows_b"]["wakes"],
                   {"a_wakes": [w["alarm_id"] for w in out["rows_a_after"]["wakes"]],
                    "b_wakes": [w["alarm_id"] for w in out["rows_b"]["wakes"]]}),
            _check("A's wake consumed the cron mirror alarm",
                   out["wake"].get("status") == "completed",
                   {"wake": {k: out["wake"].get(k)
                             for k in ("status", "attempts", "turns")}}),
            _check("job cancelled (store empty afterwards)",
                   out.get("jobs_after_cancel") == [],
                   {"jobs": out.get("jobs_after_cancel")}),
        ]
        out["passed"] = all(c["ok"] for c in out["checks"])
    finally:
        out["cleanup"] = []
        for aid in (A, B):
            if aid:
                out["cleanup"].append(
                    client.call("DELETE", f"/agents/{aid}")[0].status_code)
    return out


# ---------------------------------------------------------------- bundle + csv
def _csv_rows(summary: dict) -> list:
    rows = []

    def add(task, arm, run_id, ok, status, turns, elapsed, usage):
        usage = usage or {}
        rows.append({
            "model": MODEL_REF, "task": task, "arm": arm,
            "temperature": 0.0, "pass": str(bool(ok)).lower(),
            "status": status, "turns": turns, "elapsed_s": elapsed,
            "input_tokens": usage.get("input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
            "cost": usage.get("cost", 0.0), "run_id": run_id})

    for seg in summary.get("segments") or []:
        if seg.get("segment") == "A":
            for key, alarm_key, label in (("wake_a", "alarm_a", "a"),
                                         ("wake_b", "alarm_b", "b")):
                w = seg.get(key) or {}
                add(f"q10-alarm-overlap-{label}", ARM,
                    f"wake-{seg.get(alarm_key, {}).get('alarm_id')}",
                    w.get("status") == "completed", w.get("status"),
                    w.get("turns"), w.get("wake_s"), seg.get("obs_" + label, {}).get("wake_usage"))
            mr = seg.get("mail_run") or {}
            add("q10-alarm-mail", ARM, mr.get("run_id"),
                "HANDOFF-" in (seg.get("files", {}).get("b_mail") or ""),
                mr.get("status"), mr.get("turns"), mr.get("elapsed_s"),
                mr.get("usage"))
        elif seg.get("segment") == "B":
            for key, alarm_key, label in (("wake_a", "alarm_a", "a"),
                                         ("wake_b", "alarm_b", "b")):
                w = seg.get(key) or {}
                add(f"q10-alarm-active-{label}", ARM,
                    f"wake-{seg.get(alarm_key, {}).get('alarm_id')}",
                    w.get("status") == "completed", w.get("status"),
                    w.get("turns"), w.get("wake_s"), seg.get("obs_" + label, {}).get("wake_usage"))
        elif seg.get("segment") == "C":
            w = seg.get("wake") or {}
            add("q10-cron-mirror", ARM, f"wake-{seg.get('mirror_alarm_id')}",
                w.get("status") == "completed", w.get("status"),
                w.get("turns"), w.get("wake_s"), None)
    return rows


def _write_bundle(summary: dict, timeline: list) -> str:
    ts = _utcnow().strftime("%Y%m%d-%H%M%S")
    run_id = f"q165-alarm-handoff-{ts}"
    path = RUNS / run_id
    path.mkdir(parents=True, exist_ok=True)
    segs = summary.get("segments") or []
    passed = sum(1 for s in segs if s.get("passed"))
    checks = [c for s in segs for c in (s.get("checks") or [])]
    meta = {
        "goal": "Q10 alarm/cron handoff between two agents "
                "(overlap, ownership, active turn, cron mirror)",
        "model": MODEL_REF, "knobs": {
            "temperature": 0.0, "max_past_actions": 128,
            "context_window": 1000000, "max_tokens": MAX_TOKENS,
            "timeout_seconds": TIMEOUT_S,
            "wake_caps": {"max_turns": 5, "max_seconds": 180,
                          "max_total_tokens": 131072}},
        "stream": "H",
        "branch": _git("branch", "--show-current"),
        "commit": _git("rev-parse", "--short", "HEAD"),
        "status": "completed", "pass": passed == len(segs) and bool(segs),
        "segments": len(segs), "segments_passed": passed,
        "checks": len(checks), "checks_passed": sum(1 for c in checks if c["ok"]),
    }
    summary["meta"] = meta
    (path / "raw.json").write_text(
        json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    (path / "summary.md").write_text(
        f"# {run_id} - Q10 alarm/cron handoff\n\n"
        f"- Goal: {meta['goal']}\n"
        f"- Model: `{MODEL_REF}`, temp 0.0, mpa 128, ctx 1M; wake caps "
        f"5 turns / 180 s / 131072 tokens\n"
        f"- Stream: H (research/harness-eval)\n"
        f"- Result: **{passed}/{len(segs)} segments passed**, "
        f"{meta['checks_passed']}/{meta['checks']} checks\n"
        f"- Coverage: Q10 (primary), Q19 (overlapping alarms / alarm during "
        f"an active turn), Q13 (turn spread, bounds)\n\n"
        + "\n".join(
            f"## Segment {s.get('segment')} "
            f"{('- r' + str(s.get('repeat'))) if s.get('repeat') else ''} - "
            f"{'PASS' if s.get('passed') else 'FAIL'}\n"
            + "\n".join(
                f"- [{'x' if c['ok'] else ' '}] {c['assertion']}: "
                f"{json.dumps(c['detail'], default=str)[:300]}"
                for c in (s.get("checks") or []))
            for s in segs),
        encoding="utf-8")
    lines = [f"# {run_id} - readable trace", ""]
    for entry in timeline:
        lines.append(f"- {entry['t']} **{entry['event']}**: "
                     f"{json.dumps(entry['data'], default=str)[:800]}")
    for s in segs:
        lines += ["", f"## {s.get('segment')} r{s.get('repeat', '')}"]
        for key in ("wake_a", "wake_b", "wake", "main", "main_end",
                    "mail_run", "create_run", "cancel_run"):
            if s.get(key) is not None:
                lines.append(f"- {key}: {json.dumps(s[key], default=str)[:600]}")
        lines.append("- files: " + json.dumps(s.get("files"), default=str)[:600])
    (path / "trace.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (path / "trace.json").write_text(
        json.dumps({"timeline": timeline,
                    "segments": [{"segment": s.get("segment"),
                                  "repeat": s.get("repeat"),
                                  "checks": s.get("checks"),
                                  "passed": s.get("passed")}
                                 for s in segs]},
                   indent=1, ensure_ascii=False), encoding="utf-8")
    state = path / "state"
    state.mkdir(exist_ok=True)
    (state / "agent-config.json").write_text(json.dumps({
        "model_ref": MODEL_REF, "context_window": 1000000,
        "max_past_actions": 128, "temperature": 0.0,
        "max_tokens": MAX_TOKENS, "timeout_seconds": TIMEOUT_S,
        "wake_caps": {"max_turns": 5, "max_seconds": 180,
                      "max_total_tokens": 131072}}, indent=1), encoding="utf-8")
    (state / "alarm-and-wake-rows.json").write_text(json.dumps([
        {"segment": s.get("segment"), "repeat": s.get("repeat"),
         "agent_a": {"alarms": (s.get("rows_a") or s.get("rows_a_after") or {}).get("alarms"),
                     "wakes": (s.get("rows_a") or s.get("rows_a_after") or {}).get("wakes")},
         "agent_b": {"alarms": (s.get("rows_b") or {}).get("alarms"),
                     "wakes": (s.get("rows_b") or {}).get("wakes")}}
        for s in segs], indent=1), encoding="utf-8")
    (state / "files.json").write_text(
        json.dumps({str(s.get("segment")) + str(s.get("repeat", "")):
                    s.get("files") for s in segs}, indent=1), encoding="utf-8")
    summary["bundle"] = str(path)
    (RAW / f"{ts}-opencode-go-subq-savant-1.4-free-Q10-alarm-handoff.json"
     ).write_text(json.dumps(summary, indent=1, ensure_ascii=False),
                  encoding="utf-8")
    return run_id


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--segments", default="ABC")
    args = ap.parse_args()

    client = E.Client()
    summary = {"started": _iso(), "model_ref": MODEL_REF, "arm": ARM,
               "segments": [], "clock_original": W._cfg(client)}
    timeline: list = []
    try:
        r, body = client.call(
            "POST", "/providers/opencode-go/test-model/subq-savant-1.4-free")
        summary["preflight"] = {"http": r.status_code, "body": body}
        if r.status_code >= 400 or not isinstance(body, dict) \
                or body.get("available") is False:
            print(f"PREFLIGHT FAILED: {r.status_code} {body}", flush=True)
            return 2
        print(f"preflight ok: {body}", flush=True)
        segs = args.segments.upper()
        if "A" in segs:
            for n in range(1, args.repeats + 1):
                print(f"== segment A r{n}", flush=True)
                s = seg_a(client, n, timeline)
                summary["segments"].append(s)
                print(f"   passed={s.get('passed')} checks="
                      f"{[c['ok'] for c in s.get('checks') or []]}", flush=True)
        if "B" in segs:
            print("== segment B (alarm during an active turn)", flush=True)
            s = seg_b(client)
            summary["segments"].append(s)
            print(f"   passed={s.get('passed')} checks="
                  f"{[c['ok'] for c in s.get('checks') or []]}", flush=True)
        if "C" in segs:
            print("== segment C (cron mirror ownership)", flush=True)
            s = seg_c(client)
            summary["segments"].append(s)
            print(f"   passed={s.get('passed')} checks="
                  f"{[c['ok'] for c in s.get('checks') or []]}", flush=True)
    finally:
        summary["finished"] = _iso()
        try:
            E.ARM = ARM
            E.TEMPERATURE = 0.0
            rows = _csv_rows(summary)
            if rows:
                import csv as _csv
                new_file = not CSV.exists()
                with CSV.open("a", newline="", encoding="utf-8") as fh:
                    writer = _csv.DictWriter(
                        fh, fieldnames=["model", "task", "arm", "temperature",
                                        "pass", "status", "turns", "elapsed_s",
                                        "input_tokens", "output_tokens",
                                        "cost", "run_id"],
                        lineterminator="\n")
                    if new_file:
                        writer.writeheader()
                    writer.writerows(rows)
                summary["csv_rows"] = len(rows)
        except Exception as exc:
            summary["csv_error"] = repr(exc)
        try:
            summary["bundle_run_id"] = _write_bundle(summary, timeline)
        except Exception as exc:
            summary["bundle_error"] = repr(exc)
        print(f"bundle -> {summary.get('bundle')}", flush=True)
        client.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
