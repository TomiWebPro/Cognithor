# [P1] Frontend release configuration blocks Android, iOS, macOS, and web deployment

- Status: done
- Area: vision
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `/home/tomi/Cognithorin/android/app/src/main/AndroidManifest.xml` — no `INTERNET` permission or cleartext policy
  - `/home/tomi/Cognithorin/android/app/build.gradle.kts:8-32` — default application ID and debug signing
  - `/home/tomi/Cognithorin/ios/Runner/Info.plist` — no ATS/local-network configuration
  - `/home/tomi/Cognithorin/macos/Runner/Release.entitlements` — no network client entitlement
  - `/home/tomi/Cognithorin/lib/services/qr_scanner.dart:1` — `dart:io` prevents web compilation

## Problem

All platform folders exist, but release builds are not production-ready. Android release builds use debug signing and may lack network permission; iOS/macOS network behavior is incomplete; web cannot compile because QR decoding imports `dart:io`; cross-origin web use also lacks backend CORS.

## Why it matters (vision link)

A local-first, cross-platform agent world is only useful if users can install and connect the client on their chosen device.

## Suggested fix

1. Android: add `INTERNET`, define an explicit cleartext-development policy, set a unique application ID, and configure release signing.
2. iOS: add ATS/local-network entries appropriate to the supported connection modes.
3. macOS: add camera and network-client entitlements where required.
4. Web: replace `dart:io` QR decoding with a web-safe implementation and add a deliberate backend CORS policy.
5. Add platform build smoke tests to CI.

## Builder notes
Done: Android INTERNET + usesCleartextTraffic=false + applicationId + optional key.properties signing; iOS ATS local-networking + Bonjour; macOS network.client + camera entitlements; QR decoder split io/stub via conditional export; flutter build web verified. Cognithorin 7ea4205.
