from __future__ import annotations
"""run_diagnose modes_bridge (split from handler.py, issue #349)."""
import json
import re
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.records import get_dotted
from core.app.app_manager import AppHandler

from apps.run_diagnose._shared import *  # noqa: F401,F403

def _dotted(obj, path: str, depth: int = 5):
    # Issue #448: thin adapter preserving the (value, found) order; the
    # shared helper restores the depth cap the old signature ignored.
    found, value = get_dotted(obj, path, max_depth=depth, allow_index=False)
    return value, found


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


