"""Per-agent tab-state answer structure ledger held in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. Sections and
claim ids (from answer_seed/evidence_matrix) are seeded with op=init, claims are
assigned to sections, and op=render emits a capped outline with per-section
claim/citation counts, coverage gaps and ready-to-paste answer_draft params.
The state and last result are echoed to this app's own tab via _update_tabs
under the same _tab_label so they survive the per-turn context rebuild (the
answer_seed/task_board tab-authoritative pattern — issue #115; the module-local
_STATE map is a fallback only). No filesystem, network or shell I/O, no code
execution and no writes to any other tab. Stdlib json/re only; no new helper.
"""
from __future__ import annotations

import json
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "answer_outline"
_OPS = {"init", "add_section", "assign", "unassign", "drop", "render", "list", "clear"}

_DEFAULT_MAX_SECTIONS = 6
_DEFAULT_MAX_CLAIMS = 20
_DEFAULT_MAX_CHARS = 300
_HARD_MAX_SECTIONS = 12
_HARD_MAX_CLAIMS = 40
_HARD_MAX_CHARS = 500

_INPUT_SECTIONS_CAP = 60          # hard cap on JSON sections list before slicing
_INPUT_CLAIMS_CAP = 200           # hard cap on JSON claims list before slicing
_ID_CAP = 80                      # section id / claim id / source id char cap
_MAX_SOURCE_IDS = 12              # source ids kept per claim
_MAX_GAPS = 40                    # capped gap rows
_OUTLINE_LINES = 40               # outline body line cap (interface stays ~50)
_OUTLINE_CHARS = 3200
_DRAFT_CHARS = 900                # capped draft_params JSON
_GAP_LINES = 12                   # gap lines rendered in the tab outline
_INTERFACE_LINES = 50

_EMPTY_HINT = (
    'Not executed yet. Run execute with {"op": "init", "title": "...", '
    '"question": "...", "sections": [{"id":"s1","title":"A"}], '
    '"claims": [{"id":"c1","text":"...","source_ids":["S1"]}]}.'
)

# Fallback only; tab state (outline_state param / own tab) is authoritative.
_STATE: dict[str, dict] = {}


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


def _cap_ex(value, max_chars: int):
    """Return (capped single-line text, was_truncated)."""
    if value is None:
        return "", False
    text = " ".join(str(value).split())
    out, tr, _total = truncate_text(text, max_chars=max_chars, marker="")
    return out, bool(tr)


def _cap(value, max_chars: int) -> str:
    return _cap_ex(value, max_chars)[0]


def _parse_cap(value, default: int, lo: int, hi: int):
    """Return (value, ok). None/'' = default; bad/out-of-range = (default, False)."""
    if value is None or value == "":
        return default, True
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default, False
    if n < lo or n > hi:
        return default, False
    return n, True


def _as_list(raw):
    """Coerce a JSON string / list to a list; returns (list_or_None, error)."""
    if raw is None or raw == "":
        return [], ""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return None, "sections/claims must be a valid JSON array"
    if not isinstance(raw, list):
        return None, "sections/claims must be a JSON array"
    return raw, ""


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "title": "", "question": "", "sections": [], "claims": [],
        "section_rows": [], "gaps": [], "coverage_pct": 0,
        "assigned_count": 0, "outline": "", "draft_params": "",
        "truncated": False,
    }


def _state_sections(state: dict) -> list[dict]:
    rows = state.get("sections") if isinstance(state.get("sections"), list) else []
    return [dict(r) for r in rows if isinstance(r, dict)]


def _state_claims(state: dict) -> list[dict]:
    rows = state.get("claims") if isinstance(state.get("claims"), list) else []
    return [dict(r) for r in rows if isinstance(r, dict)]


