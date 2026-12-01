# [P2] memory_search's label/searchable-text shape is hard-coded in frozen core (`get_memory_tiers`); app ids shown in tabs are not searchable

- Status: done
- Area: vision
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `core/app/app_manager.py:284-333` — `AppHandlerContext.get_memory_tiers()`; `:291` documents its `(label, searchable_text, created_at)` tuple as "the exact shape the app's search loop already consumes". Notes (`:301-310`) hard-code the `"untitled"` fallback and `f"{title}\n{content}"` composition; diary (`:313-318`) hard-codes date/content; past actions (`:321-333`) hard-code the newest-first reversal, the `ROLE [app_id]` label and `f"{summary}\n{content}"` searchable text.
  - `core/app/app_manager.py:329-330` — the concrete defect: `app_id` is appended to the *label* but never to the *searchable text*:
    ```python
    (f"{str(r.role or '').upper()}" + (f" [{r.app_id}]" if r.app_id else ""),
     f"{r.summary or ''}\n{r.content or ''}",
     str(r.created_at or ""))
    ```
  - `apps/memory_search/handler.py:88-90` — the only consumer; it searches `text.lower()` and requires every query term to appear there, so the label's `app_id` can never match.
  - `core/past_action/past_actions.py:214-219` — the `__past_actions__` renderer shows the same app id as a role-label suffix, so a human can see it in one tab but not search it in another.
  - `sim_agent_service/simulator.py:695` and `core/agent/runner.py:841-866, 924-1035` — execute outcomes are recorded with `app_id=app_id`, so real past actions carry the value the search cannot see.

## Problem

`get_memory_tiers` is not a generic service delegate: it bakes app-specific presentation decisions into frozen core. The sharpest consequence is that a past action's `app_id` is rendered but not searchable:

1. In the simulator, execute a command through a real app (e.g. `fetch_url`) and look at `__past_actions__` — the row reads `HARNESS [fetch_url]: ...` (`past_actions.py:219`).
2. Run `memory_search` with the query `fetch_url`. `get_memory_tiers("past_actions")` (`app_manager.py:329-330`) returns `("ASSISTANT [fetch_url]", "<summary>\n<content>", <ts>)`, and `memory_search` only lowercases and searches the second element (`handler.py:89-90`). `fetch_url` is absent from it, so the search returns zero past-action matches for a string the human just saw.

Two secondary inconsistencies have the same root: the label role is `ASSISTANT` here but `HARNESS` in the `__past_actions__` tab (`past_actions.py:210-213`), and the `"untitled"` fallback, `title\ncontent` composition and newest-first reversal are all ranking/presentation policy owned by the app, not by a core service accessor.

Extension-only is inverted: any app-level improvement to its own ranking input — index `app_id`, include `created_at` in notes' searchable text, change the role label, change the legacy ordering — requires a fix/gate edit to `core/app/app_manager.py`, which builders may not touch (`COORDINATION.md:23`). That is exactly the vision break `VISION.md:35-36` names.

## Why it matters (vision link)

`VISION.md:12-15` — "Growth is extension-only ... `core/` ... is frozen — if a capability seems to need a core change, the app design is wrong." `VISION.md:35-36` — "anything pulling logic into core that belongs in an app" is an auditor lens. `VISION.md:22-23` — "a human must always be able to step into the agent's shoes"; a world that displays `[fetch_url]` but cannot search it is not self-consistent under observation. `agent.md:29-33` binds testing to direct observation, which is how this mismatch was found. The fix keeps table names, expiry and sort policy in core (as #134 intended) and moves only presentation/ranking shaping into the app.

## Suggested fix

Frozen-core + app-shaped, two files, one session (route through fix/gate, not a dept builder, because `core/` is involved):

1. Make `get_memory_tiers` a thin generic delegate: return raw authoritative records (`role`, `app_id`, note `title`/`date`, `content`/`summary`, `created_at`) from the existing core services. Keep table names, expiry rules and base sort order in core; drop the `"untitled"` fallback, `title\ncontent` / `summary\ncontent` composition, the `ROLE [app_id]` formatting and the legacy newest-first reversal.
2. Move all shaping into `apps/memory_search/handler.py` next to `_snippet()` — a local `_label(tier, row)` and `_searchable_text(tier, row)`. Include `app_id` in past-action searchable text so displayed tags are searchable, and align the role label with the `__past_actions__` renderer so memory results name what the human sees. Preserve all other output byte-for-byte.
3. Do not change table access, expiry, service calls, topic sort policy, or any other app's use of the accessor (`grep -rn get_memory_tiers` finds only `memory_search`). Do not add core capability — this is a relocation of existing app policy.
4. Observe, don't assert: in `python -m cli_service.server -s` and `python3 tests/sim_observe.py`, drive an execute with a real app, read `__past_actions__`, then run `memory_search` with that app id as the query and confirm it now matches; confirm note/diary labels and result counts are unchanged. Read the full output.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.
