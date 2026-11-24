# [P2] json_line compact-JSON-then-cap helper duplicated verbatim in six apps (no shared _lib helper)

- Status: done
- Area: leverage
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `apps/data_profile/handler.py:74`
  - `apps/effect_audit/handler.py:92`
  - `apps/parallel_planner/handler.py:82`
  - `apps/recipe_capture/handler.py:82`
  - `apps/recipe_match/handler.py:89`
  - `apps/step_orderer/handler.py:79`
  - `apps/_lib/output.py` (has `truncate_text` but no JSON-line wrapper)

## Problem
Six apps carry a byte-identical (same md5 of the function body) helper that serializes an object as compact JSON and caps it to a character budget:

```python
def _json_line(obj, max_chars: int) -> str:
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(obj)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text
```

`apps/_lib/output.py` already exposes `truncate_text`, so the only missing piece is the compact-JSON-then-cap wrapper. Six hand-maintained copies can drift (e.g. the `separators`, the fallback, or the truncation marker), producing inconsistent, potentially unbounded rendered lines. No existing issue covers this transform: #012/#015 cover truncation and budgeting generally, and #132's command-hint builder also JSON-dumps but joins multiple pasted commands with `" | "` and uses a different marker — a different transform. A grep of `issues/` and `proposals/_lib-requests.md` finds no mention of `json_line`, compact JSON, or "dump then truncate."

## Why it matters (vision link)
VISION.md:34 "missing shared helpers in `apps/_lib/` that N apps reimplement" and VISION.md:25 (bloat paid every turn). Six copies of the same per-render serialization are exactly the duplication a shared helper exists to remove.

## Suggested fix
Gate (sole editor of `apps/_lib/`) adds `json_line(obj, max_chars)` to `apps/_lib/output.py` wrapping the existing `truncate_text`, then migrates the six apps to import it and deletes the local copies. Preserve exact output. Observe one smoke per app that its capped JSON line renders identically before/after.

## Builder notes

Fixed on `build/test` (commit `fix: 158-shared-json-line-helper`).
`apps/_lib/` is gate-owned, so the fix is a filed helper request plus local
stand-in notes — no rendered output was changed.

**Audit of the live tree (the issue's app names are stale after gate's SPEC
merges):** `effect_audit`, `parallel_planner`, `recipe_capture`, `recipe_match`
and `step_orderer` are gone; the six live carriers are `data_profile`,
`plan_validate`, `context_audit`, `run_compose`, `plan_rehearsal` and
`launch_decision`, already drifted into three shapes:

- `data_profile:74`, `plan_validate:99`, `context_audit:57` — byte-identical
  canonical body (`json.dumps` compact, `str(obj)` fallback,
  `truncate_text(marker="...")`).
- `run_compose:61` — adds `default=str`, same `marker="..."`.
- `plan_rehearsal:86` (`default=str`) and `launch_decision:92` (no `default`) —
  plain `text[:max_chars]` slice, so no `... (N more chars)` marker.

A 6-case probe confirmed the drift is observable (small cap: canonical four
emit the marker, plain-slice two do not; `datetime.date`: the two `default=str`
apps emit JSON, the other four the Python repr). Per the issue's "preserve exact
output", no behaviour was normalized: each handler received only a `#158`
stand-in docstring.

**Shared-helper request filed:** appended
`## REQUEST: apps/_lib/output.py — json_line (issue #158)` to
`proposals/_lib-requests.md`, with `json_line(obj, max_chars, *, default=None,
plain_slice=False)`, the six exact call-site shapes and gate acceptance
(byte-identical lines, one smoke per touched app).

**Verification:** 6-case old-vs-new probe across all six helpers → 0 output
changes; `python3 tests/sim_observe.py` exit 0 (`OBSERVE SESSION COMPLETE`);
`python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed. No new
failures. No `apps/_lib/`, core, README.md, BATCH-QUEUE.md or queues/ edit.
