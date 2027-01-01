"""diagnose `explain` reads 1 MiB per traceback frame before capping (#244).

``_frame_source`` (``apps/diagnose/handler.py:328-349``) resolves the frame's
path through the containment guard and then issues a single
``fh.read(1024 * 1024 + 1)`` regardless of how many lines the snippet actually
needs.  ``_mode_explain`` (``:350-369``) calls it once per frame for up to 100
frames, with no cumulative byte budget — a model-sized traceback therefore
issues ~100 MiB of reads plus a decode/splitlines per frame before
``truncate_text`` discards almost all of it.

Observation smokes: patch ``open`` at the handler-module boundary and watch
the sizes handed to ``read()`` — no real large file or network is involved.
The current behavior is pinned as a KNOWN BASELINE so adding a bounded read
flips these assertions; controls prove small-file snippets and the other
fields stay byte-for-byte identical.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from apps.diagnose import handler
from apps.diagnose import _shared as _diag_shared
from apps.diagnose import modes_explain as _diag_explain

READ_SIZE = 1024 * 1024 + 1
SMALL_BODY = b"line 1\nline 2\nline 3\n"


class _RecordingFile:
    """Wrap a real file handle and log every read(n) size."""

    def __init__(self, fh, reads: list[int]) -> None:
        self._fh = fh
        self._reads = reads

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return self._fh.__exit__(*exc)

    def read(self, n: int = -1):
        self._reads.append(n)
        return self._fh.read(n)

    def __getattr__(self, name):
        return getattr(self._fh, name)


@pytest.fixture
def tiny_file(monkeypatch):
    """A five-line in-jail file plus a recording open() scoped to the handler."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "mod.py"
        path.write_text("".join(f"line {i}\n" for i in range(1, 6)))
        monkeypatch.setattr(_diag_shared, "resolve_fs_path", lambda *a, **k: str(path))
        reads: list[int] = []
        real_open = open

        def recording_open(file, *a, **k):
            return _RecordingFile(real_open(file, *a, **k), reads)

        monkeypatch.setattr(_diag_shared, "open", recording_open, raising=False)
        yield str(path), reads


def _frame(line: int = 2) -> dict:
    return {"file": "mod.py", "line": line, "func": "f", "source": "", "skipped": ""}


def test_frame_source_read_is_bounded_by_output_cap(tiny_file) -> None:
    """REGRESSION (#244): a bounded read sized from the snippet cap, not 1 MiB."""
    _path, reads = tiny_file
    fr = _frame()
    truncated, spent = _diag_shared._frame_source(fr, None, {}, 5)
    assert truncated is False  # 5 lines: no truncation
    assert len(reads) == 1
    assert reads[0] < READ_SIZE
    assert "line 2" in fr["source"]


def test_control_small_file_snippet_fields_are_unchanged(tiny_file) -> None:
    """Control (#244): small files still yield the exact same snippet."""
    path, _reads = tiny_file
    fr = _frame()
    _diag_shared._frame_source(fr, None, {}, 5)
    assert fr["source"] == "1: line 1\n2: line 2\n3: line 3\n4: line 4"
    assert fr["resolved"] == path
    assert fr["skipped"] == ""


def test_explain_multiplies_the_full_mib_read_per_frame(monkeypatch, tmp_path) -> None:
    """KNOWN BASELINE (#244): 100 frames issue 100 × 1 MiB, no cumulative cap."""
    reads: list[int] = []

    class _FakeFile:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n: int = -1):
            reads.append(n)
            return SMALL_BODY

    # Outside the repo: a relative name would resolve to a root-level ``.py``,
    # which the service-path guard (#522) denies before any read.
    fake = str(tmp_path / "in-jail.py")
    monkeypatch.setattr(_diag_explain, "resolve_fs_path", lambda *a, **k: fake, raising=False)
    monkeypatch.setattr(_diag_shared, "resolve_fs_path", lambda *a, **k: fake)
    monkeypatch.setattr(_diag_shared, "open", lambda *a, **k: _FakeFile(), raising=False)

    n_frames = 100
    text = "".join(f'  File "trace.py", line 2, in f{i}\n' for i in range(n_frames))
    out = handler._mode_explain(text, None, {}, n_frames, 5, None, True)

    assert out["success"] is True
    assert out["counts"]["frame_count"] == n_frames
    assert len(reads) == n_frames  # one bounded read per frame
    assert all(n < READ_SIZE for n in reads)
    assert all(fr["source"] for fr in out["frames"])  # all snippets materialized
