# Proposal: `provenance_check` (net)

Status: accepted by gate (2026-11-18) — built by dept/net (commit 8bbaa65) and merged to main by gate (2026-11-18); live in `apps/provenance_check/`, queued in `queues/net.md` and `BATCH-QUEUE.md`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop can gather, verify and reconcile evidence, but it cannot tell
**how many independent sources actually support a claim**:

1. **Echo chambers pass as consensus.** Five outlets republishing one wire
   report look like five agreeing sources. `source_diversity` checks *surface*
   attributes (domain/outlet/year/type/country) and would call those five
   "diverse" if they are different domains; `grounding_check` verifies a quote
   exists in a cached doc; `claim_verdict` adjudicates one claim as
   support/refute; `metric_reconcile` resolves disagreeing numbers. None asks
   "do these sources trace back to a single primary?" So agents over-report
   confidence: "multiple independent sources agree" when in fact one source was
   copied five times.
2. **Citation lineage is never followed.** `source_notebook` stores each source
   with one claim/quote and `evidence_matrix` attaches stances, but neither
   records `origin`/`cites` links between sources, so a derivative story and its
   primary are treated as equals.
3. **No hand-off from lineage to a verdict.** Even when an agent notices the
   echo, it hand-writes the "we have N independent sources" statement every turn
   (VISION.md lens #3), and a human in the simulator cannot inspect the
   lineage logic at all.

`provenance_check` is a read-only, deterministic **echo-chamber / provenance
detector** for the research loop: given a capped `sources_json` list of
`{id, url?, origin?, cites?, claim?}` (plus optional explicit `edges_json`
`{from, to}` citation edges), build a bounded lineage graph, resolve each
node's root primary, compute per-claim `independent_roots` and `echo_factor`,
flag groups whose support collapses to one origin, and emit ready-to-paste
`claim_verdict`/`source_diversity` hints. Stdlib only, URLs parsed but never
fetched, tab-state, fully human-observable in the simulator. Distinct from
`source_diversity` (surface set shape, not lineage), `grounding_check` (quote
existence), `claim_verdict` (boolean support/refute) and `metric_reconcile`
(numeric agreement). No I/O, no new shared helper.

## Manifest sketch (`manifest.py`)
```python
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
```

## Handler plan (`handler.py`)
- Class `ProvenanceCheckHandler(AppHandler)`; imports only
   `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
   No cross-app imports, no core edits, no file/shell/network I/O, no writes to
   other tabs.
- **State:** last source graph echoed into this app's own tab via `_update_tabs`
   (the `source_diversity`/`grounding_check` tab-authoritative pattern — no new
   #115 global). An explicit `sources_state` param wins for seed/transplant;
   `op=clear` resets. Harness keys trusted/injected (#107); caps via
   `ctx.get_app_config` with an in-action fallback.
- **Input:** `op=analyze` requires a JSON list `sources_json` capped at
   `max_sources`, each entry a dict with a non-empty `id`. A non-list, a
   non-dict entry, a non-object `edges_json`, or a non-numeric / out-of-range
   `echo_threshold` is a clean `success=False` error. `url` is canonicalized with
   `urllib.parse` for display only — never fetched. `cites` accepts a string id
   or a short list of ids; `origin` names a declared primary.
- **Graph:** parent map = inline `cites`/`origin` plus explicit `edges_json`
   (`{from, to}` = `from` cites `to`), capped at `max_edges`. Resolve each
   source's root by walking parent links to a node with no parent (the primary),
   with a `visited` set and a depth cap: a repeated node → `unresolved`
   `cycle`, a parent id not in the source set → `dangling`, exceeding the depth
   cap → `depth_cap`. A source with no `cites`/`origin` is its own root.
- **Group:** by the `claim_key` value (folded case/whitespace), cap at
   `max_claims`. For each group, `roots` = distinct resolved roots,
   `independent_roots = len(roots)`, `echo_factor =
   max(root_multiplicity)/len(sources)` (rounded). `flag = echo` when
   `len(sources) >= 2` and `echo_factor >= echo_threshold`. `echoes` rows carry
   the dominant origin and the `reason` (`single_origin` /
   `dominant_origin`). `clean = (echoes == [])`; `independent_count` counts
   groups with `>= 2` roots.
- **Hand-off:** for the top echo, `verdict_params = {"op":"evaluate",
   "claim": "<claim>", "sources_json": <one representative source per distinct
   root, capped>}` ready for `claim_verdict` (so the verdict is over *independent*
   sources, not copies); `diversity_hint` points `source_diversity` at the
   over-represented origin for a deeper surface-shape audit. Both empty when
   `clean`.
- **generate_interface:** `interface.build_interface` — header
   `[provenance_check] (label)`, `Sources: <n>  Claims: <c>  Independent: <i>
   Echoes: <e>  Clean: <yes/no>`, capped `claim: <n> sources / <r> roots
   echo_factor=<f> flag=<echo/ok>` rows, capped `echo: <claim> <- <origin>`
   rows and a `Verdict: <verdict_params>` hint via `output.truncate_lines`
   (~50 lines). Empty hint: `execute with {"sources_json":"[{\"id\":\"wire1\",\"claim\":\"X failed\"},{\"id\":\"blog2\",\"cites\":\"wire1\",\"claim\":\"X failed\"},{\"id\":\"report3\",\"origin\":\"agency\",\"claim\":\"X failed\"}]"}`.
- **get_action_summary:** `provenance_check: echoes=<e> clean=<yes/no> claims=<c>`.
- **Safety:** deterministic, read-only, stdlib only (`json`/`re`/
   `urllib.parse`); no I/O, no writes, no execution, no network (URLs parsed,
   never fetched), no secrets; bounded sources/edges/claims/rows/chars, cycle
   and depth caps. Never mutates a tab other than its own. No new shared helper
   (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `provenance_check`.
2. `{"open_app": "provenance_check", "params": {}}` → READ header + "Not
   executed yet" hint.
3. Three sources for one claim: `wire1` (no cites), `blog2` cites `wire1`,
   `news3` cites `wire1` → READ `independent_roots=1`, `echo_factor=1.0`,
   one `echoes` row (`single_origin`), `clean=false`, `verdict_params` populated.
4. Add `report4` with `origin=agency` and no link to wire1 → READ
   `independent_roots=2`, `echo_factor=0.75`; at default threshold 0.6 the group
   is still flagged, set `{"echo_threshold":"0.9"}` → READ it become `ok`
   (`clean=true`, empty `verdict_params`).
5. Paste `verdict_params` into `claim_verdict` → READ one representative per
   root evaluated (hand-off check); paste `diversity_hint` into `source_diversity`
   → READ the origin-focused audit (hand-off check).
6. Two claims, one echoed and one with two independent origins → READ two
   `groups` rows, `echo_count=1`, `independent_count=1`.
7. A `cites` cycle (`a` cites `b`, `b` cites `a`) → READ an `unresolved` row with
   reason `cycle` and no infinite loop; a `cites` id not present → READ a
   `dangling` row.
8. `edges_json=[{"from":"blog2","to":"wire1"}]` with no inline cites → READ the
   same echo (explicit edges honored).
9. `{"echo_threshold":"1.5"}`, `{"sources_json":"not json"}`, an object instead
   of a list, and an entry with no `id` → READ clean `success=False` errors.
10. `{"max_sources":2}` / `{"max_claims":1}` / `{"max_rows":1}` → READ
   `truncated=True` and capped rows; `{"op":"clear"}` → header reset.
11. `{"list_tabs":true}` → confirm `_update_tabs` kept a single provenance tab;
   `{"close_tab":"<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the missing independence/lineage gate of the research loop,
beside `source_diversity` (surface set shape), `grounding_check` (quote
existence), `claim_verdict` (support/refute) and `metric_reconcile` (numeric
agreement) — offline stdlib, URLs parsed but never fetched, tab-state, no new
shared helper. Queue rank: **first in the net queue**. Net is fully built/idle
(last build `metric_reconcile`, 2026-11-18); every existing research gate assumes
distinct sources are independent, so an echo chamber of republished copies still
passes as consensus. Distinct from `source_diversity` (attributes, not citation
lineage) and `claim_verdict` (one claim's truth, not how many primary origins
support it).
