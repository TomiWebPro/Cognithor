# [P2] Agent, tab and app-record IDs still use guessable `random.choices` (the #144/#145 class was only half-fixed)

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `agents_service/database.py:15-17` — `generate_agent_id()` (`random.ascii_letters + digits`, `random.choices(..., k=6)`)
  - `core/app/app_manager.py:129-131` — `generate_tab_id()` (`ascii_lowercase + digits`, `random.choices(..., k=6)`)
  - `apps_service/database.py:28-30` — `generate_app_id()` (`ascii_lowercase + digits`, `random.choices(..., k=8)`)
  - Fixed precedent: `core/notes/notes_handler.py:43-49` and `core/time/alarm_service.py:22-26` — both switched to `secrets.choice` with comments "Issue #144/#145: crypto-random ids (were random.choices — guessable)"
  - `core/agent/runner.py:157` — `agent_info = f"agent={agent.name} id={agent.agent_id}"` injects a live agent id into every production prompt
  - `core/app/app_manager.py:580` — `close_tag = f'{{close_tab:"{tab_id}"}}'` renders a live tab id into every ephemeral tab affordance
  - `api_service/routers/apps_router.py:274-287` — `PATCH /tabs/{tab_id}/persist` is keyed by that guessable `tab_id` and mutates `record.agent_id`'s tab world
  - `grep -rn "random.choices" --include=*.py agents_service apps_service core` returns exactly the three generators above (no others)

## Problem

Three authority/scope identifiers are drawn from Python's non-cryptographic Mersenne Twister, with short alphabets and lengths:

```python
# agents_service/database.py:15-17
def generate_agent_id() -> str:
    chars = string.ascii_letters + string.digits
    return ''.join(random.choices(chars, k=6))

# core/app/app_manager.py:129-131
def generate_tab_id() -> str:
    chars = string.ascii_lowercase + string.digits
    return ''.join(random.choices(chars, k=6))

# apps_service/database.py:28-30
def generate_app_id() -> str:
    chars = string.ascii_lowercase + string.digits
    return ''.join(random.choices(chars, k=8))
```

The project already judged this exact class a security defect for note ids (#144) and alarm ids (#145) and converted both to `secrets.choice`, leaving these three behind. Both generators hand out values that are exposed to the model: `agent_id` is echoed in every prompt (`runner.py:157`) and `tab_id` is echoed in every ephemeral tab's `close_tab` affordance (`app_manager.py:580`). An observer who collects enough of these outputs can recover MT state (`random` is predictable from observed outputs) and forecast later ids — which are the keys for cross-agent routes such as `PATCH /tabs/{tab_id}/persist` (`apps_router.py:274-287`) and for custom/phantom app registrations. This matters independently of open #214: #214 is about the API ignoring the authenticated user (missing user→agent scoping), whereas this is predictability of the identifier itself, which also helps a model-side attacker who holds no JWT at all. #27 is about ownership enforcement, not guessability. No existing issue names agent ids, tab ids or app-record ids.

## Why it matters (vision link)

`VISION.md:26-27` — "Safe by default: ... no secrets in code." `VISION.md:31` — "Security: ... secrets" is the first auditor lens. Identifiers used as authority keys must be unpredictable; the harness already encodes that rule in the #144/#145 fixes, so leaving three generators on `random.choices` is an inconsistent trust boundary. `agent.md:38-42` — the same generators feed both dispatch paths, so the weakness is shared by the simulator contract and production. `VISION.md:12-15` — `core/app/app_manager.py` is frozen; a core-local generator change needs the sanctioned runtime-fix path (cf. #353), and an app cannot patch it.

## Suggested fix

One session, no behavior change to id shape/length:

1. Replace `random.choices(chars, k=N)` with a CSPRNG draw in all three generators: `''.join(secrets.choice(chars) for _ in range(N))`. Mirror the uniqueness-retry loop already used by `AgentNotesManager._generate_note_id()` (`notes_handler.py:44-54`) for `generate_agent_id()` and `generate_app_id()` so uniqueness is still checked; `generate_tab_id()` can follow the simpler alarm-id form if callers already retry.
2. Drop the now-unused `random` / `string` imports only if no other code in those files uses them. Keep the alphabets, lengths and return types identical — only the entropy source changes, so all callers and render output are unchanged.
3. Observe, don't assert (agent.md rule 1): run `python -m cli_service.server -s`, create agents/tabs, and READ the rebuilt context — ids must still render (prompts, `close_tab` affordances) and no collisions occur. Run `tests/sim_observe.py` and read the full output.
4. Do not touch note/alarm id generators (already fixed by #144/#145) or `endpoint/manager.py:159` (that `random.choice` selects a provider name, not an authority id).

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.

