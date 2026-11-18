# Proposal: `agent_mail` (mem)

Status: accepted by gate (2026-11-18) — built by dept/mem (commit 85dab9b) and merged to main by gate (2026-11-18, merge f9bd4f8); live in `apps/agent_mail/`, checked off in `BATCH-QUEUE.md` and listed in README (117 apps). mem-check #7045 PASS verified manifest/handler + open→execute→READ context; gate's post-merge `python3 tests/sim_observe.py` (exit 0, all manifests OK, 117-app catalog incl. agent_mail; open=opened sent=True thread=0308e080 peer_unread=1 peer_read=True ack_status=acked sender_seen_status=['acked'], tab shows send id/thread) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)

Agents today can plan their own steps (`task_board`), remember their own past
(`memory_search`), schedule their own time (`cron_job`, `reminder`) and push
results out of the box (`notify` → webhook) — but they have **no way to talk to
each other**. There is no addressed channel: no delegation from a planner to a
worker, no review request from an author to a checker, no reply that closes the
loop. Multi-agent work is therefore improvised or impossible, and every
existing compose/governance app (`task_board`, `run_log`, `workflow`,
`handoff_card`) assumes a single agent doing everything.

`agent_mail` is an async, email-like delegation bus held in an app-owned table:
send an addressed message (`to` + subject + body + thread), the recipient reads
it from their inbox, `ack` marks acceptance, `reply` answers on the same thread.
Reading a delegation emits a ready-to-paste `task_board.add` sketch, so the
recipient turns an assignment into a plan in one paste; `ack` emits a
ready-to-paste reply sketch, so acceptance notifies the delegator. Offline,
deterministic, tab-state + one app-owned table, fully human-observable in the
simulator.

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "agent_mail",
    "name": "Agent Mail",
    "description": (
        "Async agent-to-agent delegation bus: send addressed subject/body "
        "messages on threads, list inbox/sent, read, ack acceptance, reply. "
        "Tab-state + one app-owned table, offline, no network."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "✉️",
    "parameters": [
        {"name": "op", "type": "string", "description": "send|inbox|sent|read|ack|reply|delete|clear (default inbox).", "required": False, "default": "inbox", "enum": ["send", "inbox", "sent", "read", "ack", "reply", "delete", "clear"]},
        {"name": "to", "type": "string", "description": "Recipient agent_id for op=send/reply.", "required": False},
        {"name": "subject", "type": "string", "description": "Subject for op=send.", "required": False},
        {"name": "body", "type": "string", "description": "Body for op=send/reply.", "required": False},
        {"name": "thread", "type": "string", "description": "Thread id to continue (else a new thread is started).", "required": False},
        {"name": "id", "type": "string", "description": "Message id for op=read/ack/delete.", "required": False},
        {"name": "max_rows", "type": "integer", "description": "Max rows listed (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per subject/body char cap (1-2000).", "required": False, "default": 500},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "id", "type": "string", "description": "Message id created/acted on.", "required": False},
        {"name": "thread", "type": "string", "description": "Thread id of the message.", "required": False},
        {"name": "messages", "type": "list", "description": "Capped [{id, from, to, subject, thread, status, created_at}] rows.", "required": False},
        {"name": "message", "type": "object", "description": "Full {subject, body, thread, status} for op=read.", "required": False},
        {"name": "unread_count", "type": "integer", "description": "Unread inbox messages for this agent.", "required": True},
        {"name": "task_params", "type": "string", "description": "Ready-to-paste task_board.add params sketch for a read delegation.", "required": False},
        {"name": "reply_params", "type": "string", "description": "Ready-to-paste agent_mail reply params sketch (to=sender, thread=thread).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op/recipient/id or full inbox.", "required": False},
    ],
    "config_schema": [
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max rows listed per call (1-50).", "required": False, "default": 20},
        {"name": "max_body_chars", "type": "integer", "label": "Max Body Chars", "description": "Max stored body chars (1-4000).", "required": False, "default": 2000},
        {"name": "max_inbox", "type": "integer", "label": "Max Inbox", "description": "Max unread-kept messages per recipient (1-200).", "required": False, "default": 50},
    ],
}
```

## Handler plan (`handler.py`)

- Class `AgentMailHandler(AppHandler)`; imports only `AppHandler` +
  `apps/_lib` (`interface`, `output`). Stdlib `json`/`re`/`uuid`/`datetime`
  only. No cross-app imports, no core edits, no I/O, no network.
- **Storage:** app-owned table `app_agent_mail` (`id`, `sender`, `recipient`,
  `subject`, `body`, `thread`, `status` unread/read/acked, `created_at`,
  `read_at`) reached through the injected context's `_svc` handle exactly like
  `apps/notify/handler.py` (duck-typed `_agent_app_mgr._svc`, no core import).
  Index on `(recipient, status)`. `CREATE TABLE IF NOT EXISTS` on first use.
- **Identity (#107):** the sender is ALWAYS the runner-injected trusted
  `agent_id`; model-supplied `agent_id`/`_app_config` in the action are ignored
  (same sanitizer posture as `notify`). The recipient `to` is an explicit param
  validated to `^[a-z0-9][a-z0-9_-]{0,31}$` (agent ids are 6-char; the wider
  class tolerates orchestrator labels); invalid → `success=False`.
- **execute(params):**
  - `send` → require `to` + `subject` + `body`; sanitize text (control-char
    strip); cap subject/body; refuse when the recipient's inbox is at
    `max_inbox`; insert `status='unread'` with a fresh `thread` unless `thread`
    continues an existing one the sender participates in.
  - `inbox` → rows where `recipient=self`, unread first, capped (`max_rows`).
  - `sent` → rows where `sender=self`, newest first, capped.
  - `read` → one row where `recipient=self AND id=?`; mark `read` (never touch
    another agent's rows: every mutating query is `AND recipient=self`). Emits
    `task_params` (`task_board.add` sketch: title=subject, task=body lead) and
    `reply_params` (to=sender, thread=thread).
  - `ack` → `status='acked'` on own received row (the delegation handshake);
    emits `reply_params` so acceptance can notify the delegator in one paste.
  - `reply` → `send` shorthand: `to` defaults to the original sender,
    `thread` carried over.
  - `delete` → delete one own received row; `clear` → delete all own received
    rows. No retract of delivered mail (a sent message is the recipient's).
  - Every result echoes via `_update_tabs` under the caller's `_tab_label` so
    the inbox view persists across turns.
- **generate_interface:** `interface.build_interface` — header
  `[agent_mail] (label)`, `Unread: N` line, capped rows
  `id from → subject [thread/8] (status)`, read view renders full
  subject/body + `Next:` reply/ack/task hints via `output.truncate_lines`
  (cap ~50 lines / 6000 chars). Empty hint:
  `execute with {"op": "send", "to": "<agent_id>", "subject": "...", "body": "..."}`.
- **get_action_summary:** `agent_mail: <op> -> unread=<n> id=<id> thread=<t8>`.
- **Safety:** deterministic, offline, bounded (subject ≤120, body ≤
  `max_body_chars`, rows ≤50, inbox ≤200), no secrets, no network/filesystem,
  per-agent config via `config_schema`. Text sanitized; ids are `uuid4` hex.
- **Distinct from:** `notify` (out-of-box webhook, no addressed agent, no
  reply/ack), `reminder`/`cron_job` (self-directed time, not address),
  `task_board` (own plan, not messaging — this FEEDS it via `task_params`),
  `handoff_card` (own named values, not cross-agent), `agent_chat` (ephemeral
  short poll-driven talk, no subject/thread/ack lifecycle).

## Simulator test steps (observe, don't assert)

1. Standalone harness on `tests/app_check.py` helpers (same `_dispatch`
   protocol as `tests/sim_observe.py`): two agent contexts A and B
   (agent-to-agent needs two ids — one `python main.py -s` session is a single
   agent, so drive the handler through the harness with explicit trusted
   `agent_id`s, exactly how the mem builder re-verifies `notify`).
2. A: `open` inbox tab → READ context: `Unread: 0`, send hint visible.
3. A: `{"op": "send", "to": "<B>", "subject": "Summarize feed", "body": "read ... and report back"}` → READ: `success=True`, `thread` set.
4. B: `{"op": "inbox"}` → READ context: `Unread: 1`, row from A with subject.
5. B: `{"op": "read", "id": "<id>"}` → READ full body + `task_params`
   sketch pastes cleanly into `task_board.add`; `{"op": "ack", "id": "<id>"}`
   → READ `status=acked` + `reply_params` (to=A, same thread).
6. A: `{"op": "sent"}` → READ the delegation; B `delete` → READ empty inbox.
7. Error paths: missing `to`/subject/body, bad recipient chars, full inbox,
   reading another agent's id → each clean `success=False`, state unchanged.
