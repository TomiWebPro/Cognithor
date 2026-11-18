# Proposal: `agent_chat` (mem)

Status: accepted by gate (2026-11-18) — built by dept/mem (commit 1c5a383) and merged to main by gate (2026-11-18, merge cdf1a0f); live in `apps/agent_chat/`, checked off in `BATCH-QUEUE.md` and listed in README (120 apps). mem-check #7065 PASS verified manifest/handler + open→execute→READ context; gate's post-merge `python3 tests/sim_observe.py` (exit 0, all manifests OK, 120-app catalog incl. agent_chat; open=opened sent=True id=000000000001-874f607f peer_new=1 peer_msgs=['amLuCc: endpoint changed to /v2'] second_new=0 wait_hint=True wait_s=30 reply=True a_new=1, bad recipient → success=False "Invalid recipient: 'bad id!'", single tab) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)

`agent_mail` (companion proposal, ranked first) covers async delegation —
subject, thread, accept — but delegation stalls on quick coordination: "are you
done?", "use the new endpoint", "hold on, retrying". Forcing every short
coordination ping through a subject/thread/ack lifecycle is ceremony that burns
turns, while the only turn-driven nudges today (`reminder`, `cron_job`) are
self-directed time events, not messages from another agent. Agents need an
ephemeral, short-message channel with cheap polling.

