"""Mid/post-run diagnostic pipeline: eight lenses, one shared comparison engine.

Extension-only: stdlib + AppHandler + apps._lib.* only. One offline, read-only
tab-state app: no execution, no I/O, no writes outside its own tab. The mode
param selects check/drift/diagnose/replan/report/bridge/shape/lineage; every
lens is a stateless diagnostic view over explicit JSON, with state_json seeding
the shape/lineage registries. Canonical state is read back from the labeled
tab's persisted params (issue #202); module _STATE is the tab-less fallback.
"""
from __future__ import annotations
import difflib, json, re, signal, threading, time
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler
from apps._lib.results import failure_result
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
    base = _base(mode, op)
    out = failure_result("run_diagnose", _clean(error, 200),
                         defaults={**base, "verdict": "error"}, omit_summary=True)
    base.update(out)
    return base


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


def _mode_check(op, p, state, rc, cc):
    expect = _parse_obj(p.get('expect_json'))
    opts = _parse_obj(p.get('opts_json'))
    if expect is None or opts is None:
        return _fail('check', op, 'malformed expect_json/opts_json')
    result = opts.get('result') if isinstance(opts.get('result'), dict) else {}
    context = opts.get('context') if isinstance(opts.get('context'), dict) else {}
    strict = opts.get('strict', True) is not False
    required = expect.get('required') if isinstance(expect.get('required'), dict) else {}
    forbid = expect.get('forbid') if isinstance(expect.get('forbid'), list) else []
    nonempty = expect.get('non_empty') if isinstance(expect.get('non_empty'), list) else []
    rules = expect.get('rules') if isinstance(expect.get('rules'), dict) else {}
    issues, binding = [], dict(result)
    for key, typ in list(required.items())[:rc]:
        if key not in result:
            issues.append({'key': key, 'reason': 'missing', 'expected': typ})
        elif not _type_ok(result[key], typ):
            issues.append({'key': key, 'reason': 'retyped', 'expected': typ, 'actual': _type(result[key])})
    for key in list(forbid)[:rc]:
        if key in result:
            issues.append({'key': key, 'reason': 'forbidden'})
            binding.pop(key, None)
    for key in list(nonempty)[:rc]:
        if key not in result or result[key] in ('', [], {}, None):
            issues.append({'key': key, 'reason': 'empty'})
    # One wall-clock budget for all rules in this pass. Check it before each
    # rule (not only in _cap after the fact) so a late rule cannot stall the
    # turn; _regex_search additionally interrupts a single runaway search.
    deadline = getattr(_cap, 'deadline', time.monotonic() + 5)
    try:
        for key, rule in list(rules.items())[:rc]:
            if time.monotonic() > deadline:
                raise _RegexTimeout()
            if key in result and not _rule_ok(result[key], rule, deadline):
                issues.append({'key': key, 'reason': 'rule', 'expected': _jline(rule, cc)})
    except _RegexTimeout:
        return _fail('check', op, _TIMEOUT_ERROR)
    passed = not issues
    binding.update(context)
    r = _base('check', op)
    r.update({'passed': passed, 'ready': passed if strict else True,
              'verdict': 'passed' if passed else 'failed',
              'counts': {'checked': len(required) + len(forbid) + len(nonempty) + len(rules), 'issues': len(issues)},
              'rows': [_cap(i, cc, r) for i in issues[:rc]], 'binding': _cap(binding, cc, r)})
    return r


