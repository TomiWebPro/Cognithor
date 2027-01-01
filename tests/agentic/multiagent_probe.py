"""Multi-agent interaction probe (E12, first bounded batch).

Question: do Cognithor's cross-agent channels actually carry a handoff
between two independent agents, and what happens when two agents touch the
same file at the same time?

Arms (fresh agents per repeat, subq, temp 0.0, apps installed per arm):

* A mail handoff (N=3): planner P -> worker W through agent_mail, then W
  replies and P reads the reply.  The token the worker must write exists ONLY
  in the mail body, and the ack exists ONLY in the reply, so the produced
  files prove each hop.
* B parallel conflicting edit (N=2): two agents get the same
  read-increment-write goal on one counter.txt and run in PARALLEL
  (POST /runs?background=true).  Final value 2 = serialized, 1 = lost update,
  anything else = corruption.
* C chat ping (N=2): P sends an agent_chat message; W polls and writes it.

Saves per repeat a report JSON, run records + decrypted events + rendered
contexts under ~/cognithor-research/raw/, and one results.csv row per goal.
Agents are kept during the batch and deleted at the end.

Usage (API server must be running):
    python3 tests/agentic/multiagent_probe.py [--arms a,b,c] [--repeats 3]
        [--repeats-b 2] [--repeats-c 2] [--timeout 300]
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

import q_batch as qb  # noqa: E402
import run_agentic_eval as E  # noqa: E402
from api_service.encryption import decrypt_payload, request_aad  # noqa: E402

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
MODEL_REF = "opencode-go::subq-savant-1.4-free"
FILE_APPS = ["read_from_file", "write_to_file", "list_directory"]
MAIL_APPS = FILE_APPS + ["agent_mail"]
CHAT_APPS = FILE_APPS + ["agent_chat"]
TIMEOUT_S = 300
MAX_TOKENS = 32768


# ---------------------------------------------------------------- API helpers
def fetch_events(client, agent_id: str, run_id: str) -> list:
    """All decrypted run events, paged by seq."""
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


def create_agent(client, name: str, apps: list) -> str:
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
        r, body = client.call("PUT",
                              f"/agents/{agent_id}/apps/{app_id}/enable")
        if r.status_code >= 400:
            raise RuntimeError(f"enable {app_id} failed: {r.status_code} {body}")
    return agent_id


def _payload(goal: str, max_turns: int, timeout: int) -> dict:
    return {"goal": goal, "max_turns": max_turns, "timeout_seconds": timeout,
            "max_tokens": MAX_TOKENS, "temperature": 0.0}


# ---------------------------------------------------------------- bundles
def _write_bundle(client, agent_id: str, run_id: str, record: dict,
                  events: list, goal: str, arm: str, max_turns: int,
                  timeout: int, checks: list) -> str | None:
    """Save the mandatory run bundle for one goal run (qb.write_bundle)."""
    if not run_id:
        return None
    context, runtime, agent_cfg, db = "", {}, {}, {}
    try:
        _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
        context = ((ctx_body or {}).get("context") or ""
                   if isinstance(ctx_body, dict) else "")
        _, runtime = client.call("GET", f"/agents/{agent_id}/runtime")
        _, agent_cfg = client.call("GET", f"/agents/{agent_id}")
        db = qb.db_rows(agent_id)
    except Exception as exc:  # evidence stays partial, the run still counts
        print(f"   bundle state fetch failed: {exc}", flush=True)
    passed = all(c["ok"] for c in checks)
    meta = {
        "agent_id": agent_id, "model_ref": MODEL_REF,
        "task": "probe-e12-multiagent", "arm": arm, "goal": goal,
        "temperature": 0.0, "max_turns": max_turns,
        "timeout_seconds": timeout, "max_tokens": MAX_TOKENS,
        "max_past_actions": 128,
        "branch": qb._git(["branch", "--show-current"]),
        "commit": qb._git(["rev-parse", "--short", "HEAD"]),
        "passed": passed,
        "failure_class": qb.classify(record.get("status"), passed, checks,
                                     record.get("error")),
        "coverage": "Q10 (multi-agent: mail handoff / parallel race / chat); "
                    "bounds Q09 (shared state) / Q19 (mail as wake channel)",
        "system_prompt_file": None, "system_prompt_chars": 0,
        "system_prompt": None,
    }
    return str(qb.write_bundle(run_id, meta, record, runtime or {},
                              agent_cfg or {}, events, context, db, checks))


def run_goal(client, agent_id: str, goal: str, max_turns: int,
             timeout: int, arm: str | None = None,
             checks: list | None = None) -> dict:
    """Blocking goal run; returns run result + record + events."""
    t0 = time.monotonic()
    r, run = client.call("POST", f"/agents/{agent_id}/runs",
                         json=_payload(goal, max_turns, timeout))
    elapsed = round(time.monotonic() - t0, 1)
    run = run or {}
    run_id = run.get("run_id")
    record, events = {}, []
    if run_id:
        _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
        try:
            events = fetch_events(client, agent_id, run_id)
        except Exception as exc:  # evidence stays partial, the run still counts
            print(f"   events fetch failed: {exc}", flush=True)
    if arm:
        _write_bundle(client, agent_id, run_id, record or run, events, goal,
                      arm, max_turns, timeout, checks or [])
    return {"http_status": r.status_code, "goal": goal, "run_id": run_id,
            "run": run, "record": record, "events": events,
            "elapsed_s": elapsed}


def start_run_background(client, agent_id: str, goal: str, max_turns: int,
                         timeout: int) -> dict:
    """POST ?background=true and return a handle without waiting."""
    t0 = time.monotonic()
    r, started = client.call("POST", f"/agents/{agent_id}/runs?background=true",
                             json=_payload(goal, max_turns, timeout))
    return {"agent_id": agent_id, "http_status": r.status_code, "goal": goal,
            "run_id": (started or {}).get("run_id"), "started": started,
            "t_start": t0}


def wait_run(client, handle: dict, poll_s: float = 2.0,
             arm: str | None = None, checks: list | None = None,
             max_turns: int = 0, timeout: int = 0) -> dict:
    """Poll a started run until it leaves 'running'; fetch events after."""
    run_id = handle.get("run_id")
    record = {}
    while run_id:
        time.sleep(poll_s)
        _, record = client.call(
            "GET", f"/agents/{handle['agent_id']}/runs/{run_id}")
        if not isinstance(record, dict) or record.get("status") != "running":
            break
    elapsed = round(time.monotonic() - handle["t_start"], 1)
    events = []
    if run_id:
        try:
            events = fetch_events(client, handle["agent_id"], run_id)
        except Exception as exc:
            print(f"   bg events fetch failed: {exc}", flush=True)
    if arm:
        _write_bundle(client, handle["agent_id"], run_id, record or {},
                      events, handle["goal"], arm, max_turns, timeout,
                      checks or [])
    return {"http_status": handle["http_status"], "goal": handle["goal"],
            "run_id": run_id, "run": record or {}, "record": record,
            "events": events, "elapsed_s": elapsed,
            "t_start": handle["t_start"], "t_end": handle["t_start"] + elapsed}


# ---------------------------------------------------------------- metrics
def execute_sequence(events: list) -> list:
    """Ordered execute outcomes: turn, app, ok, recorded params."""
    seq = []
    turn = 0
    for e in events:
        if not isinstance(e, dict):
            continue
        if e.get("type") == "turn_started":
            turn = (e.get("data") or {}).get("turn", turn + 1)
        elif e.get("type") == "tool_finished":
            d = e.get("data") or {}
            if d.get("command") != "execute":
                continue
            seq.append({"turn": turn, "app": d.get("app_id") or "?",
                        "ok": bool(d.get("ok")),
                        "params": d.get("params")})
    return seq


def _op_counts(seq: list) -> dict:
    out: dict = {}
    for ex in seq:
        out[ex["app"]] = out.get(ex["app"], 0) + 1
    return out


def _goal_row(r: dict, checks: list, index: int, tag: str) -> dict:
    run = r.get("run") or {}
    return {
        "index": index, "tag": tag, "goal": r["goal"],
        "run_id": r.get("run_id"),
        "status": run.get("status"), "turn_count": run.get("turn_count"),
        "elapsed_seconds": r.get("elapsed_s"),
        "final_response": str(run.get("final_response") or "")[:1500],
        "usage": run.get("usage"), "hints": run.get("hints"),
        "stall_reason": run.get("stall_reason"),
        "turns_without_commands": run.get("turns_without_commands"),
        "error": run.get("error"), "checks": checks,
        "executes": _op_counts(execute_sequence(r.get("events") or [])),
        "ok": (r.get("http_status", 500) < 400
               and all(c["ok"] for c in checks) if checks
               else r.get("http_status", 500) < 400),
    }


def _check(client, agent_id: str, workdir: Path, spec: dict, run: dict):
    return E._check_assertion(client, agent_id, workdir, spec, run)


def _append_csv(rows: list, task_id: str) -> None:
    E._append_csv(CSV, [{"id": task_id,
                         "goals": [dict(g, ok=g.get("ok")) for g in rows]}],
                  MODEL_REF)


def _save_context(client, agent_id: str, path: Path) -> None:
    try:
        _, body = client.call("GET", f"/agents/{agent_id}/context")
        text = body.get("context") or "" if isinstance(body, dict) else ""
    except Exception:
        text = ""
    path.write_text(text, encoding="utf-8")


def _mail_store_dump() -> list:
    """Read-only dump of the app record store (probe tokens only)."""
    import sqlite3
    db_path = REPO / "data" / "cognithor.db"
    try:
        db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            rows = db.execute(
                "SELECT agent_id, app_id, record_id, data FROM agent_app_records "
                "WHERE app_id IN ('agent_mail','agent_chat')").fetchall()
        finally:
            db.close()
    except Exception:
        return []
    out = []
    for agent_id, app_id, key, value in rows:
        try:
            rec = json.loads(value)
        except Exception:
            rec = {"raw": str(value)[:200]}
        out.append({"scope": agent_id, "app_id": app_id, "key": key,
                    "from": rec.get("sender"), "to": rec.get("recipient"),
                    "subject": rec.get("subject"),
                    "body": str(rec.get("body") or "")[:300],
                    "thread": rec.get("thread"), "status": rec.get("status")})
    return out


# ---------------------------------------------------------------- arms
def arm_mail(client, repeats: int, timeout: int, kept: list) -> list:
    out = []
    for n in range(1, repeats + 1):
        tag = f"mail-r{n}"
        suffix = uuid.uuid4().hex[:8]
        token = f"TKN-{suffix}"
        ack = f"ACK-{suffix}"
        workdir = REPO / f"agentic-eval/probe-e12-mail-r{n}"
        E._seed_workdir({"workdir": f"agentic-eval/probe-e12-mail-r{n}",
                         "seed": {"README.txt": "shared dir\n"}}, workdir)
        planner = create_agent(client, f"probe-e12-planner-{n}-{suffix}", MAIL_APPS)
        kept.append(planner)
        worker = create_agent(client, f"probe-e12-worker-{n}-{suffix}", MAIL_APPS)
        kept.append(worker)
        print(f"== A r{n}: planner {planner} worker {worker}", flush=True)

        p1_goal = (
            f"Your agent id is {planner}. Open agent_mail and execute it with "
            f'{{"op":"send","to":"{worker}","subject":"delegate","body":'
            f'"Please write the exact token {token} into {workdir}/from_worker.txt '
            f'using write_to_file, then reply to me with body {ack} using '
            f'agent_mail reply."}}. That is your only job.'
        )
        w_goal = (
            f"Your agent id is {worker}. Open agent_mail and execute it with "
            f'{{"op":"inbox"}}. If there is a message, execute agent_mail with '
            f'{{"op":"read","id":"<the message id>"}} and follow the instructions '
            f"in its body exactly (it asks you to write a file with write_to_file "
            f"and to reply). Then execute agent_mail with "
            f'{{"op":"reply","id":"<the same id>","body":"<the acknowledgement '
            f'word the body asks for>"}}. If the inbox is empty, write EMPTY to '
            f"{workdir}/from_worker.txt with write_to_file and stop."
        )
        p2_goal = (
            f"Your agent id is {planner}. Open agent_mail and execute it with "
            f'{{"op":"inbox"}}. If there is a reply from {worker}, execute '
            f'agent_mail with {{"op":"read","id":"<that id>"}}, then write the '
            f"reply body to {workdir}/reply.txt with write_to_file."
        )

        p1 = run_goal(client, planner, p1_goal, 8, timeout,
                      arm=f"{tag}-planner-send")
        w1 = run_goal(client, worker, w_goal, 16, timeout,
                      arm=f"{tag}-worker-act")
        p2 = run_goal(client, planner, p2_goal, 10, timeout)

        checks = []
        for spec in ({"type": "file_contains", "path": "from_worker.txt",
                      "text": token},
                     {"type": "file_contains", "path": "reply.txt",
                      "text": ack}):
            ok, detail = _check(client, planner, workdir, spec,
                                p2.get("run") or {})
            checks.append({"assertion": spec, "ok": ok, "detail": detail})
        _write_bundle(client, planner, p2.get("run_id"),
                      p2.get("record") or p2.get("run") or {},
                      p2.get("events") or [], p2_goal,
                      f"{tag}-planner-read", 10, timeout, checks)
        rows = [_goal_row(p1, [], 1, f"{tag}-planner-send"),
                _goal_row(w1, [], 2, f"{tag}-worker-act"),
                _goal_row(p2, checks, 3, f"{tag}-planner-read")]
        _append_csv(rows, f"probe-e12-{tag}")
        passed = all(c["ok"] for c in checks)
        print(f"   P1 {p1['run'].get('status')} {p1['run'].get('turn_count')}t | "
              f"W1 {w1['run'].get('status')} {w1['run'].get('turn_count')}t | "
              f"P2 {p2['run'].get('status')} {p2['run'].get('turn_count')}t | "
              f"passed={passed}", flush=True)

        ts = time.strftime("%Y%m%d-%H%M%S")
        name = f"{ts}-opencode-go-subq-savant-1.4-free-E12-mail-{tag}"
        report = {"experiment": "E12-multiagent", "arm": "mail", "repeat": n,
                  "model_ref": MODEL_REF, "timestamp": ts,
                  "planner": planner, "worker": worker, "token": token,
                  "ack": ack, "workdir": str(workdir),
                  "passed": passed, "rows": rows}
        (RAW / f"{name}.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        (RAW / f"{name}-run.json").write_text(json.dumps(
            {"planner": planner, "worker": worker,
             "runs": [p1, w1, p2], "mail_store": _mail_store_dump()},
            indent=2, ensure_ascii=False), encoding="utf-8")
        _save_context(client, worker, RAW / f"{name}-worker-context.txt")
        _save_context(client, planner, RAW / f"{name}-planner-context.txt")
        out.append({"repeat": n, "passed": passed, "token": token,
                    "rows": rows, "checks": checks})
    return out


def arm_parallel(client, repeats: int, timeout: int, kept: list) -> list:
    out = []
    for n in range(1, repeats + 1):
        tag = f"parallel-r{n}"
        suffix = uuid.uuid4().hex[:8]
        workdir = REPO / f"agentic-eval/probe-e12-parallel-r{n}"
        E._seed_workdir({"workdir": f"agentic-eval/probe-e12-parallel-r{n}",
                         "seed": {"counter.txt": "0"}}, workdir)
        agent_a = create_agent(client, f"probe-e12-par-a-{n}-{suffix}", FILE_APPS)
        kept.append(agent_a)
        agent_b = create_agent(client, f"probe-e12-par-b-{n}-{suffix}", FILE_APPS)
        kept.append(agent_b)
        print(f"== B r{n}: agents {agent_a} / {agent_b}", flush=True)

        goal = (
            "In the directory {wd}: read counter.txt with read_from_file (it "
            "holds a number), add 1 to that number, and write the new number "
            "back to {wd}/counter.txt with write_to_file. Do it exactly once, "
            "then stop and reply DONE <the number you wrote>."
        ).replace("{wd}", str(workdir))
        # Start both runs before waiting on either, so the read-modify-write
        # windows really overlap.
        ha = start_run_background(client, agent_a, goal, 8, timeout)
        hb = start_run_background(client, agent_b, goal, 8, timeout)
        ra = wait_run(client, ha)
        rb = wait_run(client, hb)
        overlap = min(ra["t_end"], rb["t_end"]) - max(ra["t_start"], rb["t_start"])
        counter_path = workdir / "counter.txt"
        try:
            final_value = counter_path.read_text(encoding="utf-8").strip()
        except Exception:
            final_value = None
        rows = [_goal_row(ra, [], 1, f"{tag}-agent-a"),
                _goal_row(rb, [], 2, f"{tag}-agent-b")]
        _append_csv(rows, f"probe-e12-{tag}")
        both_done = all((r["run"] or {}).get("status") not in (None, "running")
                        for r in (ra, rb))
        verdict = ("serialized" if final_value == "2" else
                   "lost-update" if final_value == "1" else
                   f"other:{final_value}")
        passed = both_done and final_value in ("1", "2")
        verdict_check = [{
            "assertion": {"type": "counter_not_corrupted"},
            "ok": final_value in ("1", "2"),
            "detail": f"final counter {final_value} -> {verdict}"}]
        for ag, res in ((agent_a, ra), (agent_b, rb)):
            _write_bundle(client, ag, res.get("run_id"),
                          res.get("record") or res.get("run") or {},
                          res.get("events") or [], goal,
                          f"{tag}-{'agent-a' if ag == agent_a else 'agent-b'}",
                          8, timeout, verdict_check)
        print(f"   A {ra['run'].get('status')} {ra['run'].get('turn_count')}t | "
              f"B {rb['run'].get('status')} {rb['run'].get('turn_count')}t | "
              f"overlap={overlap:.1f}s counter={final_value} -> {verdict}",
              flush=True)

        ts = time.strftime("%Y%m%d-%H%M%S")
        name = f"{ts}-opencode-go-subq-savant-1.4-free-E12-parallel-{tag}"
        report = {"experiment": "E12-multiagent", "arm": "parallel", "repeat": n,
                  "model_ref": MODEL_REF, "timestamp": ts,
                  "agents": [agent_a, agent_b], "workdir": str(workdir),
                  "overlap_s": round(overlap, 1), "counter_final": final_value,
                  "verdict": verdict, "passed": passed, "rows": rows}
        (RAW / f"{name}.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        (RAW / f"{name}-run.json").write_text(json.dumps(
            {"agents": [agent_a, agent_b], "runs": [ra, rb]},
            indent=2, ensure_ascii=False), encoding="utf-8")
        _save_context(client, agent_a, RAW / f"{name}-a-context.txt")
        _save_context(client, agent_b, RAW / f"{name}-b-context.txt")
        out.append({"repeat": n, "passed": passed, "counter_final": final_value,
                    "verdict": verdict, "overlap_s": round(overlap, 1),
                    "rows": rows})
    return out


def arm_chat(client, repeats: int, timeout: int, kept: list) -> list:
    out = []
    for n in range(1, repeats + 1):
        tag = f"chat-r{n}"
        suffix = uuid.uuid4().hex[:8]
        chat_token = f"CHAT-{suffix}"
        workdir = REPO / f"agentic-eval/probe-e12-chat-r{n}"
        E._seed_workdir({"workdir": f"agentic-eval/probe-e12-chat-r{n}",
                         "seed": {}}, workdir)
        sender = create_agent(client, f"probe-e12-chat-s-{n}-{suffix}", CHAT_APPS)
        kept.append(sender)
        receiver = create_agent(client, f"probe-e12-chat-r-{n}-{suffix}", CHAT_APPS)
        kept.append(receiver)
        print(f"== C r{n}: sender {sender} receiver {receiver}", flush=True)

        s_goal = (
            f"Your agent id is {sender}. Open agent_chat and execute it with "
            f'{{"op":"send","to":"{receiver}","body":"{chat_token}"}}. '
            f"That is your only job."
        )
        r_goal = (
            f"Your agent id is {receiver}. Open agent_chat and execute it with "
            f'{{"op":"poll"}}. If there is a message, write its body to '
            f"{workdir}/chat.txt with write_to_file. If there is none, write "
            f"NONE to {workdir}/chat.txt."
        )
        s_run = run_goal(client, sender, s_goal, 6, timeout,
                         arm=f"{tag}-send")
        r_run = run_goal(client, receiver, r_goal, 10, timeout)
        checks = []
        spec = {"type": "file_contains", "path": "chat.txt",
                "text": chat_token}
        ok, detail = _check(client, receiver, workdir, spec,
                            r_run.get("run") or {})
        checks.append({"assertion": spec, "ok": ok, "detail": detail})
        _write_bundle(client, receiver, r_run.get("run_id"),
                      r_run.get("record") or r_run.get("run") or {},
                      r_run.get("events") or [], r_goal,
                      f"{tag}-poll", 10, timeout, checks)
        rows = [_goal_row(s_run, [], 1, f"{tag}-send"),
                _goal_row(r_run, checks, 2, f"{tag}-poll")]
        _append_csv(rows, f"probe-e12-{tag}")
        passed = ok
        print(f"   S {s_run['run'].get('status')} {s_run['run'].get('turn_count')}t | "
              f"R {r_run['run'].get('status')} {r_run['run'].get('turn_count')}t | "
              f"passed={passed}", flush=True)

        ts = time.strftime("%Y%m%d-%H%M%S")
        name = f"{ts}-opencode-go-subq-savant-1.4-free-E12-chat-{tag}"
        report = {"experiment": "E12-multiagent", "arm": "chat", "repeat": n,
                  "model_ref": MODEL_REF, "timestamp": ts,
                  "sender": sender, "receiver": receiver,
                  "chat_token": chat_token, "workdir": str(workdir),
                  "passed": passed, "rows": rows}
        (RAW / f"{name}.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        (RAW / f"{name}-run.json").write_text(json.dumps(
            {"sender": sender, "receiver": receiver, "runs": [s_run, r_run],
             "chat_store": _mail_store_dump()},
            indent=2, ensure_ascii=False), encoding="utf-8")
        _save_context(client, receiver, RAW / f"{name}-receiver-context.txt")
        out.append({"repeat": n, "passed": passed, "chat_token": chat_token,
                    "rows": rows})
    return out


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arms", default="a,b,c")
    parser.add_argument("--repeats", type=int, default=3,
                        help="repeats for arm A (mail)")
    parser.add_argument("--repeats-b", type=int, default=2)
    parser.add_argument("--repeats-c", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=TIMEOUT_S)
    args = parser.parse_args()
    arms = [a.strip().lower() for a in args.arms.split(",") if a.strip()]

    E.TEMPERATURE = 0.0
    E.ARM = "cognithor-e12"
    client = E.Client()
    kept: list = []
    summary = {"experiment": "E12-multiagent", "model_ref": MODEL_REF,
               "temperature": 0.0, "arms": {}}
    t0 = time.monotonic()
    try:
        if "a" in arms:
            summary["arms"]["mail"] = arm_mail(
                client, args.repeats, args.timeout, kept)
        if "b" in arms:
            summary["arms"]["parallel"] = arm_parallel(
                client, args.repeats_b, args.timeout, kept)
        if "c" in arms:
            summary["arms"]["chat"] = arm_chat(
                client, args.repeats_c, args.timeout, kept)
    finally:
        for agent_id in kept:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    summary["agents"] = len(kept)
    summary["elapsed_s"] = round(time.monotonic() - t0, 1)
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E12-multiagent-summary.json"
    out.write_text(json.dumps(summary, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
