MANIFEST = {
    "app_id": "flaky_detector",
    "name": "Flaky Detector",
    "description": (
        "Read-only offline cross-run test-stability classifier for the coding "
        "loop: from capped test_report-shaped runs (+ optional per-test "
        "observations) classify each test as flaky, deterministic_fail, "
        "new_fail, intermittent_error or stable_pass; emit counts, a "
        "trustworthy_run flag and ready-to-paste test_selector / bug_repro / "
        "change-verify next actions. No execution, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📉",
    "parameters": [
        {"name": "op", "type": "string", "description": "analyze|clear (default analyze).", "required": False, "default": "analyze", "enum": ["analyze", "clear"]},
        {"name": "runs", "type": "list", "description": "List (or JSON string) of test_report-shaped runs: [{label?, passed?, failed?, errors?, skipped?, ok?, failures?:[{name,reason?,snippet?}], observations?:[{name,status:pass|fail|error}]}].", "required": False},
        {"name": "min_flips", "type": "integer", "description": "Minimum pass<->fail status flips to call a test flaky (1-8).", "required": False, "default": 1},
        {"name": "rerun_count", "type": "integer", "description": "Repeats suggested in the flaky re-run hint (1-20).", "required": False, "default": 3},
        {"name": "max_runs", "type": "integer", "description": "Max runs consumed (1-30).", "required": False, "default": 12},
        {"name": "max_tests", "type": "integer", "description": "Max distinct tests tracked (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "description": "Max result rows (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per name/reason/snippet char cap (1-500).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a run list was parsed and a stability report emitted.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "run_count", "type": "integer", "description": "Runs consumed.", "required": False},
        {"name": "test_count", "type": "integer", "description": "Distinct tests tracked.", "required": False},
        {"name": "partial", "type": "boolean", "description": "True when a run omitted observations (failures-only fallback); classification is coarser.", "required": False},
        {"name": "tests", "type": "list", "description": "Capped [{name,status,appearances,pass_count,fail_count,error_count,flips,reason}] rows.", "required": False},
        {"name": "counts", "type": "object", "description": "{flaky,deterministic_fail,new_fail,intermittent_error,stable_pass,single_run}.", "required": False},
        {"name": "flaky", "type": "list", "description": "Capped names of flaky tests.", "required": False},
        {"name": "deterministic_fail", "type": "list", "description": "Capped names of tests failing every run they appear in.", "required": False},
        {"name": "new_fail", "type": "list", "description": "Capped names first seen failing in the latest run.", "required": False},
        {"name": "stable_pass", "type": "list", "description": "Capped names passing every run they appear in.", "required": False},
        {"name": "trustworthy_run", "type": "boolean", "description": "True when the latest run is clean and no flaky/deterministic failure exists.", "required": True},
        {"name": "rerun_hint", "type": "string", "description": "Capped 're-run <names> N times before trusting' hint for flaky tests.", "required": False},
        {"name": "select_params", "type": "string", "description": "Capped ready-to-paste test_selector.map params for flaky/new-fail test paths that look like files.", "required": False},
        {"name": "diagnose_params", "type": "string", "description": "Capped ready-to-paste bug_repro.build params from the top deterministic failure's reason/snippet.", "required": False},
        {"name": "change_hint", "type": "string", "description": "Capped 'new failure — check the current diff / change_impact' hint.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when runs/tests/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed runs, bad op or bad caps.", "required": False},
    ],
    "config_schema": [
        {"name": "min_flips", "type": "integer", "label": "Min Flips", "description": "Flips required to call flaky (1-8).", "required": False, "default": 1},
        {"name": "rerun_count", "type": "integer", "label": "Rerun Count", "description": "Suggested re-run repeats (1-20).", "required": False, "default": 3},
        {"name": "max_tests", "type": "integer", "label": "Max Tests", "description": "Max distinct tests tracked (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per name/reason/snippet cap (1-500).", "required": False, "default": 240},
        {"name": "max_runs", "type": "integer", "label": "Max Runs", "description": "Max run payloads consumed (1-30).", "required": False, "default": 12},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max rows emitted (1-60).", "required": False, "default": 30},
    ],
}
