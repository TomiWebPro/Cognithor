"""Read-only offline cross-run test-stability classifier for the coding loop.

From a capped list of test_report-shaped runs (optionally carrying explicit
per-test observations), build each test's status history and classify it as
flaky, deterministic_fail, new_fail, intermittent_error, stable_pass or
single_run. Emits capped rows/counts, a trustworthy_run flag and ready-to-paste
test_selector / bug_repro / change-verify next actions.

Deterministic, stdlib-only, no execution, no file/shell/network I/O.
Only core.app.app_manager.AppHandler and apps._lib.* are imported.
"""
from __future__ import annotations

import json
import re
from collections import OrderedDict
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines
from core.app.app_manager import AppHandler

_APP_ID = "flaky_detector"

_MAX_RUNS = 30
_MAX_TESTS = 60
_MAX_ROWS = 60
_MAX_CHARS = 500
_INTERFACE_MAX_LINES = 50
_INTERFACE_MAX_CHARS = 6_000

_FAILING = ("fail", "error")
# A failures[] reason mentioning a timeout/race/Error class is an *error*, not a
# plain assertion fail. Used only for the failures-only (no observations) path.
_ERROR_HINT = re.compile(r"timeout|timed[ -]?out|race|\b\w*(?:Error|Exception)\b", re.I)

# Rows are ordered by this priority (the most actionable verdicts first).
_VERDICT_PRIORITY = {
    "flaky": 0,
    "new_fail": 1,
    "deterministic_fail": 2,
    "intermittent_error": 3,
    "stable_pass": 4,
    "single_run": 5,
}

_MARKS = {
    "flaky": "~",
    "new_fail": "!",
    "deterministic_fail": "x",
    "intermittent_error": "?",
    "stable_pass": "v",
    "single_run": ".",
}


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


def _empty_counts() -> dict:
    return {k: 0 for k in _VERDICT_PRIORITY}


def _fail(error: str, op: str = "analyze") -> dict:
    return {
        "success": False,
        "error": error,
        "op": op,
        "run_count": 0,
        "test_count": 0,
        "partial": False,
        "tests": [],
        "counts": _empty_counts(),
        "flaky": [],
        "deterministic_fail": [],
        "new_fail": [],
        "intermittent_error": [],
        "stable_pass": [],
        "single_run": [],
        "trustworthy_run": False,
        "rerun_hint": "",
        "select_params": "",
        "diagnose_params": "",
        "change_hint": "",
        "truncated": False,
        "past_action_summary": f"flaky_detector failed: {error}",
    }


def _clear_result() -> dict:
    result = _fail("")
    result["success"] = True
    result["op"] = "clear"
    result["past_action_summary"] = "flaky_detector: cleared"
    return result


def _decode_runs(raw, max_runs: int) -> tuple[list[dict], bool]:
    if raw in (None, "", []):
        raise ValueError("no runs: pass a list of test_report-shaped runs")
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except Exception as e:
            raise ValueError(f"invalid runs JSON: {e}")
    elif isinstance(raw, (list, tuple)):
        data = list(raw)
    else:
        raise ValueError("runs must be a list or a JSON string")
    if not isinstance(data, list) or not data:
        raise ValueError("runs must be a non-empty list")
    truncated = len(data) > max_runs
    runs: list[dict] = []
    for i, item in enumerate(data[:max_runs]):
        if not isinstance(item, dict):
            raise ValueError(f"run {i} must be an object")
        runs.append(item)
    return runs, truncated


def _status_from_failure(failure: dict, max_chars: int) -> tuple[str, dict]:
    reason, r_cap = _cap(failure.get("reason"), max_chars)
    snippet, s_cap = _cap(failure.get("snippet"), max_chars)
    status = "error" if _ERROR_HINT.search(reason) else "fail"
    return status, {"status": status, "reason": reason, "snippet": snippet,
                    "capped": r_cap or s_cap}


