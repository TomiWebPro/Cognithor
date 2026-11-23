# [P1] fetch_url persists full response body into tab params on every execute (per-turn bloat risk)

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `apps/fetch_url/handler.py:9-11,86-104,186-205`
  - `core/app/app_manager.py` (tab params persisted and interfaces rebuilt every turn)

## Problem
`fetch_url` truncates response bodies for in-memory/result safety (`_BODY_PREVIEW_CHARS = 4000`), but on each execute it stores the entire returned result object (including `body`) into persisted tab params. Because tab state is saved and interfaces are rebuilt every turn, keeping multi-KB bodies in `params.result` adds avoidable storage/context pressure for tabs that remain open.

Concrete refs:
- `apps/fetch_url/handler.py:9-11` sets `_BODY_PREVIEW_CHARS = 4000` (preview cap, still sizable when persisted repeatedly).
- `apps/fetch_url/handler.py:86-104` builds `result` containing `"body": body_text` and related metadata.
- `apps/fetch_url/handler.py:186-205` copies the full result into `stored = {k: v for k, v in result.items() if not k.startswith("_")}` and writes it to `_update_tabs` as `params: {"result": stored}` whenever `tab_label` is present and the request succeeds.
- Repeated executes against the same labeled tab keep replacing/persisting large previews in DB-backed tab params.

## Why it matters (vision link)
VISION.md states: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." Persisting full (4KB) response previews per fetch tab increases per-turn render/state footprint and scales badly when multiple fetch tabs or repeated fetches are used in multi-step agent behavior.

## Suggested fix
One-session, app-shaped fix in `apps/fetch_url/handler.py`:
1. Introduce a smaller persisted-preview cap (e.g. 600-1200 chars) separate from the immediate execute return/preview cap; store only a short excerpt in `params.result.body` plus flags like `body_persist_truncated`/`body_chars`, keeping `status`, `ok`, `url`, `final_url`, `content_type`, `body_bytes_read`, and `truncated` for observability.
2. Preserve useful immediate feedback by allowing the execute return value to include the larger bounded preview, but avoid writing that larger preview into persisted tab params.
3. (Inventive, nobody asked for) Add/reuse a small helper in `apps/_lib/output.py` (e.g. `compact_result_for_tab_params(...)` or similar) for "return vs persist" shaping so apps like `fetch_url` and `read_from_file` stop reimplementing ad-hoc truncation and don’t accidentally persist large blobs.
4. Verify via `python main.py -s` that execute still shows a useful preview while reopened/re-rendered tab context stays compact.

## Builder notes
- App-shaped fix in `apps/fetch_url/handler.py` only — no core, `apps/_lib/`, README, BATCH-QUEUE or queue edits.
  - Added `_PERSIST_BODY_CHARS = 800`, a persist-only cap separate from the `_BODY_PREVIEW_CHARS = 4000` execute cap. In `FetchUrlHandler.execute`, the dict written to `_update_tabs` `params.result` now stores a short body excerpt (via the existing `apps._lib.output.truncate_text`) plus flags `body_chars` (true length) and `body_persist_truncated`; `success`, `ok`, `status`, `url`, `final_url`, `content_type`, `body_bytes_read`, `truncated` and `past_action_summary` are kept intact. The immediate execute return is unchanged, so current-turn observation keeps the full bounded preview.
  - No new shared helper was added to gate-owned `apps/_lib/`: filed `proposals/_lib-requests.md` "REQUEST: apps/_lib/output.py — compact_result_for_tab_params (issue #056)" for the generic return-vs-persist primitive (reusing existing `truncate_text` for now).
- Verified by observation, not assertion: a 3000-char local fetch returned the full 3000-char preview in `execute()` while the persisted tab result held ~818 chars with `body_persist_truncated: True` and intact metadata; the rebuilt tab interface showed the cap marker. `python3 tests/sim_observe.py` -> exit 0, 536 `###` sections, `OBSERVE SESSION COMPLETE`, no handler exceptions. `python3 -m pytest tests/test_apps_file_search.py -q` -> 3 passed, no new failures vs the 3-passed baseline.
- Code fix commit: `1c676bf` — `fix: 056-fetch-url-persists-full-body-in-tab-params-p1`.
