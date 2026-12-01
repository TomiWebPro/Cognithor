"""patch_sketch reads source nested in live diagnose output (#575).

Issue #575: the surviving ``diagnose`` app emits source in ``focus.source``
and ``frames[].source``, but ``patch_sketch`` only read the top level of
``diagnosis_json`` — the documented chain failed with "no source". Nested
sources are now accepted (top level still wins).
"""

from __future__ import annotations

from apps.patch_sketch.handler import _decode_diagnosis


def _diagnosis(source=None, focus=None, frames=None):
    data = {}
    if source is not None:
        data["source"] = source
    if focus is not None:
        data["focus"] = focus
    if frames is not None:
        data["frames"] = frames
    return {"diagnosis_json": data, "op": "build"}


def test_focus_nested_source_resolves() -> None:
    """Source in focus.source is used when no top-level source exists."""
    out = _decode_diagnosis(_diagnosis(
        focus={"file": "a.py", "line": 3, "func": "f", "source": "x = 1\n"}))
    assert out["diag_source"] == "x = 1\n"
    assert out["focus_file"] == "a.py"
    assert out["focus_line"] == 3


def test_last_frame_source_resolves() -> None:
    """Source in frames[-1].source is used as a further fallback."""
    out = _decode_diagnosis(_diagnosis(
        frames=[{"file": "b.py", "line": 7, "source": "y = 2\n"}]))
    assert out["diag_source"] == "y = 2\n"
    assert out["focus_file"] == "b.py"
    assert out["focus_line"] == 7


def test_top_level_source_still_wins() -> None:
    """An explicit top-level source outranks nested ones (no regression)."""
    out = _decode_diagnosis(_diagnosis(
        source="top = 0\n",
        focus={"file": "a.py", "line": 1, "source": "nested = 1\n"}))
    assert out["diag_source"] == "top = 0\n"
