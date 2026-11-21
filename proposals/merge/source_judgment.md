# MERGE SPEC — `source_hygiene` cluster, SPLIT B (`source_judgment` survivor)

Status: proposed (merge plan only — NO code edits, NO new apps built).
SPLIT B of the original 11-mode `source_hygiene` cluster SPEC (split 2026-11-21:
the original sketch exceeded bloat budgets — **11 modes > 8**). This slice owns
the **source-judgment** half: appraise/provenance/compare (3 built apps) plus
the 4 queued analytical proposals contradictions/loadmap/matrix/strategy,
folded as modes of ONE survivor. The canonical-source registry half
(pool/dedupe/rank/diversity) is SPLIT A:
`proposals/merge/source_hygiene.md` (survivor `apps/source_hygiene/`, 4 modes).
Do NOT implement this file together with SPLIT A — each split is an
independent SPEC with its own survivor, deletion list and commit.
Scope: 3 live apps + 4 queued proposals folded as modes of ONE survivor
`apps/source_judgment/`.

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (built apps) and
`proposals/<id>/SPEC.md` (queued); rows from the superseded 11-mode SPEC that
belong to this half.

| # | Overlap | Apps involved | File refs |
|---|---------|---------------|-----------|
| 1 | **Single-vendor / echo detection ×3.** `provenance_check` resolves origin/cites links to roots per claim; `source_appraisal` flags single-vendor corroboration within one doc set; queued `source_load_map` inverts the index (source→claims). Three views of one question: "is this source independent?". | `provenance_check`, `source_appraisal`, queued `source_load_map` | `apps/provenance_check/handler.py` (root resolution, `echo_factor`) · `apps/source_appraisal/handler.py` (`single_vendor_corroboration`) · `proposals/source_load_map/SPEC.md` (load-bearing sources, fragile claims, concentration) |
| 2 | **Pairwise-comparison machinery ×2.** `source_compare` aligns two sources into agree/contradict/unique rows; queued `contradiction_map` parses claims into subject/attribute/polarity and flags exclusive pairs. Same pairwise-compare core, different granularity (source prose vs claim shape). | `source_compare`, queued `contradiction_map` | `apps/source_compare/manifest.py` (op `compare`, `agree/contradict/unique_a/unique_b` outputs) · `proposals/contradiction_map/SPEC.md` (subject/attribute/polarity/quantity shape, three flag rules) |
| 3 | **Queued `comparison_matrix` is an options×dimensions grid over the same evidence rows** (`claim_extract`/`claim_verdict`/`metric_reconcile` shapes). It needs canonical, dedup-corrected ids from SPLIT A or its cells inherit mirror-inflation — belongs as a mode here, not a standalone app. | queued `comparison_matrix` | `proposals/comparison_matrix/SPEC.md` (ops `set`/`add`/`matrix`, cell states supported\|contested\|unsupported\|empty) |
| 4 | **Queued `research_strategy` picks the recipe before the run** (question-type → app sequence). As a standalone app it is an offline template emitter; as a `strategy` mode of this gate it becomes the entry point that selects modes from BOTH survivors. | queued `research_strategy` | `proposals/research_strategy/SPEC.md` (8-type taxonomy, evidence-shape checklist, recommended app sequence, stop criteria) |
| 5 | **All 7 modes emit incomparable verdicts** (`credible`, `trustworthy`, `has_conflict`, `clean`, `balanced`, `concentration`, `recipe`). No single "are these sources sound / what do I run" answer exists, so the agent re-combines by eye. | all 3 apps + 4 queued | all `apps/<id>/manifest.py` outputs + 4 queued SPECs |

## 2. Survivor design — one app: `source_judgment` (SPLIT B)

One tab-state, offline, read-only app. The `mode` param selects the judgment;
every mode keeps its current input/output contract (params/outputs below are
the union of the existing manifests and queued sketches, namespaced per mode
where they clash, consolidated to ≤14 params). Extension-only: imports
`core.app.app_manager.AppHandler` + `apps/_lib.*` only; stdlib `json/re`;
no execution, no writes, no network. All modes are read-only lenses over
explicit JSON seeded with the canonical ids from SPLIT A.

