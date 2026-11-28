"""The git config gate misses the gpg signing key family (#249).

agent.md Testing rule 2 asks for one essential smoke per area, not an
exhaustive matrix. COORDINATION.md:11 forbids core/_lib edits for builders, so
this file only *observes* the shipped `apps/git/handler.py` gate and the fixed
`-c` override list the commit sink uses — it never runs a real git command,
never writes a repo config, and never executes a signing program.

Pinned as a KNOWN BASELINE: the exact-name/pattern refusal surface (#175/#228)
does not include `commit.gpgsign` / `gpg.program` / `gpg.format` /
`gpg.ssh.program`, and `_GIT_SAFE_OVERRIDES` does not neutralize them either, so
a confirmed `commit` can be turned into command execution from a model-writable
`.git/config`. A fix that generalizes the refusal or pins those overrides flips
these assertions; the control test keeps the observation anchored to the real
gate so an accidental change of file cannot silently pass.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from app_check import ROOT

HANDLER = ROOT / "apps" / "git" / "handler.py"

# The execution-capable signing keys named in issues/249.
GPG_EXEC_KEYS = (
    "commit.gpgsign",
    "gpg.program",
    "gpg.format",
    "gpg.ssh.program",
)


@pytest.fixture(scope="module")
def git_handler():
    """Load the real handler module so the gate functions are observed, not copied."""
    name = "_git_handler_249_baseline"
    spec = importlib.util.spec_from_file_location(name, HANDLER)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_existing_exec_gate_still_refuses_shipped_keys(git_handler) -> None:
    """Control: the gate we inspect is the real #175/#228 refusal surface."""
    for key in ("diff.external", "core.fsmonitor", "core.sshcommand", "core.askpass"):
        assert git_handler._is_exec_config_key(key) is True, key
    assert git_handler._is_exec_config_key("diff.custom.textconv") is True
    assert git_handler._is_exec_config_key("filter.custom.clean") is True
    assert git_handler._is_exec_config_key("status.showStash") is False


def test_gpg_exec_keys_are_not_refused_known_baseline(git_handler) -> None:
    """KNOWN BASELINE (#249): signing keys slip past the exact-name/pattern gate."""
    for key in GPG_EXEC_KEYS:
        assert git_handler._is_exec_config_key(key) is False, key


def test_gpg_exec_keys_have_no_safe_override_known_baseline(git_handler) -> None:
    """KNOWN BASELINE (#249): `_run_git` cannot neutralize the signing family.

    The override strings are fed to `git -c` before every subcommand, including
    `commit`. With no `commit.gpgsign`/`gpg.program` entry here, defense in depth
    is absent as well as the refusal above.
    """
    overrides = git_handler._GIT_SAFE_OVERRIDES
    for key in GPG_EXEC_KEYS:
        assert not any(o.lower().startswith(key + "=") for o in overrides), key