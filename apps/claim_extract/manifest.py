MANIFEST = {
    "app_id": "claim_extract",
    "name": "Claim Extract",
    "description": (
        "Mine ranked candidate claims/quotes from clean text with inspectable "
        "heuristics (query/keyword overlap, numbers, citation markers, hedge "
        "cues, dedupe). Bounded, tab-state only, no I/O; feeds source_notebook "
        "and evidence_matrix so research loops stop re-reading whole documents."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "⛏️",
    "parameters": [
        {"name": "text", "type": "string", "description": "Clean text to mine (e.g. html_to_text output). Offline path.", "required": False, "default": ""},
        {"name": "tab_ref", "type": "string", "description": "Optional tab_label/app_id of an open tab whose stored text to read (needs _lib/tabs.py).", "required": False, "default": ""},
        {"name": "source", "type": "string", "description": "Source label stamped on each claim (URL or short title).", "required": False, "default": ""},
        {"name": "query", "type": "string", "description": "Research query whose terms boost overlapping sentences.", "required": False, "default": ""},
        {"name": "keywords", "type": "string", "description": "Comma-separated must-find terms that boost/require a sentence.", "required": False, "default": ""},
        {"name": "dedupe", "type": "boolean", "description": "Collapse near-duplicate sentences (normalised text).", "required": False, "default": True},
        {"name": "max_claims", "type": "integer", "description": "Max claim rows returned (cap 40).", "required": False, "default": 12},
        {"name": "max_sentence_chars", "type": "integer", "description": "Skip/truncate sentences longer than this (cap 1000).", "required": False, "default": 400},
        {"name": "max_chars", "type": "integer", "description": "Cap on input text scanned (cap 60000).", "required": False, "default": 20000},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when claims were mined.", "required": True},
        {"name": "claims", "type": "list", "description": "Capped [{text, score, why, index}] rows, ranked by score.", "required": False},
        {"name": "claim_count", "type": "integer", "description": "Rows returned after caps/dedupe.", "required": False},
        {"name": "considered", "type": "integer", "description": "Sentences scored before caps.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether input/claims/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty text or unresolved tab_ref.", "required": False},
    ],
    "config_schema": [
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Default claim cap (1-40).", "required": False, "default": 12},
        {"name": "min_sentence_chars", "type": "integer", "label": "Min Sentence Chars", "description": "Drop sentences shorter than this (10-200).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "label": "Max Input Chars", "description": "Default scan cap (1000-60000).", "required": False, "default": 20000},
    ],
}
