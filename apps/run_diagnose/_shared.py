from __future__ import annotations
from __future__ import annotations
"""Shared internals (split from handler.py, issue #349)."""
import difflib, json, re, signal, threading, time
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

__all__ = [
    "_APP_ID",
    "_CTRL",
    "_MODES",
    "_NESTED_QUANT_RE",
    "_REGEX_PATTERN_CAP",
    "_RegexTimeout",
    "_STATE",
    "_STATE_KEY",
    "_TIMEOUT_ERROR",
    "_TYPENAME",
    "_UNTRUSTED",
    "_as_goal",
    "_as_trace",
    "_base",
    "_cap",
    "_clamp",
    "_clean",
    "_cond_ok",
    "_criterion_id",
    "_fail",
    "_jline",
    "_observed",
    "_oversized",
    "_parse_list",
    "_parse_obj",
    "_raise_regex_timeout",
    "_regex_search",
    "_row_step",
    "_rule_ok",
    "_seed_state",
    "_steps",
    "_tab_state",
    "_type",
    "_type_ok",
]
_APP_ID = 'run_diagnose'; _MODES = ('check', 'drift', 'diagnose', 'replan', 'report', 'bridge', 'shape', 'lineage')
_STATE_KEY = 'diagnose_state'
_STATE: dict = {}  # offline/tab-less fallback only — tabs are authoritative (issue #202)
_CTRL = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
_TYPENAME = {type(None): 'null', bool: 'boolean', int: 'integer', float: 'number', str: 'string', list: 'list', dict: 'object'}
_UNTRUSTED = frozenset('refuted uncertain failed fallback skipped'.split())

# Untrusted model-supplied regexes (expect_json.rules[*].pattern) are bounded
# like the other regex apps (issues #109/#124/#161). Nested quantifiers and
# ambiguous alternation are rejected up front; a SIGALRM one-shot timer is the
# hard backstop for shapes static vetting misses (issue #185).
_TIMEOUT_ERROR = 'regex execution timeout'
_NESTED_QUANT_RE = re.compile(r'\([^()]*(\+|\*|\{|\|)[^()]*\)(\+|\*|\{)')
_REGEX_PATTERN_CAP = 2000


class _RegexTimeout(Exception):
    """Internal: raised when the bounded-regex wall-clock budget is exhausted."""



def _raise_regex_timeout(signum, frame):
    raise _RegexTimeout()


def _regex_search(pattern, text, deadline: float):
    """`re.search` with a real wall-clock deadline.

    On the main thread a one-shot SIGALRM timer interrupts the C regex engine
    itself, so one catastrophic rule cannot stall the agent/simulator turn.
    The previous handler and timer are restored in all cases. Off the main
    thread (signals are main-thread-only) the cooperative deadline check is
    the mitigation.
    """
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _RegexTimeout()
    if threading.current_thread() is not threading.main_thread():
        return re.search(pattern, text)
    old_handler = signal.getsignal(signal.SIGALRM)
    old_timer = signal.getitimer(signal.ITIMER_REAL)
    try:
        signal.signal(signal.SIGALRM, _raise_regex_timeout)
        signal.setitimer(signal.ITIMER_REAL, remaining)
        return re.search(pattern, text)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0.0)
        signal.signal(signal.SIGALRM, old_handler or signal.SIG_DFL)
        if old_timer[0]:
            signal.setitimer(signal.ITIMER_REAL, old_timer[0], old_timer[1])


def _clamp(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean(value, cap: int = 200) -> str:
    text = str(value or '').replace('\r\n', '\n').replace('\r', '\n').replace('\x00', '')
    out, _, _ = truncate_text(_CTRL.sub(' ', text), max_chars=cap, marker='...')
    return out.strip()


def _parse_obj(raw):
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            p = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return dict(p) if isinstance(p, dict) else None
    return {}


def _parse_list(raw):
    if isinstance(raw, (list, tuple)):
        return list(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            p = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return list(p) if isinstance(p, list) else None
    return []


def _jline(obj, cap: int) -> str:
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(',', ':'), default=str)
    except (TypeError, ValueError):
        text = str(obj)
    out, _, _ = truncate_text(text, max_chars=cap, marker='...')
    return out


def _cap(value, cap: int, flags: dict, depth: int = 0):
    if time.monotonic() > getattr(_cap, 'deadline', float('inf')):
        flags['truncated'] = True
        return ''
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        out, was, _ = truncate_text(value, max_chars=cap, marker='...')
        flags['truncated'] = flags['truncated'] or was
        return out
    if depth >= 6:
        flags['truncated'] = True
        return _clean(value, cap)
    if isinstance(value, (list, tuple)):
        if len(value) > 32:
            flags['truncated'] = True
        return [_cap(v, cap, flags, depth + 1) for v in value[:32]]
    if isinstance(value, dict):
        if len(value) > 32:
            flags['truncated'] = True
        return {_clean(k, 80): _cap(value[k], cap, flags, depth + 1) for k in sorted(value, key=str)[:32]}
    return _clean(value, cap)


def _type(value) -> str:
    if isinstance(value, bool):
        return 'boolean'
    if isinstance(value, int):
        return 'integer'
    if isinstance(value, float):
        return 'number'
    return _TYPENAME.get(type(value), 'string')


def _type_ok(value, expected) -> bool:
    e = str(expected or '').lower().replace('number', 'number').strip()
    if e in ('', 'any'):
        return True
    actual = _type(value)
    if e == 'number':
        return actual in ('integer', 'number')
    if e in ('list', 'array'):
        return actual == 'list'
    if e in ('dict', 'object'):
        return actual == 'object'
    if e in ('string', 'str'):
        return actual == 'string'
    return actual == e


def _row_step(row):
    if not isinstance(row, dict):
        return _clean(row, 80)
    for key in ('label', 'step', 'name', 'app_id'):
        if row.get(key):
            return _clean(row[key], 80)
    return ''


def _as_goal(raw):
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        obj = _parse_obj(raw)
        if obj is not None:
            return obj
        rows = _parse_list(raw)
        if rows is not None:
            return {'text': '', 'criteria': rows}
        return {'text': raw.strip()}
    return {}


def _as_trace(raw):
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        obj = _parse_obj(raw)
        if obj is not None:
            return obj
        rows = _parse_list(raw)
        if rows is not None:
            return {'steps': rows}
    return {}


def _steps(raw):
    rows = _parse_list(raw)
    if rows is None:
        return None
    out = []
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get('steps'), list):
            out.extend(row['steps'])
        else:
            out.append(row)
    return out


