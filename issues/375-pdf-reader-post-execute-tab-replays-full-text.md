# [P2] pdf_reader post-execute tab re-renders ~1.3k tokens of extracted text every turn

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/pdf_reader/handler.py:30-31` — `_INTERFACE_LINES = 48`, `_PREVIEW_CHARS = 6000`
  - `apps/pdf_reader/handler.py:337` — `truncate_text(res.get("text", ""), max_chars=_PREVIEW_CHARS)`
  - `apps/pdf_reader/handler.py:341-342` — `body.splitlines()[:40]` appended verbatim to the tab
  - `apps/pdf_reader/handler.py:355-357` — `truncate_lines(..., max_lines=48, max_chars=10000)` + marker
  - `apps/pdf_reader/handler.py:384-390` — `_update_tabs` persists the full result (incl. `text`) in tab params
  - `core/app/app_manager.py` — `generate_interface()` runs on every context rebuild
  - Contrast: empty tab is 38 tok (dossier), so the cost appears only after execute.

## Problem

After a successful read, the tab renders a "Text preview" containing up to 6,000
characters / 40 lines of the extracted text. That is not a preview: it is
essentially the whole 6,000-char payload the agent already received once in the
execute result, and it is re-sent to the model on every context rebuild for as
long as the tab stays open.

Measured on this checkout with the scanner tokenizer (`cl100k_base`) and a real
`generate_pdf_reader_interface()` render of a 6,000-char / 40-line text:

| Surface | Tokens | Paid |
|---|---:|---|
| Empty tab | 38 (dossier; 34 bare) | every turn |
| Post-execute tab | **1,258** (6,035 chars, 49 lines) | **every turn** |
| Execute result text (6,000 chars) | 1,190 | one-shot |
| Past-action summary | ~18 | one-shot |

The same 1,190 tokens of text are therefore paid once as the execute result and
then again on every subsequent turn via the tab. Capping the rendered preview at
~8 lines / ~1,200 chars (keeping metadata, `truncated`, and a short sample)
yields ~303 tok for the post-execute tab — about **-950 tok/turn**. The full text
stays available in the execute result and by re-executing with a different
`page`/`maxChars`, so nothing is lost; only the redundant per-turn replay is cut.

No existing issue covers this: #053/#302 concern *persisted* blob size, #245 is
about a shared cap/indent/marker helper (byte-identical migration, not cap
values), #263/#327 are marker/suffix duplication, and #352 is packaging.

## Why it matters (vision link)

VISION.md: "every wasted token in `generate_interface()` is paid on EVERY turn.
Bloat is the enemy." A single open pdf_reader tab costs ~1.3k tokens per turn —
more than the 752-token app catalog — for text the agent already has. This is a
pure ergonomics/token defect in an otherwise sound app.

## Suggested fix

One session, app-shaped, no core or `apps/_lib/` edit:

1. In `apps/pdf_reader/handler.py`, lower the preview cap in `success_lines`:
   `truncate_text(..., max_chars=_PREVIEW_CHARS)` (`:337`) with
   `_PREVIEW_CHARS ≈ 1200`, and `body.splitlines()[:8]` (`:341`). Keep the
   `File/Pages/Encrypted/Chars (truncated)` metadata lines unchanged.
2. Optionally expose `preview_chars` in `apps/pdf_reader/manifest.py`
   `config_schema` and read it in `PdfReaderHandler.execute()` / pass it into
   `generate_pdf_reader_interface()` so admins can tune this at zero context cost.
3. Do **not** change the execute result, caps, clamps, path guard or timeouts;
   do not add prose to the empty-state hint.
4. Observe in `python -m cli_service.server -s`: open, execute a text-heavy PDF,
   confirm the tab shows metadata + a short preview, the execute result still
   carries the full capped text, and the tab stays ~300 tok on later turns.

## Builder notes
post-execute tab preview bounded (1200ch/8 lines); result untouched. batch-e1 65668e6.

