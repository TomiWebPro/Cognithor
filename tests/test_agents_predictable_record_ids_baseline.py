"""Agent, tab and app-record IDs still draw from guessable ``random.choices`` (#487).

Issue #144/#145 converted note and alarm IDs to ``secrets.choice``, but the
three authority/scope identifiers were left behind on Python's Mersenne
Twister, which is predictable from observed outputs:

* ``agents_service/database.py`` — ``generate_agent_id()`` (letters+digits, k=6)
* ``core/app/app_manager.py`` — ``generate_tab_id()`` (lowercase+digits, k=6)
* ``apps_service/database.py`` — ``generate_app_id()`` (lowercase+digits, k=8)

Both are rendered to the model (agent id in every prompt, tab id in every
ephemeral tab's ``close_tab`` affordance) and are the keys for cross-agent
routes such as ``PATCH /tabs/{tab_id}/persist``. KNOWN BASELINE observation
(agent.md rule 1: observe, don't assert wording): pin the shared-MT draws,
the absence of a CSPRNG in the three modules, the fixed #144/#145 precedents
that show the inconsistency, the unchanged id shape, and the reproducibility
of ids from a restored RNG state. No agents_service/core/apps_service edits,
no issue Status flips; switching the three generators to ``secrets.choice``
flips these pins.
"""

from __future__ import annotations

import ast
import random
import re
import string
from pathlib import Path

from agents_service.database import generate_agent_id
from apps_service.database import generate_app_id
from core.app.app_manager import generate_tab_id

from app_check import ROOT

# (relative path, function name, drawn length, alphabet expression)
GENERATORS = {
    "agent": (
        "agents_service/database.py",
        "generate_agent_id",
        6,
        "string.ascii_letters + string.digits",
    ),
    "tab": (
        "core/app/app_manager.py",
        "generate_tab_id",
        6,
        "string.ascii_lowercase + string.digits",
    ),
    "app": (
        "apps_service/database.py",
        "generate_app_id",
        8,
        "string.ascii_lowercase + string.digits",
    ),
}

# The already-fixed class: same idiom, switched to a CSPRNG.
PRECEDENTS = {
    "note": ("core/notes/notes_handler.py", "_generate_note_id", "#144"),
    "alarm": ("core/time/alarm_service.py", "_generate_alarm_id", "#145"),
}


def _func_source(rel: str, name: str) -> str:
    path = ROOT / rel
    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            segment = ast.get_source_segment(text, node)
            assert segment, (rel, name)
            return segment
    raise AssertionError(f"{name} not found in {rel}")


def test_three_authority_id_generators_still_use_random_choices_known_baseline() -> None:
    """KNOWN BASELINE (#487): all three still draw from the shared MT RNG."""
    for rel, name, length, alphabet in GENERATORS.values():
        src = _func_source(rel, name)
        assert "random.choices(" in src, (rel, name)
        assert "secrets.choice" not in src, (rel, name)
        assert f"k={length}" in src, (rel, name)
        assert alphabet in src, (rel, name)


def test_three_modules_still_import_random_not_secrets_known_baseline() -> None:
    """KNOWN BASELINE (#487): no CSPRNG import backs the three generators."""
    for rel, _name, _length, _alphabet in GENERATORS.values():
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "import random" in text, rel
        assert not re.search(r"^\s*(?:import secrets|from secrets import)", text, re.M), rel


def test_fixed_note_and_alarm_precedents_use_secrets_known_baseline() -> None:
    """KNOWN BASELINE (#487): #144/#145 already use the CSPRNG we lack."""
    for rel, name, issue in PRECEDENTS.values():
        src = _func_source(rel, name)
        assert "secrets.choice(" in src, (rel, name)
        assert issue in src, (rel, name)


def test_generated_ids_keep_their_original_shape_known_baseline() -> None:
    """KNOWN BASELINE (#487): entropy source changed, id shape did not."""
    gens = {
        "agent": (generate_agent_id, 6, set(string.ascii_letters + string.digits)),
        "tab": (generate_tab_id, 6, set(string.ascii_lowercase + string.digits)),
        "app": (generate_app_id, 8, set(string.ascii_lowercase + string.digits)),
    }
    for label, (fn, length, alphabet) in gens.items():
        ids = [fn() for _ in range(25)]
        assert all(len(v) == length for v in ids), label
        assert all(set(v) <= alphabet for v in ids), label
        assert len(set(ids)) == len(ids), label  # no short-run collisions


def test_ids_are_reproducible_from_shared_rng_state_known_baseline() -> None:
    """KNOWN BASELINE (#487): seeded MT replays ids — the predictability defect.

    The three generators call ``random.choices`` on the module-level RNG, so
    restoring a known seed reproduces the exact same ids. A ``secrets``-based
    fix makes this observation fail (there is no seedable state to replay).
    Global RNG state is saved and restored so other tests are unaffected.
    """
    state = random.getstate()
    try:
        random.seed(487)
        first = [generate_agent_id(), generate_tab_id(), generate_app_id()]
        random.seed(487)
        second = [generate_agent_id(), generate_tab_id(), generate_app_id()]
    finally:
        random.setstate(state)
    assert first == second
