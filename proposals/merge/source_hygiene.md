# MERGE SPEC — `source_hygiene` cluster, SPLIT A (`source_hygiene` survivor)

Status: proposed (merge plan only — NO code edits, NO new apps built).
SPLIT A of the original 11-mode `source_hygiene` cluster SPEC (split 2026-11-21:
the original sketch exceeded bloat budgets — **11 modes > 8**; params 9 ≤ 14,
handler < 900 LOC only if one walker serves all 11 modes, so the mode count is
the binding violation). This slice owns the **canonical-source registry**:
pool → dedupe → rank → diversity, the single authority that assigns
dedup-corrected canonical ids. The source-judgment half (appraise/provenance/
compare + the 4 queued analytical modes contradictions/loadmap/matrix/strategy)
is SPLIT B: `proposals/merge/source_judgment.md` (survivor
`apps/source_judgment/`, 7 modes). Do NOT implement this file together with
SPLIT B — each split is an independent SPEC with its own survivor, deletion
list and commit.
Scope: 4 live apps folded as modes of ONE survivor `apps/source_hygiene/`.

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (rows from the
superseded 11-mode SPEC that belong to this half).

| # | Overlap | Apps involved | File refs |
|---|---------|---------------|-----------|
| 1 | **URL-dedupe triplication (registry side).** Identical canonicalizer: lowercase scheme/host, drop fragment + `utm_*`/tracking params + trailing slash, same tracking-param block. | `search_pool`, `source_rank` (+ `source_notebook`/`citation_builder`/`fetch_queue`, already folded in other survivors — the helper is shared, not reimplemented) | `apps/search_pool/handler.py:39` (`_TRACKING_PARAMS`), `:86` (`def _canonical_url`) · `apps/source_rank/handler.py:25` (`_TRACKING_PARAMS`), `:69` (`def _normalize_url`) |
| 2 | **Content-similarity clustering.** Shingle/token-overlap + threshold + canonical representative. `source_dedup` collapses mirror sources; one core serves `dedupe` here (`compare`/`contradictions` reuse the same helper in SPLIT B, not a second copy). | `source_dedup` | `apps/source_dedup/handler.py:160` (`def _tokens`), `:170` (`def _shingles`), `:179` (`def _dice`) |
| 3 | **Novelty counting assumes deduped input.** `search_pool` dedupes URLs, `source_dedup` collapses mirrors, but `source_rank` / `source_diversity` score whatever they are handed — a syndicated copy counted N times. This survivor is the one gate that owns "distinct" before those scores are emitted. | `search_pool`, `source_dedup`, `source_rank`, `source_diversity` | `apps/source_dedup/handler.py:336-338` (canonical reps), `:348-361` (saturation/diversity/rank handoffs) · `apps/search_pool/handler.py:154` (collapse rows) |

## 2. Survivor design — one app: `source_hygiene` (SPLIT A)

One tab-state, offline, read-only app. The `mode` param selects the registry
pass; every mode keeps its current input/output contract (params/outputs below
are the union of the existing manifests, namespaced per mode where they clash,
consolidated to ≤14 params). Extension-only: imports
`core.app.app_manager.AppHandler` + `apps/_lib.*` only; stdlib `json/re`;
no execution, no writes, no network. One bounded canonical-source registry
persists in this app's own tab (`op=list|clear`) so every downstream app
consumes dedup-corrected ids from the same authority.

### 2.1 Enriched manifest sketch

```python
MANIFEST = {
    "app_id": "source_hygiene",
    "name": "Source Hygiene",
    "description": (
        "Single canonical-source registry for the research loop: pool, dedupe, "
        "rank and diversity passes over result sets and source rows, emitting "
        "dedup-corrected canonical ids and a distinct_count clean gate that "
        "every downstream judgment app consumes. One canonicalizer and one "
        "shingle-overlap core. Stdlib, tab-state, no I/O."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True,
         "enum": ["pool", "dedupe", "rank", "diversity"],
         "description": "Which registry pass to run (one per call)."},
        {"name": "op", "type": "string", "default": "run",
         "enum": ["run", "list", "clear"]},
        {"name": "max_sources", "type": "integer", "default": 40},
        {"name": "max_chars", "type": "integer", "default": 240},
        {"name": "sets_json", ...},       # pool: N result sets
        {"name": "sources_json", ...},    # dedupe | rank | diversity
        {"name": "opts_json", ...},       # tracking-param set, shingle threshold,
                                          # rank weights, diversity dimension keys
    ],
    "outputs": [
        {"name": "success", ...}, {"name": "mode", ...},
        {"name": "canonical_ids", ...},   # THE control output: dedup-corrected ids
        {"name": "distinct_count", ...}, {"name": "clean", ...},
        {"name": "rows", ...},            # mode-specific capped rows
        {"name": "handoff", ...},         # ready-to-paste next-app params
        {"name": "state", ...},           # own-tab registry echo
        {"name": "truncated", ...}, {"name": "error", ...},
    ],
}
```

