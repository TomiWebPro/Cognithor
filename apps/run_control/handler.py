"""Run-memory + recovery governor for composed runs: seven modes, one shared engine.

Extension-only: stdlib + AppHandler + apps._lib.* only. One tab-state ledger
(runs/budgets/checkpoints/memos/policies) carried in `state_json`, one verdict
fold, one spend/replay classifier core. No execution, no I/O, no writes outside
this app's own tab.
"""
from __future__ import annotations
import hashlib, json, re, time
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler
_APP_ID = 'run_control'; _MODES = ('trace', 'budget', 'checkpoint', 'memo', 'recover', 'safety', 'undo')
_KINDS = ('step', 'tool_call', 'fetch', 'char', 'second')
_LIMITS = {'step': (100, 1, 1000), 'tool_call': (200, 1, 1000), 'fetch': (50, 0, 1000), 'char': (100000, 1, 1000000), 'second': (3600, 0, 100000)}
_LIMIT_KEYS = {'step': 'max_steps', 'tool_call': 'max_tool_calls', 'fetch': 'max_fetches', 'char': 'max_context_chars', 'second': 'max_agent_seconds'}
_STATUS = ('ok', 'fail', 'skip'); _OUTCOMES = ('ok', 'fail', 'partial'); _EXHAUST = ('abort', 'fallback', 'skip')
_EFFECTS = ('read_only', 'guarded_write', 'external_effect', 'irreversible', 'unclassified'); _UNDOS = ('none', 'restore', 'inverse', 'manual')
_EXTERNAL = frozenset('notify.send notify.flush http_api.call feed_reader.poll reminder.set cron_job.add agent_mail.send agent_chat.send'.split())
_IRREVERSIBLE = frozenset('git.commit write_to_file edit_file patch_apply.apply patch_apply terminal.run'.split())
_CONFIRM = frozenset('write_to_file edit_file patch_apply patch_apply.apply'.split())
_GUARDED = frozenset('python_sandbox.run python_sandbox terminal.run'.split())
_BUILTIN_EFFECT = {'notify.send': 'external_effect', 'http_api.call': 'external_effect', 'agent_mail.send': 'external_effect', 'cron_job.add': 'external_effect', 'reminder.set': 'external_effect', 'git.commit': 'irreversible', 'write_to_file': 'irreversible', 'edit_file': 'irreversible', 'patch_apply.apply': 'irreversible', 'patch_apply': 'irreversible', 'terminal.run': 'irreversible'}
_CONTROL_RE = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
_STATE: dict = {}
def _clamp(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))
def _clean(value, cap: int = 200) -> str:
    text = str(value or '').replace('\r\n', '\n').replace('\r', '\n').replace('\x00', '')
    text = _CONTROL_RE.sub(' ', text)
    out, _, _ = truncate_text(text, max_chars=cap, marker='...')
    return out.strip()
def _parse_obj(raw):
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return dict(parsed) if isinstance(parsed, dict) else None
    return {}
def _parse_list(raw):
    if isinstance(raw, (list, tuple)):
        return list(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return list(parsed) if isinstance(parsed, list) else None
    return []
def _jline(obj, cap: int) -> str:
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(',', ':'), default=str)
    except (TypeError, ValueError):
        text = str(obj)
    out, _, _ = truncate_text(text, max_chars=cap, marker='...')
    return out
