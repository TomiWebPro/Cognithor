"""E12b5 probe: mixed-inbox guard regression.

`70ae7db` appends the inbox order label ("ids are newest-first; the OLDEST
message is the LAST id") only when every listed message is unread. Two goals
on ONE agent: goal 1 reads a MIDDLE message, so the inbox is mixed afterwards
and the label is withheld; goal 2 is the E12b3 oldest-id task. Question: does
the model fall back to the pre-label behaviour (over-read / no write), or does
it still find the oldest unread id? The withholding is correct for truth, but
it may remove the help exactly when the inbox is mixed.

Seeding (no model spend): 7 messages to a fresh target agent through the
agent_mail send action, spaced so created_at is strictly increasing; each body
carries a unique token. Goal 1 names the middle message id (4th newest).
Goal 2 asks for the OLDEST message's token in oldest.txt.

Measures per repeat: goal-1 status/reads, the inbox state after goal 1 (mixed?,
label would be shown?), goal-2 status/turns/hints, which ids were read, the
written token vs the oldest token, and whether an inbox listing row in the
rendered contexts carries the order label.

Arms: the default goal 1 lists the inbox before reading (the agent has seen the
labeled all-unread listing once); with `--g1-no-list` goal 1 only reads the
middle id, so the first listing of the session is already mixed and the label
was never seen. `--arm` labels the CSVs/raw files.

Usage (API server must be running):
    python3 tests/agentic/e12b5_mixed_inbox_guard.py [--repeats 3]
        [--send-gap 1.6] [--max-turns 12] [--timeout 300]
        [--g1-no-list] [--arm e12b5-mixed]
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

LABEL = "order: ids are newest-first; the OLDEST message is the LAST id"
ARM = "e12b5-mixed"


def _label_expected(rows: list[dict], agent_id: str, max_rows: int = 20) -> dict:
    """Would the handler show the order label on the next inbox listing?"""
    order = inbox_order(rows, agent_id)[:max_rows]
    listed_all_unread = bool(order) and all(m["status"] == "unread" for m in order)
    return {"listed_ids": [m["id"] for m in order],
            "listed_unread": [m["status"] == "unread" for m in order],
            "label_shown": listed_all_unread,
            "unread": sum(1 for m in order if m["status"] == "unread")}


def _inbox_rows_with_label(context: str) -> dict:
    """Count rendered agent_mail inbox rows, and how many carry the label."""
    rows = [ln for ln in (context or "").splitlines()
            if "agent_mail: inbox ->" in ln]
    return {"inbox_rows": len(rows),
            "inbox_rows_with_label": sum(1 for ln in rows if LABEL in ln)}


def repeat_once(client, n: int, send_gap: float, max_turns: int,
                timeout: int, kept: list, g1_no_list: bool = False,
                arm: str = ARM) -> dict:
    suffix = uuid.uuid4().hex[:8]
    workdir = REPO / f"agentic-eval/probe-e12b5-mixed-{n}-{suffix}"
    E._seed_workdir({"workdir": str(workdir.name),
                     "seed": {"README.txt": "shared dir\n"}}, workdir)
    target = create_agent(client, f"probe-e12b5-target-{n}-{suffix}", MAIL_APPS)
    kept.append(target)
    sender = create_agent(client, f"probe-e12b5-sender-{n}-{suffix}", ["agent_mail"])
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

    # ---- goal 1: read a MIDDLE message (makes the inbox mixed)
    list_part = ('Execute agent_mail with {"op":"inbox"} to list your inbox. '
                 if not g1_no_list else "")
    goal1 = (
        f"Your agent id is {target}. {list_part}Then read the message with id "
        f'{middle.get("id")} using agent_mail with '
        f'{{"op":"read","id":"{middle.get("id")}"}} and write the token from '
        f"its body to {workdir}/middle.txt with write_to_file. Write only the "
        f"token."
    )
    run1 = run_goal(client, target, goal1, max_turns, timeout)
    row1 = _goal_row(run1, [], 1, f"{arm}-g1-r{n}")
    rows1 = mail_rows()
    after1 = {m["id"]: {"status": m["status"], "read_at": m["read_at"]}
              for m in rows1 if m["recipient"] == target}
    read_ids1 = [mid for mid, st in after1.items() if st["status"] != "unread"]
    mixed = any(st["status"] != "unread" for st in after1.values())
    label_state1 = _label_expected(rows1, target)
    ctx1 = RAW / (f"{time.strftime('%Y%m%d-%H%M%S')}-opencode-go-subq-savant-1.4-free"
                  f"-E12b5-mixed-inbox-r{n}-g1-context.txt")
    _save_context(client, target, ctx1)

    # ---- goal 2: the E12b3 oldest-id task (label path, no explicit hint)
    unread_now = [m for m in inbox_order(rows1, target) if m["status"] == "unread"]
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
    spec = {"type": "file_contains", "path": "oldest.txt", "text": oldest_token}
    ok2, detail2 = E._check_assertion(client, target, workdir, spec,
                                     run2.get("run") or {})
    checks2 = [{"assertion": spec, "ok": ok2, "detail": detail2}]
    row2 = _goal_row(run2, checks2, 2, f"{ARM}-g2-r{n}")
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
                  f"-E12b5-mixed-inbox-r{n}-g2-context.txt")
    _save_context(client, target, ctx2)

    ctx1_text = ctx1.read_text(encoding="utf-8") if ctx1.exists() else ""
    ctx2_text = ctx2.read_text(encoding="utf-8") if ctx2.exists() else ""
    report = {
        "experiment": "E12b5-mixed-inbox-guard", "arm": f"cognithor-{arm}",
        "g1_no_list": g1_no_list,
        "repeat": n, "model_ref": MODEL_REF, "temperature": 0.0,
        "target": target, "sender": sender, "workdir": str(workdir),
        "seeded": seeded, "middle_id": middle.get("id"),
        "middle_subject": middle.get("subject"),
        "middle_token": middle_token, "oldest_id": oldest.get("id"),
        "oldest_subject": oldest.get("subject"), "oldest_token": oldest_token,
        "goal1": {"status": row1["status"], "turns": row1["turn_count"],
                  "usage": row1["usage"], "hints": row1["hints"],
                  "read_ids": read_ids1, "mixed_after": mixed,
                  "label_state_after": label_state1,
                  "context_rows": _inbox_rows_with_label(ctx1_text)},
        "goal2": {"status": row2["status"], "turns": row2["turn_count"],
                  "usage": row2["usage"], "hints": row2["hints"],
                  "passed": ok2, "detail": detail2, "written": written,
                  "expected": oldest_token, "read_ids": read_ids2,
                  "context_rows": _inbox_rows_with_label(ctx2_text)},
        "mail_after": after2, "rows": [row1, row2],
    }
    ts = time.strftime("%Y%m%d-%H%M%S")
    name = (f"{ts}-opencode-go-subq-savant-1.4-free-E12b5-mixed-inbox-{arm}-r{n}")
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
    E._append_csv(CSV, [{"id": f"e12b5-mixed-inbox", "goals": [row1, row2]}],
                  MODEL_REF)
    print(f"   g1 {row1['status']} {row1['turn_count']}t read={read_ids1} "
          f"mixed={mixed} label_after={label_state1['label_shown']} | "
          f"g2 {row2['status']} {row2['turn_count']}t written={written!r} "
          f"expected={oldest_token!r} -> {'PASS' if ok2 else 'FAIL'}", flush=True)
    return {"repeat": n, "goal1": report["goal1"], "goal2": report["goal2"],
            "rows": [row1, row2]}


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--send-gap", type=float, default=1.6)
    parser.add_argument("--max-turns", type=int, default=12)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--g1-no-list", action="store_true",
                        help="goal 1 reads the middle id without listing the "
                             "inbox first (the label was never seen)")
    parser.add_argument("--arm", default=ARM,
                        help="arm label for CSVs/raw files (default e12b5-mixed)")
    args = parser.parse_args()

    E.TEMPERATURE = 0.0
    E.ARM = f"cognithor-{args.arm}"
    client = E.Client()
    kept: list = []
    summary = {"experiment": "E12b5-mixed-inbox-guard",
               "arm": f"cognithor-{args.arm}", "g1_no_list": args.g1_no_list,
               "model_ref": MODEL_REF, "temperature": 0.0, "repeats": []}
    t0 = time.monotonic()
    try:
        for n in range(1, args.repeats + 1):
            summary["repeats"].append(repeat_once(
                client, n, args.send_gap, args.max_turns, args.timeout, kept,
                args.g1_no_list, args.arm))
    finally:
        for agent_id in kept:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    summary["agents"] = len(kept)
    summary["elapsed_s"] = round(time.monotonic() - t0, 1)
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = RAW / f"{ts}-E12b5-mixed-inbox-{args.arm}-summary.json"
    out.write_text(json.dumps(summary, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
