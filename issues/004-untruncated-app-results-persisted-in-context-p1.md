# [P1] App execute results and large outputs persisted untruncated (past actions + tab params)

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit
- App/core paths: `core/agent/runner.py:458-460`, `core/agent/runner.py:139-141,476-480`, `sim_agent_service/simulator.py:475-480,389-401,638-640`, `apps/terminal/handler.py:102-117`, `apps/terminal/handler.py:56-88`, `apps/read_from_file/handler.py:9-20,42-73`, `apps/file_search/handler.py:34-113`

## Problem
Large tool outputs are stored and replayed verbatim across turns, so context bloat is paid on every rebuild.

Examples:
- `core/agent/runner.py:458-460` records app execution as `json.dumps(result)` into past actions (and `139-141` also records the final assistant response). `sim_agent_service/simulator.py:475-480` does the same.
- `apps/terminal/handler.py:102-117` persists full `_last_stdout`/`_last_stderr` into tab params via `_update_tabs`; `56-88` renders every stdout/stderr line into the interface.
- `apps/read_from_file/handler.py:9-20` returns the entire file `content` in the execute result (and generate path reads whole file); only the interface preview is capped at 2000 chars (`64-70`).
- `apps/file_search/handler.py:34-113` walks and can collect many matches (capped by `max_results` default 50) but each match includes full path/metadata and the full `matches` list is returned/stored in results and past actions.

Because context/tabs/past actions are rebuilt or re-serialized each turn, a single noisy command or large file can dominate every subsequent prompt.

## Why it matters (vision link)
VISION.md: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." Also "Lean and fast..." — unbounded persisted outputs directly violate the per-turn budget and make the agent/human session harder to observe.

## Suggested fix
Concrete app-shaped/session-sized steps (no core redesign required):
1. Add a small truncation helper (prefer `apps/_lib/output.py` once created, or local per-app now) that caps stored/rendered text with clear markers, e.g. `max_chars`/`max_lines` + byte/char counts and "... truncated (N more)".
2. In `apps/terminal/handler.py`: truncate stdout/stderr before putting into `_update_tabs` params and before rendering; keep full lengths/exit code in summary fields.
3. In `apps/read_from_file/handler.py`: avoid returning/storing full file content in execute results when large (return preview + total size/line count + path; let agent request ranges in a future app) or at minimum cap `content` in the result object.
4. In `apps/file_search/handler.py` (and similar listing apps): cap serialized match payloads/fields as needed for past-action friendliness.
5. (Inventive) Have apps set `past_action_summary` to a compact one-liner and consider storing only summary-relevant fields in results they expect to be logged, so past-actions stay informative without embedding megabytes of blobs. Verify via `python main.py -s` that context stays readable after a large command/file.

## Builder notes
- Added `apps/_lib/output.py` (minimal truncation helpers: `truncate_text`, `truncate_lines`, `compact_for_past_action`) for this issue's needs.
- `apps/terminal/handler.py`: caps stdout/stderr in execute results (`_cap_output`, 4k chars) with length/truncation metadata, stores capped streams + char counts in `_update_tabs` params, renders with line cap and output-size metadata, and sets compact `past_action_summary` with exit/lengths.
- `apps/read_from_file/handler.py`: execute now returns `content_preview` (capped) + `content_truncated`, `size`, `size_formatted`, `line_count`, `char_count` instead of full `content`; persists capped result in tab params (no circular `_update_tabs` ref) and renders preview+metadata with compact summary.
- `apps/file_search/handler.py`: adds compact `past_action_summary`; persists tab-update params without circular `_update_tabs` ref. Match payload remains bounded by `max_results` and past-action persistence is compacted at runner/sim layer.
- `core/agent/runner.py` and `sim_agent_service/simulator.py`: execute past-action recording now stores compact JSON via `apps._lib.output.compact_for_past_action` (preferring summaries, omitting bulky/internal fields like `_update_tabs`/streams/content/matches) instead of raw full `json.dumps(result)`; tab operations still process the full in-memory result.
- Observed: `python3 tests/sim_observe.py` completed successfully after changes. Also drove a scripted simulator session (`_init_services` temp db + `_dispatch`, equivalent to `python main.py -s` command flow): open/execute/context for `read_from_file` on a 300-line/15KB file showed truncated preview in tab/result, compact past-action content for read/terminal/file_search, and readable context. No queue item taken (open P1 issue existed). No commit created in this run.
