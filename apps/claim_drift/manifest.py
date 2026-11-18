MANIFEST = {
    "app_id": "claim_drift",
    "name": "Claim Drift",
    "description": (
        "Read-only offline cross-turn claim-verdict stability tracker for the "
        "research loop: from capped claim_verdict-shaped snapshots classify each "
        "tracked claim as flipped/escalated/eroded/stable/new/single, flag "
        "contested claims and a trustworthy signal, and emit ready-to-paste "
        "query_planner / claim_verdict / answer_seed next actions. No I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📉",
    "parameters": [
        {"name": "op", "type": "string", "description": "analyze|clear (default analyze).", "required": False, "default": "analyze", "enum": ["analyze", "clear"]},
        {"name": "snapshots", "type": "string", "description": "JSON string or native list of claim_verdict-shaped snapshots in turn order: [{label?,verdicts?:[{id?,claim,stance:supported|refuted|uncertain,confidence?:0-100,evidence_count?:int,sources?:[str]}]}].", "required": False},
        {"name": "confidence_delta", "type": "integer", "description": "Confidence change needed to call escalated/eroded (5-50).", "required": False, "default": 15},
        {"name": "max_snapshots", "type": "integer", "description": "Max snapshots consumed (1-30); latest kept when over cap.", "required": False, "default": 12},
        {"name": "max_claims", "type": "integer", "description": "Max distinct claims tracked (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "description": "Max history/rows emitted (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per claim/label/reason char cap (1-500).", "required": False, "default": 240},
        {"name": "drift_state", "type": "string", "description": "Capped JSON seed/transplant of this app's own tab state; wins over tab state when supplied.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent whose tabs may be read for an optional live seed (injected by the harness).", "required": False},
        {"name": "tab_label", "type": "string", "description": "Open tab label for the optional live seed path.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a snapshot list was parsed and a drift report emitted.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "snapshot_count", "type": "integer", "description": "Snapshots consumed.", "required": False},
        {"name": "claim_count", "type": "integer", "description": "Distinct claims tracked.", "required": False},
        {"name": "claims", "type": "list", "description": "Capped [{key,claim,status,first_stance,last_stance,confidence_delta,flips,history,reason}] rows.", "required": False},
        {"name": "counts", "type": "object", "description": "{flipped,escalated,eroded,stable,new,single}.", "required": False},
        {"name": "flipped", "type": "list", "description": "Capped claim keys that changed stance at least once.", "required": False},
        {"name": "contested", "type": "list", "description": "Capped claim keys whose first and last stance disagree or that flipped >=2 times.", "required": False},
        {"name": "trustworthy", "type": "boolean", "description": "True when no claim flipped/contested and the latest snapshot has no uncertain or low-confidence verdicts.", "required": True},
        {"name": "refresh_params", "type": "string", "description": "Capped ready-to-paste query_planner params to re-search flipped/contested claims.", "required": False},
        {"name": "review_params", "type": "string", "description": "Capped ready-to-paste claim_verdict params to recompute the top contested claim.", "required": False},
        {"name": "seed_params", "type": "string", "description": "Capped ready-to-paste answer_seed params from the latest snapshot's non-refuted verdicts.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when snapshots/claims/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed snapshots, bad op or bad caps.", "required": False},
    ],
    "config_schema": [
        {"name": "confidence_delta", "type": "integer", "label": "Confidence Delta", "description": "Change required to call escalated/eroded (5-50).", "required": False, "default": 15},
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Max distinct claims tracked (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per claim/label/reason cap (1-500).", "required": False, "default": 240},
    ],
}
