# [P2] Open-tab persistence duplicates encrypted HTTP outside `ApiClient`

- Status: done
- Area: drift
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `/home/tomi/Cognithorin/lib/settings/tabs/apps_tab.dart:1254-1435` — hand-built encrypted PATCH
  - `/home/tomi/Cognithorin/lib/services/api_service/app_service.dart:158-168` — existing `toggleTabPersistence()` using `ApiClient.patch`
  - `/home/tomi/Cognithorin/lib/services/api_service/api_client.dart` — centralized auth recovery, cancellation, and integrity handling

## Problem

The Open Tabs UI manually constructs the URI, encrypts the body, sends `http.patch`, and decrypts the response. This bypasses `ApiClient`'s 401 recovery, token-rotation handling, integrity exceptions, cancellation, and response validation. A typed service method already exists but is not used.

## Why it matters (vision link)

State-changing participant/admin actions must be as reliable and observable as read paths. Duplicate transport logic creates session and encryption drift.

## Suggested fix

Replace the local PATCH implementation with `AppService.toggleTabPersistence()` and remove the duplicated encryption/HTTP code. Add tests for 401 recovery, token rotation, malformed envelopes, and successful persistence toggling.

## Builder notes
Verified pre-fixed: apps_tab.dart no longer hand-builds encrypted PATCH; AppService.toggleTabPersistence() via ApiClient is the only path. No change needed. Cognithorin 7ea4205.
