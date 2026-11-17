# [P1] fetch_url persists full response body into tab params on every execute (per-turn bloat risk)

- Status: open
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
(leave empty; builder fills in what it did + commit)
