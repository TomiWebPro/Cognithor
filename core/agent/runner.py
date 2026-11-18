from __future__ import annotations

import json
import logging
import time
from typing import Optional

from agents_service import AgentManager, parse_model_ref
from core.app.app_manager import AppTabManager
from core.agent.command_input import (
    clamp_max_past_actions,
    fix_json_keys,
    normalize_command,
    normalize_item,
    normalize_time_type,
    past_actions_error,
    strip_reserved_action_keys,
)
from core.past_action.past_actions import PastActionsService
from endpoint import EndpointManager, Message
from apps_service import AgentAppManager

logger = logging.getLogger(__name__)


class AgentRunner:
    def __init__(
        self,
        app_tab_mgr: AppTabManager,
        endpoint_mgr: EndpointManager,
        agent_mgr: AgentManager,
        past_actions_svc: Optional[PastActionsService] = None,
        notes_handler: Optional = None,
        diary_svc: Optional = None,
        notes_manager: Optional = None,
        alarm_svc: Optional = None,
        agent_app_mgr: Optional[AgentAppManager] = None,
        time_svc=None,
    ):
        self.app_tab_mgr = app_tab_mgr
        self.endpoint_mgr = endpoint_mgr
        self.agent_mgr = agent_mgr
        self.past_actions_svc = past_actions_svc
        self.notes_handler = notes_handler
        self.diary_svc = diary_svc
        self.notes_manager = notes_manager
        self.alarm_svc = alarm_svc
        self.agent_app_mgr = agent_app_mgr
        self.time_svc = time_svc

    def run(
        self,
        agent_id: str,
        system_prompt: str = "",
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ) -> dict:
        t0 = time.perf_counter()
        agent = self.agent_mgr.get_agent(agent_id)
        if agent is None:
            raise ValueError(f"Agent not found: {agent_id}")
        if getattr(agent, "status", "active") == "paused":
            raise ValueError(f"Agent {agent_id} is paused — cannot execute")

        triggered_alarms = []
        if self.alarm_svc is not None:
            fresh = self.alarm_svc.check_alarms(agent_id)
            previous = self.alarm_svc.get_triggered_alarms(agent_id)
            seen = set()
            for a in fresh + previous:
                if a["id"] not in seen:
                    seen.add(a["id"])
                    triggered_alarms.append(a)

        alarm_notification = ""
        if triggered_alarms:
            alarm_lines = ["[Alarm Ringing!]"]
            for a in triggered_alarms:
                msg = a.get("message", "") or "(no message)"
                alarm_lines.append(f"  {msg} (id={a['id']})")
            alarm_lines.append('  Acknowledge: {"command": "acknowledge_alarm", "alarm_id": "..."}')
            alarm_lines.append("")
            alarm_notification = "\n".join(alarm_lines)

        max_pa = clamp_max_past_actions(agent.max_past_actions or 15)
        self.app_tab_mgr.advance_turn(agent_id, notes_manager=self.notes_manager)
        ctx = self.app_tab_mgr.get_agent_context(
            agent_id,
            max_past_actions=max_pa,
            show_context_window=agent.show_context_window,
            context_window=agent.context_window or 4096,
            agent_can_change_max_past_actions=agent.agent_can_change_max_past_actions,
            show_notes=getattr(agent, "show_notes", True),
            show_diary=getattr(agent, "show_diary", True),
            show_time=getattr(agent, "show_time", True),
            notes_manager=self.notes_manager,
        )
        if self.agent_mgr:
            self.agent_mgr.save_agent_context(agent_id, ctx)

        if alarm_notification:
            ctx = alarm_notification + "\n\n" + ctx if ctx else alarm_notification

        agent_info = json.dumps({
            "type": "session",
            "agent": {
                "name": agent.name,
                "agent_id": agent.agent_id,
                "context_window": agent.context_window,
                "max_past_actions": max_pa,
                "agent_can_change_max_past_actions": agent.agent_can_change_max_past_actions,
            },
        }, indent=2)

        context_text = agent_info + ("\n\n" + ctx if ctx else "")

        if system_prompt:
            content = system_prompt + "\n\n" + context_text
        else:
            content = context_text

        messages = [Message(role="user", content=content)]

        provider = None
        model = None
        if agent.model_ref:
            try:
                provider, model = parse_model_ref(agent.model_ref)
            except Exception:
                logger.error("Failed to parse model_ref '%s', falling back to default provider", agent.model_ref, exc_info=True)

        t1 = time.perf_counter()
        response, usage = self.endpoint_mgr.chat(
            messages=messages,
            provider=provider,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            context=agent_id,
        )
        t2 = time.perf_counter()

        response, wait_seconds, command_results, result_only = self._handle_commands_in_order(
            response, agent, agent_id)
        t3 = time.perf_counter()
        t4 = time.perf_counter()

        if self.past_actions_svc is not None:
            # Issue #035: command handlers already record structured past
            # actions during this turn (_do_execute/_do_open_app/_do_close_tab,
            # notes/diary/config/alarm...). After _handle_commands_in_order the
            # leftover text is empty for a pure-command response, so recording
            # it would add an empty duplicate row that eats max_past_actions
            # budget on every subsequent rebuilt context. Only record the final
            # assistant entry when meaningful non-command text remains.
            if response and response.strip() and not result_only:
                self.past_actions_svc.record_action(
                    agent_id, "assistant", response,
                    summary="response",
                    time_svc=self.time_svc,
                )
            self.past_actions_svc.trim_actions(agent_id, max_pa)

        t5 = time.perf_counter()

        import datetime as _dt
        now = _dt.datetime.now(_dt.timezone.utc).isoformat()
        try:
            self.endpoint_mgr.tracker.record_run(
                agent_id=agent_id,
                agent_name=agent.name,
                model=(usage.model if usage else (model or "")),
                provider=provider,
                input_tokens=usage.input_tokens if usage else 0,
                output_tokens=usage.output_tokens if usage else 0,
                cost=usage.cost if usage else 0.0,
                total_duration_ms=(t5 - t0) * 1000,
                llm_duration_ms=(t2 - t1) * 1000,
                harness_duration_ms=(t4 - t3) * 1000,
                wait_requested_ms=(wait_seconds or 0) * 1000,
                status="completed",
                started_at=now,
                completed_at=now,
            )
        except Exception:
            logger.exception("Failed to record agent run stats for %s", agent_id)

        result = {"response": response}
        if command_results:
            result["command_results"] = command_results
        if wait_seconds is not None:
            result["wait"] = wait_seconds
        return result

    def _record_command_outcome(self, agent_id: str, payload: dict) -> None:
        """Persist a structured assistant past action for a consumed command.

        Issue #042: the simulator records the outcome of config/set_alarm/
        acknowledge_alarm/wait/wait_until as a compact JSON assistant row, so a
        human sees it in ``__past_actions__``. The production runner used to
        only log these commands, leaving the rebuilt world different between
        simulator and production. Payload shapes here intentionally mirror the
        simulator branches (no summary, so the full JSON is displayed).
        """
        if self.past_actions_svc is not None:
            self.past_actions_svc.record_action(
                agent_id, "assistant", json.dumps(payload),
                time_svc=self.time_svc,
            )

    def _handle_commands_in_order(self, response: str, agent, agent_id: str) -> tuple[str, Optional[float]]:
        """Parse and dispatch recognized commands in textual order.

        Unified pass to keep runner execution order aligned with simulator
        (P0 drift fix 062). Multiple wait/wait_until commands: last wins.

        Returns (response, wait_seconds, visible_results, result_only):
        ``visible_results`` mirrors the simulator's ``{"type":"result"}``
        payloads (issue #063); ``result_only`` is True when the turn contained
        nothing but those injected results, so ``run()`` can avoid writing a
        duplicate free-form "response" past action.
        """
        import datetime as _datetime
        import json as _json

        wait_seconds: Optional[float] = None
        # Issue #063: command outcomes that the simulator surfaces as explicit
        # result payloads must also be observable in the runner's returned
        # response/result, so a human stepping through sees the same data.
        visible_results: list[dict] = []
        injected_markers: list[str] = []
        recognized = {
            "config",
            "create_note", "edit_note", "reset_note_lifetime", "delete_note",
            "write_diary", "list_diary",
            "set_alarm", "acknowledge_alarm", "wait", "wait_until",
            "execute", "run", "open_app", "close_tab", "open", "close",
        }

        i = 0
        while i < len(response):
            brace_pos = response.find('{', i)
            if brace_pos == -1:
                break
            try:
                cmd_obj, end = self._parse_json_block(response, brace_pos)
            except (ValueError, json.JSONDecodeError):
                i = brace_pos + 1
                continue

            # Apply the simulator's three input normalizations here too, so the
            # runner accepts exactly what _dispatch accepts (issue #101):
            # shortcut-key objects, command aliases and bare-key JSON (the
            # latter is applied inside _parse_json_block before json.loads).
            if isinstance(cmd_obj, dict):
                cmd_obj = normalize_item(cmd_obj)
            command = normalize_command(str(cmd_obj.get("command", "")).lower())
            if command not in recognized:
                i = end
                continue

            consumed = False
            injected: Optional[str] = None

            if command == "config":
                raw_max = cmd_obj.get("max_past_actions")
                if raw_max is None:
                    self._record_command_outcome(
                        agent_id, {"error": "max_past_actions required for config command"})
                    i = end
                    continue
                try:
                    new_val = int(raw_max)
                except (TypeError, ValueError):
                    new_val = -1  # mirrors simulator's non-int rejection (issue #042)
                range_error = past_actions_error(new_val)
                if range_error:
                    # Mirror the simulator's structured error so the outcome is
                    # observable in __past_actions__ instead of log-only. Both
                    # bounds come from the shared command_input contract (#058).
                    self._record_command_outcome(agent_id, {"error": range_error})
                    logger.warning("Config command rejected: %s", range_error)
                    i = end
                    continue
                if not getattr(agent, "agent_can_change_max_past_actions", False):
                    self._record_command_outcome(
                        agent_id, {"error": "Agent not allowed to change max_past_actions"})
                    logger.warning("Config command rejected: agent not allowed to change max_past_actions")
                    i = end
                    continue
                self.agent_mgr.update_agent(agent.agent_id, max_past_actions=new_val)
                agent.max_past_actions = new_val
                logger.info("Agent %s updated max_past_actions to %d via config command", agent.agent_id, new_val)
                self._record_command_outcome(
                    agent_id, {"status": "updated", "max_past_actions": new_val})
                consumed = True

            elif command == "create_note" and self.notes_manager is not None:
                title = str(cmd_obj.get("title", "") or "")
                content = str(cmd_obj.get("content", "") or "")
                # Match simulator semantics: optional max_interactions with the
                # notes-manager default (10) when absent or not an int (#029).
                max_int = cmd_obj.get("max_interactions", 10)
                try:
                    max_int = int(max_int)
                except (TypeError, ValueError):
                    max_int = 10
                note_id = self.notes_manager.create_note(
                    agent_id, title=title, content=content, max_interactions=max_int
                )
                self.app_tab_mgr.open_app(
                    agent_id, "__note__",
                    tab_label=title or "untitled",
                    params={"note_id": note_id, "agent_id": agent_id},
                    is_persistent=False,
                )
                logger.info("Agent %s created note %s", agent_id, note_id)
                consumed = True
            elif command == "edit_note" and self.notes_manager is not None:
                note_id = cmd_obj.get("note_id")
                content = cmd_obj.get("content")
                title = cmd_obj.get("title")
                if note_id is not None and content is not None:
                    note_id = str(note_id)
                    self.notes_manager.update_note(note_id, content=str(content), title=title)
                    tab = self._find_note_tab(agent_id, note_id)
                    if tab:
                        self.app_tab_mgr.refresh_interface(tab.id, agent_id=agent_id)
                    logger.info("Agent %s wrote to note %s", agent_id, note_id)
                    consumed = True
            elif command == "reset_note_lifetime" and self.notes_manager is not None:
                note_id = cmd_obj.get("note_id")
                max_int = cmd_obj.get("max_interactions")
                if note_id is not None and max_int is not None:
                    try:
                        max_int = int(max_int)
                    except (TypeError, ValueError):
                        max_int = None
                if note_id is not None and max_int is not None:
                    note_id = str(note_id)
                    self.notes_manager.extend_note(note_id, max_interactions=max_int)
                    tab = self._find_note_tab(agent_id, note_id)
                    if tab:
                        self.app_tab_mgr.refresh_interface(tab.id, agent_id=agent_id)
                    logger.info("Agent %s extended note %s to %d max interactions", agent_id, note_id, max_int)
                    consumed = True
            elif command == "delete_note" and self.notes_manager is not None:
                note_id = cmd_obj.get("note_id")
                if note_id is not None:
                    note_id = str(note_id)
                    self.notes_manager.delete_note(note_id)
                    tab = self._find_note_tab(agent_id, note_id)
                    if tab:
                        try:
                            self.app_tab_mgr.close_tab(tab.id, agent_id=agent_id)
                        except ValueError:
                            pass
                    logger.info("Agent %s deleted note %s", agent_id, note_id)
                    consumed = True
            elif command == "write_diary" and self.diary_svc is not None:
                content = cmd_obj.get("content")
                if content is not None:
                    self.diary_svc.append_diary(agent_id, str(content), time_svc=self.time_svc)
                    logger.info("Agent %s wrote diary entry", agent_id)
                    consumed = True
            elif command == "list_diary" and self.diary_svc is not None:
                date = cmd_obj.get("date")
                entries = self.diary_svc.list_entries(agent_id, date=date)
                data = []
                for e in entries:
                    content = e.content or ""
                    if len(content) > 2000:
                        content = content[:2000] + "\n...[truncated]"
                    data.append({
                        "date": e.date,
                        "content": content,
                        "created_at": e.created_at,
                        "updated_at": e.updated_at,
                    })
                result = {"entries": data}
                if self.past_actions_svc is not None:
                    # No summary: the JSON payload itself is the observable
                    # content in the rebuilt __past_actions__ tab (summary
                    # would hide it behind the literal word "list_diary").
                    self.past_actions_svc.record_action(
                        agent_id, "assistant", _json.dumps(result),
                        app_id="__diary__",
                        time_svc=self.time_svc,
                    )
                # Issue #063: mirror the simulator's {"type":"result"} payload
                # so the listed entries are observable in-turn instead of
                # vanishing with the consumed command. Per-entry content[:2000]
                # truncation is kept, so this stays bounded.
                visible_results.append({"command": "list_diary", "data": result})
                injected = "[list_diary result] " + _json.dumps(result, ensure_ascii=False)
                injected_markers.append(injected)
                logger.info("Agent %s listed diary entries%s", agent_id, f" for {date}" if date else "")
                consumed = True

            elif command == "set_alarm" and self.alarm_svc is not None:
                alarm_time = cmd_obj.get("time")
                if not alarm_time:
                    # Match simulator: time is required; emit an observable
                    # warning instead of silently swallowing the JSON block.
                    logger.warning("Agent %s sent set_alarm without a time (command ignored)", agent_id)
                    self._record_command_outcome(agent_id, {"error": "time required for set_alarm"})
                else:
                    alarm_time = str(alarm_time)
                    # Match simulator: message is optional (defaults to "").
                    # Clamp so a long model echo cannot bloat the alarm row.
                    message = str(cmd_obj.get("message", "") or "")[:500]
                    time_type = normalize_time_type(cmd_obj.get("time_type", "agent"))
                    result = self.alarm_svc.set_alarm(agent_id, alarm_time, time_type=time_type, message=message)
                    if result:
                        logger.info("Agent %s set alarm %s at %s (%s): %s", agent_id, result, alarm_time, time_type, message)
                        self._record_command_outcome(agent_id, {
                            "success": True, "alarm_id": result,
                            "time": alarm_time, "message": message,
                        })
                    else:
                        logger.warning("Agent %s attempted to set alarm in the past: %s", agent_id, alarm_time)
                        self._record_command_outcome(agent_id, {"error": "Alarm time is in the past"})
                    consumed = True
            elif command == "acknowledge_alarm" and self.alarm_svc is not None:
                alarm_id = cmd_obj.get("alarm_id")
                if alarm_id is None:
                    self._record_command_outcome(agent_id, {"error": "alarm_id required"})
                else:
                    alarm_id = str(alarm_id)
                    if self.alarm_svc.acknowledge_alarm(alarm_id):
                        logger.info("Agent %s acknowledged alarm %s", agent_id, alarm_id)
                        self._record_command_outcome(agent_id, {
                            "success": True, "alarm_id": alarm_id, "status": "acknowledged",
                        })
                    else:
                        self._record_command_outcome(agent_id, {"error": f"Alarm '{alarm_id}' not found"})
                    consumed = True
            elif command == "wait":
                duration = cmd_obj.get("duration")
                if duration is not None:
                    try:
                        wait_seconds = float(duration)
                        logger.info("Agent %s requested wait of %.1f seconds", agent_id, wait_seconds)
                        # Simulator records only the successful wait outcome.
                        self._record_command_outcome(agent_id, {
                            "status": "finished_waiting", "duration_seconds": wait_seconds,
                        })
                        consumed = True
                    except (TypeError, ValueError):
                        pass
            elif command == "wait_until":
                target_str = cmd_obj.get("time")
                if target_str is None:
                    self._record_command_outcome(agent_id, {"error": "time required for wait_until"})
                else:
                    target_str = str(target_str)
                    time_type = normalize_time_type(cmd_obj.get("time_type", "agent"))
                    payload = None
                    try:
                        target_dt = _datetime.datetime.fromisoformat(target_str)
                        if time_type == "agent" and self.time_svc is not None:
                            now = self.time_svc.now()
                            if target_dt.tzinfo is None:
                                target_dt = target_dt.replace(tzinfo=now.tzinfo or _datetime.timezone.utc)
                            if now.tzinfo is None:
                                now = now.replace(tzinfo=target_dt.tzinfo or _datetime.timezone.utc)
                            diff_agent = (target_dt - now).total_seconds()
                            ratio = float(self.time_svc.get_ratio() or 1.0)
                            diff = diff_agent / ratio if ratio > 0 else diff_agent
                        else:
                            now = _datetime.datetime.now(_datetime.timezone.utc)
                            if target_dt.tzinfo is None:
                                target_dt = target_dt.replace(tzinfo=_datetime.timezone.utc)
                            diff = (target_dt - now).total_seconds()
                        if diff > 0:
                            wait_seconds = diff
                            payload = {"status": "finished_waiting",
                                       "duration_seconds": diff, "until": target_str}
                        else:
                            payload = {"error": "Target time is in the past"}
                    except Exception:
                        logger.warning("Agent %s sent invalid wait_until time: %s", agent_id, target_str)
                        payload = {"error": f"Invalid time format: {target_str}"}
                    if payload is not None:
                        self._record_command_outcome(agent_id, payload)
                    consumed = True

            elif command in ("execute", "run"):
                self._do_execute(cmd_obj, agent_id)
                consumed = True
            elif command in ("open_app", "open"):
                self._do_open_app(cmd_obj, agent_id)
                consumed = True
            elif command in ("close_tab", "close"):
                self._do_close_tab(cmd_obj, agent_id)
                consumed = True

            if consumed:
                head = response[:brace_pos].rstrip()
                if injected:
                    replacement = head + ("\n" if head else "") + injected
                else:
                    replacement = head
                response = (replacement + response[end:]).strip()
                i = brace_pos
                continue
            i = end

        # Issue #063: a turn made only of injected command results must not also
        # be recorded as a free-form "response" row (issue #035) — the dedicated
        # past actions above already carry the observable payload.
        residual = response
        for marker in injected_markers:
            residual = residual.replace(marker, "", 1)
        result_only = bool(injected_markers) and not residual.strip()
        return response, wait_seconds, visible_results, result_only

    def _handle_config_command(self, response: str, agent) -> str:
        i = 0
        while i < len(response):
            brace_pos = response.find('{"command"', i)
            if brace_pos == -1:
                brace_pos = response.find('{ "command"', i)
            if brace_pos == -1:
                # generic scan
                brace_pos = response.find('{', i)
                if brace_pos == -1:
                    break
            try:
                cmd_obj, end = self._parse_json_block(response, brace_pos)
            except (ValueError, json.JSONDecodeError):
                i = brace_pos + 1
                continue
            if cmd_obj.get("command") == "config":
                new_val = cmd_obj.get("max_past_actions")
                try:
                    new_val = int(new_val)
                except (TypeError, ValueError):
                    i = end
                    continue
                range_error = past_actions_error(new_val)
                if range_error:
                    logger.warning("Config command rejected: %s", range_error)
                    i = end
                    continue
                if not getattr(agent, "agent_can_change_max_past_actions", False):
                    logger.warning("Config command rejected: agent not allowed to change max_past_actions")
                    i = end
                    continue

                self.agent_mgr.update_agent(agent.agent_id, max_past_actions=new_val)
                agent.max_past_actions = new_val
                logger.info("Agent %s updated max_past_actions to %d via config command", agent.agent_id, new_val)

                stripped = response[:brace_pos].rstrip() + response[end:]
                stripped = stripped.strip()
                return stripped if stripped else response
            i = end
        return response

    def _find_note_tab(self, agent_id: str, note_id: str):
        import json as _json
        for rec in self.app_tab_mgr.list_open_apps(agent_id):
            if rec.app_id == "__note__":
                params = _json.loads(rec.params) if rec.params else {}
                if params.get("note_id") == note_id:
                    return rec
        return None

    def _handle_notes_diary_commands(self, response: str, agent, agent_id: str) -> str:
        notes_mgr = getattr(self, "notes_manager", self.notes_handler)
        commands = {"create_note", "edit_note", "reset_note_lifetime", "delete_note", "write_diary", "list_diary"}
        i = 0
        while i < len(response):
            brace_pos = response.find('{', i)
            if brace_pos == -1:
                break
            try:
                cmd_obj, end = self._parse_json_block(response, brace_pos)
            except (ValueError, json.JSONDecodeError):
                i = brace_pos + 1
                continue
            command = cmd_obj.get("command")
            if command not in commands:
                i = end
                continue

            consumed = False
            if command == "create_note" and notes_mgr is not None:
                title = str(cmd_obj.get("title", "") or "")
                content = str(cmd_obj.get("content", "") or "")
                # Match simulator semantics: optional max_interactions with the
                # notes-manager default (10) when absent or not an int (#029).
                max_int = cmd_obj.get("max_interactions", 10)
                try:
                    max_int = int(max_int)
                except (TypeError, ValueError):
                    max_int = 10
                note_id = notes_mgr.create_note(
                    agent_id, title=title, content=content, max_interactions=max_int
                )
                self.app_tab_mgr.open_app(
                    agent_id, "__note__",
                    tab_label=title or "untitled",
                    params={"note_id": note_id, "agent_id": agent_id},
                    is_persistent=False,
                )
                logger.info("Agent %s created note %s", agent_id, note_id)
                consumed = True
            elif command == "edit_note" and notes_mgr is not None:
                note_id = cmd_obj.get("note_id")
                content = cmd_obj.get("content")
                title = cmd_obj.get("title")
                if note_id is not None and content is not None:
                    note_id = str(note_id)
                    notes_mgr.update_note(note_id, content=str(content), title=title)
                    tab = self._find_note_tab(agent_id, note_id)
                    if tab:
                        self.app_tab_mgr.refresh_interface(tab.id, agent_id=agent_id)
                    logger.info("Agent %s wrote to note %s", agent_id, note_id)
                    consumed = True
            elif command == "reset_note_lifetime" and notes_mgr is not None:
                note_id = cmd_obj.get("note_id")
                max_int = cmd_obj.get("max_interactions")
                if note_id is not None and max_int is not None:
                    try:
                        max_int = int(max_int)
                    except (TypeError, ValueError):
                        max_int = None
                if note_id is not None and max_int is not None:
                    note_id = str(note_id)
                    notes_mgr.extend_note(note_id, max_interactions=max_int)
                    tab = self._find_note_tab(agent_id, note_id)
                    if tab:
                        self.app_tab_mgr.refresh_interface(tab.id, agent_id=agent_id)
                    logger.info("Agent %s extended note %s to %d max interactions", agent_id, note_id, max_int)
                    consumed = True
            elif command == "delete_note" and notes_mgr is not None:
                note_id = cmd_obj.get("note_id")
                if note_id is not None:
                    note_id = str(note_id)
                    notes_mgr.delete_note(note_id)
                    tab = self._find_note_tab(agent_id, note_id)
                    if tab:
                        try:
                            self.app_tab_mgr.close_tab(tab.id, agent_id=agent_id)
                        except ValueError:
                            pass
                    logger.info("Agent %s deleted note %s", agent_id, note_id)
                    consumed = True
            elif command == "write_diary" and self.diary_svc is not None:
                content = cmd_obj.get("content")
                if content is not None:
                    self.diary_svc.append_diary(agent_id, str(content), time_svc=self.time_svc)
                    logger.info("Agent %s wrote diary entry", agent_id)
                    consumed = True
            elif command == "list_diary" and self.diary_svc is not None:
                date = cmd_obj.get("date")
                entries = self.diary_svc.list_entries(agent_id, date=date)
                data = []
                for e in entries:
                    content = e.content or ""
                    if len(content) > 2000:
                        content = content[:2000] + "\n...[truncated]"
                    data.append({
                        "date": e.date,
                        "content": content,
                        "created_at": e.created_at,
                        "updated_at": e.updated_at,
                    })
                result = {"entries": data}
                if self.past_actions_svc is not None:
                    self.past_actions_svc.record_action(
                        agent_id, "assistant", json.dumps(result),
                        app_id="__diary__",
                        summary="list_diary",
                        time_svc=self.time_svc,
                    )
                logger.info("Agent %s listed diary entries%s", agent_id, f" for {date}" if date else "")
                consumed = True

            if consumed:
                stripped = response[:brace_pos].rstrip() + response[end:]
                stripped = stripped.strip()
                response = stripped if stripped else response
                # restart scan from same position in modified string
                i = brace_pos
                continue
            i = end

        return response

    def _handle_alarm_wait_commands(self, response: str, agent, agent_id: str) -> tuple[str, Optional[float]]:
        import datetime as _datetime

        wait_seconds = None
        commands = {"set_alarm", "acknowledge_alarm", "wait", "wait_until"}
        i = 0
        while i < len(response):
            brace_pos = response.find('{', i)
            if brace_pos == -1:
                break
            try:
                cmd_obj, end = self._parse_json_block(response, brace_pos)
            except (ValueError, json.JSONDecodeError):
                i = brace_pos + 1
                continue
            command = cmd_obj.get("command")
            if command not in commands:
                i = end
                continue

            consumed = False
            if command == "set_alarm" and self.alarm_svc is not None:
                alarm_time = cmd_obj.get("time")
                if not alarm_time:
                    # Match simulator: time is required; emit an observable
                    # warning instead of silently swallowing the JSON block.
                    logger.warning("Agent %s sent set_alarm without a time (command ignored)", agent_id)
                else:
                    alarm_time = str(alarm_time)
                    # Match simulator: message is optional (defaults to "").
                    # Clamp so a long model echo cannot bloat the alarm row.
                    message = str(cmd_obj.get("message", "") or "")[:500]
                    time_type = normalize_time_type(cmd_obj.get("time_type", "agent"))
                    result = self.alarm_svc.set_alarm(agent_id, alarm_time, time_type=time_type, message=message)
                    if result:
                        logger.info("Agent %s set alarm %s at %s (%s): %s", agent_id, result, alarm_time, time_type, message)
                    else:
                        logger.warning("Agent %s attempted to set alarm in the past: %s", agent_id, alarm_time)
                    consumed = True
            elif command == "acknowledge_alarm" and self.alarm_svc is not None:
                alarm_id = cmd_obj.get("alarm_id")
                if alarm_id is not None:
                    alarm_id = str(alarm_id)
                    if self.alarm_svc.acknowledge_alarm(alarm_id):
                        logger.info("Agent %s acknowledged alarm %s", agent_id, alarm_id)
                    consumed = True
            elif command == "wait":
                duration = cmd_obj.get("duration")
                if duration is not None:
                    try:
                        wait_seconds = float(duration)
                        logger.info("Agent %s requested wait of %.1f seconds", agent_id, wait_seconds)
                        consumed = True
                    except (TypeError, ValueError):
                        pass
            elif command == "wait_until":
                target_str = cmd_obj.get("time")
                if target_str is not None:
                    target_str = str(target_str)
                    time_type = normalize_time_type(cmd_obj.get("time_type", "agent"))
                    try:
                        target_dt = _datetime.datetime.fromisoformat(target_str)
                        if time_type == "agent" and self.time_svc is not None:
                            now = self.time_svc.now()
                            if target_dt.tzinfo is None:
                                target_dt = target_dt.replace(tzinfo=now.tzinfo or _datetime.timezone.utc)
                            if now.tzinfo is None:
                                now = now.replace(tzinfo=target_dt.tzinfo or _datetime.timezone.utc)
                            diff_agent = (target_dt - now).total_seconds()
                            ratio = float(self.time_svc.get_ratio() or 1.0)
                            diff = diff_agent / ratio if ratio > 0 else diff_agent
                        else:
                            now = _datetime.datetime.now(_datetime.timezone.utc)
                            if target_dt.tzinfo is None:
                                target_dt = target_dt.replace(tzinfo=_datetime.timezone.utc)
                            diff = (target_dt - now).total_seconds()
                        if diff > 0:
                            wait_seconds = diff
                    except Exception:
                        logger.warning("Agent %s sent invalid wait_until time: %s", agent_id, target_str)
                    consumed = True

            if consumed:
                stripped = response[:brace_pos].rstrip() + response[end:]
                stripped = stripped.strip()
                response = stripped if stripped else response
                i = brace_pos
                continue
            i = end

        return response, wait_seconds

    @staticmethod
    def _parse_json_block(text: str, start: int) -> tuple[dict, int]:
        depth = 0
        in_string = False
        escape = False
        i = start
        while i < len(text):
            ch = text[i]
            if in_string:
                if escape:
                    escape = False
                elif ch == '\\':
                    escape = True
                elif ch == '"':
                    in_string = False
            else:
                if ch == '{':
                    depth += 1
                elif ch == '}':
                    depth -= 1
                    if depth == 0:
                        block = fix_json_keys(text[start:i + 1])
                        return json.loads(block), i + 1
                elif ch == '"':
                    in_string = True
            i += 1
        raise ValueError("Unmatched opening brace")

    def _handle_app_commands(self, response: str, agent_id: str) -> str:
        blocks = []
        i = 0
        while i < len(response):
            brace_pos = response.find('{', i)
            if brace_pos == -1:
                break
            try:
                cmd_obj, end = self._parse_json_block(response, brace_pos)
                command = cmd_obj.get("command", "").lower()
                if command in ("execute", "run", "open_app", "close_tab"):
                    blocks.append((cmd_obj, brace_pos, end, command))
                i = end
            except (ValueError, json.JSONDecodeError):
                i = brace_pos + 1

        if not blocks:
            return response

        for cmd_obj, start, end, command in reversed(blocks):
            if command in ("execute", "run"):
                self._do_execute(cmd_obj, agent_id)
            elif command == "open_app":
                self._do_open_app(cmd_obj, agent_id)
            elif command == "close_tab":
                self._do_close_tab(cmd_obj, agent_id)
            response = response[:start] + response[end:]

        return response.strip()

    def _do_execute(self, cmd: dict, agent_id: str) -> None:
        app_id = cmd.get("app_id", "")
        action = cmd.get("action", cmd.get("params", {}))
        if not isinstance(action, dict):
            action = {}
        # Strip model-supplied harness keys before injecting trusted values;
        # setdefault would let a spoofed key win (issue #107).
        action = strip_reserved_action_keys(action)

        action["agent_id"] = agent_id
        tab_label = cmd.get("tab_label")
        if tab_label:
            action["_tab_label"] = tab_label

        if self.agent_app_mgr is not None and not app_id.startswith("__"):
            record = self.agent_app_mgr.get_agent_app(agent_id, app_id)
            if record is None or not record.is_enabled:
                logger.warning("Agent %s tried to execute uninstalled/disabled app '%s'", agent_id, app_id)
                err = {"error": f"App '{app_id}' is not installed or not enabled for this agent"}
                if self.past_actions_svc is not None:
                    self.past_actions_svc.record_action(
                        agent_id, "assistant", json.dumps(err),
                        app_id=app_id,
                        summary="execute_denied",
                        time_svc=self.time_svc,
                    )
                return
            if record.config:
                try:
                    config = json.loads(record.config)
                    action["_app_config"] = config
                except (json.JSONDecodeError, TypeError):
                    pass

        handler = self.app_tab_mgr._handlers.get(app_id)
        if handler is None:
            logger.warning("No handler for app '%s'", app_id)
            err = {"error": f"No handler registered for app: {app_id}"}
            if self.past_actions_svc is not None:
                self.past_actions_svc.record_action(
                    agent_id, "assistant", json.dumps(err),
                    app_id=app_id,
                    summary="execute_no_handler",
                    time_svc=self.time_svc,
                )
            return

        try:
            result = handler.execute(action)
        except Exception as exc:
            # A buggy/runtime-failed handler must not abort the agent's turn
            # (issue #047). Convert the fault into a compact, observable error
            # result and record it as an assistant past action, but never apply
            # tab operations from a result that was never produced. Log the full
            # trace for debugging while keeping agent-visible output bounded.
            logger.exception(
                "Handler for app '%s' raised during execute (agent %s)",
                app_id, agent_id,
            )
            err_msg = f"{type(exc).__name__}: {exc}"
            if len(err_msg) > 300:
                err_msg = err_msg[:297] + "..."
            result = {
                "success": False,
                "error": f"handler exception: {err_msg}",
                "app_id": app_id,
            }
            if self.past_actions_svc is not None:
                self.past_actions_svc.record_action(
                    agent_id, "assistant", json.dumps(result),
                    app_id=app_id,
                    summary="execute_handler_exception",
                    time_svc=self.time_svc,
                )
            logger.warning(
                "Agent %s execute of app '%s' aborted by handler exception",
                agent_id, app_id,
            )
            return
        self.app_tab_mgr.process_tab_operations(result, agent_id)
        if self.past_actions_svc is not None:
            summary = result.get("past_action_summary")
            try:
                from apps._lib.output import compact_for_past_action
                pa_content = json.dumps(compact_for_past_action(result))
            except Exception:
                pa_content = json.dumps({"app_id": app_id, "success": result.get("success"), "summary": summary})
            self.past_actions_svc.record_action(
                agent_id, "assistant", pa_content,
                app_id=app_id,
                summary=summary,
                time_svc=self.time_svc,
            )
        logger.info("Agent %s executed app '%s'", agent_id, app_id)

    def _do_open_app(self, cmd: dict, agent_id: str) -> None:
        app_id = cmd.get("app_id", "")
        params = cmd.get("params")
        tab_label = cmd.get("tab_label")

        try:
            tab_id, interface = self.app_tab_mgr.open_app(
                agent_id=agent_id,
                app_id=app_id,
                tab_label=tab_label,
                params=params,
            )
            if self.past_actions_svc is not None:
                self.past_actions_svc.record_action(
                    agent_id, "assistant",
                    json.dumps({"tab_id": tab_id, "app_id": app_id, "status": "opened"}),
                    app_id=app_id,
                    summary="open_app",
                    time_svc=self.time_svc,
                )
            logger.info("Agent %s opened app '%s' (tab %s)", agent_id, app_id, tab_id)
        except ValueError as e:
            logger.warning("Agent %s failed to open app '%s': %s", agent_id, app_id, e)
            if self.past_actions_svc is not None:
                self.past_actions_svc.record_action(
                    agent_id, "assistant",
                    json.dumps({"error": str(e)}),
                    app_id=app_id or None,
                    summary="open_app_error",
                    time_svc=self.time_svc,
                )

    def _do_close_tab(self, cmd: dict, agent_id: str) -> None:
        tab_id = cmd.get("tab_id", "")
        if not tab_id:
            logger.warning("Agent %s sent close_tab without tab_id", agent_id)
            if self.past_actions_svc is not None:
                self.past_actions_svc.record_action(
                    agent_id, "assistant",
                    json.dumps({"error": "tab_id required"}),
                    summary="close_tab_error",
                    time_svc=self.time_svc,
                )
            return
        try:
            closed = self.app_tab_mgr.close_tab(tab_id, agent_id=agent_id)
            if closed:
                if self.past_actions_svc is not None:
                    self.past_actions_svc.record_action(
                        agent_id, "assistant",
                        json.dumps({"tab_id": tab_id, "status": "closed"}),
                        summary="close_tab",
                        time_svc=self.time_svc,
                    )
                logger.info("Agent %s closed tab %s", agent_id, tab_id)
            else:
                logger.warning("Agent %s failed to close tab %s: not found", agent_id, tab_id)
                if self.past_actions_svc is not None:
                    self.past_actions_svc.record_action(
                        agent_id, "assistant",
                        json.dumps({"error": f"Tab '{tab_id}' not found"}),
                        summary="close_tab_error",
                        time_svc=self.time_svc,
                    )
        except ValueError as e:
            logger.warning("Agent %s failed to close tab %s: %s", agent_id, tab_id, e)
            if self.past_actions_svc is not None:
                self.past_actions_svc.record_action(
                    agent_id, "assistant",
                    json.dumps({"error": str(e)}),
                    summary="close_tab_error",
                    time_svc=self.time_svc,
                )
