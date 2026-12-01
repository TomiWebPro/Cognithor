# [P2] search_pool `Rank:` sketch is truncated into invalid JSON and replayed every turn

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/search_pool/handler.py:438-443` — `success_lines` renders
    `truncate_text(json.dumps(source_rank_params), max_chars=_RANK_PREVIEW_CHARS)`
    as the tab's `Rank:` line
  - `apps/search_pool/handler.py:36` — `_RANK_PREVIEW_CHARS = 700`
  - `apps/_lib/output.py:7-16` — `truncate_text` appends ` (N more chars)` even
    when `marker=""` is passed, landing inside the unterminated JSON string
  - `apps/search_pool/handler.py:209-220`, `:391` — the full, valid
    `source_rank_params` object already exists in the execute result
  - `apps/search_pool/handler.py:527-543` — the same object is stored as a JSON
    object in tab params, so the truncated tab copy is the only broken one
  - `VISION.md:24-25`: every tab line is paid on every turn
  - Contrast: `issues/382` (source_dedup `Next:`), `issues/377`
    (relevance_score ranking replay), `issues/404` (generality_audit handoff) are
    the same class on other apps; `issues/240` (done) covers tab-authoritative
    *state* JSON and cites `search_pool:540` as the correct object-storage
    pattern. None names this app's `Rank:` line.

## Problem

After a successful pool/add, the tab renders the ready-to-paste `source_rank`
handoff as one `Rank:` line, hard-capped at 700 chars:

```python
# apps/search_pool/handler.py:438-443
params_sketch = res.get("source_rank_params") or {}
sketch, _t, _c = truncate_text(
    json.dumps(params_sketch, ensure_ascii=False),
    max_chars=_RANK_PREVIEW_CHARS,
)
lines.append(f"  Rank: {sketch}")
```

At ≥12 sources the cap lands mid-string. Measured on this checkout with the
real handler and `cl100k_base`:

| Scenario | Post-execute tab | `Rank:` line | Compact pointer | Delta/turn |
|---|---:|---:|---:|---:|
| 2 sources (test fixture) | 98 tok | 39 tok (valid JSON) | 23 tok | -16 |
| 12 mixed sources | 414 tok | 187 tok | 23 tok | **-165** |
| 60 inputs / 30 emitted (cap) | 607 tok | 194 tok | 23 tok | **-172** |

At 12 sources `json.loads()` on the payload raises
`JSONDecodeError: Unterminated string` (char 655); at 30 sources the same at
char 643. Twelve results across four queries is the ordinary research-loop
case (defaults: `max_sources=30`, `max_sets=12`), not an edge case. The agent
cannot copy the tab's `Rank:` line into a `source_rank` call, and the broken,
expensive line is re-sent on every turn even though the full valid handoff is
already available once in `execute_result.source_rank_params` and in tab
params.

## Why it matters (vision link)

`VISION.md:24-25`: every wasted token in `generate_interface()` is paid on
EVERY turn; -165 tok/turn is large relative to a 98–607 tok tab.
`VISION.md:22-23`: a human stepping into the agent's shoes cannot replay an
unparseable handoff in the simulator. This is an app-local rendering defect;
no core or `apps/_lib/` change is required.

## Suggested fix

One session, app-shaped:

1. In `apps/search_pool/handler.py:438-443`, stop emitting
   `_cap`/`truncate_text` JSON into the tab. Render a short, valid pointer from
   the already-structured result, e.g.
   `  Rank: source_rank — full ready-to-paste params (N sources) in execute result.source_rank_params.`
   (23 tok), or if a pastable preview is required, serialize whole source rows
   only while they fit, reserving the closing `]}` so `json.loads` always
   succeeds. Keep the `Sources/Raw/Duplicates/Sets` status line unchanged.
2. Do **not** change `execute()`, `source_rank_params`, `_update_tabs`, caps,
   `config_schema`, error strings or the empty-state hint; the full handoff
   stays exactly where it is already correct and one-shot. Do not add any tab
   line.
3. Verify by observation in `python -m cli_service.server -s`: open the app,
   pool 12 results, confirm the rebuilt context tab is ~249 tok and the `Rank:`
   line is either valid JSON (`json.loads` succeeds) or plain prose, while
   `execute_result.source_rank_params` still pastes into a live `source_rank`
   tab. Run `python3 -m pytest tests/test_apps_search_pool.py -q`.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
