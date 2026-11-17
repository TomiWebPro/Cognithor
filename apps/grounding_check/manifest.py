MANIFEST = {
    "app_id": "grounding_check",
    "name": "Grounding Check",
    "description": (
        "Offline quote-to-source verifier: cache a bounded cleaned document per "
        "doc_id, then check one or many {id, quote} rows against it (or inline "
        "text) with strict/folded/token-window matching -> grounded rows with "
        "method, similarity, position and matched snippet, counts and an "
        "all_grounded flag. No I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔎",
    "parameters": [
        {"name": "op", "type": "string", "description": "check|add_doc|list_docs|clear (default check).", "required": False, "default": "check", "enum": ["check", "add_doc", "list_docs", "clear"]},
        {"name": "doc_id", "type": "string", "description": "Document id for add_doc/clear, or the source to check against.", "required": False},
        {"name": "url", "type": "string", "description": "Optional source URL label stored with the document (add_doc).", "required": False},
        {"name": "text", "type": "string", "description": "Document text for add_doc, or inline source text for check when no doc_id is given.", "required": False},
        {"name": "quotes", "type": "list", "description": "Rows {id, quote} to verify (op=check).", "required": False},
        {"name": "quote", "type": "string", "description": "Single quote string to verify (op=check convenience).", "required": False},
        {"name": "quote_id", "type": "string", "description": "Id for the single quote (default 'q1').", "required": False, "default": "q1"},
        {"name": "mode", "type": "string", "description": "strict=exact substring; loose=case/whitespace/punctuation folded; token=best-window token overlap (default loose).", "required": False, "default": "loose", "enum": ["strict", "loose", "token"]},
        {"name": "window", "type": "integer", "description": "Token window size for mode=token (10-200).", "required": False, "default": 40},
        {"name": "min_similarity", "type": "number", "description": "Similarity threshold for grounded in mode=token (0-1).", "required": False, "default": 0.6},
        {"name": "max_docs", "type": "integer", "description": "Max cached documents (1-30).", "required": False, "default": 10},
        {"name": "max_doc_chars", "type": "integer", "description": "Char cap per cached document (max 20000).", "required": False, "default": 4000},
        {"name": "max_quotes", "type": "integer", "description": "Max quotes checked per call (1-50).", "required": False, "default": 20},
        {"name": "max_quote_chars", "type": "integer", "description": "Char cap per quote (max 2000).", "required": False, "default": 400},
        {"name": "max_chars", "type": "integer", "description": "Per matched-snippet char cap (max 1000).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (ungrounded quotes still success).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "doc_id", "type": "string", "description": "Document affected.", "required": False},
        {"name": "checks", "type": "list", "description": "Capped [{id, quote, grounded, method, similarity, position, matched_snippet, reason}] rows (check).", "required": False},
        {"name": "total", "type": "integer", "description": "Quotes checked.", "required": False},
        {"name": "grounded_count", "type": "integer", "description": "Quotes grounded in the source.", "required": False},
        {"name": "ungrounded_count", "type": "integer", "description": "Quotes not found in the source.", "required": False},
        {"name": "all_grounded", "type": "boolean", "description": "True when every checked quote was grounded.", "required": False},
        {"name": "lowest_similarity", "type": "number", "description": "Lowest similarity among grounded token-mode matches.", "required": False},
        {"name": "docs", "type": "list", "description": "Capped [{doc_id, url, chars}] overview (list_docs).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when docs/quotes/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on missing text/doc, invalid mode, unknown doc_id or empty quotes.", "required": False},
    ],
    "config_schema": [
        {"name": "max_docs", "type": "integer", "label": "Max Docs", "description": "Maximum cached documents (1-30).", "required": False, "default": 10},
        {"name": "max_doc_chars", "type": "integer", "label": "Max Doc Chars", "description": "Char cap per cached document (max 20000).", "required": False, "default": 4000},
        {"name": "max_quotes", "type": "integer", "label": "Max Quotes", "description": "Maximum quotes checked per call (1-50).", "required": False, "default": 20},
        {"name": "max_quote_chars", "type": "integer", "label": "Max Quote Chars", "description": "Char cap per quote (max 2000).", "required": False, "default": 400},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per matched-snippet char cap (max 1000).", "required": False, "default": 200},
    ],
}
