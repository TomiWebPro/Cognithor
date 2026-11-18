"""Deterministic offline failure-signature grouping held in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. A capped set
of test_report-shaped failures is normalized (paths / line numbers / hex / time
/ UUID stripped), tokenized into word bigram+trigram shingles and unioned by
Dice similarity; capped clusters carry a representative, member test names, a
documented root-cause category, counts and ready-to-paste bug_repro /
traceback_explain / test_selector hand-offs. The last result (registry +
clusters + hand-offs) is echoed to this app's own tab via _update_tabs under the
same _tab_label so it survives the per-turn context rebuild (the claim_cluster
/ regression_proof tab-authoritative pattern — issue #115; the module-local
_STATE map is a fallback only). Stdlib json/re/collections, no file/network/
shell I/O, no test execution, no writes to any other tab. No new shared helper.
"""
from __future__ import annotations

import json
import re
from collections import OrderedDict
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "failure_cluster"
_OPS = {"cluster", "record", "list", "clear"}
_PASSING = frozenset({"pass", "passed", "ok", "success", "green", "greenish"})

_DEFAULT_THRESHOLD = 0.55
_DEFAULT_MAX_FAILURES = 40
_DEFAULT_MAX_CLUSTERS = 12
_DEFAULT_MAX_CHARS = 200
_HARD_MAX_FAILURES = 100
_HARD_MAX_CLUSTERS = 20
_HARD_MAX_CHARS = 500
_INPUT_CAP = 200
_STATE_CAP = 6000
_HINT_CAP = 1200          # handoff params must stay paste-able (max_chars is for text)

_STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "of", "in", "on", "to", "for", "is", "are",
    "was", "were", "be", "been", "by", "with", "at", "as", "it", "its", "that",
    "this", "from", "than", "then", "has", "have", "had", "did", "does", "do",
    "not", "no", "but", "if", "so", "into", "about", "over", "under", "after",
    "before", "between", "up", "down", "out", "off", "again", "more", "most",
    "can", "could", "would", "should", "will", "shall", "may", "might", "must",
})

# Fixed, documented root-cause table (first match wins) on the lowercased error
# class + message. Never a guessed cause when no signal matches -> other.
_CATEGORY_TABLE = (
    (("module not found", "importerror", "no module named"), "import"),
    (("attributeerror", "has no attribute"), "attribute"),
    (("typeerror",), "type"),
    (("assertionerror", "expected ", " got "), "assertion"),
    (("timeout", "timed out", "deadline"), "timeout"),
    (("filenotfound", "no such file"), "io"),
    (("permission denied", "eacces"), "permission"),
    (("dependency", "version conflict"), "dependency"),
    (("syntaxerror", "indentationerror"), "syntax"),
    (("keyerror", "indexerror", "valueerror"), "data"),
)
_CATEGORIES = ("import", "attribute", "type", "assertion", "timeout", "io",
               "permission", "dependency", "syntax", "data", "other")
_CATEGORY_REASON = {
    "import": "missing or unimportable module",
    "attribute": "missing object attribute",
    "type": "wrong argument/operand type",
    "assertion": "asserted expectation not met",
    "timeout": "operation exceeded its deadline",
    "io": "file or resource not found",
    "permission": "access denied by permissions",
    "dependency": "dependency or version conflict",
    "syntax": "source syntax/indentation error",
    "data": "bad key/index/value data",
    "other": "unclassified error signature",
}
_KIND_EXCEPTION = {
    "import": "ModuleNotFoundError", "attribute": "AttributeError",
    "type": "TypeError", "assertion": "AssertionError", "timeout": "TimeoutError",
    "io": "FileNotFoundError", "permission": "PermissionError",
    "dependency": "ImportError", "syntax": "SyntaxError", "data": "ValueError",
    "other": "Exception",
}

_CLUSTER_LINES = 8
_MEMBER_LINES = 5
_INTERFACE_LINES = 50

# Fallback only; tab state (state_json param) is authoritative.
_STATE: dict[str, dict] = {}


def _agent_key(agent_id) -> str:
    return str(agent_id or "")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _cap_ex(value, max_chars: int):
    if value is None:
        return "", False
    text = " ".join(str(value).split())
    out, tr, _ = truncate_text(text, max_chars=max_chars, marker="")
    return out, tr


def _cap(value, max_chars: int) -> str:
    return _cap_ex(value, max_chars)[0]