def _run_statuses(run: dict, max_chars: int) -> tuple[dict, dict, bool, bool]:
    """Return (status_map, failure_details, has_observations, char_capped).

    Observations give explicit per-test status for ALL tests in the run. When
    they are absent, only names present in failures[] get a status (fail/error);
    an absent name stays "unknown" and is never counted as a pass.
    """
    status_map: dict[str, str] = {}
    details: dict[str, dict] = {}
    capped = False

    observations = run.get("observations")
    has_obs = isinstance(observations, list) and len(observations) > 0
    if has_obs:
        for obs in observations:
            if not isinstance(obs, dict):
                continue
            raw_name = str(obs.get("name") or "")
            name, n_cap = _cap(raw_name.strip(), max_chars)
            status = str(obs.get("status") or "").strip().lower()
            if not name or status not in ("pass", "fail", "error"):
                continue
            capped = capped or n_cap
            status_map[name] = status

    failures = run.get("failures")
    if isinstance(failures, list):
        for f in failures:
            if not isinstance(f, dict):
                continue
            raw_name = str(f.get("name") or "")
            name, n_cap = _cap(raw_name.strip(), max_chars)
            if not name:
                continue
            status, detail = _status_from_failure(f, max_chars)
            capped = capped or n_cap or detail.pop("capped")
            details[name] = detail
            if not has_obs:
                status_map[name] = status
    return status_map, details, has_obs, capped


def _build_history(runs: list[dict], max_chars: int, max_tests: int):
    """Return (histories, partial, char_capped, tests_capped).

    histories maps a capped test name to:
      entries: ordered list of (run_index, status)
      details: failure details (reason/snippet) seen for this test
    """
    histories: "OrderedDict[str, dict]" = OrderedDict()
    partial = False
    char_capped = False
    tests_capped = False
    for ridx, run in enumerate(runs):
        status_map, details, has_obs, capped = _run_statuses(run, max_chars)
        char_capped = char_capped or capped
        if not has_obs:
            partial = True
        for name, status in status_map.items():
            history = histories.get(name)
            if history is None:
                if len(histories) >= max_tests:
                    tests_capped = True
                    continue
                history = {"entries": [], "details": []}
                histories[name] = history
            history["entries"].append((ridx, status))
            if name in details:
                history["details"].append(details[name])
    return histories, partial, char_capped, tests_capped


def _arrow(values) -> str:
    compressed: list[str] = []
    for value in values:
        if not compressed or compressed[-1] != value:
            compressed.append(value)
    return "→".join(compressed)


def _flip_count(values) -> int:
    return sum(1 for a, b in zip(values, values[1:]) if (a == "pass") != (b == "pass"))


def _classify(history: dict, min_flips: int, latest_run_idx: int) -> tuple[str, str]:
    entries = history["entries"]
    values = [s for _, s in entries]
    n = len(values)
    pass_count = values.count("pass")
    fail_count = values.count("fail")
    error_count = values.count("error")
    flips = _flip_count(values)
    latest_status = values[-1] if values else ""
    fail_runs = [ri for ri, s in entries if s in _FAILING]
    first_fail_run = fail_runs[0] if fail_runs else None

    if n >= 2 and pass_count == 0 and fail_count >= 1 and error_count >= 1:
        return "intermittent_error", "fail/error oscillation, never passed"
    if n >= 2 and pass_count == 0 and (fail_count + error_count) >= 1:
        return "deterministic_fail", f"failed in all {n} appearances"
    # A test whose FIRST failure is in the latest run is a fresh regression from
    # the current diff, not flakiness — even if it crossed pass->fail once.
    if latest_status in _FAILING and first_fail_run == latest_run_idx:
        return "new_fail", f"first failed in latest run r{latest_run_idx + 1}"
    if flips >= min_flips:
        return "flaky", f"{_arrow(values)}, {flips} flips"
    if n >= 2 and pass_count == n:
        return "stable_pass", f"passed in all {n} appearances"
    return "single_run", (f"seen once in r{entries[-1][0] + 1}" if entries else "no observations")


def _file_from_name(name: str) -> str:
    """Extract a plausible test file path from a pytest-style test name."""
    if "::" in name:
        name = name.split("::", 1)[0]
    name = name.strip()
    if name.endswith(".py") or ".py:" in name:
        return name
    return ""


