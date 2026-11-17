"""Offline, deterministic quote-to-source grounding gate held in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. Documents are
a bounded {doc_id: {text, url}} dict carried in an explicit `docs_state` param
and echoed to this tab via _update_tabs (the tab is the single source of truth —
issue #115, no process-global ledger). A module-local dict keyed by agent_id is
kept only as a fallback for harnesses that cannot expose open tabs through the
injected context. No filesystem/network I/O and no code execution.
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_APP_ID = "grounding_check"
_OPS = {"add_doc", "list_docs", "check", "clear"}
_MODES = {"strict", "loose", "token"}

_DEFAULT_MAX_DOCS = 10
_HARD_MAX_DOCS = 30
_DEFAULT_MAX_DOC_CHARS = 4000
_HARD_MAX_DOC_CHARS = 20000
_DEFAULT_MAX_QUOTES = 20
_HARD_MAX_QUOTES = 50
_DEFAULT_MAX_QUOTE_CHARS = 400
_HARD_MAX_QUOTE_CHARS = 2000
_DEFAULT_MAX_CHARS = 200
_HARD_MAX_CHARS = 1000
_DEFAULT_WINDOW = 40
_MIN_WINDOW = 10
_MAX_WINDOW = 200
_DEFAULT_MIN_SIM = 0.6
_INTERFACE_LINES = 50
_CHECK_LINES = 24

# Fallback only; tab state (docs_state param) is authoritative.
_DOCS: dict[str, dict] = {}
_WORD_RE = re.compile(r"\w+", re.UNICODE)


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clamp_float(value, default: float, lo: float, hi: float) -> float:
    try:
        f = float(value)
    except (TypeError, ValueError):
        f = default
    if f != f:  # NaN
        return default
    return max(lo, min(hi, f))


def _clean_str(value, max_chars: int = 200) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = "".join(ch for ch in text if ch == "\n" or ch == "\t" or ord(ch) >= 32)
    out, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return out.strip()


def _cap_text(value, max_chars: int):
    """Return (capped_text, was_truncated)."""
    if value is None:
        return "", False
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    out, was, _ = truncate_text(text, max_chars=max_chars, marker="")
    return out, was or len(text) > max_chars


def _tab_docs_state(ctx, agent_id: str, tab_label: str) -> dict:
    """Read this app's own tab back through the injected context (read-only)."""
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
        if isinstance(params, dict) and isinstance(params.get("docs_state"), dict):
            return params["docs_state"]
    return {}


def _fold_chars(text: str):
    """Fold text for loose matching; return (folded, index_map).

    index_map[i] is the source char index of folded char i, so a folded match
    can be mapped back to an original-character position/snippet.
    """
    out: list[str] = []
    imap: list[int] = []
    prev_ws = False
    for i, ch in enumerate(str(text or "")):
        if unicodedata.category(ch).startswith("P") or ch.isspace():
            if not prev_ws:
                out.append(" ")
                imap.append(i)
                prev_ws = True
            continue
        for d in unicodedata.normalize("NFKC", ch).casefold():
            if d.isspace():
                if not prev_ws:
                    out.append(" ")
                    imap.append(i)
                    prev_ws = True
                continue
            out.append(d)
            imap.append(i)
            prev_ws = False
    return "".join(out), imap


def _fold(text: str) -> str:
    return _fold_chars(text)[0].strip()


