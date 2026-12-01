# [P1] Cognithorin lacks an Agent World observer with communication controls

- Status: done
- Area: vision
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `/home/tomi/Cognithorin/lib/main.dart:9,44` — home gate opens the dashboard with an HTTP API client
  - `/home/tomi/Cognithorin/lib/dashboard/dashboard_screen.dart:16-29` — fleet/runtime administration
  - `/home/tomi/Cognithorin/lib/settings/settings_screen.dart` — provider/agent/app/memory/security administration
  - no Agent World, live-inference, mailbox, or communication-control screen exists on `main`

## Problem

Cognithorin `main` is a capable control plane, but it has no coherent Agent World screen. The user can inspect summary counts and a context dialog, yet cannot observe the agent's open tabs, memory, time, alarms, current run, tool activity, and live inference as one world. There is also no UI equivalent for the agent's communication tools, including a normal message control.

This is not a request for a generic chat window, a complete tool console, or a special ask-user/delegation protocol. File writes, command execution, and other non-communication tools stay agent-only and are observed rather than duplicated in the UI.

## Why it matters (vision link)

The frontend vision requires complete observability plus UI equivalents for communication-related tools only. Admin-only screens satisfy neither requirement.

## Suggested fix

Add an **Agent World** route with:

1. agent selector and current run/status header;
2. live inference/tool/event lane;
3. open-tab and rebuilt-context inspector;
4. notes, diary, past actions, mailbox, alarms, simulated time, and enabled-app permissions;
5. communication controls derived from messaging-tool schemas, including a normal message composer;
6. per-app settings and existing confirmation gates where relevant;
7. read-only observation of non-communication tool calls and results;
8. event replay/reconnect and clear communication outcomes;
9. accessible semantics and responsive desktop/mobile layouts.

Acceptance: a user can open an agent, watch a live run, inspect every state pane, send a message through the existing communication path, see the agent receive/reply, and observe file/command/tool activity without being given duplicate controls for those non-communication actions.

## Builder notes
Done interim via #355 RunEventPoller observer wired into Agent World live lane. Same backend-streaming caveat. Cognithorin 7ea4205.
