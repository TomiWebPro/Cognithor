# TUI Onboarding Guide

This guide walks a first-time user through `python3 -m cli_service.server -i`
(the interactive backend management CLI) from an empty machine to a running
server with one usable agent. The guide was written against the real screens captured
on 2026-12-20 (deploy/ux-onboarding @ ef4f374, fresh plain-text DB, Python
3.14.4); the create-agent defaults and the test-model note below were
re-verified on 2026-12-21 @ e08774b8 (clean-room deploy re-audit,
`runs/q138-deploy-20261221-055926`) and again on 2026-12-23 @ 410434fb (live
guided-flow walkthrough, `runs/q180-d-tui-guide-20261223`). The captured
transcript lives in the research record
(`runs/q22-tui-walkthrough-20261220/trace.md`).

> The main menu now has a guided first entry, **Get started (guided setup)**
> (the default while no agent exists): it creates the agent, links a model,
> asks for the provider key if it is missing, installs the basic apps and
> offers to start the server - the steps below in one pass. The rest of the
> guide explains each step separately, which is still the place to look when
> one of them needs attention.

## 0. Before you start

- Python 3.11+ and the dependencies installed (`pip install .`; see README).
- Start the TUI from the repository root so it finds `data/cognithor.db`:

```bash
python3 -m cli_service.server -i
# or, once installed: cognithor -i
```

After `pip install .` the `cognithor` entry point offers the same pieces without
the TUI: `cognithor --init` (create the data dir and both databases),
`cognithor --doctor` (read-only self-check with fix hints) and
`cognithor --port <n>` (serve on another port). `--init --no-encrypt` is the
quickest plain-text start; the TUI below is the guided version.

On the first run it asks **"Enable database encryption?"**. Answer `n` unless
you installed the encryption extra (`libsqlcipher-dev` + `pysqlcipher3`);
without it the Database Management screen says encryption is unavailable.
For an encrypted deployment (Python 3.12 + the extra + `COGNITHOR_DB_KEY` or
a working keyring) follow
[docs/UPGRADE-AND-BACKUP.md](UPGRADE-AND-BACKUP.md) → *Running an encrypted
deployment (quickstart)*.
The DB is created at `data/cognithor.db` and the TUI prints
`Initialization complete` followed by the main menu.

## 1. Main menu - what you are looking at

```
Main Menu
  Database:    <repo>/data/cognithor.db
  Encryption:  plain-text !
  API:         0.0.0.0:4464
  Providers:   4  active: none
  Agents:      0  Apps:        74
```

- `Providers: 4` are catalog entries (`anthropic`, `ollama`, `openai`,
  `openrouter`) with **NO KEY** - none of them can serve a model until you set
  a key (or add your own provider).
- `Apps: 74` are registered tools; an agent still needs them **installed**
  per agent (step 3).
- `API: 0.0.0.0:4464` is the port the server will bind. Change it from
  `Connection Info` (step 5) when the port is taken.
- The first entry, `Get started (guided setup)`, is the default while no
  agent exists. It chains the create flow below; when agents already exist it
  repairs the picked agent's missing model/apps and offers the server start.

## 2. Provider Management - make a model available

`Main menu → Provider Management` shows the provider table (name + whether a
key is set).

- `Set API key` - pick a provider, paste the key.
- `Add provider` - create a custom provider (e.g. an OpenAI-compatible
  gateway): name, base URL, endpoint path, model ids, API key, and an optional
  custom header (`x-opencode-session` for opencode-go gateways).
- `Manage models` - register/activate the model ids the provider serves.
- `Test model` - fires one tiny call. The old false negative
  (`200 available:false "Expected 1 token, got 16"` on a working model) is
  fixed (2026-12-21): the probe now allows up to 64 output tokens and passes on
  at least one, so `available:true` means the model really answered.

## 3. Agent Management - create and equip the agent

`Main menu → Agent Management` starts with `No agents configured`.

`Add agent` asks exactly three things:

| Prompt | TUI default | Use instead |
|---|---|---|
| Agent name | - | any name |
| Context window | **1,000,000** | accept it (smaller only for a tiny window test) |
| Past actions limit | **128** | accept it (min 3) |

Then it offers the setup steps right away:

- `Link a model now? [Y/n]` - the provider/model picker (accept after you
  configured a provider in step 2). If the chosen provider has no API key yet,
  the flow asks for it right here (`API Key`, hidden input) and stores it.
- `Install the basic apps (read/write/list) now? [Y/n]` - installs
  `read_from_file`, `write_to_file`, `list_directory`.
- `Start the API server now? [Y/n]` - only asked when nothing answers on the
  configured host/port. Yes starts the server in this process (same as
  `Start server` in the main menu, step 6): the console is replaced by the
  server until you press Ctrl+C. No leaves you in the menu; the agent cannot
  run a goal until the server is up.

Say no to either and the agent stays bare; the table then shows it plus one
warning:

```
! Agent 'tui-demo' has no apps configured - its tools are extremely limited
```

You can finish it later from the same menu:

1. `Install apps for an agent` (App Management, step 4 below) - at least
   `read_from_file`, `write_to_file`, `list_directory`.
2. `Link primary model` - choose the provider and model you configured in
   step 2.

## 4. App Management - install tools per agent

`Main menu → App Management` lists all 74 registered apps
(`App ID / Name / Version / Author`). Use:

- `Install app for an agent` - pick the agent, then the app.
- `Toggle enable/disable for an agent` - installs are enabled by default but
  this is where you check.
- `List apps installed for an agent` - verify before you start the server.

## 5. Connection Info - credentials and the port

`Main menu → Connection Info` prints host/port/username/password and a
copyable passkey, and offers to copy it to the clipboard.

- On the first visit it asks `No frontend password is set. Generate one now?`
  - only a yes generates the password and hashes it into the admin user
  (the console says the new password is now the login password). Later
  visits show the stored one. It lives in `api_config`
  (`frontend_password`) if you need to look it up again.
- The displayed port is whatever `api_config` holds (4464 by default). It
  offers `Change API port?` - answer yes and give a port (1-65535); the value
  is written to `api_config`. If the server is already answering on the old
  port, restart it for the change to take effect.

## 6. Start the server

Back at the main menu choose `Start server` (it is the default selection) -
or answer yes to `Start the API server now?` at the end of the create flow
(step 3). Leave the TUI running: it hosts the server in this process.

Verify from another terminal:

```bash
curl -s http://127.0.0.1:4464/health
```

Then talk to your agent through the API or the frontend using the username and
password from Connection Info.

## 7. Time Configuration (optional)

`Main menu → Time Configuration` shows the agent clock. Until configured it
reads the 1970 epoch. Leave it alone unless you want simulated time.

## Known friction (as of 2026-12-23)

1. The guided entry chains agent, model, apps, key and server start; the model
   picker carries a `+ Add a new provider` entry so a missing provider is
   created inline (the port change is still a separate menu, Connection Info).
2. Connection Info can change the server port and asks before generating a
   frontend password (it used to do that silently).
3. Encryption is unavailable unless `pysqlcipher3` is installed; it builds on
   Python 3.12, not 3.14 (README note). The Database Management screen explains
   the apt/pip commands.
