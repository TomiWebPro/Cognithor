# Proposal: `dependency_audit` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev and merged to main by gate (2026-11-18); live in `apps/dependency_audit/`. See `proposals/README.md`.

## Purpose (the weakness)

The coding loop can locate, read, edit, test and review first-party source, but
it is blind to the **third-party dependency set** that the code ships with:

1. **No app audits manifest/lockfile hygiene.** `dep_guard` checks structural
   import policy (the extension-only rule) and import cycles only — it has no
   notion of versions, pins, licenses or a lockfile. An unpinned `*`/`latest`
   requirement or a direct `git+`/URL ref passes every existing gate.
2. **First-party scanners stop at the source boundary.** `sast_scan` walks ASTs
   of owned files and `secret_scan` scans text for keys — neither inspects the
   declared dependency list for typosquat-style names, prerelease pins or
   duplicate/aliased versions that resolve differently across environments.
3. **Command discovery is not dependency health.** `toolchain_probe` finds the
   canonical test/lint/build command from configs; it says nothing about
   whether the dependency set is reproducible or license-compatible.
4. **The answer is improvised each turn.** "Is this dependency set safe and
   legal to ship?" is answered by intuition or skipped, and the agent has no
   fixed, inspectable checklist to re-use — so the same manifest is re-read and
   re-judged differently on every turn (VISION.md lens #3).

`dependency_audit` is a deterministic, offline, **advisory** dependency-hygiene
gate. Given a capped `deps_json` list `{name, version?, license?, ecosystem?}`
or raw manifest/lockfile text (`deps_text`: `requirements.txt`, a
`[project.dependencies]` block, or a `package.json` `dependencies` map), it
parses a capped dependency list and applies fixed high-signal heuristics:
unpinned/wildcard versions, missing upper bounds, direct VCS/URL/file refs,
prerelease pins, duplicate normalized names with conflicting versions,
license allow/deny policy, and caller-supplied risky-name/prefix lists. It emits
capped findings with severities, counts, a `clean` flag, and ready-to-paste
`fetch_url`/`web_search` params to **verify** each flagged dependency online,
plus a `change_scorecard` sketch. It never fabricates a CVE or an advisory: the
built-in table is narrow and honest, and the real verification is handed to the
existing network apps. `op=audit` scores supplied data, `op=set` stores a
manifest in tab state, `op=run` re-scores stored data, `list`/`clear` manage it.

Stdlib `json`/`re`, tab-state, no network/file/shell I/O, no execution — the
agent supplies manifest text via `read_from_file` or inline and this app only
parses and classifies.
Distinct from `dep_guard` (import policy/cycles, no versions), `sast_scan`
(first-party source security), `secret_scan` (credential strings),
`toolchain_probe` (command discovery) and `change_scorecard` (aggregates
finished gate flags).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "dependency_audit",
    "name": "Dependency Audit",
    "description": (
        "Deterministic offline advisory dependency-hygiene gate for the coding "
        "loop: parse a capped manifest/lockfile or deps list, flag unpinned/"
        "wildcard versions, direct VCS/URL refs, prereleases, duplicate versions, "
        "license-policy violations and caller-supplied risky names, emit capped "
        "severity findings, counts, a clean flag and ready-to-paste fetch_url / "
        "web_search verification + change_scorecard params. Never fabricates a "
        "CVE. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📦",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|set|run|list|clear (default audit). audit scores supplied deps; set stores a manifest; run re-scores stored data.", "required": False, "default": "audit", "enum": ["audit", "set", "run", "list", "clear"]},
        {"name": "deps_json", "type": "string", "description": "JSON list of {name,version?,license?,ecosystem?} dependency objects (explicit structured path).", "required": False, "default": "[]"},
        {"name": "deps_text", "type": "string", "description": "Raw requirements.txt / [project.dependencies] / package.json dependencies text for inline parsing.", "required": False, "default": ""},
        {"name": "manifest", "type": "string", "description": "For set: JSON {name?, deps:[...], text?} stored in tab state.", "required": False},
        {"name": "name", "type": "string", "description": "Manifest name for set/run/list/clear (empty = current).", "required": False, "default": ""},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the manifest registry {manifests,current}; wins over tab state when supplied.", "required": False},
        {"name": "ecosystem", "type": "string", "description": "auto|python|node — selects the deps_text parsing table (default auto).", "required": False, "default": "auto", "enum": ["auto", "python", "node"]},
        {"name": "policy_json", "type": "string", "description": "Optional {licenses_allow:[...],licenses_deny:[...],require_pinned:bool,ban_direct_refs:bool}.", "required": False, "default": "{}"},
        {"name": "advisory_json", "type": "string", "description": "Optional {risky_names:[...],risky_prefixes:[...],notes:{name:reason}} caller-supplied advisory list (never fabricated).", "required": False, "default": "{}"},
        {"name": "max_deps", "type": "integer", "description": "Max dependencies parsed (1-120, default 60).", "required": False, "default": 60},
        {"name": "max_findings", "type": "integer", "description": "Max finding rows emitted (1-60, default 30).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per name/version/reason/hint char cap (1-500, default 200).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (findings are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "manifest_name", "type": "string", "description": "Manifest scored (or empty for inline audit).", "required": False},
        {"name": "dep_count", "type": "integer", "description": "Dependencies parsed.", "required": False},
        {"name": "finding_count", "type": "integer", "description": "Findings emitted.", "required": False},
        {"name": "high", "type": "integer", "description": "High-severity findings.", "required": False},
        {"name": "medium", "type": "integer", "description": "Medium-severity findings.", "required": False},
        {"name": "low", "type": "integer", "description": "Low-severity findings.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no findings were produced.", "required": True},
        {"name": "findings", "type": "list", "description": "Capped [{name,version,issue,severity,reason,verify_hint}] rows, high severity first (tie: name).", "required": False},
        {"name": "unpinned", "type": "list", "description": "Capped names with no/wildcard/upper-bound-less version.", "required": False},
        {"name": "direct_refs", "type": "list", "description": "Capped names whose version is a VCS/URL/file ref.", "required": False},
        {"name": "risky_names", "type": "list", "description": "Capped names matching the caller advisory list (or a narrow built-in typo heuristic).", "required": False},
        {"name": "license_issues", "type": "list", "description": "Capped {name,license,reason} rows violating policy.", "required": False},
        {"name": "verify_hint", "type": "string", "description": "Ready-to-paste fetch_url / web_search params to verify the top finding online.", "required": False},
        {"name": "scorecard_hint", "type": "string", "description": "Ready-to-paste change_scorecard params recording this gate's pass/fail/unknown.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when deps/findings/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty deps, bad ecosystem/caps or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the audit (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped JSON manifest registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "ecosystem", "type": "string", "label": "Ecosystem", "description": "auto|python|node parsing table for deps_text.", "required": False, "default": "auto"},
        {"name": "max_deps", "type": "integer", "label": "Max Deps", "description": "Maximum dependencies parsed (1-120).", "required": False, "default": 60},
        {"name": "max_findings", "type": "integer", "label": "Max Findings", "description": "Maximum finding rows emitted (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per name/version/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `DependencyAuditHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`. No cross-app imports, no core edits, no file/shell/network
  I/O, no execution, no CVE database — it only parses supplied text and emits
  params.
- **State:** stored manifests live in this app's own tab via `_update_tabs`
  (tab-authoritative — no new module global, no #115 instance); `state_json` is
  an explicit seed/transplant for self-tab read-back. `op=clear` resets.
  Harness keys trusted; caps via `ctx.get_app_config` (`_app_config_from`) with
  in-action fallback.
- **Parsing (deterministic):** `deps_json` accepts a JSON string or list.
  `deps_text` is parsed with fixed, documented tables: python lines
  `name[extras] op version ; marker` and `[project.dependencies]` entries; node
  `"name": "version"` pairs inside a `dependencies` map (comments/whitespace
  stripped, capped lines). `ecosystem=auto` picks the table with more matches.
  Names are normalized (lowercase, `-`/`_` unified) for duplicate detection.
  All loops are bounded by `max_deps`.
- **Checks (fixed, advisory):** per dep — `version` missing, `*` / `latest` /
  bare `>=`/`~=` with no upper bound → unpinned (high when `require_pinned`,
  else medium); value starting `git+`/`http(s)://`/`file:` → direct_ref (high
  when `ban_direct_refs`, else medium); prerelease markers `aN`/`bN`/`rcN`/
  `dev` → low; name matching `advisory_json.risky_names`/`risky_prefixes` (or a
  narrow built-in digit/char-substitution heuristic) → high with the supplied
  note; normalized-name collisions with differing versions → medium;
  `license` in `licenses_deny` or not in `licenses_allow` (when supplied) →
  high. Findings are capped, sorted by severity then name. No advisory is
  invented: the built-in table only flags *hygiene patterns*, never a specific
  CVE or compromise claim.
- **Handoffs:** `verify_hint` = `fetch_url`/`web_search` params for the top
  finding's canonical advisory page (e.g. a `web_search` query "<name> <version>
  advisory") — capped and clearly a *verification request*, not a verdict;
  `scorecard_hint` = `change_scorecard` params recording
  `pass=clean, blockers=<high findings>`. A clean run emits a short
  "no hygiene findings; verify versions online" confirmation and no verify hint.
- **generate_interface:** `interface.build_interface` — header
  `[dependency_audit] (label)`, line `Deps: <n>  Findings: <f>  High: <h>  Med: <m>  Low: <l>  Clean: <bool>`,
  capped `<severity> <name> <version> — <issue> (<reason>)` rows and a capped
  `Next:` line via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"deps_text":"..."} or {"deps_json":[{...}]}`.
- **get_action_summary:** `dependency_audit: <op> -> deps=<n> findings=<f> high=<h> clean=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no execution, no secrets, no fabricated advisories;
  bounded deps/findings/rows/chars; never mutates or runs another app. No new
  shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `dependency_audit`,
   `dep_guard`, `read_from_file`, `web_search`, `change_scorecard`.
2. `{"open_app":"dependency_audit","params":{}}` → READ header + "provide
   deps_text or deps_json" hint.
3. `audit` a python requirements text with `requests==2.31.0`, `flask>=2.0`,
   `numpy*`, `git+https://example.com/pkg.git` and `legacy==1.0rc1` → READ
   `dep_count=5`, findings for the wildcard (high/medium), the bare `>=` (no
   upper bound), the direct git ref (high) and the prerelease (low), with
   severities and reasons; `clean=false`.
4. READ `verify_hint`; paste into `web_search` → READ accepted params naming the
   top finding (verification request, not a fabricated CVE). READ
   `scorecard_hint`; paste into `change_scorecard` → READ the recorded gate.
5. `deps_json` with two aliases `foo-bar==1.0` and `foo_bar==2.0` → READ a
   duplicate/alias conflict finding keyed on the normalized name.
6. `policy_json={"licenses_deny":["GPL-3.0"],"require_pinned":true}` with a
   GPL-licensed dep → READ a license finding plus the unpinned findings; with
   `licenses_allow=["MIT","Apache-2.0"]` → READ an extra not-in-allow finding.
7. `advisory_json={"risky_names":["reqeusts"],"notes":{"reqeusts":"typosquat"}}`
   with a `reqeusts` dep → READ a high-severity risky-name finding carrying the
   caller's note (never a fabricated advisory).
8. Node path: `deps_text='{"dependencies":{"left-pad":"^1.0.0","x":"latest"}}'` →
   READ parsed deps and the corresponding findings.
9. Edge/error: malformed `deps_json`/JSON policy, empty deps, bad
   `ecosystem`/caps, unknown op → each READ a clean `success=False`;
   `max_deps=2`, `max_findings=1`, `max_chars=6` → READ `truncated=true`.
10. A clean, fully pinned, license-allowed manifest → READ `finding_count=0`,
    `clean=true` and the "verify online" confirmation. `set` a named manifest →
    READ stored; `run` → READ re-scored; `list` → READ it; `clear` → READ empty.
    `{"list_tabs":true}` → confirm a single dependency-audit tab;
    `{"close_tab":"<id>"}` → close it.

## Owning dept: **dev**

Rationale: it is the missing *dependency review gate* of the coding loop, beside
`dep_guard`, `sast_scan` and `change_scorecard` — offline, deterministic,
tab-state, stdlib, no I/O, no execution, no new shared helper, and it emits
params only. Queue rank: **first in the dev queue** (ahead of the remaining
dev backlog) — dev has a deep locate/edit/test/review stack but no app inspects
the manifest/lockfile, so the code can pass every gate while shipping an
unpinned, contradictory or license-incompatible dependency set; this cheap
advisory checklist makes that visible and hands real verification to `web_search`.
It does not overlap `dep_guard` (import policy), `sast_scan` (first-party source),
`secret_scan` (credentials), `toolchain_probe` (commands) or `change_scorecard`
(aggregate gate flags). Proposed by ideate 2026-11-18.