`agent_chat` is that channel: addressed short messages (≤400 chars), `poll`
returns everything since `last_id` for the recipient plus a capped
`_wait_seconds` hint so the agent can wait for a reply turn-driven (the
`reminder` pattern — nothing can wake a sleeping agent, polling is turn-driven).
No subjects, no threads, no ack lifecycle; `poll` renders a compact transcript
view. Offline, deterministic, tab-state + one app-owned table, fully
human-observable in the simulator.

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "agent_chat",
    "name": "Agent Chat",
    "description": (
        "Ephemeral agent-to-agent short-message channel: send addressed pings, "
        "poll since last_id with a turn-driven wait hint, clear own history. "
        "Tab-state + one app-owned table, offline, no network."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "💬",
    "parameters": [
        {"name": "op", "type": "string", "description": "send|poll|clear (default poll).", "required": False, "default": "poll", "enum": ["send", "poll", "clear"]},
        {"name": "to", "type": "string", "description": "Recipient agent_id for op=send.", "required": False},
        {"name": "body", "type": "string", "description": "Short message text for op=send.", "required": False},
        {"name": "last_id", "type": "string", "description": "Return only messages after this id for op=poll.", "required": False},
        {"name": "max_rows", "type": "integer", "description": "Max messages returned (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per message char cap (1-500).", "required": False, "default": 400},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "id", "type": "string", "description": "Message id created for op=send.", "required": False},
        {"name": "messages", "type": "list", "description": "Capped [{id, from, body, created_at}] rows for recipient=self.", "required": False},
        {"name": "last_id", "type": "string", "description": "Newest message id seen (pass back as last_id next poll).", "required": False},
        {"name": "new_count", "type": "integer", "description": "Messages newer than the supplied last_id.", "required": True},
        {"name": "wait_hint", "type": "string", "description": "Capped _wait_seconds hint for awaiting a reply (turn-driven polling).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op/recipient/body or full inbox.", "required": False},
    ],
    "config_schema": [
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max messages returned per poll (1-50).", "required": False, "default": 20},
        {"name": "max_body_chars", "type": "integer", "label": "Max Body Chars", "description": "Max stored message chars (1-500).", "required": False, "default": 400},
        {"name": "max_kept", "type": "integer", "label": "Max Kept", "description": "Max stored messages per recipient (1-200).", "required": False, "default": 100},
        {"name": "poll_wait_seconds", "type": "integer", "label": "Poll Wait Seconds", "description": "Wait hint emitted with an empty poll (1-300).", "required": False, "default": 30},
    ],
}
```

## Handler plan (`handler.py`)

- Class `AgentChatHandler(AppHandler)`; imports only `AppHandler` +
  `apps/_lib` (`interface`, `output`). Stdlib `json`/`re`/`uuid`/`datetime`
  only. No cross-app imports, no core edits, no I/O, no network.
- **Storage:** app-owned table `app_agent_chat` (`id`, `sender`, `recipient`,
  `body`, `created_at`) reached through the injected context's `_svc` handle
  exactly like `apps/notify/handler.py` (duck-typed, no core import). Index on
  `(recipient, id)`. `CREATE TABLE IF NOT EXISTS` on first use. Separate table
  from `agent_mail` — no cross-app reads, each app owns its store.
- **Identity (#107):** the sender is ALWAYS the runner-injected trusted
  `agent_id`; model-supplied `agent_id`/`_app_config` in the action are ignored.
  Recipient `to` validated to `^[a-z0-9][a-z0-9_-]{0,31}$`; invalid →
  `success=False`.
- **execute(params):**
  - `send` → require `to` + `body`; sanitize text (control-char strip); cap
    body at `max_body_chars`; refuse when the recipient's store is at
    `max_kept`; insert with `uuid4` id.
  - `poll` → rows where `recipient=self` and `id > last_id` (empty `last_id`
    = latest `max_rows`), capped; returns `messages`, `new_count`, `last_id`
    cursor and a capped `_wait_seconds`-shaped `wait_hint` when nothing new
    (turn-driven waiting — same caveat as `cron_job`: polling never wakes a
    sleeping agent, it only paces an awake one).
  - `clear` → delete all rows where `recipient=self` (own history only; a
    sender never deletes a recipient's copy).
  - Every mutating/listing query is scoped `recipient=self` (sender sees
    nothing back except the created `id` — no cross-agent reads beyond one's
    own inbox, per the #144/#145 scoping lesson). Result echoes via
    `_update_tabs` under the caller's `_tab_label`.
- **generate_interface:** `interface.build_interface` — header
  `[agent_chat] (label)`, `New: N` line, compact transcript rows
  `from: body` (newest last, chat order) via `output.truncate_lines` (cap ~50
  lines / 6000 chars), `Next: poll with {"last_id": "<cursor>"}` hint.
  Empty hint: `execute with {"op": "send", "to": "<agent_id>", "body": "..."}`.
- **get_action_summary:** `agent_chat: <op> -> new=<n> last=<id8>`.
- **Safety:** deterministic, offline, bounded (body ≤500, rows ≤50, kept ≤200,
  wait ≤300s), no secrets, no network/filesystem, per-agent config via
  `config_schema`. Prune-on-write keeps the table within `max_kept` per
  recipient (oldest dropped, `truncated=True` surfaced).
- **Distinct from:** `agent_mail` (no subject/thread/ack — short ephemeral
  pings vs. delegation lifecycle; poll-cursor vs. inbox/read), `notify`
  (out-of-box webhook, no agent recipient, no polling), `reminder`/`cron_job`
  (self-directed time events, not addressed messages), `memory_search`
  (own past, not another agent's words).

## Simulator test steps (observe, don't assert)

1. Standalone harness on `tests/app_check.py` helpers (same `_dispatch`
   protocol as `tests/sim_observe.py`): two agent contexts A and B with
   explicit trusted `agent_id`s (one `python main.py -s` session is a single
   agent).
2. A: `open` chat tab → READ context: `New: 0`, send hint visible.
3. A: `{"op": "send", "to": "<B>", "body": "endpoint changed to /v2"}` →
   READ: `success=True`, `id` set.
4. B: `{"op": "poll"}` → READ transcript row `A: endpoint changed to /v2`,
   `new_count=1`, `last_id` cursor; second `poll` with that cursor → READ
   `new_count=0` + `wait_hint` present.
5. B replies, A polls with old cursor → READ both lines in chat order.
6. B `clear` → READ empty; A polls → READ A's own inbox unaffected
   (sender kept no copy).
7. Error paths: missing `to`/body, bad recipient chars, over-cap body,
   full store → each clean `success=False`, state unchanged.
