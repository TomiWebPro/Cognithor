from __future__ import annotations

import json
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "answer_review"
_OPS = {"review", "set_draft", "set_verdicts", "set_sources", "set_goals", "clear"}
_VERDICT_KINDS = {"supported", "refuted", "uncertain"}

_DEFAULT_MAX_CLAIMS = 20
_MAX_MAX_CLAIMS = 50
_DEFAULT_MAX_ISSUES = 20
_MAX_MAX_ISSUES = 50
_DEFAULT_MAX_CHARS = 600
_MAX_MAX_CHARS = 2000
_MAX_SOURCES = 30
_MAX_GOALS = 30
_MAX_CITATIONS = 20
_FIX_CHARS = 800
_INTERFACE_LINES = 50
_ISSUE_LINES = 20

# Per-agent canonical review state. The harness rebuilds the action dict on
# every execute (both simulator and AgentRunner), so stored tab params are NOT
# fed back into execute() — they are only rendered by generate_interface().
# Keep the canonical state here, keyed by agent_id, and echo it to _update_tabs
# so a human/agent can observe it in the tab (the answer_draft/claim_verdict
# pattern). An explicit param always wins (lets a human seed/transplant state).
_REVIEWS: dict[str, dict] = {}


def _review_key(agent_id) -> str:
    return str(agent_id or "")


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _coerce_bool(value, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _cap(value, limit: int) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())[:limit]


def _norm(value) -> str:
    return " ".join(str(value or "").casefold().split())


def _truncate(value, limit: int) -> str:
    text, _tr, _n = truncate_text(value, max_chars=limit, marker="")
    return " ".join(str(text).split())


def _parse_list(raw, label: str):
    """Return (list_or_None, error). None means 'not provided'.
    A provided non-list / malformed JSON string is a clean error."""
    if raw is None:
        return None, ""
    if isinstance(raw, (list, tuple)):
        return list(raw), ""
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return None, ""
        try:
            parsed = json.loads(s)
        except Exception:
            return None, f"{label} must be a list or a JSON list string"
        if not isinstance(parsed, list):
            return None, f"{label} must be a list"
        return parsed, ""
    return None, f"{label} must be a list or a JSON list string"


def _parse_citations(value) -> list[int]:
    if value is None:
        return []
    if isinstance(value, bool):
        return []
    if isinstance(value, int):
        items = [value]
    elif isinstance(value, str):
        try:
            parsed = json.loads(value)
            items = parsed if isinstance(parsed, list) else [value]
        except Exception:
            items = [p.strip() for p in value.split(",")]
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        return []
    out: list[int] = []
    for item in items:
        if isinstance(item, bool):
            continue
        try:
            n = int(item)
        except (TypeError, ValueError):
            continue
        if n not in out:
            out.append(n)
        if len(out) >= _MAX_CITATIONS:
            break
    return out


def _normalize_draft(raw, max_claims: int, max_chars: int):
    """Return (rows, error, truncated). Reject non-dict claim entries."""
    if raw is None:
        return [], "", False
    rows: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            return [], "draft claims must be dicts with a text field", False
        text = _cap(item.get("text") or item.get("claim"), max_chars)
        if text:
            rows.append({"text": text, "citations": _parse_citations(
                item.get("citations") if item.get("citations") is not None else item.get("citation")
            )})
        if len(rows) >= max_claims:
            break
    return rows, "", len(raw) > len(rows)


def _normalize_verdicts(raw, max_chars: int) -> list[dict]:
    if raw is None:
        return []
    out: list[dict] = []
    for item in raw:
        if isinstance(item, dict):
            name = _cap(item.get("name") or item.get("text"), max_chars)
            text = _cap(item.get("text") or item.get("name"), max_chars)
            kind = str(item.get("verdict") or "").strip().lower()
            if kind not in _VERDICT_KINDS:
                kind = ""
            confidence = _coerce_float(item.get("confidence"), 0.0)
            out.append({"name": name, "text": text, "verdict": kind, "confidence": confidence})
        else:
            out.append({"name": _cap(item, max_chars), "text": "", "verdict": "", "confidence": 0.0})
        if len(out) >= _MAX_SOURCES:
            break
    return out


