# [P2] research_loop interface computes a full next-call handoff JSON every rebuild, then throws it away

- Status: done
- Area: waste
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/research_loop/handler.py:804` — `action, _params = _decide(state) if state else ("fetch", "")` — `_params` is bound and never read
  - `apps/research_loop/handler.py:806` — `request = [f"  Mode: {mode}", f"  Next: {action}"]` — only the tiny action label is rendered
  - `apps/research_loop/handler.py:240-264` — `_decide(state)`; every branch builds a ready-to-paste handoff via `_handoff()` at `:245,249,252,255,260,262,264`
  - `apps/research_loop/handler.py:248` — walks all `state["batches"]` to take `[-3:]`
  - `apps/research_loop/handler.py:255` — builds a dict for every entry in `state["queue"]` before handing it off
  - `apps/research_loop/handler.py:116-118` — `_handoff()` does `truncate_text(json.dumps(obj, ...), max_chars=900, marker="")` — full serialization happens before the cap
  - `apps/research_loop/handler.py:762,780` — contrast: `execute()` calls `_decide(state)` and genuinely consumes `params`
  - `apps/research_loop/handler.py:797-839` / `:837-839` — interface renderer, called on every context build
  - `core/app/app_manager.py:1136,1144` — per-build interface cache clear + `refresh_interfaces()`; `core/agent/runner.py:139,224` — production builds context twice per turn

## Problem

The interface renderer asks the shared stop/go/fetch classifier for both halves of its result and discards the expensive half:

```python
# apps/research_loop/handler.py:804-806
action, _params = _decide(state) if state else ("fetch", "")
...
request = [f"  Mode: {mode}", f"  Next: {action}"]   # only `action` is displayed
```

`_decide()` is deliberately the single classifier shared by all modes, so each branch eagerly constructs a handoff payload through `_handoff()` (`:116-118`), which runs `json.dumps()` on the whole object before capping it to 900 chars. Two branches also materialize unbounded collections first: `:248` scans every `batches` row to slice the last three, and `:255` builds a dict for every `queue` entry, then serializes the entire list.

None of that output reaches the model — the interface prints only `Next: fetch` / `Next: stop`. Because `research_loop` is a normal (non-`__`) app tab, the per-build cache clear at `app_manager.py:1136` re-runs this on every `get_agent_context()`, and production builds context twice per turn (`runner.py:139,224`): up to ~6 full `json.dumps()` calls plus two full-collection walks per turn, growing as `batches`/`queue` accumulate during the research loop. `_decide()` is pure — no state mutation — so the discarded work is behavior-neutral to remove.

This is distinct from the filed `research_loop` issues: `#538` caps the *rendered* `Mode:`/`Trend:` line widths (`:803,810`) and never touches `:804` or the discarded return; `#398` concerns manifest param declarations, not the renderer; `#240/#382/#404/#405/#407/#512/#516` concern truncated-invalid-JSON handoffs, not a computed-then-dropped value. No open issue names `handler.py:804` or `_handoff()` being called from `generate_interface()`.

## Why it matters (vision link)

`VISION.md:24-25` — "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." `VISION.md:27` — "Lean and fast." `VISION.md:33` — "Waste: verbose interfaces, untruncated listings, duplicate context." The work scales with accumulated loop state and is invisible in the simulator's rendered context, so a human stepping into the agent's shoes cannot see why the turn is slow. The fix is app-local, honoring extension-only growth (`VISION.md:12-15`) — no frozen-core edit.

## Suggested fix

App-local, `apps/research_loop/handler.py` only:

1. Add an action-only fast path for the classifier, e.g. `_decide_action(state)` returning just `"stop"|"pivot"|"fetch"` with the same branch order and predicates as `_decide()` (`sufficient` → stop; `saturated`/`exhausted` → pivot; `queue`/`fetch_slots`/`next_query`/`subquestions` → fetch; else stop). Alternatively give `_decide(state, *, with_params=True)` a `with_params=False` mode that skips every `_handoff()` call and the `batches`/`queue` walks.
2. Change `:804` to call the action-only path, preserving the rendered `Next: <action>` text and the `("fetch", "")` fallback for empty state. Keep full `_decide(state)` for `execute()` at `:762`/`:780`, which needs the params.
3. Verify by observation, not assertion (agent.md testing rule 1): in `python -m cli_service.server -s`, open a `research_loop` tab, seed a large `batches`/`queue` state, advance several turns and READ the rebuilt context — the `Mode:`/`Next:` lines must be byte-identical to before. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

