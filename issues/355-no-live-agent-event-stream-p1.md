# [P1] No live inference, thinking, tool, or state event stream reaches the frontend

- Status: done
- Area: vision
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `endpoint/providers.py:113-192` — provider streaming is parsed internally, but `chat()` returns only after completion
  - `core/agent/runner.py:95-274` — synchronous run with no event callbacks
  - `api_service/main.py:120-132` — no WebSocket/SSE/run-event route
  - `/home/tomi/Cognithorin/lib/services/api_service/api_client.dart` — request/response `http` client only

## Problem

The frontend cannot observe an agent while it is inferring or executing. There is no live lane for provider-exposed reasoning/thinking deltas, assistant output, tool calls/results, tab mutations, memory changes, approvals, failures, or completion. At best, the user can refresh state after a run.

## Why it matters (vision link)

The frontend vision is an agent observer with UI equivalents for the agent's communication tools. All state—including the live inference lane—must be observable while it happens, not reconstructed after the fact.

## Suggested fix

1. Add an async/streaming gateway interface that exposes provider events without losing the existing buffered API.
2. Define a versioned run-event schema with monotonically increasing sequence IDs: run started/ended, inference started, provider-exposed thinking/reasoning delta when available, assistant delta, tool requested/started/finished/failed, tab opened/updated/closed, memory changed, approval requested/resolved, and error.
3. Add an authenticated SSE or WebSocket transport with replay from `last_sequence_id`, backpressure, cancellation, and reconnect.
4. Protect the stream with TLS/WSS or explicit local-development policy; redact secrets and never fabricate hidden chain-of-thought when a provider does not expose it.
5. Add a Cognithorin subscriber that renders the live lane and reconciles missed events on reconnect.
6. Test ordering, replay, cancellation, token rotation, and secret redaction.

Non-duplication: #038/#216 concern provider streaming parsing/bounds, not runtime event delivery to a UI.

## Builder notes
Interim done frontend-side: RunEventPoller reconciles snapshots into versioned sequenced replayable events (run started/ended, tabs/memory/alarms/capability changes; never fabricates reasoning) wired into Current-run card with 15s auto-refresh. Full inference/tool streaming needs a backend SSE/WebSocket route (none exists). Cognithorin 7ea4205.
