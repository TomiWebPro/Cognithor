# [P2] commit_message types new test/config changes as feat instead of test/chore

- Status: done
- Area: vision
- Found: 2026-11-26 by cognithor-app-audit-b (app-usefulness audit)
- App/core paths:
  - `apps/commit_message/handler.py:229-243` — `_infer_type()` checks `added_symbols or add_verbs` → `feat` before the `test`/`ci`/`config` path checks
  - `apps/commit_message/manifest.py:4-9` — description promises "infer a conventional-commit type and scope"
  - `tests/test_apps_commit_message.py:17-26,45-51` — the only type assertion is `fix:`; no test covers a `tests/` path

## Problem

A test-only or config-only diff that adds a symbol is labelled `feat`, not the
conventional-commit type the app advertises. Measured on this checkout:

```
$ execute_commit_message({"text": "diff --git a/tests/test_lib.py ... +def test_lib_behavior()..."})
type = feat      scope = tests
message = 'feat(tests): add test_lib_behavior\n\n+2/-0 tests/test_lib.py'

$ execute_commit_message({"text": "diff --git a/Makefile ... +def helper():"})
type = feat      # expected chore
```

`_RE_SYMBOL` (`handler.py:35`) matches the added `def`, and the `feat` branch at
`:235-236` returns before `_RE_TEST` (`:237-238`) or `_RE_CONFIG` (`:241-242`)
is consulted. The `docs` check at `:233-234` already runs first, so the
ordering is inconsistent: docs paths keep their type, test/config paths lose
theirs whenever a function/comment matches `_RE_ADD_VERB` or `_RE_SYMBOL`.

The wrong type lands in `type`, in the `type(scope): subject` header, and in
`message` — the exact string the agent pastes into `git commit`. A changelog
built from these messages silently classifies test additions as features.
`type_hint` works around it, but only if the model notices the misinference and
knows to override it.

## Why it matters (vision link)

`VISION.md:12-15` makes `manifest.py + handler.py` the whole app contract: the
description promises type inference, so a systematically wrong type is a broken
capability, not a cosmetic difference. The artifact is pasted into an external
system (git history/changelog), where there is no tab to correct it later, and
`VISION.md:22-23` requires the human in the simulator to see the same (wrong)
result.

## Suggested fix

In `apps/commit_message/handler.py:229-243`, reorder `_infer_type()` so
path-derived types are decided before the symbol/verb `feat` fallback:

1. keep `type_hint` override first (`:230-232`) and `docs` second (`:233-234`);
2. move the `_RE_TEST` branch (`:237-238`) above the `added_symbols or add_verbs`
   branch;
3. move the `_RE_CI` and `_RE_CONFIG` branches (`:239-242`) above it as well;
4. leave `added_symbols or add_verbs → feat` (`:235-236`) and the final `fix`
   (`:243`) as fallbacks.

Add a regression case to `tests/test_apps_commit_message.py` asserting `type ==
"test"` for a `tests/test_lib.py` diff that adds a `def test_*`, and `type ==
"chore"` for a `Makefile` diff that adds a symbol. App-shaped change, no core
edit, no interface text added.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