### 2.1 Enriched manifest sketch

```python
MANIFEST = {
    "app_id": "source_judgment",
    "name": "Source Judgment",
    "description": (
        "Read-only source-judgment gate for the research loop: appraise, "
        "provenance, compare, contradictions, loadmap, matrix and strategy "
        "modes judge credibility, echo, agreement, mutual-exclusivity, "
        "load-bearing concentration, option coverage and question→mode recipe "
        "over canonical (dedup-corrected) sources. Stdlib, tab-state, no I/O."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True,
         "enum": ["appraise", "provenance", "compare", "contradictions",
                  "loadmap", "matrix", "strategy"],
         "description": "Which judgment pass to run (one per call)."},
        {"name": "op", "type": "string", "default": "run",
         "enum": ["run", "list", "clear"]},
        {"name": "max_sources", "type": "integer", "default": 40},
        {"name": "max_chars", "type": "integer", "default": 240},
        {"name": "sources_json", ...},    # appraise | provenance
        {"name": "docs_json", ...},       # compare | contradictions
        {"name": "edges_json", ...},      # provenance | loadmap
        {"name": "claims_json", ...},     # contradictions | loadmap
        {"name": "options_json", ...},    # matrix (options×dimensions grid)
        {"name": "question", ...},        # strategy (classify + recipe)
        {"name": "opts_json", ...},       # consolidated per-mode knobs
    ],
    "outputs": [
        {"name": "success", ...}, {"name": "mode", ...},
        {"name": "rows", ...},            # mode-specific capped rows
        {"name": "flags", ...},           # echo/single-vendor/conflict/fragile findings
        {"name": "clean", ...},           # one comparable gate verdict
        {"name": "score", ...},           # concentration / coverage / tier score
        {"name": "report", ...},          # human-readable retrospective / recipe
        {"name": "handoff", ...},         # ready-to-paste next-app params
        {"name": "state", ...},           # own-tab snapshot echo
        {"name": "truncated", ...}, {"name": "error", ...},
    ],
}
```

Budget accounting (binding, mirrors `scripts/bloat_check.py`):
modes = `len(mode.enum)` = **7 ≤ 8** (largest enum anywhere is `op` = 3);
params = **11 ≤ 14**; handler target **< 900 LOC** (one echo/root resolver +
one pairwise comparator + one grid scorer, no per-mode re-implemented walkers;
the shingle-overlap core is consumed from SPLIT A, not copied); interface
≤ **50 lines per mode** via `apps/_lib/interface` (`_INTERFACE_MAX_LINES=50`,
one compact line per output); no third-party imports (stdlib +
`requirements.txt` only); deletions **3 ≥ 2**, catalog net
**3 deleted − 1 created = 2 ≥ 1**.

`opts_json` consolidates the four queued SPEC knob sets unchanged: polarity/
exclusivity rules (`contradiction_map`), concentration threshold
(`source_load_map`), cell-state vocabulary (`comparison_matrix`) and the
8-type question taxonomy + app sequence (`research_strategy`). `edges_json`
and `claims_json` carry canonical ids minted by SPLIT A.

### 2.2 Shared internals (one copy each)

- **Echo/root resolver** (`appraise` + `provenance` + `loadmap`): one
  origin→root fold with `echo_factor`, single-vendor corroboration flag and
  load-bearing/concentration score; three report shapes, one classifier.
- **Pairwise comparator** (`compare` + `contradictions`): one align/polarity
  core emitting agree/contradict/unique rows for prose and mutual-exclusivity
  pairs for claim shapes; the shingle-overlap primitive is shared with SPLIT A's
  `dedupe` rather than reimplemented.
- **One `clean` gate**: every mode folds its verdict family to the same
  boolean, so the agent never re-prioritizes 7 incomparable flags by eye.

