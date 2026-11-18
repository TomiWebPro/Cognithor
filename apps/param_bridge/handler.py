"""Read-only, deterministic output-to-params adapter for composed runs.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
Paste a source JSON object and a capped list of mapping rules; each dotted
source path is resolved, a bounded type coercion is applied, defaults fill
missing fields, and the assembled params + a ready-to-paste params_json are
emitted with coerced/missing lists, issues and a valid flag. The last mapping
is echoed into this app's own tab via _update_tabs (issue #115: no global).
No I/O, no execution, no mutation of another tab, no eval (dotted lookup only).
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MAX_FIELDS = 30
_HARD_MAX_FIELDS = 60
_DEFAULT_MAX_DEPTH = 5
_HARD_MAX_DEPTH = 8
_DEFAULT_MAX_CHARS = 300
_HARD_MAX_CHARS = 1000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("map", "clear")
_VALID_TYPES = frozenset({"int", "float", "bool", "str", "json", "list"})
_TRUE_WORDS = frozenset({"true", "1", "yes", "y", "on"})
_FALSE_WORDS = frozenset({"false", "0", "no", "n", "off", ""})
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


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


def _capped_value(value, max_chars: int, _depth: int = 0):
    """Return (JSON-safe char-capped value, was_truncated).

    Structured values keep their shape (so params_json stays pasteable); only
    leaves are char-capped and containers are item/depth-capped. An overlong
    structure falls back to a capped JSON string.
    """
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
    if _depth < 6 and isinstance(value, (list, dict)):
        truncated = False
        if isinstance(value, list):
            truncated = len(value) > 50
            kept = []
            for item in value[:50]:
                capped, was = _capped_value(item, max_chars, _depth + 1)
                kept.append(capped)
                truncated = truncated or was
            out = kept
        else:
            keys = list(value)[:50]
            truncated = truncated or len(value) > 50
            out = {}
            for key in keys:
                name = _clean_str(key, 64)
                capped, was = _capped_value(value[key], max_chars, _depth + 1)
                out[name] = capped
                truncated = truncated or was
        try:
            serialized = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError):
            return _json_line(value, max_chars), True
        if len(serialized) > max_chars * 4:
            return _json_line(out, max_chars), True
        return out, truncated
    return _json_line(value, max_chars), True


def _parse_source(raw):
    """Return (source_dict, ok). Accepts a dict or a JSON object string."""
    if isinstance(raw, dict):
        return dict(raw), True
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return {}, False
        return (dict(parsed), True) if isinstance(parsed, dict) else ({}, False)
    return {}, False


def _parse_mapping(raw):
    """Return (rules_list, ok). Accepts a list or a JSON list string."""
    if isinstance(raw, list):
        return list(raw), True
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return [], False
        return (list(parsed), True) if isinstance(parsed, list) else ([], False)
    return [], False


def _parse_state(raw):
    """Parse a bridge_state seed into {source, mapping}."""
    if isinstance(raw, str):
        if not raw.strip():
            return {}
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return {}
    return raw if isinstance(raw, dict) else {}


def _resolve_path(source: dict, path: str, max_depth: int):
    """Resolve a dotted key/index path. Return (found, value, too_deep)."""
    parts = [p.strip() for p in str(path or "").split(".")]
    if not parts or any(not p for p in parts):
        return False, None, False
    if len(parts) > max_depth:
        return False, None, True
    node = source
    for part in parts:
        if isinstance(node, dict):
            if part not in node:
                return False, None, False
            node = node[part]
        elif isinstance(node, list):
            try:
                idx = int(part)
            except (TypeError, ValueError):
                return False, None, False
            if idx < 0 or idx >= len(node):
                return False, None, False
            node = node[idx]
        else:
            return False, None, False
    return True, node, False


def _coerce(value, ctype: str):
    """Return (ok, changed_type, coerced_value) for a found value."""
    try:
        if ctype == "int":
            if isinstance(value, bool):
                return True, True, int(value)
            if isinstance(value, int):
                return True, False, value
            if isinstance(value, float) and value == int(value):
                return True, True, int(value)
            if isinstance(value, str):
                return True, True, int(value.strip(), 10)
            return False, False, None
        if ctype == "float":
            if isinstance(value, bool):
                return True, True, float(value)
            if isinstance(value, float):
                return True, False, value
            if isinstance(value, int):
                return True, True, float(value)
            if isinstance(value, str):
                return True, True, float(value.strip())
            return False, False, None
        if ctype == "bool":
            if isinstance(value, bool):
                return True, False, value
            if isinstance(value, (int, float)) and value in (0, 1):
                return True, True, bool(value)
            if isinstance(value, str):
                low = value.strip().lower()
                if low in _TRUE_WORDS:
                    return True, True, True
                if low in _FALSE_WORDS:
                    return True, True, False
            return False, False, None
        if ctype == "str":
            if isinstance(value, str):
                return True, False, value
            return True, True, str(value)
        if ctype == "json":
            if isinstance(value, str):
                return True, True, json.loads(value)
            if isinstance(value, (dict, list)):
                return True, False, value
            return True, False, value
        if ctype == "list":
            if isinstance(value, list):
                return True, False, value
            if isinstance(value, str):
                try:
                    parsed = json.loads(value)
                except (ValueError, TypeError):
                    return True, True, [value]
                if isinstance(parsed, list):
                    return True, True, parsed
                return True, True, [parsed]
            return True, True, [value]
    except (ValueError, TypeError, OverflowError):
        return False, False, None
    return False, False, None


def execute_param_bridge(
    *,
    source_json=None,
    mapping_json=None,
    bridge_state=None,
    op="map",
    strict=False,
    max_fields=_DEFAULT_MAX_FIELDS,
    max_depth=_DEFAULT_MAX_DEPTH,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_fields = _clamp_int(max_fields, _DEFAULT_MAX_FIELDS, 1, _HARD_MAX_FIELDS)
    max_depth = _clamp_int(max_depth, _DEFAULT_MAX_DEPTH, 1, _HARD_MAX_DEPTH)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    strict = bool(strict)
    agent_id = _clean_str(agent_id, 64)
    op = op if op in _VALID_OPS else ""
    truncated = False

    def done(ok, err="", **extra):
        params = extra.get("params", {})
        state = extra.get("bridge_state", "")
        return {
            "success": ok,
            "op": op or "map",
            "mapped_count": extra.get("mapped_count", 0),
            "params": params,
            "params_json": extra.get("params_json", ""),
            "coerced": extra.get("coerced", []),
            "missing": extra.get("missing", []),
            "issues": extra.get("issues", []),
            "valid": extra.get("valid", False),
            "bridge_state": state,
            "truncated": truncated,
            "error": err,
            "agent_id": agent_id,
            "past_action_summary": (
                f"param_bridge: mapped={extra.get('mapped_count', 0)} "
                f"valid={'yes' if extra.get('valid') else 'no'} "
                f"missing={len(extra.get('missing', []))} coerced={len(extra.get('coerced', []))}"
            ) if ok else f"param_bridge failed: {err}",
        }

    if not op:
        return done(False, "Unknown op; use map|clear.")
    if op == "clear":
        return done(True, params={}, params_json="{}", valid=True, bridge_state="{}")

    seed = _parse_state(bridge_state)
    source_raw = source_json if source_json not in (None, "") else seed.get("source")
    mapping_raw = mapping_json if mapping_json not in (None, "") else seed.get("mapping")

    source, src_ok = _parse_source(source_raw)
    if not src_ok:
        return done(False, "source_json must be a JSON object (or a bridge_state seed with 'source').")
    rules, rules_ok = _parse_mapping(mapping_raw)
    if not rules_ok:
        return done(False, "mapping_json must be a JSON list (or a bridge_state seed with 'mapping').")
    if not rules:
        return done(False, "mapping_json has no rules.")
    if len(rules) > max_fields:
        truncated = True
        rules = rules[:max_fields]

    # Validate all rules before mapping so a bad rule is always a clean error.
    for rule in rules:
        if not isinstance(rule, dict):
            return done(False, "Each mapping rule must be a JSON object.")
        target = _clean_str(rule.get("target"), 80)
        if not target:
            return done(False, "Each mapping rule needs a non-empty 'target'.")
        ctype = rule.get("type")
        if ctype not in (None, "") and ctype not in _VALID_TYPES:
            return done(False, "Unknown coercion type %r; use int|float|bool|str|json|list." % ctype)
        path = str(rule.get("source_path") or "")
        if len([p for p in path.split(".") if p.strip()]) > max_depth:
            return done(False, "source_path exceeds max_depth (%d segments)." % max_depth)

    deadline = time.monotonic() + timeout_seconds
    params: dict = {}
    coerced: list = []
    missing: list = []
    issues: list = []
    valid = True

    for rule in rules:
        if time.monotonic() > deadline:
            truncated = True
            break
        target = _clean_str(rule.get("target"), 80)
        ctype = rule.get("type") or None
        path = str(rule.get("source_path") or "")
        required = bool(rule.get("required", False))
        found, value, too_deep = _resolve_path(source, path, max_depth)
        if too_deep:
            truncated = True

        if not found:
            missing.append(target)
            if "default" in rule:
                capped, was = _capped_value(rule.get("default"), max_chars)
                truncated = truncated or was
                params[target] = capped
                continue
            if required:
                valid = False
                issues.append({"target": target, "reason": "missing source path %s" % path})
                if strict:
                    return done(False, "Required target %s missing source path %s." % (target, path))
            continue

        if ctype:
            ok, changed, new_value = _coerce(value, ctype)
            if not ok:
                issues.append({"target": target, "reason": "uncoercible value for %s" % ctype})
                if required:
                    valid = False
                    if strict:
                        return done(False, "Required target %s has an uncoercible value." % target)
                capped, was = _capped_value(value, max_chars)
                truncated = truncated or was
                params[target] = capped
                continue
            value = new_value
            if changed:
                coerced.append(target)
        capped, was = _capped_value(value, max_chars)
        truncated = truncated or was
        params[target] = capped

    if len(issues) > max_fields:
        truncated = True
        issues = issues[:max_fields]
    params_json = _json_line(params, max_chars * 20)
    state = _json_line({"source": source, "mapping": rules}, _HARD_MAX_CHARS * 6)
    return done(
        True,
        params=params,
        params_json=params_json,
        coerced=coerced,
        missing=missing,
        issues=issues,
        valid=valid,
        mapped_count=len(params),
        bridge_state=state,
    )


def generate_param_bridge_interface(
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
            f"  Mapped: {r.get('mapped_count', 0)}  Valid: {'yes' if r.get('valid') else 'no'}  "
            f"Missing: {len(r.get('missing', []))}  Coerced: {len(r.get('coerced', []))}",
        ]
        params_obj = r.get("params") if isinstance(r.get("params"), dict) else {}
        coerced = set(r.get("coerced", []))
        for target, value in list(params_obj.items())[:20]:
            mark = "*" if target in coerced else " "
            lines.append(f"  {mark} {target} = {_json_line(value, 120)}")
        for target in r.get("missing", [])[:8]:
            lines.append(f"  missing: {target}")
        for row in r.get("issues", [])[:8]:
            if isinstance(row, dict):
                lines.append(f"  issue: {row.get('target')} — {row.get('reason')}")
        if r.get("params_json"):
            lines.append(f"  Params: {r['params_json']}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "param_bridge",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"source_json":"{\\"a\\":{\\"b\\":\\"5\\"},\\"flag\\":\\"true\\"}","mapping_json":"[{\\"target\\":\\"count\\",\\"source_path\\":\\"a.b\\",\\"type\\":\\"int\\",\\"required\\":true},{\\"target\\":\\"enabled\\",\\"source_path\\":\\"flag\\",\\"type\\":\\"bool\\"}]"}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class ParamBridgeHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_param_bridge_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "param_bridge") or {}
            except Exception:
                config = {}

        result = execute_param_bridge(
            source_json=params.get("source_json"),
            mapping_json=params.get("mapping_json"),
            bridge_state=params.get("bridge_state"),
            op=params.get("op", "map") or "map",
            strict=params.get("strict", config.get("strict", False)),
            max_fields=params.get("max_fields", config.get("max_fields", _DEFAULT_MAX_FIELDS)),
            max_depth=params.get("max_depth", config.get("max_depth", _DEFAULT_MAX_DEPTH)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": "param_bridge",
                "tab_label": tab_label,
                "params": {"result": stored, "agent_id": agent_id},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "param_bridge ran"
        return f"param_bridge failed: {result.get('error', 'unknown error')}"
