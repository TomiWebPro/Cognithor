# [P1] Communication-related agent tools lack human UI equivalents in Cognithorin

- Status: done
- Area: vision
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `apps/agent_mail/manifest.py` — existing agent messaging/delegation bus
  - `apps/agent_chat/manifest.py` — existing short-message tool
  - `core/agent/runner.py:307-900` — agent-facing command surface
  - `/home/tomi/Cognithorin/lib/dashboard/dashboard_screen.dart` — administration/observation only
  - `/home/tomi/Cognithorin/lib/settings/settings_screen.dart` — settings UI, not communication controls

## Problem

The agent can use communication tools such as `agent_mail` and `agent_chat`, but Cognithorin does not expose equivalent UI controls for them. The user has no normal message control using the same backend path.

Only communication-related tools need UI equivalents. Non-communication tools such as `write_to_file`, `terminal`, `edit_file`, and code execution remain agent-only; Cognithorin observes their activity and results without duplicating their controls.

## Why it matters (vision link)

The frontend vision requires communication parity: if the agent can communicate through a tool, the user must be able to use that same communication path through the UI. It does not require a parallel UI for every agent capability.

## Suggested fix

1. Identify the communication-related tools from the runner/app catalog.
2. Add UI controls generated from their schemas wherever possible, including a normal message composer.
3. Route UI communication through the same backend validation, authorization, and messaging path as agent communication.
4. Show sent messages, agent replies, delivery status, and resulting world changes.
5. Keep non-communication tools out of the frontend control surface; expose only their observable calls/results/status.
6. Do not add a special member identity, delegation protocol, or ask-user tool.
7. Test parity: a message sent by the agent and the same message sent through the UI produce the same backend state and visible result.

## Builder notes

## Builder notes (2026-12-02)
Batch-M4 backend half done: scoped POST /agents/{id}/apps/{app}/actions/{action} human-action gateway (allowlist agent_mail/agent_chat), parity tests green (test_api_human_action_gateway_fix). UI composer/gateway screen in Cognithorin still missing — issue stays open until then.

## Builder notes (2026-12-02, frontend half)
Done. UI composer exists and both parity suites pass. Frontend branch `feat/354-composer-ui` (commit `a172f7e`): `lib/dashboard/message_composer.dart` (MessageComposerScreen — mail To/Subject/Body/Thread + Inbox/Sent/Read/Reply/Ack, chat To/Body + Poll transcript, delivery status + world-change deltas, allowlist `agent_mail`/`agent_chat` only), `AppService.runHumanAction()` gateway call, matrix row in `api_documentation.md`, `test/human_action_parity_test.dart` (10 tests: allowlist scope, gateway path/body, UI/agent visible-state parity, 3 widget tests), Agent World Messages card wiring. Backend `pytest tests/test_api_human_action_gateway_fix.py -q` 4 passed; frontend `flutter analyze` clean, `flutter test test/human_action_parity_test.dart test/api_contract_test.dart test/widget_test.dart` 20 passed + 1 skipped (live-backend check needs COGNITHOR_BACKEND). Backend gateway untouched (no compat tweak needed).