def _align(plan, actual, opts):
    ignore = set(opts.get('ignore_labels') or [])
    mode = opts.get('match_mode') or 'label'
    def key(row):
        label = _row_step(row)
        if mode == 'app_and_label' and isinstance(row, dict):
            return f"{_clean(row.get('app_id'), 64)}::{label}"
        return label
    pl = [row for row in plan if key(row) not in ignore]
    ac = [row for row in actual if key(row) not in ignore]
    index = {}
    for i, row in enumerate(ac):
        index.setdefault(key(row), []).append(i)
    used = set()
    rows, in_order = [], 0
    last = -1
    for pi, row in enumerate(pl):
        k = key(row)
        cand = [i for i in index.get(k, []) if i not in used]
        if not cand:
            rows.append({'label': k, 'planned_index': pi, 'verdict': 'skipped'})
            continue
        ai = min(cand)
        used.add(ai)
        ok = ai > last
        last = max(last, ai)
        in_order += 1 if ok else 0
        rows.append({'label': k, 'planned_index': pi, 'actual_index': ai,
                     'verdict': 'matched' if ok else 'out_of_order'})
    for ai, row in enumerate(ac):
        if ai not in used:
            rows.append({'label': key(row), 'actual_index': ai, 'verdict': 'added'})
    counts = {'planned': len(pl), 'actual': len(ac), 'matched': in_order,
              'out_of_order': sum(1 for x in rows if x['verdict'] == 'out_of_order'),
              'skipped': sum(1 for x in rows if x['verdict'] == 'skipped'),
              'added': sum(1 for x in rows if x['verdict'] == 'added')}
    first = next((x for x in rows if x['verdict'] != 'matched'), None)
    adherence = round(in_order / max(1, len(pl)), 4)
    return rows, counts, adherence, first


def _mode_drift(op, p, state, rc, cc):
    plan, actual = _steps(p.get('plan_json')), _steps(p.get('actual_json'))
    opts = _parse_obj(p.get('opts_json'))
    if plan is None or actual is None or opts is None:
        return _fail('drift', op, 'malformed plan_json/actual_json/opts_json')
    rows, counts, adherence, first = _align(plan, actual, opts)
    drifted = any(counts[k] for k in ('skipped', 'added', 'out_of_order'))
    r = _base('drift', op)
    r.update({'drifted': drifted, 'verdict': 'drifted' if drifted else 'followed',
              'adherence': str(adherence), 'first_divergence': _jline(first, cc) if first else '',
              'counts': counts, 'rows': [_cap(x, cc, r) for x in rows[:rc]]})
    return r


def _criterion_id(c, i):
    return _clean(c.get('id') or c.get('label') or f'c{i}', 80) if isinstance(c, dict) else f'c{i}'


def _cond_ok(cond, value) -> bool:
    c = str(cond or 'exists').lower()
    if c == 'exists':
        return value is not None
    if c == 'non_empty':
        return value not in ('', [], {}, None)
    try:
        if c == 'eq':
            return value == c
        if c == 'ne':
            return value != c
        if c == 'contains':
            return str(c) in str(value)
        v, target = float(value), float(c)
        if c == 'gt':
            return v > target
        if c == 'lt':
            return v < target
        if c == 'count_at_least':
            return len(value) >= int(target)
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


