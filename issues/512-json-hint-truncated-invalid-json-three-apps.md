# [P2] Three apps hard-slice JSON handoffs into invalid JSON (`flaky_detector`, `repo_map`, `regression_proof`); no shared capped-JSON helper

- Status: done
- Area: leverage
- Found: 2026-11-28 by cognithor-audit (run #issue-finder-2026-11-28)
- App/core paths:
  - `apps/flaky_detector/handler.py:276-277` — local `_json_hint(obj, max_chars)` = `_cap(json.dumps(...), max_chars)[0]`; `_cap` at `:65-69` is a hard slice with **no marker**
  - `apps/flaky_detector/handler.py:343,359` — budgets `max_chars*2` / `max_chars*3` (up to 1,000 / 1,500 chars); `:437` renders only `hint[:200]` in the `Next:` line
  - `apps/regression_proof/handler.py:110-111` — byte-identical `_json_hint` / `_cap` (`:70-74`); call sites at `:433,435,452,454` use `max_chars*3`
  - `apps/repo_map/handler.py:496-499` — same transform but **drifted**: fixed `_HINT_CHARS = 600` (`:52`) and `truncate_text(..., marker="...")`, which appends `" (N more chars)"` after the JSON
  - `apps/repo_map/handler.py:508,519,528` → `:738-743` — three hints (`Next:`, `Focus:`, `Impact:`) rendered in full in the tab
  - `apps/_lib/output.py:7-16` — has `truncate_text` but no capped-JSON-dump helper; `proposals/_lib-requests.md` has no request for this `json_hint` shape

## Problem

Three apps independently implement "JSON-dump a ready-to-paste cross-app command, then cap it", with divergent contracts, and the result is invalid JSON at the cap — so the handoff the tab tells the human/agent to paste cannot be parsed. Observed read-only on this checkout:

```
repo_map._json_hint({"app_id":"read_from_file","action":{"filePath":"/x/"+"a"*900}})
  -> 617 chars; json.loads() FAILS: "Unterminated string ..."
  -> tail: '...aaaa... (381 more chars)'   # marker appended AFTER the JSON
flaky_detector._json_hint({"op":"map","paths":["/x/"+"a"*900]}, 1000)
  -> 931 chars generated; tab renders hint[:200] -> invalid JSON prefix
     "Unterminated string starting at column 25"
```

`flaky_detector` and `regression_proof` hard-slice with no marker (`:277`, `:111`), so the string ends mid-token; `flaky_detector` then truncates it *again* to 200 chars in the tab (`:437`), guaranteeing an invalid prefix. `repo_map` uses `truncate_text` with a marker whose `" (N more chars)"` suffix is appended after the JSON text, also invalid. All three hints are re-rendered every turn (`repo_map` in full; `flaky_detector` as the 200-char prefix), so the broken affordance is paid repeatedly. The three local helpers have three different signatures (`_json_hint(obj, max_chars) -> str` vs `_json_hint(obj) -> str`) and two different cap behaviors, yet no shared helper exists in `apps/_lib/output.py`.

Non-duplication:
- #206 (done) covers **six different apps'** `_handoff` helper, which has a `(text, truncated)` return contract and hand-maintained budgets (900/1400/1600); it does not name these three apps or their `_json_hint`, and its pending `capped_json` helper (proposals/_lib-requests.md:2879) returns a string + flag — migrating these apps to it would not fix the 200-char tab prefix in `flaky_detector` or the trailing `" (N more chars)"` marker in `repo_map`.
- The invalid-JSON-handoff cluster (#382 source_dedup, #404 generality_audit, #405 search_pool, #407 temporal_audit, #442 stage_digest) names five other apps and different helper bodies; none named here appears there.
- #391 (flaky_detector undeclared config), #397 (regression_proof max_rows clamp), #378 (repo_map state_json echo), #419 (explicit-null config) are unrelated concerns in the same apps.
- #299 covers the stalled `_lib/` helper pipeline generally, not this specific three-app `json_hint` cluster.

## Why it matters (vision link)

`VISION.md:34` — "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement." `VISION.md:24-25` — every wasted token in a rebuilt tab is paid every turn. `VISION.md:22-23` — a human must be able to step into the agent's shoes; a `Next:` line that says "paste this" but emits unparseable JSON breaks that rehearsal at the exact handoff point. A single canonical capped-JSON helper would make the affordance correct and stop the contract drift.

## Suggested fix

Gate-owned helper + three app migrations; no `core/` edit (COORDINATION.md:19,24 — builders must not edit `apps/_lib/`).

1. Gate adds a single `capped_json_hint(obj, max_chars, *, marker="") -> str` to `apps/_lib/output.py` (or extends the pending `capped_json` from #206): serialize with `json.dumps(..., ensure_ascii=False)`, cap **fields before serialization** so the output is always valid JSON, and never append a prose suffix to a JSON string.
2. `flaky_detector`: replace `:276-277` with the shared import; generate the hint at a length that fits the tab's rendered budget (≤200 chars for `Next:`), or cap the payload fields so the 200-char prefix is whole JSON. Apply at both `:343` and `:359`.
3. `repo_map`: replace `:496-499` with the shared helper and drop the `" (N more chars)"` marker; cap the path fields instead. Apply at `:508,519,528`.
4. `regression_proof`: replace `:110-111` and the four call sites (`:433,435,452,454`) so the ready-to-paste hints are valid JSON.
5. Verify by observation, not assertion (agent.md rule 1): via `python -m cli_service.server -s` / `tests/sim_observe.py`, trigger each app's hint path and confirm the rendered `Next:` / `Focus:` / `Impact:` line round-trips through `json.loads()` and that no oversized line is re-paid per turn.
6. This is distinct from #206 and from the five apps in the invalid-JSON cluster; fixing those does not close this one.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