def _coerce_float(value, default: float) -> float:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default
    if f != f:
        return default
    return max(0.0, min(1.0, f))


def _normalize_sources(raw, max_chars: int) -> list[dict]:
    if raw is None:
        return []
    out: list[dict] = []
    for item in raw:
        if isinstance(item, dict):
            text = _cap(item.get("text") or item.get("title") or item.get("label") or item.get("url"), max_chars)
        else:
            text = _cap(item, max_chars)
        if text:
            out.append({"text": text})
        if len(out) >= _MAX_SOURCES:
            break
    return out


def _normalize_goals(raw, max_chars: int) -> list[str]:
    if raw is None:
        return []
    out: list[str] = []
    for item in raw:
        if isinstance(item, dict):
            text = _cap(item.get("text") or item.get("goal") or item.get("question"), max_chars)
        else:
            text = _cap(item, max_chars)
        if text:
            out.append(text)
        if len(out) >= _MAX_GOALS:
            break
    return out


def _match_verdict(claim_text: str, verdicts: list[dict]):
    key = _norm(claim_text)
    for v in verdicts:
        vkey = _norm(v.get("text") or v.get("name"))
        if vkey and vkey in key:
            return v
    return None


def _review(draft, verdicts, sources, goals, allow_uncertain, require_citations, max_issues, max_chars):
    issues: list[dict] = []
    generated = 0

    def add(claim_index: int, severity: str, code: str, detail: str):
        nonlocal generated
        generated += 1
        if len(issues) < max_issues:
            issues.append({
                "claim_index": claim_index,
                "severity": severity,
                "code": code,
                "detail": _truncate(detail, max_chars),
            })

    n_sources = len(sources)
    cited_claims = 0
    dangling_total = 0
    cited_source_nums: set[int] = set()

    for idx, claim in enumerate(draft, 1):
        text = claim["text"]
        citations = claim["citations"]
        if require_citations and not citations:
            add(idx, "error", "uncited", f"claim {idx} has no citations: {text}")
        dangling = [c for c in citations if c < 1 or c > n_sources]
        if dangling:
            dangling_total += len(dangling)
            add(idx, "error", "dangling_citation",
                f"claim {idx} citations {dangling} out of range 1..{n_sources}")
        valid = [c for c in citations if 1 <= c <= n_sources]
        if valid:
            cited_claims += 1
            cited_source_nums.update(valid)
        verdict = _match_verdict(text, verdicts)
        if verdict and verdict["verdict"] in ("refuted", "uncertain"):
            if verdict["verdict"] == "refuted":
                add(idx, "error", "verdict_conflict", f"claim {idx} presented as fact but refuted: {text}")
            elif allow_uncertain:
                add(idx, "warning", "verdict_conflict", f"claim {idx} presented as fact but uncertain: {text}")
            else:
                add(idx, "error", "verdict_conflict", f"claim {idx} presented as fact but uncertain: {text}")

    if sources:
        for sidx in range(1, n_sources + 1):
            if sidx not in cited_source_nums:
                add(sidx, "warning", "unused_source", f"source {sidx} is never cited")

    all_text = _norm(" ".join(c["text"] for c in draft))
    uncovered: list[str] = []
    for goal in goals:
        if goal and _norm(goal) not in all_text:
            uncovered.append(goal)
            add(0, "warning", "uncovered_goal", f"planning goal not covered: {goal}")

    ready = not any(i["severity"] == "error" for i in issues)
    return {
        "ready": ready,
        "issues": issues,
        "issue_count": len(issues),
        "generated_count": generated,
        "claim_count": len(draft),
        "cited_count": cited_claims,
        "dangling_citations": dangling_total,
        "uncovered_goals": uncovered[:max_issues],
    }


def _fix_params(draft, verdicts, sources, allow_uncertain, max_chars) -> str:
    if not verdicts:
        return ""
    kept = []
    for claim in draft:
        verdict = _match_verdict(claim["text"], verdicts)
        if verdict and verdict["verdict"] == "refuted":
            continue
        if verdict and verdict["verdict"] == "uncertain" and not allow_uncertain:
            continue
        kept.append(claim)
    sketch = json.dumps({"claims": kept, "sources": sources}, ensure_ascii=False)
    return _truncate(sketch, _FIX_CHARS)


