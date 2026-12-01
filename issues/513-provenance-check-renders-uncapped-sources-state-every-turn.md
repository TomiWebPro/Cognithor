# [P2] `provenance_check` renders model-supplied `sources_state` fields verbatim every turn (~2k tokens)

- Status: done
- Area: waste
- Found: 2026-11-28 by cognithor-audit (run #issue-finder-2026-11-28)
- App/core paths:
  - `apps/provenance_check/handler.py:451` — `state = params.get("sources_state") if isinstance(params.get("sources_state"), dict) else {}` — the renderer reads the dict straight from `params` with no cap.
  - `apps/provenance_check/handler.py:488-492` (`g.get('claim', '')`), `:496-500` (`e.get('claim')` / `e.get('origin')` / `e.get('reason')`), `:505-506` (`u.get('id')` / `u.get('reason')`), `:510-512` (`vp.get('name')`), `:515` (`res['diversity_hint']`) — every state-derived string is formatted verbatim.
  - `apps/provenance_check/handler.py:469` + `apps/_lib/interface.py:24-28` — `build_interface()` emits `Error: {result['error']}` via uncapped `error_line()`, and `last_error` came from the same uncapped `state` (`:453`).
  - `apps/provenance_check/handler.py:525` — the only guard is `truncate_lines(rendered, max_lines=_INTERFACE_LINES)`; `apps/_lib/output.py:19-28` keeps `max_chars=8000` by default, so one long line is kept to ~8,000 chars (~2,000 tokens) rather than trimmed.
  - `apps/provenance_check/handler.py:344,358,392-410` — the execute path *does* cap the same fields (`_cap(..., _CLAIM_CAP/_ID_CAP/max_chars)`) before storing them in `_state` (`:424-432`); only the render path bypasses that cap.
  - `apps/provenance_check/manifest.py:19` — `sources_state` is a declared parameter ("seed/transplant of the last source graph; wins over tab state when supplied"), so a model can supply a dict in an `open` command with no execute-time capping (`handler.py:580-586`).
  - `apps/provenance_check/handler.py:571-572` — `generate_interface()` calls the uncapped renderer directly.

## Problem

`generate_provenance_check_interface()` trusts `params["sources_state"]` and
interpolates its strings into the tab interface without applying the caps that
`execute_provenance_check()` applies to the identical fields:

```python
# handler.py:488-492
f"    - {g.get('claim', '')}: {g.get('sources', 0)} sources / "
f"{g.get('independent_roots', 0)} roots "
f"echo_factor={g.get('echo_factor', 0)} flag={g.get('flag', '')}"
```

Because `sources_state` may be supplied at `open` time (manifest `:19`), a
single 20,000-char `groups[].claim`, `echoes[].origin`, `unresolved[].id`,
`verdict_params.name`, `diversity_hint` or `last_error` survives all the way to
the rendered interface. The final `truncate_lines()` caps *lines* and total
chars (8,000 default), not individual fields, so the result is one ~8,000-char
line — roughly 2,000 cl100k tokens — re-paid on **every** context rebuild for
as long as the tab is open. A normal `analyze` execute (`:344,358,392-410`)
caps those same fields to 240–300 chars, so the bloat is reachable only via
the un-executed/open-with-state path, which is exactly the path a composing
app or a model handoff uses to transplant a graph.

Measured against the real renderer with one 20k-char state value:
`groups[].claim` → 8,070 rendered chars (7,875-char longest line, ~2,038
tokens/turn); `echoes[].origin` → ~2,040 tokens/turn; `unresolved[].id` →
~2,041 tokens/turn; `last_error` → ~2,038 tokens/turn.

## Why it matters (vision link)

`VISION.md:24-25`: "context is rebuilt every turn, so every wasted token in
`generate_interface()` is paid on EVERY turn. Bloat is the enemy."
`VISION.md:33` names "verbose interfaces, untruncated listings, duplicate
context" as the first waste lens. `VISION.md:22-23` requires a human to step
into the agent's shoes through the simulator — that human sees the same wall of
text and pays the same tokens. The fix is app-local, so `VISION.md:12-15`
("growth is extension-only") still holds.

## Suggested fix

One app-local session; no core edit:

1. In `generate_provenance_check_interface()`, route every state-derived string
   through `apps._lib.output.truncate_text(..., max_chars=200)` (or the local
   `_cap` at `:82-88`, which already collapses whitespace and adds no raw
   line breaks) **before** formatting: `claim`, `origin`, `reason`, `id`,
   `verdict_params.name`, `diversity_hint`, and `last_error` (via a locally
   capped error line instead of shared uncapped `error_line()`).
2. Pass an explicit `max_chars` to the final `truncate_lines()` at `:525` so a
   long result line cannot repeat the same single-field bypass.
3. Keep the full `sources_state` dict in tab params — `execute()` must still
   receive the untruncated graph; only the *rendered preview* is capped.
4. Observe, don't assert: via `python -m cli_service.server -s` open a
   `provenance_check` tab with a `sources_state` containing a >200-char claim
   and read the rebuilt context — expect a short preview + visible truncation
   marker and no ~8k-char line; then run a normal `analyze` execute and confirm
   its result/state is unchanged. Run `python3 tests/sim_observe.py` and read
   the full output.

Non-duplication: `provenance_check` appears in no open-issue title. The only
issues naming it (#121, #142, #143, #163, #201, #270, #287, #312, #382) are
shared-helper / tab-state-plumbing requests, not renderer bloat. The
uncapped-request-echo family uses explicit disjoint app sets (#274, #295,
#390, #416, #470, #473, #494, #496, #500, #511) and names none of these state
fields; #364 is a security finding about forged `http_api`/`memory_search`
execute results, not a per-turn render-cost finding.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
