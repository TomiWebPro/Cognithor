# [P2] Four apps reimplement the same `... (N more lines truncated)` interface line-cap; no shared helper covers this marker

- Status: done
- Area: leverage
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/cron_job/handler.py:325-329` (constant `:35`)
  - `apps/memory_search/handler.py:153-157` (constant `:27`)
  - `apps/notify/handler.py:513-517` (constant `:46`)
  - `apps/reminder/handler.py:360-364` (constant `:33`)
  - `issues/105-shared-cap-lines-helper.md` (done) — adds `apps/_lib/output.py::cap_lines(lines, limit)` with a hardcoded `... (N more lines **omitted**)` marker for four *different* net apps (`feed_reader`, `html_to_text`, `http_api`, `source_notebook`)
  - `issues/263-shared-interface-truncated-marker-helper.md` (open) — covers a different marker, `... (interface truncated to keep the tab compact)`, in eleven other apps

## Problem

Four apps carry a byte-identical four-line tail in their interface renderer:

```python
# apps/cron_job/handler.py:325-329 — identical in memory_search:153, notify:513, reminder:360
if len(lines) > _MAX_INTERFACE_LINES:
    lines = lines[:_MAX_INTERFACE_LINES - 1] + [
        f"  ... ({len(lines) - _MAX_INTERFACE_LINES + 1} more lines truncated)"
    ]
return join_lines(lines)
```

All four declare `_MAX_INTERFACE_LINES = 50` and inline the same
`more lines truncated` marker. This is a list-in/list-out line cap that neither
existing helper can serve without changing human-visible text:

- #105's `cap_lines(lines, limit)` (shipped, `done`) hardcodes the marker
  `... (N more lines omitted)` — different wording.
- #263's `finalize_interface`-style wrapper appends
  `... (interface truncated to keep the tab compact)` — different wording and
  a different trigger (`was_truncated`).

So the natural shared helper for these four does not exist, and each app keeps
its own copy of the cap logic. Per VISION.md:25 this is the exact cost centre
re-paid every turn: the renderer runs on each context rebuild. The copies are
currently in sync, but #263 already shows this family drifting once when the
marker is edited in only some apps — the same risk applies here.

This is not a duplicate of #105 (different apps + different marker, and it is
`done`), #263 (different marker and trigger), #245/#142/#012 (field/text
truncation, not a list line cap), or #434 (a `notify`-only *waste* observation
of the outbox replay — it quotes the marker in passing but requests no helper).
A grep of all 562 issues for `more lines truncated` returns only #434's
observation; no issue or proposal requests a shared helper for this marker.

## Why it matters (vision link)

VISION.md:34 — "Leverage: missing shared helpers in `apps/_lib/` that N apps
reimplement." COORDINATION.md:24 — gate is the sole editor of `apps/_lib/`, so
the extraction must be requested and shipped by gate, not by a build dept.
Keeping the marker parameterized preserves each app's human-visible output, so
the migration is behavior-neutral and honors extension-only growth
(VISION.md:12-15) with no frozen-core edit.

## Suggested fix

One gate-owned session, no core edit:

1. Extend `apps/_lib/output.py`'s list line-cap helper (the #105 `cap_lines`)
   to accept an optional marker parameter, e.g.
   `cap_lines(lines, limit=50, marker="... (N more lines omitted)")`, keeping
   the existing default and four #105 callers byte-identical in output.
2. Migrate the four apps above to import and call it with
   `marker="... (N more lines truncated)"` and their existing
   `_MAX_INTERFACE_LINES` limit; delete the four local blocks. Do **not** change
   the rendered marker text, the `join_lines(lines)` tail, caps, or
   `config_schema`. Leave the #263 marker family untouched.
3. Verify by observation, not assertion (agent.md testing rule 1): in
   `python -m cli_service.server -s`, drive each of the four apps with more
   than 50 interface lines and READ the rebuilt context — confirm the
   `... (N more lines truncated)` line is unchanged from before and the four
   #105 apps still render `... (N more lines omitted)`.

## Builder notes
Verified on main 2026-12-02: fix present + targeted smokes green.
