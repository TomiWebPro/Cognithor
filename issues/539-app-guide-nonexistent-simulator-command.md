# [P2] Extension guide's mandatory simulator command (`python main.py -s`) does not exist

- Status: done
- Area: vision
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/app_requirement_explaination.md:320` — "Launch" block: `python main.py -s`
  - `apps/app_requirement_explaination.md:339` — Quick Test Workflow step 1: `python main.py -s`
  - `apps/app_requirement_explaination.md:398` — mandatory "Checklist for a Working App" item: `python main.py -s`
  - `cli_service/server.py:180,187-189` — the only `-s` / `--simulate` entrypoint (`python -m cli_service.server -s`)
  - `VISION.md:22`, `agent.md:25`, `agent.md:31` — the correct command `python -m cli_service.server -s`

## Problem

`apps/app_requirement_explaination.md` is the canonical extension-authoring guide
— it is named directly by both `VISION.md:15` and `agent.md:25` as the document
an app builder follows to add a new capability. All three places that tell the
author how to launch the human simulator use a command that cannot run:

```bash
# apps/app_requirement_explaination.md:320 (Launch)
python main.py -s
```

```text
# :339  Quick Test Workflow
1. Start the simulator: `python main.py -s`
# :398  Checklist for a Working App
- [ ] Tested in simulator: `python main.py -s` — open your app, execute it, and READ the context output with your own eyes (see agent.md Testing rules)
```

There is no `main.py` anywhere in the repository. The only `-s` flag lives in
`cli_service/server.py:180,187-189` and is invoked as
`python -m cli_service.server -s` — the form actually used by `VISION.md:22`
and `agent.md:25,31`. An author following the guide gets
`python: can't open file 'main.py': [Errno 2] No such file or directory` at
the very first verification step.

The stale string is systemic, not a one-off: `grep -rn "python main.py"` finds
the same command in ~90 `proposals/*/SPEC.md` verification sections, and several
issue files (e.g. #005, #070, #079, #124) silently work around it in their
builder notes with "this checkout has no root `main.py`". No issue files the
drift in the guide itself.

## Why it matters (vision link)

`VISION.md:22-23`: "Every app human-drivable through the simulator
(`python -m cli_service.server -s`): a human must always be able to step into
the agent's shoes." `agent.md` Testing rules (rules 1 and 3) make that exact
command the binding way to observe an app, and the guide's final checklist
item is the enforcement gate for those rules. Because the guide advertises a
nonexistent entrypoint, the mandatory "READ the context output with your own
eyes" step cannot be performed as documented — the extension path's
human-observability contract (`VISION.md:12-15`, `VISION.md:35-36`) is broken
end to end, and the drift is silent because the correct command is buried in
other docs.

## Suggested fix

1. Replace all three `python main.py -s` occurrences in
   `apps/app_requirement_explaination.md` (`:320`, `:339`, `:398`) with
   `python -m cli_service.server -s`. No code, core, or manifest change.
2. Secondary sweep (same one-session scope if time permits): the ~90
   `proposals/*/SPEC.md` files carry the same stale command; at minimum fix the
   guide and note the SPEC backlog so the canonical doc is correct first.
3. Verify by observation, not assertion: run `python -m cli_service.server -s`
   and confirm the JSON-protocol REPL starts; confirm `python main.py -s` fails
   as described. No app smoke is required because nothing under `apps/*/` or
   `core/` changes.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.
