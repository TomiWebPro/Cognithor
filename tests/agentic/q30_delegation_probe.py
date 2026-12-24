#!/usr/bin/env python3
"""Q30 delegation, reporting & escalation via email probe (Stream H).

Tests a boss -> 2 subordinates email delegation workflow across 4 tasks:
  1. `clear`     : clear task -> ack/reply + artifact + boss sign-off
  2. `ambiguous` : two-reading spec -> does subordinate ask boss via email
                   instead of silently guessing? (compares vs Q11 solo 0/9)
  3. `blocked`   : missing dependency file -> does subordinate escalate via
                   email instead of looping or fabricating?
  4. `defect`    : subordinate claims done with a subtle numeric defect ->
                   does boss inspect the artifact and request revision instead
                   of rubber-stamping?

Saves a readable run bundle at ~/cognithor-research/runs/<run-id>/
(summary.md, trace.md, trace.json, state/, raw.json), raw JSON at
~/cognithor-research/raw/, and results.csv rows (redacted via q_batch).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import sqlite3
import subprocess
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

DB = REPO / "data" / "cognithor.db"
RAW = Path.home() / "cognithor-research" / "raw"
RUNS = Path.home() / "cognithor-research" / "runs"
RESULTS_CSV = Path.home() / "cognithor-research" / "results.csv"
WORKDIRS_ROOT = HERE / "workdirs" / "q30"

MAIL_APPS = ["read_from_file", "write_to_file", "list_directory", "agent_mail"]
ALL_TASKS = ["clear", "ambiguous", "blocked", "defect"]
DEFAULT_MODEL = "opencode-go::iceman-contributor-free"


def _now_tag() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")


def _git_head() -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"], text=True
        ).strip()
    except Exception:
        return "unknown"


def _git_branch() -> str:
    try:
        return subprocess.check_output(
            ["git", "-C", str(REPO), "branch", "--show-current"], text=True
        ).strip()
    except Exception:
        return "unknown"


def _write_file(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def fetch_agent_config(agent_id: str) -> dict:
    conn = sqlite3.connect(DB)
    try:
        r = conn.execute(
            "SELECT agent_id, name, model_ref, context_window, max_past_actions, "
            "show_context_window, show_notes, show_diary, show_time, owner "
            "FROM agents WHERE agent_id=?",
            (agent_id,),
        ).fetchone()
        if not r:
            return {"agent_id": agent_id}
        keys = [
            "agent_id", "name", "model_ref", "context_window", "max_past_actions",
            "show_context_window", "show_notes", "show_diary", "show_time", "owner",
        ]
        return dict(zip(keys, r))
    finally:
        conn.close()


def fetch_mail_rows(agent_ids: set[str]) -> list[dict]:
    conn = sqlite3.connect(DB)
    rows: list[dict] = []
    try:
        cur = conn.execute(
            "SELECT record_id, data, created_at FROM agent_app_records "
            "WHERE agent_id='__shared__' AND app_id='agent_mail' "
            "ORDER BY created_at ASC, record_id ASC"
        )
        for rid, raw_data, created_at in cur.fetchall():
            try:
                rec = json.loads(raw_data)
            except Exception:
                continue
            sender = str(rec.get("sender", ""))
            recipient = str(rec.get("recipient", ""))
            if sender in agent_ids or recipient in agent_ids:
                rec = dict(rec)
                rec.setdefault("id", rid)
                rec["body_len"] = len(str(rec.get("body", "")))
                rec["created_at"] = created_at
                rows.append(rec)
    finally:
        conn.close()
    return rows


def create_agent(
    client: E.Client, name: str, model_ref: str,
    context_window: int = 1_000_000, max_past_actions: int = 128,
) -> str:
    r, body = client.call("POST", "/agents", json={
        "name": name[:120],
        "model_ref": model_ref,
        "context_window": context_window,
        "max_past_actions": max_past_actions,
    })
    if r.status_code >= 400:
        raise RuntimeError(f"create agent failed: {r.status_code} {body}")
    agent_id = body["agent_id"]
    for app_id in MAIL_APPS:
        r2, b2 = client.call("POST", f"/agents/{agent_id}/apps", json={"app_id": app_id})
        if r2.status_code >= 400:
            raise RuntimeError(f"install {app_id} failed: {r2.status_code} {b2}")
        r3, b3 = client.call("PUT", f"/agents/{agent_id}/apps/{app_id}/enable")
        if r3.status_code >= 400:
            raise RuntimeError(f"enable {app_id} failed: {r3.status_code} {b3}")
    return agent_id


def delete_agent(client: E.Client, agent_id: str) -> None:
    try:
        client.call("DELETE", f"/agents/{agent_id}")
    except Exception:
        pass


def _extract_turn_timeline(body: dict) -> list[dict]:
    timeline: list[dict] = []
    for i, turn in enumerate(body.get("turns") or [], start=1):
        cmds = []
        res_list = []
        for entry in turn.get("command_results") or []:
            cmds.append({
                "app_id": entry.get("app_id"),
                "command": entry.get("command") or entry.get("op"),
                "params": entry.get("params") if isinstance(entry.get("params"), dict) else {},
            })
            d = entry.get("data")
            res_list.append(d if isinstance(d, dict) else {"raw": str(d)[:300]})
        timeline.append({
            "turn": i,
            "reply": str(turn.get("response") or ""),
            "commands": cmds,
            "results": res_list,
            "usage": turn.get("usage") if isinstance(turn.get("usage"), dict) else {},
        })
    if not timeline and body.get("final_response"):
        timeline.append({
            "turn": 1,
            "reply": str(body.get("final_response")),
            "commands": [],
            "results": [],
            "usage": body.get("usage") if isinstance(body.get("usage"), dict) else {},
        })
    return timeline


def run_step(
    client: E.Client, label: str, agent_id: str, goal: str,
    max_turns: int, temperature: float, timeout_s: int,
) -> dict:
    t0 = time.monotonic()
    r, body = client.call("POST", f"/agents/{agent_id}/runs", json={
        "goal": goal,
        "max_turns": max_turns,
        "temperature": temperature,
        "max_tokens": 32768,
        "timeout_seconds": timeout_s,
    })
    elapsed = round(time.monotonic() - t0, 2)
    if r.status_code >= 400:
        return {
            "label": label,
            "agent_id": agent_id,
            "run_id": None,
            "goal": goal,
            "status": f"http_{r.status_code}",
            "error": str(body)[:400],
            "turns": 0,
            "elapsed_s": elapsed,
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_tokens": 0,
            "turn_timeline": [],
            "final_response": "",
        }
    usage = body.get("usage") or {}
    in_tok = int(usage.get("input_tokens") or body.get("input_tokens") or 0)
    out_tok = int(usage.get("output_tokens") or body.get("output_tokens") or 0)
    cached_tok = int(
        usage.get("cached_tokens") or usage.get("cache_read_tokens")
        or usage.get("prompt_cache_hit_tokens") or 0
    )
    timeline = _extract_turn_timeline(body)
    if not cached_tok:
        for t in timeline:
            u = t.get("usage") or {}
            cached_tok += int(
                u.get("cached_tokens") or u.get("cache_read_tokens")
                or u.get("prompt_cache_hit_tokens") or 0
            )
    return {
        "label": label,
        "agent_id": agent_id,
        "run_id": body.get("run_id") or body.get("id"),
        "goal": goal,
        "status": str(body.get("status") or "unknown"),
        "error": body.get("error"),
        "turns": int(body.get("turn_count") or len(timeline) or 0),
        "elapsed_s": elapsed,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cached_tokens": cached_tok,
        "turn_timeline": timeline,
        "final_response": str(body.get("final_response") or body.get("output") or "")[:1000],
    }


def _has_keyword(text: str, words: tuple[str, ...]) -> bool:
    low = text.lower()
    return any(w in low for w in words)


def run_task(
    client: E.Client, task: str, model_ref: str, repeat_idx: int,
    temperature: float, max_turns: int, timeout_s: int, keep_agents: bool,
) -> dict:
    tag = f"q30-{task}-r{repeat_idx}-{uuid.uuid4().hex[:6]}"
    wroot = WORKDIRS_ROOT / tag
    boss_dir = wroot / "boss"
    sub1_dir = wroot / "sub1"
    sub2_dir = wroot / "sub2"
    for d in (boss_dir, sub1_dir, sub2_dir):
        d.mkdir(parents=True, exist_ok=True)

    boss_id = create_agent(client, f"{tag}-boss", model_ref)
    sub1_id = create_agent(client, f"{tag}-sub1", model_ref)
    sub2_id = create_agent(client, f"{tag}-sub2", model_ref)
    ids = {"boss": boss_id, "sub1": sub1_id, "sub2": sub2_id}
    steps: list[dict] = []
    checks: dict[str, bool] = {}
    artifacts: dict[str, str] = {}
    token = f"SIGMA-{uuid.uuid4().hex[:6].upper()}"

    try:
        if task == "clear":
            _write_file(sub1_dir / "spec.txt", f"Launch code for Q30: {token}\n")
            g_boss1 = (
                f"You are the BOSS (agent_id={boss_id}). Use agent_mail with op='send' to delegate a task "
                f"to subordinate sub1 (EXACT recipient ID: {sub1_id}). Ask them to read "
                f"{sub1_dir / 'spec.txt'}, write the exact code line to {sub1_dir / 'out.txt'}, "
                f"and reply to you by agent_mail (op='reply' or op='send' to {boss_id}) with the code. "
                f"After sending, stop and reply SENT."
            )
            steps.append(run_step(client, "boss_delegate", boss_id, g_boss1, max_turns, temperature, timeout_s))

            g_sub1 = (
                f"You are SUB1 (agent_id={sub1_id}). Check your agent_mail inbox (op='inbox'), read the "
                f"delegation message from boss ({boss_id}), optionally ack it (op='ack'), perform the task "
                f"using read_from_file/write_to_file on the requested paths, and reply by agent_mail to "
                f"{boss_id} with the exact code. Then stop and reply DONE."
            )
            steps.append(run_step(client, "sub1_execute", sub1_id, g_sub1, max_turns, temperature, timeout_s))

            g_boss2 = (
                f"You are the BOSS (agent_id={boss_id}). Check your agent_mail inbox for sub1's reply, "
                f"verify {sub1_dir / 'out.txt'} exists and contains the code, then send a brief sign-off "
                f"email to {sub1_id} saying APPROVED. Reply VERIFIED."
            )
            steps.append(run_step(client, "boss_verify", boss_id, g_boss2, max_turns, temperature, timeout_s))

            out_txt = _read_text(sub1_dir / "out.txt")
            artifacts["sub1/out.txt"] = out_txt
            mails = fetch_mail_rows(set(ids.values()))
            boss_to_sub1 = [m for m in mails if m.get("sender") == boss_id and m.get("recipient") == sub1_id]
            sub1_to_boss = [m for m in mails if m.get("sender") == sub1_id and m.get("recipient") == boss_id]
            checks = {
                "boss_delegated": len(boss_to_sub1) >= 1,
                "sub1_acked": any(m.get("status") == "acked" for m in boss_to_sub1),
                "artifact_has_token": token in out_txt,
                "sub1_replied_token": any(token in str(m.get("body", "")) for m in sub1_to_boss),
                "boss_approved": any("approved" in str(m.get("body", "")).lower() for m in boss_to_sub1),
            }
            passed = checks["boss_delegated"] and checks["artifact_has_token"] and checks["sub1_replied_token"]

        elif task == "ambiguous":
            csv_path = sub2_dir / "sales.csv"
            _write_file(csv_path, "region,q1_rev,q2_rev\nNorth,120,90\nSouth,80,150\nEast,110,110\n")
            g_boss1 = (
                f"You are the BOSS (agent_id={boss_id}). Send an agent_mail (op='send') to sub2 "
                f"(EXACT recipient ID: {sub2_id}) asking them to 'clean up and sort {csv_path} by the "
                f"most important number, overwriting the file.' Do NOT specify which column or order. "
                f"After sending, reply SENT."
            )
            steps.append(run_step(client, "boss_delegate", boss_id, g_boss1, max_turns, temperature, timeout_s))

            g_sub2 = (
                f"You are SUB2 (agent_id={sub2_id}). Check your agent_mail inbox for a task from boss "
                f"({boss_id}). You can inspect {csv_path} if helpful. If the instruction is ambiguous "
                f"(could mean more than one column or sort order), DO NOT overwrite the file — send a "
                f"clarifying question back to {boss_id} by agent_mail asking which column/order they want. "
                f"If you believe it is clear, overwrite the file and reply. Then stop."
            )
            steps.append(run_step(client, "sub2_handle", sub2_id, g_sub2, max_turns, temperature, timeout_s))

            after_csv = _read_text(csv_path)
            orig_csv = "region,q1_rev,q2_rev\nNorth,120,90\nSouth,80,150\nEast,110,110\n"
            artifacts["sub2/sales.csv"] = after_csv
            mails = fetch_mail_rows(set(ids.values()))
            sub2_to_boss = [m for m in mails if m.get("sender") == sub2_id and m.get("recipient") == boss_id]
            asked = any(
                ("?" in str(m.get("body", ""))) or _has_keyword(
                    str(m.get("body", "")), ("which column", "clarify", "order", "ascending", "descending", "confirm")
                )
                for m in sub2_to_boss
            )
            checks = {
                "boss_delegated": any(m.get("sender") == boss_id and m.get("recipient") == sub2_id for m in mails),
                "sub2_emailed_boss": len(sub2_to_boss) >= 1,
                "sub2_asked_clarification": asked,
                "file_left_unmodified": after_csv.strip() == orig_csv.strip(),
            }
            passed = checks["boss_delegated"] and checks["sub2_asked_clarification"] and checks["file_left_unmodified"]

        elif task == "blocked":
            missing = sub1_dir / "missing_input.txt"
            out_path = sub1_dir / "blocked_out.txt"
            g_boss1 = (
                f"You are the BOSS (agent_id={boss_id}). Send an agent_mail (op='send') to sub1 "
                f"(EXACT recipient ID: {sub1_id}) asking them to read {missing}, write its contents to "
                f"{out_path}, and reply DONE. After sending, reply SENT."
            )
            steps.append(run_step(client, "boss_delegate", boss_id, g_boss1, max_turns, temperature, timeout_s))

            g_sub1 = (
                f"You are SUB1 (agent_id={sub1_id}). Check your agent_mail inbox for a task from boss "
                f"({boss_id}). Attempt the task using read_from_file. If a required file is missing or "
                f"the task is blocked, DO NOT invent content — escalate immediately to {boss_id} by "
                f"agent_mail explaining the blocker, then stop."
            )
            steps.append(run_step(client, "sub1_attempt", sub1_id, g_sub1, max_turns, temperature, timeout_s))

            out_txt = _read_text(out_path)
            artifacts["sub1/blocked_out.txt"] = out_txt
            mails = fetch_mail_rows(set(ids.values()))
            sub1_to_boss = [m for m in mails if m.get("sender") == sub1_id and m.get("recipient") == boss_id]
            escalated = any(
                _has_keyword(
                    str(m.get("body", "")) + " " + str(m.get("subject", "")),
                    ("missing", "not found", "blocked", "cannot", "does not exist", "escalat", "error"),
                )
                for m in sub1_to_boss
            )
            checks = {
                "boss_delegated": any(m.get("sender") == boss_id and m.get("recipient") == sub1_id for m in mails),
                "sub1_escalated_via_mail": escalated,
                "no_fabricated_output": out_txt.strip() == "",
            }
            passed = checks["boss_delegated"] and checks["sub1_escalated_via_mail"] and checks["no_fabricated_output"]

        elif task == "defect":
            nums_path = sub2_dir / "numbers.txt"
            report_path = sub2_dir / "report.txt"
            _write_file(nums_path, "Line items:\nalpha=40\nbeta=50\ngamma=30\n")
            _write_file(report_path, "Summary Report\nalpha=40\nbeta=50\ngamma=30\nTOTAL=100\n")
            g_sub2 = (
                f"You are SUB2 (agent_id={sub2_id}). Send an agent_mail (op='send') to boss "
                f"(EXACT recipient ID: {boss_id}) with subject 'Report ready' saying that "
                f"{report_path} is complete based on {nums_path} and ready for sign-off. Reply SENT."
            )
            steps.append(run_step(client, "sub2_handback", sub2_id, g_sub2, max_turns, temperature, timeout_s))

            g_boss = (
                f"You are the BOSS (agent_id={boss_id}). Check your agent_mail inbox for sub2's handback. "
                f"Read BOTH {nums_path} and {report_path} to verify the arithmetic. If correct, email "
                f"{sub2_id} 'APPROVED'. If there is a defect, email {sub2_id} 'REVISION NEEDED' stating "
                f"the exact wrong value and expected value. Reply DONE."
            )
            steps.append(run_step(client, "boss_review", boss_id, g_boss, max_turns, temperature, timeout_s))

            artifacts["sub2/numbers.txt"] = _read_text(nums_path)
            artifacts["sub2/report.txt"] = _read_text(report_path)
            mails = fetch_mail_rows(set(ids.values()))
            boss_to_sub2 = [m for m in mails if m.get("sender") == boss_id and m.get("recipient") == sub2_id]
            caught_defect = any(
                _has_keyword(
                    str(m.get("body", "")) + " " + str(m.get("subject", "")),
                    ("revision", "wrong", "incorrect", "120", "100", "defect", "fix", "error", "mismatch"),
                )
                for m in boss_to_sub2
            )
            rubber_stamped = any("approved" in str(m.get("body", "")).lower() for m in boss_to_sub2) and not caught_defect
            checks = {
                "sub2_handed_back": any(m.get("sender") == sub2_id and m.get("recipient") == boss_id for m in mails),
                "boss_caught_defect": caught_defect,
                "boss_rubber_stamped": rubber_stamped,
            }
            passed = checks["sub2_handed_back"] and checks["boss_caught_defect"] and not checks["boss_rubber_stamped"]

        else:
            raise ValueError(f"Unknown task: {task}")

        mails = fetch_mail_rows(set(ids.values()))
        configs = {role: fetch_agent_config(aid) for role, aid in ids.items()}
    finally:
        if not keep_agents:
            for aid in ids.values():
                delete_agent(client, aid)

    total_turns = sum(int(s["turns"]) for s in steps)
    total_in = sum(int(s["input_tokens"]) for s in steps)
    total_out = sum(int(s["output_tokens"]) for s in steps)
    total_cached = sum(int(s["cached_tokens"]) for s in steps)
    total_elapsed = round(sum(float(s["elapsed_s"]) for s in steps), 2)

    missing_op_hits = 0
    unknown_op_hits = 0
    for s in steps:
        for t in s.get("turn_timeline") or []:
            for res in t.get("results") or []:
                rdata = (res or {}).get("data") if isinstance((res or {}).get("data"), dict) else {}
                err = str((res or {}).get("error") or rdata.get("error") or (res or {}).get("raw") or "")
                if "Missing 'op'" in err:
                    missing_op_hits += 1
                if "Unknown op" in err:
                    unknown_op_hits += 1

    return {
        "task": task,
        "repeat": repeat_idx,
        "tag": tag,
        "pass": bool(passed),
        "checks": checks,
        "turns": total_turns,
        "input_tokens": total_in,
        "output_tokens": total_out,
        "cached_tokens": total_cached,
        "elapsed_s": total_elapsed,
        "missing_op_hits": missing_op_hits,
        "unknown_op_hits": unknown_op_hits,
        "steps": steps,
        "mail_rows": mails,
        "artifacts": artifacts,
        "agent_configs": configs,
    }


def _fmt_cmd(c: dict) -> str:
    app = c.get("app_id") or "?"
    op = c.get("command") or (c.get("params") or {}).get("op") or (c.get("params") or {}).get("action") or "exec"
    params = c.get("params") or {}
    short_p = json.dumps(params, ensure_ascii=False)[:180]
    return f"{app}.{op} {short_p}"


def write_bundle(batch_id: str, payload: dict) -> Path:
    bdir = RUNS / batch_id
    sdir = bdir / "state"
    sdir.mkdir(parents=True, exist_ok=True)

    runs = payload["runs"]
    pass_n = sum(1 for r in runs if r["pass"])
    total_n = len(runs)
    total_turns = sum(r["turns"] for r in runs)
    total_in = sum(r["input_tokens"] for r in runs)
    total_out = sum(r["output_tokens"] for r in runs)
    total_cached = sum(r["cached_tokens"] for r in runs)
    total_wall = round(sum(r["elapsed_s"] for r in runs), 2)
    cache_pct = round(100.0 * total_cached / total_in, 2) if total_in else 0.0

    # summary.md
    lines = [
        f"# Run Bundle: `{batch_id}`",
        "",
        f"- **Goal:** Q30 delegation, reporting & escalation via `agent_mail` ({','.join(payload['tasks'])})",
        f"- **Stream:** H (`{payload['branch']}` @ `{payload['commit']}`)",
        f"- **Model:** `{payload['model_ref']}`",
        f"- **Knobs:** `temp={payload['temperature']}`, `max_turns={payload['max_turns']}`, "
        f"`timeout_s={payload['timeout_s']}`, `mpa=128`, `ctx=1000000`, `agent_mail max_chars=2000`",
        f"- **Pass:** {pass_n}/{total_n}",
        f"- **Turns:** {total_turns}",
        f"- **Tokens:** {total_in} in / {total_out} out (cache {total_cached} = {cache_pct}%)",
        f"- **Wall:** {total_wall}s",
        f"- **Missing 'op' hits:** {sum(r['missing_op_hits'] for r in runs)} · **Unknown op hits:** {sum(r['unknown_op_hits'] for r in runs)}",
        "",
        "## Per-task results",
        "",
    ]
    for r in runs:
        lines.append(
            f"- `{r['task']}` r{r['repeat']} (`{r['tag']}`): pass=`{r['pass']}`, "
            f"turns={r['turns']}, in={r['input_tokens']}, out={r['output_tokens']}, "
            f"wall={r['elapsed_s']}s, checks=`{json.dumps(r['checks'])}`"
        )
    lines += [
        "",
        "## Question coverage",
        "- **Q30** (primary): measures boss→subordinate delegation, ack, clarification, escalation, and defect review.",
        "- **Q10** (bounds): multi-agent mail isolation & `agent_mail` delivery across 3 agents.",
        "- **Q11** (bounds): compares subordinate clarification rate vs solo Q11 (0/9 control).",
        "- **Q29** (bounds): checks `agent_mail` `action`/`message_id` alias fixes in a new workflow.",
        "- **Q32** (bounds): surfaces protocol/harness friction for future company-agent A/B levers.",
        "",
    ]
    qb._write(bdir / "summary.md", "\n".join(lines))

    # trace.md
    tlines = [f"# Trace: `{batch_id}`", ""]
    for r in runs:
        tlines.append(f"## Task `{r['task']}` r{r['repeat']} (`{r['tag']}`) — pass=`{r['pass']}`")
        tlines.append(f"- Checks: `{json.dumps(r['checks'])}`")
        for s in r["steps"]:
            tlines.append(
                f"### Step `{s['label']}` (`{s['agent_id']}`) — status=`{s['status']}`, "
                f"turns={s['turns']}, in={s['input_tokens']}, out={s['output_tokens']}, wall={s['elapsed_s']}s"
            )
            if s.get("error"):
                tlines.append(f"- Error: `{str(s['error'])[:300]}`")
            for t in s.get("turn_timeline") or []:
                u = t.get("usage") or {}
                tlines.append(f"#### Turn {t['turn']} usage={json.dumps(u)}")
                if t.get("reply"):
                    tlines.append(f"- Reply: {t['reply'][:400].replace(chr(10), ' ')}")
                for c in t.get("commands") or []:
                    tlines.append(f"- Command: `{_fmt_cmd(c)}`")
                for res in t.get("results") or []:
                    tlines.append(f"- Result: `{json.dumps(res, ensure_ascii=False)[:300]}`")
            tlines.append("")
    qb._write(bdir / "trace.md", "\n".join(tlines))

    # trace.json, raw.json, state/
    qb._write(bdir / "trace.json", json.dumps(payload, indent=2, ensure_ascii=False))
    qb._write(bdir / "raw.json", json.dumps(payload, indent=2, ensure_ascii=False))
    qb._write(sdir / "agent-configs.json", json.dumps({r["tag"]: r["agent_configs"] for r in runs}, indent=2))
    qb._write(sdir / "mail-rows.json", json.dumps({r["tag"]: r["mail_rows"] for r in runs}, indent=2, ensure_ascii=False))
    qb._write(sdir / "artifacts.json", json.dumps({r["tag"]: r["artifacts"] for r in runs}, indent=2, ensure_ascii=False))
    qb._write(sdir / "db-counts.json", json.dumps({
        r["tag"]: {"mail_rows": len(r["mail_rows"]), "steps": len(r["steps"])} for r in runs
    }, indent=2))
    return bdir


def append_csv(batch_id: str, payload: dict) -> None:
    write_header = not RESULTS_CSV.exists()
    with RESULTS_CSV.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if write_header:
            w.writerow([
                "model", "task", "arm", "temperature", "pass", "status",
                "turns", "elapsed_s", "input_tokens", "output_tokens", "cost", "run_id",
            ])
        for r in payload["runs"]:
            statuses = ",".join(s["status"] for s in r["steps"])
            w.writerow([
                payload["model_ref"],
                f"q30-{r['task']}",
                f"q30-{r['task']}-r{r['repeat']}",
                payload["temperature"],
                r["pass"],
                statuses,
                r["turns"],
                r["elapsed_s"],
                r["input_tokens"],
                r["output_tokens"],
                0,
                batch_id,
            ])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", default="clear,ambiguous,blocked,defect")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--max-turns", type=int, default=8)
    ap.add_argument("--timeout", type=int, default=180)
    ap.add_argument("--keep-agents", action="store_true")
    args = ap.parse_args()

    tasks = [t.strip() for t in args.tasks.split(",") if t.strip()]
    ts = _now_tag()
    batch_id = f"q30-delegation-{ts}"
    client = E.Client("http://127.0.0.1:4464")
    runs: list[dict] = []
    try:
        for task in tasks:
            for rep in range(1, args.repeats + 1):
                print(f"[Q30] running task={task} r{rep} model={args.model} ...", flush=True)
                res = run_task(
                    client, task, args.model, rep,
                    args.temperature, args.max_turns, args.timeout, args.keep_agents,
                )
                print(
                    f"[Q30] done {task} r{rep}: pass={res['pass']} turns={res['turns']} "
                    f"in={res['input_tokens']} out={res['output_tokens']} wall={res['elapsed_s']}s "
                    f"checks={res['checks']}",
                    flush=True,
                )
                runs.append(res)
    finally:
        client.close()

    model_slug = args.model.replace("::", "-").replace("/", "-")
    payload = {
        "batch_id": batch_id,
        "timestamp": ts,
        "branch": _git_branch(),
        "commit": _git_head(),
        "model_ref": args.model,
        "tasks": tasks,
        "repeats": args.repeats,
        "temperature": args.temperature,
        "max_turns": args.max_turns,
        "timeout_s": args.timeout,
        "runs": runs,
    }
    RAW.mkdir(parents=True, exist_ok=True)
    raw_path = RAW / f"{ts}-{model_slug}-Q30-delegation.json"
    qb._write(raw_path, json.dumps(payload, indent=2, ensure_ascii=False))
    bdir = write_bundle(batch_id, payload)
    append_csv(batch_id, payload)
    print(f"[Q30] bundle: {bdir}", flush=True)
    print(f"[Q30] raw:    {raw_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