def _seed_state(raw) -> dict:
    state = {'shapes': {}, 'lineage': {}}
    obj = _parse_obj(raw)
    if isinstance(obj, dict):
        for key in state:
            if isinstance(obj.get(key), dict):
                state[key] = dict(obj[key])
    return state


def _tab_state(ctx, agent_id, tab_label):
    """Read canonical state from this app's persisted tab (issue #202).

    The module `_STATE` map is only an offline/tab-less fallback: the tab's
    params are the agent's authoritative world (agent.md:20). Returns None
    when no matching tab exists, so callers can distinguish "never echoed"
    from a real tab whose state is empty.
    """
    if not agent_id:
        return None
    try:
        rows = ctx.list_open_tabs(agent_id, max_tabs=40) or []
    except Exception:
        return None
    for row in rows:
        try:
            aid = str(row.get('app_id', '') or '')
            label = str(row.get('tab_label', '') or '')
            raw = row.get('params')
            params = json.loads(raw) if isinstance(raw, str) and raw.strip() else raw
        except Exception:
            continue
        if aid != _APP_ID or (tab_label and label and label != tab_label):
            continue
        if not isinstance(params, dict):
            continue
        state = params.get(_STATE_KEY)
        if isinstance(state, dict):
            return _seed_state(state)
        if isinstance(params.get('state_json'), str):
            return _seed_state(params['state_json'])
        return {}  # tab exists but never echoed state — do not inherit _STATE
    return None


def _base(mode: str, op: str) -> dict:
    return {'success': True, 'mode': mode, 'op': op, 'verdict': '', 'counts': {}, 'rows': [], 'truncated': False}


def _fail(mode: str, op: str, error: str) -> dict:
    r = _base(mode, op)
    r['success'] = False
    r['error'] = _clean(error, 200)
    r['verdict'] = 'error'
    return r


def _rule_ok(value, rule, deadline: float) -> bool:
    if not isinstance(rule, dict):
        return True
    try:
        if 'min' in rule and float(value) < float(rule['min']):
            return False
        if 'max' in rule and float(value) > float(rule['max']):
            return False
    except (TypeError, ValueError):
        return False
    pattern = rule.get('pattern')
    if pattern and isinstance(value, str) and len(value) <= 2000:
        pattern = str(pattern)
        if len(pattern) > _REGEX_PATTERN_CAP or _NESTED_QUANT_RE.search(pattern):
            # Refuse the pathological shape before the C engine sees it. The
            # caller turns _RegexTimeout into the structured failure result.
            raise _RegexTimeout()
        try:
            if not _regex_search(pattern, value, deadline):
                return False
        except re.error:
            return False
    return True


def _criterion_id(c, i):
    return _clean(c.get('id') or c.get('label') or f'c{i}', 80) if isinstance(c, dict) else f'c{i}'


def _cond_ok(cond, value, target=None) -> bool:
    c = str(cond or 'exists').lower()
    if c == 'exists':
        return value is not None
    if c == 'non_empty':
        return value not in ('', [], {}, None)
    try:
        if c == 'eq':
            return value == target
        if c == 'ne':
            return value != target
        if c == 'contains':
            return str(target) in str(value)
        v, tgt = float(value), float(target)
        if c == 'gt':
            return v > tgt
        if c == 'lt':
            return v < tgt
        if c == 'count_at_least':
            return len(value) >= int(tgt)
    except (TypeError, ValueError):
        return False
    return False


def _observed(step):
    if not isinstance(step, dict):
        return {}
    fields = step.get('fields') if isinstance(step.get('fields'), dict) else {}
    out = dict(fields)
    if step.get('status'):
        out['status'] = step['status']
    summary = _clean(step.get('summary'), 400)
    if summary:
        out.setdefault('_summary', summary)
    return out


def _oversized(p: dict, rc: int) -> bool:
    for key in ('plan_json', 'actual_json', 'mapping_json', 'edges_json', 'trace_json'):
        rows = _parse_list(p.get(key))
        if rows and len(rows) > rc:
            return True
    for key in ('goal_json', 'trace_json', 'shapes_json', 'expect_json'):
        obj = _parse_obj(p.get(key))
        if not obj:
            continue
        for sub in ('criteria', 'steps', 'baseline', 'observed', 'required', 'forbid', 'non_empty', 'rules'):
            val = obj.get(sub) if isinstance(obj, dict) else None
            if isinstance(val, (list, dict)) and len(val) > rc:
                return True
    return False