def _normalize_sections(raw, max_sections: int, max_chars: int):
    """Return (rows, error, char_truncated) from a list of section objects."""
    data, err = _as_list(raw)
    if err:
        return None, err, False
    if len(data) > _INPUT_SECTIONS_CAP:
        return None, f"sections has {len(data)} rows (max {_INPUT_SECTIONS_CAP})", False
    rows: list[dict] = []
    seen: set[str] = set()
    char_tr = False
    for item in data:
        if not isinstance(item, dict):
            return None, "each section must be an object", False
        sid, s1 = _cap_ex(item.get("id"), _ID_CAP)
        title, s2 = _cap_ex(item.get("title"), max_chars)
        question, s3 = _cap_ex(item.get("question"), max_chars)
        char_tr = char_tr or s1 or s2 or s3
        if not sid:
            return None, "each section needs a non-empty id", False
        if not title:
            return None, "each section needs a non-empty title", False
        if sid in seen:
            return None, f"duplicate section id: {sid}", False
        seen.add(sid)
        rows.append({"id": sid, "title": title, "question": question, "claim_ids": []})
        if len(rows) >= max_sections:
            break
    return rows, "", bool(char_tr or len(data) > len(rows))


def _normalize_claims(raw, max_claims: int, max_chars: int):
    """Return (rows, error, char_truncated) from a list of claim objects."""
    data, err = _as_list(raw)
    if err:
        return None, err, False
    if len(data) > _INPUT_CLAIMS_CAP:
        return None, f"claims has {len(data)} rows (max {_INPUT_CLAIMS_CAP})", False
    rows: list[dict] = []
    seen: set[str] = set()
    char_tr = False
    for item in data:
        if not isinstance(item, dict):
            return None, "each claim must be an object", False
        cid, c1 = _cap_ex(item.get("id"), _ID_CAP)
        text, c2 = _cap_ex(item.get("text") or item.get("claim"), max_chars)
        char_tr = char_tr or c1 or c2
        if not cid:
            return None, "each claim needs a non-empty id", False
        if not text:
            return None, f"claim {cid} needs non-empty text", False
        if cid in seen:
            return None, f"duplicate claim id: {cid}", False
        seen.add(cid)
        sids: list[str] = []
        raw_sids = item.get("source_ids")
        if isinstance(raw_sids, list):
            for s in raw_sids[:_MAX_SOURCE_IDS]:
                sid, c3 = _cap_ex(s, _ID_CAP)
                char_tr = char_tr or c3
                if sid and sid not in sids:
                    sids.append(sid)
            if len(raw_sids) > _MAX_SOURCE_IDS:
                char_tr = True
        rows.append({"id": cid, "text": text, "source_ids": sids})
        if len(rows) >= max_claims:
            break
    return rows, "", bool(char_tr or len(data) > len(rows))


