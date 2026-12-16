from __future__ import annotations

from typing import Optional

from apps_service import AppRegistry, AgentAppManager

from core.app.app_manager import AppHandler

# One compact line per app. The description budget is generous on purpose:
# knowing what an app does is what lets the agent pick the right tool, and the
# context renderer already bounds the tab overall (_CATALOG_MAX_APPS).
_DESC_MAX = 400
# Count bound only: a large install must not make one tab dominant, but the
# default cap covers a normal working set with room to spare.
_CATALOG_MAX_APPS = 48


class ListAppsHandler(AppHandler):
    def __init__(self, app_registry: AppRegistry, agent_app_mgr: AgentAppManager):
        self._app_registry = app_registry
        self._agent_app_mgr = agent_app_mgr

    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        agent_id = params.get("agent_id", "")
        # Issue #462: only app ids are ever read — skip the full config
        # column (SELECT app_id, no record decoding) on this per-turn tab.
        installed = self._agent_app_mgr.list_enabled_agent_app_ids(agent_id) if agent_id else []
        if not installed:
            return ""
        label = f" ({tab_label})" if tab_label else ""
        # Single concise header; keep the command forms parseable/observable.
        lines = [
            f"[Available Apps]{label} open: {{open_app:\"<id>\"}}; "
            f"batch: [{{open_app:\"<id>\"}}, {{close_tab:\"<id>\"}}]"
        ]
        shown = 0
        total = 0
        for app_id in installed:
            # NOTE (#462 follow-up, deliberately not done): get_app() stays
            # outside the shown-guard — the "+N more" marker counts
            # registry-known apps, which needs the lookup for every id.
            # The cached registry read is cheap; the removed cost is the
            # per-turn SELECT * + config decode, which the ids query fixes.
            app = self._app_registry.get_app(app_id)
            if app is None:
                continue
            total += 1
            if shown >= _CATALOG_MAX_APPS:
                continue
            name = " ".join(str(app.name or "").split())
            desc = " ".join(str(app.description or "").split())
            if len(desc) > _DESC_MAX:
                desc = desc[: _DESC_MAX - 1].rstrip() + "\u2026"
            detail = f" - {name}" if name else ""
            if desc:
                detail += f": {desc}"
            # One line per app; the inline command stays observable to humans
            # and parseable by the brace parser, no repeated blank lines/template.
            lines.append(f'  {{open_app:"{app.app_id}"}}{detail}')
            shown += 1
        if total > shown:
            lines.append(
                f'  (+{total - shown} more — execute __list_apps__ for the full catalog)'
            )

        return "\n".join(lines)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id", "")
        installed = self._agent_app_mgr.list_enabled_agent_app_ids(agent_id) if agent_id else []
        return {
            "success": True,
            "type": "system_list_apps",
            "app_count": len(installed),
            # Issue #200: the tab shows only a bounded head; the full catalog
            # stays observable on demand via execute (human or agent).
            "apps": list(installed),
        }