def _json_hint(obj: dict, max_chars: int) -> str:
    return _cap(json.dumps(obj, ensure_ascii=False), max_chars)[0]


def _build_result(params: dict, cfg: dict) -> dict:
    min_flips = _coerce_int(params.get("min_flips", cfg.get("min_flips", 1)), 1, 1, 8)
    rerun_count = _coerce_int(params.get("rerun_count", cfg.get("rerun_count", 3)), 3, 1, 20)
    max_runs = _coerce_int(params.get("max_runs", cfg.get("max_runs", 12)), 12, 1, _MAX_RUNS)
    max_tests = _coerce_int(params.get("max_tests", cfg.get("max_tests", 30)), 30, 1, _MAX_TESTS)
    max_rows = _coerce_int(params.get("max_rows", cfg.get("max_rows", 30)), 30, 1, _MAX_ROWS)
    max_chars = _coerce_int(params.get("max_chars", cfg.get("max_chars", 240)), 240, 1, _MAX_CHARS)

    runs, runs_trunc = _decode_runs(params.get("runs"), max_runs)
    histories, partial, char_capped, tests_capped = _build_history(runs, max_chars, max_tests)
    latest_idx = len(runs) - 1

    counts = _empty_counts()
    buckets: dict[str, list[str]] = {k: [] for k in _VERDICT_PRIORITY}
    rows: list[dict] = []
    for name, history in histories.items():
        verdict, reason = _classify(history, min_flips, latest_idx)
        reason, r_cap = _cap(reason, max_chars)
        char_capped = char_capped or r_cap
        values = [s for _, s in history["entries"]]
        counts[verdict] += 1
        buckets[verdict].append(name)
        rows.append({
            "name": name,
            "status": verdict,
            "appearances": len(values),
            "pass_count": values.count("pass"),
            "fail_count": values.count("fail"),
            "error_count": values.count("error"),
            "flips": _flip_count(values),
            "reason": reason,
        })

    rows.sort(key=lambda row: (_VERDICT_PRIORITY[row["status"]], row["name"]))
    rows_trunc = len(rows) > max_rows
    rows = rows[:max_rows]
    for key in buckets:
        buckets[key] = buckets[key][:max_rows]

    # The latest run is clean only when ok=true (or all its observed statuses
    # pass) AND no flaky / deterministic / new failure is known anywhere.
    latest_run = runs[-1]
    latest_map, _, _, _ = _run_statuses(latest_run, max_chars)
    latest_all_pass = bool(latest_map) and all(s == "pass" for s in latest_map.values())
    clean_latest = bool(latest_run.get("ok")) or latest_all_pass
    no_bad = not (buckets["flaky"] or buckets["deterministic_fail"] or buckets["new_fail"])
    trustworthy = bool(runs) and clean_latest and no_bad

    rerun_hint = ""
    if buckets["flaky"]:
        names = ", ".join(buckets["flaky"][:5])
        rerun_hint = _cap(
            f"Re-run {names} {rerun_count} times before trusting the green.",
            max_chars * 2,
        )[0]

    paths: list[str] = []
    for bucket in ("flaky", "new_fail"):
        for name in buckets[bucket][:max_rows]:
            path = _file_from_name(name)
            if path and path not in paths:
                paths.append(path)
    paths = paths[:max_rows]
    select_params = _json_hint({"op": "map", "paths": paths}, max_chars * 2)

    diagnose_params = ""
    if buckets["deterministic_fail"]:
        target = buckets["deterministic_fail"][0]
        detail = next(iter(histories[target]["details"]), None) or {}
        message = detail.get("reason") or next(
            (r["reason"] for r in rows if r["name"] == target), "assertion failure",
        )
        # Failure snippets are often a single indented source line; strip the
        # leading indent so diagnose (repro mode) can parse the pasted source standalone.
        source = detail.get("snippet", "").strip()
        # diagnose repro mode needs an exception_type and a line for its synthetic
        # frame; recover the type from a "ValueError: ..." reason when possible.
        match = re.match(r"\s*([A-Za-z_]\w*(?:Error|Exception))\b", message)
        exc_type = match.group(1) if match else "AssertionError"
        diagnose_params = _json_hint(
            {
                "mode": "repro",
                "exception_type": exc_type,
                "message": message,
                "source": source,
                "line": 1,
            },
            max_chars * 3,
        )

    change_hint = ""
    if buckets["new_fail"]:
        names = ", ".join(buckets["new_fail"][:5])
        change_hint = _cap(
            f"New failure ({names}) — inspect the current diff (git diff) / "
            "change_impact before diagnosing.",
            max_chars * 2,
        )[0]

    truncated = bool(runs_trunc or tests_capped or rows_trunc or char_capped)
    return {
        "success": True,
        "op": "analyze",
        "run_count": len(runs),
        "test_count": len(histories),
        "partial": partial,
        "tests": rows,
        "counts": counts,
        "flaky": buckets["flaky"],
        "deterministic_fail": buckets["deterministic_fail"],
        "new_fail": buckets["new_fail"],
        "intermittent_error": buckets["intermittent_error"],
        "stable_pass": buckets["stable_pass"],
        "single_run": buckets["single_run"],
        "trustworthy_run": trustworthy,
        "rerun_hint": rerun_hint,
        "select_params": select_params,
        "diagnose_params": diagnose_params,
        "change_hint": change_hint,
        "truncated": truncated,
        "past_action_summary": (
            f"flaky_detector: runs={len(runs)} tests={len(histories)} "
            f"flaky={counts['flaky']} new={counts['new_fail']} "
            f"trustworthy={str(trustworthy).lower()}"
            + (" (partial)" if partial else "")
            + (" (truncated)" if truncated else "")
        ),
    }


