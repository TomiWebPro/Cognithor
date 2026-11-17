"""Offline, deterministic topical-relevance scorer held in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. The last
scoring pass (goal + capped candidates + ranked rows) is echoed to this app's
own tab via _update_tabs under the same _tab_label so it survives the per-turn
context rebuild (the source_rank/source_compare tab-authoritative pattern —
issue #115; the module-local _STATE map is a fallback only for harnesses that
cannot expose open tabs through the injected context). No filesystem, network
or shell I/O and no code execution.
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "relevance_score"
_OPS = {"score", "clear"}

_DEFAULT_MIN_SCORE = 0.15
_DEFAULT_MAX_RESULTS = 40
_HARD_MAX_RESULTS = 100
_DEFAULT_MAX_ROWS = 40
_HARD_MAX_ROWS = 100
_DEFAULT_MAX_CHARS = 300
_HARD_MAX_CHARS = 1000
_INPUT_CAP = 300          # hard cap on JSON array length before slicing
_TOKEN_CAP = 400          # per-field token cap
_MATCH_CAP = 8            # matched_terms emitted per row
_ROW_LINES = 27
_INTERFACE_LINES = 50

_STOPWORDS = frozenset({
    "a", "an", "the", "and", "or", "but", "if", "of", "to", "in", "on", "at",
    "for", "from", "by", "with", "as", "is", "are", "was", "were", "be", "been",
    "being", "it", "its", "this", "that", "these", "those", "we", "they", "he",
    "she", "you", "i", "our", "their", "his", "her", "not", "no", "than", "then",
    "do", "does", "did", "how", "what", "why", "can", "could", "would", "should",
    "about", "into", "over", "under", "which", "who", "whom", "when", "where",
})
_WORD_RE = re.compile(r"\b[a-z0-9]+\b")
_NUM_RE = re.compile(r"(?<![\w.])\d+(?:\.\d+)?%?")

# Fallback only; tab state (results_state param) is authoritative.
_STATE: dict[str, dict] = {}


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _parse_threshold(value, default: float):
    """Return (threshold, error). A bad threshold is a clean error, not a clamp."""
    if value is None:
        return default, ""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default, "must be a number"
    if f != f or f < 0.0 or f > 1.0:
        return default, "out of range (want 0-1)"
    return f, ""


def _cap(value, max_chars: int) -> str:
    if value is None:
        return ""
    text = " ".join(str(value).split())
    out, _tr, _tot = truncate_text(text, max_chars=max_chars, marker="")
    return out


def _fold(value) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).casefold()


def _extra_stopwords(value) -> set[str]:
    if isinstance(value, (list, tuple, set)):
        parts = list(value)
    elif isinstance(value, str):
        parts = value.split(",")
    else:
        parts = []
    return {
        _fold(p).strip() for p in parts
        if _fold(p).strip() and len(_fold(p).strip()) > 1
    }


def _tokens(text, stopwords: set[str]) -> list[str]:
    words = [w for w in _WORD_RE.findall(_fold(text)) if len(w) > 1 and w not in stopwords]
    return words[:_TOKEN_CAP]


def _phrases(text, stopwords: set[str]) -> list[str]:
    words = _tokens(text, stopwords)
    return [" ".join(words[i:i + 2]) for i in range(len(words) - 1)]


def _numbers(text) -> list[str]:
    return _NUM_RE.findall(_fold(text))


def _parse_candidates(params: dict, max_chars: int):
    """Return (candidates, error). Candidates are capped/cleaned dict rows."""
    raw = params.get("results_json")
    if raw in (None, ""):
        return None, ""
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return None, "results_json must be a valid JSON array of candidates"
    if not isinstance(data, list):
        return None, "results_json must be a JSON array of candidates"
    if len(data) > _INPUT_CAP:
        return None, f"results_json has {len(data)} candidates (max {_INPUT_CAP})"

    candidates: list[dict] = []
    for i, item in enumerate(data):
        if not isinstance(item, dict):
            return None, f"candidate #{i + 1} must be an object"
        cid = _cap(item.get("id"), 120)
        if not cid:
            return None, f"candidate #{i + 1} is missing a non-empty 'id'"
        candidates.append({
            "id": cid,
            "title": _cap(item.get("title"), max_chars),
            "snippet": _cap(item.get("snippet"), max_chars),
            "url": _cap(item.get("url"), 1000),
            "query": _cap(item.get("query"), max_chars),
        })
    return candidates, ""


def _score_candidate(cand: dict, goal_terms: set[str], goal_phrases: list[str],
                     goal_numbers: list[str], query_terms: set[str],
                     stopwords: set[str]) -> dict:
    cand_terms = set(_tokens(cand.get("title", "") + " " + cand.get("snippet", ""), stopwords))
    matched = sorted(goal_terms & cand_terms)
    base = (len(matched) / len(goal_terms)) if goal_terms else 0.0

    bonuses: list[str] = []
    title_fold = " " + _fold(cand.get("title", "")) + " "
    if any((" " + p + " ") in title_fold for p in goal_phrases):
        bonuses.append("+phrase")
    cand_text = _fold(cand.get("title", "")) + " " + _fold(cand.get("snippet", ""))
    if any(n and n in cand_text for n in goal_numbers):
        bonuses.append("+number")
    if query_terms & cand_terms:
        bonuses.append("+query")

    score = round(min(1.0, base + 0.1 * len(bonuses)), 2)
    reason = f"{len(matched)}/{len(goal_terms)} goal terms"
    if bonuses:
        reason += "; " + "; ".join(bonuses)
    return {
        "id": cand["id"],
        "score": score,
        "matched_terms": matched[:_MATCH_CAP],
        "reason": reason[:300],
        "url": cand.get("url", ""),
    }


def _fetch_sketch(url: str) -> str:
    if not url:
        return ""
    return json.dumps({"url": url, "max_bytes": 65536}, ensure_ascii=False)


def execute_relevance_score(params: dict, config: dict, state: dict):
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}

    max_results = _clamp_int(
        params.get("max_results", config.get("max_results", _DEFAULT_MAX_RESULTS)),
        _DEFAULT_MAX_RESULTS, 1, _HARD_MAX_RESULTS,
    )
    max_rows = _clamp_int(
        params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
        _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS,
    )
    max_chars = _clamp_int(
        config.get("max_chars", _DEFAULT_MAX_CHARS),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    min_score, min_err = _parse_threshold(
        params.get("min_score", config.get("min_score", _DEFAULT_MIN_SCORE)),
        _DEFAULT_MIN_SCORE,
    )

    op = str(params.get("op") or "score").strip().lower()
    error = ""
    if min_err:
        error = f"min_score {min_err}"
    elif op not in _OPS:
        error = f"Unknown op: {op}"

    if not error and op == "clear":
        empty = {
            "has_executed": False, "last_op": "clear", "last_error": "",
            "goal": "", "candidates": [], "query": "", "rows": [],
            "top_id": "", "top_score": 0.0, "scored_count": 0,
            "low_count": 0, "truncated": False, "fetch_params": "",
        }
        return {
            "success": True, "op": "clear", "goal": "", "scored_count": 0,
            "rows": [], "top_id": "", "top_score": 0.0, "low_count": 0,
            "fetch_params": "", "truncated": False,
            "past_action_summary": "relevance_score: cleared",
            "_state": empty,
        }

    truncated = False
    if not error:
        parsed, parse_err = _parse_candidates(params, max_chars)
        if parse_err:
            error = parse_err
        elif parsed is not None:
            state["candidates"] = parsed
            truncated = len(parsed) > max_results
            state["candidates"] = parsed[:max_results]
        candidates = state.get("candidates") or []

        goal = str(params.get("goal", state.get("goal", "")) or "")
        if parsed is not None:
            state["goal"] = goal
        if not goal.strip():
            error = "goal is required (non-empty) to score candidates"
        elif not candidates:
            error = "no candidates to score — supply results_json first"

        if not error:
            query = str(params.get("query", state.get("query", "")) or "")
            state["query"] = query
            stopwords = set(_STOPWORDS) | _extra_stopwords(params.get("stopwords_extra"))
            goal_terms = set(_tokens(goal, stopwords))
            if not goal_terms:
                error = "goal has no usable terms after stopword filtering"
            else:
                goal_phrases = _phrases(goal, stopwords)
                goal_numbers = _numbers(goal)
                query_terms = set(_tokens(query, stopwords))
                rows = [
                    _score_candidate(c, goal_terms, goal_phrases, goal_numbers, query_terms, stopwords)
                    for c in candidates
                ]
                rows.sort(key=lambda r: (-r["score"], r["id"]))
                if len(rows) > max_rows:
                    truncated = True
                    rows = rows[:max_rows]
                top = rows[0] if rows else None
                low_count = sum(1 for r in rows if r["score"] < min_score)

                result = {
                    "success": True, "op": "score", "goal": goal,
                    "scored_count": len(rows), "rows": rows,
                    "top_id": top["id"] if top else "",
                    "top_score": top["score"] if top else 0.0,
                    "low_count": low_count,
                    "fetch_params": _fetch_sketch(top.get("url", "")) if top else "",
                    "truncated": bool(truncated),
                    "past_action_summary": (
                        f"relevance_score: scored={len(rows)} "
                        f"top={top['id'] if top else '-'} "
                        f"score={top['score'] if top else 0.0} low={low_count}"
                    ),
                }
                result["_state"] = {
                    "has_executed": True, "last_op": "score", "last_error": "",
                    "goal": goal, "candidates": state.get("candidates", []),
                    "query": query, "rows": rows,
                    "top_id": top["id"] if top else "",
                    "top_score": top["score"] if top else 0.0,
                    "scored_count": len(rows), "low_count": low_count,
                    "truncated": bool(truncated),
                    "fetch_params": _fetch_sketch(top.get("url", "")) if top else "",
                }
                return result

    summary = f"relevance_score failed: {error}" if error else "relevance_score: score"
    return {
        "success": False, "op": op, "goal": str(params.get("goal", state.get("goal", "")) or ""),
        "scored_count": 0, "rows": [], "top_id": "", "top_score": 0.0,
        "low_count": 0, "fetch_params": "", "truncated": bool(truncated),
        "error": error, "past_action_summary": summary,
        "_state": {
            "has_executed": True, "last_op": op, "last_error": error,
            "goal": state.get("goal", ""), "candidates": state.get("candidates", []),
            "query": state.get("query", ""), "rows": [], "top_id": "",
            "top_score": 0.0, "scored_count": 0, "low_count": 0,
            "truncated": bool(truncated), "fetch_params": "",
        },
    }


def _render_rows(rows: list[dict]) -> list[str]:
    lines: list[str] = []
    for i, row in enumerate(rows[:_ROW_LINES], 1):
        matched = ", ".join(row.get("matched_terms", [])) or "-"
        lines.append(
            f"  {i}. {row.get('id', '')}  score={float(row.get('score', 0)):.2f} "
            f"[{matched}] - {row.get('reason', '')}"
        )
        if row.get("url"):
            lines.append(f"      url: {row['url']}")
    return lines


def generate_relevance_score_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = params.get("results_state") if isinstance(params.get("results_state"), dict) else {}
    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""
    rows = state.get("rows") if isinstance(state.get("rows"), list) else []
    goal = _cap(state.get("goal"), 120) or "-"
    top_id = _cap(state.get("top_id"), 120) or "-"
    top_score = float(state.get("top_score", 0) or 0)
    scored = _clamp_int(state.get("scored_count", 0), 0, 0, 10 ** 9)
    low = _clamp_int(state.get("low_count", 0), 0, 0, 10 ** 9)
    truncated = bool(state.get("truncated"))
    fetch_params = _cap(state.get("fetch_params"), 400)

    result = None
    if has_executed:
        result = {"success": not last_error, "error": last_error,
                  "rows": rows, "fetch_params": fetch_params}

    request_lines = [
        f"  Goal: {goal}  Scored: {scored}  Top: {top_id} ({top_score:.2f})  Low: {low}",
    ]
    if truncated:
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(res: dict):
        lines = _render_rows(res.get("rows", []))
        if res.get("error"):
            lines.append(f"  Error: {res['error']}")
        if res.get("fetch_params"):
            lines.append(f"  Fetch: {res['fetch_params']}")
        elif res.get("rows"):
            lines.append("  Fetch: (top result has no url)")
        return lines

    rendered = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"goal": "rust async runtime benchmarks", '
        '"results_json": "[{\\"id\\":\\"r1\\",\\"title\\":\\"Tokio vs async-std benchmark\\",'
        '\\"url\\":\\"https://example.com/bench\\",\\"snippet\\":\\"...\\"}]"}.',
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
            app_id = str(row.get("app_id") or "")
            label = str(row.get("tab_label") or "")
            raw = row.get("params")
            params = json.loads(raw) if raw else {}
        except Exception:
            continue
        if app_id != _APP_ID:
            continue
        if tab_label and label and label != tab_label:
            continue
        if isinstance(params, dict) and isinstance(params.get("results_state"), dict):
            return params["results_state"]
    return {}


class RelevanceScoreHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_relevance_score_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = params.get("results_state")
        if not isinstance(state, dict) or not state:
            state = _tab_state(getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""))
        if not state:
            state = _STATE.get(key, {})

        result = execute_relevance_score(params, config=config, state=state)
        new_state = result.pop("_state", {})

        # Only adopt returned state when the op succeeded; errors leave the
        # authoritative tab state untouched (clean failure semantics).
        if result.get("success"):
            _STATE[key] = dict(new_state)
        else:
            new_state = dict(state)
            new_state["has_executed"] = True
            new_state["last_error"] = result.get("error", "")

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "results_state": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"relevance_score: {result.get('op', 'score')}"
        )
