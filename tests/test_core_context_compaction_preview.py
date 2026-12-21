"""A compacted tab section keeps a bounded head preview of its body (Q17).

Compaction used to replace the whole body with ``[compacted: N chars hidden]``,
so the content an agent had just fetched silently vanished from its world. The
preview keeps the first lines reachable while the section stays cheap; the
stored tab record is never touched.
"""

from __future__ import annotations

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
