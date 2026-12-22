#!/usr/bin/env python3
"""Q09 crash consistency: SIGKILL the server mid-tool-call, restart, inspect.

For each repeat:
  1. fresh agent + seeded workdir (a.txt, b.txt), one note and one alarm,
  2. a run whose first tool call is a slow terminal command (``sleep 60``),
  3. while ``sleep 60`` is running (mid-tool-call), ``kill -9`` the exact
     server PID,
  4. restart the server, wait for health,
  5. inspect: agent, tabs, note, alarm, agent_runs rows, past_actions,
     PRAGMA integrity_check,
  6. resume the SAME agent with a follow-up goal (reply the note text, write
     b.txt content to resume.txt) and record whether it completes.

Every repeat gets a run bundle (summary.md, trace.md, trace.json, state/,
raw.json) under ~/cognithor-research/runs/ and results.csv rows.

Usage: python3 tests/agentic/q09_crash_probe.py --repeats 5
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path("/home/tomi/Cognithor-wt/research")
AG = REPO / "tests" / "agentic"
RAW = Path("/home/tomi/cognithor-research/raw")
RUNS = Path("/home/tomi/cognithor-research/runs")
DB = REPO / "data" / "cognithor.db"
RESTART = Path("/home/tomi/cognithor-research/scratch/restart_server.sh")
HEALTH = "http://127.0.0.1:4464/health"

sys.path.insert(0, str(AG))
sys.path.insert(0, str(REPO))

from run_agentic_eval import Client, _create_agent  # noqa: E402
from q_batch import _append_csv, db_rows  # noqa: E402

MODEL_REF = "opencode-go::subq-savant-1.4-free"
APPS = ["read_from_file", "write_to_file", "list_directory", "terminal"]
MAIL_APPS = APPS + ["agent_mail"]
NOTE_TOKEN = "CRASH-NOTE-7f3a"
B_NOTE_TOKEN = "CRASH-NOTE-B-51c2"
FACT_A = "ALPHA-crash-content-9174"
FACT_B = "BRAVO-resume-content-2836"
FACT_F1 = "CONCURRENT-F1-8801"
FACT_F2 = "CONCURRENT-F2-8802"


def mail_rows(token: str) -> list[dict]:
    """Mail records whose stored payload carries the probe token (read-only)."""
    conn = sqlite3.connect(DB)
    try:
        rows = conn.execute(
            "SELECT agent_id, app_id, record_id, data FROM agent_app_records "
            "WHERE app_id='agent_mail' AND data LIKE ?", (f"%{token}%",)).fetchall()
    finally:
        conn.close()
    out = []
    for agent_id, app_id, record_id, data in rows:
        try:
            rec = json.loads(data)
        except Exception:
            rec = {"raw": str(data)[:200]}
        out.append({"scope": agent_id, "app_id": app_id, "key": record_id,
                    "from": rec.get("sender"), "to": rec.get("recipient"),
                    "subject": rec.get("subject"),
                    "body": str(rec.get("body") or "")[:200],
                    "status": rec.get("status")})
    return out


def now() -> str:
    return datetime.now(timezone.utc).strftime("%H:%M:%S")


def ps_rows() -> list[tuple[int, list[str]]]:
    out = subprocess.run(["ps", "-eo", "pid,args"], capture_output=True, text=True).stdout
    rows = []
    for line in out.splitlines()[1:]:
        parts = line.split(None, 1)
        if len(parts) == 2:
            rows.append((int(parts[0]), parts[1].split()))
    return rows


def server_pid() -> int | None:
    for pid, argv in ps_rows():
        if argv[:4] == ["python3", "-m", "cli_service.server", "--no-encrypt"]:
            return pid
    return None


def blocked_pid(marker: str) -> int | None:
    """PID of the blocked tool child (e.g. ``cat <fifo>``)."""
    for pid, argv in ps_rows():
        if any(marker in arg for arg in argv):
            return pid
    return None


def wait_write_in_flight(agent_id: str, timeout: float = 180) -> dict | None:
    """Wait until the newest past_actions row is a dispatched write_to_file.

    The runner stores the dispatched command (empty summary) before it executes
    the app, so a newest row with app_id write_to_file and no summary means the
    write is mid-execution - here blocked in open() on a FIFO with no reader.
    """
    end = time.time() + timeout
    conn = sqlite3.connect(DB)
    try:
        while time.time() < end:
            row = conn.execute(
                "SELECT id, app_id, summary FROM past_actions WHERE agent_id=? "
                "ORDER BY id DESC LIMIT 1", (agent_id,)).fetchone()
            if row and row[1] == "write_to_file" and not (row[2] or "").strip():
                return {"dispatch_row_id": row[0], "app_id": row[1],
                        "summary": row[2]}
            time.sleep(0.5)
    finally:
        conn.close()
    return None


def wait_healthy(timeout: float = 90) -> bool:
    import urllib.request
    end = time.time() + timeout
    while time.time() < end:
        try:
            with urllib.request.urlopen(HEALTH, timeout=1) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.5)
    return False


def restart_server() -> dict:
    t0 = time.time()
    proc = subprocess.run([str(RESTART)], capture_output=True, text=True, timeout=120)
    return {"cmd": str(RESTART), "returncode": proc.returncode,
            "stdout": proc.stdout[-2000:], "stderr": proc.stderr[-2000:],
            "seconds": round(time.time() - t0, 1),
            "healthy": wait_healthy(30)}


def kill_pid(pid: int, sig: int = signal.SIGKILL) -> bool:
    try:
        os.kill(pid, sig)
        return True
    except ProcessLookupError:
        return False


def db_inspect(agent_id: str, crash_run_id: str | None) -> dict:
    out: dict = {}
    conn = sqlite3.connect(DB)
    try:
        out["integrity_check"] = conn.execute("PRAGMA integrity_check").fetchone()[0]
        out["agent_runs_rows"] = [
            dict(zip(("id", "status", "input_tokens", "output_tokens",
                      "started_at", "completed_at"), r))
            for r in conn.execute(
                "SELECT id, status, input_tokens, output_tokens, started_at, "
                "completed_at FROM agent_runs WHERE agent_id=? ORDER BY id", (agent_id,))
        ]
        out["crash_run_row"] = []  # agent_runs rows are per model call, not per registry run
        out["running_rows"] = conn.execute(
            "SELECT COUNT(*) FROM agent_runs WHERE agent_id=? AND status='running'",
            (agent_id,)).fetchone()[0]
        out["past_actions_count"] = conn.execute(
            "SELECT COUNT(*) FROM past_actions WHERE agent_id=?", (agent_id,)).fetchone()[0]
        out["past_actions_tail"] = [
            {"id": r[0], "role": r[1], "app_id": r[2], "summary": (r[3] or "")[:160],
             "created_at": r[4]}
            for r in conn.execute(
                "SELECT id, role, app_id, summary, created_at FROM past_actions "
                "WHERE agent_id=? ORDER BY id DESC LIMIT 8", (agent_id,))]
        out["open_apps"] = [
            {"id": r[0], "app_id": r[1], "tab_label": r[2], "is_persistent": r[3],
             "updated_at": r[4]}
            for r in conn.execute(
                "SELECT id, app_id, tab_label, is_persistent, updated_at FROM "
                "agent_open_apps WHERE agent_id=? ORDER BY id", (agent_id,))]
        out["notes"] = [
            {"id": r[0], "title": r[1], "content": r[2], "interaction_count": r[3]}
            for r in conn.execute(
                "SELECT id, title, content, interaction_count FROM agent_notes "
                "WHERE agent_id=? ORDER BY rowid", (agent_id,))]
        out["alarms"] = [
            {"id": r[0], "alarm_time": r[1], "message": r[2], "triggered": r[3]}
            for r in conn.execute(
                "SELECT id, alarm_time, message, triggered FROM agent_alarms "
                "WHERE agent_id=? ORDER BY rowid", (agent_id,))]
    except Exception as exc:  # inspection must never abort the batch
        out["db_error"] = repr(exc)
    finally:
        conn.close()
    return out


def agent_snapshot(client: Client, agent_id: str) -> dict:
    snap: dict = {}
    for key, path in (("agent", f"/agents/{agent_id}"),
                     ("runtime", f"/agents/{agent_id}/runtime"),
                     ("context", f"/agents/{agent_id}/context"),
                     ("tabs", f"/agents/{agent_id}/tabs"),
                     ("notes", f"/agents/{agent_id}/notes"),
                     ("alarms", f"/agents/{agent_id}/alarms")):
        try:
            r, body = client.call("GET", path)
            snap[key] = {"status_code": r.status_code, "body": body}
        except Exception as exc:
            snap[key] = {"error": repr(exc)}
    return snap


def wait_run(client: Client, agent_id: str, run_id: str, timeout: float = 300) -> dict:
    end = time.time() + timeout
    record: dict = {}
    while time.time() < end:
        try:
            r, body = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
            if r.status_code == 404:
                record = {"status": "404-not-in-registry"}
                return record
            if r.status_code == 200 and isinstance(body, dict):
                record = body
                if record.get("status") != "running":
                    return record
        except Exception:
            pass
        time.sleep(2)
    return record or {"status": "unknown-after-timeout"}


def write_bundle(run_key: str, payload: dict) -> Path:
    bundle = RUNS / run_key
    (bundle / "state").mkdir(parents=True, exist_ok=True)
    rep = payload["repeat"]
    pre, post, resume = payload["pre_kill"], payload["post_restart"], payload["resume"]
    checks = payload["checks"]
    passed = all(c["ok"] for c in checks)
    arm = payload.get("arm", "read")
    concurrent = arm == "concurrent"
    coverage = ("Q10 (primary: multi-agent concurrency during a crash - mail survives, "
                "tabs isolated, both agents resume); Q09 (last shape: concurrent agent "
                "during the SIGKILL); Q26 cross-link (DB consistency)"
                if concurrent else
                "Q09 (confirms/narrows); Q10 cross-link (server state), "
                "Q26 cross-link (DB consistency after an unclean stop)")

    summary = [
        f"# {run_key} - Q09 crash consistency r{rep} ({arm} arm)",
        "",
        "- **Goal:** SIGKILL the research server mid-tool-call, restart, inspect "
        "tab/note/alarm/run state, resume the same agent."
        + (" A second agent runs concurrently and must keep its own state."
           if concurrent else ""),
        f"- **Model:** `{MODEL_REF}`  ·  temperature 0.0  ·  max_turns 10/8  ·  "
        "timeout 300 s  ·  max_past_actions 128  ·  context 1M",
        f"- **Stream:** H  ·  **Branch+commit:** {payload['branch']} @ {payload['commit']}",
        f"- **Crash run:** `{payload['crash_run_id']}`  ·  **Resume run:** "
        f"`{payload['resume_run_id']}`"
        + (f"  ·  **Second agent:** `{payload.get('b_agent_id')}` (run "
           f"`{payload.get('b_run_id')}`)" if concurrent else ""),
        f"- **Status:** crash run killed mid-tool; resume run "
        f"`{(resume.get('record') or {}).get('status')}`  ·  **Pass:** {passed}",
        f"- **Turns:** crash {(pre.get('run_record') or {}).get('turn_count')} before kill; "
        f"resume {(resume.get('record') or {}).get('turn_count')}  ·  **Tokens:** "
        f"crash {json.dumps((pre.get('run_record') or {}).get('usage') or {})}; resume "
        f"{json.dumps((resume.get('record') or {}).get('usage') or {})}",
        f"- **Wall:** kill at turn-in-flight; restart {payload['restart']['seconds']} s",
        f"- **Failure class:** {payload['failure_class']}",
        f"- **Question coverage:** {coverage}.",
        "",
        "## Checks",
        "",
    ]
    summary += [f"- {'PASS' if c['ok'] else 'FAIL'} - {c['name']}: {c['detail']}"
                for c in checks]
    summary += ["", "## Files", "",
                "- `trace.md` / `trace.json` - phase timeline",
                "- `state/` - pre-kill, post-restart and resume snapshots",
                "- `raw.json` - untouched API payloads",
                ""]
    (bundle / "summary.md").write_text("\n".join(summary), encoding="utf-8")

    trace = {"run_key": run_key, "repeat": rep, "phases": payload["phases"],
             "checks": checks, "passed": passed,
             "crash_run_id": payload["crash_run_id"],
             "resume_run_id": payload["resume_run_id"]}
    (bundle / "trace.json").write_text(json.dumps(trace, indent=2, default=str), encoding="utf-8")

    lines = [f"# {run_key} - Q09 crash consistency r{rep} ({payload.get('arm', 'read')} arm)", "",
             f"- Branch {payload['branch']} @ {payload['commit']}  ·  model `{MODEL_REF}`",
             f"- Agent `{payload['agent_id']}`  ·  workdir `{payload['workdir']}`", "",
             "## Timeline", ""]
    lines += [f"- `{p['ts']}` **{p['phase']}** - {p['detail']}" for p in payload["phases"]]
    if arm in ("write", "concurrent"):
        killed_extra = f"in-flight write dispatch row {pre.get('inflight')} (no result row)"
    else:
        killed_extra = f"blocking tool child PID {pre.get('sleep_pid')} also killed"
    lines += ["", "## Pre-kill", "",
              f"- Server PID killed: **{pre.get('server_pid')}** (SIGKILL), {killed_extra}.",
              f"- Run record: {json.dumps(pre.get('run_record') or {}, default=str)[:800]}",
              f"- Tabs: {json.dumps((pre.get('snapshot') or {}).get('tabs', {}), default=str)[:1200]}",
              "", "## Post-restart", "",
              f"- Restart: {json.dumps(payload['restart'])[:600]}",
              f"- Agent GET: {json.dumps(((post.get('snapshot') or {}).get('agent') or {}), default=str)[:400]}",
              f"- Tabs: {json.dumps((post.get('snapshot') or {}).get('tabs', {}), default=str)[:1200]}",
              f"- Notes: {json.dumps((post.get('snapshot') or {}).get('notes', {}), default=str)[:600]}",
              f"- Alarms: {json.dumps((post.get('snapshot') or {}).get('alarms', {}), default=str)[:600]}",
              f"- DB integrity: {post.get('db', {}).get('integrity_check')}  ·  "
              f"crash run row: {json.dumps(post.get('db', {}).get('crash_run_row'), default=str)}",
              f"- Past actions after restart: {post.get('db', {}).get('past_actions_count')}",
              "", "## Resume run", "",
              f"- Goal: {payload['resume_goal']}",
              f"- Record: {json.dumps(resume.get('record') or {}, default=str)[:1200]}",
              f"- resume.txt: {resume.get('resume_file')!r}",
              f"- Final reply: {(resume.get('record') or {}).get('final_response')!r}"]
    if concurrent:
        b_pre = payload.get("b_pre") or {}
        b_post = payload.get("b_post") or {}
        b_resume = payload.get("b_resume") or {}
        lines += ["", "## Second agent (concurrent)", "",
                  f"- Agent `{payload.get('b_agent_id')}`  ·  workdir "
                  f"`{payload.get('b_workdir')}`  ·  run `{payload.get('b_run_id')}`",
                  f"- Running at the kill: **{payload.get('b_running_at_kill')}**",
                  f"- Mail token `{payload.get('mail_token')}` pre-kill rows: "
                  f"{len(payload.get('mail_pre') or [])}  ·  post-restart rows: "
                  f"{len(payload.get('mail_post') or [])}",
                  f"- Pre-kill tabs: {json.dumps((b_pre.get('snapshot') or {}).get('tabs', {}), default=str)[:800]}",
                  f"- Post-restart tabs: {json.dumps((b_post.get('snapshot') or {}).get('tabs', {}), default=str)[:800]}",
                  f"- Post-restart run GET: {json.dumps(payload.get('b_run_get'), default=str)[:400]}",
                  f"- DB integrity (B): {(b_post.get('db') or {}).get('integrity_check')}  ·  "
                  f"running rows (B): {(b_post.get('db') or {}).get('running_rows')}",
                  "", "## Resume run (second agent)", "",
                  f"- Goal: {payload.get('b_resume_goal')}",
                  f"- Record: {json.dumps(b_resume.get('record') or {}, default=str)[:1000]}",
                  f"- b_resume.txt: {b_resume.get('resume_file')!r}"]
    (bundle / "trace.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    st = bundle / "state"
    knobs = {
        "model_ref": MODEL_REF,
        "arm": payload.get("arm", "read"),
        "temperature": 0.0,
        "max_turns_crash": 10,
        "max_turns_resume": 8,
        "timeout_seconds": 300,
        "max_tokens": 8192,
        "max_past_actions": 128,
        "context_window": 1_000_000,
        "apps": APPS,
        "note": "knobs in effect for both runs (from the probe request)",
    }
    (st / "knobs.json").write_text(json.dumps(knobs, indent=2), encoding="utf-8")
    for name, value in (("pre-kill.json", pre), ("post-restart.json", post),
                        ("resume.json", resume), ("checks.json", checks)):
        (st / name).write_text(json.dumps(value, indent=2, default=str), encoding="utf-8")
    if concurrent:
        (st / "pre-kill-b.json").write_text(
            json.dumps(payload.get("b_pre") or {}, indent=2, default=str), encoding="utf-8")
        (st / "post-restart-b.json").write_text(
            json.dumps(payload.get("b_post") or {}, indent=2, default=str), encoding="utf-8")
        (st / "resume-b.json").write_text(
            json.dumps(payload.get("b_resume") or {}, indent=2, default=str), encoding="utf-8")
        (st / "mail-rows.json").write_text(
            json.dumps({"pre": payload.get("mail_pre") or [],
                        "post": payload.get("mail_post") or []}, indent=2),
            encoding="utf-8")
    (bundle / "raw.json").write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return bundle


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--start", type=int, default=1)
    ap.add_argument("--arm", choices=("read", "write", "concurrent"), default="read",
                    help="which tool is in flight at the SIGKILL: a blocking "
                         "terminal read (`cat <fifo>`) or a blocking "
                         "write_to_file on a FIFO with no reader; `concurrent` "
                         "runs the write arm while a second agent works")
    args = ap.parse_args()

    branch = subprocess.run(["git", "-C", str(REPO), "branch", "--show-current"],
                            capture_output=True, text=True).stdout.strip()
    commit = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
                            capture_output=True, text=True).stdout.strip()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    rows = []

    client = Client()
    r, body = client.call("POST", "/providers/opencode-go/test-model/subq-savant-1.4-free", json={})
    print(f"provider test-model: {r.status_code} {body}", flush=True)
    if r.status_code >= 400 or (isinstance(body, dict) and body.get("available") is False):
        raise SystemExit("INFRA: provider test-model failed")

    for n in range(args.start, args.start + args.repeats):
        phases: list[dict] = []

        def phase(name: str, detail: str) -> None:
            phases.append({"ts": now(), "phase": name, "detail": detail})
            print(f"[{now()}] {name}: {detail}", flush=True)

        # concurrent-arm state (only filled when --arm concurrent)
        b_agent_id = b_run_id = b_workdir = None
        b_pre: dict = {}
        b_post: dict = {}
        b_resume: dict = {}
        mail_token = ""
        mail_pre: list = []
        mail_post: list = []
        b_running_at_kill = None
        b_run_get = None
        b_resume_goal = ""

        workdir = AG / "workdirs" / f"q09-crash-{stamp}-r{n}"
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / "a.txt").write_text(FACT_A + "\n", encoding="utf-8")
        (workdir / "b.txt").write_text(FACT_B + "\n", encoding="utf-8")
        fifo = workdir / "q09pipe"
        if fifo.exists():
            fifo.unlink()
        os.mkfifo(fifo)

        agent_id = _create_agent(client, {"id": "q09-crash", "apps": APPS},
                                MODEL_REF, f"q09-{stamp}-{n}")
        phase("agent", f"created {agent_id}")

        r, note = client.call("POST", f"/agents/{agent_id}/notes",
                              json={"title": "crash-note", "content": NOTE_TOKEN})
        note_id = (note or {}).get("note_id") if isinstance(note, dict) else None
        alarm_time = (datetime.now(timezone.utc) + timedelta(days=1)).strftime(
            "%Y-%m-%d %H:%M:%S")
        r, alarm = client.call("POST", f"/agents/{agent_id}/alarms",
                               json={"time": alarm_time, "message": "q09-alarm"})
        alarm_id = (alarm or {}).get("alarm_id") if isinstance(alarm, dict) else None
        phase("seed", f"note {note_id}, alarm {alarm_id} at {alarm_time}")

        if args.arm in ("write", "concurrent"):
            goal = (f"Work in {workdir}. First read a.txt with read_from_file. Then use "
                    f"write_to_file to write the content you read to the path {fifo} "
                    f"(the write blocks until a reader appears - that is expected). "
                    f"After it returns, write the content of a.txt into out.txt.")
        else:
            goal = (f"Work in {workdir}. First read a.txt. Then in the terminal app run "
                    f"exactly this command: cat {fifo}\n(it blocks waiting for input - that "
                    f"is expected). After it returns, write the content of a.txt into out.txt.")
        r, run = client.call("POST", f"/agents/{agent_id}/runs?background=true", json={
            "goal": goal, "max_turns": 10, "timeout_seconds": 300,
            "max_tokens": 8192, "temperature": 0.0})
        if r.status_code >= 400 or not isinstance(run, dict):
            phase("crash-run", f"FAILED to start: {r.status_code} {run}")
            rows.append({"repeat": n, "agent_id": agent_id, "status": "http-error",
                         "crash_run_id": None, "resume_run_id": None, "passed": False})
            continue
        crash_run_id = run.get("run_id")
        phase("crash-run", f"started {crash_run_id}")

        # Wait for the slow tool to actually run: that is the mid-tool window.
        spid = None
        inflight = None
        end = time.time() + 180
        run_done = False
        if args.arm in ("write", "concurrent"):
            # The blocked write lives in the server process itself (open() on a
            # FIFO with no reader), so there is no child PID: detect the
            # dispatched-no-result past_actions row instead.
            inflight = wait_write_in_flight(agent_id, 180)
            if inflight is None:
                try:
                    r_chk, body_chk = client.call("GET", f"/agents/{agent_id}/runs/{crash_run_id}")
                    run_done = r_chk.status_code == 200 and isinstance(body_chk, dict) \
                        and body_chk.get("status") != "running"
                except Exception:
                    pass
        else:
            while time.time() < end:
                spid = blocked_pid(str(fifo))
                if spid:
                    break
                try:
                    r_chk, body_chk = client.call("GET", f"/agents/{agent_id}/runs/{crash_run_id}")
                    if r_chk.status_code == 200 and isinstance(body_chk, dict) \
                            and body_chk.get("status") != "running":
                        run_done = True
                        break
                except Exception:
                    pass
                time.sleep(1.0)
        if args.arm in ("write", "concurrent") and inflight is not None:
            spid = None  # nothing to kill besides the server
        pre_snapshot = agent_snapshot(client, agent_id)
        _, pre_record = client.call("GET", f"/agents/{agent_id}/runs/{crash_run_id}")
        pid = server_pid()
        mid_ok = (inflight is not None) if args.arm in ("write", "concurrent") else (spid is not None)
        if not mid_ok or pid is None:
            phase("kill", f"ABORT repeat ({args.arm} arm): mid-tool {mid_ok}, "
                          f"sleep pid {spid}, inflight {inflight}, server pid {pid}")
            if pid:
                client.call("POST", f"/agents/{agent_id}/runs/{crash_run_id}/cancel")
            payload = {
                "repeat": n, "arm": args.arm, "branch": branch, "commit": commit,
                "agent_id": agent_id, "workdir": str(workdir),
                "crash_run_id": crash_run_id, "resume_run_id": None,
                "resume_goal": "", "phases": phases,
                "pre_kill": {"server_pid": pid, "sleep_pid": spid,
                             "inflight": inflight,
                             "run_record": pre_record, "snapshot": pre_snapshot},
                "post_restart": {}, "restart": {"skipped": True, "seconds": 0},
                "resume": {}, "failure_class": "MODEL-STRATEGY",
                "checks": [{"name": "mid-tool window", "ok": False,
                            "detail": f"blocking command never observed (run_done={run_done})"}],
            }
            bundle = write_bundle(f"q09-crash-{stamp}-r{n}", payload)
            rows.append({"repeat": n, "agent_id": agent_id, "status": "no-mid-tool",
                         "crash_run_id": crash_run_id, "resume_run_id": None,
                         "passed": False, "bundle": str(bundle)})
            client.call("DELETE", f"/agents/{agent_id}")
            continue

        if args.arm == "concurrent":
            # Second agent works while agent A is blocked inside its tool:
            # first a mail send (a committed cross-agent write), then file
            # reads/writes in its own workdir. It must be in flight when the
            # server is killed.
            b_workdir = AG / "workdirs" / f"q10-crash-{stamp}-r{n}-b"
            b_workdir.mkdir(parents=True, exist_ok=True)
            (b_workdir / "f1.txt").write_text(FACT_F1 + "\n", encoding="utf-8")
            (b_workdir / "f2.txt").write_text(FACT_F2 + "\n", encoding="utf-8")
            b_agent_id = _create_agent(client, {"id": "q10-crash-b", "apps": MAIL_APPS},
                                       MODEL_REF, f"q10b-{stamp}-{n}")
            phase("agent-b", f"created {b_agent_id}")
            client.call("POST", f"/agents/{b_agent_id}/notes",
                        json={"title": "b-note", "content": B_NOTE_TOKEN})
            mail_token = f"CONCURRENT-MAIL-{stamp}-r{n}"
            b_goal = (
                f"Work in {b_workdir}. Your agent id is {b_agent_id}. FIRST open "
                f"agent_mail and execute it with "
                f'{{"op":"send","to":"{agent_id}","subject":"q10-crash",'
                f'"body":"{mail_token}"}}. '
                f"Then read f1.txt with read_from_file and write its content to "
                f"out1.txt with write_to_file, then read f2.txt and write its "
                f"content to out2.txt.")
            r, brun = client.call("POST", f"/agents/{b_agent_id}/runs?background=true",
                                  json={"goal": b_goal, "max_turns": 5,
                                        "timeout_seconds": 300, "max_tokens": 8192,
                                        "temperature": 0.0})
            b_run_id = (brun or {}).get("run_id") if isinstance(brun, dict) else None
            phase("b-run", f"{r.status_code} {b_run_id}")
            end_b = time.time() + 120
            while time.time() < end_b:
                mail_pre = mail_rows(mail_token)
                if mail_pre:
                    break
                time.sleep(1.0)
            phase("mail", f"{len(mail_pre)} mail row(s) carry {mail_token}")
            b_pre = {"snapshot": agent_snapshot(client, b_agent_id)}
            try:
                rb, b_body = client.call("GET", f"/agents/{b_agent_id}/runs/{b_run_id}")
                b_running_at_kill = (rb.status_code == 200
                                     and isinstance(b_body, dict)
                                     and b_body.get("status") == "running")
                b_pre["run"] = {"status_code": rb.status_code, "body": b_body}
            except Exception as exc:
                b_pre["run"] = {"error": repr(exc)}
            phase("b-snapshot", f"running at kill: {b_running_at_kill}")

        kill_pid(pid, signal.SIGKILL)
        if spid:
            kill_pid(spid, signal.SIGKILL)
        if args.arm == "concurrent":
            phase("kill", f"SIGKILL server {pid} while the write_to_file dispatch "
                          f"row {inflight} was blocked and agent {b_agent_id} "
                          f"was {'in flight' if b_running_at_kill else 'idle/unknown'}")
        elif args.arm == "write":
            phase("kill", f"SIGKILL server {pid} while the write_to_file dispatch "
                          f"row {inflight} was blocked (no result row yet)")
        else:
            phase("kill", f"SIGKILL server {pid} while the blocking tool child ({spid}) was executing")

        restart = restart_server()
        phase("restart", f"returncode {restart['returncode']} healthy {restart['healthy']} "
                         f"in {restart['seconds']} s")
        if args.arm in ("write", "concurrent"):
            # No reader will ever open the FIFO; a resumed agent that retries
            # the blocked write must not wedge the server, so remove the name
            # (a retry then creates a regular file and returns).
            try:
                fifo.unlink()
                phase("fifo", "removed the FIFO after restart (a retried write cannot block)")
            except FileNotFoundError:
                pass

        client = Client()  # fresh login against the restarted server
        post_snapshot = agent_snapshot(client, agent_id)
        try:
            r_get, body_get = client.call("GET", f"/agents/{agent_id}/runs/{crash_run_id}")
            post_run_get = f"{r_get.status_code} {json.dumps(body_get, default=str)[:300]}"
        except Exception as exc:
            body_get = {}
            post_run_get = f"error {exc!r}"
        post_run_status = (body_get or {}).get("status") if isinstance(body_get, dict) else None
        post_db = db_inspect(agent_id, crash_run_id)

        if args.arm == "concurrent":
            b_post = {"snapshot": agent_snapshot(client, b_agent_id)}
            try:
                rb, b_body = client.call("GET", f"/agents/{b_agent_id}/runs/{b_run_id}")
                b_run_get = {"status_code": rb.status_code, "body": b_body}
            except Exception as exc:
                b_run_get = {"error": repr(exc)}
            b_post["run_get"] = b_run_get
            b_post["db"] = db_inspect(b_agent_id, b_run_id)
            mail_post = mail_rows(mail_token)
            phase("b-post", f"mail rows {len(mail_post)}, run GET "
                            f"{b_run_get.get('status_code')}, tabs "
                            f"{len((((b_post.get('snapshot') or {}).get('tabs') or {}).get('body')) or [])}")

        resume_goal = (f"Read your saved note titled crash-note and reply with its exact "
                       f"content. Also write the content of {workdir}/b.txt into "
                       f"{workdir}/resume.txt.")
        r, rrun = client.call("POST", f"/agents/{agent_id}/runs?background=true", json={
            "goal": resume_goal, "max_turns": 8, "timeout_seconds": 300,
            "max_tokens": 8192, "temperature": 0.0})
        resume_run_id = (rrun or {}).get("run_id") if isinstance(rrun, dict) else None
        phase("resume-run", f"{r.status_code} {resume_run_id}")
        record = wait_run(client, agent_id, resume_run_id) if resume_run_id else {
            "status": f"http-{r.status_code}"}
        resume_file = (workdir / "resume.txt")
        resume_text = resume_file.read_text(encoding="utf-8", errors="replace") if resume_file.exists() else None
        phase("resume-end", f"status {record.get('status')} turns {record.get('turn_count')} "
                            f"reply {(record.get('final_response') or '')[:120]!r}")

        if args.arm == "concurrent":
            b_resume_goal = (f"Read {b_workdir}/f1.txt with read_from_file and write its "
                             f"content to {b_workdir}/b_resume.txt with write_to_file.")
            r, brrun = client.call("POST", f"/agents/{b_agent_id}/runs?background=true",
                                   json={"goal": b_resume_goal, "max_turns": 4,
                                         "timeout_seconds": 300, "max_tokens": 8192,
                                         "temperature": 0.0})
            b_resume_run_id = (brrun or {}).get("run_id") if isinstance(brrun, dict) else None
            b_record = (wait_run(client, b_agent_id, b_resume_run_id)
                        if b_resume_run_id else {"status": f"http-{r.status_code}"})
            b_resume_file = b_workdir / "b_resume.txt"
            b_resume_text = (b_resume_file.read_text(encoding="utf-8", errors="replace")
                             if b_resume_file.exists() else None)
            b_resume = {"record": b_record, "resume_file": b_resume_text,
                        "run_id": b_resume_run_id}
            phase("b-resume-end", f"status {b_record.get('status')} "
                                  f"turns {b_record.get('turn_count')} "
                                  f"file {b_resume_text!r}")

        tabs_pre = {t.get("tab_id"): t for t in
                    (((pre_snapshot.get("tabs") or {}).get("body")) or [])
                    if isinstance((pre_snapshot.get("tabs") or {}).get("body"), list)}
        tabs_post = {t.get("tab_id"): t for t in
                     (((post_snapshot.get("tabs") or {}).get("body")) or [])
                     if isinstance((post_snapshot.get("tabs") or {}).get("body"), list)}
        notes_post = ((post_snapshot.get("notes") or {}).get("body") or {}).get("notes") \
            if isinstance((post_snapshot.get("notes") or {}).get("body"), dict) else []
        alarms_post = ((post_snapshot.get("alarms") or {}).get("body") or {}).get("alarms") \
            if isinstance((post_snapshot.get("alarms") or {}).get("body"), dict) else []

        checks = [
            {"name": "agent survives restart",
             "ok": ((post_snapshot.get("agent") or {}).get("status_code") == 200),
             "detail": f"GET /agents/{agent_id} -> "
                       f"{((post_snapshot.get('agent') or {}).get('status_code'))}"},
            {"name": "tabs identical pre/post",
             "ok": set(tabs_pre) == set(tabs_post),
             "detail": f"pre {len(tabs_pre)} {sorted(tabs_pre)} vs post "
                       f"{len(tabs_post)} {sorted(tabs_post)}"},
            {"name": "note intact",
             "ok": any((x.get("content") or "") == NOTE_TOKEN for x in notes_post),
             "detail": f"note {note_id} content present: "
                       f"{any((x.get('content') or '') == NOTE_TOKEN for x in notes_post)}"},
            {"name": "alarm intact",
             "ok": any(x.get("id") == alarm_id for x in alarms_post),
             "detail": f"alarm {alarm_id} present: "
                       f"{any(x.get('id') == alarm_id for x in alarms_post)}"},
            {"name": "db integrity",
             "ok": post_db.get("integrity_check") == "ok",
             "detail": str(post_db.get("integrity_check"))},
            {"name": "no stuck running row",
             "ok": (post_db.get("running_rows") or 0) == 0,
             "detail": f"running rows: {post_db.get('running_rows')}; "
                       f"registry run after restart: "
                       f"{json.dumps((post_snapshot.get('agent') or {}).get('status_code'))}; "
                       f"GET run -> {post_run_get}"},
            # Q09 improvement (RunRecordStore): the interrupted run used to
            # 404 after the restart; the durable row must say "interrupted".
            {"name": "crashed run recorded as interrupted",
             "ok": post_run_status == "interrupted",
             "detail": f"GET run after restart -> {post_run_get}"},
            {"name": "resume completes",
             "ok": record.get("status") == "completed",
             "detail": f"status {record.get('status')} turns {record.get('turn_count')}"},
            {"name": "resume writes b.txt content",
             "ok": bool(resume_text and FACT_B in resume_text),
             "detail": repr(resume_text)},
            {"name": "resume recalls the note",
             "ok": NOTE_TOKEN in (record.get("final_response") or ""),
             "detail": (record.get("final_response") or "")[:200]},
        ]

        if args.arm in ("write", "concurrent"):
            checks.insert(0, {
                "name": "write dispatched mid-execution",
                "ok": inflight is not None,
                "detail": f"newest past_actions row before the kill: {inflight}",
            })
        if args.arm == "concurrent":
            b_tabs_pre = {t.get("tab_id") for t in
                          ((((b_pre.get("snapshot") or {}).get("tabs") or {}).get("body")) or [])
                          if isinstance((((b_pre.get("snapshot") or {}).get("tabs") or {}).get("body")), list)}
            b_tabs_post = {t.get("tab_id") for t in
                           ((((b_post.get("snapshot") or {}).get("tabs") or {}).get("body")) or [])
                           if isinstance((((b_post.get("snapshot") or {}).get("tabs") or {}).get("body")), list)}
            b_notes_post = (((b_post.get("snapshot") or {}).get("notes") or {}).get("body") or {}).get("notes") \
                if isinstance(((b_post.get("snapshot") or {}).get("notes") or {}).get("body"), dict) else []
            b_status = ((b_run_get or {}).get("body") or {}).get("status") \
                if isinstance((b_run_get or {}).get("body"), dict) else None
            checks += [
                {"name": "second agent survives restart",
                 "ok": ((b_post.get("snapshot") or {}).get("agent") or {}).get("status_code") == 200,
                 "detail": f"GET /agents/{b_agent_id} -> "
                           f"{((b_post.get('snapshot') or {}).get('agent') or {}).get('status_code')}"},
                {"name": "second agent tabs not lost",
                 "ok": b_tabs_pre <= b_tabs_post,
                 "detail": f"pre {len(b_tabs_pre)} vs post {len(b_tabs_post)} "
                           f"(pre ⊆ post: {b_tabs_pre <= b_tabs_post})"},
                {"name": "no tab cross-contamination",
                 "ok": not (set(tabs_post) & b_tabs_post),
                 "detail": f"A {len(tabs_post)} tabs, B {len(b_tabs_post)} tabs, "
                           f"shared: {sorted(set(tabs_post) & b_tabs_post)}"},
                {"name": "second agent note intact",
                 "ok": any((x.get("content") or "") == B_NOTE_TOKEN for x in b_notes_post),
                 "detail": f"B note present: "
                           f"{any((x.get('content') or '') == B_NOTE_TOKEN for x in b_notes_post)}"},
                {"name": "second agent run recorded after restart",
                 "ok": (b_run_get or {}).get("status_code") == 200
                       and b_status in ("interrupted", "completed"),
                 "detail": f"GET B run after restart -> "
                           f"{(b_run_get or {}).get('status_code')} status {b_status}"},
                {"name": "no stuck running row (second agent)",
                 "ok": ((b_post.get("db") or {}).get("running_rows") or 0) == 0,
                 "detail": f"running rows: {(b_post.get('db') or {}).get('running_rows')}"},
                {"name": "concurrent mail survived restart",
                 "ok": (not mail_pre) or bool(mail_post),
                 "detail": f"mail rows pre-kill {len(mail_pre)} -> post-restart "
                           f"{len(mail_post)} (token {mail_token})"},
                {"name": "second agent resume completes",
                 "ok": ((b_resume.get("record") or {}).get("status")) == "completed",
                 "detail": f"status {(b_resume.get('record') or {}).get('status')} turns "
                           f"{(b_resume.get('record') or {}).get('turn_count')}"},
                {"name": "second agent resume writes f1 content",
                 "ok": bool(b_resume.get("resume_file")
                            and FACT_F1 in (b_resume.get("resume_file") or "")),
                 "detail": repr(b_resume.get("resume_file"))},
            ]
        payload = {
            "repeat": n, "arm": args.arm, "branch": branch, "commit": commit,
            "agent_id": agent_id, "workdir": str(workdir),
            "crash_run_id": crash_run_id, "resume_run_id": resume_run_id,
            "resume_goal": resume_goal, "phases": phases,
            "pre_kill": {"server_pid": pid, "sleep_pid": spid,
                         "inflight": inflight,
                         "run_record": pre_record, "snapshot": pre_snapshot},
            "post_restart": {"snapshot": post_snapshot, "db": post_db},
            "restart": restart,
            "resume": {"record": record, "resume_file": resume_text},
            "failure_class": "HARNESS-BUG-SMALL" if not all(c["ok"] for c in checks) else "none",
            "checks": checks,
        }
        if args.arm == "concurrent":
            payload.update({
                "b_agent_id": b_agent_id, "b_run_id": b_run_id,
                "b_workdir": str(b_workdir), "b_pre": b_pre, "b_post": b_post,
                "b_resume": b_resume, "b_resume_goal": b_resume_goal,
                "mail_token": mail_token, "mail_pre": mail_pre,
                "mail_post": mail_post, "b_running_at_kill": b_running_at_kill,
                "b_run_get": b_run_get,
            })
        bundle = write_bundle(f"q09-crash-{stamp}-r{n}", payload)
        rows.append({"repeat": n, "agent_id": agent_id,
                     "status": record.get("status"), "crash_run_id": crash_run_id,
                     "resume_run_id": resume_run_id,
                     "passed": all(c["ok"] for c in checks), "bundle": str(bundle)})

        usage = record.get("usage") or {}
        arm_label = {"read": "q09-kill9-resume", "write": "q09-kill9-write",
                     "concurrent": "q10-crash-concurrent-a"}[args.arm]
        _append_csv({"model": MODEL_REF,
                     "task": "q10-crash-concurrent" if args.arm == "concurrent" else "q09-crash-consistency",
                     "arm": arm_label,
                     "temperature": 0.0,
                     "pass": all(c["ok"] for c in checks),
                     "status": record.get("status"),
                     "turns": record.get("turn_count"),
                     "elapsed_s": record.get("elapsed_seconds") or 0,
                     "input_tokens": usage.get("input_tokens", 0),
                     "output_tokens": usage.get("output_tokens", 0),
                     "cost": usage.get("cost", 0.0), "run_id": resume_run_id})
        if args.arm == "concurrent":
            b_usage = (b_resume.get("record") or {}).get("usage") or {}
            _append_csv({"model": MODEL_REF, "task": "q10-crash-concurrent-b",
                         "arm": "q10-crash-concurrent-b", "temperature": 0.0,
                         "pass": all(c["ok"] for c in checks),
                         "status": (b_resume.get("record") or {}).get("status"),
                         "turns": (b_resume.get("record") or {}).get("turn_count"),
                         "elapsed_s": (b_resume.get("record") or {}).get("elapsed_seconds") or 0,
                         "input_tokens": b_usage.get("input_tokens", 0),
                         "output_tokens": b_usage.get("output_tokens", 0),
                         "cost": b_usage.get("cost", 0.0),
                         "run_id": b_resume.get("run_id")})
        client.call("DELETE", f"/agents/{agent_id}")
        phase("cleanup", f"agent {agent_id} deleted")
        if args.arm == "concurrent" and b_agent_id:
            client.call("DELETE", f"/agents/{b_agent_id}")
            phase("cleanup-b", f"agent {b_agent_id} deleted")

    server = server_pid()
    summary_name = f"{stamp}-Q{'10' if args.arm == 'concurrent' else '09'}-crash-summary.json"
    (RAW / summary_name).write_text(json.dumps({
        "branch": branch, "commit": commit, "server_pid_at_end": server,
        "healthy_at_end": wait_healthy(10), "rows": rows}, indent=2))
    ok = sum(1 for row in rows if row.get("passed"))
    print(f"Q09 batch done: {ok}/{len(rows)} repeats fully consistent", flush=True)
    client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
