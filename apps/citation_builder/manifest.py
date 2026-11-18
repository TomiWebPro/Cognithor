MANIFEST = {
    "app_id": "citation_builder",
    "name": "Citation Builder",
    "description": (
        "Deterministic offline reference-list / citation-map builder for the "
        "research loop: dedupe a capped source set by normalized URL/title/id, "
        "number references by first claim use, map claims to [n] via explicit "
        "source_ids or a documented token-overlap heuristic, flag uncited "
        "claims / unused sources / missing metadata, and emit a refs_block plus "
        "ready-to-paste answer_draft / answer_review / provenance_check / "
        "web_search params. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📚",
    "parameters": [
        {"name": "op", "type": "string", "description": "build|list|clear (default build). build scores supplied sources/claims; list re-reads a stored bibliography; clear resets it.", "required": False, "default": "build", "enum": ["build", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Bibliography name for build/list/clear (default 'default').", "required": False, "default": "default"},
        {"name": "sources_json", "type": "string", "description": "JSON list of {id?,title?,url?,publisher?,date?,type?,quote?,claim_ids?} (source_notebook/evidence_matrix shape). JSON string or native list accepted.", "required": False, "default": "[]"},
        {"name": "claims_json", "type": "string", "description": "JSON list of {id,text,source_ids?} (answer_seed/claim_extract shape). When empty, sources are numbered in first-appearance order and citations stay empty.", "required": False, "default": "[]"},
        {"name": "style", "type": "string", "description": "numbered|footnote|author_date refs_block format (default numbered).", "required": False, "default": "numbered", "enum": ["numbered", "footnote", "author_date"]},
        {"name": "dedupe_by", "type": "string", "description": "url|title|id dedupe key, in that priority order with fallback (default url).", "required": False, "default": "url", "enum": ["url", "title", "id"]},
        {"name": "strip_params", "type": "string", "description": "Comma-separated query params/fragments stripped before URL dedupe (default tracking utm_* + fragment).", "required": False, "default": "utm_source,utm_medium,utm_campaign,utm_term,utm_content,#"},
        {"name": "min_overlap", "type": "integer", "description": "Min shared >=4-char word tokens between claim text and source title/quote for a heuristic link (1-6, default 2). Only used when source_ids is absent.", "required": False, "default": 2},
        {"name": "max_sources", "type": "integer", "description": "Max sources consumed (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_claims", "type": "integer", "description": "Max claims consumed (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_refs", "type": "integer", "description": "Max numbered references emitted (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per label/title/reason/hint char cap (1-500, default 200).", "required": False, "default": 200},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the bibliography registry; wins over tab state when supplied.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (uncited claims / incomplete metadata are valid results).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Bibliography name used/affected.", "required": False},
        {"name": "source_count", "type": "integer", "description": "Sources consumed after caps.", "required": False},
        {"name": "claim_count", "type": "integer", "description": "Claims consumed after caps.", "required": False},
        {"name": "ref_count", "type": "integer", "description": "Numbered references emitted.", "required": False},
        {"name": "cited_claim_count", "type": "integer", "description": "Claims linked to >=1 reference.", "required": False},
        {"name": "uncited_count", "type": "integer", "description": "Claims with no resolvable source.", "required": False},
        {"name": "unused_count", "type": "integer", "description": "Retained sources never cited by a claim.", "required": False},
        {"name": "incomplete_count", "type": "integer", "description": "Cited references missing title/url/date metadata (never fabricated).", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when >=1 claim, no uncited claim and no incomplete cited reference.", "required": True},
        {"name": "references", "type": "list", "description": "Capped [{n,source_id,label,url,publisher,date,used_by_claims,complete}] rows.", "required": False},
        {"name": "citations", "type": "list", "description": "Capped [{claim_id,claim_text,refs:[n,...],via}] rows; via=explicit|overlap.", "required": False},
        {"name": "uncited_claims", "type": "list", "description": "Capped [{claim_id,text,reason}] rows — never a guessed source.", "required": False},
        {"name": "unused_sources", "type": "list", "description": "Capped [{source_id,title,url}] rows (fetched but not cited).", "required": False},
        {"name": "incomplete", "type": "list", "description": "Capped [{n,missing:[field,...],reason}] rows for cited references.", "required": False},
        {"name": "refs_block", "type": "string", "description": "Ready-to-paste capped references text in the chosen style.", "required": False},
        {"name": "draft_hint", "type": "string", "description": "Ready-to-paste answer_draft params including the refs_block appendix.", "required": False},
        {"name": "review_hint", "type": "string", "description": "Ready-to-paste answer_review params with citation fields to check.", "required": False},
        {"name": "provenance_hint", "type": "string", "description": "Ready-to-paste provenance_check params pairing claim ids with source ids.", "required": False},
        {"name": "search_hint", "type": "string", "description": "Ready-to-paste query_planner / web_search params to find a source for uncited claims.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when sources/claims/refs/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty sources, bad op/style/dedupe/caps.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that built the bibliography (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped bibliography registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "style", "type": "string", "label": "Refs Style", "description": "numbered|footnote|author_date.", "required": False, "default": "numbered"},
        {"name": "dedupe_by", "type": "string", "label": "Dedupe Key", "description": "url|title|id.", "required": False, "default": "url"},
        {"name": "max_sources", "type": "integer", "label": "Max Sources", "description": "Maximum sources consumed (1-40).", "required": False, "default": 20},
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Maximum claims consumed (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per label/title/reason char cap (1-500).", "required": False, "default": 200},
    ],
}
