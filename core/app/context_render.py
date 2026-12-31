"""Assemble and compact the rendered tabs in an agent's context."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .app_manager import AgentOpenAppRecord


_MAX_NOTE_TABS_PER_CONTEXT = 500
_NOTE_TABS_HIDDEN_MARKER = "[+{n} more notes — execute list_notes to view]"
_HIDDEN_TABS_MARKER = "[+{n} tabs hidden by context budget — reopen to view]"
_HIDDEN_BY_OPERATOR_MARKER = "[+{n} tabs hidden by you — unhide_tab to restore]"
_HIDDEN_BY_OPERATOR_MAX_LISTED = 10
_CONTEXT_COMPACT_MARKER = "[compacted: {n} chars hidden]"
# A compacted body keeps a bounded head preview: the first lines of a file are
# usually the most informative, and dropping the whole body silently is exactly
# what made a just-read tab unrecoverable (Q17). Bounded so a compacted section
# stays cheap; the stored tab record is untouched either way.
_COMPACT_PREVIEW_CHARS = 200


# Provider prefix caching discounts the part of a prompt that is byte-identical
# to the previous request, counted from the first character. One changed byte
# makes everything after it full price, so tabs are laid out from the least to
# the most volatile. Anything not listed here (tool catalog, note commands,
# diary, app tabs) only changes when the agent acts on it and stays in front.
#
# Past Actions leads the tail because it is append-only until its window is
# full: in that phase its own text is still a reusable prefix, which a tab that
# changes on every turn would destroy if it came first. Note tabs carry a
# per-turn countdown and the clock changes on every render, so they follow it.
# The Context Window meter is appended after all of these by the caller.
_VOLATILE_TAIL_RANK = {"__past_actions__": 1, "__note__": 2, "__time__": 3}


def order_for_prefix_cache(records: list[AgentOpenAppRecord]) -> list[AgentOpenAppRecord]:
    """Order tabs stable-first; ties keep persistent tabs, then opening order."""
    return sorted(
        records,
        key=lambda r: (_VOLATILE_TAIL_RANK.get(r.app_id, 0), not r.is_persistent),
    )


def format_tab_section(text: str, index: int) -> str:
    return f"[tab {index}] {text}"


def _compact_preview(body: str) -> str:
    collapsed = " ".join(body.split())
    if len(collapsed) <= _COMPACT_PREVIEW_CHARS:
        return collapsed
    return collapsed[:_COMPACT_PREVIEW_CHARS] + "…"


def _compact_tab_section(text: str) -> str:
    """Keep the original header and hide the body only if doing so saves space."""
    header, sep, body = text.partition("\n")
    if not sep or not body:
        return text
    preview = _compact_preview(body)
    marker = _CONTEXT_COMPACT_MARKER.format(n=len(body))
    replacement = f"{header}\n  {marker} {preview}" if preview else f"{header}\n  {marker}"
    if len(replacement) >= len(text):
        return text
    return replacement


def render_context_sections(
    records: list[AgentOpenAppRecord],
    budget: int | None,
    is_system_app: Callable[[str], bool],
) -> tuple[list[str], int]:
    """Render ordinary tabs and return their count for the context-window tab index."""
    visible = []
    hidden_notes = 0
    hidden_by_operator = []
    note_count = 0
    for record in records:
        if not record.interface_text:
            continue
        # Operator-hidden tabs stay stored but off the screen; the marker
        # below names them (bounded) so unhide_tab is always discoverable.
        if getattr(record, "is_hidden", False):
            hidden_by_operator.append(record)
            continue
        if record.app_id == "__note__":
            note_count += 1
            if note_count > _MAX_NOTE_TABS_PER_CONTEXT:
                hidden_notes += 1
                continue
        visible.append(record)

    sections: list[str] = []
    for index, record in enumerate(visible, start=1):
        if sections:
            sections.append("")
        sections.append(format_tab_section(record.interface_text, index))

    _apply_context_budget(sections, visible, budget, is_system_app)
    if hidden_notes:
        sections.extend(("", _NOTE_TABS_HIDDEN_MARKER.format(n=hidden_notes)))
    if hidden_by_operator:
        sections.extend(("", _HIDDEN_BY_OPERATOR_MARKER.format(n=len(hidden_by_operator))))
        for record in hidden_by_operator[:_HIDDEN_BY_OPERATOR_MAX_LISTED]:
            label = str(record.tab_label or record.app_id)[:60]
            sections.append(
                f'  hidden: {record.app_id} ({label}) id={record.id}'
                f' — {{"command": "unhide_tab", "tab_id": "{record.id}"}}'
            )
        overflow = len(hidden_by_operator) - _HIDDEN_BY_OPERATOR_MAX_LISTED
        if overflow > 0:
            sections.append(f"  +{overflow} more hidden tabs (unhide_tab by tab_id)")
    return sections, len(visible)


def _apply_context_budget(
    sections: list[str],
    records: list[AgentOpenAppRecord],
    budget: int | None,
    is_system_app: Callable[[str], bool],
) -> None:
    """Compact the largest eligible sections first, leaving stored records intact."""
    if budget is None or budget <= 0 or len(sections) < 2:
        return
    total = sum(len(section) for section in sections) + len(sections) - 1
    if total <= budget:
        return

    candidates = []
    for pos, record in enumerate(records):
        if record.is_persistent:
            continue
        # Per-note tabs can be compacted, but other system tabs keep their bodies.
        if is_system_app(record.app_id) and record.app_id != "__note__":
            continue
        section_index = pos * 2
        candidates.append((len(sections[section_index]), str(record.opened_at or ""), section_index))
    candidates.sort(key=lambda candidate: (-candidate[0], candidate[1]))
    for size, _opened_at, section_index in candidates:
        if total <= budget:
            return
        compacted = _compact_tab_section(sections[section_index])
        total -= size - len(compacted)
        sections[section_index] = compacted
    if total <= budget:
        return

    # If headers still exceed the budget, hide entire app tabs in the same
    # order. System tabs (including per-note tabs) stay visible.
    drop_pool = [
        (len(sections[pos * 2]), str(record.opened_at or ""), pos * 2)
        for pos, record in enumerate(records)
        if not record.is_persistent and not is_system_app(record.app_id)
    ]
    drop_pool.sort(key=lambda candidate: (-candidate[0], candidate[1]))
    dropped = 0
    for size, _opened_at, section_index in drop_pool:
        if total <= budget:
            break
        total -= size + 1
        sections[section_index] = ""
        dropped += 1
    if dropped:
        kept = [section for section in sections[::2] if section]
        sections.clear()
        for section in kept:
            if sections:
                sections.append("")
            sections.append(section)
        sections.extend(("", _HIDDEN_TABS_MARKER.format(n=dropped)))
