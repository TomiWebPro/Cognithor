MANIFEST = {
    "app_id": "step_check",
    "name": "Step Check",
    "description": (
        "Per-agent tab-state runtime per-step acceptance gate for composed runs: "
        "declare required/forbidden/non-empty keys with types and bounded value "
        "rules, check an observed result into ready/passed, issues and a validated "
        "binding, and emit ready-to-paste handoff/branch/log params. No I/O."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "✅",
    "parameters": [
        {"name": "op", "type": "string", "description": "set|check|list|get|clear (default check).", "required": False, "default": "check", "enum": ["set", "check", "list", "get", "clear"]},
        {"name": "name", "type": "string", "description": "Expectation name (step label) for set/check/get/clear.", "required": False, "default": ""},
        {"name": "expect_json", "type": "string", "description": "JSON object {required:{key:type}, forbid?:[key], non_empty?:[key], rules?:{key:{min?,max?,pattern?}}} for op=set.", "required": False, "default": "{}"},
        {"name": "result_json", "type": "string", "description": "JSON object of the observed step result for op=check (primary input).", "required": False},
        {"name": "context_json", "type": "string", "description": "Optional JSON {field:value} merged from a handoff card for op=check.", "required": False, "default": "{}"},
        {"name": "expectations_state", "type": "string", "description": "Capped JSON seed/transplant of the expectation registry; wins over tab state when supplied.", "required": False},
        {"name": "strict", "type": "boolean", "description": "Missing/retyped/empty/forbidden findings force ready=false (default true).", "required": False, "default": True},
        {"name": "max_expectations", "type": "integer", "description": "Max named expectations retained (1-40).", "required": False, "default": 16},
        {"name": "max_keys", "type": "integer", "description": "Max expectation keys checked (1-100).", "required": False, "default": 30},
        {"name": "max_issues", "type": "integer", "description": "Max issue rows emitted (1-60).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per sketch/reason char cap (1-1000).", "required": False, "default": 240},
        {"name": "timeout_seconds", "type": "integer", "description": "Soft wall-clock budget for checking (hard cap 30).", "required": False, "default": 5},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the expectation and result parsed and were checked (failures are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Expectation name checked.", "required": False},
        {"name": "checked_keys", "type": "integer", "description": "Keys examined.", "required": False},
        {"name": "passed", "type": "boolean", "description": "True when no issue rows were produced.", "required": False},
        {"name": "ready", "type": "boolean", "description": "ready=passed when strict=true; advisory when strict=false.", "required": False},
        {"name": "issues", "type": "list", "description": "Capped [{key, reason, expected, actual}] rows; reason in missing|retyped|empty|forbidden|rule.", "required": False},
        {"name": "binding", "type": "dict", "description": "Validated {key:value} map for passing keys, merged with context_json (ready for handoff_card.capture).", "required": False},
        {"name": "handoff_params", "type": "dict", "description": "Ready-to-paste handoff_card params {op:'capture', name, value:<binding>} (empty when not ready).", "required": False},
        {"name": "branch_params", "type": "dict", "description": "Ready-to-paste branch_gate params {op:'eval', name:<step>, context:<binding>} (empty when not ready).", "required": False},
        {"name": "log_params", "type": "dict", "description": "Ready-to-paste run_log params {op:'record', step, app_id, status, summary} for the checked step.", "required": False},
        {"name": "repair_hint", "type": "string", "description": "Ready-to-paste param_bridge/plan_dryrun fix hint for the top issue (empty when ready).", "required": False},
        {"name": "expectations", "type": "list", "description": "Capped [{name, keys}] rows for op=list.", "required": False},
        {"name": "expectation", "type": "dict", "description": "Stored expectation detail for op=get.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when expectations/keys/issues/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on unknown name, malformed JSON or bad rule values.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the check (runner-injected).", "required": False},
        {"name": "expectations_state", "type": "string", "description": "Full capped JSON expectation registry; pass it back as expectations_state for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "strict", "type": "boolean", "label": "Strict", "description": "Findings force ready=false (default true).", "required": False, "default": True},
        {"name": "max_expectations", "type": "integer", "label": "Max Expectations", "description": "Maximum named expectations (1-40).", "required": False, "default": 16},
        {"name": "max_keys", "type": "integer", "label": "Max Keys", "description": "Maximum keys checked (1-100).", "required": False, "default": 30},
        {"name": "max_issues", "type": "integer", "label": "Max Issues", "description": "Maximum issue rows emitted (1-60).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per sketch/reason char cap (1-1000).", "required": False, "default": 240},
    ],
}
