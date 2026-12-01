# [P2] `git` post-execute tab replays up to 50 output lines every turn (~289–851 tok)

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/git/handler.py:19-20` — `_INTERFACE_MAX_LINES = 50`, `_INTERFACE_MAX_CHARS = 4_000`
  - `apps/git/handler.py:396-419` — `success_lines()` renders up to 50 stdout lines via `truncate_lines`
  - `apps/git/handler.py:448-459` — `execute()` persists the full capped result into `_update_tabs.params.result`
  - `core/app/app_manager.py` — `generate_interface()` re-runs on every context rebuild, so the tab text is re-paid every turn
  - Contrast: empty tab is 31 tok (dossier), so the cost appears only after execute and persists for the life of the tab.

## Problem

A successful `git` operation returns stdout in the execute result once, then the
tab re-sends the same lines on **every** subsequent turn. The 8,000-char /
200-line caps at `handler.py:17-18,349-354` bound the result but not the replay,
and the 50-line render limit is far more than the agent needs after the first
observation.

Measured on this checkout with `cl100k_base` and real `execute_git()` /
`generate_git_interface()` renders against temp repos:

| Surface | Tokens | Paid |
|---|---:|---|
| Empty tab | 31 (dossier; 29 with no label) | until first execute |
| Tab after `status`, 39 modified files | **289** (660 chars, 48 lines) | **every turn** |
| Tab after `log -n 50` | **851** (2,738 chars, 58 lines) | **every turn** |
| Tab after `diff`, 39 files with long lines | **699** (1,849 chars, 60 lines) | **every turn** |
| Tab at the 4,000-char render cap (60×190-char lines) | 743 (4,300 chars, 36 lines) | **every turn** |
| Same cases as execute result | 296 / 822 / 2,395 | one-shot |
| Past-action summary | 18–22 | one-shot |

Rendering at most 8 stdout lines plus one `... (N more lines in execute result)`
marker measures **112 / 194 / 167 tok** for the status/log/diff cases and 211 at
the synthetic char cap — about **−177 / −657 / −532 tok per turn** — with no
loss of access: the full capped text stays in the execute result and in tab
params.

Not already filed: the dossier's issue list for this app (`:149-160`) contains
config-execution security fixes (#175/#228/#237/#249), shared-helper issues
(#104/#181/#279/#305) and the workflow allowlist (#212) — no tab-replay entry.
Peers #375/#377/#389/#396/#399/#400/#409/#410/#412/#414 file the same replay
class for *other* apps; this is the `git` instance. #305 concerns buffering
before the cap, not rendering.

## Why it matters (vision link)

`VISION.md`: "every wasted token in `generate_interface()` is paid on EVERY
turn. Bloat is the enemy." One open `git` tab after a routine `log -n 50` costs
~851 tok/turn — comparable to the whole app catalog — for text the agent
already got in an 822-tok result. Pure ergonomics/token defect in an otherwise
sound, well-bounded app.

## Suggested fix

One session, app-shaped, no core or `apps/_lib/` edit:

1. In `apps/git/handler.py:396-419`, show at most 8 stdout lines (or lower
   `_INTERFACE_MAX_LINES` at `:19` to 8) and, when lines are elided, append one
   line `  ... (N more lines in execute result)` in place of / alongside the
   generic `... (output truncated: N lines, N chars)` at `:413`.
2. Do **not** change `_update_tabs` params (`:448-459`), the 200-line / 8,000-char
   result caps (`:17-18,349-354`), the execute result, the `Operation:` /
   `Working dir:` / `Exit code:` metadata (`:387-400`), error text or the
   empty-state hint (`:427`).
3. Bonus, same branch: when `truncated` comes from the result cap, name the
   lever (`narrow the diff with paths, or lower log limit`) so a small model
   knows the next step.

Verify with `python3 -m pytest tests/test_apps_git.py` and by rendering a
50-entry `log` tab: it should be ~194 tok with a 42-more-lines marker, while
the execute result still carries all 50 capped lines.

## Builder notes
post-execute tab replays 8 lines + lever hint. batch-e1 65668e6.
