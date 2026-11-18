from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from core.app.app_manager import AppHandler

# Issue #048: [Diary] is a persistent system tab rebuilt on every turn, and
# today's entry is append-only (it grows all day). Render only a bounded tail
# here so the growing body is not repaid in prompt tokens each turn. Full text
# stays in storage and remains available through `list_diary`.
_DIARY_TAB_MAX_LINES = 12
_DIARY_TAB_MAX_CHARS = 1200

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
        entry = self._diary_svc.get_entry(agent_id, today)

        label = f" ({tab_label})" if tab_label else ""
        # Issue #043: the long "what diary is" paragraph was static and was
        # repaid on every context rebuild. Keep the live state prominent and
        # replace the two help lines with one compact command hint whose JSON
        # forms match the shared simulator/runner parser.
        lines = [
            f"[Diary]{label}",
            "  Status: Open",
            f"  Today: {today}",
        ]
        if entry and entry.content:
            content = entry.content
            all_lines = content.split("\n")
            total_lines = len(all_lines)
            total_chars = len(content)
            # Prefer the most recent tail (diary is append-only).
            preview = "\n".join(all_lines[-_DIARY_TAB_MAX_LINES:])
            if len(preview) > _DIARY_TAB_MAX_CHARS:
                preview = preview[-_DIARY_TAB_MAX_CHARS:]
            lines.append("  Entry:")
            if total_lines > _DIARY_TAB_MAX_LINES or total_chars > _DIARY_TAB_MAX_CHARS:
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
