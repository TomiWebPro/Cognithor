# [P2] Capped-JSON handoff serializer duplicated (and already drifted) across six apps

- Status: done
- Area: leverage
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/claim_audit/handler.py:33,84-86` — canonical `_handoff`, budget `_HANDOFF = 900`
  - `apps/evidence_synth/handler.py:22,86-88` — byte-identical, 900
  - `apps/research_loop/handler.py:25,113-115` — byte-identical, 900
  - `apps/source_dedup/handler.py:45,205-209` — same body, 900
  - `apps/source_appraisal/handler.py:45,239-243` — same body but budget `_HANDOFF_CHARS = 1400` (already drifted)
  - `apps/query_reformer/handler.py:36-37,273-280` — same body with a second hard clamp `_HANDOFF_CHARS_HARD = 1600`
  - `apps/_lib/output.py` — has `truncate_text` but no JSON-dump-then-cap wrapper

## Problem
Six handlers carry the same helper that serializes a cross-app affordance payload as JSON, caps it to a character budget with no truncation marker, and returns a truncation flag:

```python
def _handoff(obj):
    out, tr, _ = truncate_text(json.dumps(obj, ensure_ascii=False),
                               max_chars=_HANDOFF, marker="")
    return out, bool(tr)
```

The copies have already drifted in budget: four use 900, `source_appraisal` uses 1400, and `query_reformer` adds a separate 1600-char hard clamp inside the function. Because the budgets are hand-maintained, rendered handoff payloads are inconsistent across apps and can exceed intended caps.

This is a different transform from the already-done helper issues: #158's `json_line` uses compact `separators=(",", ":")`, a `"..."` marker, and returns text only (six disjoint apps); #122's helper coerces a JSON *string* into a dict/list. Neither returns `(text, truncated)` with `marker=""` for a payload object, and no existing issue requests this shape.

## Why it matters (vision link)
VISION.md:34 — "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement." VISION.md:25 — bloat is paid every turn; six hand-maintained caps on per-render payloads are exactly the drift a shared helper prevents.

## Suggested fix
Gate (sole editor of `apps/_lib/`) adds `capped_json(obj, max_chars, *, marker="", hard_cap=None) -> (str, bool)` to `apps/_lib/output.py`, wrapping the existing `truncate_text` with `json.dumps(obj, ensure_ascii=False)` and an optional second clamp. Then migrate the six carriers above to import it, delete the local copies, and keep each app's current budget configurable (900/1400 and query_reformer's 1600 hard cap) so rendered output stays byte-for-byte identical. Observe one smoke per migrated app that its capped JSON payload renders and its truncation flag behaves as before. No core edits needed.

## Builder notes
Fixed on `build/test` (commit `fix: 206-shared-capped-json-handoff-helper`). No `apps/_lib/` edit (gate owns it) and no core / README / BATCH-QUEUE / queues edit — per COORDINATION.md hard rule 2 this run appended a new gate request in `proposals/_lib-requests.md` for `apps/_lib/output.py::capped_json(obj, max_chars, *, marker="", hard_cap=None) -> (text, truncated)`, distinct from #158 `json_line` and #122's JSON-string coercion. All six carriers (`claim_audit`, `evidence_synth`, `research_loop`, `source_dedup`, `source_appraisal`, `query_reformer`) now carry the same `#206` stand-in marker so gate can swap each block for one import. Local bodies were normalized to the canonical one-line `truncate_text` form; signatures, budgets and return shapes are preserved exactly (900/900/900/900/1400, plus `query_reformer`'s 1600 hard clamp) — no rendered payload changes. All six files pass `py_compile`; `python3 tests/sim_observe.py` exit 0; `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new failures. Gate still lands the shared helper and migrates the marked imports.

