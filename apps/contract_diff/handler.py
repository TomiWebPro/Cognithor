"""Read-only, deterministic app I/O contract differ for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
Paste a baseline shape (e.g. a contract_ledger record's produces) and an
observed shape (the current params/result keys), and get added/removed/retyped/
renamed findings, a breaking flag with severity, a compatible score and
ready-to-paste param_bridge / plan_dryrun fixes. The last summary is echoed into
this app's own tab via _update_tabs; no process-global state (issue #115). No I/O,
no execution, no mutation of another tab.
"""
from __future__ import annotations

import difflib
import json
import math
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_KEYS = 80
_HARD_MAX_KEYS = 200
_DEFAULT_MAX_ROWS = 24
_HARD_MAX_ROWS = 100
_DEFAULT_MAX_CHARS = 240
_HARD_MAX_CHARS = 1000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_DEFAULT_RENAME = 0.8
_INTERFACE_LINES = 50
_VALID_OPS = ("diff", "clear")
_VALID_SIDES = frozenset({"produces", "accepts", "both"})
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_FOLD_RE = re.compile(r"[^a-z0-9]+")
_BRIDGE_TYPES = {
    "string": "str",
    "integer": "int",
    "number": "float",
    "boolean": "bool",
    "list": "list",
    "object": "json",
    "null": "str",
}
# Common field renames are not lexically similar (body->text), so a small
# deterministic synonym map complements SequenceMatcher on folded key names.
_SYNONYM_GROUPS = (
    {"body", "text", "content", "value"},
    {"status", "code", "state"},
    {"url", "link", "href", "uri"},
    {"name", "title", "label"},
    {"id", "key", "identifier"},
    {"rows", "results", "items"},
    {"message", "msg"},
)


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean_str(value, max_chars: int = 200) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text.strip()


def _json_line(obj, max_chars: int) -> str:
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(obj)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text


def _capped_value(value, max_chars: int):
    """Return (JSON-safe char-capped scalar, was_truncated)."""
    if value is None or isinstance(value, bool):
        return value, False
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
            return _clean_str(str(value), max_chars), True
        return value, False
    if isinstance(value, str):
        text = value.replace("\r\n", "\n").replace("\r", "\n")
        out, was, _ = truncate_text(text, max_chars=max_chars, marker="...")
        return out, was or out != text
    return _json_line(value, max_chars), True


def _infer_type(value) -> str:
    if isinstance(value, bool):  # bool before int (subclass)
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "object"
    return "null"


def _cmp_type(display: str, strict: bool) -> str:
    """Coarsen types when strict_types=false so int/float and list/object are soft."""
    if not strict:
        if display in ("integer", "number"):
            return "number"
        if display in ("list", "object"):
            return "collection"
    return display


def _fold(name: str) -> str:
    return _FOLD_RE.sub("", str(name).lower())


def _name_similarity(a: str, b: str) -> float:
    fa, fb = _fold(a), _fold(b)
    score = difflib.SequenceMatcher(None, fa, fb).ratio()
    for group in _SYNONYM_GROUPS:
        if fa in group and fb in group:
            return max(score, 0.9)
    return score


def _parse_shape(raw, max_keys: int, max_chars: int):
    """Return (shape, ok, truncated). shape maps key -> {sample, type, repr}."""
    if isinstance(raw, str):
        if not raw.strip():
            return {}, False, False
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return {}, False, False
    if not isinstance(raw, dict):
        return {}, False, False
    truncated = len(raw) > max_keys
    shape = {}
    for key in list(raw)[:max_keys]:
        name = _clean_str(key, 64)
        if not name:
            truncated = True
            continue
        value = raw[key]
        sample, was = _capped_value(value, max_chars)
        truncated = truncated or was
        try:
            exact = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        except (TypeError, ValueError):
            exact = str(value)
        exact, was, _ = truncate_text(exact, max_chars=max_chars, marker="...")
        truncated = truncated or was
        shape[name] = {"sample": sample, "type": _infer_type(value), "repr": exact}
    return shape, True, truncated


