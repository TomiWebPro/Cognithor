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
- On Debian/Ubuntu, two runtime/system libraries: `libsqlcipher-dev` is needed
  only to build the optional encrypted-SQLite driver, `libzbar0` for image
  metadata:

  ```bash
  sudo apt-get install -y build-essential libsqlcipher-dev libzbar0
  ```

### 1. Install

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install -r requirements-dev.txt   # only needed to run the test suite
```

Runtime pins live in `requirements.txt`; `pyproject.toml` reads the same file,
so tests and the installed package cannot drift apart.

### 2. Initialize the databases

```bash
python3 -m cli_service.onboarding init --no-encrypt
```

This creates `data/cognithor.db` (agents, providers, apps) and
`data/cognithor_logs.db` (structured logs), seeds the default providers, and
creates the `admin` user. **The generated admin password is printed once** —
store it before continuing. Use `python3 -m cli_service.onboarding status` to
inspect what exists. Drop `--no-encrypt` to use SQLCipher (requires
`pysqlcipher3` and `libsqlcipher-dev`).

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

Choose **Agent Management → Create agent**, give it a name, accept the context
window / past-actions defaults, then **Back to main menu → Quit**. The same
agent can also be created by the frontend once the API is up.

### 5. Start the simulator

```bash
python3 -m cli_service.server -s
```

Select the agent by number; the panel shows the exact context the agent will
see. Type `quit` (or Ctrl+D) to leave. This is the human-simulation contract:
what the simulator shows is what production renders.

### 6. Connect the frontend

Point the frontend at the API base URL, for example `http://127.0.0.1:4464`
(the port is the backend's `api_port` setting; change it from the CLI's
**Connection Info** menu). Authenticate with `POST /token`, then send the
returned token as `Authorization: Bearer <token>`.

### 7. Tests

```bash
python3 -m pytest tests/test_apps_registry_reconcile_deleted_apps.py
python3 tests/sim_observe.py
```

`python3 -m pytest` (the config in `pyproject.toml` limits it to `tests/`) is
what CI runs; the second command replays a full simulator session and prints
what the agent sees. CI also checks the catalog below and imports the API
(`.github/workflows/ci.yml`).