Budget accounting (binding, mirrors `scripts/bloat_check.py`):
modes = `len(mode.enum)` = **4 ≤ 8** (largest enum anywhere is `op` = 3);
params = **7 ≤ 14**; handler target **< 900 LOC** (one canonicalizer + one
shingle-overlap/rank/diversity core, no per-mode re-implemented walkers);
interface ≤ **50 lines per mode** via `apps/_lib/interface`
(`_INTERFACE_MAX_LINES=50`, one compact line per output); no third-party
imports (stdlib + `requirements.txt` only); deletions **4 ≥ 2**, catalog net
**4 deleted − 1 created = 3 ≥ 1**.

`opts_json` consolidates the original per-mode knobs unchanged: tracking-param
set, shingle threshold, rank weights and diversity dimension keys. No
classifier is reimplemented per mode.

### 2.2 Shared internals (one copy each)

- **Canonicalizer** (`pool` + `dedupe` + `rank` + `diversity`): one
  lowercase-scheme/host + tracking-param-strip + fragment/trailing-slash
  helper replaces the ×5 copies; the registry assigns the one canonical id.
- **Shingle-overlap core** (`dedupe`): one `_tokens`/`_shingles`/`_dice`
  mirror-collapse implementation with a canonical representative; the same
  helper is exposed to SPLIT B's `compare`/`contradictions` modes rather than
  copied.
- **One registry, four views**: `distinct_count` is computed once from the
  canonical ids; `rank`/`diversity` score the deduped set, never the raw one.

### 2.3 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `pool` (search_pool) | Get one deduped source list from N result sets with per-query yield instead of eyeballing overlapping tabs |
| `dedupe` (source_dedup) | Get mirror-collapse with a dropped `distinct_count` and corrected downstream ids — a syndicated copy is no longer counted N times |
| `rank` (source_rank) | Get authority/freshness ranking over the deduped set with a best-source fetch hint — no mirror inflation of rank |
| `diversity` (source_diversity) | Get a balance verdict and gap-filling queries over distinct sources only — a skewed dimension is named |

## 3. Deletion list

Delete these 4 app dirs on implementation (handler + manifest each):
`apps/search_pool/`, `apps/source_dedup/`, `apps/source_rank/`,
`apps/source_diversity/`.
Single survivor: `apps/source_hygiene/` (`manifest.py` + `handler.py` per §2).

## 4. Migration notes

- SPLIT of the superseded 11-mode `proposals/merge/source_hygiene.md`
  (original sketch exceeded the modes budget). The judgment/analytical half
  folds under SPLIT B `proposals/merge/source_judgment.md` —
  `appraise|provenance|compare|contradictions|loadmap|matrix|strategy`;
  do not re-add those as modes here.
- Cross-survivor handoff (fixed at implementation time): this survivor's
  `canonical_ids` + `distinct_count` are the inputs to SPLIT B's
  `appraise`/`provenance`/`compare`/`matrix` modes. SPLIT B never mints source
  ids; the registry authority stays here.
- The queued `contradiction_map` / `source_load_map` / `comparison_matrix` /
  `research_strategy` proposals belong to SPLIT B, NOT here; `research_strategy`
  may recommend this survivor's modes by name but is not built here.
- No `_lib` changes in this SPEC; if the implementer finds the canonicalizer
  worth lifting for other survivors, file `proposals/_lib-requests.md`
  (gate owns `_lib`).

## 5. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines;
   `AppRegistry.scan_apps_directory` picks up `source_hygiene`, no core edits.
2. One smoke per mode (4): `pool` on two overlapping result sets (deduped list
   + per-query yield); `dedupe` on sources with a syndicated mirror
   (`distinct_count` drops, canonical rep named); `rank` on deduped sources
   (ranked list + fetch hint); `diversity` on skewed dimensions (balance verdict
   + gap queries).
3. Registry-authority proof: `pool → dedupe → rank → diversity` on the same
   `sources_json` yields byte-stable `canonical_ids`; no re-mint of ids.
4. Caps proof: `max_sources=1`, tiny `max_chars` → `truncated=True`, no
   exception; malformed JSON → clean `success=False`, registry unchanged.
5. Sim/runner parity: same action dict through simulator `_dispatch` and
   production `AgentRunner` funnels through `AppTabManager.process_tab_operations`;
   own-tab `state` echo readable in `generate_interface` (≤50 lines).
