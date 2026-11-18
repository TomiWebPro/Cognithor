MANIFEST = {
    "app_id": "claim_cluster",
    "name": "Claim Cluster",
    "description": (
        "Deterministic offline cross-source claim clustering and consensus for "
        "the research loop: group near-duplicate source-tagged claims by "
        "normalized token overlap, emit capped clusters with representative, "
        "distinct sources, single/corroborated/contested verdict and ready-to-"
        "paste claim_verdict evidence params plus an answer_draft topic hint. "
        "Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧬",
    "parameters": [
        {"name": "op", "type": "string", "description": "add|cluster|list|get|clear (default cluster). add registers claims; cluster runs on the registry or on inline claims_json.", "required": False, "default": "cluster", "enum": ["add", "cluster", "list", "get", "clear"]},
        {"name": "claims_json", "type": "string", "description": "JSON list of {id, text, source, stance?} claims for op=add, or an inline one-shot set for op=cluster. stance in supports|contradicts|neutral (default supports).", "required": False, "default": "[]"},
        {"name": "id", "type": "string", "description": "Cluster id for op=get.", "required": False, "default": ""},
        {"name": "claims_state", "type": "string", "description": "Capped JSON seed/transplant of the claim registry; wins over tab state when supplied.", "required": False},
        {"name": "threshold", "type": "string", "description": "Minimum token-overlap similarity to join a cluster (0-1, default 0.55). String: validated in handler.", "required": False, "default": "0.55"},
        {"name": "min_sources", "type": "integer", "description": "Distinct sources needed for 'corroborated' (1-10, default 2).", "required": False, "default": 2},
        {"name": "max_claims", "type": "integer", "description": "Max registered claims (1-200, default 80).", "required": False, "default": 80},
        {"name": "max_clusters", "type": "integer", "description": "Max emitted clusters (1-60, default 25).", "required": False, "default": 25},
        {"name": "max_members", "type": "integer", "description": "Max members listed per cluster (1-20, default 8).", "required": False, "default": 8},
        {"name": "max_chars", "type": "integer", "description": "Per representative/reason char cap (1-1000, default 240).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when claims parsed and clustering completed (empty/contested are valid results).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "claim_count", "type": "integer", "description": "Claims considered (capped).", "required": False},
        {"name": "cluster_count", "type": "integer", "description": "Clusters emitted (capped).", "required": False},
        {"name": "clusters", "type": "list", "description": "Capped [{id, representative, member_ids, sources, source_count, stances, verdict, conflict, score}] rows sorted by source_count then score.", "required": False},
        {"name": "corroborated_count", "type": "integer", "description": "Clusters with >= min_sources distinct sources and no conflict.", "required": False},
        {"name": "contested_count", "type": "integer", "description": "Clusters holding both supports and contradicts stances.", "required": False},
        {"name": "single_source_count", "type": "integer", "description": "Clusters whose distinct-source count is 1.", "required": False},
        {"name": "verdict_params", "type": "list", "description": "Ready-to-paste claim_verdict set params per cluster: {op:'set', name:<cluster id>, claim, evidence:[{text, source, stance, confidence}], then_evaluate:true} (capped). Follow with a claim_verdict evaluate call.", "required": False},
        {"name": "draft_hint", "type": "string", "description": "Ready-to-paste answer_draft add_claim params sketch for the top corroborated cluster's representative (empty when none).", "required": False},
        {"name": "claims", "type": "list", "description": "Capped [{id, source, stance}] rows for op=list.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when claims/clusters/members/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, bad stance, non-object claim or bad threshold.", "required": False},
    ],
    "config_schema": [
        {"name": "threshold", "type": "string", "label": "Similarity Threshold", "description": "Min token-overlap to join a cluster (0-1, default 0.55).", "required": False, "default": "0.55"},
        {"name": "min_sources", "type": "integer", "label": "Min Sources", "description": "Distinct sources for 'corroborated' (1-10).", "required": False, "default": 2},
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Maximum registered claims (1-200).", "required": False, "default": 80},
        {"name": "max_clusters", "type": "integer", "label": "Max Clusters", "description": "Maximum clusters emitted (1-60).", "required": False, "default": 25},
    ],
}
