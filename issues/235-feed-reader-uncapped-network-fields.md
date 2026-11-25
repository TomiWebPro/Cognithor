# [P1] feed_reader emits network-controlled title / link / published verbatim — 600 KB injected into every rebuilt turn

- Status: open
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/feed_reader/handler.py:271-293` — `_child_text` / `_item_link` return raw text/href
  - `apps/feed_reader/handler.py:303-343` — `parse_feed`; `:313` feed `title` uncapped,
    `:325` item title capped to 200, `:329` `published` uncapped, `:332` link uncapped
  - `apps/feed_reader/handler.py:426-429` — `_cap_lines` limits line *count*, not line width
  - `apps/feed_reader/handler.py:450-460` — interface renders all three fields verbatim
  - Contrast: `apps/web_search/handler.py:22-28,39-74` (`_MAX_TITLE_CHARS=200`,
    `_MAX_URL_CHARS=500`, `_MAX_SNIPPET_CHARS=240`, capped at parse time by #090)

## Problem

A feed is attacker-controlled content. `parse_feed` caps the item title and
summary but passes the feed title, every `published` value and every resolved
link through unchanged:

```python
# apps/feed_reader/handler.py:313,325,329,332
title = _child_text(container, {"title"})                       # no cap
raw_title, t_trunc = _truncate(_child_text(node, {"title"}), 200)  # capped
published = _child_text(node, {"pubDate", "published", "updated", "date"})  # no cap
"link": _item_link(node),                                       # no cap
```

The byte cap on the HTTP response does not help: a 262 KB response is enough to
carry three 200 KB fields. `generate_feed_reader_interface` then puts each on a
single line (`lines.append(f"  Title: {result['feed_title']}")`, `:451`;
`f"     {item['link']}"`, `:458`; `f"     {item['published']}"`, `:460`).
`_cap_lines` only truncates the *number* of lines, so the oversized lines survive.

Read-only reproduction against the real `parse_feed` +
`generate_feed_reader_interface` with a 262 KB XML body whose `<title>`,
`<link>` and `<pubDate>` are each 200,000 chars:

```
feed_title 200000  link 200000  published 200000
interface chars 600086  interface lines 10
```

Because agent state is rebuilt from `generate_interface()` every turn
(agent.md:20), one feed fetch permanently inflates every subsequent turn by
~150k tokens of model-chosen text. The `truncated` flag stays false unless an
item/summary happens to trip it, so the human is not told the fields were
unbounded. This is also a prompt-injection amplifier — a hostile feed controls
hundreds of kilobytes of the agent's prompt.

## Why it matters (vision link)

VISION.md:24-25 "context is rebuilt every turn, so **every wasted token in
`generate_interface()` is paid on EVERY turn**. Bloat is the enemy." VISION.md:33
names "untruncated listings" and VISION.md:26-27 "network calls capped" as
first-class audit targets. #090 fixed exactly this field class for `web_search`;
`feed_reader` was left behind. #210 concerns XML *entity amplification* at parse
time, and #208 concerns redirect body/timeout accounting — neither bounds the
parsed text fields. No open issue covers feed field caps.

## Suggested fix

App-shaped, net dept owns `apps/feed_reader/`; no core or `_lib/` edits.

1. In `parse_feed`, run the feed `title` (`:313,:316`), each item's `link`
   (`:332`) and `published` (`:329`) through the existing `_truncate()` helper
   (`:296-300`) with fixed budgets (e.g. 200 / 500 / 120 chars — reuse the
   `web_search` constants' values), and fold the returned flags into the
   existing `truncated` result (`:336,342`).
2. Keep small feeds byte-for-byte identical; preserve all result keys and
   `past_action_summary` (`:408-411`). The human-visible `truncated` marker must
   become true when any field was shortened.
3. Optionally reuse `apps/_lib/output.py::truncate_text` instead of the local
   `_truncate` if the truncation markers need to agree across the two apps —
   no new helper is required.
4. Per agent.md testing rules, observe in `python -m cli_service.server -s`:
   a normal feed still renders its title/link/date, while a feed with a
   200 KB `<title>` renders as a short `…`-marked line and subsequent turns stay
   small. Read the rebuilt context with your own eyes; do not assert wording.

## Builder notes

