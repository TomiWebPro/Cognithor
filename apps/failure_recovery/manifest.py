MANIFEST = {
    "app_id": "failure_recovery",
    "name": "Failure Recovery",
    "description": (
        "Per-agent tab-state recovery-policy engine for composed runs: define "
        "per-app failure policies (max attempts, backoff, fallback app+params, "
        "exhaust action), decide retry/fallback/skip/abort for a failed step with "
        "ready-to-paste next params and a wait hint, list/clear policies. No I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🩹",
    "parameters": [
        {"name": "op", "type": "string", "description": "define|decide|list|clear (default decide).", "required": False, "default": "decide", "enum": ["define", "decide", "list", "clear"]},
        {"name": "policy_id", "type": "string", "description": "Named policy (default uses app_id).", "required": False, "default": ""},
        {"name": "app_id", "type": "string", "description": "App the failed step belongs to (define/decide).", "required": False},
        {"name": "error_kind", "type": "string", "description": "Failure class to match, or '*' for any (default '*').", "required": False, "default": "*"},
        {"name": "max_attempts", "type": "integer", "description": "Total attempts before on_exhaust (1-10, default 3).", "required": False, "default": 3},
        {"name": "backoff_seconds", "type": "integer", "description": "Simulated seconds to wait before retry (0-3600, default 1).", "required": False, "default": 1},
        {"name": "fallback_app", "type": "string", "description": "App id to try on exhaustion when on_exhaust=fallback.", "required": False},
        {"name": "fallback_params_json", "type": "string", "description": "JSON object of ready-to-paste fallback app params.", "required": False, "default": "{}"},
        {"name": "on_exhaust", "type": "string", "description": "abort|fallback|skip when attempts run out (default abort).", "required": False, "default": "abort", "enum": ["abort", "fallback", "skip"]},
        {"name": "step", "type": "string", "description": "Step id for idempotent attempt counting (default uses app_id).", "required": False},
        {"name": "step_params_json", "type": "string", "description": "JSON object of the failed step's original params (retried as-is).", "required": False, "default": "{}"},
        {"name": "attempt", "type": "integer", "description": "Explicit current attempt number (1-based); overrides tracked count.", "required": False, "default": 0},
        {"name": "run_id", "type": "string", "description": "Optional run_id to look up a run_log failure row for attempt/error_kind.", "required": False},
        {"name": "recovery_state", "type": "string", "description": "Optional JSON state seed; when given, overrides tab state (human transplant).", "required": False},
        {"name": "policies_state", "type": "string", "description": "Optional JSON policies seed (human transplant).", "required": False},
        {"name": "attempts_state", "type": "string", "description": "Optional JSON attempts seed (human transplant).", "required": False},
        {"name": "max_policies", "type": "integer", "description": "Max named policies retained (1-30).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Per param/reason char cap (max 2000).", "required": False, "default": 400},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op applied (a decision to abort is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "action", "type": "string", "description": "retry|fallback|skip|abort.", "required": False},
        {"name": "next_params", "type": "string", "description": "Ready-to-paste JSON params sketch for the decided action.", "required": False},
        {"name": "wait_seconds", "type": "integer", "description": "Backoff to hand to _wait_seconds before a retry/fallback.", "required": False},
        {"name": "attempt", "type": "integer", "description": "Attempt number this decision is for.", "required": False},
        {"name": "max_attempts", "type": "integer", "description": "Configured attempt cap for the matched policy.", "required": False},
        {"name": "reason", "type": "string", "description": "Why this action was chosen (match, attempt, exhaustion, no-policy default).", "required": False},
        {"name": "matched_policy", "type": "string", "description": "Policy id matched, or '' for the built-in default (skip).", "required": False},
        {"name": "policies", "type": "list", "description": "Capped [{policy_id, app_id, error_kind, action}] overview (list).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when policies/params/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op/on_exhaust, missing app_id or bad fallback JSON.", "required": False},
    ],
    "config_schema": [
        {"name": "max_policies", "type": "integer", "label": "Max Policies", "description": "Maximum named policies retained (1-30).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per param/reason char cap (max 2000).", "required": False, "default": 400},
    ],
}