def _parse_threshold(value) -> Optional[float]:
    if value in (None, ""):
        return _DEFAULT_THRESHOLD
    try:
        t = float(value)
    except (TypeError, ValueError):
        return None
    if t != t or t < 0.0 or t > 1.0:
        return None
    return t


def _parse_bool(value, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "runs": {}, "clusters": [], "cluster_count": 0, "failure_count": 0,
        "distinct_causes": 0, "grouped_count": 0, "singletons": 0,
        "category_counts": {}, "top_cluster": "", "repro_hint": "",
        "explain_hint": "", "selector_hint": "", "truncated": False,
    }


def _as_dict(value) -> dict:
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str) and value.strip():
        try:
            decoded = json.loads(value)
        except (ValueError, TypeError):
            return {}
        if isinstance(decoded, dict):
            return decoded
    return {}


def _categorize(text: str) -> str:
    low = " " + " ".join(str(text).lower().split()) + " "
    for needles, kind in _CATEGORY_TABLE:
        if any(n in low for n in needles):
            return kind
    return "other"


_PATH_RE = re.compile(r"[A-Za-z]:\\(?:[^\s\\]+\\)*[^\s\\]+|(?:/[\w.\-@+]+)+")
_HEX_RE = re.compile(r"0x[0-9a-fA-F]+")
_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_TIME_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?"
)
_LINE_RE = re.compile(r":\d+(?::\d+)?|\bline\s+\d+\b", re.IGNORECASE)
_NUM_RE = re.compile(r"\b\d+(?:\.\d+)?\b")
_TOKEN_RE = re.compile(r"[a-z]+")
_LINE_NUM_RE = re.compile(r"(?:line|:)\s*(\d+)", re.IGNORECASE)


def _normalize_signature(text: str):
    """Return (single-line normalized signature, frozenset of content tokens)."""
    s = str(text)
    s = _PATH_RE.sub(" pathref ", s)
    s = _HEX_RE.sub(" hexref ", s)
    s = _UUID_RE.sub(" uuidref ", s)
    s = _TIME_RE.sub(" timeref ", s)
    s = _LINE_RE.sub(" ", s)
    s = _NUM_RE.sub(" ", s)
    s = s.lower()
    tokens = [t for t in _TOKEN_RE.findall(s)
              if len(t) > 1 and t not in _STOPWORDS]
    return " ".join(tokens), frozenset(tokens)


def _normalize_failures(raw, max_failures: int, failed_only: bool, max_chars: int):
    """Return (failures, error, truncated) from a JSON list or native list."""
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return None, "failures_json must be a valid JSON array", False
    if not isinstance(data, list):
        return None, "failures_json must be a JSON array of failure objects or strings", False
    if not data:
        return None, "failures_json must contain at least one failure", False

    truncated = len(data) > max_failures or len(data) > _INPUT_CAP
    failures = []
    for row in data[:max_failures]:
        if isinstance(row, str):
            name, status, trace, path = "", "", row, ""
            message = row
        elif isinstance(row, dict):
            name = _cap(row.get("name"), 120)
            status = str(row.get("status") or "").strip().lower()
            trace = str(row.get("traceback") or "")
            path = _cap(row.get("path"), 200)
            message = (row.get("message") or row.get("reason") or "")
            if not message and trace:
                lines = [ln.strip() for ln in trace.splitlines() if ln.strip()]
                message = lines[-1] if lines else ""
        else:
            return None, "each failure must be an object or a string", False
        if failed_only and status in _PASSING:
            continue
        message, mtr = _cap_ex(message, max_chars)
        # Keep traceback line structure for the traceback_explain hand-off.
        trace, ttr = truncate_text(trace, max_chars=max_chars * 2, marker="")[:2]
        if not message:
            return None, "each failure needs a message, reason or traceback", False
        truncated = truncated or mtr or ttr
        line_match = _LINE_NUM_RE.search(trace + " " + message)
        line = max(1, min(100000, int(line_match.group(1)))) if line_match else 1
        kind = _categorize(message + " " + trace)
        signature, tokens = _normalize_signature(f"{kind}: {message}")
        failures.append({
            "name": name, "message": message, "traceback": trace,
            "path": path, "line": line, "kind": kind,
            "signature": signature, "tokens": sorted(tokens),
        })
    return failures, "", bool(truncated)


def _shingles(tokens) -> frozenset:
    toks = sorted(tokens)
    out = set()
    for i in range(len(toks) - 1):
        out.add(toks[i] + " " + toks[i + 1])
    for i in range(len(toks) - 2):
        out.add(toks[i] + " " + toks[i + 1] + " " + toks[i + 2])
    return frozenset(out)