def _fmt(value) -> str:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    return str(int(f)) if f.is_integer() else f'{f:.4g}'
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
def _hash(app: str, params: dict, cap: int, flags: dict) -> str:
    canon = _cap(params, cap, flags)
    payload = json.dumps({'app_id': app, 'params': canon}, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()
def _field(rec, name: str, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    return getattr(rec, name, default)
def _live_tabs(ctx, agent_id: str, limit: int = 40, tab_label=None) -> list:
    # Issue #273: use only the sanctioned ctx.list_open_tabs accessor. The old
    # silent fallback to ctx._agent_app_mgr.list_open_apps was dead (no such
    # method exists) and swallowed transient errors as "no tabs".
    if not agent_id or ctx is None:
        return []
    # Issue #537: a labeled read must be precise — the capped prefix scan can
    # miss the tab once the agent has many tabs open.
    if tab_label:
        try:
            finder = getattr(ctx, "find_open_tab", None)
            row = finder(agent_id, _APP_ID, tab_label) if callable(finder) else None
        except Exception:
            row = None
        if not isinstance(row, dict):
            return []
        params = _parse_obj(row.get("params")) or {}
        return [{"app_id": row.get("app_id", ""), "tab_label": row.get("tab_label", ""),
                 "params": params}]
    raw = ctx.list_open_tabs(agent_id, max_tabs=limit) or []
    out = []
    for tab in raw[:limit]:
        params = _parse_obj(_field(tab, 'params')) or {}
        out.append({'app_id': _clean(_field(tab, 'app_id'), 64), 'tab_label': _clean(_field(tab, 'tab_label'), 80), 'params': params})
    return out
def _app_config(params: dict, handler) -> dict:
    cfg = params.get('_app_config')
    if isinstance(cfg, dict):
        return cfg
    try:
        return getattr(handler, 'ctx').get_app_config(params.get('agent_id', ''), _APP_ID) or {}
    except Exception:
        return {}
def _new_state() -> dict:
    return {'traces': {}, 'budgets': {}, 'checkpoints': {}, 'memos': {}, 'misses': 0, 'turn': 0, 'policies': {}, 'attempts': {}, 'last': {}, 'last_safety': {}}
def _seed_state(raw) -> dict:
    state = _new_state(); obj = _parse_obj(raw)
    if not isinstance(obj, dict):
        obj = {}
    for key, default in state.items():
        if key in obj:
            value = obj[key]
            if isinstance(default, dict) and not isinstance(value, dict):
                value = {}
            if isinstance(default, int) and not isinstance(value, int):
                value = 0
            state[key] = value
    return state
def _state_str(state: dict) -> str:
    return _jline(state, 20000)
def _result(mode, ok, verdict='', counts=None, rows=None, err='', extra=None, truncated=False, state=None, summary='') -> dict:
    result = {'success': ok, 'mode': mode, 'verdict': verdict, 'counts': counts or {}, 'rows': rows or [],
              'trace': '', 'failure_list': [], 'resume_params': '', 'cached_result': '', 'hit': False,
              'within_budget': True, 'halted': False, 'action': '', 'effect_class': '',
              'point_of_no_return': '', 'undo_steps': '', 'truncated': truncated, 'error': err,
              'state_json': _state_str(state) if state is not None else ''}
    if extra:
        result.update(extra)
    result['past_action_summary'] = summary or f"run_control: {mode} -> {verdict or 'done'}"
    return result
def _budget_view(b: dict) -> dict:
    used, lim = b['used'], b['limits']
    rem = {k: max(0.0, lim[k] - used[k]) for k in _KINDS}
    reasons = [k for k in _KINDS if used[k] >= lim[k]]
    return {'used': dict(used), 'limits': dict(lim), 'remaining': rem,
            'within_budget': all(used[k] <= lim[k] for k in _KINDS),
            'halted': bool(reasons), 'halt_reason': ','.join(reasons)}
def _mode_trace(op, p, state, rc, cc) -> dict:
    runs = state['traces']; rid = _clean(p.get('run_id'), 80) or 'default'
    op = op if op in ('start', 'record', 'finish', 'report', 'list', 'clear') else 'report'
    truncated = False
    if op == 'clear':
        if rid:
            runs.pop(rid, None)
        else:
            state['traces'] = {}
        return _result('trace', True, 'cleared', counts={'runs': len(runs)}, state=state, summary=f'run_control: trace clear {rid}')
    if op == 'list':
        rows = [{'run_id': k, 'status': v.get('status', ''), 'steps': len(v.get('steps', []))} for k, v in list(runs.items())[:rc]]
        return _result('trace', True, 'listed', counts={'runs': len(runs)}, rows=rows, state=state, summary='run_control: trace list')
    if op == 'start':
        if rid in runs:
            return _result('trace', False, err=f'Run already exists: {rid}', state=state, summary='run_control: trace duplicate')
        runs[rid] = {'goal': _clean(p.get('goal'), cc), 'status': 'running', 'steps': []}
        return _result('trace', True, 'running', counts={'steps': 0}, state=state, summary=f'run_control: trace start {rid}')
    run = runs.get(rid)
    if run is None:
        return _result('trace', False, err=f'Unknown run: {rid}', state=state, summary='run_control: trace unknown run')
    if op == 'record':
        row = _parse_obj(p.get('result_json')) or _parse_obj(p.get('steps_json')) or {}
        label = _clean(row.get('step') or row.get('id'), 80)
        if not label:
            return _result('trace', False, err="record requires a step id in result_json", state=state, summary='run_control: trace no step')
        status = _clean(row.get('status') or 'ok', 16).lower()
        if status not in _STATUS:
            return _result('trace', False, err='status must be ok|fail|skip', state=state, summary='run_control: trace bad status')
        rec = {'step': label, 'app_id': _clean(row.get('app_id') or p.get('app_id'), 80), 'status': status,
               'summary': _clean(row.get('summary'), cc), 'error_kind': _clean(row.get('error_kind'), 64),
               'attempt': _clamp(row.get('attempt', 0), 0, 0, 1000000)}
        steps = run['steps']
        for i, existing in enumerate(steps):
            if existing['step'] == label:
                steps[i] = rec
                break
        else:
            if len(steps) >= rc:
                steps.pop(0)
                truncated = True
            steps.append(rec)
    elif op == 'finish':
        outcome = _clean((_parse_obj(p.get('result_json')) or {}).get('outcome') or 'ok', 16).lower()
        if outcome not in _OUTCOMES:
            return _result('trace', False, err='outcome must be ok|fail|partial', state=state, summary='run_control: trace bad outcome')
        run['status'] = outcome
    steps = run['steps']
    ok = sum(1 for s in steps if s['status'] == 'ok'); fail = sum(1 for s in steps if s['status'] == 'fail'); skip = sum(1 for s in steps if s['status'] == 'skip')
    lines = [f"Run: {rid}  Status: {run['status']}  Steps: {len(steps)} ({ok}/{fail}/{skip})"]
    if run['goal']:
        lines.append(f"  Goal: {run['goal']}")
    for i, s in enumerate(steps[:rc], 1):
        lines.append(f"  {i}. [{s['status']}] {s['app_id'] or '-'} - {s['summary']}")
    fails = [s for s in steps if s['status'] == 'fail']
    if fails:
        lines.append('  Failed:')
        for s in fails[:rc]:
            lines.append(f"    - {s['step']}: {s['summary']}")
    text, was, _ = truncate_text('\n'.join(lines), max_chars=cc * 8, marker='...'); truncated = truncated or was
    failure_rows = [{'step': s['step'], 'app_id': s['app_id'], 'summary': s['summary'],
                     'error_kind': s['error_kind'], 'attempt': s['attempt']} for s in fails][:rc]
    return _result('trace', True, run['status'], counts={'steps': len(steps), 'ok': ok, 'fail': fail, 'skip': skip},
                   rows=[dict(s) for s in steps[:rc]], extra={'trace': text, 'failure_list': failure_rows},
                   truncated=truncated, state=state, summary=f"run_control: trace {op} {rid} steps={len(steps)} fails={fail}")
def _mode_budget(op, p, state, rc, cc) -> dict:
    budgets = state['budgets']; rid = _clean(p.get('run_id'), 80) or 'default'
    op = op if op in ('define', 'charge', 'report', 'observe', 'list', 'clear') else 'report'
    truncated = False
    if op == 'clear':
        if rid:
            budgets.pop(rid, None)
        else:
            state['budgets'] = {}
        return _result('budget', True, 'cleared', counts={'runs': len(budgets)}, state=state, summary=f'run_control: budget clear {rid}')
    if op == 'list':
        rows = [{'run_id': k, 'within_budget': _budget_view(v)['within_budget'], 'halted': _budget_view(v)['halted']} for k, v in list(budgets.items())[:rc]]
        return _result('budget', True, 'listed', counts={'runs': len(budgets)}, rows=rows, state=state, summary='run_control: budget list')
    if op == 'define':
        if rid in budgets:
            return _result('budget', False, err=f'Run already defined: {rid}', state=state, summary='run_control: budget duplicate')
        cfg = _parse_obj(p.get('limits_json')) or {}
        limits = {}
        for kind in _KINDS:
            default, lo, hi = _LIMITS[kind]
            limits[kind] = float(_clamp(cfg.get(kind, cfg.get(_LIMIT_KEYS[kind], default)), default, lo, hi))
        budgets[rid] = {'goal': _clean(p.get('goal'), cc), 'limits': limits, 'used': {k: 0.0 for k in _KINDS}, 'ledger': []}
    elif rid not in budgets:
        return _result('budget', False, err=f'Unknown run: {rid}', state=state, summary='run_control: budget unknown run')
    budget = budgets[rid]
    if op == 'charge':
        charge = _parse_obj(p.get('result_json')) or {}
        label = _clean(charge.get('step') or p.get('app_id'), 80)
        if not label:
            return _result('budget', False, err="charge requires a step id in result_json", state=state, summary='run_control: budget no step')
        kind = _clean(charge.get('kind') or 'step', 16).lower()
        if kind not in _KINDS:
            return _result('budget', False, err='kind must be step|tool_call|fetch|char|second', state=state, summary='run_control: budget bad kind')
        try:
            amount = float(charge.get('amount', 1))
        except (TypeError, ValueError):
            amount = 0.0
        if amount <= 0 or amount != amount:
            return _result('budget', False, err='amount must be a positive number', state=state, summary='run_control: budget bad amount')
        replaced = False
        for row in budget['ledger']:
            if row['step'] == label and row['kind'] == kind:
                budget['used'][kind] = max(0.0, budget['used'][kind] - row['amount']) + amount
                row['amount'] = amount; replaced = True; break
        if not replaced:
            budget['used'][kind] += amount
            if len(budget['ledger']) >= rc:
                oldest = budget['ledger'].pop(0)
                budget['used'][oldest['kind']] = max(0.0, budget['used'][oldest['kind']] - oldest['amount'])
                truncated = True
            budget['ledger'].append({'step': label, 'kind': kind, 'amount': amount})
    view = _budget_view(budget)
    lines = [f"Run: {rid}  Goal: {budget['goal'] or '-'}  Within: {'yes' if view['within_budget'] else 'no'}  Halt: {view['halt_reason'] or '-'}  Halted: {'true' if view['halted'] else 'false'}"]
    for kind in _KINDS:
        lines.append(f"  {kind}: {_fmt(view['used'][kind])}/{_fmt(view['limits'][kind])} (remaining {_fmt(view['remaining'][kind])})")
    text, was, _ = truncate_text('\n'.join(lines), max_chars=cc * 8, marker='...'); truncated = truncated or was
    return _result('budget', True, 'halted' if view['halted'] else 'within',
                   counts={'ledger': len(budget['ledger'])}, rows=[dict(r) for r in budget['ledger'][:rc]],
                   extra={'trace': text, 'within_budget': view['within_budget'], 'halted': view['halted'],
                          'halt_reason': view['halt_reason'], 'used': view['used'], 'limits': view['limits'],
                          'remaining': view['remaining']},
                   truncated=truncated, state=state, summary=f"run_control: budget {op} {rid} halted={view['halted']}")
def _cp_steps(raw, cc, rc):
    items = raw if isinstance(raw, list) else []; out = []; truncated = len(items) > rc
    for index, item in enumerate(items[:rc]):
        if isinstance(item, str):
            out.append({'id': item, 'app_id': item, 'params': {}}); continue
        if not isinstance(item, dict):
            truncated = True; continue
        app = _clean(item.get('app_id'), cc); label = _clean(item.get('tab_label') or item.get('step'), cc)
        sid = label or app or f'step{index}'; params = item.get('params') if isinstance(item.get('params'), dict) else {}
        params = {_clean(k, 64): _clean(v, cc) for k, v in list(params.items())[:12]}
        out.append({'id': sid, 'app_id': app or sid, 'params': params})
    return out, truncated
def _mode_checkpoint(op, p, state, rc, cc) -> dict:
    cps = state['checkpoints']; rid = _clean(p.get('run_id'), 80) or 'default'
    op = op if op in ('save', 'get', 'resume', 'list', 'clear') else 'resume'
    truncated = False
    if op == 'clear':
        if rid:
            cps.pop(rid, None)
        else:
            state['checkpoints'] = {}
        return _result('checkpoint', True, 'cleared', counts={'runs': len(cps)}, state=state, summary=f'run_control: checkpoint clear {rid}')
    if op == 'list':
        rows = [{'run_id': k, 'total': len(v.get('steps', [])), 'done': len(v.get('completed', []))} for k, v in list(cps.items())[:rc]]
        return _result('checkpoint', True, 'listed', counts={'runs': len(cps)}, rows=rows, state=state, summary='run_control: checkpoint list')
    if op == 'save':
        steps, t = _cp_steps(_parse_list(p.get('steps_json')) or [], cc, rc); truncated = truncated or t
        known = {s['id'] for s in steps}; done = []
        for entry in (_parse_list(p.get('completed_json')) or [])[:rc]:
            value = steps[entry]['id'] if isinstance(entry, int) and 0 <= entry < len(steps) else _clean(entry, cc)
            if value in known and value not in done:
                done.append(value)
        cards = _parse_obj(p.get('result_json')) or {}
        state['turn'] += 1
        cps[rid] = {'steps': steps, 'completed': done, 'cards': cards, 'turn': state['turn']}
    elif p.get('steps_json') not in (None, ''):
        steps, t = _cp_steps(_parse_list(p.get('steps_json')) or [], cc, rc); truncated = truncated or t
        done = []; cards = {}
    else:
        rec = cps.get(rid)
        if rec is None:
            return _result('checkpoint', False, err=f"No saved run '{rid}'", state=state, summary='run_control: checkpoint unknown run')
        steps, done, cards = rec['steps'], rec['completed'], rec['cards']
    done_ids = set(done)
    remaining = [s for s in steps if s['id'] not in done_ids]; completed = [s for s in steps if s['id'] in done_ids]
    nxt = remaining[0] if remaining else None
    hint = _jline({'app_id': nxt['app_id'], 'params': nxt['params']}, cc * 4) if nxt else f"Run '{rid}' complete"
    lines = [f"Run: {rid}  Steps: {len(steps)}  Done: {len(completed)}  Remaining: {len(remaining)}",
             '  Completed: ' + (', '.join(done[:6]) or '(none)')]
    if nxt:
        lines.append(f'  Next: {hint}')
    text, was, _ = truncate_text('\n'.join(lines), max_chars=cc * 8, marker='...'); truncated = truncated or was
    return _result('checkpoint', True, 'resume' if nxt else 'done',
                   counts={'total': len(steps), 'done': len(completed), 'remaining': len(remaining)},
                   rows=[dict(s) for s in remaining[:rc]], extra={'resume_params': hint, 'trace': text},
                   truncated=truncated, state=state, summary=f"run_control: checkpoint {op} {rid} remaining={len(remaining)}")
def _mode_memo(op, p, state, rc, cc) -> dict:
    memos = state['memos']; flags = {'truncated': False}
    _cap.deadline = time.monotonic() + 5
    op = op if op in ('put', 'get', 'reuse', 'list', 'clear') else 'get'
    aid = _clean(p.get('app_id'), 80); payload = _parse_obj(p.get('result_json')) or {}
    params = _parse_obj(payload.get('params')) or {}
    if op == 'list':
        rows = [{'key': k[:12], 'app_id': v['app_id'], 'hits': v['hits']} for k, v in list(memos.items())[:rc]]
        return _result('memo', True, 'listed', counts={'entries': len(memos)}, rows=rows, state=state, summary='run_control: memo list')
    if op == 'clear':
        if aid and params:
            memos.pop(_hash(aid, params, cc, flags), None)
        else:
            state['memos'] = {}
        return _result('memo', True, 'cleared', counts={'entries': len(state['memos'])}, state=state, summary='run_control: memo clear')
    if not aid:
        return _result('memo', False, err='app_id is required for put/get/reuse', state=state, summary='run_control: memo no app')
    key = _hash(aid, params, cc, flags); prefix = key[:12]
    if op == 'put':
        result = _parse_obj(payload.get('result') or payload.get('values')) or {}
        if not result:
            return _result('memo', False, err='result is required for put', state=state, summary='run_control: memo no result')
        raw_fields = payload.get('fields')
        fields = _parse_list(raw_fields) if raw_fields is not None else None
        subset = {n: result[n] for n in [_clean(f, 80) for f in fields][:rc] if n in result} if fields is not None else dict(result)
        subset = _cap(subset, cc, flags)
        if not isinstance(subset, dict):
            subset = {}
        if len(subset) > rc:
            subset = dict(list(subset.items())[:rc]); flags['truncated'] = True
        prev = memos.get(key); hits = prev['hits'] if prev and prev['fields'] == subset else 0
        state['turn'] += 1
        memos[key] = {'app_id': aid, 'params': params, 'fields': subset, 'hits': hits, 'last_turn': state['turn']}
        if len(memos) > rc:
            memos.pop(min(memos, key=lambda k: memos[k]['last_turn'])); flags['truncated'] = True
        return _result('memo', True, 'stored', counts={'entries': len(memos)}, rows=[{'key': prefix, 'app_id': aid}],
                       extra={'cached_result': _jline(subset, cc * 4)}, truncated=flags['truncated'], state=state,
                       summary=f'run_control: memo put {prefix}')
    rec = memos.get(key)
    if rec is None:
        state['misses'] += 1
        return _result('memo', True, 'miss', counts={'entries': len(memos), 'misses': state['misses']},
                       truncated=flags['truncated'], state=state, summary='run_control: memo miss')
    rec['hits'] += 1; values = rec['fields']
    extra = {'cached_result': _jline(values, cc * 4), 'hit': True}
    if op == 'reuse':
        extra['resume_params'] = _jline({'op': 'capture', 'name': f'memo_{prefix}', 'value': values}, cc * 8)
    lines = [f"Entries: {len(memos)}  Hits: {sum(r['hits'] for r in memos.values())}  Misses: {state['misses']}"]
    if values:
        lines.append(f"  Hit: {prefix}  Values: {_jline(values, cc * 2)}")
    text, was, _ = truncate_text('\n'.join(lines), max_chars=cc * 4, marker='...'); flags['truncated'] = flags['truncated'] or was
    extra['trace'] = text
    return _result('memo', True, 'hit', counts={'entries': len(memos), 'hits': rec['hits'], 'misses': state['misses']},
                   rows=[{'key': prefix, 'app_id': rec['app_id'], 'hits': rec['hits']}], extra=extra,
                   truncated=flags['truncated'], state=state, summary=f'run_control: memo hit {prefix}')
def _mode_recover(op, p, state, rc, cc) -> dict:
    policies = state['policies']; attempts = state['attempts']
    op = op if op in ('define', 'decide', 'list', 'clear') else 'decide'
    aid = _clean(p.get('app_id'), 64); cfg = _parse_obj(p.get('policy_json')) or {}; truncated = False
    if op == 'list':
        rows = [{'policy_id': k, 'app_id': v.get('app_id', ''), 'action': v.get('on_exhaust', 'abort')} for k, v in list(policies.items())[:rc]]
        return _result('recover', True, 'listed', counts={'policies': len(policies)}, rows=rows, state=state, summary='run_control: recover list')
    if op == 'clear':
        pid = _clean(cfg.get('policy_id') or p.get('run_id'), 80)
        if pid:
            policies.pop(pid, None)
        else:
            state['policies'] = {}
        return _result('recover', True, 'cleared', counts={'policies': len(state['policies'])}, state=state, summary='run_control: recover clear')
    if op == 'define':
        target = _clean(cfg.get('app_id') or aid, 64)
        if not target:
            return _result('recover', False, err='define requires app_id', state=state, summary='run_control: recover no app')
        exhaust = _clean(cfg.get('on_exhaust') or 'abort', 16)
        if exhaust not in _EXHAUST:
            return _result('recover', False, err='on_exhaust must be abort|fallback|skip', state=state, summary='run_control: recover bad exhaust')
        kind = _clean(cfg.get('error_kind') or '*', 64)
        pid = _clean(cfg.get('policy_id'), 80) or (target if kind == '*' else f'{target}:{kind}')
        policies[pid] = {'app_id': target, 'error_kind': kind, 'max_attempts': _clamp(cfg.get('max_attempts', 3), 3, 1, 10),
                         'backoff': _clamp(cfg.get('backoff_seconds', 1), 1, 0, 3600),
                         'fallback_app': _clean(cfg.get('fallback_app'), 64),
                         'fallback_params': _parse_obj(cfg.get('fallback_params')) or {}, 'on_exhaust': exhaust}
        if len(policies) > rc:
            policies.pop(next(iter(policies))); truncated = True
        return _result('recover', True, 'defined', counts={'policies': len(policies)},
                       rows=[{'policy_id': pid, 'app_id': target, 'action': exhaust}], truncated=truncated,
                       state=state, summary=f'run_control: recover define {pid}')
    if not aid:
        return _result('recover', False, err='decide requires app_id', state=state, summary='run_control: recover no app')
    kind = _clean(cfg.get('error_kind') or '*', 64)
    step = _clean(cfg.get('step') or p.get('run_id') or aid, 80)
    params = _parse_obj(p.get('result_json')) or {}
    explicit = _clamp(cfg.get('attempt', 0), 0, 0, 1000000); prior = _clamp(attempts.get(step, 0), 0, 0, 1000000)
    attempt = explicit if explicit > 0 else prior + 1; attempts[step] = max(prior, attempt)
    policy = None; matched = ''
    for key, cand in policies.items():
        if isinstance(cand, dict) and cand.get('app_id') == aid and (cand.get('error_kind') or '*') == kind:
            policy, matched = cand, key; break
    if policy is None:
        for key, cand in policies.items():
            if isinstance(cand, dict) and cand.get('app_id') == aid and (cand.get('error_kind') or '*') == '*':
                policy, matched = cand, key; break
    if policy is None:
        state['last'] = {'app_id': aid, 'action': 'skip', 'attempt': attempt, 'max_attempts': 1}
        return _result('recover', True, 'skip', counts={'attempt': attempt, 'max_attempts': 1},
                       extra={'action': 'skip'}, state=state, summary='run_control: recover no-policy skip')
    cap = policy['max_attempts']; backoff = policy['backoff']; exhaust = policy['on_exhaust']
    if attempt < cap:
        action = 'retry'; nxt = _jline({'app_id': aid, 'params': params}, cc * 4); reason = f'attempt {attempt}/{cap} retry'; wait = backoff
    elif exhaust == 'fallback':
        fallback = policy['fallback_app']
        if not fallback:
            return _result('recover', False, err=f"policy '{matched}' has fallback but no fallback_app", state=state, summary='run_control: recover no fallback')
        action = 'fallback'; nxt = _jline({'app_id': fallback, 'params': policy['fallback_params']}, cc * 4); reason = f'attempt {attempt}/{cap} fall back to {fallback}'; wait = backoff
    elif exhaust == 'skip':
        action = 'skip'; nxt = ''; reason = f'attempt {attempt}/{cap} skip'; wait = 0
    else:
        action = 'abort'; nxt = ''; reason = f'attempt {attempt}/{cap} abort'; wait = 0
    state['last'] = {'app_id': aid, 'action': action, 'attempt': attempt, 'max_attempts': cap}
    extra = {'action': action, 'resume_params': nxt, 'trace': f'  {reason} (matched={matched or "-"})'}
    if wait > 0:
        extra['wait_seconds'] = wait
    return _result('recover', True, action, counts={'attempt': attempt, 'max_attempts': cap},
                   rows=[{'policy_id': matched, 'app_id': aid, 'action': exhaust}], extra=extra,
                   truncated=truncated, state=state, summary=f'run_control: recover {action} {aid} {attempt}/{cap}')
def _classify(app, op, confirm, overrides):
    app = _clean(app, 64); op = _clean(op, 64); key = f'{app}.{op}' if op else app
    for candidate in (key, app):
        if candidate in overrides:
            effect = overrides[candidate]
            if effect not in _EFFECTS:
                return None, f'invalid effect_table value for {candidate!r}: {effect!r}'
            return effect, f'override: {candidate}'
    if key in _EXTERNAL or app in _EXTERNAL:
        return 'external_effect', 'outbound/scheduled side effect (may duplicate on replay)'
    if key in _IRREVERSIBLE or app in _IRREVERSIBLE:
        if (key in _CONFIRM or app in _CONFIRM) and confirm:
            return 'guarded_write', 'confirm path (dry-run/confirm honored)'
        if key in _CONFIRM or app in _CONFIRM:
            return 'irreversible', 'durable mutation without confirm (confirm_missing)'
        return 'irreversible', 'durable mutation with no built-in undo'
    if key in _GUARDED or app in _GUARDED:
        return 'guarded_write', 'bounded/guarded execution'
    # Fail closed: an app we do not know cannot be assumed side-effect-free.
    # Counting it as read_only made replay-safe / undo verdicts actively lie.
    return 'unclassified', 'unclassified side effects - confirm before replay'
def _mode_safety(op, p, state, rc, cc) -> dict:
    if op == 'clear':
        return _result('safety', True, 'cleared', state=state, summary='run_control: safety clear')
    if op != 'audit':
        return _result('safety', False, err=f'Invalid op: {op!r}', state=state, summary='run_control: safety bad op')
    raw = _parse_list(p.get('steps_json'))
    if not raw:
        return _result('safety', False, err="No steps to audit (empty 'steps_json')", state=state, summary='run_control: safety empty')
    overrides = _parse_obj((_parse_obj(p.get('policy_json')) or {}).get('effect_table')) or {}
    for key, value in list(overrides.items()):
        if value not in _EFFECTS:
            return _result('safety', False, err=f'invalid effect_table value for {key!r}: {value!r}', state=state, summary='run_control: safety bad table')
    name = _clean(p.get('goal'), 80) or 'audited_run'
    rows = []; counts = {e: 0 for e in _EFFECTS}; non = []; point_index = -1; truncated = len(raw) > rc; seen = set()
    for index, step in enumerate(raw[:rc]):
        if not isinstance(step, dict):
            truncated = True; continue
        label = _clean(step.get('label') or step.get('step') or f'step{index + 1}', 80) or f'step{index + 1}'
        if label in seen:
            return _result('safety', False, err=f'Duplicate step label: {label}', state=state, summary='run_control: safety duplicate')
        seen.add(label); app = _clean(step.get('app_id'), 64); sop = _clean(step.get('op'), 64); confirm = step.get('confirm') is True
        effect, reason = _classify(app, sop, confirm, overrides)
        if effect is None:
            return _result('safety', False, err=reason, state=state, summary='run_control: safety bad effect')
        counts[effect] += 1
        idempotent = effect == 'read_only' or (effect == 'guarded_write' and confirm)
        if effect in ('external_effect', 'irreversible', 'unclassified'):
            non.append(label)
            if point_index < 0:
                point_index = len(rows)
            if effect != 'unclassified':
                reason += ' | effect already applied - do not blind-retry'
        rows.append({'label': label, 'app_id': app, 'effect': effect, 'reason': _clean(reason, cc), 'idempotent': idempotent, 'confirm': confirm})
    if not rows:
        return _result('safety', False, err='No usable steps after validation.', state=state, summary='run_control: safety no rows')
    point = rows[point_index]['label'] if 0 <= point_index < len(rows) else ''
    replay_safe = point_index < 0
    prefix = [r['label'] for r in (rows[:point_index] if point_index >= 0 else rows)]
    checkpoint = _jline({'op': 'save', 'name': name, 'steps': raw[:rc]}, cc * 4)
    effect_app = rows[point_index]['app_id'] if point else (rows[0]['app_id'] if rows else '')
    recovery = _jline({'op': 'define', 'app_id': effect_app, 'max_attempts': 1 if point else 3, 'on_exhaust': 'abort'}, cc * 2)
    branch = _jline({'op': 'set', 'name': 'past_effect_gate', 'point_of_no_return': point, 'default_branch': 'halt'}, cc * 4)
    state['last_safety'] = {'rows': rows, 'point_of_no_return': point}
    lines = [f"Steps: {len(rows)}  RO: {counts['read_only']}  GW: {counts['guarded_write']}  EXT: {counts['external_effect']}  IRR: {counts['irreversible']}  UNK: {counts['unclassified']}  Replay-safe: {'yes' if replay_safe else 'no'}",
             f"  Point of no return: {point or '-'}"]
    for row in rows[:rc]:
        lines.append(f"  {row['effect']} {row['label']} ({row['app_id'] or '-'}) - {row['reason']}")
    text, was, _ = truncate_text('\n'.join(lines), max_chars=cc * 8, marker='...'); truncated = truncated or was
    return _result('safety', True, 'replay_safe' if replay_safe else point, counts=counts, rows=rows,
                   extra={'trace': text, 'effect_class': (rows[point_index]['effect'] if point else 'read_only'),
                          'point_of_no_return': point, 'resume_params': checkpoint, 'failure_list': prefix,
                          'checkpoint_params': checkpoint, 'recovery_params': recovery, 'branch_params': branch},
                   truncated=truncated, state=state, summary=f"run_control: safety steps={len(rows)} replay_safe={replay_safe}")
def _mode_undo(op, p, state, rc, cc) -> dict:
    if op == 'clear':
        return _result('undo', True, 'cleared', state=state, summary='run_control: undo clear')
    if op != 'plan':
        return _result('undo', False, err=f'Invalid op: {op!r}', state=state, summary='run_control: undo bad op')
    raw = _parse_list(p.get('steps_json'))
    if not raw:
        return _result('undo', False, err="No steps to plan (empty 'steps_json')", state=state, summary='run_control: undo empty')
    cfg = _parse_obj(p.get('policy_json')) or {}
    table = _parse_obj(cfg.get('undo_table')) or {}; undo_spec = {}
    for key, value in table.items():
        k = _clean(key, 80).lower(); value = _clean(value, 80).lower()
        if k:
            undo_spec[k] = value if value in _UNDOS else 'manual'
    report = _parse_obj(cfg.get('effect_report')) or state.get('last_safety') or {}
    effect_map = {}
    for row in (report.get('rows') or []) if isinstance(report, dict) else []:
        if isinstance(row, dict):
            label = _clean(row.get('label') or row.get('step'), 80); effect = _clean(row.get('effect'), 32)
            if label and effect in _EFFECTS:
                effect_map[label] = effect
    point = _clean(report.get('point_of_no_return'), 80) if isinstance(report, dict) else ''
    norm = []; seen = set(); truncated = len(raw) > rc
    for index, step in enumerate(raw[:rc]):
        if not isinstance(step, dict):
            truncated = True; continue
        label = _clean(step.get('label') or step.get('step') or f'step{index + 1}', 80) or f'step{index + 1}'
        if label in seen:
            return _result('undo', False, err=f'Duplicate step label: {label}', state=state, summary='run_control: undo duplicate')
        seen.add(label); app = _clean(step.get('app_id'), 64); sop = _clean(step.get('op'), 64)
        params = step.get('params') if isinstance(step.get('params'), dict) else {}
        norm.append({'label': label, 'app_id': app, 'op': sop, 'params': params})
    if not norm:
        return _result('undo', False, err='No usable steps after validation.', state=state, summary='run_control: undo no rows')
    fail = _clean(cfg.get('fail_at') or point or norm[-1]['label'], 80)
    index = next((i for i, s in enumerate(norm) if s['label'] == fail), None)
    if index is None:
        return _result('undo', False, err=f'Unknown fail_at step: {fail}', state=state, summary='run_control: undo bad fail_at')
    rows = []; manual = []; auto = 0
    for step in reversed(norm[:index]):
        app, sop, label, params = step['app_id'], step['op'], step['label'], step['params']
        key = f'{app}.{sop}' if sop else app
        effect = effect_map.get(label) or _BUILTIN_EFFECT.get(key) or _BUILTIN_EFFECT.get(app) or 'unclassified'
        kind = undo_spec.get(key) or undo_spec.get(app) or ''; undo_params = {}; reason = ''
        if not kind and app == 'write_to_file' and 'prior' in params:
            kind = 'restore'; undo_params = {'app_id': 'write_to_file', 'params': {'path': params.get('path', ''), 'content': params.get('prior', '')}}; reason = 'restore prior file content'
        if not kind and app == 'patch_apply' and sop in ('apply', '') and 'undo' in params:
            kind = 'inverse'; undo_params = {'app_id': 'patch_apply', 'params': {'diff': params.get('undo', ''), 'dry_run': True}}; reason = 'apply inverse diff (dry-run first)'
        if not kind and effect in ('external_effect', 'irreversible', 'unclassified'):
            kind = 'manual'; reason = 'no automated inverse - undo by hand'
        if not kind:
            kind = 'none'; reason = 'no state to unwind'
        if kind == 'restore' and not undo_params:
            undo_params = {'app_id': 'write_to_file', 'params': {'path': params.get('path', ''), 'content': params.get('prior', '')}}; reason = reason or 'restore prior file content (override)'
        if kind == 'inverse' and not undo_params:
            undo_params = {'app_id': 'patch_apply', 'params': {'diff': params.get('undo', ''), 'dry_run': True}}; reason = reason or 'apply inverse diff (override)'
        rows.append({'step': label, 'app_id': app, 'effect': effect, 'undo_kind': kind, 'undo_params': undo_params, 'reason': _clean(reason, cc)})
        if kind == 'manual':
            manual.append(label)
        if kind in ('restore', 'inverse'):
            auto += 1
    rows = rows[:rc]; reversible = not manual; ready = bool(rows) and reversible and auto > 0
    steps = [{'app_id': r['undo_params'].get('app_id', ''), 'params': r['undo_params'].get('params', {})} for r in rows if r['undo_kind'] in ('restore', 'inverse') and r['undo_params']]
    plan = _jline({'op': 'save', 'name': 'rollback_undo', 'steps': steps[:rc]}, cc * 6)
    gate = _jline({'op': 'set', 'name': 'rollback_gate', 'manual_steps': manual[:rc], 'ready': ready}, cc * 4)
    focus = _jline({'step': manual[0], 'effect': next((r['effect'] for r in rows if r['step'] == manual[0]), '')}, cc * 2) if manual else ''
    lines = [f"Steps: {len(norm)}  Undo: {len(rows)}  Auto: {auto}  Manual: {len(manual)}  Reversible: {'yes' if reversible else 'no'}  Ready: {'yes' if ready else 'no'}",
             f"  Point of no return: {point or '-'}"]
    for row in rows[:rc]:
        lines.append(f"  {row['undo_kind']} {row['step']} ({row['app_id'] or '-'}) - {row['reason']}")
    text, was, _ = truncate_text('\n'.join(lines), max_chars=cc * 8, marker='...'); truncated = truncated or was
    return _result('undo', True, 'ready' if ready else ('manual' if manual else 'reversible'),
                   counts={'steps': len(norm), 'undo': len(rows), 'auto': auto, 'manual': len(manual)}, rows=rows,
                   extra={'trace': text, 'undo_steps': plan, 'point_of_no_return': point, 'resume_params': gate,
                          'failure_list': manual, 'plan_params': plan, 'gate_params': gate, 'focus_hint': focus},
                   truncated=truncated, state=state, summary=f"run_control: undo steps={len(norm)} undo={len(rows)} auto={auto} manual={len(manual)}")
def execute_run_control(params: dict, handler=None) -> dict:
    p = params if isinstance(params, dict) else {}; mode = _clean(p.get('mode'), 16).lower()
    if mode not in _MODES:
        return _result('run_control', False, err=f'Unknown mode: {mode!r} (want one of {_MODES}).')
    config = _app_config(p, handler)
    rc = _clamp(p.get('max_rows', config.get('max_rows', 20)), 20, 1, 60)
    cc = _clamp(p.get('max_chars', config.get('max_chars', 300)), 300, 1, 1000)
    agent_id = _clean(p.get('agent_id'), 64); op = _clean(p.get('op') or 'run', 24).lower()
    if op == 'run':
        op = {'trace': 'report', 'budget': 'report', 'checkpoint': 'resume', 'memo': 'get', 'recover': 'decide', 'safety': 'audit', 'undo': 'plan'}[mode]
    raw = p.get('state_json')
    if raw in (None, ''):
        raw = None
        for tab in _live_tabs(getattr(handler, 'ctx', None), agent_id,
                            tab_label=p.get('_tab_label') or None):
            if tab['app_id'] == _APP_ID and (not p.get('_tab_label') or tab['tab_label'] == p.get('_tab_label')):
                candidate = tab['params'].get('state_json')
                if candidate:
                    raw = candidate; break
        if raw is None and not p.get('_tab_label'):
            # Issue #537: the agent-global map is only a fallback for
            # tab-less calls; a fresh labeled tab must read empty.
            raw = _STATE.get(agent_id, {})
    state = _seed_state(raw)
    engines = {'trace': _mode_trace, 'budget': _mode_budget, 'checkpoint': _mode_checkpoint, 'memo': _mode_memo,
               'recover': _mode_recover, 'safety': _mode_safety, 'undo': _mode_undo}
    result = engines[mode](op, p, state, rc, cc); result['op'] = op
    _STATE[agent_id] = dict(state)
    return result
def generate_run_control_interface(params: dict, tab_label: Optional[str] = None) -> str:
    p = params if isinstance(params, dict) else {}; result = p.get('result') or p.get('last_result')
    res = result if isinstance(result, dict) else {}; mode = _clean(res.get('mode') or p.get('mode'), 16) or 'trace'
    op = _clean(p.get('op') or res.get('op'), 24); rid = _clean(p.get('run_id') or res.get('run_id'), 80)
    request = [f'  Mode: {mode}']
    if op:
        request.append(f'  Op: {op}')
    if rid:
        request.append(f'  Run: {rid}')
    def success_lines(r: dict):
        lines = [f"  Verdict: {r.get('verdict', '-')}  " + '  '.join(f'{k}={v}' for k, v in (r.get('counts') or {}).items())]
        for row in (r.get('rows') or [])[:6]:
            lines.append('  - ' + _jline(row, 160))
        if r.get('trace'):
            lines.append('  ' + _clean(r['trace'], 600).replace('\n', ' | '))
        for key in ('resume_params', 'cached_result', 'undo_steps'):
            if r.get(key):
                lines.append(f'  {key}: {_jline(r[key], 200)}')
        if r.get('point_of_no_return'):
            lines.append(f"  Point of no return: {r['point_of_no_return']}")
        if r.get('truncated'):
            lines.append('  (capped)')
        return lines
    hint = 'Not executed yet. Run execute with {"mode":"trace","op":"start","run_id":"r1","goal":"..."}.'
    text = build_interface(_APP_ID, tab_label, request, res if res else None, success_lines, hint)
    out, _, _, _ = truncate_lines(text, max_lines=50, max_chars=10000)
    return out
class RunControlHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_run_control_interface(params, tab_label=tab_label)
    def execute(self, params: dict) -> dict:
        p = params if isinstance(params, dict) else {}; agent_id = _clean(p.get('agent_id'), 64)
        tab_label = p.get('_tab_label') or p.get('tab_label'); result = execute_run_control(p, self)
        if tab_label and result.get('success'):
            # Tab is authoritative; tab-less/offline callers still get state_json.
            sj = result.pop('state_json', '')
            stored = {k: v for k, v in result.items() if not k.startswith('_') and k != 'state_json'}
            result['_update_tabs'] = [{'app_id': _APP_ID, 'tab_label': tab_label,
                                      'params': {'result': stored, 'state_json': sj, 'agent_id': agent_id}}]
        return result
    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get('past_action_summary') or f"run_control: {result.get('mode', '?')}"
