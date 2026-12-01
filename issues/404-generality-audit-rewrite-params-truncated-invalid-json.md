# [P2] generality_audit `rewrite_params` handoff is capped into invalid JSON when ≥5 claims are overgeneralized

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/generality_audit/handler.py:407-420` — `_audit` builds the
    `answer_draft` sketch and caps the whole serialized JSON with
    `_cap_ex(json.dumps(sketch, ensure_ascii=False), max_chars)` (default
    `max_chars=240`, :33)
  - `apps/generality_audit/handler.py:639-640` — the interface prints that
    string as the `Next:` line, so the agent pastes it directly
  - `apps/_lib/output.py:7-16` — `truncate_text(text, ..., marker="")` still
    appends ` (N more chars)`, landing inside the unterminated JSON string
  - `apps/generality_audit/handler.py:45-46` — `rows` render cap 12 / interface
    cap 50 lines; the full per-row `rewrite` (`:382`, `:400`) is already valid
    and capped per field, so only the aggregate sketch is broken
  - Contrast: `issues/382-source-dedup-next-handoff-truncated-invalid-json.md`
    is the same class on a different app's tab `_cap(focus, 360)`; `issues/240`
    covers tab-authoritative *state* JSON (done, other apps); neither names
    this app's `rewrite_params` handoff. Existing generality_audit issues
    (#121/#159/#196/#261/#270/#272/#291/#312/#327) are shared-helper or drift
    items, not this truncation.

## Problem

The app's headline deliverable is a "ready-to-paste `answer_draft` fix sketch"
(manifest output `rewrite_params`). It is built as one JSON string and then
hard-capped at `max_chars` (default 240):

```python
# apps/generality_audit/handler.py:407-420
sketch = {"app_id": "answer_draft", "action": {"op": "init",
          "title": "Scope-corrected claims",
          "claims": [{"text": r} for r in rewrites[:max_rows]]}}
rewrite_params, tr = _cap_ex(json.dumps(sketch, ensure_ascii=False), max_chars)
```

`_cap_ex` (`handler.py:130-136`) calls `truncate_text(..., marker="")`, which
still appends ` (N more chars)`. With enough rewrites the cap lands mid-string:

```
n=1: 143 chars, json.loads OK
n=2: 187 chars, json.loads OK
n=3: 231 chars, json.loads OK
n=5: 256 chars -> JSONDecodeError: Unterminated string
     ...tail: '"}, {"text": "many users like X2 (in sample)"}, {"text": " (299 more chars)'
n=10:257 chars -> JSONDecodeError: Unterminated string
```

Five overgeneralized claims is well inside the defaults (`max_claims=20`,
`max_rows=20`, `max_chars=240`), so this is the normal case for a moderately
dirty audit, not an edge case. The agent reads the `Next:` line in the tab
(`:639-640`) and pastes a string that `answer_draft` cannot parse. The result
does set `truncated=true`, but that does not make the payload pasteable.
Measured on this checkout with the real handler and `cl100k_base`: the
agent-visible execute result is 226 tok (n=1) / 590 tok (n=5); the broken
handoff itself is ~81 tok and is replayed on every turn via the tab.

## Why it matters (vision link)

`VISION.md:24-25`: every tab line is paid on every turn — a broken `Next:` is
paid repeatedly and cannot be followed. `VISION.md:22-23`: a human stepping
into the agent's shoes cannot replay an unparseable handoff in the simulator.
This is an app-local output defect; no core or `_lib/` change is required.

## Suggested fix

One session, app-shaped:

1. In `apps/generality_audit/handler.py:407-420`, make the sketch JSON-aware:
   include only as many rewrites as fit `max_chars` (serialize incrementally /
   stop at a claim boundary, reserving the closing `]}}`), so
   `json.loads(rewrite_params)` always succeeds. Keep all per-row rewrites in
   `rows[*].rewrite` (`:382`, `:400`) unchanged and valid.
2. Do not change `_EMPTY_HINT`, error strings, `config_schema`, state handling,
   `_update_tabs` or the interface template. The fix must not add any tab line.
3. Verify in `python -m cli_service.server -s`: audit 5 overgeneralized claims
   with defaults, confirm the `Next:` line round-trips through `json.loads` and
   pastes into a live `answer_draft` tab, and that `rows` still carries all
   five rewrites. Run `python3 -m pytest tests/test_apps_generality_audit.py -q`.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
