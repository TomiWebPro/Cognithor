MANIFEST = {
    "app_id": "regression_proof",
    "name": "Regression Proof",
    "description": (
        "Read-only coding-loop change-verification gate: from before/after "
        "test-report-shaped results, classify each test's fail->pass transition, "
        "emit a verified flag, proven/unproven lists, counts and a ready-to-paste "
        "change_scorecard/git or test_scaffold/bug_repro handoff. No execution, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔬",
    "parameters": [
        {"name": "op", "type": "string", "description": "record|analyze|list|clear (default analyze). record stores a named before/after pair; analyze scores supplied or recorded data.", "required": False, "default": "analyze", "enum": ["record", "analyze", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Snapshot name for record/list; default 'default'.", "required": False, "default": "default"},
        {"name": "before_json", "type": "string", "description": "Before-fix test results: JSON list of {name,status,reason?} or {tests:[...]} / name->status object (test_report shape).", "required": False, "default": "[]"},
        {"name": "after_json", "type": "string", "description": "After-fix test results, same shape as before_json.", "required": False, "default": "[]"},
        {"name": "fix_json", "type": "string", "description": "Optional {diff?, files?, focus?} from patch_sketch/patch_apply, echoed in the verified handoff.", "required": False},
        {"name": "diagnosis_json", "type": "string", "description": "Optional bug_repro/traceback_explain result used only for the still-red handoff hint.", "required": False},
        {"name": "match_mode", "type": "string", "description": "exact|normalized test-name matching (normalized lowercases and strips class/path/param prefixes).", "required": False, "default": "normalized", "enum": ["exact", "normalized"]},
        {"name": "treat_error", "type": "boolean", "description": "Treat status 'error' as fail (default true).", "required": False, "default": True},
        {"name": "treat_skip", "type": "string", "description": "How to treat 'skip': fail|ignore (default ignore).", "required": False, "default": "ignore", "enum": ["fail", "ignore"]},
        {"name": "max_tests", "type": "integer", "description": "Max test results consumed per side (1-100, default 60).", "required": False, "default": 60},
        {"name": "max_rows", "type": "integer", "description": "Max transition rows emitted (1-60, default 30).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per name/reason/hint char cap (1-500, default 240).", "required": False, "default": 240},
        {"name": "state_json", "type": "string", "description": "Optional state seed/transplant for named snapshots (self-tab authoritative).", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (verified=false is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Snapshot used/affected.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{name, before, after, verdict, reason}] transition rows.", "required": False},
        {"name": "counts", "type": "object", "description": "{regression_proven, already_green, still_red, regressed, new_pass, missing_after, unknown} counts.", "required": False},
        {"name": "proven", "type": "list", "description": "Test names that flipped fail->pass (the actual regression proofs).", "required": False},
        {"name": "unproven", "type": "list", "description": "Test names that were already green or were never captured failing.", "required": False},
        {"name": "regressions", "type": "list", "description": "Test names that flipped pass->fail.", "required": False},
        {"name": "verified", "type": "boolean", "description": "True iff >=1 regression_proven and no still_red or regressed.", "required": True},
        {"name": "trustworthy", "type": "boolean", "description": "Verified plus no unknown/missing_after rows.", "required": False},
        {"name": "next_action", "type": "string", "description": "Ready-to-paste change_scorecard/git sketch when verified; test_scaffold/bug_repro/re-test sketch otherwise.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when tests/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty results, bad op/caps/match_mode.", "required": False},
    ],
    "config_schema": [
        {"name": "match_mode", "type": "string", "label": "Match Mode", "description": "exact|normalized test-name matching.", "required": False, "default": "normalized"},
        {"name": "treat_error", "type": "boolean", "label": "Treat Error As Fail", "description": "Count 'error' status as fail.", "required": False, "default": True},
        {"name": "max_tests", "type": "integer", "label": "Max Tests", "description": "Max test results per side (1-100).", "required": False, "default": 60},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/hint char cap (1-500).", "required": False, "default": 240},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max transition rows kept (1-100).", "required": False, "default": 30},
        {"name": "treat_skip", "type": "string", "label": "Treat Skip", "description": "Count a skipped test as fail|ignore.", "required": False, "default": "ignore"},
    ],
}
