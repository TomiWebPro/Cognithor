MANIFEST = {
    "app_id": "source_appraisal",
    "name": "Source Appraisal",
    "description": (
        "Deterministic offline source-bias / conflict-of-interest appraiser for "
        "the research loop: classify source type, detect COI/disclosure and "
        "promotional-language density over cleaned document text, flag "
        "single-vendor corroboration, emit a credibility tier with caveats and "
        "ready-to-paste claim_verdict / answer_draft / web_search handoffs. "
        "Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "⚖️",
    "parameters": [
        {"name": "op", "type": "string", "description": "appraise|add_doc|list_docs|get|clear (default appraise). appraise scores docs_json or the cached registry.", "required": False, "default": "appraise", "enum": ["appraise", "add_doc", "list_docs", "get", "clear"]},
        {"name": "docs_json", "type": "string", "description": "JSON list of {doc_id?,title?,url?,org?,text?} docs to appraise inline (html_to_text output shape). A JSON string is also accepted.", "required": False, "default": "[]"},
        {"name": "doc_id", "type": "string", "description": "Document id for add_doc/get/clear.", "required": False, "default": ""},
        {"name": "text", "type": "string", "description": "Cleaned document text for add_doc, or a single inline doc for appraise when docs_json is empty.", "required": False, "default": ""},
        {"name": "title", "type": "string", "description": "Optional source title stored with the cached doc.", "required": False, "default": ""},
        {"name": "url", "type": "string", "description": "Optional source URL stored with the cached doc (used for a domain-type hint).", "required": False, "default": ""},
        {"name": "org", "type": "string", "description": "Optional declared organization/publisher; two docs with the same normalized org never count as independent corroboration.", "required": False, "default": ""},
        {"name": "promo_threshold", "type": "number", "description": "Promotional hits per 1000 words at/above which a doc is flagged promotional (0-100, default 6).", "required": False, "default": 6},
        {"name": "max_docs", "type": "integer", "description": "Max cached docs / docs appraised per call (1-30, default 12).", "required": False, "default": 12},
        {"name": "max_rows", "type": "integer", "description": "Max rows per output list (1-40, default 12).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Per caveat/reason/snippet/hint char cap (1-500, default 200).", "required": False, "default": 200},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the doc registry; wins over tab state when supplied.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (a low-credibility appraisal is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "doc_count", "type": "integer", "description": "Documents appraised / cached.", "required": False},
        {"name": "tier_counts", "type": "object", "description": "Counts by credibility tier {independent_primary, institutional, commercial, promotional, unknown}.", "required": False},
        {"name": "results", "type": "list", "description": "Capped [{doc_id,source_type,coi_signals,type_signals,promo_density,credibility,independence,caveats,reason}] rows.", "required": False},
        {"name": "low_credibility", "type": "list", "description": "Capped doc_ids whose credibility is low/promotional.", "required": False},
        {"name": "single_vendor_corroboration", "type": "boolean", "description": "True when >1 appraised doc shares the only declared org/registrable domain.", "required": False},
        {"name": "independent_sources", "type": "integer", "description": "Count of appraised docs rated independent and high-credibility.", "required": False},
        {"name": "verdict_hint", "type": "string", "description": "Ready-to-paste claim_verdict evidence params with a lowered confidence/caveat for low-credibility sources.", "required": False},
        {"name": "answer_hint", "type": "string", "description": "Ready-to-paste answer_draft hedge guidance (attribute/hedge promotional or single-vendor claims).", "required": False},
        {"name": "search_hint", "type": "string", "description": "Ready-to-paste web_search / query_planner.add params to find independent corroboration when none exists.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when docs/rows/chars/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty doc, bad cap/threshold or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the appraisal (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped JSON doc registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "promo_threshold", "type": "string", "label": "Promo Threshold", "description": "Promotional hits per 1000 words that flag a doc (0-100).", "required": False, "default": "6"},
        {"name": "max_docs", "type": "integer", "label": "Max Docs", "description": "Maximum docs cached/appraised per call (1-30).", "required": False, "default": 12},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows per output list (1-40).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per caveat/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
