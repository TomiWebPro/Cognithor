"""Offline, deterministic two-source comparison gate held in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. Documents are a
bounded {doc_id: {text, sentences}} dict carried in an explicit `docs_state`
param and echoed to this tab via _update_tabs (the tab is the single source of
truth — issue #115; the module-local _DOCS map is a fallback only for harnesses
that cannot expose open tabs through the injected context). No filesystem or
network I/O and no code execution.
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "source_compare"
_OPS = {"cache", "compare", "list", "clear"}

_DEFAULT_MAX_DOCS = 12
_HARD_MAX_DOCS = 30
_DEFAULT_MAX_DOC_CHARS = 6000
_HARD_MAX_DOC_CHARS = 20000
_DEFAULT_MAX_SENTENCES = 60
_HARD_MAX_SENTENCES = 200
_DEFAULT_MAX_ROWS = 30
_HARD_MAX_ROWS = 80
_DEFAULT_MAX_CHARS = 300
_HARD_MAX_CHARS = 1000
_DEFAULT_MIN_OVERLAP = 0.30
_DEFAULT_AGREE_THRESHOLD = 0.80
_INTERFACE_LINES = 50
_ROW_LINES = 27

_STOPWORDS = frozenset({
    "a", "an", "the", "and", "or", "but", "if", "of", "to", "in", "on", "at",
    "for", "from", "by", "with", "as", "is", "are", "was", "were", "be", "been",
    "being", "it", "its", "this", "that", "these", "those", "we", "they", "he",
    "she", "you", "i", "our", "their", "his", "her", "not", "no", "than", "then",
})
_NEGATIONS = (
    "not", "no", "never", "cannot", "can't", "isn't", "wasn't", "aren't",
    "weren't", "doesn't", "didn't", "won't", "without", "none", "nothing",
    "neither", "nor",
)
_DIRECTION_CUES = {
    "rise": "up", "rose": "up", "rises": "up", "rising": "up", "increase": "up",
    "increases": "up", "increased": "up", "grew": "up", "grow": "up", "gain": "up",
    "gains": "up", "higher": "up", "more": "up", "up": "up",
    "fall": "down", "fell": "down", "falls": "down", "falling": "down",
    "decrease": "down", "decreases": "down", "decreased": "down", "drop": "down",
    "dropped": "down", "loss": "down", "lower": "down", "less": "down", "down": "down",
}
_WORD_RE = re.compile(r"\w+", re.UNICODE)
_NUM_RE = re.compile(r"\d+(?:\.\d+)?%?")

# Fallback only; tab state (docs_state param) is authoritative.
_DOCS: dict[str, dict] = {}


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


#201: local stand-in for gate-owned apps/_lib/params.py::coerce_float (NaN/±inf guard + clamp).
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


def _clean_str(value, max_chars: int = 200) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = "".join(ch for ch in text if ch == "\n" or ch == "\t" or ord(ch) >= 32)
    out, _, _ = truncate_text(" ".join(text.split()), max_chars=max_chars, marker="")
    return out.strip()


def _cap_text(value, max_chars: int):
    """Return (capped_text, was_truncated)."""
    if value is None:
        return "", False
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    out, was, _ = truncate_text(" ".join(text.split()), max_chars=max_chars, marker="")
    return out, was or len(text) > max_chars


# #233: local stand-in for gate-owned apps/_lib/text.py::word_tokens
def _tokens(sentence: str) -> frozenset:
    folded = unicodedata.normalize("NFKC", sentence).casefold()
    return frozenset(
        w for w in _WORD_RE.findall(folded)
        if w not in _STOPWORDS and len(w) > 1
    )


def _sentences(text: str, max_sentences: int):
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text) if p.strip()]
    return parts[:max_sentences], len(parts) > max_sentences


def _jaccard(a: frozenset, b: frozenset) -> float:
    if not a and not b:
        return 1.0
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _has_word(folded: str, cue: str) -> bool:
    return re.search(r"\b" + re.escape(cue) + r"\b", folded) is not None


def _direction_cues(folded: str) -> dict:
    found: dict[str, list[str]] = {}
    for cue, group in _DIRECTION_CUES.items():
        if _has_word(folded, cue):
            found.setdefault(group, []).append(cue)
    return found


def _conflict(a_text: str, b_text: str) -> str:
    """Name the first deterministic conflict signal between two statements."""
    a_fold, b_fold = a_text.casefold(), b_text.casefold()
    a_neg = [c for c in _NEGATIONS if _has_word(a_fold, c)]
    b_neg = [c for c in _NEGATIONS if _has_word(b_fold, c)]
    if sorted(a_neg) != sorted(b_neg):
        return f"negation cue differs: A={a_neg or '-'} B={b_neg or '-'}"

    a_num, b_num = sorted(_NUM_RE.findall(a_text)), sorted(_NUM_RE.findall(b_text))
    if a_num and b_num and a_num != b_num:
        return f"numeric mismatch: A={','.join(a_num)} B={','.join(b_num)}"

    a_dir, b_dir = _direction_cues(a_fold), _direction_cues(b_fold)
    for ga, gb in (("up", "down"), ("down", "up")):
        if ga in a_dir and gb in b_dir:
            return f"direction conflict: '{a_dir[ga][0]}' vs '{b_dir[gb][0]}'"
    return ""


def _doc_record(text, max_doc_chars: int, max_sentences: int):
    body, was = _cap_text(text, max_doc_chars)
    sentences, over = _sentences(body, max_sentences)
    rec = {
        "text": body,
        "sentences": [
            {"text": s, "tokens": sorted(_tokens(s))} for s in sentences
        ],
    }
    return rec, was or over


def _tab_docs_state(ctx, agent_id: str, tab_label: str) -> dict:
    """Read this app's own tab back through the injected context (read-only)."""
    if not agent_id:
        return {}
    # Issue #143: read own tab state through the controlled context accessor
    # instead of hardcoded SQL against the frozen `agent_open_apps` table.
    try:
        rows = ctx.list_open_tabs(agent_id, max_tabs=40) or []
    except Exception:
        rows = []
    for row in rows:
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


