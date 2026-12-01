from __future__ import annotations
"""run_diagnose modes_drift (split from handler.py, issue #349)."""
import json
import re
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

from apps.run_diagnose._shared import *  # noqa: F401,F403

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