def _mode_diagnose(op, p, state, rc, cc):
    goal = _as_goal(p.get('goal_json'))
    trace = _as_trace(p.get('trace_json'))
    opts = _parse_obj(p.get('opts_json'))
    if goal is None or trace is None or opts is None:
        return _fail('diagnose', op, 'malformed goal_json/trace_json/opts_json')
    criteria = goal.get('criteria') if isinstance(goal.get('criteria'), list) else []
    if not criteria and isinstance(goal.get('criteria'), dict):
        criteria = list(goal['criteria'].items())
    steps = _steps(trace.get('steps') if isinstance(trace, dict) else trace) or []
    links = opts.get('links') if isinstance(opts.get('links'), dict) else {}
    checks = opts.get('checks') if isinstance(opts.get('checks'), list) else []
    if not criteria or not steps:
        return _fail('diagnose', op, 'empty goal criteria or run trace')
    redo, rows, counts = [], [], {'satisfied': 0, 'partial': 0, 'unsatisfied': 0, 'unknown': 0}
    for i, c in enumerate(criteria[:rc]):
        cid = _criterion_id(c, i)
        owners = links.get(cid) if isinstance(links.get(cid), list) else None
        if owners is None:
            token = _clean(c.get('field') or cid, 80).lower() if isinstance(c, dict) else cid.lower()
            owners = [_row_step(s) for s in steps if token and token in _jline(s, 400).lower()]
        owner_steps = [s for s in steps if _row_step(s) in owners]
        field = _clean(c.get('field'), 80) if isinstance(c, dict) else ''
        cond = c.get('condition') if isinstance(c, dict) else 'exists'
        target = c.get('value') if isinstance(c, dict) else None
        if isinstance(c, dict) and 'met' in c:
            verdict = 'satisfied' if c['met'] else 'unsatisfied'
        elif not owner_steps:
            verdict = 'unknown'
        else:
            ok_steps = [s for s in owner_steps if isinstance(s, dict) and s.get('status') in (None, 'ok', 'passed', 'success')]
            vals = []
            for s in owner_steps:
                obs = _observed(s)
                vals.append(obs.get(field, obs.get('_summary')) if field else obs.get('_summary'))
            sat = any(_cond_ok(cond, v) for v in vals)
            bad = any(isinstance(s, dict) and s.get('status') in ('fail', 'failed', 'error') for s in owner_steps)
            verdict = 'satisfied' if (ok_steps and sat) else ('partial' if sat else 'unsatisfied' if bad or owner_steps else 'unknown')
        counts[verdict] = counts.get(verdict, 0) + 1
        rows.append({'id': cid, 'verdict': verdict, 'matched_steps': owners[:5], 'reason': _jline(target, cc)})
        if verdict in ('unsatisfied', 'partial'):
            for s in owner_steps:
                redo.append({'step': _row_step(s), 'app_id': (s.get('app_id') if isinstance(s, dict) else '') or '',
                             'reason': f'{cid}:{verdict}', 'criterion_ids': [cid]})
    done = all(v == 'satisfied' for v in [r['verdict'] for r in rows]) and bool(rows)
    r = _base('diagnose', op)
    r.update({'done': done, 'verdict': 'done' if done else 'needs_repair', 'counts': counts,
              'rows': [_cap(x, cc, r) for x in rows[:rc]],
              'redo_queue': _jline(redo[:rc], 800), 'score': round(counts['satisfied'] / max(1, len(rows)), 4),
              'checks_seen': len(checks)})
    return r


def _mode_replan(op, p, state, rc, cc):
    goal = _as_goal(p.get('goal_json'))
    plan, trace = _steps(p.get('plan_json')), _steps(p.get('trace_json'))
    opts = _parse_obj(p.get('opts_json'))
    if goal is None or plan is None or trace is None or opts is None:
        return _fail('replan', op, 'malformed goal/plan/trace/opts JSON')
    if not plan:
        return _fail('replan', op, 'empty plan')
    status = opts.get('criteria_status') if isinstance(opts.get('criteria_status'), dict) else {}
    catalog = opts.get('catalog') if isinstance(opts.get('catalog'), list) else []
    effects = opts.get('effects') if isinstance(opts.get('effects'), dict) else {}
    preserve = opts.get('preserve_completed', True) is not False
    replace = opts.get('allow_replace', True) is not False
    trace_by = {}
    for s in trace:
        trace_by[_row_step(s)] = s
    remaining, replacements, rows = [], [], []
    for step in plan[:rc]:
        label = _row_step(step)
        t = trace_by.get(label, {})
        st = t.get('status') if isinstance(t, dict) else ''
        if st in ('ok', 'passed', 'success', 'done'):
            action, reason = ('drop' if preserve else 'keep'), 'completed_ok'
        elif st in ('fail', 'failed', 'error'):
            cand = next((c for c in catalog if isinstance(c, dict) and _clean(c.get('app_id'), 64) and
                         _clean(c.get('app_id'), 64) != _clean(step.get('app_id') if isinstance(step, dict) else '', 64)), None) if replace else None
            if cand:
                action, reason = 'replace', 'catalog coverage'
                replacements.append({'failed_step': label, 'new_app_id': cand.get('app_id'), 'reason': 'catalog coverage'})
                ns = dict(step) if isinstance(step, dict) else {'label': label}
                ns['app_id'] = cand.get('app_id')
                remaining.append(ns)
            else:
                action, reason = 'keep', 'failed_no_replacement'
                remaining.append(step)
        else:
            action, reason = 'keep', 'pending'
            remaining.append(step)
        if effects.get(label) == 'irreversible' and action == 'drop':
            action = 'drop'  # never re-add an irreversible completed step
        rows.append({'label': label, 'app_id': (step.get('app_id') if isinstance(step, dict) else '') or '',
                     'status': st or 'pending', 'action': action, 'reason': reason})
    covered = set()
    for step in remaining:
        if isinstance(step, dict):
            for k in ('produces', 'consumes', 'label'):
                v = step.get(k)
                if isinstance(v, list):
                    covered |= {_clean(x, 80).lower() for x in v}
                elif isinstance(v, str) and v:
                    covered.add(v.lower())
    criteria = goal.get('criteria') if isinstance(goal.get('criteria'), list) else []
    gaps = [_criterion_id(c, i) for i, c in enumerate(criteria)
            if status.get(_criterion_id(c, i), 'unknown') in ('unsatisfied', 'unknown')
            and _criterion_id(c, i).lower() not in covered]
    ready = bool(remaining) and not gaps
    r = _base('replan', op)
    r.update({'ready': ready, 'verdict': 'ready' if ready else 'gaps',
              'remaining_steps': _jline(remaining[:rc], 2000), 'replacements': [_cap(x, cc, r) for x in replacements[:rc]],
              'gaps': gaps[:rc], 'rows': [_cap(x, cc, r) for x in rows[:rc]],
              'counts': {'planned': len(plan), 'kept': len(remaining), 'replaced': len(replacements),
                         'dropped': sum(1 for x in rows if x['action'] == 'drop'), 'gaps': len(gaps)}})
    return r


