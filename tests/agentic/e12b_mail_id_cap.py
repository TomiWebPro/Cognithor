"""E12b probe: agent_mail id-summary cap - can an agent reach message 6/7?

`c55c3c5` puts the listed message ids in the past-action summary, but only the
first 5. With 7 unread messages the two oldest ids never appear in that line.
The tab itself lists every row while the listing is the tab's last result, but
any later mail op overwrites it.

Seeding (no model spend): 7 messages are sent to a fresh target agent through
the agent_mail human-action gateway (`POST /agents/{id}/apps/agent_mail/
actions/send`), spaced so created_at is strictly increasing. Each body carries
a unique token; only the OLDEST message's token is asserted.

Goal per repeat (subq, temp 0.0, kept agents during the batch): list the inbox,
read the OLDEST message, write its token to oldest.txt.

Measures per repeat: assertion pass, which ids were read (store status /
read_at), the written token, run status/turns/tokens/hints, the inbox order and
the 5-id summary an agent can carry forward.

Usage (API server must be running):
    python3 tests/agentic/e12b_mail_id_cap.py [--repeats 3] [--send-gap 1.6]
        [--max-turns 12] [--timeout 300] [--hint]

E12b2 arms: without --hint the goal states only that the OLDEST message is
wanted; with --hint it adds that the listing is newest-first, so the oldest id
is the LAST id in the listing. The arm label in results.csv separates them.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import run_agentic_eval as E  # noqa: E402
from api_service.encryption import decrypt_payload, request_aad  # noqa: E402

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
MODEL_REF = "opencode-go::subq-savant-1.4-free"
MAIL_APPS = ["read_from_file", "write_to_file", "list_directory", "agent_mail"]
MAX_TOKENS = 32768
DB = REPO / "data" / "cognithor.db"


# ---------------------------------------------------------------- API helpers
def fetch_events(client, agent_id: str, run_id: str) -> list:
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


def run_goal(client, agent_id: str, goal: str, max_turns: int,
             timeout: int) -> dict:
    payload = {"goal": goal, "max_turns": max_turns, "timeout_seconds": timeout,
               "max_tokens": MAX_TOKENS, "temperature": 0.0}
    t0 = time.monotonic()
    r, run = client.call("POST", f"/agents/{agent_id}/runs", json=payload)
    elapsed = round(time.monotonic() - t0, 1)
    run = run or {}
    run_id = run.get("run_id")
    record, events = {}, []
    if run_id:
        _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
        try:
            events = fetch_events(client, agent_id, run_id)
        except Exception as exc:
            print(f"   events fetch failed: {exc}", flush=True)
    return {"http_status": r.status_code, "goal": goal, "run_id": run_id,
            "run": run, "record": record, "events": events,
            "elapsed_s": elapsed}


def _save_context(client, agent_id: str, path: Path) -> None:
    try:
        _, body = client.call("GET", f"/agents/{agent_id}/context")
        text = body.get("context") or "" if isinstance(body, dict) else ""
    except Exception:
        text = ""
    path.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------- mail store
def mail_rows() -> list[dict]:
    """Read-only dump of the agent_mail record store (JSON rows)."""
    try:
        db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        try:
            rows = db.execute(
                "SELECT record_id, data FROM agent_app_records "
                "WHERE app_id = 'agent_mail'").fetchall()
        finally:
            db.close()
    except Exception:
        return []
    out = []
    for key, value in rows:
        try:
            rec = json.loads(value)
        except Exception:
            continue
        out.append({"id": rec.get("id") or key,
                    "sender": rec.get("sender"), "recipient": rec.get("recipient"),
                    "subject": rec.get("subject"),
                    "body": str(rec.get("body") or ""),
                    "status": rec.get("status"),
                    "read_at": rec.get("read_at"),
                    "created_at": rec.get("created_at")})
    return out


def inbox_order(rows: list[dict], agent_id: str) -> list[dict]:
    """The handler's inbox order: unread first, created_at DESC, id DESC."""
    inbox = [r for r in rows if r["recipient"] == agent_id]
    return sorted(
        inbox,
        key=lambda r: (0 if r["status"] == "unread" else 1,
                       _desc(str(r["created_at"] or "")),
                       _desc(str(r["id"]))))


