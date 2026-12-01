# [P2] cron_job list/check results echo full job messages twice via `_update_tabs`

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-a (app audit relay)
- App/core paths:
  - `apps/cron_job/handler.py:100-110` — `_job_summary()` copies the full `message` (up to 2,000 chars, `:37`) into every `jobs[]` row
  - `apps/cron_job/handler.py:224`, `:263-271` — `check` and `list` put that list in the execute result
  - `apps/cron_job/handler.py:346-352` — `_update_tabs` embeds the whole result again as `params.result`, so the job list and messages are duplicated in the agent-visible result
  - `apps/cron_job/handler.py:304-310`, `:325-328` — the rendered tab uses only id/name/interval/next/runs and caps at 50 lines; it never shows `jobs[].message`
  - `apps/cron_job/manifest.py:71-95` — `max_jobs` allows up to 200 stored jobs

## Problem

`cron_job.list` and `cron_job.check` return a `jobs[]` list whose rows carry the
full stored message, even though neither the tab renderer nor the past-action
summary reads it. `execute()` then re-embeds the entire result in the
`_update_tabs` payload, which is part of the same command result the agent
receives, so every message is serialized twice:

```python
# apps/cron_job/handler.py:100-110
def _job_summary(row: dict) -> dict:
    return {
        ...
        "message": str(row.get("message") or ""),   # full text, every row
        ...
    }

# apps/cron_job/handler.py:346-352
stored = {k: v for k, v in result.items() if not k.startswith("_")}
result["_update_tabs"] = [{
    "app_id": "cron_job", "tab_label": tab_label,
    "params": {"result": stored},                  # second full copy
}]
```

Measured on this checkout with the real handler and `cl100k_base` tokenizer
(default caps, 50 jobs × 200-char messages): the `list` execute result is
**9,651 tokens / 37,215 chars**, while the post-execute tab is only 866 tokens
and does not display those messages at all. At the schema-allowed 2,000-char
message cap the same result is ~32.2k tokens / 108k chars. Dropping `message`
from the row summary reduces both cases to ~6.7k tokens (~3k and ~25.5k tokens
saved respectively). `check` is documented as the per-turn action ("check for
due jobs on each agent turn"), so this shape is paid on every turn a cron job
is ticked, not just once.

This is distinct from #266: that issue is about *uncapped interface rendering*
of fired messages and explicitly says to "keep the full text in storage,
execute results and list actions"; the defect here is the opposite surface —
dead full text in list/check **execute results** plus their nested tab echo.
It is also distinct from #133 (clock/store relocation) and #296 (shared store
load cost).

## Why it matters (vision link)

`VISION.md:24-25` — context is rebuilt every turn, so every wasted token is
paid on every turn; bloat is the enemy. `VISION.md:34` — duplicate context is a
named failure mode, and the same 50 messages appear twice in one result while
the tab shows none of them. `VISION.md:33` (auditor lens: untruncated listings
and duplicate context) is violated directly.

## Suggested fix

App-shaped, no core edits:

1. In `apps/cron_job/handler.py:100-110`, remove `message` from `_job_summary`
   (or replace it with the same 80-char preview `__time__` uses plus an
   `(N chars)` marker). Keep the full message where the agent needs it:
   `fired[]` at `:199-206`, the `create` result at `:153-155`, and the tagged
   core alarm at `:83-91`. Leave the `jobs[]` schema otherwise unchanged, or
   update `manifest.py:63` if the field is dropped entirely.
2. Optionally, when `tab_label` is set at `:346-352`, store only the keys the
   renderer actually reads (`jobs`, `agent_time`, `fired_count`,
   `next_run_in_seconds`, `success`, `action`) instead of all result keys —
   that removes the duplicate `jobs` copy without changing the tab.
3. Verify by observation (`agent.md` rule #1): create 50 jobs with 200-char
   messages, run `execute {"action":"list"}` and `{"action":"check"}`, and
   tokenize the command results with `scripts/app_audit.py`'s `_tokens`
   helper; expect roughly half the current 9,651 tokens and no `message` key
   in `jobs[]`. Confirm a fired job's tab still shows its full `Message:` line
   and that `python3 tests/test_apps_cron_job.py` still passes.

## Builder notes
80-char message preview in _job_summary; firing check drops jobs echo when tabbed. batch-e1 65668e6.

