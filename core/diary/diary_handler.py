from __future__ import annotations

import os
from typing import TYPE_CHECKING, Optional

from core.app.app_manager import AppHandler

# Issue #048: [Diary] is a persistent system tab rebuilt on every turn, and
# today's entry is append-only (it grows all day). Render a bounded tail here
# only as a hard safety net: the diary is the agent's own history and the
# context renderer enforces the overall budget, so no aggressive trimming.
# Full text stays in storage and remains available through `list_diary`.
# E11b sweep (2026-12-17): a legitimate 12.1k-char day rendered truncated at
# 40 lines / 8000 chars and renders in full at 400/64000 (125 lines); a
# 500,000-char day still renders bounded (64,264 chars).
_DIARY_TAB_MAX_LINES = 400
_DIARY_TAB_MAX_CHARS = 64000


def _diary_tab_max_lines() -> int:
    """Diary-tab preview line cap (E11b sweep: env-overridable per process)."""
    try:
        return max(1, int(os.environ.get("COGNITHOR_DIARY_TAB_MAX_LINES",
                                         _DIARY_TAB_MAX_LINES)))
    except ValueError:
        return _DIARY_TAB_MAX_LINES


def _diary_tab_max_chars() -> int:
    """Diary-tab preview char cap (E11b sweep: env-overridable per process)."""
    try:
        return max(200, int(os.environ.get("COGNITHOR_DIARY_TAB_MAX_CHARS",
                                           _DIARY_TAB_MAX_CHARS)))
    except ValueError:
        return _DIARY_TAB_MAX_CHARS

if TYPE_CHECKING:
    from core.diary.diary_service import DiaryService
    from core.time import TimeService


class DiaryHandler(AppHandler):
    def __init__(self, diary_svc: DiaryService, time_svc: TimeService):
        self._diary_svc = diary_svc
        self._time_svc = time_svc

    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        agent_id = params.get("agent_id", "")
        today = self._diary_svc._today(time_svc=self._time_svc)
        # Issue #326: the tab renders only a ~1.2 KB tail — read it (plus
        # SQL-computed totals) instead of the whole append-only day body.
        # E11b sweep: the two caps are env-overridable per server process.
        max_lines = _diary_tab_max_lines()
        max_chars = _diary_tab_max_chars()
        tail_info = self._diary_svc.get_entry_tail(
            agent_id, today, max_chars,
        )
        entry_tail = tail_info["tail"] if tail_info else ""
        total_lines = tail_info["total_lines"] if tail_info else 0
        total_chars = tail_info["total_chars"] if tail_info else 0

        label = f" ({tab_label})" if tab_label else ""
        # Issue #043: the long "what diary is" paragraph was static and was
        # repaid on every context rebuild. Keep the live state prominent and
        # replace the two help lines with one compact command hint whose JSON
        # forms match the shared simulator/runner parser.
        lines = [
            f"[Diary]{label}",
            f"  Today: {today}",
        ]
        if entry_tail:
            # Rebuild the preview window from the tail: its last 12 lines,
            # then the last 1200 chars. For entries under ~1.2 KB the tail
            # IS the whole body, so this is byte-identical to the old
            # full-read render; for larger days it is the same suffix
            # window without transferring the body.
            preview = "\n".join(entry_tail.split("\n")[-max_lines:])
            if len(preview) > max_chars:
                preview = preview[-max_chars:]
            lines.append("  Entry:")
            if total_lines > max_lines or total_chars > max_chars:
                lines.append(
                    f"  ... (earlier entry truncated: {total_lines} lines, {total_chars} chars "
                    f"total; full content via list_diary)"
                )
            for line in preview.split("\n"):
                lines.append(f"  {line}")
        else:
            lines.append("  (no entry yet today)")

        lines.append(
            '  Commands: write_diary {"command":"write_diary","content":"..."} | '
            'list_diary {"command":"list_diary","date":"YYYY-MM-DD"} (date optional)'
        )
        return "\n".join(lines)

    def execute(self, params: dict) -> dict:
        return {"success": True, "type": "system_diary"}
