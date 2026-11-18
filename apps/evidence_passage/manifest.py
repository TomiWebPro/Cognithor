MANIFEST = {
    "app_id": "evidence_passage",
    "name": "Evidence Passage",
    "description": (
        "Read-only passage locator for the research loop: cache bounded cleaned "
        "documents per doc_id, score their sentences/windows against a claim, "
        "emit ranked quotable passages with stance hints and ready-to-paste "
        "grounding_check/claim_verdict params. Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧷",
    "parameters": [
        {"name": "op", "type": "string", "description": "locate|cache|list_docs|clear (default locate).", "required": False, "default": "locate", "enum": ["locate", "cache", "list_docs", "clear"]},
        {"name": "claim", "type": "string", "description": "The question/claim to locate evidence for (primary locate input).", "required": False},
        {"name": "docs_json", "type": "string", "description": "JSON list of {doc_id, text?} for inline cache/locate (primary input).", "required": False},
        {"name": "doc_id", "type": "string", "description": "Restrict locate to one cached doc_id; also the id for op=clear.", "required": False, "default": ""},
        {"name": "doc_state", "type": "string", "description": "Capped JSON seed/transplant of the cached docs; wins over tab state when supplied.", "required": False},
        {"name": "mode", "type": "string", "description": "sentence=split on sentence boundaries; window=fixed-char windows (default sentence).", "required": False, "default": "sentence", "enum": ["sentence", "window"]},
        {"name": "window_chars", "type": "integer", "description": "Window size for mode=window (80-2000).", "required": False, "default": 420},
        {"name": "min_score", "type": "string", "description": "Minimum 0-1 score for a passage to count as found (default 0.15). String: validated in handler.", "required": False, "default": "0.15"},
        {"name": "max_docs", "type": "integer", "description": "Max cached documents (1-30).", "required": False, "default": 10},
        {"name": "max_doc_chars", "type": "integer", "description": "Char cap per cached document (1-20000).", "required": False, "default": 5000},
        {"name": "max_rows", "type": "integer", "description": "Max passage rows emitted (1-60).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Per passage/sketch char cap (1-1000).", "required": False, "default": 260},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when docs were parsed and passages scored (not_found is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "docs_scanned", "type": "integer", "description": "Cached docs examined by locate.", "required": False},
        {"name": "passages_scanned", "type": "integer", "description": "Passages scored (capped).", "required": False},
        {"name": "found", "type": "boolean", "description": "True when a passage scored >= min_score.", "required": False},
        {"name": "top_passage", "type": "string", "description": "Highest-ranked passage text (empty when not found).", "required": False},
        {"name": "passages", "type": "list", "description": "Capped [{doc_id, passage, score, method, stance_hint, position}] rows, highest first.", "required": False},
        {"name": "grounding_params", "type": "dict", "description": "Ready-to-paste grounding_check params {op:'check', doc_id, quote, mode:'strict', quote_id:'p1'} for the top passage (empty when not found).", "required": False},
        {"name": "verdict_params", "type": "dict", "description": "Ready-to-paste claim_verdict params {op:'set', name, claim, evidence:[...], then_evaluate:{op:'evaluate'}} built from capped passages (empty when not found).", "required": False},
        {"name": "doc_ids", "type": "list", "description": "Cached doc ids (op=list_docs/cache).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when docs/passages/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty claim, malformed docs_json or bad min_score.", "required": False},
    ],
    "config_schema": [
        {"name": "mode", "type": "string", "label": "Passage Mode", "description": "sentence or window (default sentence).", "required": False, "default": "sentence"},
        {"name": "min_score", "type": "string", "label": "Min Score", "description": "Minimum 0-1 score to count as found (default 0.15).", "required": False, "default": "0.15"},
        {"name": "max_docs", "type": "integer", "label": "Max Docs", "description": "Maximum cached documents (1-30).", "required": False, "default": 10},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum passage rows (1-60).", "required": False, "default": 12},
    ],
}
