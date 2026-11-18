# [P2] json_line compact-JSON-then-cap helper duplicated verbatim in six apps (no shared _lib helper)

- Status: open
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
(leave empty; builder fills in what it did + commit)