def generate_flaky_detector_interface(
    params: dict, tab_label: Optional[str] = None, result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    def success_lines(res: dict):
        counts = res.get("counts", {})
        lines = [
            f"  Runs: {res.get('run_count', 0)}  Tests: {res.get('test_count', 0)}  "
            f"Trustworthy: {'yes' if res.get('trustworthy_run') else 'no'}",
            f"  flaky={counts.get('flaky', 0)} deterministic={counts.get('deterministic_fail', 0)} "
            f"new={counts.get('new_fail', 0)} stable={counts.get('stable_pass', 0)}",
        ]
        if res.get("partial"):
            lines.append("  (partial: failures-only runs — no inferred passes)")
        for row in res.get("tests", [])[:8]:
            mark = _MARKS.get(row.get("status", ""), ".")
            lines.append(
                f"  {mark} {row.get('name', '')} — {row.get('status', '')} "
                f"({row.get('reason', '')})"
            )
        hint = (
            res.get("rerun_hint") or res.get("change_hint")
            or res.get("diagnose_params") or res.get("select_params")
        )
        if hint:
            lines.append(f"  Next: {hint[:200]}")
        if res.get("truncated"):
            lines.append("  (capped: runs/tests/rows/chars)")
        return lines

    interface = build_interface(
        _APP_ID,
        tab_label,
        [],
        result,
        success_lines,
        'Not executed yet. Execute with {"op":"analyze","runs":[{...}, {...}]}.',
    )
    capped, _, _, _ = truncate_lines(
        interface, max_lines=_INTERFACE_MAX_LINES, max_chars=_INTERFACE_MAX_CHARS,
    )
    return capped


class FlakyDetectorHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_flaky_detector_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        op = str(params.get("op") or "analyze").strip().lower()
        if op == "clear":
            result = _clear_result()
        elif op == "analyze":
            try:
                result = _build_result(params, cfg)
            except Exception as e:
                result = _fail(str(e))
        else:
            result = _fail(f"unknown op: {op}")

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [
                {
                    "app_id": _APP_ID,
                    "tab_label": tab_label,
                    "params": {"result": stored, "agent_id": params.get("agent_id", "")},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"flaky_detector failed: {result.get('error', 'unknown error')}"
        counts = result.get("counts", {})
        return (
            f"flaky_detector: {result.get('op', 'analyze')} -> "
            f"runs={result.get('run_count', 0)} tests={result.get('test_count', 0)} "
            f"flaky={counts.get('flaky', 0)} "
            f"trustworthy={str(result.get('trustworthy_run', False)).lower()}"
        )
