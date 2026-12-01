# [P1] New 200,000-char output cap renders a single long line as ~25k tokens every turn (no per-line render bound)

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/terminal/handler.py:62-63` — `_HARD_MAX_OUTPUT_CHARS = 200000` (the old code had a fixed `_MAX_OUTPUT_CHARS = 4000`)
  - `apps/terminal/handler.py:170-172` — `build_policy()` clamps config `max_output_chars` into `1..200000`
  - `apps/terminal/handler.py:416-418` — `_cap_output()` applies that cap independently to stdout and stderr
  - `apps/terminal/handler.py:494-505` — `_render_stream()` slices `stream_lines[:_MAX_RENDER_LINES]` (120 **lines**) but appends each surviving line verbatim with `f"    {line}"`; there is no per-line character limit
  - `apps/terminal/handler.py:539-540` — the full capped streams are persisted into tab params as `_last_stdout` / `_last_stderr`
  - `apps/terminal/manifest.py:135-141` — `max_output_chars` is declared as "Per-stream stdout/stderr cap (1-200000, default 4000)"
  - `core/app/app_manager.py:1136,1144` — the per-turn cache is cleared and `refresh_interfaces()` re-renders every open tab on each context build
  - `issues/400-terminal-post-execute-tab-replays-command-output.md` (open) — bounds **line count** only, under the old fixed 4,000-char cap

## Problem

The v2 terminal widened the per-stream output cap 50× (4,000 → 200,000 chars) but the renderer still bounds output only by **number of lines**. A single line of 200,000 characters — a minified JSON blob, a base64 payload, a log line with no newlines, or `grep` output on one huge line — is one line, so it survives `_render_stream()` intact and is re-paid into the prompt on every turn.

```python
# apps/terminal/handler.py:494-505
stream_lines = text.splitlines()
shown = stream_lines[:_MAX_RENDER_LINES]          # only a LINE count
for line in shown:
    lines.append(f"    {line}")                   # whole line, verbatim
```

Observed on this checkout with the real handler (no files touched):

```
max_output_chars=200000; stdout = 200000 'A' characters (one line)
  render chars = 200064, render lines = 8
  cl100k_base tokens = 25023        <-- every turn, for the life of the tab
```

With the old 4,000-char cap the worst single-line render is ~500 tokens. Two streams at 200k each double the cost. The global context budget (`_apply_context_budget`) makes it worse rather than better: the oversized ephemeral section is collapsed at assembly time, so the harness pays ~25k tokens to render text the model never actually sees. The execute result already carries the full capped text once; the tab replay is pure waste.

## Why it matters (vision link)

VISION.md:24-25 — "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy"; VISION.md:33 names waste in `generate_interface()` as a first-class lens. The new config knob is now a direct dial for per-turn prompt bloat: one agent-config change turns a ~500-token tab into a ~25,000-token tab without any change to the model-visible information. The fix is app-local, so it fits VISION.md:12-15 extension-only growth.

## Suggested fix

App-shaped, one session, no core or `apps/_lib/` edit:

1. In `_render_stream()` (`apps/terminal/handler.py:494-505`), cap each line's rendered width before appending, e.g. a constant `_RENDER_LINE_CHARS` (a few hundred), and emit one `... (line truncated)` marker per elided line. Keep the line-count limit and its existing `... (N more lines not shown)` marker unchanged so open #400's fix can still land on top.
2. Keep the full capped text in the execute result and in tab params (`_last_stdout` / `_last_stderr`) unchanged — this bounds only what is re-rendered per turn, not what the agent can read once.
3. Decide and document in `apps/terminal/manifest.py:135-141` whether `max_output_chars` bounds stored text only (recommended) or also rendered tokens; if the latter, lower the hard ceiling to a value that cannot exhaust the context window on one line.
4. Observe, don't assert (agent.md rule 1): in `python -m cli_service.server -s` / `tests/sim_observe.py`, open a terminal tab, execute a command that emits one very long line with `max_output_chars=200000`, and READ the rebuilt context — the tab must stay at a few hundred tokens with a truncation marker, while the execute result still contains the full capped output and a short command renders exactly as before.

Not a duplicate of open #400 (line-count replay: its proposed 8-line fix cannot bound a single 200k-char line), #305 (child output buffered in parent RAM before the cap — memory, not rendered tokens), #321 (uncapped *error-line* echo in `edit_file`), #451 (multiplied JSON caps in plan apps), or #366/#370/#374 (undeclared cap config — here the cap is declared but the render has no width bound). No existing issue names a per-line render width cap for terminal output.

## Builder notes
Batch-B (8af15d5/7296401, merged 003aa26): fix + regression test; 91 targeted green, sim_observe green. Encrypted-DB live paths structurally covered (no SQLCipher driver on box).
