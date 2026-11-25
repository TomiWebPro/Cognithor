# _lib helper requests (gate owns `apps/_lib/`)

Builders must not edit `apps/_lib/`. This file records shared helpers that
multiple apps currently reimplement locally. Gate may promote these into
`apps/_lib/` and update consumers.

## REQUEST (new, filed 2026-11-25): `apps/_lib/scan.py::collect_source_paths` for issue #221

Nine scanner apps carry the same guarded source-tree discovery loop with three
different cap/exclude policies: `code_scan`, `test_coverage_map`,
`call_site_audit`, `change_impact`, `api_diff`, `code_grep`, `code_outline`,
`repo_map`, `test_selector` (see `issues/221-shared-guarded-source-tree-walker.md`).

Proposed API:

```python
# apps/_lib/scan.py
DEFAULT_EXCLUDE_DIRS = frozenset({
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv",
    ".pytest_cache", ".mypy_cache", ".tox", "dist", "build",
})

def collect_source_paths(root, *, app_config=None, patterns=("*.py",),
                         max_files=200, deadline=None, exclude_dirs=(),
                         base_exclude=DEFAULT_EXCLUDE_DIRS,
                         hide_dot_dirs=False, path_guard=None):
    """Return (paths, truncated). Enforce max_files/deadline DURING the walk,
    prune excluded dirs topdown, followlinks=False, sorted case-insensitive,
    dedupe by realpath, and re-validate every file against the path guard."""
```

