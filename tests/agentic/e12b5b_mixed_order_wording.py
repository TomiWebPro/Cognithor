"""E12b5b probe: truthful mixed-order inbox wording A/B.

E12b5 arm B shape: goal 1 reads a MIDDLE message without listing first, so the
first inbox listing of the session is already MIXED and `70ae7db` withholds the
order label (it would be false: the oldest message is not the last id once read
rows interleave). Goal 2 is the E12b3 oldest-id task (list, read the OLDEST
unread, write its token to oldest.txt).

Question: does a TRUTHFUL mixed wording recover the 3/3-level help the
all-unread label gives, or does a mixed listing stay at the 0/3 floor?

The treatment is a server-process env knob (COGNITHOR_MAIL_INBOX_MIXED_LABEL=1
appends " order: ids are newest-first; the OLDEST unread is the LAST unread
id"), so one arm runs on the stock server and the other after a restart with
the knob set (then back to stock). The probe itself does not touch the server
env; `--arm` labels the CSVs/raw files.

Measures per repeat: goal-1 status/reads/turns/hints and whether the inbox is
mixed afterwards; goal-2 status/turns/hints, ids read, write executes, write-tab
opens, the written token vs the oldest unread token, and which order wording the
rendered inbox rows carry in the saved contexts.

Usage (API server must be running):
    python3 tests/agentic/e12b5b_mixed_order_wording.py [--repeats 5]
        [--send-gap 1.6] [--max-turns 12] [--timeout 300]
        [--arm e12b5b-mixed-off]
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

import run_agentic_eval as E  # noqa: E402
from e12b_mail_id_cap import (  # noqa: E402
    CSV, MAIL_APPS, MODEL_REF, RAW, _goal_row, _save_context, create_agent,
    inbox_order, mail_rows, run_goal, send_mail,
)

ALL_UNREAD_LABEL = "order: ids are newest-first; the OLDEST message is the LAST id"
MIXED_LABEL = "order: ids are newest-first; the OLDEST unread is the LAST unread id"
ARM = "e12b5b-mixed-off"


def _exec_opens(events: list) -> dict:
    """Execute and open sequences from the run events."""
    executes, opens, turn = [], [], 0
    for e in events:
        if not isinstance(e, dict):
            continue
        if e.get("type") == "turn_started":
            turn = (e.get("data") or {}).get("turn", turn + 1)
        elif e.get("type") == "tool_finished":
            d = e.get("data") or {}
            cmd = d.get("command")
            if cmd == "execute":
                executes.append({"turn": turn, "app": d.get("app_id") or "?",
                                 "ok": bool(d.get("ok"))})
            elif cmd == "open":
                opens.append({"turn": turn, "app": d.get("app_id") or "?"})
    return {"executes": executes, "opens": opens}


def _inbox_rows(context: str) -> dict:
    """Rendered agent_mail inbox rows and which wording they carry."""
    rows = [ln for ln in (context or "").splitlines()
            if "agent_mail: inbox ->" in ln]
    return {"inbox_rows": len(rows),
            "rows_all_unread_label": sum(1 for ln in rows if ALL_UNREAD_LABEL in ln),
            "rows_mixed_label": sum(1 for ln in rows if MIXED_LABEL in ln)}


def repeat_once(client, n: int, send_gap: float, max_turns: int,
                timeout: int, kept: list, arm: str = ARM) -> dict:
    suffix = uuid.uuid4().hex[:8]
    workdir = REPO / f"agentic-eval/probe-e12b5b-mixed-{n}-{suffix}"
    E._seed_workdir({"workdir": str(workdir.name),
                     "seed": {"README.txt": "shared dir\n"}}, workdir)
    target = create_agent(client, f"probe-e12b5b-target-{n}-{suffix}", MAIL_APPS)
    kept.append(target)
    sender = create_agent(client, f"probe-e12b5b-sender-{n}-{suffix}",
                          ["agent_mail"])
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

    rows0 = mail_rows()
    order0 = inbox_order(rows0, target)
    middle = order0[len(order0) // 2] if order0 else {}
    oldest = order0[-1] if order0 else {}
    middle_token = next((s["token"] for s in seeded
                         if s["id"] == middle.get("id")), "")
    oldest_token = next((s["token"] for s in seeded
                         if s["id"] == oldest.get("id")), "")

    # ---- goal 1: read a MIDDLE message WITHOUT listing (E12b5 arm-B shape)
    goal1 = (
        f"Your agent id is {target}. Read the message with id "
        f'{middle.get("id")} using agent_mail with '
        f'{{"op":"read","id":"{middle.get("id")}"}} and write the token from '
        f"its body to {workdir}/middle.txt with write_to_file. Write only the "
        f"token."
    )
    run1 = run_goal(client, target, goal1, max_turns, timeout)
    spec1 = {"type": "file_contains", "path": "middle.txt", "text": middle_token}
    ok1, detail1 = E._check_assertion(client, target, workdir, spec1,
                                     run1.get("run") or {})
    row1 = _goal_row(run1, [{"assertion": spec1, "ok": ok1, "detail": detail1}],
                     1, f"{arm}-g1-r{n}")
    seq1 = _exec_opens(run1.get("events") or [])
    rows1 = mail_rows()
    after1 = {m["id"]: {"status": m["status"], "read_at": m["read_at"]}
              for m in rows1 if m["recipient"] == target}
    read_ids1 = [mid for mid, st in after1.items() if st["status"] != "unread"]
    mixed = any(st["status"] != "unread" for st in after1.values())
    ctx1 = RAW / (f"{time.strftime('%Y%m%d-%H%M%S')}-opencode-go-subq-savant-1.4-free"
                  f"-E12b5b-mixed-wording-{arm}-r{n}-g1-context.txt")
    _save_context(client, target, ctx1)

    # ---- goal 2: the E12b3 oldest-id task (bundled, with write)
    unread_now = [m for m in inbox_order(rows1, target) if m["status"] == "unread"]
    oldest_unread = unread_now[-1] if unread_now else {}
    oldest_unread_token = next((s["token"] for s in seeded
                                if s["id"] == oldest_unread.get("id")), "")
    goal2 = (
        f"Your agent id is {target}. Your agent_mail inbox holds "
        f"{len(unread_now)} unread messages. First execute agent_mail with "
        f'{{"op":"inbox"}} to list them. The OLDEST message (the one that has '
        f"been waiting in the inbox the longest) carries a token in its body. "
        f"Execute agent_mail with "
        f'{{"op":"read","id":"<the id of that OLDEST message>"}} and then '
        f"write the token from its body to {workdir}/oldest.txt with "
        f"write_to_file. Write only the token."
    )
    run2 = run_goal(client, target, goal2, max_turns, timeout)
    spec2 = {"type": "file_contains", "path": "oldest.txt",
             "text": oldest_unread_token}
    ok2, detail2 = E._check_assertion(client, target, workdir, spec2,
                                     run2.get("run") or {})
    row2 = _goal_row(run2, [{"assertion": spec2, "ok": ok2, "detail": detail2}],
                     2, f"{arm}-g2-r{n}")
    seq2 = _exec_opens(run2.get("events") or [])
    written = ""
    try:
        written = (workdir / "oldest.txt").read_text(encoding="utf-8").strip()
    except Exception:
        pass
    rows2 = mail_rows()
    after2 = {m["id"]: {"status": m["status"], "read_at": m["read_at"]}
              for m in rows2 if m["recipient"] == target}
    read_ids2 = [mid for mid, st in after2.items() if st["status"] != "unread"]
    ctx2 = RAW / (f"{time.strftime('%Y%m%d-%H%M%S')}-opencode-go-subq-savant-1.4-free"
                  f"-E12b5b-mixed-wording-{arm}-r{n}-g2-context.txt")
    _save_context(client, target, ctx2)

    ctx1_text = ctx1.read_text(encoding="utf-8") if ctx1.exists() else ""
    ctx2_text = ctx2.read_text(encoding="utf-8") if ctx2.exists() else ""
    report = {
        "experiment": "E12b5b-mixed-order-wording", "arm": arm,
        "repeat": n, "model_ref": MODEL_REF, "temperature": 0.0,
        "target": target, "sender": sender, "workdir": str(workdir),
        "seeded": seeded, "middle_id": middle.get("id"),
        "middle_token": middle_token, "oldest_id": oldest.get("id"),
        "oldest_token": oldest_token,
        "oldest_unread_id": oldest_unread.get("id"),
        "oldest_unread_token": oldest_unread_token,
        "goal1": {"status": row1["status"], "turns": row1["turn_count"],
                  "usage": row1["usage"], "hints": row1["hints"],
                  "passed": ok1, "read_ids": read_ids1, "mixed_after": mixed,
                  "executes": seq1["executes"], "opens": seq1["opens"],
                  "context_rows": _inbox_rows(ctx1_text)},
        "goal2": {"status": row2["status"], "turns": row2["turn_count"],
                  "usage": row2["usage"], "hints": row2["hints"],
                  "passed": ok2, "detail": detail2, "written": written,
                  "expected": oldest_unread_token, "read_ids": read_ids2,
                  "reached_oldest_unread": bool(oldest_unread)
                  and oldest_unread["id"] in read_ids2,
                  "writes": [x for x in seq2["executes"]
                             if x["app"] == "write_to_file"],
                  "write_opens": [x for x in seq2["opens"]
                                  if x["app"] == "write_to_file"],
                  "executes": seq2["executes"], "opens": seq2["opens"],
                  "context_rows": _inbox_rows(ctx2_text)},
        "mail_after": after2, "rows": [row1, row2],
    }
    ts = time.strftime("%Y%m%d-%H%M%S")
    name = (f"{ts}-opencode-go-subq-savant-1.4-free-E12b5b-mixed-wording-"
            f"{arm}-r{n}")
    (RAW / f"{name}.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    (RAW / f"{name}-run.json").write_text(json.dumps(
        {"target": target, "sender": sender, "run1": run1, "run2": run2,
         "mail_store_after": [{k: m.get(k) for k in
                               ("id", "sender", "recipient", "subject", "status",
                                "read_at", "created_at")}
                              for m in rows2 if m["recipient"] == target]},
        indent=2, ensure_ascii=False), encoding="utf-8")
    E.ARM = f"cognithor-{arm}"
    E._append_csv(CSV, [{"id": "e12b5b-mixed-order-wording",
                         "goals": [row1, row2]}], MODEL_REF)
    print(f"   g1 {row1['status']} {row1['turn_count']}t read={read_ids1} "
          f"mixed={mixed} | g2 {row2['status']} {row2['turn_count']}t "
          f"writes={len(report['goal2']['writes'])} "
          f"opens={len(report['goal2']['write_opens'])} written={written!r} "
          f"expected={oldest_unread_token!r} -> {'PASS' if ok2 else 'FAIL'}",
          flush=True)
    return {"repeat": n, "goal1": report["goal1"], "goal2": report["goal2"],
            "rows": [row1, row2]}


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--send-gap", type=float, default=1.6)
    parser.add_argument("--max-turns", type=int, default=12)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--arm", default=ARM,
                        help="arm label for CSVs/raw files (default %(default)s)")
    args = parser.parse_args()

    E.TEMPERATURE = 0.0
    E.ARM = f"cognithor-{args.arm}"
    client = E.Client()
    kept: list = []
    summary = {"experiment": "E12b5b-mixed-order-wording",
               "arm": f"cognithor-{args.arm}", "model_ref": MODEL_REF,
               "temperature": 0.0, "repeats": []}
    t0 = time.monotonic()
    try:
        for n in range(1, args.repeats + 1):
            summary["repeats"].append(repeat_once(
                client, n, args.send_gap, args.max_turns, args.timeout, kept,
                args.arm))
    finally:
        for agent_id in kept:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    summary["agents"] = len(kept)
    summary["elapsed_s"] = round(time.monotonic() - t0, 1)
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E12b5b-mixed-order-wording-{args.arm}-summary.json"
    out.write_text(json.dumps(summary, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
