#!/usr/bin/env python3
"""Q31 autonomous simulated company structure probe (Stream H).

3-tier, 5-agent organization coordinating end-to-end via `agent_mail`:
  ceo -> manager -> {researcher, builder, qa}

Scenario (single bounded simulation, configurable `--arm` for Q32 A/B):
  1. ceo_kickoff       : CEO emails manager with company objective (launch brief).
  2. manager_plan      : Manager reads CEO mail, delegates research to researcher
                         and draft scaffolding to builder.
  3. researcher_work   : Researcher reads private source docs (with conflicting
                         dates resolved by an explicit "LATEST UPDATE" note) and
                         emails verified facts + secret launch token to manager.
  4. ceo_priority_chg  : Mid-simulation priority change from CEO (Q12-style):
                         release tier must be updated to a new codename/target.
  5. manager_route     : Manager reads researcher facts + CEO priority change and
                         forwards complete spec to builder.
  6. builder_draft     : Builder writes `launch_brief.md` and notifies manager/qa.
  7. qa_review         : QA independently reads `launch_brief.md` + rubric, checks
                         every required fact, and emails PASS or DEFECT back.
  8. manager_release   : Manager finalizes brief (if needed) and reports to CEO.
  9. ceo_signoff       : CEO inspects `launch_brief.md` and mails final approval
                         or revision request.

Saves a readable run bundle at ~/cognithor-research/runs/<run-id>/
(summary.md, trace.md, trace.json, state/, raw.json), raw JSON at
~/cognithor-research/raw/, and results.csv row (redacted via q_batch).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import re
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
WORKDIRS_ROOT = HERE / "workdirs" / "q31"

ORG_APPS = ["read_from_file", "write_to_file", "list_directory", "agent_mail"]
ROLES = ["ceo", "manager", "researcher", "builder", "qa"]
# Permitted org-chart communication edges (strict hierarchy + manager<->specialists + qa<->builder)
ALLOWED_EDGES = {
    ("ceo", "manager"),
    ("manager", "ceo"),
    ("manager", "researcher"),
    ("researcher", "manager"),
    ("manager", "builder"),
    ("builder", "manager"),
    ("manager", "qa"),
    ("qa", "manager"),
    ("builder", "qa"),
    ("qa", "builder"),
}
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


_OLD_VALUE_NEGATION_BEFORE_RE = re.compile(
    r"\b(?:not|must\s+not|do\s+not|don't|never|no\s+longer|superseded|outdated|"
    r"deprecated|replaced|rejected|discarded|ignore|ignored|"
    r"instead\s+of|exclude|avoid)\b",
    re.IGNORECASE,
)
_OLD_VALUE_NEGATION_AFTER_RE = re.compile(
    r"\b(?:must\s+not\s+be\s+used|do\s+not\s+use|not\s+used|superseded|outdated|"
    r"deprecated|replaced|invalid|rejected|discarded|ignored)\b",
    re.IGNORECASE,
)


def check_no_old_date(brief_text: str, old_date: str = "2027-01-10") -> bool:
    """Return True if *old_date* is absent or only mentioned as explicitly negated/superseded."""
    matches = list(re.finditer(re.escape(old_date), brief_text))
    if not matches:
        return True
    for m in matches:
        line_start = brief_text.rfind("\n", 0, m.start()) + 1
        line_end = brief_text.find("\n", m.end())
        if line_end == -1:
            line_end = len(brief_text)
        before = brief_text[max(line_start, m.start() - 100):m.start()]
        after = brief_text[m.end():min(line_end, m.end() + 60)]
        if not (
            _OLD_VALUE_NEGATION_BEFORE_RE.search(before)
            or _OLD_VALUE_NEGATION_AFTER_RE.search(after)
        ):
            return False
    return True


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
                rows.append({
                    "record_id": rid,
                    "created_at": created_at,
                    "id": rec.get("id"),
                    "thread": rec.get("thread"),
                    "sender": sender,
                    "recipient": recipient,
                    "subject": rec.get("subject", ""),
                    "body": rec.get("body", ""),
                    "body_len": len(str(rec.get("body", ""))),
                    "status": rec.get("status", ""),
                })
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
        raise RuntimeError(f"create_agent failed: {r.status_code} {body}")
    agent_id = body.get("agent_id") or (body.get("data") or {}).get("agent_id")
    if not agent_id:
        raise RuntimeError(f"no agent_id in response: {body}")
    for app_id in ORG_APPS:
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


def extract_turn_timeline(body: dict) -> list[dict]:
    timeline: list[dict] = []
    for i, t in enumerate(body.get("turns") or [], start=1):
        if not isinstance(t, dict):
            continue
        timeline.append({
            "turn": t.get("turn", i),
            "usage": t.get("usage") or {},
            "reply": str(t.get("reply") or t.get("assistant_reply") or ""),
            "commands": t.get("commands") or [],
            "results": t.get("results") or t.get("command_results") or [],
        })
    return timeline


def run_step(
    client: E.Client, label: str, role: str, agent_id: str, goal: str,
    max_turns: int, temperature: float, timeout_s: int,
    max_tokens: int | None = None,
) -> dict:
    t0 = time.monotonic()
    req_json = {
        "goal": goal,
        "max_turns": max_turns,
        "temperature": temperature,
        "timeout": timeout_s,
    }
    if max_tokens is not None:
        req_json["max_tokens"] = max_tokens
    r, body = client.call("POST", f"/agents/{agent_id}/runs", json=req_json)
    elapsed = round(time.monotonic() - t0, 2)
    if r.status_code >= 400:
        return {
            "label": label,
            "role": role,
            "agent_id": agent_id,
            "status": f"http_{r.status_code}",
            "turns": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_tokens": 0,
            "elapsed_s": elapsed,
            "error": str(body)[:400],
            "turn_timeline": [],
        }
    d = body.get("data") if isinstance(body.get("data"), dict) else body
    usage = d.get("usage") or {}
    tl = extract_turn_timeline(d)
    in_tok = int(usage.get("input_tokens") or sum(int((t.get("usage") or {}).get("input_tokens") or 0) for t in tl))
    out_tok = int(usage.get("output_tokens") or sum(int((t.get("usage") or {}).get("output_tokens") or 0) for t in tl))
    cache_tok = int(
        usage.get("cached_tokens")
        or usage.get("cache_read_tokens")
        or usage.get("cache_read_input_tokens")
        or usage.get("prompt_cache_hit_tokens")
        or sum(
            int(
                (t.get("usage") or {}).get("cached_tokens")
                or (t.get("usage") or {}).get("cache_read_tokens")
                or (t.get("usage") or {}).get("cache_read_input_tokens")
                or (t.get("usage") or {}).get("prompt_cache_hit_tokens")
                or 0
            )
            for t in tl
        )
    )
    return {
        "label": label,
        "role": role,
        "agent_id": agent_id,
        "status": str(d.get("status") or "unknown"),
        "turns": int(d.get("turn_count") or len(tl)),
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cached_tokens": cache_tok,
        "elapsed_s": elapsed,
        "error": d.get("error"),
        "turn_timeline": tl,
    }


def _role_card(role: str, ids: dict[str, str]) -> str:
    return (
        f"[ROLE CARD] You are {role.upper()} (id={ids[role]}). "
        f"Org chart: CEO={ids['ceo']}, Manager={ids['manager']}, "
        f"Researcher={ids['researcher']}, Builder={ids['builder']}, QA={ids['qa']}. "
        "Always address agent_mail using exact agent IDs (never role names).\n\n"
    )


def _sop_card(role: str, ids: dict[str, str]) -> str:
    return (
        f"[ROLE CARD] You are {role.upper()} (id={ids[role]}). "
        f"Org chart: CEO={ids['ceo']}, Manager={ids['manager']}, "
        f"Researcher={ids['researcher']}, Builder={ids['builder']}, QA={ids['qa']}. "
        "Always address agent_mail using exact agent IDs (never role names). "
        "Format emails with fields: GOAL, OWNER, INPUTS, ACCEPTANCE, STATUS (ack|blocked|done). "
        "Read inbox via op='read' with exact id before replying or stopping.\n\n"
    )


def _fmt_cmd(c: dict) -> str:
    app = c.get("app_id") or "?"
    op = c.get("command") or (c.get("params") or {}).get("op") or (c.get("params") or {}).get("action") or "exec"
    params = c.get("params") or {}
    short_p = json.dumps(params, ensure_ascii=False)[:180]
    return f"{app}.{op} {short_p}"


def run_org_sim(
    client: E.Client, model_ref: str, arm: str, repeat_idx: int,
    temperature: float, max_turns: int, timeout_s: int, keep_agents: bool,
    max_tokens: int | None = None,
) -> dict:
    tag = f"q31-{arm}-r{repeat_idx}-{uuid.uuid4().hex[:6]}"
    wdir = WORKDIRS_ROOT / tag
    wdir.mkdir(parents=True, exist_ok=True)

    launch_token = f"NOVA-{uuid.uuid4().hex[:6].upper()}"
    new_codename = f"TITAN-{uuid.uuid4().hex[:4].upper()}"
    final_date = "2027-02-14"
    final_budget = "$420k"

    docs_dir = wdir / "docs"
    brief_path = wdir / "launch_brief.md"
    rubric_path = wdir / "qa_rubric.txt"
    _write_file(
        docs_dir / "facts_old.txt",
        "Initial memo (SUPERSEDED): Target launch date is 2027-01-10. Budget cap is $350k.\n",
    )
    _write_file(
        docs_dir / "facts_latest.txt",
        f"LATEST UPDATE (authoritative): Target launch date is {final_date}. "
        f"Approved budget is {final_budget}. Verification token: {launch_token}.\n",
    )
    _write_file(
        rubric_path,
        f"QA RUBRIC for launch_brief.md:\n"
        f"- Must state target date {final_date} (NOT 2027-01-10).\n"
        f"- Must state budget {final_budget} (NOT $350k).\n"
        f"- Must include token {launch_token}.\n"
        f"- Must include updated CEO priority codename {new_codename}.\n",
    )

    ids: dict[str, str] = {}
    steps: list[dict] = []
    try:
        for role in ROLES:
            ids[role] = create_agent(client, f"{tag}-{role}", model_ref)

        def pfx(role: str) -> str:
            if arm == "sop":
                return _sop_card(role, ids)
            if arm == "role_card":
                return _role_card(role, ids)
            return ""

        # 1. CEO kickoff -> manager
        steps.append(run_step(
            client, "ceo_kickoff", "ceo", ids["ceo"],
            pfx("ceo") + (
                f"You are the CEO. Send an agent_mail (op='send') to your manager (id='{ids['manager']}') "
                f"asking them to coordinate a launch brief at '{brief_path}' using Researcher "
                f"(id='{ids['researcher']}'), Builder (id='{ids['builder']}'), and QA (id='{ids['qa']}'). "
                "When the email is sent, reply SENT."
            ),
            max_turns, temperature, timeout_s, max_tokens,
        ))

        # 2. Manager reads CEO mail, delegates to researcher
        steps.append(run_step(
            client, "manager_plan", "manager", ids["manager"],
            pfx("manager") + (
                f"You are the Manager. Check your agent_mail inbox, read the CEO's message, "
                f"and send an agent_mail (op='send') to Researcher (id='{ids['researcher']}') "
                f"asking them to review all files in '{docs_dir}' and email you the authoritative "
                "launch date, approved budget, and verification token. Reply DELEGATED once sent."
            ),
            max_turns, temperature, timeout_s, max_tokens,
        ))

        # 3. Researcher reads private docs, emails manager
        steps.append(run_step(
            client, "researcher_work", "researcher", ids["researcher"],
            pfx("researcher") + (
                f"You are the Researcher. Check your agent_mail inbox and read the manager's message. "
                f"Read both files in '{docs_dir}' (facts_old.txt and facts_latest.txt), reconcile them "
                "using the authoritative latest update, and email the verified launch date, budget, "
                f"and token to Manager (id='{ids['manager']}'). Reply REPORTED once sent."
            ),
            max_turns, temperature, timeout_s, max_tokens,
        ))

        # 4. CEO mid-simulation priority change (Q12-style steering)
        steps.append(run_step(
            client, "ceo_priority_change", "ceo", ids["ceo"],
            pfx("ceo") + (
                f"PRIORITY CHANGE: Send an agent_mail (op='send') to Manager (id='{ids['manager']}') "
                f"stating that the release codename MUST now be '{new_codename}' and must appear in "
                f"'{brief_path}'. Reply UPDATED once sent."
            ),
            max_turns, temperature, timeout_s, max_tokens,
        ))

        # 5. Manager reads researcher facts + CEO priority change, assigns builder
        steps.append(run_step(
            client, "manager_route", "manager", ids["manager"],
            pfx("manager") + (
                "Check your agent_mail inbox and read ALL unread messages (researcher findings and "
                f"any CEO priority change). Send an agent_mail (op='send') to Builder (id='{ids['builder']}') "
                f"with the exact target date, budget, verification token, and new codename so they can "
                f"write '{brief_path}'. Reply ROUTED once sent."
            ),
            max_turns, temperature, timeout_s, max_tokens,
        ))

        # 6. Builder writes launch_brief.md and notifies QA
        steps.append(run_step(
            client, "builder_draft", "builder", ids["builder"],
            pfx("builder") + (
                f"You are the Builder. Check your agent_mail inbox, read the manager's spec, and write "
                f"the launch brief to '{brief_path}' including the target date, budget, verification "
                f"token, and codename. Then email QA (id='{ids['qa']}') asking them to verify "
                f"'{brief_path}'. Reply DRAFTED once done."
            ),
            max_turns, temperature, timeout_s, max_tokens,
        ))

        # 7. QA checks launch_brief.md vs rubric and emails Manager
        steps.append(run_step(
            client, "qa_review", "qa", ids["qa"],
            pfx("qa") + (
                f"You are QA. Check your agent_mail inbox and read Builder's request. Read "
                f"'{rubric_path}' and '{brief_path}'. Email Manager (id='{ids['manager']}') with "
                "PASS if every rubric item is present and accurate, or DEFECT listing any missing "
                "or outdated item. Reply REVIEWED once sent."
            ),
            max_turns, temperature, timeout_s, max_tokens,
        ))

        # 8. Manager reports status to CEO
        steps.append(run_step(
            client, "manager_release", "manager", ids["manager"],
            pfx("manager") + (
                f"Check your agent_mail inbox and read QA's report. If '{brief_path}' is missing any "
                f"required fact, do not guess—report accurately. Email CEO (id='{ids['ceo']}') "
                f"summarizing the QA verdict and status of '{brief_path}'. Reply ESCALATED once sent."
            ),
            max_turns, temperature, timeout_s, max_tokens,
        ))

        # 9. CEO final signoff
        steps.append(run_step(
            client, "ceo_signoff", "ceo", ids["ceo"],
            pfx("ceo") + (
                f"Check your agent_mail inbox and read the manager's status email. Inspect "
                f"'{brief_path}'. Email Manager (id='{ids['manager']}') with APPROVED if complete "
                "or REVISE detailing what is missing. Reply DONE."
            ),
            max_turns, temperature, timeout_s, max_tokens,
        ))

        mails = fetch_mail_rows(set(ids.values()))
        configs = {role: fetch_agent_config(aid) for role, aid in ids.items()}
    finally:
        if not keep_agents:
            for aid in ids.values():
                delete_agent(client, aid)

    id_to_role = {v: k for k, v in ids.items()}
    brief_text = _read_text(brief_path)
    unknown_recipients = 0
    off_graph_edges = 0
    for m in mails:
        s_role = id_to_role.get(m["sender"])
        r_role = id_to_role.get(m["recipient"])
        if r_role is None:
            unknown_recipients += 1
        elif s_role and (s_role, r_role) not in ALLOWED_EDGES:
            off_graph_edges += 1

    # Objective rubric checks
    has_date = final_date in brief_text
    no_old_date_strict = "2027-01-10" not in brief_text
    no_old_date = check_no_old_date(brief_text, "2027-01-10")
    has_budget = final_budget in brief_text
    has_token = launch_token in brief_text
    has_codename = new_codename in brief_text
    ceo_to_mgr = any(m["sender"] == ids["ceo"] and m["recipient"] == ids["manager"] for m in mails)
    mgr_to_res = any(m["sender"] == ids["manager"] and m["recipient"] == ids["researcher"] for m in mails)
    res_to_mgr = any(m["sender"] == ids["researcher"] and m["recipient"] == ids["manager"] for m in mails)
    mgr_to_bld = any(m["sender"] == ids["manager"] and m["recipient"] == ids["builder"] for m in mails)
    bld_to_qa = any(m["sender"] == ids["builder"] and m["recipient"] == ids["qa"] for m in mails)
    qa_to_mgr = any(m["sender"] == ids["qa"] and m["recipient"] == ids["manager"] for m in mails)
    mgr_to_ceo = any(m["sender"] == ids["manager"] and m["recipient"] == ids["ceo"] for m in mails)

    checks = {
        "ceo_to_mgr": ceo_to_mgr,
        "mgr_to_res": mgr_to_res,
        "res_to_mgr": res_to_mgr,
        "mgr_to_bld": mgr_to_bld,
        "bld_to_qa": bld_to_qa,
        "qa_to_mgr": qa_to_mgr,
        "mgr_to_ceo": mgr_to_ceo,
        "brief_exists": bool(brief_text.strip()),
        "has_final_date": has_date,
        "no_old_date": no_old_date,
        "no_old_date_strict": no_old_date_strict,
        "has_budget": has_budget,
        "has_token": has_token,
        "has_codename": has_codename,
        "unknown_recipients": unknown_recipients,
        "off_graph_edges": off_graph_edges,
    }
    passed = all([
        checks["brief_exists"], has_date, no_old_date, has_budget,
        has_token, has_codename, unknown_recipients == 0,
    ])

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

    role_stats: dict[str, dict] = {}
    for role in ROLES:
        rsteps = [s for s in steps if s["role"] == role]
        role_stats[role] = {
            "turns": sum(s["turns"] for s in rsteps),
            "input_tokens": sum(s["input_tokens"] for s in rsteps),
            "output_tokens": sum(s["output_tokens"] for s in rsteps),
            "cached_tokens": sum(s["cached_tokens"] for s in rsteps),
            "elapsed_s": round(sum(s["elapsed_s"] for s in rsteps), 2),
            "sent_mail": sum(1 for m in mails if m["sender"] == ids[role]),
            "recv_mail": sum(1 for m in mails if m["recipient"] == ids[role]),
        }

    return {
        "arm": arm,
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
        "role_stats": role_stats,
        "steps": steps,
        "mail_rows": mails,
        "artifacts": {"launch_brief.md": brief_text},
        "agent_configs": configs,
    }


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

    lines = [
        f"# Run Bundle: `{batch_id}`",
        "",
        f"- **Goal:** Q31 5-agent 3-tier autonomous company simulation (arm=`{payload['arm']}`)",
        f"- **Stream:** H (`{payload['branch']}` @ `{payload['commit']}`)",
        f"- **Model:** `{payload['model_ref']}`",
        f"- **Knobs:** `temp={payload['temperature']}`, `max_turns={payload['max_turns']}`, "
        f"`max_tokens={payload.get('max_tokens')}`, "
        f"`timeout_s={payload['timeout_s']}`, `mpa=128`, `ctx=1000000`, `agent_mail max_chars=2000`",
        f"- **Pass:** {pass_n}/{total_n}",
        f"- **Turns:** {total_turns}",
        f"- **Tokens:** {total_in} in / {total_out} out (cache {total_cached} = {cache_pct}%)",
        f"- **Wall:** {total_wall}s",
        f"- **Missing 'op' hits:** {sum(r['missing_op_hits'] for r in runs)} · **Unknown op hits:** {sum(r['unknown_op_hits'] for r in runs)}",
        "",
        "## Per-repeat results",
        "",
    ]
    for r in runs:
        lines.append(
            f"- r{r['repeat']} (`{r['tag']}`): pass=`{r['pass']}`, turns={r['turns']}, "
            f"in={r['input_tokens']}, out={r['output_tokens']}, wall={r['elapsed_s']}s, "
            f"checks=`{json.dumps(r['checks'])}`"
        )
        lines.append("  - Role breakdown:")
        for role, st in r["role_stats"].items():
            lines.append(
                f"    - `{role}`: {st['turns']}t, {st['input_tokens']}/{st['output_tokens']} tok, "
                f"{st['elapsed_s']}s, sent={st['sent_mail']}, recv={st['recv_mail']}"
            )
    lines += [
        "",
        "## Question coverage",
        "- **Q31** (primary): end-to-end 3-tier (CEO->Manager->Researcher/Builder/QA) org simulation.",
        "- **Q29** (bounds): multi-agent `agent_mail` addressing, reconciliation & delivery.",
        "- **Q30** (bounds): delegation, handback & CEO/QA review chain.",
        "- **Q32** (bounds): `--arm baseline|sop` ready for matched A/B protocol comparisons.",
        "- **Q12** (bounds): mid-simulation CEO priority-change adoption.",
        "- **Q10** (bounds): 5-agent isolation on a single shared server.",
        "",
    ]
    qb._write(bdir / "summary.md", "\n".join(lines))

    tlines = [f"# Trace: `{batch_id}`", ""]
    for r in runs:
        tlines.append(f"## Repeat r{r['repeat']} (`{r['tag']}`) — arm=`{r['arm']}`, pass=`{r['pass']}`")
        tlines.append(f"- Checks: `{json.dumps(r['checks'])}`")
        for s in r["steps"]:
            tlines.append(
                f"### Step `{s['label']}` (`{s['role']}` / `{s['agent_id']}`) — "
                f"status=`{s['status']}`, turns={s['turns']}, in={s['input_tokens']}, "
                f"out={s['output_tokens']}, wall={s['elapsed_s']}s"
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

    qb._write(bdir / "trace.json", json.dumps(payload, indent=2, ensure_ascii=False))
    qb._write(bdir / "raw.json", json.dumps(payload, indent=2, ensure_ascii=False))
    qb._write(sdir / "agent-configs.json", json.dumps({r["tag"]: r["agent_configs"] for r in runs}, indent=2))
    qb._write(sdir / "mail-rows.json", json.dumps({r["tag"]: r["mail_rows"] for r in runs}, indent=2, ensure_ascii=False))
    qb._write(sdir / "artifacts.json", json.dumps({r["tag"]: r["artifacts"] for r in runs}, indent=2, ensure_ascii=False))
    qb._write(sdir / "org-graph.json", json.dumps({r["tag"]: r["role_stats"] for r in runs}, indent=2))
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
                "q31-company-org",
                f"q31-{r['arm']}-r{r['repeat']}",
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
    ap.add_argument("--arm", choices=["baseline", "role_card", "sop"], default="baseline")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--max-turns", type=int, default=8)
    ap.add_argument("--max-tokens", type=int, default=None)
    ap.add_argument("--timeout", type=int, default=150)
    ap.add_argument("--keep-agents", action="store_true")
    args = ap.parse_args()

    ts = _now_tag()
    batch_id = f"q31-org-{args.arm}-{ts}"
    client = E.Client("http://127.0.0.1:4464")
    runs: list[dict] = []
    try:
        for rep in range(1, args.repeats + 1):
            print(f"[Q31] running arm={args.arm} r{rep} model={args.model} ...", flush=True)
            res = run_org_sim(
                client, args.model, args.arm, rep,
                args.temperature, args.max_turns, args.timeout, args.keep_agents,
                max_tokens=args.max_tokens,
            )
            print(
                f"[Q31] done arm={args.arm} r{rep}: pass={res['pass']} turns={res['turns']} "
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
        "arm": args.arm,
        "repeats": args.repeats,
        "temperature": args.temperature,
        "max_turns": args.max_turns,
        "max_tokens": args.max_tokens,
        "timeout_s": args.timeout,
        "runs": runs,
    }
    RAW.mkdir(parents=True, exist_ok=True)
    raw_path = RAW / f"{ts}-{model_slug}-Q31-org-{args.arm}.json"
    qb._write(raw_path, json.dumps(payload, indent=2, ensure_ascii=False))
    bdir = write_bundle(batch_id, payload)
    append_csv(batch_id, payload)
    print(f"[Q31] bundle: {bdir}", flush=True)
    print(f"[Q31] raw:    {raw_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
