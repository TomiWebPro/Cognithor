MANIFEST = {
    "app_id": "change_scorecard",
    "name": "Change Scorecard",
    "description": (
        "Read-only pre-commit gate aggregator for the coding loop: normalize a "
        "capped set of gate results (test_report, flaky_detector, lint_report, "
        "secret_scan, diff_review, scope_guard, dep_guard, api_diff, ...) into "
        "pass/fail/unknown rows, a blocking list, a ready flag and a score, with "
        "ready-to-paste commit_message / git / read_from_file next actions. "
        "Stdlib, tab-state, no execution, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧾",
    "parameters": [
        {"name": "op", "type": "string", "description": "score|clear (default score).", "required": False, "default": "score", "enum": ["score", "clear"]},
        {"name": "results", "type": "object", "description": "Object mapping gate name -> that gate's result object, e.g. {\"test_report\":{\"ok\":true},\"flaky_detector\":{\"trustworthy_run\":false},\"scope_guard\":{\"clean\":true}}. Accepts a JSON string too.", "required": False},
        {"name": "gates", "type": "list", "description": "Optional flat list of {name, ok?, status?, detail?} rows for gates not in the extraction table.", "required": False},
        {"name": "flag_overrides", "type": "object", "description": "Optional {gate_name: bool} overrides applied after normalization (for hand-judged gates).", "required": False},
        {"name": "required", "type": "list", "description": "Gate names that must all pass for ready=true. Empty means the built-in required set.", "required": False},
        {"name": "diff_stats", "type": "object", "description": "Optional {diff_text?, files?, additions?, deletions?, subject?, scope?} carried into commit_message_params / git_hint.", "required": False},
        {"name": "max_gates", "type": "integer", "description": "Max gates scored (1-30).", "required": False, "default": 16},
        {"name": "max_chars", "type": "integer", "description": "Per detail/reason char cap (1-500).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when at least one gate was scored and a scorecard was emitted.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "gate_count", "type": "integer", "description": "Gates scored.", "required": False},
        {"name": "passed", "type": "integer", "description": "Gates normalized to pass.", "required": False},
        {"name": "failed", "type": "integer", "description": "Gates normalized to fail.", "required": False},
        {"name": "unknown", "type": "integer", "description": "Gates that could not be normalized.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{gate,status,detail,reason}] rows, failures first.", "required": False},
        {"name": "blocking", "type": "list", "description": "Capped names of required gates that are fail/unknown, in fixed priority order.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when every required gate passed (no fail, no unknown, no override=false).", "required": True},
        {"name": "score", "type": "string", "description": "Capped '<passed>/<scored>' scoreboard string.", "required": False},
        {"name": "commit_message_params", "type": "string", "description": "Capped ready-to-paste commit_message params from diff_stats + gate flags.", "required": False},
        {"name": "git_hint", "type": "string", "description": "Capped ready-to-paste git commit hint (with the confirm=true reminder), or a 'not ready' hint listing blockers.", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Capped ready-to-paste read_from_file params from the top failing gate's file/line detail, when present.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when gates/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed results, bad op or bad caps.", "required": False},
    ],
    "config_schema": [
        {"name": "max_gates", "type": "integer", "label": "Max Gates", "description": "Max gates scored (1-30).", "required": False, "default": 16},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per detail/reason cap (1-500).", "required": False, "default": 240},
    ],
}