def _render(state: dict, max_sections: int, max_claims: int, max_chars: int) -> dict:
    """Compute derived render fields from a state dict (no mutation)."""
    sections = _state_sections(state)
    claims = _state_claims(state)
    claim_by_id = {c.get("id", ""): c for c in claims}
    truncated = len(sections) > max_sections or len(claims) > max_claims

    assigned: dict[str, str] = {}
    section_rows: list[dict] = []
    for s in sections[:max_sections]:
        cids: list[str] = []
        for raw in (s.get("claim_ids") if isinstance(s.get("claim_ids"), list) else []):
            cid = _cap(raw, _ID_CAP)
            if cid and cid in claim_by_id and cid not in cids:
                cids.append(cid)
        for cid in cids:
            assigned[cid] = s.get("id", "")
        citation_count = sum(
            1 for cid in cids
            for sid in (claim_by_id[cid].get("source_ids") or [])
            if sid
        )
        section_rows.append({
            "id": s.get("id", ""), "title": s.get("title", ""),
            "question": s.get("question", ""), "claim_ids": cids,
            "citation_count": citation_count,
        })

    filled = sum(1 for r in section_rows if r["claim_ids"])
    coverage = round(100 * filled / len(section_rows)) if section_rows else 0
    assigned_count = len(assigned)

    gaps: list[dict] = []
    for r in section_rows:
        if not r["claim_ids"]:
            gaps.append({"kind": "empty_section", "id": r["id"],
                         "reason": "no claims assigned"})
    for c in claims[:max_claims]:
        if c.get("id", "") not in assigned:
            gaps.append({"kind": "unassigned_claim", "id": c.get("id", ""),
                         "reason": "not placed in any section"})
    if len(gaps) > _MAX_GAPS:
        truncated = True
        gaps = gaps[:_MAX_GAPS]

    # Capped human-readable outline.
    lines = [
        f"Title: {_cap(state.get('title', ''), max_chars) or '(none)'}",
        f"Question: {_cap(state.get('question', ''), max_chars) or '(none)'}",
        "",
    ]
    for i, r in enumerate(section_rows, 1):
        lines.append(
            f"{i}. {r['title']} ({r['id']})  claims={len(r['claim_ids'])} "
            f"cites={r['citation_count']}"
        )
        if r["question"]:
            lines.append(f"   Q: {r['question']}")
        for cid in r["claim_ids"]:
            lines.append(f"   - {cid}: {_cap(claim_by_id[cid].get('text', ''), max_chars)}")
    if gaps:
        lines.append("")
        lines.append(f"Gaps: {len(gaps)}")
        for g in gaps[:_GAP_LINES]:
            lines.append(f"   {g['kind']}: {g['id']} ({g['reason']})")
    outline, otr, _ol, _oc = truncate_lines(
        "\n".join(lines), max_lines=_OUTLINE_LINES, max_chars=_OUTLINE_CHARS,
    )
    truncated = truncated or bool(otr)

    # Capped ready-to-paste answer_draft sketches (one init sketch per section,
    # plus an add_claim sketch per assigned claim).
    sketches: list[dict] = []
    for r in section_rows:
        sources: list[dict] = []
        draft_claims: list[dict] = []
        for cid in r["claim_ids"]:
            c = claim_by_id[cid]
            sids = c.get("source_ids") or []
            for sid in sids[:_MAX_SOURCE_IDS]:
                sources.append({"id": sid, "url": sid, "title": sid})
            draft_claims.append({"text": c.get("text", ""), "source_ids": sids})
        sketches.append({
            "op": "init",
            "title": r["title"] or _cap(state.get("title", ""), max_chars),
            "sources": sources[:_MAX_SOURCE_IDS],
            "claims": draft_claims[:max_claims],
        })
        for c in draft_claims:
            sketches.append({
                "op": "add_claim", "claim": c["text"],
                "source_ids": ",".join(c["source_ids"]),
            })
    draft, dtr, _n = truncate_text(
        json.dumps(sketches, ensure_ascii=False),
        max_chars=_DRAFT_CHARS, marker="",
    )
    truncated = truncated or bool(dtr)

    return {
        "section_rows": section_rows, "gaps": gaps, "coverage_pct": coverage,
        "assigned_count": assigned_count, "outline": outline,
        "draft_params": draft, "truncated": bool(truncated),
    }


def _result_base(op: str, title: str, question: str, view: dict,
                 sections: list[dict], claims: list[dict], summary: str) -> dict:
    return {
        "success": True, "op": op, "title": title, "question": question,
        "section_count": len(sections), "claim_count": len(claims),
        "assigned_count": view["assigned_count"], "sections": view["section_rows"],
        "gaps": view["gaps"], "coverage_pct": view["coverage_pct"],
        "outline": view["outline"], "draft_params": view["draft_params"],
        "truncated": bool(view["truncated"]),
        "past_action_summary": summary,
    }