def _resolve_side(doc_id, inline_text, docs: dict, label: str, max_doc_chars: int, max_sentences: int):
    """Return (sentences, doc_label, truncated, error)."""
    doc_id = _clean_str(doc_id, 120)
    if doc_id and inline_text not in (None, ""):
        return [], "", False, f"supply only one of doc_{label} or text_{label}"
    if doc_id:
        if doc_id not in docs:
            return [], doc_id, False, f"unknown doc_id: {doc_id}"
        rec = docs[doc_id]
        return rec.get("sentences", []), doc_id, False, ""
    if inline_text in (None, "") or not str(inline_text).strip():
        return [], "", False, f"compare needs doc_{label} or text_{label}"
    rec, was = _doc_record(inline_text, max_doc_chars, max_sentences)
    return rec["sentences"], "(inline)", was, ""


def _row(row_id, kind, a_snip, b_snip, sim, reason):
    return {
        "id": row_id,
        "kind": kind,
        "a_snippet": a_snip,
        "b_snippet": b_snip,
        "similarity": round(float(sim), 2),
        "reason": reason,
    }


def _hint(row: dict) -> str:
    """Ready-to-paste evidence_synth matrix params for a contradiction."""
    if not row:
        return ""
    sketch = {
        "app_id": "evidence_synth",
        "mode": "matrix",
        "question": _clean_str(row.get("a_snippet"), 120),
        "claims_json": json.dumps([{
            "text": _clean_str(row.get("a_snippet"), 120),
            "evidence": [{
                "claim": _clean_str(row.get("b_snippet"), 120),
                "source": "source_compare",
                "stance": "contradicts",
            }],
        }], ensure_ascii=False),
    }
    return json.dumps(sketch, ensure_ascii=False)


def _compare(a_sents: list, b_sents: list, max_rows: int, min_overlap: float,
             agree_threshold: float, max_chars: int):
    def tokens(s):
        return frozenset(s.get("tokens", []))

    a_tok = [tokens(s) for s in a_sents]
    b_tok = [tokens(s) for s in b_sents]

    best_a = []
    for i, ta in enumerate(a_tok):
        bj, best = -1, -1.0
        for j, tb in enumerate(b_tok):
            sim = _jaccard(ta, tb)
            if sim > best:
                best, bj = sim, j
        best_a.append((bj, max(0.0, best)))

    best_b = []
    for j, tb in enumerate(b_tok):
        ai, best = -1, -1.0
        for i, ta in enumerate(a_tok):
            sim = _jaccard(ta, tb)
            if sim > best:
                best, ai = sim, i
        best_b.append((ai, max(0.0, best)))

    rows: list[dict] = []
    used_b: set[int] = set()
    truncated = len(a_sents) * len(b_sents) > _HARD_MAX_SENTENCES * _HARD_MAX_SENTENCES

    for i, sa in enumerate(a_sents):
        j, sim = best_a[i]
        a_snip, _ = _cap_text(sa.get("text", ""), max_chars)
        if sim < min_overlap or j < 0:
            rows.append(_row(f"r{len(rows) + 1}", "unique_a", a_snip, "", sim,
                             f"best overlap {sim:.2f} < {min_overlap:.2f}"))
            continue
        used_b.add(j)
        sb = b_sents[j]
        b_snip, _ = _cap_text(sb.get("text", ""), max_chars)
        signal = _conflict(sa.get("text", ""), sb.get("text", ""))
        if signal:
            kind, reason = "contradict", signal
        elif sim >= agree_threshold:
            kind, reason = "agree", f"token overlap {sim:.2f} >= {agree_threshold:.2f}"
        else:
            kind, reason = "agree", f"similar statements (overlap {sim:.2f})"
        rows.append(_row(f"r{len(rows) + 1}", kind, a_snip, b_snip, sim, reason))

    for j, sb in enumerate(b_sents):
        if j in used_b:
            continue
        i, sim = best_b[j]
        b_snip, _ = _cap_text(sb.get("text", ""), max_chars)
        if sim < min_overlap or i < 0:
            rows.append(_row(f"r{len(rows) + 1}", "unique_b", "", b_snip, sim,
                             f"best overlap {sim:.2f} < {min_overlap:.2f}"))
        else:
            sa = a_sents[i]
            a_snip, _ = _cap_text(sa.get("text", ""), max_chars)
            signal = _conflict(sa.get("text", ""), sb.get("text", ""))
            kind = "contradict" if signal else "agree"
            reason = signal or f"token overlap {sim:.2f}"
            rows.append(_row(f"r{len(rows) + 1}", kind, a_snip, b_snip, sim, reason))

    if len(rows) > max_rows:
        truncated = True
        rows = rows[:max_rows]
    return rows, truncated


