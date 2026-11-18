MANIFEST = {
    "app_id": "plan_policy_gate",
    "name": "Plan Policy Gate",
    "description": (
        "Per-agent policy-enforcement gate for composed step lists: set named "
        "policies (deny_apps, require_confirm_apps, allow_depts, "
        "max_external_effects, require_confirm_for_irreversible, strict_unknown) "
        "and eval a workflow/plan_validate step list (+ optional effect_audit "
        "report and app_depts map) into capped allowed/confirm_required/denied/"
        "unknown rows, a permitted flag, and ready-to-paste branch_gate / "
        "plan_validate / effect_audit / change_scorecard params. Stdlib, "
        "tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "🚦",
    "parameters": [
        {
            "name": "op",
            "type": "string",
            "description": "set|eval|list|get|forget|clear (default eval).",
            "required": False,
            "default": "eval",
            "enum": ["set", "eval", "list", "get", "forget", "clear"],
        },
        {
            "name": "name",
            "type": "string",
            "description": "Policy name for set/get/forget; default policy is 'default'.",
            "required": False,
            "default": "default",
        },
        {
            "name": "policy",
            "type": "object",
            "description": (
                "Policy object for op=set: {deny_apps?, require_confirm_apps?, "
                "allow_depts?, max_external_effects?, "
                "require_confirm_for_irreversible?, strict_unknown?}. Accepts a "
                "JSON string too."
            ),
            "required": False,
            "default": {},
        },
        {
            "name": "steps",
            "type": "list",
            "description": (
                "Step list (or JSON string) of {label,app_id,op?,params?,effect?,"
                "dept?} from workflow/plan_validate."
            ),
            "required": False,
            "default": [],
        },
        {
            "name": "effects",
            "type": "list",
            "description": (
                "Optional effect_audit rows [{label,effect}] refining per-step "
                "effect class. Accepts a JSON string too."
            ),
            "required": False,
            "default": [],
        },
        {
            "name": "app_depts",
            "type": "object",
            "description": (
                "Optional {app_id: dept} map for allow_depts checks; unknown "
                "when a dept is absent. Accepts a JSON string too."
            ),
            "required": False,
            "default": {},
        },
        {
            "name": "use_default",
            "type": "boolean",
            "description": "Evaluate against the stored 'default' policy when name is omitted (default true).",
            "required": False,
            "default": True,
        },
        {"name": "max_steps", "type": "integer", "description": "Max steps evaluated (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "description": "Max row/decision refs emitted (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per reason/id char cap (1-300).", "required": False, "default": 200},
        {"name": "timeout_seconds", "type": "integer", "description": "Soft wall-clock budget for the eval (hard cap 30).", "required": False, "default": 5},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (a denied step is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "policy_id", "type": "string", "description": "Policy name used/affected.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{label,app_id,decision,rule,reason}] rows in step order.", "required": False},
        {"name": "counts", "type": "object", "description": "{allowed,confirm_required,denied,unknown} decision counts.", "required": False},
        {"name": "permitted", "type": "boolean", "description": "True when no step was denied (and no unknown when strict_unknown).", "required": True},
        {"name": "ready", "type": "boolean", "description": "True when permitted and there are no confirm_required or unknown steps.", "required": False},
        {"name": "denied", "type": "list", "description": "Capped labels/app_ids that were denied.", "required": False},
        {"name": "confirm", "type": "list", "description": "Capped labels/app_ids requiring confirmation.", "required": False},
        {"name": "policies", "type": "list", "description": "Capped policy names (op=list).", "required": False},
        {"name": "policy", "type": "object", "description": "Stored policy (op=get).", "required": False},
        {"name": "branch_hint", "type": "string", "description": "Capped ready-to-paste branch_gate.eval context for routing on the decision.", "required": False},
        {"name": "plan_hint", "type": "string", "description": "Capped ready-to-paste plan_validate params for the same step list.", "required": False},
        {"name": "gate_hint", "type": "string", "description": "Capped ready-to-paste change_scorecard results carrying plan_policy_gate.permitted.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed steps/policy, bad op/caps, unknown policy.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the gate (runner-injected).", "required": False},
        {"name": "policies_state", "type": "string", "description": "Tab-authoritative {name: policy} state (round-trip).", "required": False},
    ],
    "config_schema": [
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Max steps evaluated (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max decision rows emitted (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/id cap (1-300).", "required": False, "default": 200},
    ],
}
