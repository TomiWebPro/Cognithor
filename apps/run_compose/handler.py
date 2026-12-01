"""Compose a run without executing it: eight modes over one shared stdlib engine."""
from __future__ import annotations
import json, math, re, time, unicodedata
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.records import get_dotted
from core.app.app_manager import AppHandler
_APP_ID = 'run_compose'; _MODES = ('route', 'merge', 'repeat', 'capture', 'match', 'select', 'decompose', 'plan')
_COND_OPS = ('eq', 'ne', 'contains', 'gt', 'lt', 'exists'); _STRATEGIES = ('all_agree', 'majority', 'first_success', 'by_label', 'prefer', 'union')
_CONTROL_RE = re.compile('[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\x7f]'); _TOKEN_RE = re.compile('[a-z0-9_]+')
_NON_ALNUM = re.compile('[^a-z0-9]+'); _KV_RE = re.compile('([A-Za-z_][A-Za-z0-9_.-]*)\\s*=\\s*(\\"[^\\"]*\\"|\'[^\']*\'|[^\\s,;]+)')
_DEPT_PHASE = {'net': 0, 'media': 1, 'dev': 2, 'mem': 3, 'fs': 4}; _MISSING = object()
_TODO = '<TODO>'; _VERB_INTENTS = ((('fetch', 'get', 'read', 'search', 'retrieve'), 'fetch'), (('list', 'enumerate'), 'list'), (('compare', 'diff'), 'compare'), (('compute', 'calculate', 'count'), 'compute'), (('verify', 'check', 'ensure'), 'verify'), (('save', 'store', 'write'), 'save'))
_CONNECTORS = ('after that', 'and finally', 'then', 'and', ';', ','); _STOP_RECIPE = frozenset('a an the and or but if then to of for in on at by with from as is are was were be been being it its this that these those i you he she we they them my your our their me us do does did have has had will would can could should may might must not no so up out about into over after before between each all any some more most other new using use used please how what which who when where why goal task need want a1'.split())
_STOP_CATALOG = frozenset('the and for with that this from into have has our your you are was were will can should use using get set make all any not but its how what which when where then than each per via out up down more most some such also just'.split()); _EMPTY_HINT = 'Not executed yet. Run execute with {"mode":"decompose","context":{"goal":"fetch sources, then save a report"}}.'
_STATE: dict = {}
def _clamp(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))
#201: local stand-in for gate-owned apps/_lib/params.py::coerce_float (NaN/±inf guard + clamp).
def _clamp_float(value, default: float, lo: float, hi: float) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        n = default
    if math.isnan(n) or math.isinf(n):
        n = default
    return max(lo, min(hi, n))
def _clean(value, cap: int=200) -> str:
    text = str(value or '').replace('\r\n', '\n').replace('\r', '\n').replace('\x00', ''); text = _CONTROL_RE.sub(' ', text)
    text, _, _ = truncate_text(text, max_chars=cap, marker='...')
    return text.strip()
def _capped(value, cap: int):
    if value is None or isinstance(value, (bool, int, float)):
        return (value, False)
    text = str(value).replace('\r\n', '\n').replace('\r', '\n').replace('\x00', ''); text = _CONTROL_RE.sub(' ', text).strip()
    out, was, _ = truncate_text(text, max_chars=cap, marker='...')
    return (out, was or out != text)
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
def _json_line(obj, cap: int) -> str:
    """Variant: default=str + truncate_text(marker='...') (issue #158 stand-in).

    Local until gate lands apps._lib.output.json_line; keep output byte-identical.
    """
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(',', ':'), default=str)
    except (TypeError, ValueError):
        text = str(obj)
    text, _, _ = truncate_text(text, max_chars=cap, marker='...')
    return text
def _norm(value):
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'true' if value else 'false'
    return str(value)
def _eval_cond(cond: dict, ctx: dict):
    op, field, exp = (cond.get('op'), cond.get('field'), cond.get('value')); actual = ctx.get(field, _MISSING)
    if op == 'exists':
        return (actual is not _MISSING and actual not in (None, '', [], {}), _norm(actual) if actual is not _MISSING else '(missing)')
    if actual is _MISSING:
        return (False, '(missing)')
    if op in ('eq', 'ne'):
        eq = _norm(actual) == _norm(exp)
        return (eq if op == 'eq' else not eq, _norm(actual))
    if op == 'contains':
        found = exp in actual if isinstance(actual, (list, tuple, set)) else _norm(exp) in _norm(actual)
        return (found, _norm(actual))
    if op in ('gt', 'lt'):
        try:
            a, e = (float(actual), float(exp))
        except (TypeError, ValueError):
            a, e = (_norm(actual), _norm(exp))
        return (a > e if op == 'gt' else a < e, _norm(actual))
    return (False, _norm(actual))
def _norm_conds(raw, maxn: int):
    items = _parse_list(raw)
    if items is None:
        return None
    out = []
    for c in items[:maxn]:
        if not isinstance(c, dict):
            return None
        op, field = (_clean(c.get('op'), 16), _clean(c.get('field'), 64))
        if op not in _COND_OPS or not field:
            return None
        out.append({'field': field, 'op': op, 'value': c.get('value')})
    return out
def _clean_ctx(raw, cap: int, live: Optional[dict]=None) -> dict:
    obj = _parse_obj(raw) or {}
    if isinstance(live, dict):
        for key, value in live.items():
            obj.setdefault(key, value)
    out = {}
    for key, value in obj.items():
        out[_clean(key, 64)] = _capped(value, cap)[0]
    return out
def _canon(value) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=str)
    except (TypeError, ValueError):
        return repr(value)
def _distinct(values):
    seen, out = (set(), [])
    for item in values:
        key = _canon(item)
        if key not in seen:
            seen.add(key); out.append(item)
    return out
def _as_list(raw):
    if isinstance(raw, list):
        return raw or []
    if isinstance(raw, tuple):
        return list(raw)
    from apps._lib.params import as_list_result as _as_list_result
    data, _err = _as_list_result(raw)
    return data if data is not None else []
def _names(value) -> list:
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, dict):
        value = list(value)
    return [str(x).strip() for x in value if str(x).strip()] if isinstance(value, (list, tuple)) else []
def _resolve(obj, dotted: str):
    # Issue #448: thin adapter preserving the (value, found) order and the
    # legacy whole-object empty path; the shared helper restores the depth
    # cap. Negative indices stay rejected exactly as before (the old
    # `idx < 0` guard), so allow_negative is off.
    if not [s for s in str(dotted or "").split(".") if s]:
        return (obj, True)
    found, value = get_dotted(obj, dotted)
    return (value, found)
