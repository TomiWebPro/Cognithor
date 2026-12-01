# [P2] `cron_job` post-execute tab replays up to 24 job rows every turn (~445 tok)

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-b (relay node B)
- App/core paths:
  - `apps/cron_job/handler.py:295-310` — `generate_cron_job_interface()` emits two lines per job for every stored job
  - `apps/cron_job/handler.py:224`, `:263` — up to 50 `jobs` summaries placed in the execute result
  - `apps/cron_job/handler.py:346-352` — the whole result (including `jobs`) is stored in the tab params on every successful execute
  - `apps/cron_job/handler.py:35` — `_MAX_INTERFACE_LINES = 50` bounds only lines, not rows or characters

## Problem

App tabs are reconstructed from their params on every context rebuild. After any
successful `cron_job` execute, the handler stores the full result in the tab
(`:346-352`), and `generate_cron_job_interface()` then re-renders **every** job
as two lines (`:304-310`):

```python
# apps/cron_job/handler.py:304-310
for j in jobs:
    flag = "" if j.get("enabled") else " [disabled]"
    lines.append(
        f"  {j.get('id', '')} {j.get('name', '')}{flag} "
        f"every {j.get('interval_seconds', 0)}s"
    )
    lines.append(f"    next={j.get('next_run', '')} runs={j.get('run_count', 0)}")
```

The only bound is 50 lines, so ~24 jobs survive truncation into a **445-token**
tab (1,781 chars; `chars//4`, the method used by `audits/apps/_metrics.json`),
versus 54 tokens for the empty tab. With `cl100k_base` the same tab is **819
tokens**. Measured locally on this checkout:

| Tab state | `chars//4` | cl100k |
|---|---:|---:|
| empty (dossier) | 54 | 69 |
| 1 job | 42 | 77 |
| 5 jobs | 118 | 221 |
| 25 jobs (50-line truncation) | **445** | **819** |

This is paid on every turn, and it duplicates the already-open `__time__` tab,
which renders the same pending schedules as capped `[cron:<id>]` rows (the #133
mirror). It is distinct from open #266, which covers only the *fired message*
site at `:289-290`; this is the unrelated job-list loop at `:304-310`. No
existing issue names cron's job-list replay (the other per-app replay issues are
#377, #389, #399, #409, #410). Separately, on a `check` that fires, the result
still carries all `jobs` (`:224`) although the fired branch returns early
(`:285-293`) and never renders them — dead weight in the one-shot execute result.

## Why it matters (vision link)

`VISION.md:24-25` — context is rebuilt every turn, so every wasted token in
`generate_interface()` is paid every time; bloat is the enemy. `VISION.md:33-34`
names duplicate context as waste, and this is literally the same schedule shown
in `__time__` and again at full row detail here. `VISION.md:35` — the true
actionable state is "what just fired", which a 24-row list buries.

## Suggested fix

App-shaped, no core edit, no new setting and no manifest change:

1. In `generate_cron_job_interface()` (`:295-310`), render at most the 3 jobs
   with the soonest `next_run` (the store is already sorted by `:113-116`) and
   append one line `  ... (+N more jobs — execute {"action":"list"})`. Keep the
   full `jobs` list in the execute result and in tab params, so the agent can
   get it in one action. Do not add prose elsewhere in the interface.
2. Drop `jobs` from the execute result on the firing branch of `_check_jobs`
   (`:216-238`) if the tab will not render it; keep it for `list` and for a
   non-firing `check`. Keep all other result keys (`fired`, `fired_count`,
   `next_run_in_seconds`, `_wait_seconds`, `_open_tabs`) unchanged.
3. Verify by observation (`python3 tests/sim_observe.py`, then READ the rebuilt
   context in `python -m cli_service.server -s`): create 25 jobs, rebuild several
   turns, and confirm the cron tab stays near the measured 86-token preview with
   a visible `(+22 more jobs …)` marker, that the `__time__` rows are unchanged,
   and that `execute {"action":"list"}` still returns all 25.

## Builder notes
post-execute tab shows 3 soonest jobs + marker. batch-e1 65668e6.