def execute_answer_review(params: dict, config: Optional[dict] = None, state: Optional[dict] = None) -> dict:
    config = config if isinstance(config, dict) else {}
    state = state if isinstance(state, dict) else {}

    max_claims = _coerce_int(
        params.get("max_claims", config.get("max_claims", _DEFAULT_MAX_CLAIMS)),
        _DEFAULT_MAX_CLAIMS, 1, _MAX_MAX_CLAIMS,
    )
    max_issues = _coerce_int(
        params.get("max_issues", config.get("max_issues", _DEFAULT_MAX_ISSUES)),
        _DEFAULT_MAX_ISSUES, 1, _MAX_MAX_ISSUES,
    )
    max_chars = _coerce_int(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _MAX_MAX_CHARS,
    )
    allow_uncertain = _coerce_bool(
        params.get("allow_uncertain", config.get("allow_uncertain", False)), False
    )
    require_citations = _coerce_bool(
        params.get("require_citations", config.get("require_citations", True)), True
    )
    op = str(params.get("op") or "review").strip().lower()

    error = ""
    field_values: dict[str, list] = {}
    for field in ("draft", "verdicts", "sources", "goals"):
        raw = params.get(field) if field in params else state.get(field)
        parsed, perr = _parse_list(raw, field)
        if perr:
            error = error or perr
            field_values[field] = []
        else:
            field_values[field] = parsed if parsed is not None else list(state.get(field) or [])

    draft = field_values["draft"]
    verdicts = field_values["verdicts"]
    sources = field_values["sources"]
    goals = field_values["goals"]
    original = {
        "draft": [dict(d) for d in draft if isinstance(d, dict)],
        "verdicts": [dict(v) for v in verdicts if isinstance(v, dict)],
        "sources": [dict(s) for s in sources if isinstance(s, dict)],
        "goals": list(goals),
    }

    if op not in _OPS:
        error = error or f"Unknown op: {op}"

    norm_rows, derr, draft_trunc = _normalize_draft(draft, max_claims, max_chars)
    if derr and op in ("review", "set_draft"):
        error = error or derr
    n_verdicts = _normalize_verdicts(verdicts, max_chars)
    n_sources = _normalize_sources(sources, max_chars)
    n_goals = _normalize_goals(goals, max_chars)
    source_trunc = isinstance(sources, list) and len(sources) > _MAX_SOURCES
    goal_trunc = isinstance(goals, list) and len(goals) > _MAX_GOALS

    inspected = False
    reviewed: dict = {}
    if not error and op == "review":
        if not norm_rows:
            error = "no draft to review (pass draft or run op=set_draft first)"
        else:
            inspected = True
            reviewed = _review(
                norm_rows, n_verdicts, n_sources, n_goals,
                allow_uncertain, require_citations, max_issues, max_chars,
            )

    if error:
        draft, verdicts, sources, goals = (
            original["draft"], original["verdicts"], original["sources"], original["goals"]
        )

    truncated = (
        draft_trunc or source_trunc or goal_trunc
        or (inspected and reviewed.get("generated_count", 0) > max_issues)
    )
    fix = _fix_params(norm_rows, n_verdicts, n_sources, allow_uncertain, max_chars) if inspected else ""
    summary = (
        f"ready={reviewed.get('ready', False)} claims={reviewed.get('claim_count', 0)} "
        f"cited={reviewed.get('cited_count', 0)} issues={reviewed.get('issue_count', 0)} "
        f"dangling={reviewed.get('dangling_citations', 0)}"
    ) if inspected else ""

    result = {
        "success": not error,
        "op": op,
        "claim_count": reviewed.get("claim_count", len(norm_rows)),
        "cited_count": reviewed.get("cited_count", 0),
        "issue_count": reviewed.get("issue_count", 0),
        "dangling_citations": reviewed.get("dangling_citations", 0),
        "uncovered_goals": reviewed.get("uncovered_goals", []),
        "issues": reviewed.get("issues", []),
        "ready": bool(reviewed.get("ready", False)),
        "summary": summary,
        "fix_params": fix,
        "truncated": truncated,
        "allow_uncertain": allow_uncertain,
        "require_citations": require_citations,
        "past_action_summary": (
            f"answer_review: ready={bool(reviewed.get('ready', False))} "
            f"claims={reviewed.get('claim_count', 0)} issues={reviewed.get('issue_count', 0)}"
            + (f" (error: {error})" if error else "")
        ),
        "_state": {
            "draft": draft,
            "verdicts": verdicts,
            "sources": sources,
            "goals": goals,
            "has_executed": True,
            "last_op": op,
            "last_error": error,
            "last_review": {
                "ready": bool(reviewed.get("ready", False)),
                "claim_count": reviewed.get("claim_count", 0),
                "cited_count": reviewed.get("cited_count", 0),
                "issue_count": reviewed.get("issue_count", 0),
                "dangling": reviewed.get("dangling_citations", 0),
                "issues": reviewed.get("issues", []),
                "uncovered": reviewed.get("uncovered_goals", []),
                "fix": fix,
                "summary": summary,
                "truncated": truncated,
            } if inspected else {},
        },
    }
    if error:
        result["error"] = error
    return result