## Apps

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
| 🔍 | `code_grep` | Code Grep | 1.0.0 | Bounded literal/regex content search across working-dir files (path-guarded): find symbols, strings and call sites by file:line. Read-only, stdlib-only (os.walk + re), with file/match/line/byte caps. No shell, no writes, no network. Per-agent config: working_dir + allowed_roots + exclude_dirs. |
| 🗺️ | `code_outline` | Code Outline | 1.0.0 | Bounded, read-only structural outline of source files (AST symbols + imports/reverse imports, path-guarded): map code by structure, not raw text. Read-only, stdlib-only (ast + os.walk), no execution, no shell, no writes, no network. Per-agent config: working_dir + allowed_roots + exclude_dirs. |
| 🛡️ | `code_gate` | Code Gate | 1.0.0 | Read-only pre/post-commit + fix-loop gate: one mode param selects asserts/errors/diff/scope/ingest/triage/sweep lenses over guarded tests, diffs, text or findings; every finding is severity-normalized to a fixed critical/high/medium/low scale, triage/sweep modes emit a ranked fix backlog with handler hints. Stdlib, tab-state, no I/O. |
| 🔬 | `code_scan` | Code Scan | 1.0.0 | Read-only unified static-analysis gate over code, diffs or text: one mode param selects lint/sast/secret/complexity/clones/dead/imports/deps lenses over path-guarded code or inline sources; every finding is severity-normalized to a fixed critical/high/medium/low scale and every mode emits one clean flag. Stdlib, tab-state, no I/O. |
| 📝 | `commit_message` | Commit Message | 1.0.0 | Read-only commit-message drafter over a unified diff (text_diff/git diff): extract changed files and hunk/add/delete counts, infer a conventional-commit type and scope, and emit a capped type(scope): subject + body + footer ready to paste into git. An optional secret_ok flag gates a ready verdict. No execution, no commits. |
| 🧹 | `context_audit` | Context Audit | 1.0.0 | Read-only tab-hygiene auditor: from an explicit capped tabs_json (or an optional allowlisted live-tab read with offline fallback), classify each tab by staleness/size/duplicate/empty flags, estimate reclaimable chars, and emit a capped close_list plus a ready-to-paste close_tab hint. No tab mutation outside this app, no I/O, no execution. |
| 🧾 | `contract_diff` | Contract Diff | 1.0.0 | Read-only app I/O contract differ for composed runs: compare a baseline shape to an observed shape, infer types, report added/removed/retyped/renamed keys with a breaking flag and compatible score, and emit ready-to-paste param_bridge/plan_dryrun fixes. Offline, stdlib, no I/O. |
| 📒 | `contract_ledger` | Contract Ledger | 1.0.0 | Per-agent tab-state registry of observed app I/O contracts for composing apps: record {app_id, params, result_json} observations, derive accepts/produces key lists, resolve {{label.field}} tokens and emit ready-to-paste plan_dryrun samples/produces and param_bridge mapping_json. Offline, no I/O. |
| 🔗 | `criterion_trace` | Criterion Trace | 1.0.0 | Read-only criterion-to-evidence tracer for composed runs: join a goal_gate criteria set to a run_log trace (plus step_check/handoff_card observations) by explicit links or field-token overlap, classify each criterion satisfied/partial/unsatisfied/unknown, emit a redo_queue and ready-to-paste run_checkpoint / failure_recovery / edit_plan / goal_gate repair handoffs. Stdlib, tab-state, no I/O. |
| ⏰ | `cron_job` | Cron Job | 1.0.0 | Recurring tasks on the agent's own simulated clock. One-shot alarms already exist via the time/alarm tab; this app adds repetition: define a job with an interval, check for due jobs on each agent turn, and surface fired jobs as tabs while advancing their next run. State is capped per agent and firing is bounded per check. |
| 📊 | `csv_table` | CSV Table | 1.0.0 | Preview a local CSV as a compact, tab-readable table with an optional column filter (contains/equals/regex). Header automatically detected; delimiter auto-sniffed. Rows, cells, characters and scan time are all capped so large files stay small in the agent's context. |
| 🧩 | `data_join` | Data Join | 1.0.0 | Compose app outputs: join / union / intersect / dedupe named row-sets held in tab state (the {column:value} rows csv_table/sqlite_query emit). Supports inner/left/right hash joins on a key and capped, tab-readable previews. Deterministic, read-only, no filesystem/network I/O. |
| 🔬 | `data_profile` | Data Profile | 1.0.0 | Deterministic read-only data-quality profiler for composed runs: infer column types/empties/cardinality/ranges over a capped row-set, check a join key, emit capped issues with severities, a clean flag, a suggested key, cleaned rows and ready-to-paste data_join params. Stdlib, tab-state, no I/O. |
| 🔬 | `diagnose` | Diagnose | 1.0.0 | Read-only unified failure-diagnosis loop for the coding loop: one mode param selects report/explain/repro/cluster/causes/blame steps over supplied test results, tracebacks, sources or commit lists; cause-rank mode scores competing hypotheses with a discriminating test, commit-blame mode ranks suspect commits. Stdlib, tab-state, no execution. |
| ✏️ | `edit_file` | Edit File | 1.0.0 | Edit a text file by replacing an exact string match with new text. Useful for targeted changes without rewriting the whole file. |
| 🗺️ | `edit_plan` | Edit Plan | 1.0.0 | Deterministic pre-edit change-plan assembler for the coding loop: turn a change_impact briefing (plus optional call-site audit and changed paths) into a capped, ordered, resumable step list whose rows carry ready-to-paste read/edit/verify params and a next step. Stdlib, tab-state, no I/O. |
| 🔬 | `evidence_synth` | Evidence Synth | 1.0.0 | One evidence registry + synthesis core for the research loop: mine claims, locate and verify quotes against one shared doc-cache, build a source/claim notebook, view question x evidence stances, cluster near-duplicate claims, score per-claim verdicts and emit numbered citations. One stance fold, one token-overlap core, one canonical-URL helper. Stdlib, tab-state, no I/O. |
| 📰 | `feed_reader` | Feed Reader | 1.0.0 | Poll an RSS/Atom feed and render a compact list of recent items in a tab. Reuses the fetch_url destination-safety policy: blocks localhost/loopback, private, link-local, multicast, reserved and unspecified targets (including DNS results and redirects) by default; optional _app_config.allowed_hosts can explicitly allow specific hosts. Fetches are timeout/size capped. |
| 🌐 | `fetch_url` | Fetch URL | 1.0.0 | Fetch content from public HTTP/HTTPS URLs with capped size/timeout. Destination safety policy: blocks localhost/loopback, private, link-local, multicast, reserved, and unspecified targets (including DNS results and redirects) by default; optional _app_config.allowed_hosts can explicitly allow specific hosts. |
| 🔎 | `field_extract` | Field Extract | 1.0.0 | Read-only structured field extractor for the research loop: given a capped text passage and field specs {name, label?, pattern?}, pull one value per field by label cue or anchored regex, emit capped rows with source snippets, a wide row, coverage/missing_fields and a ready-to-paste csv_table params sketch. Offline, stdlib, no I/O. |
| 🔍 | `file_search` | File Search | 1.0.0 | Search the local filesystem for files and directories whose name matches a pattern (glob like '*.py' or plain substring). Returns matching paths with size and type metadata. |
| 👁️ | `file_watch` | File Watch | 1.0.0 | Snapshot a file or directory and detect changes (added, removed, modified) by comparing against a previous snapshot. Pass back the returned snapshot as 'previous_snapshot' on subsequent executes to see what changed. |
| 📉 | `flaky_detector` | Flaky Detector | 1.0.0 | Read-only offline cross-run test-stability classifier for the coding loop: from capped test_report-shaped runs (+ optional per-test observations) classify each test as flaky, deterministic_fail, new_fail, intermittent_error or stable_pass; emit counts, a trustworthy_run flag and ready-to-paste test_selector / bug_repro / change-verify next actions. No execution, no I/O. |
| ⚖️ | `generality_audit` | Generality Audit | 1.0.0 | Deterministic offline claim-scope integrity gate for the research loop: register evidence passages and claims, detect universal quantifiers in claims that rest on sample/locality-scoped evidence, classify scoped/overgeneralized/unknown, emit capped rows with rewrite hints, counts, a dirty flag and a ready-to-paste answer_draft fix sketch. No fetch, no rewriting of stored sources, no I/O. |
| 🌿 | `git` | Git | 1.0.0 | Run read-only git commands (status/diff/log) or a scoped commit against a single working directory. The repo path is resolved through the shared path guard, so it must live inside the agent's allowed roots (per-agent config: working_dir + allowed_roots). shell=False, argument lists only, output capped, and the commit operation requires confirm=true. |
| 🔗 | `handoff_card` | Handoff Card | 1.0.0 | Per-agent tab-state variable store for composing apps: capture named cards from explicit values or open-tab result fields, list/get them, and bind a card into ready-to-paste params for a target app.No filesystem/network I/O. |
| 📄 | `html_to_text` | HTML to Text | 1.0.0 | Strip HTML into clean readable text + a deduplicated list of absolute outbound links, for research loops. Pure, offline, deterministic: no network/filesystem I/O, no secrets. Scripts/styles/nav chrome are removed, entities decoded, whitespace normalized; only http(s) link destinations are emitted. Input and all outputs are capped. |
| 🔁 | `http_api` | HTTP API | 1.0.0 | Generic templated REST caller for third-party APIs. A per-agent base_url + default headers come from _app_config (config_schema); each call adds a path, query params, headers and an optional body. Destination-safety policy like fetch_url: blocks localhost/loopback, private, link-local, multicast, reserved and unspecified targets (including DNS results and redirects) unless explicitly allowed via _app_config.allowed_hosts. Timeouts and response size are capped. |
| 🖼️ | `image_describe` | Image Describe | 1.0.0 | Describe a local image into a compact, tab-readable form: format, dimensions, colour mode, sanitised EXIF metadata and a tiny ASCII luminance thumbnail rendered as plain text. No vision model is used (full VLM later); all binary data is reduced to tab-safe text and capped (pixels/chars/entries/seconds). |
| 🚦 | `launch_decision` | Launch Decision | 1.0.0 | Unified pre-launch decision for composed runs. One mode param selects outcome (score acceptance criteria against captured snapshots), score (normalize dev-gate flags to a blocking list) or join (fold upstream lens reports into one go\|conditional\|no-go with owning rows). Absorbs the queued launch_gate as join mode. Stdlib, tab-state, no I/O. |
| 📁 | `list_directory` | List Directory | 1.0.0 | List the contents of a directory on the local filesystem. Returns file and folder names with metadata such as size. |
| 🔍 | `memory_search` | Memory Search | 1.0.0 | Full-text search across this agent's three built-in memory tiers (temporal notes, append-only diary, and past actions). Terms are matched case-insensitively (all terms must appear); results are snippet-truncated and capped. This fills the gap that notes expire by interaction counter and the diary tab has no search of its own. |
| 📤 | `notify` | Notify | 1.0.0 | Capped webhook outbox that lets agent results (e.g. wait/alarm output) leave the box. `send` queues a message; `flush` POSTs pending entries to the configured webhook with timeouts, response caps and a destination guard; `list`/`clear` inspect or prune the outbox. SMTP delivery is a queued shared-helper request, not implemented here. |
| 🔗 | `param_bridge` | Param Bridge | 1.0.0 | Read-only output-to-params adapter for composed runs: resolve dotted paths from a source JSON object, coerce types, apply defaults for missing fields, emit target params + a ready-to-paste params_json, coerced/missing lists, issues and a valid flag. Offline, stdlib, no I/O. |
| 🩹 | `patch_apply` | Patch Apply | 1.0.0 | Apply a reviewed unified diff (e.g. text_diff/git diff output) back to path-guarded working-dir files: parse a/b hunks, match context, dry-run by default, confirm gate + caps for real writes, re-diff hint for verification. No shell, no network, no code execution. |
| 🩹 | `patch_sketch` | Patch Sketch | 1.0.0 | Read-only coding-loop fix-sketch builder: from a bug_repro/traceback_explain diagnosis + bounded source, emit an inert unified diff sketch with a TODO (or concrete) replacement, risk concerns and ready-to-paste test_scaffold/patch_apply/read_from_file params. Never executes, writes or applies anything. |
| 📄 | `pdf_reader` | PDF Reader | 1.0.0 | Extract page text from a local PDF file into a compact, tab-readable preview. One page by default (or all pages, capped). Encrypted files need a password. Output is capped (pages/chars/seconds) and sanitised to plain text. |
| 🧭 | `plan_drift` | Plan Drift | 1.0.0 | Compose-loop plan-vs-actual adherence auditor: align a planned step list with an execution trace by label, classify matched/out_of_order/skipped/added steps, emit an adherence score, a drifted flag, the first divergence and a ready-to-paste branch_gate/failure_recovery/run_checkpoint handoff when drifted (or a goal_gate.capture + context_audit handoff when the plan was followed). Stdlib, tab-state, no I/O, no execution. |
| 🚦 | `plan_rehearsal` | Plan Rehearsal | 1.0.0 | Pre-launch binding and rehearsal for composed runs. One mode param selects readiness (bind every required step input to a literal / earlier output / named card / available field and flag forward refs), dryrun (expand {{label.field}} tokens against samples, type-check and name the first failure) or policy (emit a per-step permit verdict over a fixed side-effect class input). One shared binding/token-expansion walk and one permit fold; stdlib, read-only, no execution or I/O. |
| ✅ | `plan_validate` | Plan Validate | 2.0.0 | Unified step-list front end for composed runs: one mode param selects shape/order/waves lenses over a workflow step list; all three share one producer-consumer graph built from {{label.field}} tokens. shape emits a well-formedness verdict, order a dependency order with moves, waves parallel-safe Kahn fan-out waves with write-write conflicts flagged. Stdlib, read-only, ready-to-paste workflow sketches; no execution or I/O. |
| 🔗 | `provenance_check` | Provenance Check | 1.0.0 | Read-only echo-chamber detector for the research loop: follow origin/cites links between sources, resolve each to its primary root, count independent roots per claim, flag collapsed support and emit ready-to-paste claim_verdict/source_diversity hints. Offline, no I/O. |
| 🐍 | `python_sandbox` | Python Sandbox | 1.0.0 | Execute short Python snippets in a restricted child interpreter. No open(), no os/sys/subprocess/network imports, no file writes, no forking, CPU/memory limits, wall-clock timeout and stdout cap. Use print(...) for output. State-changing execution requires confirm=true. Useful for deterministic calculations the agent can observe through a tab. |
| 🔁 | `query_reformer` | Query Reformer | 1.0.0 | Offline dead-end query reformulation adapter for the research loop: from capped dead-end queries plus an optional goal/terms/as_of and a small synonyms map, apply fixed rewrite strategies (add_term, drop_term, quote_phrase, site_hint, add_year, synonym), dedupe against already-tried queries, and emit ranked reformulations, strategy counts, an unrecoverable list and ready-to-paste query_planner / web_search params. Stdlib, tab-state, no I/O. |
| 📄 | `read_from_file` | Read From File | 1.1.0 | Read a bounded window of a file from the local filesystem. Returns capped text content with size/line metadata and truncation info. Use offset/max_chars to page through large files across turns. |
| 📒 | `recipe_book` | Recipe Book | 1.0.0 | Per-agent library of named multi-app recipes held in tab state: save/list/load/export/delete/clear workflow-compatible step lists. export emits a capped stepsJson string ready for workflow(recipe=custom), so composed pipelines are reusable and human-inspectable. No I/O. |
| 🔬 | `regression_proof` | Regression Proof | 1.0.0 | Read-only coding-loop change-verification gate: from before/after test-report-shaped results, classify each test's fail->pass transition, emit a verified flag, proven/unproven lists, counts and a ready-to-paste change_scorecard/git or test_scaffold/bug_repro handoff. No execution, no I/O. |
| 🎯 | `relevance_score` | Relevance Score | 1.0.0 | Read-only topical-relevance scorer for research loops: score capped search/result candidates against a goal by stopword-filtered token overlap plus phrase/number/query bonuses, emit ranked rows, a top_id and a ready-to-paste fetch_url params sketch. Offline, stdlib, no I/O. |
| 🔔 | `reminder` | Reminder | 1.0.0 | Thin, human-friendly UX over the built-in alarm system. Set a one-shot reminder with natural time like 'in: 10m' (or '2h 30m', 'in: 30s', 'at: <ISO datetime>'), list pending/fired reminders, check what has come due, or cancel one. Reminders are stored as tagged agent alarms, so they ring through the same alarm path as every other alarm. |
| 🔁 | `replan` | Replan | 1.0.0 | Deterministic offline adaptive mid-run replanner for composed runs: align a run trace to the original plan, keep completed work, repair or replace failed steps from an optional app catalog, preserve dependency order, and emit a fresh remaining-step list with dropped/retained/added rows, uncovered-goal gaps, a ready flag and ready-to-paste plan_validate / workflow / run_checkpoint / goal_gate handoffs. Stdlib, tab-state, no I/O. |
| 🗺️ | `repo_map` | Repo Map | 1.0.0 | Deterministic read-only repository orientation builder for the coding loop: parse (never execute) a capped path-guarded .py tree or inline sources, infer per-module roles, entry points, per-dir summaries and a first-party import layer hint, and emit a compact capped map with ready-to-paste code_outline / read_from_file / change_impact / call_site_audit params. Stdlib + path_guard, tab-state, no I/O. |
| 🔁 | `research_loop` | Research Loop | 1.0.0 | Single loop-control authority for the research loop: one mode param selects intake/plan/fetch/sufficiency/saturation passes over a shared sub-query + evidence registry, emitting one coherent next_action — stop, pivot or the next bounded fetch batch — so the stop verdict, the fetch budget and the next query can never disagree. Stdlib, tab-state, no I/O. |
| 🧩 | `run_compose` | Run Compose | 1.0.0 | Compose a run without executing it: one mode param selects route/merge/repeat/capture/match/select/decompose/plan steps over live conditions, branch values, recipes, an app catalog or a goal. Branches emit ready params, recipes are tokenized, plans are shortlisted from real apps, and goals become criteria. Stdlib, tab-state, no I/O. |
| 🎛️ | `run_control` | Run Control | 1.0.0 | Run-memory + recovery governor for composed runs: one mode param selects trace/budget/checkpoint/memo/recover/safety/undo lenses. Trace is read not reconstructed, spend is governed by a halt signal, halted runs resume at the first uncompleted step, repeat work returns cached results, and replay stops duplicating side effects. Stdlib, tab-state, no I/O. |
| 📋 | `run_report` | Run Report | 1.0.0 | Deterministic offline run-retrospective assembler for composed runs: join goal_gate criteria, run_log steps, step_check rows and gate flags into a compact human-readable report with an outcome verdict, trustworthy/gap/cost summaries and ready-to-paste recipe_capture / task_board / notify / answer_draft handoffs. Stdlib, tab-state, no I/O. |
| 🗂 | `search_pool` | Search Pool | 1.0.0 | Per-agent tab-state aggregator for research loops: pool several web_search result sets, canonicalize/dedupe URLs across queries, track per-query yield, and emit a capped unified sources list with a ready-to-paste source_rank params sketch. Offline, stdlib, no I/O. |
| ⚖️ | `source_appraisal` | Source Appraisal | 1.0.0 | Deterministic offline source-bias / conflict-of-interest appraiser for the research loop: classify source type, detect COI/disclosure and promotional-language density over cleaned document text, flag single-vendor corroboration, emit a credibility tier with caveats and ready-to-paste claim_verdict / answer_draft / web_search handoffs. Stdlib, tab-state, no I/O. |
| ⚖️ | `source_compare` | Source Compare | 1.0.0 | Offline deterministic two-source comparison: cache bounded cleaned documents per doc_id, compare two docs (or inline texts) into capped agree/contradict/unique_a/unique_b statement pairs with similarity, reason, a has_conflict flag and a ready-to-paste evidence hint. No I/O. |
| 🧬 | `source_dedup` | Source Dedup | 1.0.0 | Read-only content-level near-duplicate collapser for the research loop: normalize and shingle-compare capped source texts, cluster mirrors into canonical representatives, emit distinct counts, clusters and ready-to-paste evidence_saturation / source_diversity / source_rank handoffs with corrected (deduplicated) ids. Stdlib, tab-state, no I/O. |
| 🌐 | `source_diversity` | Source Diversity | 1.0.0 | Read-only evidence-base diversity audit for the research loop: derive domain/outlet/year/type/country dimensions from a capped source list, flag concentration, report balanced + imbalance, list gaps and emit ready-to-paste query_planner params to fill them. Offline, stdlib, no I/O. |
| 🏅 | `source_rank` | Source Rank | 1.0.0 | Offline source prioritizer for research loops: normalize/dedupe URLs, score authority (HTTPS, domain suffix, trusted domains), freshness and metadata completeness, emit a capped ranked list with reasons and a ready-to-paste fetch_params sketch for the best source. No I/O. |
| 🗄️ | `sqlite_query` | SQLite Query | 1.0.0 | Run SQL queries against a local SQLite database file. Supports SELECT and write statements; returns rows/columns for result sets and changes for modifications. |
| 🧾 | `stage_digest` | Stage Digest | 1.0.0 | Read the agent's open tabs into one compact, tab-readable digest: per-tab app_id / label / status / result summary, a present-vs-expected check against a named recipe (missing stages flagged), and a capped handoff-ready JSON of key results. Read-only collect/observe counterpart to workflow's fan-out. Tabs, characters and wall-clock time are capped. |
| ✅ | `step_check` | Step Check | 1.0.0 | Per-agent tab-state runtime per-step acceptance gate for composed runs: declare required/forbidden/non-empty keys with types and bounded value rules, check an observed result into ready/passed, issues and a validated binding, and emit ready-to-paste handoff/branch/log params. No I/O. |
| 🕰️ | `temporal_audit` | Temporal Audit | 1.0.0 | Read-only temporal-validity gate for research claims: detect fixed temporal cue phrases in prose claims, compare each cited source date to an explicit as-of date and max_age_days, classify cued claims as fresh/stale/undated/conflicting, and emit capped rows, counts, a dirty flag and a ready-to-paste query_planner refresh sketch. No fetch, no rewrite, no truth judgement, no I/O. |
| 💻 | `terminal` | Terminal | 2.0.0 | Execute local commands under a per-agent tunable policy (safe by default), but steer agents to dedicated apps first: read_from_file, list_directory, file_search, code_grep, code_outline, git, text_diff, python_sandbox. `mode=safe` keeps the hardened behavior: allowlisted binaries (cat, date, echo, ls, pwd, uname, whoami), shlex tokenization, shell=False, no metacharacters, filesystem jail for cwd and cat/ls paths. `mode=extended` adds configured extra binaries while keeping the jail. `mode=unrestricted` accepts any binary, runs through /bin/sh and turns the path jail off. Every knob is configurable: allowed_binaries, extra_binaries, allow_shell, sandbox_filesystem, working_dir, max_output_chars, max_timeout_ms. Results include preferred_app/hint when a raw command has a better dedicated app. |
| 📊 | `test_coverage_map` | Test Coverage Map | 1.0.0 | Read-only AST test-coverage mapper for the coding loop: join public source symbols to symbol references in test files, emit coverage_pct, untested symbols, orphan tests and a ready-to-paste test_scaffold params sketch. Offline, stdlib, no execution, no writes. |
| 🧪 | `test_scaffold` | Test Scaffold | 1.0.0 | Read-only deterministic test-skeleton generator for the coding loop: from a code_outline symbol list or a single signature, emit bounded inert pytest/unittest test code with placeholders, a case list and a ready-to-paste write_to_file params sketch. Never writes or executes. Offline, stdlib, no I/O. |
| 🧪 | `test_selector` | Test Selector | 1.0.0 | Read-only change-to-test mapper: map changed source paths to candidate test files by naming convention, placement and import references; emit capped rows with reasons, a ready-to-paste test command and an unmapped-sources list. Path-guarded, stdlib-only, no execution. |
| 🔀 | `text_diff` | Text Diff | 1.0.0 | Unified diff of two texts or two working-dir files (stdlib difflib) for verifying edits in coding loops. Inputs are capped, output is line-capped, and file reads go through the shared path guard (per-agent config: working_dir + allowed_roots). No shell, no writes, no network. |
| 🧭 | `toolchain_probe` | Toolchain Probe | 1.0.0 | Read-only project toolchain discoverer for the coding loop: scan path-guarded config files (or inline configs_json) for canonical test/lint/typecheck/build commands, emit a per-task command map with source and confidence, an unknown gap list and ready-to-paste terminal / change_scorecard / test_selector params. Path-guarded, stdlib, no execution. |
| 🧬 | `value_provenance` | Value Provenance | 1.0.0 | Deterministic offline value-lineage and taint tracker for composed runs: record where each handed-off field came from, follow source_step links from a target field to its origins, flag unbound / stale / untrusted / unverified values, and emit a compact lineage map plus ready-to-paste plan_dryrun / step_check / param_bridge / answer_review / run_report / assumption_ledger handoffs. Stdlib, tab-state, no I/O. |
| 🔎 | `web_search` | Web Search | 1.0.0 | Search the web for a query and return top result links, titles, and snippets. Uses DuckDuckGo Lite search (no API key required). |
| 🔗 | `workflow` | Workflow | 1.0.0 | Compose a multi-app pipeline and fan it out into staged tabs via _open_tabs. The built-in 'search -> read -> edit -> test' recipe opens one tab per stage (file_search, read_from_file, edit_file, terminal) pre-filled with the agent's arguments so a human can step through the whole chain in the simulator. Custom step lists are also accepted. Step count, string lengths and interface size are capped. |
| 📝 | `write_to_file` | Write To File | 1.0.0 | Write content to a file on the local filesystem. Can create new files or overwrite existing ones. |
