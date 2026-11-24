from __future__ import annotations

from typing import Optional

from apps_service import AppRegistry, AgentAppManager

from core.app.app_manager import AppHandler

# The __list_apps__ tab is always present and its interface is rebuilt into
# context every turn, so every token here is paid repeatedly (issue #045).
# Keep it to one compact line per app with a short description budget.
_DESC_MAX = 80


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
        installed = self._agent_app_mgr.list_enabled_agent_apps(agent_id) if agent_id else []
        if not installed:
            return ""
        label = f" ({tab_label})" if tab_label else ""
        # Single concise header; keep the command forms parseable/observable.
        # Affordances must be valid JSON (issue #091): both runner and simulator
        # brace-parse these with json.loads, so unquoted keys cannot execute.
        lines = [
            f'[Available Apps]{label} open: {{"open_app":"<id>"}}; '
            f'batch: [{{"open_app":"<id>"}}, {{"close_tab":"<id>"}}]'
        ]
        for ia in installed:
            app = self._app_registry.get_app(ia.app_id)
            if app is None:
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
            lines.append(f'  {{"open_app":"{app.app_id}"}}{detail}')

        return "\n".join(lines)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id", "")
        installed = self._agent_app_mgr.list_enabled_agent_apps(agent_id) if agent_id else []
        return {
            "success": True,
            "type": "system_list_apps",
            "app_count": len(installed),
        }
