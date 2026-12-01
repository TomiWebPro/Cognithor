from __future__ import annotations
"""run_diagnose modes_lineage (split from handler.py, issue #349)."""
import json
import re
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

from apps.run_diagnose._shared import *  # noqa: F401,F403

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
