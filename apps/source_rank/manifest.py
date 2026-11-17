MANIFEST = {
    "app_id": "source_rank",
    "name": "Source Rank",
    "description": (
        "Offline source prioritizer for research loops: normalize/dedupe URLs, "
        "score authority (HTTPS, domain suffix, trusted domains), freshness and "
        "metadata completeness, emit a capped ranked list with reasons and a "
        "ready-to-paste fetch_params sketch for the best source. No I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🏅",
    "parameters": [
        {"name": "sources", "type": "list", "description": "[{url, title?, snippet?, date?}] rows to rank (primary offline path).", "required": False},
        {"name": "reference_date", "type": "string", "description": "ISO date 'YYYY-MM-DD' freshness is measured against (default: fixed epoch 2026-01-01 for determinism).", "required": False, "default": "2026-01-01"},
        {"name": "trusted_domains", "type": "string", "description": "Comma-separated trusted domain suffixes (e.g. nasa.gov,nih.gov).", "required": False, "default": ""},
        {"name": "freshness_days", "type": "integer", "description": "Age in days beyond which freshness credit is zero (max 3650).", "required": False, "default": 365},
        {"name": "max_sources", "type": "integer", "description": "Cap on ranked rows emitted (max 30).", "required": False, "default": 12},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when at least one valid source was ranked.", "required": True},
        {"name": "ranked", "type": "list", "description": "Capped [{url, domain, score, reasons}] rows, highest first.", "required": True},
        {"name": "rank_count", "type": "integer", "description": "Number of ranked rows emitted.", "required": True},
        {"name": "duplicates", "type": "integer", "description": "Number of duplicate URLs/domains collapsed.", "required": False},
        {"name": "best", "type": "object", "description": "Top source {url, score, reasons}.", "required": False},
        {"name": "fetch_params", "type": "object", "description": "Ready-to-paste fetch_url params for the best source, e.g. {\"url\": \"...\"}.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when ranked rows or input were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/invalid sources or bad reference_date.", "required": False},
    ],
    "config_schema": [
        {"name": "max_sources", "type": "integer", "label": "Max Sources", "description": "Maximum ranked rows emitted (1-30).", "required": False, "default": 12},
        {"name": "trusted_domains", "type": "string", "label": "Trusted Domains", "description": "Comma-separated trusted domain suffixes.", "required": False, "default": ""},
        {"name": "max_url_chars", "type": "integer", "label": "Max URL Chars", "description": "Per URL/title/snippet char cap (max 1000).", "required": False, "default": 300},
    ],
}