def _mode_report(op, p, state, rc, cc):
    goal = _as_goal(p.get('goal_json'))
    trace = _as_trace(p.get('trace_json'))
    opts = _parse_obj(p.get('opts_json'))
    if goal is None or trace is None or opts is None:
        return _fail('report', op, 'malformed goal/trace/opts JSON')
    if not goal and not trace:
        return _fail('report', op, 'missing goal and run trace')
    criteria = goal.get('criteria') if isinstance(goal.get('criteria'), list) else []
    steps = _steps(trace.get('steps') if isinstance(trace, dict) else trace) or []
    flags = opts.get('flags') if isinstance(opts.get('flags'), (dict, list)) else {}
    costs = opts.get('costs') if isinstance(opts.get('costs'), dict) else {}
    values = opts.get('values') if isinstance(opts.get('values'), dict) else {}
    flag_rows = flags.get('flags') if isinstance(flags, dict) and isinstance(flags.get('flags'), list) else (flags if isinstance(flags, list) else [])
    red = [f for f in flag_rows if isinstance(f, dict) and str(f.get('status', '')).lower() in ('fail', 'failed', 'red', 'denied', 'false')]
    step_counts = {'ok': 0, 'failed': 0, 'pending': 0, 'total': len(steps)}
    for s in steps:
        st = (s.get('status') if isinstance(s, dict) else '') or 'pending'
        step_counts['ok' if st in ('ok', 'passed', 'success', 'done') else 'failed' if st in ('fail', 'failed', 'error') else 'pending'] += 1
    met = sum(1 for c in criteria if isinstance(c, dict) and (c.get('met') is True or c.get('condition') in ('satisfied', 'true')))
    cc_counts = {'met': met, 'unmet': len(criteria) - met, 'unknown': 0, 'total': len(criteria)}
    gaps = [{'kind': 'criterion', 'name': _criterion_id(c, i), 'reason': 'unmet'}
            for i, c in enumerate(criteria) if isinstance(c, dict) and c.get('met') is not True and c.get('condition') not in ('satisfied', 'true')]
    gaps += [{'kind': 'step', 'name': _row_step(s), 'reason': 'failed'} for s in steps if isinstance(s, dict) and s.get('status') in ('fail', 'failed', 'error')]
    gaps += [{'kind': 'flag', 'name': _clean(f.get('name'), 80), 'reason': _clean(f.get('status'), 80)} for f in red]
    done = bool(criteria) and met == len(criteria) and not red
    trustworthy = done and not opts.get('drifted', False)
    outcome = opts.get('outcome') or ('delivered' if done else 'partial' if met else 'failed' if step_counts['failed'] else 'unknown')
    score = goal.get('score') if isinstance(goal.get('score'), (int, float)) else round(step_counts['ok'] / max(1, step_counts['total']), 4)
    lines = [f"Goal: {_clean(goal.get('text'), cc) if isinstance(goal, dict) else ''}"[:cc],
             f"Outcome: {outcome}  done={done}  trustworthy={trustworthy}  score={score}",
             f"Steps: ok={step_counts['ok']} failed={step_counts['failed']} pending={step_counts['pending']}",
             f"Criteria: met={met}/{len(criteria)}  Gaps: {len(gaps)}",
             f"Cost: {_clean(_jline({k: costs.get(k) for k in ('fetches', 'retries', 'wait_seconds', 'tabs') if k in costs}, cc), cc)}",
             f"Deliverables: {_clean(_jline(values, cc), cc)}"]
    for g in gaps[:rc]:
        lines.append(f"  - [{g['kind']}] {g['name']}: {g['reason']}")
    report, _, _, _ = truncate_lines('\n'.join(lines), max_lines=max(5, min(60, rc)), max_chars=8000)
    r = _base('report', op)
    r.update({'done': done, 'trustworthy': trustworthy, 'outcome': outcome, 'verdict': outcome,
              'score': score, 'report': report, 'counts': {'steps': step_counts, 'criteria': cc_counts, 'gaps': len(gaps)},
              'rows': [_cap(g, cc, r) for g in gaps[:rc]]})
    return r


