"""Deterministic offline change-review packet assembly held in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. Capped diff,
impact, test and gate evidence plus a free-text ``why`` are joined into a fixed
risk heuristic, a deterministic verdict (unknown / blocked / needs_tests /
needs_gates / ready_to_review), untested-symbol and residual-risk lists, a
compact five-section brief and ready-to-paste commit_message / launch_decision /
test_selector hand-offs. The last result (registry + brief +
hand-offs) is echoed to this app's own tab via _update_tabs under the same
_tab_label so it survives the per-turn context rebuild (the change_scorecard /
replan tab-authoritative pattern — issue #115; the module-local _STATE map is a
fallback only). Stdlib json/re/collections, no file/network/shell I/O, no
execution (paths are data, never read), no writes to any other tab. No new
shared helper.
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "change_brief"
_OPS = {"assemble", "list", "clear"}
_DEFAULT_REQUIRED = "lint,tests,secret"
_DEFAULT_MAX_CHANGES = 20
_DEFAULT_MAX_TESTS = 30
_DEFAULT_MAX_CHARS = 200
_HARD_MAX_CHANGES = 40
_HARD_MAX_TESTS = 60
_HARD_MAX_CHARS = 500
_INPUT_CAP = 120
_STATE_CAP = 6000
_HINT_CAP = 1200
_BRIEF_CAP = 2200

_FAIL_VERDICTS = frozenset({"fail", "failed", "deny", "denied", "red", "false", "error"})
_RED_TESTS = frozenset({"fail", "failed", "error", "red"})
_HIGH_PATH = re.compile(r"auth|credential|secret|token|config|settings|migration|schema", re.I)
_LOW_PATH = re.compile(r"(?:^|/)tests?/|(?:^|/)test_|_test\.py|spec_|(?:^|/)spec/", re.I)
_TOKEN_RE = re.compile(r"[a-z]+|[0-9]+")

_VERDICT_REASON = {
    "unknown": "no evidence supplied",
    "blocked": "high-severity failed gate or failed regression",
    "needs_tests": "untested symbols or red tests",
    "needs_gates": "required gates missing",
    "ready_to_review": "evidence complete; review packet ready",
}
_RISK_REASON = {
    "high": "sensitive path keyword",
    "low": "test/spec path",
    "medium": "ordinary source path",
}

_INTERFACE_LINES = 50
_RISK_LINES = 6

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


def _decode_list(raw, label: str):
    if raw in (None, ""):
        return [], ""
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return None, f"{label} must be a valid JSON array"
    if not isinstance(data, list):
        return None, f"{label} must be a JSON array"
    if len(data) > _INPUT_CAP:
        return None, f"{label} has {len(data)} rows (max {_INPUT_CAP})"
    return data, ""


# #233: local stand-in for gate-owned apps/_lib/text.py::word_tokens
def _tokens(text) -> set:
    folded = unicodedata.normalize("NFKC", str(text or "")).casefold()
    return set(_TOKEN_RE.findall(folded))


def _risk_of(path: str) -> str:
    if _LOW_PATH.search(path):
        return "low"
    if _HIGH_PATH.search(path):
        return "high"
    return "medium"


def _empty_state() -> dict:
    return {
        "has_executed": False, "last_op": "clear", "last_error": "",
        "briefs": {}, "verdict": "unknown", "reason": "", "name": "",
        "change_count": 0, "impact_count": 0, "test_count": 0, "gate_count": 0,
        "failed_count": 0, "untested_count": 0,
        "changes": [], "impact": [], "tests": [], "untested_symbols": [],
        "failed_gates": [], "residual_risks": [],
        "commit_hint": "", "scorecard_hint": "", "report_hint": "",
        "test_hints": "", "brief": "", "truncated": False,
    }


def _render_brief(why: str, changes: list, impact: list, tests: list,
                  risks: list, verdict: str, reason: str, max_chars: int) -> str:
    lines = ["Summary: " + (_cap(why, max_chars) or "(no intent supplied)")]
    lines.append("Scope: " + ", ".join(
        f"{c['path']} (+{c['added']}/-{c['removed']}, {c['risk']})"
        for c in changes[:_RISK_LINES]
    ) or "Scope: (no diff rows)")
    lines.append("Impact: " + ", ".join(
        i["symbol"] for i in impact[:_RISK_LINES]
    ) or "Impact: (no impacted symbols)")
    red = [t for t in tests if str(t.get("status", "")).lower() in _RED_TESTS]
    lines.append("Verification: " + (
        f"{len(tests)} test(s), {len(red)} red, {len(risks)} residual risk(s)"
    ))
    lines.append("Risks: " + ", ".join(
        f"{r['item']} [{r['severity']}]" for r in risks[:_RISK_LINES]
    ) or "Risks: none recorded")
    lines.append(f"Verdict: {verdict} — {reason}")
    out = "\n".join(lines)
    capped, _tr, _ = truncate_text(out, max_chars=_BRIEF_CAP, marker="")
    return capped


def _assemble(params: dict, config: dict, max_changes: int, max_tests: int,
              max_chars: int, required: list[str]):
    """Return (fields dict, truncated) from the supplied evidence."""
    why, wtr = _cap_ex(params.get("why"), 600)
    truncated = bool(wtr)

    diff, e1 = _decode_list(params.get("diff_json"), "diff_json")
    impact, e2 = _decode_list(params.get("impact_json"), "impact_json")
    tests, e3 = _decode_list(params.get("tests_json"), "tests_json")
    gates, e4 = _decode_list(params.get("gates_json"), "gates_json")
    regression = _as_dict(params.get("regression_json"))
    error = next((e for e in (e1, e2, e3, e4) if e), "")
    if error:
        return None, error, False

    if not (why or diff or impact or tests or gates or regression):
        return None, "no evidence supplied (need why/diff_json/impact_json/tests_json/gates_json)", False

    changes = []
    for row in diff[:max_changes]:
        if not isinstance(row, dict):
            return None, "every diff_json row must be an object", False
        path, ptr = _cap_ex(row.get("path"), max_chars)
        if not path:
            return None, "every diff_json row needs a path", False
        truncated = truncated or ptr
        try:
            added = int(row.get("added", 0))
        except (TypeError, ValueError):
            added = 0
        try:
            removed = int(row.get("removed", 0))
        except (TypeError, ValueError):
            removed = 0
        risk = _risk_of(path)
        changes.append({
            "path": path, "added": max(0, added), "removed": max(0, removed),
            "risk": risk, "reason": _RISK_REASON[risk],
        })
    truncated = truncated or len(diff) > max_changes

    impacts = []
    for row in impact[:max_changes]:
        if not isinstance(row, dict):
            return None, "every impact_json row must be an object", False
        symbol, str_ = _cap_ex(row.get("symbol"), max_chars)
        if not symbol:
            return None, "every impact_json row needs a symbol", False
        path, ptr = _cap_ex(row.get("path"), max_chars)
        callers = row.get("callers")
        if isinstance(callers, list):
            callers = len(callers)
        kind, ktr = _cap_ex(row.get("kind") or "symbol", 40)
        truncated = truncated or bool(str_ or ptr or ktr)
        impacts.append({"symbol": symbol, "path": path, "kind": kind,
                        "callers": callers if isinstance(callers, int) else 0})
    truncated = truncated or len(impact) > max_changes

    test_rows = []
    for row in tests[:max_tests]:
        if isinstance(row, str):
            row = {"name": row, "status": "pass"}
        if not isinstance(row, dict):
            return None, "every tests_json row must be an object or string", False
        name, ntr = _cap_ex(row.get("name"), max_chars)
        if not name:
            return None, "every tests_json row needs a name", False
        status, str_ = _cap_ex(row.get("status") or "pass", 24)
        reason, rtr = _cap_ex(row.get("reason"), max_chars)
        truncated = truncated or bool(ntr or str_ or rtr)
        test_rows.append({"name": name, "status": status.lower(), "reason": reason})
    truncated = truncated or len(tests) > max_tests

    gate_rows = []
    for row in gates:
        if not isinstance(row, dict):
            return None, "every gates_json row must be an object", False
        name, ntr = _cap_ex(row.get("name"), max_chars)
        if not name:
            return None, "every gates_json row needs a name", False
        verdict, vtr = _cap_ex(row.get("verdict") or row.get("status") or "pass", 24)
        severity, str_ = _cap_ex(row.get("severity") or "medium", 24)
        reason, rtr = _cap_ex(row.get("reason"), max_chars)
        truncated = truncated or bool(ntr or vtr or str_ or rtr)
        gate_rows.append({"name": name, "verdict": verdict.lower(),
                          "severity": severity.lower(), "reason": reason})
    gate_names = {g["name"].lower() for g in gate_rows}

    # Untested symbols: a coverage HINT only — never a claim that a test exists.
    test_tokens = set()
    for t in test_rows:
        test_tokens |= _tokens(t["name"])
    untested = []
    for imp in impacts:
        sym_tokens = _tokens(imp["symbol"])
        # Coverage hint on the SYMBOL name; the path stem is only a fallback
        # when the symbol yields no tokens (otherwise any test in the same
        # module would falsely "cover" a different symbol).
        matched = bool(sym_tokens & test_tokens) if sym_tokens else bool(
            _tokens(imp["path"]) & test_tokens
        )
        if not matched:
            untested.append({
                "symbol": imp["symbol"], "path": imp["path"],
                "reason": "no test-name token matches this impacted symbol",
            })

    failed = [g for g in gate_rows if g["verdict"] in _FAIL_VERDICTS]
    residual = []
    for c in changes:
        if c["risk"] == "high":
            residual.append({"item": c["path"], "severity": "high",
                             "reason": "high-risk path changed"})
    for t in test_rows:
        if t["status"] in _RED_TESTS:
            residual.append({"item": t["name"], "severity": "high",
                             "reason": f"test status {t['status']}"})
    for g in failed:
        residual.append({"item": g["name"], "severity": g["severity"] or "medium",
                         "reason": f"gate verdict {g['verdict']}"})
    residual = residual[:max_changes]

    # Fixed verdict precedence.
    if not why and not changes and not impacts and not test_rows and not gate_rows and not regression:
        verdict = "unknown"
    elif regression.get("verified") is False or any(
        g["verdict"] in _FAIL_VERDICTS and g["severity"] == "high" for g in gate_rows
    ):
        verdict = "blocked"
    elif untested or any(t["status"] in _RED_TESTS for t in test_rows):
        verdict = "needs_tests"
    elif any(r not in gate_names for r in required):
        verdict = "needs_gates"
    else:
        verdict = "ready_to_review"
    reason = _VERDICT_REASON[verdict]

    brief = _render_brief(why, changes, impacts, test_rows, residual,
                          verdict, reason, max_chars)

    # Ready-to-paste hand-offs (paths are data only; never read/resolved).
    diff_text = "\n".join(
        f"diff --git a/{c['path']} b/{c['path']}\n--- a/{c['path']}\n+++ b/{c['path']}"
        for c in changes[:max_changes]
    )
    commit_hint = _cap(json.dumps({
        "text": diff_text,
        "type_hint": "fix" if changes else "chore",
        "scope": changes[0]["path"].split("/")[0] if changes else "",
    }, ensure_ascii=False), _HINT_CAP)
    scorecard_hint = _cap(json.dumps({
        "app_id": "launch_decision", "mode": "score",
        "results_json": {
            "gates": [{"name": g["name"], "ok": g["verdict"] not in _FAIL_VERDICTS}
                      for g in gate_rows],
            "required": required,
        },
    }, ensure_ascii=False), _HINT_CAP)
    report_hint = _cap(json.dumps({
        "op": "build",
        "goal_json": _cap(why or f"Change review: {verdict}", max_chars),
        "run_json": "[]",
        "flags_json": json.dumps({"verdict": verdict, "reason": reason}, ensure_ascii=False),
    }, ensure_ascii=False), _HINT_CAP)
    # An untested symbol has no matching test name, so hand a scaffold sketch
    # (test_scaffold) rather than a selector for an existing test.
    test_hints = "\n".join(
        _cap(json.dumps({
            "op": "scaffold", "symbol": u["symbol"],
            "signature": "(...)", "path": u["path"],
        }, ensure_ascii=False), _HINT_CAP)
        for u in untested[:max_changes]
    )

    fields = {
        "verdict": verdict, "reason": reason,
        "change_count": len(changes), "impact_count": len(impacts),
        "test_count": len(test_rows), "gate_count": len(gate_rows),
        "failed_count": len(failed), "untested_count": len(untested),
        "changes": changes, "impact": impacts, "tests": test_rows,
        "untested_symbols": untested, "failed_gates": failed,
        "residual_risks": residual, "brief": brief,
        "commit_hint": commit_hint, "scorecard_hint": scorecard_hint,
        "report_hint": report_hint, "test_hints": test_hints,
    }
    return fields, "", bool(truncated)


def _state_string(state: dict) -> str:
    try:
        out = json.dumps(state, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        out = "{}"
    capped, _tr, _ = truncate_text(out, max_chars=_STATE_CAP, marker="")
    return capped


def _state_from_fields(op: str, name: str, fields: dict, state: dict, truncated: bool) -> dict:
    briefs = dict(state.get("briefs", {})) if isinstance(state.get("briefs"), dict) else {}
    if fields:
        briefs[name] = {
            "verdict": fields["verdict"], "reason": fields["reason"],
            "brief": fields["brief"], "change_count": fields["change_count"],
            "untested_count": fields["untested_count"],
        }
    nxt = dict(state)
    nxt.update({
        "has_executed": True, "last_op": op, "last_error": "", "briefs": briefs,
        "name": name, "truncated": bool(truncated),
    })
    if fields:
        nxt.update({k: v for k, v in fields.items()})
    return nxt


def execute_change_brief(params: dict, config: dict, state: dict) -> dict:
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}

    max_changes = _clamp_int(
        params.get("max_changes", config.get("max_changes", _DEFAULT_MAX_CHANGES)),
        _DEFAULT_MAX_CHANGES, 1, _HARD_MAX_CHANGES,
    )
    max_tests = _clamp_int(
        params.get("max_tests", config.get("max_tests", _DEFAULT_MAX_TESTS)),
        _DEFAULT_MAX_TESTS, 1, _HARD_MAX_TESTS,
    )
    max_chars = _clamp_int(
        params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
        _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
    )
    required_raw = params.get("required_gates", config.get("required_gates", _DEFAULT_REQUIRED))
    required = [p.strip().lower() for p in str(required_raw or "").split(",") if p.strip()]
    if not required:
        required = [p.strip().lower() for p in _DEFAULT_REQUIRED.split(",")]

    op = str(params.get("op") or "assemble").strip().lower()
    name = _cap(params.get("name") or "default", 80) or "default"
    error = "" if op in _OPS else f"Unknown op: {op}"

    briefs = state.get("briefs")
    briefs = {str(k): v for k, v in briefs.items()} if isinstance(briefs, dict) else {}

    if not error and op == "clear":
        empty = _empty_state()
        return _result("clear", "default", _empty_state(), {},
                       summary="change_brief: cleared", _state=empty)

    if not error and op == "list":
        rows = [{"name": k, "verdict": str(v.get("verdict", "unknown"))}
                for k, v in sorted(briefs.items())][:max_changes]
        fields = {"verdict": "unknown", "reason": _VERDICT_REASON["unknown"],
                  "change_count": 0, "impact_count": 0, "test_count": 0,
                  "gate_count": 0, "failed_count": 0, "untested_count": 0,
                  "changes": [], "impact": [], "tests": [], "untested_symbols": [],
                  "failed_gates": [], "residual_risks": [], "brief": "",
                  "commit_hint": "", "scorecard_hint": "", "report_hint": "",
                  "test_hints": ""}
        result = _result("list", name, fields, state,
                         summary=f"change_brief: listed {len(rows)} briefs")
        result["briefs"] = rows
        next_state = dict(state)
        next_state.update({"has_executed": True, "last_op": "list", "last_error": ""})
        result["_state"] = next_state
        return result

    if not error and op == "assemble":
        fields, aerr, truncated = _assemble(params, config, max_changes, max_tests,
                                            max_chars, required)
        if aerr:
            error = aerr
        else:
            next_state = _state_from_fields("assemble", name, fields, state, truncated)
            result = _result(
                "assemble", name, fields, next_state, truncated=truncated,
                summary=(f"change_brief: verdict={fields['verdict']} "
                         f"changes={fields['change_count']} "
                         f"untested={fields['untested_count']}"),
            )
            result["_state"] = next_state
            return result

    failed_state = dict(state)
    failed_state.update({
        "has_executed": True, "last_op": op, "last_error": error,
        "briefs": briefs,
    })
    fields = {"verdict": "unknown", "reason": error,
              "change_count": 0, "impact_count": 0, "test_count": 0,
              "gate_count": 0, "failed_count": 0, "untested_count": 0,
              "changes": [], "impact": [], "tests": [], "untested_symbols": [],
              "failed_gates": [], "residual_risks": [], "brief": "",
              "commit_hint": "", "scorecard_hint": "", "report_hint": "",
              "test_hints": ""}
    return _result(op, name, fields, failed_state, summary=f"change_brief failed: {error}",
                   error=error, success=False, _state=failed_state)


def _result(op: str, name: str, fields: dict, state: dict, *, truncated: bool = False,
            summary: str = "", error: str = "", success: bool = True, **extra) -> dict:
    result = {
        "success": success, "op": op, "name": name,
        "verdict": fields.get("verdict", "unknown"),
        "reason": fields.get("reason", ""),
        "change_count": fields.get("change_count", 0),
        "impact_count": fields.get("impact_count", 0),
        "test_count": fields.get("test_count", 0),
        "gate_count": fields.get("gate_count", 0),
        "failed_count": fields.get("failed_count", 0),
        "untested_count": fields.get("untested_count", 0),
        "changes": fields.get("changes", []),
        "impact": fields.get("impact", []),
        "tests": fields.get("tests", []),
        "untested_symbols": fields.get("untested_symbols", []),
        "failed_gates": fields.get("failed_gates", []),
        "residual_risks": fields.get("residual_risks", []),
        "brief": fields.get("brief", ""),
        "commit_hint": fields.get("commit_hint", ""),
        "scorecard_hint": fields.get("scorecard_hint", ""),
        "report_hint": fields.get("report_hint", ""),
        "test_hints": fields.get("test_hints", ""),
        "briefs": [], "truncated": bool(truncated),
        "state_json": _state_string(state),
        "past_action_summary": summary,
    }
    if error:
        result["error"] = error
    result.update(extra)
    return result


def _render_rows(state: dict) -> list[str]:
    lines = []
    for c in (state.get("changes") or [])[:_RISK_LINES]:
        if isinstance(c, dict):
            lines.append(f"  [{c.get('risk', '?')}] {_cap(c.get('path', ''), 90)} "
                         f"(+{c.get('added', 0)}/-{c.get('removed', 0)})")
    for u in (state.get("untested_symbols") or [])[:_RISK_LINES]:
        if isinstance(u, dict):
            lines.append(f"  UNTESTED {_cap(u.get('symbol', ''), 90)}")
    for g in (state.get("failed_gates") or [])[:_RISK_LINES]:
        if isinstance(g, dict):
            lines.append(f"  FAILED {_cap(g.get('name', ''), 60)} "
                         f"[{_cap(g.get('severity', ''), 20)}]")
    return lines


def generate_change_brief_interface(params: dict, tab_label: Optional[str] = None) -> str:
    state = _as_dict(params.get("state_json"))
    has_executed = bool(state.get("has_executed"))
    last_error = state.get("last_error") or ""

    result = None
    if has_executed:
        result = {
            "success": not last_error, "error": last_error,
            "verdict": state.get("verdict", "unknown"),
            "reason": state.get("reason", ""),
            "change_count": state.get("change_count", 0),
            "impact_count": state.get("impact_count", 0),
            "test_count": state.get("test_count", 0),
            "gate_count": state.get("gate_count", 0),
            "failed_count": state.get("failed_count", 0),
            "untested_count": state.get("untested_count", 0),
            "changes": state.get("changes", []),
            "untested_symbols": state.get("untested_symbols", []),
            "failed_gates": state.get("failed_gates", []),
            "brief": state.get("brief", ""),
            "commit_hint": state.get("commit_hint", ""),
        }

    request_lines = [
        f"  Verdict: {state.get('verdict', 'unknown')} — {_cap(state.get('reason', ''), 80)}",
        f"  Changes: {state.get('change_count', 0)}  Impact: {state.get('impact_count', 0)}  "
        f"Tests: {state.get('test_count', 0)}  Gates: {state.get('gate_count', 0)}  "
        f"Failed: {state.get('failed_count', 0)}  Untested: {state.get('untested_count', 0)}",
    ]
    if state.get("truncated"):
        request_lines.append("  ... (truncated)")
    request_lines.append("")

    def success_lines(res: dict):
        lines = []
        if res.get("brief"):
            lines.append("  " + _cap(res["brief"], 300).replace("\n", " | "))
        if res.get("changes") or res.get("untested_symbols") or res.get("failed_gates"):
            lines.extend(_render_rows(res))
        else:
            lines.append("  No brief yet. Run op=assemble with diff_json/why.")
        if res.get("commit_hint"):
            lines.append("  Next: " + _cap(res["commit_hint"], 300))
        return lines

    rendered = build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines,
        'Not executed yet. Run execute with '
        '{"diff_json":[{"path":"src/auth.py","added":3,"removed":1}],'
        '"why":"fix auth token refresh"}.',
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
    # Issue #196: read own tab state via the sanctioned context accessor
    # (AppHandlerContext.list_open_tabs) instead of private _svc raw SQL.
    try:
        rows = ctx.list_open_tabs(agent_id, max_tabs=40) or []
    except Exception:
        rows = []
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


class ChangeBriefHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_change_brief_interface(params, tab_label=tab_label)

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

        result = execute_change_brief(params, config=config, state=state)
        new_state = result.pop("_state", {})

        if result.get("success") and result.get("op") != "list":
            _STATE[key] = dict(new_state)
        elif not result.get("success"):
            new_state = dict(state)
            new_state["has_executed"] = True
            new_state["last_error"] = result.get("error", "")

        result["state_json"] = _state_string(new_state)
        if tab_label:
            # Tab is authoritative. Do not also pay for the same state in the
            # execute result; tab-less/offline callers still receive state_json.
            result.pop("state_json", None)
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
            f"change_brief: {result.get('op', 'assemble')}"
        )