def _dice(a, b) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return round(2.0 * len(a & b) / (len(a) + len(b)), 4)


def _cluster(failures: list[dict], threshold: float, max_clusters: int, max_chars: int):
    """Return (rows, top_data, truncated) using union-find over shingle Dice."""
    n = len(failures)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    shingles = [_shingles(f["tokens"]) for f in failures]
    for i in range(n):
        for j in range(i + 1, n):
            if _dice(shingles[i], shingles[j]) >= threshold:
                union(i, j)

    groups: dict[int, list[int]] = OrderedDict()
    for i in range(n):
        groups.setdefault(find(i), []).append(i)

    raw_rows = []
    for idxs in groups.values():
        rep = failures[min(idxs)]
        members, seen = [], set()
        for i in sorted(idxs):
            member = failures[i]["name"] or f"failure#{i + 1}"
            if member in seen:
                continue
            seen.add(member)
            members.append(member)
        raw_rows.append({
            "representative": _cap(rep["signature"], max_chars),
            "category": rep["kind"],
            "members": members,
            "count": len(idxs),
            "reason": _CATEGORY_REASON[rep["kind"]],
            "_message": rep["message"],
            "_traceback": rep["traceback"],
            "_path": rep["path"],
            "_line": rep.get("line", 1),
            "_kind": rep["kind"],
        })
    raw_rows.sort(key=lambda r: (-r["count"], r["representative"]))
    truncated = len(raw_rows) > max_clusters
    raw_rows = raw_rows[:max_clusters]

    rows = [{k: v for k, v in r.items() if not k.startswith("_")} for r in raw_rows]
    top_data = raw_rows[0] if raw_rows else {}
    return rows, top_data, bool(truncated)


