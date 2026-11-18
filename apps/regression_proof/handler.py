"""regression_proof — read-only deterministic change-verification gate.

From a capped before/after pair of test_report-shaped results
(``{name, status, reason?}``), match tests by name and classify each
transition: regression_proven (fail->pass), already_green (pass->pass),
still_red (fail->fail), regressed (pass->fail), new_pass (after only),
missing_after (before only) or unknown. Emits a ``verified`` flag, counts,
capped rows, proven/unproven/regressions lists and a ready-to-paste
change_scorecard/git (verified) or test_scaffold/bug_repro (not verified)
handoff.

It never runs tests or executes code — it only classifies supplied results.
Named snapshots are tab-authoritative (stored in this app's own tab via
``_update_tabs``); ``state_json`` seeds/transplants. Deterministic,
stdlib-only, no file/shell/network I/O, no new shared helper. Only
core.app.app_manager.AppHandler and apps._lib.* are imported.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines
from core.app.app_manager import AppHandler

_APP_ID = "regression_proof"

_DEFAULT_MAX_TESTS = 60
_MAX_TESTS = 100
_DEFAULT_MAX_ROWS = 30
_MAX_ROWS = 60
_DEFAULT_MAX_CHARS = 240
_MAX_CHARS = 500
_INTERFACE_MAX_LINES = 50
_INTERFACE_MAX_CHARS = 6_000

# Transition verdicts, most actionable first (row ordering + counts).
_VERDICTS = (
    "regression_proven", "regressed", "still_red", "missing_after",
    "new_pass", "unknown", "already_green",
)
_PRIORITY = {name: idx for idx, name in enumerate(_VERDICTS)}
_MARKS = {
    "regression_proven": "+", "regressed": "!", "still_red": "x",
    "missing_after": "?", "new_pass": "n", "unknown": ".", "already_green": "v",
}
_REASONS = {
    "regression_proven": "failed before, passed after — fix proven",
    "already_green": "passed before and after — no proof of change",
    "still_red": "failed before and after — fix not demonstrated",
    "regressed": "passed before, failed after — new regression",
    "new_pass": "only present in after — not a fix proof",
    "missing_after": "present before, absent after — result missing",
    "unknown": "statuses not comparable — no verdict",
}

_PARAM = re.compile(r"\[[^\]]*\]\s*$")


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _cap(text, max_chars: int) -> tuple[str, bool]:
    s = "" if text is None else str(text)
    if len(s) <= max_chars:
        return s, False
    return s[:max_chars], True


def _as_bool(value, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _app_config_from(params: dict, handler: Optional[AppHandler] = None) -> dict:
    cfg = params.get("_app_config")
    if isinstance(cfg, dict):
        return cfg
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(params.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


def _json_hint(obj: dict, max_chars: int) -> str:
    return _cap(json.dumps(obj, ensure_ascii=False), max_chars)[0]


def _empty_counts() -> dict:
    return {k: 0 for k in _VERDICTS}


def _fail(error: str, op: str = "analyze", name: str = "") -> dict:
    result = {
        "success": False,
        "error": error,
        "op": op,
        "name": name,
        "rows": [],
        "counts": _empty_counts(),
        "proven": [],
        "unproven": [],
        "regressions": [],
        "verified": False,
        "trustworthy": False,
        "next_action": "",
        "change_scorecard_params": "",
        "git_hint": "",
        "test_scaffold_params": "",
        "bug_repro_params": "",
        "capture_hint": "",
        "snapshot_names": [],
        "truncated": False,
    }
    result["past_action_summary"] = f"regression_proof failed: {error}"
    return result


# ---------------------------------------------------------------------------
# Result-side decoding / normalization
# ---------------------------------------------------------------------------

def _normalize_status(value, treat_error: bool, treat_skip: str) -> str:
    status = str(value or "").strip().lower()
    if status in ("pass", "passed", "ok", "true", "success"):
        return "pass"
    if status in ("fail", "failed", "false", "failure", "error"):
        if status == "error" and not treat_error:
            return "error"
        return "fail"
    if status in ("skip", "skipped", "xfail"):
        return "fail" if treat_skip == "fail" else "skip"
    return "unknown"


def _decode_side(raw, max_tests: int, max_chars: int,
                 treat_error: bool, treat_skip: str):
    """Return ({match_key: {name, status, reason}}, char_capped, tests_capped).

    Accepts a JSON string or native value: a list of {name,status,reason?}, a
    {tests:[...]} object, or a name->status object. Nameless rows are dropped.
    """
    if raw in (None, ""):
        data = []
    elif isinstance(raw, str):
        try:
            data = json.loads(raw)
        except Exception as e:
            raise ValueError(f"invalid results JSON: {e}")
    elif isinstance(raw, (list, tuple, dict)):
        data = raw
    else:
        raise ValueError("test results must be a list, object, or JSON string")

    rows: list[tuple[str, str, str]] = []
    if isinstance(data, dict) and "tests" in data:
        data = data.get("tests")
    if isinstance(data, dict):
        # name -> status object.
        for key, value in data.items():
            rows.append((str(key), str(value), ""))
    elif isinstance(data, (list, tuple)):
        for item in data:
            if isinstance(item, dict):
                rows.append((str(item.get("name") or ""),
                             str(item.get("status") or ""),
                             str(item.get("reason") or "")))
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                rows.append((str(item[0]), str(item[1]), ""))
            else:
                raise ValueError("every test result row must be an object")
    else:
        raise ValueError("test results must be a list or object")

    char_capped = False
    clean: list[tuple[str, str, str]] = []
    for name, status, reason in rows:
        name, n_cap = _cap(name.strip(), max_chars)
        reason, r_cap = _cap(reason, max_chars)
        char_capped = char_capped or n_cap or r_cap
        if not name:
            raise ValueError("every test result needs a name")
        clean.append((name, _normalize_status(status, treat_error, treat_skip), reason))

    tests_capped = len(clean) > max_tests
    simp: dict[str, dict] = {}
    for name, status, reason in clean[:max_tests]:
        if name not in simp:
            simp[name] = {"name": name, "status": status, "reason": reason}
    return simp, char_capped, tests_capped


def _match_key(name: str, match_mode: str) -> str:
    if match_mode == "exact":
        return name
    value = name.strip().lower()
    if "::" in value:
        value = value.rsplit("::", 1)[-1]
    elif "/" in value:
        value = value.rsplit("/", 1)[-1]
    value = _PARAM.sub("", value).strip()
    return value or name.strip().lower()


def _keyed_by_match(side: dict, match_mode: str) -> dict:
    out: dict[str, dict] = {}
    for rec in side.values():
        out.setdefault(_match_key(rec["name"], match_mode), rec)
    return out


# ---------------------------------------------------------------------------
# Tab-authoritative state
# ---------------------------------------------------------------------------

def _field(rec, name: str, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:
        if name in rec.keys():
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)


def _normalise_tab(rec) -> dict:
    params = {}
    raw_params = _field(rec, "params")
    if raw_params:
        try:
            params = json.loads(raw_params) or {}
        except (ValueError, TypeError):
            params = {}
    if not isinstance(params, dict):
        params = {}
    return {
        "app_id": str(_field(rec, "app_id") or ""),
        "tab_label": str(_field(rec, "tab_label") or "") or None,
        "params": params,
    }


def _live_tabs(ctx, agent_id: str, max_tabs: int = 40) -> list[dict]:
    """Read the agent's open tabs through the injected context (read-only)."""
    if not agent_id:
        return []
    list_tabs = getattr(ctx, "list_open_tabs", None)
    if callable(list_tabs):
        try:
            rows = list_tabs(agent_id, max_tabs=max_tabs)
            if isinstance(rows, list):
                return [_normalise_tab(r) for r in rows]
        except Exception:
            pass
    mgr = getattr(ctx, "_agent_app_mgr", None)
    finder = getattr(mgr, "list_open_apps", None)
    records = None
    if callable(finder):
        try:
            records = finder(agent_id)
        except Exception:
            records = None
    if records is None:
        query = getattr(getattr(mgr, "_svc", None), "query", None)
        if callable(query):
            try:
                records = query(
                    "SELECT app_id, tab_label, params FROM agent_open_apps "
                    "WHERE agent_id = ? ORDER BY opened_at LIMIT ?",
                    (agent_id, max_tabs),
                )
            except Exception:
                records = None
    return [_normalise_tab(r) for r in (records or [])]