def execute_answer_outline(params: dict, config: dict, state: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}

    op = str(params.get("op") or "render").strip().lower()
    max_sections, ok1 = _parse_cap(
        params.get("max_sections", config.get("max_sections", _DEFAULT_MAX_SECTIONS)),
        _DEFAULT_MAX_SECTIONS, 1, _HARD_MAX_SECTIONS,
    )
    max_claims, ok2 = _parse_cap(
        params.get("max_claims", config.get("max_claims", _DEFAULT_MAX_CLAIMS)),
        _DEFAULT_MAX_CLAIMS, 1, _HARD_MAX_CLAIMS,
    )
    max_chars, ok3 = _parse_cap(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )

    error = ""
    if op not in _OPS:
        error = f"Unknown op: {op}"
    elif not (ok1 and ok2 and ok3):
        error = "max_sections/max_claims/max_chars must be integers in range"

    title = _cap(
        params.get("title") if "title" in params else state.get("title", ""),
        _DEFAULT_MAX_CHARS if error else max_chars,
    )
    question = _cap(
        params.get("question") if "question" in params else state.get("question", ""),
        _DEFAULT_MAX_CHARS if error else max_chars,
    )
    sections = _state_sections(state)
    claims = _state_claims(state)
    truncated = False

    def finalize(next_op: str, err: str = ""):
        """Recompute derived view, stamp state, return success result."""
        work = dict(state)
        work.update({
            "title": title, "question": question,
            "sections": sections, "claims": claims,
        })
        view = _render(work, max_sections, max_claims, max_chars)
        final_truncated = bool(view["truncated"] or truncated)
        work.update({
            "has_executed": True, "last_op": next_op, "last_error": "",
            **view, "truncated": final_truncated,
        })
        summary = (
            f"answer_outline: {next_op} -> {len(sections)} sections, "
            f"{len(view['gaps'])} gaps"
        )
        result = _result_base(
            next_op, title, question, view, sections, claims, summary,
        )
        result["truncated"] = final_truncated
        result["_state"] = work
        return result

    def failed(err: str):
        work = dict(state)
        work.update({
            "has_executed": True, "last_op": op, "last_error": err,
            "title": title, "question": question,
            "sections": sections, "claims": claims, "truncated": bool(truncated),
        })
        return {
            "success": False, "op": op, "error": err, "title": title,
            "question": question, "section_count": len(sections),
            "claim_count": len(claims), "sections": [], "gaps": [],
            "coverage_pct": 0, "outline": "", "draft_params": "",
            "truncated": bool(truncated),
            "past_action_summary": f"answer_outline failed: {err}",
            "_state": work,
        }

    if error:
        return failed(error)

    if op == "clear":
        empty = _empty_state()
        view = _render(empty, max_sections, max_claims, max_chars)
        result = {
            "success": True, "op": "clear", "title": "", "question": "",
            "section_count": 0, "claim_count": 0, "assigned_count": 0,
            "sections": [], "gaps": [], "coverage_pct": 0,
            "outline": "", "draft_params": "", "truncated": False,
            "past_action_summary": "answer_outline: cleared",
            "_state": empty,
        }
        return result

    if op == "init":
        if not title:
            return failed("title is required for op=init")
        if not question:
            return failed("question is required for op=init")
        new_sections, serr, str1 = _normalize_sections(
            params.get("sections"), max_sections, max_chars,
        )
        if serr:
            return failed(serr)
        new_claims, cerr, ctr = _normalize_claims(
            params.get("claims"), max_claims, max_chars,
        )
        if cerr:
            return failed(cerr)
        sections, claims = new_sections, new_claims
        truncated = str1 or ctr
        return finalize("init")

    if op == "add_section":
        sid, s1 = _cap_ex(params.get("section_id"), _ID_CAP)
        stitle, s2 = _cap_ex(params.get("section_title"), max_chars)
        squat, s3 = _cap_ex(params.get("section_question"), max_chars)
        truncated = s1 or s2 or s3
        if not sid:
            return failed("section_id is required for op=add_section")
        if not stitle:
            return failed("section_title is required for op=add_section")
        if any(s.get("id") == sid for s in sections):
            return failed(f"duplicate section id: {sid}")
        if len(sections) >= max_sections:
            return failed(f"max_sections reached ({max_sections})")
        sections = sections + [{
            "id": sid, "title": stitle, "question": squat, "claim_ids": [],
        }]
        return finalize("add_section")

    if op in ("assign", "unassign"):
        sid = _cap(params.get("section_id"), _ID_CAP)
        cid = _cap(params.get("claim_id"), _ID_CAP)
        sec = next((s for s in sections if s.get("id") == sid), None)
        if not sec:
            return failed(f"unknown section id: {sid}")
        if not any(c.get("id") == cid for c in claims):
            return failed(f"unknown claim id: {cid}")
        # A claim belongs to at most one section; detach from all first.
        for s in sections:
            s["claim_ids"] = [x for x in (s.get("claim_ids") or []) if x != cid]
        if op == "assign":
            sec["claim_ids"] = list(sec.get("claim_ids") or []) + [cid]
        return finalize(op)

    if op == "drop":
        sid = _cap(params.get("section_id"), _ID_CAP)
        if not any(s.get("id") == sid for s in sections):
            return failed(f"unknown section id: {sid}")
        sections = [s for s in sections if s.get("id") != sid]
        return finalize("drop")

    # render / list: no mutation, just recompute the derived view.
    return finalize(op)


