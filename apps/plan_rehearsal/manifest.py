MANIFEST = {
    "app_id": "plan_rehearsal",
    "name": "Plan Rehearsal",
    "description": (
        "Pre-launch binding and rehearsal for composed runs. One mode param "
        "selects readiness (bind every required step input to a literal / "
        "earlier output / named card / available field and flag forward refs), "
        "dryrun (expand {{label.field}} tokens against samples, type-check and "
        "name the first failure) or policy (emit a per-step permit verdict over "
        "a fixed side-effect class input). One shared binding/token-expansion "
        "walk and one permit fold; stdlib, read-only, no execution or I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🚦",
    "parameters": [
        {"name": "mode", "type": "string", "description": "Rehearsal lens: readiness|dryrun|policy (required).", "required": True, "default": "readiness", "enum": ["readiness", "dryrun", "policy"]},
        {"name": "steps", "type": "string", "description": "JSON list of {label?,app_id?,tab_label?,params?,needs?,required?,produces?,op?,effect?} (workflow/plan_validate shape); a list is also accepted.", "required": False, "default": ""},
        {"name": "max_steps", "type": "integer", "description": "Max steps rehearsed/bound (1-40, default 12).", "required": False, "default": 12},
        {"name": "max_rows", "type": "integer", "description": "Max rows/refs emitted (1-60, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per-value/reason/hint char cap (1-4000, default 4000).", "required": False, "default": 4000},
        {"name": "cards_json", "type": "string", "description": "readiness: JSON list of {name,value?} named cards (handoff_card shape).", "required": False, "default": "[]"},
        {"name": "available_json", "type": "string", "description": "readiness: JSON list of field names already available in context.", "required": False, "default": "[]"},
        {"name": "require_produces", "type": "boolean", "description": "readiness: a need produced only by a later step is blocking (default true).", "required": False, "default": True},
        {"name": "samples_json", "type": "string", "description": "dryrun: JSON {label: {field: value}} sample outputs keyed by producing tab_label.", "required": False, "default": "{}"},
        {"name": "schema_json", "type": "string", "description": "dryrun: JSON {app_id: {param: type}} optional param type contract.", "required": False, "default": "{}"},
        {"name": "policies_state", "type": "string", "description": "policy: JSON policy snapshot (or {name: policy} registry) read verbatim; wins over opts_json.", "required": False, "default": ""},
        {"name": "opts_json", "type": "string", "description": "JSON object of per-mode knobs: produces_json/strict/effects/app_depts (dryrun) and deny_apps/require_confirm_apps/allow_depts/max_external_effects/require_confirm_for_irreversible/strict_unknown (policy).", "required": False, "default": "{}"},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the rehearsal ran (a blocked/denied/red result is a valid finding).", "required": True},
        {"name": "mode", "type": "string", "description": "Mode applied.", "required": False},
        {"name": "ready", "type": "boolean", "description": "readiness: every step has all required inputs bound.", "required": False},
        {"name": "dry_ok", "type": "boolean", "description": "dryrun: no error-severity token/type issue fired.", "required": False},
        {"name": "permitted", "type": "boolean", "description": "policy: no step was denied.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped per-step rows (readiness/permits for policy).", "required": False},
        {"name": "blocking_steps", "type": "list", "description": "readiness: capped [{step,label,unbound}] rows.", "required": False},
        {"name": "forward_refs", "type": "list", "description": "readiness: capped [{step,field,produced_by}] rows.", "required": False},
        {"name": "trace", "type": "list", "description": "dryrun: capped per-step resolved-param/issue rows.", "required": False},
        {"name": "issues", "type": "list", "description": "dryrun: capped [{step,param,token,reason,severity}] rows.", "required": False},
        {"name": "first_failure", "type": "integer", "description": "dryrun: 1-based step of the first error-severity issue, or 0.", "required": False},
        {"name": "permits", "type": "list", "description": "policy: capped [{label,app_id,decision,rule,reason}] rows.", "required": False},
        {"name": "counts", "type": "object", "description": "policy: decision counts (allowed/confirm_required/denied/unknown).", "required": False},
        {"name": "report", "type": "string", "description": "Compact, tab-readable one-line verdict summary.", "required": False},
        {"name": "workflow_params", "type": "string", "description": "Ready-to-paste workflow(recipe=custom) params when ready/dry_ok, else empty.", "required": False},
        {"name": "hints", "type": "object", "description": "Ready-to-paste per-mode hints (card/validate/task, branch/plan/gate).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/rows/values/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed input or unknown mode.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the rehearsal (runner-injected).", "required": False},
    ],
    "config_schema": [
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Max steps rehearsed/bound (1-40).", "required": False, "default": 12},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max rows/refs emitted (1-60).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per value/reason/hint char cap (1-4000).", "required": False, "default": 4000},
    ],
}
