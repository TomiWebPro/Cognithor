# [P1] source_appraisal `add_doc` → `appraise` crashes with KeyError: 'doc_id'

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-app-audit-b (relay node B, source_appraisal review)
- App/core paths:
  - `apps/source_appraisal/manifest.py:16,18` — `op` enum advertises
    `appraise|add_doc|list_docs|get|clear`; `appraise` "scores docs_json **or the
    cached registry**", `doc_id` is "for add_doc/get/clear"
  - `apps/source_appraisal/handler.py:492-497` — `add_doc` stores each cached doc
    as `{text, title, url, org}` with **no `doc_id` key**
  - `apps/source_appraisal/handler.py:353` — `_collect_docs` registry path returns
    only `state["docs"].values()`, dropping the registry key
  - `apps/source_appraisal/handler.py:295` — `_appraise_doc` does
    `doc["doc_id"]` → `KeyError` on the cached doc dict
  - `apps/source_appraisal/handler.py:366,522,644` — no local guard between the
    registry path and `_appraise_doc`
  - `tests/test_apps_source_appraisal.py:49-95` — only inline `docs_json` and
    malformed-JSON cases; the cached-registry path is never exercised

## Problem
The app's only multi-turn path is dead. Reproduced on this revision by driving
the real handler (`SourceAppraisalHandler.execute`) through 12 successful
`add_doc` calls (each caching a 5,800-char doc with `doc_id`, `url`, `org`) and
then one `appraise` with no `docs_json`:

```
File "apps/source_appraisal/handler.py", line 644, in execute
    result = execute_source_appraisal(params, config=config, state=state)
File "apps/source_appraisal/handler.py", line 522, in execute_source_appraisal
    return _execute_appraise(params, config, state, caps, promo_threshold)
File "apps/source_appraisal/handler.py", line 366, in _execute_appraise
    rows = [_appraise_doc(doc, caps, promo_threshold) for doc in docs]
File "apps/source_appraisal/handler.py", line 295, in _appraise_doc
    "doc_id": _cap(doc["doc_id"], _ID_CAP),
KeyError: 'doc_id'
```

Root cause: `docs[doc_id] = {"text": ..., "title": ..., "url": ..., "org": ...}`
at `:492-497` omits `doc_id`, and `:353` iterates `.values()` instead of
`.items()`. `get` and `list_docs` work because they use the registry *key*;
only `appraise` reads the value's missing field.

`add_doc` itself succeeds and reports `doc_count=12`, so the agent reasonably
calls `appraise` next turn — and gets no structured `error` field. Core #047 is
done, so the harness now converts the unhandled exception into
`{"success": false, "error": "handler exception: KeyError: 'doc_id'"}`; the
turn survives but the agent cannot tell what to fix, and the tab keeps 12 docs
(up to ~778 tok of echoed `state_json` per `add_doc` result) that can never be
scored.

## Why it matters (vision link)
`VISION.md:19-21` promises single-purpose apps composed into multi-step loops;
`audits/README.md:12-14` names state the agent must re-paste every turn as a
core anti-pattern. With the cached path broken, the only working appraise
input is inline `docs_json` (`:315-338`), which by construction never caches
into `state["docs"]` — so a research loop must re-paste every document on every
turn, defeating the tab-authoritative design at `:10-13`. `VISION.md:32` drift
lens: the manifest advertises a mode the handler cannot execute.

## Suggested fix
App-shaped, one session, no core or `apps/_lib/` change:

1. Add `"doc_id": doc_id` to the cached value in `add_doc`
   (`apps/source_appraisal/handler.py:492-497`). Alternatively (or defensively
   as well), in `_collect_docs:353` rebuild each row with the registry key:
   `cached = [dict(v, doc_id=k) for k, v in list((state.get("docs") or {}).items())[:max_docs]]`.
   This preserves all existing shapes for inline `docs_json` and single `text`.
2. Add one smoke to `tests/test_apps_source_appraisal.py`: `add_doc` a doc,
   then execute `op="appraise"` with no `docs_json`, assert `success is True`,
   `doc_count == 1`, `results[0]["doc_id"] == <the id>`, then `get` returns the
   cached appraisal.
3. Optionally make the inline `docs_json` path cache its docs too, so a tab
   opened with inline docs can be re-appraised next turn without a re-paste.

Verify with `python3 -m pytest tests/test_apps_source_appraisal.py -q` and a
simulator observe of `add_doc` → `appraise` → `get` on one labeled tab.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.
(leave empty; builder fills in what it did + commit)
