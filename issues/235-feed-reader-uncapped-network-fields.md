# [P1] feed_reader emits network-controlled title / link / published verbatim — 600 KB injected into every rebuilt turn

- Status: done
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

Fix-dept run on `build/test` (synced with `origin/main`: "Already up to
date", no conflict). All 13 issues named as candidates in the run prompt
(015, 023, 030, 046, 051, 053, 056, 059, 061, 065, 086, 090, 096) were
already `done` from earlier runs, so — per "never duplicate another run's
work" — I took the lowest-numbered still-open P1 drift/bloat issue instead
(#235, the only open P1 with Area: waste or drift). An earlier run skipped
#235 because net's lane was actively building; that lane is now `done`, so
the app dir was safe to touch. No `apps/_lib/`, README.md, BATCH-QUEUE.md or
`queues/` edits.

App-shaped fix confined to `apps/feed_reader/handler.py` (suggested fix
steps 1-2), no core or `_lib/` changes:
- Added `_TITLE_CHARS=200`, `_LINK_CHARS=500`, `_PUBLISHED_CHARS=120` and a
  `_bound_field(text, limit)` helper: short values are returned unchanged
  (ordinary feeds stay byte-for-byte identical), oversized values go
  through the existing `_truncate()` helper so they get the `…` marker.
- `parse_feed` now bounds the RSS/Atom feed title, every item's resolved
  link and every `published`/`pubDate` value at parse time, and folds those
  three flags into the existing `truncated` result. Item title/summary
  caps, all result keys and `past_action_summary` are untouched.
- Because the capped result is what `generate_interface()` and the
  labeled-tab `_update_tabs` payload persist, the 600 KB per-turn context
  leak is closed at the source rather than papered over in rendering.

Observation (observe, don't assert wording), driving the real `parse_feed`
+ `generate_feed_reader_interface`:
- Hostile XML with 200 KB `title`, `link` and `pubDate`: feed_title=200,
  link=500, published=120, `truncated=True`, interface 1,136 chars / 11
  lines (was ~600,086 chars) with `…` markers on each oversized line.
- Normal feed: title/link/date render verbatim, `truncated=False`,
  interface 180 chars — unchanged from before the fix.

Required verification:
- `python3 tests/sim_observe.py` → EXIT=0 (baseline EXIT=0). Read key lines
  including `### catalog:` (feed_reader present), `### open list_directory
  -> opened tab=...`, `### execute -> success=True entries=[...]`,
  labeled-tab `tab_in_context=True`, `### write->read roundtrip:
  read_back='written by agent'`, 551 `###` sections and `OBSERVE SESSION
  COMPLETE`; no handler exceptions or drift. Normalized diff vs baseline
  shows only random ids/timestamps/temp paths.
- `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed
  (baseline: 3 passed) — no new failures.

Code fix commit: `923f7a65ffac49c43f0cd76862a626d6e600d7d9` —
`fix: 235-feed-reader-uncapped-network-fields` (this status flip is the
follow-up closeout commit).