def _state_string(state: dict) -> str:
    try:
        out = json.dumps(state, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        out = "{}"
    capped, _tr, _ = truncate_text(out, max_chars=_STATE_CAP, marker="")
    return capped


def _result(op: str, *, run_name: str = "", failures: list[dict] | None = None,
            rows: list[dict] | None = None, state: dict | None = None,
            top: dict | None = None, truncated: bool = False, summary: str = "") -> dict:
    failures = failures or []
    rows = rows or []
    state = state or {}
    counts: dict[str, int] = {}
    for f in failures:
        kind = f.get("kind", "other")
        counts[kind] = counts.get(kind, 0) + 1
    grouped = sum(r.get("count", 0) for r in rows if r.get("count", 0) > 1)
    singletons = sum(1 for r in rows if r.get("count", 0) == 1)
    top = top or {}
    label = f"{top.get('category', '?')}: {top.get('representative', '')}" if top else ""
    result = {
        "success": True, "op": op, "run_name": run_name,
        "failure_count": len(failures), "distinct_causes": len(rows),
        "grouped_count": grouped, "singletons": singletons,
        "clusters": rows, "category_counts": counts,
        "top_cluster": label, "repro_hint": "", "explain_hint": "",
        "selector_hint": "", "runs": [],
        "truncated": bool(truncated), "state_json": _state_string(state),
        "past_action_summary": summary,
    }
    if op == "cluster" and top:
        hint_chars = _HINT_CAP
        exc = _KIND_EXCEPTION.get(top.get("_kind", "other"), "Exception")
        msg = top.get("_message", "")
        path = top.get("_path") or "<unknown>.py"
        line = int(top.get("_line", 1) or 1)
        raw_tb = top.get("_traceback") or ""
        # traceback_explain parses standard `File "..." , line N, in fn` frames;
        # synthesize one when the supplied traceback has none.
        tb = raw_tb if 'File "' in raw_tb else (
            'Traceback (most recent call last):\n'
            f'  File "{path}", line {line}, in <module>\n'
            f'{exc}: {msg}'
        )
        # bug_repro needs runnable Python source (not a traceback) for its AST
        # focus; synthesize a minimal repro from the representative signature.
        source = f"def reproduce():\n    raise {exc}({json.dumps(msg, ensure_ascii=False)})\n"
        repro_json = json.dumps({
            "op": "build", "exception_type": exc, "message": msg,
            "line": 2, "source": source,
        }, ensure_ascii=False)
        result["repro_hint"] = truncate_text(
            repro_json, max_chars=hint_chars, marker=""
        )[0]
        result["explain_hint"] = truncate_text(
            json.dumps({"text": tb}, ensure_ascii=False), max_chars=hint_chars, marker=""
        )[0]
        result["selector_hint"] = _cap(json.dumps({
            "op": "map", "paths": top.get("members", []),
        }, ensure_ascii=False), hint_chars)
    return result


def _state_from_result(op: str, failures: list[dict], rows: list[dict],
                       top: dict, state: dict, truncated: bool) -> dict:
    counts: dict[str, int] = {}
    for f in failures:
        kind = f.get("kind", "other")
        counts[kind] = counts.get(kind, 0) + 1
    top = top or {}
    return {
        "has_executed": True, "last_op": op, "last_error": "",
        "runs": state.get("runs", {}), "clusters": rows,
        "cluster_count": len(rows), "failure_count": len(failures),
        "distinct_causes": len(rows),
        "grouped_count": sum(r.get("count", 0) for r in rows if r.get("count", 0) > 1),
        "singletons": sum(1 for r in rows if r.get("count", 0) == 1),
        "category_counts": counts,
        "top_cluster": f"{top.get('category', '?')}: {top.get('representative', '')}" if top else "",
        "truncated": bool(truncated),
    }


def execute_failure_cluster(params: dict, config: dict, state: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}

    threshold = _parse_threshold(
        params.get("threshold", config.get("threshold", _DEFAULT_THRESHOLD))
    )
    max_failures = _clamp_int(
        params.get("max_failures", config.get("max_failures", _DEFAULT_MAX_FAILURES)),
        _DEFAULT_MAX_FAILURES, 1, _HARD_MAX_FAILURES,
    )
    max_clusters = _clamp_int(
        params.get("max_clusters", config.get("max_clusters", _DEFAULT_MAX_CLUSTERS)),
        _DEFAULT_MAX_CLUSTERS, 1, _HARD_MAX_CLUSTERS,
    )
    max_chars = _clamp_int(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    failed_only = _parse_bool(params.get("failed_only"), True)

    op = str(params.get("op") or "cluster").strip().lower()
    name = _cap(params.get("name") or "current", 80) or "current"
    error = ""
    if op not in _OPS:
        error = f"Unknown op: {op}"
    if not error and threshold is None:
        error = "threshold must be a number between 0 and 1"

    runs = state.get("runs")
    runs = {str(k): v for k, v in runs.items() if isinstance(v, list)} if isinstance(runs, dict) else {}

    if not error and op == "clear":
        empty = _empty_state()
        result = _result("clear", state=empty, summary="failure_cluster: cleared")
        result["_state"] = empty
        return result

    if not error and op == "list":
        rows = [{"name": k, "failures": len(v)} for k, v in sorted(runs.items())]
        rows = rows[:max_clusters]
        result = _result("list", rows=[], state=state,
                         summary=f"failure_cluster: listed {len(rows)} runs")
        result["runs"] = rows
        next_state = dict(state)
        next_state.update({"has_executed": True, "last_op": "list", "last_error": ""})
        result["_state"] = next_state
        return result

    raw = params.get("failures_json")
    failures: list[dict] = []
    truncated = False
    inline = False
    if not error and op == "record":
        if raw in (None, ""):
            error = "failures_json is required for op=record"
        else:
            parsed, perr, ptr = _normalize_failures(raw, max_failures, failed_only, max_chars)
            if perr:
                error = perr
            else:
                failures, truncated, inline = parsed, ptr, True
                runs[name] = parsed[:max_failures]

    if not error and op == "cluster":
        if raw not in (None, ""):
            parsed, perr, ptr = _normalize_failures(raw, max_failures, failed_only, max_chars)
            if perr:
                error = perr
            else:
                failures, truncated, inline = parsed, ptr, True
        elif name in runs:
            stored = runs[name]
            parsed, perr, ptr = _normalize_failures(stored, max_failures, failed_only, max_chars)
            if perr:
                error = perr
            else:
                failures, truncated = parsed, ptr
        else:
            error = "no failures registered (use op=record or pass failures_json)"

    if not error and op == "record":
        next_state = _state_from_result("record", failures, [], {}, state, truncated)
        next_state["runs"] = runs
        result = _result("record", run_name=name, failures=failures, state=next_state,
                         truncated=truncated,
                         summary=f"failure_cluster: recorded {len(failures)} failures as {name}")
        result["_state"] = next_state
        result["_inline"] = True
        return result

    if not error and op == "cluster":
        rows, top, cl_tr = _cluster(failures, threshold, max_clusters, max_chars)
        truncated = truncated or cl_tr
        next_state = _state_from_result("cluster", failures, rows, top, state, truncated)
        next_state["runs"] = runs
        result = _result(
            "cluster", run_name="" if inline else name, failures=failures, rows=rows,
            state=next_state, top=top, truncated=truncated,
            summary=(
                f"failure_cluster: failures={len(failures)} causes={len(rows)} "
                f"grouped={sum(r['count'] for r in rows if r['count'] > 1)} "
                f"top={top.get('category', 'other')}"
            ),
        )
        result["_state"] = next_state
        result["_inline"] = inline
        return result

    failed_state = dict(state)
    failed_state.update({
        "has_executed": True, "last_op": op, "last_error": error,
        "runs": runs, "truncated": bool(truncated),
    })
    return {
        "success": False, "op": op, "run_name": name, "failure_count": 0,
        "distinct_causes": 0, "grouped_count": 0, "singletons": 0,
        "clusters": [], "category_counts": {}, "top_cluster": "",
        "repro_hint": "", "explain_hint": "", "selector_hint": "", "runs": [],
        "truncated": bool(truncated), "error": error,
        "state_json": _state_string(failed_state),
        "past_action_summary": f"failure_cluster failed: {error}",
        "_state": failed_state,
    }


def _render_clusters(state: dict) -> list[str]:
    lines = []
    clusters = state.get("clusters") if isinstance(state.get("clusters"), list) else []
    for c in clusters[:_CLUSTER_LINES]:
        if not isinstance(c, dict):
            continue
        members = c.get("members") if isinstance(c.get("members"), list) else []
        lines.append(
            f"  {c.get('count', 0)}x [{c.get('category', '?')}] "
            f"{_cap(c.get('representative', ''), 80)}"
        )
        lines.append(
            "    members: " + ", ".join(str(m) for m in members[:_MEMBER_LINES])
            + (" ..." if len(members) > _MEMBER_LINES else "")
        )
    return lines


def generate_failure_cluster_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = _as_dict(params.get("state_json"))
    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""

    result = None
    if has_executed:
        result = {
            "success": not last_error, "error": last_error,
            "failure_count": state.get("failure_count", 0),
            "distinct_causes": state.get("distinct_causes", 0),
            "grouped_count": state.get("grouped_count", 0),
            "singletons": state.get("singletons", 0),
            "top_cluster": state.get("top_cluster", ""),
            "clusters": state.get("clusters", []),
            "runs": state.get("runs", {}),
        }

    request_lines = [
        f"  Failures: {state.get('failure_count', 0)}  "
        f"Causes: {state.get('distinct_causes', 0)}  "
        f"Grouped: {state.get('grouped_count', 0)}  "
        f"Singletons: {state.get('singletons', 0)}  "
        f"Top: {_cap(state.get('top_cluster', ''), 60)}",
    ]
    if state.get("truncated"):
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(res: dict):
        lines = []
        if res.get("clusters"):
            lines.extend(_render_clusters(res))
        elif res.get("runs"):
            lines.append("  Runs: " + ", ".join(
                f"{k}({len(v)})" for k, v in sorted(res["runs"].items())[:_CLUSTER_LINES]
            ))
        else:
            lines.append("  No failures yet. Run op=cluster with failures_json.")
        return lines

    rendered = build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines,
        'Not executed yet. Run execute with {"failures_json":'
        '[{"name":"test_a","message":"ModuleNotFoundError: No module named foo"}]}.',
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
        if isinstance(params, dict) and params.get("state_json") not in (None, ""):
            found = _as_dict(params.get("state_json"))
            if found:
                return found
    return {}


class FailureClusterHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_failure_cluster_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        key = _agent_key(agent_id)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = _app_config_from(params, self)

        state = _as_dict(params.get("state_json"))
        if not state:
            state = _tab_state(getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""))
        if not state:
            state = _STATE.get(key, {})

        result = execute_failure_cluster(params, config=config, state=state)
        new_state = result.pop("_state", {})
        inline = bool(result.pop("_inline", False))

        if result.get("success") and result.get("op") != "list":
            _STATE[key] = dict(new_state)
        elif not result.get("success"):
            new_state = dict(state)
            new_state["has_executed"] = True
            new_state["last_error"] = result.get("error", "")

        result["state_json"] = _state_string(new_state)
        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "state_json": new_state,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"failure_cluster: {result.get('op', 'cluster')}"
        )
