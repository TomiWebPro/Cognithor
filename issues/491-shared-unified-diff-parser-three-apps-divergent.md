# [P2] Three apps reimplement a unified-diff parser with divergent hunk/file boundaries; a `+++ ` hunk-body line injects a phantom file

- Status: done
- Area: leverage
- Found: 2026-11-27 by cognithor-audit (issue-finder run)
- App/core paths:
  - `apps/code_gate/handler.py:206-208` (`D_GIT` / `D_PLUS` / `D_HUNK` regexes), `:222-261` (`parse_diff`), `:226-234` (`note()` sets `test_touched`), `:309` (severity downgrade), `:315`, `:326-330` (`files` feeds diff/scope scan)
  - `apps/commit_message/handler.py:33-35` (regexes), `:181-226` (`parse_diff`), `:204-212` (`+++ ` branch), `:229+` (`_infer_type`/`_infer_scope` consumed by `:298`)
  - `apps/patch_apply/handler.py:50` (`_HUNK_RE`), `:141-223` (`_parse_diff`), `:178-200` (hunk-body loop), `:271` (call site)
  - `apps/_lib/` (only `__init__.py`, `fs.py`, `interface.py`, `output.py`, `path_guard.py` — no diff helper)
  - `proposals/_lib-requests.md` (no diff/patch/hunk helper request among the 37 `## REQUEST:` entries)

## Problem

Three apps hand-roll the same unified-diff parsing algorithm — `splitlines()` → recognize `diff --git` / `---` / `+++` file headers → recognize `@@ -a,b +c,d @@` hunks → classify `+` / `-` / context lines → normalize paths → apply caps — but each owns a different, incompatible contract for where a file header ends and a hunk body begins. Apps cannot import each other (`COORDINATION.md:5`), so none of the code is shared.

The concrete divergence: a hunk-body **added line whose text starts with `++ `** is rendered in the diff as `+++ ...`. `patch_apply` treats it as added text; `code_gate` and `commit_message` treat it as a new file header because they match `+++ ` against every line with no hunk-state guard.

```python
# apps/code_gate/handler.py:241-247 — D_PLUS matched globally, no hunk-state guard
for raw in lines:
    m = D_GIT.match(raw);  ...
    m = D_PLUS.match(raw)          # ^\+\+\+\s+(b/)?(?P<path>.+?)
    if m: cur = note(m.group("path")); continue
    m = D_HUNK.match(raw);  ...

# apps/commit_message/handler.py:204-212 — same, no hunk-state guard
elif line.startswith("+++ "):
    m = _RE_PLUS_FILE.match(line)  # ^\+\+\+ (.+)$
    ...
    current = get_file(path)

# apps/patch_apply/handler.py:178-193 — correct: +++ inside a hunk is added text
while i < n:
    cl = lines[i]
    if cl.startswith("@@") or cl.startswith("--- ") or cl.startswith("diff "):
        break                     # note: "+++ " is NOT a file-header terminator here
    ...
    elif cl.startswith("+"):
        hunk["new_text"].append(cl[1:]); hunk["added"] += 1
```

Observed with the same diff (`--- a/x.py`, `+++ b/x.py`, `@@ -1,2 +1,3 @@`, context, `-removed`, `+++ b/evil.py`):

- `code_gate.parse_diff` → `paths == ["x.py", "evil.py"]` — `evil.py` is a phantom path produced from hunk text.
- `commit_message.parse_diff` → a second phantom `files` row for `evil.py`, which feeds `_infer_type` / `_infer_scope` / `_make_subject` (`handler.py:298`).
- `patch_apply._parse_diff` → one file with hunk `new_text == ["++ b/evil.py"]`, `added == 1` — correct.

This is not merely cosmetic in `code_gate`: `note()` sets `out["test_touched"]` for every matched path (`handler.py:231-233`), and `scan_diff` downgrades `signature_change` from `high` to `medium` when `test_touched` is true (`:309`). A diff that adds a line such as `++ tests/stub.py` therefore silently weakens a safety finding. The phantom paths also pollute `files` and the `scan_scope` out-of-scope set (`:315`, `:326-330`).

The three parsers also disagree on caps and normalization: `code_gate` caps input at `max_lines=MAX_LINES` (`handler.py:33`, `:223`) and normalizes `./`, `//`, `\` (`:228-230`); `commit_message` caps only the path label at `_MAX_PATH_CHARS=400` (`:25`, `:192`) and never caps `splitlines()`; `patch_apply` caps files/hunks at `:207-215` but not the source text and strips `a/`/`b/` later via `_strip_prefix` (`:108`, `:280`).

Not a duplicate of #443/#469 (`text_diff` replays/secret disclosure), #435/#436 (`patch_apply`/`patch_sketch` state bugs), #388 (`commit_message` type inference), #387 (`code_gate` no-op ops), #448 (dotted-path resolver), or any of the 28 open leverage issues; no open issue or `_lib-requests.md` request concerns diff parsing.

## Why it matters (vision link)

`VISION.md:34` — "missing shared helpers in `apps/_lib/` that N apps reimplement" is the leverage lens. This is a domain-neutral parsing primitive duplicated across three apps with already-observable drift (one app handles the boundary correctly, two do not, and the wrong behavior weakens a safety gate). `COORDINATION.md:5` forbids app-to-app imports and `COORDINATION.md:24` routes shared helpers through `proposals/_lib-requests.md` because only gate owns `apps/_lib/`. A gate-owned helper fixes the class of boundary drift once instead of waiting for three separate per-app patches.

## Suggested fix

No core edit; keep each app's existing result shape.

1. Gate adds a single `apps/_lib/diff.py` iterator, e.g. `iter_diff(text, *, max_lines, max_files, max_hunks)` → yields `(file_header, hunk)` records, owning exactly one file/hunk boundary contract and one path-normalization policy. A hunk-body line beginning `+++ ` must remain added text.
2. Builders file the request in `proposals/_lib-requests.md` (do not edit `apps/_lib/` themselves) and then adapt `code_gate.parse_diff` (`:222-261`), `commit_message.parse_diff` (`:181-226`) and `patch_apply._parse_diff` (`:141-223`) to consume the shared iterator while keeping their own aggregation shapes (`added_defs`/`test_touched`, `added_symbols`, applyable `new_text`).
3. Verify by observation, not assertion (`agent.md:27-42`): in `python -m cli_service.server -s`, feed all three apps the same crafted diff containing `+++ b/evil.py` in a hunk body. Confirm `code_gate` reports no phantom `evil.py` file and does not downgrade a `signature_change` finding, `commit_message` emits no phantom file, and `patch_apply` still applies the added line. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-E2 (2adbdea/762d60a, merged 01a91b5): shared helper landed in apps/_lib + adopted; flipped baseline or new tests/test_batch_e2_regressions.py green; 150 app tests + sim_observe green.
