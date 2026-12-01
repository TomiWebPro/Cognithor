# [P2] `html_to_text` post-execute tab replays a 1,200-char preview and up to ~19 link pairs (~965 tok) every turn

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-app-audit-b (app-usefulness audit)
- App/core paths:
  - `apps/html_to_text/handler.py:18` — `_PREVIEW_CHARS = 1200`
  - `apps/html_to_text/handler.py:19,199-202` — `_INTERFACE_LINES = 50` / `_cap_lines()` caps line *count*, not characters
  - `apps/html_to_text/handler.py:230-235` — up to 1,200 chars of cleaned text re-rendered with no per-turn cap
  - `apps/html_to_text/handler.py:236-243` — two lines per link for up to `max_links` (default 40) links
  - `apps/html_to_text/handler.py:277-284` — `_update_tabs` persists the full result into tab params
  - `core/app/app_manager.py` — `generate_interface()` re-runs for every tab on every context rebuild
  - Contrast: #416 covers uncapped single-URL *width* (`Source:`/href) in this app; #245 covers the shared preview-renderer helper; #327 covers the summary suffix. None covers the aggregate text-preview + link-list replay.

## Problem

A successful execute returns the cleaned text and deduped links once in the
execute result; the tab then re-sends a 1,200-char preview plus as many links as
fit in 50 lines on **every** subsequent turn:

```python
# apps/html_to_text/handler.py:230-235
preview, preview_trunc, _ = truncate_text(res.get("text") or "", max_chars=_PREVIEW_CHARS)  # 1200
if preview.strip():
    lines.append("")
    lines.extend("  " + line for line in preview.splitlines())
# :236-243
for index, link in enumerate(links[:max_links], 1):
    lines.append(f"  [{index}] {label}")
    lines.append(f"       {link.get('url', '')}")
# :199-202,253
return join_lines(_cap_lines(rendered.splitlines()))  # trims to 50 lines only
```

Measured on this checkout with `cl100k_base` and real `execute_html_to_text()` /
`generate_html_to_text_interface()` renders (60-link page, 3,937 chars of text,
40 links in the result):

| Surface | Tokens | Paid |
|---|---:|---|
| Empty tab | 25 (dossier `//4`; 33 cl100k) | until first execute |
| Tab after execute, 60-link page | **965** (3,977 chars, 50 lines) | **every turn** |
| Tab after execute, small page (1 link) | 64 (12 lines) | every turn |
| Tab after execute, error | 19 | every turn |
| Execute result, 60-link page | 2,288 (10,158 chars) | one-shot |
| Execute result, small page | 98 | one-shot |
| `past_action_summary` | 23 (18 small) | one-shot |

The 6,000-char / 40-link result caps (`:157-158`) bound the one-shot answer but
not the replay. The preview is a single collapsed 1,200-char line, so a single
URL-heavy page makes the open tab cost more than the entire app catalog for the
life of the tab — text the agent already observed in the execute result.

Rendering at most 240 preview chars and 5 links plus one line
`  ... (N more links in execute result)` measures **293 tokens (22 lines)** for
the same page — **−672 tok/turn**, with no loss of access: the full capped text
and all 40 links stay in the execute result and in tab params.

Not already filed: the dossier's issue list for this app (`:140-144`) contains
shared-helper issues (#104/#105/#245/#327) and #416 (URL *width*). Peers #375,
#377, #389, #396, #399, #400, #409, #410, #412, #414 and #427 file the same
replay class for other apps; this is the `html_to_text` instance.

## Why it matters (vision link)

`VISION.md:24-25` — "every wasted token in `generate_interface()` is paid on
EVERY turn. Bloat is the enemy." `VISION.md:33` lists "untruncated listings" as
waste. `VISION.md:22-23` — a human stepping through the simulator should see a
compact, honest state, not a transcript-sized tab that compaction silently
hides. The fix is app-local (the handler renders the tab), so it respects the
extension-only growth rule with no core change.

## Suggested fix

One session, app-shaped, no core or `apps/_lib/` edit:

1. In `apps/html_to_text/handler.py:230-243`, cap the rendered preview at ~240
   chars (local constant, not a new config setting) and render at most 5 links.
   When links are elided, append one line
   `  ... (N more links in execute result)` instead of relying on the generic
   `_cap_lines` marker at `:202`.
2. Do **not** change `execute()` (`:260-285`), `_PREVIEW_CHARS` as used for the
   result, the 6,000/40 or 20,000/200 caps, `Source:`/`Title:` metadata, error
   text, the empty-state hint (`:251`), or `_update_tabs` params. The full text
   and link list must stay available; only bound what is rendered.
3. Verify with `python3 -m pytest tests/test_apps_html_to_text.py` and by
   rendering a 60-link tab: it should be ~293 tok with a "more links in execute
   result" marker, while the execute result still carries all 40 links.

## Builder notes
post-execute tab bounded to 200ch preview + 8 links. batch-e1 65668e6.
