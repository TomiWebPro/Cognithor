# [P2] temporal_audit `Next:` refresh sketch is capped into invalid JSON at both ends of the `max_chars` range

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/temporal_audit/handler.py:164-172` — `_refresh_sketch` builds
    `raw = json.dumps({"op": "add_query", "query": query})` and caps the whole
    string with `truncate_text(raw, max_chars=max_chars, marker="")`
  - `apps/temporal_audit/handler.py:580-581` — the interface prints that string
    as `Next:` and caps it a *second* time at a hard-coded 400 chars, again
    with `marker=""`
  - `apps/temporal_audit/handler.py:24`, `:45` — `max_chars` default 300,
    hard max 1000, exposed in `config_schema` (`manifest.py:45`) as range 1-1000
  - `apps/_lib/output.py:7-16` — `truncate_text` appends
    ` (N more chars)` even when `marker=""`, so the suffix lands outside an
    unterminated JSON string
  - Contrast: `issues/382` (source_dedup `Next:`), `issues/404`
    (generality_audit handoff), `issues/405` (search_pool `Rank:`) are the same
    class on other apps; `issues/240` (done) covers tab-authoritative *state*
    JSON and names `temporal_audit:670` as the correct object-storage pattern.
    None names this app's refresh handoff. `issues/261` covers dead
    `query_planner` app ids in handoffs, not this truncation.

## Problem

The app's headline deliverable is a "ready-to-paste query_planner refresh
sketch" (`manifest.py:38`). It is serialized as one JSON string and capped as
plain text twice — once at the configurable `max_chars`, once at a fixed 400
chars in the tab:

```python
# apps/temporal_audit/handler.py:170-171
raw = json.dumps({"op": "add_query", "query": query}, ensure_ascii=False)
out, tr, _total = truncate_text(raw, max_chars=max_chars, marker="")
# apps/temporal_audit/handler.py:581
lines.append("  Next: " + _cap(res["refresh_params"], 400))
```

Measured on this checkout with the real handler and `cl100k_base`:

| Scenario | `refresh_params` (execute result) | `Next:` payload (tab) | Result |
|---|---|---|---|
| Defaults, short claim | 70 chars, parses | 30 tok, parses | fine |
| `max_chars=80` | 96 chars, **invalid** | 40 tok, **invalid** | `Unterminated string` |
| `max_chars=1000`, 8 long keywords | 844 chars, parses | 417 chars / **201 tok, invalid** | second cap cuts mid-string |

At `max_chars=80` the emitted value is
`{"op": "add_query", "query": "currently nnn… (65 more chars)` and
`json.loads()` raises `Unterminated string`. At `max_chars=1000` the execute
result is valid but the tab's copy is cut at 400 chars and fails the same way.
Both values are inside the documented 1-1000 setting range, so an admin
choosing a terse or roomy tab breaks the handoff. The broken line is rendered
by `generate_interface()` on every context rebuild and cannot be pasted into a
live app; a compact pointer to the already-valid one-shot result would cost 21
tok instead of 201 (**-180 tok/turn** in the measured high-cap case).

## Why it matters (vision link)

`VISION.md:24-25`: every tab line is paid on EVERY turn, so a broken 201-tok
`Next:` line is recurring waste. `VISION.md:22-23`: a human stepping into the
agent's shoes cannot replay an unparseable handoff in the simulator. This is
an app-local output defect; no core or `apps/_lib/` change is required.

## Suggested fix

One session, app-shaped:

1. In `apps/temporal_audit/handler.py:164-172`, make the sketch JSON-aware:
   include only whole keywords that fit `max_chars`, reserving the closing
   `"}`, so `json.loads(refresh_params)` always succeeds across 1-1000 (an
   empty/short sketch is preferable to a broken one).
2. In `handler.py:580-581`, stop emitting `_cap(refresh_params, 400)`. Render
   a short, valid pointer from the structured result, e.g.
   `  Next: query_planner add_query — full ready-to-paste sketch in
   execute_result.refresh_params.` (21 tok). Do not add a tab line.
3. Do **not** change `execute()`, `_update_tabs`, state handling, caps,
   `config_schema`, error strings or `_EMPTY_HINT`; the full handoff stays
   exactly where it is already one-shot.
4. Verify by observation in `python -m cli_service.server -s`: set
   `max_chars` to 80 and to 1000, execute a stale claim in each, confirm the
   rebuilt tab's `Next:` payload is either valid JSON or plain prose while
   `execute_result.refresh_params` still parses. Run
   `python3 -m pytest tests/test_apps_temporal_audit.py -q`.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