def _parse_state(raw) -> Optional[dict]:
    if not raw:
        return None
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("snapshots"), dict):
        return None
    return data


def _state_from(params: dict, handler: Optional[AppHandler]) -> dict:
    """Resolve state: explicit state_json wins, else this app's own tab state."""
    seeded = _parse_state(params.get("state_json"))
    if seeded is not None:
        return seeded
    agent_id = str(params.get("agent_id") or "")
    tab_label = params.get("_tab_label") or params.get("tab_label")
    for tab in _live_tabs(getattr(handler, "ctx", None) if handler else None, agent_id):
        if tab.get("app_id") == _APP_ID and (not tab_label or tab.get("tab_label") == tab_label):
            found = _parse_state(tab["params"].get("snapshot_json"))
            if found is not None:
                return found
    return {"snapshots": {}, "current": ""}


def _state_json(state: dict) -> str:
    return json.dumps(state, ensure_ascii=False, separators=(",", ":"))


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def _classify(before: dict, after: dict, match_mode: str):
    b = _keyed_by_match(before, match_mode)
    a = _keyed_by_match(after, match_mode)
    rows: list[dict] = []
    proven: list[str] = []
    unproven: list[str] = []
    regressions: list[str] = []
    counts = _empty_counts()
    for key in list(b.keys()) + [k for k in a.keys() if k not in b]:
        brec, arec = b.get(key), a.get(key)
        bstat = brec["status"] if brec else None
        astat = arec["status"] if arec else None
        display = (arec or brec)["name"]
        if brec is None:
            verdict = "new_pass" if astat == "pass" else "unknown"
        elif arec is None:
            verdict = "missing_after"
        elif bstat == "fail" and astat == "pass":
            verdict = "regression_proven"
        elif bstat == "pass" and astat == "pass":
            verdict = "already_green"
        elif bstat == "fail" and astat == "fail":
            verdict = "still_red"
        elif bstat == "pass" and astat == "fail":
            verdict = "regressed"
        else:
            verdict = "unknown"
        reason = _REASONS[verdict]
        if verdict == "unknown":
            reason = f"{bstat or 'absent'} -> {astat or 'absent'}: {reason}"
        btxt = bstat or "absent"
        atxt = astat or "absent"
        if brec and brec.get("reason") and bstat == "fail":
            btxt += f" ({brec['reason']})"
        if arec and arec.get("reason") and astat == "fail":
            atxt += f" ({arec['reason']})"
        rows.append({"name": display, "before": btxt, "after": atxt,
                     "verdict": verdict, "reason": reason})
        counts[verdict] += 1
        if verdict == "regression_proven":
            proven.append(display)
        elif verdict in ("already_green", "new_pass", "unknown"):
            unproven.append(display)
        elif verdict == "regressed":
            regressions.append(display)
    return rows, counts, proven, unproven, regressions