def execute_source_compare(params: dict, config: dict, docs: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    docs = {k: dict(v) for k, v in docs.items() if isinstance(k, str) and isinstance(v, dict)}

    max_docs = _clamp_int(params.get("max_docs", config.get("max_docs", _DEFAULT_MAX_DOCS)),
                          _DEFAULT_MAX_DOCS, 1, _HARD_MAX_DOCS)
    max_doc_chars = _clamp_int(params.get("max_doc_chars", config.get("max_doc_chars", _DEFAULT_MAX_DOC_CHARS)),
                               _DEFAULT_MAX_DOC_CHARS, 1, _HARD_MAX_DOC_CHARS)
    max_sentences = _clamp_int(params.get("max_sentences", config.get("max_sentences", _DEFAULT_MAX_SENTENCES)),
                               _DEFAULT_MAX_SENTENCES, 1, _HARD_MAX_SENTENCES)
    max_rows = _clamp_int(params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
                          _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
    max_chars = _clamp_int(params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
                           _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    min_overlap, min_err = _parse_threshold(
        params.get("min_overlap", _DEFAULT_MIN_OVERLAP), _DEFAULT_MIN_OVERLAP)
    agree_threshold, agree_err = _parse_threshold(
        params.get("agree_threshold", _DEFAULT_AGREE_THRESHOLD), _DEFAULT_AGREE_THRESHOLD)
    op = str(params.get("op") or "compare").strip().lower()
    doc_id = _clean_str(params.get("doc_id"), 120)
    error = ""
    if min_err:
        error = f"min_overlap {min_err}"
    elif agree_err:
        error = f"agree_threshold {agree_err}"
    truncated = False
    shown_docs: list[dict] = []
    rows: list[dict] = []
    compare_hint = ""
    label_a = label_b = ""

    if op not in _OPS:
        error = f"Unknown op: {op}"

    if not error and op == "cache":
        if not doc_id:
            error = "cache requires a non-empty 'doc_id'"
        elif params.get("text") is None:
            error = "cache requires 'text'"
        else:
            rec, was = _doc_record(params.get("text"), max_doc_chars, max_sentences)
            truncated = was
            if doc_id not in docs and len(docs) >= max_docs:
                for oldest in list(docs)[:max(1, max_docs // 4)]:
                    docs.pop(oldest, None)
                truncated = True
            docs[doc_id] = rec
            shown_docs = [{"doc_id": doc_id, "chars": len(rec["text"]),
                           "sentences": len(rec["sentences"])}]

    elif not error and op == "list":
        for did in list(docs)[:max_docs]:
            rec = docs[did]
            shown_docs.append({"doc_id": did, "chars": len(rec.get("text", "")),
                               "sentences": len(rec.get("sentences", []))})
        truncated = len(docs) > max_docs

    elif not error and op == "clear":
        if doc_id:
            if doc_id not in docs:
                error = f"unknown doc_id: {doc_id}"
            else:
                docs.pop(doc_id, None)
        else:
            docs = {}

    elif not error and op == "compare":
        a_sents, label_a, t_a, err_a = _resolve_side(
            params.get("doc_a"), params.get("text_a"), docs, "a", max_doc_chars, max_sentences)
        b_sents, label_b, t_b, err_b = _resolve_side(
            params.get("doc_b"), params.get("text_b"), docs, "b", max_doc_chars, max_sentences)
        error = err_a or err_b
        truncated = t_a or t_b
        if not error:
            rows, rtrunc = _compare(a_sents, b_sents, max_rows, min_overlap, agree_threshold, max_chars)
            truncated = truncated or rtrunc
            for r in rows:
                if r["reason"] and len(r["reason"]) > max_chars:
                    r["reason"], truncated = r["reason"][:max_chars], True
            top = next((r for r in rows if r["kind"] == "contradict"), None)
            compare_hint = _hint(top)

    agree_count = sum(1 for r in rows if r["kind"] == "agree")
    contradict_count = sum(1 for r in rows if r["kind"] == "contradict")
    unique_a_count = sum(1 for r in rows if r["kind"] == "unique_a")
    unique_b_count = sum(1 for r in rows if r["kind"] == "unique_b")

    if error:
        summary = f"source_compare failed: {error}"
    elif op == "compare":
        summary = (f"source_compare: {label_a} vs {label_b} contra={contradict_count} "
                   f"agree={agree_count} unique={unique_a_count}/{unique_b_count}")
    else:
        summary = f"source_compare: {op} -> docs={len(docs)}"

    result = {
        "success": not error,
        "op": op,
        "agree_count": agree_count,
        "contradict_count": contradict_count,
        "unique_a_count": unique_a_count,
        "unique_b_count": unique_b_count,
        "has_conflict": bool(contradict_count),
        "rows": rows,
        "compare_hint": compare_hint,
        "docs": shown_docs,
        "truncated": bool(truncated),
        "past_action_summary": summary,
        "_state": {
            "docs": docs,
            "has_executed": True,
            "last_op": op,
            "last_error": error,
            "last_compare": {
                "label_a": label_a,
                "label_b": label_b,
                "agree_count": agree_count,
                "contradict_count": contradict_count,
                "unique_a_count": unique_a_count,
                "unique_b_count": unique_b_count,
                "has_conflict": bool(contradict_count),
                "rows": rows,
                "compare_hint": compare_hint,
            } if op == "compare" and not error else {},
        },
    }
    if error:
        result["error"] = error
    return result


def generate_source_compare_interface(params: dict, tab_label=None) -> str:
    docs = params.get("docs_state") if isinstance(params.get("docs_state"), dict) else {}
    has_executed = bool(params.get("has_executed"))
    last_error = params.get("last_error") or ""
    last = params.get("last_compare") if isinstance(params.get("last_compare"), dict) else {}
    last_op = params.get("last_op") or ""

    if has_executed:
        result: Optional[dict] = {"success": not last_error, "error": last_error, "last": last}
        request_lines = []
        if last_op and last_op != "compare":
            request_lines.append(f"  Last op: {last_op}")
        request_lines.append(
            f"  A: {last.get('label_a') or '-'}  B: {last.get('label_b') or '-'}  "
            f"Docs: {len(docs)}  agree={last.get('agree_count', 0)} "
            f"contra={last.get('contradict_count', 0)} "
            f"unique={last.get('unique_a_count', 0)}/{last.get('unique_b_count', 0)}"
        )
    else:
        result = None
        request_lines = [f"  A: -  B: -  Docs: {len(docs)}  agree=0 contra=0 unique=0/0"]

    def success_lines(res: dict):
        lines: list[str] = []
        rv = res.get("last") or {}
        if res.get("error"):
            lines.append(f"  Error: {res['error']}")
        rows = rv.get("rows", []) or []
        contra = [r for r in rows if str(r.get("kind", "")).lower() != "agree"]
        top = (contra + [r for r in rows if r not in contra])[:3]
        for i, row in enumerate(top, 1):
            a = _clean_str(row.get("a_snippet"), 90) or "-"
            b = _clean_str(row.get("b_snippet"), 90) or "-"
            lines.append(
                f"  {i}. [{row.get('kind', '')}] sim={float(row.get('similarity', 0)):.2f} "
                f"- {row.get('reason', '')}"
            )
            lines.append(f"      A: {a}")
            lines.append(f"      B: {b}")
        if len(rows) > len(top):
            lines.append(f"  {len(rows) - len(top)} more rows in execute result")
        if rv.get("compare_hint"):
            lines.append("  Next: feed the contradict row into evidence_synth (matrix mode)")
        return lines

    rendered = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run {"op": "cache", "doc_id": "nasa", "text": "..."} '
        'twice, then {"doc_a": "nasa", "doc_b": "blog"}.',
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


class SourceCompareHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label=None) -> str:
        return generate_source_compare_interface(params, tab_label=tab_label)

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

        result = execute_source_compare(params, config=config, docs=state)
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
                    "last_compare": new_state.get("last_compare", {}),
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"source_compare: {result.get('op', 'compare')}"
        )
