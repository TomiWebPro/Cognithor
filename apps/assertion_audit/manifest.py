MANIFEST = {
    "app_id": "assertion_audit",
    "name": "Assertion Audit",
    "description": (
        "Read-only AST test-quality gate for the coding loop: parse bounded test "
        "source (inline, path-guarded file or a list) without executing it and "
        "flag test_* functions with no assertion, unfilled TODO placeholders, "
        "trivial asserts or broad Exception raises; emit capped rows, counts, a "
        "trustworthy flag, a focus hint and a ready-to-paste test_scaffold sketch."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔍",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|clear (default audit).", "required": False, "default": "audit", "enum": ["audit", "clear"]},
        {"name": "source", "type": "string", "description": "Inline test source text (used instead of path/tests_json).", "required": False},
        {"name": "path", "type": "string", "description": "Path-guarded working-dir .py test file to parse instead of inline source.", "required": False},
        {"name": "tests_json", "type": "list", "description": "List of {path?, source} test units to audit in one call. A JSON string is also accepted.", "required": False},
        {"name": "include_unittest", "type": "boolean", "description": "Also audit TestCase methods named test_* (default true).", "required": False, "default": True},
        {"name": "max_files", "type": "integer", "description": "Max test units consumed (1-60).", "required": False, "default": 20},
        {"name": "max_tests", "type": "integer", "description": "Max test functions inspected (1-200).", "required": False, "default": 80},
        {"name": "max_rows", "type": "integer", "description": "Max row outputs (1-50).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per snippet/reason/sketch char cap (1-500).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when source parsed and an audit ran (an untrustworthy result is a valid finding).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "tests_scanned", "type": "integer", "description": "test_* functions inspected.", "required": False},
        {"name": "ok_count", "type": "integer", "description": "Tests with at least one non-trivial assertion and no issue.", "required": False},
        {"name": "no_assert_count", "type": "integer", "description": "Tests with no assertion.", "required": False},
        {"name": "placeholder_count", "type": "integer", "description": "Tests with an unfilled TODO placeholder.", "required": False},
        {"name": "trivial_count", "type": "integer", "description": "Tests with a trivial/self-comparison assertion.", "required": False},
        {"name": "broad_raises_count", "type": "integer", "description": "Tests catching bare Exception.", "required": False},
        {"name": "trustworthy", "type": "boolean", "description": "True only when tests_scanned>0 and every test is ok.", "required": True},
        {"name": "rows", "type": "list", "description": "Capped [{file, line, test, assertions, verdict, issues, reason}] rows.", "required": False},
        {"name": "read_params", "type": "string", "description": "Ready-to-paste read_from_file params for the first issue's file:line, else empty.", "required": False},
        {"name": "scaffold_params", "type": "string", "description": "Ready-to-paste test_scaffold params for placeholder tests, else empty.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/tests/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on no input, malformed JSON, SyntaxError, bad path or invalid op.", "required": False},
    ],
    "config_schema": [
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum row outputs (1-50).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per snippet/reason char cap (1-500).", "required": False, "default": 240},
        {"name": "include_unittest", "type": "boolean", "label": "Include unittest", "description": "Audit TestCase test_* methods too.", "required": False, "default": True},
    ],
}