def generate_outline_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state_raw = params.get("outline_state")
    state: dict = {}
    if isinstance(state_raw, dict):
        state = state_raw
    elif isinstance(state_raw, str) and state_raw.strip():
        try:
            loaded = json.loads(state_raw)
            if isinstance(loaded, dict):
                state = loaded
        except (ValueError, TypeError):
            state = {}

    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""
    result = None
    if has_executed:
        result = {
            "success": not last_error, "error": last_error,
            "title": state.get("title", ""),
            "section_count": len(state.get("sections", [])),
            "assigned_count": state.get("assigned_count", 0),
            "coverage_pct": state.get("coverage_pct", 0),
            "gaps": state.get("gaps", []),
            "outline": state.get("outline", ""),
            "sections": state.get("section_rows", []),
        }

    sections = state.get("sections") if isinstance(state.get("sections"), list) else []
    gaps = state.get("gaps") if isinstance(state.get("gaps"), list) else []
    request_lines = [
        f"  Title: {_cap(state.get('title', ''), 120)}  "
        f"Sections: {len(sections)}  "
        f"Coverage: {state.get('coverage_pct', 0)}%  "
        f"Gaps: {len(gaps)}",
    ]
    if state.get("question"):
        request_lines.append(f"  Q: {_cap(state.get('question', ''), 200)}")
    if state.get("truncated"):
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(res: dict):
        lines: list[str] = []
        outline = str(res.get("outline") or "")
        if outline:
            lines.extend("  " + ln for ln in outline.splitlines())
        draft = str(state.get("draft_params") or "")
        if draft:
            lines.append("  Next: " + _cap(draft, 360))
        return lines

    rendered = build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines, _EMPTY_HINT,
    )
    out, _tr, _l, _c = truncate_lines(rendered, max_lines=_INTERFACE_LINES)
    return out


def _app_config_from(params: dict, handler: Optional[AppHandler] = None) -> dict:
    config = params.get("_app_config")
    if isinstance(config, dict):
        return config
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(params.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


def _row_get(row, key: str, default=None):
    """Read a field from a dict or a sqlite3.Row."""
    try:
        return row[key]
    except (TypeError, KeyError, IndexError):
        try:
            return row.get(key, default)
        except AttributeError:
            return default


def _tab_state(ctx, agent_id, tab_label) -> dict:
    """Read this app's own tab state back through the injected context (read-only)."""
    if not agent_id:
        return {}
    mgr = getattr(ctx, "_agent_app_mgr", None)
    rows = None
    finder = getattr(mgr, "list_open_apps", None)
    if callable(finder):
        try:
            rows = finder(agent_id)
        except Exception:
            rows = None
    if rows is None:
        query = getattr(getattr(mgr, "_svc", None), "query", None)
        if callable(query):
            try:
                rows = query(
                    "SELECT app_id, tab_label, params FROM agent_open_apps "
                    "WHERE agent_id = ? ORDER BY opened_at LIMIT ?",
                    (agent_id, 40),
                )
            except Exception:
                rows = None
    for row in (rows or []):
        try:
            app_id = str(_row_get(row, "app_id", "") or "")
            label = str(_row_get(row, "tab_label", "") or "")
            raw = _row_get(row, "params", None)
            params = json.loads(raw) if raw else {}
        except Exception:
            continue
        if app_id != _APP_ID:
            continue
        if tab_label and label and label != tab_label:
            continue
        if isinstance(params, dict) and isinstance(params.get("outline_state"), dict):
            return params["outline_state"]
    return {}


class AnswerOutlineHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_outline_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = params.get("outline_state")
        if isinstance(state, str) and state.strip():
            try:
                loaded = json.loads(state)
                state = loaded if isinstance(loaded, dict) else None
            except (ValueError, TypeError):
                state = None
        if not isinstance(state, dict) or not state:
            state = _tab_state(
                getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""),
            )
        if not state:
            state = _STATE.get(key, {})

        result = execute_answer_outline(params, config=config, state=state)
        new_state = result.pop("_state", {})
        _STATE[key] = dict(new_state)

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "outline_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"answer_outline: {result.get('op', 'render')}"
        )
