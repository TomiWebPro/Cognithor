# [P1] feed_reader parses model-chosen XML with ET.fromstring — byte cap defeated by entity expansion

- Status: open
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/feed_reader/handler.py:8` (`import xml.etree.ElementTree as ET`)
  - `apps/feed_reader/handler.py:206-207` (`parse_feed` → `ET.fromstring(xml_text)`)
  - `apps/feed_reader/handler.py:168-171` (`_text_of` re-joins `node.itertext()` per node)
  - `apps/feed_reader/handler.py:292-294` (`raw = resp.read(max_bytes + 1)`, then `_decode_body`)
  - `requirements.txt` (no `defusedxml` / entity-expansion guard dependency)

## Problem

`execute_feed_reader` caps the **wire** bytes (`max_bytes` default 65 536, hard cap
262 144 at `:265,292`), then hands the decoded string straight to
`ET.fromstring`. There is no `DOCTYPE`/`ENTITY` rejection, no `defusedxml`, and
no cap on the **expanded** text. XML internal entities are still expanded by
ElementTree on this runtime. Measured locally:

```
wire document: 11 299 bytes  (10 000-char entity + 21 references)
ET.fromstring + joining the 21 title nodes: 210 000 chars in 0.001s
```

At the app's default cap the same trick with a ~60 KB entity referenced across
`max_items=20` items' title/summary/content nodes produces several MB of
resident strings; at the 262 144-byte hard cap it is proportionally larger.
`_text_of` calls `itertext()` again for every title/summary/date node
(`:227-239`), so the expanded text is materialized repeatedly. A
model-chosen/fetched feed can therefore turn a small capped download into a
multi-MB allocation and a stalled turn, defeating the advertised byte cap.

This is a parse-layer bug, not a network-layer one: issues #174 (DNS rebinding),
#190 (DNS timeout) and #208 (redirect body/timeout) all cover the fetch, none
cover `ET.fromstring`.

## Why it matters (vision link)

VISION.md:26-27 promises "network calls capped, timeouts enforced" and VISION.md:31
names "unbounded fetch" as the security lens; the byte cap is meaningless if
expansion after decode is unbounded. VISION.md:22-23 requires a human to be able
to step through the simulator — a multi-MB parse stalls that rehearsal.

## Suggested fix

Keep the fix app-local in `apps/feed_reader/handler.py` (no core edit, no new
dependency needed): before `parse_feed`, reject any decoded body containing a
`DOCTYPE`/`ENTITY` declaration with an observable `{"success": false, "error": ...}`
result; add a hard cap on total expanded characters (sum of the strings returned
by `_text_of` for processed nodes) and set `truncated` when the cap is hit, so
even entity-free large feeds are bounded. Add one simulator observation using a
tiny entity-expansion feed and read the resulting context to confirm the rejection
and that the turn stays responsive.

## Builder notes

