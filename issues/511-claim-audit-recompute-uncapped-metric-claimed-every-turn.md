# [P2] `claim_audit` recompute re-renders uncapped model-supplied `metric` / `claimed` every turn (~2k tokens)

- Status: done
- Area: waste
- Found: 2026-11-28 by cognithor-audit (run #issue-finder-2026-11-28)
- App/core paths:
  - `apps/claim_audit/handler.py:695` — `metric = str(raw.get("metric") or "").strip().lower()` — the only recompute field that is **not** passed through `_cap(..., caps["max_chars"])` (id/text/column at `:693-694,696` and reason at `:744` are)
  - `apps/claim_audit/handler.py:705` — indeterminate branch stores `"claimed": raw.get("value")` (the verbatim model-supplied object/string) with no coercion or cap
  - `apps/claim_audit/handler.py:740` — valid branch stores `"metric": metric` uncapped in every `rows` entry
  - `apps/claim_audit/handler.py:819` — `res["_state"] = new`, persisting those rows into the authoritative tab state
  - `apps/claim_audit/handler.py:859-860` — tab renders `r.get('metric','')` and `r.get('claimed')` verbatim for up to 8 rows
  - `apps/claim_audit/handler.py:773-778` — `max_chars` is capped at 1,000 but applies only to id/text/column/reason; `metric`/`claimed` are outside it
  - `apps/claim_audit/handler.py:867` — the only output bound is `truncate_lines(rendered, max_lines=50)` — a **line** cap, so one 6,000-char line survives intact
  - `apps/claim_audit/handler.py:885` — `_update_tabs` writes the uncapped rows back into tab params, so the cost is paid on every rebuild

## Problem

Recompute mode caps the model-supplied metadata fields but leaves two model-controlled values completely uncapped, then renders them verbatim into a persistent tab. Observed read-only on this checkout by calling `generate_claim_audit_interface()` with a state containing 8 recompute rows whose `metric` and `claimed` are 3,000 chars each:

```
len(interface) = 8071 chars  (~2017 tokens)
longest rendered line = 6028 chars
  '  c0 MMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMMM...'
```

The `max_chars` knob (default 240, max 1,000) never touches `metric` (`:695`) or the indeterminate `claimed` (`:705`). `truncate_lines(..., max_lines=50)` counts lines, not characters, so the six-thousand-character line is not trimmed. Because `res` is stored in `_state` (`:819`) and pushed back through `_update_tabs` (`:885`), the agent re-pays this ~2k tokens on every turn for the rest of the tab's life. A single oversized `metric` string is enough — a model can inject it while asking for a recompute and it becomes permanent context.

Non-duplication:
- #365 is the only other open `claim_audit` issue; it concerns `trustworthy=yes` for low-confidence claims (a verdict/threshold bug), not interface bloat.
- The uncapped-request-echo family (#274, #248, #278, #272, #473) enumerates web_search, file_search, memory_search, list_directory, terminal, code_grep, git, text_diff, code_outline, edit_plan, write_to_file, read_from_file, file_watch, sqlite_query, image_describe, csv_table, code_scan, code_gate, commit_message, test_coverage_map, test_scaffold, test_selector, patch_sketch, pdf_reader and handoff_card — **claim_audit is not named in any of them**.
- #242 (tab label bloat), #251 (note title bloat), #421 (agent name bloat) are different per-turn fields in different tabs.

## Why it matters (vision link)

`VISION.md:24-25` — "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." `VISION.md:33` lists "verbose interfaces, untruncated listings, duplicate context" as the waste lens. A model-supplied string that is persisted and re-rendered uncapped for the lifetime of a tab is exactly the compounding cost the vision calls out. `VISION.md:22-23` also requires a human rehearsing the turn through the simulator to see the same world; the oversized line is visible there too, so the cost is shared and observable.

## Suggested fix

App-shaped, one session; no `core/` edit and no `apps/_lib/` edit (gate owns `_lib/`, COORDINATION.md:24).

1. At `apps/claim_audit/handler.py:695`, wrap `metric` in the existing `_cap(..., caps["max_chars"])` like id/text/column already are.
2. At `:705`, replace `"claimed": raw.get("value")` with a capped/coerced value (e.g. `_cap(str(raw.get("value")), caps["max_chars"])`) so the indeterminate branch cannot persist an arbitrary object. Keep the valid branch's float `claimed` as-is.
3. At `:859-860`, cap `r.get('metric','')` and `r.get('claimed')` with the same `caps["max_chars"]` before formatting. The row cap (8) and the line cap stay unchanged.
4. Verify by observation, not assertion (agent.md rule 1): via `python -m cli_service.server -s` / `tests/sim_observe.py`, confirm a normal recompute still shows all rows with correct verdicts, and that an oversized `metric` / `claimed` no longer produces a >1k-char rendered line in the tab or the persisted `audit_state`.
5. This is distinct from #365 (verdict logic) and from the named apps in the request-echo family; fixing those does not close this one.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

