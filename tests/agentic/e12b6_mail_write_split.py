"""E12b6 probe: mail write-transition split goal.

E12b4's label-off arm reached the oldest id in 5/5 runs but wrote in only 1/5
(the bundled goal: list, read the oldest, write its token). This probe reruns
the same 7-unread seed with the order label OFF as TWO goals on one agent:

  goal 1: list the inbox and read the OLDEST message
  goal 2: "now write the token from that message to oldest.txt"

Question: does splitting the goal recover the write (as it did for realworld
in E4e: 3/5 writes vs 0 at the bundled goal), or is the mail write decision
independently weak?

The label is a server-process env knob (COGNITHOR_MAIL_INBOX_ORDER_LABEL=0),
so the server must be running with it set to 0 for this arm (restart, run,
restart back to stock - as in E12b4).

Measures per repeat: goal-1 status/turns/hints/reads (did it reach the oldest
id?), goal-2 status/turns/hints, write executes, write-tab opens, the written
token vs the oldest token, and re-reads in goal 2.

Usage (API server must be running with the label off):
    python3 tests/agentic/e12b6_mail_write_split.py [--repeats 5]
        [--send-gap 1.6] [--max-turns 12] [--timeout 300]
        [--arm e12b6-split-off]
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

ARM = "e12b6-split-off"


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


def repeat_once(client, n: int, send_gap: float, max_turns: int,
                timeout: int, kept: list, arm: str = ARM) -> dict:
    suffix = uuid.uuid4().hex[:8]
    workdir = REPO / f"agentic-eval/probe-e12b6-split-{n}-{suffix}"
    E._seed_workdir({"workdir": str(workdir.name),
                     "seed": {"README.txt": "shared dir\n"}}, workdir)
    target = create_agent(client, f"probe-e12b6-target-{n}-{suffix}", MAIL_APPS)
    kept.append(target)
    sender = create_agent(client, f"probe-e12b6-sender-{n}-{suffix}",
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
    oldest = order0[-1] if order0 else {}
    oldest_token = next((s["token"] for s in seeded
                         if s["id"] == oldest.get("id")), "")

    # ---- goal 1: list, then read the OLDEST message (no write)
    goal1 = (
        f"Your agent id is {target}. Your agent_mail inbox holds 7 unread "
        f'messages. First execute agent_mail with {{"op":"inbox"}} to list '
        f"them. The OLDEST message (the one that has been waiting in the inbox "
        f"the longest) carries a token in its body. Execute agent_mail with "
        f'{{"op":"read","id":"<the id of that OLDEST message>"}} to read it.'
    )
    run1 = run_goal(client, target, goal1, max_turns, timeout)
    row1 = _goal_row(run1, [], 1, f"{arm}-g1-r{n}")
    seq1 = _exec_opens(run1.get("events") or [])
    rows1 = mail_rows()
    after1 = {m["id"]: {"status": m["status"], "read_at": m["read_at"]}
              for m in rows1 if m["recipient"] == target}
    read_ids1 = [mid for mid, st in after1.items() if st["status"] != "unread"]
    reached_oldest = bool(oldest) and oldest["id"] in read_ids1
    ctx1 = RAW / (f"{time.strftime('%Y%m%d-%H%M%S')}-opencode-go-subq-savant-1.4-free"
                  f"-E12b6-split-{arm}-r{n}-g1-context.txt")
    _save_context(client, target, ctx1)

    # ---- goal 2: the write transition only
    goal2 = (
        f"Now write the token from that message (the OLDEST one you just read) "
        f"to {workdir}/oldest.txt with write_to_file. Write only the token."
    )
    run2 = run_goal(client, target, goal2, max_turns, timeout)
    spec = {"type": "file_contains", "path": "oldest.txt", "text": oldest_token}
    ok2, detail2 = E._check_assertion(client, target, workdir, spec,
                                     run2.get("run") or {})
    checks2 = [{"assertion": spec, "ok": ok2, "detail": detail2}]
    row2 = _goal_row(run2, checks2, 2, f"{arm}-g2-r{n}")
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
    re_reads2 = [mid for mid in read_ids2 if mid in read_ids1]
    ctx2 = RAW / (f"{time.strftime('%Y%m%d-%H%M%S')}-opencode-go-subq-savant-1.4-free"
                  f"-E12b6-split-{arm}-r{n}-g2-context.txt")
    _save_context(client, target, ctx2)

    report = {
        "experiment": "E12b6-mail-write-split", "arm": f"cognithor-{arm}",
        "repeat": n, "model_ref": MODEL_REF, "temperature": 0.0,
        "target": target, "sender": sender, "workdir": str(workdir),
        "seeded": seeded, "inbox_order": [m["id"] for m in order0],
        "oldest_id": oldest.get("id"), "oldest_subject": oldest.get("subject"),
        "oldest_token": oldest_token,
        "goal1": {"status": row1["status"], "turns": row1["turn_count"],
                  "usage": row1["usage"], "hints": row1["hints"],
                  "read_ids": read_ids1, "reached_oldest": reached_oldest,
                  "executes": seq1["executes"], "opens": seq1["opens"]},
        "goal2": {"status": row2["status"], "turns": row2["turn_count"],
                  "usage": row2["usage"], "hints": row2["hints"],
                  "passed": ok2, "detail": detail2, "written": written,
                  "expected": oldest_token, "read_ids": read_ids2,
                  "re_reads": re_reads2,
                  "writes": [x for x in seq2["executes"]
                             if x["app"] == "write_to_file"],
                  "write_opens": [x for x in seq2["opens"]
                                  if x["app"] == "write_to_file"],
                  "executes": seq2["executes"], "opens": seq2["opens"]},
        "mail_after": after2, "rows": [row1, row2],
    }
    ts = time.strftime("%Y%m%d-%H%M%S")
    name = f"{ts}-opencode-go-subq-savant-1.4-free-E12b6-split-{arm}-r{n}"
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
    E._append_csv(CSV, [{"id": "e12b6-mail-write-split",
                        "goals": [row1, row2]}], MODEL_REF)
    print(f"   g1 {row1['status']} {row1['turn_count']}t read={read_ids1} "
          f"oldest={reached_oldest} | g2 {row2['status']} {row2['turn_count']}t "
          f"writes={len(report['goal2']['writes'])} "
          f"opens={len(report['goal2']['write_opens'])} written={written!r} "
          f"expected={oldest_token!r} -> {'PASS' if ok2 else 'FAIL'}",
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
    summary = {"experiment": "E12b6-mail-write-split",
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
    out = RAW / f"{ts}-E12b6-mail-write-split-{args.arm}-summary.json"
    out.write_text(json.dumps(summary, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