def _dotted(obj, path: str, depth: int = 5):
    cur = obj
    for part in str(path or '').split('.'):
        if not part or not isinstance(cur, dict) or part not in cur:
            return None, False
        cur = cur[part]
    return cur, True


def _coerce(value, typ):
    t = str(typ or '').lower()
    try:
        if t in ('int', 'integer'):
            return int(value), True
        if t in ('float', 'number'):
            return float(value), True
        if t in ('bool', 'boolean'):
            if isinstance(value, bool):
                return value, True
            if str(value).lower() in ('true', '1', 'yes'):
                return True, True
            if str(value).lower() in ('false', '0', 'no'):
                return False, True
            return None, False
        if t in ('str', 'string'):
            return str(value), True
        if t in ('list', 'array') and isinstance(value, list):
            return value, True
        if t in ('dict', 'object') and isinstance(value, dict):
            return value, True
        if t in ('', 'any'):
            return value, True
    except (TypeError, ValueError):
        return None, False
    return value, True if not t else False


def _mode_bridge(op, p, state, rc, cc):
    rules = _parse_list(p.get('mapping_json'))
    opts = _parse_obj(p.get('opts_json'))
    if rules is None or opts is None:
        return _fail('bridge', op, 'malformed mapping_json/opts_json')
    source = opts.get('source') if isinstance(opts.get('source'), dict) else _parse_obj(p.get('state_json')) or {}
    strict = opts.get('strict', False) is True
    params, coerced, missing, issues = {}, [], [], []
    for rule in rules[:rc]:
        if not isinstance(rule, dict) or not rule.get('target'):
            issues.append({'target': '', 'reason': 'bad rule'})
            continue
        target = _clean(rule['target'], 80)
        value, found = _dotted(source, rule.get('source_path', ''))
        if not found:
            if 'default' in rule and rule.get('default') is not None:
                params[target] = rule['default']
                missing.append(target)
            else:
                missing.append(target)
                issues.append({'target': target, 'reason': 'missing'})
            continue
        new, ok = _coerce(value, rule.get('type'))
        if not ok:
            issues.append({'target': target, 'reason': 'uncoercible'})
        else:
            params[target] = new
            if new != value or _type(new) != _type(value):
                coerced.append(target)
    required_bad = [i for i in issues if any(isinstance(r, dict) and r.get('target') == i['target'] and r.get('required') for r in rules)]
    if strict and required_bad:
        return _fail('bridge', op, 'required mapping missing/uncoercible')
    valid = not required_bad
    r = _base('bridge', op)
    r.update({'valid': valid, 'verdict': 'valid' if valid else 'invalid',
              'resolved_params': _jline(params, 2000), 'counts': {'mapped': len(params), 'coerced': len(coerced), 'missing': len(missing), 'issues': len(issues)},
              'rows': [_cap(x, cc, r) for x in issues[:rc]], 'coerced': coerced[:rc], 'missing': missing[:rc]})
    return r


