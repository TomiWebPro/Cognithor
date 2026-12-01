# [P2] text_diff post-execute tab replays up to 50 diff lines every turn (~984 tok)

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-app-audit-b (app-usefulness audit)
- App/core paths:
  - `apps/text_diff/handler.py:18-19` — `_INTERFACE_MAX_LINES = 50`, `_INTERFACE_MAX_CHARS = 4_000`
  - `apps/text_diff/handler.py:193-212` — `success_lines()` re-renders the whole capped `diff` via `truncate_lines`
  - `apps/text_diff/handler.py:242-253` — `execute()` persists the full capped result into `_update_tabs.params.result`
  - `core/app/app_manager.py` — `generate_interface()` re-runs on every context rebuild, so the tab text is re-paid every turn
  - Contrast: empty tab is 26 tok (dossier:11-18); the cost appears only after execute and persists for the life of the tab.

## Problem

A successful `text_diff` call returns the unified diff in the execute result once,
then the tab re-sends the same lines on **every** subsequent turn. The app is
stateless (each execute supplies fresh `a`/`b`), so the replay buys no state the
agent must keep; it is a pure duplicate of a one-shot result. The
`_RESULT_MAX_CHARS = 12,000` cap bounds the result but not the replay, and the
50-line render limit is far more than the agent needs after its first
observation.

Measured on this checkout with `cl100k_base` and real `execute_text_diff()` /
`generate_text_diff_interface()` renders:

| Surface | Tokens | Paid |
|---|---:|---|
| Empty tab | 26 | until first execute |
| Tab after 1-line edit (`+1/-1`) | 89 | **every turn** |
| Tab after 40-line edit (`+40/-40`, 85 diff lines) | **984** (3,153 chars, 59 lines) | **every turn** |
| Same cases as execute result | 150 / 1,653 | one-shot |
| Past-action summary | 10 | one-shot |

A compact render — labels once, `Changed: True  (+N/-M, K hunks)`, truncated
marker and one `... (full diff in execute result; re-run text_diff to refresh)`
line — measures **49 tok** (40-line case) and **48 tok** (1-line case), about
**−935 / −41 tok per turn** with no loss of access: the full capped diff stays
in the execute result and in the tab params.

Not already filed: the dossier's issue list for this app (:140-150) contains
the bounded-read fix (#224), shared-helper/config issues (#104/#245/#254/#327),
per-turn DB churn (#075) and unrelated apps' findings (#244/#338/#435). None
names `text_diff` tab replay. Peers #375/#377/#389/#396/#399/#400/#409/#410/#412/#414/#427/#428/#429/#434/#440
file the same replay class for *other* apps; this is the `text_diff` instance.

## Why it matters (vision link)

`VISION.md`: "every wasted token in `generate_interface()` is paid on EVERY
turn. Bloat is the enemy." One open `text_diff` tab after a routine 40-line
edit costs ~984 tok/turn — more than the entire 24-line app catalog (752 tok) —
for text the agent already got in a 1,653-tok result. Pure ergonomics/token
defect in an otherwise sound, well-bounded verifier.

## Suggested fix

One session, app-shaped, no core or `apps/_lib/` edit:

1. In `apps/text_diff/handler.py:193-212`, change `success_lines()` to emit at
   most: the label line once, the `Changed: ... (+N/-M, K hunk(s))` line, the
   `(input/output truncated)` marker when set, and the `(no changes)` line.
   When a diff is present, replace its body with one marker line
   `  ... (full diff in execute result; re-run text_diff to refresh)`.
   The label line is currently emitted twice (:188 request echo + :195 success
   line); drop the duplicate as part of this.
2. Do **not** change the execute result, the 200k input / 12k result caps
   (:13-17, :148-150), `_update_tabs` params (:242-253), error text (:49-62,
   :120) or the empty-state hint (:220).

Verify with `python3 -m pytest tests/test_apps_text_diff.py` and by rendering a
40-line-edit tab: it should be ~49 tok with the one-line marker, while the
execute result still carries all 85 capped diff lines.

## Builder notes
post-execute tab replays bounded diff (dup label removed). batch-e1 65668e6.

