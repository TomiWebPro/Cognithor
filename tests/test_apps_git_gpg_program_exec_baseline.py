"""The git config gate covers the gpg signing key family (#249).

agent.md Testing rule 2 asks for one essential smoke per area, not an
exhaustive matrix. COORDINATION.md:11 forbids core/_lib edits for builders, so
this file only *observes* the shipped `apps/git/handler.py` gate and the fixed
`-c` override list the commit sink uses — it never runs a real git command,
never writes a repo config, and never executes a signing program.

Flipped by the #249 fix: the execution-key refusal now matches the final config
segment (`program`, `external`, `textconv`, `clean`, `smudge`, `process`,
`command`, `gpgsign`) plus `gpg.format`, and `_GIT_SAFE_OVERRIDES` pins the
signing family. The control test keeps the observation anchored to the real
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


def test_gpg_exec_keys_are_refused(git_handler) -> None:
    """Fixed (#249): signing keys are refused by the final-segment gate."""
    for key in GPG_EXEC_KEYS:
        assert git_handler._is_exec_config_key(key) is True, key


def test_gpg_exec_keys_have_safe_overrides(git_handler) -> None:
    """Fixed (#249): `_run_git` neutralizes the signing family as well.

    The override strings are fed to `git -c` before every subcommand, including
    `commit`, so `commit.gpgsign` cannot invoke a model-writable program even if
    the refusal gate is bypassed.
    """
    overrides = git_handler._GIT_SAFE_OVERRIDES
    for key in GPG_EXEC_KEYS:
        assert any(o.lower().startswith(key + "=") for o in overrides), key
