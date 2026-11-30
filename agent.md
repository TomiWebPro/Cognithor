# Cognithor Agent System

This project provides a backend API and CLI for creating an autonomous agent system by routing LLM requests through multiple providers.

## Current State

- **endpoint/** — Fully implemented. Universal LLM provider configuration via `endpoint/database.py` (Tracker), `endpoint/providers.py` (HttpProvider), `endpoint/manager.py` (EndpointManager), `endpoint/config.py` (env var / JSON config).
- **api_service/** — Fully implemented. FastAPI server with JWT auth, AES-256-GCM payload encryption, full CRUD for providers/settings/users, interactive CLI.
- **secure_db_service/** — Fully implemented. SQLite wrapper with WAL mode, retry logic, optional SQLCipher encryption, keyring-backed key management.
- **log_service/** — Fully implemented. Structured logging to SQLite with four levels, auto caller detection.
- **onboarding/** — Implemented via `cli_service/onboarding.py` (`cmd_init`: creates service DBs, seeds defaults) + `api_service/routers/onboarding_router.py` (passkey routes). No root `setup.py`.
- **core/** — Fully implemented. Context window management (`AppTabManager`), configurable time progression (`TimeService`), rolling past-action history (`PastActionsService`), notes (temporal memory), diary (long-term memory), alarm system (`AlarmService`), background scheduler daemon (`AlarmScheduler`), and agent runner with alarm/wait/note/diary command parsing (`AgentRunner`).
- **agents_service/** — Agent service layer (database, models). No `agents/` plugin dir; agent behavior lives in `core/agent/runner.py`.
- **apps/** — 74 apps live in `apps/*/manifest.py` (`agent_chat`, `list_directory`, `read_from_file`, … through `run_diagnose`, `write_to_file`): all manifests registered, all handlers implemented. `BATCH-QUEUE.md` tracks 86 completed capability entries; 13 of them were consolidated into the surviving `answer` (4 `answer_*`) and `run_diagnose` (9) apps, so capabilities ≠ directories. The README table is generated from manifests by `scripts/render_app_catalog.py`.

## How this harness differs (read before building)

Cognithor is NOT a message-history + native function-calling harness. Key facts:

1. **State is tabs, not transcript.** Every turn rebuilds the prompt from open tabs (`AppTabManager.get_agent_context()` in `core/app/app_manager.py`). Persistent system tabs (`__list_apps__`, `__past_actions__`, `__context_window__`, `__notes__`, `__diary__`, `__time__`) + ephemeral app tabs. Never append to history; render live state in `generate_interface()`.
2. **Tool calls are brace-parsed text** (`execute/open_app/close_tab/config/note/diary/alarm/wait`), handled in `core/agent/runner.py`. Works with any provider incl. local models without tool-use APIs. Keep command JSON exact — parsing is brittle.
3. **One generic `HttpProvider`** (template + response dot-paths) serves all vendors (`endpoint/`). Per-agent `provider::model` refs, fallback/health/usage stats built in. Never write per-vendor code.
4. **Agent-own simulated time** (`core/time/time_service.py`: real-epoch → agent-epoch × ratio). Alarms + 1s `AlarmScheduler` wake agents; `[Alarm Ringing!]` prepends context. Time is cognition here, not external cron.
5. **Memory is 3 built-in tiers** (temporal notes with interaction-count expiry, append-only diary, rolling `past_actions`) — all tabs, no vector DB.
6. **Growth is extension-only: new capability = `apps/<id>/manifest.py + handler.py`, zero core edits.** Auto-discovered, per-agent install/enable/config. Test via `python -m cli_service.server -s` simulator (identical semantics). See `apps/app_requirement_explaination.md`, `Cognithor_APPS_PLAN.md`, `BATCH-QUEUE.md`.

## Testing rules (binding for all agents and scheduler jobs)

1. **Observe output, don't assert it.** Testing here means a human or agent
   directly watches what the agent sees: drive the simulator
   (`python -m cli_service.server -s`, or scripted via `tests/sim_observe.py`) and read the
   context/results with your own eyes. Deterministic pytest assertions rot
   (they assert yesterday's wording); observed sessions stay truthful.
2. **Essential tests only.** One smoke per app (manifest valid + one real
   execute through the simulator path), one protocol loop check
   (open→execute→see→close). No exhaustive matrices, no wording snapshots.
   If a test isn't protecting the human-simulation loop, delete it.
3. **The simulator is the contract.** `sim_agent_service/simulator.py`
   `_dispatch` must always accept exactly what production
   `AgentRunner` accepts, and both must funnel through
   `AppTabManager.process_tab_operations`. Any drift breaks a human's
   ability to step into the agent's shoes — treat that as a P0 bug.

## Next Steps

All planned areas are implemented (74 live app directories delivering all 86 entries in `BATCH-QUEUE.md`, all handlers live). Remaining work is tracked in `issues/` (open P1/P2 tail: context-bloat hardening, shared-helper requests, simulator/runner polish).