def generate_answer_review_interface(params: dict, tab_label: Optional[str] = None) -> str:
    max_claims = _coerce_int(params.get("max_claims"), _DEFAULT_MAX_CLAIMS, 1, _MAX_MAX_CLAIMS)
    max_chars = _coerce_int(params.get("max_chars"), _DEFAULT_MAX_CHARS, 1, _MAX_MAX_CHARS)
    draft, _derr, _dtr = _normalize_draft(params.get("draft"), max_claims, max_chars)
    sources = _normalize_sources(params.get("sources"), max_chars)
    goals = _normalize_goals(params.get("goals"), max_chars)

    has_executed = bool(params.get("has_executed"))
    last_error = params.get("last_error") or ""
    last = params.get("last_review") if isinstance(params.get("last_review"), dict) else {}

    if has_executed:
        result: Optional[dict] = {"success": not last_error, "error": last_error, "last": last}
    else:
        result = None

    def success_lines(res: dict):
        lines: list[str] = []
        rv = res.get("last") or {}
        if res.get("error"):
            lines.append(f"  Error: {res['error']}")
        for issue in rv.get("issues", [])[:_ISSUE_LINES]:
            lines.append(
                f"  claim[{issue.get('claim_index', 0)}] {issue.get('severity', '')} "
                f"{issue.get('code', '')}: {issue.get('detail', '')}"
            )
        if rv.get("uncovered"):
            lines.append("  Uncovered goals:")
            for goal in rv["uncovered"][:_ISSUE_LINES]:
                lines.append(f"    - {goal}")
        if rv.get("fix"):
            lines.append("  Fix:")
            for fline in str(rv["fix"]).splitlines()[:8]:
                lines.append(f"    {fline}")
        return lines

    if has_executed:
        request_lines = [
            f"  Ready: {last.get('ready', False)}  Claims: {last.get('claim_count', 0)}  "
            f"Cited: {last.get('cited_count', 0)}  Issues: {last.get('issue_count', 0)}",
        ]
    else:
        request_lines = [
            f"  Claims: {len(draft)}  Sources: {len(sources)}  Goals: {len(goals)}",
        ]

    rendered = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"op": "review", "draft": [...]}.',
    )
    out, _truncated, _lines, _chars = truncate_lines(rendered, max_lines=_INTERFACE_LINES)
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


class AnswerReviewHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_answer_review_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        config = _app_config_from(params, self)
        key = _review_key(agent_id)
        state = _REVIEWS.get(key, {})
        result = execute_answer_review(params, config=config, state=state)

        new_state = result.pop("_state", {})
        _REVIEWS[key] = new_state

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "draft": new_state.get("draft", []),
                    "verdicts": new_state.get("verdicts", []),
                    "sources": new_state.get("sources", []),
                    "goals": new_state.get("goals", []),
                    "has_executed": new_state.get("has_executed", False),
                    "last_op": new_state.get("last_op", ""),
                    "last_error": new_state.get("last_error", ""),
                    "last_review": new_state.get("last_review", {}),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"answer_review: {result.get('op', 'review')}"
        )
