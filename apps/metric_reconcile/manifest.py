MANIFEST = {
    "app_id": "metric_reconcile",
    "name": "Metric Reconcile",
    "description": (
        "Read-only numeric-evidence reconciler for the research loop: group "
        "numeric observations by normalized metric, pick the current value by "
        "date/confidence, separate agreeing from dissenting values within a "
        "tolerance, emit per-metric rows, conflicts and ready-to-paste "
        "claim_verdict params. Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔢",
    "parameters": [
        {"name": "op", "type": "string", "description": "reconcile|clear (default reconcile).", "required": False, "default": "reconcile", "enum": ["reconcile", "clear"]},
        {"name": "observations_json", "type": "string", "description": "JSON list of {metric, value, unit?, date?, source?, url?, method?, confidence?}. Primary input.", "required": False},
        {"name": "aliases_json", "type": "string", "description": "JSON object {alias: canonical_metric} for metric-name folding (optional).", "required": False, "default": "{}"},
        {"name": "tolerance", "type": "string", "description": "Relative agreement band vs current (0-1, default 0.02). String: validated in handler.", "required": False, "default": "0.02"},
        {"name": "max_observations", "type": "integer", "description": "Max observations consumed (1-200).", "required": False, "default": 80},
        {"name": "max_metrics", "type": "integer", "description": "Max metric groups emitted (1-50).", "required": False, "default": 24},
        {"name": "max_rows", "type": "integer", "description": "Max rows per list output (1-80).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per reason/params char cap (1-1000).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when observations were parsed and reconciled (conflicts are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "observation_count", "type": "integer", "description": "Observations consumed.", "required": False},
        {"name": "metric_count", "type": "integer", "description": "Distinct normalized metric groups.", "required": False},
        {"name": "resolved_count", "type": "integer", "description": "Metrics with no unresolved dissent.", "required": False},
        {"name": "conflict_count", "type": "integer", "description": "Metrics with current-vs-dissent disagreement.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no metric has a conflict.", "required": False},
        {"name": "metrics", "type": "list", "description": "Capped [{metric, current, unit, current_date, current_source, agree, dissent, spread, resolved}] rows.", "required": False},
        {"name": "conflicts", "type": "list", "description": "Capped [{metric, current, dissent, reason}] rows for unresolved groups.", "required": False},
        {"name": "verdict_params", "type": "dict", "description": "Ready-to-paste claim_verdict params for the top conflict (empty when clean).", "required": False},
        {"name": "compare_hint", "type": "string", "description": "Ready-to-paste source_compare focus hint for the top conflict.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when observations/metrics/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed observations, non-numeric value or bad tolerance.", "required": False},
    ],
    "config_schema": [
        {"name": "max_observations", "type": "integer", "label": "Max Observations", "description": "Maximum observations consumed (1-200).", "required": False, "default": 80},
        {"name": "max_metrics", "type": "integer", "label": "Max Metrics", "description": "Maximum metric groups emitted (1-50).", "required": False, "default": 24},
        {"name": "tolerance", "type": "string", "label": "Tolerance", "description": "Relative agreement band (0-1, default 0.02).", "required": False, "default": "0.02"},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/params char cap (1-1000).", "required": False, "default": 240},
    ],
}