def _seed_state(raw) -> dict:
    obj = _parse_obj(raw)
    if not isinstance(obj, dict):
        obj = {}
    state = {'gates': {}, 'loops': {}, 'snapshots': {}, 'current': '', 'board': {}, 'catalog': []}
    for key in state:
        if key in obj:
            state[key] = obj[key]
    for key in ('gates', 'loops', 'snapshots', 'board'):
        if not isinstance(state[key], dict):
            state[key] = {}
    if not isinstance(state['catalog'], list):
        state['catalog'] = []
    return state
def _state_str(state: dict) -> str:
    return _json_line(state, 12000)
def _field(rec, name: str, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:
        return rec[name]
    except Exception:
        return getattr(rec, name, default)
def _live_tabs(ctx, agent_id: str, limit: int=40, tab_label=None) -> list:
    # Issue #273: use only the sanctioned ctx.list_open_tabs accessor. The old
    # silent fallback to ctx._agent_app_mgr.list_open_apps was dead (no such
    # method exists) and swallowed transient errors as "no tabs".
    if not agent_id or ctx is None:
        return []
    # Issue #537: a labeled read must be precise — the capped prefix scan can
    # miss the tab once the agent has many tabs open.
    if tab_label:
        try:
            finder = getattr(ctx, 'find_open_tab', None)
            row = finder(agent_id, _APP_ID, tab_label) if callable(finder) else None
        except Exception:
            row = None
        if not isinstance(row, dict):
            return []
        params = _parse_obj(row.get('params')) or {}
        return [{'app_id': _clean(row.get('app_id', ''), 64),
                 'tab_label': _clean(row.get('tab_label', ''), 80) or None,
                 'params': params}]
    raw = ctx.list_open_tabs(agent_id, max_tabs=limit) or []
    out = []
    for tab in raw[:limit]:
        params = _parse_obj(_field(tab, 'params')) or {}; out.append({'app_id': _clean(_field(tab, 'app_id'), 64), 'tab_label': _clean(_field(tab, 'tab_label'), 80) or None, 'params': params})
    return out
def _app_config(params: dict, handler) -> dict:
    cfg = params.get('_app_config')
    if isinstance(cfg, dict):
        return cfg
    try:
        return getattr(handler, 'ctx').get_app_config(params.get('agent_id', ''), _APP_ID) or {}
    except Exception:
        return {}
def _result(mode, ok, verdict='', counts=None, rows=None, err='', extra=None, truncated=False, state=None, summary='') -> dict:
    result = {'success': ok, 'mode': mode, 'verdict': verdict, 'counts': counts or {}, 'rows': rows or [], 'branch_params': '', 'merged_json': '', 'conflict_audit': '', 'next_params': '', 'recipe_steps': '', 'shortlist': [], 'skeleton': [], 'subgoals': [], 'criteria': [], 'progress': '', 'truncated': truncated, 'error': err, 'state_json': _state_str(state) if state is not None else ''}
    if extra:
        result.update(extra)
    result['past_action_summary'] = summary or (f'run_compose: {mode} -> {verdict}' if ok else f'run_compose failed: {err}')
    return result
def _mode_route(op, p, state, rows_cap, chars_cap) -> dict:
    gates = state['gates']; op = op if op in ('set', 'eval', 'list', 'get', 'clear') else 'eval'
    name = _clean(p.get('name') or p.get('context', {}).get('name'), 64); truncated = False
    if op == 'clear':
        state['gates'] = {}
        return _result('route', True, 'cleared', counts={'sets': 0}, state=state)
    if op == 'list':
        rows = [{'name': k, 'branches': list(v.get('branches', {})), 'default_branch': v.get('default_branch', '')} for k, v in gates.items()][:rows_cap]
        return _result('route', True, 'listed', counts={'sets': len(gates)}, rows=rows, state=state)
    if op == 'set':
        raw = _parse_obj(p.get('branches'))
        if not name or not raw:
            return _result('route', False, err="op=set requires a non-empty 'name' and 'branches'.", state=state)
        shared = _norm_conds(p.get('conditions'), 12)
        if shared is None:
            return _result('route', False, err='conditions must be a list of {field,op,value}.', state=state)
        norm = {}
        for bname, spec in list(raw.items())[:rows_cap]:
            bname = _clean(bname, 64)
            if not bname or not isinstance(spec, dict):
                continue
            target = _clean(spec.get('app_id'), 64)
            if not target:
                continue
            raw_conds = spec.get('conditions') if spec.get('conditions') is not None else shared or []; conds = _norm_conds(raw_conds, 12)
            if conds is None:
                continue
            norm[bname] = {'app_id': target, 'params': _parse_obj(spec.get('params')) or {}, 'conditions': conds}
        truncated = len(raw) > rows_cap; default = _clean(p.get('default_branch') or p.get('context', {}).get('default_branch'), 64)
        if not default or default not in norm:
            return _result('route', False, err=f'default_branch {default!r} must name one of the branches.', state=state)
        gates[name] = {'branches': norm, 'default_branch': default}; chosen = norm[default]
        return _result('route', True, default, counts={'branches': len(norm)}, rows=[{'name': k, 'app_id': v['app_id'], 'conditions': v['conditions']} for k, v in norm.items()], extra={'branch_params': _json_line({'app_id': chosen['app_id'], 'params': chosen['params']}, chars_cap)}, truncated=truncated, state=state)
    gate = gates.get(name)
    if gate is None:
        return _result('route', False, err=f"Unknown branch set: {name or '(none)'} (run op=set first).", state=state)
    if op == 'get':
        return _result('route', True, 'get', counts={'branches': len(gate.get('branches', {}))}, rows=list(gate.get('branches', {})), state=state)
    ctx = _clean_ctx(p.get('context'), chars_cap)
    if not ctx:
        return _result('route', False, err="op=eval requires a non-empty 'context'.", state=state)
    winner, matched, used_default = (None, [], False)
    for bname, spec in gate.get('branches', {}).items():
        hits, ok = ([], True)
        for cond in spec.get('conditions', []):
            passed, actual = _eval_cond(cond, ctx); hits.append({**cond, 'actual': actual})
            if not passed:
                ok = False; break
        if ok:
            winner, matched = ((bname, spec), hits); break
    if winner is None:
        default = gate.get('default_branch', ''); spec = gate.get('branches', {}).get(default)
        if spec is None:
            return _result('route', False, err=f'Default branch {default!r} is missing from the gate.', state=state)
        winner, matched, used_default = ((default, spec), [], True)
    bname, spec = winner; params = _json_line({'app_id': spec.get('app_id', ''), 'params': spec.get('params', {})}, chars_cap)
    return _result('route', True, bname, counts={'branches': len(gate.get('branches', {})), 'matched': len(matched), 'used_default': int(used_default)}, rows=matched, extra={'branch_params': params, 'next_params': params}, truncated=truncated, state=state)
def _mode_repeat(op, p, state, rows_cap, chars_cap) -> dict:
    loops = state['loops']; op = op if op in ('start', 'step', 'list', 'get', 'clear') else 'step'
    ctx_in = p.get('context') if isinstance(p.get('context'), dict) else {}; name = _clean(p.get('name') or ctx_in.get('name'), 64)
    if op == 'clear':
        state['loops'] = {}
        return _result('repeat', True, 'cleared', counts={'loops': 0}, state=state)
    if op == 'list':
        rows = [{'name': k, 'app_id': v.get('app_id', ''), 'iteration': v.get('iteration', 0), 'max_iterations': v.get('max_iterations', 3), 'done': bool(v.get('done'))} for k, v in loops.items()][:rows_cap]
        return _result('repeat', True, 'listed', counts={'loops': len(loops)}, rows=rows, state=state)
    if op == 'start':
        loop_def = p.get('loop') if isinstance(p.get('loop'), dict) else {}; target = _clean(loop_def.get('app_id') or p.get('app_id'), 64)
        if not name or not target:
            return _result('repeat', False, err="op=start requires 'name' and loop.app_id.", state=state)
        conds = _norm_conds(loop_def.get('stop_conditions') if loop_def.get('stop_conditions') is not None else p.get('conditions'), 12)
        if conds is None:
            return _result('repeat', False, err='stop_conditions must be a list of {field,op,value}.', state=state)
        cap = _clamp(loop_def.get('max_iterations', 3), 3, 1, 20); loops[name] = {'app_id': target, 'params': _parse_obj(loop_def.get('params')) or {}, 'iteration_field': _clean(loop_def.get('iteration_field'), 64) or 'iteration', 'max_iterations': cap, 'stop_conditions': conds, 'iteration': 0, 'done': False, 'done_reason': ''}
        return _result('repeat', True, 'continue', counts={'iteration': 0, 'max_iterations': cap}, rows=[loops[name]], state=state)
    loop = loops.get(name)
    if loop is None:
        return _result('repeat', False, err=f"Unknown loop: {name or '(none)'} (run op=start first).", state=state)
    cap = _clamp(loop.get('max_iterations'), 3, 1, 20); iteration = int(loop.get('iteration', 0) or 0)
    if loop.get('done'):
        return _result('repeat', True, loop.get('done_reason') or 'max_iterations', counts={'iteration': iteration, 'max_iterations': cap}, rows=[loop], state=state)
    if op == 'get':
        return _result('repeat', True, loop.get('done_reason') or 'continue', counts={'iteration': iteration, 'max_iterations': cap}, rows=[loop], state=state)
    ctx = _clean_ctx(p.get('context'), chars_cap)
    if not ctx:
        return _result('repeat', False, err="op=step requires a non-empty 'context'.", state=state)
    hit = bool(loop.get('stop_conditions'))
    for cond in loop.get('stop_conditions', []):
        passed, _ = _eval_cond(cond, ctx)
        if not passed:
            hit = False; break
    if hit:
        loop.update(done=True, done_reason='stop_condition')
        return _result('repeat', True, 'stop_condition', counts={'iteration': iteration, 'max_iterations': cap, 'stop': 1}, rows=[loop], state=state)
    if iteration >= cap:
        loop.update(done=True, done_reason='max_iterations')
        return _result('repeat', True, 'max_iterations', counts={'iteration': iteration, 'max_iterations': cap}, rows=[loop], state=state)
    iteration += 1; params = dict(loop.get('params') or {})
    params[loop.get('iteration_field', 'iteration')] = iteration; nxt = _json_line({'app_id': loop.get('app_id', ''), 'params': params}, chars_cap)
    loop['iteration'] = iteration
    if iteration >= cap:
        loop.update(done=True, done_reason='max_iterations')
    return _result('repeat', True, 'continue', counts={'iteration': iteration, 'max_iterations': cap}, rows=[loop], extra={'branch_params': nxt, 'next_params': nxt}, state=state)
def _resolve_field(field: dict, values: list, chars: int) -> tuple:
    if not values:
        if field.get('has_default'):
            return (True, field.get('default'), '', 'default applied')
        return (False, None, '', 'no successful branch supplied this field')
    if len(_distinct([v['value'] for v in values])) == 1:
        return (True, values[0]['value'], values[0]['label'], 'all values agree')
    strategy = field.get('strategy', 'all_agree'); winner, wlabel, reason = (None, '', 'unknown strategy')
    if strategy == 'all_agree':
        reason = 'values disagree; all_agree requires consensus'
    elif strategy == 'first_success':
        winner, wlabel, reason = (values[0]['value'], values[0]['label'], 'first successful branch')
    elif strategy == 'majority':
        counts = {}
        for v in values:
            key = _canon(v['value'])
            if key not in counts:
                counts[key] = [0, v['value'], v['label']]
            counts[key][0] += 1
        count, winner, wlabel = max(counts.values(), key=lambda c: c[0]); reason = f'majority ({count}/{len(values)})' if count * 2 > len(values) else f'no strict majority ({count}/{len(values)})'
        if count * 2 <= len(values):
            winner, wlabel = (None, '')
    elif strategy in ('by_label', 'prefer'):
        labels = (field.get('labels') if strategy == 'by_label' else field.get('priority')) or field.get('priority') or field.get('labels') or []
        for lbl in labels:
            for v in values:
                if str(v['label']).lower() == str(lbl).lower():
                    winner, wlabel = (v['value'], v['label']); break
            if winner is not None:
                break
        reason = f'preferred label {wlabel}' if winner is not None else 'no preferred label present'
    elif strategy == 'union':
        out, seen = ([], set())
        for v in values:
            for item in v['value'] if isinstance(v['value'], list) else [v['value']]:
                key = _canon(item)
                if key not in seen:
                    seen.add(key); out.append(item)
        winner, reason = (out, f'union of {len(out)} distinct value(s)')
    resolved = winner is not None
    if not resolved and field.get('has_default'):
        winner, wlabel, resolved = (field.get('default'), '', True); reason = f'{reason}; default applied'
    return (resolved, winner, wlabel, _clean(reason, chars))
def _merge_compute(branches_raw, rules_raw, strategy, state, rows_cap, chars_cap, name):
    branches = _as_list(branches_raw)
    if not branches:
        return (None, 'branches must be a non-empty list of {label,status,result}.')
    ok_status = {s.strip().lower() for s in str(strategy[1]).split(',') if s.strip()} if isinstance(strategy, tuple) else {'ok', 'done', 'success', 'passed'}; strategy = strategy[0] if isinstance(strategy, tuple) else strategy
    successful, failed = ([], [])
    for br in branches[:rows_cap]:
        if not isinstance(br, dict):
            continue
        label = _clean(br.get('label') or br.get('step') or br.get('name'), 80) or 'branch'; status = _clean(br.get('status'), 32).lower()
        result = _parse_obj(br.get('result')) if isinstance(br.get('result'), str) else br.get('result')
        if status and status not in ok_status:
            failed.append(label)
        else:
            successful.append((label, result if isinstance(result, dict) else {}))
    rules = _as_list(rules_raw); fields = []
    for rule in rules:
        if isinstance(rule, str):
            rule = {'name': rule}
        if not isinstance(rule, dict):
            continue
        fname = _clean(rule.get('name') or rule.get('field'), 80)
        if not fname:
            continue
        fields.append({'name': fname, 'source_path': _clean(rule.get('source_path'), 120), 'strategy': _clean(rule.get('strategy'), 24).lower() or strategy, 'has_default': 'default' in rule, 'default': rule.get('default'), 'labels': _names(rule.get('labels')), 'priority': _names(rule.get('priority'))})
    if not fields:
        seen = set()
        for _, result in successful:
            for key in result:
                if key not in seen:
                    seen.add(key); fields.append({'name': key, 'source_path': '', 'strategy': strategy, 'has_default': False, 'default': None, 'labels': [], 'priority': []})
    if not fields:
        return (None, 'no fields to reconcile (branches carried no result keys).')
    merged, conflicts, unresolved, resolved_count = ({}, [], [], 0)
    for field in fields[:rows_cap]:
        values = []
        for label, result in successful:
            if field['source_path']:
                value, found = _resolve(result, field['source_path'])
                if found:
                    values.append({'label': label, 'value': value})
            elif field['name'] in result:
                values.append({'label': label, 'value': result[field['name']]})
        if not values and (not field['has_default']):
            continue
        resolved, winner, wlabel, reason = _resolve_field(field, values, chars_cap)
        if len(_distinct([v['value'] for v in values])) > 1:
            row = {'field': field['name'], 'values': values[:rows_cap], 'strategy': field['strategy'], 'resolved': resolved, 'reason': reason}
            if resolved:
                row['winner_label'] = wlabel; resolved_count += 1
            conflicts.append(row)
        if resolved:
            merged[field['name']] = winner
        else:
            unresolved.append(field['name'])
    ready = bool(successful) and (not unresolved); counts = {'branches': len(branches), 'success': len(successful), 'fields': len(fields), 'conflicts': len(conflicts), 'resolved': resolved_count}
    extra = {'merged_json': _json_line(merged, chars_cap * 4), 'conflict_audit': _json_line(conflicts, chars_cap * 6), 'next_params': _json_line({'op': 'score', 'results': {'run_compose': {'ready': ready}}}, chars_cap * 6)}
    return ({'counts': counts, 'rows': conflicts, 'verdict': 'ready' if ready else 'unresolved', 'truncated': len(branches) > rows_cap or len(fields) > rows_cap, 'extra': extra, 'failed': failed, 'unresolved': unresolved}, None)
def _mode_merge(op, p, state, rows_cap, chars_cap, config=None) -> dict:
    cfg = config if isinstance(config, dict) else {}
    strategy = _clean(p.get('strategy', config.get('strategy', '')), 24).lower()
    strategy = strategy if strategy in _STRATEGIES else 'all_agree'
    statuses = _clean(p.get('success_statuses'), 200) or 'ok,done,success,passed'
    if op == 'clear':
        state.update(snapshots={}, current='')
        return _result('merge', True, 'cleared', counts={'snapshots': 0}, state=state)
    if op == 'list':
        rows = [{'label': k, 'count': len(_as_list(v.get('branches')))} for k, v in state['snapshots'].items()][:rows_cap]
        return _result('merge', True, 'listed', counts={'snapshots': len(state['snapshots'])}, rows=rows, state=state)
    if op == 'set':
        name = _clean(p.get('name') or p.get('context', {}).get('name'), 80) or 'current'; state['snapshots'][name] = {'branches': _as_list(p.get('branches')), 'fields': _as_list(p.get('conditions')), 'strategy': strategy, 'statuses': statuses}
        state['current'] = name
        return _result('merge', True, name, counts={'snapshots': len(state['snapshots'])}, state=state)
    if op == 'run':
        key = _clean(p.get('name') or state.get('current'), 80); snap = state['snapshots'].get(key)
        if snap is None:
            return _result('merge', False, err=f'No stored snapshot {key!r}; use op=set first.', state=state)
        branches, rules = (snap['branches'], snap['fields']); strat = (snap.get('strategy', strategy), snap.get('statuses', statuses))
    else:
        branches, rules = (p.get('branches'), p.get('conditions')); strat = (strategy, statuses)
    report, err = _merge_compute(branches, rules, strat, state, rows_cap, chars_cap, _clean(p.get('name'), 80))
    if err:
        return _result('merge', False, err=err, state=state)
    state['last'] = {'ready': report['verdict'] == 'ready', 'counts': report['counts']}
    return _result('merge', True, report['verdict'], counts=report['counts'], rows=report['rows'], extra=report['extra'], truncated=report['truncated'], state=state)
def _mode_capture(op, p, state, rows_cap, chars_cap) -> dict:
    if op not in ('capture', 'clear'):
        return _result('capture', False, err='Invalid op; use capture|clear.', state=state)
    name = _clean(p.get('name') or p.get('context', {}).get('name'), 80) or 'captured'; title = _clean(p.get('title') or p.get('context', {}).get('title'), 240)
    ctx = p.get('context') if isinstance(p.get('context'), dict) else {}
    if op == 'clear':
        return _result('capture', True, 'cleared', state=state)
    report = _parse_obj(p.get('recipes')) or _parse_obj(ctx.get('run')) or {}; steps_raw = _as_list(report.get('steps'))
    if not steps_raw:
        return _result('capture', False, err='recipes must be a run report {steps:[...]}.', state=state)
    handoff = _parse_obj(ctx.get('handoff')) or {}; contracts = _parse_obj(ctx.get('contract')) or {}
    mode = _clean(p.get('param_mode'), 16).lower(); mode = mode if mode in ('tokenize', 'literal', 'both') else 'tokenize'
    produced, tokens, gaps, out_steps = ({}, [], [], [])
    for index, step in enumerate(steps_raw[:rows_cap]):
        if not isinstance(step, dict):
            continue
        label = _clean(step.get('step') or step.get('label') or f'step{index + 1}', 80) or f'step{index + 1}'; app_id = _clean(step.get('app_id') or step.get('step'), 64)
        tab_label = _clean(step.get('tab_ref') or step.get('step'), 80); summary = _clean(step.get('summary'), chars_cap * 4)
        params = {}
        for key, value in _KV_RE.findall(summary):
            params[_clean(key, 64)] = {'value': _clean(value, chars_cap), 'source': 'summary'}
        accepts = contracts.get(app_id, {}); accepts = accepts.get('accepts', []) if isinstance(accepts, dict) else []
        for key in _as_list(accepts):
            key = _clean(key, 64)
            if key and key not in params and (key in handoff):
                params[key] = {'value': _clean(handoff[key], chars_cap), 'source': 'handoff:' + key}
        emitted = {}
        for key, info in params.items():
            literal, token = (info['value'], '')
            if mode in ('tokenize', 'both') and literal in produced:
                earlier, field = produced[literal]; token = '{{' + earlier + '.' + field + '}}'
                row = {'token': token, 'from_step': earlier, 'field': field}
                if row not in tokens:
                    tokens.append(row)
            if token:
                emitted[key] = token
                if mode == 'both':
                    emitted[key + '_literal'] = literal
            else:
                emitted[key] = literal
        if not emitted:
            gaps.append({'step': label, 'app_id': app_id, 'reason': 'no recoverable params from summary or handoff/contract', 'hint': 'handoff_card.capture an earlier value, or add a contract_ledger accepts key'})
        out_steps.append({'app_id': app_id, 'tab_label': tab_label or label, 'params': emitted, 'source': summary}); scan = summary + ' ' + tab_label + ' ' + app_id
        for field, value in handoff.items():
            literal = _clean(value, chars_cap)
            if literal and literal in scan and (literal not in produced):
                produced[literal] = (label, _clean(field, 64))
    if not out_steps:
        return _result('capture', False, err='No usable steps could be built from the report.', state=state)
    tokens, gaps = (tokens[:rows_cap], gaps[:rows_cap]); save = {'op': 'save', 'name': name, 'title': title, 'steps': out_steps}
    known = list(dict.fromkeys((s['app_id'] for s in out_steps if s['app_id'])))[:rows_cap]; extra = {'recipe_steps': _json_line(out_steps, chars_cap * 10), 'next_params': _json_line(save, chars_cap * 12), 'rows': out_steps}
    return _result('capture', True, 'captured', counts={'steps': len(out_steps), 'tokens': len(tokens), 'gaps': len(gaps)}, rows=out_steps, extra=extra, truncated=len(steps_raw) > rows_cap or len(tokens) > rows_cap, state=state)
# #233: local stand-in for gate-owned apps/_lib/text.py::word_tokens
def _word_fold(value):
    return unicodedata.normalize("NFKC", str(value or '')).casefold()
def _recipe_tokens(text: str) -> list:
    return [t for t in _TOKEN_RE.findall(_word_fold(text)) if t not in _STOP_RECIPE and len(t) > 1]
def _catalog_tokens(text: str, stopwords: bool) -> list:
    low = _word_fold(text); out = []
    for tok in _NON_ALNUM.split(low):
        if len(tok) >= 3 and (not stopwords or tok not in _STOP_CATALOG) and (tok not in out):
            out.append(tok)
    return out
def _add_token(bag: dict, text: str, weight: int, source: str) -> None:
    for tok in set(_recipe_tokens(text)):
        if tok not in bag or weight > bag[tok][0]:
            bag[tok] = (weight, source)
def _mode_match(op, p, state, rows_cap, chars_cap) -> dict:
    ctx = p.get('context') if isinstance(p.get('context'), dict) else {}; goal = _clean(p.get('goal') or ctx.get('goal'), chars_cap)
    if op == 'clear':
        return _result('match', True, 'cleared', state=state)
    if op not in ('rank', 'clear'):
        return _result('match', False, err=f'Invalid op: {op!r}. Use rank|clear.', state=state)
    if not goal:
        return _result('match', False, err="A non-empty 'goal' is required to rank recipes.", state=state)
    recipes = _as_list(p.get('recipes'))
    if not recipes:
        return _result('match', False, err='recipes must be a non-empty list of {name,steps}.', state=state)
    goal_tokens = list(dict.fromkeys(_recipe_tokens(goal)))
    if not goal_tokens:
        return _result('match', False, err='The goal has no usable content tokens.', state=state)
    min_score = _clamp(ctx.get('min_score', 1), 1, 0, 100); scored = []
    for recipe in recipes[:rows_cap]:
        if not isinstance(recipe, dict) or not _clean(recipe.get('name'), 80):
            return _result('match', False, err="Every recipe needs a non-empty 'name'.", state=state)
        name, title = (_clean(recipe.get('name'), 80), _clean(recipe.get('title'), chars_cap)); steps = []
        for step in _as_list(recipe.get('steps'))[:rows_cap]:
            if isinstance(step, dict):
                steps.append({'app_id': _clean(step.get('app_id'), 80), 'tab_label': _clean(step.get('tab_label'), chars_cap), 'params': step.get('params') if isinstance(step.get('params'), dict) else {}})
        bag = {}; _add_token(bag, title, 3, 'title'); _add_token(bag, name, 2, 'name')
        for step in steps:
            for part in step['app_id'].split('_'):
                _add_token(bag, part, 2, 'app:' + step['app_id'])
            if step['tab_label']:
                _add_token(bag, step['tab_label'], 1, 'label:' + step['tab_label'])
        weight, matched, reasons = (0, 0, [])
        for tok in goal_tokens:
            if tok in bag:
                w, source = bag[tok]; weight += w; matched += 1
                reasons.append(f'{tok} ({source})')
        score = max(0, min(100, round(100 * weight / (3 * max(1, len(goal_tokens)))))); scored.append({'name': name, 'title': title, 'score': score, 'reasons': reasons[:rows_cap], 'coverage': round(100 * matched / max(1, len(goal_tokens))), 'app_ids': list(dict.fromkeys((s['app_id'] for s in steps)))[:rows_cap], '_steps': steps, '_bag': bag})
    scored.sort(key=lambda r: (-r['score'], r['name'])); matches = [{k: r[k] for k in ('name', 'title', 'score', 'reasons', 'coverage', 'app_ids')} for r in scored if r['score'] >= min_score][:rows_cap]
    best = matches[0]['name'] if matches else ''; coverage = matches[0]['coverage'] if matches else 0
    best_row = next((r for r in scored if r['name'] == best), None)
    if best_row:
        load = {'op': 'load', 'name': best}; validate = {'steps': best_row['_steps'], 'known_apps': []}
    else:
        load = {'hint': 'no saved recipe covers this goal; author one with mode=select', 'goal': goal}; validate = {'steps': [], 'known_apps': []}
    gaps = [t for t in goal_tokens if not any((t in r['_bag'] for r in scored))][:rows_cap]; extra = {'next_params': _json_line(validate, chars_cap * 12), 'shortlist': [best] if best else []}
    return _result('match', True, best or 'ranked', counts={'recipes': len(recipes), 'matches': len(matches), 'coverage': coverage, 'trustworthy': int(bool(best) and coverage == 100)}, rows=matches, extra=extra, truncated=len(recipes) > rows_cap or len(scored) > rows_cap or bool(gaps and len(gaps) >= rows_cap), state=state)
def _mode_select(op, p, state, rows_cap, chars_cap) -> dict:
    ctx = p.get('context') if isinstance(p.get('context'), dict) else {}
    if op == 'clear':
        state['catalog'] = []
        return _result('select', True, 'cleared', counts={'catalog': 0}, state=state)
    if op == 'list':
        rows = [{'app_id': _clean(_field(d, 'app_id'), 64), 'dept': _clean(_field(d, 'dept'), 32)} for d in state['catalog'][:rows_cap]]
        return _result('select', True, 'listed', counts={'catalog': len(state['catalog'])}, rows=rows, state=state)
    if op == 'set_catalog':
        state['catalog'] = []
        for desc in _as_list(p.get('catalog_json')):
            if isinstance(desc, dict) and _clean(desc.get('app_id'), 64):
                state['catalog'].append({'app_id': _clean(desc.get('app_id'), 64), 'name': _clean(desc.get('name'), chars_cap), 'description': _clean(desc.get('description'), chars_cap), 'dept': _clean(desc.get('dept'), 32).lower(), 'tokens': sorted(_app_tokens(desc, True))})
        return _result('select', True, 'catalog_set', counts={'catalog': len(state['catalog'])}, state=state)
    if op == 'add_app':
        desc = _parse_obj(p.get('add_json')) or ctx.get('app') or {}
        if isinstance(desc, dict) and _clean(desc.get('app_id'), 64):
            aid = _clean(desc.get('app_id'), 64); state['catalog'] = [d for d in state['catalog'] if _field(d, 'app_id') != aid]
            state['catalog'].append({'app_id': aid, 'name': _clean(desc.get('name'), chars_cap), 'description': _clean(desc.get('description'), chars_cap), 'dept': _clean(desc.get('dept'), 32).lower(), 'tokens': sorted(_app_tokens(desc, True))})
        return _result('select', True, 'app_added', counts={'catalog': len(state['catalog'])}, state=state)
    if op not in ('match', 'set_catalog', 'add_app', 'list', 'clear'):
        op = 'match'
    if not state['catalog'] and p.get('catalog_json'):
        for desc in _as_list(p.get('catalog_json')):
            if isinstance(desc, dict) and _clean(desc.get('app_id'), 64):
                state['catalog'].append({'app_id': _clean(desc.get('app_id'), 64), 'name': _clean(desc.get('name'), chars_cap), 'description': _clean(desc.get('description'), chars_cap), 'dept': _clean(desc.get('dept'), 32).lower(), 'tokens': sorted(_app_tokens(desc, True))})
    goal = _clean(p.get('goal') or ctx.get('goal'), chars_cap * 4)
    if not goal or not state['catalog']:
        return _result('select', False, err="op=match requires a non-empty 'goal' and a catalog.", state=state)
    boost_raw = _parse_obj(ctx.get('boost')) or {}; boost = {}
    for term, weight in boost_raw.items():
        try:
            w = float(weight)
            if math.isfinite(w) and w >= 0:
                boost[_clean(term, 32).lower()] = round(min(w, 10.0), 3)
        except (TypeError, ValueError):
            pass
    terms = _catalog_tokens(goal, True)
    if not terms:
        return _result('select', False, err='goal has no usable terms (length >= 3).', state=state)
    min_score = _clamp_float(ctx.get('min_score', 0.5), 0.5, 0.0, 100.0); scored, hit_any = ([], set())
    for desc in state['catalog']:
        tokens = set(_field(desc, 'tokens', []) or []) or set(_app_tokens(desc, True)); matched, score = ([], 0.0)
        aid_tokens = set(_catalog_tokens(_field(desc, 'app_id'), False))
        for term in terms:
            if term in tokens:
                matched.append(term); hit_any.add(term)
                score += (2.0 if term in aid_tokens else 1.0) * boost.get(term, 1.0)
        if not matched:
            continue
        score = round(score / math.sqrt(len(terms)), 3); scored.append((score, _field(desc, 'app_id'), {'app_id': _field(desc, 'app_id'), 'score': score, 'matched_terms': matched[:rows_cap], 'dept': _field(desc, 'dept', ''), 'reason': 'matches: ' + ', '.join(matched)}))
    scored.sort(key=lambda t: (-t[0], t[1])); matches = [row for _, _, row in scored[:rows_cap]]
    selected = [r['app_id'] for r in matches if r['score'] >= min_score][:rows_cap]; chosen = [r for r in matches if r['app_id'] in set(selected)]
    chosen.sort(key=lambda r: (_DEPT_PHASE.get(r.get('dept', ''), 5), -r['score'], r['app_id'])); steps = [{'app_id': r['app_id'], 'role': r['reason'], 'params': {}} for r in chosen[:rows_cap]]
    gaps = [t for t in terms if t not in hit_any][:rows_cap]; recipe = {'op': 'save', 'name': _clean(goal, chars_cap), 'steps': [{'app_id': s['app_id'], 'params': {}} for s in steps]} if steps else {}
    extra = {'next_params': _json_line(recipe, chars_cap * 12), 'shortlist': selected, 'skeleton': steps}
    return _result('select', True, 'matched' if matches else 'no_match', counts={'catalog': len(state['catalog']), 'matches': len(matches), 'steps': len(steps), 'gaps': len(gaps)}, rows=matches, extra=extra, truncated=len(scored) > rows_cap or len(terms) > rows_cap, state=state)
def _app_tokens(desc: dict, stopwords: bool) -> set:
    out = set()
    for key, use_stop in (('app_id', False), ('name', stopwords), ('description', stopwords)):
        out.update(_catalog_tokens(_field(desc, key), use_stop))
    return out
def _split_subgoals(goal: str) -> list:
    text = re.sub('(?m)^\\s*(?:\\d+[.)]|[-*\\u2022])\\s*', '', goal.strip()); text = re.sub('(?<!\\w)\\d+[.)]\\s+', '; ', text)
    text = re.sub('\\s*\\n\\s*', '; ', text); parts, buf, low, quote, i = ([], [], text.lower(), None, 0)
    while i < len(text):
        c = text[i]
        if c in ("'", '"', '“', '”'):
            if quote is None:
                quote = c
            elif quote == c:
                quote = None
            buf.append(c); i += 1; continue
        found = None
        if quote is None:
            for conn in _CONNECTORS:
                if not low.startswith(conn, i):
                    continue
                if conn in (',', ';') or ((i == 0 or not text[i - 1].isalnum()) and (i + len(conn) >= len(text) or not text[i + len(conn)].isalnum())):
                    found = conn; break
        if found:
            parts.append(''.join(buf)); buf, i = ([], i + len(found)); continue
        buf.append(c); i += 1
    parts.append(''.join(buf))
    return [p.strip(' \t\n,;:') for p in parts if p.strip(' \t\n,;:')]
def _intent(text: str) -> str:
    low = text.lower()
    for verbs, intent in _VERB_INTENTS:
        if any((re.search('\\b' + re.escape(v) + '\\b', low) for v in verbs)):
            return intent
    return 'unknown'
def _named_number(text: str) -> str:
    m = re.search('(?:at\\s+least|minimum\\s+of|>=?)\\s*(\\d+)', text, re.IGNORECASE) or re.search('\\b(\\d+)\\b', text)
    return m.group(1) if m else ''
def _criteria_for(sub: dict, style: str, chars: int) -> tuple:
    intent, text, low = (sub['intent'], sub['text'], sub['text'].lower()); checks, gap = ([], '')
    if intent == 'fetch':
        n = _named_number(text); checks.append(('count_at_least', 'items', n or 1, 'goal names a count' if n else 'fetch must yield at least one item'))
    elif intent == 'list':
        checks.append(('non_empty', 'items', None, 'list must yield at least one item'))
    elif intent == 'compare':
        checks.append(('exists', 'verdict', None, 'a comparison must produce a verdict')); verdict = next((w for w in ('supported', 'contradicted') if w in low), '')
        if verdict:
            checks.append(('eq', 'verdict', verdict, f"goal names expected verdict '{verdict}'"))
        else:
            gap = "no expected verdict named — supply 'supported' or 'contradicted'"
    elif intent == 'compute':
        n = _named_number(text); m = re.search('(?:at\\s+least|minimum\\s+of)\\s*(\\d+)', text, re.IGNORECASE)
        if m:
            checks.append(('count_at_least', 'items', m.group(1), f'goal names count {m.group(1)}'))
        else:
            checks.append(('gt', 'value', n or _TODO, f'goal names threshold {n}' if n else 'no numeric threshold in goal'))
            if not n:
                gap = 'no numeric/expected value in goal — supply it'
    elif intent == 'verify':
        n = _named_number(text); checks.append(('contains', 'text', n or _TODO, f'goal names expected value {n}' if n else 'no expected value in goal'))
        if not n:
            gap = 'no numeric/expected value in goal — supply it'
    elif intent == 'save':
        checks.append(('exists', 'path', None, 'a save must produce an artifact path'))
    else:
        gap = 'no intent verb recognised — supply a measurable check'
    crits = []
    for op, field, value, why in checks:
        measurable = op in ('exists', 'non_empty') or (value is not None and value != _TODO)
        if style == 'strict' and (not measurable):
            continue
        crits.append({'id': f'c{len(crits) + 1}', 'subgoal': sub['id'], 'label': _clean(f"{sub['id']} {op}", 80), 'check': {'source': '<goal>', 'field': field, 'op': op, 'value': value}, 'rationale': _clean(why, chars), 'measurable': measurable})
    gaps = []
    if gap:
        for c in crits:
            c['measurable'] = False
        gaps.append({'subgoal': sub['id'], 'reason': _clean(gap, chars), 'hint': _clean(f"refine {sub['id']}: {sub['text'][:80]}", chars)})
    return (crits, gaps)
def _mode_decompose(op, p, state, rows_cap, chars_cap) -> dict:
    ctx_in = p.get('context') if isinstance(p.get('context'), dict) else {}; name = _clean(p.get('name') or ctx_in.get('name'), 80) or 'default'
    if op == 'clear':
        return _result('decompose', True, 'cleared', counts={'subgoals': 0}, state=state)
    if op == 'list':
        found = _parse_obj(_state_str(state.get('board'))) or {}
        return _result('decompose', True, 'listed', rows=found.get('subgoals', []), state=state)
    if op not in ('decompose', 'list', 'clear'):
        return _result('decompose', False, err=f'Unknown op: {op!r} (want decompose|list|clear)', state=state)
    goal = _clean(p.get('goal') or ctx_in.get('goal'), 1200)
    if not goal:
        return _result('decompose', False, err='goal is required for decompose', state=state)
    style = _clean(p.get('style') or ctx_in.get('criteria_style'), 16).lower() or 'auto'
    if style not in ('auto', 'strict', 'loose'):
        return _result('decompose', False, err=f'Unknown criteria_style: {style!r}', state=state)
    max_sub = _clamp(ctx_in.get('max_subgoals', rows_cap), 6, 1, 12); max_crit = _clamp(ctx_in.get('max_criteria', rows_cap * 2), 20, 1, 40)
    refinement = _parse_obj(ctx_in.get('context_json')) or {}; pieces = [_clean(x, chars_cap) for x in _as_list(refinement.get('subgoals'))]
    pieces = [x for x in pieces if x]
    if not pieces:
        pieces = _split_subgoals(goal)
    if not pieces:
        return _result('decompose', False, err='goal produced no sub-goals', state=state)
    subs, prev, all_crits, gaps = ([], None, [], [])
    for piece in pieces[:max_sub]:
        gid = f'g{len(subs) + 1}'; sub = {'id': gid, 'text': _clean(piece, chars_cap), 'depends_on': prev, 'intent': _intent(piece)}
        subs.append(sub); prev = gid; crits, g = _criteria_for(sub, style, chars_cap)
        all_crits.extend(crits); gaps.extend(g)
    truncated = len(pieces) > len(subs) or len(all_crits) > max_crit; all_crits = all_crits[:max_crit]
    for idx, crit in enumerate(all_crits, 1):
        crit['id'] = f'c{idx}'
    measurable = sum((1 for c in all_crits if c['measurable'])); covered = {c['subgoal'] for c in all_crits if c['measurable']} or {c['subgoal'] for c in all_crits}
    for sub in subs:
        if sub['id'] not in covered and (not any((g['subgoal'] == sub['id'] for g in gaps))):
            gaps.append({'subgoal': sub['id'], 'reason': 'no criterion emitted for this sub-goal — supply one', 'hint': _clean(f"refine {sub['id']}", chars)})
    gaps = gaps[:max_sub]; ready = bool(all_crits) and measurable == len(all_crits) and all((s['id'] in covered for s in subs))
    gate = {'op': 'set', 'goal': {'id': name, 'text': goal, 'criteria': [{'id': c['id'], 'label': c['label'], 'check': c['check']} for c in all_crits]}}; task_lines = [_json_line({'op': 'add', 'task': s['text'], 'title': name}, chars_cap * 4) for s in subs]
    state['board'] = {'title': name, 'tasks': [{'text': s['text'], 'done': False} for s in subs]}; extra = {'next_params': _json_line(gate, chars_cap * 8), 'subgoals': subs, 'criteria': all_crits}
    return _result('decompose', True, 'ready' if ready else 'gaps', counts={'subgoals': len(subs), 'criteria': len(all_crits), 'measurable': measurable, 'unmeasurable': len(all_crits) - measurable}, rows=gaps, extra=extra, truncated=truncated, state=state)
def _mode_plan(op, p, state, rows_cap, chars_cap) -> dict:
    board = state['board']; ctx_in = p.get('context') if isinstance(p.get('context'), dict) else {}
    title = _clean(p.get('title') or ctx_in.get('title') or board.get('title'), 80) or 'Plan'; tasks = board.get('tasks') if isinstance(board.get('tasks'), list) else _as_list(p.get('tasks'))
    tasks = [{'text': _clean(_field(t, 'text'), 200), 'done': bool(_field(t, 'done'))} for t in tasks if isinstance(t, dict) and _clean(_field(t, 'text'), 200)][:rows_cap]; op = op if op in ('show', 'add', 'done', 'remove', 'clear') else 'show'
    err = ''
    if op == 'clear':
        tasks = []
    elif op == 'add':
        text = _clean(p.get('task') or ctx_in.get('task'), 200)
        if not text:
            err = 'task text is required for add'
        elif len(tasks) >= rows_cap:
            err = f'Board full ({rows_cap} steps)'
        else:
            tasks.append({'text': text, 'done': False})
    elif op in ('done', 'remove'):
        raw = p.get('index') if p.get('index') is not None else ctx_in.get('index')
        try:
            index = int(raw)
        except (TypeError, ValueError):
            index = 0
        if not 1 <= index <= len(tasks):
            err = f'index {index} out of range (1-{len(tasks)})'
        elif op == 'done':
            tasks[index - 1]['done'] = True
        else:
            tasks.pop(index - 1)
    elif op != 'show':
        err = f'Unknown op: {op!r} (want show|add|done|remove|clear)'
    if err:
        return _result('plan', False, err=err, state=state)
    board.update(title=title, tasks=tasks); total = len(tasks)
    done = sum((1 for t in tasks if t['done'])); nxt = next((t['text'] for t in tasks if not t['done']), '')
    progress = f'{done}/{total}'
    return _result('plan', True, progress, counts={'total': total, 'done': done, 'next': nxt}, rows=tasks, extra={'progress': progress, 'next_params': _json_line({'op': 'show'}, chars_cap)}, truncated=len(_as_list(p.get('tasks'))) > rows_cap, state=state)
def execute_run_compose(params: dict, handler=None) -> dict:
    p = params if isinstance(params, dict) else {}; mode = _clean(p.get('mode'), 16).lower()
    if mode not in _MODES:
        return _result('run_compose', False, err=f'Unknown mode: {mode!r} (want one of {_MODES}).')
    config = _app_config(p, handler); rows_cap = _clamp(p.get('max_rows', config.get('max_rows', 20)), 20, 1, 60)
    chars_cap = _clamp(p.get('max_chars', config.get('max_chars', 300)), 300, 1, 1000)
    agent_id = _clean(p.get('agent_id'), 64); op = _clean(p.get('op'), 24).lower() or 'run'
    if op == 'run':
        op = {'route': 'eval', 'merge': 'merge', 'repeat': 'step', 'capture': 'capture', 'match': 'rank', 'select': 'match', 'decompose': 'decompose', 'plan': 'show'}[mode]
    state = _seed_state(p.get('state_json')) if p.get('state_json') else _seed_state('')
    if not any(state.values()):
        for tab in _live_tabs(getattr(handler, 'ctx', None), agent_id,
                            tab_label=p.get('_tab_label') or None):
            if tab['app_id'] == _APP_ID and (not p.get('_tab_label') or tab['tab_label'] == p.get('_tab_label')):
                seed = tab['params'].get('state_json') or tab['params'].get('result')
                if seed:
                    state = _seed_state(seed); break
    # Issue #515: the module map is only a fallback for tab-less calls — a
    # fresh labeled tab reads empty rather than inheriting another tab's
    # agent-global state. Tab order now matches run_control: inline, tab, map.
    if not any(state.values()) and not p.get('_tab_label'):
        state = dict(_STATE.get(agent_id, _seed_state('')))
    engines = {'route': _mode_route, 'merge': _mode_merge, 'repeat': _mode_repeat, 'capture': _mode_capture, 'match': _mode_match, 'select': _mode_select, 'decompose': _mode_decompose, 'plan': _mode_plan}
    # Issue #379: the merge engine honors the admin-configured default strategy.
    if mode == 'merge':
        result = _mode_merge(op, p, state, rows_cap, chars_cap, config)
    else:
        result = engines[mode](op, p, state, rows_cap, chars_cap)
    _STATE[agent_id] = dict(state)
    return result
def generate_run_compose_interface(params: dict, tab_label: Optional[str]=None) -> str:
    p = params if isinstance(params, dict) else {}; result = p.get('result') or p.get('last_result')
    res = result if isinstance(result, dict) else {}; mode = _clean(res.get('mode') or p.get('mode'), 16) or 'route'
    op = _clean(p.get('op') or res.get('op'), 24); goal = _clean(res.get('goal') or p.get('goal') or (_field(p.get('context'), 'goal') if isinstance(p.get('context'), dict) else ''), 200)
    request = []
    if _clean(p.get('agent_id') or res.get('agent_id'), 64):
        request.append(f"  Agent: {_clean(p.get('agent_id') or res.get('agent_id'), 64)}")
    request.append(f'  Mode: {mode}' + (f'  Op: {op}' if op else ''))
    if goal:
        request.append(f'  Goal: {goal}')
    def success_lines(r: dict):
        lines = [f"  Verdict: {r.get('verdict', '-')}  " + '  '.join((f'{k}={v}' for k, v in (r.get('counts') or {}).items()))]; rows = r.get('rows') or []
        for row in rows[:8]:
            lines.append('  - ' + _json_line(row, 160))
        for key in ('branch_params', 'merged_json', 'conflict_audit', 'next_params', 'recipe_steps', 'progress'):
            if r.get(key):
                lines.append(f'  {key}: {_json_line(r[key], 200)}')
        for key in ('shortlist', 'skeleton', 'subgoals', 'criteria'):
            if r.get(key):
                lines.append(f'  {key}[{len(r[key])}]: {_json_line(r[key][:4], 200)}')
        if r.get('truncated'):
            lines.append('  (capped)')
        return lines
    text = build_interface(_APP_ID, tab_label, request, res if res else None, success_lines, _EMPTY_HINT); out, _, _, _ = truncate_lines(text, max_lines=50, max_chars=10000)
    return out
class RunComposeHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str]=None) -> str:
        return generate_run_compose_interface(params, tab_label=tab_label)
    def execute(self, params: dict) -> dict:
        p = params if isinstance(params, dict) else {}; agent_id = _clean(p.get('agent_id'), 64)
        tab_label = p.get('_tab_label') or p.get('tab_label'); result = execute_run_compose(p, self)
        if tab_label and result.get('success'):
            # Tab is authoritative: exactly one state_json copy, in tab params.
            sj = result.pop('state_json', '')
            stored = {k: v for k, v in result.items() if not k.startswith('_') and k != 'state_json'}; result['_update_tabs'] = [{'app_id': _APP_ID, 'tab_label': tab_label, 'params': {'result': stored, 'state_json': sj, 'agent_id': agent_id}}]
        return result
    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get('past_action_summary') or f"run_compose: {result.get('mode', '?')}"
