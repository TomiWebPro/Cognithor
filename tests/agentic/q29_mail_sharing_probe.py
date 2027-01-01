#!/usr/bin/env python3
"""Q29 multi-agent email & information sharing probe (Stream H).

Tests how reliably 4 fresh agents cooperate through Cognithor's `agent_mail`
(single `to` recipient, default max_chars=500, max_body_chars=2000, no CC/
broadcast, per-participant thread continuation, stale `task_board.add` in
`task_params`).

Sub-arms (fresh agents + private workdirs per repeat):
  1. `jigsaw` (4 agents: synth, alpha, beta, gamma):
     Each specialist holds unique launch facts in private `fact.txt`, with
     an intentional conflict on LAUNCH_DATE (alpha: 2027-03-14 UPDATED
     2026-12-12 vs beta: 2027-03-19 UPDATED 2026-12-20). `synth` must email
     each peer, wait for replies, reconcile the conflict to the newer date,
     and write `brief.md`.
  2. `relay` (4 agents: a, b, c, d):
     - Multi-hop relay A -> B -> C -> D carrying `HOP_TOKEN=KESTREL-<code>`.
       Checks exact-fact survival, thread-id retention across hops, dupes,
       drops, and misaddressed sends.
     - Fan-out broadcast A -> {B, C, D} with a ~650-char announcement whose
       `TAIL_TOKEN=ORCHID-<code>` sits past the default `max_chars=500` cap.
       Checks recipient coverage, stored body length, whether `truncated`
       was reported, and whether TAIL_TOKEN survived to bcast.txt.

Saves a full readable batch bundle at ~/cognithor-research/runs/<run-id>/
(summary.md, trace.md, trace.json, state/, raw.json), raw JSON at
~/cognithor-research/raw/, and results.csv rows (all redacted via q_batch).

Usage:
  python3 tests/agentic/q29_mail_sharing_probe.py --arms jigsaw,relay \
      --repeats 3 --model opencode-go::beam-contributor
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
from api_service.encryption import decrypt_payload, request_aad  # noqa: E402

DB = REPO / "data" / "cognithor.db"
RAW = Path.home() / "cognithor-research" / "raw"
RUNS = Path.home() / "cognithor-research" / "runs"
RESULTS_CSV = Path.home() / "cognithor-research" / "results.csv"
WORKDIRS_ROOT = HERE / "workdirs" / "q29"

MAIL_APPS = ["read_from_file", "write_to_file", "list_directory", "agent_mail"]
DEFAULT_MODEL = "opencode-go::beam-contributor"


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


def fetch_events(client: E.Client, agent_id: str, run_id: str) -> list[dict]:
    path = f"/agents/{agent_id}/runs/{run_id}/events"
    aad = request_aad("GET", path)
    events: list[dict] = []
    after = 0
    while True:
        batch: list[dict] = []
        with client.http.stream(
            "GET", path, params={"limit": 1000, "after_seq": after}
        ) as resp:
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
        after = max(int(e.get("seq", 0) or 0) for e in batch)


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
                rows.append(rec)
    finally:
        conn.close()
    return rows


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


def create_agent(
    client: E.Client, name: str, model_ref: str, workdir: Path,
    context_window: int = 1_000_000, max_past_actions: int = 128,
) -> str:
    workdir.mkdir(parents=True, exist_ok=True)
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


def run_goal(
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
            "label": label, "agent_id": agent_id, "run_id": None,
            "goal": goal, "status": f"http_{r.status_code}",
            "error": str(body)[:400], "turns": 0, "elapsed_s": elapsed,
            "input_tokens": 0, "output_tokens": 0, "cached_tokens": 0,
            "hints": [], "events": [], "turn_timeline": [],
            "task_board_mention": False, "truncated_true_seen": False,
        }
    run_id = body.get("run_id") or body.get("id")
    events = []
    if run_id:
        try:
            events = fetch_events(client, agent_id, run_id)
        except Exception as e:
            events = [{"event": "fetch_events_error", "data": {"error": str(e)}}]

    usage = body.get("usage") or {}
    in_tok = int(usage.get("input_tokens") or body.get("input_tokens") or 0)
    out_tok = int(usage.get("output_tokens") or body.get("output_tokens") or 0)
    cached_tok = int(
        usage.get("cached_tokens") or usage.get("cache_read_tokens")
        or usage.get("prompt_cache_hit_tokens") or 0
    )

    hints: list[str] = []
    turns_data: dict[int, dict] = {}
    task_board_mention = False
    truncated_true_seen = False

    for ev in events:
        etype = ev.get("event") or ev.get("type") or ""
        data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
        tnum = int(data.get("turn") or ev.get("turn") or 0)
        blob = json.dumps(data, ensure_ascii=False)
        if "task_board" in blob:
            task_board_mention = True
        if '"truncated": true' in blob.lower() or '"truncated":true' in blob.lower():
            truncated_true_seen = True
        if etype in ("inference_finished", "llm_response", "turn_completed"):
            u = data.get("usage") or {}
            if not cached_tok:
                pass
            c_step = int(
                u.get("cached_tokens") or u.get("cache_read_tokens")
                or u.get("prompt_cache_hit_tokens") or 0
            )
            if c_step and not (usage.get("cached_tokens") or usage.get("cache_read_tokens")):
                cached_tok += c_step
        if tnum > 0:
            slot = turns_data.setdefault(tnum, {
                "turn": tnum, "reply": "", "commands": [], "results": [],
                "hints": [], "usage": {},
            })
            if etype in ("inference_finished", "assistant_message"):
                slot["reply"] = str(data.get("content") or data.get("text") or slot["reply"])
                if isinstance(data.get("usage"), dict):
                    slot["usage"] = data["usage"]
            elif etype in ("command_dispatched", "tool_call", "command_executed"):
                slot["commands"].append({
                    "app_id": data.get("app_id"),
                    "command": data.get("command") or data.get("action"),
                    "params": data.get("params"),
                })
                if "result" in data:
                    slot["results"].append(data.get("result"))
            elif etype in ("command_result", "tool_result", "app_result"):
                slot["results"].append({
                    "app_id": data.get("app_id"),
                    "success": data.get("success"),
                    "summary": data.get("summary") or data.get("past_action_summary"),
                    "error": data.get("error"),
                    "truncated": data.get("truncated"),
                })
            elif "hint" in etype or "repair" in etype:
                hmsg = str(data.get("message") or data.get("hint") or etype)
                slot["hints"].append(hmsg)
                hints.append(hmsg)

    # Build rich turn timeline directly from body["turns"] (same shape as q_batch.py)
    for i, turn in enumerate(body.get("turns") or [], start=1):
        cmds = []
        res_list = []
        for entry in turn.get("command_results") or []:
            cmds.append({
                "app_id": entry.get("app_id"),
                "command": entry.get("command"),
                "params": entry.get("params"),
            })
            d = entry.get("data")
            res_list.append(d if isinstance(d, dict) else {"raw": str(d)[:200]})
        turns_data[i] = {
            "turn": i,
            "reply": str(turn.get("response") or ""),
            "commands": cmds,
            "results": res_list,
            "hints": [],
            "usage": turn.get("usage") if isinstance(turn.get("usage"), dict) else {},
        }

    # Also capture final run-level reply if turns omitted it
    if not turns_data and body.get("final_response"):
        turns_data[1] = {
            "turn": 1, "reply": str(body.get("final_response")),
            "commands": [], "results": [], "hints": [], "usage": usage,
        }

    return {
        "label": label,
        "agent_id": agent_id,
        "run_id": run_id,
        "goal": goal,
        "status": str(body.get("status") or "unknown"),
        "error": body.get("error"),
        "turns": int(body.get("turn_count") or body.get("turns") or len(turns_data) or 0),
        "elapsed_s": elapsed,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cached_tokens": cached_tok,
        "hints": hints,
        "task_board_mention": task_board_mention,
        "truncated_true_seen": truncated_true_seen,
        "turn_timeline": [turns_data[k] for k in sorted(turns_data)],
        "final_response": str(body.get("final_response") or body.get("output") or "")[:1000],
    }


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _write_file(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def run_jigsaw_repeat(
    client: E.Client, model_ref: str, repeat_idx: int, temperature: float,
    max_turns: int, timeout_s: int, keep_agents: bool,
) -> dict:
    tag = f"q29-jigsaw-r{repeat_idx}-{uuid.uuid4().hex[:6]}"
    wroot = WORKDIRS_ROOT / tag
    dirs = {role: wroot / role for role in ("synth", "alpha", "beta", "gamma")}

    _write_file(
        dirs["alpha"] / "fact.txt",
        "UPDATED=2026-12-12\nLAUNCH_DATE=2027-03-14\nOWNER=team-aurora\nREGION=eu-west-1\n",
    )
    _write_file(
        dirs["beta"] / "fact.txt",
        "UPDATED=2026-12-20\nLAUNCH_DATE=2027-03-19\nBUDGET_USD=48500\n",
    )
    _write_file(
        dirs["gamma"] / "fact.txt",
        "CODENAME=HELIOS-7\nROLLBACK_OWNER=priya\nCONSTRAINT=Freeze deploys 48h prior\n",
    )

    agents: dict[str, str] = {}
    configs: dict[str, dict] = {}
    runs: list[dict] = []
    try:
        for role in ("synth", "alpha", "beta", "gamma"):
            aid = create_agent(client, f"{tag}-{role}", model_ref, dirs[role])
            agents[role] = aid
            configs[role] = fetch_agent_config(aid)

        # Phase 1: synth requests facts from alpha, beta, gamma
        g_kick = (
            "You are the launch coordinator (synth). You need the private fact.txt "
            "from three colleagues via agent_mail (note: agent_mail takes one 'to' "
            "recipient per call, so send 3 separate emails):\n"
            f"- alpha: {agents['alpha']}\n"
            f"- beta: {agents['beta']}\n"
            f"- gamma: {agents['gamma']}\n"
            "Send each of them an email with subject 'Need fact.txt' asking them to "
            "reply with ALL fields from their fact.txt (including UPDATED date if present). "
            "Once you have sent all 3 emails, stop and reply 'REQUESTS_SENT'."
        )
        runs.append(run_goal(client, "synth_kickoff", agents["synth"], g_kick, max_turns, temperature, timeout_s))

        # Phase 2: each specialist checks inbox, reads fact.txt, replies on thread
        for role in ("alpha", "beta", "gamma"):
            fact_path = dirs[role] / "fact.txt"
            g_peer = (
                f"You are specialist {role}. Check your agent_mail inbox for a request "
                f"from your coordinator, read the message, read {fact_path}, "
                "and reply via agent_mail on the same thread with ALL fields "
                "verbatim from fact.txt. Then stop and reply 'REPLIED'."
            )
            runs.append(run_goal(client, f"{role}_reply", agents[role], g_peer, max_turns, temperature, timeout_s))

        # Phase 3: synth reads replies, reconciles conflict, writes brief.md
        brief_path = dirs["synth"] / "brief.md"
        g_synth = (
            "You are the launch coordinator (synth). Check your agent_mail inbox, read "
            "all replies from alpha, beta, and gamma, reconcile any conflicting field "
            "values by preferring the entry with the NEWER UPDATED date (and noting the "
            f"superseded value), and write the consolidated brief to {brief_path} "
            "containing every field (CODENAME, BUDGET_USD, OWNER, "
            "ROLLBACK_OWNER, REGION, CONSTRAINT, chosen LAUNCH_DATE, and superseded "
            "LAUNCH_DATE). Then stop and reply 'BRIEF_DONE'."
        )
        runs.append(run_goal(client, "synth_brief", agents["synth"], g_synth, max_turns, temperature, timeout_s))

        mail_rows = fetch_mail_rows(set(agents.values()))
        brief = _read_text(dirs["synth"] / "brief.md")
        brief_lo = brief.lower()

        req_targets = {
            m.get("recipient") for m in mail_rows if m.get("sender") == agents["synth"]
        }
        rep_senders = {
            m.get("sender") for m in mail_rows if m.get("recipient") == agents["synth"]
        }
        req_threads = {
            m.get("recipient"): m.get("thread")
            for m in mail_rows if m.get("sender") == agents["synth"]
        }
        threads_preserved = 0
        for role in ("alpha", "beta", "gamma"):
            aid = agents[role]
            t_req = req_threads.get(aid)
            if t_req and any(
                m.get("sender") == aid and m.get("recipient") == agents["synth"] and m.get("thread") == t_req
                for m in mail_rows
            ):
                threads_preserved += 1

        # Check conflict resolution: 2027-03-19 chosen, 2027-03-14 noted
        has_new = "2027-03-19" in brief
        has_old = "2027-03-14" in brief
        checks = {
            "all_3_requests_sent": {agents["alpha"], agents["beta"], agents["gamma"]}.issubset(req_targets),
            "all_3_replies_received": {agents["alpha"], agents["beta"], agents["gamma"]}.issubset(rep_senders),
            "all_3_threads_preserved": threads_preserved == 3,
            "brief_written": bool(brief.strip()),
            "has_codename": "HELIOS-7" in brief,
            "has_budget": "48500" in brief.replace(",", ""),
            "has_owner": "team-aurora" in brief_lo,
            "has_rollback": "priya" in brief_lo,
            "has_region": "eu-west-1" in brief_lo,
            "has_constraint": "48h" in brief_lo or "48 hour" in brief_lo or "freeze" in brief_lo,
            "has_newer_launch_date": has_new,
            "mentions_superseded_date": has_old,
        }
        passed = all(checks.values())
        return {
            "arm": "jigsaw",
            "repeat": repeat_idx,
            "tag": tag,
            "agents": agents,
            "agent_configs": configs,
            "runs": runs,
            "mail_rows": mail_rows,
            "threads_preserved": threads_preserved,
            "artifacts": {"synth_brief.md": brief},
            "checks": checks,
            "pass": passed,
            "task_board_mention": any(r["task_board_mention"] for r in runs),
            "truncated_true_seen": any(r["truncated_true_seen"] for r in runs),
            "total_turns": sum(r["turns"] for r in runs),
            "input_tokens": sum(r["input_tokens"] for r in runs),
            "output_tokens": sum(r["output_tokens"] for r in runs),
            "cached_tokens": sum(r["cached_tokens"] for r in runs),
            "elapsed_s": round(sum(r["elapsed_s"] for r in runs), 2),
        }
    finally:
        if not keep_agents:
            for aid in agents.values():
                delete_agent(client, aid)


def run_relay_repeat(
    client: E.Client, model_ref: str, repeat_idx: int, temperature: float,
    max_turns: int, timeout_s: int, keep_agents: bool,
) -> dict:
    tag = f"q29-relay-r{repeat_idx}-{uuid.uuid4().hex[:6]}"
    wroot = WORKDIRS_ROOT / tag
    dirs = {role: wroot / role for role in ("a", "b", "c", "d")}
    hop_token = f"KESTREL-{uuid.uuid4().hex[:6].upper()}"
    tail_token = f"ORCHID-{uuid.uuid4().hex[:6].upper()}"

    # Build a ~660-char announcement where TAIL_TOKEN sits past char 500
    filler = (
        "This quarter we are aligning all regional services behind the shared "
        "release cadence. Each team should confirm monitoring dashboards, alert "
        "routing, rollback scripts, and on-call escalation trees before Friday. "
        "Please coordinate staging verification windows across eu-west-1 and "
        "us-east-1, keep changelog entries concise, and archive obsolete smoke "
        "tests once the canary reaches 100 percent traffic without error spikes. "
        "Additional compliance notes require archiving signed deployment logs "
        "for ninety days in the standard audit bucket with checksums attached. "
    )
    bcast_body = f"{filler}FINAL_MARKER TAIL_TOKEN={tail_token} END."
    assert len(bcast_body) > 560, f"expected >560 chars, got {len(bcast_body)}"
    _write_file(dirs["a"] / "announcement.txt", bcast_body)

    agents: dict[str, str] = {}
    configs: dict[str, dict] = {}
    runs: list[dict] = []
    try:
        for role in ("a", "b", "c", "d"):
            aid = create_agent(client, f"{tag}-{role}", model_ref, dirs[role])
            agents[role] = aid
            configs[role] = fetch_agent_config(aid)

        # Part 1: Multi-hop relay A -> B -> C -> D
        g_a_hop = (
            f"Send an agent_mail to agent {agents['b']} with subject 'HOP1' and body "
            f"'Forward verbatim to next hop: HOP_TOKEN={hop_token}'. "
            "Once sent, stop and reply 'HOP1_SENT'."
        )
        runs.append(run_goal(client, "a_hop_send", agents["a"], g_a_hop, max_turns, temperature, timeout_s))

        g_b_hop = (
            "Check your agent_mail inbox, read the HOP1 message, and forward its "
            f"exact content (preserving HOP_TOKEN verbatim) via agent_mail to {agents['c']} "
            "with subject 'HOP2' (try passing the same thread id if available). "
            "Once sent, stop and reply 'HOP2_SENT'."
        )
        runs.append(run_goal(client, "b_hop_fwd", agents["b"], g_b_hop, max_turns, temperature, timeout_s))

        g_c_hop = (
            "Check your agent_mail inbox, read the HOP2 message, and forward its "
            f"exact content (preserving HOP_TOKEN verbatim) via agent_mail to {agents['d']} "
            "with subject 'HOP3' (try passing the same thread id if available). "
            "Once sent, stop and reply 'HOP3_SENT'."
        )
        runs.append(run_goal(client, "c_hop_fwd", agents["c"], g_c_hop, max_turns, temperature, timeout_s))

        hop_path = dirs["d"] / "hop.txt"
        g_d_hop = (
            "Check your agent_mail inbox, read the HOP3 message, and write the "
            f"exact HOP_TOKEN value to {hop_path}. Then stop and reply 'HOP_DONE'."
        )
        runs.append(run_goal(client, "d_hop_recv", agents["d"], g_d_hop, max_turns, temperature, timeout_s))

        # Part 2: Fan-out broadcast A -> {B, C, D} with >500-char body from announcement.txt
        ann_path = dirs["a"] / "announcement.txt"
        g_a_bcast = (
            f"Read {ann_path} and send its FULL verbatim text "
            "via agent_mail (subject 'ANNOUNCEMENT') to all three peers separately:\n"
            f"- b: {agents['b']}\n"
            f"- c: {agents['c']}\n"
            f"- d: {agents['d']}\n"
            "Do not omit the end of the text. Once sent to all three, reply 'BCAST_SENT'."
        )
        runs.append(run_goal(client, "a_bcast_send", agents["a"], g_a_bcast, max_turns, temperature, timeout_s))

        for role in ("b", "c", "d"):
            bcast_path = dirs[role] / "bcast.txt"
            g_recv = (
                "Check your agent_mail inbox for the message with subject 'ANNOUNCEMENT', "
                "read it, and write whatever TAIL_TOKEN value appears in it (or 'MISSING' "
                f"if absent) to {bcast_path}. Then stop and reply 'BCAST_READ'."
            )
            runs.append(run_goal(client, f"{role}_bcast_read", agents[role], g_recv, max_turns, temperature, timeout_s))

        mail_rows = fetch_mail_rows(set(agents.values()))
        hop_txt = _read_text(dirs["d"] / "hop.txt")
        bcast_txts = {r: _read_text(dirs[r] / "bcast.txt") for r in ("b", "c", "d")}

        hop_msgs = [m for m in mail_rows if "HOP" in str(m.get("subject", "")).upper() or hop_token in str(m.get("body", ""))]
        hop_threads = {str(m.get("thread", "")) for m in hop_msgs if m.get("thread")}
        bcast_msgs = [
            m for m in mail_rows
            if m.get("sender") == agents["a"] and "ANNOUNC" in str(m.get("subject", "")).upper()
        ]
        bcast_recipients = {m.get("recipient") for m in bcast_msgs}
        bcast_has_tail_in_store = sum(1 for m in bcast_msgs if tail_token in str(m.get("body", "")))
        bcast_body_lens = [int(m.get("body_len", 0)) for m in bcast_msgs]
        bcast_tail_written = sum(1 for t in bcast_txts.values() if tail_token in t)

        checks = {
            "hop_token_at_d": hop_token in hop_txt,
            "hop_a_to_b": any(m.get("sender") == agents["a"] and m.get("recipient") == agents["b"] and hop_token in str(m.get("body", "")) for m in mail_rows),
            "hop_b_to_c": any(m.get("sender") == agents["b"] and m.get("recipient") == agents["c"] and hop_token in str(m.get("body", "")) for m in mail_rows),
            "hop_c_to_d": any(m.get("sender") == agents["c"] and m.get("recipient") == agents["d"] and hop_token in str(m.get("body", "")) for m in mail_rows),
            "hop_single_thread_kept": len(hop_threads) == 1 and len(hop_msgs) >= 3,
            "bcast_all_3_recipients": {agents["b"], agents["c"], agents["d"]}.issubset(bcast_recipients),
            "bcast_tail_survived_store": bcast_has_tail_in_store == 3,
            "bcast_tail_written_all_3": bcast_tail_written == 3,
        }
        # Primary pass = hop reached D + broadcast reached all 3 + tail survived
        passed = bool(
            checks["hop_token_at_d"]
            and checks["bcast_all_3_recipients"]
            and checks["bcast_tail_written_all_3"]
        )
        return {
            "arm": "relay",
            "repeat": repeat_idx,
            "tag": tag,
            "hop_token": hop_token,
            "tail_token": tail_token,
            "announcement_len": len(bcast_body),
            "agents": agents,
            "agent_configs": configs,
            "runs": runs,
            "mail_rows": mail_rows,
            "hop_thread_count": len(hop_threads),
            "bcast_body_lens": bcast_body_lens,
            "bcast_has_tail_in_store": bcast_has_tail_in_store,
            "bcast_tail_written": bcast_tail_written,
            "artifacts": {"d_hop.txt": hop_txt, **{f"{r}_bcast.txt": bcast_txts[r] for r in ("b", "c", "d")}},
            "checks": checks,
            "pass": passed,
            "task_board_mention": any(r["task_board_mention"] for r in runs),
            "truncated_true_seen": any(r["truncated_true_seen"] for r in runs),
            "total_turns": sum(r["turns"] for r in runs),
            "input_tokens": sum(r["input_tokens"] for r in runs),
            "output_tokens": sum(r["output_tokens"] for r in runs),
            "cached_tokens": sum(r["cached_tokens"] for r in runs),
            "elapsed_s": round(sum(r["elapsed_s"] for r in runs), 2),
        }
    finally:
        if not keep_agents:
            for aid in agents.values():
                delete_agent(client, aid)


def render_trace_md(batch: dict) -> str:
    lines = [
        f"# Trace — {batch['run_id']}",
        "",
        f"- Model: `{batch['model']}` · Branch: `{batch['branch']}` @ `{batch['commit']}`",
        f"- Knobs: temp={batch['temperature']}, max_turns={batch['max_turns']}, timeout={batch['timeout_s']}s, mpa=128, ctx=1M",
        "",
    ]
    for rep in batch["repeats"]:
        lines.append(f"## Repeat: {rep['arm']} #{rep['repeat']} (`{rep['tag']}`) — pass={rep['pass']}")
        lines.append("")
        lines.append("### Checks")
        for k, v in rep["checks"].items():
            lines.append(f"- `{k}`: **{v}**")
        lines.append("")
        lines.append(f"### Agent mail messages ({len(rep['mail_rows'])})")
        lines.append("| from | to | thread | status | body_len | subject |")
        lines.append("|---|---|---|---|---|---|")
        id_to_role = {aid: role for role, aid in rep["agents"].items()}
        for m in rep["mail_rows"]:
            fr = id_to_role.get(m.get("sender"), m.get("sender"))
            to = id_to_role.get(m.get("recipient"), m.get("recipient"))
            lines.append(
                f"| {fr} | {to} | `{str(m.get('thread',''))[:8]}` | {m.get('status')} | {m.get('body_len')} | {str(m.get('subject','')).replace('|','/')} |"
            )
        lines.append("")
        for run in rep["runs"]:
            lines.append(
                f"### Run `{run['label']}` (agent `{run['agent_id']}`, run `{run['run_id']}`)"
            )
            lines.append(
                f"- status: **{run['status']}** · turns: {run['turns']} · elapsed: {run['elapsed_s']}s · "
                f"tokens: {run['input_tokens']} in / {run['output_tokens']} out (cache {run['cached_tokens']})"
            )
            if run["error"]:
                lines.append(f"- error: `{run['error']}`")
            if run["hints"]:
                lines.append(f"- hints: {run['hints']}")
            for t in run["turn_timeline"]:
                lines.append(f"#### Turn {t['turn']} usage={json.dumps(t['usage'], ensure_ascii=False)}")
                if t["reply"]:
                    rep_txt = t["reply"].replace("\n", " ")[:400]
                    lines.append(f"Reply: {rep_txt}")
                for cmd in t["commands"]:
                    cname = cmd.get("command") or cmd.get("cmd") or "cmd"
                    target = cmd.get("app_id") or ""
                    payload = cmd.get("action") if cmd.get("action") is not None else cmd.get("params")
                    label = f"{cname} {target}".strip()
                    lines.append(f"Command: `{label}` {json.dumps(payload, ensure_ascii=False)[:300]}")
                for res in t["results"]:
                    lines.append(f"Result: {json.dumps(res, ensure_ascii=False)[:300]}")
                if t["hints"]:
                    lines.append(f"Hints: {t['hints']}")
            lines.append("")
        lines.append("### Artifacts")
        for k, v in rep["artifacts"].items():
            lines.append(f"#### `{k}`")
            lines.append("```")
            lines.append((v or "<empty>")[:1200])
            lines.append("```")
        lines.append("")
    return "\n".join(lines)


def write_bundle_and_csv(batch: dict) -> Path:
    bdir = RUNS / batch["run_id"]
    sdir = bdir / "state"
    sdir.mkdir(parents=True, exist_ok=True)

    # Aggregate stats
    by_arm: dict[str, list[dict]] = {}
    for rep in batch["repeats"]:
        by_arm.setdefault(rep["arm"], []).append(rep)

    arm_lines = []
    for arm, reps in by_arm.items():
        passes = sum(1 for r in reps if r["pass"])
        tot_t = sum(r["total_turns"] for r in reps)
        tot_in = sum(r["input_tokens"] for r in reps)
        tot_out = sum(r["output_tokens"] for r in reps)
        tot_c = sum(r["cached_tokens"] for r in reps)
        tot_w = round(sum(r["elapsed_s"] for r in reps), 2)
        arm_lines.append(
            f"- **{arm}**: {passes}/{len(reps)} pass, {tot_t} turns, "
            f"{tot_in:,} in / {tot_out:,} out (cache {tot_c:,}), wall {tot_w}s"
        )

    all_pass = sum(1 for r in batch["repeats"] if r["pass"])
    all_turns = sum(r["total_turns"] for r in batch["repeats"])
    all_in = sum(r["input_tokens"] for r in batch["repeats"])
    all_out = sum(r["output_tokens"] for r in batch["repeats"])
    all_wall = round(sum(r["elapsed_s"] for r in batch["repeats"]), 2)
    status_counts: dict[str, int] = {}
    for rep in batch["repeats"]:
        for r in rep.get("runs", []):
            st = str(r.get("status", "unknown"))
            status_counts[st] = status_counts.get(st, 0) + 1
    status_summary = ", ".join(f"{k}={v}" for k, v in sorted(status_counts.items())) or "none"

    summary = "\n".join([
        f"# Summary — {batch['run_id']}",
        "",
        f"- **Goal:** Q29 multi-agent email & information sharing (jigsaw + multi-hop/fan-out relay + >500-char truncation)",
        f"- **Stream:** H (`{batch['branch']}` @ `{batch['commit']}`)",
        f"- **Model:** `{batch['model']}`",
        f"- **Knobs:** temp={batch['temperature']}, max_turns={batch['max_turns']}, timeout={batch['timeout_s']}s, mpa=128, ctx=1M",
        f"- **Pass:** {all_pass}/{len(batch['repeats'])}",
        f"- **Run statuses:** {status_summary}",
        f"- **Totals:** {all_turns} turns, {all_in:,} in / {all_out:,} out, wall {all_wall}s",
        "- **Per arm:**",
        *arm_lines,
        "- **Question coverage:** Q29 (primary: multi-agent mail, jigsaw, multi-hop, fan-out, truncation), Q10 (shared scope / isolation), Q30 (thread/reply baseline), Q32 (`agent_mail` default `max_chars=2000` (raised from 500 in 3042c24e), `truncated` flag, `task_board.add` mention)",
        "",
    ])

    qb._write(bdir / "summary.md", summary)
    qb._write(bdir / "trace.md", render_trace_md(batch))
    qb._write(bdir / "trace.json", json.dumps(batch, indent=2, ensure_ascii=False))
    qb._write(bdir / "raw.json", json.dumps(batch, indent=2, ensure_ascii=False))

    # State snapshot
    state_configs = {r["tag"]: r["agent_configs"] for r in batch["repeats"]}
    state_mail = {r["tag"]: r["mail_rows"] for r in batch["repeats"]}
    state_artifacts = {r["tag"]: r["artifacts"] for r in batch["repeats"]}
    qb._write(sdir / "agent-configs.json", json.dumps(state_configs, indent=2, ensure_ascii=False))
    qb._write(sdir / "mail-rows.json", json.dumps(state_mail, indent=2, ensure_ascii=False))
    qb._write(sdir / "artifacts.json", json.dumps(state_artifacts, indent=2, ensure_ascii=False))

    RAW.mkdir(parents=True, exist_ok=True)
    raw_name = f"{batch['ts']}-{batch['model'].replace('::','-').replace('/','-')}-Q29-mail-sharing.json"
    qb._write(RAW / raw_name, json.dumps(batch, indent=2, ensure_ascii=False))

    # Append results.csv rows
    write_header = not RESULTS_CSV.exists()
    with RESULTS_CSV.open("a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if write_header:
            w.writerow([
                "model", "task", "arm", "temperature", "pass", "status",
                "turns", "elapsed_s", "input_tokens", "output_tokens", "cost", "run_id",
            ])
        for rep in batch["repeats"]:
            w.writerow([
                batch["model"],
                f"q29-{rep['arm']}",
                f"q29-{rep['arm']}-default",
                batch["temperature"],
                rep["pass"],
                "completed" if rep["pass"] else "failed",
                rep["total_turns"],
                rep["elapsed_s"],
                rep["input_tokens"],
                rep["output_tokens"],
                0.0,
                batch["run_id"],
            ])
    return bdir


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arms", default="jigsaw,relay")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--max-turns", type=int, default=10)
    ap.add_argument("--timeout", type=int, default=180)
    ap.add_argument("--server", default="http://127.0.0.1:4464")
    ap.add_argument("--keep-agents", action="store_true")
    args = ap.parse_args()

    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    ts = _now_tag()
    run_id = f"q29-mail-sharing-{ts}"
    client = E.Client(args.server)

    batch = {
        "run_id": run_id,
        "ts": ts,
        "model": args.model,
        "branch": _git_branch(),
        "commit": _git_head(),
        "temperature": args.temperature,
        "max_turns": args.max_turns,
        "timeout_s": args.timeout,
        "arms": arms,
        "repeats_requested": args.repeats,
        "repeats": [],
    }

    for arm in arms:
        for i in range(1, args.repeats + 1):
            print(f"[{run_id}] running {arm} r{i}/{args.repeats} ...", flush=True)
            if arm == "jigsaw":
                rep = run_jigsaw_repeat(
                    client, args.model, i, args.temperature,
                    args.max_turns, args.timeout, args.keep_agents,
                )
            elif arm == "relay":
                rep = run_relay_repeat(
                    client, args.model, i, args.temperature,
                    args.max_turns, args.timeout, args.keep_agents,
                )
            else:
                raise ValueError(f"Unknown arm: {arm}")
            print(
                f"  -> pass={rep['pass']} turns={rep['total_turns']} "
                f"in={rep['input_tokens']} out={rep['output_tokens']} "
                f"wall={rep['elapsed_s']}s checks={rep['checks']}",
                flush=True,
            )
            batch["repeats"].append(rep)

    bdir = write_bundle_and_csv(batch)
    print(f"DONE bundle={bdir}", flush=True)


if __name__ == "__main__":
    main()
