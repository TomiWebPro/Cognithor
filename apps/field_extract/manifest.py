MANIFEST = {
    "app_id": "field_extract",
    "name": "Field Extract",
    "description": (
        "Read-only structured field extractor for the research loop: given a "
        "capped text passage and field specs {name, label?, pattern?}, pull one "
        "value per field by label cue or anchored regex, emit capped rows with "
        "source snippets, a wide row, coverage/missing_fields and a ready-to-"
        "paste csv_table params sketch. Offline, stdlib, no I/O. Regexes are "
        "vetted against catastrophic shapes and executed under a hard wall-clock "
        "deadline (ReDoS-safe)."
    ),
    "version": "1.0.1",
    "author": "ideate",
    "icon": "🔎",
    "parameters": [
        {"name": "op", "type": "string", "description": "extract|clear (default extract).", "required": False, "default": "extract", "enum": ["extract", "clear"]},
        {"name": "text", "type": "string", "description": "Fact-bearing passage to mine (primary input).", "required": False, "default": ""},
        {"name": "fields_json", "type": "string", "description": "JSON list of field specs {name, label?, pattern?}. Primary input.", "required": False},
        {"name": "row_label", "type": "string", "description": "Optional label stamped on the wide row (e.g. a source id).", "required": False, "default": ""},
        {"name": "case_sensitive", "type": "boolean", "description": "Match labels/patterns case-sensitively (default false).", "required": False, "default": False},
        {"name": "max_fields", "type": "integer", "description": "Max field specs consumed (1-40).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "description": "Max rows emitted (1-40).", "required": False, "default": 20},
        {"name": "max_text_chars", "type": "integer", "description": "Input text char cap (max 20000).", "required": False, "default": 8000},
        {"name": "max_pattern_chars", "type": "integer", "description": "Per-regex char cap; oversized patterns rejected (max 500).", "required": False, "default": 200},
        {"name": "max_chars", "type": "integer", "description": "Per value/snippet char cap (max 1000).", "required": False, "default": 200},
        {"name": "timeout_seconds", "type": "integer", "description": "Hard wall-clock budget for all regex matches in one pass (1-10); a runaway match is interrupted.", "required": False, "default": 2},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when an extraction pass completed (partial coverage is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "row_label", "type": "string", "description": "Label stamped on the wide row.", "required": False},
        {"name": "field_count", "type": "integer", "description": "Requested field specs consumed.", "required": False},
        {"name": "row_count", "type": "integer", "description": "Fields actually found and emitted.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{row_id, field, value, snippet}] rows, one per found field.", "required": False},
        {"name": "wide_row", "type": "dict", "description": "Single {row_label?, field1: value, ...} row keyed by field name.", "required": False},
        {"name": "found_fields", "type": "list", "description": "Names of fields with a value.", "required": False},
        {"name": "missing_fields", "type": "list", "description": "Names of requested fields with no match.", "required": False},
        {"name": "coverage", "type": "string", "description": "found/requested ratio, e.g. '2/3'.", "required": False},
        {"name": "csv_params", "type": "string", "description": "Ready-to-paste csv_table params sketch carrying the extracted rows_json.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when text/fields/rows/values were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty text, malformed fields_json, bad field spec, oversized/catastrophic pattern or regex execution timeout.", "required": False},
    ],
    "config_schema": [
        {"name": "max_fields", "type": "integer", "label": "Max Fields", "description": "Maximum field specs consumed (1-40).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows emitted (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per value/snippet char cap (max 1000).", "required": False, "default": 200},
        {"name": "timeout_seconds", "type": "integer", "label": "Regex Timeout (s)", "description": "Hard wall-clock budget for all regex matches in one pass (1-10).", "required": False, "default": 2},
        {"name": "max_text_chars", "type": "integer", "label": "Max Text Chars", "description": "Input text char cap (1-20000).", "required": False, "default": 8000},
        {"name": "max_pattern_chars", "type": "integer", "label": "Max Pattern Chars", "description": "Per-regex length cap (1-500).", "required": False, "default": 200},
    ],
}