### 2.3 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `appraise` (source_appraisal) | Get a credibility tier + COI caveat per source — weak/single-vendor sources stop counting as corroboration |
| `provenance` (provenance_check) | Get an echo flag with independent-roots count per claim — syndicated agreement is no longer mistaken for independent support |
| `compare` (source_compare) | Get a two-source agree/contradict alignment with a conflict flag — source disagreement is surfaced mechanically |
| `contradictions` (queued contradiction_map) | Get cross-claim mutual-exclusivity pairs + `clean` flag — two claims that cannot both be true are caught |
| `loadmap` (queued source_load_map) | Get load-bearing sources + fragile single-source claims + concentration score — a conclusion resting on one publisher is named |
| `matrix` (queued comparison_matrix) | Get an options×dimensions coverage grid with balanced flag and empty/contested cells named — an unsupported cell is visible |
| `strategy` (queued research_strategy) | Get question-type → recommended mode sequence over BOTH survivors + stop criteria — the run starts from a chosen recipe instead of an ad-hoc app list |

## 3. Deletion list

Delete these 3 app dirs on implementation (handler + manifest each):
`apps/source_appraisal/`, `apps/provenance_check/`, `apps/source_compare/`.
Single survivor: `apps/source_judgment/` (`manifest.py` + `handler.py` per §2).

## 4. Queued proposals to mark SUPERSEDED (implementation-time, gate/ideate-owned)

- `proposals/contradiction_map/SPEC.md` → superseded by
  `source_judgment(mode=contradictions)`; remove `queues/net.md:14` line.
- `proposals/source_load_map/SPEC.md` → superseded by
  `source_judgment(mode=loadmap)`; remove `queues/net.md:15` line.
- `proposals/comparison_matrix/SPEC.md` → superseded by
  `source_judgment(mode=matrix)`; remove `queues/net.md:16` line.
- `proposals/research_strategy/SPEC.md` → superseded by
  `source_judgment(mode=strategy)`; remove `queues/net.md:4` line.

(SPEC status flips + queue-line removal are gate/ideate-owned; this SPEC only
records the mapping.)

## 5. Migration notes

- SPLIT of the superseded 11-mode `proposals/merge/source_hygiene.md`
  (original sketch exceeded the modes budget). The canonical-registry half
  folds under SPLIT A `proposals/merge/source_hygiene.md` —
  `pool|dedupe|rank|diversity`; do not re-add those as modes here.
- Cross-survivor handoff (fixed at implementation time): this survivor consumes
  `canonical_ids` + `distinct_count` from SPLIT A `source_hygiene`. It never
  mints source ids and never reimplements the canonicalizer/shingle core.
- All 4 queued proposals above fold here as modes, NOT as standalone apps.
- Existing handoffs that name deleted app_ids (`source_appraisal`
  `single_vendor_corroboration`, `provenance_check` `echo_factor`,
  `source_compare` agree/contradict rows) must be re-pointed at
  `source_judgment` mode params at implementation time.
- No `_lib` changes in this SPEC; if the implementer finds the echo/root
  resolver worth lifting, file `proposals/_lib-requests.md` (gate owns `_lib`).

## 6. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines;
   `AppRegistry.scan_apps_directory` picks up `source_judgment`, no core edits.
2. One smoke per mode (7), batched ≤2 modes per run per COORDINATION.md rule 1:
   `appraise` on a single-vendor source; `provenance` on syndicated copies
   (`echo_factor`, low independent-roots); `compare` on two disagreeing sources
   (`has_conflict`); `contradictions` on an exclusive claim pair;
   `loadmap` on one-publisher claims (fragile + concentration); `matrix` on a
   gappy grid (empty/contested cells named); `strategy` on a causal question
   (mode sequence + stop criteria). Observe `success`, capped rows, `clean`.
3. Handoff proof: feed SPLIT A `canonical_ids` into `appraise`/`matrix` — ids
   pass through unchanged (no re-mint), and every mode's `clean` flag is
   computed from the same canonical set.
4. Separation proof: `compare` contradiction and `contradictions` exclusive
   pair share one comparator core; a syndicated echo is flagged by
   `provenance`, not counted as corroboration by `appraise`.
5. Caps proof: `max_sources=1`, tiny `max_chars` → `truncated=True`, no
   exception; malformed JSON → clean `success=False`, state unchanged.
6. Sim/runner parity: same action dict through simulator `_dispatch` and
   production `AgentRunner` funnels through `AppTabManager.process_tab_operations`;
   own-tab `state` echo readable in `generate_interface` (≤50 lines).