def _build_result(params: dict, cfg: dict, handler: Optional[AppHandler]) -> dict:
    name = str(params.get("name") or "default").strip()[:64] or "default"
    match_cfg = str(cfg.get("match_mode") or "normalized").strip().lower()
    match_mode = str(params.get("match_mode") or match_cfg).strip().lower()
    if match_mode not in ("exact", "normalized"):
        raise ValueError("match_mode must be exact|normalized")
    treat_error = _as_bool(params.get("treat_error", cfg.get("treat_error", True)), True)
    treat_skip = str(params.get("treat_skip") or cfg.get("treat_skip") or "ignore").strip().lower()
    if treat_skip not in ("fail", "ignore"):
        raise ValueError("treat_skip must be fail|ignore")
    max_tests = _coerce_int(params.get("max_tests", cfg.get("max_tests", _DEFAULT_MAX_TESTS)),
                            _DEFAULT_MAX_TESTS, 1, _MAX_TESTS)
    max_rows = _coerce_int(params.get("max_rows", cfg.get("max_rows", _DEFAULT_MAX_ROWS)),
                           _DEFAULT_MAX_ROWS, 1, _MAX_ROWS)
    max_chars = _coerce_int(params.get("max_chars", cfg.get("max_chars", _DEFAULT_MAX_CHARS)),
                            _DEFAULT_MAX_CHARS, 1, _MAX_CHARS)

    state = _state_from(params, handler)
    has_before = "before_json" in params and params.get("before_json") not in (None, "")
    has_after = "after_json" in params and params.get("after_json") not in (None, "")
    raw_before = params.get("before_json", "[]")
    raw_after = params.get("after_json", "[]")

    if not has_before and not has_after:
        snapshot = state.get("snapshots", {}).get(name) or state.get("snapshots", {}).get(state.get("current", ""))
        if snapshot is None:
            # Empty input is a clean, unproven result with a capture hint.
            out = _fail("", "analyze", name)
            out["success"] = True
            out.pop("error", None)
            out["capture_hint"] = _cap(
                "No before/after results: capture a failing run with test_report, "
                "apply the fix, capture an after run, then execute analyze.",
                max_chars * 2,
            )[0]
            out["next_action"] = out["capture_hint"]
            out["snapshot_names"] = sorted(state.get("snapshots", {}))
            out["past_action_summary"] = (
                "regression_proof: analyze -> no data (capture before/after with test_report)"
            )
            return out
        raw_before = snapshot.get("before", [])
        raw_after = snapshot.get("after", [])

    before, b_char, b_trunc = _decode_side(raw_before, max_tests, max_chars, treat_error, treat_skip)
    after, a_char, a_trunc = _decode_side(raw_after, max_tests, max_chars, treat_error, treat_skip)
    char_capped = b_char or a_char
    tests_capped = b_trunc or a_trunc

    rows, counts, proven, unproven, regressions = _classify(before, after, match_mode)
    rows.sort(key=lambda r: (_PRIORITY.get(r["verdict"], 9), r["name"]))
    rows_trunc = len(rows) > max_rows
    rows = rows[:max_rows]
    proven, unproven, regressions = proven[:max_rows], unproven[:max_rows], regressions[:max_rows]

    verified = bool(proven) and counts["still_red"] == 0 and counts["regressed"] == 0
    trustworthy = bool(verified and counts["missing_after"] == 0 and counts["unknown"] == 0)

    fix = _parse_json_obj(params.get("fix_json"))
    diagnosis = _parse_json_obj(params.get("diagnosis_json"))
    change_scorecard_params = ""
    git_hint = ""
    test_scaffold_params = ""
    bug_repro_params = ""
    if verified:
        results = {"test_report": {"ok": True}}
        if fix.get("files"):
            results["scope_guard"] = {"clean": True, "detail": {"file": str(fix["files"]).split(",")[0].strip()}}
        change_scorecard_params = _json_hint({"op": "score", "results": results}, max_chars * 3)
        subject = str(fix.get("focus") or "fix: verified regression proof")
        git_hint = _json_hint(
            {"command": "execute", "app_id": "git",
             "action": {"operation": "commit", "message": subject, "confirm": True}},
            max_chars * 3,
        )
        next_action = (
            f"verified: {len(proven)} fail->pass proof(s), no red/regressed — "
            f"paste change_scorecard_params then git_hint before committing."
        )
    else:
        if counts["still_red"]:
            bug = {"op": "build"}
            if diagnosis:
                for key in ("exception_type", "message", "source", "line", "traceback_json"):
                    if key in diagnosis:
                        bug[key] = diagnosis[key]
            bug["focus"] = ", ".join(_still_red_names(before, after, match_mode)[:5])
            bug_repro_params = _json_hint(bug, max_chars * 3)
        if unproven:
            test_scaffold_params = _json_hint(
                {"op": "scaffold",
                 "code_json": json.dumps([{"name": s} for s in unproven[:5]],
                                         ensure_ascii=False)},
                max_chars * 3,
            )
        next_action = _cap(
            "not verified: no fail->pass proof"
            + (f" ({counts['still_red']} still red)" if counts["still_red"] else "")
            + (f" ({counts['regressed']} regressed)" if counts["regressed"] else "")
            + " — re-test with test_report, then bug_repro / test_scaffold before retrying.",
            max_chars * 2,
        )[0]

    truncated = bool(tests_capped or rows_trunc or char_capped)
    return {
        "success": True,
        "op": "analyze",
        "name": name,
        "rows": rows,
        "counts": counts,
        "proven": proven,
        "unproven": unproven,
        "regressions": regressions,
        "verified": verified,
        "trustworthy": trustworthy,
        "next_action": next_action,
        "change_scorecard_params": change_scorecard_params,
        "git_hint": git_hint,
        "test_scaffold_params": test_scaffold_params,
        "bug_repro_params": bug_repro_params,
        "capture_hint": "",
        "snapshot_names": sorted(state.get("snapshots", {})),
        "truncated": truncated,
        "past_action_summary": (
            f"regression_proof: analyze -> proven={len(proven)} "
            f"red={counts['still_red']} regressed={counts['regressed']} "
            f"verified={str(verified).lower()}"
            + (" (truncated)" if truncated else "")
        ),
    }


