"""A compacted tab section keeps a bounded head preview of its body (Q17).

Compaction used to replace the whole body with ``[compacted: N chars hidden]``,
so the content an agent had just fetched silently vanished from its world. The
preview keeps the first lines reachable while the section stays cheap; the
stored tab record is never touched.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.read_from_file.handler import execute_read_file, generate_read_file_interface
from core.app.app_manager import AgentOpenAppRecord
from core.app.context_render import (
    _COMPACT_PREVIEW_CHARS,
    _compact_tab_section,
    render_context_sections,
)

FACT = "FACT-1: zephyr"


def _record(app_id: str, interface_text: str, *, opened_at: str = "2026-01-01 00:00:00") -> AgentOpenAppRecord:
    return AgentOpenAppRecord(
        id=f"tab-{app_id}", agent_id="agent-1", app_id=app_id,
        interface_text=interface_text, opened_at=opened_at,
    )


def test_compacted_section_keeps_marker_and_head_preview():
    body = FACT + "\n" + "\n".join(f"archive row {i}: filler" for i in range(400))
    text = f"[tab 1] read_from_file\n{body}"

    out = _compact_tab_section(text)

    assert out.startswith("[tab 1] read_from_file\n  [compacted:")
    assert FACT in out
    assert out.endswith("…")
    assert len(out) < len(text)


def test_preview_is_bounded():
    body = "a" * 10_000
    out = _compact_tab_section(f"[tab 1] x\n{body}")

    marker = "[compacted: 10000 chars hidden]"
    preview = out.split(marker, 1)[1].strip()
    # at most the bounded preview plus the ellipsis
    assert len(preview) <= _COMPACT_PREVIEW_CHARS + 1


def test_short_body_is_not_made_longer():
    text = "[tab 1] x\nshort body"

    assert _compact_tab_section(text) == text


def test_render_keeps_fresh_content_reachable_and_record_intact():
    big = FACT + "\n" + "y" * 5_000
    records = [_record("read_from_file", big), _record("other_app", "z" * 5_000)]
    budget = 400

    sections, count = render_context_sections(records, budget, lambda _app: False)
    context = "\n".join(sections)

    assert count == 2
    assert FACT in context
    assert "[compacted:" in context
    # the stored record is untouched - compaction is assembly-only
    assert records[0].interface_text == big


def _file_section(path: Path, label: str, shown_path: str = "") -> str:
    """The section a real read_from_file tab renders for ``path``.

    ``shown_path`` replaces the rendered path so a long one can be tested
    without creating it (Windows limits real paths to 260 characters).
    """
    result = execute_read_file(str(path), app_config={"fs_allow_roots": [str(path.parent)]})
    assert result["success"], result
    if shown_path:
        result["path"] = shown_path
    text = generate_read_file_interface(
        {"filePath": shown_path or str(path), "result": result}, tab_label=label)
    return f"[tab 7] {text}"


def test_file_preview_shows_body_past_a_header_longer_than_the_budget(tmp_path):
    path = tmp_path / "spec.md"
    path.write_text(FACT + "\n" + "filler line\n" * 400, encoding="utf-8")
    section = _file_section(path, "spec.md", "/srv/" + "nested-directory/" * 12 + "spec.md")
    # Precondition from the report: the header alone exceeds the preview.
    assert section.index(FACT) > _COMPACT_PREVIEW_CHARS

    out = _compact_tab_section(section)

    first, second = out.split("\n", 1)
    assert first == "[tab 7] [read_from_file] (spec.md)"
    assert second.split("] ", 1)[1].startswith(FACT)
    assert "Requested file:" not in out and "Size:" not in out


def test_file_name_is_kept_when_the_label_does_not_name_it(tmp_path):
    path = tmp_path / "spec.md"
    path.write_text(FACT + "\n" + "filler line\n" * 400, encoding="utf-8")

    out = _compact_tab_section(_file_section(path, "notes for later"))

    assert f"File: spec.md | {FACT}" in out


def test_empty_file_says_so(tmp_path):
    path = tmp_path / "empty.txt"
    path.write_text("", encoding="utf-8")

    out = _compact_tab_section(_file_section(path, "empty.txt"))

    assert "(empty file)" in out


def test_short_file_section_is_never_longer_after_compaction(tmp_path):
    path = tmp_path / "s.txt"
    path.write_text("ok", encoding="utf-8")
    section = _file_section(path, "s.txt")

    out = _compact_tab_section(section)

    assert len(out) <= len(section)
    assert out.endswith("ok")


@pytest.mark.parametrize("lead", [
    # Result-bearing first lines of other tabs must survive compaction.
    "  Exit code: 1",
    "  ID: l230p41h",
    "  Query: needle\n  Matches: 3 in 2 files",
    # A headerless body whose first paragraph is prose or code.
    "plain first paragraph",
    "def main():\n    return 1",
])
def test_non_file_leading_block_is_not_skipped(lead):
    out = _compact_tab_section(f"[tab 1] [x]\n{lead}\n\n" + "tail " * 400)

    assert " ".join(lead.split()) in out


def test_file_header_without_a_payload_falls_back_to_the_header():
    body = "  File: /tmp/a.txt\n" + "  Error: " + "boom " * 100

    assert "/tmp/a.txt" in _compact_tab_section(f"[tab 1] [x]\n{body}")
