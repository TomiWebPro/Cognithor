# Proposal: `metric_reconcile` (net)

Status: accepted by gate (2026-11-18) — built by dept/net (commit c93e22d) and merged to main by gate (2026-11-18); live in `apps/metric_reconcile/`, queued in `queues/net.md` and `BATCH-QUEUE.md`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop has a gate for almost every *kind* of claim except a
**number**:

1. **Conflicting numbers are silently mishandled.** Two sources report
   "throughput 1,050 rps" and "throughput 1,210 rps" for the same system.
   `evidence_matrix` places both rows, `source_compare` can flag the prose as
   contradicting, and `claim_verdict` adjudicates a boolean support/refute —
   but nothing asks "which value is current, which is superseded, and are the
   rest within noise?". Agents pick the first number, average them, or present
   both as consensus, all of which are wrong.
2. **Recency and methodology are never used.** The older figure is often from a
   prior version or a different benchmark; the newer one should supersede it.
   No app orders numeric observations by date and separates agreement from
   dissent, so a stale value keeps resurfacing every turn.
3. **No hand-off from numbers to verdicts.** Even when an agent notices the
   conflict, it must hand-write a `claim_verdict` or `evidence_matrix` params
   object each turn (VISION.md lens #3), and a human in the simulator cannot
   see the reconciliation logic at all.

`metric_reconcile` is a read-only, deterministic **numeric-evidence
reconciler**: given a capped `observations_json` list of
`{metric, value, unit?, date?, source?, url?, method?, confidence?}`, normalize
the metric key, group observations, pick a `current` value (latest dated wins;
tie-break by confidence then input order), treat values within a relative
`tolerance` as `agree` and the rest as `dissent`, and emit per-metric rows with
`current`, `agree`, `dissent`, `spread` and `resolved`, a global `clean` flag,
`conflicts`, and ready-to-paste `claim_verdict`/`source_compare` params for each
unresolved conflict. Stdlib only, tab-state, URLs parsed but never fetched,
fully human-observable in the simulator. Distinct from `claim_verdict`
(support/refute one claim), `source_compare` (pairwise prose), `evidence_matrix`
(claim↔source rows) and `source_diversity` (shape of the source set). No I/O, no
new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "metric_reconcile",
    "name": "Metric Reconcile",
    "description": (
        "Read-only numeric-evidence reconciler for the research loop: group "
        "numeric observations by normalized metric, pick the current value by "
        "date/confidence, separate agreeing from dissenting values within a "
        "tolerance, emit per-metric rows, conflicts and ready-to-paste "
        "claim_verdict params. Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔢",
    "parameters": [
        {"name": "op", "type": "string", "description": "reconcile|clear (default reconcile).", "required": False, "default": "reconcile", "enum": ["reconcile", "clear"]},
        {"name": "observations_json", "type": "string", "description": "JSON list of {metric, value, unit?, date?, source?, url?, method?, confidence?}. Primary input.", "required": False},
        {"name": "aliases_json", "type": "string", "description": "JSON object {alias: canonical_metric} for metric-name folding (optional).", "required": False, "default": "{}"},
        {"name": "tolerance", "type": "string", "description": "Relative agreement band vs current (0-1, default 0.02). String: validated in handler.", "required": False, "default": "0.02"},
        {"name": "max_observations", "type": "integer", "description": "Max observations consumed (1-200).", "required": False, "default": 80},
        {"name": "max_metrics", "type": "integer", "description": "Max metric groups emitted (1-50).", "required": False, "default": 24},
        {"name": "max_rows", "type": "integer", "description": "Max rows per list output (1-80).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per reason/params char cap (1-1000).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when observations were parsed and reconciled (conflicts are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "observation_count", "type": "integer", "description": "Observations consumed.", "required": False},
        {"name": "metric_count", "type": "integer", "description": "Distinct normalized metric groups.", "required": False},
        {"name": "resolved_count", "type": "integer", "description": "Metrics with no unresolved dissent.", "required": False},
        {"name": "conflict_count", "type": "integer", "description": "Metrics with current-vs-dissent disagreement.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no metric has a conflict.", "required": False},
        {"name": "metrics", "type": "list", "description": "Capped [{metric, current, unit, current_date, current_source, agree, dissent, spread, resolved}] rows.", "required": False},
        {"name": "conflicts", "type": "list", "description": "Capped [{metric, current, dissent, reason}] rows for unresolved groups.", "required": False},
        {"name": "verdict_params", "type": "dict", "description": "Ready-to-paste claim_verdict params for the top conflict (empty when clean).", "required": False},
        {"name": "compare_hint", "type": "string", "description": "Ready-to-paste source_compare focus hint for the top conflict.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when observations/metrics/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed observations, non-numeric value or bad tolerance.", "required": False},
    ],
    "config_schema": [
        {"name": "max_observations", "type": "integer", "label": "Max Observations", "description": "Maximum observations consumed (1-200).", "required": False, "default": 80},
        {"name": "max_metrics", "type": "integer", "label": "Max Metrics", "description": "Maximum metric groups emitted (1-50).", "required": False, "default": 24},
        {"name": "tolerance", "type": "string", "label": "Tolerance", "description": "Relative agreement band (0-1, default 0.02).", "required": False, "default": "0.02"},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/params char cap (1-1000).", "required": False, "default": 240},
    ],
}
```

## Handler plan (`handler.py`)
- Class `MetricReconcileHandler(AppHandler)`; imports only
   `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
   No cross-app imports, no core edits, no file/shell/network I/O, no writes.
- **State:** last reconciliation summary echoed into this app's own tab via
   `_update_tabs` (the `source_diversity`/`grounding_check` tab-authoritative
   pattern — no new #115 global). `op=clear` resets the tab. Harness keys
   trusted/injected (#107); caps via `ctx.get_app_config` with an in-action
   fallback.
- **Input:** `op=reconcile` requires a JSON list `observations_json`, capped at
   `max_observations`. A non-list, a non-dict entry, a missing/non-numeric
   `value`, a non-object `aliases_json`, or a non-numeric / out-of-range
   `tolerance` is a clean `success=False` error. Each `value` is parsed with
   `float()` (strip commas and a trailing `%`); `date` accepts ISO `YYYY-MM-DD`
   or a bare `YYYY` (year sorts as January 1). `url` is parsed with
   `urllib.parse` for display only — never fetched.
- **Normalize:** `metric` is case/whitespace/punctuation folded, then mapped
   through `aliases_json` (both alias and canonical folded) before grouping.
   Unit folding: `k`/`K` prefix multiplier ×1000 on the numeric value for
   display normalization; `%` kept as a unit suffix. Cap groups at
   `max_metrics` and set `truncated`.
- **Pick current:** within a group, sort by `date` descending (dated entries
   first), then `confidence` descending, then input order (later wins). The
   top entry is `current` with `current_date`/`current_source`.
- **Agree vs dissent:** for each other observation, `delta = abs(v - current) /
   max(abs(current), epsilon)`; `delta <= tolerance` → `agree`, else `dissent`.
   `spread = (max(values) - min(values)) / max(abs(current), epsilon)` capped
   and rounded. `resolved = (dissent == []) or (all dissent dates < current
   date)`; a dissent at least as recent as `current` is an unresolved conflict.
   `conflicts` rows carry the current/dissent values and a `reason`
   (`recent_dissent` / `method_mismatch` when `method` differs).
   `clean = (conflicts == [])`.
- **Hand-off:** for the top conflict, `verdict_params = {"op":"evaluate",
   "claim": "<metric> is <current> (<current_source>, <current_date>)",
   "sources_json": <capped rows of the conflicting observations>}` ready for
   `claim_verdict`; `compare_hint` points `source_compare` at the two disagreeing
   source ids. Both empty when `clean`.
- **generate_interface:** `interface.build_interface` — header
   `[metric_reconcile] (label)`, `Observations: <n>  Metrics: <m>  Resolved: <r>
   Conflicts: <c>  Clean: <yes/no>`, capped `metric: current (unit) agree=<a>
   dissent=<d> resolved=<y/n>` rows, capped `conflict: <metric> <current> vs
   <dissent>` rows and a `Verdict: <verdict_params>` hint via
   `output.truncate_lines` (~50 lines). Empty hint:
   `execute with {"observations_json":"[{\"metric\":\"throughput\",\"value\":1050,\"date\":\"2024-01-10\",\"source\":\"old-blog\"},{\"metric\":\"throughput\",\"value\":1210,\"date\":\"2025-05-02\",\"source\":\"vendor-bench\"}]"}`.
- **get_action_summary:** `metric_reconcile: conflicts=<c> clean=<yes/no> metrics=<m>`.
- **Safety:** deterministic, read-only, stdlib only (`json`/`re`/`datetime`/`math`/
   `urllib.parse`); no I/O, no writes, no execution, no network (URLs parsed,
   never fetched), no secrets; bounded observations/groups/rows/chars. Never
   mutates a tab other than its own. No new shared helper (reuses
   `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `metric_reconcile`.
2. `{"open_app": "metric_reconcile", "params": {}}` → READ header + "Not
   executed yet" hint.
3. Three observations for "throughput": 1050 @2024-01 (old blog), 1200 @2025-03
   (A), 1210 @2025-05 (B) → READ `current=1210`, `agree` contains 1200,
   `dissent` contains 1050 but `resolved=true` (older dissent), `clean=true`,
   no `verdict_params`.
4. Add a 1300 @2025-05 observation (equally recent, different method) → READ a
   `conflict` row, `clean=false`, `verdict_params` and `compare_hint` populated.
5. Paste `verdict_params` into `claim_verdict` → READ the claim evaluated
   (hand-off check); paste `compare_hint` into `source_compare` → READ the two
   disagreeing sources focused.
6. `aliases_json={"req/s":"requests per second"}` with observations under both
   names → READ them grouped into one metric; remove aliases → READ two groups.
7. Values `1.2k` and `1200` → READ agreement after unit folding; a `%` value →
   READ the unit suffix retained.
8. `{"tolerance":"0.2"}` → READ fewer conflicts; `"1.5"` → READ a clean
   `success=False` error.
9. `{"observations_json":"not json"}`, a JSON object instead of list, and a
   `value:"fast"` entry → READ clean `success=False` errors.
10. `{"max_observations":2}` / `{"max_metrics":1}` / `{"max_rows":1}` → READ
    `truncated=True` and capped rows; `{"op":"clear"}` → header reset.
11. `{"list_tabs":true}` → confirm `_update_tabs` kept a single reconcile tab;
    `{"close_tab":"<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the missing quantitative-reconciliation gate of the research
loop, beside `evidence_matrix` (claim↔source), `source_compare` (pairwise
prose), `claim_verdict` (boolean support/refute) and `source_diversity` (set
shape) — offline, stdlib, URL-parsing only, tab-state, no new shared helper.
Queue rank: **first in the net queue**. Net is fully built/idle (last build
`source_diversity`, 2026-11-18) and every existing gate treats evidence as
boolean, prose or a set; none resolves *conflicting numbers for one metric*,
so stale or disagreeing figures keep passing as consensus. Distinct from
`claim_verdict` (adjudicates a claim, not a numeric series) and
`source_compare` (compares two documents, not values grouped by metric).
