MANIFEST = {
    "app_id": "source_dedup",
    "name": "Source Dedup",
    "description": (
        "Read-only content-level near-duplicate collapser for the research loop: "
        "normalize and shingle-compare capped source texts, cluster mirrors into "
        "canonical representatives, emit distinct counts, clusters and "
        "ready-to-paste evidence_saturation / source_diversity / source_rank "
        "handoffs with corrected (deduplicated) ids. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧬",
    "parameters": [
        {"name": "op", "type": "string", "description": "analyze|record|list|clear (default analyze). analyze scores supplied data; record appends a batch to tab state and re-scores.", "required": False, "default": "analyze", "enum": ["analyze", "record", "list", "clear"]},
        {"name": "sources_json", "type": "string", "description": "JSON list of {id,url?,title?,snippet?,text?,date?,type?} source objects (search_pool/evidence_passage/source_notebook shape).", "required": False, "default": "[]"},
        {"name": "batches_json", "type": "string", "description": "Optional JSON list of {query,sources:[...]} batches (evidence_saturation shape); each batch is deduped independently before handoff.", "required": False, "default": "[]"},
        {"name": "batch", "type": "string", "description": "A single {query,sources:[...]} batch JSON for op=record.", "required": False},
        {"name": "threshold", "type": "string", "description": "Dice similarity at/above which two sources are the same content (0.50-0.99, default 0.85). String: validated in handler.", "required": False, "default": "0.85"},
        {"name": "min_tokens", "type": "integer", "description": "Minimum normalized tokens for a source to be clusterable (1-20, default 12); shorter sources are left distinct but flagged thin.", "required": False, "default": 12},
        {"name": "max_sources", "type": "integer", "description": "Max sources compared per call (1-80, default 40).", "required": False, "default": 40},
        {"name": "max_clusters", "type": "integer", "description": "Max cluster rows emitted (1-30, default 15).", "required": False, "default": 15},
        {"name": "max_chars", "type": "integer", "description": "Per title/snippet/reason char cap (1-500, default 200).", "required": False, "default": 200},
        {"name": "dedup_state", "type": "string", "description": "Capped JSON seed/transplant of this app's own tab state; wins over tab state when supplied.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent whose tabs may be read for an optional live seed (injected by the harness).", "required": False},
        {"name": "tab_label", "type": "string", "description": "Open tab label for the optional live seed path.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (finding duplicates is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "raw_count", "type": "integer", "description": "Sources supplied before collapse.", "required": False},
        {"name": "distinct_count", "type": "integer", "description": "Number of canonical representatives after collapse.", "required": False},
        {"name": "collapsed", "type": "integer", "description": "raw_count - distinct_count.", "required": False},
        {"name": "clusters", "type": "list", "description": "Capped [{canonical,member_ids,titles,similarity,reason}] rows, largest clusters first (tie: canonical id).", "required": False},
        {"name": "canonical_sources", "type": "list", "description": "Deduplicated source objects (canonical rep of each cluster) in original order.", "required": False},
        {"name": "duplicate_ids", "type": "list", "description": "Capped ids of non-canonical mirrors.", "required": False},
        {"name": "thin_ids", "type": "list", "description": "Capped ids skipped from clustering for too few tokens (never guessed equal).", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no cluster had more than one member.", "required": True},
        {"name": "saturation_batch_json", "type": "string", "description": "JSON list of ready-to-paste evidence_saturation.record batches with canonical source ids only (one per supplied batch).", "required": False},
        {"name": "diversity_json", "type": "string", "description": "Ready-to-paste source_diversity sources_json of canonical reps (capped, sanitized).", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Ready-to-paste source_rank / provenance_check params naming the canonical and one dropped mirror for verification.", "required": False},
        {"name": "search_hint", "type": "string", "description": "Ready-to-paste query_planner.add / web_search params to seek independent coverage when clean=false.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when sources/clusters/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, bad op/threshold/caps, empty batch for record.", "required": False},
    ],
    "config_schema": [
        {"name": "threshold", "type": "string", "label": "Similarity Threshold", "description": "Dice similarity for content equivalence (0.50-0.99, default 0.85).", "required": False, "default": "0.85"},
        {"name": "max_sources", "type": "integer", "label": "Max Sources", "description": "Max sources compared per call (1-80).", "required": False, "default": 40},
        {"name": "max_clusters", "type": "integer", "label": "Max Clusters", "description": "Max cluster rows emitted (1-30).", "required": False, "default": 15},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/reason char cap (1-500).", "required": False, "default": 200},
    ],
}
