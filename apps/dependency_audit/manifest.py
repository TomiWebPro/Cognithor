MANIFEST = {
    "app_id": "dependency_audit",
    "name": "Dependency Audit",
    "description": (
        "Deterministic offline advisory dependency-hygiene gate for the coding "
        "loop: parse a capped manifest/lockfile or deps list, flag unpinned/"
        "wildcard versions, direct VCS/URL refs, prereleases, duplicate versions, "
        "license-policy violations and caller-supplied risky names, emit capped "
        "severity findings, counts, a clean flag and ready-to-paste fetch_url / "
        "web_search verification + change_scorecard params. Never fabricates a "
        "CVE. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📦",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|set|run|list|clear (default audit). audit scores supplied deps; set stores a manifest; run re-scores stored data.", "required": False, "default": "audit", "enum": ["audit", "set", "run", "list", "clear"]},
        {"name": "deps_json", "type": "string", "description": "JSON list of {name,version?,license?,ecosystem?} dependency objects (explicit structured path).", "required": False, "default": "[]"},
        {"name": "deps_text", "type": "string", "description": "Raw requirements.txt / [project.dependencies] / package.json dependencies text for inline parsing.", "required": False, "default": ""},
        {"name": "manifest", "type": "string", "description": "For set: JSON {name?, deps:[...], text?} stored in tab state.", "required": False},
        {"name": "name", "type": "string", "description": "Manifest name for set/run/list/clear (empty = current).", "required": False, "default": ""},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the manifest registry {manifests,current}; wins over tab state when supplied.", "required": False},
        {"name": "ecosystem", "type": "string", "description": "auto|python|node — selects the deps_text parsing table (default auto).", "required": False, "default": "auto", "enum": ["auto", "python", "node"]},
        {"name": "policy_json", "type": "string", "description": "Optional {licenses_allow:[...],licenses_deny:[...],require_pinned:bool,ban_direct_refs:bool}.", "required": False, "default": "{}"},
        {"name": "advisory_json", "type": "string", "description": "Optional {risky_names:[...],risky_prefixes:[...],notes:{name:reason}} caller-supplied advisory list (never fabricated).", "required": False, "default": "{}"},
        {"name": "max_deps", "type": "integer", "description": "Max dependencies parsed (1-120, default 60).", "required": False, "default": 60},
        {"name": "max_findings", "type": "integer", "description": "Max finding rows emitted (1-60, default 30).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per name/version/reason/hint char cap (1-500, default 200).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (findings are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "manifest_name", "type": "string", "description": "Manifest scored (or empty for inline audit).", "required": False},
        {"name": "dep_count", "type": "integer", "description": "Dependencies parsed.", "required": False},
        {"name": "finding_count", "type": "integer", "description": "Findings emitted.", "required": False},
        {"name": "high", "type": "integer", "description": "High-severity findings.", "required": False},
        {"name": "medium", "type": "integer", "description": "Medium-severity findings.", "required": False},
        {"name": "low", "type": "integer", "description": "Low-severity findings.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no findings were produced.", "required": True},
        {"name": "findings", "type": "list", "description": "Capped [{name,version,issue,severity,reason,verify_hint}] rows, high severity first (tie: name).", "required": False},
        {"name": "unpinned", "type": "list", "description": "Capped names with no/wildcard/upper-bound-less version.", "required": False},
        {"name": "direct_refs", "type": "list", "description": "Capped names whose version is a VCS/URL/file ref.", "required": False},
        {"name": "risky_names", "type": "list", "description": "Capped names matching the caller advisory list (or a narrow built-in typo heuristic).", "required": False},
        {"name": "license_issues", "type": "list", "description": "Capped {name,license,reason} rows violating policy.", "required": False},
        {"name": "verify_hint", "type": "string", "description": "Ready-to-paste fetch_url / web_search params to verify the top finding online.", "required": False},
        {"name": "scorecard_hint", "type": "string", "description": "Ready-to-paste change_scorecard params recording this gate's pass/fail/unknown.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when deps/findings/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty deps, bad ecosystem/caps or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the audit (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped JSON manifest registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "ecosystem", "type": "string", "label": "Ecosystem", "description": "auto|python|node parsing table for deps_text.", "required": False, "default": "auto"},
        {"name": "max_deps", "type": "integer", "label": "Max Deps", "description": "Maximum dependencies parsed (1-120).", "required": False, "default": 60},
        {"name": "max_findings", "type": "integer", "label": "Max Findings", "description": "Maximum finding rows emitted (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per name/version/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