def _parse_json_obj(raw) -> dict:
    if not raw:
        return {}
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _still_red_names(before: dict, after: dict, match_mode: str) -> list[str]:
    b = _keyed_by_match(before, match_mode)
    a = _keyed_by_match(after, match_mode)
    names: list[str] = []
    for key, brec in b.items():
        arec = a.get(key)
        if brec["status"] == "fail" and (arec is None or arec["status"] == "fail"):
            names.append(brec["name"])
    return names


# ---------------------------------------------------------------------------
# Interface / handler
# ---------------------------------------------------------------------------

def generate_regression_proof_interface(
    params: dict, tab_label: Optional[str] = None, result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    def success_lines(res: dict):
        counts = res.get("counts", {})
        lines = [
            f"  Tests: {sum(counts.values())}  Proven: {counts.get('regression_proven', 0)}  "
            f"Unproven: {len(res.get('unproven', []))}  Red: {counts.get('still_red', 0)}  "
            f"Regressed: {counts.get('regressed', 0)}  "
            f"Verified: {'yes' if res.get('verified') else 'no'}",
        ]
        if res.get("op") == "record" or res.get("op") == "list":
            lines.append(f"  Snapshots: {', '.join(res.get('snapshot_names', [])) or '(none)'}")
        for row in res.get("rows", [])[:8]:
            mark = _MARKS.get(row.get("verdict", ""), ".")
            lines.append(
                f"  {mark} {row.get('name', '')} {row.get('before', '')}->"
                f"{row.get('after', '')} {row.get('verdict', '')} — {row.get('reason', '')}"
            )
        hint = res.get("next_action") or res.get("capture_hint")
        if hint:
            lines.append(f"  Next: {str(hint)[:220]}")
        if res.get("truncated"):
            lines.append("  (capped: tests/rows/chars)")
        return lines

    interface = build_interface(
        _APP_ID,
        tab_label,
        [],
        result,
        success_lines,
        'Not executed yet. Execute with {"before_json":"[{\\"name\\":\\"t1\\",'
        '\\"status\\":\\"fail\\"}]","after_json":"[{\\"name\\":\\"t1\\",'
        '\\"status\\":\\"pass\\"}]"}.',
    )
    capped, _, _, _ = truncate_lines(
        interface, max_lines=_INTERFACE_MAX_LINES, max_chars=_INTERFACE_MAX_CHARS,
    )
    return capped


class RegressionProofHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_regression_proof_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        op = str(params.get("op") or "analyze").strip().lower()
        name = str(params.get("name") or "default").strip()[:64] or "default"
        try:
            if op == "clear":
                result = {
                    "success": True, "op": "clear", "name": name,
                    "rows": [], "counts": _empty_counts(), "proven": [],
                    "unproven": [], "regressions": [], "verified": False,
                    "trustworthy": False, "next_action": "",
                    "change_scorecard_params": "", "git_hint": "",
                    "test_scaffold_params": "", "bug_repro_params": "",
                    "capture_hint": "", "snapshot_names": [], "truncated": False,
                    "past_action_summary": f"regression_proof: cleared '{name}'",
                }
                result["_rp_state"] = {"snapshots": {}, "current": ""}
            elif op == "list":
                state = _state_from(params, self)
                result = {
                    "success": True, "op": "list", "name": name,
                    "rows": [], "counts": _empty_counts(), "proven": [],
                    "unproven": [], "regressions": [], "verified": False,
                    "trustworthy": False,
                    "next_action": "record a before/after pair, then analyze.",
                    "change_scorecard_params": "", "git_hint": "",
                    "test_scaffold_params": "", "bug_repro_params": "",
                    "capture_hint": "",
                    "snapshot_names": sorted(state.get("snapshots", {})),
                    "truncated": False,
                    "past_action_summary": (
                        f"regression_proof: list -> {len(state.get('snapshots', {}))} snapshot(s)"
                    ),
                }
            elif op == "record":
                max_tests = _coerce_int(params.get("max_tests", cfg.get("max_tests", _DEFAULT_MAX_TESTS)),
                                        _DEFAULT_MAX_TESTS, 1, _MAX_TESTS)
                max_chars = _coerce_int(params.get("max_chars", cfg.get("max_chars", _DEFAULT_MAX_CHARS)),
                                        _DEFAULT_MAX_CHARS, 1, _MAX_CHARS)
                treat_error = _as_bool(params.get("treat_error", cfg.get("treat_error", True)), True)
                treat_skip = str(params.get("treat_skip") or cfg.get("treat_skip") or "ignore").strip().lower()
                state = _state_from(params, self)
                before, _, b_trunc = _decode_side(params.get("before_json"), max_tests, max_chars, treat_error, treat_skip)
                after, _, a_trunc = _decode_side(params.get("after_json"), max_tests, max_chars, treat_error, treat_skip)
                if not before and not after:
                    raise ValueError("record needs before_json and after_json with at least one named test")
                snapshots = dict(state.get("snapshots", {}))
                snapshots[name] = {"before": list(before.values()), "after": list(after.values())}
                new_state = {"snapshots": snapshots, "current": name}
                result = {
                    "success": True, "op": "record", "name": name,
                    "rows": [], "counts": _empty_counts(), "proven": [],
                    "unproven": [], "regressions": [], "verified": False,
                    "trustworthy": False,
                    "next_action": "snapshot stored — execute analyze with no inputs to score it.",
                    "change_scorecard_params": "", "git_hint": "",
                    "test_scaffold_params": "", "bug_repro_params": "",
                    "capture_hint": "",
                    "snapshot_names": sorted(snapshots),
                    "truncated": bool(b_trunc or a_trunc),
                    "past_action_summary": (
                        f"regression_proof: record '{name}' before={len(before)} after={len(after)}"
                    ),
                }
                result["_rp_state"] = new_state
            elif op == "analyze":
                result = _build_result(params, cfg, self)
                if result.get("success") and "_rp_state" not in result:
                    state = _state_from(params, self)
                    result["_rp_state"] = state
            else:
                result = _fail(f"unknown op: {op} (want record|analyze|list|clear)", op, name)
        except Exception as e:
            result = _fail(str(e), op, name)

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = {k: v for k, v in result.items()
                      if not k.startswith("_") and k != "_rp_state"}
            tab_params = {
                "result": stored,
                "name": name,
                "agent_id": params.get("agent_id", ""),
            }
            if "_rp_state" in result:
                tab_params["snapshot_json"] = _state_json(result["_rp_state"])
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": tab_params,
            }]
        result.pop("_rp_state", None)
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"regression_proof failed: {result.get('error', 'unknown error')}"
        counts = result.get("counts", {})
        return (
            f"regression_proof: {result.get('op', 'analyze')} -> "
            f"proven={counts.get('regression_proven', 0)} "
            f"red={counts.get('still_red', 0)} "
            f"verified={str(result.get('verified', False)).lower()}"
        )
