# [P2] text_diff post-execute tab replays up to 50 diff lines every turn (~350 tok)

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/text_diff/handler.py:193-212` — `success_lines` renders up to `_INTERFACE_MAX_LINES = 50` diff lines, including unchanged context, from the stored result.
  - `apps/text_diff/handler.py:18-19,202-204` — tab preview caps (50 lines / 4,000 chars), applied only after the full diff string is joined.
  - `apps/text_diff/handler.py:242-253` — `execute()` persists the full result snapshot (including `diff`) into the tab's `_update_tabs` params.
  - `apps/text_diff/handler.py:186-188,195` — the `old -> new` label line is emitted twice in the post-execute tab.

## Problem
After one execute, the tab re-renders the whole diff preview on every context
rebuild. `generate_text_diff_interface()` receives the persisted `result`, and
`success_lines` (`:193-212`) feeds `res["diff"]` through `truncate_lines(...,
max_lines=50, max_chars=4000)` and indents every surviving line. The complete
diff was already delivered once in the execute result (`diff` output,
`:153-167`, capped at 120 lines / 12,000 chars); the tab re-emits up to 50 of
those lines with no new information. The only genuinely new fact in the tab
is the `Changed: True (+N/-M, K hunks)` header (`:196-197`) and the
`truncated` marker (`:199-200`). The label line is duplicated because
`request_lines` (`:186-188`) and `success_lines` (`:195`) both print it.

Measured with `tiktoken cl100k_base` (same counter as `scripts/app_audit.py`),
calling the real `execute_text_diff()` + `generate_text_diff_interface()`:

| Scenario | Empty tab | Post-execute tab | Execute result | Past action |
|---|---:|---:|---:|---:|
| 40-line file, 2 changed lines, 2 hunks | 34 | **149** (27 lines) | 195 (one-shot) | 10 |
| 600-line file, 100 changes (result/diff capped) | 34 | **350** (60 lines) | 1,841 (one-shot) | 14 |
| same two cases with proposed changed-first preview | 34 | 88 / 118 (15 / 16 lines) | unchanged | unchanged |

So 149–350 tokens/turn are paid indefinitely after a single diff, where most
lines are unchanged context. (The audit dossier quotes 26 for the empty tab
because the scanner used its `len//4` fallback on the 107-char string; real
`cl100k_base` is 34.)

## Why it matters (vision link)
`VISION.md:24-25`: "Lean and fast: context is rebuilt every turn, so **every
wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the
enemy." A 50-line diff echo in a per-turn tab is exactly that; the change
magnitude is already summarized by the `Changed: +N/-M, K hunks` line.

## Why this is not a duplicate
Existing per-turn-bloat issues target other apps' mechanisms: #399
(`source_compare` rows), #429 (`http_api` body), #430 (`list_directory`
entries), #434 (`notify` outbox), #440 (`source_rank` ranked rows). None
names `text_diff` or its `success_lines`/`_INTERFACE_MAX_LINES` path. #435 is
the *opposite* defect in `patch_apply` (drops the reviewed diff and forces a
re-paste). #075 (done) is about DB churn from persisting `interface_text`,
not the rendered token count. #245 asks for a shared preview-renderer helper
and does not address this app's per-turn line count. #338 is a security
finding about the service-path deny-list, out of scope here.

## Suggested fix
1. In `apps/text_diff/handler.py:193-212`, replace the `truncate_lines` preview
   with a changed-first digest: select at most 10 lines whose text starts with
   `@@`, `+` or `-` (excluding the `+++`/`---` file headers), render them, then
   append one line `... (N more diff lines in execute result)`.
2. Delete the duplicate label line at `:195` — `request_lines` (`:186-188`)
   already prints it.
3. Leave the header, `Changed:` counts, `truncated` marker, `(no changes)` and
   empty-state hint (`:220`) intact. Do **not** change `execute()`, the execute
   result, `_update_tabs` params, `_MAX_*` result caps or the manifest.

Verified shape (no code changed in the audit): small case 149 → 88 tok
(**-61/turn**), capped case 350 → 118 tok (**-232/turn**), full diff still in
the execute result and tab params. Observe with a simulator open+execute of
`text_diff` on a 2-hunk inline pair: the tab shows both hunk headers and their
`+`/`-` lines plus the `N more` marker, and the execute result is unchanged.

## Builder notes
post-execute tab shows one-line diff marker. batch-e1 65668e6.
