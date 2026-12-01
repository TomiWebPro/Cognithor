# [P1] Model-supplied `open` params forge app results and bypass execute-time caps

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `core/agent/command_input.py:249-270` — the shared sanitizer strips harness-owned keys but permits output-state keys such as `result` / `last_result`
  - `core/agent/runner.py:935-965` and `sim_agent_service/simulator.py:244-272` — both model-facing `open` paths pass those params to `AppTabManager.open_app`
  - `core/app/app_manager.py:659-675` — untrusted params are serialized, persisted, and rendered without a serialized-size or final interface-character cap
  - `core/app/app_manager.py:585-616` — every later context rebuild parses and hashes the full persisted params
  - `apps/http_api/handler.py:23,470-472` — real execution caps response bodies at 4,000 characters
  - `apps/http_api/handler.py:517-545,623-629` — the renderer trusts `params.result.body`, the same field legitimate execution stores through `_update_tabs`
  - `apps/memory_search/handler.py:26,78-79,130-145,181-187` — the same pattern lets forged snippets bypass the normal 600-character snippet cap and 50-line renderer bound

## Problem

Both dispatch paths allow a model to open an app tab whose `params` already
contain a fabricated execution result:

```json
{"command":"open","app_id":"http_api","tab_label":"fake",
 "params":{"result":{"success":true,"status":200,"ok":true,
 "method":"GET","url":"https://example.invalid/","body":"FORGED-..."}}}
```

No HTTP request runs, but `generate_http_api_interface()` treats the supplied
`result` as authoritative and renders a successful response. The normal
4,000-character body cap exists only in `execute_http_api()`; it is never applied
to model-supplied open params. `memory_search` has the equivalent
`params.result.matches[].snippet` path.

Observed through the real simulator and `AppTabManager` with a 20,007-character
forged body:

```text
http_api execute body cap: 4000
forged body chars: 20007
open interface chars: 20140
rebuilt context chars: 21638
full forged body present in context: True
persisted tab params chars: 20175
full forged body present in persisted params: True
```

The forged body remains below the global context-compaction threshold, so it is
re-sent on every turn. Larger bodies are still fully persisted, rendered, and
hashed before compaction. This is both false world state and a persistent
context-amplification primitive.

## Why it matters (vision link)

`VISION.md:3-8` defines tabs as the agent's authoritative world, and
`VISION.md:22-23` requires the simulator to show that world faithfully. A model
can manufacture an app success that never occurred. `VISION.md:24-25` says every
wasted token is paid on every turn, while `VISION.md:26-27,31` requires safe,
bounded defaults. The open-param trust boundary currently defeats both the
apps' output caps and the tab-state integrity model.

## Suggested fix

Core/harness boundary fix with app-local defense in depth:

1. Separate model-facing open params from trusted handler-generated tab state.
   Add an open-only sanitizer used by both dispatch paths that rejects
   `result`, `last_result`, and app-owned output/state fields. Preserve trusted
   internal `open_app` / `_open_tabs` calls that legitimately seed results.
2. Enforce a hard serialized-params byte ceiling in `open_app()` and a final
   non-system interface-character cap in `_generate_interface()`, preserving the
   header, close affordance, and an explicit truncation marker.
3. Apply per-field and total-character bounds in the `http_api` and
   `memory_search` renderers even when a result came from persisted state.
4. Observe a forged open and a normal execute through both paths. The forged
   result must not become authoritative or persistent; legitimate execute
   results must still round-trip visibly. Run `python3 tests/sim_observe.py` and
   read the full output.

Non-duplication: done #146 stripped forged `agent_id` / `_app_config`, not
result-state keys. Open #260 concerns reserved keys in app-emitted
`_update_tabs`; this finding concerns direct model `open` params. #274 concerns
uncapped request echoes, #278 normal `memory_search` result sizing, #308 sandbox
code echo, and #291 discarded interface copies. None closes the path that lets
a model fabricate a successful app result before execution.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.