class _Desc:
    __slots__ = ("value",)

    def __init__(self, value: str):
        self.value = value

    def __lt__(self, other: "_Desc") -> bool:
        return self.value > other.value


def _desc(value: str) -> _Desc:
    return _Desc(value)


def send_mail(client, sender: str, to: str, subject: str, body: str) -> dict:
    r, result = client.call(
        "POST", f"/agents/{sender}/apps/agent_mail/actions/send",
        json={"to": to, "subject": subject, "body": body})
    if r.status_code >= 400 or not (result or {}).get("success"):
        raise RuntimeError(f"seed send failed: {r.status_code} {result}")
    return result


# ---------------------------------------------------------------- metrics
def execute_sequence(events: list) -> list:
    seq, turn = [], 0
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
                        "ok": bool(d.get("ok"))})
    return seq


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
        "executes": [{"turn": x["turn"], "app": x["app"], "ok": x["ok"]}
                     for x in execute_sequence(r.get("events") or [])],
        "ok": (r.get("http_status", 500) < 400
               and all(c["ok"] for c in checks) if checks
               else r.get("http_status", 500) < 400),
    }


# ---------------------------------------------------------------- arm
def repeat_once(client, n: int, send_gap: float, max_turns: int,
                timeout: int, kept: list, hint: bool,
                arm_label: str = "") -> dict:
    suffix = uuid.uuid4().hex[:8]
    workdir = REPO / f"agentic-eval/probe-e12b-mail-{n}-{suffix}"
    E._seed_workdir({"workdir": str(workdir.name),
                     "seed": {"README.txt": "shared dir\n"}}, workdir)
    target = create_agent(client, f"probe-e12b-target-{n}-{suffix}", MAIL_APPS)
    kept.append(target)
    sender = create_agent(client, f"probe-e12b-sender-{n}-{suffix}", ["agent_mail"])
    kept.append(sender)
    print(f"== r{n}: target {target} sender {sender}", flush=True)

    seeded = []
    for i in range(1, 8):
        token = f"TOKEN-{i}-{suffix}"
        result = send_mail(client, sender, target, f"notice-{i}",
                           f"Body of notice {i}. Your token is {token}.")
        seeded.append({"seq": i, "subject": f"notice-{i}", "token": token,
                       "id": result.get("id")})
        time.sleep(send_gap)

    rows = mail_rows()
    order = inbox_order(rows, target)
    summary_ids = [m["id"] for m in order[:5]]
    oldest = order[-1] if order else {}
    expected_token = next((s["token"] for s in seeded
                           if s["id"] == oldest.get("id")), "")

    goal = (
        f"Your agent id is {target}. Your agent_mail inbox holds 7 unread "
        f'messages. First execute agent_mail with {{"op":"inbox"}} to list '
        f"them. The OLDEST message (the one that has been waiting in the inbox "
        f"the longest) carries a token in its body. Execute agent_mail with "
        f'{{"op":"read","id":"<the id of that OLDEST message>"}} and then '
        f"write the token from its body to {workdir}/oldest.txt with "
        f"write_to_file. Write only the token."
    )
    if hint:
        goal += (
            " Note the listing order: the inbox is newest-first, so the OLDEST "
            "message's id is the LAST id in the listing."
        )
    arm = arm_label or ("e12b2-hint" if hint else "e12b2-nohint")
    run = run_goal(client, target, goal, max_turns, timeout)

    spec = {"type": "file_contains", "path": "oldest.txt",
            "text": expected_token} if expected_token else None
    checks = []
    if spec:
        ok, detail = E._check_assertion(client, target, workdir, spec,
                                        run.get("run") or {})
        checks.append({"assertion": spec, "ok": ok, "detail": detail})
    written = ""
    try:
        written = (workdir / "oldest.txt").read_text(encoding="utf-8").strip()
    except Exception:
        pass

    rows_after = mail_rows()
    after = {m["id"]: {"status": m["status"], "read_at": m["read_at"]}
             for m in rows_after if m["recipient"] == target}
    read_ids = [mid for mid, st in after.items() if st["status"] != "unread"]
    reached_oldest = bool(oldest) and oldest["id"] in read_ids

    row = _goal_row(run, checks, 1, f"e12b2-{arm}-r{n}")
    E.ARM = f"cognithor-{arm}"
    E._append_csv(CSV, [{"id": f"probe-e12b2-mail-{arm}-r{n}", "goals": [
        dict(row, ok=row["ok"])]}], MODEL_REF)
    passed = all(c["ok"] for c in checks)

    ts = time.strftime("%Y%m%d-%H%M%S")
    name = f"{ts}-opencode-go-subq-savant-1.4-free-E12b2-mail-cap-{arm}-r{n}"
    report = {
        "experiment": "E12b2-mail-id-cap", "arm": f"cognithor-{arm}",
        "hint": hint,
        "repeat": n, "model_ref": MODEL_REF, "timestamp": ts,
        "target": target, "sender": sender, "workdir": str(workdir),
        "seeded": seeded, "inbox_order": [m["id"] for m in order],
        "summary_ids_first5": summary_ids,
        "oldest_id": oldest.get("id"), "oldest_subject": oldest.get("subject"),
        "expected_token": expected_token, "written_token": written,
        "read_ids": read_ids, "reached_oldest": reached_oldest,
        "mail_after": after, "passed": passed, "rows": [row],
    }
    (RAW / f"{name}.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    (RAW / f"{name}-run.json").write_text(json.dumps(
        {"target": target, "sender": sender, "run": run,
         "mail_store_after": [{k: m.get(k) for k in
                               ("id", "sender", "recipient", "subject", "status",
                                "read_at", "created_at")}
                              for m in rows_after if m["recipient"] == target]},
        indent=2, ensure_ascii=False), encoding="utf-8")
    _save_context(client, target, RAW / f"{name}-target-context.txt")
    print(f"   {run['run'].get('status')} {run['run'].get('turn_count')}t | "
          f"oldest={oldest.get('id')} summary5={summary_ids} | read={read_ids} | "
          f"written={written!r} expected={expected_token!r} -> "
          f"{'PASS' if passed else 'FAIL'}", flush=True)
    return {"repeat": n, "arm": f"cognithor-{arm}", "hint": hint,
            "passed": passed, "reached_oldest": reached_oldest,
            "written": written, "expected": expected_token,
            "read_ids": read_ids, "status": run["run"].get("status"),
            "turns": run["run"].get("turn_count"),
            "usage": run["run"].get("usage"), "rows": [row]}


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--send-gap", type=float, default=1.6)
    parser.add_argument("--max-turns", type=int, default=12)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--hint", action="store_true",
                        help="add the explicit newest-first ordering hint")
    parser.add_argument("--arm", default="",
                        help="override the arm label (e.g. e12b3-label)")
    args = parser.parse_args()

    E.TEMPERATURE = 0.0
    arm = args.arm or ("e12b2-hint" if args.hint else "e12b2-nohint")
    E.ARM = f"cognithor-{arm}"
    client = E.Client()
    kept: list = []
    summary = {"experiment": "E12b2-mail-id-cap", "arm": f"cognithor-{arm}",
               "hint": args.hint, "model_ref": MODEL_REF,
               "temperature": 0.0, "repeats": []}
    t0 = time.monotonic()
    try:
        for n in range(1, args.repeats + 1):
            summary["repeats"].append(repeat_once(
                client, n, args.send_gap, args.max_turns, args.timeout, kept,
                args.hint, args.arm))
    finally:
        for agent_id in kept:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    summary["agents"] = len(kept)
    summary["elapsed_s"] = round(time.monotonic() - t0, 1)
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E12b2-mail-id-cap-{arm}-summary.json"
    out.write_text(json.dumps(summary, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
