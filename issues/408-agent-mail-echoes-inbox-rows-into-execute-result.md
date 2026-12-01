# [P2] agent_mail echoes the full inbox listing into every execute result despite an authoritative tab

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-b (relay node B)
- App/core paths:
  - `apps/agent_mail/handler.py:366-374` — `execute()` writes the whole success result into the tab via `_update_tabs`, then returns that same result unchanged.
  - `apps/agent_mail/handler.py:164-177` — `done()` assembles `messages`, `message`, `task_params`, `reply_params` into every result.
  - `apps/agent_mail/handler.py:197,200` — `inbox`/`sent` fill `messages` with up to `max_rows` (default 20) summaries.
  - `apps/agent_mail/handler.py:265-267,331-334` — `read` fills `message` + both ready-to-paste sketches; all three are also rendered in the tab.
  - `audits/apps/agent_mail.md` — measured token comparison (this run).

## Problem

When a tab label is supplied, `execute()` stores the result in the tab and
returns the identical dict as the tool output:

```python
# apps/agent_mail/handler.py:366-374
if tab_label and result.get("success"):
    stored = {k: v for k, v in result.items() if not k.startswith("_")}
    result["_update_tabs"] = [{
        "app_id": _APP_ID, "tab_label": tab_label,
        "params": {"result": stored},
    }]
return result   # <- still carries all 20 message rows
```

`generate_agent_mail_interface()` then renders those same rows in the tab
(`:324-329`) plus the `Next:` handoffs (`:331-334`). Measured on a realistic
20-row inbox with `cl100k_base` (dossier-style `chars//4` in parentheses):

| Surface | cl100k | `//4` |
|---|---:|---:|
| Post-execute tab, 20 rows | 640 | 613 |
| Execute result JSON, 20 rows | 1666 | 1239 |
| Execute result after dropping the 4 duplicated fields | 55 | 44 |
| Saved per execute | **1611** | **1195** |

The agent is paid twice for the same listing: once as the execute tool output
(one-shot, but paid again on every step of a 5–10 step loop) and again as the
per-turn tab. The empty tab itself is only 35 tokens, so this result echo is
the dominant cost of the app. Peer apps already have app-local issues for the
same shape (#376 `recipe_book`, #396 `query_reformer`, #399 `source_compare`,
#400 `terminal`); `agent_mail` is not named in any open issue.

This is **not** #296 (which files the double `store.all()` load and the missing
global cap on the `__shared__` bucket), #261 (dead `task_board.add` handoff),
#281 (shared time helper), or #173 (clock reimplementation). It is only about
the duplicated result payload when a tab is present.

## Why it matters (vision link)

`VISION.md:24-25` — "context is rebuilt every turn, so every wasted token in
`generate_interface()` is paid on EVERY turn. Bloat is the enemy." `VISION.md:33`
— "Waste: verbose interfaces, untruncated listings, duplicate context." The
tab is the authoritative state surface; echoing its whole contents into the
execute result is duplicate context, exactly the pattern PLAN.md Phase 1
already applied to `answer`, `run_control` and `diagnose`.

## Suggested fix

App-shaped, one session, no core or `apps/_lib/` edit:

1. In `AgentMailHandler.execute` (`handler.py:366-374`), build `stored` as
   today and keep `_update_tabs` byte-identical. Then, **only** when
   `tab_label` is present, remove `messages`, `message`, `task_params` and
   `reply_params` from the dict returned to the agent, leaving `success`,
   `op`, `agent_id`, `id`, `thread`, `unread_count`, `truncated`, `error`,
   `past_action_summary` and `_update_tabs`. Tab-less/offline callers keep the
   full result unchanged.
2. Keep the rendered tab identical (no new interface prose). Verify by
   observation (`python -m cli_service.server -s` / `tests/sim_observe.py`):
   send, then `inbox` with a tab open — the tab still lists all rows and both
   `Next:` hints, while the execute output contains only the compact receipt.
3. Extend `tests/test_apps_agent_mail.py` with one assertion that the tab-open
   `inbox` result omits `messages` while the tab text still contains the
   subject.
4. Do not touch the `past_action_summary` string or the shared store; those
   are separate concerns.

## Builder notes
pop messages/message/task_params/reply_params from labeled-tab result; verified via simulator dispatch. batch-e1 65668e6.