def _snippet(text: str, pos: int, max_chars: int) -> str:
    if pos < 0:
        return ""
    pos = min(pos, max(0, len(text) - 1))
    start = max(0, pos - max_chars // 4)
    return text[start:start + max_chars]


def _jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _check_row(row_id, quote, grounded, method, similarity, position, snippet, reason):
    return {
        "id": row_id,
        "quote": quote,
        "grounded": bool(grounded),
        "method": method,
        "similarity": round(float(similarity), 2),
        "position": int(position) if position is not None else -1,
        "matched_snippet": snippet,
        "reason": reason,
    }


def _match(source: str, quote: str, mode: str, window: int,
           min_similarity: float, max_chars: int) -> dict:
    if mode == "strict":
        pos = source.find(quote)
        if pos < 0:
            return _check_row(None, quote, False, mode, 0.0, -1, "", "not found (exact substring)")
        return _check_row(None, quote, True, mode, 1.0, pos,
                          _snippet(source, pos, max_chars), "exact substring match")

    if mode == "loose":
        folded, imap = _fold_chars(source)
        needle = _fold(quote)
        if not needle:
            return _check_row(None, quote, False, mode, 0.0, -1, "", "empty quote after folding")
        f = folded.find(needle)
        if f < 0:
            return _check_row(None, quote, False, mode, 0.0, -1, "", "not found (folded substring)")
        pos = imap[f] if f < len(imap) else 0
        return _check_row(None, quote, True, mode, 1.0, pos,
                          _snippet(source, pos, max_chars), "folded substring match")

    # token: best sliding-window token overlap.
    folded, imap = _fold_chars(source)
    qtoks = _WORD_RE.findall(_fold(quote))
    if not qtoks:
        return _check_row(None, quote, False, mode, 0.0, -1, "", "empty quote after tokenization")
    qset = set(qtoks)
    spans = list(_WORD_RE.finditer(folded))
    best_sim, best_start, best_end = -1.0, -1, -1
    if spans:
        if len(spans) <= window:
            wset = {m.group() for m in spans}
            best_sim = _jaccard(qset, wset)
            best_start, best_end = spans[0].start(), spans[-1].end()
        else:
            # bound the scan to keep the app cheap on capped documents
            for i in range(0, len(spans) - window + 1):
                chunk = spans[i:i + window]
                sim = _jaccard(qset, {m.group() for m in chunk})
                if sim > best_sim:
                    best_sim, best_start, best_end = sim, chunk[0].start(), chunk[-1].end()
    sim = max(0.0, best_sim)
    grounded = sim >= min_similarity
    pos = imap[best_start] if 0 <= best_start < len(imap) else 0
    reason = (
        f"token overlap {sim:.2f} >= {min_similarity:.2f}"
        if grounded else f"best token overlap {sim:.2f} < {min_similarity:.2f}"
    )
    return _check_row(None, quote, grounded, mode, sim, pos,
                      _snippet(source, pos, max_chars), reason)


def _parse_list(raw, label: str):
    """Return (list_or_None, error). None means not provided."""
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


def _quote_rows(params, state, max_quotes: int, max_quote_chars: int):
    """Return (rows, truncated, error)."""
    raw = params.get("quotes") if "quotes" in params else state.get("quotes")
    rows_in, err = _parse_list(raw, "quotes")
    if err:
        return [], False, err
    if rows_in is None:
        single = params.get("quote", state.get("quote"))
        if single is None or str(single).strip() == "":
            return [], False, ""
        qid = params.get("quote_id", state.get("quote_id", "q1")) or "q1"
        rows_in = [{"id": qid, "quote": single}]
    out: list[dict] = []
    truncated = len(rows_in) > max_quotes
    for i, item in enumerate(rows_in[:max_quotes], 1):
        if isinstance(item, dict):
            qid = item.get("id") or item.get("quote_id") or item.get("qid") or f"q{i}"
            quote = item.get("quote")
            if quote is None:
                quote = item.get("text") or item.get("claim") or ""
        else:
            qid, quote = f"q{i}", item
        cap, was = _cap_text(quote, max_quote_chars)
        out.append({"id": str(qid), "quote": cap})
        truncated = truncated or was
    return out, truncated, ""


def execute_grounding_check(params: dict, config: dict, docs: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    docs = {k: dict(v) for k, v in docs.items() if isinstance(k, str) and isinstance(v, dict)}

    max_docs = _clamp_int(params.get("max_docs", config.get("max_docs", _DEFAULT_MAX_DOCS)),
                          _DEFAULT_MAX_DOCS, 1, _HARD_MAX_DOCS)
    max_doc_chars = _clamp_int(params.get("max_doc_chars", config.get("max_doc_chars", _DEFAULT_MAX_DOC_CHARS)),
                               _DEFAULT_MAX_DOC_CHARS, 1, _HARD_MAX_DOC_CHARS)
    max_quotes = _clamp_int(params.get("max_quotes", config.get("max_quotes", _DEFAULT_MAX_QUOTES)),
                            _DEFAULT_MAX_QUOTES, 1, _HARD_MAX_QUOTES)
    max_quote_chars = _clamp_int(params.get("max_quote_chars", config.get("max_quote_chars", _DEFAULT_MAX_QUOTE_CHARS)),
                                 _DEFAULT_MAX_QUOTE_CHARS, 1, _HARD_MAX_QUOTE_CHARS)
    max_chars = _clamp_int(params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
                           _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    window = _clamp_int(params.get("window", _DEFAULT_WINDOW), _DEFAULT_WINDOW,
                        _MIN_WINDOW, _MAX_WINDOW)
    min_similarity = _clamp_float(params.get("min_similarity", _DEFAULT_MIN_SIM),
                                  _DEFAULT_MIN_SIM, 0.0, 1.0)
    mode = str(params.get("mode") or "loose").strip().lower()
    op = str(params.get("op") or "check").strip().lower()
    doc_id = _clean_str(params.get("doc_id"), 120)
    truncated = False
    error = ""

    if op not in _OPS:
        error = f"Unknown op: {op}"
    if mode not in _MODES:
        error = error or f"Invalid mode: {mode}"

    checks: list[dict] = []
    shown_docs: list[dict] = []
    total = grounded_count = 0
    all_grounded = False
    lowest_similarity: Optional[float] = None
    affected_doc = doc_id

    if not error and op == "add_doc":
        if not doc_id:
            error = "add_doc requires a non-empty 'doc_id'"
        elif params.get("text") is None:
            error = "add_doc requires 'text'"
        elif doc_id in docs:
            error = f"duplicate doc_id: {doc_id}"
        else:
            body, was = _cap_text(params.get("text"), max_doc_chars)
            url, was_url = _cap_text(params.get("url"), 500)
            truncated = was or was_url
            if doc_id not in docs and len(docs) >= max_docs:
                for oldest in list(docs)[:max(1, max_docs // 4)]:
                    docs.pop(oldest, None)
                truncated = True
            docs[doc_id] = {"text": body, "url": url}
            shown_docs = [{"doc_id": doc_id, "url": url, "chars": len(body)}]

    elif not error and op == "list_docs":
        for did in list(docs)[:max_docs]:
            rec = docs[did]
            shown_docs.append({"doc_id": did, "url": rec.get("url", ""),
                               "chars": len(rec.get("text", ""))})
        truncated = len(docs) > max_docs
        affected_doc = ""

    elif not error and op == "clear":
        if doc_id:
            if doc_id not in docs:
                error = f"unknown doc_id: {doc_id}"
            else:
                docs.pop(doc_id, None)
        else:
            docs = {}
        affected_doc = doc_id

    elif not error and op == "check":
        # Resolve source text: cached doc first, else inline text.
        if doc_id:
            if doc_id not in docs:
                error = f"unknown doc_id: {doc_id}"
            source, was = _cap_text(docs.get(doc_id, {}).get("text", ""), max_doc_chars)
            truncated = truncated or was
        else:
            source, was = _cap_text(params.get("text", ""), max_doc_chars)
            truncated = truncated or was
            if not source:
                error = "check requires a 'doc_id' or inline 'text' source"
        state = {"quotes": params.get("quotes"), "quote": params.get("quote"),
                 "quote_id": params.get("quote_id")}
        rows, qtrunc, qerr = _quote_rows(params, state, max_quotes, max_quote_chars) if not error else ([], False, "")
        error = error or qerr
        truncated = truncated or qtrunc
        if not error and not rows:
            error = "no quotes to check (pass quotes or a single quote)"
        if not error:
            for row in rows:
                hit = _match(source, row["quote"], mode, window, min_similarity, max_chars)
                hit["id"] = row["id"]
                hit["quote"] = row["quote"]
                checks.append(hit)
            total = len(checks)
            grounded_count = sum(1 for c in checks if c["grounded"])
            ungrounded_count = total - grounded_count
            all_grounded = total > 0 and grounded_count == total
            sims = [c["similarity"] for c in checks
                    if c["grounded"] and c["method"] == "token"]
            lowest_similarity = round(min(sims), 2) if sims else None
            truncated = truncated or total > max_quotes

    summary = ""
    if not error:
        if op == "check":
            summary = (f"grounding_check: checks={total} grounded={grounded_count} "
                       f"all={all_grounded}")
        else:
            summary = f"grounding_check: {op} -> docs={len(docs)}"
    else:
        summary = f"grounding_check failed: {error}"

    result = {
        "success": not error,
        "op": op,
        "doc_id": affected_doc,
        "method": mode,
        "checks": checks,
        "total": total if op == "check" else 0,
        "grounded_count": grounded_count if op == "check" else 0,
        "ungrounded_count": (total - grounded_count) if op == "check" else 0,
        "all_grounded": bool(all_grounded) if op == "check" else False,
        "lowest_similarity": lowest_similarity if op == "check" else None,
        "docs": shown_docs,
        "doc_count": len(docs),
        "truncated": truncated,
        "past_action_summary": summary,
        "_state": {
            "docs": docs,
            "has_executed": True,
            "last_op": op,
            "last_error": error,
            "last_check": {
                "total": total,
                "grounded_count": grounded_count,
                "ungrounded_count": (total - grounded_count),
                "all_grounded": all_grounded,
                "lowest_similarity": lowest_similarity,
                "method": mode,
                "checks": checks,
            } if op == "check" and not error else {},
        },
    }
    if error:
        result["error"] = error
    return result


def generate_grounding_check_interface(params: dict, tab_label=None) -> str:
    docs = params.get("docs_state") if isinstance(params.get("docs_state"), dict) else {}
    has_executed = bool(params.get("has_executed"))
    last_error = params.get("last_error") or ""
    last = params.get("last_check") if isinstance(params.get("last_check"), dict) else {}
    last_op = params.get("last_op") or ""

    if has_executed:
        result: Optional[dict] = {"success": not last_error, "error": last_error, "last": last}
        request_lines = []
        if last_op and last_op != "check":
            request_lines.append(f"  Last op: {last_op}")
        request_lines.append(
            f"  Docs: {len(docs)}  Checks: {last.get('grounded_count', 0)}/{last.get('total', 0)}  "
            f"All grounded: {'yes' if last.get('all_grounded') else 'no'}"
        )
    else:
        result = None
        request_lines = [f"  Docs: {len(docs)}  Checks: 0/0  All grounded: no"]

    def success_lines(res: dict):
        lines: list[str] = []
        rv = res.get("last") or {}
        if res.get("error"):
            lines.append(f"  Error: {res['error']}")
        grounded = [c for c in rv.get("checks", []) if c.get("grounded")]
        ungrounded = [c for c in rv.get("checks", []) if not c.get("grounded")]
        for i, c in enumerate(grounded[:_CHECK_LINES], 1):
            snippet = _clean_str(c.get("matched_snippet"), 120)
            lines.append(
                f"  {i}. [ok] {c.get('id', '')} — {c.get('method', '')} "
                f"sim={float(c.get('similarity', 0)):.2f} pos={c.get('position', -1)} — {snippet}"
            )
        if ungrounded:
            lines.append(f"  Ungrounded ({len(ungrounded)}):")
            for c in ungrounded[:_CHECK_LINES]:
                lines.append(f"    - {c.get('id', '')}: {_clean_str(c.get('quote'), 120)}")
        if rv.get("lowest_similarity") is not None:
            lines.append(f"  Lowest token similarity: {float(rv['lowest_similarity']):.2f}")
        return lines

    rendered = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run {"op": "add_doc", "doc_id": "d1", "text": "..."} '
        'then {"quotes": [{"id": "q1", "quote": "..."}]}.',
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


class GroundingCheckHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_grounding_check_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = params.get("docs_state")
        if not isinstance(state, dict) or not state:
            state = _tab_docs_state(getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""))
        if not state:
            state = _DOCS.get(key, {})

        result = execute_grounding_check(params, config=config, docs=state)
        new_state = result.pop("_state", {})

        # Only adopt the returned docs when the op succeeded; errors leave the
        # authoritative ledger untouched (clean failure semantics).
        if result.get("success"):
            _DOCS[key] = new_state.get("docs", {})
        else:
            new_state["docs"] = state

        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "docs_state": new_state.get("docs", {}),
                    "has_executed": new_state.get("has_executed", False),
                    "last_op": new_state.get("last_op", ""),
                    "last_error": new_state.get("last_error", ""),
                    "last_check": new_state.get("last_check", {}),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or f"grounding_check: {result.get('op', 'check')}"
