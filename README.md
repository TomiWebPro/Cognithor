# Cognithor

Backend API server and CLI for managing and routing requests to multiple LLM providers (OpenAI, Anthropic, OpenRouter, Ollama, and custom endpoints). Provides a unified gateway with encrypted payloads, JWT authentication, and optional SQLCipher-encrypted databases.

This project is an independent re-implementation of the concepts from the original [Cognithor project](https://github.com/Alex8791-cyber/cognithor), built from a different architecture. No code/implementations were cloned from the original project.

## License

This project is licensed under the **MIT-0 License with Geographic Use Restriction Addendum v1.0 (MIT + GURAv1)**.

The MIT-0 base license grants standard permissions, including the rights to use, copy, modify, merge, publish, distribute, sublicense, and sell the software. However, the GURAv1 addendum revokes these permissions for any individual or entity residing in, incorporated in, or operating within:

- **Brazil**
- States of **California**, **Texas**, **Utah**, **Louisiana**, **Colorado**, **Illinois**, **New York** (USA)

See the [LICENSE](./LICENSE) file for full terms. The original Cognithor project is fully open source.

## Quickstart

Verified from this checkout with Python 3.11+ (CI uses 3.12). The backend is a
plain Python service; a frontend (separate repository) talks to it over HTTP.

### Prerequisites

- Linux or macOS with Python 3.11 or newer (`python3 --version`)
- git
- For SQLCipher on Debian/Ubuntu, install the build dependencies:

  ```bash
  sudo apt-get install -y build-essential libsqlcipher-dev
  ```

### 1. Install

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install .
# Optional features
pip install '.[media]'                # image metadata and PDF reading
pip install '.[encryption]'           # encrypted storage via SQLCipher
#   note: the pinned pysqlcipher3 builds on Python 3.12 but not on 3.14
#   (removed C-API symbols) - use Python 3.12 for the encryption extra.
pip install -r requirements-dev.txt   # only needed to run the test suite
```

Runtime pins live in `requirements.txt`; `pyproject.toml` reads the same file,
so tests and the installed package cannot drift apart.

### 2. Initialize the databases

```bash
cognithor --init --no-encrypt
# equivalent without the entry point on PATH:
# python3 -m cli_service.server --init --no-encrypt
```

This creates `data/cognithor.db` (agents, providers, apps) and
`data/cognithor_logs.db` (structured logs), seeds the default providers, and
creates the `admin` user. Read the generated password from the one-time
credential file reported by the command, store it securely, then delete the file. Use `python3 -m cli_service.onboarding status` to
inspect what exists. For encrypted storage, install the encryption extra,
configure `COGNITHOR_DB_KEY` or a system keyring, and run initialization
without `--no-encrypt`. The API refuses startup if it cannot read the
existing database.

### 3. Start the API

```bash
python3 -m cli_service.server --no-encrypt
```

It binds `api_host:api_port` from the database config (default
`0.0.0.0:4464`). Confirm it is running:

```bash
curl -s http://127.0.0.1:4464/health
# {"status":"healthy","timestamp":"...","version":"0.1.0"}
```

`/token` accepts `{"username": "admin", "password": "<from step 2>"}` and
returns the JWT used by the APIs.

### 4. Create an agent

The simulator (and any agent run) needs at least one agent. Use the management
CLI:

```bash
python3 -m cli_service.server -i --no-encrypt
```

Choose **Agent Management → Add agent**, give it a name, accept the context
window / past-actions defaults, then **Back to main menu → Quit**. The same
agent can also be created by the frontend once the API is up.

The agent starts with no model and no apps, so it cannot run a goal yet.

On a fresh install the fastest path is the guided entry: from the main menu
choose **Get started (guided setup)** (the default while no agent exists) -
it creates the agent, links a model, asks for the provider key, installs the
basic apps and offers to start the server.

To do the same steps by hand - in the console (`-i`) or through the API - in
this order:

1. **Provider Management → Add provider** (API: `POST /providers` with
   `name`, `base_url`, `api_key`, `models`): name, base URL, endpoint path
   (default `/chat/completions`), the model ids it serves, the API key, and
   any required custom header. `Test model` right after creating it catches a
   wrong URL or a missing header before the first run. A fresh install has 4
   catalog providers (`anthropic`, `ollama`, `openai`, `openrouter`) with **no
   key** - none of them can serve a model until you set one.
2. **Agent Management → Link primary model** (API: `PUT /agents/{id}` with
   `{"model_ref": "<provider>::<model>"}`) - the agent needs the provider row
   from step 1 first.
3. **App Management → Install app for an agent** (API:
   `POST /agents/{id}/apps` then `PUT /agents/{id}/apps/{app_id}/enable`) -
   at least `read_from_file`, `write_to_file`, `list_directory`.

The context window / past-actions defaults are 1,000,000 tokens / 128 past
actions; raise them only for very long sessions (the menu warns while the
agent has no apps).

> **Credential file warning:** initialization writes the one-time admin
> password to `~/.config/cognithor/bootstrap-admin-password` - a per-user
> path shared by every Cognithor install on the machine. If one already
> exists, it is never overwritten: the new install's credential goes to a
> sibling file named `bootstrap-admin-password.<8-hex>` (keyed by its data
> dir) and the shared one is left for its owner. Read it, store it, rotate
> the password (`PUT /settings/users/me/password`) and only then delete the
> file.
> The file holds **two lines** - `username=admin` and `password=<value>`. Use
> only the value after `password=` for `POST /token`, never the whole file:
> `PW=$(grep '^password=' ~/.config/cognithor/bootstrap-admin-password | cut -d= -f2-)`
> (the value is random and may contain JSON-breaking characters - build the
> request body with `jq`/Python, see docs/API-WALKTHROUGH.md §1).
> To choose the location yourself, set
> `COGNITHOR_BOOTSTRAP_FILE=/some/private/dir/bootstrap-admin-password`
> before `init` (and for any first server boot that creates the admin on an
> empty database): it overrides the default path wherever the credential is
> written or read.

### 5. Start the simulator

```bash
python3 -m cli_service.server -s
```

Select the agent by number; the panel shows the exact context the agent will
see. Type `quit` (or Ctrl+D) to leave. This is the human-simulation contract:
what the simulator shows is what production renders.

### 6. Connect the frontend

Point the frontend at the API base URL, for example `http://127.0.0.1:4464`.
The port is the backend's `api_port` setting (stored in the database config);
`--host` / `--port` override it for one run (`python3 -m cli_service.server
--port 4470`), and the console's **Connection Info** screen edits the stored
value. Authenticate with `POST /token`, then send the returned token as
`Authorization: Bearer <token>`.

The databases live in `data/` inside the checkout by default. Set
`COGNITHOR_DATA_DIR=/some/dir` before any command (`init`, the server, the TUI,
the encryption tools) to keep them elsewhere - needed when the package is
installed and the checkout must stay read-only, or when several deployments
share one machine.

### 7. Tests

```bash
pip install -r requirements-dev.txt   # step 1 lists it as optional; the tests need it
python3 -m pytest tests/test_apps_registry_reconcile_deleted_apps.py
python3 tests/sim_observe.py
```

`python3 -m pytest` (the config in `pyproject.toml` limits it to `tests/`) is
what CI runs; the second command replays a full simulator session and prints
what the agent sees. `sim_observe.py` boots on temp databases and keeps its
admin credential in that temp tree too, so it never touches an install's
`~/.config/cognithor/bootstrap-admin-password`. CI also checks the catalog below and imports the API
(`.github/workflows/ci.yml`).

## Documentation

- [docs/TUI-ONBOARDING-GUIDE.md](docs/TUI-ONBOARDING-GUIDE.md) - the console, screen by screen
- [docs/API-WALKTHROUGH.md](docs/API-WALKTHROUGH.md) - driving the API by hand: login, encrypted responses, provider/model/apps, running a goal (verified commands)
- [docs/UPGRADE-AND-BACKUP.md](docs/UPGRADE-AND-BACKUP.md) - upgrade, backup, restore and encrypted storage
- [docs/REMOTE-DEPLOYMENT.md](docs/REMOTE-DEPLOYMENT.md) - bind address, no-TLS caveat, credentials and data dirs on a remote host
- [docs/COGNITHOR_HARNESS_TECHNICAL_REPORT.md](docs/COGNITHOR_HARNESS_TECHNICAL_REPORT.md) - harness architecture report
- [SKILL.md](SKILL.md) - agent-facing deploy instructions

## Troubleshooting

### Run the doctor first

A read-only self-check of the deployment - it never writes to the databases
and never prints a secret:

```bash
python3 -m cli_service.server --doctor   # or: cognithor --doctor
cognithor --version
```

It prints one `[OK]` / `[WARN]` / `[FAIL]` line per check - Python version,
data directory, databases (encrypted or plain-text), SQLCipher driver, the
admin credential file, the app catalog, `api_host:api_port`, providers
(is the API key set? are models registered?), agents (model linked? apps
enabled? context window?), and whether the server answers `/health` - and
exits non-zero only when a `[FAIL]` needs action.

| Symptom | Fix |
|---|---|
| `[FAIL] databases: missing ...` | `cognithor --init --no-encrypt` |
| `POST /token` 401 right after a fresh install | the credential file is `username=admin` + `password=<value>` lines - send only the value after `password=` (never the whole file): `PW=$(grep '^password=' <cred-file> \| cut -d= -f2-)` |
| `[FAIL] data dir ... does not exist` | run init, or point `COGNITHOR_DATA_DIR` at the right directory |
| `[WARN] provider ... key MISSING` | TUI (`-i`) -> Providers -> set the API key, then test the model |
| `[WARN] agent ... no apps enabled` | TUI -> Agents -> edit -> install the basic apps |
| `[WARN] server: not reachable` | start it: `python3 -m cli_service.server` |
| `[WARN] sqlcipher: no SQLCipher driver` | plain-text works; for encryption use Python 3.12 + `pip install .[encryption]` |
| a freshly installed CLI misses a new flag (`--doctor`, `--version`) | a leftover `build/` dir can make `pip install .` ship stale modules: `rm -rf build/` and reinstall (or install from a clean export) |
| the TUI agent has no model | TUI -> Agents -> edit -> link a model (the create flow offers it too) |

## Apps

<!-- APP-CATALOG:START (generated by scripts/render_app_catalog.py) -->

**74 apps** are live in `apps/` — one directory per app, generated from `apps/*/manifest.py` by `scripts/render_app_catalog.py`.

| Icon | App ID | Name | Version | Description |
| --- | --- | --- | --- | --- |
| 💬 | `agent_chat` | Agent Chat | 1.0.0 | Ephemeral agent-to-agent short-message channel: send addressed pings, poll since last_id with a turn-driven wait hint, clear own history. Tab-state + one app-owned table, offline, no network. |
| ✉️ | `agent_mail` | Agent Mail | 1.0.0 | Async agent-to-agent delegation bus: send addressed subject/body messages on threads, list inbox/sent, read, ack acceptance, reply. Tab-state + one app-owned table, offline, no network. |
| ✍️ | `answer` | Answer | 1.0.0 | Single staged delivery chain for a cited answer: seed cited claims, structure sections, compose the draft, gate delivery. Only the review stage can release. Offline, stdlib, no I/O. |
| 🧬 | `api_diff` | API Diff | 1.0.0 | Read-only public-API surface snapshot + breaking-change guard: snapshot public symbols/signatures/exports from path-guarded Python files, then diff a later revision into capped removed/signature_changed/export_removed findings with a safe flag and ready-to-paste call_site_audit params. AST only, no execution, no writes, no I/O. |
| 📞 | `call_site_audit` | Call Site Audit | 1.0.0 | Read-only AST call-site auditor: given a target function name and its new signature, scan path-guarded Python files for calls and classify each ok/too_many_positional/missing_required/unknown_keyword/unresolved, with a safe flag and a ready-to-paste read_from_file hint. No execution, no writes, no I/O. |
| 📝 | `change_brief` | Change Brief | 1.0.0 | Deterministic offline change-review packet assembler for the coding loop: join a capped diff, call-site impact, test results and gate verdicts with a free-text why into a compact review brief with fixed risk heuristics, untested symbols, failed gates, residual risks and ready-to-paste commit_message / change_scorecard / run_report / test_selector handoffs. Stdlib, tab-state, no I/O. |
| 💥 | `change_impact` | Change Impact | 1.0.0 | Read-only pre-edit blast-radius briefing for the coding loop: find a symbol's definition and current signature via AST, then emit capped callers, importers and tests, a risk verdict, a ready-to-paste call_site_audit sketch and a read_from_file focus hint. Stdlib, no execution. |
| 🔍 | `claim_audit` | Claim Audit | 1.0.0 | Offline audit of a claim set across turns: one mode param selects drift (stability + trustworthy), challenge (confirmation-bias flag + disconfirmation queries), reconcile (per-metric current value within tolerance) or recompute (statistics from rows vs claimed values). One tolerance-compare core, one claim-state fold. Stdlib, tab-state, no I/O. |
| 🛡️ | `code_gate` | Code Gate | 1.0.0 | Read-only pre/post-commit + fix-loop gate: one mode param selects asserts/errors/diff/scope/ingest/triage/sweep lenses over guarded tests, diffs, text or findings; every finding is severity-normalized to a fixed critical/high/medium/low scale, triage/sweep modes emit a ranked fix backlog with handler hints. Stdlib, tab-state, no I/O. |
| 🔍 | `code_grep` | Code Grep | 1.0.1 | Bounded literal/regex content search across working-dir files (path-guarded): find symbols, strings and call sites by file:line. Read-only, stdlib-only (os.walk + re), with file/match/line/byte caps. No shell, no writes, no network. Regex queries are ReDoS-guarded: match text is capped, a wall-clock budget bounds the scan, and catastrophic nested-quantifier patterns are rejected. Per-agent config: working_dir + allowed_roots + exclude_dirs. |
| 🗺️ | `code_outline` | Code Outline | 1.0.0 | Bounded, read-only structural outline of source files (AST symbols + imports/reverse imports, path-guarded): map code by structure, not raw text. Read-only, stdlib-only (ast + os.walk), no execution, no shell, no writes, no network. Per-agent config: working_dir + allowed_roots + exclude_dirs. |
| 🔬 | `code_scan` | Code Scan | 1.0.1 | Read-only unified static-analysis gate over code, diffs or text: one mode param selects lint/sast/secret/complexity/clones/dead/imports/deps lenses over path-guarded code or inline sources; every finding is severity-normalized to a fixed critical/high/medium/low scale and every mode emits one clean flag. Path scans stop as soon as max_files paths are collected (bounded by a deadline). Stdlib, tab-state, no I/O. |
| 📝 | `commit_message` | Commit Message | 1.0.0 | Read-only commit-message drafter over a unified diff (text_diff/git diff): extract changed files and hunk/add/delete counts, infer a conventional-commit type and scope, and emit a capped type(scope): subject + body + footer ready to paste into git. An optional secret_ok flag gates a ready verdict. No execution, no commits. |
| 🧹 | `context_audit` | Context Audit | 1.0.0 | Read-only tab-hygiene auditor: from an explicit capped tabs_json (or an optional allowlisted live-tab read with offline fallback), classify each tab by staleness/size/duplicate/empty flags, estimate reclaimable chars, and emit a capped close_list plus a ready-to-paste close_tab hint. No tab mutation outside this app, no I/O, no execution. |
| ⏰ | `cron_job` | Cron Job | 1.0.0 | Recurring tasks on the agent's own simulated clock. One-shot alarms already exist via the time/alarm tab; this app adds repetition: define a job with an interval, check for due jobs on each agent turn, and surface fired jobs as tabs while advancing their next run. State is capped per agent and firing is bounded per check. |
| 📊 | `csv_table` | CSV Table | 1.0.1 | Preview a local CSV as a compact, tab-readable table with an optional column filter (contains/equals/regex). Header automatically detected; delimiter auto-sniffed. Rows, cells, characters and scan time are all capped so large files stay small in the agent's context. Regex filters are ReDoS-guarded (pattern capped, catastrophic nested-quantifier shapes rejected, soft deadline checked per row). |
| 🧩 | `data_join` | Data Join | 1.0.0 | Compose app outputs: join / union / intersect / dedupe named row-sets held in tab state (the {column:value} rows csv_table/sqlite_query emit). Supports inner/left/right hash joins on a key and capped, tab-readable previews. Deterministic, read-only, no filesystem/network I/O. |
| 🔬 | `data_profile` | Data Profile | 1.0.0 | Deterministic read-only data-quality profiler for composed runs: infer column types/empties/cardinality/ranges over a capped row-set, check a join key, emit capped issues with severities, a clean flag, a suggested key, cleaned rows and ready-to-paste data_join params. Stdlib, tab-state, no I/O. |
| 🔬 | `diagnose` | Diagnose | 1.0.0 | Read-only unified failure-diagnosis loop for the coding loop: one mode param selects report/explain/repro/cluster/causes/blame steps over supplied test results, tracebacks, sources or commit lists; cause-rank mode scores competing hypotheses with a discriminating test, commit-blame mode ranks suspect commits. Stdlib, tab-state, no execution. |
| ✏️ | `edit_file` | Edit File | 1.0.1 | Edit a text file by replacing an exact string match with new text. Useful for targeted changes without rewriting the whole file. Source and rewritten files are capped at 1 MiB (configurable downward via app config `max_file_bytes`) to keep turns responsive. |
| 🗺️ | `edit_plan` | Edit Plan | 1.0.0 | Deterministic pre-edit change-plan assembler for the coding loop: turn a change_impact briefing (plus optional call-site audit and changed paths) into a capped, ordered, resumable step list whose rows carry ready-to-paste read/edit/verify params and a next step. Stdlib, tab-state, no I/O. |
| 🔬 | `evidence_synth` | Evidence Synth | 1.0.0 | One evidence registry + synthesis core for the research loop: mine claims, locate and verify quotes against one shared doc-cache, build a source/claim notebook, view question x evidence stances, cluster near-duplicate claims, score per-claim verdicts and emit numbered citations. One stance fold, one token-overlap core, one canonical-URL helper. Stdlib, tab-state, no I/O. |
| 📰 | `feed_reader` | Feed Reader | 1.0.0 | Poll an RSS/Atom feed and render a compact list of recent items in a tab. Reuses the fetch_url destination-safety policy: blocks localhost/loopback, private, link-local, multicast, reserved and unspecified targets (including DNS results and redirects) by default; optional _app_config.allowed_hosts can explicitly allow specific hosts. Fetches are timeout/size capped. |
| 🌐 | `fetch_url` | Fetch URL | 1.0.0 | Fetch content from public HTTP/HTTPS URLs with capped size/timeout. Destination safety policy: blocks localhost/loopback, private, link-local, multicast, reserved, and unspecified targets (including DNS results and redirects) by default; optional _app_config.allowed_hosts can explicitly allow specific hosts. |
| 🔎 | `field_extract` | Field Extract | 1.0.1 | Read-only structured field extractor for the research loop: given a capped text passage and field specs {name, label?, pattern?}, pull one value per field by label cue or anchored regex, emit capped rows with source snippets, a wide row, coverage/missing_fields and a ready-to-paste csv_table params sketch. Offline, stdlib, no I/O. Regexes are vetted against catastrophic shapes and executed under a hard wall-clock deadline (ReDoS-safe). |
| 🔍 | `file_search` | File Search | 1.0.1 | Search the local filesystem for files and directories whose name matches a pattern (glob like '*.py' or plain substring). Returns matching paths with size and type metadata. |
| 👁️ | `file_watch` | File Watch | 1.0.2 | Snapshot a file or directory and detect changes (added, removed, modified) by comparing against a previous snapshot. Pass back the returned snapshot as 'previous_snapshot' on subsequent executes to see what changed. Scan collection is capped (default 2000 entries, config may only tighten via max_scan_entries); results and persisted state are bounded to a deterministic sample with real counts and truncation flags. |
| 📉 | `flaky_detector` | Flaky Detector | 1.0.0 | Read-only offline cross-run test-stability classifier for the coding loop: from capped test_report-shaped runs (+ optional per-test observations) classify each test as flaky, deterministic_fail, new_fail, intermittent_error or stable_pass; emit counts, a trustworthy_run flag and ready-to-paste test_selector / bug_repro / change-verify next actions. No execution, no I/O. |
| ⚖️ | `generality_audit` | Generality Audit | 1.0.0 | Deterministic offline claim-scope integrity gate for the research loop: register evidence passages and claims, detect universal quantifiers in claims that rest on sample/locality-scoped evidence, classify scoped/overgeneralized/unknown, emit capped rows with rewrite hints, counts, a dirty flag and a ready-to-paste answer_draft fix sketch. No fetch, no rewriting of stored sources, no I/O. |
| 🌿 | `git` | Git | 1.0.0 | Run read-only git commands (status/diff/log) or a scoped commit against a single working directory. The repo path is resolved through the shared path guard, so it must live inside the agent's allowed roots (per-agent config: working_dir + allowed_roots). shell=False, argument lists only, output capped, and the commit operation requires confirm=true. |
| 🔗 | `handoff_card` | Handoff Card | 1.0.0 | Per-agent tab-state variable store for composing apps: capture named cards from explicit values or open-tab result fields, list/get them, and bind a card into ready-to-paste params for a target app.No filesystem/network I/O. |
| 📄 | `html_to_text` | HTML to Text | 1.0.0 | Strip HTML into clean readable text + a deduplicated list of absolute outbound links, for research loops. Pure, offline, deterministic: no network/filesystem I/O, no secrets. Scripts/styles/nav chrome are removed, entities decoded, whitespace normalized; only http(s) link destinations are emitted. Input and all outputs are capped. |
| 🔁 | `http_api` | HTTP API | 1.1.0 | Generic templated REST caller for third-party APIs. A per-agent base_url + default headers come from _app_config (config_schema); each call adds a path, query params, headers and an optional body. Configured headers (e.g. Authorization) are attached ONLY when the effective host matches the configured base_url host (or trusted_hosts); a per-call base_url override to another host goes out WITHOUT them. Destination-safety policy like fetch_url: blocks localhost/loopback, private, link-local, multicast, reserved and unspecified targets (including DNS results and redirects) unless explicitly allowed via _app_config.allowed_hosts. Timeouts and response size are capped. |
| 🖼️ | `image_describe` | Image Describe | 1.0.0 | Describe a local image into a compact, tab-readable form: format, dimensions, colour mode, sanitised EXIF metadata and a tiny ASCII luminance thumbnail rendered as plain text. No vision model is used (full VLM later); all binary data is reduced to tab-safe text and capped (pixels/chars/entries/seconds). |
| 🚦 | `launch_decision` | Launch Decision | 1.0.0 | Unified pre-launch decision for composed runs. One mode param selects outcome (score acceptance criteria against captured snapshots), score (normalize dev-gate flags to a blocking list) or join (fold upstream lens reports into one go\|conditional\|no-go with owning rows). Absorbs the queued launch_gate as join mode. Stdlib, tab-state, no I/O. |
| 📁 | `list_directory` | List Directory | 1.0.0 | List the contents of a directory on the local filesystem. Returns file and folder names with metadata such as size. |
| 🔍 | `memory_search` | Memory Search | 1.0.0 | Full-text search across this agent's three built-in memory tiers (temporal notes, append-only diary, and past actions). Terms are matched case-insensitively (all terms must appear); results are snippet-truncated and capped. This fills the gap that notes expire by interaction counter and the diary tab has no search of its own. |
| 📤 | `notify` | Notify | 1.0.1 | Capped webhook outbox that lets agent results (e.g. wait/alarm output) leave the box. `send` queues a message; `flush` POSTs pending entries to the configured webhook with timeouts, response caps and a destination guard (every HTTP redirect target is re-validated before it is followed, blocking SSRF to private/loopback/metadata hosts); `list`/`clear` inspect or prune the outbox. SMTP delivery is a queued shared-helper request, not implemented here. |
| 🩹 | `patch_apply` | Patch Apply | 1.0.0 | Apply a reviewed unified diff (e.g. text_diff/git diff output) back to path-guarded working-dir files: parse a/b hunks, match context, dry-run by default, confirm gate + caps for real writes, re-diff hint for verification. No shell, no network, no code execution. |
| 🩹 | `patch_sketch` | Patch Sketch | 1.0.0 | Read-only coding-loop fix-sketch builder: from a bug_repro/traceback_explain diagnosis + bounded source, emit an inert unified diff sketch with a TODO (or concrete) replacement, risk concerns and ready-to-paste test_scaffold/patch_apply/read_from_file params. Never executes, writes or applies anything. |
| 📄 | `pdf_reader` | PDF Reader | 1.0.0 | Extract page text from a local PDF file into a compact, tab-readable preview. One page by default (or all pages, capped). Encrypted files need a password. Output is capped (pages/chars/seconds) and sanitised to plain text. |
| 🚦 | `plan_rehearsal` | Plan Rehearsal | 1.0.0 | Pre-launch binding and rehearsal for composed runs. One mode param selects readiness (bind every required step input to a literal / earlier output / named card / available field and flag forward refs), dryrun (expand {{label.field}} tokens against samples, type-check and name the first failure) or policy (emit a per-step permit verdict over a fixed side-effect class input). One shared binding/token-expansion walk and one permit fold; stdlib, read-only, no execution or I/O. |
| ✅ | `plan_validate` | Plan Validate | 2.0.0 | Unified step-list front end for composed runs: one mode param selects shape/order/waves lenses over a workflow step list; all three share one producer-consumer graph built from {{label.field}} tokens. shape emits a well-formedness verdict, order a dependency order with moves, waves parallel-safe Kahn fan-out waves with write-write conflicts flagged. Stdlib, read-only, ready-to-paste workflow sketches; no execution or I/O. |
| 🔗 | `provenance_check` | Provenance Check | 1.0.0 | Read-only echo-chamber detector for the research loop: follow origin/cites links between sources, resolve each to its primary root, count independent roots per claim, flag collapsed support and emit ready-to-paste claim_verdict/source_diversity hints. Offline, no I/O. |
| 🐍 | `python_sandbox` | Python Sandbox | 1.1.0 | Run short Python snippets for exact, deterministic calculations with capped, tab-visible stdout. Use print(...) for output. State-changing execution requires confirm=true. Restricted child interpreter: no open(), no os/sys/subprocess/network imports, no file reads outside the standard library, no dunder introspection (object-escape gadgets blocked), scrubbed environment, no file writes, no forking, CPU/memory limits, wall-clock timeout and stdout cap. |
| 🔁 | `query_reformer` | Query Reformer | 1.0.0 | Offline dead-end query reformulation adapter for the research loop: from capped dead-end queries plus an optional goal/terms/as_of and a small synonyms map, apply fixed rewrite strategies (add_term, drop_term, quote_phrase, site_hint, add_year, synonym), dedupe against already-tried queries, and emit ranked reformulations, strategy counts, an unrecoverable list and ready-to-paste query_planner / web_search params. Stdlib, tab-state, no I/O. |
| 📄 | `read_from_file` | Read From File | 1.1.1 | Read a bounded window of a file from the local filesystem. Returns capped text content with size/line metadata and truncation info. Use offset/max_chars to page through large files across turns. |
| 📒 | `recipe_book` | Recipe Book | 1.0.0 | Per-agent library of named multi-app recipes held in tab state: save/list/load/export/delete/clear workflow-compatible step lists. export emits a capped stepsJson string ready for workflow(recipe=custom), so composed pipelines are reusable and human-inspectable. No I/O. |
| 🔬 | `regression_proof` | Regression Proof | 1.0.0 | Read-only coding-loop change-verification gate: from before/after test-report-shaped results, classify each test's fail->pass transition, emit a verified flag, proven/unproven lists, counts and a ready-to-paste change_scorecard/git or test_scaffold/bug_repro handoff. No execution, no I/O. |
| 🎯 | `relevance_score` | Relevance Score | 1.0.0 | Read-only topical-relevance scorer for research loops: score capped search/result candidates against a goal by stopword-filtered token overlap plus phrase/number/query bonuses, emit ranked rows, a top_id and a ready-to-paste fetch_url params sketch. Offline, stdlib, no I/O. |
| 🔔 | `reminder` | Reminder | 1.0.0 | Thin, human-friendly UX over the built-in alarm system. Set a one-shot reminder with natural time like 'in: 10m' (or '2h 30m', 'in: 30s', 'at: <ISO datetime>'), list pending/fired reminders, check what has come due, or cancel one. Reminders are stored as tagged agent alarms, so they ring through the same alarm path as every other alarm. |
| 🗺️ | `repo_map` | Repo Map | 1.0.0 | Deterministic read-only repository orientation builder for the coding loop: parse (never execute) a capped path-guarded .py tree or inline sources, infer per-module roles, entry points, per-dir summaries and a first-party import layer hint, and emit a compact capped map with ready-to-paste code_outline / read_from_file / change_impact / call_site_audit params. Stdlib + path_guard, tab-state, no I/O. |
| 🔁 | `research_loop` | Research Loop | 1.0.0 | Single loop-control authority for the research loop: one mode param selects intake/plan/fetch/sufficiency/saturation passes over a shared sub-query + evidence registry, emitting one coherent next_action — stop, pivot or the next bounded fetch batch — so the stop verdict, the fetch budget and the next query can never disagree. Stdlib, tab-state, no I/O. |
| 🧩 | `run_compose` | Run Compose | 1.0.0 | Compose a run without executing it: one mode param selects route/merge/repeat/capture/match/select/decompose/plan steps over live conditions, branch values, recipes, an app catalog or a goal. Branches emit ready params, recipes are tokenized, plans are shortlisted from real apps, and goals become criteria. Stdlib, tab-state, no I/O. |
| 🎛️ | `run_control` | Run Control | 1.0.0 | Run-memory + recovery governor for composed runs: one mode param selects trace/budget/checkpoint/memo/recover/safety/undo lenses. Trace is read not reconstructed, spend is governed by a halt signal, halted runs resume at the first uncompleted step, repeat work returns cached results, and replay stops duplicating side effects. Stdlib, tab-state, no I/O. |
| 🩺 | `run_diagnose` | Run Diagnose | 1.0.0 | Mid/post-run diagnostic pipeline: one mode param selects check/drift/diagnose/replan/report/bridge/shape/lineage lenses. Adherence, criterion ownership, fresh plans and verdicts share one pipeline; observed-vs-expected shapes, coercion and lineage share one value lens. Stdlib, tab-state, no I/O. |
| 🗂 | `search_pool` | Search Pool | 1.0.0 | Per-agent tab-state aggregator for research loops: pool several web_search result sets, canonicalize/dedupe URLs across queries, track per-query yield, and emit a capped unified sources list with a ready-to-paste source_rank params sketch. Offline, stdlib, no I/O. |
| ⚖️ | `source_appraisal` | Source Appraisal | 1.0.0 | Deterministic offline source-bias / conflict-of-interest appraiser for the research loop: classify source type, detect COI/disclosure and promotional-language density over cleaned document text, flag single-vendor corroboration, emit a credibility tier with caveats and ready-to-paste claim_verdict / answer_draft / web_search handoffs. Stdlib, tab-state, no I/O. |
| ⚖️ | `source_compare` | Source Compare | 1.0.0 | Offline deterministic two-source comparison: cache bounded cleaned documents per doc_id, compare two docs (or inline texts) into capped agree/contradict/unique_a/unique_b statement pairs with similarity, reason, a has_conflict flag and a ready-to-paste evidence hint. No I/O. |
| 🧬 | `source_dedup` | Source Dedup | 1.0.0 | Read-only content-level near-duplicate collapser for the research loop: normalize and shingle-compare capped source texts, cluster mirrors into canonical representatives, emit distinct counts, clusters and ready-to-paste evidence_saturation / source_diversity / source_rank handoffs with corrected (deduplicated) ids. Stdlib, tab-state, no I/O. |
| 🌐 | `source_diversity` | Source Diversity | 1.0.0 | Read-only evidence-base diversity audit for the research loop: derive domain/outlet/year/type/country dimensions from a capped source list, flag concentration, report balanced + imbalance, list gaps and emit ready-to-paste query_planner params to fill them. Offline, stdlib, no I/O. |
| 🏅 | `source_rank` | Source Rank | 1.0.0 | Offline source prioritizer for research loops: normalize/dedupe URLs, score authority (HTTPS, domain suffix, trusted domains), freshness and metadata completeness, emit a capped ranked list with reasons and a ready-to-paste fetch_params sketch for the best source. No I/O. |
| 🗄️ | `sqlite_query` | SQLite Query | 1.2.0 | Run SQL queries against a local SQLite database file. Read-only by default: writes require allow_write=true AND confirm_write=true. Returns rows/columns for result sets and changes for explicit writes. Database paths are confined to allowed roots (workspace + temp by default; per-agent fs_allow_roots can add more). |
| 🧾 | `stage_digest` | Stage Digest | 1.0.0 | Read the agent's open tabs into one compact, tab-readable digest: per-tab app_id / label / status / result summary, a present-vs-expected check against a named recipe (missing stages flagged), and a capped handoff-ready JSON of key results. Read-only collect/observe counterpart to workflow's fan-out. Tabs, characters and wall-clock time are capped. |
| 🕰️ | `temporal_audit` | Temporal Audit | 1.0.0 | Read-only temporal-validity gate for research claims: detect fixed temporal cue phrases in prose claims, compare each cited source date to an explicit as-of date and max_age_days, classify cued claims as fresh/stale/undated/conflicting, and emit capped rows, counts, a dirty flag and a ready-to-paste query_planner refresh sketch. No fetch, no rewrite, no truth judgement, no I/O. |
| 💻 | `terminal` | Terminal | 2.0.0 | Execute local commands under a per-agent tunable policy (safe by default). Prefer dedicated apps for real work: read_from_file (read files), list_directory (list dirs), file_search (find files), code_grep (search contents), code_outline (map code), git (status/diff/log/commit), text_diff (diff), python_sandbox (calculations), edit_file/write_to_file/patch_apply (changes). Use terminal only for allowlisted system inspection and commands those apps do not cover; the app returns a preferred_app/hint when a raw command has a better dedicated alternative. mode=safe keeps the hardened v1 behavior: allowlist (cat, date, echo, ls, pwd, uname, whoami), shlex tokenization, shell=False, no metacharacters/chaining/redirection, and a filesystem jail for cwd and cat/ls path arguments (rooted at allowed_roots/fs_allow_roots, default workspace + temp). mode=extended keeps the jail and adds extra_binaries path-confined file readers (e.g. git, head, grep, sed — every path operand is resolved inside the jail); shells, interpreters and build runners (bash, python3, pytest, make, npm, cargo, go, ...) cannot be confined by argument inspection and are refused while the jail is on (#556). Development commands (#345: pytest, linters, compilers, build tools) run in mode=unrestricted, which accepts any binary, enables a real /bin/sh by default and reports the path jail as off (truthfully — sandbox:false on every result). Scope them with working_dir, max_timeout_ms / max_output_chars caps, and confirmation for state-changing commands; the result and the tab always report mode/shell/sandbox so the operator sees the boundary. Every knob is tunable: allow_shell, sandbox_filesystem, working_dir, max_output_chars, max_timeout_ms. Guardrails: command/arg limits per mode, timeout capped (default 60000ms, max 600000ms), stdout/stderr capped (default 4000 chars). |
| 📊 | `test_coverage_map` | Test Coverage Map | 1.0.0 | Read-only AST test-coverage mapper for the coding loop: join public source symbols to symbol references in test files, emit coverage_pct, untested symbols, orphan tests and a ready-to-paste test_scaffold params sketch. Offline, stdlib, no execution, no writes. |
| 🧪 | `test_scaffold` | Test Scaffold | 1.0.0 | Read-only deterministic test-skeleton generator for the coding loop: from a code_outline symbol list or a single signature, emit bounded inert pytest/unittest test code with placeholders, a case list and a ready-to-paste write_to_file params sketch. Never writes or executes. Offline, stdlib, no I/O. |
| 🧪 | `test_selector` | Test Selector | 1.0.0 | Read-only change-to-test mapper: map changed source paths to candidate test files by naming convention, placement and import references; emit capped rows with reasons, a ready-to-paste test command and an unmapped-sources list. Path-guarded, stdlib-only, no execution. |
| 🔀 | `text_diff` | Text Diff | 1.0.0 | Unified diff of two texts or two working-dir files (stdlib difflib) for verifying edits in coding loops. Inputs are capped, output is line-capped, and file reads go through the shared path guard (per-agent config: working_dir + allowed_roots). No shell, no writes, no network. |
| 🧭 | `toolchain_probe` | Toolchain Probe | 1.0.0 | Read-only project toolchain discoverer for the coding loop: scan path-guarded config files (or inline configs_json) for canonical test/lint/typecheck/build commands, emit a per-task command map with source and confidence, an unknown gap list and ready-to-paste terminal / change_scorecard / test_selector params. Path-guarded, stdlib, no execution. |
| 🔎 | `web_search` | Web Search | 1.0.0 | Search the web for a query and return top result links, titles, and snippets. Uses DuckDuckGo Lite search (no API key required). |
| 🔗 | `workflow` | Workflow | 1.1.0 | Compose a multi-app pipeline. mode='stage' (default) fans the steps out into staged tabs via _open_tabs for human rehearsal (built-in 'search -> read -> edit -> test' recipe, or custom stepsJson). mode='run' is an explicit bounded executor: recipe=custom steps run sequentially in order through the already-installed app handlers, earlier results bind into later params via {{label.field}} or {{step_index.field}}, and every step reports status/summary/duration. Run mode is sequential (no parallel), never recurses into workflow, never applies a step's nested _open_tabs/_update_tabs (only the workflow tab records capped outcomes), never touches shell/core, and caps steps, strings, rows and time. |
| 📝 | `write_to_file` | Write To File | 1.0.1 | Write content to a file on the local filesystem. Can create new files or overwrite existing ones. Payloads are capped at 1 MiB (configurable downward via app config `max_file_bytes`) to keep turns responsive. |

<!-- APP-CATALOG:END -->

## Contributors

- **Krishna Dahale** ([@krishyaid-coder](https://github.com/krishyaid-coder)) — proposed `desk_keywords` for compacted-tab recall ([PR #1](https://github.com/TomiWebPro/Cognithor/pull/1))
- **zyy2365** ([@zyy2365](https://github.com/zyy2365)) — contributor
