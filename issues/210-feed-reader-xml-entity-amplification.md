# [P1] feed_reader parses model-chosen XML with ET.fromstring — byte cap defeated by entity expansion

- Status: done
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

Fixed on `build/test` in one commit: `fix: 210 reject XML DOCTYPE/ENTITY in feed_reader`.
App-local only — no `core/`, `sim_agent_service/`, `apps/_lib/`, `api_service/`,
`endpoint/`, `README.md`, `BATCH-QUEUE.md` or `queues/` edit; no new dependency
(no `defusedxml`), per the suggested app-local fix.

- `parse_feed` now rejects any decoded body containing a `DOCTYPE`/`ENTITY`
  declaration (case-insensitive regex on the decoded text) **before**
  `ET.fromstring` can expand it, returning an observable error. `execute_feed_reader`
  performs the same check immediately after decode so the parser and the huge
  strings are never built; the result is `{"success": false, "ok": false,
  "error": "XML DOCTYPE/ENTITY declarations are not allowed", ...}` with an
  honest `past_action_summary`. A declaration embedded in a fetched body is
  therefore visible to the human/simulator as a clean failure, not a stall.
- Added a parse-wide character budget (`_MAX_EXPANDED_CHARS = 65536`) threaded
  through `_text_of` / `_child_text` / `_item_link`: every `itertext()` walk
  stops at the remaining budget, marks `budget["truncated"]`, and the final
  result sets `truncated = true`. So even an entity-free giant feed cannot
  materialize more than the cap across all processed nodes. Normal feeds keep
  their exact previous result shapes and per-field caps.

Observation (observe, don't assert): added a #210 block to
`tests/sim_observe.py` that serves a tiny 200-byte internal entity referenced
12x from loopback, opens a `feed_reader` tab as a fresh agent (allowlisted
loopback), executes, and reads the rebuilt context. Observed:
`open=opened success=False error='XML DOCTYPE/ENTITY declarations are not allowed'`
and `[HARNESS] Feed reader failed: XML DOCTYPE/ENTITY declarations are not allowed`
in `__past_actions__` / the tab, with `OBSERVE SESSION COMPLETE` still reached.
Direct helper observation: entity feed returns the error dict; a normal RSS
feed parses unchanged (`title='ok'`, one item, `truncated=False`); a 128 KB
title yields `title_len=200, truncated=True`.

Required verification:
- `python3 tests/sim_observe.py` → EXIT=0 (baseline EXIT=0); #210 block
  observed above; `OBSERVE SESSION COMPLETE` present.
- `python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
  → 22 passed (baseline 22 passed) — no new failures.

Code fix, observation and this status flip are one commit on `build/test`.