def execute_contract_diff(
    *,
    baseline_json=None,
    observed_json=None,
    op="diff",
    side="both",
    infer_types=True,
    strict_types=False,
    rename_similarity=_DEFAULT_RENAME,
    app_id="",
    max_keys=_DEFAULT_MAX_KEYS,
    max_rows=_DEFAULT_MAX_ROWS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_keys = _clamp_int(max_keys, _DEFAULT_MAX_KEYS, 1, _HARD_MAX_KEYS)
    max_rows = _clamp_int(max_rows, _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    op = op if op in _VALID_OPS else "diff"
    side = side if side in _VALID_SIDES else "both"
    infer_types = bool(infer_types)
    strict_types = bool(strict_types)
    app_id = _clean_str(app_id, 64)
    agent_id = _clean_str(agent_id, 64)
    truncated = False

    def done(ok, err="", **extra):
        score = extra.get("compatible_score", 100 if ok else 0)
        result = {
            "success": ok,
            "op": op,
            "baseline_keys": extra.get("baseline_keys", 0),
            "observed_keys": extra.get("observed_keys", 0),
            "breaking_count": extra.get("breaking_count", 0),
            "breaking": extra.get("breaking", False),
            "compatible_score": score,
            "added": extra.get("added", []),
            "removed": extra.get("removed", []),
            "retyped": extra.get("retyped", []),
            "renamed": extra.get("renamed", []),
            "bridge_params": extra.get("bridge_params", {}),
            "dryrun_params": extra.get("dryrun_params", {}),
            "focus_hint": extra.get("focus_hint", ""),
            "truncated": truncated,
            "error": err,
            "agent_id": agent_id,
            "past_action_summary": (
                f"contract_diff: breaking={extra.get('breaking_count', 0)} "
                f"compatible={score}% "
                f"added={len(extra.get('added', []))} removed={len(extra.get('removed', []))}"
            ) if ok else f"contract_diff failed: {err}",
        }
        return result

    if op == "clear":
        return done(True)

    try:
        threshold = float(rename_similarity)
        if math.isnan(threshold) or math.isinf(threshold) or threshold < 0 or threshold > 1:
            return done(False, "rename_similarity must be a number in [0, 1].")
    except (TypeError, ValueError):
        return done(False, "rename_similarity must be a number in [0, 1].")

    baseline, b_ok, b_trunc = _parse_shape(baseline_json, max_keys, max_chars)
    observed, o_ok, o_trunc = _parse_shape(observed_json, max_keys, max_chars)
    truncated = truncated or b_trunc or o_trunc
    if not b_ok:
        return done(False, "baseline_json must be a JSON object mapping keys to sample values.")
    if not o_ok:
        return done(False, "observed_json must be a JSON object mapping keys to sample values.")
    if not baseline:
        return done(False, "baseline_json has no keys.")
    if not observed:
        return done(False, "observed_json has no keys.")

    deadline = time.monotonic() + timeout_seconds
    b_keys = set(baseline)
    o_keys = set(observed)
    common = [k for k in baseline if k in o_keys]
    removed_keys = [k for k in baseline if k not in o_keys]
    added_keys = [k for k in observed if k not in b_keys]

    # Suggest renames from removed x added pairs (folded-name similarity).
    pairs = []
    for r in removed_keys:
        for a in added_keys:
            if time.monotonic() > deadline:
                truncated = True
                break
            sim = _name_similarity(r, a)
            if sim >= threshold:
                pairs.append((sim, r, a))
    pairs.sort(key=lambda t: (-t[0], t[1], t[2]))
    renamed = []
    used_removed, used_added = set(), set()
    for sim, r, a in pairs:
        if r in used_removed or a in used_added:
            continue
        used_removed.add(r)
        used_added.add(a)
        renamed.append({"from_key": r, "to_key": a, "similarity": round(sim, 2)})
        if len(renamed) >= max_rows:
            truncated = truncated or len(pairs) > max_rows
            break
    if len(renamed) > max_rows:
        truncated = True
        renamed = renamed[:max_rows]
    removed_keys = [k for k in removed_keys if k not in used_removed]
    added_keys = [k for k in added_keys if k not in used_added]

    # Common keys whose type (or exact sample, when infer_types=false) changed.
    retyped = []
    for k in common:
        if time.monotonic() > deadline:
            truncated = True
            break
        b = baseline[k]
        o = observed[k]
        if infer_types:
            before_type = b["type"]
            after_type = o["type"]
            changed = _cmp_type(before_type, strict_types) != _cmp_type(after_type, strict_types)
        else:
            before_type = b["repr"]
            after_type = o["repr"]
            changed = before_type != after_type
        if changed:
            retyped.append({
                "key": k,
                "before_type": before_type,
                "after_type": after_type,
                "reason": "type changed; {{label.%s}} tokens may need coercion" % k,
            })

    produces_side = side in ("produces", "both")
    accepts_side = side in ("accepts", "both")
    removed = [{
        "key": k,
        "sample": baseline[k]["sample"],
        "type": baseline[k]["type"],
        "reason": "no longer produced; {{label.%s}} tokens break" % k,
    } for k in removed_keys]
    added = [{
        "key": k,
        "sample": observed[k]["sample"],
        "type": observed[k]["type"],
    } for k in added_keys]

    for section in (removed, added, retyped):
        if len(section) > max_rows:
            truncated = True
            del section[max_rows:]

    breaking_count = (
        (len(removed) if produces_side else 0)
        + (len(retyped) if produces_side else 0)
        + (len(added) if accepts_side else 0)
        + (len(renamed) if (produces_side or accepts_side) else 0)
    )
    breaking = breaking_count > 0
    still_ok = [k for k in common if k not in {row["key"] for row in retyped}]
    compatible_score = round(100.0 * len(still_ok) / len(baseline))

    bridge_params = {}
    dryrun_params = {}
    focus_hint = ""
    if breaking:
        rules = []
        for row in renamed:
            to_type = observed.get(row["to_key"], {}).get("type", "string")
            rules.append({"target": row["from_key"], "source_path": row["to_key"],
                          "type": _BRIDGE_TYPES.get(to_type, "str")})
        for row in retyped:
            rules.append({"target": row["key"], "source_path": row["key"],
                          "type": _BRIDGE_TYPES.get(row["after_type"], "str")})
        for row in removed:
            rules.append({"target": row["key"], "source_path": row["key"],
                          "type": _BRIDGE_TYPES.get(row["type"], "str"),
                          "required": False})
        source_shape = {k: observed[k]["sample"] for k in observed}
        bridge_params = {
            "source_json": _json_line(source_shape, max_chars * 40),
            "mapping_json": _json_line(rules[:max_rows], max_chars * 40),
        }
        samples = {}
        produces = {}
        for old_key in baseline:
            new_key = old_key
            for row in renamed:
                if row["from_key"] == old_key:
                    new_key = row["to_key"]
                    break
            src = observed.get(new_key) or baseline.get(old_key)
            samples[old_key] = src["sample"]
            produces[old_key] = src["type"]
        dryrun_params = {
            "samples_json": _json_line(samples, max_chars * 40),
            "produces_json": _json_line(produces, max_chars * 40),
        }
        if app_id:
            focus_hint = _json_line({
                "app_id": "code_grep",
                "action": {"query": app_id, "path": "apps/%s" % app_id},
            }, max_chars * 4)

    return done(
        True,
        baseline_keys=len(baseline),
        observed_keys=len(observed),
        breaking_count=breaking_count,
        breaking=breaking,
        compatible_score=compatible_score,
        added=added,
        removed=removed,
        retyped=retyped,
        renamed=renamed,
        bridge_params=bridge_params,
        dryrun_params=dryrun_params,
        focus_hint=focus_hint,
    )


def generate_contract_diff_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")
    res = result if isinstance(result, dict) else {}
    agent = _clean_str(params.get("agent_id") or res.get("agent_id"), 64)
    request_lines = []
    if agent:
        request_lines.append(f"  Agent: {agent}")
    if params.get("op") or res.get("op"):
        request_lines.append(f"  Op: {_clean_str(params.get('op') or res.get('op'), 32)}")

    def success_lines(r: dict):
        lines = [
            f"  Baseline: {r.get('baseline_keys', 0)}  Observed: {r.get('observed_keys', 0)}  "
            f"Breaking: {r.get('breaking_count', 0)}  Compatible: {r.get('compatible_score', 0)}%",
        ]
        for row in r.get("removed", [])[:10]:
            if isinstance(row, dict):
                lines.append(f"  removed: {row.get('key')} ({row.get('type')})")
        for row in r.get("retyped", [])[:10]:
            if isinstance(row, dict):
                lines.append(f"  retyped: {row.get('key')} {row.get('before_type')}->{row.get('after_type')}")
        for row in r.get("renamed", [])[:10]:
            if isinstance(row, dict):
                lines.append(f"  renamed: {row.get('from_key')}->{row.get('to_key')} ({row.get('similarity')})")
        for row in r.get("added", [])[:10]:
            if isinstance(row, dict):
                lines.append(f"  added: {row.get('key')} ({row.get('type')})")
        if r.get("bridge_params"):
            lines.append(f"  Bridge: {_json_line(r['bridge_params'], 400)}")
        if r.get("dryrun_params"):
            lines.append(f"  Dryrun: {_json_line(r['dryrun_params'], 400)}")
        if r.get("focus_hint"):
            lines.append(f"  Focus: {r['focus_hint']}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "contract_diff",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"baseline_json":"{\\"success\\":true,\\"status\\":200,\\"body\\":\\"hi\\"}","observed_json":"{\\"success\\":true,\\"body\\":\\"hi\\"}"}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class ContractDiffHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_contract_diff_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "contract_diff") or {}
            except Exception:
                config = {}

        result = execute_contract_diff(
            baseline_json=params.get("baseline_json"),
            observed_json=params.get("observed_json"),
            op=params.get("op", "diff") or "diff",
            side=params.get("side", config.get("side", "both")),
            infer_types=params.get("infer_types", True),
            strict_types=params.get("strict_types", config.get("strict_types", False)),
            rename_similarity=params.get("rename_similarity", config.get("rename_similarity", _DEFAULT_RENAME)),
            app_id=params.get("app_id", "") or "",
            max_keys=params.get("max_keys", config.get("max_keys", _DEFAULT_MAX_KEYS)),
            max_rows=params.get("max_rows", _DEFAULT_MAX_ROWS),
            max_chars=params.get("max_chars", _DEFAULT_MAX_CHARS),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": "contract_diff",
                "tab_label": tab_label,
                "params": {"result": stored, "agent_id": agent_id},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "contract_diff ran"
        return f"contract_diff failed: {result.get('error', 'unknown error')}"
