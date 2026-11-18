MANIFEST = {
    "app_id": "bug_repro",
    "name": "Bug Repro",
    "description": (
        "Read-only reproduction-sketch builder for the coding loop: from a "
        "traceback_explain-shaped result plus bounded source (inline or "
        "path-guarded), find the focus function via AST (no execution), infer "
        "stub argument values from the exception message and source literals, "
        "and emit an inert repro snippet with TODO placeholders, a needs list, "
        "ready-to-paste python_sandbox/read_from_file/test_scaffold params and "
        "shrink hints. Never executes the emitted code."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧪",
    "parameters": [
        {"name": "op", "type": "string", "description": "build|clear (default build).", "required": False, "default": "build", "enum": ["build", "clear"]},
        {"name": "traceback_json", "type": "string", "description": "traceback_explain-shaped JSON: {exception_type, message?, frames:[{file?,line,func?,source_line?}], focus_index?}. A decoded object is also accepted.", "required": False},
        {"name": "exception_type", "type": "string", "description": "Fallback exception type when traceback_json is absent (requires source + line).", "required": False, "default": ""},
        {"name": "message", "type": "string", "description": "Fallback exception message when traceback_json is absent.", "required": False, "default": ""},
        {"name": "source", "type": "string", "description": "Inline source text of the focus file (optional; used instead of path).", "required": False},
        {"name": "path", "type": "string", "description": "Path-guarded file to read a bounded window around the focus line instead of inline source.", "required": False},
        {"name": "line", "type": "integer", "description": "Fallback 1-based failing line when no frames are supplied (1-100000).", "required": False, "default": 0},
        {"name": "focus_index", "type": "integer", "description": "0-based frame to reproduce; default = deepest frame.", "required": False, "default": -1},
        {"name": "style", "type": "string", "description": "bare|pytest — bare emits a plain try/except snippet for python_sandbox; pytest emits a test_raises-shaped sketch (default bare).", "required": False, "default": "bare", "enum": ["bare", "pytest"]},
        {"name": "max_source_lines", "type": "integer", "description": "Max source lines parsed/read (1-400).", "required": False, "default": 120},
        {"name": "max_stubs", "type": "integer", "description": "Max stub/needs entries (1-30).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Per snippet/hint char cap (1-1000).", "required": False, "default": 500},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a traceback/source pair was parsed and a sketch built (an unready sketch is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "exception_type", "type": "string", "description": "Exception type used in the sketch.", "required": False},
        {"name": "message", "type": "string", "description": "Exception message used for stub inference (capped).", "required": False},
        {"name": "focus", "type": "string", "description": "file:line in func of the reproduced frame, or empty.", "required": False},
        {"name": "function", "type": "string", "description": "Enclosing function/method name, or '<module>'.", "required": False},
        {"name": "failing_line", "type": "string", "description": "Capped source text of the failing statement.", "required": False},
        {"name": "code", "type": "string", "description": "Capped inert repro snippet (never executed by this app).", "required": False},
        {"name": "stubs", "type": "object", "description": "Inferred {name: literal} stub values (JSON-serializable literals only).", "required": False},
        {"name": "needs", "type": "list", "description": "Capped [{name, reason, value_hint}] entries with no concrete stub.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when every needed input has a concrete stub (no TODO placeholders).", "required": True},
        {"name": "read_params", "type": "string", "description": "Ready-to-paste read_from_file params for the focus source, or empty.", "required": False},
        {"name": "sandbox_params", "type": "string", "description": "Ready-to-paste python_sandbox params carrying the repro code, or a fill-TODO hint.", "required": False},
        {"name": "scaffold_params", "type": "string", "description": "Ready-to-paste test_scaffold raises-case params for this function/exception, or empty.", "required": False},
        {"name": "shrink_hints", "type": "list", "description": "Capped short suggestions for lines/locals that can be dropped or stubbed.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when frames/source/lines/stubs/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on malformed traceback, no frames/source, SyntaxError, invalid focus_index/style or path denial.", "required": False},
    ],
    "config_schema": [
        {"name": "max_source_lines", "type": "integer", "label": "Max Source Lines", "description": "Max source lines parsed/read (1-400).", "required": False, "default": 120},
        {"name": "max_stubs", "type": "integer", "label": "Max Stubs", "description": "Max stub/needs entries (1-30).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per snippet/hint char cap (1-1000).", "required": False, "default": 500},
    ],
}