def _shape_of(obj):
    return {_clean(k, 80): _type(v) for k, v in obj.items()} if isinstance(obj, dict) else {}


def _mode_shape(op, p, state, rc, cc):
    shapes_json = _parse_obj(p.get('shapes_json'))
    opts = _parse_obj(p.get('opts_json'))
    if shapes_json is None or opts is None:
        return _fail('shape', op, 'malformed shapes_json/opts_json')
    r = _base('shape', op)
    if op == 'observe':
        app = _clean(opts.get('app_id') or p.get('goal_json') or 'app', 64) or 'app'
        params = _shape_of(opts.get('params'))
        produces = _shape_of(opts.get('result'))
        state['shapes'][app] = {'accepts': params, 'produces': produces}
        snap = {'baseline': produces}
        r.update({'verdict': 'recorded', 'shapes_json': _jline(snap, 2000),
                  'counts': {'accepts': len(params), 'produces': len(produces)},
                  'rows': [{'app_id': app, 'accepts': params, 'produces': produces}]})
        return r
    baseline = shapes_json.get('baseline') if isinstance(shapes_json.get('baseline'), dict) else None
    observed = shapes_json.get('observed') if isinstance(shapes_json.get('observed'), dict) else None
    if baseline is None and isinstance(shapes_json.get('produces'), dict):
        baseline = shapes_json['produces']
    if observed is None and isinstance(opts.get('result'), dict):
        observed = _shape_of(opts['result'])
    if baseline is None and state['shapes']:
        baseline = next(iter(state['shapes'].values())).get('produces', {})
    if baseline is None or observed is None:
        return _fail('shape', op, 'shape diff needs baseline and observed shapes')
    strict = opts.get('strict_types', False) is True
    threshold = float(opts.get('threshold', 0.8)) if str(opts.get('threshold', 0.8)).replace('.', '', 1).isdigit() else 0.8
    bt, ot = _shape_of(baseline), _shape_of(observed)
    added = [{'key': k, 'sample': bt.get(k) or ot.get(k), 'type': ot[k]} for k in ot if k not in bt]
    removed = [{'key': k, 'type': bt[k], 'reason': 'missing downstream key'} for k in bt if k not in ot]
    retyped = []
    for k in bt:
        if k in ot and bt[k] != ot[k]:
            if not strict and {bt[k], ot[k]} == {'integer', 'number'}:
                continue
            retyped.append({'key': k, 'before_type': bt[k], 'after_type': ot[k]})
    renamed = []
    for rm in list(removed)[:rc]:
        for ad in list(added)[:rc]:
            sim = difflib.SequenceMatcher(None, rm['key'], ad['key']).ratio()
            if sim >= threshold:
                renamed.append({'from_key': rm['key'], 'to_key': ad['key'], 'similarity': round(sim, 3)})
    breaking = bool(removed or retyped)
    compatible = round(100 * sum(1 for k in bt if k in ot and (bt[k] == ot[k] or (not strict and {bt[k], ot[k]} == {'integer', 'number'}))) / max(1, len(bt)))
    findings = [dict(x, change='added') for x in added] + [dict(x, change='removed') for x in removed] + [dict(x, change='retyped') for x in retyped]
    r.update({'breaking': breaking, 'verdict': 'breaking' if breaking else 'compatible', 'score': compatible,
              'compatible_score': compatible, 'counts': {'baseline_keys': len(bt), 'observed_keys': len(ot), 'breaking': len(removed) + len(retyped), 'added': len(added), 'renamed': len(renamed)},
              'rows': [_cap(x, cc, r) for x in findings[:rc]], 'renamed': [_cap(x, cc, r) for x in renamed[:rc]],
              'shapes_json': _jline({'baseline': bt, 'observed': ot}, 2000)})
    return r


