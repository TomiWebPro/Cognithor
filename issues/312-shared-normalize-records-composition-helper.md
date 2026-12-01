# [P1] 13+ apps reimplement the bounded "normalize JSON records" composition with divergent contracts

- Status: done
- Area: leverage
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/answer/handler.py:317-349` (`_normalize_claims` → `(rows, error, truncated)`)
  - `apps/claim_audit/handler.py:338-362` (`_decode_challenge_claims` → `(rows, truncated, error)`)
  - `apps/query_reformer/handler.py:125-152` (`_decode_deadends` → `(rows, truncated, error)`)
  - `apps/temporal_audit/handler.py:196-235`, `apps/generality_audit/handler.py:266-303`, `apps/provenance_check/handler.py:104-161`, `apps/source_diversity/handler.py:121-138`, `apps/field_extract/handler.py:127-163`, `apps/relevance_score/handler.py:119-147`, `apps/search_pool/handler.py:146-164`, `apps/flaky_detector/handler.py:124-144`, `apps/evidence_synth/handler.py:451-462`

## Problem

Every "structured input" app hand-rolls the same composition: decode a `*_json` param that may be a native list or a JSON string, reject non-lists, enforce a hard row cap **before** iterating, validate each item is a dict, cap fields with a truncation flag, dedupe by id/url, and return rows plus an error and a `truncated` indicator. The primitive pieces are already filed (#122 `_as_list`/`_as_dict`, #272 `as_list_result`, #121 `_norm_key`, #142 `_cap_ex`), but the composition layer itself is unowned and has drifted into five incompatible contracts:

- `(rows, error, truncated)` with char caps folded into `truncated`: `answer:317-349`, `temporal_audit:196-235`, `generality_audit:266-303`, `provenance_check:104-161`.
- `(rows, error, truncated)` but truncation counts **rows only**, not char caps: `field_extract:127-163`.
- `(rows, truncated, error)` — **different tuple order**: `claim_audit:338-362` (`return out, truncated, ""`), `query_reformer:125-152` (`return out, truncated, ""`).
- `(rows, error)` — no truncation flag at all: `relevance_score:119-147`, `search_pool:146-164` (bare `data[:max_sets]` at `:164`, no per-item dict guard).
- `(rows, truncated)` with failure via raised exception: `flaky_detector:124-144`.
- `(rows)` only — bad input silently falls back to state with no error or flag: `evidence_synth:451-462`.

Concrete divergence for identical bad input:

```python
# apps/answer/handler.py:321-323
if err:  return None, err, False
if len(data) > _INPUT_CAP:  return None, f"claims_json has {len(data)} rows (max {_INPUT_CAP})", False
# apps/claim_audit/handler.py:342-344
if err:  return [], False, err
truncated = len(data) > max_claims
```

The empty result differs (`None` vs `[]`), the tuple order differs, and the error text is app-specific. For the same malformed or over-cap input, some apps tell the agent the input was truncated and some do not — so a truncation that silently drops claims/source rows is invisible in the rebuilt context and in the app's past action. Every new app copies one of these shapes, multiplying the drift.

This is not a duplicate of the primitive-helper issues: #122/#272 cover list coercion and its error tuple, #121 covers dedupe-key normalization, #142 covers `_cap_ex` field capping. None owns the decode → cap → validate → dedupe → truncate-flag **composition** or its return contract, which is the part that actually reaches the agent.

## Why it matters (vision link)

VISION.md:34 — leverage lens: "missing shared helpers in `apps/_lib/` that N apps reimplement." VISION.md:25 — context is rebuilt every turn, so a misleading or missing truncation indicator is paid on EVERY turn. `COORDINATION.md:5,24` — apps may not import each other, and `apps/_lib/` is gate-owned, so the fix must be routed through `proposals/_lib-requests.md`.

## Suggested fix

Record a request in `proposals/_lib-requests.md` for a new `apps/_lib/records.py::normalize_records(raw, label, *, max_rows, field_caps, id_field=None, dedupe=True) -> (rows|None, error, truncated)` that performs decode → list check → row cap → per-item dict guard → field capping → dedupe exactly once. After the gate lands the helper, migrate the apps above at their call sites, **parameterizing each app's current tuple order and truncation semantics so its output is byte-identical afterward** — this fix is about removing duplication, not changing what the agent sees. Verify by observation (`python -m cli_service.server -s`, open → execute → READ context) that each app's existing cap/error smoke still produces its prior result and truncation line. No core edit needed.

## Builder notes
Batch-E2 (2adbdea/762d60a, merged 01a91b5): shared helper landed in apps/_lib + adopted; flipped baseline or new tests/test_batch_e2_regressions.py green; 150 app tests + sim_observe green.
