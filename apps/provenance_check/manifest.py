MANIFEST = {
    "app_id": "provenance_check",
    "name": "Provenance Check",
    "description": (
        "Read-only echo-chamber detector for the research loop: follow origin/"
        "cites links between sources, resolve each to its primary root, count "
        "independent roots per claim, flag collapsed support and emit "
        "ready-to-paste claim_verdict/source_diversity hints. Offline, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔗",
    "parameters": [
        {"name": "op", "type": "string", "description": "analyze|clear (default analyze).", "required": False, "default": "analyze", "enum": ["analyze", "clear"]},
        {"name": "sources_json", "type": "string", "description": "JSON list of {id, url?, origin?, cites?, claim?}. Primary input.", "required": False},
        {"name": "edges_json", "type": "string", "description": "JSON list of {from, to} citation edges (additive to inline cites/origin).", "required": False, "default": "[]"},
        {"name": "claim_key", "type": "string", "description": "Field name to group sources by a claim (default 'claim').", "required": False, "default": "claim"},
        {"name": "origin_field", "type": "string", "description": "Field naming a source's declared primary (default 'origin').", "required": False, "default": "origin"},
        {"name": "echo_threshold", "type": "string", "description": "Fraction of a claim's sources sharing one root that flags an echo (0-1, default 0.6). String: validated in handler.", "required": False, "default": "0.6"},
        {"name": "sources_state", "type": "string", "description": "Capped JSON seed/transplant of the last source graph; wins over tab state when supplied.", "required": False},
        {"name": "max_sources", "type": "integer", "description": "Max sources consumed (1-100).", "required": False, "default": 40},
        {"name": "max_edges", "type": "integer", "description": "Max citation edges consumed (1-300).", "required": False, "default": 120},
        {"name": "max_claims", "type": "integer", "description": "Max claim groups emitted (1-50).", "required": False, "default": 16},
        {"name": "max_rows", "type": "integer", "description": "Max rows per list output (1-80).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per reason/params char cap (1-1000).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when sources were parsed and lineage resolved (echoes are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "source_count", "type": "integer", "description": "Sources consumed.", "required": False},
        {"name": "edge_count", "type": "integer", "description": "Citation edges followed.", "required": False},
        {"name": "claim_count", "type": "integer", "description": "Distinct claim groups.", "required": False},
        {"name": "echo_count", "type": "integer", "description": "Claim groups whose support collapses to one origin.", "required": False},
        {"name": "independent_count", "type": "integer", "description": "Claim groups with >= 2 distinct roots.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no claim group is flagged as an echo.", "required": False},
        {"name": "groups", "type": "list", "description": "Capped [{claim, sources, roots, independent_roots, echo_factor, flag}] rows.", "required": False},
        {"name": "echoes", "type": "list", "description": "Capped [{claim, origin, echo_factor, reason}] rows for flagged groups.", "required": False},
        {"name": "unresolved", "type": "list", "description": "Capped [{id, reason}] rows for cycles/dangling cites (reason: cycle|dangling|depth_cap).", "required": False},
        {"name": "verdict_params", "type": "dict", "description": "Ready-to-paste claim_verdict params for the top echo (one source per distinct root; empty when clean).", "required": False},
        {"name": "diversity_hint", "type": "string", "description": "Ready-to-paste source_diversity focus hint for the over-represented origin.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when sources/edges/claims/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed sources, bad edges_json or bad echo_threshold.", "required": False},
    ],
    "config_schema": [
        {"name": "echo_threshold", "type": "string", "label": "Echo Threshold", "description": "Fraction of one root that flags an echo (0-1, default 0.6).", "required": False, "default": "0.6"},
        {"name": "max_sources", "type": "integer", "label": "Max Sources", "description": "Maximum sources consumed (1-100).", "required": False, "default": 40},
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Maximum claim groups emitted (1-50).", "required": False, "default": 16},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/params char cap (1-1000).", "required": False, "default": 240},
    ],
}
