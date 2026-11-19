MANIFEST = {
    "app_id": "run_budget",
    "name": "Run Budget",
    "description": (
        "Per-agent tab-state resource governor for composed runs: define named "
        "budgets (steps/tool_calls/fetches/context_chars/agent_seconds), charge "
        "usage idempotently by step id, and report used/limit/remaining with a "
        "within_budget flag and a halt reason when a limit is hit. No I/O."
    ),
    "version": "1.0.0",
    "author": "media",
    "icon": "⏱️",
    "parameters": [
        {"name": "op", "type": "string", "description": "define|charge|observe|report|list|clear (default report).", "required": False, "default": "report", "enum": ["define", "charge", "observe", "report", "list", "clear"]},
        {"name": "run_id", "type": "string", "description": "Named run budget (default 'default').", "required": False, "default": "default"},
        {"name": "goal", "type": "string", "description": "Optional run goal text stored with the budget (op=define).", "required": False},
        {"name": "max_steps", "type": "integer", "description": "Max steps for op=define (1-1000).", "required": False, "default": 100},
        {"name": "max_tool_calls", "type": "integer", "description": "Max tool calls for op=define (1-1000).", "required": False, "default": 200},
        {"name": "max_fetches", "type": "integer", "description": "Max network fetches for op=define (0-1000).", "required": False, "default": 50},
        {"name": "max_context_chars", "type": "integer", "description": "Max injected context chars for op=define (1-1000000).", "required": False, "default": 100000},
        {"name": "max_agent_seconds", "type": "integer", "description": "Max simulated agent-seconds for op=define (0-100000).", "required": False, "default": 3600},
        {"name": "step", "type": "string", "description": "Step id/label for op=charge; re-charging the same id updates (idempotent).", "required": False},
        {"name": "kind", "type": "string", "description": "Resource charged: step|tool_call|fetch|char|second (op=charge).", "required": False, "default": "step", "enum": ["step", "tool_call", "fetch", "char", "second"]},
        {"name": "amount", "type": "number", "description": "Amount to charge (op=charge, default 1).", "required": False, "default": 1},
        {"name": "budgets_state", "type": "string", "description": "Capped JSON seed/transplant of the budgets registry; wins over tab state when supplied.", "required": False},
        {"name": "max_runs", "type": "integer", "description": "Max named budgets retained (1-30).", "required": False, "default": 10},
        {"name": "max_steps_ledger", "type": "integer", "description": "Max charge ledger rows per run (1-200).", "required": False, "default": 60},
        {"name": "timeout_seconds", "type": "integer", "description": "Soft wall-clock budget for charging (hard cap 30).", "required": False, "default": 10},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied (halt is a valid result, not an error).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "run_id", "type": "string", "description": "Named run budget affected.", "required": False},
        {"name": "within_budget", "type": "boolean", "description": "True while every used value is within its limit.", "required": False},
        {"name": "halted", "type": "boolean", "description": "True when at least one limit has been reached/exceeded.", "required": False},
        {"name": "halt_reason", "type": "string", "description": "Comma-separated resource kinds that hit a limit.", "required": False},
        {"name": "used", "type": "object", "description": "Current {step, tool_call, fetch, char, second} usage.", "required": False},
        {"name": "limits", "type": "object", "description": "Configured limits per resource kind.", "required": False},
        {"name": "remaining", "type": "object", "description": "limits - used per kind (floored at 0), capped for display.", "required": False},
        {"name": "ledger", "type": "list", "description": "Capped [{step, kind, amount}] charge rows.", "required": False},
        {"name": "report", "type": "string", "description": "Compact used/limit/remaining + halt text (report/observe).", "required": False},
        {"name": "runs", "type": "list", "description": "Capped [{run_id, within_budget, halted}] overview (list).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when runs/ledger/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op/kind/amount, unknown run_id or duplicate define.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the op (runner-injected).", "required": False},
        {"name": "budgets_state", "type": "string", "description": "Full capped budgets registry; pass it back as budgets_state for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "max_runs", "type": "integer", "label": "Max Runs", "description": "Maximum named budgets retained (1-30).", "required": False, "default": 10},
        {"name": "max_steps_ledger", "type": "integer", "label": "Max Ledger Rows", "description": "Maximum charge rows per run (1-200).", "required": False, "default": 60},
    ],
}
