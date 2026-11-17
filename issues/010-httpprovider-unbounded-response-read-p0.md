# [P0] HttpProvider reads unbounded LLM responses into memory (no response size cap)

- Status: done
- Area: security
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths:
  - `endpoint/providers.py:108-144,156-159,171-188`
  - `endpoint/manager.py:95-123`

## Problem
The generic `HttpProvider` posts to provider endpoints and then fully materializes response bodies without any size limit.

Concrete refs:
- `endpoint/providers.py:156-159` builds `httpx.Client` with only `httpx.Timeout(self.record.timeout_seconds)`; no read/overall cap beyond timeout and no response byte limit.
- `endpoint/providers.py:122-123` issues `client.post(...).raise_for_status()` and then:
  - non-streaming: `resp.json()` reads/parses the entire body (`endpoint/providers.py:136-144`).
  - streaming: `_parse_streaming` does `for line in resp.text.strip().split("\\n")` (`endpoint/providers.py:171-188`), loading the whole body as a single string before splitting/JSON parsing.
- `EndpointManager.chat` records/logs usage and returns the full `content` to callers (`endpoint/manager.py:95-123`), so an oversized/malicious provider response can propagate large payloads through the harness.

A misconfigured, buggy, or hostile endpoint can therefore return an arbitrarily large body and force unbounded memory allocation / CPU parsing in the agent process.

## Why it matters (vision link)
VISION.md states: “Safe by default: `terminal` jailed, network calls capped, timeouts enforced, confirmations honored, no secrets in code.” and lists “unbounded fetch” as a security concern. Uncapped response reads violate “network calls capped” and can degrade or crash the agent, undermining reliable human-observable runs.

## Suggested fix
App/core-shaped fix in one session (endpoint-layer, no per-vendor code):
1. Enforce a hard max response size for both streaming and non-streaming paths (e.g. configurable cap with a safe default like 1-5 MB). For streaming, iterate incrementally (`resp.iter_lines()` / byte stream) and abort with a clear error once the cap is exceeded instead of calling `resp.text` on the whole body.
2. Use a bounded `httpx` timeout shape (connect/read/write/pool) and ensure `timeout_seconds` cannot be set to 0/unlimited in practice; clamp to a sane max if needed.
3. On cap/parse failure, return/raise a concise, observable error (provider, url/path, bytes read/limit) so the simulator/runner can surface it without hanging or OOMing.
4. (Inventive) Add optional truncation of extracted `content` at a token/char budget with an explicit `...[truncated]` marker and record original size in usage/log metadata, so even valid-but-huge completions don’t bloat downstream context/past-actions.

## Builder notes
- Implemented endpoint-layer response/timeout bounds in `endpoint/providers.py` (no per-vendor code): `HttpProvider.chat` now uses `client.stream(...)` for all responses; added bounded read helpers (`_read_bounded_bytes`, `_read_json_body`) and incremental streaming parse via `resp.iter_lines()` (tolerates `data:`/`[DONE]`) with hard cap `DEFAULT_MAX_RESPONSE_BYTES=5MB`, raising clear `RuntimeError` including `provider`, `url`, and `bytes_read>/limit` on overflow (and descriptive parse failure). `_build_client` clamps `timeout_seconds` to `[1, MAX_TIMEOUT_SECONDS=120]` and uses bounded `httpx.Timeout(connect/read/write/pool)` shape. Extracted content is truncated at `MAX_CONTENT_CHARS=200k` with `\n...[truncated]` marker; `UsageInfo` now records `response_bytes`, `content_truncated`, and `original_content_chars` metadata.
- Observed: `python3 tests/sim_observe.py` completed successfully (full scripted human-simulation session; manifests/apps/catalog, list/read/write/edit/file_watch/terminal smokes, context/tabs/close/garbage/unknown flows all OK). Quick sanity via inline Python against `HttpProvider` helpers confirmed streaming parse, bounded JSON read, and cap error: `cap Response too large for provider=p url=http://x/v1 bytes_read>5 limit=5`.
- No queue item taken (open P0 issue existed). No commit created in this run. No app change requiring `python main.py -s` app open/execute/context drive.