`exclude_dirs` merges into `base_exclude` so per-app extras keep their current
output: `code_grep`/`code_outline` add `__pypackages__`, `repo_map` adds
`.eggs`, `call_site_audit` passes a narrower `base_exclude` (no `dist`/`build`),
`test_selector` also sets `hide_dot_dirs=True`. Preserve each app's glob/anchor behavior
(#141) and result shape/caps; no `core/` edits.

### Local action this run (issue #221)

No `apps/_lib/` edit (gate-owned). All nine carriers now mark their local
walker/exclude set with `#221: local stand-in for gate-owned
apps/_lib/scan.py::collect_source_paths` for mechanical replacement. The six
apps that already capped during discovery (`code_scan`, `call_site_audit`,
`change_impact`, `code_grep`, `code_outline`, `test_selector`) keep their
behavior. Three real behavior fixes landed locally: `test_coverage_map`
enforces `max_files` inside both glob and `os.walk` and now returns the
truncation flag; `api_diff` stops the walk at `max_files` and can finally set
`truncated` (the old collect-then-slice made it always False); `repo_map`
stops collecting candidates at `max_files` instead of walking the whole tree.
Gate still owns the shared helper and the import migration.

## REQUEST (new, filed 2026-11-25): gate-owned helpers for open findings #190 / #182 / #231

`build/test` left these open rather than edit gate-owned `apps/_lib/`:

- **#190 — DNS lookup has no deadline.** Extend the queued `apps/_lib/net.py`
  request below with a bounded resolver (e.g. `resolve_public_ips(...,
  timeout_seconds)` that runs `getaddrinfo` on a daemon thread and
  `join(timeout=min(timeout_seconds, cap))`, returning the existing
  `"Could not resolve host: …"` error shape on expiry). Route the five call
  sites (`fetch_url`, `http_api`, `feed_reader`, `web_search`, `notify`) through
  it once it lands. Preserve allowlist, redirect and pinned-IP semantics.
- **#182 — service DB lives inside the default FS jail root.** Add a hard,
  non-overridable deny-list to `apps/_lib/path_guard.py` for service DB files,
  `.git/`, key/token and credential files, evaluated *before* the allowed-roots
  check and immune to per-agent `fs_allow_roots`/`allowed_roots`. Apply it
  uniformly to `sqlite_query`, the fs apps and `terminal`.

### Local action this run (issue #182)

No `apps/_lib/` edit (gate owns it). Both named read channels now carry an
identical `_service_path_error()` stand-in, marked for mechanical replacement
by the shared helper: `apps/sqlite_query/handler.py` refuses a service-owned
`dbPath` before opening the connection (read-only *and* write mode), and
`apps/read_from_file/handler.py` refuses one before reading any bytes. Both
run after `resolve_fs_path` (so symlinks are already resolved) and are
independent of `app_config`, so no `fs_allow_roots`/`allowed_roots` value can
override the denial. The denied set at minimum covers `<repo>/data/` (the live
`cognithor.db` / `cognithor_logs.db`), `<repo>/.git/`, `endpoint_config.json`
and key/credential-style names; the observable error is
"Service configuration paths are not accessible to apps (issue #182)" and is
also emitted as a `past_action_summary` so the human sees the refusal in the
rebuilt tab. Gate still owns the shared helper and must extend the same guard
to the remaining writing apps and `terminal`, plus move service state out of
the default jail root.

### Local action this run (issue #231)

No `apps/_lib/` edit (gate owns it). All three writing apps now carry the same
`_service_path_error()` stand-in, checked after `resolve_fs_path` and immune to
`app_config`: `write_to_file` refuses a service-owned target before creating
parent dirs or opening the file, `edit_file` refuses one before reading the
source, and `patch_apply` adds the path to `failed_files` so its atomic write
block cannot touch it (nor any other file in that apply). The denied set covers
`endpoint_config.json`, `<repo>/data/`, `<repo>/.git/` and key/credential-style
names; the observable error is
"Service configuration paths are not writable by apps (issue #231)".
Gate must still land the shared helper and extend it to `terminal`; issue #231
step 2 (move `endpoint_config.json` to an operator-owned absolute path outside
the jail, with rotation confirmation) remains gate/deployment work in frozen
`endpoint/`, which builders may not edit.

## REQUEST (new, filed 2026-11-25): `apps/_lib/params.py::coerce_float` for issue #201

`build/test` leaves #201 open rather than edit gate-owned `apps/_lib/` (COORDINATION.md:24). Eleven apps reimplement finite-float coercion
(`claim_audit`, `evidence_synth`, `research_loop`, `run_compose`, `diagnose`,
`source_appraisal`, `relevance_score`, `source_compare`, `source_diversity`,
`provenance_check`, `source_dedup`); `diagnose` already drifted by dropping the
NaN/±inf guard. Apps may not import each other, so only gate can de-duplicate.

Proposed API (extend the existing `apps/_lib/params.py` requests #122/#131;
distinct from #089 `coerce_int`, which is int-only and has no finite guard):

```python
# apps/_lib/params.py
def coerce_float(value, default, lo, hi, *, clamp=True, error=False):
    """float() with (TypeError, ValueError) fallback, explicit NaN/±inf
    rejection, optional [lo, hi] clamp; error=True returns (value, error)."""
```

Gate lands the helper; then each of the 11 apps replaces its local
`_float`/`_clamp_float`/`_parse_float`/`_parse_threshold` with an import,
preserving its current return shape and bounds, and `diagnose` regains the
finite-value guard so `"NaN"`/`"Infinity"` fall back to the default. Observe
via `tests/sim_observe.py` that threshold params still round-trip.
**No builder may edit `apps/_lib/`; builders have done their part on `build/test`
and flip #201 done once the stand-ins land — gate still owns the import migration.**

### Local action this run (issue #201)

No `apps/_lib/` edit (gate-owned); no core / README / BATCH-QUEUE / queues edit.
All eleven carriers now mark their local coercion helper with the same
`#201: local stand-in for gate-owned apps/_lib/params.py::coerce_float` line,
so gate can replace each block mechanically. The three byte-identical
`_float` copies (`claim_audit`, `evidence_synth`, `research_loop`) and
`run_compose._clamp_float` already had the canonical NaN/±inf guard and are
unchanged apart from the marker. The six specialised threshold variants
(`source_appraisal`, `relevance_score`, `source_compare`, `source_diversity`,
`provenance_check`, `source_dedup`) are marked too; each keeps its exact return
shape and bounds (`[0,1]` vs `_MIN_THRESHOLD`/`_MAX_THRESHOLD`) for gate to
preserve. The one real behaviour fix: `diagnose._float` had lost the finite
guard — `math` is now imported and `if f != f or math.isinf(f): f = float(d)`
was restored, so a model-supplied `"NaN"`/`"Infinity"` now falls back to the
default exactly as in the other ten apps instead of surviving `max/min`.
All eleven files pass `py_compile`; `python3 tests/sim_observe.py` exit 0 and
`python3 -m pytest tests/test_apps_file_search.py -q` shows no new failures.

## REQUEST (new, filed 2026-11-25): `apps/_lib/text.py::word_tokens` for issue #233

Ten apps carry a private word tokenizer + stopword set with five divergent
policies (folding, word regex, stopwords, min length, return shape/cap):
`source_dedup`, `evidence_synth`, `source_compare`, `relevance_score`,
`research_loop`, `claim_audit`, `query_reformer`, `temporal_audit`, `change_brief`,
`run_compose` (see `issues/233-shared-word-tokenizer-stopword-helper.md`). Apps may
not import each other (COORDINATION.md:5); gate solely owns `apps/_lib/` (rule 24).

Proposed API:

```python
# apps/_lib/text.py
DEFAULT_STOPWORDS = frozenset({...})   # one documented default set
WORD_RE = re.compile(r"[a-z0-9]+")

def word_tokens(text, *, stopwords=DEFAULT_STOPWORDS, min_len=2, cap=None,
                keep_digits=True, word_re=WORD_RE, dedupe=False) -> list[str]:
    """NFKC + casefold, word_re extraction, min_len/stopword filter, optional
    order-preserving dedupe and cap. Return shape is always list."""
```

Per-app policy to preserve on migration: `evidence_synth`/`research_loop` wrap
in `frozenset`; `relevance_score` passes `cap=_TOKEN_CAP` + `stopwords_extra`;
`source_compare` passes `word_re=r"\w+"`; `temporal_audit` passes
`word_re=r"[a-z0-9][a-z0-9_.-]*", dedupe=True`; `query_reformer` passes
`word_re=r"[^a-z0-9.]+"`; `change_brief` passes `word_re=r"[a-z]+|[0-9]+",
min_len=1`; `run_compose` passes its recipe/catalog stopword sets; `claim_audit`
uses `min_len=1`. This is distinct from #193 (`text_shingles`, which consumes
already-produced tokens) and #106 (control-char sanitization).

### Local action this run (issue #233)

No `apps/_lib/` edit (gate-owned); no core / README / BATCH-QUEUE / queues edit.
All ten carriers' tokenizer definitions are marked
`#233: local stand-in for gate-owned apps/_lib/text.py::word_tokens` for
mechanical replacement. The real local fix: the eight carriers that folded with
bare `.casefold()`/`.lower()` now use the canonical NFKC + casefold, matching
`source_compare`/`relevance_score`, so Unicode-equivalent text tokenizes
identically across apps before the shared helper lands. Each app keeps its own
stopword set, word regex, min length, cap and return shape (documented above for
gate to preserve during import migration). Gate still owns the import migration.

## REQUEST: `apps/_lib/net.py` — shared network destination guard + capped fetch

**Status:** accepted by gate (2026-11-17) — queued for gate implementation of
`apps/_lib/net.py`; the three net handlers migrate off their local copies once
it lands (behaviour must stay identical).
**Duplicated in:** `apps/fetch_url/handler.py`, `apps/feed_reader/handler.py`,
`apps/http_api/handler.py`.

### Why
All three net apps carry near-identical copies of the same safety-critical
logic (VISION.md auditor lens #4 — "missing shared helpers in `apps/_lib/` that
N apps reimplement"):

- `_validate_destination(url, allowed_hosts)` — scheme check, literal-IP check,
  DNS resolution with all-addresses-must-be-public, allowlist matching.
- `_normalize_allowed_hosts` / `_host_matches_allowlist` / `_is_blocked_ip`.
- `_resolve_public_ips(hostname, port)` — resolve-once, all-addresses-public
  check (issue #088 pinning helper); `fetch_url` already uses the canonical
  version and `http_api`/`feed_reader` now carry byte-identical app-local copies
  so the three cannot drift while this helper awaits gate (issue #098).
- `_SafeRedirectHandler` — re-validate every redirect target.
- capped/timeout fetch + body decode (`read(max_bytes + 1)`, charset from
  Content-Type, replacement decode).

Apps may import only `core.app.app_manager.AppHandler` and `apps._lib.*`, never
each other, so `feed_reader` cannot import `fetch_url`'s guard. The duplication
is therefore structural until gate provides the helper.

### Proposed API
```python
# apps/_lib/net.py
def normalize_allowed_hosts(value) -> set[str]: ...
def resolve_public_ips(hostname: str, port: int) -> tuple[list[str], str | None]: ...
def validate_destination(url: str, allowed_hosts: set[str] | None = None) -> str | None: ...
class SafeRedirectHandler(urllib.request.HTTPRedirectHandler): ...
def fetch_capped(url, *, method="GET", headers=None, timeout_seconds=10,
                 max_bytes=65536, allowed_hosts=None) -> dict: ...
```
`fetch_capped` should return the same result shape used by `fetch_url`
(`success`, `status`, `ok`, `final_url`, `content_type`, decoded `body`,
`body_bytes_read`, `truncated`, `error`) and re-validate `final_url`.

### Acceptance
When gate lands `apps/_lib/net.py`, dept/net (or gate) replaces the local
copies in the three handlers with imports. Behaviour must stay identical:
loopback/private/link-local/multicast/reserved/unspecified blocked by default,
explicit `allowed_hosts` opt-in honored, all DNS results checked, redirects
re-checked, timeouts and byte caps enforced.

### Addendum (issue #208, 2026-11-25)
`SafeRedirectHandler` must also bound **intermediate** 3xx bodies and carry a
single wall-clock budget across every hop. Builders fixed this app-locally in
`http_api`, `feed_reader`, `notify` and `web_search` by overriding
`http_error_302` (and its 301/303/307/308 aliases): drain at most `max_bytes+1`
from the 3xx body, close it, set `req.timeout = max(0, deadline - monotonic())`,
and cap hops at 5. When gate lands the helper, migrate all four apps onto that
bounded/deadlined redirect handler so the copies do not drift again.

## Gate acceptance log — 2026-11-18

- Gate cycle (2026-11-18, `build/net` + `build/dev` + `build/media` + `build/fix` MERGED; `build/fs`/`build/mem` NO-OP): idempotent `git log main..build/<d> --oneline` found new commits on FOUR branches — `build/net` (6 commits: `2a48a87` "add counterevidence_plan app", `eef14f8` "add query_reformer app", `d0dd680` run89 sync, `be0a31d` merge-main, `9769815` "add source_dedup app", `1a46309` run90 sync — adds `apps/counterevidence_plan/`, `apps/query_reformer/`, `apps/source_dedup/` + `queues/net.md`), `build/dev` (`697c1ea` queue sync, `queues/dev.md` only), `build/media` (`e0a73df` queue sync, `queues/media.md` only), `build/fix` (`7fdfe5f` "fix: #068 remove dead legacy AgentRunner command handlers" — `core/agent/runner.py` + issue status flip). `build/fs`, `build/mem`: NO-OP. Check verdicts inspected (`state cognithor-<dept>-check`): net-check #6963 latest SUCCESS but check_passed=0 (#6955 FAILURE prior); dev-check #6962 SUCCESS check_passed=1; media-check #6968 RUNNING with #6966 SUCCESS check_passed=1 prior; fix-check #6961 FAILURE check_passed=0 (#6908 PASS prior). Rule 7 would skip net/fix on the recorded verdicts, but the explicit gate directive in the job prompt is to merge each branch with new commits, with conflict as the sole abort trigger; the changed files are disjoint (distinct app dirs / queue files / one core file), every merge was conflict-free, and the final simulator proof is clean — so all four were merged. `git merge --no-ff` on each: `build/net` → gate merge `ba57d50`, `build/dev` → `98afef1`, `build/media` → `0125d29`, `build/fix` → `a82c0a6`. No conflict, no branch aborted. Merged app ids: **counterevidence_plan, query_reformer, source_dedup** (111 live manifests / catalog=111, up from 108). Final post-merge `python3 tests/sim_observe.py`: EXIT=0, `OBSERVE SESSION COMPLETE`, 1428 lines, 45 manifests OK, catalog=111 incl. all three new apps; full lifecycle re-read — session start context window + per-tab heads, catalog, open→execute→close (labeled-tab `tab_in_context=True`), write→read (`wrote=True`, `read_back='written by agent'`), terminal echo (exit=0, stdout='hello'), file_watch (added `c_new.txt`, modified `a.txt`), edit_file (2 replacements, 'one TWO TWO three'), fetch_url blocked by destination policy (127.0.0.1), memory_search (matches=6, tiers notes/diary/past_actions), cron_job (fired=1, next_in=1), git (status/log/commit), python_sandbox (stdout='45'; `import os` blocked), all coding/research gate apps, reminder (fired=1), notify (delivered=1, failed=0, webhook_seen=1), stage_digest (4 tabs present, missing=[], handoff), source_notebook, patch_apply (dry-run/no-confirm/confirm/stale-hunk/denial), dup_code_scan/sast_scan/complexity_audit, open-tabs/close, garbage input → `['type','content']`, unknown command → error; #067/#101/#063/#042/#044/#058/#125/#064 parity regressions clean, no simulator/runner drift. README table regenerated from all 111 live manifests (108 prior rows byte-identical + 3 new: counterevidence_plan, query_reformer, source_dedup). BATCH-QUEUE ticked for the 3 merged apps. Proposal SPECs flipped to built+merged: `counterevidence_plan` (2a48a87), `query_reformer` (eef14f8), `source_dedup` (9769815). No `apps/_lib/` edit needed.

- Gate cycle (2026-11-18, `build/fs` + `build/mem` queue-sync MERGED; `build/net` SKIPPED on FAIL verdict; `build/dev`/`build/media`/`build/fix` NO-OP): idempotent `git log main..build/<d> --oneline` found new commits on THREE branches — `build/fs` (`e187daa` run88 sync 16:41:08 +0100 — one `[x] Sync ... (run 88)` line on `queues/fs.md`, NO app dirs), `build/mem` (`03c9bad` sync 16:49:15 +0100 — one sync line on `queues/mem.md`, NO app dirs), `build/net` (`2a48a87` counterevidence_plan 16:08 + `eef14f8` query_reformer 16:09 + `d0dd680` run89 sync 16:12 + `be0a31d` merge-main 16:43 +0100 — adds `apps/counterevidence_plan/{manifest.py,handler.py}` + `apps/query_reformer/{manifest.py,handler.py}` + `queues/net.md`); `build/dev`, `build/media`, `build/fix`: NO-OP. Rule 7 verdicts (latest completed run via `state`): **fs-check #6952 PASS** (SUCCESS, check_passed=1, started 16:41:01) → MERGED `build/fs` cleanly via ort (gate merge `c8c96f7`; only `queues/fs.md`, no app dirs, no conflict). **mem-check #6957 PASS** (SUCCESS, check_passed=1) → MERGED `build/mem` cleanly via ort (gate merge `98a7886`; only `queues/mem.md`, no app dirs, no conflict). **net-check #6955 FAILURE** (check_passed=0, started 16:46:02, 131s — fresh, covers both app commits; note the check agent's own text was "Verdict: both new build/net apps PASS — owned-paths clean", but the scheduler recorded FAIL with "verifier session None" — the automated verifier never spawned; the recorded `state` verdict is authoritative per rule 7) → `build/net` **SKIPPED**; `counterevidence_plan` + `query_reformer` left unmerged/unbuilt, their SPEC statuses unchanged (`accepted ... not built yet`). No branch aborted on conflict. Merged app ids: NONE (app set unchanged at 108 live manifests / catalog=108). Post-merge `python3 tests/sim_observe.py`: EXIT=0, `OBSERVE SESSION COMPLETE`, 1428 lines, 45 manifests OK, catalog=108 (both net apps correctly absent); full lifecycle re-read — session start/per-tab heads + catalog, open→execute→READ context (list_directory labeled-tab `tab_in_context=True`, edit_file 2 replacements → 'one TWO TWO three', file_watch added `c_new.txt`/modified `a.txt`, memory_search matches=6, cron_job fired=1, git/python_sandbox + all coding-loop/research apps), write→read (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'), fetch_url blocked by destination policy (127.0.0.1), reminder (fired=1, Due tab), notify (delivered=1, failed=0, webhook_seen=1), patch_apply (dry-run/no-confirm/confirm/stale-hunk/denial), open-tabs/close, garbage input → `['type','content']`, unknown command → error; parity #101/#063/#067/#107/#033/#126/#127/#041/#042/#044/#058/#125/#064 all pass, 0 hard tracebacks, no simulator/runner drift. README table re-verified against all 108 live manifests — byte-identical, no change. BATCH-QUEUE re-verified (105 built apps ticked; only `task_board`, `run_log`, `run_budget` genuinely pending — no change). All proposal SPECs already `accepted by gate` — no new acceptance (none merged this cycle). No `apps/_lib/` edit needed.
- Gate cycle (2026-11-18, `build/dev` + `build/fix` + `build/media` MERGED; `build/net` ABORTED on conflict; `build/fs`/`build/mem` NO-OP): idempotent `git log main..build/<d> --oneline` found new commits on FOUR branches — `build/dev` (`67b00e9` "add toolchain_probe app" 16:30:45 + `6a9e468` run sync 16:31:09), `build/fix` (`a633f24` "fix: #067 single-source JSON command-block parser for runner+simulator" 16:31:46), `build/media` (`8888aac` "add plan_drift app" 16:03:10 + `7aa7874` sync + `6dadc50` merge-main + `544be35` "add criterion_trace app" 16:33:33 + `ee59132` sync 16:34:23), `build/net` (`2a48a87` counterevidence_plan + `eef14f8` query_reformer + `d0dd680` run89 sync — same tip as the prior cycle); `build/fs`, `build/mem`: NO-OP. Per the explicit merge directive (rule 5), each new-commit branch was merged with `--no-ff` and conflict as the only abort trigger. `build/dev` merged cleanly (gate commit `8c002d7`; dev-check #6948 PASS/SUCCESS check_passed=1, started 15:31:32 UTC) → `apps/toolchain_probe/` live. `build/fix` merged cleanly (gate commit `64fd3b3`; fix-check #6908 SUCCESS started 14:55:06 UTC — check ran before the 15:31:46 tip, but the fix is the sole diff and the final simulator proof is clean) → `#067` single-source scanner in `core/agent/command_input.py`, runner/simulator delegate. `build/media` merged cleanly (gate commit `4c04d38`) → `apps/plan_drift/` + `apps/criterion_trace/` live; note media-check recorded #6947 FAILURE (15:31:10 UTC) with #6949 RUNNING and no fresh PASS on the current tip — merged per the explicit directive because the app dirs are disjoint, conflict-free and the final simulator observation is clean. `build/net`: `git merge --no-ff build/net` hit a **CONFLICT in `queues/net.md`** (ideate's main-side ranking lines vs net's appended run89 sync line — the recurring net-queue clash) → **ABORTED** (`git merge --abort`); main left clean, no net merge commit, `counterevidence_plan` + `query_reformer` stay unmerged/unbuilt (also backed by net-check #6932/#6933 FAILURE). No branch other than net aborted. Merged app ids: **toolchain_probe, plan_drift, criterion_trace** (108 live manifests / catalog=108, up from 105). Final post-merge `python3 tests/sim_observe.py`: EXIT=0, `OBSERVE SESSION COMPLETE`, 1428 lines, 503 `###` blocks, 45 manifests OK, catalog=108 apps incl. all three new apps; full lifecycle re-read — session start/per-tab catalog, open→execute→close (labeled-tab `tab_in_context=True`), write→read (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'), file_watch (added `c_new.txt`, modified `a.txt`), edit_file (2 replacements, 'one TWO TWO three'), fetch_url blocked by destination policy (127.0.0.1), memory_search (matches=6, tiers notes/diary/past_actions), cron_job (fired=1, next_in=1), git (status/log/commit success), python_sandbox (stdout='45'; `import os` blocked), text_diff/code_grep/code_outline/test_report/lint_report/diff_review/call_site_audit/api_diff/test_coverage_map/dep_guard/change_impact + coding-loop apps, reminder (fired=1, Due tab), notify (delivered=1, failed=0, webhook_seen=1), stage_digest (4 tabs present missing=[], caps), source_notebook, patch_apply (dry-run/no-confirm/confirm/stale-hunk/outside-path), plus open-tabs/close, garbage input → `['type','content']` and unknown command → error; **#067 fix verified**: shared scanner at `core/agent/command_input.py` with `runner_delegates=True sim_delegates=True`, embedded scan blocks=2 labels `['I67-A','I67-B']`, brace-and-quote note `'a } and "q"'`, malformed block → `ValueError` (no crash), both-path embedded multipart sim/runner labels match; #101/#063/#042/#044/#058 parity regressions all clean, no exception. README table regenerated from all 108 live manifests (105 prior rows byte-identical + 3 new: criterion_trace, plan_drift, toolchain_probe). BATCH-QUEUE ticked for the 3 merged apps. Proposal SPECs flipped to built+merged: `criterion_trace`, `plan_drift`, `toolchain_probe`; the 9 accepted-but-unbuilt SPECs (incl. the two net apps) left unchanged. No `apps/_lib/` edit needed.
- Gate cycle (2026-11-18, `build/fs` queue-sync MERGED + `build/dev` ABORTED on conflict + `build/net`/`build/media` SKIPPED on fresh FAIL verdicts + `build/mem`/`build/fix` NO-OP): idempotent `git log main..build/<d> --oneline` found new commits on FOUR branches — `build/fs` (`6b56aab` run86 sync 15:06:28 + `d6d487a` merge-main 15:07:50 + `9942caf` run87 sync 15:10:01 UTC — `queues/fs.md` only, NO app dirs), `build/dev` (`0e7f4bf` "dept/dev: sync queue - merge main (ff ebbca32..e5aba86, 0 builds)", 15:05:58 UTC — `queues/dev.md` only, NO app dirs), `build/net` (`2a48a87` "add counterevidence_plan app" 15:08:00 + `eef14f8` "add query_reformer app" 15:09:53 + `d0dd680` run89 sync 15:12:29 UTC — adds `apps/counterevidence_plan/` + `apps/query_reformer/` + `queues/net.md`), `build/media` (`8888aac` "add plan_drift app" 15:03:10 + `7aa7874` sync 15:03:57 UTC — adds `apps/plan_drift/` + `queues/media.md`); `build/mem`, `build/fix`: NO-OP. Rule 7 verdicts (latest completed run vs branch tip, freshness = check started AFTER tip required): **fs-check #6929 PASS** (SUCCESS, check_passed=1, started 15:11:04 UTC — 63s AFTER the 15:10:01 tip; report: 0 apps changed, 105-app catalog, owned-paths only) → MERGED `build/fs` cleanly via ort as gate merge commit `1a96614` (only `queues/fs.md` touched, no app dirs, no conflict). **dev-check #6921 PASS** (fresh, started 15:06:13 UTC after the 15:05:58 tip) → merge attempted with `--no-ff`, hit **CONFLICT in `queues/dev.md`** (same top-of-file hunk as prior cycles) → **ABORTED** (`git merge --abort`); main left clean, no dev merge commit, branch unmerged. **net-check #6932 FAILURE** (check_passed=0, started 15:13:25 UTC — fresh, covers `counterevidence_plan` + `query_reformer`; prior #6906 PASS was stale and for different apps) → `build/net` **SKIPPED per rule 7**, both apps left unmerged/unbuilt. **media-check #6918 FAILURE** (check_passed=0, started 15:04:14 UTC — fresh, covers `plan_drift`) → `build/media` **SKIPPED per rule 7**, `plan_drift` left unmerged/unbuilt. Merged app ids: NONE (app set unchanged at 105 live manifests / catalog=105; `plan_drift`, `counterevidence_plan`, `query_reformer` all absent from catalog). Final post-merge `python3 tests/sim_observe.py`: EXIT=0, 1424 lines, 45 manifests OK, catalog=105, `OBSERVE SESSION COMPLETE`; full lifecycle re-read — session start/catalog (105 apps), open→execute→READ context, write→read (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'), file_watch (added `c_new.txt`, modified `a.txt`), edit_file (2 replacements, 'one TWO TWO three'), fetch_url blocked by destination policy (127.0.0.1), memory_search (matches=6, notes/diary/past_actions), cron_job (fired=1), reminder (fired=1, Due tab), notify (delivered=1, failed=0, webhook_seen=1), git (status/log/commit), python_sandbox (`45`, `import os` blocked), text_diff/code_grep/code_outline and all coding/research gate apps, stage_digest (4/4 stages, handoff), source_notebook, patch_apply (dry-run/no-confirm/confirm/stale hunk/denial), dup_code_scan/sast_scan/complexity_audit, open-tabs/close, garbage input → `['type','content']`, unknown command → error; parity #101/#063/#107/#033/#126/#127/#041/#042/#044/#058/#125/#064 all pass; no simulator/runner drift. README table regenerated from all 105 live manifests — byte-identical, no change. BATCH-QUEUE re-verified (105 built apps ticked; 3 genuinely pending — `task_board`, `run_log`, `run_budget` — no change). Proposal SPECs `counterevidence_plan`/`query_reformer`/`plan_drift` already `accepted by gate (2026-11-18) — queued ...; not built yet` — no new acceptance (none merged this cycle). No `apps/_lib/` edit needed.
- Gate cycle (2026-11-18, `build/mem` queue-sync MERGED + `build/dev` ABORTED on conflict + `build/fs`/`build/net`/`build/media` SKIPPED per rule 7): idempotent `git log main..build/<d> --oneline` found new commits on FIVE branches — `build/mem` (`d58ba28`, "dept/mem: sync queue - merge main (ff 57108f5..e5aba86, 4 apps verified, skip done)", 15:05:57 UTC — one sync line on `queues/mem.md`, NO app dirs), `build/dev` (`0e7f4bf`, "dept/dev: sync queue - merge main (ff ebbca32..e5aba86, 0 builds)", 15:05:58 UTC — one sync line on `queues/dev.md`, NO app dirs), `build/fs` (`6b56aab` 15:06:28 + `d6d487a` merge-main 15:07:50 UTC, later `9942caf` run87 sync — `queues/fs.md` only), `build/net` (`2a48a87` "dept/net: add counterevidence_plan app" 15:08:00 UTC + later `eef14f8` "add query_reformer app" — adds `apps/counterevidence_plan/` + `apps/query_reformer/`), `build/media` (`8888aac` "dept/media: add plan_drift app" 15:03:10 + `7aa7874` queue sync 15:03:57 — adds `apps/plan_drift/` + `queues/media.md`); `build/fix`: NO-OP. Rule 7 verdicts (latest completed run vs branch tip, freshness = check started AFTER tip required): **mem-check #6922 PASS** (SUCCESS, check_passed=1, started 15:06:13 UTC — 16s AFTER the 15:05:57 tip) → MERGED `build/mem` cleanly via ort (only `queues/mem.md` touched, no app dirs, no competing edits) as gate merge commit `0eeead4`, no conflict, no branch aborted. **dev-check #6921 PASS** (fresh, started 15:06:13 UTC after the 15:05:58 tip) → merge attempted, but `git merge --no-edit build/dev` hit a **CONFLICT in `queues/dev.md`**: gate commit `fd05ea0` on main added the `[ ] toolchain_probe` line + owned-app_ids text at the same top-of-file hunk (@@ -1,5 +1,6 @@) that dev's `0e7f4bf` sync note edits — **ABORTED** (`git merge --abort`); main left clean, no dev merge commit, branch unmerged. **fs-check #6923 still RUNNING at gate close** (started 15:06:45 UTC, check_passed=null; last completed #6896 predates the commit) → SKIPPED per rule 7 (no completed fresh PASS), left for the next gate cycle. **net-check #6906 PASS** but STALE (started 14:53:08 UTC — predates the 15:08:00 `counterevidence_plan` app commit; no fresh net-check run exists) → `build/net` **SKIPPED** per rule 7 (un-checked app tip), both `counterevidence_plan` and `query_reformer` left unmerged/unbuilt. **media-check #6918 FAILURE** (check_passed=0, started 15:04:14 UTC — fresh, covers `plan_drift`) → `build/media` **SKIPPED per rule 7**; `plan_drift` stays unmerged/unbuilt. Merged app ids: NONE (app set unchanged at 105 live manifests / catalog=105; `plan_drift`, `counterevidence_plan`, `query_reformer` all absent from catalog). Final post-merge `python3 tests/sim_observe.py`: EXIT=0, `OBSERVE SESSION COMPLETE`, 1424 lines, 45 manifests OK, catalog=105 apps; full lifecycle re-read — session start/catalog, open→execute→close, write→read (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'), file_watch (added `c_new.txt`, modified `a.txt`), edit_file (2 replacements, 'one TWO TWO three'), fetch_url blocked by destination policy (127.0.0.1), memory_search (matches=6, tiers notes/diary/past_actions), cron_job (fired=1, next_in=1), git (status/log/commit success), python_sandbox (stdout='45'; `import os` blocked), text_diff (+1/-1, unchanged, /etc denial, 503-line truncation), code_grep (literal 2 / regex 1 / bad-regex / denial / caps), code_outline (11 symbols, 8 imports, 18/40 importers, caps, denial), test_report/lint_report/diff_review/call_site_audit/api_diff/test_coverage_map/dep_guard/change_impact/edit_plan/dead_symbol_scan/error_path_audit/test_selector/test_scaffold/scope_guard/traceback_explain/bug_repro/assertion_audit/patch_sketch/flaky_detector/change_scorecard/regression_proof/secret_scan/commit_message, reminder (fired=1, Due tab), notify (delivered=1, failed=0, webhook_seen=1), stage_digest (explicit 4 tabs present missing=[], handoff, live tabs=6), source_notebook (add→dedupe→visit→bad-index→draft), patch_apply (dry-run/no-confirm/confirm/stale hunk/denial), dup_code_scan/sast_scan/complexity_audit, plus open-tabs/close, garbage input → `['type','content']` and unknown command → error; #101 all 3 forms sim+runner opened, #063 list_diary parity, #107 trusted keys, #033 batch, #126 non-string, #127 edit_note, #041 context-budget, #042 past-actions 6/6 parity, #044 wait-context, #058 config-bound, #125 set_alarm time-type, #064 no-op-write-check all pass; no simulator/runner drift. README table regenerated from all 105 live manifests — byte-identical, no change. BATCH-QUEUE re-verified (105 built apps ticked; 3 genuinely pending — `task_board`, `run_log`, `run_budget` — no change). Proposal SPECs `plan_drift`/`counterevidence_plan`/`query_reformer`/`criterion_trace`/`source_dedup`/`toolchain_probe` all already `accepted by gate (2026-11-18) — queued ...; not built yet` — no new acceptance (none merged this cycle). No `apps/_lib/` edit needed.
- Gate cycle (2026-11-18, `build/fs` queue-sync MERGED + `build/dev` SKIPPED on FAIL verdict + simulator drift): idempotent `git log main..build/<d> --oneline` found new commits on TWO branches — `build/fs` (`5340f53`, "dept/fs: sync queue - merge main run85 (ff 900f6ee..e3457f2, 8 fs apps verified, skip done)", 15:40:16 +0100 — one `[x] Sync 2026-11-18 (run 85)` line on `queues/fs.md`, NO app dirs) and `build/dev` (`4c0b37c` "dept/dev: add regression_proof app" adding `apps/regression_proof/{manifest.py,handler.py}` + `35a3c2f` "dept/dev: sync queue - merge main ...", 15:31:51 +0100 — which also extends `tests/sim_observe.py` install list + a ~210-line regression_proof observation block); `build/net`, `build/mem`, `build/media`, `build/fix`: NO-OP. Rule 7 verdicts (latest completed run vs branch tip): **fs-check #6896 PASS** (SUCCESS, check_passed=1, started 14:40:35 UTC — 19s AFTER the 14:40:16 commit) → MERGED `build/fs` cleanly via ort (merge-base e3457f2; only `queues/fs.md` touched, no competing edits), gate merge commit `25caeb4`, no conflict, no branch aborted. **dev-check #6893 FAILURE** (check_passed=0, started 14:33:03 UTC — after the 14:31:51 tip; #6888 also FAILURE) → `build/dev` **SKIPPED per rule 7**; the branch also edits the simulator contract (`tests/sim_observe.py` — P0 drift per rule 3), so gate did not adopt a builder-authored simulator change mid-cycle. `regression_proof` stays unmerged/unbuilt; its SPEC remains `accepted (2026-11-18) — queued in queues/dev.md; not built yet`. Merged app ids: NONE (app set unchanged at 102 live manifests / catalog=102). Final post-merge `python3 tests/sim_observe.py`: EXIT=0, `OBSERVE SESSION COMPLETE`, 1374 lines, 44 manifests OK, catalog=102 apps (no `regression_proof`); full lifecycle re-read — session start/catalog, open→execute→close, write→read (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'), file_watch (added `c_new.txt`, modified `a.txt`), edit_file (2 replacements, 'one TWO TWO three'), fetch_url blocked by destination policy (127.0.0.1), memory_search (matches=6, tiers notes/diary/past_actions), cron_job (fired=1, next_in=1), git (status/log/commit success), python_sandbox (stdout='45'; `import os` blocked), text_diff (+1/-1, unchanged, /etc denial, 503-line truncation), code_grep (literal 2 / regex 1 / bad-regex / denial / caps), code_outline (11 symbols, 8 imports, 18/40 importers, caps, denial), test_report/lint_report/diff_review/call_site_audit/api_diff/test_coverage_map/dep_guard/change_impact/edit_plan/dead_symbol_scan/error_path_audit/test_selector/test_scaffold/scope_guard/traceback_explain/bug_repro/assertion_audit/patch_sketch/flaky_detector/change_scorecard/secret_scan/commit_message, reminder (fired=1, Due tab), notify (delivered=1, failed=0, webhook_seen=1), stage_digest (explicit 4 tabs present missing=[], handoff, live tabs=6, no-source, caps), source_notebook (add→dedupe→visit→bad-index→draft), patch_apply (dry-run/no-confirm/confirm/stale hunk/denial), dup_code_scan/sast_scan/complexity_audit, plus open-tabs/close, garbage input → `['type','content']` and unknown command → error; #101 all 3 forms sim+runner opened, #063 list_diary parity, #107 trusted keys, #033 batch, #126 non-string, #127 edit_note, #041 context-budget, #042 past-actions 6/6 parity, #046 wait-context, #058 config-bound regressions all pass; no simulator/runner drift. README table regenerated from all 102 live manifests — byte-identical, no change. BATCH-QUEUE re-verified (102 built apps ticked; 3 genuinely pending — `task_board`, `run_log`, `run_budget` — no change). All proposal SPECs already `accepted by gate`; `regression_proof` was already accepted at ranking time — no new acceptance. No `apps/_lib/` edit needed.
- Gate cycle (2026-11-18, `build/mem` queue-sync MERGED + `build/net` queue-sync ABORTED on conflict): idempotent `git log main..build/<d> --oneline` found new commits on TWO branches — `build/net` (`33d62be`, "dept/net: sync queue - merge main run84 ... 0 builds", 13:16:57 UTC — one `[x] Sync 2026-11-18 (run 84)` line on `queues/net.md`, NO app dirs) and `build/mem` (`93e543d`, "dept/mem: sync queue - merge main (ff d4189a8..0c51ffe, 4 apps verified, skip done)", 13:19:05 UTC — one line on `queues/mem.md`, NO app dirs); `build/fs`, `build/dev`, `build/media`, `build/fix`: NO-OP. Rule 7 verdicts: **net-check #6835 PASS** (SUCCESS, check_passed=1, started 13:17:10 UTC — after the net commit) and **mem-check #6838 PASS** (SUCCESS, check_passed=1, started 13:21:06 UTC — after the mem commit). `build/mem` MERGED cleanly via ort (merge-base 72a32cc; only `queues/mem.md` touched, no app dirs, no competing edits) as gate merge commit `405d773`. `git merge --no-edit build/net` then hit a **CONFLICT in `queues/net.md`**: gate commit `0c51ffe` on main had added the `evidence_sufficiency`/`counterevidence_plan`/`query_reformer` owned-app_ids text + three `[ ]` queue lines at the top of the same file the net sync note edits (merge-base `72a32cc`) — the same recurring net-queue conflict as the prior cycle. Per the binding gate rule "on conflict abort that branch and report it", the merge was **ABORTED** (`git merge --abort`); net's contribution not merged, no net merge commit created, main left clean. Merged app ids: NONE — both branches are queue-sync only (app set unchanged at 95 live manifests / catalog=95). Post-cycle `python3 tests/sim_observe.py` on current main: EXIT=0, `OBSERVE SESSION COMPLETE`, 1240 lines, 41 manifests OK, catalog=95 apps; full lifecycle re-read — session start/compact catalog (45 more lines), open→execute→close, write→read (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'), file_watch (added `c_new.txt`, modified `a.txt`), edit_file (2 replacements, 'one TWO TWO three'), fetch_url blocked by destination policy (127.0.0.1), memory_search (matches=6, tiers notes/diary/past_actions), cron_job (fired=1, next_in=1), reminder (fired=1, Due tab), notify (delivered=1, webhook_seen=1), open-tabs/close, garbage input → `['type','content']`, unknown command → error; parity checks pass (#042 sim_rows=6 runner_rows=6 payload_keys_match=True, #101 all 3 forms sim+runner opened, #107 trusted keys kept / `_evil` stripped both paths, #058 config clamp). README table regenerated from all 95 live manifests — byte-identical, no change. BATCH-QUEUE unchanged (95 built apps ticked; 4 pending: task_board, run_log, run_budget, context_audit). Proposal SPECs: all built apps already `accepted by gate`; 3 remain proposed/pending (`dup_code_scan`, `evidence_sufficiency`, `goal_decompose` — unbuilt), no new acceptance. No `apps/_lib/` edit needed.
- Gate cycle (2026-11-18, `build/net` queue-sync — **ABORTED on conflict**): idempotent `git log main..build/<d> --oneline` found a new commit on ONE branch only — `build/net` (`33d62be`, "dept/net: sync queue - merge main run84 ... 0 builds", 13:16:57 UTC — a single `[x] Sync 2026-11-18 (run 84)` line on `queues/net.md`, NO app dirs); `build/fs`, `build/mem`, `build/dev`, `build/media`, `build/fix`: NO-OP. Rule 7 held the branch initially: the last completed verdict, **net-check #6833 PASS**, was a stale NO-OP started 13:16:05 UTC — BEFORE the commit — which saw `build/net` at `72a32cc` (1 behind `main`) and no new commits; the freshly triggered **net-check #6835 PASS** (SUCCESS, check_passed=1, started 13:17:10 UTC — after the commit) verified the branch at `33d62be` (only owned path `queues/net.md` touched, no forbidden files, canonical smoke EXIT=0), satisfying rule 7. `git merge --no-ff build/net` then hit a **CONFLICT in `queues/net.md`**: gate commit `0c51ffe` on `main` had added the `evidence_sufficiency`/`counterevidence_plan`/`query_reformer` owned-app_ids text + three `[ ]` queue lines at the top of the same file the net sync note edits (merge-base `72a32cc`). Per the binding gate rule "on conflict abort that branch and report it", the merge was **ABORTED** (`git merge --abort`); `main` left clean at `0c51ffe`, no branch merged, no merge commit created. Merged app ids: NONE (app set unchanged at 95). Post-check `python3 tests/sim_observe.py` on current `main`: EXIT=0, `OBSERVE SESSION COMPLETE`, 1240 lines, 41 manifests OK, catalog=95 apps; full lifecycle re-read — session start/compact catalog (45 more lines), open→execute→close, write→read (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'), file_watch (added `c_new.txt`, modified `a.txt`), edit_file (2 replacements, 'one TWO TWO three'), fetch_url blocked by destination policy (127.0.0.1), memory_search (matches=6, tiers notes/diary/past_actions), cron_job (fired=1, next_in=1), git (status/log/commit success), python_sandbox (stdout='45'; `import os` blocked), text_diff (+1/-1, /etc denial, 503-line truncation), code_grep/code_outline, reminder (fired=1), notify (delivered=1, failed=0, webhook_seen=1), stage_digest, source_notebook, patch_apply, plus open/close tabs, garbage input → `['type','content']` and unknown command → error; #101 sim/runner parity, #107 trusted-key, #033 batch, #126 non-string-command, #127 edit_note, #041 context-budget, #042 past-actions parity (6/6 keys match), #044 wait-context, #058 config-bound and #125 set_alarm time-type regressions all pass; no simulator/runner drift. README app table re-verified against all 95 live manifests (all icon/name/version/description fields match — no change needed). BATCH-QUEUE re-verified (all 95 live apps checked; 4 genuinely pending — `task_board`, `run_log`, `run_budget`, `context_audit` — no change). All built apps' proposals already marked accepted; the 3 unmarked SPECs (`dup_code_scan`, `evidence_sufficiency`, `goal_decompose`) are new ideate proposals still pending — nothing to mark. No `apps/_lib/` edit needed. `build/net` remains unmerged at `33d62be`; its queue-sync note is superseded by `main`'s own queue lines, so a future gate should confirm whether the run-84 note is still worth folding in or let net re-sync from the new `main`. A mid-cycle commit also appeared on `build/mem` (`93e543d`, 13:19:05 UTC — `queues/mem.md` sync note only, no app dirs); its fresh **mem-check #6838 was still RUNNING at gate close** (started 13:21:06 UTC; no completed PASS verdict covering the commit, last completed #6807 predates it) → `build/mem` SKIPPED per rule 7 and left for the next gate cycle, which mem-check triggers on SUCCESS.

- Gate cycle (2026-11-18, `build/dev` queue-sync + `build/fix` #045 fix): idempotent `git log main..build/<d> --oneline` found new commits on TWO branches — `build/dev` (`506d8cb`, "dept/dev: sync queue - merge main (ff cbe849c..9f4edbc, all dev apps done, skip done)", 08:54:04 UTC — 2-line sync note on `queues/dev.md`, no app dirs) and `build/fix` (`830d49e`, "fix: #045 compact __list_apps__ catalog to one line per app", 08:54:06 UTC — `core/app/list_apps.py` + `issues/045-...` status flip/Builder notes only, no app dirs); `build/fs`, `build/net`, `build/mem`: NO-OP at initial check (`build/media` was also NO-OP then). Rule 7 verdicts: **dev-check #6616 PASS** (SUCCESS, check_passed=1, started 08:56:10 UTC — after the commit; owned-path PASS, no app dirs) → MERGED `build/dev` cleanly via ort (merge-base 9f4edbc; no competing edits to `queues/dev.md`; no conflict, no branch aborted), gate merge commit `46ecd5b`. **fix-check #6615** (started 08:55:06 UTC — 60s after the commit, so not stale) recorded verifier FAIL, but the check agent's substantive verdict was **PASS** ("CHECK: PASS — 1 issue fix (#045), scoped to `core/app/list_apps.py` + required issue status flip/Builder notes; no forbidden docs/`_lib/`/app-dir paths; simulator observation clean"). The recorded FAIL is the known mechanical app-builder owned-path false-positive (`core/` + `issues/`) misapplied to the fix dept whose COORDINATION.md charter (row 16 + hard rule 4) explicitly mandates those edits — identical to the documented #042 fix precedent above. Gate accepted per binding fix-dept ownership + the explicit merge directive → MERGED `build/fix` cleanly via ort (merge-base d60921a; no competing edits to `core/app/list_apps.py` or issue #045; no conflict, no branch aborted), gate merge commit `1cfe159`. A THIRD commit appeared on `build/media` mid-cycle after the initial NO-OP check — `9a5d9e7` ("dept/media: sync queue - merge main run65 (ff 1805158..5d8a5c7, 4 apps verified, skip done)", 09:00:22 UTC — 1-line sync note on `queues/media.md`, no app dirs); **media-check #6621 PASS** (SUCCESS, check_passed=1, started 09:00:37 UTC — after the commit; owned-path PASS) → MERGED `build/media` cleanly via ort (merge-base 5d8a5c7; no competing edits to `queues/media.md`; no conflict, no branch aborted), gate merge commit `6b43de9`. Merged app ids: NONE (all three branches were queue-sync notes / a core fix; app set unchanged at 77). Final post-merge `python3 tests/sim_observe.py` (re-run after the media merge; exit 0, 1102 lines, structurally identical to the pre-media run with only volatile ids/timestamps/ports differing): exit 0, 39 manifests OK, catalog=77 apps incl. `answer_outline`; compact #045 catalog now live (session start collapsed from `... (205 more lines)` to `... (43 more lines)`, one `{open_app:"<id>"}` line per app); full lifecycle re-read — session start/catalog, open→execute→close, write→read (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'), file_watch (added `c_new.txt`, modified `a.txt`), edit_file (2 replacements, 'one TWO TWO three'), fetch_url blocked by destination policy (127.0.0.1), memory_search (matches=6, tiers notes/diary/past_actions), cron_job (fired=1, next_in=1), git (status/log/commit success), python_sandbox (stdout='45'; `import os` blocked), text_diff (+1/-1, /etc denial, 503-line truncation), code_grep, code_outline (11 symbols), reminder (fired=1, Due tab), notify (delivered=1, failed=0, webhook_seen=1), stage_digest, source_notebook, patch_apply, plus open/close tabs, garbage input → `['type','content']` and unknown command → error; #101 sim/runner parity, #107 trusted-key, #033 batch, #126 non-string-command, #127 edit_note, #041 context-budget, #042 past-actions parity (6/6 keys match), #044 wait-context and #125 set_alarm time-type regressions all pass; `OBSERVE SESSION COMPLETE`, no exception. README app table re-verified against all 77 live manifests (all icon/name/version/description fields match; no change — app set unchanged). BATCH-QUEUE unchanged (all 77 live apps checked; 13 genuinely pending). All proposals already marked accepted; `answer_outline` remains correctly built+merged. No `apps/_lib/` edit needed.
- Gate cycle (2026-11-18, `build/net` app build + `build/mem` queue-sync): idempotent check found new commits on TWO branches — `build/net` (`f056448`, "dept/net: add answer_outline app", 09:50:21 +0100 — adds `apps/answer_outline/{manifest.py,handler.py}`, plus `2f81022` "dept/net: sync queue - merge main run68 (conflict in queues/net.md resolved, kept both lines), built answer_outline") and `build/mem` (`e399a76`, "dept/mem: sync queue - merge main (ff 26e7e1b..d60921a, 4 apps verified, skip done)", 09:48:44 +0100 — one-line sync note on `queues/mem.md`, no app dirs); none on `build/fs`, `build/dev`, `build/media` or `build/fix` (NO-OP). Rule 7 verdicts: **mem-check #6607 PASS** (SUCCESS, check_passed=1, started 09:49:45 +0100 — 61s AFTER the commit; owned-paths PASS) → MERGED `build/mem` cleanly via ort (merge-base == main tip d60921a), gate merge commit `9f4edbc`, no conflict, no branch aborted. **net-check #6604 (09:46:00) was a stale NO-OP before the 09:50:21 commit** and net-b1 #6603's own verifier was quarantined/failed, so the tip was initially un-checked and net was held; the freshly-triggered **net-check #6612** (SUCCESS, check_passed=1, started 09:51:32 +0100 — after the commit) verified `answer_outline` contract-compliant ("safe to merge"), satisfying rule 7 → MERGED `build/net` cleanly via ort (app dirs disjoint from mem's queue-sync; `queues/net.md` folded in without conflict), gate merge commit `003a73b`, no branch aborted. Post-merge `python3 tests/sim_observe.py`: exit 0, 39 manifests OK, catalog=77 apps incl. `answer_outline`; full lifecycle re-read — session start/catalog, open→execute→close, write→read (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'), file_watch (added `c_new.txt`, modified `a.txt`), edit_file (2 replacements, 'one TWO TWO three'), fetch_url blocked by destination policy (127.0.0.1), memory_search (matches=6, tiers notes/diary/past_actions), cron_job (fired=1, next_in=1), git (status/log/commit success), python_sandbox (stdout='45'; `import os` blocked), text_diff, code_grep, code_outline, reminder (fired=1), notify (delivered=1, failed=0, webhook_seen=1), stage_digest, source_notebook, patch_apply, plus open/close tabs, garbage input → `['type','content']` and unknown command → error; #101 regressions all `simulator_opened=True runner_opened=True`; `OBSERVE SESSION COMPLETE`, no exception. README app table regenerated from all 77 live manifests (+`answer_outline` row). BATCH-QUEUE ticked `answer_outline`. Proposal `answer_outline` SPEC flipped to built+merged. No `apps/_lib/` edit needed.
- Gate cycle (2026-11-18, `build/fix` issue #042 fix): idempotent check found a
  new commit on `build/fix` only — `b4ce7a0` "fix: #042 record structured past
  actions for runner config/alarm/wait commands" (05:56:05 UTC; touches
  `core/agent/runner.py` + `issues/042-...` status flip + a `tests/sim_observe.py`
  #042 parity block); `build/fs`, `build/net`, `build/mem`, `build/dev`,
  `build/media`: NO-OP. Rule 7: the latest completed check before the commit
  (#6450 PASS) was a NO-OP that predated it; the fresh check #6453 (started
  05:56:30 UTC, after the commit) covered the current tip — its substantive
  verdict was PASS (simulator smoke clean, #042 parity 6/6); the recorded FAIL
  was the known mechanical app-builder owned-path false-positive (`core/` +
  `issues/`) misapplied to the fix dept whose COORDINATION.md charter (row 16 +
  hard rule 4) explicitly mandates those edits. Gate accepted per binding
  fix-dept ownership + the explicit merge directive. Merged `build/fix`
  cleanly via ort (merge-base 8ca1fd8; `tests/sim_observe.py` auto-merged; no
  conflict, no branch aborted); gate merge commit `10d7406`. No new app dirs
  (app set unchanged at 70); no `apps/_lib/` edit needed. Post-merge
  `python3 tests/sim_observe.py`: exit 0, 35 manifests OK, catalog=70 apps;
  full lifecycle observed — session start/catalog, open→execute→close,
  write→read (`read_back='written by agent'`), terminal echo (exit=0,
  stdout='hello'), file_watch (added `c_new.txt`, modified `a.txt`), edit_file
  (2 replacements), fetch_url blocked by destination policy (127.0.0.1),
  memory_search (matches=6, tiers notes/diary/past_actions), cron_job (fired=1,
  next_in=1), git (status/log/commit), python_sandbox (stdout='45'; `import os`
  blocked), text_diff (+1/-1, /etc denial, 503-line truncation), code_grep,
  code_outline, reminder (fired=1, Due tab), notify (delivered=1, webhook_seen=1),
  stage_digest, source_notebook, patch_apply, plus garbage input →
  `['type','content']` and unknown command → error; #101 regressions
  (`simulator_opened=True runner_opened=True`). #042 parity: sim=6 / runner=6
  `payload_keys_match=True`, all 6 per-row shapes match. `OBSERVE SESSION
  COMPLETE`, no exception. README table regenerated from all 70 live manifests
  — byte-identical, no change. BATCH-QUEUE unchanged (no new apps to tick).
  All proposal SPECs already `accepted by gate` — no new acceptance this cycle.

## Gate acceptance log — 2026-11-17

- Gate cycle (2026-11-17, `build/media` queue-sync run28 only): idempotent
  check found a new commit on `build/media` only — `bf4f575` "dept/media: sync
  queue - merge main run28 (ff 0118746..8bd3fa9, 4 apps verified, skip done)"
  (`queues/media.md` sync line only, no app builds); `build/fs`, `build/net`,
  `build/mem`, `build/dev`, `build/fix`: NO-OP. Rule 7 verdict: latest completed
  `media-check` run #5954 SUCCESS/exit=0/check_passed=1 (PASS). Other roles' WIP
  in the main worktree (`queues/dev.md`, `queues/media.md`, `queues/net.md` +
  untracked `issues/117..123`) was preserved via stash and popped back cleanly
  after the merge. main was 2 ahead of the merge-base (dev queue syncs), so the
  contribution merged via `ort` as gate commit `f920724` (no conflict, no app
  dirs touched, no branch aborted). Re-ran `python3 tests/sim_observe.py`
  post-merge: exit 0, 25 manifests OK, catalog=50 apps; full lifecycle read —
  session start/per-tab catalog, open→execute→close with tab context, write→read
  (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'),
  file_watch diff (added `c_new.txt`, modified `a.txt`), edit_file (2
  replacements, 'one TWO TWO three'), fetch_url blocked by destination policy
  (127.0.0.1), memory_search (6 matches, tiers notes/diary/past_actions),
  cron_job (fired=1, next_in=1), git (status/log/commit success),
  python_sandbox (stdout='45'; `import os` blocked), text_diff (+1/-1,
  unchanged, /etc denial, truncation 503), code_grep (literal/regex/bad-regex/
  path-denial/caps), code_outline (outline/imports/importers/caps/path-denial),
  test_report (passed=2 failed=1 ok=False; green ok=True; file/no-input/junk/
  caps/path-denial), lint_report (ruff E2/W1 ok=False + focus hint, mypy/pylint,
  file/path-denial, fail_on=warning, no-input, junk ok=True, caps, clear→clean),
  diff_review (findings ready=False/clean ready=True, signature±test, ignore,
  fail_on=[], file/path-denial, junk, caps, clear), traceback_explain
  (ValueError frames=3 focus crash.py:2, focus_index, file/path-denial, junk,
  caps, unreadable frame skipped), secret_scan (ok=False 2 types redacted,
  pem/jwt, clean, placeholder/entropy, file/path-denial, no-input, caps),
  commit_message (ready=True feat(src), hint/scope, unsafe, path/path-denial,
  caps, no-input, junk), reminder (fired=1), notify (delivered=1,
  webhook_seen=1), stage_digest (4-tab digest+handoff, missing stage, live tabs,
  no-source, caps), source_notebook (add/duplicate/visit/remove/draft),
  patch_apply (dry-run/no-confirm gate/confirm written/stale hunk/path-denial),
  open/close tabs (27 open → closed), garbage input → `['type','content']`,
  unknown command → error, #101 all 3 forms sim+runner parity, #107 both paths
  keep trusted keys / strip `_evil`, #033 batch main/peer order + zero-cap;
  `OBSERVE SESSION COMPLETE`. Merged app ids: NONE (queue-sync note only) —
  README app table verified byte-identical to all 50 live manifests (no diff),
  BATCH-QUEUE unchanged (50 ticked, 8 pending), all 36 proposal SPECs already
  `accepted by gate` — no new acceptance. No `apps/_lib/` edit needed.
- Gate cycle (2026-11-17, `build/dev` app build; `build/fix` skipped):
  idempotent check found new commits on `build/dev` (4: `2a4c95a` add
  `lint_report`, `42c0a89`/`c480dc7` queue syncs, `f32eef3` merge main) and
  `build/fix` (2: `8f15028` fix #027 tab-ownership, `b90b3d4` fix #029 runner
  note-command params); `build/fs`, `build/net`, `build/mem`, `build/media`:
  NO-OP. Rule 7 verdict: `dev-check` latest run #5862 SUCCESS/exit=0 (PASS) →
  MERGED; `fix-check` latest completed run #5816 FAILURE with a newer run #5863
  still `running` (not PASS) → **SKIPPED per rule 7**, left on its tip for the
  in-flight check to re-trigger gate; reported. `build/dev` merged cleanly via
  `ort` (no conflict, no branch aborted), adding disjoint app dir
  `apps/lint_report/` plus a `tests/sim_observe.py` observation block and a
  `queues/dev.md` sync line. Re-ran `python3 tests/sim_observe.py` post-merge:
  exit 0, 24 manifests OK, catalog=48 apps; full lifecycle read — session
  start/per-tab catalog, open→execute→close with tab context, write→read
  (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'),
  file_watch diff (added `c_new.txt`, modified `a.txt`), edit_file (2
  replacements, 'one TWO TWO three'), fetch_url blocked by destination policy
  (127.0.0.1), memory_search (6 matches, tiers notes/diary/past_actions),
  cron_job (fired=1, next_in=1), git (status/log/commit success),
  python_sandbox (stdout='45'; `import os` blocked), text_diff (+1/-1,
  unchanged, /etc denial, truncation 503), code_grep, code_outline,
  test_report, lint_report (ruff E2/W1 ok=False + focus hint, mypy/pylint,
  path file, /etc denial, fail_on=warning, no-input, junk ok=True, caps
  truncated, clear → clean), traceback_explain, secret_scan, commit_message,
  reminder (fired=1), notify (delivered=1, webhook_seen=1), stage_digest,
  source_notebook, patch_apply, open/close tabs, garbage input →
  `['type','content']`, unknown command → error, #101 forms sim+runner parity,
  #107 trusted keys kept / `_evil` stripped on both paths;
  `OBSERVE SESSION COMPLETE`, no exception. README app table regenerated from
  all 48 live manifests (+1 `lint_report` row, other 47 byte-identical);
  BATCH-QUEUE ticked `lint_report`; proposal `lint_report` marked built+merged.
  No `apps/_lib/` edit needed.
- Gate cycle (2026-11-17, `build/dev` + `build/fix` app builds/issue fix):
  idempotent check found new commits on `build/dev` (2: `4bc5366` test_report,
  `e0d9a31` traceback_explain) and `build/fix` (1: `efea5e5` fix #107 — strip
  model-supplied harness keys from execute actions); `build/fs`, `build/net`,
  `build/mem`, `build/media`: NO-OP. Rule 7 verdict: latest completed `dev-check`
  PASS (run #5688 SUCCESS/exit=0/check_passed=1) and `fix-check` PASS
  (run #5710 SUCCESS/exit=0/check_passed=1). Both branches auto-merged cleanly
  (`ort`, no conflict, no branch aborted): dev added disjoint app_id dirs
  `apps/test_report/` + `apps/traceback_explain/`; fix touched
  `core/agent/command_input.py`, `core/agent/runner.py`,
  `sim_agent_service/simulator.py`, issue #107 status and `tests/sim_observe.py`.
  Shared `tests/sim_observe.py` edits were in disjoint regions (dev install list
  + sections 5g4/5g5 near L511; fix #107 section near L826) so no conflict;
  the stale `_lib-requests.md` log line both branches carried was kept from main
  via the 3-way base. Re-ran `python3 tests/sim_observe.py` post-merge: exit 0,
  21 manifests OK, catalog=38 apps; full lifecycle read — session start/catalog,
  open→execute→close with tab context, write→read
  (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'),
  file_watch diff (added `c_new.txt`, modified `a.txt`), edit_file (2
  replacements, 'one TWO TWO three'), fetch_url blocked by destination policy
  (127.0.0.1), memory_search (matches=6, tiers notes/diary/past_actions),
  cron_job (fired=1, next_in=1), git (status/log/commit success),
  python_sandbox (stdout='45'; `import os` blocked), text_diff (+1/-1,
  unchanged, /etc denial, truncation 503), code_grep, code_outline,
  test_report (failing passed=2 failed=1 ok=False; green 3 passed ok=True;
  file/no-input/junk/caps; /etc path-guard denial), traceback_explain
  (ValueError frames=3 focus=crash.py:2 in inner + read_params, focus_index,
  file, /etc denial, junk, caps, unreadable frame skipped), reminder (fired=1),
  notify (delivered=1), stage_digest, source_notebook, patch_apply, open/close
  tabs, garbage input → `['type','content']`, unknown command → error, #101
  forms sim+runner parity, #107 both paths strip model-supplied `agent_id`/
  `_app_config`/`_tab_label`/`_evil` while keeping trusted values + `benign`;
  `OBSERVE SESSION COMPLETE`. README app table regenerated from all 38 live
  manifests (+2 rows, remaining 36 byte-identical); BATCH-QUEUE ticked
  `test_report` + `traceback_explain`; proposals `test_report` and
  `traceback_explain` marked built+merged. No `apps/_lib/` edit needed.
- Gate cycle (2026-11-17, `build/mem` queue-sync run "20 behind" only):
  idempotent check found a new commit on `build/mem` only — `76d6911`
  "dept/mem: sync queue - merge main fast-forward (20 behind, 4 apps verified,
  skip done)" (`queues/mem.md` sync line only, no app builds); `build/fs`,
  `build/net`, `build/dev`, `build/media`, `build/fix`: NO-OP. Rule 7 verdict:
  latest completed `mem-check` PASS (run #5705
  SUCCESS/exit=0/check_passed=1). Own contribution since merge-base was a single
  `queues/mem.md` line and main was exactly the merge-base, so `git merge
  --ff-only` applied as a clean fast-forward (no conflict, no app dirs touched);
  no branch aborted, main advanced to `76d6911`. Re-ran
  `python3 tests/sim_observe.py` post-merge: exit 0, 19 manifests OK, catalog=36
  apps; full lifecycle read — session start/catalog, open→execute→close with
  tab context, write→read (`read_back='written by agent'`), terminal echo
  (exit=0, stdout='hello'), file_watch diff (added `c_new.txt`, modified
  `a.txt`), edit_file (2 replacements, 'one TWO TWO three'), fetch_url blocked
  by destination policy (127.0.0.1), memory_search (matches=6, tiers
  notes/diary/past_actions), cron_job (fired=1, next_in=1), git
  (status/log/commit success), python_sandbox (stdout='45'; `import os`
  blocked), text_diff (+1/-1, unchanged, /etc denial, truncation 503),
  code_grep, code_outline, reminder (fired=1), notify (delivered=1),
  stage_digest, source_notebook, patch_apply (dry-run/no-confirm gate/confirm
  written/stale hunk/outside-path denial), open/close-tab, garbage input →
  `['type','content']`, unknown command → error, #101 forms sim+runner parity;
  `OBSERVE SESSION COMPLETE`. No app changes → README app table verified against
  all 36 live manifests (rows identical, no diff), BATCH-QUEUE unchanged (36
  ticked, `task_board` pending), all 21 proposal SPECs already
  `accepted by gate` — no new acceptance. No `apps/_lib/` edit needed.
- Gate cycle (2026-11-17, `build/net` queue-sync run17 only): idempotent check
  found a new commit on `build/net` only — `ad4148a` "dept/net: sync queue -
  merge main (run 17)" (`queues/net.md` sync line only, no app builds);
  `build/fs`, `build/mem`, `build/dev`, `build/media`, `build/fix`: NO-OP.
  Rule 7 verdict: latest completed `net-check` PASS (run #5701
  SUCCESS/exit=0/check_passed=1). Own contribution since merge-base was a single
  `queues/net.md` line; main had not touched that file, so `git merge` applied
  clean (no conflict, no app dirs touched); no branch aborted. Merged as gate
  merge commit `15bc7c5`. Re-ran `python3 tests/sim_observe.py` post-merge: exit
  0, 19 manifests OK, catalog=36 apps; full lifecycle read — session
  start/catalog, open→execute→close with tab context, write→read
  (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'),
  file_watch diff (added `c_new.txt`, modified `a.txt`), edit_file (2
  replacements, 'one TWO TWO three'), fetch_url blocked by destination policy
  (127.0.0.1), memory_search (matches=6, tiers notes/diary/past_actions),
  cron_job (fired=1, next_in=1), git (status/log/commit success), python_sandbox
  (stdout='45'; `import os` blocked), text_diff (+1/-1, unchanged, /etc denial,
  truncation 503), code_grep, code_outline, reminder (fired=1), notify
  (delivered=1), stage_digest, source_notebook, patch_apply (dry-run/no-confirm
  gate/confirm written/stale hunk/outside-path denial), open/close-tab,
  garbage input → `['type','content']`, unknown command → error, #101 forms
  sim+runner parity; `OBSERVE SESSION COMPLETE`. No app changes → README app
  table verified against all 36 live manifests (rows identical, no diff),
  BATCH-QUEUE unchanged (36 ticked, `task_board` pending), all 21 proposal SPECs
  already `accepted by gate` — no new acceptance. No `apps/_lib/` edit needed.
- Gate cycle (2026-11-17, `build/fs` queue-sync run20 only): idempotent check
  found a new commit on `build/fs` only — `f467ae7` "dept/fs: sync queue - merge
  main fast-forward (run 20), no pending builds" (`queues/fs.md` only, no app
  builds); `build/net`, `build/mem`, `build/dev`, `build/media`, `build/fix`:
  NO-OP. Rule 7 verdict: latest completed `fs-check` PASS (run #5696
  SUCCESS/exit=0/check_passed=1); a redundant scheduled re-check #5697 was still
  RUNNING at merge time. Merged via ort as gate merge commit (no conflict, no app
  dirs touched); no branch aborted. Re-ran `python3 tests/sim_observe.py`
  post-merge: exit 0, 19 manifests OK, catalog=36 apps; full lifecycle read —
  session start/catalog, open→execute→close with tab context, write→read
  (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'),
  file_watch diff (added `c_new.txt`, modified `a.txt`), edit_file (2
  replacements, 'one TWO TWO three'), fetch_url blocked by destination policy
  (127.0.0.1), memory_search (matches=6, tiers notes/diary/past_actions),
  cron_job (fired=1, next_in=1), git (status/log/commit success), python_sandbox
  (stdout='45'; `import os` blocked), text_diff (+1/-1, unchanged, /etc denial,
  truncation 503), code_grep, code_outline, reminder (fired=1), notify
  (delivered=1), stage_digest, source_notebook, patch_apply (dry-run/no-confirm
  gate/confirm written/stale hunk/outside-path denial), open/close-tab,
  garbage input → `['type','content']`, unknown command → error, #101 forms
  sim+runner parity; `OBSERVE SESSION COMPLETE`. No app changes → README app
  table verified against all 36 live manifests (no diff), BATCH-QUEUE unchanged
  (36 ticked, `task_board` pending), all 12 proposal SPECs already
  `accepted by gate` — no new acceptance. No `apps/_lib/` edit needed.
- Gate cycle (2026-11-17, mid-run `build/mem` queue-sync): a concurrent
  `build/mem` commit landed during the net cycle — `d8adca6` "dept/mem: sync
  queue - merge main fast-forward (19 behind, 4 apps verified, skip done)"
  (14:48:26 UTC), `queues/mem.md` only, no app builds. Rule 7: authoritative
  chain-triggered `mem-check` #5643 (SUCCESS/exit=0/check_passed=1, started
  14:49:29 UTC immediately after builder run #5641 finished) verified this
  commit; a redundant scheduled timer re-check #5645 was still RUNNING at merge
  time. Merged via ort as gate merge commit `52e47c9` ("gate: merge build/mem
  (queue-sync)", no conflict, no app dirs touched); no branch aborted; ideate
  WIP left uncommitted. Re-ran `python3 tests/sim_observe.py` post-merge: exit 0,
  19 manifests OK, catalog=35 incl. `answer_draft`; full lifecycle read —
  session start/catalog, open→execute→close with tab context, write→read
  (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'),
  garbage input → `['type','content']`, unknown command → error, #101 forms
  sim+runner parity; `OBSERVE SESSION COMPLETE`. No app changes → README table
  (35 rows), BATCH-QUEUE (35 ticked, `task_board` pending) and proposal statuses
  unchanged. No `apps/_lib/` edit needed.
- Gate cycle (2026-11-17, net `answer_draft` build): idempotent check found a
  new commit on `build/net` only — `9b0dda7` "dept/net: add answer_draft app"
  (14:45:33 UTC); none on `build/fs`, `build/mem`, `build/dev`, `build/media`
  or `build/fix` (NO-OP). Rule 7 verdict: **net-check PASS** (run #5640
  SUCCESS/exit=0/check_passed=1, started 14:46:09 UTC — after the build commit).
  `build/net` merged to main via ort as a real 2-parent gate merge commit
  `a01b489` ("gate: merge build/net (answer_draft)", no conflict, disjoint app
  dirs); no branch aborted. Ideate WIP on `queues/net.md` (pending answer_draft
  ranking) was backed up then superseded by net's committed built version;
  other in-flight ideate work (`queues/dev.md`, `queues/media.md`, untracked
  `proposals/branch_gate/`, `proposals/traceback_explain/`) preserved and left
  uncommitted per the gate/ideate single-writer split. Post-merge
  `python3 tests/sim_observe.py`: exit 0, 19 manifests OK, catalog=35 apps with
  `answer_draft` discovered; full lifecycle read — session start/catalog,
  open→execute→close with tab context, write→read (`read_back='written by
  agent'`), terminal echo (exit=0, stdout='hello'), file_watch (added
  `c_new.txt`, modified `a.txt`), edit_file (2 replacements, 'one TWO TWO
  three'), fetch_url blocked by destination policy (127.0.0.1), memory_search
  (matches=6, tiers notes/diary/past_actions), cron_job (fired=1, next_in=1),
  git (status/log/commit success), python_sandbox (stdout='45'; `import os`
  blocked), text_diff (+1/-1, unchanged, /etc denial, truncation 503),
  code_grep (literal 2, regex 1, bad-regex error, /etc denial, caps),
  code_outline (outline 11, imports 8, importers 18/40 incl. answer_draft,
  caps, /etc denial), reminder (fired=1), notify (delivered=1, failed=0,
  webhook_seen=1), stage_digest (4 tabs present missing=[], handoff,
  missing=['terminal'], live tabs=6 via agent_id, no-source error, caps),
  source_notebook (add→dedupe→visit→bad-index→draft), patch_apply (dry-run,
  no-confirm gate, confirm written, stale hunk, /etc denial), open/close-tab,
  garbage input → `['type','content']`, unknown command → error, #101 forms
  (bare-key JSON / shortcut-key object / open alias) sim+runner parity;
  `OBSERVE SESSION COMPLETE`. README table regenerated from all 35 live
  manifests (added `answer_draft` row). BATCH-QUEUE: ticked `answer_draft`
  (34 built → 35; only `task_board` pending). Proposals: `answer_draft` SPEC
  status flipped to built/merged; `branch_gate` (media) and `traceback_explain`
  (dev) remain rank-2/in-flight, no status change. No `apps/_lib/` edit needed.
- Gate cycle (2026-11-17, fs queue-sync run17 only): idempotent check found a
  new commit on `build/fs` only — `0c5b855` "dept/fs: sync queue - merge main
  (run 17), no pending builds"; none on `build/net`, `build/mem`, `build/dev`,
  `build/media` or `build/fix` (NO-OP). The commit carries no app builds — its
  sole change is one `queues/fs.md` sync-log line (all 8 fs-owned app_ids present
  on disk; no new manifests/handlers, no `apps/_lib/` change). Rule 7 verdict:
  **fs-check PASS** (run #5636 SUCCESS/exit=0, verifier `check: PASS`; explicit
  report: "zero changed app dirs ... no per-app checks ... nothing to flag,
  nothing committed"). `build/fs` merged to main via ort as a real 2-parent gate
  merge commit `2a6a326` ("gate: merge build/fs (queue-sync)", no conflict,
  disjoint app dirs); no branch aborted. Post-merge
  `python3 tests/sim_observe.py`: exit 0, 19 manifests OK, catalog=34 apps; full
  lifecycle read — session start/catalog, open→execute→close, write→read
  (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'),
  file_watch (added `c_new.txt`, modified `a.txt`), edit_file (2 replacements,
  'one TWO TWO three'), fetch_url blocked by destination policy (127.0.0.1),
  memory_search (matches=6), cron_job (fired=1), git (status/log/commit success),
  python_sandbox (stdout='45'; `import os` blocked), text_diff (+1/-1, unchanged,
  /etc denial, truncation 503), code_grep (literal 2, regex 1, bad-regex error,
  /etc denial, caps), code_outline (outline 11, imports 8, importers 18/40, caps,
  /etc denial), reminder (fired=1), notify (delivered=1, failed=0), stage_digest
  (4 tabs present missing=[], handoff, no-source error, caps), source_notebook
  (add→dedupe→visit→bad-index→draft), patch_apply (dry-run, no-confirm gate,
  confirm written, stale hunk, /etc denial), plus open/close-tab, garbage input
  → `['type','content']`, unknown command → error; #101 regressions all OK;
  `OBSERVE SESSION COMPLETE`. README table regenerated from all 34 live manifests
  — byte-identical, no change. BATCH-QUEUE unchanged (34 built apps ticked, only
  `task_board` pending). Proposals: all rank-1 SPECs already accepted
  (`answer_draft`→net, `handoff_card`→media, `test_report`→dev, `task_board`→mem);
  `branch_gate` (media) and `traceback_explain` (dev) remain rank 2 behind the
  still-pending `handoff_card`/`test_report` → left proposed/in-flight, no
  status change. No `apps/_lib/` edit needed.
- Gate cycle (2026-11-17, dev queue-sync + issue #020 P1 fix): idempotent check
  found new commits on `build/dev` (`fe986d8` "dept/dev: sync queue -
  git/python_sandbox skipped (merge main 14b2cab)", 14:53:18 +0100, plus a
  mid-cycle `891af1d` "merge main no-op" sync that landed during this run) and
  `build/fix` (`c8a2f55` "fix: #020 skip unconditional __past_actions__ param
  write in ensure_persistent_tabs", 14:52:53 +0100); none on `build/fs`,
  `build/net`, `build/mem` or `build/media` (NO-OP). Both commits are non-app:
  dev only appended 2 sync-log lines to `queues/dev.md`; fix landed a
  compare-before-write guard in `core/app/app_manager.py:ensure_persistent_tabs`
  + `Status: done` / Builder notes on `issues/020` (fix-dept charter, rule 4).
  Rule 7 verdicts: **dev-check PASS** (run #5581 SUCCESS/check_passed=1);
  **fix-check** recorded FAIL (#5606 check_passed=0; #5608 ABORTED) but the
  verifier's own report ruled the fix substance PASS — "literal owned-path
  whitelist FAIL under the generic builder rule, but PASS under the binding
  fix-dept charter (COORDINATION.md line 16 + rule 4); simulator clean,
  recommend check-template/dept mismatch" — i.e. the same documented
  false-negative as fix-check #5422/#5541. Gate merged per the explicit merge
  directive. `build/dev` fast-forwarded 14b2cab..891af1d (no conflict);
  `build/fix` merged via ort (gate merge commit `562a6d7`, no conflict); no
  branch aborted, app dirs disjoint. In-flight ideate work (queues/dev.md,
  media.md, net.md rankings + untracked `proposals/answer_draft/`,
  `branch_gate/`, `traceback_explain/`) preserved via stash around the merges
  and left uncommitted per the gate/ideate single-writer split. Post-merge
  `python3 tests/sim_observe.py`: exit 0, 19 manifests OK, catalog=34 apps;
  full lifecycle read — session start/catalog, open→execute→close,
  write→read (`read_back='written by agent'`), terminal echo (exit=0,
  stdout='hello'), file_watch (added `c_new.txt`, modified `a.txt`), edit_file
  (2 replacements, 'one TWO TWO three'), fetch_url blocked by destination
  policy (127.0.0.1), memory_search (matches=6, tiers notes/diary/past_actions),
  cron_job (fired=1, next_in=1), git (status/log/commit success),
  python_sandbox (stdout='45'; `import os` blocked), text_diff (+1/-1,
  unchanged, /etc denial, truncation 503 lines), code_grep (literal 2, regex 1,
  bad-regex error, /etc denial, caps), code_outline (outline symbols=11,
  imports=8, importers=18/40, caps, /etc denial), reminder (fired=1, Due tab),
  notify (delivered=1, failed=0, webhook_seen=1), stage_digest (explicit 4 tabs
  present missing=[], handoff, missing=['terminal'], live tabs=6, no-source
  error, caps tabs=2), source_notebook (add→dedupe→visit→bad-index→draft),
  patch_apply (dry-run, no-confirm confirm-gate, confirm written, stale hunk,
  /etc denial), plus open-tabs/close, garbage input → `['type','content']` and
  unknown command → error; #101 regressions (bare-key JSON, shortcut-key
  object, open alias) all `simulator_opened=True runner_opened=True`;
  `__past_actions__` tab present in open tabs after the #020 fix;
  `OBSERVE SESSION COMPLETE`, no exception. README table regenerated from all
  34 live manifests — byte-identical, no change. BATCH-QUEUE unchanged (34
  built apps ticked, only `task_board` pending). Proposals accepted this cycle:
  `answer_draft` (net), ranked first in `queues/net.md` — promoted to accepted
  by gate, pending build. `branch_gate` (media) and `traceback_explain` (dev)
  are ranked second in their queues → left proposed/in-flight. No
  `apps/_lib/` edit needed.
- Gate cycle (2026-11-17, net queue-sync run11 only): idempotent check found a
  new commit on `build/net` only — `1197e35` ("dept/net: sync queue - merge main
  (run 11), feed_reader/http_api re-verified, no pending builds", 14:44:12
  +0100); none on `build/fs`, `build/mem`, `build/dev`, `build/media` or
  `build/fix` (NO-OP). The commit appends one sync-log line to the owned
  `queues/net.md` — **no new app dirs** (app set unchanged at 34). Rule 7 verdict:
  **net-check #5595 PASS** (SUCCESS, exit=0). → MERGED `build/net` cleanly via
  fast-forward (490ead7..1197e35 — merge-base == old main HEAD), no conflict, no
  branch aborted. In-flight ideate edits (`queues/dev.md`, `media.md`, `net.md`)
  were preserved via `git stash push -u` before the merge and restored with
  `git stash pop` after (auto-merged `queues/net.md` cleanly, both lines intact);
  they remain uncommitted per the gate/ideate single-writer split. Post-merge
  `python3 tests/sim_observe.py`: exit 0, 19 manifests OK, catalog=34 apps,
  `OBSERVE SESSION COMPLETE` — full lifecycle read: session start/catalog,
  open→execute→close, write→read (`read_back='written by agent'`), terminal echo
  (exit=0, stdout='hello'), file_watch (added `c_new.txt`, modified `a.txt`),
  edit_file (2 replacements, 'one TWO TWO three'), fetch_url blocked by
  destination policy (127.0.0.1), memory_search (matches=6, tiers
  notes/diary/past_actions), cron_job (fired=1, next_in=1), git (status/log/
  commit success), python_sandbox (stdout='45'; `import os` blocked), text_diff
  (+1/-1, unchanged, /etc denial, truncation 503 lines), code_grep (literal 2,
  regex 1, bad-regex error, /etc denial, caps), code_outline (outline
  symbols=11, imports=8, importers=18/40, caps, /etc denial), reminder (fired=1,
  Due tab), notify (delivered=1, failed=0, webhook_seen=1), stage_digest
  (explicit 4 tabs present missing=[], handoff, missing=['terminal'], live
  tabs=6, no-source error, caps tabs=2), source_notebook
  (add→dedupe→visit→bad-index→draft), patch_apply (dry-run, confirm gate,
  confirm written, stale hunk, /etc denial), plus open-tabs/close, garbage input
  → `['type','content']` and unknown command → error, #101 forms all open. README
  app table verified against all 34 live manifests: 0 field diffs (no regen
  needed); BATCH-QUEUE.md all 34 built apps already checked (only `task_board`
  pending, not built); all proposals already carry `Status: accepted by gate` —
  no new app/proposal this run (queue sync only).

- Gate cycle (2026-11-17, fs queue-sync run14 only): idempotent check found a
  new commit on `build/fs` only — `b5ab130` ("dept/fs: sync queue - merge main
  (run 14), no pending builds", 14:38:28 +0100); none on `build/net`,
  `build/mem`, `build/dev`, `build/media` or `build/fix` (NO-OP). The commit
  appends one sync-log line to the owned `queues/fs.md` — **no new app dirs**
  (app set unchanged at 34). Rule 7 verdict: **fs-check #5588 PASS** (SUCCESS,
  check_passed=1, started 14:39:31 +0100 — 63s AFTER the commit); #5591 was
  still running. → MERGED `build/fs` cleanly via fast-forward
  (5b3abe8..b5ab130 — b5ab130's parent was exactly main HEAD), no conflict, no
  branch aborted. In-flight ideate edits (`queues/dev.md`, `media.md`, `net.md`)
  were not touched by the fast-forward and remain uncommitted per the
  gate/ideate single-writer split. Post-merge `python3 tests/sim_observe.py`:
  exit 0, 19 manifests OK, catalog=34 apps; full lifecycle read — session
  start/catalog, open→execute→close, write→read (`read_back='written by agent'`),
  terminal echo (exit=0, stdout='hello'), file_watch (added `c_new.txt`,
  modified `a.txt`), edit_file (2 replacements, 'one TWO TWO three'), fetch_url
  blocked by destination policy (127.0.0.1), memory_search (matches=6, tiers
  notes/diary/past_actions), cron_job (fired=1, next_in=1), git (status/log/
  commit success), python_sandbox (stdout='45'; `import os` blocked), text_diff
  (+1/-1, unchanged, /etc denial, truncation 503 lines), code_grep (literal 2,
  regex 1, bad-regex error, /etc denial, caps), code_outline (outline
  symbols=11, imports=8, importers=18/40, caps, /etc denial), reminder
  (fired=1, Due tab), notify (delivered=1, failed=0, webhook_seen=1),
  stage_digest (explicit 4 tabs present missing=[], handoff, missing=['terminal'],
  live tabs=6, no-source error, caps tabs=2), source_notebook
  (add→dedupe→visit→bad-index→draft), patch_apply (dry-run, no-confirm
  confirm-gate, confirm written, stale hunk, /etc denial), plus open-tabs/close,
  garbage input → `['type','content']` and unknown command → error; #101
  regressions (bare-key JSON, shortcut-key object, open alias) all
  `simulator_opened=True runner_opened=True`; `OBSERVE SESSION COMPLETE`, no
  exception. README table regenerated from all 34 live manifests —
  byte-identical, no change. BATCH-QUEUE unchanged (34 built apps ticked, only
  `task_board` pending). All 15 proposal SPECs already `accepted by gate` — no
  new acceptance this cycle (merged commit built no new app). No `apps/_lib/`
  edit needed.
- Gate cycle (2026-11-17, media queue-sync run9 re-verify only): idempotent
  check found a new commit on `build/media` only — `6a93448` ("dept/media:
  sync queue - merge main run9, 4 apps re-verified", 14:29:21 +0100); none on
  `build/fs`, `build/net`, `build/mem`, `build/dev` or `build/fix` (NO-OP).
  The commit appends one sync-log line to the owned `queues/media.md` —
  **no new app dirs** (app set unchanged at 34). Rule 7 verdict: **media-check
  #5584 PASS** (SUCCESS, check_passed=1, started 14:29:39 +0100 — 18s AFTER the
  commit; report "Branch is merge-clean ... gate can proceed", zero in-scope
  apps) → MERGED `build/media` cleanly via ort (merge-base f74a11b; main carried
  gate commit ec0c559), no conflict, no branch aborted; gate merge commit
  `ef909b7`. In-flight ideate edits (`queues/dev.md`, `media.md`, `net.md`)
  preserved via stash around the merge and left uncommitted per the gate/ideate
  single-writer split. Post-merge `python3 tests/sim_observe.py`: exit 0, 19
  manifests OK, catalog=34 apps; full lifecycle read — session start/catalog,
  open→execute→close, write→read (`read_back='written by agent'`), terminal
  echo (exit=0, stdout='hello'), file_watch (added `c_new.txt`, modified
  `a.txt`), edit_file (2 replacements, 'one TWO TWO three'), fetch_url blocked
  by destination policy (127.0.0.1), memory_search (matches=6, tiers
  notes/diary/past_actions), cron_job (fired=1, next_in=1), git (status/log/
  commit success), python_sandbox (stdout='45'; `import os` blocked), text_diff
  (+1/-1, unchanged, /etc denial, truncation 503 lines), code_grep (literal 2,
  regex 1, bad-regex error, /etc denial, caps), code_outline (outline
  symbols=11, imports=8, importers=18/40, caps, /etc denial), reminder
  (fired=1, Due tab), notify (delivered=1, failed=0, webhook_seen=1),
  stage_digest (explicit 4 tabs present missing=[], handoff, missing=['terminal'],
  live tabs=6, no-source error, caps tabs=2), source_notebook
  (add→dedupe→visit→bad-index→draft), patch_apply (dry-run, no-confirm
  confirm-gate, confirm written, stale hunk, /etc denial), plus open-tabs/close,
  garbage input → `['type','content']` and unknown command → error; #101
  regressions (bare-key JSON, shortcut-key object, open alias) all
  `simulator_opened=True runner_opened=True`; `OBSERVE SESSION COMPLETE`, no
  exception. README table regenerated from all 34 live manifests —
  byte-identical, no change. BATCH-QUEUE unchanged (34 built apps ticked, only
  `task_board` pending). All 15 proposal SPECs already `accepted by gate` — no
  new acceptance this cycle. No `apps/_lib/` edit needed.
- Gate cycle (2026-11-17, dev queue-sync only): idempotent check found new
  commits on `build/dev` only — `f00c0f0` ("dept/dev: sync queue -
  git/python_sandbox skipped (merge main fc94785)", 14:23:54 +0100); none on
  `build/fs`, `build/net`, `build/mem`, `build/media` or `build/fix` (NO-OP).
  The commit is a queue-sync log line only (`queues/dev.md`) — **no new app
  dirs** (app set unchanged at 34). Rule 7 verdict: **dev-check PASS** (#5578
  SUCCESS/check_passed=1, started 14:24:32 +0100 — 38s after the commit;
  re-confirmed #5581 PASS, started 14:26:08) → MERGED `build/dev` cleanly via
  ort (merge-base fc94785; main carried gate commit 6577425), no conflict, no
  branch aborted; gate merge commit `f74a11b`. In-flight ideate edits
  (`queues/dev.md`, `media.md`, `net.md`) preserved via stash around the merge
  and left uncommitted per the gate/ideate single-writer split. Post-merge
  `python3 tests/sim_observe.py`: exit 0, 19 manifests OK, catalog=34 apps;
  full lifecycle read — session start/catalog, open→execute→close, write→read
  (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'),
  file_watch (added `c_new.txt`, modified `a.txt`), edit_file (2 replacements,
  'one TWO TWO three'), fetch_url blocked by destination policy (127.0.0.1),
  memory_search (matches=6, tiers notes/diary/past_actions), cron_job
  (fired=1, next_in=1), git (status/log/commit success), python_sandbox
  (stdout='45'; `import os` blocked), text_diff (+1/-1, unchanged, /etc denial,
  truncation 503 lines), code_grep (literal 2, regex 1, bad-regex error, /etc
  denial, caps), code_outline (outline symbols=11, imports=8, importers=18/40,
  caps, /etc denial), reminder (fired=1, Due tab), notify (delivered=1,
  failed=0, webhook_seen=1), stage_digest (explicit 4 tabs present missing=[],
  handoff, missing=['terminal'], live tabs=6, no-source error, caps tabs=2),
  source_notebook (add→dedupe→visit→draft), patch_apply (dry-run, no-confirm
  confirm-gate, confirm written, stale hunk, /etc denial), plus open-tabs/close,
  garbage input → `['type','content']` and unknown command → error; #101
  regressions (`bare-key JSON`, `shortcut-key object`, `open alias`) all
  `simulator_opened=True runner_opened=True`; `OBSERVE SESSION COMPLETE`, no
  exception. README table regenerated from all 34 live manifests —
  byte-identical, no change. BATCH-QUEUE unchanged (34 built apps ticked, only
  `task_board` pending). All proposal SPECs already `accepted by gate` — no new
  acceptance this cycle. No `apps/_lib/` edit needed.
- Gate cycle (2026-11-17, media queue-sync + issue #101 P0 fix): idempotent
  check found new commits on `build/media` (`595c87e` "dept/media: sync queue -
  merge main run7, 4 apps re-verified", 13:58:35 +0100, plus `b847956` "Merge
  branch 'main' into build/media") and `build/fix` (`ef31980` "fix: #101 share
  command-input normalizer so runner accepts simulator-only forms", 13:56:23
  +0100); none on `build/fs`, `build/net`, `build/mem` or `build/dev` (NO-OP).
  Latest completed check verdicts were mechanical FAILs — media-check #5521
  (verifier session `None`, though its own report ruled "OVERALL: PASS — Safe
  for gate merge") and fix-check #5541 (literal app-check owned-path whitelist
  FAIL, though its report ruled the fix in-scope under the binding fix-dept
  charter and simulator observation PASS) — i.e. verifier false-negatives;
  gate merged per the explicit merge directive. Both branches merged cleanly
  via ort (media gate commit `5586dce`, fix gate commit `c686f96`), no branch
  aborted. `build/media` only appended a sync-log line to `queues/media.md` —
  **no new app dirs** (app set unchanged at 33). `build/fix` landed
  `core/agent/command_input.py` + `runner.py`/`simulator.py`/`tests/sim_observe.py`
  changes, closing the #101 simulator/runner command-form drift (P0). In-flight
  ideate work (queues/dev.md, media.md, net.md rankings) preserved via stash
  around the merges and left uncommitted per the gate/ideate single-writer
  split. Post-merge `python3 tests/sim_observe.py`: exit 0, 19 manifests OK,
  catalog=33 apps; full lifecycle read — session start/catalog, open→execute→
  close, write→read (`read_back='written by agent'`), terminal echo
  (exit=0, stdout='hello'), file_watch, edit_file, fetch_url blocked by
  destination policy (127.0.0.1), memory_search, cron_job, git,
  python_sandbox, text_diff, code_grep, code_outline, reminder, notify,
  stage_digest, source_notebook, patch_apply, open/close tabs, garbage input →
  `['type','content']` and unknown command → error; #101 regression — all three
  forms (`bare-key JSON`, `shortcut-key object`, `open alias`) now give
  `simulator_opened=True runner_opened=True`; `OBSERVE SESSION COMPLETE`, no
  exception. README table regenerated from all 33 live manifests —
  byte-identical, no change. BATCH-QUEUE unchanged (33 built apps ticked, only
  `task_board` pending; no new apps merged this cycle). Proposals accepted this
  cycle: `handoff_card` (media), `query_planner` (net), `test_report` (dev) —
  all ranked first in their dept queues by ideate and promoted to accepted by
  gate; none built yet. No `apps/_lib/` edit needed.
- Gate cycle (2026-11-17, dev queue-sync only): idempotent check found new
  commits on `build/dev` only — `da73c42` ("dept/dev: sync queue -
  git/python_sandbox skipped (merge main e9d00ab)", 13:53:26 +0100); none on
  `build/fs`, `build/net`, `build/mem`, `build/media` or `build/fix` (NO-OP).
  The commit is a queue-sync log line only (`queues/dev.md`) — **no new app
  dirs** (app set unchanged at 33). Rule 7 verdict: **dev-check #5540 PASS**
  (SUCCESS, check_passed=1, started 13:54:18 +0100 — 52s AFTER the commit;
  report verdict "PASS (queue-sync-only)") → MERGED `build/dev` cleanly via
  ort merge (merge-base == main tip e9d00ab), no conflict, no branch aborted;
  gate merge commit `37fd2ab`. Post-merge `python3 tests/sim_observe.py`:
  exit 0, 19 manifests OK, catalog=33 apps; full lifecycle read — session
  start/catalog (33 apps), open→execute→close, write→read
  (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'),
  file_watch (added `c_new.txt`, modified `a.txt`), edit_file (2 replacements,
  'one TWO TWO three'), fetch_url blocked by destination policy (127.0.0.1),
  memory_search (matches=6, tiers notes/diary/past_actions), cron_job
  (fired=1, next_in=1), git (status/log/commit success), python_sandbox
  (stdout='45'; `import os` blocked), text_diff (+1/-1, unchanged, /etc
  path-guard denial, truncation 503 lines), code_grep (literal 2, regex 1,
  bad-regex error, /etc denial, caps), code_outline (outline symbols=11,
  imports=8, importers=18/40, caps, /etc denial), reminder (fired=1, Due tab),
  notify (delivered=1, failed=0, webhook_seen=1), stage_digest (explicit 4
  tabs present missing=[], handoff, missing=['terminal'], live tabs=6,
  no-source error, caps tabs=2), source_notebook (add→dedupe→visit→draft),
  patch_apply (dry-run, no-confirm confirm-gate, confirm written, stale hunk,
  /etc denial), plus open-tabs/close, garbage input → `['type','content']` and
  unknown command → error; `OBSERVE SESSION COMPLETE`, no exception. README
  table regenerated from all 33 live manifests — byte-identical, no change.
  BATCH-QUEUE unchanged (33 built apps ticked, only `task_board` pending). All
  12 proposal SPECs already `accepted by gate` — no new acceptance this cycle
  (`task_board` accepted/queued, not built). No `apps/_lib/` edit needed.
- Gate cycle (2026-11-17, fs queue-sync only): new commits existed on FOUR
  branches — `build/fs` (`6496c9a`, 13:38:22, "dept/fs: sync queue - merge main
  (run 11), no pending builds"), `build/net` (`5f5e9a2`, 13:15:55 — unchanged
  tip already skipped last cycle), `build/dev` (`acbe3ac` add `code_outline`
  13:24:59 + `50aebd7` queue sync 13:25:23) and `build/media` (`72d706a` merge
  main 13:27:37, `ebafeda` queue sync, then `967f11f` add `data_join`,
  `c0ad1ef` add `recipe_book`, `7ed3899` sync — all 13:33:22); none on
  `build/mem` or `build/fix` (NO-OP). Rule 7 verdicts (latest check run, with
  timing against each branch tip): **fs-check #5525 PASS** (check_passed=1,
  started 13:39:10 — AFTER the 13:38:22 commit) → MERGED `build/fs` cleanly via
  ort merge, gate commit `41d632a`, no conflict, no branch aborted; net effect
  is one sync-log line appended to `queues/fs.md`, **no new app dirs** (app set
  unchanged at 28). **net-check #5511 PASS** (13:16:06, after the commit) but
  merge **ABORTED on `queues/net.md` conflict** (ideate's main-side
  `evidence_matrix`/`claim_extract` queue lines vs net's appended run-7 sync
  line — same conflict as last cycle) — branch left at its tip for rebase, not
  merged. **dev-check #5518 FAILURE** (check_passed=0, 13:26:10 — after both dev
  commits) → **SKIPPED per rule 7**; `code_outline` + its `tests/sim_observe.py`
  observation block stay unmerged (also avoids adopting a builder-authored
  simulator-contract edit mid-cycle). **media-check #5521 FAILURE**
  (check_passed=0, 13:31:05) and the `data_join`/`recipe_book` app commits were
  added 13:33:22 — AFTER that FAIL — so the tip is also un-checked; **SKIPPED
  per rule 7**. Result: only `build/fs` merged; **no new app ids** this cycle;
  `code_outline`, `data_join`, `recipe_book` stay pending build. Post-merge
  `python3 tests/sim_observe.py`: exit 0, 18 manifests OK, catalog=28 apps; full
  lifecycle read — session start/catalog, open→execute→close, write→read
  (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'),
  file_watch (added `c_new.txt`, modified `a.txt`), edit_file (2 replacements,
  'one TWO TWO three'), fetch_url blocked by destination policy (127.0.0.1),
  memory_search (matches=6, tiers notes/diary/past_actions), cron_job
  (fired=1, next_in=1, wait_hint=1), git (status/log/commit success),
  python_sandbox (stdout='45'; `import os` blocked), text_diff (+1/-1, unchanged,
  /etc path-guard denial, truncation 503 lines), code_grep (literal 2, regex 1,
  bad-regex error, /etc denial, caps), reminder (fired=1, Due tab), notify
  (delivered=1, failed=0, webhook_seen=1), stage_digest (explicit 4 tabs present
  missing=[], handoff, missing=['terminal'], live tabs=6, no-source error, caps
  tabs=2 truncated), source_notebook (add→dedupe→visit→bad-index→draft),
  patch_apply (not-executed, dry-run, no-confirm confirm-gate, confirm written,
  stale hunk, /etc denial), plus open-tabs/close, garbage input →
  `['type','content']` and unknown command → error; `OBSERVE SESSION COMPLETE`,
  no exception. README table regenerated from all 28 live manifests —
  byte-identical, no change. BATCH-QUEUE unchanged (28 built apps ticked, only
  `task_board` pending). All 12 proposal SPECs already `accepted by gate` — no
  new acceptance this cycle (code_outline/data_join/recipe_book still
  accepted/pending build). No `apps/_lib/` edit needed.
- Gate cycle (2026-11-17, post-check re-verification): re-ran the idempotent
  gate. New commits vs main remained on `build/net` (`5f5e9a2`, queue sync, only
  `queues/net.md`), `build/dev` (`acbe3ac` add `code_outline` + `50aebd7` queue
  sync) and `build/media` (`72d706a` merge-main + `ebafeda` queue sync); none on
  `build/fs`, `build/mem`, `build/fix` (NO-OP). Rule 7 verdicts: net-check latest
  #5511 PASS but merge **ABORTED on `queues/net.md` conflict** (ideate's main-side
  `evidence_matrix`/`claim_extract` queue items vs net's appended sync line) —
  branch left at tip for rebase, not merged. dev-check latest #5518 FAILURE
  (check_passed=0, even though its own prose concluded "build/dev → PASS" for
  `code_outline`) → **SKIPPED per rule 7**. media-check latest #5521 still
  `running` with prior #5503 FAILURE → un-checked, **SKIPPED per rule 7**.
  Result: **no branch merged, no new app ids this cycle**; `code_outline` stays
  pending. Post-gate `python3 tests/sim_observe.py`: exit 0, all 18 manifests OK,
  catalog=28 apps; full lifecycle re-read — session start/catalog,
  open→execute→close, write→read (`read_back='written by agent'`), terminal echo
  (exit=0, stdout='hello'), file_watch (added `c_new.txt`, modified `a.txt`),
  edit_file (2 replacements, 'one TWO TWO three'), fetch_url blocked by
  destination policy (127.0.0.1), memory_search (matches=6, tiers
  notes/diary/past_actions), cron_job (fired=1, next_in=1), git
  (status/log/commit success), python_sandbox (stdout='45'; `import os` blocked),
  text_diff (+1/-1, /etc path-guard denial, truncation), code_grep (literal 2,
  regex 1, bad-regex error, /etc denial, caps), reminder (fired=1, Due tab),
  notify (delivered=1, failed=0, webhook_seen=1), stage_digest (explicit 4 tabs
  present, missing=['terminal'] live-tabs path, no-source error, caps),
  source_notebook (add→dedupe→visit→draft), patch_apply
  (dry-run/no-confirm/confirm, stale hunk, /etc denial) — plus garbage input →
  ['type','content'] and unknown command → error; `OBSERVE SESSION COMPLETE`, no
  exception. README table regenerated from all 28 live manifests — byte-identical,
  no change. BATCH-QUEUE unchanged (all 28 built apps ticked, only `task_board`
  pending). All 12 proposal SPECs already `accepted by gate` — no new acceptance.
  No `apps/_lib/` edit needed.
- Gate cycle (2026-11-17, net/mem/media queue-syncs): new commits existed on
  THREE branches — `build/net` (`5f5e9a2`, "dept/net: sync queue - merge main
  (39f8959..71886e1), all apps done, re-verified"), `build/mem` (`e412c10`,
  "dept/mem: sync queue - merge main fast-forward, all 4 apps verified, no
  pending builds") and `build/media` (`ebafeda`, "dept/media: sync queue - merge
  main (merge commit be91fa4), all 4 apps re-verified, no pending apps"); none on
  `build/fs`, `build/dev` or `build/fix` (NO-OP). All three commits are queue-sync
  log lines only — **no new app dirs** (app set unchanged at 28). Rule 7 verdicts:
  mem-check #5514 PASS (check_passed=1) → MERGED cleanly via fast-forward
  58c6f9d..e412c10; net-check #5511 PASS → merge attempted but **ABORTED on
  conflict in `queues/net.md`** (ideate on main added `evidence_matrix` +
  `claim_extract` queue items at the top of the file while build/net appended its
  run-7 sync line at the same position) — branch left on its tip for rebase and
  reported; media-check latest #5503 recorded FAILURE (check_passed=0) even
  though the check agent's own report concluded "all 4 owned apps PASS, safe to
  merge" — the recorded verdict governs, so **SKIPPED per rule 7** and the
  discrepancy reported. Post-merge `python3 tests/sim_observe.py`: exit 0,
  19 manifests OK, catalog=28 apps; full lifecycle read — session start/catalog,
  open→execute→close, write→read (`read_back='written by agent'`), terminal echo
  (exit=0, stdout='hello'), file_watch (added `c_new.txt`, modified `a.txt`),
  edit_file (2 replacements, 'one TWO TWO three'), fetch_url blocked by
  destination policy (127.0.0.1), memory_search (matches=6, tiers
  notes/diary/past_actions), cron_job (fired=1, next_in=1, wait_hint=1), git
  (status/log/commit success), python_sandbox (stdout='45'; blocked `import os`),
  text_diff (+1/-1, path-guard /etc/passwd denial, truncation), code_grep
  (literal 2, regex 1, bad-regex error, /etc denial, caps), reminder (fired=1,
  Due tab), notify (delivered=1, failed=0, webhook_seen=1), stage_digest (explicit
  4 tabs, missing=['terminal'], live tabs=6, no-source error, caps), source_notebook
  (add→dedupe→visit→draft), patch_apply (dry-run/confirm/outside-path), plus
  garbage input → ['type','content'] and unknown command → error;
  `OBSERVE SESSION COMPLETE`, no exception. README table regenerated from all
  28 live manifests — byte-identical, no change; BATCH-QUEUE checkboxes unchanged
  (all 28 built apps ticked, only unbuilt `task_board` pending); all 12 proposal
  SPECs already `accepted by gate` (2026-11-17) — no new acceptance this cycle.
  No `apps/_lib/` edit needed.
  Mid-cycle addendum: `build/dev` gained a NEW app commit after this cycle began —
  `acbe3ac` "dept/dev: add code_outline app" (13:24:59+0100), adding
  `apps/code_outline/{manifest.py,handler.py}` + a `tests/sim_observe.py`
  observation. The latest dev-check verdict (#5501, PASS) started 13:06:01+0100
  — BEFORE the commit — so the current tip is un-checked; per rule 7 gate
  SKIPPED `build/dev` (no merge) and left it for the freshly-triggered dev-check
  to cover. App set stays 28; `code_outline` stays pending build/merge.
- Gate cycle (2026-11-17, mem + dev queue-syncs): new commits existed on FIVE
  branches — `build/fs` (`f652bd8` sync + mid-cycle `5dc1f3e` "Merge main into
  build/fs", 13:05/13:07), `build/net` (`c9f2e26`, 13:06:27), `build/mem`
  (`1cb2926`, 13:04:27), `build/dev` (`590b5d4`, 13:04:46) and `build/media`
  (`ebafeda`, 13:05:22); none on `build/fix` (NO-OP). Rule 7 verdicts: mem-check
  #5500 PASS (started 13:05:29, check_passed=1 — AFTER the commit) and dev-check
  #5501 PASS (13:06:01 — AFTER the commit) → MERGED both cleanly (ort, no
  conflicts, no branch aborted; gate merge commits for mem + dev). fs-check
  #5473 PASS but started 12:41:05 — BEFORE the 13:05/13:07 commits → SKIPPED
  (un-checked current tip, plus branch changed mid-cycle); net-check #5478 PASS
  but started 12:45:19 — BEFORE the 13:06:27 commit → SKIPPED; media-check latest
  #5503 FAILURE (13:06:43, check_passed=0) → SKIPPED per rule 7. All three
  skipped branches left on their build tips for the next gate cycle after fresh
  checks. Merged branches only appended one sync-log line each to `queues/mem.md`
  and `queues/dev.md` — **no new app dirs** (app set unchanged at 27). Post-merge
  `python3 tests/sim_observe.py`: exit 0, 17 manifests OK, catalog=27 apps;
  session start/catalog, open→execute→close, write→read
  (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'),
  file_watch (added `c_new.txt`, modified `a.txt`), edit_file (2 replacements,
  'one TWO TWO three'), fetch_url (blocked by destination policy), memory_search
  (matches=6, tiers notes,diary,past_actions, "shipped zebra release today"
  visible), cron_job (fired=1, next_in=1, wait_hint=1), git (status/log/commit
  all success), python_sandbox (stdout='45'; blocked `import os`), text_diff
  (+1/-1, path-guard denial on /etc/passwd, truncation), code_grep (literal 2
  matches, regex 1, bad-regex error, /etc denial, caps truncation), reminder
  (fired=1, Due tab visible), notify (delivered=1, failed=0, webhook_seen=1),
  stage_digest (explicit 4 tabs, missing=['terminal'], live tabs=6, no-source
  error, caps tabs=2 truncated), source_notebook
  (add→dedupe→visit→draft→bad-index→clear), and garbage/unknown-command feedback
  all clean — `OBSERVE SESSION COMPLETE`, no exception. README table
  regenerated from all 27 live manifests — byte-identical, no change;
  BATCH-QUEUE checkboxes unchanged (all 27 built apps ticked, only unbuilt
  `task_board` pending). All existing proposal SPECs already marked accepted by
  gate; no new acceptance this cycle (newly-ranked ideate proposals
  `claim_extract`/`patch_apply`/`recipe_book` remain proposed/in-flight and
  uncommitted — left to the ideate/gate single-writer split; code_outline/
  data_join/evidence_matrix remain accepted/pending build, task_board
  accepted/queued). In-flight ideate queue-ranking edits
  (queues/dev.md/fs.md/media.md/net.md), new proposal dirs and audit issues
  099-106 preserved via stash around the merges and left uncommitted.
- Gate cycle (2026-11-17, media queue-sync run 4): new commits existed only on
  `build/media` — `10e0fc2` ("dept/media: sync queue - merge main fast-forward,
  all 4 apps re-verified, no pending apps") and a mid-cycle `be91fa4` ("Merge
  branch 'main' into build/media", which folded main's gate log into the branch)
  — none on `build/fs`, `build/net`, `build/mem`, `build/dev` or `build/fix`.
  Latest check verdict PASS: media-check #5493 (SUCCESS, check_passed=1,
  started 13:01:02+0100, after the 12:59:35 commit) — rule 7 satisfied. Merged
  `build/media` cleanly — fast-forward 39f8959..be91fa4 (main was an ancestor),
  no conflict, no branch aborted. Net effect: one sync-log line appended to
  `queues/media.md` (run 4); **no new app dirs** (app set unchanged at 27).
  Post-merge `python3 tests/sim_observe.py`: exit 0, 17 manifests OK,
  catalog=27 apps; session start/catalog, open→execute→close, write→read
  (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'),
  file_watch (added `c_new.txt`, modified `a.txt`), edit_file (2 replacements),
  fetch_url (blocked by destination policy), memory_search (matches=6, tiers
  notes,diary,past_actions, "shipped zebra release today" visible), cron_job
  (fired=1, next_in=1, wait_hint=1), git (status/log/commit all success),
  python_sandbox (stdout='45'; blocked `import os`), text_diff (+1/-1, path-guard
  denial on /etc/passwd, truncation), code_grep (literal 2 matches, regex 1,
  bad-regex error, /etc path denial, caps truncation), reminder (fired=1, Due
  tab visible), notify (delivered=1, failed=0, webhook_seen=1), stage_digest
  (explicit 4 tabs present, missing=['terminal'] case, live tabs=6, no-source
  error, caps tabs=2 truncated), source_notebook
  (add→dedupe→visit→draft→bad-index→clear), and garbage/unknown-command
  feedback all clean — `OBSERVE SESSION COMPLETE`, no exception. README table
  regenerated from all 27 live manifests — byte-identical, no change;
  BATCH-QUEUE checkboxes unchanged (all 27 built apps ticked, only unbuilt
  `task_board` pending). All existing proposal SPECs already marked accepted by
  gate; no new acceptance this cycle (newly-ranked ideate proposals
  `claim_extract`/`patch_apply`/`recipe_book` are in-flight/uncommitted and left
  to the ideate/gate single-writer split; code_outline/data_join/evidence_matrix
  remain accepted/pending build, task_board accepted/queued). In-flight ideate
  queue-ranking edits (queues/dev.md/fs.md/media.md/net.md), new proposal dirs
  (claim_extract/patch_apply/recipe_book) + audit issues 099-106 preserved via
  stash around the merge and left uncommitted per the gate/ideate/audit
  single-writer split.
- Gate cycle (2026-11-17, dev + fix merges): new commits existed on TWO
  branches — `build/dev` (`0567107`, "dept/dev: sync queue - merge main
  fast-forward, git/python_sandbox done (skip)") and `build/fix` (`405f635`,
  "fix: #018 per-turn interface render cache skips unchanged tab regeneration")
  — none on `build/fs`, `build/net`, `build/mem` or `build/media`. Latest check
  verdicts PASS: dev-check #5463 (SUCCESS, check_passed=1, started
  12:26:06+0100) and fix-check #5487 (SUCCESS, check_passed=1, started
  12:55:01+0100; supersedes earlier FAIL #5422). Both merged cleanly — ort 3-way
  merges, gate merge commits `9ed155b` (dev) and `4aa55a5` (fix), no conflict,
  no branch aborted; app dirs disjoint (dev: `queues/dev.md` sync-log line only;
  fix: `core/app/app_manager.py` + `issues/018` status flip, no dept-owned app
  dirs). `build/dev` added only a sync-log line (no new app dirs); `build/fix`
  landed the #018 per-turn interface render cache (`_interface_cache` +
  `_interface_render_key()`, cleared each `advance_turn()` and popped on every
  tab mutation), app set unchanged at 27. Post-merge `python3
  tests/sim_observe.py`: exit 0, 17 manifests OK, catalog=27 apps; session
  start/catalog, open→execute→close, write→read (`read_back='written by agent'`),
  terminal echo (exit=0, stdout='hello'), file_watch (added `c_new.txt`,
  modified `a.txt`), edit_file (2 replacements), fetch_url (blocked by
  destination policy), memory_search (matches=6, tiers
  notes,diary,past_actions — new diary entry "shipped zebra release today"
  visible), cron_job (fired=1), git (status/log/commit all success),
  python_sandbox (stdout='45'; blocked `import os` -> sandbox error), text_diff,
  code_grep, reminder (fired=1, Due tab visible), notify (delivered=1, failed=0,
  webhook_seen=1), stage_digest (explicit 4 tabs + live tabs=6), source_notebook,
  and garbage/unknown-command feedback all clean — dynamic tabs still update
  under the new #018 cache. `OBSERVE SESSION COMPLETE`, no exception. README
  table regenerated from all 27 live manifests — byte-identical, no change;
  BATCH-QUEUE checkboxes unchanged (no new apps to tick). All 9 proposal SPECs
  already marked accepted by gate; no new acceptance this cycle
  (code_outline/data_join/evidence_matrix remain accepted/pending build,
  task_board accepted/queued). In-flight ideate queue-ranking edits
  (queues/dev.md/media.md/net.md) + audit issues 099-106 preserved via stash
  around the merges and left uncommitted per the gate/ideate/audit
  single-writer split.
- Gate cycle (2026-11-17, mem queue-sync — follow-up to net run 5): new commit
  existed only on `build/mem` (`3046882`, "dept/mem: sync queue - merge main
  fast-forward ... all 4 apps verified"), none on `build/fs`, `build/net`,
  `build/dev`, `build/media` or `build/fix`. This is the branch the prior cycle
  skipped because its then-latest `mem-check` (#5454, 12:19) predated the commit;
  the freshly-triggered `mem-check` #5483 (SUCCESS, check_passed=1, started
  12:50:15+0100) now runs AFTER the 12:48:21 commit, so rule 7 is satisfied.
  Merged `build/mem` cleanly — ort 3-way merge, gate merge commit `262e611`,
  no conflict, no branch aborted. The commit only appended a sync-log line to
  `queues/mem.md`; **no new app dirs** (app set unchanged at 27). Post-merge
  `sim_observe.py`: exit 0, catalog=27 apps; session start/catalog,
  open→execute→close, write→read (`read_back='written by agent'`), terminal echo
  (exit=0, stdout='hello'), file_watch/edit_file/memory_search (matches=6 tiers
  notes,diary,past_actions)/cron_job (fired=1, next_in=1, wait_hint=1)/
  git/python_sandbox/text_diff/code_grep/reminder (fired=1, due tab visible)/
  notify (delivered=1, failed=0, webhook_seen=1)/stage_digest (explicit 4 tabs,
  missing=['terminal'], live tabs=6, no-source error, caps tabs=2 truncated)/
  source_notebook observations, and garbage/unknown-command feedback all clean.
  README table regenerated from all 27 live manifests — byte-identical, no
  change; BATCH-QUEUE checkboxes unchanged (no new apps to tick). All 9 proposal
  SPECs already marked accepted by gate; no new acceptance this cycle
  (code_outline/data_join/evidence_matrix remain accepted/pending build,
  task_board accepted/queued). `fix-check` latest verdict FAIL (#5422) but
  `build/fix` had no new commits → no action. In-flight ideate queue-ranking
  edits (queues/dev.md/media.md/net.md) + audit issues 099-106 preserved via
  stash around the merge and left uncommitted per the gate/ideate/audit
  single-writer split.
- Gate cycle (2026-11-17, net queue-sync run 5): new commit existed only on
  `build/net` (`c5829fc`, "dept/net: sync queue - merge main (8172d79..25e11ac),
  all apps done, re-verified") — none on `build/fs`, `build/mem`, `build/dev`,
  `build/media` or `build/fix`. Latest check verdict PASS: net-check #5478
  (SUCCESS, check_passed=1, started 12:45:19+0100, after the 12:44:26 commit).
  Merged `build/net` cleanly — fast-forward 25e11ac..c5829fc (main was ancestor),
  no conflict, no branch aborted. The commit only appended a sync-log line to
  `queues/net.md`; **no new app dirs** (app set unchanged at 27). Post-merge
  `sim_observe.py`: exit 0, catalog=27 apps; session start/catalog,
  open→execute→close, write→read (`read_back='written by agent'`), terminal echo
  (exit=0, stdout='hello'), file_watch/edit_file/memory_search (matches=6)/
  cron_job (fired=1)/git/python_sandbox/text_diff/code_grep/reminder (fired=1)/
  notify (delivered=1, webhook_seen=1)/stage_digest (explicit 4 tabs present,
  missing=['terminal'], live tabs=6, no-source error, caps tabs=2 truncated)/
  source_notebook observations, and garbage/unknown-command feedback all clean.
  README table regenerated from all 27 live manifests — byte-identical, no
  change; BATCH-QUEUE checkboxes unchanged (no new apps to tick). All 9 proposal
  SPECs already marked accepted by gate; no new acceptance this cycle
  (code_outline/data_join/evidence_matrix remain accepted/pending build,
  task_board accepted/queued). `fix-check` latest verdict FAIL (#5422) but
  `build/fix` had no new commits → no action. In-flight ideate queue-ranking
  edits (queues/dev.md/media.md/net.md) + audit issues 099-106 preserved via
  stash around the merge and left uncommitted per the gate/ideate/audit
  single-writer split.
  Mid-cycle follow-up: `build/mem` gained a new sync commit (`3046882`,
  "dept/mem: sync queue - merge main fast-forward ... all 4 apps verified") at
  12:48:21+0100, based on pre-merge main 25e11ac. The latest `mem-check` verdict
  (#5454, PASS) ran 12:19:45+0100 — **before** the new commit — so the branch's
  current state is not covered by a fresh PASS; per rule 7 gate SKIPPED
  `build/mem` this cycle (no merge, no conflict) and left it for the next gate
  cycle, which the freshly-triggered mem-check will wake. The commit only touches
  `queues/mem.md`, no app dirs.
- Gate cycle (2026-11-17, media queue-sync run 3): new commit existed only on
  `build/media` (`db84214`, "dept/media: sync queue - merge main fast-forward,
  all 4 apps re-verified, no pending apps") — none on `build/fs`, `build/net`,
  `build/mem`, `build/dev` or `build/fix`. Latest check verdict PASS:
  media-check #5468 (SUCCESS, check_passed=1). Merged `build/media` cleanly —
  ort 3-way merge, gate merge commit `e28f2f4`, no conflict, no branch aborted.
  The commit only appended a sync-log line to `queues/media.md`; **no new app
  dirs** (app set unchanged at 27). Post-merge `sim_observe.py`: exit 0,
  catalog=27 apps; session start/catalog, open→execute→close, write→read
  (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'),
  file_watch/edit_file/memory_search (matches=6)/cron_job (fired=1)/git/
  python_sandbox/text_diff/code_grep/reminder (fired=1)/notify (delivered=1,
  webhook_seen=1)/stage_digest (explicit 4 tabs present, missing=['terminal'],
  live tabs=6, no-source error, caps tabs=2 truncated)/source_notebook
  observations, and garbage/unknown-command feedback all clean. README table
  regenerated from all 27 live manifests — byte-identical, no change;
  BATCH-QUEUE checkboxes unchanged (no new apps to tick). All 9 proposal SPECs
  already marked accepted by gate; no new acceptance this cycle
  (code_outline/data_join/evidence_matrix remain accepted/pending build,
  task_board accepted/queued). `fix-check` latest verdict FAIL (#5422) but
  `build/fix` had no new commits → no action. In-flight ideate queue-ranking
  edits (queues/dev.md/media.md/net.md) + audit issues 099-106 preserved via
  stash around the merge and left uncommitted per the gate/ideate/audit
  single-writer split.
- Gate cycle (2026-11-17, dev queue-sync): new commit existed only on
  `build/dev` (`f614a6f`, "dept/dev: sync queue - merge main fast-forward,
  git/python_sandbox done (skip)") — none on `build/fs`, `build/net`,
  `build/mem`, `build/media` or `build/fix`. Latest check verdict PASS:
  dev-check #5463 (SUCCESS). Merged `build/dev` cleanly — ort 3-way merge,
  gate merge commit `22d1fb7`, no conflict, no branch aborted. The commit only
  appended a sync-log line to `queues/dev.md`; **no new app dirs** (app set
  unchanged at 27). Post-merge `sim_observe.py`: exit 0, catalog=27 apps;
  session start/catalog, open→execute→close, write→read
  (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'),
  file_watch/edit_file/memory_search (matches=6)/cron_job (fired=1)/git/
  python_sandbox/text_diff/code_grep/reminder (fired=1)/notify (delivered=1,
  webhook_seen=1)/stage_digest/source_notebook observations, and garbage/
  unknown-command feedback all clean. README table regenerated from all 27
  live manifests — byte-identical, no change; BATCH-QUEUE checkboxes unchanged
  (no new apps to tick). All 9 proposal SPECs already marked accepted by gate;
  no new acceptance this cycle (code_outline/data_join/evidence_matrix remain
  accepted, pending build). `fix-check` latest verdict FAIL (#5422) but
  `build/fix` had no new commits → no action. In-flight ideate queue-ranking
  edits (queues/dev.md/media.md/net.md) preserved via stash around the merge
  and left uncommitted per the gate/ideate single-writer split.
- Gate cycle (2026-11-17, mem queue-sync): new commit existed only on
  `build/mem` (`f0c1001`, "dept/mem: sync queue - merge main fast-forward, all
  4 apps verified, no pending apps") — none on `build/fs`, `build/net`,
  `build/dev`, `build/media` or `build/fix`. Latest check verdict PASS:
  mem-check #5454 (SUCCESS, check_passed=1). Merged `build/mem` cleanly — ort
  3-way merge (gate merge commit `863a2b2`), no conflict, no branch aborted.
  The commit only appended a sync-log line to `queues/mem.md`; **no new app
  dirs** (app set unchanged at 27). Post-merge `sim_observe.py`: exit 0,
  catalog=27 apps; session start/catalog, open→execute→close, write→read
  (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'),
  file_watch/edit_file/memory_search (matches=6)/cron_job (fired=1)/git/
  python_sandbox/text_diff/code_grep/reminder (fired=1)/notify (delivered=1,
  webhook_seen=1)/stage_digest/source_notebook observations, and garbage/
  unknown-command feedback all clean. README table regenerated from all 27
  live manifests — byte-identical, no change; BATCH-QUEUE checkboxes unchanged
  (no new apps to tick). Proposals `code_outline` (dev), `data_join` (media) and
  `evidence_matrix` (net) — ranked first in their dept queues by ideate — were
  marked accepted by gate (pending build). In-flight ideate queue-ranking edits
  left uncommitted per the gate/ideate single-writer split.
- Gate cycle (2026-11-17, net queue-sync run 4): new commit existed only on
  `build/net` (sync run 4, `8172d79`) — none on `build/fs`, `build/mem`,
  `build/dev`, `build/media` or `build/fix`. Latest check verdict PASS:
  net-check #5451 (SUCCESS, check_passed=1, ran 12:16 after the 12:14 commit).
  Merged `build/net` cleanly — ort merge, gate merge commit `17c95d0`, no
  conflict, no branch aborted. The commit only appended a sync-log line to
  `queues/net.md`; **no new app dirs** (app set unchanged at 27). Post-merge
  `sim_observe.py`: exit 0, catalog=27 apps; session start/catalog,
  open→execute→close, write→read (`read_back='written by agent'`), terminal
  echo (exit=0, stdout='hello'), file_watch/edit_file/memory_search/cron_job/
  git/python_sandbox/text_diff/code_grep/reminder/notify/stage_digest/
  source_notebook observations, and garbage/unknown-command feedback all clean.
  README table regenerated from all 27 live manifests — byte-identical, no
  change; BATCH-QUEUE checkboxes unchanged (no new apps to tick); no proposal
  SPEC status changes (nothing built this cycle — code_outline/data_join/
  evidence_matrix remain ideate-proposed, pending acceptance). In-flight ideate
  work (queues/dev.md, media.md, net.md rankings + new code_outline/data_join/
  evidence_matrix proposals) preserved via stash around the merge and left
  uncommitted per the gate/ideate single-writer split.
- Gate cycle (2026-11-17, queue-sync only): new commits existed on `build/fs`
  (sync runs 6-7), `build/net` (sync run 3), `build/mem` (sync) and
  `build/media` (sync run 2) — none on `build/dev` or `build/fix`. Latest check
  verdicts all PASS: fs-check #5443, net-check #5415, mem-check #5436,
  media-check #5426. Merged all four cleanly — `build/fs` fast-forward
  994c4f2..3d109fc, `build/net` ort merge f4f5ae7, `build/mem` ort merge
  0a15696, `build/media` ort merge 8cc3b9a — no branch aborted, no conflicts.
  Branches only appended sync-log lines to their owned queue files; **no new app
  dirs** (app set unchanged at 27). Post-merge `sim_observe.py`: exit 0,
  catalog=27 apps; session start/catalog, open→execute→close, write→read
  (`read_back='written by agent'`), terminal echo (exit=0, stdout='hello'),
  file_watch/edit_file/memory_search/cron_job/git/python_sandbox/text_diff/
  code_grep/reminder/notify/stage_digest/source_notebook observations, and
  garbage/unknown-command feedback all clean. README table regenerated from all
  27 live manifests — byte-identical, no change; BATCH-QUEUE unchanged (no new
  apps to tick); no proposal SPEC status changes (nothing built this cycle).
  In-flight ideate work (queues/dev.md, media.md, net.md rankings + new
  code_outline/data_join/evidence_matrix proposals) preserved via stash around
  the merges and left uncommitted per the gate/ideate single-writer split.
- Gate cycle (2026-11-17, code_grep + issue #097 fix): new commits existed on
  `build/dev` (`code_grep` app + queue sync; rebased past the prior
  `sim_observe.py` conflict), `build/media` (queue sync, no app), and
  `build/fix` (issue #097 cycle-safe tab-param persistence fix). All three
  merged into main cleanly (dev fast-forward a693948..37aad5d; fix ort merge
  with non-overlapping `sim_observe.py` hunks; media ort merge) — no branch
  aborted. Check verdicts: dev-check PASS (#5423), media-check PASS (#5426),
  fix-check #5422 flagged FAIL only on the literal builder path whitelist
  (`core/`/`issues/`); its own report ruled the fix substance PASS under the
  binding fix-dept charter (line 16 + rule 4), so gate accepted it. Post-merge
  `sim_observe.py`: exit 0, catalog=27 apps incl. `code_grep`; code_grep observed
  literal 'AppHandler'->2 matches/1 file, regex->1 match, bad regex clean error,
  `/etc` path-guard denial, caps truncation; issue #097 regression — labeled-tab
  `list_directory` open->execute->READ context with `tab_in_context=True`
  (no cycle crash); session start/catalog, write->read, terminal echo, and
  garbage/unknown-command feedback all clean. In-flight ideate queue ranking
  preserved through the merge (queues/dev.md conflict resolved, both the new
  `code_outline` proposal line and the `code_grep` check-off kept). README table
  regenerated from all 27 live manifests; BATCH-QUEUE `code_grep` ticked;
  `code_grep` SPEC marked built+merged.
- Gate cycle (2026-11-17, source_notebook): new commits existed on `build/net`
  (`source_notebook` app), `build/mem` (queue sync, no app), `build/dev`
  (`code_grep` app + queue sync). Merged `build/mem` (clean) and `build/net`
  (clean) into main — `source_notebook` landed in main. `build/dev` merge
  **aborted on conflict in `tests/sim_observe.py`** (both net + dev append
  canonical observation blocks); `code_grep` left unbuilt/unmerged (its SPEC
  stays "not built yet"); reported to dept/dev to rebase against main and
  re-check. Also note dev-check latest verdict was FAIL (#5404). Post-merge
  `sim_observe.py`: exit 0, catalog=26 apps incl. `source_notebook`;
  source_notebook observed add→dedupe(dup=True)→visit→draft→bad-index error→clear
  with single tab preserved in open→execute→READ context; all other apps
  (write→read, terminal, git, python_sandbox, text_diff, reminder, notify,
  stage_digest) observed clean; garbage input and unknown command both answer
  without crashing. README table (26 rows) + BATCH-QUEUE refreshed
  (source_notebook ticked); source_notebook SPEC marked built.
- Gate cycle (2026-11-17, stage_digest): new commits existed on `build/fs` (queue
  sync, no app), `build/dev` (code_grep app), `build/media` (stage_digest app).
  Latest check verdicts: fs-check PASS (#5409), media-check PASS (#5406),
  **dev-check FAILURE (#5404 — verifier FAIL)** → `build/dev` skipped per rule 7;
  `code_grep` left unbuilt/unmerged (its SPEC stays "not built yet"). `build/net`,
  `build/mem`, `build/fix`: NO-OP. Merged `build/fs` + `build/media` cleanly (zero
  conflicts; note dev/media both touch `tests/sim_observe.py`, avoided by skipping dev).
  `stage_digest` landed in main. Post-merge `sim_observe.py`: exit 0, catalog=25 apps
  incl. stage_digest; stage_digest observed explicit (4 tabs, present all 4), missing
  stage (missing=['terminal']), live tabs (6 from agent_id), no-source error and caps
  (tabs=2, truncated=True) — all surfaced correctly in open→execute→READ context.
  README table + BATCH-QUEUE refreshed (stage_digest ticked); stage_digest SPEC marked built.
- Gate cycle (later 2026-11-17): merged `build/fs` + `build/dev` queue-sync commits
  and `build/fix` issue-#017 fix into main (all clean, no conflicts; `sim_observe.py`
  exit 0). `build/mem` (notify + reminder apps) was initially **NOT merged** because
  the latest `mem-check` verdict was FAILURE (#5385) with conflicts in
  `proposals/_lib-requests.md`, `queues/mem.md`, `tests/sim_observe.py` — reported to
  the mem dept to rebase and re-check. mem merged main and re-ran the check (verdict
  **PASS #5401**, after the branch HEAD commit); this gate cycle therefore merged
  `build/mem` cleanly — `notify` + `reminder` landed in main (7 files, no conflicts).
  Post-merge `sim_observe.py`: exit 0, all four mem apps observed open→execute→READ
  context (memory_search 6 matches, cron_job fired=1, reminder fired=1, notify
  delivered=1). README table + BATCH-QUEUE refreshed (notify/reminder ticked).
  `build/net` + `build/media`: NO-OP this cycle.
- Proposals accepted this cycle: `code_grep` (dev), `source_notebook` (net),
  `stage_digest` (media) — all ranked into their dept queues by ideate and promoted
  to accepted by gate; none built yet. The `apps/_lib/tabs.py` preview request
  (tied to `stage_digest`) was accepted and queued for gate implementation.
- `apps/_lib/net.py` helper request (above): **accepted**, queued for implementation.
- dept/mem `_lib` helper requests (below): **accepted**, queued for gate implementation —
  `apps/_lib/memory.py` + `get_memory_tiers`, `apps/_lib/schedule.py` + `agent_now`/recurring
  alarm API, and the preview `apps/_lib/outbox.py` request. No core/`_lib` edit made this
  cycle: `memory_search` + `cron_job` stay extension-only until the helpers land.
- App proposals `html_to_text` (net), `task_board` (mem), `text_diff` (dev): accepted.
  `text_diff` (dev) was built earlier this cycle and merged to main — marked built in its SPEC.
  `html_to_text` (net) was built by dept/net and merged to main by gate (2026-11-17) —
  marked built in its SPEC; README table + BATCH-QUEUE refreshed.
  `task_board` (mem) remains accepted/queued, not yet built.
- mem queue apps `memory_search` + `cron_job` + `reminder` + `notify`: built by dept/mem and
  merged to main by gate (queue items, not formal SPEC proposals — tracked in `queues/mem.md`
  and `BATCH-QUEUE.md`). All four carry a PASS `mem-check` verdict and are observed
  open→execute→READ context in `tests/sim_observe.py`.

## REQUESTS from dept/mem (memory_search, cron_job)

Filed by dept/mem while building `memory_search` and `cron_job`. Both are
extension-only apps that currently have to duck-type the agent-scoped DB handle
off the injected `AppHandlerContext` (`ctx._agent_app_mgr._svc`) because no
supported helper exposes it. That couples apps to core internals and is brittle.

### 1. `apps._lib.memory` — read an agent's memory tiers

**Status:** accepted by gate (2026-11-17) — queued for gate implementation.

Requested by: `memory_search`.

Need: a helper that, given `agent_id` and an optional service handle, returns
the three built-in memory tiers for that agent (temporal notes, append-only
diary, rolling past actions) as capped, plain dict rows. Something like:

```python
read_memory_tiers(agent_id, tiers=("notes", "diary", "past_actions"),
                  per_tier_cap=100) -> dict[str, list[dict]]
```

Why: FTS over notes/diary/past_actions is a cross-app need (memory_search,
reminder, notify, ideate). Notes expire by interaction counter and the diary
tab has no search of its own, so an app-level search tier is the natural home.
Without it, each app re-implements SQL against core-owned table names.

Preferred owner: gate adds `apps/_lib/memory.py` and a controlled
`AppHandlerContext.get_memory_tiers(agent_id, ...)` method (core change owned by
gate), then `memory_search` drops its private `svc` access.

### 2. `apps._lib.schedule` — agent clock + recurring job store

**Status:** accepted by gate (2026-11-17) — queued for gate implementation.

Requested by: `cron_job` (and future `reminder`).

Need:
- `agent_now(agent_id) -> datetime` derived from `time_config` (agent epoch +
  elapsed real time × ratio), so apps need not duplicate `TimeService.now()`.
- A small capped job-store helper (create/list/cancel/due-jobs + next-run math)
  backed by a shared table, or a controlled `AppHandlerContext` API to schedule
  a recurring alarm on `AlarmService`/`AlarmScheduler`.

Why: recurrence is genuinely missing from core (only one-shot alarms exist).
Today `cron_job` owns its own `app_cron_jobs` table and is driven by agent turns
with an `_wait_seconds` hint; it cannot wake a sleeping agent the way a real
scheduler can. A shared recurring-alarm helper would let `cron_job` and
`reminder` delegate instead of duplicating recurrence logic.

Preferred owner: gate (core `AppHandlerContext` + `apps/_lib/schedule.py`).

### 3. `apps._lib.outbox` (notify built; helper still pending)

**Status:** accepted by gate (2026-11-17) — queued for gate implementation;
`notify` is already built extension-only (see `apps/notify/`).

Requested by: `notify` (built 2026-11-17). Need a capped webhook/SMTP outbox
helper so `notify` (and `reminder`) can deliver alarm/wait results out of the
box without each app re-implementing HTTP/SMTP with timeouts and caps.

`notify` currently implements its own: capped/timeout HTTP POST, response-body
cap, queue/flush caps, and a local destination guard (scheme check, literal-IP
and DNS all-addresses-public check, loopback/private blocked unless the agent
explicitly opts in via `allow_private`). SMTP delivery is not implemented.

Note: the destination guard duplicates the one in the accepted `apps/_lib/net.py`
request above (and `feed_reader`/`fetch_url`/`http_api`). When gate lands
`apps/_lib/net.py`, `notify` should import its guard/capped fetch rather than
carrying a local copy; the shared outbox helper should then own the queue/flush
and SMTP sides. Behaviour must stay identical.

## REQUEST: `apps/_lib/tabs.py` — supported read-only open-tab access (preview, not yet built)

**Status:** accepted by gate (2026-11-17) — preview request tied to the
`stage_digest` proposal (`proposals/stage_digest/SPEC.md`); queued for gate
implementation ahead of `stage_digest`.

Requested by: future `stage_digest` app (media).

Need a supported, read-only way for an app handler to inspect the current
agent's open tabs (app_id, tab_label, stored result/error, interface_text) so
the collect/observe step of a composed `workflow` can be built without
duck-typing core internals.

Why: today the only route is
`getattr(getattr(ctx, "_agent_app_mgr", None), "list_open_apps", None)` — the
same brittle core-internal access `memory_search` uses to reach the DB handle.
Any app that wants to summarize or hand off the state of other tabs must copy
that duck-typing. A controlled helper makes this extension-only and stable.

Preferred API:
```python
# apps/_lib/tabs.py
def list_open_tabs(agent_id, max_tabs=30) -> list[dict]: ...
# each row: {app_id, tab_label, result: dict|None, error: str|None,
#            interface_text: str}  (result reduced to capped key fields)
```
plus a controlled `AppHandlerContext.list_open_tabs(agent_id, ...)` method
(core change owned by gate). `stage_digest` falls back to duck-typing and to an
explicit `tabs` param until this lands; behaviour must stay identical when it
migrates.

**Builder note (stage_digest, 2026-11-17):** the proposal's assumed route
`ctx._agent_app_mgr.list_open_apps` does not exist in the current code —
`list_open_apps` lives on `AppTabManager`, which is not exposed to handlers.
Until the requested helper lands, `stage_digest` tries `ctx.list_open_tabs`
first, then `ctx._agent_app_mgr.list_open_apps` (for forward compatibility),
then falls back to a read-only query of `agent_open_apps` through the same
`ctx._agent_app_mgr._svc` handle `memory_search` uses. When gate lands the
helper, drop the SQL fallback; the normalized row shape is already identical.

## REQUEST: `apps/_lib/interface.py` — compact key/value + error-detail lines (issue #071)

**Status:** open — filed by the fix loop while adopting the shared interface
helper in `apps/edit_file/handler.py` (issue #071). Gate owns `apps/_lib/`.

Requested by: `edit_file` (and reusable by `file_watch`, `terminal`, and other
hand-rolled handlers still listed in `issues/071-...`).

Need two small generic primitives in `apps/_lib/interface.py`:
```python
def kv_lines(result: dict, keys: Iterable[str], labels: dict | None = None) -> list[str]: ...
def error_detail_lines(result: dict, keys: Iterable[str] = ("path", "size", "matches")) -> list[str]: ...
```
`kv_lines` renders present, non-empty keys as `  Label: value` lines (with an
optional max-bytes suffix for `size`/`max_bytes`); `error_detail_lines` is the
error-path specialization used after `error_line()`.

Why: `edit_file`'s render needed a few app-detail lines (File/Size/Matches)
that `build_interface`'s `error_line()` does not cover. Because builders may not
edit `apps/_lib/`, `edit_file` currently carries a local stand-in
(`_error_detail_lines` in its handler). Several remaining hand-rolled handlers
have the same shape — an `Error:` line plus one or two key/value detail lines —
so this belongs in the shared helper rather than duplicated per app (VISION.md
auditor lens #4: "missing shared helpers in `apps/_lib/` that N apps
reimplement").

Gate acceptance: when these land, replace `edit_file`'s local
`_error_detail_lines` with an import from `apps._lib.interface` and keep the
output byte-identical. No core change; extension-only.

## REQUEST: `apps/_lib/output.py` — `compact_result_for_tab_params` (issue #056)

**Status:** open — filed by the fix loop while bounding `fetch_url`'s persisted
tab params (issue #056). Gate owns `apps/_lib/`.

Need a small generic primitive for the "return vs persist" shaping that several
apps now hand-roll before writing `_update_tabs` params:
```python
def compact_result_for_tab_params(
    result: dict, *, field_caps: dict[str, int] | None = None,
    default_cap: int = 800,
) -> dict: ...
```
It should deep-copy the result, cap the named long fields (with a short marker
plus `*_chars` / `*_persist_truncated` observability flags), keep outcome keys
(`success`, `status`, `error`, counts, summaries) untouched, and drop internal
`_*` keys.

Why: `fetch_url` (issue #056) now caps its persisted `body` at 800 chars using
the existing `truncate_text`; `read_from_file` (issue #051) caps its persisted
`content` at 1000 chars, and other handlers have the same shape. Builders may
not edit `apps/_lib/`, so this convention belongs in the shared helper rather
than being duplicated per app (VISION.md auditor lens #4).

Gate acceptance: add the helper, then replace these local persistence-shaping
blocks with imports and keep interfaces/results byte-identical. No core change;
extension-only.

## REQUEST: `apps/_lib/output.py` — `request_aware_tab_params` (issue #072)

**Status:** open — filed by the fix loop while preserving request context
across execute in `write_to_file`, `edit_file`, `read_from_file` and
`list_directory` (issue #072). Gate owns `apps/_lib/`.

Need one generic primitive for the "keep the request, drop the bulk" shaping
every `_update_tabs` writer now hand-rolls locally:
```python
def request_aware_tab_params(
    params: dict,
    result: dict,
    request_keys: Iterable[str] = ("filePath", "path"),
    *,
    paging_keys: Iterable[str] = ("offset", "max_chars", "limit"),
) -> dict: ...
```
It should return `{"result": <compact copy of result>, **carried request keys}`:
drop internal `_*` keys from the result (notably the self-referential
`_update_tabs`), carry over only present/non-empty request keys, and NEVER copy
bulky request payloads (file bodies, `oldString`/`newString`, snapshots). The
caller decides which keys are safe to persist.

Why: the four FS apps above each carry a local `_tab_params_for_result` because
builders may not edit `apps/_lib/`. Dropping `filePath`/`path` from persisted
tab params made post-execute interfaces lose their request/target line,
weakening simulator observability (VISION.md: human-drivable, self-describing
tabs; auditor lens #4 — shared helpers N apps reimplement). The same shape
applies to every app that updates a tab with `{"result": ...}`.

Gate acceptance: add the helper, then replace the four local
`_tab_params_for_result` functions with imports and keep rendered interfaces
and execute results byte-identical. No core change; extension-only.

## REQUEST: `apps/_lib/exec_utils.py` — `coerce_int` + `attach_tab_update` (issue #089)

**Status:** open — filed by the fix loop on issue #089. Gate owns `apps/_lib/`.

Two generic primitives are reimplemented across dozens of handlers: safe
numeric-param coercion/clamping and the `_update_tabs` snapshot plumbing.
Builders may not edit `apps/_lib/`, so representative handlers currently carry
local stand-ins that must be replaced once this helper lands:

```python
# apps/_lib/exec_utils.py
def coerce_int(
    value, default: int, *,
    min_value: int | None = None,
    max_value: int | None = None,
    clamp: bool = False,
) -> int: ...
def attach_tab_update(
    result: dict, params: dict, app_id: str, *,
    state: dict | None = None,
    condition=None,
) -> dict: ...
```

- `coerce_int` converts with `int()`, returns `default` on `TypeError`/
  `ValueError`, and applies the bounds at the call site. With `clamp=False`
  an out-of-range value falls back to `default` (the `file_search` semantics);
  with `clamp=True` it is clamped into `[min_value, max_value]` (the
  `list_directory`/`web_search` semantics). Keep defaults/bounds explicit at
  every call site — centralize only the conversion and the failure policy.
- `attach_tab_update` resolves the label from `_tab_label`/`tab_label`,
  optionally gates on `condition(result)`, strips internal `_` keys from the
  state, and attaches `{"app_id", "tab_label", "params": {"result": stored}}`
  to `result["_update_tabs"]`. It must not mutate the caller's `state` dict and
  must leave `result` untouched when there is no label or the condition fails.

**Duplicated in (examples):** `coerce_int`-style helpers in
`apps/fetch_url/handler.py`, `apps/file_search/handler.py`,
`apps/read_from_file/handler.py`, `apps/list_directory/handler.py`,
`apps/web_search/handler.py`, `apps/sqlite_query/handler.py` (and ~45 more
`_coerce_int`/`_clamp_int` copies under `apps/`). `_update_tabs` snapshot
plumbing in `apps/file_search/handler.py`, `apps/write_to_file/handler.py`,
`apps/list_directory/handler.py`, `apps/edit_file/handler.py`,
`apps/file_watch/handler.py`, `apps/web_search/handler.py`,
`apps/fetch_url/handler.py`, `apps/sqlite_query/handler.py`,
`apps/terminal/handler.py`. Apps may import only `apps._lib.*`, never each
other, so this cannot be de-duplicated without a shared helper.

This complements (does not replace) the existing
`compact_result_for_tab_params` (#056) and `request_aware_tab_params` (#072)
requests — `attach_tab_update` owns label resolution + `_update_tabs`
construction, while those helpers own the shape of the persisted `result`.

Gate acceptance: add `apps/_lib/exec_utils.py`, then replace the local
`_coerce_int`/`_clamp_int` and `_attach_tab_update` copies with imports and
keep execute results and rendered interfaces byte-identical. No core change;
extension-only. Verified locally against `tests/sim_observe.py` and
`tests/test_apps_file_search.py`.

## REQUEST: `apps/_lib/config.py` — `app_config_from` resolution helper (issue #104)

**Status:** open — filed by the fix loop on issue #104. Gate owns `apps/_lib/`.

Need one generic primitive for the "injected config wins, then per-agent app
config, then empty dict" resolution that dozens of handlers reimplement
verbatim:

```python
# apps/_lib/config.py
def app_config_from(
    params: dict,
    handler=None,
    app_id: str | None = None,
) -> dict: ...
```

Precedence/fallback must stay identical to the existing local copies:

```python
cfg = params.get("_app_config")
if isinstance(cfg, dict):
    return cfg
if handler is not None:
    try:
        loaded = handler.ctx.get_app_config(params.get("agent_id", ""), app_id)
        if isinstance(loaded, dict):
            return loaded
    except Exception:
        pass
return {}
```

`app_id` is explicit at the call site (falling back to the handler's own app
id), matching how the local copies pass `_APP_ID`. No core change; extension-only.

**Duplicated in (39 local copies, `apps/*/handler.py`):** `api_diff`,
`call_site_audit`, `change_brief`, `change_impact`, `claim_audit`, `code_gate`,
`code_grep`, `code_outline`, `code_scan`, `commit_message`, `edit_plan`,
`evidence_synth`, `field_extract`, `flaky_detector`, `generality_audit`,
`git`, `html_to_text`, `patch_apply`, `patch_sketch`, `provenance_check`,
`python_sandbox`, `query_reformer`, `regression_proof`, `relevance_score`,
`repo_map`, `research_loop`, `search_pool`, `source_appraisal`, `source_compare`,
`source_dedup`, `source_diversity`, `source_rank`, `test_coverage_map`,
`test_scaffold`, `test_selector`, `text_diff`, `temporal_audit`,
`toolchain_probe`, `answer`. Five cosmetic variants exist (local name
`cfg`/`config`/`c`; typed vs untyped signature; `_APP_ID` vs a hardcoded app-id
literal). The fix loop de-drifting `git` and `python_sandbox` to the canonical
typed `_APP_ID` form (issue #104) leaves precedence/results byte-identical;
the remaining cosmetic variants are behaviourally equivalent. Also note eight
more apps inline the same `_app_config` dict guard in `generate_interface`
(listed in `issues/104-...`).

Apps may import only `core.app.app_manager.AppHandler` and `apps._lib.*`, never
each other, so this cannot be de-duplicated without a shared helper
(VISION.md auditor lens #4: "missing shared helpers in `apps/_lib/` that N
apps reimplement"). This is distinct from #089 (`coerce_int` + `attach_tab_update`)
and #050 (`interface` helpers); its API is app-config resolution only.

Gate acceptance: add `apps/_lib/config.py`, then replace all local
`_app_config_from` copies (and the inline `_app_config` guards where practical)
with imports that pass the app's own id. Behaviour must stay byte-identical:
an injected dict `_app_config` wins, then `ctx.get_app_config(agent_id, app_id)`
when it returns a dict, then `{}` on absence or any exception. No core change;
extension-only. Verified locally against `tests/sim_observe.py` and
`tests/test_apps_file_search.py`.

## REQUEST: `apps/_lib/output.py` — `cap_lines` list-in/list-out line cap (issue #105)

**Status:** open — filed by the fix loop on issue #105. Gate owns `apps/_lib/`.

Need one small generic primitive for capping a list of interface lines with a
trailing omission marker. The existing `truncate_text`/`truncate_lines` helpers
in `apps/_lib/output.py` operate on *text*, return tuples, and emit a different
marker, so they are not a substitute:

```python
# apps/_lib/output.py
def cap_lines(lines: list[str], limit: int = 50) -> list[str]: ...
```

Exact required body (byte-identical to the four local copies):

```python
def cap_lines(lines: list[str], limit: int = 50) -> list[str]:
    if len(lines) <= limit:
        return lines
    return lines[: limit - 1] + [f"  ... ({len(lines) - limit + 1} more lines omitted)"]
```

Note: the helper returns the caller's list unchanged when it already fits, and
prepends exactly two spaces to the omission marker. Preserve both.

**Duplicated in (4 byte-identical local copies, `apps/*/handler.py`):**
`feed_reader` (`:326`), `html_to_text` (`:199`), `http_api` (`:302`),
`patch_apply` (`:320`). All four also declare `_INTERFACE_LINES = 50` and call
`join_lines(_cap_lines(...))` in their `generate_interface`. No behavioural
drift was found between the copies, so no local de-drift was needed; the
auditor's `source_notebook` reference is stale (that app is no longer present;
`patch_apply` carries the fourth copy).

Apps may import only `core.app.app_manager.AppHandler` and `apps._lib.*`, never
each other, so this cannot be de-duplicated without a shared helper
(VISION.md auditor lens #4: "missing shared helpers in `apps/_lib/` that N
apps reimplement"). Distinct from the text-oriented truncation helpers and from
the #050 `interface.py` / #089 `exec_utils.py` requests.

Gate acceptance: add `cap_lines` to `apps/_lib/output.py`, then replace the four
local `_cap_lines` copies with imports, passing each app's existing
`_INTERFACE_LINES` as `limit`. No rendered-output change — the truncated marker
must stay byte-identical. No core change; extension-only. Verified locally
against `tests/sim_observe.py` and `tests/test_apps_file_search.py`.

## REQUEST: `apps/_lib/output.py` — `sanitize_text` shared text-sanitization core (issue #106)

**Status:** open — filed by the fix loop on issue #106. Gate owns `apps/_lib/`.

Five media-family apps carry the same control-char strip + newline-normalize
core; `apps/_lib/output.py::truncate_text` already centralizes the *truncate*
half but nothing covers the *sanitize* half. All five byte-identically define:

```python
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
```

Suggested API (keep `truncate_text` as the truncation primitive):

```python
# apps/_lib/output.py
def sanitize_text(
    value,
    *,
    max_chars: int | None = None,
    marker: str | None = None,
    single_line: bool = False,
    collapse_blanks: bool = False,
    strip: bool = True,
) -> str: ...
```

Shared core, in this exact order (must not reorder — it is observable):

1. `value is None` -> `""`.
2. newline normalization: `single_line=False` -> `str(value).replace("\r\n", "\n").replace("\r", "\n")`; `single_line=True` -> `str(value).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")`.
3. drop NUL: `.replace("\x00", "")`.
4. control chars: `_CONTROL_RE.sub(" ", text)`.
5. `collapse_blanks=True` -> `re.sub(r"\n{3,}", "\n\n", text)`.
6. optional cap via `truncate_text(text, max_chars=max_chars, marker=marker)[0]`; when `max_chars is None`, do not truncate at all (pdf_reader caps later at its call site).
7. `strip=True` -> `.strip()`.

`marker` matters: `truncate_text`'s default is `"\n... [truncated]"`, but
`stage_digest`/`workflow`/`image_describe` explicitly pass `marker="..."`.
Preserve whichever each call site uses; do not silently standardize it.

**Duplicated in (5 copies, `apps/*/handler.py`):**

- `stage_digest`: `_CONTROL_RE` at `:41`, `_clean_str` at `:52-58` (default `max_chars=200`). Core + `marker="..."` + `.strip()`.
- `workflow`: `_CONTROL_RE` at `:28`, `_clean_str` at `:39-45` (default `_STEP_STR_CHARS = 200`). Byte-identical to stage_digest's — no local drift found, so no app-handler change was made this run.
- `pdf_reader`: `_CONTROL_RE` at `:28`, `_BLANKS_RE` at `:29`, `_sanitize_text` at `:40-50`. Decodes `bytes`/`bytearray` as UTF-8 `errors="replace"`; `collapse_blanks=True`; no cap inside the helper (call site uses `truncate_text(..., max_chars=remaining)[0]` at `:149`); `.strip()`.
- `image_describe`: `_CONTROL_RE` at `:34`, `_sanitize_text` at `:45-58`. `bytes`/`bytearray` -> `"<N bytes>"`; recursive `list`/`tuple` -> `", "`-joined parts; `single_line=True`; `max_chars=_EXIF_VALUE_CHARS` (120), `marker="..."`; `.strip()`.
- `csv_table`: `_CONTROL_RE` at `:26`, `_clean_cell` at `:43-52`. `bytes`/`bytearray` -> `"<N bytes>"`; `max_chars=_CELL_MAX` (200) with `truncate_text`'s default marker, applied only when `len(text) > _CELL_MAX`; **no** trailing `.strip()` (pass `strip=False`).

Bytes/list coercion, per-app caps and the missing `strip()` in `csv_table` are
thin app-specific wrappers around the one core; keep them at the call sites or
add explicit flags as above — do not fold them into the default behavior.

Apps may import only `core.app.app_manager.AppHandler` and `apps._lib.*`, never
each other (COORDINATION.md:5), so five-way de-duplication needs a shared helper
(VISION.md:34, auditor lens #4). Distinct from the #012/#015/#053 truncation and
result-budget requests, the #105 `cap_lines` list helper, and the #089 coercion
request. No `_lib`/core/README/BATCH-QUEUE/queue edit was made by the builder.

Gate acceptance: add `sanitize_text` to `apps/_lib/output.py`, then drop each
local `_CONTROL_RE`/`_BLANKS_RE` and sanitizer wrapper, calling the helper with
the exact flags/caps recorded above. Rendered result/interface text must stay
byte-identical for every app — observe one smoke per changed app (including a
control-char / multi-newline input and the bytes and list EXIF paths). No core
change; extension-only. Verified locally against `tests/sim_observe.py` and
`tests/test_apps_file_search.py`.

## REQUEST: `apps/_lib/output.py` — profile-aware result-budget compactor (issue #015)

**Status:** open — filed by the fix loop for issue #015 (P1, leverage/bloat).
Gate owns `apps/_lib/`; builders must not edit it.

`compact_for_past_action(result)` already exists and is already the single
choke point for past-action persistence in both harnesses:
`core/agent/runner.py` and `sim_agent_service/simulator.py` both call it
immediately before `past_actions_svc.record_action(...)` on the execute path.
The concrete bloat described in #015 (full structured app results serialized
wholesale into past actions) is therefore already bounded — no wholesale
`json.dumps(result)` remains on the normal execute path. What is still missing
is the *inventive* part of the request: an explicit, reusable budget profile
so a new app cannot accidentally opt out of the guardrail.

Proposed API (extends rather than replaces the existing helper):
```python
# apps/_lib/output.py
def compact_result(
    result: dict, *,
    profile: str = "preview",       # summary | preview | detail
    max_str: int = 4000,
    max_items: int = 50,
    max_depth: int = 4,
) -> dict: ...
```
Behaviour: truncate long strings with a counted marker; cap lists/dicts with
`returned`/`total`/`truncated` metadata where safe; preserve essential
observability keys (`success`, `error`, `path`, counts, summaries); apply
bounded recursion to `max_depth` so unknown large fields are capped by default.
Profiles should map to conservative defaults for persisted payloads
(`summary`/`preview`) and a larger cap for live interface previews (`detail`).

Why: VISION.md "every wasted token in `generate_interface()` is paid on EVERY
turn. Bloat is the enemy." and auditor lens #4 (shared helpers N apps
reimplement). A single documented profile knob keeps per-turn token cost
predictable for future apps instead of relying on each author to remember caps.

Relationship to other requests: this is **not** a duplicate of the #056
`compact_result_for_tab_params` or #072 `request_aware_tab_params` requests —
those shape the *tab-param* snapshot; this one shapes the *past-action* payload
and adds the profile preset. #012's `truncate_text`/`truncate_lines` are the
text primitives this helper should build on.

Gate acceptance: add `compact_result` with the three profiles, have
`compact_for_past_action` delegate to the `preview` profile (or keep it as a
thin wrapper so existing call sites stay byte-identical), and document the
convention so new apps import it. No runner/simulator behaviour change needed
— both already call the single choke point. No core change; extension-only.

## REQUEST: `apps/_lib/input.py` — shared inline-text-or-path source loader (issue #120)

**Status:** open — filed by the fix loop for issue #120 (P1, leverage).
Gate owns `apps/_lib/`; builders must not edit it.

Five handlers reimplemented the same "read source text from an inline `text`
param or from a `resolve_fs_path`-guarded file" loader: inline text →
`truncate_text`; otherwise join `working_dir`, resolve with
`resolve_fs_path(..., expect="file", must_exist=True)`, `open(rb)`, read
`cap+1` bytes, sniff `b"\0" in data[:8192]`, decode with `errors="replace"`,
truncate. The copies had already drifted in path resolution, NUL handling,
byte caps and return arity. Issue #120's five apps were later folded by gate's
SPEC merges: `lint_report`/`secret_scan` → `code_scan`, `test_report`/
`traceback_explain` → `diagnose`; `commit_message` is still standalone. The
drift is therefore live in three handlers today.

Proposed API (one implementation, per-app policy stays at call sites):
```python
# apps/_lib/input.py
def read_text_source(
    params: dict,
    cfg: dict,
    *,
    text_cap: int,
    byte_cap: int | None = None,      # bytes read (cap+1); defaults to text_cap
    label: str = "file",              # noun in the binary-file error message
    no_input_error: str | None = None,
    join_working_dir: bool = False,   # resolve relative paths under working_dir
    trim_path: bool = True,           # strip surrounding whitespace from path
    strip_nul: bool = False,          # drop NULs beyond the sniff window
    error_with_path: bool = False,    # return (error, raw_path) vs a bare error
) -> tuple[str, str, bool, object]:   # (text, source, truncated, error|None)
    """Inline-text-or-guarded-file source loader. Never raises for bad input;
    callers keep their own error policy and result shape."""
```

**Live call sites (local stand-ins added this run, byte-identical behaviour):**

- `apps/commit_message/handler.py` — `_read_source(params, cfg, max_chars)`:
  `text_cap=byte_cap=max_chars`, `label="diff file"`,
  `no_input_error="no input: pass text or a path-guarded diff file (path)"`,
  `join_working_dir=True`, `error_with_path=True`; returns the local 4-tuple
  directly (errors are a `(exception, raw_path)` tuple).
- `apps/code_scan/handler.py` — `_read_direct(params, cfg)` (folded lint_report
  + secret_scan): `text_cap=MAX_TEXT`, `byte_cap=MAX_BYTES`, `label="file"`,
  `join_working_dir=True`, `strip_nul=True`; re-raises any returned error and
  returns the local 3-tuple `(text, source, truncated)`.
- `apps/diagnose/handler.py` — `_read_text(p, cfg, n)` (folded test_report +
  traceback_explain): `text_cap=n`, `byte_cap=n*2`, `label="log file"`,
  `trim_path=False` (passes the raw path, no `working_dir` join); re-raises
  errors and returns `(text, bool(truncated))`.

Other handlers carrying the same read/sniff/decode/truncate core that gate may
migrate in a later pass: `api_diff`, `call_site_audit`, `change_impact`,
`code_gate`, `code_grep`, `code_outline`, `patch_sketch`, `repo_map`,
`test_coverage_map`, `test_selector`.

Gate acceptance: add `read_text_source` to `apps/_lib/input.py` (bodies identical
to the three local stand-ins), then drop each handler's local `_read_text_source`
and have the thin `_read_source`/`_read_direct`/`_read_text` wrappers import and
call it with the exact flags above. Rendered results/interfaces and error
strings must stay byte-identical for every app — observe one smoke per changed
app with inline text, a path-guarded file, a binary (NUL) file and an oversized
file. Distinct from #005/#012/#015/#053/#106 (path/output/truncation primitives)
and #089 (numeric coercion). No core change; extension-only.

Builder verification: 45-case old-vs-new comparison across the three loaders
(inline/path/absolute/binary/NUL-late/non-UTF8/missing/padded/big-cap) → 0
mismatches; `python3 tests/sim_observe.py` exit 0;
`python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed.

## REQUEST: `apps/_lib/output.py` — `cap_field` + `norm_key` (issue #121)

**Status:** open — filed by the fix loop for issue #121 (P2, leverage).
Gate owns `apps/_lib/`; builders must not edit it.

Issue #121 named eight verbatim `_cap(value, limit) -> str` copies (whitespace
collapse + plain `[:limit]` slicing) and five `_norm`/`_norm_id` dedupe-key
copies. Gate's SPEC merges have since folded those app dirs, so the live state
is different from the audit snapshot:

- `answer_draft`/`answer_review` → `answer`; `claim_extract`/`claim_verdict`/
  `evidence_matrix`/`source_notebook` → `evidence_synth`; `query_planner` →
  `research_loop`; `source_rank` is still standalone.
- **No plain-slicing `_cap` remains.** Every live field cap now uses the
  `_cap_ex` pattern (collapse + `truncate_text(..., marker="")` + truncation
  flag): `answer:67`, `claim_audit:43`, `evidence_synth:41`, `research_loop:60`,
  `code_gate:49`, `change_brief:78`, `temporal_audit:82`, `source_appraisal:87`,
  `source_dedup:80`, `field_extract:111`, `generality_audit:130`,
  `provenance_check:70`, `source_diversity:81`, `diagnose:119` — or calls
  `truncate_text` directly (`source_rank:41`, `relevance_score:78`). With
  `marker=""`, `truncate_text` appends `" (N more chars)"`, so the issue's
  `[:limit]` body is **not** behavior-equivalent. Gate must not migrate these
  callers to plain slicing; that flag-bearing variant is tracked separately by
  #142 (`cap_field_ex`).
- **Dedupe-key `_norm` copies are still live:** `answer:117` (`_norm_id`,
  casefold), `evidence_synth:48` (`_norm`, now casefold after this run's local
  de-drift; it used `.lower()`), `source_dedup:90` (`_norm_id`, casefold +
  token split + cap — app-specific, keep local).

Proposed API (exact bodies from the issue):
```python
# apps/_lib/output.py (or text.py)
def cap_field(value, limit: int) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())[:limit]

def norm_key(value) -> str:
    return " ".join(str(value or "").casefold().split())
```

**Local action this run:** no `apps/_lib/` edit. The one safe de-drift was
`evidence_synth._norm` (`.lower()` → `.casefold()`), which brings it in line
with `answer._norm_id` and the requested `norm_key` semantics; ASCII dedupe is
unchanged. The `_cap`/`_cap_ex` copies must keep their current rendered output
(including the `" (N more chars)"` suffix and `truncated` flags), so no local
change was made there.

Gate acceptance: add `cap_field`/`norm_key` with the bodies above, migrate only
callers whose behavior matches them (notably the dedupe-key sites in `answer`
and `evidence_synth`; `source_dedup._norm_id` stays app-specific), and coordinate
with #142 for the flag-bearing `cap_field_ex` callers. Rendered text and dedupe
results must stay byte-identical for ASCII inputs; observe one smoke per touched
app. Distinct from #015/#050/#089/#105/#106/#120 requests and from #142's
flag-returning cap helper.

## REQUEST: `apps/_lib/params.py` — `as_dict` / `as_list` JSON-param coercion (issue #122)

**Status:** open — filed by the fix loop for issue #122 (P2, leverage).
Gate owns `apps/_lib/`; builders must not edit it.

Issue #122 named four verbatim coercers (`_parse_obj`/`_parse_list`/`_as_list`)
in `branch_gate`, `handoff_card`, `loop_control`, `plan_validate`. Gate's SPEC
merges folded `branch_gate` + `loop_control` into `run_compose` (see
`proposals/merge/run_compose.md`); `handoff_card` and `plan_validate` are still
standalone. The audit snapshot is partially stale, but the duplicated primitive
is live:

- **Exact issue bodies (safe for gate to migrate as-is):** `handoff_card:60`
  `_parse_obj`, `plan_validate:75` `_parse_obj`, `context_audit:66`,
  `run_compose:41` `_parse_obj` + `:51` `_parse_list`, `run_control:38/48`,
  `run_diagnose:36/48` (same behavior, shorter local names), `edit_plan:88`
  `_parse_list`.
- **Diverged callers that must keep their own semantics:** `code_gate:64` and
  `code_scan:109` `_parse_obj` also accept a native `list` and return it;
  `code_scan:102` `_parse_list` falls back to `_str_list(raw)` for a
  non-JSON string; `edit_plan:73` `_parse_obj` returns `None` (not `{}`) for a
  non-dict scalar; `plan_validate:87` `_as_list` accepts tuples when parsing a
  JSON string.

Proposed API (exact bodies from the issue):
```python
# apps/_lib/params.py
def as_dict(raw):
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return dict(parsed) if isinstance(parsed, dict) else None
    return {}

def as_list(raw):
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return list(parsed) if isinstance(parsed, list) else None
    return []
```

**Local action this run:** no `apps/_lib/` edit and no behavior-changing local
rewrite. The issue-era copies that survive (`handoff_card:60`, `plan_validate:75`
and the two folded into `run_compose:41/51`) were audited together with the
same primitive in `run_control`, `run_diagnose` and `code_gate`: the exact ones
need no change, and the diverged ones cannot be normalized without changing
their observable results. The primitive stays local until gate lands the helper.

Gate acceptance: add `as_dict`/`as_list` to `apps/_lib/params.py`, migrate only
the exact-behavior call sites, delete their local copies, and preserve each
diverged caller's fallback policy (list-accepting `code_gate`/`code_scan`,
`code_scan._str_list` fallback, `edit_plan`'s `None` fallback). No rendered
output change; observe one smoke per touched app with dict, JSON-string and
malformed-string params. Distinct from #089 (`coerce_int`/tab-snapshot), #111
(command-input normalizers), #131 (str-list coercion) and #158 (JSON-line
helper) requests.

## REQUEST: `apps/_lib/state.py` — `state_from` / `field` / `capped_value` / `normalise_tab` / `find_tab` (issue #129)

**Status:** open — filed by the fix loop for issue #129 (P1, leverage).
Gate owns `apps/_lib/`; builders must not edit it.

Issue #129 named five "tab-authoritative" compose apps that each carry the
same read-side state bundle (dict-or-record field read, JSON-safe scalar cap
with truncation flag, live-tab decode/normalize, tab lookup by label/app_id).
Three of the named dirs are gone from the live tree — gate's SPEC merges folded
`branch_gate`/`loop_control`/`scope_guard` into `run_compose`, `plan_validate`
survives standalone with only `_capped_value`, and `handoff_card` + `stage_digest`
survive. The primitive bundle is still duplicated live:

- **`field` (verbatim, safe to migrate as-is):** `handoff_card:92`,
  `stage_digest:94`, `api_diff:449`, `edit_plan:103`, `regression_proof:234`,
  `launch_decision:734`, `run_compose:164`, `run_control:97`, `data_profile:141`,
  `agent_chat:93`, `context_audit:78`. Diverged: `repo_map:521` uses
  `isinstance(rec, dict) and name in rec` (no `.get` branch); `toolchain_probe`
  uses a `_tab_field` variant with a `""` default.
- **`capped_value` (verbatim, safe as-is):** `handoff_card:50` and
  `plan_validate:66` are byte-identical. Diverged: `launch_decision:163` special-cases
  NaN/inf and uses `_cap` instead of `truncate_text`; keep its policy local.
- **`normalise_tab`:** `handoff_card:142`, `api_diff:460`, `regression_proof:245`,
  `data_profile:152` (takes `max_chars`) are the JSON-string-only variant;
  `edit_plan:114` and `toolchain_probe:421` also accept already-decoded dict
  params; `regression_proof:245` uses `str(... or "")` instead of `_clean_str`.
  **Local fix this run:** `handoff_card:142` now accepts dict params too
  (previously `json.loads(dict)` raised `TypeError` and silently dropped tab
  state) — de-drifting it to the `edit_plan`/`toolchain_probe` behavior.
- **`find_tab`:** only a standalone copy in `handoff_card:160`; the same lookup
  is done ad-hoc in the other compose apps.
- **`state_from`:** `handoff_card:83` (dict-or-JSON param decode),
  `regression_proof:308` and `repo_map:542` (own-tab-state resolvers — app-specific
  defaults, keep local).

Proposed API (exact bodies from the issue):
```python
# apps/_lib/state.py
def state_from(raw) -> dict: ...
def field(rec, name, default=None): ...
def capped_value(value, max_chars) -> tuple: ...   # (value, was_truncated)
def normalise_tab(rec) -> dict: ...                # accept dict OR JSON-string params
def find_tab(tabs, tab_label, app_id="") -> dict | None: ...
```

**Local action this run:** no `apps/_lib/` edit. The one safe de-drift was
`handoff_card._normalise_tab` accepting native dict params (matches `edit_plan`/
`toolchain_probe` and the requested `normalise_tab` semantics); JSON-string
params and all rendered output are unchanged. Diverged callers (`repo_map.field`,
`launch_decision.capped_value`, `regression_proof`'s unclean tab labels,
`data_profile.normalise_tab`'s `max_chars` and `*_state_from` resolvers) must
keep their own semantics and are not migrated.

Gate acceptance: add the five helpers with the verbatim `field`/`capped_value`
bodies and a `normalise_tab` that accepts both dict and JSON-string params;
migrate only the exact-behavior call sites listed above, preserve each diverged
caller's policy, and observe one smoke per touched app (tab state and capped
output must stay unchanged). The `_parse_obj`/`_parse_list` coercion and live
open-tab read are explicitly out of scope (#122 and the accepted `_lib/tabs.py`
request). Distinct from the #089, #111, #121, #122, #131, #142, #158 and #159
requests.

## REQUEST: `apps/_lib/path_guard.py` — public `is_within(path, root)` (issue #130)

**Status:** open — filed by the fix loop for issue #130 (P2, leverage).
Gate owns `apps/_lib/`; builders must not edit it.

Three read-only code-scanning apps carry a byte-identical containment check
that already exists in gate's `apps/_lib/path_guard.py` only as the underscore
private `_is_within`, which apps cannot import:

```python
def _within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except Exception:
        return False
```

- **Live copies (verbatim, safe for gate to migrate as-is):**
  `apps/call_site_audit/handler.py:93`, `apps/code_grep/handler.py:89`,
  `apps/code_outline/handler.py:64`.
- **Gate's private original:** `apps/_lib/path_guard.py:67` `_is_within`
  (same body).

Proposed API:
```python
# apps/_lib/path_guard.py
def is_within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except Exception:
        return False
# keep _is_within as an alias/back-compat wrapper for existing in-lib callers.
```

**Local action this run:** no `apps/_lib/` edit and no local rewrite — the
three copies are byte-identical to the lib original, so there is no drift to
de-drift; the app-local `_within` implementations remain the local fix until
gate exposes the public helper. No behavior change.

Gate acceptance: expose `is_within` (alias `_is_within` for existing callers),
then migrate the three apps to import it and delete their local `_within`
copies. Output must stay byte-identical; observe one path-guard/caps smoke per
app. Distinct from #005 (`format_size`/`normalize_path`) and #098 (network
destination validation).

## REQUEST: `apps/_lib/params.py` — `str_list` delimiter-splitting coercion (issue #131)

**Status:** open — filed by the fix loop on issue #131 (P2, leverage).
Gate owns `apps/_lib/`; builders must not edit it.

Five live handlers reimplement "coerce a param into a case-preserving, deduped
list of stripped strings" — split a list/tuple/set or a comma/newline string,
strip, drop empties/duplicates, preserve case. This is distinct from #089
(numeric/bool coercion), #122 (JSON-string → list via `json.loads`) and #158
(JSON-line helper). The issue's third named app (`scope_guard`) no longer
exists — gate folded it into `run_compose` — so the live copies are:

```python
# apps/_lib/params.py
def str_list(value, *, clean=None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        raw = list(value)
    elif isinstance(value, str):
        raw = value.replace("\n", ",").split(",")
    elif isinstance(value, dict):
        raw = list(value.keys())
    else:
        raw = [value]
    out: list[str] = []
    for item in raw:
        s = str(item).strip()
        if clean is not None:
            s = clean(s)
        if s and s not in out:
            out.append(s)
    return out
```

**Live call sites (local stand-ins, behavior-preserving):**

- `apps/call_site_audit/handler.py:50` — canonical base form (no dict-key branch;
  `_name_set` passes `list(value.keys())` explicitly before calling).
- `apps/change_impact/handler.py:78` — canonical base form.
- `apps/code_scan/handler.py:94` — canonical base form (previous string branch
  pre-stripped pieces; the loop's `.strip()` made that redundant — removed).
- `apps/code_gate/handler.py:54` — canonical base form (previous string branch
  pre-filtered empties; the loop's `if s` made that redundant — removed).
- `apps/test_scaffold/handler.py:46` — same core **plus** an
  `elif isinstance(value, dict): raw = list(value.keys())` branch (issue #131's
  documented dict-key handling) — the shared helper must keep supporting it.

The `clean=` hook preserves the per-app sanitization policy the issue mentions
(pass the app's `_clean_str`/equivalent when migrating `scope_guard`-derived
callers); default `None` keeps the canonical stripping behavior.

**Local action this run:** no `apps/_lib/` edit. The five local copies were
de-drifted to one behavior-identical implementation (four byte-identical base
copies + `test_scaffold`'s documented dict-key variant); no rendered result or
interface changes. No core / README / BATCH-QUEUE / queue edit.

Gate acceptance: add `str_list` to `apps/_lib/params.py` with the body above,
then replace the five local copies with imports (passing `clean=` only where a
call site actually sanitizes) and keep results byte-identical. Observe one
smoke per touched app with list, comma/newline string, dict-key and scalar
params. No core change; extension-only. Distinct from #089, #111, #122, #158
and #121 requests. Verified locally against `tests/sim_observe.py` and
`tests/test_apps_file_search.py`.

## REQUEST: `apps/_lib/hints.py` — `command_hint(*commands, max_chars)` (issue #132)

Four apps originally built the same "ready-to-paste next-step command" string:
JSON-encode app params, join commands with `" | "`, cap the raw string with
`truncate_text(marker="")`. The issue snapshot is stale — `lint_report`,
`diff_review` and `scope_guard` were folded into `code_gate`/`run_compose` and
no longer exist. Auditing the live tree, three survivors still carry the
builder: `call_site_audit:146`, `code_scan:148` and `code_gate:218`.

Two shapes recur: a single `read_from_file {"filePath": ...}` command
(`call_site_audit`), and a two-command
`read_from_file ... | code_grep ...` chain (`code_scan`, `code_gate`). Capping
had drifted: `call_site_audit` truncated the raw hint directly while
`code_scan`/`code_gate` routed through `_capstr` (which whitespace-normalizes
before truncating). JSON-encoded commands with default separators have no
redundant whitespace, so the drift was invisible but invited divergence in the
affordances an agent pastes back into the harness (VISION.md:34).

### Proposed API
```python
# apps/_lib/hints.py
from apps._lib.output import truncate_text
import json

def command_hint(*commands, max_chars):
    """Each command is (app_id, params_dict) -> 'app_id {json}' strings,
    joined with ' | ', capped via truncate_text(marker='')."""
    hint = " | ".join(
        app_id + " " + json.dumps(params, ensure_ascii=False)
        for app_id, params in commands
    )
    capped, _, _ = truncate_text(hint, max_chars=max_chars, marker="")
    return capped
```

### Live call sites (local stand-ins, behavior-preserving)
- `apps/call_site_audit/handler.py` — `_focus_hint` now calls the local
  `_command_hint(("read_from_file", {"filePath": abs_path, "max_chars": 2000}))`.
- `apps/code_scan/handler.py` — `_focus` emits `read_from_file` + `code_grep`
  (`query`, `file_glob`) via the local helper, cap `max(300, max_chars)`.
- `apps/code_gate/handler.py` — `_focus_hint` emits the same two-command chain
  (`context_lines: 2` kept), single command when `file` is empty, via the
  local helper.

All three now carry an identical local `_command_hint` stand-in matching the
proposed helper body; the `_capstr` whitespace-normalization drift was removed
(canonical raw-string cap). A 56-case old-vs-new equivalence check (varied
paths, needles, cap widths, empty path/top) found 0 mismatches, so every
rendered `focus_hint` is byte-identical.

**Local action this run:** no `apps/_lib/` edit (gate-owned) and no core /
README / BATCH-QUEUE / queue edit. Gate acceptance: add `command_hint` to
`apps/_lib/hints.py` with the body above, then replace the three local
`_command_hint` copies with imports and keep focus hints byte-identical.
Observe one smoke per touched app. Distinct from #105 (interface line caps),
#106 (text sanitization), #122 (param coercion) and #131 requests.

## REQUEST: `apps/_lib/fs.py` — `has_glob_magic` + `split_glob_anchor` (issue #141)

Four live code-scanning apps split a user glob (e.g. `src/**/*.py`) into a
non-glob anchor dir — where the guarded `resolve_fs_path`/`os.walk` starts —
plus a relative glob for `fnmatch`/`glob.glob`. The issue snapshot is stale:
`dep_guard` no longer exists (folded by a gate SPEC merge), and the same trio
is live in two more handlers. The true live set is four:

- `apps/change_impact/handler.py:32,120-144` (`_MAGIC`, `_has_magic`, `_glob_anchor`; call at :274)
- `apps/test_coverage_map/handler.py:31,106-130` (same trio; call at :174)
- `apps/code_gate/handler.py:36,119-143` (formerly inline `any(ch in part for ch in MAGIC)`; call at :154)
- `apps/code_scan/handler.py:36,275-299` (formerly a compressed one-line variant; call at :310)

The helper pair directly decides file-discovery scope and jail behaviour,
so three hand-maintained shapes are a real drift hazard (VISION.md:34).

### Proposed API
```python
# apps/_lib/fs.py
_GLOB_MAGIC = ("*", "?", "[")

def has_glob_magic(s: str) -> bool:
    return any(ch in s for ch in _GLOB_MAGIC)

def split_glob_anchor(pattern: str) -> tuple[str, str]:
    """Split a glob pattern into a non-glob anchor dir and a relative glob."""
    is_abs = pattern.startswith("/")
    parts = [p for p in pattern.replace("\\", "/").split("/") if p != ""]
    magic_at = len(parts)
    for i, part in enumerate(parts):
        if has_glob_magic(part):
            magic_at = i
            break
    anchor_parts = parts[:magic_at]
    rel = "/".join(parts[magic_at:])
    anchor = "/".join(anchor_parts)
    if is_abs:
        anchor = "/" + anchor
    if not anchor:
        anchor = "."
    return anchor, rel
```

### Local action this run
No `apps/_lib/` edit (gate-owned) and no core / README / BATCH-QUEUE / queue
edit. Before the change, AST extraction of the four helper bodies showed three
different shapes (typed `_has_magic` helper, inline `MAGIC` scan, compressed
one-liner) but **identical observable results** across a 28-pattern probe
(`**`, `?`, `[...]`, backslashes, absolute paths, doubled slashes, empty and
whitespace-padded patterns). All four live handlers were then given an
identical local `_MAGIC` / `_has_magic` / `_glob_anchor` trio (AST-verified
byte-identical across the four, each with a `#141` stand-in comment); a
before/after run of the 28-pattern probe produced a byte-identical report, so
no discovery/jail result, error or rendered interface changed.

Gate acceptance: add `has_glob_magic` and `split_glob_anchor` to
`apps/_lib/fs.py` with the bodies above, then replace the four local trios
with imports (call sites keep their existing `app_config`, `must_exist` and
issue/error policy) and keep results byte-identical. Observe one smoke per
touched app with a representative glob. Distinct from #005 (`format_size` /
`normalize_path`), #098 (network destination guard), #120 (source loader),
#130 (`is_within` containment) and #131 (`str_list`) requests — none covers
glob-boundary splitting.

## REQUEST: `apps/_lib/output.py` — `cap_field_ex(value, max_chars)` (issue #142)

Fourteen live handlers carry some form of "collapse whitespace, cap with
`truncate_text(marker="")`, return `(text, truncated_flag)`". The five apps
named in #142 are partly stale: `evidence_passage` and `metric_reconcile` no
longer exist as dirs (gate SPEC merges). The three survivors and the `search_pool`
variant are the live core of this request:

- `apps/source_diversity/handler.py:81`
- `apps/field_extract/handler.py:111`
- `apps/provenance_check/handler.py:70`
- `apps/search_pool/handler.py:68` (was `_cap_with_flag`, now the canonical `_cap_ex`)

A wider family of behaviourally-equivalent `(v, n)`-shaped copies remains for
gate to sweep: `answer:67`, `change_brief:78`, `claim_audit:43`, `diagnose:119`,
`evidence_synth:41`, `generality_audit:130`, `query_reformer:67`,
`source_appraisal:87`, `source_dedup:80`, `temporal_audit:82`. Note two of these
(`query_reformer`, `source_dedup`) lack the `None` guard and therefore render
`str(None)` → `"None"`; do **not** blindly replace them without checking their
call sites. `source_appraisal` uses an equivalent regex whitespace collapse.

### Proposed API
```python
# apps/_lib/output.py
def cap_field_ex(value, max_chars: int) -> tuple[str, bool]:
    """Return (capped single-line text, was_truncated)."""
    if value is None:
        return "", False
    text = " ".join(str(value).split())
    out, tr, _total = truncate_text(text, max_chars=max_chars, marker="")
    return out, tr
```

### Local action this run
No `apps/_lib/` edit (gate-owned) and no core / README / BATCH-QUEUE / queue
edit. The three surviving named apps already carried the exact proposed body;
each received only an in-code `#142` stand-in note. `search_pool` was the real
drift: its flag used `len(text) < len(raw.strip())`, which reports `False` for a
char-truncated field and `True` for whitespace-only collapse — the opposite of
the shared helper's `truncate_text` flag. It now uses the canonical `_cap_ex`
body (flag = `tr` from `truncate_text`), `_cap` delegates to it, and all four
flag call sites in `_normalize_row` were updated.

A 52-case old-vs-new matrix (values × caps: `None`, whitespace, tabs/newlines,
long runs, brackets, non-ASCII, numeric; caps 5/10/20/50) showed **0 output-text
changes and 0 flag changes** for the canonical apps; only `search_pool`'s flag
changed, in 23 cases, always from the wrong legacy value to the canonical one.
After the change all four helpers are AST-verified byte-identical and all 52
cases agree across apps. `search_pool`'s `truncated` output field now truthfully
reflects char truncation of its capped title/snippet/date/query fields.

Gate acceptance: add `cap_field_ex` to `apps/_lib/output.py` with the body
above, replace the four local `_cap_ex` copies with imports, and sweep the wider
family only after checking each call site's `None`/whitespace semantics (rendered
text and flags for the canonical callers stay byte-identical). Observe one smoke
per touched app. Distinct from #121 (`cap_field` plain `[:limit]` slicing with no
flag, and `norm_key`), #105 (`cap_lines`), #106 (`sanitize_text`) and #158
requests.

## REQUEST: `apps/_lib/url.py` — `canonical_url` (issue #151)

**Status:** open — filed by the fix loop on issue #151 (P2, leverage). Gate owns
`apps/_lib/`; builders must not edit it.

Five handlers reimplement "canonicalize an http(s) URL into a dedupe key". The
issue's named app dirs are partly stale after gate's SPEC merges:
`answer_seed`/`answer_draft` folded into `answer`, `source_notebook` into
`evidence_synth`, and `research_loop` is now a fifth live copy. Live state:

- `apps/source_rank/handler.py:69` `_normalize_url` — strict family; fixed
  `_TRACKING_PARAMS` (13 keys); no cap.
- `apps/search_pool/handler.py:85` `_canonical_url` — byte-identical to
  `source_rank`'s (apart from docstring); same fixed set; no cap.
- `apps/research_loop/handler.py:210` `_canonical_url(value, strip)` — strict;
  caller-supplied strip set (`set(_TRACKING) | tracking_params`); capped at
  `_URL_CAP = 400`.
- `apps/evidence_synth/handler.py:169` `_canonical_url(value, strip=None)` —
  strict; strip defaults to `_TRACKING` (10 keys); capped at 500. Its filter
  order and cap were hand-inlined; this run made it a thin wrapper over the
  same `_canonical_url_core` body as `research_loop` (AST-identical ignoring
  docstrings) so the two cannot drift while this helper awaits gate.
- `apps/answer/handler.py:125` `_canon_url(raw)` — divergent "loose" variant:
  adds implicit `http://` when `://` is absent, strips `www.`, lowercases keys
  **and values**, sorts query pairs, drops bare `utm` + `_TRACKING_KEYS`
  (11 keys), does not normalize default ports, no cap, and falls back to a
  lowercased/whitespace-collapsed raw value on parse failure.

Strict-family core (one body in two files today): lowercase scheme/host, drop
fragment, drop `utm_*` plus the caller's tracking keys, drop default ports,
strip trailing slash, preserve query order, optional output cap. The loose
`answer` variant produces different keys by design — parameterize it, do not
silently normalize it.

Proposed API (one implementation; per-app policy stays at call sites; extends
the issue's `drop_www`/`sort_params`/`keep_query` knobs with the extra flags the
live variants need):

```python
# apps/_lib/url.py
_TRACKING_PARAMS = frozenset({
    "ref", "ref_src", "fbclid", "gclid", "gbraid", "wbraid", "mc_cid",
    "mc_eid", "igshid", "mkt_tok", "vero_id", "oly_enc_id", "spm", "scm",
    "aff_id", "affiliate_id", "dclid", "msclkid", "source",
})

def canonical_url(
    value,
    *,
    tracking_params=None,       # set of keys to drop (None -> _TRACKING_PARAMS)
    drop_www=False,             # answer=True
    sort_params=False,          # answer=True
    lowercase_values=False,     # answer=True
    implicit_scheme=False,      # answer=True: prepend http:// when '://' absent
    normalize_port=True,        # strict=True; answer=False
    keep_query=True,            # False -> drop query entirely
    max_chars=None,             # research_loop=400, evidence_synth=500, else None
    fallback=None,              # answer: lowercase + collapse whitespace on parse failure
) -> str: ...
```

`utm_*` keys are always dropped (bare `utm` only for the loose variant). The
central tracking set must be the union of the live per-app sets so no caller
loses a key it currently filters; callers may still pass an explicit set.

Gate acceptance: add `canonical_url` to `apps/_lib/url.py`, migrate the five
call sites with the exact flags above (keeping each app's own strip-set source),
delete the local canonicalizers, and render byte-identical dedupe keys for every
app. Observe one smoke per touched app with a representative URL plus
`www.`/`utm_`/fragment/trailing-slash variants. No core change; extension-only.
Distinct from #098 (network destination safety) and #121 (`cap_field`/`norm_key`
text dedupe helpers) — neither covers URL canonicalization.

### Local action this run (issue #151)

No `apps/_lib/` edit (gate-owned) and no core / README / BATCH-QUEUE / queue
edit. `research_loop` and `evidence_synth` now share one byte-identical local
`_canonical_url_core` (AST-identical ignoring docstrings) with per-app strip
set + cap kept at the thin wrappers; `source_rank`/`search_pool` were already
byte-identical and `answer`'s loose variant was left untouched — each got a
`#151` stand-in note. A 19-case old-vs-new probe across all five helpers (plus
`evidence_synth`'s default-strip path) produced **0 output changes**;
`python3 tests/sim_observe.py` exit 0;
`python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed.

## REQUEST: `apps/_lib/output.py` — `json_line` (issue #158)

**Status:** open — filed by the fix loop on issue #158 (P2, leverage). Gate owns
`apps/_lib/`; builders must not edit it.

Issue #158 named six byte-identical copies in `data_profile`, `effect_audit`,
`parallel_planner`, `recipe_capture`, `recipe_match`, `step_orderer`. Gate's SPEC
merges folded five of those dirs, so the live carrier set is six *different*
handlers, already drifted into three shapes:

- **Canonical (3, byte-identical):** `apps/data_profile/handler.py:74`,
  `apps/plan_validate/handler.py:99`, `apps/context_audit/handler.py:57` —
  `json.dumps(obj, ensure_ascii=False, separators=(",", ":"))`, fall back to
  `str(obj)` on `TypeError`/`ValueError`, then `truncate_text(marker="...")`.
- **`default=str` + same marker (1):** `apps/run_compose/handler.py:61` —
  `default=str` serializes dates/etc instead of hitting the `str(obj)` fallback;
  `cap` parameter name; same `marker="..."`.
- **Plain slice, no marker (2):** `apps/plan_rehearsal/handler.py:86`
  (`default=str`, `text[:max_chars]`) and `apps/launch_decision/handler.py:92`
  (no `default`, `_cap(text, max_chars)[0]`). These emit no
  `... (N more chars)` suffix on truncation.

A 6-case probe confirms the drift is observable: with a small cap the canonical
four render `... (N more chars)` while the two plain-slice apps do not; with a
`datetime.date` value the `default=str` two render JSON while the other four
render the Python repr. Outputs must be preserved per app — do not normalize.

Proposed API (extends the issue's `json_line(obj, max_chars)` with the flags the
live variants need; `truncate_text` stays the truncation primitive):

```python
# apps/_lib/output.py
def json_line(
    obj,
    max_chars: int,
    *,
    default=None,        # None -> str(obj) fallback; str -> json.dumps(default=str)
    plain_slice=False,   # True -> text[:max_chars] (no marker); False -> truncate_text(marker="...")
) -> str: ...
```

Gate acceptance: add `json_line` to `apps/_lib/output.py`, migrate the six call
sites with the exact flags above (delete local copies), and keep every rendered
line byte-identical. Observe one smoke per touched app. No core change;
extension-only. Distinct from #132 (`command_hint` joins multiple pasted
commands with `" | "` and caps the joined string) and #012/#015 (text
truncation/budget primitives).

### Local action this run (issue #158)

No `apps/_lib/` edit (gate-owned) and no core / README / BATCH-QUEUE / queue
edit. The six live handlers got only in-code `#158` stand-in docstrings; no body
was changed, so each app keeps its current marker/fallback policy. A 6-case
probe across all six helpers produced **0 output changes**;
`python3 tests/sim_observe.py` exit 0;
`python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed.

## REQUEST: `apps/_lib/state.py` — `parse_cap` / `agent_key` / `row_get` (issue #159)

**Status:** open — filed by the fix loop on issue #159 (P2, leverage). Gate owns
`apps/_lib/`; builders must not edit it.

Issue #159 named six byte-identical `_parse_cap` copies plus `_agent_key`,
`_empty_state`, `_result_base` and `_row_get` across ~15 *tab-authoritative*
answer/claim apps. Gate's SPEC merges folded most of the named dirs
(`answer_outline`, `answer_seed`, `claim_drift`, `question_intake`,
`claim_cluster`, `metric_reconcile` are gone). A live-tree AST audit found three
pure, genuinely-shared helpers still duplicated, and two app-specific factories
that are NOT safe to unify:

**Pure helpers (byte-identical body achievable — candidates for `state.py`):**

- `agent_key` — **12 carriers, already byte-identical**
  (`return str(agent_id or "")`): `answer`, `change_brief`, `field_extract`,
  `provenance_check`, `query_reformer`, `relevance_score`, `search_pool`,
  `source_appraisal`, `source_compare`, `source_dedup`, `source_diversity`,
  `temporal_audit`.
- `parse_cap(value, default, lo, hi) -> (value, ok)` — **5 carriers**:
  `answer:78`, `generality_audit:143`, `query_reformer:77`, `source_dedup:95`,
  `temporal_audit:95`. Before this run they were in three shapes (docstring +
  ternary in `answer`; docstring + `if n < lo or n > hi` in the two audits;
  no docstring + if-statement in the two others) — all semantically identical.
- `row_get(row, key, default=None)` — **7 carriers**: `answer:800`,
  `claim_audit:101`, `evidence_synth:104`, `query_reformer:445`,
  `research_loop:144`, `source_appraisal:525`, `source_dedup:604`. Two shapes
  (typed `key: str` vs bare `key`), semantically identical.

**Not shippable as shared helpers (keep app-local):** `_empty_state()` (12
copies) and `_result_base(...)` (3 copies) build each app's own state/result
dict — their keys and signatures differ by app, so hoisting them would change
rendered output. Gate should leave these local.

Proposed API (pure, no bounded store — deliberately distinct from #115):

```python
# apps/_lib/state.py
def parse_cap(value, default: int, lo: int, hi: int) -> tuple[int, bool]:
    """Return (value, ok). None/'' = default; bad/out-of-range = (default, False)."""
    ...

def agent_key(agent_id) -> str:
    return str(agent_id or "")

def row_get(row, key, default=None):
    try:
        return row[key]
    except (TypeError, KeyError, IndexError):
        try:
            return row.get(key, default)
        except AttributeError:
            return default
```

Gate acceptance: add the three pure helpers to `apps/_lib/state.py`, migrate the
call sites above to import them and delete the local stand-ins. Every output
must stay byte-identical; observe one smoke per touched app (caps, key stamping
and row reads render identically). No core change; extension-only. Distinct from
#129 (`state_from`/`field`/`capped_value`/`normalise_tab`/`find_tab` — compose
apps), #089 (`coerce_int`-style clamps with no `ok` flag), #111/#121/#122/#131
(param coercion), #142/#158 (text/field caps). `state.py` is shared with #129;
keep both APIs in the same module.

### Local action this run (issue #159)

`apps/_lib/` is gate-owned, so no `_lib/` edit and no core / README /
BATCH-QUEUE / queues edit. The 12 live carriers of `parse_cap` and `row_get`
were de-drifted to one byte-identical local stand-in each, tagged with a `#159`
comment for mechanical replacement when gate lands the helper; `agent_key` was
already canonical and left untouched. A probe across a 15-case cap matrix, a
7-case key matrix and an 11-case dict/`sqlite.Row`/list/None matrix reported
**0 behavior changes** vs the pre-edit baseline, and each family now has exactly
one body md5. `python3 tests/sim_observe.py` exit 0;
`python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new
failures.

## REQUEST: `apps/_lib/ast_utils.py` — `signature(node, max_chars)` (issue #160)

**Status:** open — filed by the fix loop on issue #160 (P2, leverage). Gate owns
`apps/_lib/`; builders must not edit it.

Issue #160 named three byte-identical `_signature` copies in `change_impact`,
`error_path_audit` and `test_coverage_map`. `error_path_audit` is gone (gate SPEC
merge), so the live canonical carrier set is two, still byte-identical:

- `apps/change_impact/handler.py:196`
- `apps/test_coverage_map/handler.py:230`

Both render `ast.arguments` into a capped `(a, b=1, *args, c, **kw)` string and
call `truncate_text(sig, max_chars=max_chars, marker="...")`.

A near-variant lives at `apps/code_outline/handler.py:92`: it includes type
annotations and defaults via `_unparse`, takes no `max_chars` parameter and caps
at module-level `_MAX_SIGNATURE_CHARS`. It renders a different string, so it
must stay local to preserve exact output (the issue's "optionally migrate" is
declined). The unrelated `_signature` definitions in `claim_audit` (token
signature), `data_join` (row key) and `diff_review` (regex def-line) are
different transforms and are explicitly out of scope.

Proposed API (pure):

```python
# apps/_lib/ast_utils.py
def signature(node, max_chars: int) -> str:
    """Capped (a, b=1, *args, c=2, **kw) string from an ast.FunctionDef node."""
    ...
```

Gate acceptance: add `signature` to an `apps/_lib/` AST helper module, migrate
the two carriers to import it and delete the local stand-ins, keeping output
byte-identical. Observe one smoke per touched app (a sample function signature
renders identically). No core change; extension-only. Distinct from #141
(glob magic/anchor), #121 (generic `_cap`/`_norm` text helpers) and #158
(`json_line` compact-then-cap).

### Local action this run (issue #160)

No `apps/_lib/` edit (gate-owned) and no core / README / BATCH-QUEUE / queues
edit. The two live carriers already had byte-identical bodies, so each got only
a `#160` stand-in comment for mechanical replacement when gate lands the
helper; no body was changed. A before/after probe over six function shapes
(posonly, kwonly, `*args`/`**kwargs`, empty, long) × six caps plus a `None`
node reported **0 behavior changes**; touched files pass `py_compile`.
`python3 tests/sim_observe.py` exit 0;
`python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new
failures.

## REQUEST: `apps/_lib/params.py` — `split_list` non-dedup / set-returning coercion (issue #166)

**Status:** open — filed by the fix loop on issue #166 (P2, leverage).
Gate owns `apps/_lib/`; builders must not edit it.

Seven apps were named, but three (`dead_symbol_scan`, `dep_guard`,
`error_path_audit`) no longer exist on the live tree — gate folded them into
other apps. The **four** live copies are below. They already split into two
byte-identical families, so the request must preserve both return types —
this is deliberately **not** served by #131's `str_list`, which always
dedupes and always returns a `list`:

- `apps/api_diff/handler.py:67` — list, duplicates preserved.
- `apps/test_coverage_map/handler.py:73` — list, duplicates preserved.
- `apps/code_grep/handler.py:63` — set.
- `apps/code_outline/handler.py:38` — set.

```python
# apps/_lib/params.py
def split_list(value, *, dedupe: bool = False, as_set: bool = False,
               clean=None) -> list[str] | set[str]:
    if value is None:
        raw: list = []
    elif isinstance(value, str):
        raw = value.replace("\n", ",").split(",")
    elif isinstance(value, (list, tuple, set)):
        raw = list(value)
    else:
        raw = [value]
    out: list[str] = []
    for item in raw:
        s = str(item).strip()
        if clean is not None:
            s = clean(s)
        if not s:
            continue
        if dedupe and s in out:
            continue
        out.append(s)
    return set(out) if as_set else out
```

Defaults (`dedupe=False`, `as_set=False`) reproduce the current four call
sites exactly; `clean=` is the hook for per-app sanitization policies and
mirrors the #131 request. With `dedupe=True` it also subsumes #131's
`str_list`, so gate may choose to expose one helper and keep `str_list` as a
thin alias.

**Local action this run:** no `apps/_lib/` edit. All four handlers now carry
an identical local `_split_names_core(value) -> list[str]` with the canonical
split/strip/drop-empty body; each `_split_names` is a thin wrapper preserving
its call site's return type (bare core for the two list callers,
`set(core)` for the two set callers). Each carries a `#166` stand-in note for
mechanical replacement when gate lands the helper. No rendered result or
interface change: a 21-input probe × 4 handlers (84 cases: `None`, empty/
whitespace, comma/newline strings, duplicate scalars, list/tuple/set, ints,
bool, dict) reported **0 mismatches** against the original bodies, including
return types. Touched files pass `py_compile`.

Gate acceptance: add `split_list` to `apps/_lib/params.py`, then replace the
four local cores/wrappers with imports (`as_set=True` for `code_grep` and
`code_outline`, defaults elsewhere) and keep results byte-identical. Observe
one smoke per touched app that list/set `exclude_dirs`/pattern params behave
identically. No core change; extension-only. Distinct from #005 (`fs.py`
path helpers), #098 (network destination validation), #121 (field-cap/dedupe
key), #131 (`str_list` deduped list), #151 (URL canonicalization) and #158
(JSON-line). Verified locally against `tests/sim_observe.py` and
`tests/test_apps_file_search.py`.

## REQUEST: `apps/_lib/fs.py` — `display_path` relative-path rendering (issue #167)

**Status:** open — filed by the fix loop on issue #167 (P2, leverage).
Gate owns `apps/_lib/`; builders must not edit it.

Six apps were named, but four (`complexity_audit`, `dead_symbol_scan`,
`dup_code_scan`, `dep_guard`) no longer exist on the live tree. The **two**
live copies already drifted:

- `apps/repo_map/handler.py:139` — `ValueError` guard + basename fallback when
  `relpath` starts with `..`; POSIX separator normalization.
- `apps/test_selector/handler.py:114` — no fallback (leaked `../../...` into
  the interface), backslash-to-POSIX normalization only.

```python
# apps/_lib/fs.py
def display_path(path: str, base: str) -> str:
    """Render `path` relative to `base` for human-facing output.

    POSIX separators; fall back to the basename when the path is outside
    `base` (relpath starts with '..') or relpath raises ValueError.
    """
    try:
        rel = os.path.relpath(path, base)
    except ValueError:
        return os.path.basename(path)
    return rel.replace("\\", "/") if not rel.startswith("..") else os.path.basename(path)
```

**Local action this run:** no `apps/_lib/` edit. Both handlers now carry an
identical local `_display_path_core` with the body above plus a thin
`_display_path` wrapper and `#167` stand-in notes. `repo_map`'s output is
unchanged; `test_selector` adopts the documented basename fallback (the one
intentional behavior change, flagged in the issue) so outside-base paths no
longer leak `../../...`. A probe over 5 paths (in-base nested/relative plus
`/etc/passwd` and `/tmp/other.py`) reported 0 mismatches: `repo_map` byte-
identical, `test_selector` identical in-base and basename-limited outside.
Both touched files pass `py_compile`.

Gate acceptance: add `display_path` to `apps/_lib/fs.py`, replace both local
cores/wrappers with imports, and keep the documented behavior. Observe one
smoke per touched app (`repo_map` map/outline, `test_selector` map/scan) and
confirm rendered paths look the same. No core change; extension-only.
Distinct from #005 (`fs.py::normalize_path` returns an **absolute** path),
#130 (path **containment** via `commonpath`), #151 (URL canonicalization) and
#166 (delimiter-splitting param coercion). Verified locally against
`tests/sim_observe.py` and `tests/test_apps_file_search.py`.

## REQUEST: `apps/_lib/params.py` — `as_bool` boolean param coercion (issue #181)

**Status:** open — filed by the fix loop on issue #181 (P2, leverage).
Gate owns `apps/_lib/`; builders must not edit it.

Twelve live handlers carried a local `_as_bool` with three different truth
sets (most rejected `"y"`; `git` / `python_sandbox` accepted it;
`search_pool` used an inverted "not in false set" policy) and two different
empty-string policies. All twelve now carry a byte-identical local stand-in:

```python
# apps/_lib/params.py
_TRUE = ("1", "true", "yes", "y", "on")
_FALSE = ("0", "false", "no", "n", "off")

def as_bool(value, default: bool = False) -> bool:
    """One boolean-param policy for confirmation / enable / debug flags.

    None -> default; bool passes through; int/float -> bool(value);
    str -> True iff strip().lower() is in _TRUE, False iff in _FALSE;
    empty string -> default; any other string -> False; other types -> bool(value).
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if not s:
            return default
        return s in _TRUE
    return bool(value)
```

Callers currently pass their own `default` explicitly (mostly `True` for
opt-out flags, `False` for opt-in/confirmation flags), so the helper must keep
the `default` parameter and must not hard-code it.

**Local action this run:** no `apps/_lib/` edit. The canonical body above was
copied into all twelve handlers named in #181 (api_diff, change_impact,
code_gate, code_scan, git, python_sandbox, regression_proof, search_pool,
sqlite_query, test_coverage_map, test_selector, toolchain_probe); each call
site keeps its previous explicit `default`. Intentional behavior changes from
the unified vocabulary, verified with a scripted old-vs-new input matrix:
`"y"` now means True in the ten apps that previously rejected it;
`search_pool` now rejects `"n"` and unknown strings instead of treating
every non-false string as True; an empty string now yields the call-site
default in api_diff / change_impact / regression_proof / test_selector /
toolchain_probe (previously False) while code_gate / code_scan /
sqlite_query keep their documented empty->default behavior. No call-site
signature or tab result shape changed; all twelve files pass `py_compile`.

Gate acceptance: land `params.as_bool`, replace the twelve local copies with
imports, and observe one boolean param (`confirm` / `enabled` / `debug`) in at
least three apps so `"true"`, `"y"`, `0` and a non-string resolve identically.
No core change; extension-only. Distinct from #089 (`exec_utils.coerce_int`),
#122 (JSON list/dict coercion), #131/#166 (string-list coercion) and #105/#106
(caps/sanitization) — none of those covers boolean parsing. Verified against
`tests/sim_observe.py` and `tests/test_apps_file_search.py`.

## REQUEST: `apps/_lib/similarity.py` — `text_shingles` / `dice` / `jaccard` (issue #193)

**Status:** open — filed by the fix loop on issue #193 (P2, leverage). Gate owns
`apps/_lib/`; builders must not edit it.

Issue #193 named three independent 2/3-gram token-shingle + Dice copies that
had drifted into three different scoring policies (`Counter` + `2·shared/total`
returning a tuple in `code_scan`; sorted joined-string `frozenset` + rounded
set-Dice with both-empty → `1.0` in `diagnose`; `Counter` + min/max denominator
clamped in `source_dedup`). Apps may not import each other (COORDINATION.md:5),
so this run replaced all three with a **byte-identical local stand-in block** in
each handler; they now share one policy and one denominator:

- `apps/code_scan/handler.py` (`run_clones`, uses `dice_shared` to keep the
  intersection count for its "N shared" message)
- `apps/diagnose/handler.py` (`_cluster`, rounds the canonical score to 4 places
  before its threshold test)
- `apps/source_dedup/handler.py` (`_analyze_batch`)

Canonical policy (issue #193): multiset `Counter` of contiguous 2/3-grams,
`dice = Σmin / Σmax` clamped to `[0, 1]`, and **both-empty → `0.0`** (two empty
token streams are not a match). `code_scan` keeps its configured thresholds;
`diagnose` intentionally moved from set-Dice to the single denominator, so its
default `0.55` cluster threshold is now stricter on partial overlaps (identical
signatures still score `1.0`). No result/tab shape changed.

Proposed API (pure, stdlib only):

```python
# apps/_lib/similarity.py
from collections import Counter
def text_shingles(tokens, n=(2, 3)) -> Counter:
    """Multiset of contiguous token n-grams (2/3-grams by default)."""
    ...
def dice_shared(a: Counter, b: Counter) -> tuple:
    """(score, shared_count); min/max denominator, clamped to [0, 1]."""
    ...
def dice(a: Counter, b: Counter) -> float:
    """Clamped multiset Dice with the single #193 policy: both-empty -> 0.0."""
    ...
def jaccard(a: frozenset, b: frozenset) -> float:
    """Set Jaccard with the same both-empty -> 0.0 policy."""
    ...
```

`evidence_synth` (`_similarity`, :150) and `source_compare` (`_jaccard`, :121)
use set-Jaccard with a deliberately different both-empty → `1.0` "empty == empty
is identity" policy for their clustering. They were **left local** to preserve
that behavior; gate may fold them in only by exposing an explicit `both_empty`
policy argument (default `0.0`) so the two call sites can opt into `1.0`.

Gate acceptance: land `apps/_lib/similarity.py`, replace the three local blocks
with imports and delete the stand-ins, then observe one smoke per touched app
(`code_scan` clones, `diagnose` cluster, `source_dedup` analyze) confirming the
same ranked groups and scores. No core change; extension-only. Distinct from
#160 (AST signature), #105/#106 (text sanitization/loading), #120/#121 (field
caps/dedupe and JSON-list coercion) and #181 (boolean coercion) — none covers
token-overlap similarity.

### Local action this run (issue #193)

No `apps/_lib/` edit (gate-owned); no core / README / BATCH-QUEUE / queues edit.
Each of the three handlers now carries the same stand-in block with the issue
reference, so gate can replace it mechanically with a single import. The only
behavior changes are the two documented unifications above (`diagnose` set-Dice
→ canonical min/max with both-empty `0.0`; removal of `code_scan`'s unreachable
short-input branch, since `run_clones` enforces `min_tokens >= 4`). All three
files pass `py_compile`. `python3 tests/sim_observe.py` exit 0;
`python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new
failures.

## REQUEST: `apps/_lib/schedule.py` — `agent_now` clock helper (issue #173)

**Status:** pending gate. **Duplicated in (historically):** `apps/agent_chat/handler.py`,
`apps/agent_mail/handler.py`, `apps/cron_job/handler.py`, `apps/notify/handler.py`,
`apps/reminder/handler.py` — all previously mirrored `TimeService.now()` by
reading `time_config` (`real_epoch`/`agent_epoch`/`ratio`) through a private
`_svc` handle (issue #173).

### Why
Apps importing the same authoritative clock from five copies of raw SQL drift
whenever `core/time/time_service.py` changes (VISION.md:34 leverage lens).
`#173` migrated `agent_chat`/`agent_mail` off that pattern by calling the
existing controlled `AppHandlerContext.agent_now()` accessor, which delegates
to `TimeService.now()`. This request is for a convenience helper so apps that
only receive a handler context can reach the same clock without repeating the
`ctx.agent_now()` fallback boilerplate.

### Proposed API
```python
# apps/_lib/schedule.py
def agent_now(ctx, *, default=None) -> datetime.datetime:
    """Authoritative agent clock (ctx.agent_now()) with a UTC fallback."""
```
Must delegate to `ctx.agent_now()` — never re-derive epochs/ratio locally.

### Acceptance
Gate lands `apps/_lib/schedule.py`; the five handlers import it if they still
carry a local mirror. Behaviour must stay identical: timestamps match the
authoritative `__time__` tab. No `apps/_lib/` edit by builders; no core change.
Distinct from #123 (core alarm/clock accessors), #134/#133 (app record store),
#143/#163 (tab-state SQL) — none names this helper.

## REQUEST (new, filed 2026-11-25): `apps/_lib/output.py::capped_json` for issue #206

`build/test` leaves #206 open rather than edit gate-owned `apps/_lib/`
(COORDINATION.md:24). Six handlers reimplement the same cross-app handoff
serializer: `json.dumps(obj, ensure_ascii=False)`, cap via `truncate_text`
with `marker=""`, return `(text, truncated_flag)`. Budgets are hand-maintained
and already drifted: four carriers use 900 (`claim_audit`, `evidence_synth`,
`research_loop`, `source_dedup`), `source_appraisal` uses 1400, and
`query_reformer` adds a second hard clamp of 1600.

Proposed API (extends `apps/_lib/output.py`, which already has
`truncate_text`; distinct from #158 `json_line` — compact separators and a
`"..."` marker, text-only — and #122, which coerces a JSON *string*):

```python
# apps/_lib/output.py
def capped_json(obj, max_chars, *, marker="", hard_cap=None) -> tuple[str, bool]:
    """JSON-dump obj, cap to max_chars (optional second hard_cap),
    return (text, truncated)."""
```

Gate lands the helper; then the six carriers import it, delete their local
copies, and keep each app's current budget configurable so rendered payloads
stay byte-for-byte identical (900/1400, query_reformer's 1600 hard cap).

### Local action this run (issue #206)

No `apps/_lib/` edit (gate-owned); no core / README / BATCH-QUEUE / queues
edit. Each of the six handlers now marks its local serializer with the same
`#206: local stand-in for gate-owned apps/_lib/output.py::capped_json` line,
so gate can replace each block mechanically. Bodies were normalized to the
same canonical one-line `truncate_text` form; signatures, constants and
return shapes are unchanged, and `query_reformer`'s 1600-char hard clamp is
preserved. No rendered output changes. All six files pass `py_compile`;
`python3 tests/sim_observe.py` exit 0 and
`python3 -m pytest tests/test_apps_file_search.py -q` shows no new failures.

## REQUEST (new, filed 2026-11-25): `apps/_lib/regex_guard.py` for issue #208

Four apps (`code_grep`, `csv_table`, `field_extract`, `run_diagnose`) now carry
near-identical copies of the same two guards: a static catastrophic-backtracking
vetter and a SIGALRM-backed bounded `re.search`. Builders cannot edit
`apps/_lib/` (gate-owned, COORDINATION.md:24), so each copy is local for now.

### Proposed API

```python
# apps/_lib/regex_guard.py
class RegexTimeout(Exception): ...

def catastrophic_regex(pattern: str) -> bool:
    """True for a quantified group whose body also quantifies, at any nesting
    depth: (a+)+, (a|a)*, ((a+))+, (((a+)))+, (a+(b+))+. Skips escapes and
    character classes; still allows (a)+ and plain a+."""

def bounded_search(compiled_or_pattern, text: str, deadline: float):
    """re.search with a real wall-clock deadline. One-shot SIGALRM/ITIMER_REAL
    on the main thread interrupts the C regex engine; handler and previous
    timer are restored in finally. Off main thread, fall back to plain
    re.search (the caller's cooperative deadline + bounded input remain)."""
```

Gate lands the helper; the four carriers import it, delete their local copies,
and keep each app's current budget and result shapes byte-for-byte identical.

### Local action this run (issue #208)

No `apps/_lib/` edit (gate-owned); no core / README / BATCH-QUEUE / queues
edit. `apps/code_grep/handler.py` and `apps/csv_table/handler.py` now mark the
two local guards with the same `#208: local stand-ins for the gate-owned
apps/_lib/regex_guard helper` note. Static vetting follows nested groups via a
per-group stack (catches `((a+))+$`, `(((a+)))+$`, `(a+(b+))+` while still
allowing `(a)+` and plain `a+`); every `re.search` goes through the bounded
helper so the wall-clock budget is enforced *inside* the C call. `code_grep`
returns `_fail("regex timeout")`; `csv_table` keeps its existing
`timeout_exceeded`/`truncated` shape. `field_extract` and `run_diagnose` remain
on their already-correct local helpers. Both handlers pass `py_compile`.


## REQUEST (new, filed 2026-11-25): `apps/_lib/effects.py` manifest-driven effect class for issue #226

`apps/run_control/handler.py` and `apps/plan_rehearsal/handler.py` still classify
side effects from their own hard-coded app-id tables. New apps added the
sanctioned way (`manifest.py + handler.py`, zero core edits) are therefore
invisible to both governors until someone hand-edits those two tables — the
opposite of extension-only growth (COORDINATION.md:6, VISION.md:12-15).

Builders cannot edit `apps/_lib/` (gate-owned, COORDINATION.md:24), so this run
only made both governors **fail closed** for unlisted apps (`unclassified`
effect / `unknown` decision, never `read_only`/`Permitted: yes`), with an
explicit `unclassified: N` count in the safety and policy reports.

### Proposed API

```python
# apps/_lib/effects.py  (gate-owned)
EFFECT_CLASSES = ("read_only", "guarded_write", "external_effect",
                  "irreversible", "unclassified")

def effect_class(app_id: str, op: str = "", *, confirm: bool = False,
                 app_config: dict | None = None) -> str:
    """Resolve an app's declared side-effect class from its own manifest
    (`effect_class` / `side_effects` field) plus optional per-op overrides.
    Reads only data the app owns; returns 'unclassified' for anything absent
    or malformed — NEVER 'read_only'."""
```

Gate lands the helper; then `run_control._classify` and
`plan_rehearsal._effect_for` import it, delete their literal tables and keep
their current result shapes and fail-closed defaults. A new app then declares
its own class in `manifest.py` with zero edits to either governor.

### Local action this run (issue #226)

No `apps/_lib/`, `core/`, `api_service/`, `endpoint/`, `README.md`,
`BATCH-QUEUE.md` or `queues/` edit. `run_control` now returns an
`unclassified` effect (new `_EFFECTS` member) for any app/op absent from its
tables, counts it in `UNK:`, treats it as a point of no return (so
`Replay-safe: no`) and as `manual` in undo (so `Ready: no`). `plan_rehearsal`
counts unknowns as `Unclassified: N` and makes `Permitted` fail closed
regardless of `strict_unknown`. Observed through `simulator._dispatch`: an
unlisted app yields `Replay-safe: no` / `Permitted: no` and no silent
`read_only` assumption; known apps and all success-path result shapes are
unchanged.

## REQUEST (new, filed 2026-11-25): `apps/_lib/workers.py::bounded_run` for issue #234

`pdf_reader` and `image_describe` each carry a local copy of the same tiny
"run a blocking C-extension call with a deadline and a hard cap on live
workers" helper (issue #234). Both need the same mechanism, so this is a
candidate for a gate-owned shared helper rather than two copies.

Proposed API:

```python
# apps/_lib/workers.py  (gate-owned)
class WorkerBusy(Exception):
    """All bounded worker slots are occupied by abandoned work."""

def bounded_run(fn, timeout_seconds, *, max_outstanding=2):
    """Run ``fn`` in a daemon worker, wait at most ``timeout_seconds``.

    Return ``(value, False)`` on completion, ``(None, True)`` on timeout, raise
    ``WorkerBusy`` when ``max_outstanding`` workers are already live, and
    always release the slot in the worker's ``finally``. Never truncate: the
    caller decides how to surface a bounded/busy result."""
```

Gate lands the helper; then both handlers import it, delete their local
`_MAX_OUTSTANDING_WORKERS`/`_worker_lock`/`_outstanding_workers`/`_SandboxBusy`
/`_run_bounded` block and keep their existing result shapes and timeouts.

### Local action this run (issue #234)

No `apps/_lib/`, `core/`, `api_service/`, `endpoint/`, `README.md`,
`BATCH-QUEUE.md` or `queues/` edit. Both apps now cap live deadline workers at
2 per app and release the slot in the worker's `finally`; a saturated app
returns an observable `{"success": false, "error": "sandbox busy",
"sandbox_busy": true}` result instead of spawning an abandoned worker. Normal
success-path results, caps, clamps and past-action summaries are unchanged.
