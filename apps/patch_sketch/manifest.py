MANIFEST = {
    "app_id": "patch_sketch",
    "name": "Patch Sketch",
    "description": (
        "Read-only coding-loop fix-sketch builder: from a bug_repro/"
        "traceback_explain diagnosis + bounded source, emit an inert unified "
        "diff sketch with a TODO (or concrete) replacement, risk concerns and "
        "ready-to-paste test_scaffold/patch_apply/read_from_file params. Never "
        "executes, writes or applies anything."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🩹",
    "parameters": [
        {"name": "op", "type": "string", "description": "build|clear (default build).", "required": False, "default": "build", "enum": ["build", "clear"]},
        {"name": "diagnosis_json", "type": "object", "description": "bug_repro/traceback_explain result as object or JSON string (exception_type, focus, function, failing_line, source).", "required": False},
        {"name": "exception_type", "type": "string", "description": "Fallback exception type when diagnosis_json is not given.", "required": False},
        {"name": "focus", "type": "string", "description": "Fallback 'file:line [in func]' focus when diagnosis_json is not given.", "required": False},
        {"name": "function", "type": "string", "description": "Fallback enclosing function name.", "required": False, "default": "<module>"},
        {"name": "focus_line", "type": "integer", "description": "1-based failing line; overrides the one parsed from focus.", "required": False},
        {"name": "source", "type": "string", "description": "Inline source text (preferred offline path).", "required": False},
        {"name": "path", "type": "string", "description": "Path-guarded .py file to read a bounded focus window from when source is absent.", "required": False},
        {"name": "replacement", "type": "string", "description": "Concrete replacement line(s) supplied by the agent/human; when present the sketch is ready=true.", "required": False},
        {"name": "context_lines", "type": "integer", "description": "Context lines around the focus in the hunk (default 3, max 20).", "required": False, "default": 3},
        {"name": "target_file", "type": "string", "description": "a/b file label for the sketch header (defaults to the focus file).", "required": False},
        {"name": "style", "type": "string", "description": "unified|pytest (sketch wrapper hint; default unified).", "required": False, "default": "unified", "enum": ["unified", "pytest"]},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a diagnosis+source pair produced a sketch (an unready TODO sketch is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "exception_type", "type": "string", "description": "Exception type carried from the diagnosis.", "required": False},
        {"name": "focus", "type": "string", "description": "file:line of the targeted frame.", "required": False},
        {"name": "function", "type": "string", "description": "Enclosing function/method name, or '<module>'.", "required": False},
        {"name": "failing_line", "type": "string", "description": "Capped source text of the line the hunk replaces.", "required": False},
        {"name": "sketch", "type": "string", "description": "Capped inert unified diff sketch (---/+++/@@/context/-old/+TODO or +replacement).", "required": False},
        {"name": "hunks", "type": "list", "description": "Capped [{header, old_line, lines}] hunk rows.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True only when a concrete replacement was supplied (no TODO marker).", "required": True},
        {"name": "concerns", "type": "list", "description": "Capped [{kind, reason, hint}] behavior-change risks to review before apply.", "required": False},
        {"name": "read_params", "type": "string", "description": "Ready-to-paste read_from_file params for the focus window.", "required": False},
        {"name": "test_params", "type": "string", "description": "Ready-to-paste test_scaffold params for a raises/regression case at the focus function.", "required": False},
        {"name": "patch_params", "type": "string", "description": "Ready-to-paste patch_apply params carrying the sketch (fill the TODO before a real apply).", "required": False},
        {"name": "repro_params", "type": "string", "description": "Ready-to-paste bug_repro params when diagnosis input was missing (empty otherwise).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when source/hunks/text/concerns were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed diagnosis, no source, bad focus line, SyntaxError or path denial.", "required": False},
    ],
    "config_schema": [
        {"name": "max_source_lines", "type": "integer", "label": "Max Source Lines", "description": "Max source lines parsed/read (1-400).", "required": False, "default": 120},
        {"name": "max_context", "type": "integer", "label": "Max Context Lines", "description": "Hunk context lines per side (0-20).", "required": False, "default": 3},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per snippet/concern char cap (1-1000).", "required": False, "default": 500},
    ],
}
