# [P1] Shared `AppRecordStore` is re-parsed in full 2–3× per execute, with no global cap on `__shared__` mail/chat rows

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `core/app/app_manager.py:134-179` — `AppRecordStore`: `_init_db()` re-runs two DDL statements on every construction (`:151-163`); `_rows()` (`:165-170`) is `SELECT ... WHERE agent_id = ? AND app_id = ?` with **no `LIMIT`**; `all()` (`:172-179`) `json.loads` every row.
  - `core/app/app_manager.py:269-278` — `AppHandlerContext.app_store()` builds a fresh store (and re-runs DDL) per handler execute.
  - `apps/agent_mail/handler.py:42-46,26` — `_STORE_SCOPE = "__shared__"`; `:186` loads all rows, then `done()` at `:164-177` loads them **again** on every op (every `inbox`/`sent`/`read`/`send` result).
  - `apps/cron_job/handler.py:113-120,131,179-224` — one `check` execute calls `_sorted_jobs`/`_list_jobs`, re-reading the whole store at `:182`, `:208` and `:224`.
  - `apps/notify/handler.py:272,279,331,398` — four separate full-store loads across `count`/`flush`/prune.
  - `apps/agent_chat/handler.py:26,42-48,148,165-176` — `__shared__` scope; one full load per execute; bodies up to 500 chars, per-recipient `max_kept` cap only.

## Problem

`AppRecordStore.all()` has no bound and materialises + JSON-decodes every record in the bucket. Four apps call it multiple times inside a single `execute`:

```python
# core/app/app_manager.py:165-179
def _rows(self):
    return self._svc.query(
        "SELECT record_id, data FROM agent_app_records "
        "WHERE agent_id = ? AND app_id = ? ORDER BY created_at, record_id",   # no LIMIT
        (self._agent_id, self._app_id),
    )
def all(self) -> list[dict]:
    return [json.loads(row["data"]) for row in self._rows()]  # every body decoded
```

```python
# apps/agent_mail/handler.py:186 and :165
rows = store.all()                      # load 1
...
def done(ok, err="", **kw):
    rows = store.all() if store is not None else []   # load 2, every single call
```

`cron_job check` loads three times (`handler.py:182,208,224`); `notify` loads four times across its flush path. Each load is a full SQLite scan plus a `json.loads` of every message/job/entry body — paid per agent turn, and the app then discards all but a capped preview.

The two messaging apps deliberately pass `"__shared__"` as the store's `agent_id`, so all agents' messages live in **one** bucket. Their caps are per-recipient only:

```python
# apps/agent_chat/handler.py:157-159
inbox = _for_recipient(rows, recipient)
if len(inbox) >= max_kept:
    return done(False, f"Inbox full for {recipient} ({max_kept})")
```

Pruning at `:169-176` only touches that one recipient's rows. A message addressed to a recipient that is never polled (any string matching `_RECIPIENT_RE`, including a non-existent agent id) is **never** pruned. `agent_mail` has the same shape (`_inbox_size(rows, recipient) >= max_inbox` at `:224-225`, pruning absent entirely). With `max_body_chars` up to 4000 (`agent_mail/handler.py:32`), repeated sends to fresh recipients grow the shared table without limit; every later `poll`/`inbox`/`check` by any agent re-parses the whole history just to render ~20 rows.

This is distinct from open #293 (context_audit's double tab-store scan) and #302 (data apps persisting datasets in *tab params*): this is the shared app-record store, the two `__shared__` messaging apps, and the absence of a global row cap there.

## Why it matters (vision link)

`VISION.md:24-25` — "context is rebuilt every turn, so every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy." `VISION.md:33` — "Waste: … untruncated listings, duplicate context." `agent.md:20` — state lives in tabs; here the unbounded backing store is re-read on every turn to produce a bounded tab, and the work grows without bound. `VISION.md:27` ("Safe by default") also argues against an unbounded, unpruned shared store reachable from any agent's `execute`.

## Suggested fix

App-shaped, one session; no `apps/_lib/` edit (gate owns it):

1. Pass the already-loaded `rows` into the result builder instead of reloading: `agent_mail.done(..., rows=rows)` (`:164-177`), and sort once in `cron_job._check_jobs` (reuse the `:182` result at `:208`/`:224`).
2. Add a **global** row cap to the `__shared__` bucket in `agent_chat`/`agent_mail`: after a send, prune oldest rows across *all* recipients (or refuse when total rows exceed a config-capped ceiling) and report the ceiling/trim in the result so a human can see it in the tab. Keep the existing per-recipient caps.
3. Where only existence/count is needed, use `store.get()` / a count instead of `all()`; keep the full-body parse to the one branch that actually renders a message.
4. If a reusable bounded-store primitive is wanted, file a `proposals/_lib-requests.md` entry rather than editing `apps/_lib/`; a core-level `AppRecordStore` limit would also be acceptable if the global cap must be enforced at the store layer (say so explicitly).
5. Verify by observation (`tests/sim_observe.py`, then read the tab): send to several never-polled recipients, confirm the store stays capped and the rendered interface/caps are unchanged.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