def _mode_lineage(op, p, state, rc, cc):
    edges = _parse_list(p.get('edges_json'))
    opts = _parse_obj(p.get('opts_json'))
    if edges is None or opts is None:
        return _fail('lineage', op, 'malformed edges_json/opts_json')
    by_field = {}
    for e in edges[:max(50, rc)]:
        if isinstance(e, dict) and e.get('field'):
            by_field.setdefault(_clean(e['field'], 80), e)
    r = _base('lineage', op)
    if op == 'record':
        state['lineage'] = by_field
        r.update({'verdict': 'recorded', 'counts': {'edges': len(by_field)},
                  'rows': [{'field': k, 'status': (v.get('status') if isinstance(v, dict) else '')} for k, v in list(by_field.items())[:rc]]})
        return r
    if not by_field and state['lineage']:
        by_field = state['lineage']
    targets = [x.strip() for x in str(opts.get('target_fields') or '').split(',') if x.strip()] or list(by_field)
    untrusted = {x.strip().lower() for x in str(opts.get('untrusted_statuses') or 'refuted,uncertain,failed,fallback,skipped').split(',') if x.strip()}
    require_check = opts.get('require_check', True) is not False
    checks = set(opts.get('checks') or [])
    ref = _clean(opts.get('as_of'), 40)
    stale_after = _clamp(opts.get('stale_after_seconds'), 0, 0, 8640000)
    fields, tainted, cycles, flags_count = [], [], [], {'unbound': 0, 'stale': 0, 'untrusted': 0, 'unverified': 0, 'cycle': 0}
    for field in targets[:rc]:
        chain, seen, flags = [field], {field}, []
        cur = by_field.get(field)
        origin = ''; status = ''; as_of = ''; value = None
        for _ in range(6):
            if not isinstance(cur, dict):
                flags.append('unbound')
                break
            value = cur.get('value', value)
            status = str(cur.get('status') or '')
            as_of = str(cur.get('as_of') or '')
            origin = _clean(cur.get('source_step') or cur.get('step') or cur.get('source_app') or 'observed', 80)
            if status.lower() in untrusted:
                flags.append('untrusted')
            if stale_after and ref and as_of and as_of < ref:
                flags.append('stale')
            if require_check and field not in checks and status.lower() not in ('verified', 'ok', 'passed'):
                flags.append('unverified')
            nxt = cur.get('source_field') or cur.get('source_step')
            if not nxt:
                break
            nxt = _clean(nxt, 80)
            if nxt in seen:
                flags.append('cycle')
                chain.append(nxt)
                cycles.append(chain[:])
                break
            seen.add(nxt)
            chain.append(nxt)
            cur = by_field.get(nxt)
            if cur is None:
                flags.append('unbound')
                break
        flags = list(dict.fromkeys(flags))
        for f in flags:
            flags_count[f] = flags_count.get(f, 0) + 1
        reason = ','.join(flags)
        row = {'field': field, 'chain': chain, 'origin': origin, 'flags': flags, 'status': status, 'as_of': as_of, 'reason': reason}
        fields.append(_cap(row, cc, r))
        if flags:
            tainted.append({'field': field, 'flags': flags, 'reason': reason})
    fields.sort(key=lambda x: 0 if x.get('flags') else 1)
    trustworthy = not any(f.get('flags') for f in fields) and not cycles
    report_lines = [f"{f['field']}: {','.join(f.get('flags') or []) or 'clean'} <- {' -> '.join(f.get('chain', []))}" for f in fields[:rc]]
    r.update({'trustworthy': trustworthy, 'verdict': 'trustworthy' if trustworthy else 'tainted',
              'counts': {'edges': len(by_field), 'traced': len(fields), 'flagged': len(tainted), **flags_count},
              'rows': fields, 'tainted': [_cap(x, cc, r) for x in tainted[:rc]], 'cycles': cycles[:rc],
              'flag_counts': flags_count, 'report': '\n'.join(report_lines)[:8000]})
    return r


_ENGINES = {'check': _mode_check, 'drift': _mode_drift, 'diagnose': _mode_diagnose, 'replan': _mode_replan,
            'report': _mode_report, 'bridge': _mode_bridge, 'shape': _mode_shape, 'lineage': _mode_lineage}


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


