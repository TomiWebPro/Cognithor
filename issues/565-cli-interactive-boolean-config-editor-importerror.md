# [P2] Interactive CLI app-config editor raises ImportError on every boolean config field, so safety gates cannot be set from the human control plane

- Status: done
- Area: security
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `cli_service/interactive.py:898-900` — `if ftype == "boolean": from cli_service.display import confirm as _confirm` (bad import)
  - `cli_service/interactive.py:42` — `from cli_service.prompts import ask, ask_secret, confirm, choose, pause` (the correct helper is already in scope)
  - `cli_service/prompts.py:257` — the only `def confirm(...)` in `cli_service/`; `cli_service/display.py` defines no `confirm`
  - `cli_service/interactive.py:860-867` — config editor reads `config_schema` from the manifest (the #477 hook that makes this branch reachable)
  - `cli_service/server.py:165-167,192-194` — `-i/--interactive` launches `interactive_main()`, i.e. the documented human entrypoint
  - `apps/sqlite_query/manifest.py:40-53` — boolean `config_schema` gates `allow_write` / `confirm_write`
  - `apps/notify/manifest.py:103-110` — boolean `config_schema` gate `allow_private` (SSRF opt-in)
  - 72 of the live `apps/*/manifest.py` files declare `"type": "boolean"` in `config_schema`

## Problem

The interactive CLI's "configure app" menu (choice 5) imports `confirm`
from the wrong module whenever a manifest's `config_schema` contains a
boolean field:

```python
# cli_service/interactive.py:898-900
if ftype == "boolean":
    from cli_service.display import confirm as _confirm
    val = _confirm(prompt, default=bool(current) if current is not None else False)
```

`confirm` is defined only in `cli_service/prompts.py:257` and is already
imported at `interactive.py:42`. `cli_service.display` exports no such symbol.
Reproduced directly on this checkout:

```
$ python3 -c "from cli_service.display import confirm"
ImportError: cannot import name 'confirm' from 'cli_service.display'
(/home/tomi/Cognithor/cli_service/display.py)
```

Drive `python -m cli_service.server -i` → agent menu → `5` (configure app)
→ select an installed app with any boolean config field → the editor raises
`ImportError` inside the field loop and aborts before the save at
`interactive.py:921-923`. No value can be written. This includes the two
safety-critical gates a human is most likely to want to toggle:
`sqlite_query.allow_write` / `confirm_write` and `notify.allow_private`.

This is a distinct root cause from #477 (that issue made `config_schema`
actually get read at `:861-865`; this is the wrong import on the newly
reachable boolean branch) and from #497 (that issue concerns unobservable
world mutations, not a crash). Greps of all 564 issues for
`from cli_service.display import confirm`, `interactive config`, `boolean
config field`, and `config editor` returned no issue describing this failure.

## Why it matters (vision link)

VISION.md:22-23: "Every app human-drivable through the simulator ... a human
must always be able to step into the agent's shoes." VISION.md:26-27: "Safe by
default: ... confirmations honored, no secrets in code." The interactive CLI
is the operator control plane for per-agent app config; an `ImportError` on
the boolean branch makes every advertised boolean safety/confirmation gate
unconfigurable from that plane. A safety knob that cannot be turned on or off
by the human is neither observable nor honest about the harness's safety
posture.

## Suggested fix

One session, no frozen-core edit:

1. In `cli_service/interactive.py:898-900`, delete the local
   `from cli_service.display import confirm as _confirm` and call the
   already-imported `confirm` from `cli_service.prompts` directly —
   `confirm(prompt, default=bool(current) if current is not None else False)`.
   Its signature (`prompts.py:257`: `confirm(message, *, default=True,
   hint="")`) already accepts that call; do not change the signature.
2. Leave the integer/string branches at `:901-917`, the save at `:921-923`,
   and every manifest untouched.
3. Verify by observation, not assertion (agent.md testing rule 1): drive
   `python -m cli_service.server -i` → choice 5 on an agent with
   `sqlite_query` installed, toggle `allow_write`, save, then GET the app
   config back and READ the full output — confirm the value round-trips
   instead of the editor raising.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.
