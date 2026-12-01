from __future__ import annotations
"""run_diagnose modes_shape (split from handler.py, issue #349)."""
import difflib, json, re
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

from apps.run_diagnose._shared import *  # noqa: F401,F403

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