def execute_run_diagnose(p: dict, handler=None) -> dict:
    p = p if isinstance(p, dict) else {}
    mode = _clean(p.get('mode'), 16).lower()
    if mode not in _MODES:
        return _fail('?', 'run', 'unknown mode')
    op = _clean(p.get('op') or 'run', 24).lower() or 'run'
    _cap.deadline = time.monotonic() + 5
    rc = _clamp(p.get('max_rows'), 20, 1, 60)
    cc = _clamp(p.get('max_chars'), 300, 1, 1000)
    # Per-agent config supplies defaults; an explicit call value still wins.
    cfg = p.get('_app_config') if isinstance(p.get('_app_config'), dict) else {}
    if p.get('max_rows') is None:
        rc = _clamp(cfg.get('max_rows'), 20, 1, 60)
    if p.get('max_chars') is None:
        cc = _clamp(cfg.get('max_chars'), 300, 1, 1000)
    agent_id = _clean(p.get('agent_id'), 64)
    tab_label = p.get('_tab_label') or p.get('tab_label')
    raw = p.get('state_json')
    state = _seed_state(raw)
    if not (isinstance(raw, str) and raw.strip()):
        tabbed = _tab_state(getattr(handler, 'ctx', None), agent_id, tab_label)
        if tabbed is not None:
            state.update(tabbed)  # tab is authoritative; two labeled tabs stay independent
        else:
            state.update(_STATE.get(agent_id, {}))  # offline/tab-less fallback
    try:
        result = _ENGINES[mode](op, p, state, rc, cc)
    except _RegexTimeout:
        result = _fail(mode, op, _TIMEOUT_ERROR)
    except (ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
        result = _fail(mode, op, f'{type(exc).__name__}: {exc}')
    _STATE[agent_id] = state
    result['_state'] = state
    result['state_json'] = _jline(_cap(state, 400, result), 4000)
    result['truncated'] = bool(result.get('truncated')) or _oversized(p, rc)
    return result


def generate_run_diagnose_interface(params: dict, tab_label: Optional[str] = None) -> str:
    p = params if isinstance(params, dict) else {}
    result = p.get('result') or p.get('last_result')
    res = result if isinstance(result, dict) else {}
    mode = _clean(res.get('mode') or p.get('mode'), 16) or 'check'
    op = _clean(p.get('op') or res.get('op'), 24)
    request = [f'  Mode: {mode}']
    if op:
        request.append(f'  Op: {op}')
    def success_lines(r: dict):
        lines = [f"  Verdict: {r.get('verdict', '-')}  " + '  '.join(
            f'{k}={v}' for k, v in (r.get('counts') or {}).items() if not isinstance(v, (dict, list)))]
        for row in (r.get('rows') or [])[:6]:
            lines.append('  - ' + _jline(row, 160))
        for key in ('adherence', 'first_divergence', 'redo_queue', 'remaining_steps', 'report',
                    'resolved_params', 'breaking', 'score', 'passed', 'valid', 'trustworthy'):
            v = r.get(key)
            if v not in (None, '', False, 0, 0.0):
                lines.append(f"  {key}: {_jline(v, 220)}")
        if r.get('shapes_json'):
            lines.append('  shapes_json: ' + _jline(r['shapes_json'], 200))
        if r.get('truncated'):
            lines.append('  (capped)')
        return lines
    hint = 'Not executed yet. Run execute with {"mode":"check","expect_json":{"required":{"ok":"boolean"}},"opts_json":{"result":{"ok":true}}}.'
    text = build_interface(_APP_ID, tab_label, request, res if res else None, success_lines, hint)
    out, _, _, _ = truncate_lines(text, max_lines=49, max_chars=10000)
    return out


class RunDiagnoseHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_run_diagnose_interface(params, tab_label=tab_label)
    def execute(self, params: dict) -> dict:
        p = params if isinstance(params, dict) else {}
        agent_id = _clean(p.get('agent_id'), 64)
        tab_label = p.get('_tab_label') or p.get('tab_label')
        result = execute_run_diagnose(p, self)
        if tab_label and result.get('success'):
            stored = {k: v for k, v in result.items() if not k.startswith('_') and k != 'state_json'}
            result['_update_tabs'] = [{'app_id': _APP_ID, 'tab_label': tab_label,
                                       'params': {'result': stored, 'state_json': result.get('state_json', ''),
                                                  _STATE_KEY: result.get('_state') or {}, 'agent_id': agent_id}}]
        return result
    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get('past_action_summary') or f"run_diagnose: {result.get('mode', '?')}/{result.get('verdict', '?')}"
