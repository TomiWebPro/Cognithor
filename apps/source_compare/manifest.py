MANIFEST = {
    "app_id": "source_compare",
    "name": "Source Compare",
    "description": (
        "Offline deterministic two-source comparison: cache bounded cleaned "
        "documents per doc_id, compare two docs (or inline texts) into capped "
        "agree/contradict/unique_a/unique_b statement pairs with similarity, "
        "reason, a has_conflict flag and a ready-to-paste evidence hint. No I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "⚖️",
    "parameters": [
        {"name": "op", "type": "string", "description": "cache|compare|list|clear (default compare).", "required": False, "default": "compare", "enum": ["cache", "compare", "list", "clear"]},
        {"name": "doc_id", "type": "string", "description": "Document id for op=cache.", "required": False},
        {"name": "text", "type": "string", "description": "Document text for op=cache (paste once).", "required": False},
        {"name": "doc_a", "type": "string", "description": "Cached doc id A for op=compare.", "required": False},
        {"name": "doc_b", "type": "string", "description": "Cached doc id B for op=compare.", "required": False},
        {"name": "text_a", "type": "string", "description": "Inline text A (offline alternative to doc_a).", "required": False},
        {"name": "text_b", "type": "string", "description": "Inline text B (offline alternative to doc_b).", "required": False},
        {"name": "max_docs", "type": "integer", "description": "Max cached docs retained (1-30).", "required": False, "default": 12},
        {"name": "max_doc_chars", "type": "integer", "description": "Max chars per cached doc (1-20000).", "required": False, "default": 6000},
        {"name": "max_sentences", "type": "integer", "description": "Max sentences compared per side (1-200).", "required": False, "default": 60},
        {"name": "max_rows", "type": "integer", "description": "Max aligned rows emitted (1-80).", "required": False, "default": 30},
        {"name": "min_overlap", "type": "number", "description": "Below this token overlap a statement is unique (0-1, default 0.30).", "required": False, "default": 0.30},
        {"name": "agree_threshold", "type": "number", "description": "At/above this overlap with no conflict signal -> agree (0-1, default 0.80).", "required": False, "default": 0.80},
        {"name": "max_chars", "type": "integer", "description": "Per snippet/reason char cap (max 1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (a contradiction found is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "agree_count", "type": "integer", "description": "Rows classified agree.", "required": False},
        {"name": "contradict_count", "type": "integer", "description": "Rows classified contradict.", "required": False},
        {"name": "unique_a_count", "type": "integer", "description": "Rows only in source A.", "required": False},
        {"name": "unique_b_count", "type": "integer", "description": "Rows only in source B.", "required": False},
        {"name": "has_conflict", "type": "boolean", "description": "True when contradict_count > 0.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{id, kind, a_snippet, b_snippet, similarity, reason}] rows.", "required": False},
        {"name": "compare_hint", "type": "string", "description": "Ready-to-paste evidence_matrix add_evidence / claim_extract params for the top contradiction.", "required": False},
        {"name": "docs", "type": "list", "description": "Capped [{doc_id, chars}] overview (list).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when docs/sentences/rows/snippets were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty input, unknown doc_id, both/no inline texts or bad thresholds.", "required": False},
    ],
    "config_schema": [
        {"name": "max_sentences", "type": "integer", "label": "Max Sentences", "description": "Max sentences compared per side (1-200).", "required": False, "default": 60},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max aligned rows emitted (1-80).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per snippet/reason char cap (max 1000).", "required": False, "default": 300},
        {"name": "max_docs", "type": "integer", "label": "Max Docs", "description": "Cached documents kept per tab (1-30).", "required": False, "default": 12},
        {"name": "max_doc_chars", "type": "integer", "label": "Max Doc Chars", "description": "Per cached document char cap (1-20000).", "required": False, "default": 6000},
    ],
}
